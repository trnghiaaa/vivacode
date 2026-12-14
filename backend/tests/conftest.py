import base64
import re
import shutil
from collections.abc import Generator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.orm import Session
from tests.factories import TEST_AUDIO_DIR
from tests.fixtures.build_repos import BuiltRepo, build_all

from vivacode.config import Settings, resolve_env_file
from vivacode.db import create_db_engine, get_session
from vivacode.main import create_app
from vivacode.services.auth import reset_unknown_login_limiter
from vivacode.services.invites import reset_in_flight_invites
from vivacode.storage import LocalAudioStorage

_DB_NAME_RE = re.compile(r"^[A-Za-z0-9_]+$")
_ALLOWED_TEST_DB_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "db", "postgres"})


def _validate_test_database_host(url: URL) -> None:
    host = (url.host or "").strip().strip("[]").lower()
    if host not in _ALLOWED_TEST_DB_HOSTS:
        allowed = ", ".join(sorted(_ALLOWED_TEST_DB_HOSTS))
        raise RuntimeError(
            f"Refusing to use or create test database on host {url.host!r}. "
            f"Allowed hosts: {allowed}."
        )


class _TestDbConfig(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=resolve_env_file(),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # 127.0.0.1, not localhost: on Windows localhost may try IPv6 first and hang.
    database_url: str = "postgresql+psycopg://vivacode:vivacode@127.0.0.1:5432/vivacode"


def _derive_test_database_url(raw_url: str) -> URL:
    url = make_url(raw_url)
    _validate_test_database_host(url)
    db_name = url.database or "vivacode"
    test_db_name = db_name if db_name.endswith("_test") else f"{db_name}_test"
    return url.set(database=test_db_name)


def _ensure_database_exists(test_url: URL) -> None:
    _validate_test_database_host(test_url)
    db_name = test_url.database
    if not db_name or not _DB_NAME_RE.match(db_name):
        raise ValueError(f"Unsafe test database name: {db_name!r}")

    admin_url = test_url.set(database="postgres")
    admin_engine = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        with admin_engine.connect() as conn:
            exists = conn.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :name"),
                {"name": db_name},
            ).scalar()
            if not exists:
                conn.execute(text(f'CREATE DATABASE "{db_name}"'))
    finally:
        admin_engine.dispose()


@pytest.fixture(autouse=True)
def _reset_unknown_login_limiter() -> Generator[None, None, None]:
    """Ensure in-memory login/invite state starts and ends clean per test."""
    reset_unknown_login_limiter()
    reset_in_flight_invites()
    try:
        yield
    finally:
        reset_unknown_login_limiter()
        reset_in_flight_invites()


@pytest.fixture(scope="session", autouse=True)
def _remove_test_audio() -> Generator[None, None, None]:
    """Delete the audio the tests saved (tests.factories.TEST_AUDIO_DIR) at the end."""
    yield
    shutil.rmtree(TEST_AUDIO_DIR, ignore_errors=True)


@pytest.fixture(scope="session")
def test_settings() -> Settings:
    """Build deterministic test Settings using the derived _test database."""
    base_url = _TestDbConfig().database_url
    test_url = _derive_test_database_url(base_url)
    return Settings(
        _env_file=None,
        database_url=test_url.render_as_string(hide_password=False),
        session_secret=SecretStr("test-session-secret-not-for-production"),
        token_encryption_key=SecretStr(
            base64.urlsafe_b64encode(b"test-token-encryption-key-32byte").decode("ascii")
        ),
        cron_secret=SecretStr("test-cron-secret-not-for-production"),
        frontend_url="http://localhost:3000",
        llm_provider_override="fake",
    )


@pytest.fixture(scope="session")
def db_engine(test_settings: Settings) -> Generator[Engine, None, None]:
    """Create the _test database if missing, run migrations, and yield an engine."""
    test_url = make_url(test_settings.database_url)
    _ensure_database_exists(test_url)

    backend_dir = Path(__file__).resolve().parents[1]
    alembic_cfg = Config(str(backend_dir / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(backend_dir / "migrations"))
    alembic_cfg.set_main_option(
        "sqlalchemy.url",
        test_url.render_as_string(hide_password=False),
    )
    command.upgrade(alembic_cfg, "head")

    engine = create_db_engine(test_settings.database_url)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture()
def db_session(db_engine: Engine) -> Generator[Session, None, None]:
    """Yield a session wrapped in a transaction that rolls back after each test."""
    connection = db_engine.connect()
    transaction = connection.begin()
    session = Session(
        bind=connection,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    try:
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()


@pytest.fixture(scope="session")
def fixture_repos(tmp_path_factory: pytest.TempPathFactory) -> dict[str, BuiltRepo]:
    """The five fixture Git repos (tests/fixtures/repos), built once per session."""
    return build_all(tmp_path_factory.mktemp("fixture-repos"))


@pytest.fixture()
def client(test_settings: Settings, db_session: Session) -> Generator[TestClient, None, None]:
    """Yield a FastAPI TestClient wired to the rolled-back test DB session."""
    app = create_app(settings=test_settings)
    app.state.audio_storage = LocalAudioStorage(TEST_AUDIO_DIR)

    def _override_get_session() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_session] = _override_get_session
    try:
        with TestClient(app, base_url="https://testserver") as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()
