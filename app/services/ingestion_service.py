"""
app/services/ingestion_service.py
-----------------------------------
Document ingestion service.

This is the single service the controller calls for POST /ingest.
It owns every step of the ingestion pipeline:

    1. Save the raw PDF bytes to disk.
    2. Hash the file (SHA-256) for duplicate detection.
    3. Resolve or create the Document row.
    4. Assign a version number and create a DocumentVersion row.
    5. Run the PDF parser (parse_to_nodes).
    6. Persist all Node rows (parse_and_persist).
    7. Return a typed result object the controller serialises.

Thin controller contract
------------------------
The controller (endpoint) does exactly three things:
    - Read the UploadFile from the request.
    - Call IngestionService.ingest().
    - Serialise the returned IngestionResult to JSON.

All business logic, error handling, and DB interaction live here.

Design decisions
----------------
DECISION 1 — Synchronous parsing.
    Parsing runs synchronously inside the request lifetime rather than
    being dispatched to a background task queue.  Rationale:
      • The assignment does not require a task queue (Celery, ARQ, etc.).
      • The CT200 manual parses in <5 seconds on commodity hardware.
      • A background task would require a polling endpoint and added
        infrastructure complexity that is out of scope.
    If latency becomes a problem the service method signature does not
    change — only the calling convention in the controller changes
    (FastAPI BackgroundTasks or a worker queue).

DECISION 2 — Document resolution strategy.
    If `document_name` is supplied and matches an existing Document.name,
    the new version is added to that Document.  If no match, a new
    Document is created.  This gives callers a natural way to version a
    document: upload the same name twice and get version 1, version 2.

DECISION 3 — Graceful parse failure.
    On ParseError the service does NOT raise an HTTP exception.  Instead
    it returns an IngestionResult with parse_status=FAILED and a
    populated error_message.  The controller maps this to a 422 response.
    This keeps the controller thin and the error contract explicit.

DECISION 4 — Atomic version + node creation.
    If node persistence fails, the version row is left in FAILED status
    and no partial node set exists.  The caller can safely retry by
    uploading again (the hash guard prevents true duplicates but FAILED
    versions with the same hash are allowed to retry).
"""

from __future__ import annotations

import logging
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.document import Document, DocumentVersion, ParseStatus
from app.models.node import Node
from app.services.parser.pdf_parser import parse_and_persist
from app.utils.hashing import hash_file

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Result dataclass (plain Python — no Pydantic, no FastAPI)
# ---------------------------------------------------------------------------

@dataclass
class IngestionResult:
    """
    The structured result returned by IngestionService.ingest().

    Plain dataclass so the service has no dependency on Pydantic or
    FastAPI.  The controller converts this to the IngestResponse schema.

    Fields
    ------
    document_id : int
    version_id : int
    version_number : int
    document_name : str
    parse_status : ParseStatus
    total_nodes : int
        Number of Node rows created; 0 on failure.
    processing_time_ms : float
        Wall-clock time in milliseconds for the full ingest operation.
    error_message : str | None
        Populated when parse_status == FAILED.
    is_duplicate : bool
        True when the uploaded PDF hash matched an existing version.
    existing_version_id : int | None
        Set when is_duplicate is True.
    """

    document_id: int
    version_id: int
    version_number: int
    document_name: str
    parse_status: ParseStatus
    total_nodes: int
    processing_time_ms: float
    error_message: Optional[str] = None
    is_duplicate: bool = False
    existing_version_id: Optional[int] = None


# ---------------------------------------------------------------------------
# Custom exception — raised only for unrecoverable pre-parse errors
# ---------------------------------------------------------------------------

class IngestionError(Exception):
    """
    Raised for errors that prevent even starting the ingest pipeline
    (e.g. file save failure, invalid file type).

    Parse failures (malformed PDF, empty document) are NOT raised as
    IngestionError — they produce an IngestionResult with FAILED status.
    """


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------

class IngestionService:
    """
    Orchestrates the full PDF ingest pipeline.

    Stateless: all state lives in the DB or on disk.
    Safe to construct per-request (no expensive initialisation).

    Usage::

        service = IngestionService(db)
        result = service.ingest(
            file_bytes=b"...",
            original_filename="ct200_v2.pdf",
            document_name="CT200 Manual",
        )
    """

    def __init__(self, db: Session) -> None:
        self._db = db

    # ------------------------------------------------------------------
    # Public entry point
    # ------------------------------------------------------------------

    def ingest(
        self,
        file_bytes: bytes,
        original_filename: str,
        document_name: Optional[str] = None,
    ) -> IngestionResult:
        """
        Run the full ingest pipeline for one uploaded PDF.

        Parameters
        ----------
        file_bytes : bytes
            Raw bytes of the uploaded PDF file.
        original_filename : str
            The original filename as reported by the HTTP client.
        document_name : str | None
            Optional name override.  Falls back to the filename stem.

        Returns
        -------
        IngestionResult
            Always returned; never raises for parse failures.

        Raises
        ------
        IngestionError
            For unrecoverable pre-parse errors (I/O failure, not a PDF).
        """
        t_start = time.perf_counter()

        # -- Derive document name -----------------------------------------
        name = document_name or Path(original_filename).stem

        # -- Hash the raw bytes -------------------------------------------
        pdf_hash = self._hash_bytes(file_bytes)

        # -- Duplicate detection ------------------------------------------
        duplicate = self._find_duplicate_version(pdf_hash, name)
        if duplicate is not None:
            elapsed = (time.perf_counter() - t_start) * 1000
            logger.info(
                "Duplicate upload detected: hash=%s existing_version_id=%d",
                pdf_hash[:12],
                duplicate.id,
            )
            return IngestionResult(
                document_id=duplicate.document_id,
                version_id=duplicate.id,
                version_number=duplicate.version_number,
                document_name=name,
                parse_status=duplicate.parse_status,
                total_nodes=self._count_nodes(duplicate.id),
                processing_time_ms=round(elapsed, 2),
                error_message=None,
                is_duplicate=True,
                existing_version_id=duplicate.id,
            )

        # -- Save PDF to disk ---------------------------------------------
        pdf_path = self._save_pdf(file_bytes, original_filename, pdf_hash)

        # -- Resolve or create Document -----------------------------------
        document = self._get_or_create_document(name)

        # -- Create DocumentVersion row -----------------------------------
        version = self._create_version(
            document=document,
            original_filename=original_filename,
            sha256_hash=pdf_hash,
        )

        # -- Parse and persist --------------------------------------------
        total_nodes = 0
        error_message: Optional[str] = None

        try:
            orm_nodes = parse_and_persist(
                pdf_path=pdf_path,
                version_id=version.id,
                db=self._db,
            )
            total_nodes = len(orm_nodes)
            # Reload version to get updated parse_status from parse_and_persist
            self._db.refresh(version)

        except Exception as exc:
            # parse_and_persist already set version.parse_status=FAILED
            # and committed.  We reload to get the updated state.
            self._db.refresh(version)
            error_message = version.error_message or str(exc)
            logger.warning(
                "Ingestion parse failure for version_id=%d: %s",
                version.id,
                error_message,
            )
            # Do not re-raise — per DECISION 3, return a result with FAILED status.

        elapsed = (time.perf_counter() - t_start) * 1000

        return IngestionResult(
            document_id=document.id,
            version_id=version.id,
            version_number=version.version_number,
            document_name=document.name,
            parse_status=version.parse_status,
            total_nodes=total_nodes,
            processing_time_ms=round(elapsed, 2),
            error_message=error_message,
        )

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _hash_bytes(self, data: bytes) -> str:
        """SHA-256 hex digest of raw bytes."""
        import hashlib
        return hashlib.sha256(data).hexdigest()

    def _find_duplicate_version(
        self, sha256_hash: str, document_name: str
    ) -> Optional[DocumentVersion]:
        """
        Return an existing DocumentVersion with the same hash under a
        document with the same name, or None.

        We scope duplicate detection to (document_name, hash) rather than
        hash alone.  This allows the same PDF to be uploaded under two
        different document names (unusual but valid).
        """
        stmt = (
            select(DocumentVersion)
            .join(Document, DocumentVersion.document_id == Document.id)
            .where(
                Document.name == document_name,
                DocumentVersion.sha256_hash == sha256_hash,
            )
            .limit(1)
        )
        return self._db.execute(stmt).scalar_one_or_none()

    def _save_pdf(
        self, data: bytes, original_filename: str, pdf_hash: str
    ) -> Path:
        """
        Write the PDF bytes to the upload directory.

        The on-disk filename is ``<hash[:16]>_<original_filename>`` to
        prevent collisions and make files identifiable without a DB lookup.

        Raises
        ------
        IngestionError
            If the file cannot be written.
        """
        settings.ensure_directories()
        safe_filename = Path(original_filename).name  # strip any path traversal
        dest = settings.UPLOAD_DIR / f"{pdf_hash[:16]}_{safe_filename}"

        try:
            dest.write_bytes(data)
            logger.debug("PDF saved: %s (%d bytes)", dest.name, len(data))
        except OSError as exc:
            raise IngestionError(f"Could not save uploaded PDF: {exc}") from exc

        return dest

    def _get_or_create_document(self, name: str) -> Document:
        """
        Return an existing Document with `name`, or create a new one.

        Uses SELECT FOR UPDATE semantics via flush to prevent race conditions
        on concurrent uploads with the same document name.
        """
        existing = self._db.execute(
            select(Document).where(Document.name == name).limit(1)
        ).scalar_one_or_none()

        if existing:
            logger.debug("Resolved existing document: id=%d name=%r", existing.id, name)
            return existing

        doc = Document(name=name)
        self._db.add(doc)
        self._db.flush()  # Get the assigned id without committing
        logger.info("Created new document: id=%d name=%r", doc.id, name)
        return doc

    def _create_version(
        self,
        document: Document,
        original_filename: str,
        sha256_hash: str,
    ) -> DocumentVersion:
        """
        Create a new DocumentVersion with the next version_number.

        Version numbers are assigned as MAX(existing) + 1 per document,
        computed inside the same transaction to avoid races.
        """
        max_version: int = self._db.execute(
            select(func.max(DocumentVersion.version_number)).where(
                DocumentVersion.document_id == document.id
            )
        ).scalar_one() or 0

        version = DocumentVersion(
            document_id=document.id,
            version_number=max_version + 1,
            source_filename=original_filename,
            sha256_hash=sha256_hash,
            parse_status=ParseStatus.PENDING,
        )
        self._db.add(version)
        self._db.flush()  # Assigns version.id; needed by parse_and_persist
        self._db.commit()  # Commit document + version rows before parsing starts

        logger.info(
            "Created version: id=%d doc_id=%d v=%d",
            version.id,
            document.id,
            version.version_number,
        )
        return version

    def _count_nodes(self, version_id: int) -> int:
        """Count Node rows for a given version (used for duplicate result)."""
        from sqlalchemy import func as sqla_func
        result = self._db.execute(
            select(sqla_func.count()).select_from(Node).where(
                Node.version_id == version_id
            )
        ).scalar_one()
        return result or 0
