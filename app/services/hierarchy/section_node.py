"""
app/services/hierarchy/section_node.py
----------------------------------------
The SectionNode dataclass — the core output type of the hierarchy
reconstruction service.

Design: SectionNode vs ExtractedNode
--------------------------------------
ExtractedNode (produced by the parser) treats headings, paragraphs,
tables, and list items as uniform peers in a flat children list.
That is the right model for the parser, which doesn't know the semantic
roles of those blocks yet.

SectionNode (produced by this service) elevates "section" as the
first-class concept:

  • Every HEADING becomes a SectionNode.
  • Non-heading content (paragraphs, tables, list items) that belongs to
    a section is aggregated into that section's `body` field.
  • Sub-headings become `children` of their parent SectionNode.

This gives the consumer (API, QA generator) a clean, semantic view of the
document without needing to filter out paragraph nodes from a mixed list.

Parent reference strategy
--------------------------
Storing a direct object reference to the parent creates circular
references that break repr(), JSON serialisation, and deepcopy().

We store:
  • `parent_node_id: Optional[str]` — the logical_node_id of the parent
    section, safe to serialise/log.
  • `_parent` — a private, repr-excluded object reference for in-process
    navigation via the `.parent` property.

Callers that only need the ID (e.g. the persistence layer) use
`parent_node_id`; callers that need to walk the tree use `.parent`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Optional

from app.utils.hashing import hash_text


@dataclass
class SectionNode:
    """
    A single logical section of a parsed document, fully reconstructed.

    Every SectionNode corresponds to one heading in the source PDF.
    Its `body` contains the aggregated prose/table content that falls
    directly under that heading (before any sub-heading).
    Its `children` are the sub-sections nested inside it.

    Attributes
    ----------
    node_id : str
        Globally unique, stable, slug-based identifier for this section.
        Duplicate headings are disambiguated with a counter suffix
        (e.g. ``introduction``, ``introduction-2``).
    heading : str | None
        The heading text.  None only for the synthetic document-root node
        created when content exists before the first real heading.
    body : str
        Concatenated plain-text content of all direct non-heading children
        (paragraphs, tables, list items).  Empty string if the section
        contains only sub-headings.
    level : int
        Heading depth.  0 is reserved for the synthetic root section.
        Real headings start at 1.
    page_number : int
        The 1-based PDF page number where this heading was found.
        For the synthetic root this is 1.
    content_hash : str
        SHA-256 hex digest of ``heading + body`` after whitespace
        normalisation.  Used by the diff service to detect changes.
    path : str
        Materialized path among sections only (e.g. ``"1.3.2"``).
        Paragraph/table nodes are not counted in the path.
    sequence_index : int
        0-based position among sibling sections.
    children : list[SectionNode]
        Direct child sections (sub-headings), in document order.
    parent_node_id : str | None
        The ``node_id`` of the parent SectionNode, or None for roots.
        Safe to serialise without circular-reference issues.
    """

    # ── Identity ───────────────────────────────────────────────────────
    node_id: str
    heading: Optional[str]
    level: int
    page_number: int

    # ── Content ────────────────────────────────────────────────────────
    body: str  # Aggregated prose; empty string (not None) when absent.

    # ── Position ───────────────────────────────────────────────────────
    path: str
    sequence_index: int

    # ── Relationships (serialisation-safe) ────────────────────────────
    parent_node_id: Optional[str]  # logical ID of parent; None = root
    children: List["SectionNode"] = field(default_factory=list)

    # ── Private parent reference (excluded from repr/compare) ─────────
    # Assumption: we deliberately do NOT use __eq__ or __hash__ on the
    # parent reference because SectionNodes are value-equal based on
    # their content fields alone, not their position in a live tree.
    _parent: Optional["SectionNode"] = field(
        default=None, init=False, repr=False, compare=False
    )

    # ------------------------------------------------------------------
    # Content hash
    # ------------------------------------------------------------------

    @property
    def content_hash(self) -> str:
        """
        SHA-256 of the normalised heading + body string.

        Recomputed each time (not cached) so that the hash always
        reflects the current `body` value, which is assembled
        incrementally by the reconstruction service.

        The hash input is: ``"<heading> | <body>"``
        If heading is None, only body is hashed.
        If body is empty, only heading is hashed.
        Both sides are whitespace-normalised before hashing.
        """
        return _compute_hash(self.heading, self.body)

    # ------------------------------------------------------------------
    # Tree navigation
    # ------------------------------------------------------------------

    @property
    def parent(self) -> Optional["SectionNode"]:
        """The parent SectionNode, or None if this is a root section."""
        return self._parent

    def set_parent(self, parent_node: Optional["SectionNode"]) -> None:
        """
        Set the private parent reference.

        Called by HierarchyReconstructionService after the parent node
        has been created.  Not exposed as a direct setter to keep the
        intent explicit.
        """
        self._parent = parent_node

    # ------------------------------------------------------------------
    # Utilities
    # ------------------------------------------------------------------

    @property
    def is_synthetic_root(self) -> bool:
        """
        True for the auto-generated root node that collects orphan content.

        The synthetic root is identified by level == 0.  It will never
        appear in a well-structured document, but is created defensively
        to prevent content loss when the PDF has text before the first heading.
        """
        return self.level == 0

    @property
    def depth(self) -> int:
        """Number of ancestor nodes (0 for root sections)."""
        count = 0
        node: Optional[SectionNode] = self._parent
        while node is not None:
            count += 1
            node = node._parent
        return count

    def walk(self) -> "SectionNodeIterator":
        """
        Depth-first iterator over this node and all its descendants.

        Usage::

            for section in root_section.walk():
                print(section.node_id)
        """
        return SectionNodeIterator([self])

    def __repr__(self) -> str:
        return (
            f"SectionNode("
            f"node_id={self.node_id!r}, "
            f"level={self.level}, "
            f"path={self.path!r}, "
            f"heading={self.heading!r}, "
            f"children={len(self.children)})"
        )


# ---------------------------------------------------------------------------
# Depth-first iterator
# ---------------------------------------------------------------------------

class SectionNodeIterator:
    """Depth-first, pre-order iterator over a SectionNode subtree."""

    def __init__(self, roots: List[SectionNode]) -> None:
        self._stack = list(reversed(roots))

    def __iter__(self) -> "SectionNodeIterator":
        return self

    def __next__(self) -> SectionNode:
        if not self._stack:
            raise StopIteration
        node = self._stack.pop()
        # Push children in reverse order so the leftmost child is next
        self._stack.extend(reversed(node.children))
        return node


# ---------------------------------------------------------------------------
# Hash helper (module-private)
# ---------------------------------------------------------------------------

def _compute_hash(heading: Optional[str], body: str) -> str:
    """
    Compute SHA-256 of the section's canonical content string.

    Normalisation:
    1. Strip leading/trailing whitespace from each part.
    2. Collapse internal whitespace to single spaces.
    3. Join with " | " separator.

    Using a fixed separator (" | ") means a heading of "A | B" and
    separate heading="A" body="B" produce different hashes — intentional.
    """
    parts = []
    if heading:
        parts.append(re.sub(r"\s+", " ", heading.strip()))
    if body:
        parts.append(re.sub(r"\s+", " ", body.strip()))
    canonical = " | ".join(parts) if parts else ""
    return hash_text(canonical)
