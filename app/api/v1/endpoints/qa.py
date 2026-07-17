"""
app/api/v1/endpoints/qa.py
----------------------------
QA generation and staleness endpoints.

POST /generate — accepts a selection_id, calls Gemini, stores results in MongoDB.
GET /generate/{selection_id} — retrieves generated QA and performs staleness checking.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, status

from app.api.deps import DbSession
from app.db.mongodb import MongoDb
from app.schemas.qa import QAGenerateRequest, QAGenerationRead, QACombinedResponse
from app.services.gemini_service import GeminiService
from app.services.staleness_service import StalenessService

router = APIRouter()


@router.post(
    "/generate",
    response_model=QAGenerationRead,
    status_code=status.HTTP_201_CREATED,
    summary="Generate QA test cases from a selection",
    responses={
        400: {"description": "Selection not found or has no nodes."},
    },
)
def generate_qa(
    body: QAGenerateRequest, db: DbSession, mongo_db: MongoDb
) -> QAGenerationRead:
    """
    POST /api/v1/generate

    Reconstructs text from the selection's nodes, calls Gemini,
    validates and stores 3-5 QA test cases in MongoDB.
    """
    service = GeminiService(db, mongo_db)

    try:
        gen_data = service.generate(body.selection_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        )

    return QAGenerationRead.model_validate(gen_data)


@router.get(
    "/generate/{selection_id}",
    response_model=QACombinedResponse,
    summary="Retrieve generated QA and check staleness status",
    responses={
        400: {"description": "Selection not found or bad parameter."},
        404: {"description": "No QA generation found for selection."},
    },
)
def get_qa(
    selection_id: int, db: DbSession, mongo_db: MongoDb
) -> QACombinedResponse:
    """
    GET /api/v1/generate/{selection_id}

    Retrieves the generated test cases and checks if they are stale
    compared to the latest version of the document.
    """
    service = StalenessService(db, mongo_db)

    try:
        result = service.check_staleness(selection_id)
    except ValueError as exc:
        msg = str(exc)
        if "No QA generation" in msg:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=msg,
            )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=msg,
        )

    return QACombinedResponse.model_validate(result)
