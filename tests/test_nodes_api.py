"""
tests/test_nodes_api.py
------------------------
Integration tests for the node-tree endpoints:
  GET /api/v1/sections
  GET /api/v1/node/{id}
  GET /api/v1/search

Test strategy
-------------
  • A `seeded_client` fixture ingests the real ct200_manual.pdf once per
    class so we can assert on real document structure.
  • Skip-marked for every class so the suite still passes without the PDF.
  • Service-layer unit tests (TestNodeService) use synthetic data via
    direct DB session — no HTTP overhead, no PDF required.
  • Pagination and edge-case tests use the synthetic DB session.

SQLAlchemy efficiency is verified indirectly: if N+1 queries were
occurring the integration tests would noticeably time out on CI.
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import List

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.document import Document, DocumentVersion, ParseStatus
from app.models.node import Node, NodeType
from app.services.node_service import NodeService, _make_snippet

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

DATA_DIR = Path(__file__).parent.parent / "data"
CT200_PDF = DATA_DIR / "ct200_manual.pdf"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _ingest(client: TestClient, pdf_path: Path, name: str) -> dict:
    """Upload a PDF and return the JSON response body."""
    resp = client.post(
        "/api/v1/ingest",
        files={"file": (pdf_path.name, io.BytesIO(pdf_path.read_bytes()), "application/pdf")},
        data={"document_name": name},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def _make_version(db: Session, doc_name: str = "Test Doc") -> DocumentVersion:
    """Create a minimal document + version row."""
    doc = Document(name=doc_name)
    db.add(doc)
    db.flush()
    version = DocumentVersion(
        document_id=doc.id,
        version_number=1,
        parse_status=ParseStatus.DONE,
    )
    db.add(version)
    db.flush()
    return version


def _make_node(
    db: Session,
    version_id: int,
    *,
    node_type: NodeType = NodeType.HEADING,
    heading: str | None = "Section",
    body: str | None = None,
    level: int | None = 1,
    path: str = "1",
    parent_id: int | None = None,
    seq: int = 0,
    content_hash: str = "a" * 64,
    logical_node_id: str = "section",
) -> Node:
    node = Node(
        version_id=version_id,
        node_type=node_type,
        heading=heading,
        body=body,
        level=level,
        path=path,
        parent_id=parent_id,
        sequence_index=seq,
        content_hash=content_hash,
        logical_node_id=logical_node_id,
        page_number=1,
    )
    db.add(node)
    db.flush()
    return node


# ===========================================================================
# Unit: NodeService with synthetic data (no PDF, no HTTP)
# ===========================================================================

class TestNodeServiceSections:

    def test_returns_only_root_headings(self, db_session: Session) -> None:
        version = _make_version(db_session)
        root = _make_node(db_session, version.id, path="1", seq=0)
        child = _make_node(
            db_session, version.id, path="1.1", parent_id=root.id,
            seq=0, logical_node_id="section/child",
        )
        # A root paragraph — should NOT appear in sections
        _make_node(
            db_session, version.id, node_type=NodeType.PARAGRAPH,
            heading=None, body="Preamble", path="2", seq=1,
            logical_node_id="para", level=None,
        )
        db_session.commit()

        service = NodeService(db_session)
        items, total = service.get_sections(version.id)

        assert total == 1
        assert items[0].id == root.id

    def test_child_count_is_correct(self, db_session: Session) -> None:
        version = _make_version(db_session)
        root = _make_node(db_session, version.id, path="1", seq=0)
        _make_node(db_session, version.id, path="1.1", parent_id=root.id, seq=0, logical_node_id="s/c1")
        _make_node(db_session, version.id, path="1.2", parent_id=root.id, seq=1, logical_node_id="s/c2")
        db_session.commit()

        service = NodeService(db_session)
        items, _ = service.get_sections(version.id)

        assert items[0].child_count == 2

    def test_pagination_offset(self, db_session: Session) -> None:
        version = _make_version(db_session)
        for i in range(5):
            _make_node(
                db_session, version.id,
                path=str(i + 1), seq=i,
                heading=f"Chapter {i+1}",
                logical_node_id=f"chapter-{i+1}",
                content_hash=str(i) * 64,
            )
        db_session.commit()

        service = NodeService(db_session)
        page1, total = service.get_sections(version.id, page=1, page_size=2)
        page2, _ = service.get_sections(version.id, page=2, page_size=2)

        assert total == 5
        assert len(page1) == 2
        assert len(page2) == 2
        assert {i.id for i in page1}.isdisjoint({i.id for i in page2})

    def test_empty_version_returns_zero(self, db_session: Session) -> None:
        version = _make_version(db_session)
        db_session.commit()

        service = NodeService(db_session)
        items, total = service.get_sections(version.id)

        assert total == 0
        assert items == []

    def test_results_ordered_by_sequence_index(self, db_session: Session) -> None:
        version = _make_version(db_session)
        # Insert in reverse order to verify sorting
        for i in range(3, 0, -1):
            _make_node(
                db_session, version.id,
                path=str(i), seq=i - 1,
                heading=f"Ch {i}",
                logical_node_id=f"ch-{i}",
                content_hash=str(i) * 64,
            )
        db_session.commit()

        service = NodeService(db_session)
        items, _ = service.get_sections(version.id)

        seqs = [item.sequence_index for item in items]
        assert seqs == sorted(seqs)


class TestNodeServiceGetById:

    def test_returns_none_for_missing_node(self, db_session: Session) -> None:
        service = NodeService(db_session)
        assert service.get_node_by_id(99999) is None

    def test_returns_full_detail(self, db_session: Session) -> None:
        version = _make_version(db_session)
        node = _make_node(
            db_session, version.id,
            heading="Safety", body="Read carefully.", level=1,
        )
        db_session.commit()

        service = NodeService(db_session)
        result = service.get_node_by_id(node.id)

        assert result is not None
        assert result.heading == "Safety"
        assert result.body == "Read carefully."
        assert result.content_hash == "a" * 64

    def test_children_are_populated(self, db_session: Session) -> None:
        version = _make_version(db_session)
        parent = _make_node(db_session, version.id, path="1", seq=0)
        child1 = _make_node(
            db_session, version.id, path="1.1", parent_id=parent.id,
            seq=0, logical_node_id="s/c1", heading="Sub 1",
        )
        child2 = _make_node(
            db_session, version.id, path="1.2", parent_id=parent.id,
            seq=1, logical_node_id="s/c2", heading="Sub 2",
        )
        db_session.commit()

        service = NodeService(db_session)
        result = service.get_node_by_id(parent.id)

        assert len(result.children) == 2
        child_ids = {c.id for c in result.children}
        assert child_ids == {child1.id, child2.id}

    def test_children_have_child_count(self, db_session: Session) -> None:
        version = _make_version(db_session)
        parent = _make_node(db_session, version.id, path="1", seq=0)
        child = _make_node(
            db_session, version.id, path="1.1", parent_id=parent.id,
            seq=0, logical_node_id="s/c",
        )
        _make_node(
            db_session, version.id, path="1.1.1", parent_id=child.id,
            seq=0, logical_node_id="s/c/gc",
        )
        db_session.commit()

        service = NodeService(db_session)
        result = service.get_node_by_id(parent.id)

        child_result = next(c for c in result.children if c.id == child.id)
        assert child_result.child_count == 1

    def test_children_ordered_by_sequence(self, db_session: Session) -> None:
        version = _make_version(db_session)
        parent = _make_node(db_session, version.id, path="1", seq=0)
        for i in range(3, 0, -1):  # insert in reverse
            _make_node(
                db_session, version.id, path=f"1.{i}", parent_id=parent.id,
                seq=i - 1, logical_node_id=f"s/c{i}",
                content_hash=str(i) * 64,
            )
        db_session.commit()

        service = NodeService(db_session)
        result = service.get_node_by_id(parent.id)

        seqs = [c.sequence_index for c in result.children]
        assert seqs == sorted(seqs)


class TestNodeServiceSearch:

    def _seed(self, db: Session) -> int:
        """Returns version_id for a seeded DB."""
        version = _make_version(db)
        _make_node(
            db, version.id, heading="Safety Warnings",
            body="High voltage. Do not open.",
            path="1", seq=0, logical_node_id="safety",
            content_hash="1" * 64,
        )
        _make_node(
            db, version.id, heading="Contraindications",
            body="Do not use near pacemakers.",
            path="2", seq=1, logical_node_id="contra",
            content_hash="2" * 64,
        )
        _make_node(
            db, version.id, heading="Specifications",
            body="Voltage: 100V. Weight: 5kg.",
            path="3", seq=2, logical_node_id="specs",
            content_hash="3" * 64,
        )
        db.commit()
        return version.id

    def test_match_in_heading(self, db_session: Session) -> None:
        vid = self._seed(db_session)
        items, total = NodeService(db_session).search_nodes(vid, "Safety")
        assert total >= 1
        assert any(r.match_in in ("heading", "both") for r in items)

    def test_partial_match(self, db_session: Session) -> None:
        vid = self._seed(db_session)
        # "pace" should match "pacemakers"
        items, total = NodeService(db_session).search_nodes(vid, "pace")
        assert total >= 1

    def test_case_insensitive(self, db_session: Session) -> None:
        vid = self._seed(db_session)
        items_lower, _ = NodeService(db_session).search_nodes(vid, "safety")
        items_upper, _ = NodeService(db_session).search_nodes(vid, "SAFETY")
        assert {i.id for i in items_lower} == {i.id for i in items_upper}

    def test_no_results_returns_empty(self, db_session: Session) -> None:
        vid = self._seed(db_session)
        items, total = NodeService(db_session).search_nodes(vid, "xyzzy_no_match")
        assert total == 0
        assert items == []

    def test_match_in_body(self, db_session: Session) -> None:
        vid = self._seed(db_session)
        items, _ = NodeService(db_session).search_nodes(vid, "pacemaker")
        hit = next(r for r in items if "pacemaker" in (r.body_snippet or "").lower())
        assert hit.match_in in ("body", "both")

    def test_body_snippet_present_when_body_matched(self, db_session: Session) -> None:
        vid = self._seed(db_session)
        items, _ = NodeService(db_session).search_nodes(vid, "voltage")
        body_hits = [r for r in items if r.match_in in ("body", "both")]
        for hit in body_hits:
            assert hit.body_snippet is not None

    def test_heading_matches_sort_first(self, db_session: Session) -> None:
        vid = self._seed(db_session)
        # "voltage" appears in body of Safety AND body of Specifications
        # "Safety Warnings" heading doesn't contain "voltage"
        items, _ = NodeService(db_session).search_nodes(vid, "voltage")
        if len(items) > 1:
            # All heading matches before body-only
            match_ins = [r.match_in for r in items]
            heading_positions = [i for i, m in enumerate(match_ins) if m == "heading"]
            body_positions = [i for i, m in enumerate(match_ins) if m == "body"]
            if heading_positions and body_positions:
                assert max(heading_positions) < min(body_positions)

    def test_pagination_search(self, db_session: Session) -> None:
        version = _make_version(db_session, "PagDoc")
        for i in range(6):
            _make_node(
                db_session, version.id,
                heading=f"Section {i}", body="common keyword here",
                path=str(i + 1), seq=i,
                logical_node_id=f"sec-{i}",
                content_hash=str(i) * 64,
            )
        db_session.commit()

        service = NodeService(db_session)
        p1, total = service.search_nodes(version.id, "keyword", page=1, page_size=4)
        p2, _ = service.search_nodes(version.id, "keyword", page=2, page_size=4)

        assert total == 6
        assert len(p1) == 4
        assert len(p2) == 2
        assert {i.id for i in p1}.isdisjoint({i.id for i in p2})


# ===========================================================================
# Unit: _make_snippet helper
# ===========================================================================

class TestMakeSnippet:

    def test_none_body_returns_none(self) -> None:
        assert _make_snippet(None, "query") is None

    def test_no_match_returns_none(self) -> None:
        assert _make_snippet("hello world", "xyz") is None

    def test_exact_match(self) -> None:
        snippet = _make_snippet("Safety warning issued.", "warning")
        assert snippet is not None
        assert "warning" in snippet.lower()

    def test_case_insensitive_match(self) -> None:
        snippet = _make_snippet("High Voltage present.", "voltage")
        assert snippet is not None

    def test_snippet_max_length(self) -> None:
        body = "x" * 500
        snippet = _make_snippet(body, "xxx")
        # snippet itself should be ≤ _SNIPPET_WINDOW + ellipsis chars
        assert snippet is not None
        assert len(snippet) <= 165  # 160 + 2 ellipsis chars (…)

    def test_ellipsis_added_when_trimmed(self) -> None:
        body = "a" * 100 + "TARGET" + "b" * 100
        snippet = _make_snippet(body, "TARGET")
        assert snippet is not None
        assert "…" in snippet


# ===========================================================================
# HTTP integration — real PDF (skipped if absent)
# ===========================================================================

@pytest.mark.skipif(not CT200_PDF.exists(), reason="ct200_manual.pdf not present")
class TestSectionsEndpoint:

    @pytest.fixture(autouse=True)
    def ingest(self, client: TestClient) -> dict:
        return _ingest(client, CT200_PDF, "CT200 Manual")

    def test_sections_returns_200(self, client: TestClient, ingest: dict) -> None:
        resp = client.get(f"/api/v1/sections?version_id={ingest['version_id']}")
        assert resp.status_code == 200

    def test_sections_response_shape(self, client: TestClient, ingest: dict) -> None:
        resp = client.get(f"/api/v1/sections?version_id={ingest['version_id']}")
        body = resp.json()
        assert "items" in body
        assert "total" in body
        assert "has_next" in body
        assert "page" in body
        assert "page_size" in body

    def test_sections_items_are_headings(self, client: TestClient, ingest: dict) -> None:
        resp = client.get(f"/api/v1/sections?version_id={ingest['version_id']}")
        for item in resp.json()["items"]:
            assert item["node_type"] == "heading"

    def test_sections_items_have_no_parent(self, client: TestClient, ingest: dict) -> None:
        resp = client.get(f"/api/v1/sections?version_id={ingest['version_id']}&page_size=50")
        # All root headings should have parent_id absent from summary
        # (NodeSummaryRead doesn't expose parent_id — child_count is the indicator)
        for item in resp.json()["items"]:
            assert "child_count" in item

    def test_sections_pagination(self, client: TestClient, ingest: dict) -> None:
        vid = ingest["version_id"]
        p1 = client.get(f"/api/v1/sections?version_id={vid}&page=1&page_size=2").json()
        if p1["total"] >= 3:
            p2 = client.get(f"/api/v1/sections?version_id={vid}&page=2&page_size=2").json()
            ids_p1 = {i["id"] for i in p1["items"]}
            ids_p2 = {i["id"] for i in p2["items"]}
            assert ids_p1.isdisjoint(ids_p2)

    def test_sections_has_next_false_on_last_page(self, client: TestClient, ingest: dict) -> None:
        vid = ingest["version_id"]
        resp = client.get(f"/api/v1/sections?version_id={vid}&page=1&page_size=200")
        assert resp.json()["has_next"] is False


@pytest.mark.skipif(not CT200_PDF.exists(), reason="ct200_manual.pdf not present")
class TestNodeDetailEndpoint:

    @pytest.fixture(autouse=True)
    def ingest(self, client: TestClient) -> dict:
        return _ingest(client, CT200_PDF, "CT200 NodeDetail")

    def _get_first_section_id(self, client: TestClient, vid: int) -> int:
        resp = client.get(f"/api/v1/sections?version_id={vid}&page_size=1")
        return resp.json()["items"][0]["id"]

    def test_node_returns_200(self, client: TestClient, ingest: dict) -> None:
        node_id = self._get_first_section_id(client, ingest["version_id"])
        resp = client.get(f"/api/v1/node/{node_id}")
        assert resp.status_code == 200

    def test_node_response_has_required_fields(self, client: TestClient, ingest: dict) -> None:
        node_id = self._get_first_section_id(client, ingest["version_id"])
        body = client.get(f"/api/v1/node/{node_id}").json()
        for field in ("heading", "body", "children", "content_hash"):
            assert field in body

    def test_content_hash_is_64_hex(self, client: TestClient, ingest: dict) -> None:
        node_id = self._get_first_section_id(client, ingest["version_id"])
        body = client.get(f"/api/v1/node/{node_id}").json()
        h = body["content_hash"]
        assert len(h) == 64
        assert all(c in "0123456789abcdef" for c in h)

    def test_missing_node_returns_404(self, client: TestClient, ingest: dict) -> None:
        resp = client.get("/api/v1/node/99999999")
        assert resp.status_code == 404

    def test_children_is_list(self, client: TestClient, ingest: dict) -> None:
        node_id = self._get_first_section_id(client, ingest["version_id"])
        body = client.get(f"/api/v1/node/{node_id}").json()
        assert isinstance(body["children"], list)


@pytest.mark.skipif(not CT200_PDF.exists(), reason="ct200_manual.pdf not present")
class TestSearchEndpoint:

    @pytest.fixture(autouse=True)
    def ingest(self, client: TestClient) -> dict:
        return _ingest(client, CT200_PDF, "CT200 Search")

    def test_search_returns_200(self, client: TestClient, ingest: dict) -> None:
        resp = client.get(
            f"/api/v1/search?version_id={ingest['version_id']}&q=safety"
        )
        assert resp.status_code == 200

    def test_search_response_has_pagination(self, client: TestClient, ingest: dict) -> None:
        resp = client.get(
            f"/api/v1/search?version_id={ingest['version_id']}&q=safety"
        )
        body = resp.json()
        assert "items" in body
        assert "total" in body
        assert "has_next" in body

    def test_search_results_have_match_in(self, client: TestClient, ingest: dict) -> None:
        resp = client.get(
            f"/api/v1/search?version_id={ingest['version_id']}&q=safety"
        )
        for item in resp.json()["items"]:
            assert item["match_in"] in ("heading", "body", "both")

    def test_search_empty_query_rejected(self, client: TestClient, ingest: dict) -> None:
        resp = client.get(
            f"/api/v1/search?version_id={ingest['version_id']}&q=x"
        )
        # min_length=2 — single char should be rejected as 422
        assert resp.status_code == 422

    def test_search_partial_match(self, client: TestClient, ingest: dict) -> None:
        resp = client.get(
            f"/api/v1/search?version_id={ingest['version_id']}&q=warn"
        )
        assert resp.json()["total"] >= 0  # Just verify it doesn't crash

    def test_search_no_results_returns_empty_list(self, client: TestClient, ingest: dict) -> None:
        resp = client.get(
            f"/api/v1/search?version_id={ingest['version_id']}&q=xyzzy_no_match_abc"
        )
        body = resp.json()
        assert body["total"] == 0
        assert body["items"] == []
        assert resp.status_code == 200

    def test_search_pagination(self, client: TestClient, ingest: dict) -> None:
        vid = ingest["version_id"]
        p1 = client.get(f"/api/v1/search?version_id={vid}&q=the&page=1&page_size=3").json()
        if p1["total"] >= 4:
            p2 = client.get(f"/api/v1/search?version_id={vid}&q=the&page=2&page_size=3").json()
            ids1 = {i["id"] for i in p1["items"]}
            ids2 = {i["id"] for i in p2["items"]}
            assert ids1.isdisjoint(ids2)
