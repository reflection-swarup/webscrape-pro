"""Database engine and session management.

Sessions are synchronous. FastAPI runs synchronous dependencies in a worker
thread, and the Celery worker is synchronous anyway, so a single sync engine
keeps one session style across the API and the background workers instead of
maintaining parallel sync/async stacks.
"""

from __future__ import annotations

from collections.abc import Generator, Iterator
from contextlib import contextmanager

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings


def _engine_options(url: str) -> dict[str, object]:
    """Connection-pool options appropriate to the backend in use.

    SQLite (used by the test-suite and for quick local runs) is served by a
    thread-local pool that rejects ``pool_size``/``max_overflow``, so those are
    only passed for a real server-backed database.
    """
    options: dict[str, object] = {"future": True, "echo": False}

    if url.startswith("sqlite"):
        options["connect_args"] = {"check_same_thread": False}
        return options

    options.update(
        pool_pre_ping=True,  # transparently replaces connections dropped by the DB
        pool_size=10,
        max_overflow=20,
        pool_recycle=1800,
    )
    return options


engine = create_engine(settings.database_url, **_engine_options(settings.database_url))


@event.listens_for(Engine, "connect")
def _enable_sqlite_foreign_keys(dbapi_connection, _connection_record) -> None:
    """Turn on foreign-key enforcement for SQLite connections.

    SQLite ignores foreign keys unless asked, which would silently disable the
    ``ON DELETE CASCADE`` that removes a job's records with the job. Postgres
    enforces them already, so this only changes behaviour under SQLite.
    """
    if dbapi_connection.__class__.__module__.startswith("sqlite3"):
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
        finally:
            cursor.close()

SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a request-scoped session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def session_scope() -> Iterator[Session]:
    """Transactional scope for worker code, committing or rolling back."""
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def init_db() -> None:
    """Create tables directly from the models.

    Convenience for local development and tests. Alembic migrations are the
    supported path for staging and production.
    """
    from app import models  # noqa: F401  (registers the mappers)
    from app.db.base import Base

    Base.metadata.create_all(bind=engine)
