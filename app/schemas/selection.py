"""
app/schemas/selection.py
-------------------------
Pydantic v2 schemas for the Selection endpoints.
"""

from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from pydantic import ConfigDict, Field, field_validator

from app.schemas.common import AppBaseModel
from app.schemas.node import NodeSummaryRead


class SelectionCreate(AppBaseModel):
    """POST /selection request body."""

    name: str = Field(
        ..., min_length=1, max_length=255, description="Name for the selection."
    )
    version_id: int = Field(..., gt=0, description="DocumentVersion to pin to.")
    node_ids: List[int] = Field(
        ..., min_length=1, description="Node IDs to include."
    )
    description: Optional[str] = Field(None, max_length=2000)

    @field_validator("node_ids")
    @classmethod
    def deduplicate(cls, v: List[int]) -> List[int]:
        seen: set[int] = set()
        unique: list[int] = []
        for nid in v:
            if nid not in seen:
                seen.add(nid)
                unique.append(nid)
        return unique


class SelectionNodeRead(AppBaseModel):
    """Compact node info inside a selection response."""

    model_config = ConfigDict(from_attributes=True, extra="ignore")

    id: int
    version_id: int
    logical_node_id: str
    heading: Optional[str] = None
    path: str
    content_hash: str


class SelectionRead(AppBaseModel):
    """GET /selection/{id} response."""

    model_config = ConfigDict(from_attributes=True, extra="ignore")

    id: int
    name: str
    version_id: int
    description: Optional[str] = None
    created_at: datetime
    nodes: List[SelectionNodeRead] = Field(default_factory=list)
