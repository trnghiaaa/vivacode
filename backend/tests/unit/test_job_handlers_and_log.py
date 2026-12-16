import base64
import threading
import time
import uuid

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy.orm import sessionmaker

from vivacode.config import Settings
from vivacode.db import reset_database
from vivacode.errors import redact_sensitive_text
from vivacode.jobs.handlers import (
    JOB_STEPS,
    MAX_JOB_LOG_BYTES,
    JobContext,
    append_job_log,
    steps_for_job_type,
)
from vivacode.jobs.worker import JobWorker
from vivacode.main import create_app
from vivacode.models.ops import JOB_TYPES


def _unit_settings() -> Settings:
    return Settings(
        _env_file=None,
        database_url="postgresql+psycopg://unit:unit@localhost:5432/unit",
        session_secret=SecretStr("unit-test-session-secret"),
        token_encryption_key=SecretStr(
            base64.urlsafe_b64encode(b"unit-token-encryption-key-32byte").decode("ascii")
        ),
        cron_secret=SecretStr("unit-test-cron-secret"),
        frontend_url="http://localhost:3000",
        llm_provider_override="fake",
    )


def test_job_steps_cover_every_job_type() -> None:
    assert set(JOB_STEPS) == set(JOB_TYPES)
    assert steps_for_job_type("import") == ["cloning", "mapping", "picking_hot_spots"]
    assert steps_for_job_type("generate") == ["generating", "validating"]
    assert steps_for_job_type("top_up") == ["generating", "validating"]
    assert steps_for_job_type("score") == ["scoring"]
    assert steps_for_job_type("export") == ["exporting"]


def test_steps_for_job_type_unknown_raises_value_error() -> None:
    with pytest.raises(ValueError, match="Unknown job type"):
        steps_for_job_type("unknown")


def test_append_job_log_redacts_emails_and_pg_details() -> None:
    updated = append_job_log(
        "",
        "Processing commit by alice.student@example.edu; DETAIL: Key (email)=(bob@example.edu)",
    )
    assert "alice.student@example.edu" not in updated
    assert "bob@example.edu" not in updated
    assert "[REDACTED_EMAIL]" in updated
    assert "DETAIL: [REDACTED]" in updated


def test_redact_sensitive_text_masks_urls_tokens_headers_and_secret_pairs() -> None:
    url_line = "Cloning https://user:ghp_abc@github.com/org/repo.git failed"
    assert (
        redact_sensitive_text(url_line)
        == "Cloning https://[REDACTED]@github.com/org/repo.git failed"
    )

    tokens_line = (
        "ghp_12345 gho_abcde ghu_xyz99 ghs_00011 github_pat_longtoken_123 "
        "Bearer my-bearer-secret Authorization: Basic dXNlcjpwYXNz"
    )
    redacted_tokens = redact_sensitive_text(tokens_line)
    for secret in (
        "ghp_12345",
        "gho_abcde",
        "ghu_xyz99",
        "ghs_00011",
        "github_pat_longtoken_123",
        "my-bearer-secret",
        "dXNlcjpwYXNz",
    ):
        assert secret not in redacted_tokens
    assert "Bearer [REDACTED]" in redacted_tokens
    assert "Authorization: [REDACTED]" in redacted_tokens

    kv_line = (
        "api_token=\"tok-123\" client_secret: sec-456 db_password=pw789 user_password='quoted pw'"
    )
    redacted_kv = redact_sensitive_text(kv_line)
    for secret in ("tok-123", "sec-456", "pw789", "quoted pw"):
        assert secret not in redacted_kv
    assert "api_token=[REDACTED]" in redacted_kv
    assert "client_secret: [REDACTED]" in redacted_kv
    assert "db_password=[REDACTED]" in redacted_kv
    assert "user_password=[REDACTED]" in redacted_kv

    prose = "Check the URL or token and enter your password."
    assert redact_sensitive_text(prose) == prose


def test_redact_sensitive_text_handles_long_adversarial_input_quickly() -> None:
    adversarial = ("https://noncreds/path password token Bearer " + ("a" * 50)) * 1_500
    start = time.perf_counter()
    result = redact_sensitive_text(adversarial)
    elapsed = time.perf_counter() - start
    assert elapsed < 1.0
    assert result


def test_append_job_log_truncates_to_max_bytes_keeping_tail_and_utf8() -> None:
    prefix = "é" * 50  # 2-byte UTF-8 chars to check boundary slicing
    log = append_job_log(prefix, "tail-marker", max_bytes=30)
    encoded = log.encode("utf-8")
    assert len(encoded) <= 30
    assert log.endswith("tail-marker")
    assert MAX_JOB_LOG_BYTES == 65_536


def test_create_app_defaults_start_no_worker_thread() -> None:
    try:
        app = create_app(settings=_unit_settings())
        with TestClient(app):
            assert app.state.start_worker is False
            assert app.state.job_worker is None
            assert not any(
                t.name == "vivacode-job-worker" and t.is_alive() for t in threading.enumerate()
            )
    finally:
        reset_database()


def test_create_app_start_worker_true_starts_and_stops_worker_thread(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(JobWorker, "recover_running_jobs", lambda _self: 0)
    monkeypatch.setattr(JobWorker, "run_once", lambda _self: False)

    try:
        app = create_app(settings=_unit_settings(), start_worker=True)
        with TestClient(app):
            assert app.state.start_worker is True
            worker = app.state.job_worker
            assert isinstance(worker, JobWorker)
            assert worker.is_running
            assert any(
                t.name == "vivacode-job-worker" and t.is_alive() for t in threading.enumerate()
            )
        assert app.state.job_worker is None
        assert not worker.is_running
        assert not any(
            t.name == "vivacode-job-worker" and t.is_alive() for t in threading.enumerate()
        )
    finally:
        reset_database()


def test_job_context_rejects_invalid_step_and_progress() -> None:
    dummy_factory = sessionmaker()
    ctx = JobContext(
        job_id=uuid.uuid4(),
        job_type="import",
        target_id=uuid.uuid4(),
        course_id=None,
        session_factory=dummy_factory,
    )
    with pytest.raises(ValueError, match="Invalid step"):
        ctx.set_step("generating", 10)
    with pytest.raises(ValueError, match="between 0 and 100"):
        ctx.set_step("cloning", 101)
    with pytest.raises(ValueError, match="between 0 and 100"):
        ctx.set_progress(-1)
