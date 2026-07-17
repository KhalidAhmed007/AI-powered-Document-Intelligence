"""
app/schemas/qa.py
------------------
Pydantic v2 schemas for POST /generate and its response.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import List, Optional

from pydantic import ConfigDict, Field, field_validator

from app.schemas.common import AppBaseModel


class QAGenerateRequest(AppBaseModel):
    """POST /generate request body."""

    selection_id: int = Field(..., gt=0, description="Selection to generate QA for.")


class QATestCaseRead(AppBaseModel):
    """A single test case in the response."""

    model_config = ConfigDict(from_attributes=True, extra="ignore")

    test_id: str = Field(..., description="e.g. TC-001")
    title: str
    objective: str
    steps: List[str] = Field(default_factory=list)
    expected_result: str
    severity: Optional[str] = None

    @field_validator("steps", mode="before")
    @classmethod
    def _parse_steps(cls, v: object) -> list[str]:
        """Accept both a list and a JSON-encoded string (from the DB)."""
        if isinstance(v, str):
            try:
                return json.loads(v)
            except (json.JSONDecodeError, TypeError):
                return [v]
        if isinstance(v, list):
            return v
        return [str(v)]


class QAGenerationRead(AppBaseModel):
    """POST /generate response."""

    model_config = ConfigDict(from_attributes=True, extra="ignore")

    id: str
    selection_id: int
    model_name: str
    retries: int = 0
    status: str
    error_message: Optional[str] = None
    latency_ms: Optional[int] = None
    created_at: datetime
    test_cases: List[QATestCaseRead] = Field(default_factory=list)


from enum import Enum


class StalenessStatus(str, Enum):
    CURRENT = "CURRENT"
    STALE = "STALE"


class DiffSummary(AppBaseModel):
    modified: int = 0
    removed: int = 0
    moved: int = 0


class QACombinedResponse(AppBaseModel):
    """GET /generate response combining staleness status and generation metadata."""
    status: StalenessStatus
    reason: Optional[str] = None
    diff_summary: Optional[DiffSummary] = None
    generation: QAGenerationRead
