"""
app/models/__init__.py
-----------------------
Re-exports all ORM model classes as they are implemented.

This file doubles as the model registry: importing `app.models` gives you
access to every model without knowing which sub-module they live in.
It also ensures all models are registered with Base.metadata before any
create_all() / Alembic command runs.

IMPORTANT: Import order matters — parent tables must be imported before
child tables so SQLAlchemy's metadata resolves FK references correctly.
"""

# ── Phase 2 — Documents, Versions, Nodes ────────────────────────────────────
from app.models.document import Document, DocumentVersion, ParseStatus  # noqa: F401
from app.models.node import Node, NodeType                              # noqa: F401

# ── Phase 4 — Selections ────────────────────────────────────────────────────
from app.models.selection import Selection, SelectionNode               # noqa: F401

# ── Phase 3 — Diffs (uncomment when implemented) ────────────────────────────
# from app.models.diff import NodeDiff

# ── Phase 5 — QA (uncomment when implemented) ───────────────────────────────
# from app.models.qa import QATestCase, QATestCaseItem

__all__ = [
    # document
    "Document",
    "DocumentVersion",
    "ParseStatus",
    # node
    "Node",
    "NodeType",
    # selection
    "Selection",
    "SelectionNode",
]
