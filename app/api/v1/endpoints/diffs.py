"""
app/api/v1/endpoints/diffs.py
-------------------------------
Version diff endpoint.  Controller is thin — delegates to DiffService.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Query, status

from app.api.deps import DbSession
from app.schemas.diff import DiffResponse
from app.services.diff_service import DiffService

logger = logging.getLogger(__name__)

router = APIRouter()


@router.get(
    "/diff",
    response_model=DiffResponse,
    summary="Compare two document versions",
    description=(
        "Returns a structural diff between two versions of the same document. "
        "Each node is classified as unchanged, modified, added, removed, or moved."
    ),
    responses={
        400: {"description": "Invalid version IDs or versions from different documents."},
        404: {"description": "One or both versions not found."},
    },
)
def get_diff(
    db: DbSession,
    old_version_id: int = Query(..., gt=0, description="Baseline version ID."),
    new_version_id: int = Query(..., gt=0, description="Newer version ID."),
    include_non_headings: bool = Query(
        False,
        description="Include paragraph/table nodes (noisy; heading-only by default).",
    ),
) -> DiffResponse:
    """GET /api/v1/diff?old_version_id=1&new_version_id=2"""
    try:
        return DiffService(db).diff(
            old_version_id=old_version_id,
            new_version_id=new_version_id,
            include_non_headings=include_non_headings,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
