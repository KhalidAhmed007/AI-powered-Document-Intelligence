"""
app/schemas/document.py
------------------------
Pydantic v2 schemas for document and version request/response bodies.

Schema vs ORM separation
-------------------------
These schemas define the *transport shape* — what the API accepts and
returns over HTTP.  They are deliberately independent of the SQLAlchemy
ORM models so that:

  • Internal DB changes don't break the public API contract.
  • Response fields can be added/removed without touching the DB schema.
  • Extra fields the client sends are rejected (extra="forbid" on base).

from_attributes=True (on AppBaseModel) allows Pydantic to construct
these schemas directly from SQLAlchemy ORM instances, which is how the
service layer hands results to the controller.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from pydantic import Field

from app.models.document import ParseStatus
from app.schemas.common import AppBaseModel


# ---------------------------------------------------------------------------
# Ingest request
# ---------------------------------------------------------------------------

class IngestRequest(AppBaseModel):
    """
    Optional metadata that can accompany a PDF upload.

    The PDF itself is transmitted as a multipart file upload, not in this
    JSON body.  This schema carries the supplementary fields.

    If `document_name` is omitted the server falls back to the uploaded
    filename (without extension).
    """

    model_config = AppBaseModel.model_config.copy()
    # Allow the client to omit every field — they are all optional.
    model_config["extra"] = "ignore"

    document_name: Optional[str] = Field(
        default=None,
        max_length=255,
        description=(
            "Human-readable name for the document "
            "(e.g. 'CT200 Operator Manual v2.1'). "
            "Defaults to the uploaded filename if omitted."
        ),
    )


# ---------------------------------------------------------------------------
# Response schemas
# ---------------------------------------------------------------------------

class DocumentRead(AppBaseModel):
    """A single Document record as returned by the API."""

    id: int = Field(..., description="Surrogate primary key.")
    name: str = Field(..., description="Human-readable document name.")
    created_at: datetime = Field(..., description="UTC creation timestamp.")


class DocumentVersionRead(AppBaseModel):
    """A single DocumentVersion record as returned by the API."""

    id: int = Field(..., description="Surrogate primary key of the version.")
    document_id: int = Field(..., description="FK to the parent document.")
    version_number: int = Field(..., description="1-based monotonic version counter.")
    source_filename: Optional[str] = Field(
        None, description="Original uploaded filename."
    )
    sha256_hash: Optional[str] = Field(
        None, description="SHA-256 of the raw PDF bytes."
    )
    parse_status: ParseStatus = Field(
        ..., description="Current parse pipeline state."
    )
    error_message: Optional[str] = Field(
        None, description="Error detail when parse_status=failed."
    )
    created_at: datetime = Field(..., description="UTC creation timestamp.")


# ---------------------------------------------------------------------------
# Ingest response
# ---------------------------------------------------------------------------

class IngestResponse(AppBaseModel):
    """
    Response body returned by POST /ingest.

    Returned synchronously after parsing completes.  All fields are always
    present — the controller sets total_nodes=0 and parse_status=failed
    if parsing fails, rather than raising an HTTP 500.
    """

    model_config = AppBaseModel.model_config.copy()
    model_config["extra"] = "ignore"

    document_id: int = Field(
        ...,
        description="ID of the Document record (stable across versions).",
    )
    version_id: int = Field(
        ...,
        description="ID of the newly created DocumentVersion.",
    )
    version_number: int = Field(
        ...,
        description="Monotonically increasing version counter for this document.",
    )
    document_name: str = Field(
        ...,
        description="Name of the document (as stored).",
    )
    parse_status: ParseStatus = Field(
        ...,
        description="Final parse pipeline state after this request.",
    )
    total_nodes: int = Field(
        ...,
        ge=0,
        description="Number of Node rows created for this version.",
    )
    processing_time_ms: float = Field(
        ...,
        ge=0,
        description="Wall-clock time in milliseconds from upload receipt to parse completion.",
    )
    error_message: Optional[str] = Field(
        None,
        description="Human-readable error description when parse_status=failed.",
    )


# ---------------------------------------------------------------------------
# Duplicate upload error detail
# ---------------------------------------------------------------------------

class DuplicateVersionDetail(AppBaseModel):
    """
    Returned inside the error body when the same PDF is uploaded twice.

    Exposes the existing version so the client can reference it without
    a separate lookup.
    """

    model_config = AppBaseModel.model_config.copy()
    model_config["extra"] = "ignore"

    existing_version_id: int
    existing_version_number: int
    sha256_hash: str
