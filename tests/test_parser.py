"""
tests/test_parser.py
---------------------
Tests for the PDF parser pipeline.

Test strategy
-------------
The parser has two layers of testing:

1. **Unit tests** — test each component in isolation using synthetic data
   (hand-crafted PyMuPDF-like dicts and ExtractedNode lists).  No real PDF
   required; no database required.

2. **Integration tests** — parse the real `ct200_manual.pdf` and assert
   structural invariants (hierarchy preserved, nodes have correct types,
   content_hash computed, etc.).  These run only if the PDF is present.

Unit tests are always fast and deterministic.
Integration tests prove the parser works on actual medical device content.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import List
from unittest.mock import MagicMock, patch

import pytest

from app.models.node import NodeType
from app.services.parser.extracted_node import ExtractedNode
from app.services.parser.hierarchy_builder import HierarchyBuilder, _count_nodes, _slugify

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

DATA_DIR = Path(__file__).parent.parent / "data"
CT200_PDF = DATA_DIR / "ct200_manual.pdf"
CT200_V2_PDF = DATA_DIR / "ct200_manual_v2.pdf"


def _make_heading(level: int, text: str, page: int = 1) -> ExtractedNode:
    return ExtractedNode(
        node_type=NodeType.HEADING, level=level, heading=text, page_number=page
    )


def _make_para(text: str, page: int = 1) -> ExtractedNode:
    return ExtractedNode(node_type=NodeType.PARAGRAPH, body=text, page_number=page)


def _make_table(body: str, page: int = 1) -> ExtractedNode:
    return ExtractedNode(node_type=NodeType.TABLE, body=body, page_number=page)


# ===========================================================================
# Unit tests — HierarchyBuilder
# ===========================================================================

class TestHierarchyBuilder:

    def test_single_root_heading(self) -> None:
        nodes = [_make_heading(1, "Introduction")]
        roots = HierarchyBuilder().build(nodes)
        assert len(roots) == 1
        assert roots[0].heading == "Introduction"
        assert roots[0].path == "1"
        assert roots[0].sequence_index == 0

    def test_two_root_headings(self) -> None:
        nodes = [_make_heading(1, "Chapter 1"), _make_heading(1, "Chapter 2")]
        roots = HierarchyBuilder().build(nodes)
        assert len(roots) == 2
        assert roots[0].path == "1"
        assert roots[1].path == "2"

    def test_paragraph_under_heading(self) -> None:
        nodes = [_make_heading(1, "Intro"), _make_para("Some text.")]
        roots = HierarchyBuilder().build(nodes)
        assert len(roots) == 1
        assert len(roots[0].children) == 1
        assert roots[0].children[0].node_type == NodeType.PARAGRAPH
        assert roots[0].children[0].path == "1.1"

    def test_nested_headings(self) -> None:
        nodes = [
            _make_heading(1, "Chapter 1"),
            _make_heading(2, "Section 1.1"),
            _make_heading(2, "Section 1.2"),
            _make_heading(1, "Chapter 2"),
        ]
        roots = HierarchyBuilder().build(nodes)
        assert len(roots) == 2
        assert len(roots[0].children) == 2   # two H2s under Chapter 1
        assert len(roots[1].children) == 0   # Chapter 2 has no children yet

    def test_paragraph_attaches_to_innermost_heading(self) -> None:
        nodes = [
            _make_heading(1, "Chapter 1"),
            _make_heading(2, "Section 1.1"),
            _make_para("Under 1.1"),
        ]
        roots = HierarchyBuilder().build(nodes)
        section = roots[0].children[0]
        assert section.heading == "Section 1.1"
        assert len(section.children) == 1
        assert section.children[0].body == "Under 1.1"

    def test_table_under_section(self) -> None:
        nodes = [
            _make_heading(1, "Safety"),
            _make_table("Col A | Col B\nVal 1 | Val 2"),
        ]
        roots = HierarchyBuilder().build(nodes)
        assert roots[0].children[0].node_type == NodeType.TABLE

    def test_three_level_deep_nesting(self) -> None:
        nodes = [
            _make_heading(1, "Part 1"),
            _make_heading(2, "Chapter 1.1"),
            _make_heading(3, "Section 1.1.1"),
            _make_para("Deep content"),
        ]
        roots = HierarchyBuilder().build(nodes)
        assert _count_nodes(roots) == 4
        deep = roots[0].children[0].children[0].children[0]
        assert deep.path == "1.1.1.1"

    def test_heading_resets_parent_correctly(self) -> None:
        """
        A new H2 after an H3 should attach to the H1, not the H3.
        """
        nodes = [
            _make_heading(1, "Chapter"),
            _make_heading(2, "Section A"),
            _make_heading(3, "Subsection A.1"),
            _make_heading(2, "Section B"),   # should be sibling of Section A
        ]
        roots = HierarchyBuilder().build(nodes)
        chapter = roots[0]
        assert len(chapter.children) == 2    # Section A and Section B
        assert chapter.children[1].heading == "Section B"

    def test_orphan_paragraphs_become_roots(self) -> None:
        """Paragraphs before any heading become root-level nodes."""
        nodes = [_make_para("Preamble"), _make_heading(1, "Chapter 1")]
        roots = HierarchyBuilder().build(nodes)
        assert len(roots) == 2
        assert roots[0].node_type == NodeType.PARAGRAPH

    def test_path_is_materialized_correctly(self) -> None:
        nodes = [
            _make_heading(1, "A"),
            _make_heading(2, "B"),
            _make_heading(2, "C"),
            _make_para("p"),
        ]
        roots = HierarchyBuilder().build(nodes)
        # B = 1.1, C = 1.2, p = 1.2.1
        b = roots[0].children[0]
        c = roots[0].children[1]
        assert b.path == "1.1"
        assert c.path == "1.2"
        assert c.children[0].path == "1.2.1"

    def test_logical_node_id_is_slugified(self) -> None:
        nodes = [_make_heading(1, "3.2 Safety & Warnings!")]
        roots = HierarchyBuilder().build(nodes)
        lni = roots[0].logical_node_id
        # Should be lowercase, no special chars
        assert lni == _slugify("3.2 Safety & Warnings!")

    def test_content_hash_differs_for_different_content(self) -> None:
        n1 = _make_para("Hello world")
        n2 = _make_para("Different text")
        assert n1.content_hash != n2.content_hash

    def test_content_hash_stable_for_same_content(self) -> None:
        n1 = _make_para("Hello world")
        n2 = _make_para("Hello world")
        assert n1.content_hash == n2.content_hash

    def test_content_hash_ignores_trailing_whitespace(self) -> None:
        n1 = _make_para("Hello world  ")
        n2 = _make_para("Hello world")
        assert n1.content_hash == n2.content_hash

    def test_empty_input(self) -> None:
        roots = HierarchyBuilder().build([])
        assert roots == []


# ===========================================================================
# Unit tests — Slug helper
# ===========================================================================

class TestSlugify:
    def test_basic(self) -> None:
        assert _slugify("Hello World") == "hello-world"

    def test_numbers(self) -> None:
        assert _slugify("3.2 Safety") == "3-2-safety"

    def test_special_chars(self) -> None:
        assert "!" not in _slugify("Warnings!")
        assert "&" not in _slugify("Safety & Health")

    def test_max_length(self) -> None:
        long = "a" * 100
        assert len(_slugify(long)) <= 80


# ===========================================================================
# Integration tests — real PDF
# ===========================================================================

@pytest.mark.skipif(
    not CT200_PDF.exists(),
    reason="ct200_manual.pdf not present in data/",
)
class TestCT200Parser:
    """
    Parse the actual CT200 manual and assert structural invariants.
    These tests are deliberately structural, not content-specific, so they
    remain valid even if the manual content changes between versions.
    """

    @pytest.fixture(scope="class")
    @classmethod
    def roots(cls, tmp_path_factory):
        """Parse once per test class — PDF parsing is expensive."""
        from app.services.parser import parse_to_nodes
        return parse_to_nodes(CT200_PDF)

    def test_produces_nodes(self, roots) -> None:
        total = _count_nodes(roots)
        assert total > 0, "Parser produced no nodes from the PDF."

    def test_has_heading_nodes(self, roots) -> None:
        def find_headings(nodes):
            result = []
            for n in nodes:
                if n.node_type == NodeType.HEADING:
                    result.append(n)
                result.extend(find_headings(n.children))
            return result

        headings = find_headings(roots)
        assert len(headings) > 0, "No heading nodes found."

    def test_heading_levels_are_positive_integers(self, roots) -> None:
        def check(nodes):
            for n in nodes:
                if n.node_type == NodeType.HEADING:
                    assert n.level is not None and n.level >= 1
                check(n.children)
        check(roots)

    def test_all_paths_are_set(self, roots) -> None:
        def check(nodes):
            for n in nodes:
                assert n.path != "", f"Node has empty path: {n}"
                check(n.children)
        check(roots)

    def test_all_logical_node_ids_are_set(self, roots) -> None:
        def check(nodes):
            for n in nodes:
                assert n.logical_node_id != "", f"Node has empty logical_node_id: {n}"
                check(n.children)
        check(roots)

    def test_all_content_hashes_are_64_chars(self, roots) -> None:
        def check(nodes):
            for n in nodes:
                assert len(n.content_hash) == 64, f"Bad hash on {n}"
                check(n.children)
        check(roots)

    def test_paths_are_unique_within_version(self, roots) -> None:
        def collect_paths(nodes):
            paths = []
            for n in nodes:
                paths.append(n.path)
                paths.extend(collect_paths(n.children))
            return paths

        all_paths = collect_paths(roots)
        assert len(all_paths) == len(set(all_paths)), "Duplicate paths detected."

    def test_children_paths_are_prefixed_by_parent(self, roots) -> None:
        def check(nodes, parent_path=None):
            for n in nodes:
                if parent_path:
                    assert n.path.startswith(parent_path + "."), (
                        f"Child path {n.path!r} not prefixed by parent {parent_path!r}"
                    )
                check(n.children, parent_path=n.path)
        check(roots)

    def test_sequence_indexes_are_contiguous(self, roots) -> None:
        """Siblings should have contiguous 0-based sequence indexes."""
        def check(nodes):
            for i, n in enumerate(nodes):
                assert n.sequence_index == i
                check(n.children)
        check(roots)

    def test_page_numbers_are_positive(self, roots) -> None:
        def check(nodes):
            for n in nodes:
                assert n.page_number >= 1
                check(n.children)
        check(roots)

    def test_tables_have_pipe_delimited_body(self, roots) -> None:
        def find_tables(nodes):
            result = []
            for n in nodes:
                if n.node_type == NodeType.TABLE:
                    result.append(n)
                result.extend(find_tables(n.children))
            return result

        tables = find_tables(roots)
        for t in tables:
            assert t.body is not None
            # Table body should contain pipe delimiters
            assert "|" in t.body, f"Table body has no pipe delimiter: {t.body[:100]}"
