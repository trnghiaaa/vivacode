"""Integration tests for Repository model, routes, token encryption, and real import job."""

import logging
import subprocess
import uuid
from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from tests.factories import (
    add_course_member,
    add_team_member,
    create_assignment,
    create_course,
    create_job,
    create_repository,
    create_team,
    create_user,
    create_viva_session,
    csrf_headers,
    sign_in,
)
from tests.fixtures.build_repos import BuiltRepo

from vivacode.analysis import blame as blame_mod
from vivacode.analysis import clone as clone_mod
from vivacode.analysis import complexity as complexity_mod
from vivacode.config import Settings
from vivacode.jobs.worker import JobWorker
from vivacode.models import Course, Job, Repository, User
from vivacode.services.crypto import decrypt_token
from vivacode.services.repositories import make_import_job_handler


@contextmanager
def _cleanup_committed_records(engine: Engine) -> Generator[dict[str, list[uuid.UUID]], None, None]:
    tracker: dict[str, list[uuid.UUID]] = {"courses": [], "users": []}
    try:
        yield tracker
    finally:
        with sessionmaker(bind=engine, expire_on_commit=False)() as cleanup:
            if tracker["courses"]:
                cleanup.execute(delete(Job).where(Job.course_id.in_(tracker["courses"])))
                cleanup.execute(delete(Course).where(Course.id.in_(tracker["courses"])))
            if tracker["users"]:
                cleanup.execute(delete(User).where(User.id.in_(tracker["users"])))
            cleanup.commit()


def test_repository_model_enforces_constraints_and_cascades(db_session: Session) -> None:
    team = create_team(db_session)

    invalid_rows = [
        Repository(team_id=team.id, url="http://github.com/org/repo"),
        Repository(team_id=team.id, url="https://gitlab.com/org/repo"),
        Repository(team_id=team.id, url="https://github.com/org/repo", commit_ref_kind="invalid"),
        Repository(
            team_id=team.id,
            url="https://github.com/org/repo",
            commit_ref_kind="before_deadline",
            commit_ref="main",
        ),
        Repository(
            team_id=team.id,
            url="https://github.com/org/repo",
            commit_ref_kind="branch",
            commit_ref=None,
        ),
        Repository(
            team_id=team.id,
            url="https://github.com/org/repo",
            commit_ref_kind="branch",
            commit_ref="   ",
        ),
        Repository(team_id=team.id, url="https://github.com/org/repo", status="unknown"),
    ]
    for bad in invalid_rows:
        with db_session.begin_nested():
            db_session.add(bad)
            with pytest.raises(IntegrityError):
                db_session.flush()

    repo = create_repository(db_session, team=team)
    repo_id = repo.id

    with db_session.begin_nested():
        db_session.add(Repository(team_id=team.id, url="https://github.com/org/second"))
        with pytest.raises(IntegrityError):
            db_session.flush()

    db_session.delete(team)
    db_session.commit()
    db_session.expire_all()
    assert db_session.get(Repository, repo_id) is None


def test_save_repository_creates_encrypted_repo_and_queues_import_job(
    client: TestClient,
    db_session: Session,
    test_settings: Settings,
) -> None:
    lecturer = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=lecturer)
    assignment = create_assignment(db_session, course=course)
    team = create_team(db_session, assignment=assignment)
    sign_in(client, lecturer)

    raw_token = "github_pat_exampleReadOnlyToken001"
    response = client.post(
        f"/api/v1/teams/{team.id}/repository",
        json={
            "url": "https://github.com/example-org/shop-app/",
            "token": raw_token,
            "commit": {"kind": "branch", "value": "main"},
            "template_commit": "0123456789abcdef0123456789abcdef01234567",
            "exclude_patterns": ["vendor/", "vendor/", "generated/"],
        },
        headers=csrf_headers(client),
    )

    assert response.status_code == 202, response.text
    job_body = response.json()
    assert job_body["type"] == "import"
    assert job_body["status"] == "queued"
    assert job_body["steps"] == ["cloning", "mapping", "picking_hot_spots"]
    assert raw_token not in response.text

    repo = db_session.scalar(select(Repository).where(Repository.team_id == team.id))
    assert repo is not None
    assert uuid.UUID(job_body["target_id"]) == repo.id
    assert repo.url == "https://github.com/example-org/shop-app"
    assert repo.access_token_encrypted is not None
    assert repo.access_token_encrypted != raw_token
    assert (
        decrypt_token(
            repo.access_token_encrypted,
            test_settings.token_encryption_key.get_secret_value(),
        )
        == raw_token
    )
    assert repo.commit_ref_kind == "branch"
    assert repo.commit_ref == "main"
    assert repo.template_commit_sha == "0123456789abcdef0123456789abcdef01234567"
    assert repo.exclude_patterns == ["vendor/", "generated/"]
    assert repo.status == "pending"

    job_row = db_session.get(Job, uuid.UUID(job_body["id"]))
    assert job_row is not None
    assert job_row.course_id == course.id
    assert job_row.target_id == repo.id


def test_save_repository_token_omitted_keeps_and_empty_clears_and_new_replaces(
    client: TestClient,
    db_session: Session,
    test_settings: Settings,
) -> None:
    lecturer = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=lecturer)
    assignment = create_assignment(db_session, course=course)
    team = create_team(db_session, assignment=assignment)
    sign_in(client, lecturer)

    key = test_settings.token_encryption_key.get_secret_value()
    first_token = "ghp_firstToken123"
    r1 = client.post(
        f"/api/v1/teams/{team.id}/repository",
        json={
            "url": "https://github.com/example-org/repo",
            "token": first_token,
            "commit": {"kind": "before_deadline", "value": None},
            "template_commit": None,
            "exclude_patterns": [],
        },
        headers=csrf_headers(client),
    )
    assert r1.status_code == 202
    first_job = db_session.get(Job, uuid.UUID(r1.json()["id"]))
    assert first_job is not None
    first_job.status = "done"
    db_session.commit()
    repo = db_session.scalar(select(Repository).where(Repository.team_id == team.id))
    assert repo is not None
    repo_id = repo.id
    saved_ciphertext = repo.access_token_encrypted
    assert saved_ciphertext is not None

    # Omitting `token` preserves the encrypted token in the database.
    r2 = client.post(
        f"/api/v1/teams/{team.id}/repository",
        json={
            "url": "https://github.com/example-org/repo",
            "commit": {"kind": "tag", "value": "v1.0"},
            "template_commit": None,
            "exclude_patterns": ["docs/"],
        },
        headers=csrf_headers(client),
    )
    assert r2.status_code == 202
    second_job = db_session.get(Job, uuid.UUID(r2.json()["id"]))
    assert second_job is not None
    second_job.status = "done"
    db_session.commit()
    db_session.expire_all()
    repo = db_session.get(Repository, repo_id)
    assert repo is not None
    assert repo.access_token_encrypted == saved_ciphertext
    assert decrypt_token(repo.access_token_encrypted, key) == first_token
    assert repo.commit_ref_kind == "tag"
    assert repo.commit_ref == "v1.0"

    # Sending `token: ""` clears the saved token back to public.
    r3 = client.post(
        f"/api/v1/teams/{team.id}/repository",
        json={
            "url": "https://github.com/example-org/repo",
            "token": "",
            "commit": {"kind": "before_deadline", "value": None},
            "template_commit": None,
            "exclude_patterns": [],
        },
        headers=csrf_headers(client),
    )
    assert r3.status_code == 202
    third_job = db_session.get(Job, uuid.UUID(r3.json()["id"]))
    assert third_job is not None
    third_job.status = "done"
    db_session.commit()
    db_session.expire_all()
    repo = db_session.get(Repository, repo_id)
    assert repo is not None
    assert repo.access_token_encrypted is None

    get_resp = client.get(f"/api/v1/repositories/{repo_id}")
    assert get_resp.status_code == 200
    assert get_resp.json()["has_token"] is False

    # Sending a new token stores the new encrypted token.
    second_token = "ghp_secondToken456"
    r4 = client.post(
        f"/api/v1/teams/{team.id}/repository",
        json={
            "url": "https://github.com/example-org/repo",
            "token": second_token,
            "commit": {"kind": "before_deadline", "value": None},
            "template_commit": None,
            "exclude_patterns": [],
        },
        headers=csrf_headers(client),
    )
    assert r4.status_code == 202
    db_session.expire_all()
    repo = db_session.get(Repository, repo_id)
    assert repo is not None and repo.access_token_encrypted is not None
    assert decrypt_token(repo.access_token_encrypted, key) == second_token


def test_save_repository_validation_errors_match_frontend_field_keys(
    client: TestClient,
    db_session: Session,
) -> None:
    lecturer = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=lecturer)
    assignment = create_assignment(db_session, course=course)
    team = create_team(db_session, assignment=assignment)
    sign_in(client, lecturer)

    bad_commit = client.post(
        f"/api/v1/teams/{team.id}/repository",
        json={
            "url": "https://gitlab.com/not-github/repo",
            "token": "   ",
            "commit": {"kind": "hash", "value": "bad"},
            "template_commit": "xyz",
            "exclude_patterns": [],
        },
        headers=csrf_headers(client),
    )
    assert bad_commit.status_code == 422
    body = bad_commit.json()
    assert body["error"]["code"] == "validation_error"
    fields = body["error"]["fields"]
    assert "url" in fields
    assert "token" in fields
    assert "commit.value" in fields
    assert "template_commit" in fields


def test_get_repository_detail_returns_safe_shape_and_enforces_404_boundaries(
    client: TestClient,
    db_session: Session,
) -> None:
    owner = create_user(db_session, role="lecturer")
    co_owner = create_user(db_session, role="lecturer")
    tutor = create_user(db_session, role="tutor")
    student = create_user(db_session, role="student")
    outsider = create_user(db_session, role="lecturer")

    course = create_course(db_session, owner=owner)
    add_course_member(db_session, course=course, user=co_owner, role="lecturer")
    add_course_member(db_session, course=course, user=tutor, role="tutor")
    add_course_member(db_session, course=course, user=student, role="student")

    assignment = create_assignment(db_session, course=course)
    team = create_team(db_session, assignment=assignment)
    committed_at = datetime(2026, 11, 20, 12, 30, tzinfo=UTC)
    analysed_at = datetime(2026, 11, 20, 12, 35, tzinfo=UTC)
    repo = create_repository(
        db_session,
        team=team,
        url="https://github.com/example-org/shop-app",
        access_token_encrypted="fernet-ciphertext-never-returned",
        commit_ref_kind="hash",
        commit_ref="0123456",
        commit_sha="0123456789abcdef0123456789abcdef01234567",
        commit_committed_at=committed_at,
        template_commit_sha="fedcba9876543210fedcba9876543210fedcba98",
        status="analysed",
        analysed_at=analysed_at,
        exclude_patterns=["vendor/"],
        vivaignore_patterns=["docs/"],
    )

    for staff_user in (owner, co_owner, tutor):
        sign_in(client, staff_user)
        resp = client.get(f"/api/v1/repositories/{repo.id}")
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["id"] == str(repo.id)
        assert data["team_id"] == str(team.id)
        assert data["url"] == "https://github.com/example-org/shop-app"
        assert data["has_token"] is True
        assert data["commit"] == {"kind": "hash", "value": "0123456"}
        assert data["assessed"]["sha"] == "0123456789abcdef0123456789abcdef01234567"
        assert data["template_commit"] == "fedcba9876543210fedcba9876543210fedcba98"
        assert data["exclude_patterns"] == ["vendor/"]
        assert data["vivaignore"] == ["docs/"]
        assert data["status"] == "analysed"
        assert data["error"] is None
        assert "access_token_encrypted" not in data
        assert "fernet-ciphertext-never-returned" not in resp.text

    for denied_user in (student, outsider):
        sign_in(client, denied_user)
        denied = client.get(f"/api/v1/repositories/{repo.id}")
        assert denied.status_code == 404
        assert denied.json()["error"]["code"] == "not_found"

    sign_in(client, owner)
    missing = client.get(f"/api/v1/repositories/{uuid.uuid4()}")
    assert missing.status_code == 404


def test_save_repository_conflicts_when_import_active_or_viva_started(
    client: TestClient,
    db_session: Session,
) -> None:
    lecturer = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=lecturer)
    assignment = create_assignment(db_session, course=course)
    team = create_team(db_session, assignment=assignment)
    student = create_user(db_session, role="student")
    add_course_member(db_session, course=course, user=student, role="student")
    add_team_member(db_session, team=team, user=student)
    # Never-started expired session must NOT block repository import.
    viva = create_viva_session(
        db_session,
        assignment=assignment,
        user=student,
        state="expired",
        started_at=None,
    )
    sign_in(client, lecturer)

    first = client.post(
        f"/api/v1/teams/{team.id}/repository",
        json={
            "url": "https://github.com/example-org/repo",
            "commit": {"kind": "before_deadline", "value": None},
            "exclude_patterns": [],
        },
        headers=csrf_headers(client),
    )
    assert first.status_code == 202
    job_id = uuid.UUID(first.json()["id"])

    # Active queued/running import job blocks concurrent re-import with 409.
    while_queued = client.post(
        f"/api/v1/teams/{team.id}/repository",
        json={
            "url": "https://github.com/example-org/repo",
            "commit": {"kind": "before_deadline", "value": None},
            "exclude_patterns": [],
        },
        headers=csrf_headers(client),
    )
    assert while_queued.status_code == 409
    assert while_queued.json()["error"]["code"] == "conflict"

    job = db_session.get(Job, job_id)
    assert job is not None
    job.status = "done"
    viva.state = "waiting"
    viva.started_at = datetime.now(UTC)
    db_session.commit()

    # Once a team member has started a viva (started_at IS NOT NULL), re-import is refused.
    after_start = client.post(
        f"/api/v1/teams/{team.id}/repository",
        json={
            "url": "https://github.com/example-org/repo",
            "commit": {"kind": "before_deadline", "value": None},
            "exclude_patterns": [],
        },
        headers=csrf_headers(client),
    )
    assert after_start.status_code == 409
    assert after_start.json()["error"]["code"] == "conflict"


def test_save_repository_preserves_metadata_on_same_url_and_clears_on_url_change(
    client: TestClient,
    db_session: Session,
) -> None:
    lecturer = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=lecturer)
    assignment = create_assignment(db_session, course=course)
    team = create_team(db_session, assignment=assignment)
    committed_at = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
    analysed_at = datetime(2026, 11, 20, 12, 5, tzinfo=UTC)
    repo = create_repository(
        db_session,
        team=team,
        url="https://github.com/example-org/original",
        commit_ref_kind="branch",
        commit_ref="main",
        commit_sha="a" * 40,
        commit_committed_at=committed_at,
        template_commit_sha="b" * 40,
        status="analysed",
        analysed_at=analysed_at,
        vivaignore_patterns=["tmp/"],
    )
    sign_in(client, lecturer)

    # Same URL preserves prior assessed metadata and vivaignore until the new import finishes.
    same_url = client.post(
        f"/api/v1/teams/{team.id}/repository",
        json={
            "url": "https://github.com/example-org/original",
            "commit": {"kind": "tag", "value": "v1.0"},
            "template_commit": "b" * 40,
            "exclude_patterns": [],
        },
        headers=csrf_headers(client),
    )
    assert same_url.status_code == 202
    same_job = db_session.get(Job, uuid.UUID(same_url.json()["id"]))
    assert same_job is not None
    same_job.status = "done"
    db_session.commit()
    db_session.expire_all()

    repo = db_session.get(Repository, repo.id)
    assert repo is not None
    assert repo.status == "pending"
    assert repo.commit_sha == "a" * 40
    assert repo.commit_committed_at == committed_at
    assert repo.analysed_at == analysed_at
    assert repo.vivaignore_patterns == ["tmp/"]

    # Changed URL clears prior assessed commit, template, analysed_at, and vivaignore.
    changed_url = client.post(
        f"/api/v1/teams/{team.id}/repository",
        json={
            "url": "https://github.com/example-org/replacement",
            "commit": {"kind": "before_deadline", "value": None},
            "exclude_patterns": [],
        },
        headers=csrf_headers(client),
    )
    assert changed_url.status_code == 202
    db_session.expire_all()
    repo = db_session.get(Repository, repo.id)
    assert repo is not None
    assert repo.url == "https://github.com/example-org/replacement"
    assert repo.commit_sha is None
    assert repo.commit_committed_at is None
    assert repo.template_commit_sha is None
    assert repo.analysed_at is None
    assert repo.vivaignore_patterns == []


def test_clone_source_is_not_injectable_from_api_settings_or_production_handler(
    client: TestClient,
    db_session: Session,
    db_engine: Engine,
    test_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lecturer = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=lecturer)
    assignment = create_assignment(db_session, course=course)
    team = create_team(db_session, assignment=assignment)
    sign_in(client, lecturer)

    resp = client.post(
        f"/api/v1/teams/{team.id}/repository",
        json={
            "url": "https://github.com/example-org/repo",
            "commit": {"kind": "before_deadline", "value": None},
            "exclude_patterns": [],
            "clone_source": "/tmp/local-repo",
        },
        headers=csrf_headers(client),
    )
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "validation_error"
    assert "clone_source" not in Settings.model_fields

    seen_protocols: list[str] = []

    def _fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        env = kwargs.get("env")
        if isinstance(env, dict):
            seen_protocols.append(str(env.get("GIT_ALLOW_PROTOCOL", "")))
        return subprocess.CompletedProcess(
            args=cmd,
            returncode=128,
            stdout="",
            stderr="fatal: repository not found",
        )

    monkeypatch.setattr(clone_mod.subprocess, "run", _fake_run)

    session_factory = sessionmaker(bind=db_engine, expire_on_commit=False)
    with _cleanup_committed_records(db_engine) as tracker:
        with session_factory() as s:
            owner = create_user(s, role="lecturer")
            tracker["users"].append(owner.id)
            c = create_course(s, owner=owner)
            tracker["courses"].append(c.id)
            a = create_assignment(s, course=c)
            t = create_team(s, assignment=a)
            repo = create_repository(s, team=t, url="https://github.com/example-org/repo")
            job = create_job(s, course=c, job_type="import", target_id=repo.id)
            job_id = job.id

        worker = JobWorker(
            session_factory=session_factory,
            handlers={"import": make_import_job_handler(test_settings)},
        )
        assert worker.run_once() is True
        assert seen_protocols == ["https"]

        with session_factory() as s:
            failed_job = s.get(Job, job_id)
            assert failed_job is not None
            assert failed_job.status == "failed"


def test_real_import_job_handler_runs_three_steps_and_persists_fixture_metadata(
    db_engine: Engine,
    test_settings: Settings,
    fixture_repos: dict[str, BuiltRepo],
) -> None:
    built = fixture_repos["late_large_commit"]
    deadline = datetime.fromisoformat(built.script["deadline"].replace("Z", "+00:00"))
    session_factory = sessionmaker(bind=db_engine, expire_on_commit=False)

    with _cleanup_committed_records(db_engine) as tracker:
        with session_factory() as s:
            owner = create_user(s, role="lecturer")
            tracker["users"].append(owner.id)
            course = create_course(s, owner=owner)
            tracker["courses"].append(course.id)
            assignment = create_assignment(
                s,
                course=course,
                deadline=deadline,
                viva_opens_at=deadline + timedelta(days=1),
                viva_closes_at=deadline + timedelta(days=7),
            )
            team = create_team(s, assignment=assignment)
            repo = create_repository(
                s,
                team=team,
                url="https://github.com/example-org/late-large-commit",
                commit_ref_kind="before_deadline",
                commit_ref=None,
                status="pending",
                error="Old failure",
            )
            job = create_job(s, course=course, job_type="import", target_id=repo.id)
            repo_id = repo.id
            job_id = job.id

        worker = JobWorker(
            session_factory=session_factory,
            handlers={
                "import": make_import_job_handler(
                    test_settings,
                    _clone_source_resolver=lambda _repo: built.path,
                )
            },
        )
        assert worker.run_once() is True

        with session_factory() as s:
            finished_job = s.get(Job, job_id)
            updated_repo = s.get(Repository, repo_id)
            assert finished_job is not None
            assert finished_job.status == "done"
            assert finished_job.progress == 100
            assert finished_job.current_step == "picking_hot_spots"
            assert finished_job.error is None
            assert updated_repo is not None
            assert updated_repo.status == "analysed"
            assert updated_repo.commit_sha == built.commits["c5"]
            assert updated_repo.commit_committed_at is not None
            assert updated_repo.commit_committed_at <= deadline
            assert updated_repo.analysed_at is not None
            assert updated_repo.error is None


def test_real_import_job_handler_marks_repo_and_job_failed_with_safe_error(
    db_engine: Engine,
    test_settings: Settings,
    fixture_repos: dict[str, BuiltRepo],
) -> None:
    built = fixture_repos["single_author"]
    session_factory = sessionmaker(bind=db_engine, expire_on_commit=False)

    with _cleanup_committed_records(db_engine) as tracker:
        with session_factory() as s:
            owner = create_user(s, role="lecturer")
            tracker["users"].append(owner.id)
            course = create_course(s, owner=owner)
            tracker["courses"].append(course.id)
            assignment = create_assignment(s, course=course)
            team = create_team(s, assignment=assignment)
            repo = create_repository(
                s,
                team=team,
                url="https://github.com/example-org/single-author",
                commit_ref_kind="tag",
                commit_ref="missing-tag",
                status="pending",
            )
            job = create_job(s, course=course, job_type="import", target_id=repo.id)
            repo_id = repo.id
            job_id = job.id

        worker = JobWorker(
            session_factory=session_factory,
            handlers={
                "import": make_import_job_handler(
                    test_settings,
                    _clone_source_resolver=lambda _repo: built.path,
                )
            },
        )
        assert worker.run_once() is True

        with session_factory() as s:
            failed_job = s.get(Job, job_id)
            failed_repo = s.get(Repository, repo_id)
            assert failed_job is not None
            assert failed_job.status == "failed"
            assert failed_job.error == "The chosen tag was not found in this repository."
            assert failed_repo is not None
            assert failed_repo.status == "failed"
            assert failed_repo.error == "The chosen tag was not found in this repository."
            assert "github.com/example-org" not in (failed_repo.error or "")


def test_real_import_job_handler_marks_repo_and_job_failed_on_token_decryption_error(
    db_engine: Engine,
    test_settings: Settings,
) -> None:
    session_factory = sessionmaker(bind=db_engine, expire_on_commit=False)

    with _cleanup_committed_records(db_engine) as tracker:
        with session_factory() as s:
            owner = create_user(s, role="lecturer")
            tracker["users"].append(owner.id)
            course = create_course(s, owner=owner)
            tracker["courses"].append(course.id)
            assignment = create_assignment(s, course=course)
            team = create_team(s, assignment=assignment)
            repo = create_repository(
                s,
                team=team,
                url="https://github.com/example-org/private-repo",
                access_token_encrypted="not-a-valid-fernet-token",
                status="pending",
            )
            job = create_job(s, course=course, job_type="import", target_id=repo.id)
            repo_id = repo.id
            job_id = job.id

        worker = JobWorker(
            session_factory=session_factory,
            handlers={"import": make_import_job_handler(test_settings)},
        )
        assert worker.run_once() is True

        expected_error = (
            "The saved access token could not be read. Enter the token again and re-import."
        )
        with session_factory() as s:
            failed_job = s.get(Job, job_id)
            failed_repo = s.get(Repository, repo_id)
            assert failed_job is not None
            assert failed_job.status == "failed"
            assert failed_job.error == expected_error
            assert failed_repo is not None
            assert failed_repo.status == "failed"
            assert failed_repo.error == expected_error
            assert "not-a-valid-fernet-token" not in (failed_job.error or "")
            assert "not-a-valid-fernet-token" not in (failed_repo.error or "")


def test_real_import_job_handler_logs_step_timings_without_sensitive_data(
    db_engine: Engine,
    test_settings: Settings,
    fixture_repos: dict[str, BuiltRepo],
    caplog: pytest.LogCaptureFixture,
) -> None:
    built = fixture_repos["single_author"]
    session_factory = sessionmaker(bind=db_engine, expire_on_commit=False)

    with _cleanup_committed_records(db_engine) as tracker:
        with session_factory() as s:
            owner = create_user(s, role="lecturer")
            tracker["users"].append(owner.id)
            course = create_course(s, owner=owner)
            tracker["courses"].append(course.id)
            assignment = create_assignment(s, course=course)
            team = create_team(s, assignment=assignment)
            repo = create_repository(
                s,
                team=team,
                url="https://github.com/example-org/secret-student-repo",
                commit_ref_kind="hash",
                commit_ref=built.commits[built.expected["assessed_commit"]],
                status="pending",
            )
            job = create_job(s, course=course, job_type="import", target_id=repo.id)
            job_id = job.id

        worker = JobWorker(
            session_factory=session_factory,
            handlers={
                "import": make_import_job_handler(
                    test_settings,
                    _clone_source_resolver=lambda _repo: built.path,
                )
            },
        )
        with caplog.at_level(logging.INFO, logger="vivacode.services.repositories"):
            assert worker.run_once() is True

        timing_records = [
            record for record in caplog.records if record.getMessage().startswith("Import timings ")
        ]
        assert len(timing_records) == 1
        msg = timing_records[0].getMessage()
        for token in (
            f"job_id={job_id}",
            "files=",
            "lines=",
            "total_s=",
            "clone_inspect_s=",
            "blame_s=",
            "extract_s=",
            "complexity_s=",
            "history_s=",
            "save_s=",
            "other_s=",
            "outcome=done",
            "failed_step=-",
            "history_skipped=False",
            "late_commits_skipped=False",
        ):
            assert token in msg, msg
        assert "_s=-" not in msg, msg

        assert not any(
            record.getMessage().startswith("Import change history skipped ")
            for record in caplog.records
        )
        # No repo URL, file names, or emails may appear in import logs.
        all_messages = "\n".join(record.getMessage() for record in caplog.records)
        assert "github.com" not in all_messages
        assert "secret-student-repo" not in all_messages
        assert "@" not in all_messages
        for fn in built.expected["functions"]:
            assert fn["file"] not in all_messages


def test_real_import_job_handler_logs_warning_when_change_history_is_skipped(
    db_engine: Engine,
    test_settings: Settings,
    fixture_repos: dict[str, BuiltRepo],
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    built = fixture_repos["single_author"]
    session_factory = sessionmaker(bind=db_engine, expire_on_commit=False)
    monkeypatch.setattr(complexity_mod, "collect_unit_commit_history", lambda *a, **kw: None)

    with _cleanup_committed_records(db_engine) as tracker:
        with session_factory() as s:
            owner = create_user(s, role="lecturer")
            tracker["users"].append(owner.id)
            course = create_course(s, owner=owner)
            tracker["courses"].append(course.id)
            assignment = create_assignment(s, course=course)
            team = create_team(s, assignment=assignment)
            repo = create_repository(
                s,
                team=team,
                url="https://github.com/example-org/slow-history-repo",
                commit_ref_kind="hash",
                commit_ref=built.commits[built.expected["assessed_commit"]],
                status="pending",
            )
            job = create_job(s, course=course, job_type="import", target_id=repo.id)
            job_id = job.id

        worker = JobWorker(
            session_factory=session_factory,
            handlers={
                "import": make_import_job_handler(
                    test_settings,
                    _clone_source_resolver=lambda _repo: built.path,
                )
            },
        )
        with caplog.at_level(logging.INFO, logger="vivacode.services.repositories"):
            assert worker.run_once() is True

        with session_factory() as s:
            finished_job = s.get(Job, job_id)
            assert finished_job is not None and finished_job.status == "done"

        warning_records = [
            record
            for record in caplog.records
            if record.levelno == logging.WARNING
            and record.getMessage().startswith("Import change history skipped ")
        ]
        assert len(warning_records) == 1
        assert f"job_id={job_id}" in warning_records[0].getMessage()

        timing_records = [
            record for record in caplog.records if record.getMessage().startswith("Import timings ")
        ]
        assert len(timing_records) == 1
        assert "history_skipped=True" in timing_records[0].getMessage()
        all_messages = "\n".join(record.getMessage() for record in caplog.records)
        assert "slow-history-repo" not in all_messages
        assert "@" not in all_messages


def test_real_import_job_handler_failed_import_logs_steps_so_far(
    db_engine: Engine,
    test_settings: Settings,
    fixture_repos: dict[str, BuiltRepo],
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    built = fixture_repos["single_author"]
    session_factory = sessionmaker(bind=db_engine, expire_on_commit=False)

    def _blame_times_out(*args: object, **kwargs: object) -> None:
        raise clone_mod.ImportAnalysisError("Git took too long.", technical_detail="git_timeout")

    monkeypatch.setattr(blame_mod, "blame_file", _blame_times_out)

    with _cleanup_committed_records(db_engine) as tracker:
        with session_factory() as s:
            owner = create_user(s, role="lecturer")
            tracker["users"].append(owner.id)
            course = create_course(s, owner=owner)
            tracker["courses"].append(course.id)
            assignment = create_assignment(s, course=course)
            team = create_team(s, assignment=assignment)
            repo = create_repository(
                s,
                team=team,
                url="https://github.com/example-org/slow-blame-repo",
                commit_ref_kind="hash",
                commit_ref=built.commits[built.expected["assessed_commit"]],
                status="pending",
            )
            job = create_job(s, course=course, job_type="import", target_id=repo.id)
            job_id = job.id

        worker = JobWorker(
            session_factory=session_factory,
            handlers={
                "import": make_import_job_handler(
                    test_settings,
                    _clone_source_resolver=lambda _repo: built.path,
                )
            },
        )
        with caplog.at_level(logging.INFO, logger="vivacode.services.repositories"):
            assert worker.run_once() is True

        with session_factory() as s:
            failed_job = s.get(Job, job_id)
            assert failed_job is not None and failed_job.status == "failed"

        timing_messages = [
            record.getMessage()
            for record in caplog.records
            if record.getMessage().startswith("Import timings ")
        ]
        assert len(timing_messages) == 1
        msg = timing_messages[0]
        for token in (
            f"job_id={job_id}",
            "outcome=failed",
            "failed_step=blame",
            "complexity_s=-",
            "history_s=-",
            "save_s=-",
            "history_skipped=-",
        ):
            assert token in msg, msg
        for reached in ("files=-", "clone_inspect_s=-", "blame_s=-"):
            assert reached not in msg, msg
        assert "slow-blame-repo" not in msg
        assert "@" not in msg
