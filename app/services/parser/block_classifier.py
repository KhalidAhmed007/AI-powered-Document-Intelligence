"""
app/services/parser/block_classifier.py
-----------------------------------------
Classifies raw PyMuPDF page blocks into typed ExtractedNode objects.

Responsibility
--------------
This module answers the question: "given a single PDF block (or table),
what kind of content is it, and what are its properties?"

It does NOT build the tree — that is HierarchyBuilder's job.
It does NOT analyse font statistics globally — that is FontAnalyzer's job.

It is a pure transformation: raw PyMuPDF dict → ExtractedNode.

Block classification rules
--------------------------
PyMuPDF `page.get_text("dict")` returns blocks of two types:
  • type=0 — text block (has "lines" → "spans")
  • type=1 — image block (skipped; recorded as FIGURE placeholder)

For text blocks, we classify by majority vote across the spans:
  1. If the dominant span size maps to a heading level → HEADING.
  2. If the text matches a list-item pattern (leading bullet/number) → LIST_ITEM.
  3. Otherwise → PARAGRAPH.

Table detection is handled separately via `page.find_tables()` because
PyMuPDF's table finder operates at the page level, not the block level.
Table blocks are injected into the block stream before classification runs.

Text normalisation
------------------
All extracted text undergoes:
  - Ligature expansion (ﬁ → fi, ﬀ → ff, etc.)
  - Soft-hyphen removal
  - Whitespace normalisation (collapse runs, strip)

This ensures the content_hash is stable and comparable across PDF versions
that may differ only in PDF renderer hyphenation choices.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from typing import Dict, List, Optional, Tuple

import fitz  # PyMuPDF

from app.models.node import NodeType
from app.services.parser.extracted_node import ExtractedNode
from app.services.parser.font_analyzer import FontAnalyzer

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

# Bit flag for bold in PyMuPDF span flags
_BOLD_FLAG: int = 2**4

# Regex to detect list-item prefixes: "• text", "- text", "1. text", "a) text"
_LIST_ITEM_RE = re.compile(r"^\s*(?:[•\-\*◦▪▸]|\d+[.)]\s|[a-zA-Z][.)]\s)")

# Minimum characters for a block to be worth keeping (filters page numbers,
# running headers, etc.)
_MIN_BODY_CHARS: int = 10

# ---------------------------------------------------------------------------
# Ligature / normalisation map
# ---------------------------------------------------------------------------

_LIGATURE_MAP: Dict[str, str] = {
    "\ufb00": "ff",
    "\ufb01": "fi",
    "\ufb02": "fl",
    "\ufb03": "ffi",
    "\ufb04": "ffl",
    "\ufb05": "st",
    "\ufb06": "st",
    "\u00ad": "",   # soft hyphen — remove
    "\u200b": "",   # zero-width space
}

_LIGATURE_TRANS = str.maketrans(_LIGATURE_MAP)


def normalise_text(text: str) -> str:
    """
    Normalise raw PDF text for consistent hashing and display.

    Steps:
    1. Replace known ligatures and invisible characters.
    2. Unicode NFC normalisation.
    3. Collapse runs of whitespace to a single space.
    4. Strip.
    """
    text = text.translate(_LIGATURE_TRANS)
    text = unicodedata.normalize("NFC", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


# ---------------------------------------------------------------------------
# Span analysis helpers
# ---------------------------------------------------------------------------

def _span_is_bold(span: dict) -> bool:
    return bool(span.get("flags", 0) & _BOLD_FLAG)


def _dominant_span_properties(block: dict) -> Tuple[float, bool, str]:
    """
    Return (dominant_size, is_bold, concatenated_text) for a text block.

    "Dominant" is determined by the span with the most characters.
    """
    best_size: float = 0.0
    best_bold: bool = False
    best_chars: int = 0
    all_text: List[str] = []

    for line in block.get("lines", []):
        for span in line.get("spans", []):
            text = span.get("text", "")
            char_count = len(text.strip())
            if char_count > best_chars:
                best_chars = char_count
                best_size = float(span.get("size", 0.0))
                best_bold = _span_is_bold(span)
            all_text.append(text)

    return best_size, best_bold, " ".join(all_text)


# ---------------------------------------------------------------------------
# Block classifier
# ---------------------------------------------------------------------------

class BlockClassifier:
    """
    Converts raw PyMuPDF page data into a flat list of ExtractedNode objects.

    One instance is created per page.  It receives the font analyzer so it
    can map font sizes to heading levels without re-computing statistics.

    Usage::

        classifier = BlockClassifier(font_analyzer, page_number=1)
        nodes = classifier.classify_page(page)
    """

    def __init__(self, font_analyzer: FontAnalyzer, page_number: int) -> None:
        self._analyzer = font_analyzer
        self._page_number = page_number

    def classify_page(self, page: fitz.Page) -> List[ExtractedNode]:
        """
        Extract and classify all content blocks on a page.

        Returns a flat list of ExtractedNode objects in reading order.
        Tree assembly is deferred to HierarchyBuilder.

        Process:
        1. Detect tables and collect their bounding boxes.
        2. Iterate text blocks; skip those that overlap a table bbox.
        3. Interleave table nodes into the block stream at the correct position.
        """
        nodes: List[ExtractedNode] = []

        # -- Step 1: detect tables -------------------------------------------
        table_nodes, table_bboxes = self._extract_tables(page)

        # -- Step 2: classify text blocks ------------------------------------
        page_dict = page.get_text(
            "dict",
            flags=fitz.TEXT_PRESERVE_WHITESPACE | fitz.TEXT_MEDIABOX_CLIP,
        )
        text_blocks = [b for b in page_dict.get("blocks", []) if b.get("type") == 0]

        # Build a merged stream: text blocks + table stubs, sorted by y-position
        stream = list(text_blocks)
        for tbl_node, tbl_bbox in zip(table_nodes, table_bboxes):
            # Insert a sentinel dict so we can sort together
            stream.append({"_table_node": tbl_node, "bbox": tbl_bbox})

        # Sort by top-y coordinate for reading order
        stream.sort(key=lambda b: b["bbox"][1] if "bbox" in b else 0)

        for item in stream:
            # Table sentinel
            if "_table_node" in item:
                nodes.append(item["_table_node"])
                continue

            # Skip text blocks that fall inside a table bounding box
            block_bbox = fitz.Rect(item.get("bbox", (0, 0, 0, 0)))
            if any(block_bbox.intersects(fitz.Rect(tb)) for tb in table_bboxes):
                continue

            node = self._classify_text_block(item)
            if node is not None:
                nodes.append(node)

        return nodes

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _extract_tables(
        self, page: fitz.Page
    ) -> Tuple[List[ExtractedNode], List[Tuple[float, float, float, float]]]:
        """
        Use PyMuPDF's table finder to detect and extract tables.

        Returns (list_of_table_nodes, list_of_table_bboxes).
        The bboxes are used to mask out text blocks that were already
        captured as table cells.
        """
        table_nodes: List[ExtractedNode] = []
        table_bboxes: List[Tuple[float, float, float, float]] = []

        try:
            finder = page.find_tables()
        except Exception:
            # find_tables is available in PyMuPDF ≥ 1.23.
            # Graceful degradation for older builds.
            return [], []

        for table in finder.tables:
            try:
                rows = table.extract()  # list[list[str | None]]
            except Exception:
                continue

            if not rows:
                continue

            # Serialise to pipe-delimited text (compatible with body field)
            lines = []
            for row in rows:
                cells = [
                    normalise_text(str(cell)) if cell is not None else ""
                    for cell in row
                ]
                lines.append(" | ".join(cells))
            body = "\n".join(lines)

            if not body.strip():
                continue

            bbox = table.bbox  # (x0, y0, x1, y1)
            node = ExtractedNode(
                node_type=NodeType.TABLE,
                page_number=self._page_number,
                body=body,
            )
            table_nodes.append(node)
            table_bboxes.append(bbox)

        return table_nodes, table_bboxes

    def _classify_text_block(self, block: dict) -> Optional[ExtractedNode]:
        """
        Classify a single text block and return an ExtractedNode, or None
        if the block should be skipped (empty, too short, image).
        """
        dom_size, dom_bold, raw_text = _dominant_span_properties(block)
        text = normalise_text(raw_text)

        if len(text) < _MIN_BODY_CHARS:
            return None

        heading_level = self._analyzer.get_heading_level(dom_size, dom_bold)

        if heading_level is not None:
            # This block is a heading
            return ExtractedNode(
                node_type=NodeType.HEADING,
                page_number=self._page_number,
                heading=text,
                level=heading_level,
                body=None,
            )

        # List item detection
        if _LIST_ITEM_RE.match(text):
            return ExtractedNode(
                node_type=NodeType.LIST_ITEM,
                page_number=self._page_number,
                body=text,
            )

        # Default: paragraph
        return ExtractedNode(
            node_type=NodeType.PARAGRAPH,
            page_number=self._page_number,
            body=text,
        )
