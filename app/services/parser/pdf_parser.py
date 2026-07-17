"""
app/services/parser/pdf_parser.py
-----------------------------------
Main orchestrator for PDF parsing.

This module ties together FontAnalyzer, BlockClassifier, and
HierarchyBuilder to produce a complete, hierarchical document tree
from a PDF file path.

It also handles persistence: converting the ExtractedNode tree into
SQLAlchemy `Node` ORM rows and writing them to the database in a single
transaction.

Two public entry points are provided:

  • `parse_to_nodes(path)` — pure extraction, returns the ExtractedNode
    tree with no database involvement.  Used in unit tests and for
    inspection/debugging.

  • `parse_and_persist(path, version_id, db)` — full pipeline: parse
    the PDF, persist all nodes to the database, and update the version's
    parse_status.

Persistence strategy
--------------------
All nodes for a version are inserted in a single `db.add_all()` call
followed by one `db.commit()`.  This is intentional:

  • Atomicity — either all nodes are saved or none are (no partial state).
  • Performance — SQLAlchemy batches the INSERTs; avoid N individual commits.
  • Simplicity — rollback on failure leaves the version in FAILED status
    with no orphan nodes.

The tree is flattened breadth-first for insertion so that parent rows are
always committed before their children's `parent_id` FK is written.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import List, Optional

import fitz  # PyMuPDF

from app.models.document import DocumentVersion, ParseStatus
from app.models.node import Node, NodeType
from app.services.parser.block_classifier import BlockClassifier
from app.services.parser.extracted_node import ExtractedNode
from app.services.parser.font_analyzer import FontAnalyzer
from app.services.parser.hierarchy_builder import HierarchyBuilder, _count_nodes

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Pure extraction (no DB)
# ---------------------------------------------------------------------------

def parse_to_nodes(pdf_path: Path) -> List[ExtractedNode]:
    """
    Parse a PDF and return the root nodes of the document tree.

    No database interaction.  Safe to call in tests, scripts, and
    interactive exploration without any DB setup.

    Parameters
    ----------
    pdf_path : Path
        Absolute path to the PDF file.

    Returns
    -------
    list[ExtractedNode]
        Root-level nodes.  The full tree is accessible via `.children`
        on each root node (recursively).

    Raises
    ------
    FileNotFoundError
        If `pdf_path` does not exist.
    fitz.FileDataError
        If the file is not a valid PDF.
    """
    if not pdf_path.exists():
        raise FileNotFoundError(f"PDF not found: {pdf_path}")

    logger.info("Parsing PDF: %s", pdf_path.name)

    with fitz.open(str(pdf_path)) as doc:
        page_count = len(doc)
        logger.info("  Pages: %d", page_count)

        # -- Phase 1: font analysis (full document scan) ------------------
        analyzer = FontAnalyzer(doc)
        analyzer.analyse()
        logger.info("  Body font size: %.1fpt", analyzer.body_size or 0)

        # -- Phase 2: per-page block classification -----------------------
        flat_nodes: List[ExtractedNode] = []
        for page_index, page in enumerate(doc):
            page_number = page_index + 1  # 1-based
            classifier = BlockClassifier(analyzer, page_number=page_number)
            page_nodes = classifier.classify_page(page)
            flat_nodes.extend(page_nodes)
            logger.debug("  Page %d: %d blocks extracted", page_number, len(page_nodes))

    logger.info("  Total blocks extracted: %d", len(flat_nodes))

    # -- Phase 3: tree assembly -------------------------------------------
    builder = HierarchyBuilder()
    roots = builder.build(flat_nodes)

    total = _count_nodes(roots)
    logger.info(
        "  Tree assembled: %d root nodes, %d total nodes", len(roots), total
    )

    return roots


# ---------------------------------------------------------------------------
# Persistence helpers
# ---------------------------------------------------------------------------

def _flatten_breadth_first(roots: List[ExtractedNode]) -> List[ExtractedNode]:
    """
    Flatten the tree in breadth-first order so that parent nodes always
    appear before their children in the output list.

    This is required for correct `parent_id` FK resolution during batch
    INSERT: we insert parents first, get their auto-assigned IDs, then
    insert children referencing those IDs.
    """
    result: List[ExtractedNode] = []
    queue: List[ExtractedNode] = list(roots)
    while queue:
        node = queue.pop(0)
        result.append(node)
        queue.extend(node.children)
    return result


def _extracted_to_orm(
    extracted: ExtractedNode,
    version_id: int,
    parent_orm_id: Optional[int],
) -> Node:
    """
    Convert a single ExtractedNode to a SQLAlchemy Node ORM instance.

    Parameters
    ----------
    extracted : ExtractedNode
        Source intermediate-representation node.
    version_id : int
        DB primary key of the owning DocumentVersion.
    parent_orm_id : int | None
        DB primary key of the parent Node row, or None for root nodes.
    """
    return Node(
        version_id=version_id,
        logical_node_id=extracted.logical_node_id,
        parent_id=parent_orm_id,
        path=extracted.path,
        sequence_index=extracted.sequence_index,
        node_type=extracted.node_type,
        heading=extracted.heading,
        level=extracted.level,
        body=extracted.body,
        content_hash=extracted.content_hash,
        page_number=extracted.page_number,
    )


# ---------------------------------------------------------------------------
# Full pipeline: parse + persist
# ---------------------------------------------------------------------------

def parse_and_persist(
    pdf_path: Path,
    version_id: int,
    db,  # sqlalchemy.orm.Session — avoid import cycle with lazy typing
) -> List[Node]:
    """
    Parse a PDF file and persist all nodes to the database.

    Updates the DocumentVersion's `parse_status` to PROCESSING before
    parsing begins, and to DONE (or FAILED on error) when finished.

    Parameters
    ----------
    pdf_path : Path
        Absolute path to the PDF file.
    version_id : int
        DB primary key of the target DocumentVersion row.
    db : sqlalchemy.orm.Session
        Active database session.  Caller owns the session lifecycle.

    Returns
    -------
    list[Node]
        All persisted ORM Node objects (flat list, not the tree).

    Raises
    ------
    Exception
        Re-raises any exception after updating parse_status to FAILED.
    """
    version = db.get(DocumentVersion, version_id)
    if version is None:
        raise ValueError(f"DocumentVersion {version_id} not found.")

    # Mark as in-progress
    version.parse_status = ParseStatus.PROCESSING
    db.commit()

    try:
        # -- Extract tree -------------------------------------------------
        roots = parse_to_nodes(pdf_path)
        flat = _flatten_breadth_first(roots)

        # -- Map ExtractedNode.path → ORM row ID after insertion ----------
        # We need parent IDs before children are inserted.  Since we insert
        # breadth-first, by the time we process a child, its parent row is
        # already flushed and has an assigned .id.
        path_to_orm: dict[str, Node] = {}
        orm_nodes: List[Node] = []

        for extracted in flat:
            parent_path = _parent_path(extracted.path)
            parent_orm_id = path_to_orm[parent_path].id if parent_path else None

            orm_node = _extracted_to_orm(extracted, version_id, parent_orm_id)
            db.add(orm_node)
            db.flush()   # Assigns orm_node.id without committing

            path_to_orm[extracted.path] = orm_node
            orm_nodes.append(orm_node)

        # -- Commit all nodes atomically ----------------------------------
        version.parse_status = ParseStatus.DONE
        db.commit()

        logger.info(
            "Persisted %d nodes for version_id=%d", len(orm_nodes), version_id
        )
        return orm_nodes

    except Exception as exc:
        db.rollback()
        # Reload version and mark as failed
        version = db.get(DocumentVersion, version_id)
        if version:
            version.parse_status = ParseStatus.FAILED
            version.error_message = str(exc)
            db.commit()
        logger.exception(
            "Parsing failed for version_id=%d: %s", version_id, exc
        )
        raise


def _parent_path(path: str) -> Optional[str]:
    """Return the parent materialized path, or None for root paths."""
    parts = path.split(".")
    if len(parts) == 1:
        return None
    return ".".join(parts[:-1])
