"""
app/services/parser/font_analyzer.py
--------------------------------------
Analyses font statistics across an entire PDF to derive a reliable
heading-level mapping.

Problem
-------
PDFs do not have a semantic concept of "heading level".  The only signal
available is visual: text in a larger / bolder font is likely a heading.
We must infer the hierarchy from font sizes empirically.

Algorithm
---------
1. **Full-document scan** — iterate every span on every page and collect
   (font_size, is_bold, character_count) tuples.  Weighting by character
   count prevents rare decorative large-font text from skewing the
   distribution.

2. **Body-size detection** — the font size with the highest total character
   count is the body text size.  We call this `body_size`.

3. **Candidate heading sizes** — any size strictly greater than `body_size`
   (with a small tolerance for sub-point rounding) is a candidate heading
   size.  Sizes are clustered: sizes within `CLUSTER_TOLERANCE` points of
   each other are merged into one level.

4. **Level assignment** — candidate sizes are sorted descending and numbered
   1 (largest = H1) through N.  A size equal to body that appears in bold
   is treated as a special "bold-body" heading, assigned the level after
   the last true heading level (typically H4 or H5).

5. **Minimum occurrence filter** — a size must appear in at least
   `MIN_HEADING_OCCURRENCES` distinct blocks to be counted as a heading
   level.  This prevents page numbers and figure labels from becoming H1.

Design decisions
----------------
- We scan the full document once before page-by-page parsing so that
  level assignments are globally consistent (e.g. H2 means the same
  thing on page 1 and page 50).
- Using character count as the weight (rather than block count) is more
  robust: a long body paragraph should anchor the body size even when
  there are many small auxiliary text fragments.
"""

from __future__ import annotations

import logging
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import fitz  # PyMuPDF

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Configuration constants
# ---------------------------------------------------------------------------

# Font sizes within this many points are treated as the same cluster.
_CLUSTER_TOLERANCE: float = 1.5

# A font size must appear in at least this many text spans across the
# document to be considered a heading level (noise filter).
_MIN_HEADING_OCCURRENCES: int = 2

# A body-size span that is bold is treated as the lowest heading level.
_BOLD_FLAG: int = 2**4   # PyMuPDF font flag bit for "bold"


@dataclass
class FontStats:
    """
    Aggregated font statistics collected from a single span bucket.

    Attributes
    ----------
    size : float
        Rounded font size (to 1 decimal place).
    total_chars : int
        Total number of characters across all spans of this size.
    span_count : int
        Number of individual spans of this size.
    is_bold_dominant : bool
        True if more than half the spans of this size are bold.
    """

    size: float
    total_chars: int = 0
    span_count: int = 0
    bold_span_count: int = 0

    @property
    def is_bold_dominant(self) -> bool:
        return self.bold_span_count > self.span_count / 2


class FontAnalyzer:
    """
    Scans a PyMuPDF document and builds a font-size → heading-level mapping.

    Usage::

        analyzer = FontAnalyzer(doc)
        analyzer.analyse()
        level = analyzer.get_heading_level(size=14.0, is_bold=True)
        # Returns 1 if 14pt is the largest heading size, else None
    """

    def __init__(self, doc: fitz.Document) -> None:
        self._doc = doc
        self._stats: Dict[float, FontStats] = {}  # size → stats
        self._body_size: Optional[float] = None
        # Maps rounded font size → heading level (1 = H1, 2 = H2, …).
        # None means "not a heading".
        self._size_to_level: Dict[float, int] = {}
        self._analysed: bool = False

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def analyse(self) -> None:
        """
        Perform the full-document scan.  Must be called before
        `get_heading_level()`.  Safe to call multiple times (idempotent).
        """
        if self._analysed:
            return
        self._collect_stats()
        self._compute_body_size()
        self._build_level_map()
        self._analysed = True
        logger.debug(
            "FontAnalyzer: body_size=%.1f, levels=%s",
            self._body_size,
            self._size_to_level,
        )

    @property
    def body_size(self) -> Optional[float]:
        """The dominant body-text font size, or None before analysis."""
        return self._body_size

    def get_heading_level(self, size: float, is_bold: bool) -> Optional[int]:
        """
        Return the heading level for a span with the given font properties,
        or None if the span is body text.

        Parameters
        ----------
        size : float
            Font size of the span.
        is_bold : bool
            Whether the span's font flags indicate bold.
        """
        if not self._analysed:
            raise RuntimeError("Call analyse() before get_heading_level().")

        rounded = round(size, 1)

        # Direct size match in the level map
        if rounded in self._size_to_level:
            return self._size_to_level[rounded]

        # Fuzzy match: find the closest cluster within tolerance
        for mapped_size, level in self._size_to_level.items():
            if abs(rounded - mapped_size) <= _CLUSTER_TOLERANCE:
                return level

        # Bold body-text as the lowest heading level
        if self._body_size and abs(rounded - self._body_size) <= _CLUSTER_TOLERANCE:
            if is_bold:
                # Assign one level below the last true heading
                max_level = max(self._size_to_level.values(), default=0)
                return max_level + 1

        return None  # Body text

    def is_body_text(self, size: float, is_bold: bool) -> bool:
        """Convenience inverse of get_heading_level."""
        return self.get_heading_level(size, is_bold) is None

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _collect_stats(self) -> None:
        """Iterate every span in the document and accumulate FontStats."""
        for page in self._doc:
            blocks = page.get_text("dict", flags=fitz.TEXT_PRESERVE_WHITESPACE)[
                "blocks"
            ]
            for block in blocks:
                if block.get("type") != 0:  # 0 = text block
                    continue
                for line in block.get("lines", []):
                    for span in line.get("spans", []):
                        size = round(float(span.get("size", 0)), 1)
                        text = span.get("text", "")
                        flags = span.get("flags", 0)
                        is_bold = bool(flags & _BOLD_FLAG)
                        char_count = len(text.strip())

                        if char_count == 0:
                            continue

                        if size not in self._stats:
                            self._stats[size] = FontStats(size=size)
                        s = self._stats[size]
                        s.total_chars += char_count
                        s.span_count += 1
                        if is_bold:
                            s.bold_span_count += 1

    def _compute_body_size(self) -> None:
        """
        Identify the body text font size as the size with the most
        total characters across the document.
        """
        if not self._stats:
            return
        self._body_size = max(
            self._stats.values(), key=lambda s: s.total_chars
        ).size

    def _build_level_map(self) -> None:
        """
        Build the font-size → heading-level mapping.

        Only sizes strictly larger than body size (by more than the
        cluster tolerance) are eligible as headings.
        """
        if self._body_size is None:
            return

        # Collect candidate heading sizes
        candidates: List[float] = [
            size
            for size, stats in self._stats.items()
            if (
                size > self._body_size + _CLUSTER_TOLERANCE
                and stats.span_count >= _MIN_HEADING_OCCURRENCES
            )
        ]

        # Cluster nearby sizes
        candidates = _cluster_sizes(sorted(candidates, reverse=True), _CLUSTER_TOLERANCE)

        # Assign levels: largest size = H1
        for level, size in enumerate(candidates, start=1):
            self._size_to_level[size] = level


def _cluster_sizes(sizes: List[float], tolerance: float) -> List[float]:
    """
    Merge font sizes that are within `tolerance` points of each other into
    a single representative size (the average of the cluster).

    Input must be sorted descending.

    Example
    -------
    >>> _cluster_sizes([18.0, 17.8, 14.0, 12.0, 11.9], 0.5)
    [17.9, 14.0, 11.95]
    """
    if not sizes:
        return []

    clusters: List[List[float]] = [[sizes[0]]]
    for size in sizes[1:]:
        if abs(size - clusters[-1][-1]) <= tolerance:
            clusters[-1].append(size)
        else:
            clusters.append([size])

    return [round(sum(c) / len(c), 1) for c in clusters]
