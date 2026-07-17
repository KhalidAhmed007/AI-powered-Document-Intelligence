"""
app/services/hierarchy/reconstruction_service.py
--------------------------------------------------
Hierarchy reconstruction service.

Takes the ExtractedNode tree produced by the PDF parser and transforms
it into a semantically clean tree of SectionNodes.

The core transformation
-----------------------
ExtractedNode tree (from parser):

    H1 "Safety"
    ├── PARAGRAPH "Read carefully."
    ├── TABLE "Hazard | Level"
    ├── H2 "Contraindications"
    │   ├── PARAGRAPH "Do not use if..."
    │   └── H3 "Absolute Contraindications"
    │       └── LIST_ITEM "Pacemaker users"
    └── H2 "Warnings"
        └── PARAGRAPH "High voltage present."

SectionNode tree (from this service):

    SectionNode(heading="Safety", level=1,
                body="Read carefully.\n\nHazard | Level\n...",
                children=[
                    SectionNode(heading="Contraindications", level=2,
                                body="Do not use if...",
                                children=[
                                    SectionNode(heading="Absolute Contraindications",
                                                level=3,
                                                body="Pacemaker users")
                                ]),
                    SectionNode(heading="Warnings", level=2,
                                body="High voltage present.")
                ])

Key design assumptions (documented here for reviewer clarity)
--------------------------------------------------------------

ASSUMPTION 1 — "Section" means HEADING node.
    Only HEADING-typed ExtractedNodes become SectionNodes.
    PARAGRAPH, TABLE, and LIST_ITEM nodes are absorbed into their
    nearest ancestor section's `body` field.  This preserves all content
    without creating a node-per-paragraph explosion that would make the
    QA generation context impractical.

ASSUMPTION 2 — Body aggregation order.
    The body of a section is the concatenation (in document order) of
    all non-heading direct children of the corresponding ExtractedNode.
    Sub-heading content is NOT included in the parent's body — it belongs
    to the sub-section.  This mirrors how humans read documents: "this
    section's body" means only the prose before the next sub-heading.

ASSUMPTION 3 — Orphan prevention via synthetic root.
    A PDF may have content before its first heading (e.g. a title page,
    a disclaimer, a table of contents).  Rather than discarding this
    content, we collect it into a synthetic SectionNode at level=0 with
    heading=None and node_id="__root__".  This node appears as the
    first root-level entry.

    Assumption: if there is NO orphan content, the synthetic root is NOT
    created.  The document starts with real sections.

ASSUMPTION 4 — Duplicate heading handling.
    Two headings with identical text at the same level are legitimate
    (e.g. a manual with two "Introduction" chapters in different parts).
    We disambiguate logical_node_ids by appending a counter:
        "introduction"     ← first occurrence
        "introduction-2"   ← second occurrence
        "introduction-3"   ← third occurrence
    The counter is scoped to the FULL node_id path, not just the slug,
    so "safety/introduction" and "warnings/introduction" are considered
    distinct and neither gets a counter suffix.

ASSUMPTION 5 — Empty headings.
    A block classified as HEADING with empty or whitespace-only text
    is treated as a PARAGRAPH (body content), not a section.
    Rationale: PyMuPDF occasionally classifies large-font whitespace as
    a heading; we guard against this to keep the tree meaningful.

ASSUMPTION 6 — Materialized path among sections only.
    The `path` on SectionNode counts only section siblings, not the
    paragraph/table nodes that are merged into `body`.  So a path of
    "1.2" means "second sub-section of the first top-level section",
    regardless of how many paragraphs precede it.
"""

from __future__ import annotations

import logging
import re
from collections import Counter
from typing import Dict, List, Optional, Tuple

from app.models.node import NodeType
from app.services.hierarchy.section_node import SectionNode, _compute_hash
from app.services.parser.extracted_node import ExtractedNode

logger = logging.getLogger(__name__)

# Node ID used for the synthetic root that holds pre-heading orphan content.
_SYNTHETIC_ROOT_ID = "__root__"
_SYNTHETIC_ROOT_HEADING = None  # intentionally None — no real heading


class HierarchyReconstructionService:
    """
    Transforms an ExtractedNode tree into a SectionNode tree.

    One instance should be created per parse operation (not reused
    across documents), because it maintains internal state for duplicate
    ID tracking.

    Usage::

        from app.services.parser import parse_to_nodes
        from app.services.hierarchy import HierarchyReconstructionService

        roots = parse_to_nodes(pdf_path)
        service = HierarchyReconstructionService()
        sections = service.reconstruct(roots)

    The returned list contains root-level SectionNodes.  The full tree is
    accessible via `.children` recursively, or via `SectionNode.walk()`.
    """

    def __init__(self) -> None:
        # Tracks all node_ids already assigned in this reconstruction.
        # Used to detect and disambiguate duplicates.
        # Key: candidate node_id, Value: count of times seen so far.
        self._seen_ids: Counter[str] = Counter()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def reconstruct(
        self, extracted_roots: List[ExtractedNode]
    ) -> List[SectionNode]:
        """
        Convert a list of root ExtractedNodes into a SectionNode tree.

        Parameters
        ----------
        extracted_roots : list[ExtractedNode]
            Root nodes from the parser's HierarchyBuilder output.
            Each root may have arbitrarily deep `.children`.

        Returns
        -------
        list[SectionNode]
            Root-level SectionNodes.  Synthetic root is prepended if
            orphan content was found (see ASSUMPTION 3).
        """
        self._seen_ids.clear()

        # Collect orphan nodes: root-level non-heading ExtractedNodes.
        # These are paragraphs/tables that appear before the first heading.
        orphan_extracted: List[ExtractedNode] = []
        heading_roots: List[ExtractedNode] = []

        for node in extracted_roots:
            if node.node_type == NodeType.HEADING and _has_text(node.heading):
                heading_roots.append(node)
            else:
                # ASSUMPTION 3: content before first heading is orphaned.
                orphan_extracted.append(node)

        sections: List[SectionNode] = []

        # Handle orphans — create synthetic root if needed
        if orphan_extracted:
            synthetic = self._make_synthetic_root(orphan_extracted)
            sections.append(synthetic)

        # Recursively convert all heading roots
        for seq_idx, extracted in enumerate(heading_roots):
            section = self._convert_heading(
                extracted=extracted,
                parent=None,
                parent_path=None,
                parent_node_id=None,
                sequence_index=seq_idx + (1 if sections else 0),
            )
            sections.append(section)

        # Re-index sequence after potential synthetic root insertion
        for i, s in enumerate(sections):
            s.sequence_index = i
            if s.path:
                # Rebuild path root component
                parts = s.path.split(".")
                parts[0] = str(i + 1)
                s.path = ".".join(parts)

        total = sum(1 + _count_section_nodes(s.children) for s in sections)
        logger.info(
            "HierarchyReconstructionService: %d root sections, %d total sections",
            len(sections),
            total,
        )
        return sections

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _convert_heading(
        self,
        extracted: ExtractedNode,
        parent: Optional[SectionNode],
        parent_path: Optional[str],
        parent_node_id: Optional[str],
        sequence_index: int,
    ) -> SectionNode:
        """
        Recursively convert a HEADING ExtractedNode and its subtree into
        a SectionNode.

        Steps:
        1. Separate children into non-heading (→ body) and heading (→ children).
        2. Aggregate body text.
        3. Compute a unique node_id.
        4. Build the SectionNode.
        5. Recurse into child headings.
        """
        # ASSUMPTION 5: Guard against empty headings
        heading_text = extracted.heading.strip() if extracted.heading else None
        if not heading_text:
            # Demote: treat as a paragraph, fold into parent body.
            # (This path is only reached if the parser misclassified a block.)
            # We skip it and return a degenerate node; the caller will handle it.
            logger.warning(
                "HEADING node at path=%r has empty heading text; demoted to body.",
                extracted.path,
            )
            # Return a minimal synthetic node so we don't crash
            return SectionNode(
                node_id=self._unique_id("__empty__", parent_node_id),
                heading=None,
                body=_aggregate_body(extracted.children),
                level=extracted.level or 0,
                page_number=extracted.page_number,
                path=self._build_path(parent_path, sequence_index),
                sequence_index=sequence_index,
                parent_node_id=parent_node_id,
            )

        # -- Step 1: Partition children -----------------------------------
        # ASSUMPTION 1: Only HEADING children become sub-sections.
        # Non-heading children are merged into body.
        body_parts: List[str] = []
        child_headings: List[ExtractedNode] = []

        for child in extracted.children:
            if child.node_type == NodeType.HEADING and _has_text(child.heading):
                child_headings.append(child)
            else:
                # ASSUMPTION 2: Collect direct non-heading content as body.
                # Note: non-heading children's OWN children are also body
                # (e.g. a paragraph might have sub-spans — we collect recursively).
                body_parts.extend(_collect_body_text(child))

        body = "\n\n".join(p for p in body_parts if p.strip())

        # -- Step 2: Compute position metadata ----------------------------
        path = self._build_path(parent_path, sequence_index)

        # -- Step 3: Assign unique node_id --------------------------------
        # ASSUMPTION 4: duplicate handling via counter suffix.
        node_id = self._unique_id(heading_text, parent_node_id)

        # -- Step 4: Build SectionNode ------------------------------------
        section = SectionNode(
            node_id=node_id,
            heading=heading_text,
            body=body,
            level=extracted.level or 0,
            page_number=extracted.page_number,
            path=path,
            sequence_index=sequence_index,
            parent_node_id=parent_node_id,
        )
        section.set_parent(parent)

        # -- Step 5: Recurse into child headings --------------------------
        for child_seq, child_extracted in enumerate(child_headings):
            child_section = self._convert_heading(
                extracted=child_extracted,
                parent=section,
                parent_path=path,
                parent_node_id=node_id,
                sequence_index=child_seq,
            )
            section.children.append(child_section)

        return section

    def _make_synthetic_root(
        self, orphan_nodes: List[ExtractedNode]
    ) -> SectionNode:
        """
        Create the synthetic level-0 root section for pre-heading content.

        ASSUMPTION 3: orphan content is not discarded.
        We aggregate all orphan body text into a single synthetic section.
        This synthetic node is recognisable by its level=0 and
        is_synthetic_root=True properties.
        """
        body_parts: List[str] = []
        for node in orphan_nodes:
            body_parts.extend(_collect_body_text(node))
        body = "\n\n".join(p for p in body_parts if p.strip())

        node_id = _SYNTHETIC_ROOT_ID
        # Synthetic root does NOT go through _unique_id because it is
        # always unique by design (only one can exist per document).
        self._seen_ids[node_id] += 1

        section = SectionNode(
            node_id=node_id,
            heading=_SYNTHETIC_ROOT_HEADING,
            body=body,
            level=0,
            page_number=1,
            path="0",       # path "0" is reserved for the synthetic root
            sequence_index=0,
            parent_node_id=None,
        )
        logger.debug(
            "Created synthetic root with %d orphan node(s), body_len=%d",
            len(orphan_nodes),
            len(body),
        )
        return section

    def _unique_id(
        self, heading_text: str, parent_node_id: Optional[str]
    ) -> str:
        """
        Generate a globally unique, stable node_id for a section.

        Algorithm:
        1. Slugify the heading text.
        2. Prepend the parent node_id for namespace isolation.
           "introduction" under "safety" → "safety/introduction".
           This prevents the "safety/introduction" and
           "warnings/introduction" from being treated as duplicates.
        3. Check if the candidate ID was already used in this
           reconstruction.  If so, append "-2", "-3", etc.

        ASSUMPTION 4: counter scope is the FULL path-prefixed ID.
        Two headings with the same text under DIFFERENT parents are
        NOT considered duplicates of each other.
        """
        slug = _slugify(heading_text)
        candidate = f"{parent_node_id}/{slug}" if parent_node_id else slug

        self._seen_ids[candidate] += 1
        count = self._seen_ids[candidate]

        if count == 1:
            return candidate
        # Disambiguate: append counter starting at -2
        disambiguated = f"{candidate}-{count}"
        # Also register the disambiguated ID to prevent future collision
        self._seen_ids[disambiguated] += 1
        return disambiguated

    @staticmethod
    def _build_path(parent_path: Optional[str], sequence_index: int) -> str:
        """
        Build a materialized path string for a section node.

        ASSUMPTION 6: path counts section siblings only.
        The 1-based component is derived from the section's sequence_index
        among its sibling sections (paragraphs are not counted).
        """
        component = str(sequence_index + 1)
        return f"{parent_path}.{component}" if parent_path else component


# ---------------------------------------------------------------------------
# Module-level utility functions
# ---------------------------------------------------------------------------

def _has_text(value: Optional[str]) -> bool:
    """Return True if value is a non-empty, non-whitespace string."""
    return bool(value and value.strip())


def _collect_body_text(node: ExtractedNode) -> List[str]:
    """
    Recursively collect all text content from a non-heading node and
    its non-heading descendants.

    This handles cases like:
      PARAGRAPH
        LIST_ITEM "bullet 1"
        LIST_ITEM "bullet 2"

    We gather all of it into the section body.

    Stops recursion at any child that is a HEADING — those become
    separate sections and should not be absorbed into the parent body.
    """
    parts: List[str] = []

    text = _node_body_text(node)
    if text:
        parts.append(text)

    for child in node.children:
        if child.node_type == NodeType.HEADING:
            # Do not recurse into headings — they become their own sections.
            break
        parts.extend(_collect_body_text(child))

    return parts


def _node_body_text(node: ExtractedNode) -> str:
    """
    Extract the primary text content of a single ExtractedNode.

    For a HEADING node (when encountered as body content, per ASSUMPTION 5),
    we use the heading text as the body.  For all others we use `body`.
    """
    if node.node_type == NodeType.HEADING:
        # Should only happen for demoted empty-heading nodes; use heading text
        return node.heading or ""
    return node.body or ""


def _aggregate_body(children: List[ExtractedNode]) -> str:
    """Aggregate body text from a list of ExtractedNodes (for empty-heading fallback)."""
    parts: List[str] = []
    for child in children:
        if child.node_type != NodeType.HEADING:
            parts.extend(_collect_body_text(child))
    return "\n\n".join(p for p in parts if p.strip())


def _count_section_nodes(sections: List[SectionNode]) -> int:
    """Recursively count all sections in a list."""
    total = 0
    for s in sections:
        total += 1 + _count_section_nodes(s.children)
    return total


def _slugify(text: str) -> str:
    """
    Convert heading text to a URL-safe, lowercase slug.

    Rules:
    1. Lowercase.
    2. Section-number dots → dashes (e.g. "3.2" → "3-2").
    3. Strip all remaining punctuation (keep alphanumeric + dashes).
    4. Collapse consecutive dashes.
    5. Trim to 80 chars.

    Examples
    --------
    "3.2 Safety & Warnings!" → "3-2-safety-warnings"
    "Introduction"           → "introduction"
    "FAQ (General)"          → "faq-general"
    """
    text = text.lower().strip()
    text = re.sub(r"\.", "-", text)          # dots → dashes
    text = re.sub(r"[^\w\s-]", "", text)    # strip punctuation
    text = re.sub(r"[\s_]+", "-", text)     # spaces → dashes
    text = re.sub(r"-{2,}", "-", text)      # collapse dashes
    return text.strip("-")[:80]
