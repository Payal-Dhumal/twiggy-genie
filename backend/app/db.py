from __future__ import annotations

from collections.abc import Generator

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from backend.app.config import get_settings


class Base(DeclarativeBase):
    pass


def _make_engine(database_url: str) -> Engine:
    connect_args = {}
    if database_url.startswith("sqlite"):
        connect_args = {"check_same_thread": False}
    eng = create_engine(database_url, connect_args=connect_args, future=True, pool_pre_ping=True)

    if database_url.startswith("sqlite"):

        @event.listens_for(eng, "connect")
        def _set_sqlite_pragma(dbapi_conn, _connection_record):
            cursor = dbapi_conn.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA busy_timeout=5000")
            cursor.close()

    return eng


_engine: Engine | None = None
_SessionLocal: sessionmaker[Session] | None = None


def get_engine() -> Engine:
    global _engine, _SessionLocal
    if _engine is None:
        _engine = _make_engine(get_settings().database_url)
        _SessionLocal = sessionmaker(bind=_engine, autoflush=False, autocommit=False, expire_on_commit=False)
    return _engine


def configure_database(database_url: str) -> Engine:
    """Reconfigure engine and session factory (used by tests)."""
    global _engine, _SessionLocal
    if _engine is not None:
        _engine.dispose()
    _engine = _make_engine(database_url)
    _SessionLocal = sessionmaker(bind=_engine, autoflush=False, autocommit=False, expire_on_commit=False)
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    if _SessionLocal is None:
        get_engine()
    assert _SessionLocal is not None
    return _SessionLocal


def SessionLocal() -> Session:
    return get_session_factory()()


def init_db() -> None:
    from sqlalchemy import text

    from backend.app.commerce import models as _commerce_models  # noqa: F401
    from backend.app.genie import models as _genie_models  # noqa: F401

    engine = get_engine()
    Base.metadata.create_all(bind=engine)

    # Lightweight additive column migration for existing SQLite/Postgres DBs
    add_cols = [
        "ALTER TABLE genie_conversations ADD COLUMN payment_stage VARCHAR(32)",
        "ALTER TABLE genie_conversations ADD COLUMN payment_method VARCHAR(32)",
        "ALTER TABLE genie_conversations ADD COLUMN payment_summary VARCHAR(120)",
        "ALTER TABLE genie_conversations ADD COLUMN short_term_summary TEXT",
        "ALTER TABLE genie_user_memory ADD COLUMN user_name VARCHAR(120)",
    ]
    with engine.connect() as conn:
        for stmt in add_cols:
            try:
                conn.execute(text(stmt))
                conn.commit()
            except Exception:
                conn.rollback()


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
