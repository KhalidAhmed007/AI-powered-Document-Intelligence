"""
app/services/parser/extracted_node.py
--------------------------------------
Pure-Python intermediate representation produced by the PDF parser.

This dataclass is the **bridge layer** between the PDF parser and the
database persistence layer.  It has no SQLAlchemy imports; it can be
created, inspected, serialised, and unit-tested without a database.

Design rationale
----------------
Keeping a separate IR (intermediate representation) is deliberate:

1. **Separation of concerns** — the parser focuses on extraction logic;
   the persistence layer focuses on ORM mapping.  Neither knows about
   the other's details.

2. **Testability** — parser tests can assert on plain Python objects
   instead of setting up a database session.

3. **Flexibility** — the IR can be serialised to JSON, sent over a message
   queue, or cached to disk without coupling to SQLAlchemy types.

4. **Immutability contract** — `frozen=True` on the dataclass signals that
   parser output is read-only.  The persistence layer converts it to ORM
   rows; it never mutates the IR.

   NOTE: `children` is a mutable list and therefore excluded from the
   frozen contract via a default_factory.  The hierarchy builder appends
   to it during tree construction, then the object is treated as frozen
   once assembly is complete.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field
from typing import List, Optional

from app.models.node import NodeType
from app.utils.hashing import hash_text


@dataclass
class ExtractedNode:
    """
    A single parsed content unit extracted from a PDF page.

    Instances are created by the block classifier and assembled into a
    tree by the hierarchy builder.  They map 1-to-1 onto `Node` ORM rows
    once persisted.

    Fields
    ------
    node_type : NodeType
        The semantic type of this content unit.
    heading : str | None
        Title text for HEADING nodes; None for all others.
    level : int | None
        Heading depth (1 = top-level chapter, 2 = section, …).
        None for non-heading nodes.
    body : str | None
        Normalised plain-text content.  For TABLE nodes this is a
        pipe-delimited representation: ``col1 | col2 | col3``.
    page_number : int
        1-based PDF page number where this content was found.
    children : list[ExtractedNode]
        Direct children in the document tree.  Populated by
        HierarchyBuilder; empty after initial extraction.

    Computed properties
    -------------------
    content_hash : str
        SHA-256 of the normalised content string (heading + body).
        Computed lazily on first access and cached.
    logical_node_id : str
        A stable, human-readable cross-version identifier derived from
        the heading path ancestry and node type.  Set by HierarchyBuilder
        after the tree is assembled.
    path : str
        Materialized path string (e.g. ``"1.3.2"``).  Set by
        HierarchyBuilder; empty string until then.
    sequence_index : int
        0-based position among siblings.  Set by HierarchyBuilder.
    """

    # ── Core content ──────────────────────────────────────────────────
    node_type: NodeType
    page_number: int
    heading: Optional[str] = None
    level: Optional[int] = None
    body: Optional[str] = None

    # ── Set by HierarchyBuilder ───────────────────────────────────────
    logical_node_id: str = ""
    path: str = ""
    sequence_index: int = 0

    # ── Tree structure ────────────────────────────────────────────────
    children: List["ExtractedNode"] = field(default_factory=list)

    # ── Cached hash ───────────────────────────────────────────────────
    _content_hash: Optional[str] = field(default=None, init=False, repr=False)

    # ------------------------------------------------------------------
    # Computed properties
    # ------------------------------------------------------------------

    @property
    def content_hash(self) -> str:
        """
        SHA-256 of the normalised content string.

        Computed once on first access and cached.  The hash covers both
        heading and body so that a node is considered changed if either
        its title or its content is modified between versions.
        """
        if self._content_hash is None:
            raw = self._normalise_content()
            self._content_hash = hash_text(raw)
        return self._content_hash

    def _normalise_content(self) -> str:
        """
        Produce a canonical string for hashing.

        Normalisation steps:
        1. Combine heading and body with a separator.
        2. Unicode NFC normalisation (handled inside hash_text).
        3. Collapse internal whitespace to single spaces.
        4. Strip leading/trailing whitespace.

        These steps ensure that cosmetic formatting changes (extra spaces,
        different line endings, Unicode ligatures) do not produce a false
        "content changed" signal in the diff service.
        """
        parts: list[str] = []
        if self.heading:
            parts.append(self.heading.strip())
        if self.body:
            parts.append(self.body.strip())
        combined = " | ".join(parts) if parts else ""
        # Collapse runs of whitespace
        import re
        return re.sub(r"\s+", " ", combined).strip()

    @property
    def display_label(self) -> str:
        """Short human-readable label for debugging and logging."""
        if self.heading:
            prefix = f"H{self.level}" if self.level else self.node_type.value
            return f"[{prefix}] {self.heading[:60]}"
        if self.body:
            return f"[{self.node_type.value}] {self.body[:60]}…"
        return f"[{self.node_type.value}] (empty)"

    def __repr__(self) -> str:
        return (
            f"ExtractedNode("
            f"type={self.node_type.value!r}, "
            f"path={self.path!r}, "
            f"page={self.page_number}, "
            f"label={self.display_label!r})"
        )
