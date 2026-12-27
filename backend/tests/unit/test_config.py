import base64
import traceback
from pathlib import Path

import pytest

from vivacode.config import DailyBudget, Settings, get_settings


def _parse_env_example_keys(env_example_path: Path) -> dict[str, str]:
    entries: dict[str, str] = {}
    for raw_line in env_example_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        entries[key.strip()] = value.strip()
    return entries


def test_env_example_keys_match_settings_fields() -> None:
    env_example = Path(__file__).resolve().parents[3] / ".env.example"
    if not env_example.is_file():
        pytest.skip(".env.example not present in container workspace")

    entries = _parse_env_example_keys(env_example)
    settings_keys = {name.upper() for name in Settings.model_fields}

    assert set(entries.keys()) == settings_keys
    assert "DB_PORT" not in entries


def test_get_settings_missing_required_vars_raises_helpful_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    for var in ("DATABASE_URL", "SESSION_SECRET", "TOKEN_ENCRYPTION_KEY", "CRON_SECRET"):
        monkeypatch.delenv(var, raising=False)

    get_settings.cache_clear()
    try:
        with pytest.raises(RuntimeError) as exc_info:
            get_settings()
    finally:
        get_settings.cache_clear()

    assert exc_info.value.__cause__ is None
    message = str(exc_info.value)
    for var in ("DATABASE_URL", "SESSION_SECRET", "TOKEN_ENCRYPTION_KEY", "CRON_SECRET"):
        assert f"- {var}: Field required" in message
    assert "docker compose run --rm --no-deps backend python -c" in message

    sentinel = "recognisable-" + "session-secret-sentinel"
    monkeypatch.setenv("SESSION_SECRET", sentinel)

    get_settings.cache_clear()
    try:
        with pytest.raises(RuntimeError) as exc_info_with_secret:
            get_settings()
    finally:
        get_settings.cache_clear()

    assert exc_info_with_secret.value.__cause__ is None
    message_with_secret = str(exc_info_with_secret.value)
    for var in ("DATABASE_URL", "TOKEN_ENCRYPTION_KEY", "CRON_SECRET"):
        assert var in message_with_secret
    formatted_tb = "".join(
        traceback.format_exception(
            exc_info_with_secret.type,
            exc_info_with_secret.value,
            exc_info_with_secret.tb,
        )
    )
    assert sentinel not in message_with_secret
    assert sentinel not in formatted_tb


def test_get_settings_invalid_smtp_port_shows_reason_without_secret_hint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@localhost:5432/db")
    monkeypatch.setenv("SESSION_SECRET", "unit-session-secret")
    monkeypatch.setenv(
        "TOKEN_ENCRYPTION_KEY",
        base64.urlsafe_b64encode(b"unit-token-encryption-key-32byte").decode("ascii"),
    )
    monkeypatch.setenv("CRON_SECRET", "unit-cron-secret")
    monkeypatch.setenv("SMTP_PORT", "abc")

    get_settings.cache_clear()
    try:
        with pytest.raises(RuntimeError) as exc_info:
            get_settings()
    finally:
        get_settings.cache_clear()

    assert exc_info.value.__cause__ is None
    message = str(exc_info.value)
    assert "- SMTP_PORT:" in message
    assert "valid integer" in message.lower()
    assert "secrets.token_urlsafe" not in message


def test_get_settings_invalid_smtp_port_hides_submitted_value_and_secrets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    secret_sentinel = "recognisable-" + "session-secret-sentinel"
    port_sentinel = "smtp-port-invalid-sentinel"
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@localhost:5432/db")
    monkeypatch.setenv("SESSION_SECRET", secret_sentinel)
    monkeypatch.setenv(
        "TOKEN_ENCRYPTION_KEY",
        base64.urlsafe_b64encode(b"unit-token-encryption-key-32byte").decode("ascii"),
    )
    monkeypatch.setenv("CRON_SECRET", "unit-cron-secret")
    monkeypatch.setenv("SMTP_PORT", port_sentinel)

    get_settings.cache_clear()
    try:
        with pytest.raises(RuntimeError) as exc_info:
            get_settings()
    finally:
        get_settings.cache_clear()

    assert exc_info.value.__cause__ is None
    message = str(exc_info.value)
    assert "- SMTP_PORT:" in message
    assert "valid integer" in message.lower()
    assert port_sentinel not in message
    assert secret_sentinel not in message
    formatted_tb = "".join(traceback.format_exception(exc_info.type, exc_info.value, exc_info.tb))
    assert port_sentinel not in formatted_tb
    assert secret_sentinel not in formatted_tb


def test_get_settings_invalid_token_encryption_key_raises_helpful_error_without_leaking_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    key_sentinel = "invalid-fernet-key-sentinel-value"
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@localhost:5432/db")
    monkeypatch.setenv("SESSION_SECRET", "unit-session-secret")
    monkeypatch.setenv("TOKEN_ENCRYPTION_KEY", key_sentinel)
    monkeypatch.setenv("CRON_SECRET", "unit-cron-secret")

    get_settings.cache_clear()
    try:
        with pytest.raises(RuntimeError) as exc_info:
            get_settings()
    finally:
        get_settings.cache_clear()

    assert exc_info.value.__cause__ is None
    message = str(exc_info.value)
    assert "- TOKEN_ENCRYPTION_KEY: must be a valid 32-byte URL-safe base64 Fernet key" in message
    assert "urlsafe_b64encode" in message
    assert key_sentinel not in message
    formatted_tb = "".join(traceback.format_exception(exc_info.type, exc_info.value, exc_info.tb))
    assert key_sentinel not in formatted_tb


def _start_with_budgets(monkeypatch: pytest.MonkeyPatch, value: str) -> Settings:
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@localhost:5432/db")
    monkeypatch.setenv("SESSION_SECRET", "unit-session-secret")
    monkeypatch.setenv(
        "TOKEN_ENCRYPTION_KEY",
        base64.urlsafe_b64encode(b"unit-token-encryption-key-32byte").decode("ascii"),
    )
    monkeypatch.setenv("CRON_SECRET", "unit-cron-secret")
    monkeypatch.setenv("AI_DAILY_BUDGETS", value)
    get_settings.cache_clear()
    try:
        return get_settings()
    finally:
        get_settings.cache_clear()


@pytest.mark.parametrize("value", ["", "  ", "{}"])
def test_ai_daily_budgets_are_empty_by_default(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    assert _start_with_budgets(monkeypatch, value).ai_daily_budgets == {}


def test_ai_daily_budgets_read_optional_limits_per_model(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _start_with_budgets(
        monkeypatch,
        '{"groq": {"openai/gpt-oss-120b": {"requests": 1000, "tokens": 200000},'
        ' "whisper-large-v3-turbo": {"audio_seconds": 28800}}, "gemini": {}}',
    )

    assert settings.ai_daily_budgets == {
        "groq": {
            "openai/gpt-oss-120b": DailyBudget(requests=1000, tokens=200000),
            "whisper-large-v3-turbo": DailyBudget(audio_seconds=28800),
        }
    }


@pytest.mark.parametrize(
    ("value", "reason"),
    [
        ("groq=1000", "must be JSON such as"),
        ("[1]", "must be a JSON object"),
        ('{"grok": {}}', "grok is not one of groq, gemini, vertex, fake"),
        ('{"groq": 1000}', "groq must hold model names"),
        ('{"groq": {"m": {}}}', "groq / m needs at least one of requests, tokens, audio_seconds"),
        ('{"groq": {"m": 5}}', "groq / m needs at least one of"),
        ('{"groq": {" ": {"requests": 5}}}', "groq has a model with no name"),
        ('{"groq": {"m": {"request": 5}}}', "groq / m / request is not one of"),
        ('{"groq": {"m": {"requests": 0}}}', "groq / m / requests must be a whole number above 0"),
        ('{"groq": {"m": {"requests": -1}}}', "groq / m / requests must be a whole number"),
        ('{"groq": {"m": {"tokens": 1.5}}}', "groq / m / tokens must be a whole number"),
        ('{"groq": {"m": {"tokens": "9"}}}', "groq / m / tokens must be a whole number"),
        ('{"groq": {"m": {"tokens": true}}}', "groq / m / tokens must be a whole number"),
        ('{"groq": {"m": {"tokens": null}}}', "groq / m / tokens must be a whole number"),
        ('{"groq": {"m": {"requests": 5, "requests": 6}}}', "requests is listed twice"),
    ],
)
def test_a_bad_ai_daily_budgets_stops_startup_and_says_why(
    monkeypatch: pytest.MonkeyPatch, value: str, reason: str
) -> None:
    with pytest.raises(RuntimeError) as error:
        _start_with_budgets(monkeypatch, value)

    assert f"  - AI_DAILY_BUDGETS: {reason}" in str(error.value)
