"""
app/db/session.py
-----------------
SQLAlchemy engine and session factory.

Design decisions:
- A single engine is created per process (module-level singleton).
- `SessionLocal` is a factory; callers create short-lived sessions.
- `get_db()` is a FastAPI dependency that manages the session lifecycle
  within a single request: open → yield → close (even on error).
- SQLite WAL mode is enabled at connection time for better concurrent reads
  when using the default SQLite backend.
"""

from __future__ import annotations

import logging
from collections.abc import Generator
from typing import Annotated

from fastapi import Depends
from sqlalchemy import Engine, event, text
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Engine
# ---------------------------------------------------------------------------

def _build_engine() -> Engine:
    """
    Construct the SQLAlchemy engine from settings.

    Keeps connect_args and engine kwargs in one place.  This function is
    called once at module import time.
    """
    connect_args: dict = {}

    if settings.is_sqlite:
        # SQLite requires check_same_thread=False when the same connection
        # object is used across multiple threads (e.g. FastAPI's threadpool).
        connect_args["check_same_thread"] = False

    engine = create_engine(
        settings.DATABASE_URL,
        connect_args=connect_args,
        # Pool size is irrelevant for SQLite (it uses NullPool internally)
        # but sensible defaults for future PostgreSQL migration.
        pool_pre_ping=True,
        echo=settings.DEBUG,  # Log all SQL when DEBUG=True
    )

    # Enable WAL journal mode for SQLite — dramatically improves concurrent
    # read performance with minimal overhead.
    if settings.is_sqlite and settings.SQLITE_WAL_MODE:
        @event.listens_for(engine, "connect")
        def _set_wal_mode(dbapi_conn, _connection_record):  # type: ignore[no-untyped-def]
            dbapi_conn.execute("PRAGMA journal_mode=WAL")
            dbapi_conn.execute("PRAGMA foreign_keys=ON")  # Enforce FK constraints
            dbapi_conn.execute("PRAGMA synchronous=NORMAL")  # Safe + fast

    logger.info("Database engine created: %s", settings.DATABASE_URL)
    return engine


engine: Engine = _build_engine()

# ---------------------------------------------------------------------------
# Session factory
# ---------------------------------------------------------------------------

SessionLocal: sessionmaker[Session] = sessionmaker(
    bind=engine,
    autocommit=False,
    autoflush=False,
    expire_on_commit=False,  # Prevents lazy-load errors after commit
)

# ---------------------------------------------------------------------------
# FastAPI dependency
# ---------------------------------------------------------------------------

def get_db() -> Generator[Session, None, None]:
    """
    FastAPI dependency that provides a database session for one request.

    Usage in a route::

        @router.get("/items")
        def list_items(db: DbSession):
            ...

    The session is automatically closed after the response is sent, even if
    an exception is raised during request handling.
    """
    db = SessionLocal()
    try:
        yield db
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


# Convenience type alias for dependency injection in route signatures.
DbSession = Annotated[Session, Depends(get_db)]
