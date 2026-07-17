"""
app/api/v1/endpoints/nodes.py
-------------------------------
Node tree read endpoints.

Controller responsibilities (exactly these, nothing more):
  1. Parse and validate query parameters.
  2. Guard against bad inputs (empty search query, unknown version).
  3. Call NodeService.
  4. Wrap the result in the correct response schema.

No SQL.  No business logic.  No schema construction.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Query, status

from app.api.deps import AppSettings, DbSession
from app.schemas.node import NodeDetailRead, NodeListResponse, NodeSearchResponse
from app.services.node_service import NodeService

logger = logging.getLogger(__name__)

router = APIRouter()

# ---------------------------------------------------------------------------
# Shared pagination query parameters
# ---------------------------------------------------------------------------

_DEFAULT_PAGE_SIZE = 20
_MAX_PAGE_SIZE = 200


# ---------------------------------------------------------------------------
# GET /sections
# ---------------------------------------------------------------------------

@router.get(
    "/sections",
    response_model=NodeListResponse,
    summary="List top-level document sections",
    description=(
        "Returns all root-level HEADING nodes for a document version, "
        "ordered by reading sequence.  These are the H1-level chapters. "
        "Each item includes ``child_count`` for tree navigation."
    ),
)
def get_sections(
    db: DbSession,
    version_id: int = Query(
        ...,
        gt=0,
        description="ID of the DocumentVersion to list sections for.",
    ),
    page: int = Query(1, ge=1, description="Page number (1-indexed)."),
    page_size: int = Query(
        _DEFAULT_PAGE_SIZE,
        ge=1,
        le=_MAX_PAGE_SIZE,
        description="Items per page.",
    ),
) -> NodeListResponse:
    """
    GET /api/v1/sections?version_id={id}&page={n}&page_size={n}

    Returns top-level headings (parent_id IS NULL, node_type=heading)
    for the given document version, with child_count populated.
    """
    service = NodeService(db)
    items, total = service.get_sections(
        version_id=version_id,
        page=page,
        page_size=page_size,
    )

    if not items and total == 0:
        # Distinguish "version has no nodes yet" from "version not found".
        # A 404 here would be misleading (the version may exist but still
        # be processing).  Return an empty page instead.
        logger.debug("No sections found for version_id=%d", version_id)

    return NodeListResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        has_next=(page * page_size) < total,
    )


# ---------------------------------------------------------------------------
# GET /node/{id}
# ---------------------------------------------------------------------------

@router.get(
    "/node/{node_id}",
    response_model=NodeDetailRead,
    summary="Get a single node with its direct children",
    description=(
        "Returns full detail for one node: heading, body, content_hash, "
        "and a list of its direct child nodes (each with child_count). "
        "Does NOT return the full subtree — traverse via child IDs."
    ),
    responses={
        404: {"description": "Node not found."},
    },
)
def get_node(
    db: DbSession,
    node_id: int,
) -> NodeDetailRead:
    """
    GET /api/v1/node/{node_id}

    Returns: heading, body, children (direct), content_hash, path, level.
    Uses selectinload for children — exactly 2 SQL queries, never N+1.
    """
    service = NodeService(db)
    result = service.get_node_by_id(node_id)

    if result is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Node {node_id} not found.",
        )

    return result


# ---------------------------------------------------------------------------
# GET /search
# ---------------------------------------------------------------------------

@router.get(
    "/search",
    response_model=NodeSearchResponse,
    summary="Search document nodes by heading and body text",
    description=(
        "Partial-match (ILIKE) search across heading and body fields "
        "within a document version.  Returns paginated NodeSearchResult "
        "items with a body_snippet (context excerpt) and match_in field "
        "indicating where the query was found."
    ),
    responses={
        400: {"description": "Query string is empty or too short."},
    },
)
def search_nodes(
    db: DbSession,
    version_id: int = Query(
        ...,
        gt=0,
        description="Scope the search to this DocumentVersion.",
    ),
    q: str = Query(
        ...,
        min_length=2,
        max_length=200,
        description=(
            "Search term.  Partial matches are supported "
            "(e.g. 'contra' matches 'contraindication')."
        ),
    ),
    page: int = Query(1, ge=1, description="Page number (1-indexed)."),
    page_size: int = Query(
        _DEFAULT_PAGE_SIZE,
        ge=1,
        le=_MAX_PAGE_SIZE,
        description="Items per page.",
    ),
) -> NodeSearchResponse:
    """
    GET /api/v1/search?version_id={id}&q={term}&page={n}&page_size={n}

    Heading matches are sorted before body-only matches.
    Within the same match type, results are sorted by page_number
    (document reading order).
    """
    service = NodeService(db)
    items, total = service.search_nodes(
        version_id=version_id,
        query=q.strip(),
        page=page,
        page_size=page_size,
    )

    return NodeSearchResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        has_next=(page * page_size) < total,
    )
