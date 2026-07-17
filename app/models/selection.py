"""
app/models/selection.py
------------------------
ORM models for named node selections.

Design decisions:

SELECTION SCOPE
---------------
A Selection is always pinned to a specific DocumentVersion.  This is a
deliberate choice: if the user selects nodes from v2 and then uploads v3,
the selection still references v2 nodes.  The staleness service then
compares v2 nodes against v3 to decide whether any selected content changed.

This is preferable to "floating" selections that auto-update to the latest
version, because:
  1. It preserves the exact context under which QA was generated.
  2. It makes staleness detection semantically clear (we know *what* changed
     relative to *which snapshot* the QA was based on).

ASSOCIATION TABLE (SelectionNode)
----------------------------------
SelectionNode is modelled as a full ORM class rather than a plain
`Table()` object because:
  1. It may need additional columns in future (e.g. `annotation`, `order`).
  2. Having an ORM class makes cascade deletes and relationship navigation
     uniform with the rest of the codebase.
  3. It keeps the cascade policy explicit (deleting a Selection removes its
     SelectionNodes; deleting a Node also removes its SelectionNodes).
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, List

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.document import DocumentVersion
    from app.models.node import Node


# ---------------------------------------------------------------------------
# Selection — a named, user-defined subset of nodes
# ---------------------------------------------------------------------------

class Selection(Base):
    """
    A named, user-defined subset of nodes from a specific document version.

    Selections are the unit of input for QA generation: the user picks which
    nodes are relevant, then asks Gemini to produce test cases for exactly
    that content.

    Selections are immutable once created in terms of their version_id — you
    cannot re-point a selection to a different version.  To work with a newer
    version, the user creates a new selection.
    """

    __tablename__ = "selections"

    # ------------------------------------------------------------------
    # Columns
    # ------------------------------------------------------------------

    id: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
        autoincrement=True,
    )
    version_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("document_versions.id", ondelete="CASCADE"),
        nullable=False,
        doc="FK to the DocumentVersion this selection was created from.",
    )
    name: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        doc="User-supplied name for the selection (e.g. 'Safety Warnings Ch3').",
    )
    description: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        doc="Optional free-text description of what this selection covers.",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
        doc="UTC timestamp when this selection was created.",
    )

    # ------------------------------------------------------------------
    # Relationships
    # ------------------------------------------------------------------

    version: Mapped["DocumentVersion"] = relationship(
        "DocumentVersion",
        back_populates="selections",
        doc="The document version this selection is scoped to.",
    )
    selection_nodes: Mapped[List["SelectionNode"]] = relationship(
        "SelectionNode",
        back_populates="selection",
        cascade="all, delete-orphan",
        doc="Bridge rows linking this selection to its chosen nodes.",
    )

    # ------------------------------------------------------------------
    # Table-level constraints and indexes
    # ------------------------------------------------------------------

    __table_args__ = (
        # Selection names must be unique within a version to prevent
        # user confusion when listing selections for a version.
        UniqueConstraint(
            "version_id",
            "name",
            name="uq_selections_version_name",
        ),
        Index("ix_selections_version_id", "version_id"),
    )

    def __repr__(self) -> str:
        return f"<Selection id={self.id} name={self.name!r} version_id={self.version_id}>"


# ---------------------------------------------------------------------------
# SelectionNode — many-to-many bridge between Selection and Node
# ---------------------------------------------------------------------------

class SelectionNode(Base):
    """
    Association table linking a Selection to the Nodes it contains.

    Modelled as a full ORM class (rather than a plain association table)
    to allow future extension (e.g. per-node annotation text) without
    a schema migration that requires data backfilling.

    Cascade behaviour:
    - Deleting a Selection deletes all its SelectionNode rows (via
      Selection.selection_nodes with cascade="all, delete-orphan").
    - Deleting a Node also deletes its SelectionNode rows (via
      Node.selection_nodes with cascade="all, delete-orphan").
    """

    __tablename__ = "selection_nodes"

    # ------------------------------------------------------------------
    # Columns
    # ------------------------------------------------------------------

    selection_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("selections.id", ondelete="CASCADE"),
        primary_key=True,
        doc="FK to the parent Selection.",
    )
    node_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("nodes.id", ondelete="CASCADE"),
        primary_key=True,
        doc="FK to the selected Node.",
    )

    # ------------------------------------------------------------------
    # Relationships
    # ------------------------------------------------------------------

    selection: Mapped["Selection"] = relationship(
        "Selection",
        back_populates="selection_nodes",
        doc="The Selection this row belongs to.",
    )
    node: Mapped["Node"] = relationship(
        "Node",
        back_populates="selection_nodes",
        doc="The Node that was selected.",
    )

    # ------------------------------------------------------------------
    # Table-level constraints and indexes
    # ------------------------------------------------------------------

    __table_args__ = (
        # Fast lookup of all nodes in a selection.
        Index("ix_selection_nodes_selection_id", "selection_id"),
        # Fast lookup of all selections that contain a given node
        # (used by the staleness service to find affected selections).
        Index("ix_selection_nodes_node_id", "node_id"),
    )

    def __repr__(self) -> str:
        return (
            f"<SelectionNode "
            f"selection_id={self.selection_id} "
            f"node_id={self.node_id}>"
        )
