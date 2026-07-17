"""
tests/test_models.py
---------------------
Integration tests for the ORM model layer.

These tests exercise the actual SQL emitted by SQLAlchemy against a
real (in-memory) SQLite database.  They verify:
  - All tables are created without errors.
  - FKs, unique constraints, and cascade deletes behave correctly.
  - Relationships are navigable from both sides.
  - The materialized path and self-referential node tree work end-to-end.

The `db_session` fixture (from conftest.py) provides an isolated
in-memory database that is created fresh for each test function.
"""

from __future__ import annotations

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.document import Document, DocumentVersion, ParseStatus
from app.models.node import Node, NodeType
from app.models.selection import Selection, SelectionNode


# ---------------------------------------------------------------------------
# Helper factories
# ---------------------------------------------------------------------------

def make_document(db: Session, name: str = "CT200 Manual") -> Document:
    doc = Document(name=name)
    db.add(doc)
    db.flush()
    return doc


def make_version(
    db: Session,
    document: Document,
    version_number: int = 1,
    sha256_hash: str | None = "a" * 64,
) -> DocumentVersion:
    version = DocumentVersion(
        document_id=document.id,
        version_number=version_number,
        source_filename="ct200_v1.pdf",
        sha256_hash=sha256_hash,
        parse_status=ParseStatus.PENDING,
    )
    db.add(version)
    db.flush()
    return version


def make_node(
    db: Session,
    version: DocumentVersion,
    *,
    path: str = "1",
    heading: str | None = "Introduction",
    level: int | None = 1,
    body: str = "Intro body text.",
    content_hash: str = "b" * 64,
    parent_id: int | None = None,
    sequence_index: int = 0,
    node_type: NodeType = NodeType.HEADING,
    logical_node_id: str = "1-introduction",
) -> Node:
    node = Node(
        version_id=version.id,
        logical_node_id=logical_node_id,
        parent_id=parent_id,
        path=path,
        sequence_index=sequence_index,
        node_type=node_type,
        heading=heading,
        level=level,
        body=body,
        content_hash=content_hash,
    )
    db.add(node)
    db.flush()
    return node


# ===========================================================================
# Document tests
# ===========================================================================

class TestDocument:
    def test_create_document(self, db_session: Session) -> None:
        doc = make_document(db_session)
        assert doc.id is not None
        assert doc.name == "CT200 Manual"
        assert doc.created_at is not None

    def test_document_versions_relationship(self, db_session: Session) -> None:
        doc = make_document(db_session)
        v1 = make_version(db_session, doc, version_number=1, sha256_hash="a" * 64)
        v2 = make_version(db_session, doc, version_number=2, sha256_hash="b" * 64)
        db_session.commit()

        fetched = db_session.get(Document, doc.id)
        assert fetched is not None
        assert len(fetched.versions) == 2
        # Ordered by version_number
        assert fetched.versions[0].version_number == 1
        assert fetched.versions[1].version_number == 2

    def test_cascade_delete_versions(self, db_session: Session) -> None:
        doc = make_document(db_session)
        make_version(db_session, doc)
        db_session.commit()

        db_session.delete(doc)
        db_session.commit()

        result = db_session.query(DocumentVersion).all()
        assert result == [], "Versions should be cascade-deleted with the document."


# ===========================================================================
# DocumentVersion tests
# ===========================================================================

class TestDocumentVersion:
    def test_unique_version_number_per_document(self, db_session: Session) -> None:
        doc = make_document(db_session)
        make_version(db_session, doc, version_number=1, sha256_hash="a" * 64)
        db_session.commit()

        with pytest.raises(IntegrityError):
            make_version(db_session, doc, version_number=1, sha256_hash="c" * 64)
            db_session.commit()

    def test_unique_sha256_per_document(self, db_session: Session) -> None:
        doc = make_document(db_session)
        hash_val = "d" * 64
        make_version(db_session, doc, version_number=1, sha256_hash=hash_val)
        db_session.commit()

        with pytest.raises(IntegrityError):
            make_version(db_session, doc, version_number=2, sha256_hash=hash_val)
            db_session.commit()

    def test_same_hash_different_documents_allowed(self, db_session: Session) -> None:
        doc1 = make_document(db_session, name="Doc A")
        doc2 = make_document(db_session, name="Doc B")
        hash_val = "e" * 64
        make_version(db_session, doc1, version_number=1, sha256_hash=hash_val)
        make_version(db_session, doc2, version_number=1, sha256_hash=hash_val)
        db_session.commit()  # Should not raise

    def test_parse_status_default(self, db_session: Session) -> None:
        doc = make_document(db_session)
        version = DocumentVersion(document_id=doc.id, version_number=1)
        db_session.add(version)
        db_session.commit()

        fetched = db_session.get(DocumentVersion, version.id)
        assert fetched.parse_status == ParseStatus.PENDING


# ===========================================================================
# Node tests
# ===========================================================================

class TestNode:
    def test_create_root_node(self, db_session: Session) -> None:
        doc = make_document(db_session)
        version = make_version(db_session, doc)
        node = make_node(db_session, version)
        db_session.commit()

        fetched = db_session.get(Node, node.id)
        assert fetched is not None
        assert fetched.path == "1"
        assert fetched.parent_id is None
        assert fetched.level == 1

    def test_parent_child_relationship(self, db_session: Session) -> None:
        doc = make_document(db_session)
        version = make_version(db_session, doc)

        parent = make_node(
            db_session, version,
            path="1", heading="Chapter 1", level=1,
            logical_node_id="1-chapter1",
        )
        child = make_node(
            db_session, version,
            path="1.1", heading="Section 1.1", level=2,
            parent_id=parent.id, sequence_index=0,
            logical_node_id="1.1-section",
        )
        grandchild = make_node(
            db_session, version,
            path="1.1.1", heading=None, level=None,
            node_type=NodeType.PARAGRAPH,
            parent_id=child.id, sequence_index=0,
            logical_node_id="1.1.1-para",
            body="Some paragraph text.",
        )
        db_session.commit()

        # Navigate up the tree from grandchild
        fetched_gc = db_session.get(Node, grandchild.id)
        assert fetched_gc.parent.id == child.id
        assert fetched_gc.parent.parent.id == parent.id

        # Navigate down the tree from parent
        fetched_parent = db_session.get(Node, parent.id)
        assert len(fetched_parent.children) == 1
        assert fetched_parent.children[0].id == child.id

    def test_cascade_delete_children(self, db_session: Session) -> None:
        doc = make_document(db_session)
        version = make_version(db_session, doc)
        parent = make_node(
            db_session, version, path="1", logical_node_id="1-root"
        )
        make_node(
            db_session, version, path="1.1", parent_id=parent.id,
            logical_node_id="1.1-child"
        )
        db_session.commit()

        db_session.delete(parent)
        db_session.commit()

        remaining = db_session.query(Node).all()
        assert remaining == [], "Child nodes should be cascade-deleted."

    def test_subtree_query_via_path_like(self, db_session: Session) -> None:
        """Verify the materialized path pattern works for subtree queries."""
        doc = make_document(db_session)
        version = make_version(db_session, doc)
        make_node(db_session, version, path="1", logical_node_id="1")
        make_node(db_session, version, path="1.1", parent_id=None, logical_node_id="1.1")
        make_node(db_session, version, path="1.2", parent_id=None, logical_node_id="1.2")
        make_node(db_session, version, path="2", logical_node_id="2")
        db_session.commit()

        # All descendants of node "1"
        results = (
            db_session.query(Node)
            .filter(Node.path.like("1.%"))
            .all()
        )
        paths = {n.path for n in results}
        assert paths == {"1.1", "1.2"}
        assert "2" not in paths


# ===========================================================================
# Selection / SelectionNode tests
# ===========================================================================

class TestSelection:
    def test_create_selection(self, db_session: Session) -> None:
        doc = make_document(db_session)
        version = make_version(db_session, doc)
        sel = Selection(version_id=version.id, name="Safety Warnings")
        db_session.add(sel)
        db_session.commit()

        fetched = db_session.get(Selection, sel.id)
        assert fetched is not None
        assert fetched.name == "Safety Warnings"
        assert fetched.version_id == version.id

    def test_unique_name_per_version(self, db_session: Session) -> None:
        doc = make_document(db_session)
        version = make_version(db_session, doc)
        db_session.add(Selection(version_id=version.id, name="My Selection"))
        db_session.commit()

        with pytest.raises(IntegrityError):
            db_session.add(Selection(version_id=version.id, name="My Selection"))
            db_session.commit()

    def test_add_nodes_to_selection(self, db_session: Session) -> None:
        doc = make_document(db_session)
        version = make_version(db_session, doc)
        node1 = make_node(db_session, version, path="1", logical_node_id="1")
        node2 = make_node(
            db_session, version, path="2",
            logical_node_id="2", content_hash="c" * 64,
        )
        sel = Selection(version_id=version.id, name="Test Selection")
        db_session.add(sel)
        db_session.flush()

        db_session.add(SelectionNode(selection_id=sel.id, node_id=node1.id))
        db_session.add(SelectionNode(selection_id=sel.id, node_id=node2.id))
        db_session.commit()

        fetched_sel = db_session.get(Selection, sel.id)
        assert len(fetched_sel.selection_nodes) == 2
        node_ids = {sn.node_id for sn in fetched_sel.selection_nodes}
        assert node_ids == {node1.id, node2.id}

    def test_cascade_delete_selection_removes_bridge_rows(
        self, db_session: Session
    ) -> None:
        doc = make_document(db_session)
        version = make_version(db_session, doc)
        node = make_node(db_session, version, path="1", logical_node_id="1")
        sel = Selection(version_id=version.id, name="To Be Deleted")
        db_session.add(sel)
        db_session.flush()
        db_session.add(SelectionNode(selection_id=sel.id, node_id=node.id))
        db_session.commit()

        db_session.delete(sel)
        db_session.commit()

        bridge_rows = db_session.query(SelectionNode).all()
        assert bridge_rows == [], "SelectionNode rows should cascade-delete with Selection."

    def test_cascade_delete_node_removes_bridge_rows(
        self, db_session: Session
    ) -> None:
        doc = make_document(db_session)
        version = make_version(db_session, doc)
        node = make_node(db_session, version, path="1", logical_node_id="1")
        sel = Selection(version_id=version.id, name="Sel")
        db_session.add(sel)
        db_session.flush()
        db_session.add(SelectionNode(selection_id=sel.id, node_id=node.id))
        db_session.commit()

        db_session.delete(node)
        db_session.commit()

        bridge_rows = db_session.query(SelectionNode).all()
        assert bridge_rows == [], "SelectionNode rows should cascade-delete with Node."
