"""
app/db/__init__.py
------------------
Re-exports the most commonly used DB primitives so that other modules
can write::

    from app.db import Base, engine, get_db, DbSession

instead of importing from the individual sub-modules.
"""

from app.db.base import Base, IntPKMixin, TimestampMixin
from app.db.session import DbSession, SessionLocal, engine, get_db

__all__ = [
    "Base",
    "IntPKMixin",
    "TimestampMixin",
    "engine",
    "SessionLocal",
    "get_db",
    "DbSession",
]
