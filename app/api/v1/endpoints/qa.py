"""
app/api/v1/endpoints/qa.py
----------------------------
QA generation endpoint with MongoDB storage.

POST /generate — accepts a selection_id, calls Gemini, stores results in MongoDB.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, status

from app.api.deps import DbSession
from app.db.mongodb import MongoDb
from app.schemas.qa import QAGenerateRequest, QAGenerationRead
from app.services.gemini_service import GeminiService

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
