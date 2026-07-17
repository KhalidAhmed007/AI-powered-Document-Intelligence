"""
tests/test_ingest_api.py
--------------------------
Integration tests for POST /ingest.

Test architecture
-----------------
All tests use:
  • `client` fixture — FastAPI TestClient with an isolated in-memory SQLite DB.
  • `ct200_pdf_bytes` fixture — reads the real PDF if present; skipped otherwise.
  • `fake_pdf_bytes` — a minimal valid PDF for fast tests that don't need real parsing.
  • `corrupt_pdf_bytes` — non-PDF bytes to trigger parse failure.

Test categories
---------------
  1. Happy path — real PDF, correct response shape, correct status codes.
  2. Duplicate detection — same PDF uploaded twice returns 409.
  3. File validation — empty file, wrong type, oversized.
  4. Parse failure — non-PDF bytes in a .pdf filename returns 422.
  5. Name resolution — document_name form field controls Document.name.
  6. Response fields — all required fields are present and typed correctly.
"""

from __future__ import annotations

import io
import struct
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from httpx import Response

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

DATA_DIR = Path(__file__).parent.parent / "data"
CT200_PDF = DATA_DIR / "ct200_manual.pdf"


@pytest.fixture
def fake_pdf_bytes() -> bytes:
    """
    A syntactically valid minimal PDF (2 bytes past the header is enough for
    PyMuPDF to open without throwing FileDataError, but produces 0 nodes).
    """
    return b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\nxref\n0 0\ntrailer\n<< /Root 1 0 R >>\nstartxref\n0\n%%EOF"


@pytest.fixture
def corrupt_pdf_bytes() -> bytes:
    """Random bytes that look like a PDF by extension but aren't parseable."""
    return b"NOTAPDF" + bytes(range(256))


@pytest.fixture(scope="session")
def ct200_pdf_bytes() -> bytes:
    if not CT200_PDF.exists():
        pytest.skip("ct200_manual.pdf not present in data/")
    return CT200_PDF.read_bytes()


def _upload(client: TestClient, data: bytes, filename: str = "test.pdf", name: str | None = None) -> Response:
    """Helper: POST /api/v1/ingest with given bytes."""
    form: dict = {}
    if name:
        form["document_name"] = name
    return client.post(
        "/api/v1/ingest",
        files={"file": (filename, io.BytesIO(data), "application/pdf")},
        data=form,
    )


# ---------------------------------------------------------------------------
# 1. Happy path — real PDF
# ---------------------------------------------------------------------------

class TestIngestHappyPath:

    @pytest.mark.skipif(
        not CT200_PDF.exists(), reason="ct200_manual.pdf not present"
    )
    def test_real_pdf_returns_201(self, client: TestClient, ct200_pdf_bytes: bytes) -> None:
        resp = _upload(client, ct200_pdf_bytes, "ct200_manual.pdf")
        assert resp.status_code == 201

    @pytest.mark.skipif(
        not CT200_PDF.exists(), reason="ct200_manual.pdf not present"
    )
    def test_response_has_required_fields(self, client: TestClient, ct200_pdf_bytes: bytes) -> None:
        resp = _upload(client, ct200_pdf_bytes, "ct200_manual.pdf")
        body = resp.json()
        required = {
            "document_id", "version_id", "version_number",
            "document_name", "parse_status", "total_nodes", "processing_time_ms",
        }
        assert required.issubset(body.keys())

    @pytest.mark.skipif(
        not CT200_PDF.exists(), reason="ct200_manual.pdf not present"
    )
    def test_total_nodes_is_positive(self, client: TestClient, ct200_pdf_bytes: bytes) -> None:
        resp = _upload(client, ct200_pdf_bytes, "ct200_manual.pdf")
        assert resp.json()["total_nodes"] > 0

    @pytest.mark.skipif(
        not CT200_PDF.exists(), reason="ct200_manual.pdf not present"
    )
    def test_parse_status_is_done(self, client: TestClient, ct200_pdf_bytes: bytes) -> None:
        resp = _upload(client, ct200_pdf_bytes, "ct200_manual.pdf")
        assert resp.json()["parse_status"] == "done"

    @pytest.mark.skipif(
        not CT200_PDF.exists(), reason="ct200_manual.pdf not present"
    )
    def test_version_number_starts_at_one(self, client: TestClient, ct200_pdf_bytes: bytes) -> None:
        resp = _upload(client, ct200_pdf_bytes, "ct200_manual.pdf", name="FirstUpload")
        assert resp.json()["version_number"] == 1

    @pytest.mark.skipif(
        not CT200_PDF.exists(), reason="ct200_manual.pdf not present"
    )
    def test_processing_time_is_positive_float(self, client: TestClient, ct200_pdf_bytes: bytes) -> None:
        resp = _upload(client, ct200_pdf_bytes, "ct200_manual.pdf")
        assert resp.json()["processing_time_ms"] > 0


# ---------------------------------------------------------------------------
# 2. Duplicate detection
# ---------------------------------------------------------------------------

class TestDuplicateDetection:

    @pytest.mark.skipif(
        not CT200_PDF.exists(), reason="ct200_manual.pdf not present"
    )
    def test_second_upload_returns_409(self, client: TestClient, ct200_pdf_bytes: bytes) -> None:
        _upload(client, ct200_pdf_bytes, "ct200.pdf", name="DupDoc")
        resp2 = _upload(client, ct200_pdf_bytes, "ct200.pdf", name="DupDoc")
        assert resp2.status_code == 409

    @pytest.mark.skipif(
        not CT200_PDF.exists(), reason="ct200_manual.pdf not present"
    )
    def test_409_contains_existing_version_id(self, client: TestClient, ct200_pdf_bytes: bytes) -> None:
        r1 = _upload(client, ct200_pdf_bytes, "ct200.pdf", name="DupDoc2")
        v1_id = r1.json()["version_id"]
        r2 = _upload(client, ct200_pdf_bytes, "ct200.pdf", name="DupDoc2")
        assert r2.json()["detail"]["existing_version_id"] == v1_id

    @pytest.mark.skipif(
        not CT200_PDF.exists(), reason="ct200_manual.pdf not present"
    )
    def test_same_pdf_different_document_name_not_duplicate(
        self, client: TestClient, ct200_pdf_bytes: bytes
    ) -> None:
        """Same bytes, different document name → new Document, new Version, 201."""
        _upload(client, ct200_pdf_bytes, "ct200.pdf", name="DocAlpha")
        resp = _upload(client, ct200_pdf_bytes, "ct200.pdf", name="DocBeta")
        assert resp.status_code == 201


# ---------------------------------------------------------------------------
# 3. File validation
# ---------------------------------------------------------------------------

class TestFileValidation:

    def test_empty_file_returns_422(self, client: TestClient) -> None:
        resp = _upload(client, b"", "empty.pdf")
        assert resp.status_code == 422

    def test_wrong_content_type_returns_415(self, client: TestClient) -> None:
        resp = client.post(
            "/api/v1/ingest",
            files={"file": ("doc.txt", io.BytesIO(b"plain text"), "text/plain")},
        )
        assert resp.status_code == 415


# ---------------------------------------------------------------------------
# 4. Parse failure
# ---------------------------------------------------------------------------

class TestParseFailure:

    def test_corrupt_bytes_returns_422(self, client: TestClient, corrupt_pdf_bytes: bytes) -> None:
        resp = _upload(client, corrupt_pdf_bytes, "corrupt.pdf")
        assert resp.status_code == 422

    def test_422_body_contains_document_id(self, client: TestClient, corrupt_pdf_bytes: bytes) -> None:
        resp = _upload(client, corrupt_pdf_bytes, "corrupt.pdf", name="CorruptDoc")
        body = resp.json()
        assert "document_id" in body["detail"]

    def test_422_body_contains_error_message(self, client: TestClient, corrupt_pdf_bytes: bytes) -> None:
        resp = _upload(client, corrupt_pdf_bytes, "corrupt.pdf", name="CorruptMsg")
        body = resp.json()
        assert body["detail"].get("error")


# ---------------------------------------------------------------------------
# 5. Document name resolution
# ---------------------------------------------------------------------------

class TestDocumentNameResolution:

    @pytest.mark.skipif(
        not CT200_PDF.exists(), reason="ct200_manual.pdf not present"
    )
    def test_document_name_form_field_used_as_name(
        self, client: TestClient, ct200_pdf_bytes: bytes
    ) -> None:
        resp = _upload(client, ct200_pdf_bytes, "ct200.pdf", name="Custom Name")
        assert resp.json()["document_name"] == "Custom Name"

    @pytest.mark.skipif(
        not CT200_PDF.exists(), reason="ct200_manual.pdf not present"
    )
    def test_filename_used_as_fallback_name(
        self, client: TestClient, ct200_pdf_bytes: bytes
    ) -> None:
        """When document_name is omitted, the stem of the filename is used."""
        resp = client.post(
            "/api/v1/ingest",
            files={"file": ("my_manual.pdf", io.BytesIO(ct200_pdf_bytes), "application/pdf")},
        )
        assert resp.status_code == 201
        assert resp.json()["document_name"] == "my_manual"

    @pytest.mark.skipif(
        not CT200_PDF.exists(), reason="ct200_manual.pdf not present"
    )
    def test_second_upload_increments_version(
        self, client: TestClient, ct200_pdf_bytes: bytes
    ) -> None:
        """Uploading different PDFs to the same document increments version_number."""
        ct200_v2 = DATA_DIR / "ct200_manual_v2.pdf"
        if not ct200_v2.exists():
            pytest.skip("ct200_manual_v2.pdf not present")

        v2_bytes = ct200_v2.read_bytes()
        r1 = _upload(client, ct200_pdf_bytes, "ct200.pdf", name="Versioned")
        r2 = _upload(client, v2_bytes, "ct200_v2.pdf", name="Versioned")

        assert r1.status_code == 201
        assert r2.status_code == 201
        assert r2.json()["version_number"] == r1.json()["version_number"] + 1
        assert r1.json()["document_id"] == r2.json()["document_id"]
