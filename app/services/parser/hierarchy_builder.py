"""
app/services/parser/hierarchy_builder.py
------------------------------------------
Assembles a flat list of ExtractedNode objects into a proper document tree.

Problem
-------
The block classifier produces a flat, page-ordered sequence of nodes.
The document tree is implicit in that sequence: a heading of level N
"owns" everything that follows it until the next heading of level ≤ N.

Algorithm
---------
We use a **heading context stack** to track open parent nodes:

    stack = []   # bottom = root ancestors, top = immediate parent

    For each node in the flat sequence:
      if node is HEADING(level=N):
        pop all stack entries with level >= N
        new_heading.parent = stack[-1]  (or None if stack empty)
        push new_heading
      else:
        node.parent = stack[-1]  (or None if stack empty)

This is an O(n) single-pass algorithm.  The stack depth is bounded by the
maximum heading depth of the document (typically ≤ 5).

After building the parent→children relationships, a second pass assigns:
  • `path` — materialized path string (e.g. "1.3.2")
  • `sequence_index` — 0-based position among siblings
  • `logical_node_id` — stable cross-version identifier

logical_node_id derivation
--------------------------
The logical_node_id must be:
  1. Human-readable — useful for debugging and logs.
  2. Stable — same section in v1 and v2 must produce the same ID.
  3. Unique within a version.

We derive it from the heading ancestry path:
  H1 "Safety" / H2 "Contraindications" → "safety/contraindications"
  
Slugification: lower-case, strip punctuation, replace spaces with hyphens.
For non-heading nodes (paragraphs, tables), we append the node's path
to its closest heading ancestor's slug: "safety/contraindications/para-1.2.3"

This gives stable IDs as long as the heading structure is preserved between
versions — which is the correct invariant for "same section" equality.
"""

from __future__ import annotations

import logging
import re
from typing import List, Optional

from app.models.node import NodeType
from app.services.parser.extracted_node import ExtractedNode

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Slug helpers
# ---------------------------------------------------------------------------

def _slugify(text: str) -> str:
    """
    Convert a heading string to a URL-safe, lowercase slug.

    Dots in section numbers (e.g. "3.2") are converted to dashes so
    that "3.2 Contraindications" becomes "3-2-contraindications", not
    "32-contraindications".

    Examples
    --------
    >>> _slugify("3.2 Contraindications & Warnings")
    '3-2-contraindications-warnings'
    """
    text = text.lower().strip()
    text = re.sub(r"\.", "-", text)            # dots → dashes (section numbers)
    text = re.sub(r"[^\w\s-]", "", text)     # remove remaining punctuation except dash
    text = re.sub(r"[\s_]+", "-", text)       # spaces/underscores → dashes
    text = re.sub(r"-{2,}", "-", text)         # collapse multiple dashes
    return text.strip("-")[:80]               # max 80 chars for DB safety


# ---------------------------------------------------------------------------
# HierarchyBuilder
# ---------------------------------------------------------------------------

class HierarchyBuilder:
    """
    Converts a flat sequence of ExtractedNode objects into a rooted tree.

    Assigns `path`, `sequence_index`, and `logical_node_id` to every node.

    Usage::

        flat_nodes = [...]   # from BlockClassifier, page-by-page
        builder = HierarchyBuilder()
        roots = builder.build(flat_nodes)
        # roots is a list of top-level nodes; each has .children populated
    """

    def build(self, flat_nodes: List[ExtractedNode]) -> List[ExtractedNode]:
        """
        Build the tree and return the list of root-level nodes.

        Parameters
        ----------
        flat_nodes : list[ExtractedNode]
            Flat, page-ordered sequence produced by the block classifiers.

        Returns
        -------
        list[ExtractedNode]
            Top-level nodes (those with no parent heading).
            Children are accessible via `.children` recursively.
        """
        if not flat_nodes:
            return []

        # -- Pass 1: assign parent→child relationships --------------------
        roots: List[ExtractedNode] = []
        # Stack entries: (heading_level, node)
        # Non-heading nodes don't go on the stack.
        heading_stack: List[tuple[int, ExtractedNode]] = []

        for node in flat_nodes:
            if node.node_type == NodeType.HEADING and node.level is not None:
                # Pop all stack entries with level >= current heading level
                while heading_stack and heading_stack[-1][0] >= node.level:
                    heading_stack.pop()

                if heading_stack:
                    parent = heading_stack[-1][1]
                    parent.children.append(node)
                else:
                    roots.append(node)

                heading_stack.append((node.level, node))
            else:
                # Attach to the current innermost heading (top of stack)
                if heading_stack:
                    heading_stack[-1][1].children.append(node)
                else:
                    roots.append(node)

        # -- Pass 2: assign path, sequence_index, logical_node_id --------
        self._assign_metadata(roots, parent_path=None, parent_slug=None)

        logger.info(
            "HierarchyBuilder: %d root nodes, %d total nodes",
            len(roots),
            _count_nodes(roots),
        )
        return roots

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _assign_metadata(
        self,
        nodes: List[ExtractedNode],
        parent_path: Optional[str],
        parent_slug: Optional[str],
    ) -> None:
        """
        Recursively assign path, sequence_index, and logical_node_id.

        Parameters
        ----------
        nodes : list[ExtractedNode]
            Sibling nodes at the current tree level.
        parent_path : str | None
            Materialized path of the parent (None for roots).
        parent_slug : str | None
            Heading slug ancestry of the parent (None for roots).
        """
        for index, node in enumerate(nodes):
            # ── Path ─────────────────────────────────────────────────
            component = str(index + 1)
            node.path = f"{parent_path}.{component}" if parent_path else component
            node.sequence_index = index

            # ── Slug for logical_node_id ──────────────────────────────
            if node.node_type == NodeType.HEADING and node.heading:
                node_slug = _slugify(node.heading)
                full_slug = (
                    f"{parent_slug}/{node_slug}" if parent_slug else node_slug
                )
            else:
                # Non-heading: inherit parent slug and append path component
                type_prefix = node.node_type.value
                full_slug = (
                    f"{parent_slug}/{type_prefix}-{node.path}"
                    if parent_slug
                    else f"{type_prefix}-{node.path}"
                )

            node.logical_node_id = full_slug

            # ── Recurse into children ─────────────────────────────────
            if node.children:
                heading_slug = (
                    _slugify(node.heading)
                    if node.node_type == NodeType.HEADING and node.heading
                    else parent_slug
                )
                child_parent_slug = (
                    f"{parent_slug}/{heading_slug}"
                    if parent_slug and heading_slug != parent_slug
                    else heading_slug or parent_slug
                )
                self._assign_metadata(
                    node.children,
                    parent_path=node.path,
                    parent_slug=child_parent_slug,
                )


# ---------------------------------------------------------------------------
# Utility
# ---------------------------------------------------------------------------

def _count_nodes(nodes: List[ExtractedNode]) -> int:
    """Recursively count all nodes in the tree."""
    total = 0
    for node in nodes:
        total += 1 + _count_nodes(node.children)
    return total
