"""
app/schemas/node.py
--------------------
Pydantic v2 schemas for the node tree endpoints.

Schema hierarchy
----------------
NodeSummaryRead
    Compact representation used in list responses (sections, search hits).
    Contains id, heading, level, type, path, hash, child_count.
    child_count is a computed integer — zero by default; the service
    populates it via a LEFT JOIN or GROUP BY count.

NodeDetailRead
    Full representation returned by GET /node/{id}.
    Adds body, parent_id, version_id, and a children list
    (each child is a NodeSummaryRead, child_count populated via a
    second query in the service).

NodeSearchResult
    Search hit shape.  Adds body_snippet (≤160 chars around the first
    match) and match_in ("heading" | "body" | "both").

NodeListResponse / NodeSearchResponse
    Typed pagination wrappers extending the generic PaginatedResponse.
    Having concrete aliases means the OpenAPI schema is named and fully
    typed instead of showing a raw Generic.
"""

from __future__ import annotations

from typing import List, Literal, Optional

from pydantic import ConfigDict, Field

from app.models.node import NodeType
from app.schemas.common import AppBaseModel, PaginatedResponse


# ---------------------------------------------------------------------------
# Node summary — used in list/search/children arrays
# ---------------------------------------------------------------------------

class NodeSummaryRead(AppBaseModel):
    """
    A single node in compact form.

    Used wherever we return a list of nodes:
      - GET /sections  (root headings)
      - children array inside NodeDetailRead
      - GET /search    (search hits)

    ``child_count`` is always populated by the service layer; never
    derived from the ORM relationship (which would cause N+1 queries).
    """

    model_config = ConfigDict(from_attributes=True, extra="ignore")

    id: int = Field(..., description="Surrogate database primary key.")
    version_id: int = Field(..., description="Owning document version ID.")
    logical_node_id: str = Field(
        ..., description="Stable cross-version identifier (slug-based)."
    )
    node_type: NodeType = Field(..., description="Content type of this node.")
    heading: Optional[str] = Field(None, description="Heading text for HEADING nodes.")
    level: Optional[int] = Field(None, description="Heading depth (1=H1, 2=H2, …).")
    path: str = Field(..., description="Materialized path (e.g. '1.3.2').")
    content_hash: str = Field(..., description="SHA-256 of normalised content.")
    page_number: Optional[int] = Field(None, description="1-based source PDF page.")
    sequence_index: int = Field(..., description="0-based position among siblings.")
    child_count: int = Field(
        0,
        ge=0,
        description="Number of direct child nodes. Computed by the service layer.",
    )


# ---------------------------------------------------------------------------
# Node detail — returned by GET /node/{id}
# ---------------------------------------------------------------------------

class NodeDetailRead(AppBaseModel):
    """
    Full node representation returned by GET /node/{id}.

    Adds ``body``, ``parent_id``, and a ``children`` list.
    Each child is a NodeSummaryRead (with child_count populated).
    """

    model_config = ConfigDict(from_attributes=True, extra="ignore")

    id: int
    version_id: int
    logical_node_id: str
    node_type: NodeType
    heading: Optional[str] = None
    body: Optional[str] = Field(
        None,
        description=(
            "Full plain-text content of this node.  "
            "For TABLE nodes: pipe-delimited cell values."
        ),
    )
    level: Optional[int] = None
    path: str
    content_hash: str = Field(..., description="SHA-256 of heading + body.")
    page_number: Optional[int] = None
    sequence_index: int
    parent_id: Optional[int] = Field(
        None, description="Primary key of the parent node, or null for roots."
    )
    children: List[NodeSummaryRead] = Field(
        default_factory=list,
        description="Direct child nodes, ordered by sequence_index.",
    )


# ---------------------------------------------------------------------------
# Search result — returned by GET /search
# ---------------------------------------------------------------------------

class NodeSearchResult(AppBaseModel):
    """
    A single search hit returned by GET /search.

    Extends NodeSummaryRead with:
      - ``body_snippet``: up to 160 chars of body text around the first
        occurrence of the search query.  None when the match was only in
        the heading.
      - ``match_in``: which field(s) matched the query.
    """

    model_config = ConfigDict(from_attributes=True, extra="ignore")

    id: int
    version_id: int
    logical_node_id: str
    node_type: NodeType
    heading: Optional[str] = None
    body_snippet: Optional[str] = Field(
        None,
        description=(
            "≤160-char excerpt of body text surrounding the first match. "
            "Null when the query matched only in the heading."
        ),
    )
    level: Optional[int] = None
    path: str
    content_hash: str
    page_number: Optional[int] = None
    match_in: Literal["heading", "body", "both"] = Field(
        ...,
        description="Which field(s) contain the search query.",
    )


# ---------------------------------------------------------------------------
# Paginated response aliases
# ---------------------------------------------------------------------------

class NodeListResponse(PaginatedResponse[NodeSummaryRead]):
    """
    Paginated list of NodeSummaryRead items.

    Used by GET /sections.  Having a named alias produces a clean
    OpenAPI schema name instead of a raw Generic[NodeSummaryRead].
    """


class NodeSearchResponse(PaginatedResponse[NodeSearchResult]):
    """
    Paginated list of NodeSearchResult items.

    Used by GET /search.
    """
