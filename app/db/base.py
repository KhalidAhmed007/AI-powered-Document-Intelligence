"""
app/db/base.py
--------------
SQLAlchemy declarative base and shared column mixins.

All ORM model classes must inherit from `Base`.  Importing this module
also triggers the side-effect of registering every model with the metadata,
which is required for `Base.metadata.create_all()` and Alembic
auto-generation to work correctly.

Import order matters:
    1. Import Base here (no model imports).
    2. In app/db/init_db.py, import Base AND every model module so that
       all tables are registered before create_all() is called.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone

from sqlalchemy import DateTime, Integer, String, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """
    Project-wide SQLAlchemy declarative base.

    Subclasses get:
    - __tablename__ auto-derived from the class name (CamelCase → snake_case)
      unless overridden explicitly.
    - `id`, `created_at`, `updated_at` columns via the TimestampMixin below.
    """

    # Auto-generate __tablename__ from class name (e.g. DocumentVersion →
    # document_versions).  Individual models may override this.
    @classmethod
    def __init_subclass__(cls, **kwargs: object) -> None:
        super().__init_subclass__(**kwargs)
        if not hasattr(cls, "__tablename__") or cls.__tablename__ is None:
            # Convert CamelCase → snake_case, then pluralise naïvely.
            name = re.sub(r"(?<!^)(?=[A-Z])", "_", cls.__name__).lower()
            cls.__tablename__ = name + "s"


# ---------------------------------------------------------------------------
# Reusable column mixins
# ---------------------------------------------------------------------------

class TimestampMixin:
    """
    Adds server-side `created_at` and `updated_at` columns.

    Use this as a mixin alongside Base::

        class Document(TimestampMixin, Base):
            ...
    """

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class IntPKMixin:
    """Adds a standard auto-increment integer primary key column `id`."""

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
