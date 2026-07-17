"""
tests/test_selection_api.py
-----------------------------
Integration tests for POST /selection and GET /selection/{id}.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.document import Document, DocumentVersion, ParseStatus
from app.models.node import Node, NodeType


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _seed_version_with_nodes(db: Session, n_nodes: int = 3) -> tuple[int, list[int]]:
    """Create a document + version + N nodes. Return (version_id, [node_ids])."""
    doc = Document(name="Test Doc")
    db.add(doc)
    db.flush()

    ver = DocumentVersion(
        document_id=doc.id,
        version_number=1,
        parse_status=ParseStatus.DONE,
    )
    db.add(ver)
    db.flush()

    node_ids: list[int] = []
    for i in range(n_nodes):
        node = Node(
            version_id=ver.id,
            logical_node_id=f"node-{i}",
            path=str(i + 1),
            sequence_index=i,
            node_type=NodeType.PARAGRAPH,
            content_hash=f"hash{i}",
        )
        db.add(node)
        db.flush()
        node_ids.append(node.id)

    db.commit()
    return ver.id, node_ids


# ---------------------------------------------------------------------------
# POST /selection
# ---------------------------------------------------------------------------


class TestCreateSelection:
    def test_create_success(self, client: TestClient, db_session: Session):
        ver_id, node_ids = _seed_version_with_nodes(db_session)
        resp = client.post(
            "/api/v1/selection",
            json={"name": "Safety Nodes", "version_id": ver_id, "node_ids": node_ids},
        )
        assert resp.status_code == 201
        data = resp.json()
        assert data["name"] == "Safety Nodes"
        assert data["version_id"] == ver_id
        assert len(data["nodes"]) == len(node_ids)

    def test_duplicate_node_ids_deduped(self, client: TestClient, db_session: Session):
        ver_id, node_ids = _seed_version_with_nodes(db_session)
        resp = client.post(
            "/api/v1/selection",
            json={
                "name": "Dedup Test",
                "version_id": ver_id,
                "node_ids": [node_ids[0], node_ids[0], node_ids[1]],
            },
        )
        assert resp.status_code == 201
        assert len(resp.json()["nodes"]) == 2

    def test_invalid_version_id(self, client: TestClient):
        resp = client.post(
            "/api/v1/selection",
            json={"name": "Bad", "version_id": 9999, "node_ids": [1]},
        )
        assert resp.status_code == 400

    def test_invalid_node_ids(self, client: TestClient, db_session: Session):
        ver_id, _ = _seed_version_with_nodes(db_session)
        resp = client.post(
            "/api/v1/selection",
            json={"name": "Bad Nodes", "version_id": ver_id, "node_ids": [99999]},
        )
        assert resp.status_code == 400

    def test_duplicate_name_conflict(self, client: TestClient, db_session: Session):
        ver_id, node_ids = _seed_version_with_nodes(db_session)
        client.post(
            "/api/v1/selection",
            json={"name": "Dup", "version_id": ver_id, "node_ids": node_ids[:1]},
        )
        resp = client.post(
            "/api/v1/selection",
            json={"name": "Dup", "version_id": ver_id, "node_ids": node_ids[1:]},
        )
        assert resp.status_code == 409

    def test_empty_node_ids_rejected(self, client: TestClient):
        resp = client.post(
            "/api/v1/selection",
            json={"name": "Empty", "version_id": 1, "node_ids": []},
        )
        assert resp.status_code == 422


# ---------------------------------------------------------------------------
# GET /selection/{id}
# ---------------------------------------------------------------------------


class TestGetSelection:
    def test_get_success(self, client: TestClient, db_session: Session):
        ver_id, node_ids = _seed_version_with_nodes(db_session)
        create_resp = client.post(
            "/api/v1/selection",
            json={"name": "Fetch Me", "version_id": ver_id, "node_ids": node_ids},
        )
        sel_id = create_resp.json()["id"]

        resp = client.get(f"/api/v1/selection/{sel_id}")
        assert resp.status_code == 200
        data = resp.json()
        assert data["id"] == sel_id
        assert len(data["nodes"]) == len(node_ids)

    def test_get_not_found(self, client: TestClient):
        resp = client.get("/api/v1/selection/99999")
        assert resp.status_code == 404
