"""
app/schemas/common.py
----------------------
Shared Pydantic primitives reused across multiple schema modules.

Keeping common response wrappers and pagination types here prevents
duplication and ensures a consistent API response envelope.
"""

from __future__ import annotations

from typing import Generic, List, Optional, TypeVar

from pydantic import BaseModel, ConfigDict, Field

# ---------------------------------------------------------------------------
# Base configuration applied to all project schemas
# ---------------------------------------------------------------------------

class AppBaseModel(BaseModel):
    """
    Project-wide Pydantic base model.

    All schema classes should inherit from this instead of `BaseModel`
    directly.  This gives us a single place to change global behaviour
    (e.g. turning on model_config options) without touching every schema.
    """

    model_config = ConfigDict(
        # Allow ORM objects to be passed directly (replaces orm_mode=True).
        from_attributes=True,
        # Strip leading/trailing whitespace from string fields automatically.
        str_strip_whitespace=True,
        # Populate fields by alias as well as by field name.
        populate_by_name=True,
        # Reject extra fields in requests (prevents silent data loss).
        extra="forbid",
    )


# ---------------------------------------------------------------------------
# Generic paginated response envelope
# ---------------------------------------------------------------------------

T = TypeVar("T")


class PaginatedResponse(AppBaseModel, Generic[T]):
    """
    Standard envelope for paginated list endpoints.

    Example response::

        {
            "items": [...],
            "total": 42,
            "page": 1,
            "page_size": 20,
            "has_next": true
        }
    """

    model_config = ConfigDict(from_attributes=True, extra="ignore")

    items: List[T]
    total: int = Field(..., description="Total number of matching records.")
    page: int = Field(1, ge=1, description="Current page number (1-indexed).")
    page_size: int = Field(20, ge=1, le=200, description="Items per page.")
    has_next: bool = Field(..., description="Whether a next page exists.")


# ---------------------------------------------------------------------------
# Standard error response body
# ---------------------------------------------------------------------------

class ErrorDetail(AppBaseModel):
    """Single field-level error detail."""

    model_config = ConfigDict(extra="ignore")

    loc: Optional[List[str]] = Field(None, description="Field location.")
    msg: str = Field(..., description="Human-readable error message.")
    type: str = Field(..., description="Error type code.")


class ErrorResponse(AppBaseModel):
    """
    Standard error response body returned by the global exception handler.

    Keeps all error responses consistent across the API.
    """

    model_config = ConfigDict(extra="ignore")

    detail: str = Field(..., description="High-level error description.")
    errors: Optional[List[ErrorDetail]] = Field(
        None, description="Per-field validation errors, if applicable."
    )
