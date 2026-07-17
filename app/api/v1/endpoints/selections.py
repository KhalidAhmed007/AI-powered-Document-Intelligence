"""
app/api/v1/endpoints/selections.py
------------------------------------
Selection endpoints — create and retrieve named node selections.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, status

from app.api.deps import DbSession
from app.schemas.selection import SelectionCreate, SelectionNodeRead, SelectionRead
from app.services.selection_service import SelectionService

router = APIRouter()


@router.post(
    "/selection",
    response_model=SelectionRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create a named selection",
)
def create_selection(body: SelectionCreate, db: DbSession) -> SelectionRead:
    """
    POST /api/v1/selection

    Pins the selection to the exact version_id provided.
    Validates node ownership, prevents duplicate names per version.
    """
    service = SelectionService(db)
    try:
        sel = service.create_selection(
            name=body.name,
            version_id=body.version_id,
            node_ids=body.node_ids,
            description=body.description,
        )
    except ValueError as exc:
        code = (
            status.HTTP_409_CONFLICT
            if "already exists" in str(exc)
            else status.HTTP_400_BAD_REQUEST
        )
        raise HTTPException(status_code=code, detail=str(exc))

    # Build response with resolved nodes
    nodes = [
        SelectionNodeRead.model_validate(sn.node)
        for sn in sel.selection_nodes
    ]
    return SelectionRead(
        id=sel.id,
        name=sel.name,
        version_id=sel.version_id,
        description=sel.description,
        created_at=sel.created_at,
        nodes=nodes,
    )


@router.get(
    "/selection/{selection_id}",
    response_model=SelectionRead,
    summary="Get a selection by ID",
    responses={404: {"description": "Selection not found."}},
)
def get_selection(selection_id: int, db: DbSession) -> SelectionRead:
    """
    GET /api/v1/selection/{selection_id}

    Returns the selection with all its resolved node snapshots.
    """
    service = SelectionService(db)
    sel = service.get_selection(selection_id)

    if sel is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Selection {selection_id} not found.",
        )

    nodes = [
        SelectionNodeRead.model_validate(sn.node)
        for sn in sel.selection_nodes
    ]
    return SelectionRead(
        id=sel.id,
        name=sel.name,
        version_id=sel.version_id,
        description=sel.description,
        created_at=sel.created_at,
        nodes=nodes,
    )
