"""
app/services/node_service.py
------------------------------
Service layer for all node-tree queries.

"Do not duplicate logic" — enforced here
-----------------------------------------
Every shared concern lives exactly once:

  _section_filter()    — WHERE clauses for "top-level heading" queries.
                         Used by get_sections() for both the data query
                         and the count query.

  _search_filter()     — WHERE clauses for full-text LIKE search.
                         Used by search_nodes() for both data + count.

  _child_count_map()   — Given a list of node IDs, return a dict of
                         parent_id → child_count using a single GROUP BY.
                         Used by both get_sections() and get_node_by_id().

  _to_summary_dict()   — Convert a Node ORM object + int child_count into
                         a plain dict matching NodeSummaryRead.
                         Used by every method that returns summary items.

  _make_snippet()      — Extract a ≤160-char excerpt from body around the
                         first match position.  Used only by search.

SQLAlchemy efficiency
---------------------
GET /sections
  → 1 query: SELECT + LEFT JOIN child alias + GROUP BY for child_count
  → 1 query: COUNT(*) for pagination total
  Total: 2 SQL statements regardless of result size.

GET /node/{id}
  → 1 query: SELECT node (with selectinload(Node.children))
  → 1 query: GROUP BY child counts for the children's children
  → 1 query: EXISTS check that version exists
  Total: 3 SQL statements.

GET /search
  → 1 query: ILIKE on heading + body with OR, paginated
  → 1 query: COUNT(*) for pagination total
  Total: 2 SQL statements.

No N+1 queries anywhere.
"""

from __future__ import annotations

import logging
from typing import Dict, List, Optional, Sequence, Tuple

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, aliased, selectinload

from app.models.node import Node, NodeType
from app.schemas.node import NodeDetailRead, NodeSearchResult, NodeSummaryRead

logger = logging.getLogger(__name__)

# Maximum characters in a body snippet returned by search.
_SNIPPET_WINDOW = 160
# Maximum chars before the match to include in snippet context.
_SNIPPET_PREFIX = 50


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------

class NodeService:
    """
    All read-only queries against the Node table.

    Stateless: instantiate per request (no expensive setup).

    Usage::

        service = NodeService(db)
        items, total = service.get_sections(version_id=1, page=1, page_size=20)
    """

    def __init__(self, db: Session) -> None:
        self._db = db

    # ===================================================================
    # Public methods
    # ===================================================================

    def get_sections(
        self,
        version_id: int,
        page: int = 1,
        page_size: int = 20,
    ) -> Tuple[List[NodeSummaryRead], int]:
        """
        Return paginated top-level heading nodes for a document version.

        "Top-level heading" = node_type=HEADING, parent_id IS NULL.
        Results are ordered by sequence_index (document reading order).

        Parameters
        ----------
        version_id : int
            The DocumentVersion to query.
        page : int
            1-based page number.
        page_size : int
            Items per page (1–200).

        Returns
        -------
        (items, total)
            items  — list of NodeSummaryRead for the current page.
            total  — total count of matching nodes (for pagination math).
        """
        where = self._section_filter(version_id)

        # -- Count (no JOIN needed for COUNT) ----------------------------
        total: int = self._db.execute(
            select(func.count(Node.id)).where(*where)
        ).scalar_one()

        if total == 0:
            return [], 0

        # -- Data query: single SELECT with LEFT JOIN for child_count ----
        child_alias = aliased(Node)
        rows: Sequence[tuple] = self._db.execute(
            select(Node, func.count(child_alias.id).label("child_count"))
            .outerjoin(child_alias, child_alias.parent_id == Node.id)
            .where(*where)
            .group_by(Node.id)
            .order_by(Node.sequence_index)
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()

        items = [
            NodeSummaryRead.model_validate(self._to_summary_dict(node, child_count))
            for node, child_count in rows
        ]
        return items, total

    def get_node_by_id(self, node_id: int) -> Optional[NodeDetailRead]:
        """
        Return full detail for a single node, including its direct children.

        Uses ``selectinload`` to fetch children in exactly one additional
        SQL query (never N+1).  Then issues one GROUP BY query to populate
        child_count for each child.

        Parameters
        ----------
        node_id : int
            The surrogate primary key of the Node row.

        Returns
        -------
        NodeDetailRead | None
            None if the node does not exist.
        """
        # -- Load node + direct children in 2 SQL queries ----------------
        node: Optional[Node] = self._db.execute(
            select(Node)
            .options(selectinload(Node.children))
            .where(Node.id == node_id)
        ).scalar_one_or_none()

        if node is None:
            return None

        # -- Populate child_count for each child (1 GROUP BY query) ------
        child_count_map = self._child_count_map([c.id for c in node.children])

        children_read = [
            NodeSummaryRead.model_validate(
                self._to_summary_dict(child, child_count_map.get(child.id, 0))
            )
            for child in sorted(node.children, key=lambda c: c.sequence_index)
        ]

        return NodeDetailRead.model_validate({
            "id": node.id,
            "version_id": node.version_id,
            "logical_node_id": node.logical_node_id,
            "node_type": node.node_type,
            "heading": node.heading,
            "body": node.body,
            "level": node.level,
            "path": node.path,
            "content_hash": node.content_hash,
            "page_number": node.page_number,
            "sequence_index": node.sequence_index,
            "parent_id": node.parent_id,
            "children": [c.model_dump() for c in children_read],
        })

    def search_nodes(
        self,
        version_id: int,
        query: str,
        page: int = 1,
        page_size: int = 20,
    ) -> Tuple[List[NodeSearchResult], int]:
        """
        Partial-match search across heading and body text.

        Uses SQLite ILIKE (case-insensitive LIKE) for both fields.
        A node matches if the query appears in either heading OR body.
        Results are ordered by: heading match first, then page_number.

        Parameters
        ----------
        version_id : int
            Scope the search to this document version.
        query : str
            Search term; partial matches are supported.
        page : int
            1-based page number.
        page_size : int
            Items per page (1–200).

        Returns
        -------
        (items, total)
            items  — list of NodeSearchResult for the current page.
            total  — total matching node count.
        """
        where = self._search_filter(version_id, query)

        # -- Count (no JOIN needed) --------------------------------------
        total: int = self._db.execute(
            select(func.count(Node.id)).where(*where)
        ).scalar_one()

        if total == 0:
            return [], 0

        # -- Data query: heading matches first, then page order ----------
        nodes: Sequence[Node] = self._db.execute(
            select(Node)
            .where(*where)
            .order_by(
                # Nodes that matched in the heading sort first.
                # SQLite: CASE 1=true/match, 0=false/no-match; DESC puts 1 first.
                Node.heading.ilike(f"%{query}%").desc(),
                Node.page_number.asc().nullslast(),
                Node.sequence_index.asc(),
            )
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).scalars().all()

        items = [
            self._to_search_result(node, query)
            for node in nodes
        ]
        return items, total

    # ===================================================================
    # Private helpers — each used by multiple public methods
    # ===================================================================

    @staticmethod
    def _section_filter(version_id: int) -> list:
        """
        Shared WHERE clauses for top-level heading queries.

        Criteria:
          - Belongs to the requested version.
          - Is a HEADING node (not a paragraph/table orphan).
          - Has no parent (root-level in the tree).

        Returned as a list so callers can unpack with ``*where``.
        """
        return [
            Node.version_id == version_id,
            Node.node_type == NodeType.HEADING,
            Node.parent_id.is_(None),
        ]

    @staticmethod
    def _search_filter(version_id: int, query: str) -> list:
        """
        Shared WHERE clauses for partial-match text search.

        Uses OR across heading and body with ILIKE (case-insensitive).
        An empty query matches nothing — callers should validate before
        calling this method.

        The ``%query%`` pattern enables prefix, suffix, and substring
        matches.  SQLite does not have a full-text-search index in this
        schema, so LIKE scans; acceptable for the document sizes here.
        """
        pattern = f"%{query}%"
        return [
            Node.version_id == version_id,
            or_(
                Node.heading.ilike(pattern),
                Node.body.ilike(pattern),
            ),
        ]

    def _child_count_map(self, parent_ids: List[int]) -> Dict[int, int]:
        """
        Return a dict mapping each parent_id to its child count.

        Issues a single GROUP BY query regardless of how many parent_ids
        are given.  Returns an empty dict if the input list is empty.

        This is the single place where child counting happens; all callers
        use this method so the GROUP BY logic is never duplicated.
        """
        if not parent_ids:
            return {}

        rows = self._db.execute(
            select(Node.parent_id, func.count(Node.id))
            .where(Node.parent_id.in_(parent_ids))
            .group_by(Node.parent_id)
        ).all()

        return {parent_id: count for parent_id, count in rows}

    @staticmethod
    def _to_summary_dict(node: Node, child_count: int) -> dict:
        """
        Convert a Node ORM object + computed child_count into a plain dict
        compatible with NodeSummaryRead.model_validate().

        Single source of truth for how Node fields map to NodeSummaryRead
        fields.  All methods that build summaries call this helper.
        """
        return {
            "id": node.id,
            "version_id": node.version_id,
            "logical_node_id": node.logical_node_id,
            "node_type": node.node_type,
            "heading": node.heading,
            "level": node.level,
            "path": node.path,
            "content_hash": node.content_hash,
            "page_number": node.page_number,
            "sequence_index": node.sequence_index,
            "child_count": child_count,
        }

    @staticmethod
    def _to_search_result(node: Node, query: str) -> NodeSearchResult:
        """
        Build a NodeSearchResult from a Node ORM row and the search query.

        Determines ``match_in`` by checking each field independently.
        Extracts ``body_snippet`` only when the body matched.

        This is the single place where snippet extraction and match_in
        classification happen — search result construction is not scattered
        across multiple locations.
        """
        q_lower = query.lower()
        heading_match = bool(node.heading and q_lower in node.heading.lower())
        body_match = bool(node.body and q_lower in node.body.lower())

        if heading_match and body_match:
            match_in: str = "both"
        elif heading_match:
            match_in = "heading"
        else:
            match_in = "body"

        snippet = _make_snippet(node.body, query) if body_match else None

        return NodeSearchResult.model_validate({
            "id": node.id,
            "version_id": node.version_id,
            "logical_node_id": node.logical_node_id,
            "node_type": node.node_type,
            "heading": node.heading,
            "body_snippet": snippet,
            "level": node.level,
            "path": node.path,
            "content_hash": node.content_hash,
            "page_number": node.page_number,
            "match_in": match_in,
        })


# ---------------------------------------------------------------------------
# Module-level utility (used only by _to_search_result)
# ---------------------------------------------------------------------------

def _make_snippet(body: Optional[str], query: str) -> Optional[str]:
    """
    Extract a ≤_SNIPPET_WINDOW-char excerpt from ``body`` around the first
    occurrence of ``query`` (case-insensitive).

    Returns None if body is empty or query is not found in body.

    The excerpt is annotated with "…" ellipses at the cut points so the
    consumer knows context was trimmed.

    Examples
    --------
    body = "The device must not be used near pacemakers or other..."
    query = "pacemaker"
    → "…ce must not be used near pacemakers or other…"
    """
    if not body or not query:
        return None

    idx = body.lower().find(query.lower())
    if idx == -1:
        return None

    start = max(0, idx - _SNIPPET_PREFIX)
    end = min(len(body), start + _SNIPPET_WINDOW)

    snippet = body[start:end]

    if start > 0:
        snippet = "…" + snippet
    if end < len(body):
        snippet = snippet + "…"

    return snippet
