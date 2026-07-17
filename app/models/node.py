"""
app/models/node.py
-------------------
ORM model for a single parsed content unit within a document version.

Design decisions:

TREE STORAGE — Materialized Path pattern
-----------------------------------------
Each node carries a `path` string like "1.3.2" that encodes its full
ancestry.  This was chosen over the two common alternatives:

  • Adjacency List (just `parent_id`):
    Simple to write but requires recursive CTEs for subtree queries.
    SQLite's recursive CTE support is functional but cumbersome, and
    n-level deep queries become harder to read and optimise.

  • Closure Table:
    Maximally flexible for tree queries but adds O(depth²) extra rows
    and a second table — overkill for a document tree of ~hundreds of nodes.

  • Materialized Path (chosen):
    Subtree queries are a single LIKE predicate:
        WHERE path LIKE '1.3.%'
    Ancestor queries are a string split.
    Storage overhead is O(n) with small constant.
    Raw SQL remains readable without CTEs.

We keep `parent_id` as well for the direct adjacency relationship — it
enables SQLAlchemy's `adjacency_list` pattern so the ORM can navigate
parent/child directly without string manipulation.

CONTENT HASHING
---------------
`content_hash` is the SHA-256 of the node's normalised text content.
It is the primitive used by the diff service to detect whether a node
truly changed between versions (as opposed to simply moving on the page).

LOGICAL NODE ID
---------------
`logical_node_id` is a stable cross-version identifier.  It is derived
by the parser from a combination of heading text / section number and is
preserved across versions so the diff service can align corresponding
nodes from v1 and v2 without relying on row IDs.
"""

from __future__ import annotations

import enum
from datetime import datetime
from typing import TYPE_CHECKING, List, Optional

from sqlalchemy import (
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.document import DocumentVersion
    from app.models.selection import SelectionNode


# ---------------------------------------------------------------------------
# Enum — node content types
# ---------------------------------------------------------------------------

class NodeType(str, enum.Enum):
    """
    The type of content a node contains.

    Used to drive rendering decisions in the API response and to allow
    filtered queries (e.g. "give me only heading nodes at level 2").
    """

    HEADING = "heading"          # Section / subsection title
    PARAGRAPH = "paragraph"      # Block of prose text
    TABLE = "table"              # Structured tabular data
    LIST_ITEM = "list_item"      # Item within a bulleted or numbered list
    FIGURE = "figure"            # Image or diagram reference
    OTHER = "other"              # Catch-all for unclassified content


# ---------------------------------------------------------------------------
# Node — one parsed content unit
# ---------------------------------------------------------------------------

class Node(Base):
    """
    Represents a single logical content unit within a parsed document version.

    The tree structure is stored using the Materialized Path pattern (see
    module docstring for rationale).  The `parent_id` foreign key gives
    SQLAlchemy a direct adjacency relationship for ORM navigation; the
    `path` column makes subtree SQL queries efficient without recursion.

    Rows are immutable once created — they are owned by a specific
    `version_id` and are never updated.  A new document version produces
    an entirely new set of Node rows.
    """

    __tablename__ = "nodes"

    # ------------------------------------------------------------------
    # Primary key
    # ------------------------------------------------------------------

    id: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
        autoincrement=True,
        doc="Surrogate primary key (internal row identity).",
    )

    # ------------------------------------------------------------------
    # Version ownership
    # ------------------------------------------------------------------

    version_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("document_versions.id", ondelete="CASCADE"),
        nullable=False,
        doc="FK to the DocumentVersion this node was parsed from.",
    )

    # ------------------------------------------------------------------
    # Cross-version identity
    # ------------------------------------------------------------------

    logical_node_id: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        doc=(
            "A stable, human-readable identifier derived from the node's "
            "heading path (e.g. '3.2.1-contraindications').  Preserved "
            "across versions so the diff service can align corresponding "
            "nodes without relying on surrogate IDs."
        ),
    )

    # ------------------------------------------------------------------
    # Tree structure
    # ------------------------------------------------------------------

    parent_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("nodes.id", ondelete="CASCADE"),
        nullable=True,
        doc=(
            "FK to the parent Node (self-referential).  NULL for root-level "
            "nodes (top-level chapters)."
        ),
    )
    path: Mapped[str] = mapped_column(
        String(1024),
        nullable=False,
        doc=(
            "Materialized path encoding the node's full ancestry, e.g. '1.3.2'. "
            "Enables subtree queries with a LIKE predicate: path LIKE '1.3.%'."
        ),
    )
    sequence_index: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        doc=(
            "0-based position of this node among its siblings.  "
            "Critical for reconstructing document reading order."
        ),
    )

    # ------------------------------------------------------------------
    # Content
    # ------------------------------------------------------------------

    node_type: Mapped[NodeType] = mapped_column(
        Enum(NodeType, name="node_type_enum", native_enum=False),
        nullable=False,
        default=NodeType.PARAGRAPH,
        doc="The type of content this node contains.",
    )
    heading: Mapped[Optional[str]] = mapped_column(
        String(1024),
        nullable=True,
        doc=(
            "Heading / title text.  Populated for HEADING nodes; NULL for "
            "pure content nodes (paragraphs, tables, list items)."
        ),
    )
    level: Mapped[Optional[int]] = mapped_column(
        Integer,
        nullable=True,
        doc=(
            "Heading depth in the document hierarchy "
            "(1 = chapter, 2 = section, 3 = subsection, …).  "
            "NULL for non-heading nodes."
        ),
    )
    body: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
        doc=(
            "Normalised plain-text content of the node.  For TABLE nodes "
            "this is a pipe-delimited representation of the cell values."
        ),
    )
    content_hash: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        doc=(
            "SHA-256 hex digest of the normalised `body` (and `heading` if "
            "present).  The diff service compares hashes instead of full text "
            "to detect changes; identical hash ⟹ content unchanged."
        ),
    )
    page_number: Mapped[Optional[int]] = mapped_column(
        Integer,
        nullable=True,
        doc="PDF page number (1-based) where this node was found.",
    )

    # ------------------------------------------------------------------
    # Relationships
    # ------------------------------------------------------------------

    version: Mapped["DocumentVersion"] = relationship(
        "DocumentVersion",
        back_populates="nodes",
        doc="The document version this node belongs to.",
    )

    # Self-referential adjacency — parent node
    parent: Mapped[Optional["Node"]] = relationship(
        "Node",
        back_populates="children",
        remote_side="Node.id",   # 'remote_side' marks the FK-holding side
        doc="Direct parent node in the document tree.",
    )

    # Self-referential adjacency — child nodes
    children: Mapped[List["Node"]] = relationship(
        "Node",
        back_populates="parent",
        cascade="all, delete-orphan",
        order_by="Node.sequence_index",
        doc="Direct children of this node, ordered by reading sequence.",
    )

    # Many-to-many bridge to selections (via SelectionNode)
    selection_nodes: Mapped[List["SelectionNode"]] = relationship(
        "SelectionNode",
        back_populates="node",
        cascade="all, delete-orphan",
        doc="SelectionNode bridge rows that reference this node.",
    )

    # ------------------------------------------------------------------
    # Table-level constraints and indexes
    # ------------------------------------------------------------------

    __table_args__ = (
        # The most common query pattern: "give me all nodes for version X".
        Index("ix_nodes_version_id", "version_id"),

        # Subtree queries use a LIKE prefix on `path`.  B-tree indexes
        # support leading-wildcard LIKE ('1.3.%') efficiently in SQLite
        # because the pattern starts with a literal prefix.
        Index("ix_nodes_path", "path"),

        # The diff service aligns nodes by (version_id, logical_node_id).
        Index("ix_nodes_version_logical", "version_id", "logical_node_id"),

        # Filtering nodes by type and level is common for heading extraction.
        Index("ix_nodes_type_level", "node_type", "level"),

        # Parent lookup for adjacency navigation.
        Index("ix_nodes_parent_id", "parent_id"),

        # Content hash lookup for diff comparisons.
        Index("ix_nodes_content_hash", "content_hash"),
    )

    def __repr__(self) -> str:
        return (
            f"<Node id={self.id} "
            f"path={self.path!r} "
            f"type={self.node_type.value!r} "
            f"heading={self.heading!r}>"
        )
