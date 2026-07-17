"""
tests/test_hierarchy.py
------------------------
Tests for the HierarchyReconstructionService.

Test strategy
-------------
All tests operate on hand-crafted ExtractedNode trees so they run
instantly without a PDF file or database.  The integration test
(against the real CT200 PDF) is skipped if the file is absent.

Each test documents the specific assumption from the service it exercises.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import List

import pytest

from app.models.node import NodeType
from app.services.hierarchy import HierarchyReconstructionService, SectionNode
from app.services.parser.extracted_node import ExtractedNode

# ---------------------------------------------------------------------------
# Helpers to build synthetic ExtractedNode trees
# ---------------------------------------------------------------------------

def h(level: int, text: str, page: int = 1, children: list | None = None) -> ExtractedNode:
    """Shorthand for a HEADING ExtractedNode."""
    node = ExtractedNode(
        node_type=NodeType.HEADING,
        level=level,
        heading=text,
        page_number=page,
    )
    node.children = children or []
    return node


def para(text: str, page: int = 1) -> ExtractedNode:
    """Shorthand for a PARAGRAPH ExtractedNode."""
    return ExtractedNode(node_type=NodeType.PARAGRAPH, body=text, page_number=page)


def table(body: str, page: int = 1) -> ExtractedNode:
    """Shorthand for a TABLE ExtractedNode."""
    return ExtractedNode(node_type=NodeType.TABLE, body=body, page_number=page)


def li(text: str, page: int = 1) -> ExtractedNode:
    """Shorthand for a LIST_ITEM ExtractedNode."""
    return ExtractedNode(node_type=NodeType.LIST_ITEM, body=text, page_number=page)


def reconstruct(roots: List[ExtractedNode]) -> List[SectionNode]:
    return HierarchyReconstructionService().reconstruct(roots)


# ===========================================================================
# Core reconstruction
# ===========================================================================

class TestBasicReconstruction:

    def test_single_heading_no_body(self) -> None:
        sections = reconstruct([h(1, "Introduction")])
        assert len(sections) == 1
        assert sections[0].heading == "Introduction"
        assert sections[0].level == 1
        assert sections[0].body == ""

    def test_heading_with_body_paragraph(self) -> None:
        """ASSUMPTION 1 + 2: paragraphs become body, not child sections."""
        root = h(1, "Safety", children=[
            para("Read this carefully."),
        ])
        sections = reconstruct([root])
        assert len(sections) == 1
        section = sections[0]
        assert "Read this carefully." in section.body
        assert section.children == []

    def test_heading_with_multiple_paragraphs(self) -> None:
        root = h(1, "Overview", children=[
            para("First paragraph."),
            para("Second paragraph."),
        ])
        sections = reconstruct([root])
        body = sections[0].body
        assert "First paragraph." in body
        assert "Second paragraph." in body

    def test_table_becomes_body(self) -> None:
        """Tables are body content, not sub-sections."""
        root = h(1, "Specifications", children=[
            table("Voltage | 100V\nCurrent | 2A"),
        ])
        sections = reconstruct([root])
        assert "Voltage" in sections[0].body

    def test_list_items_become_body(self) -> None:
        root = h(1, "Features", children=[
            li("• Item one"),
            li("• Item two"),
        ])
        sections = reconstruct([root])
        assert "Item one" in sections[0].body
        assert "Item two" in sections[0].body

    def test_sub_heading_becomes_child_section(self) -> None:
        """ASSUMPTION 1: sub-headings become children, not body."""
        root = h(1, "Safety", children=[
            h(2, "Contraindications"),
            h(2, "Warnings"),
        ])
        sections = reconstruct([root])
        assert len(sections[0].children) == 2
        assert sections[0].children[0].heading == "Contraindications"
        assert sections[0].children[1].heading == "Warnings"

    def test_mixed_body_and_children(self) -> None:
        """Body precedes sub-sections; only direct non-heading content → body."""
        root = h(1, "Chapter 1", children=[
            para("Chapter intro text."),
            h(2, "Section 1.1"),
            h(2, "Section 1.2"),
        ])
        sections = reconstruct([root])
        assert "Chapter intro text." in sections[0].body
        assert len(sections[0].children) == 2

    def test_three_level_nesting(self) -> None:
        root = h(1, "Part A", children=[
            h(2, "Chapter 1", children=[
                h(3, "Section 1.1"),
            ]),
        ])
        sections = reconstruct([root])
        ch = sections[0].children[0]
        sec = ch.children[0]
        assert sec.heading == "Section 1.1"
        assert sec.level == 3

    def test_multiple_root_sections(self) -> None:
        sections = reconstruct([h(1, "Part 1"), h(1, "Part 2")])
        assert len(sections) == 2
        assert sections[0].heading == "Part 1"
        assert sections[1].heading == "Part 2"

    def test_empty_input(self) -> None:
        sections = reconstruct([])
        assert sections == []


# ===========================================================================
# ASSUMPTION 3 — Orphan prevention
# ===========================================================================

class TestOrphanPrevention:

    def test_paragraph_before_first_heading_becomes_synthetic_root(self) -> None:
        """
        Content before the first heading must not be lost.
        It becomes a synthetic root at level=0.
        """
        inputs = [
            para("Preamble text here."),
            h(1, "Chapter 1"),
        ]
        sections = reconstruct(inputs)
        # Synthetic root should be first
        assert sections[0].is_synthetic_root
        assert "Preamble text here." in sections[0].body

    def test_synthetic_root_level_is_zero(self) -> None:
        inputs = [para("Orphan."), h(1, "Real Section")]
        sections = reconstruct(inputs)
        assert sections[0].level == 0

    def test_synthetic_root_node_id(self) -> None:
        inputs = [para("Orphan."), h(1, "Section")]
        sections = reconstruct(inputs)
        assert sections[0].node_id == "__root__"

    def test_no_synthetic_root_when_no_orphans(self) -> None:
        """If the document starts with a heading, no synthetic root is created."""
        inputs = [h(1, "Chapter 1"), h(1, "Chapter 2")]
        sections = reconstruct(inputs)
        assert not sections[0].is_synthetic_root

    def test_multiple_orphan_nodes_merged(self) -> None:
        """Multiple orphan nodes → single synthetic root with all content."""
        inputs = [
            para("Disclaimer."),
            table("Col | Val\nA | B"),
            h(1, "Chapter 1"),
        ]
        sections = reconstruct(inputs)
        synthetic = sections[0]
        assert "Disclaimer." in synthetic.body
        assert "Col" in synthetic.body


# ===========================================================================
# ASSUMPTION 4 — Duplicate heading handling
# ===========================================================================

class TestDuplicateHeadings:

    def test_two_root_headings_with_same_text(self) -> None:
        """
        ASSUMPTION 4: first occurrence gets base slug, second gets -2 suffix.
        """
        sections = reconstruct([h(1, "Introduction"), h(1, "Introduction")])
        ids = [s.node_id for s in sections]
        assert ids[0] == "introduction"
        assert ids[1] == "introduction-2"

    def test_three_duplicate_headings(self) -> None:
        sections = reconstruct([
            h(1, "Appendix"),
            h(1, "Appendix"),
            h(1, "Appendix"),
        ])
        ids = [s.node_id for s in sections]
        assert ids[0] == "appendix"
        assert ids[1] == "appendix-2"
        assert ids[2] == "appendix-3"

    def test_same_text_under_different_parents_not_duplicated(self) -> None:
        """
        ASSUMPTION 4: scoping to full path means "safety/intro" and
        "warnings/intro" are independent — no counter suffix needed.
        """
        root1 = h(1, "Safety", children=[h(2, "Introduction")])
        root2 = h(1, "Warnings", children=[h(2, "Introduction")])
        sections = reconstruct([root1, root2])

        intro1 = sections[0].children[0]
        intro2 = sections[1].children[0]

        # Both have the slug "introduction" but under different parents
        assert "introduction" in intro1.node_id
        assert "introduction" in intro2.node_id
        # They should NOT have a -2 suffix
        assert not intro2.node_id.endswith("-2"), (
            f"Expected no -2 suffix; got {intro2.node_id!r}"
        )

    def test_all_node_ids_are_unique_globally(self) -> None:
        """No two sections in the entire tree share a node_id."""
        roots = [
            h(1, "Safety", children=[
                h(2, "Introduction"),
                h(2, "Introduction"),
            ]),
            h(1, "Safety"),  # duplicate at root level
        ]
        sections = reconstruct(roots)

        all_ids: list[str] = []

        def collect(nodes):
            for s in nodes:
                all_ids.append(s.node_id)
                collect(s.children)

        collect(sections)
        assert len(all_ids) == len(set(all_ids)), f"Duplicate IDs found: {all_ids}"


# ===========================================================================
# SHA-256 hashing
# ===========================================================================

class TestContentHash:

    def test_hash_is_64_hex_chars(self) -> None:
        sections = reconstruct([h(1, "Safety")])
        h_val = sections[0].content_hash
        assert len(h_val) == 64
        assert all(c in "0123456789abcdef" for c in h_val)

    def test_hash_changes_when_heading_changes(self) -> None:
        s1 = reconstruct([h(1, "Safety")])[0]
        s2 = reconstruct([h(1, "Security")])[0]
        assert s1.content_hash != s2.content_hash

    def test_hash_changes_when_body_changes(self) -> None:
        r1 = h(1, "Safety", children=[para("Original body.")])
        r2 = h(1, "Safety", children=[para("Modified body.")])
        s1, s2 = reconstruct([r1])[0], reconstruct([r2])[0]
        assert s1.content_hash != s2.content_hash

    def test_hash_stable_for_identical_content(self) -> None:
        r1 = h(1, "Safety", children=[para("Same body.")])
        r2 = h(1, "Safety", children=[para("Same body.")])
        s1, s2 = reconstruct([r1])[0], reconstruct([r2])[0]
        assert s1.content_hash == s2.content_hash

    def test_hash_ignores_trailing_whitespace(self) -> None:
        r1 = h(1, "Safety", children=[para("Body text  ")])
        r2 = h(1, "Safety", children=[para("Body text")])
        s1, s2 = reconstruct([r1])[0], reconstruct([r2])[0]
        assert s1.content_hash == s2.content_hash

    def test_hash_is_sha256(self) -> None:
        """Verify the hash algorithm is actually SHA-256."""
        sections = reconstruct([h(1, "Test")])[0]
        # "Test" heading, empty body → hash of "Test"
        expected = hashlib.sha256("Test".encode()).hexdigest()
        assert sections.content_hash == expected


# ===========================================================================
# Structural invariants
# ===========================================================================

class TestStructuralInvariants:

    def test_parent_reference_is_set(self) -> None:
        root = h(1, "Safety", children=[h(2, "Contraindications")])
        sections = reconstruct([root])
        child = sections[0].children[0]
        assert child.parent is sections[0]

    def test_root_has_no_parent(self) -> None:
        sections = reconstruct([h(1, "Chapter 1")])
        assert sections[0].parent is None

    def test_parent_node_id_matches_parent(self) -> None:
        root = h(1, "Safety", children=[h(2, "Sub")])
        sections = reconstruct([root])
        parent = sections[0]
        child = parent.children[0]
        assert child.parent_node_id == parent.node_id

    def test_paths_are_unique(self) -> None:
        roots = [
            h(1, "A", children=[h(2, "A1"), h(2, "A2")]),
            h(1, "B", children=[h(2, "B1")]),
        ]
        sections = reconstruct(roots)
        all_paths: list[str] = []

        def collect(nodes):
            for s in nodes:
                all_paths.append(s.path)
                collect(s.children)

        collect(sections)
        assert len(all_paths) == len(set(all_paths))

    def test_sequence_indexes_are_contiguous(self) -> None:
        sections = reconstruct([h(1, "A"), h(1, "B"), h(1, "C")])
        for i, s in enumerate(sections):
            assert s.sequence_index == i

    def test_child_sequence_indexes_contiguous(self) -> None:
        root = h(1, "Parent", children=[h(2, "X"), h(2, "Y"), h(2, "Z")])
        sections = reconstruct([root])
        for i, child in enumerate(sections[0].children):
            assert child.sequence_index == i

    def test_walk_visits_all_nodes(self) -> None:
        root = h(1, "A", children=[
            h(2, "A1", children=[h(3, "A1a")]),
            h(2, "A2"),
        ])
        sections = reconstruct([root])
        visited = list(sections[0].walk())
        assert len(visited) == 4  # A, A1, A1a, A2

    def test_page_number_preserved(self) -> None:
        sections = reconstruct([h(1, "Safety", page=5)])
        assert sections[0].page_number == 5


# ===========================================================================
# ASSUMPTION 5 — Empty heading demotion
# ===========================================================================

class TestEmptyHeadingDemotion:

    def test_whitespace_only_heading_does_not_crash(self) -> None:
        """A heading with only whitespace must not crash the service."""
        node = ExtractedNode(
            node_type=NodeType.HEADING,
            level=1,
            heading="   ",
            page_number=1,
        )
        # Should not raise
        sections = reconstruct([node])
        # The empty heading is demoted; it still produces one node
        assert len(sections) == 1

    def test_none_heading_does_not_crash(self) -> None:
        node = ExtractedNode(
            node_type=NodeType.HEADING,
            level=1,
            heading=None,
            page_number=1,
        )
        sections = reconstruct([node])
        assert len(sections) == 1


# ===========================================================================
# Integration — real PDF (skipped if absent)
# ===========================================================================

CT200_PDF = Path(__file__).parent.parent / "data" / "ct200_manual.pdf"


@pytest.mark.skipif(
    not CT200_PDF.exists(),
    reason="ct200_manual.pdf not present in data/",
)
class TestCT200Hierarchy:

    @pytest.fixture(scope="class")
    @classmethod
    def sections(cls, tmp_path_factory):
        from app.services.parser import parse_to_nodes
        roots = parse_to_nodes(CT200_PDF)
        return HierarchyReconstructionService().reconstruct(roots)

    def test_produces_sections(self, sections) -> None:
        assert len(sections) > 0

    def test_all_node_ids_unique(self, sections) -> None:
        all_ids: list[str] = []
        for s in sections:
            for n in s.walk():
                all_ids.append(n.node_id)
        assert len(all_ids) == len(set(all_ids)), "Duplicate node IDs in real document."

    def test_all_hashes_are_64_chars(self, sections) -> None:
        for s in sections:
            for n in s.walk():
                assert len(n.content_hash) == 64

    def test_parent_references_consistent(self, sections) -> None:
        """Every non-root section's parent.node_id == section.parent_node_id."""
        for s in sections:
            for n in s.walk():
                if n.parent is not None:
                    assert n.parent.node_id == n.parent_node_id

    def test_paths_unique_across_tree(self, sections) -> None:
        all_paths: list[str] = []
        for s in sections:
            for n in s.walk():
                all_paths.append(n.path)
        assert len(all_paths) == len(set(all_paths))

    def test_heading_nodes_have_headings(self, sections) -> None:
        for s in sections:
            for n in s.walk():
                if not n.is_synthetic_root:
                    assert n.heading is not None and n.heading.strip()

    def test_levels_are_positive(self, sections) -> None:
        for s in sections:
            for n in s.walk():
                if not n.is_synthetic_root:
                    assert n.level >= 1
