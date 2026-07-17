"""
app/db/init_db.py
-----------------
Database initialisation utility.

Responsibilities:
1. Import all ORM models so SQLAlchemy's metadata is fully populated.
2. Call Base.metadata.create_all() to materialise the schema.

This module is called from the FastAPI lifespan handler on startup.
It is also safe to call as a one-off CLI script::

    python -m app.db.init_db

IMPORTANT: Every new model module MUST be imported here — even if unused
directly — so that Alembic can discover the table definitions during
`alembic revision --autogenerate`.
"""

from __future__ import annotations

import logging

from app.db.base import Base
from app.db.session import engine

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Model imports — keep these in dependency order (parent tables first).
# As new models are added throughout the project, add their import here.
# ---------------------------------------------------------------------------

# ── Phase 2 — Documents, Versions, Nodes ────────────────────────────────────
from app.models.document import Document, DocumentVersion, ParseStatus  # noqa: F401
from app.models.node import Node, NodeType                              # noqa: F401

# ── Phase 4 — Selections ────────────────────────────────────────────────────
from app.models.selection import Selection, SelectionNode               # noqa: F401

# ── Phase 3 — Diffs (uncomment when implemented) ────────────────────────────
# from app.models.diff import NodeDiff

# ── Phase 5 — QA (uncomment when implemented) ───────────────────────────────
# from app.models.qa import QATestCase, QATestCaseItem


def init_db() -> None:
    """
    Create all tables that are registered with Base.metadata.

    When using Alembic for migrations this function should only be called
    in development / test environments.  In production, run::

        alembic upgrade head

    to apply migrations instead.
    """
    logger.info("Initialising database schema…")
    Base.metadata.create_all(bind=engine)
    logger.info("Database schema ready.")


if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO, stream=sys.stdout)
    init_db()
