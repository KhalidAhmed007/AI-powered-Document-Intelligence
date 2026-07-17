"""
app/api/v1/endpoints/documents.py
-----------------------------------
Document ingestion endpoint.

Controller responsibilities (and only these):
  1. Parse the incoming HTTP request (file + optional form fields).
  2. Validate the file type and size.
  3. Delegate all business logic to IngestionService.
  4. Map the service result to the appropriate HTTP response.

The controller contains no SQL, no file I/O, no parsing logic.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Form, HTTPException, UploadFile, status

from app.api.deps import AppSettings, DbSession
from app.models.document import ParseStatus
from app.schemas.document import DuplicateVersionDetail, IngestResponse
from app.services.ingestion_service import IngestionError, IngestionService

logger = logging.getLogger(__name__)

router = APIRouter()

# ---------------------------------------------------------------------------
# Allowed MIME types
# ---------------------------------------------------------------------------

_ALLOWED_CONTENT_TYPES = frozenset({
    "application/pdf",
    "application/x-pdf",
    "binary/octet-stream",  # some clients send this for PDFs
})


# ---------------------------------------------------------------------------
# POST /ingest
# ---------------------------------------------------------------------------

@router.post(
    "/ingest",
    response_model=IngestResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Ingest a PDF document",
    description=(
        "Upload a PDF file to parse and store. "
        "The server extracts the document hierarchy, stores all nodes, "
        "and returns the ingestion result synchronously. "
        "Re-uploading the same PDF (by SHA-256) returns the existing version."
    ),
    responses={
        201: {"description": "Successfully ingested (or identified duplicate)."},
        409: {"description": "Duplicate PDF already stored."},
        413: {"description": "File exceeds maximum upload size."},
        415: {"description": "File is not a PDF."},
        422: {"description": "PDF parsing failed."},
        500: {"description": "Unexpected server error."},
    },
)
async def ingest_document(
    db: DbSession,
    app_settings: AppSettings,
    file: UploadFile,
    document_name: str | None = Form(
        default=None,
        max_length=255,
        description=(
            "Optional document name. "
            "Defaults to the uploaded filename (without extension)."
        ),
    ),
) -> IngestResponse:
    """
    POST /ingest

    Accepts a multipart/form-data request with:
      - `file`          — the PDF binary (required)
      - `document_name` — optional name override (form field)

    Returns an IngestResponse with document_id, version, total_nodes,
    and processing_time_ms.  Parse failures return HTTP 422 with the
    error detail, rather than HTTP 500, so the client knows the request
    was valid but the content was unparseable.
    """
    # -- Validate content type --------------------------------------------
    # UploadFile.content_type may be None or inaccurate; we check it as a
    # soft hint only. The parser will raise a clear error on a non-PDF binary.
    content_type = (file.content_type or "").lower()
    if content_type and content_type not in _ALLOWED_CONTENT_TYPES:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=f"Unsupported file type: {content_type!r}. Only PDF files are accepted.",
        )

    # -- Read file bytes --------------------------------------------------
    file_bytes = await file.read()

    # -- Validate file size -----------------------------------------------
    if len(file_bytes) == 0:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Uploaded file is empty.",
        )

    if len(file_bytes) > app_settings.MAX_UPLOAD_SIZE_BYTES:
        limit_mb = app_settings.MAX_UPLOAD_SIZE_BYTES / (1024 * 1024)
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"File size exceeds the {limit_mb:.0f} MB limit.",
        )

    logger.info(
        "Ingest request: filename=%r size=%d bytes name_override=%r",
        file.filename,
        len(file_bytes),
        document_name,
    )

    # -- Delegate to service ----------------------------------------------
    service = IngestionService(db)

    try:
        result = service.ingest(
            file_bytes=file_bytes,
            original_filename=file.filename or "upload.pdf",
            document_name=document_name,
        )
    except IngestionError as exc:
        # Pre-parse error (e.g. disk write failure) — HTTP 500
        logger.exception("IngestionError: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        )

    # -- Map result to HTTP response --------------------------------------

    # Duplicate upload → 409 Conflict
    if result.is_duplicate:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "message": "This PDF has already been ingested.",
                "existing_version_id": result.existing_version_id,
                "existing_version_number": result.version_number,
                "sha256_hash": None,  # do not expose hash in 409 body
            },
        )

    # Parse failure → 422 Unprocessable (not 500 — the request was valid)
    if result.parse_status == ParseStatus.FAILED:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "message": "PDF parsing failed.",
                "document_id": result.document_id,
                "version_id": result.version_id,
                "error": result.error_message,
            },
        )

    # Success → 201 Created
    return IngestResponse(
        document_id=result.document_id,
        version_id=result.version_id,
        version_number=result.version_number,
        document_name=result.document_name,
        parse_status=result.parse_status,
        total_nodes=result.total_nodes,
        processing_time_ms=result.processing_time_ms,
        error_message=result.error_message,
    )
