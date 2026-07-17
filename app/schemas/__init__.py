"""
app/schemas/__init__.py
------------------------
Re-exports all Pydantic schema classes as they are implemented.

Pydantic schemas are strictly separate from SQLAlchemy models:
- ORM models define the *storage* shape (tables, columns, relationships).
- Schemas define the *transport* shape (API request/response bodies).

Add each new schema class here as its module is created.
"""

# Phase 2 — Document schemas
# from app.schemas.document import (
#     DocumentCreate, DocumentRead,
#     DocumentVersionCreate, DocumentVersionRead,
# )

# Phase 2 — Node schemas
# from app.schemas.node import NodeRead, NodeTree

# Phase 3 — Diff schemas
# from app.schemas.diff import DiffSummary, DiffDetail

# Phase 4 — Selection schemas
from app.schemas.selection import SelectionCreate, SelectionRead  # noqa: F401

# Phase 5 — QA schemas
from app.schemas.qa import QAGenerateRequest, QATestCaseRead  # noqa: F401

__all__: list[str] = [
    "SelectionCreate",
    "SelectionRead",
    "QAGenerateRequest",
    "QATestCaseRead",
]
