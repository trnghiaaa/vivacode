import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import SecretStr

from vivacode import seed
from vivacode.config import Settings, get_settings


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


def test_settings_github_client_secret_is_secret_str() -> None:
    settings = Settings(
        _env_file=None,
        database_url="postgresql+psycopg://u:p@localhost:5432/db",
        session_secret=SecretStr("session"),
        token_encryption_key=SecretStr("key"),
        cron_secret=SecretStr("cron"),
        github_client_secret="gh-secret",  # type: ignore[arg-type]
    )

    assert isinstance(settings.github_client_secret, SecretStr)
    assert "gh-secret" not in repr(settings.github_client_secret)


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

    message = str(exc_info.value)
    for var in ("DATABASE_URL", "SESSION_SECRET", "TOKEN_ENCRYPTION_KEY", "CRON_SECRET"):
        assert var in message
    assert "docker compose run --rm --no-deps backend python -c" in message


def test_seed_stub_exits_zero_with_notice(capsys: pytest.CaptureFixture[str]) -> None:
    assert seed.main([]) == 0
    out_default = capsys.readouterr().out
    assert "week 7" in out_default.lower()

    assert seed.main(["--load-test"]) == 0
    out_load = capsys.readouterr().out
    assert "week 7" in out_load.lower()

    proc = subprocess.run(
        [sys.executable, "-m", "vivacode.seed"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0
    assert "week 7" in proc.stdout.lower()
