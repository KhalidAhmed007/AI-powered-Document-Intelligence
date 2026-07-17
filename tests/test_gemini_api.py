"""
tests/test_gemini_api.py
-------------------------
Integration & unit tests for the QA generation endpoints and services with MongoDB storage.
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import mongomock
import pytest
from fastapi.testclient import TestClient
from pymongo.database import Database
from sqlalchemy.orm import Session

from app.db.mongodb import get_mongodb
from app.models.document import Document, DocumentVersion, ParseStatus
from app.models.node import Node, NodeType
from app.models.selection import Selection, SelectionNode
from app.services.gemini_service import GeminiService
from app.services.staleness_service import StalenessService


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(scope="function")
def mock_mongo_db() -> Database:
    """Provide a mock MongoDB database using mongomock."""
    client = mongomock.MongoClient()
    return client["test_medical_device_qa"]


from collections.abc import Generator
from typing import cast
from fastapi import FastAPI


@pytest.fixture(scope="function")
def client_with_mongo(client: TestClient, mock_mongo_db: Database) -> Generator[TestClient, None, None]:
    """Override the MongoDB dependency in the TestClient."""
    app = cast(FastAPI, client.app)
    app.dependency_overrides[get_mongodb] = lambda: mock_mongo_db
    yield client
    app.dependency_overrides.pop(get_mongodb, None)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _seed_selection_with_nodes(db: Session, n_nodes: int = 2) -> tuple[int, int]:
    """Create doc, version, nodes, selection. Return (version_id, selection_id)."""
    doc = Document(name="Gemini Test Doc")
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
            body=f"Important content block {i} that needs testing.",
        )
        db.add(node)
        db.flush()
        node_ids.append(node.id)

    sel = Selection(
        name="QA Selection",
        version_id=ver.id,
    )
    db.add(sel)
    db.flush()

    for nid in node_ids:
        db.add(SelectionNode(selection_id=sel.id, node_id=nid))

    db.commit()
    return ver.id, sel.id


def _mock_gemini_response(text: str, input_tokens: int = 10, output_tokens: int = 20) -> MagicMock:
    """Helper to build a mocked response object for the google-genai client."""
    response = MagicMock()
    response.text = text
    usage = MagicMock()
    usage.prompt_token_count = input_tokens
    usage.candidates_token_count = output_tokens
    response.usage_metadata = usage
    return response


# ---------------------------------------------------------------------------
# Service Tests
# ---------------------------------------------------------------------------


class TestGeminiService:

    @patch("google.genai.Client")
    def test_generate_success(
        self, mock_client_class: MagicMock, db_session: Session, mock_mongo_db: Database
    ):
        _, sel_id = _seed_selection_with_nodes(db_session)

        # Mock successful JSON response
        mock_response_data = {
            "test_cases": [
                {
                    "test_id": "TC-001",
                    "title": "Verify Voltage Limits",
                    "objective": "Ensure device warns when voltage exceeds limits.",
                    "steps": ["Step 1: Increase voltage", "Step 2: Check screen"],
                    "expected_result": "Screen displays WARNING",
                    "severity": "critical",
                }
            ]
        }
        mock_client = mock_client_class.return_value
        mock_client.models.generate_content.return_value = _mock_gemini_response(
            json.dumps(mock_response_data)
        )

        service = GeminiService(db_session, mock_mongo_db)
        gen = service.generate(sel_id)

        assert gen["status"] == "success"
        assert gen["selection_id"] == sel_id
        assert gen["retries"] == 0
        assert len(gen["test_cases"]) == 1
        assert gen["test_cases"][0]["test_id"] == "TC-001"
        assert gen["test_cases"][0]["severity"] == "critical"

        # Verify MongoDB storage
        stored = list(mock_mongo_db["generated_testcases"].find({"selection_id": sel_id}))
        assert len(stored) == 1
        assert stored[0]["model"] == gen["model_name"]
        assert stored[0]["response"] == {"test_cases": mock_response_data["test_cases"]}

    @patch("google.genai.Client")
    def test_generate_retry_success(
        self, mock_client_class: MagicMock, db_session: Session, mock_mongo_db: Database
    ):
        _, sel_id = _seed_selection_with_nodes(db_session)

        # First response is invalid/malformed JSON. Second response is valid.
        mock_response_1 = _mock_gemini_response("invalid json here")
        mock_response_data = {
            "test_cases": [
                {
                    "test_id": "TC-002",
                    "title": "Verify Pacemaker Warning",
                    "objective": "Ensure pacemaker warning is present.",
                    "steps": ["Step 1: Read cover page"],
                    "expected_result": "Pacemaker contraindication shown",
                    "severity": "major",
                }
            ]
        }
        mock_response_2 = _mock_gemini_response(json.dumps(mock_response_data))

        mock_client = mock_client_class.return_value
        mock_client.models.generate_content.side_effect = [mock_response_1, mock_response_2]

        service = GeminiService(db_session, mock_mongo_db)
        gen = service.generate(sel_id)

        assert gen["status"] == "success"
        assert gen["retries"] == 1  # 1 retry performed
        assert len(gen["test_cases"]) == 1
        assert gen["test_cases"][0]["test_id"] == "TC-002"

    @patch("google.genai.Client")
    def test_generate_fail_all_attempts(
        self, mock_client_class: MagicMock, db_session: Session, mock_mongo_db: Database
    ):
        _, sel_id = _seed_selection_with_nodes(db_session)

        # Both attempts return malformed JSON
        mock_response = _mock_gemini_response("invalid json")
        mock_client = mock_client_class.return_value
        mock_client.models.generate_content.return_value = mock_response

        service = GeminiService(db_session, mock_mongo_db)
        gen = service.generate(sel_id)

        assert gen["status"] == "failed"
        assert gen["retries"] == 1
        assert gen["error_message"] is not None
        assert "Expecting value" in gen["error_message"]
        assert len(gen["test_cases"]) == 0

        # Verify MongoDB storage of the failure
        stored = list(mock_mongo_db["generated_testcases"].find({"selection_id": sel_id}))
        assert len(stored) == 1
        assert stored[0]["response"]["status"] == "failed"

    def test_generate_non_existent_selection(self, db_session: Session, mock_mongo_db: Database):
        service = GeminiService(db_session, mock_mongo_db)
        with pytest.raises(ValueError, match="Selection 99999 not found"):
            service.generate(99999)

    def test_generate_empty_selection(self, db_session: Session, mock_mongo_db: Database):
        # Create selection with no nodes
        doc = Document(name="Empty Doc")
        db_session.add(doc)
        db_session.flush()
        ver = DocumentVersion(document_id=doc.id, version_number=1, parse_status=ParseStatus.DONE)
        db_session.add(ver)
        db_session.flush()
        sel = Selection(name="Empty Sel", version_id=ver.id)
        db_session.add(sel)
        db_session.commit()

        service = GeminiService(db_session, mock_mongo_db)
        with pytest.raises(ValueError, match="has no nodes"):
            service.generate(sel.id)


# ---------------------------------------------------------------------------
# Staleness Service Tests
# ---------------------------------------------------------------------------


class TestStalenessService:

    @patch("google.genai.Client")
    def test_staleness_current(
        self, mock_client_class: MagicMock, db_session: Session, mock_mongo_db: Database
    ):
        _, sel_id = _seed_selection_with_nodes(db_session)

        # Mock generate QA
        mock_response_data = {"test_cases": [{"test_id": "TC-001", "title": "A", "objective": "O", "steps": [], "expected_result": "R"}]}
        mock_client = mock_client_class.return_value
        mock_client.models.generate_content.return_value = _mock_gemini_response(json.dumps(mock_response_data))

        GeminiService(db_session, mock_mongo_db).generate(sel_id)

        # Run staleness service (latest version is still version 1)
        service = StalenessService(db_session, mock_mongo_db)
        res = service.check_staleness(sel_id)

        assert res["status"] == "CURRENT"
        assert res["reason"] is None
        assert res["diff_summary"] is None

    @patch("google.genai.Client")
    def test_staleness_modified(
        self, mock_client_class: MagicMock, db_session: Session, mock_mongo_db: Database
    ):
        v1_id, sel_id = _seed_selection_with_nodes(db_session)

        mock_response_data = {"test_cases": []}
        mock_client = mock_client_class.return_value
        mock_client.models.generate_content.return_value = _mock_gemini_response(json.dumps(mock_response_data))
        GeminiService(db_session, mock_mongo_db).generate(sel_id)

        # Retrieve selection V1 to get document_id
        sel = db_session.get(Selection, sel_id)
        assert sel is not None

        # Seed Version 2 with a modified node
        v2 = DocumentVersion(document_id=sel.version.document_id, version_number=2, parse_status=ParseStatus.DONE)
        db_session.add(v2)
        db_session.flush()

        # Add node-0 but with modified content hash
        db_session.add(Node(
            version_id=v2.id,
            logical_node_id="node-0",
            path="1",
            sequence_index=0,
            node_type=NodeType.PARAGRAPH,
            content_hash="hash0-modified",
            body="Modified body text.",
        ))
        db_session.add(Node(
            version_id=v2.id,
            logical_node_id="node-1",
            path="2",
            sequence_index=1,
            node_type=NodeType.PARAGRAPH,
            content_hash="hash1",
            body="Important content block 1.",
        ))
        db_session.commit()

        service = StalenessService(db_session, mock_mongo_db)
        res = service.check_staleness(sel_id)

        assert res["status"] == "STALE"
        assert res["diff_summary"]["modified"] == 1
        assert res["diff_summary"]["removed"] == 0
        assert res["diff_summary"]["moved"] == 0

    @patch("google.genai.Client")
    def test_staleness_removed(
        self, mock_client_class: MagicMock, db_session: Session, mock_mongo_db: Database
    ):
        v1_id, sel_id = _seed_selection_with_nodes(db_session)

        mock_response_data = {"test_cases": []}
        mock_client = mock_client_class.return_value
        mock_client.models.generate_content.return_value = _mock_gemini_response(json.dumps(mock_response_data))
        GeminiService(db_session, mock_mongo_db).generate(sel_id)

        sel = db_session.get(Selection, sel_id)
        assert sel is not None

        v2 = DocumentVersion(document_id=sel.version.document_id, version_number=2, parse_status=ParseStatus.DONE)
        db_session.add(v2)
        db_session.flush()

        # node-0 removed in V2 (not added to the version)
        db_session.add(Node(
            version_id=v2.id,
            logical_node_id="node-1",
            path="1",
            sequence_index=0,
            node_type=NodeType.PARAGRAPH,
            content_hash="hash1",
            body="Important content block 1.",
        ))
        db_session.commit()

        service = StalenessService(db_session, mock_mongo_db)
        res = service.check_staleness(sel_id)

        assert res["status"] == "STALE"
        assert res["diff_summary"]["modified"] == 0
        assert res["diff_summary"]["removed"] == 1
        assert res["diff_summary"]["moved"] == 0


# ---------------------------------------------------------------------------
# API Endpoint Tests
# ---------------------------------------------------------------------------


class TestQAEndpoint:

    @patch("google.genai.Client")
    def test_generate_endpoint_success(
        self, mock_client_class: MagicMock, client_with_mongo: TestClient, db_session: Session
    ):
        _, sel_id = _seed_selection_with_nodes(db_session)

        mock_response_data = {
            "test_cases": [
                {
                    "test_id": "TC-001",
                    "title": "Verify Objective",
                    "objective": "Objective description",
                    "steps": ["Step 1"],
                    "expected_result": "Result",
                    "severity": "minor",
                }
            ]
        }
        mock_client = mock_client_class.return_value
        mock_client.models.generate_content.return_value = _mock_gemini_response(
            json.dumps(mock_response_data)
        )

        resp = client_with_mongo.post("/api/v1/generate", json={"selection_id": sel_id})
        assert resp.status_code == 201
        data = resp.json()
        assert data["status"] == "success"
        assert len(data["test_cases"]) == 1
        assert data["test_cases"][0]["test_id"] == "TC-001"
        assert data["test_cases"][0]["steps"] == ["Step 1"]

    def test_generate_endpoint_bad_selection(self, client_with_mongo: TestClient):
        resp = client_with_mongo.post("/api/v1/generate", json={"selection_id": 99999})
        assert resp.status_code == 400
        assert "not found" in resp.json()["detail"]

    @patch("google.genai.Client")
    def test_get_qa_endpoint_success(
        self, mock_client_class: MagicMock, client_with_mongo: TestClient, db_session: Session
    ):
        _, sel_id = _seed_selection_with_nodes(db_session)

        mock_response_data = {"test_cases": []}
        mock_client = mock_client_class.return_value
        mock_client.models.generate_content.return_value = _mock_gemini_response(json.dumps(mock_response_data))

        # 1. Post to generate
        client_with_mongo.post("/api/v1/generate", json={"selection_id": sel_id})

        # 2. Get retrieval endpoint
        resp = client_with_mongo.get(f"/api/v1/generate/{sel_id}")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "CURRENT"
        assert "generation" in data
        assert data["generation"]["selection_id"] == sel_id
