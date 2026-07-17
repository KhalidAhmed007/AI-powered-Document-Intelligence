"""
app/schemas/diff.py
--------------------
Pydantic v2 schemas for the version diff endpoint.
"""

from __future__ import annotations

from enum import Enum
from typing import List, Optional

from pydantic import ConfigDict, Field

from app.models.node import NodeType
from app.schemas.common import AppBaseModel


class ChangeType(str, Enum):
    """Classification of a node's change between two versions."""
    UNCHANGED = "unchanged"   # Same logical_node_id, same content_hash
    MODIFIED = "modified"     # Same logical_node_id, different content_hash
    ADDED = "added"           # Present in new version only
    REMOVED = "removed"       # Present in old version only
    MOVED = "moved"           # Same logical_node_id, different parent path


class NodeDiffItem(AppBaseModel):
    """One node's change record in the diff output."""

    model_config = ConfigDict(from_attributes=True, extra="ignore")

    change_type: ChangeType
    logical_node_id: str
    heading: Optional[str] = None
    node_type: NodeType = NodeType.HEADING
    level: Optional[int] = None
    path_old: Optional[str] = Field(None, description="Path in the old version.")
    path_new: Optional[str] = Field(None, description="Path in the new version.")
    hash_old: Optional[str] = Field(None, description="Content hash in old version.")
    hash_new: Optional[str] = Field(None, description="Content hash in new version.")
    node_id_old: Optional[int] = Field(None, description="DB id in old version.")
    node_id_new: Optional[int] = Field(None, description="DB id in new version.")


class DiffSummary(AppBaseModel):
    """Aggregate counts for a quick overview."""

    model_config = ConfigDict(extra="ignore")

    unchanged: int = 0
    modified: int = 0
    added: int = 0
    removed: int = 0
    moved: int = 0
    total_old: int = Field(0, description="Total nodes in old version.")
    total_new: int = Field(0, description="Total nodes in new version.")


class DiffResponse(AppBaseModel):
    """Full response body for GET /diff."""

    model_config = ConfigDict(extra="ignore")

    document_id: int
    old_version_id: int
    new_version_id: int
    old_version_number: int
    new_version_number: int
    summary: DiffSummary
    changes: List[NodeDiffItem]
