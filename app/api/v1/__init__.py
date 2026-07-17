"""
app/api/v1/__init__.py
-----------------------
v1 API router.

All v1 endpoint routers are registered here.  Routes are grouped by
resource and included with a descriptive tag so they appear cleanly
in the OpenAPI UI.

As new endpoint modules are implemented in later phases, uncomment
the corresponding import and include_router call.
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter()

# ---------------------------------------------------------------------------
# Phase 2 — Document ingestion and node tree
# ---------------------------------------------------------------------------
from app.api.v1.endpoints import documents, nodes
router.include_router(documents.router, prefix="", tags=["Documents"])
router.include_router(nodes.router, prefix="", tags=["Nodes"])

# ---------------------------------------------------------------------------
# Phase 3 — Version diffing
# ---------------------------------------------------------------------------
from app.api.v1.endpoints import diffs
router.include_router(diffs.router, prefix="", tags=["Diffs"])

# ---------------------------------------------------------------------------
# Phase 4 — Selections
# ---------------------------------------------------------------------------
from app.api.v1.endpoints import selections
router.include_router(selections.router, prefix="", tags=["Selections"])

# ---------------------------------------------------------------------------
# Phase 5 — QA generation and staleness
# ---------------------------------------------------------------------------
from app.api.v1.endpoints import qa
router.include_router(qa.router, prefix="", tags=["QA"])
