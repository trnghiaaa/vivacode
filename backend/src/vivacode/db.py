import threading
from collections.abc import Generator

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from vivacode.config import get_settings

_db_lock = threading.Lock()
_configured_url: str | None = None
_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None


def create_db_engine(database_url: str) -> Engine:
    """Create a synchronous SQLAlchemy engine configured for psycopg 3."""
    return create_engine(
        database_url,
        pool_pre_ping=True,
        pool_timeout=5,
        hide_parameters=True,
        connect_args={
            "connect_timeout": 3,
            "keepalives": 1,
            "keepalives_idle": 5,
            "keepalives_interval": 2,
            "keepalives_count": 2,
            "tcp_user_timeout": 5000,
            "options": "-c timezone=UTC",
        },
    )


def configure_database(database_url: str) -> None:
    """Configure the active database URL lazily without opening a connection."""
    global _configured_url, _engine, _session_factory
    old_engine: Engine | None = None
    with _db_lock:
        if _configured_url == database_url:
            return
        old_engine = _engine
        _configured_url = database_url
        _engine = None
        _session_factory = None
    if old_engine is not None:
        old_engine.dispose()


def reset_database() -> None:
    """Clear the configured database engine and session factory."""
    global _configured_url, _engine, _session_factory
    old_engine: Engine | None = None
    with _db_lock:
        old_engine = _engine
        _configured_url = None
        _engine = None
        _session_factory = None
    if old_engine is not None:
        old_engine.dispose()


def get_engine() -> Engine:
    """Return the SQLAlchemy engine for the configured database."""
    global _configured_url, _engine
    with _db_lock:
        if _engine is None:
            url = _configured_url if _configured_url is not None else get_settings().database_url
            _configured_url = url
            _engine = create_db_engine(url)
        return _engine


def get_session_factory() -> sessionmaker[Session]:
    """Return the SQLAlchemy session factory bound to the active engine."""
    global _session_factory
    engine = get_engine()
    with _db_lock:
        if _session_factory is None or _session_factory.kw.get("bind") is not engine:
            _session_factory = sessionmaker(
                bind=engine,
                autoflush=False,
                autocommit=False,
                expire_on_commit=False,
            )
        return _session_factory


def get_session() -> Generator[Session, None, None]:
    """Yield one database session per request and ensure cleanup."""
    session = get_session_factory()()
    try:
        yield session
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def check_database_health(session: Session) -> bool:
    """Run a short-timeout SELECT 1 to verify Postgres connectivity."""
    try:
        session.execute(text("SET LOCAL statement_timeout = 2000"))
        session.execute(text("SELECT 1"))
        return True
    except SQLAlchemyError:
        session.rollback()
        return False
