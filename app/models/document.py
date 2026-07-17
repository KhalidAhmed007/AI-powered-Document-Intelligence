"""
app/models/document.py
-----------------------
ORM models for the top-level document and its versions.

Design decisions:
- `Document` is the logical entity (e.g. "CT200 Manual").  It never
  stores file content — it is just a named container for versions.
- `DocumentVersion` is the immutable record of one uploaded PDF.
  Once created, its rows are never mutated; new uploads create new rows.
  This is the append-only versioning strategy described in the architecture.
- `sha256_hash` on DocumentVersion allows duplicate-upload detection
  before any parsing work begins.
- `parse_status` tracks the asynchronous parsing pipeline state so the
  API can report progress without polling the node table.
"""

from __future__ import annotations

import enum
from datetime import datetime
from typing import TYPE_CHECKING, List

from sqlalchemy import (
    DateTime,
    Enum,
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
    # Avoid circular imports at runtime; used only for type-checker resolution.
    from app.models.node import Node
    from app.models.selection import Selection


# ---------------------------------------------------------------------------
# Enum — parse pipeline states
# ---------------------------------------------------------------------------

class ParseStatus(str, enum.Enum):
    """
    Lifecycle states of the asynchronous PDF parsing pipeline.

    Using a Python enum (rather than a raw string column) gives us:
    - Typo safety at call sites.
    - A single source of truth for valid values.
    - Automatic OpenAPI documentation when used in Pydantic schemas.
    """

    PENDING = "pending"          # Version row created; parsing not yet started.
    PROCESSING = "processing"    # Background task actively parsing the PDF.
    DONE = "done"                # Parsing complete; nodes are queryable.
    FAILED = "failed"            # Parsing failed; see error_message for details.


# ---------------------------------------------------------------------------
# Document — the logical container
# ---------------------------------------------------------------------------

class Document(Base):
    """
    Represents a logical medical device document (e.g. "CT200 Manual").

    One Document has many DocumentVersions.  The Document itself never
    stores file content — it is purely a named, stable identifier that
    persists across PDF revisions.
    """

    __tablename__ = "documents"

    # ------------------------------------------------------------------
    # Columns
    # ------------------------------------------------------------------

    id: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
        autoincrement=True,
        doc="Surrogate primary key.",
    )
    name: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        doc="Human-readable document name (e.g. 'CT200 Operator Manual').",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
        doc="UTC timestamp when this document record was created.",
    )

    # ------------------------------------------------------------------
    # Relationships
    # ------------------------------------------------------------------

    versions: Mapped[List["DocumentVersion"]] = relationship(
        "DocumentVersion",
        back_populates="document",
        cascade="all, delete-orphan",
        order_by="DocumentVersion.version_number",
        doc="All versions of this document, ordered by version number.",
    )

    # ------------------------------------------------------------------
    # Table-level constraints and indexes
    # ------------------------------------------------------------------

    __table_args__ = (
        # A document name should be unique to prevent user confusion,
        # but this is a soft constraint — the API layer decides policy.
        Index("ix_documents_name", "name"),
    )

    def __repr__(self) -> str:
        return f"<Document id={self.id} name={self.name!r}>"


# ---------------------------------------------------------------------------
# DocumentVersion — one uploaded PDF revision
# ---------------------------------------------------------------------------

class DocumentVersion(Base):
    """
    Represents one uploaded revision of a Document.

    Immutable after creation: new uploads create new rows, never mutate
    existing ones.  This gives us a complete, auditable history.

    The `version_number` is auto-assigned by the application layer as
    MAX(version_number) + 1 per document.  It is NOT a database sequence
    so the application controls the business rule (e.g. reject duplicates
    before assigning a number).
    """

    __tablename__ = "document_versions"

    # ------------------------------------------------------------------
    # Columns
    # ------------------------------------------------------------------

    id: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
        autoincrement=True,
    )
    document_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("documents.id", ondelete="CASCADE"),
        nullable=False,
        doc="FK to the parent Document.",
    )
    version_number: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        doc=(
            "1-based monotonically increasing version counter per document. "
            "Assigned by the application, not the database."
        ),
    )
    source_filename: Mapped[str | None] = mapped_column(
        String(512),
        nullable=True,
        doc="Original filename of the uploaded PDF (informational only).",
    )
    sha256_hash: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
        index=True,
        doc=(
            "SHA-256 hex digest of the raw PDF bytes. "
            "Used to detect and reject duplicate uploads before parsing."
        ),
    )
    parse_status: Mapped[ParseStatus] = mapped_column(
        Enum(ParseStatus, name="parse_status_enum", native_enum=False),
        nullable=False,
        default=ParseStatus.PENDING,
        server_default=ParseStatus.PENDING.value,
        doc="Current state of the asynchronous parsing pipeline.",
    )
    error_message: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        doc="Human-readable error detail when parse_status=FAILED.",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
        doc="UTC timestamp when this version record was created.",
    )

    # ------------------------------------------------------------------
    # Relationships
    # ------------------------------------------------------------------

    document: Mapped["Document"] = relationship(
        "Document",
        back_populates="versions",
        doc="The parent Document this version belongs to.",
    )
    nodes: Mapped[List["Node"]] = relationship(
        "Node",
        back_populates="version",
        cascade="all, delete-orphan",
        doc="All document nodes parsed from this version's PDF.",
    )
    selections: Mapped[List["Selection"]] = relationship(
        "Selection",
        back_populates="version",
        cascade="all, delete-orphan",
        doc="Named node selections created against this version.",
    )

    # ------------------------------------------------------------------
    # Table-level constraints and indexes
    # ------------------------------------------------------------------

    __table_args__ = (
        # Enforce uniqueness of version numbers per document.
        # This prevents two concurrent upload tasks from assigning
        # the same version number to different rows.
        UniqueConstraint(
            "document_id",
            "version_number",
            name="uq_document_versions_doc_version",
        ),
        # SHA-256 uniqueness per document — duplicate PDFs are rejected
        # at the API layer using this constraint.
        UniqueConstraint(
            "document_id",
            "sha256_hash",
            name="uq_document_versions_doc_hash",
        ),
        Index("ix_document_versions_document_id", "document_id"),
        Index("ix_document_versions_parse_status", "parse_status"),
    )

    def __repr__(self) -> str:
        return (
            f"<DocumentVersion id={self.id} "
            f"doc_id={self.document_id} v={self.version_number} "
            f"status={self.parse_status.value!r}>"
        )
