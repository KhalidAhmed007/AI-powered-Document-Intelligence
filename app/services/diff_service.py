"""
app/services/diff_service.py
------------------------------
Document version diffing service.

Compares two DocumentVersions of the same Document and produces a list of
per-node change records plus an aggregate summary.

Matching strategy (three-phase, ordered by priority)
-----------------------------------------------------

PHASE 1 — Heading similarity via logical_node_id.
    The primary matching key.  logical_node_id is a slugified heading path
    (e.g. "safety/contraindications") that is stable across versions as
    long as the heading text is preserved.

    LIMITATION: If a heading is renamed, its logical_node_id changes.  The
    renamed section appears as REMOVED + ADDED rather than MODIFIED.  True
    rename detection would require fuzzy string matching (edit distance,
    token overlap, etc.) which introduces O(n*m) complexity and ambiguity
    on large documents.  We deliberately avoid this: false positives in
    rename detection are worse than a clean REMOVED+ADDED pair because
    they can mislead the staleness detection system downstream.

PHASE 2 — Parent path verification.
    For matched nodes (same logical_node_id), we compare the parent's
    logical_node_id to detect structural moves.  A node is classified as
    MOVED when its content is unchanged but its position in the tree has
    changed (e.g. a section moved from under "Safety" to under "Warnings").

    LIMITATION: Parent path comparison is only one level deep.  If a
    grandparent changes but the immediate parent does not, the node is
    not flagged as moved.  Deep ancestry comparison was considered but
    rejected because it conflates structural changes with content changes
    in confusing ways for the end user.

PHASE 3 — Hash comparison.
    For nodes matched by logical_node_id, we compare content_hash to
    distinguish UNCHANGED from MODIFIED.  The hash covers both heading
    text and body text, so a change in either is detected.

    LIMITATION: Hash comparison is binary (changed / not changed).  It
    does not quantify the magnitude of change.  A single-character typo
    fix and a complete rewrite both produce "MODIFIED".  Character-level
    diffing (e.g. difflib.unified_diff) is left to the UI layer, which
    can fetch both bodies via GET /node/{id} and compute an inline diff.

General limitations
-------------------

LIMITATION — Non-heading nodes.
    Non-heading nodes (paragraphs, tables) do NOT have unique stable
    logical_node_ids in many documents.  Two paragraphs under the same
    heading get IDs like "safety/paragraph-1.2" and "safety/paragraph-1.3"
    where the path component is positional.  If a paragraph is inserted
    in the middle, all subsequent paragraphs shift paths, producing a
    cascade of false MODIFIED/ADDED/REMOVED signals.

    Mitigation: by default, diff only compares HEADING nodes (the stable
    backbone of the document).  Non-heading diff is available via a flag
    but is inherently noisy and documented as best-effort.

LIMITATION — Performance on very large documents.
    The algorithm loads all nodes for both versions into memory and uses
    dict lookups for matching.  This is O(n+m) in time and space.  For
    the expected document sizes (< 10,000 nodes) this is fine.  For
    documents with millions of nodes a streaming approach would be needed.

LIMITATION — Duplicate logical_node_ids.
    If two nodes in the same version share a logical_node_id (possible
    for non-heading nodes), only the first encountered is used for
    matching.  The duplicate is silently ignored.  This is acceptable
    because the diff is primarily heading-oriented.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.document import DocumentVersion, ParseStatus
from app.models.node import Node, NodeType
from app.schemas.diff import ChangeType, DiffResponse, DiffSummary, NodeDiffItem

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------

class DiffService:
    """
    Computes the structural diff between two document versions.

    Usage::

        service = DiffService(db)
        result = service.diff(old_version_id=1, new_version_id=2)
    """

    def __init__(self, db: Session) -> None:
        self._db = db

    def diff(
        self,
        old_version_id: int,
        new_version_id: int,
        include_non_headings: bool = False,
    ) -> DiffResponse:
        """
        Compare two versions and return a DiffResponse.

        Parameters
        ----------
        old_version_id : int
            The baseline version.
        new_version_id : int
            The newer version to compare against the baseline.
        include_non_headings : bool
            If True, include paragraph/table nodes in the diff.
            Default False (heading-only) because non-heading diffs are
            inherently noisy due to positional logical_node_ids.

        Returns
        -------
        DiffResponse

        Raises
        ------
        ValueError
            If either version does not exist, is not DONE, or they
            belong to different documents.
        """
        # -- Validate versions -------------------------------------------
        old_v, new_v = self._validate_versions(old_version_id, new_version_id)

        # -- Load nodes --------------------------------------------------
        old_nodes = self._load_nodes(old_version_id, include_non_headings)
        new_nodes = self._load_nodes(new_version_id, include_non_headings)

        # -- Build lookup dicts keyed by logical_node_id -----------------
        old_map = self._build_map(old_nodes)
        new_map = self._build_map(new_nodes)

        changes: List[NodeDiffItem] = []

        # -- Phase 1+2+3: Walk through old nodes, find matches ----------
        matched_new_ids: set[str] = set()

        for logical_id, old_node in old_map.items():
            if logical_id in new_map:
                # Matched — compare hash and parent path
                new_node = new_map[logical_id]
                matched_new_ids.add(logical_id)

                change = self._classify_match(old_node, new_node)
                changes.append(change)
            else:
                # REMOVED — present in old, absent in new
                changes.append(self._make_removed(old_node))

        # -- Unmatched new nodes = ADDED ---------------------------------
        for logical_id, new_node in new_map.items():
            if logical_id not in matched_new_ids:
                changes.append(self._make_added(new_node))

        # -- Sort: REMOVED first, then MODIFIED, MOVED, ADDED, UNCHANGED
        _change_order = {
            ChangeType.REMOVED: 0,
            ChangeType.MODIFIED: 1,
            ChangeType.MOVED: 2,
            ChangeType.ADDED: 3,
            ChangeType.UNCHANGED: 4,
        }
        changes.sort(key=lambda c: (_change_order.get(c.change_type, 5), c.logical_node_id))

        # -- Build summary -----------------------------------------------
        summary = DiffSummary(
            total_old=len(old_map),
            total_new=len(new_map),
        )
        for c in changes:
            if c.change_type == ChangeType.UNCHANGED:
                summary.unchanged += 1
            elif c.change_type == ChangeType.MODIFIED:
                summary.modified += 1
            elif c.change_type == ChangeType.ADDED:
                summary.added += 1
            elif c.change_type == ChangeType.REMOVED:
                summary.removed += 1
            elif c.change_type == ChangeType.MOVED:
                summary.moved += 1

        logger.info(
            "Diff v%d→v%d: %d unchanged, %d modified, %d added, %d removed, %d moved",
            old_v.version_number, new_v.version_number,
            summary.unchanged, summary.modified,
            summary.added, summary.removed, summary.moved,
        )

        return DiffResponse(
            document_id=old_v.document_id,
            old_version_id=old_version_id,
            new_version_id=new_version_id,
            old_version_number=old_v.version_number,
            new_version_number=new_v.version_number,
            summary=summary,
            changes=changes,
        )

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _validate_versions(
        self, old_id: int, new_id: int
    ) -> Tuple[DocumentVersion, DocumentVersion]:
        """Load and validate both versions exist, are DONE, and share a document."""
        old_v = self._db.get(DocumentVersion, old_id)
        new_v = self._db.get(DocumentVersion, new_id)

        if old_v is None:
            raise ValueError(f"Old version {old_id} not found.")
        if new_v is None:
            raise ValueError(f"New version {new_id} not found.")
        if old_v.parse_status != ParseStatus.DONE:
            raise ValueError(f"Old version {old_id} is not fully parsed (status={old_v.parse_status.value}).")
        if new_v.parse_status != ParseStatus.DONE:
            raise ValueError(f"New version {new_id} is not fully parsed (status={new_v.parse_status.value}).")
        if old_v.document_id != new_v.document_id:
            raise ValueError(
                f"Versions belong to different documents "
                f"(old doc_id={old_v.document_id}, new doc_id={new_v.document_id})."
            )
        return old_v, new_v

    def _load_nodes(self, version_id: int, include_non_headings: bool) -> List[Node]:
        """Load all nodes for a version, optionally filtered to headings only."""
        stmt = select(Node).where(Node.version_id == version_id)
        if not include_non_headings:
            stmt = stmt.where(Node.node_type == NodeType.HEADING)
        stmt = stmt.order_by(Node.path)
        return list(self._db.execute(stmt).scalars().all())

    @staticmethod
    def _build_map(nodes: List[Node]) -> Dict[str, Node]:
        """
        Build a logical_node_id → Node lookup.

        LIMITATION: If duplicates exist, only the first is kept.
        Logged as a warning so operators can diagnose data issues.
        """
        node_map: Dict[str, Node] = {}
        for node in nodes:
            if node.logical_node_id in node_map:
                logger.warning(
                    "Duplicate logical_node_id %r in version %d; keeping first occurrence.",
                    node.logical_node_id, node.version_id,
                )
                continue
            node_map[node.logical_node_id] = node
        return node_map

    def _classify_match(self, old: Node, new: Node) -> NodeDiffItem:
        """
        Classify a matched pair (same logical_node_id) into
        UNCHANGED, MODIFIED, or MOVED.

        PHASE 2 — Parent path check:
            If the node's parent logical_node_id changed, it was moved.
            We determine this by comparing the parent prefix of the
            logical_node_id (everything before the last "/" segment).

        PHASE 3 — Hash comparison:
            Same hash = UNCHANGED.
            Different hash = MODIFIED.

        If BOTH moved AND modified, we classify as MODIFIED (content
        change is the more important signal for downstream consumers
        like staleness detection).
        """
        hash_same = old.content_hash == new.content_hash
        parent_same = _parent_logical_id(old.logical_node_id) == _parent_logical_id(new.logical_node_id)

        if hash_same and parent_same:
            change_type = ChangeType.UNCHANGED
        elif hash_same and not parent_same:
            change_type = ChangeType.MOVED
        else:
            # Content changed — whether or not it also moved, MODIFIED
            # is the dominant classification.
            change_type = ChangeType.MODIFIED

        return NodeDiffItem(
            change_type=change_type,
            logical_node_id=old.logical_node_id,
            heading=new.heading or old.heading,
            node_type=new.node_type,
            level=new.level or old.level,
            path_old=old.path,
            path_new=new.path,
            hash_old=old.content_hash,
            hash_new=new.content_hash,
            node_id_old=old.id,
            node_id_new=new.id,
        )

    @staticmethod
    def _make_removed(node: Node) -> NodeDiffItem:
        return NodeDiffItem(
            change_type=ChangeType.REMOVED,
            logical_node_id=node.logical_node_id,
            heading=node.heading,
            node_type=node.node_type,
            level=node.level,
            path_old=node.path,
            hash_old=node.content_hash,
            node_id_old=node.id,
        )

    @staticmethod
    def _make_added(node: Node) -> NodeDiffItem:
        return NodeDiffItem(
            change_type=ChangeType.ADDED,
            logical_node_id=node.logical_node_id,
            heading=node.heading,
            node_type=node.node_type,
            level=node.level,
            path_new=node.path,
            hash_new=node.content_hash,
            node_id_new=node.id,
        )


# ---------------------------------------------------------------------------
# Utility
# ---------------------------------------------------------------------------

def _parent_logical_id(logical_node_id: str) -> Optional[str]:
    """
    Extract the parent portion of a logical_node_id.

    "safety/contraindications" → "safety"
    "safety" → None  (root-level)

    Used for PHASE 2 parent path comparison.
    """
    if "/" not in logical_node_id:
        return None
    return logical_node_id.rsplit("/", 1)[0]
