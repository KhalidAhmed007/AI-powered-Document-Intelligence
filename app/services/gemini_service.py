"""
app/services/gemini_service.py
-------------------------------
Gemini integration for QA test-case generation with MongoDB storage.

Responsibilities:
  1. Reconstruct selected text from a Selection's nodes in SQLite.
  2. Build a structured prompt requesting 3-5 QA test cases.
  3. Call Gemini (google.genai SDK) with JSON mode.
  4. Validate the response with Pydantic.
  5. Retry once on malformed output.
  6. Persist generation metadata and results in MongoDB via TestCaseRepository.
  7. Keep SQLite responsible only for structured document data.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from typing import Any, Optional

from google import genai
from google.genai import types
from pydantic import BaseModel, Field, ValidationError
from pymongo.database import Database
from sqlalchemy.orm import Session, joinedload

from app.core.config import settings
from app.models.node import Node
from app.models.selection import Selection, SelectionNode
from app.repositories.testcase_repository import TestCaseRepository

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Pydantic model for validating raw LLM JSON
# ---------------------------------------------------------------------------


class _LLMTestCase(BaseModel):
    test_id: str
    title: str
    objective: str
    steps: list[str]
    expected_result: str
    severity: Optional[str] = None


class _LLMResponse(BaseModel):
    test_cases: list[_LLMTestCase] = Field(..., min_length=1, max_length=10)


# ---------------------------------------------------------------------------
# Prompt template
# ---------------------------------------------------------------------------

_SYSTEM_INSTRUCTION = (
    "You are a QA engineer specialising in medical device documentation. "
    "Given document sections, produce 3-5 verification test cases. "
    "Each test case must include: test_id (TC-001 etc.), title, objective, "
    "steps (list of strings), expected_result, and severity "
    "(critical / major / minor). "
    "Respond ONLY with a JSON object: {\"test_cases\": [...]}. "
    "No markdown, no explanation."
)


def _build_prompt(nodes: list[Node]) -> str:
    """Concatenate node content into a prompt body."""
    parts: list[str] = []
    for node in nodes:
        header = f"[{node.node_type.value.upper()}]"
        if node.heading:
            header += f" {node.heading}"
        text = node.body or ""
        parts.append(f"{header}\n{text}")
    return (
        "Generate 3 to 5 QA test cases for the following document sections:\n\n"
        + "\n---\n".join(parts)
    )


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------


class GeminiService:
    """Handles prompt construction, LLM interaction, validation, and storage."""

    def __init__(self, db: Session, mongo_db: Database) -> None:
        self._db = db
        self._repo = TestCaseRepository(mongo_db)

    def generate(self, selection_id: int) -> dict[str, Any]:
        """
        Run a full generation cycle for *selection_id*.

        Saves metadata to MongoDB and returns a dict representation matching
        QAGenerationRead schema.
        """
        # 1. Load selection + nodes from SQLite
        sel = (
            self._db.query(Selection)
            .options(
                joinedload(Selection.selection_nodes)
                .joinedload(SelectionNode.node)
            )
            .filter(Selection.id == selection_id)
            .first()
        )
        if sel is None:
            raise ValueError(f"Selection {selection_id} not found.")

        nodes = [sn.node for sn in sel.selection_nodes]
        if not nodes:
            raise ValueError(f"Selection {selection_id} has no nodes.")

        node_hashes = [n.content_hash for n in nodes]

        # 2. Build prompt
        prompt_text = _build_prompt(nodes)

        parsed: _LLMResponse | None = None
        last_error = ""
        latency_ms: int | None = None
        retries = 0

        # 3. Call Gemini with retry
        for attempt in range(2):
            retries = attempt
            try:
                parsed, token_info, latency = self._call_gemini(prompt_text)
                latency_ms = latency
                break
            except (ValidationError, json.JSONDecodeError, ValueError) as exc:
                last_error = str(exc)
                logger.warning(
                    "Gemini attempt %d failed validation: %s", attempt, last_error
                )
            except Exception as exc:
                last_error = str(exc)
                logger.exception("Gemini attempt %d hard error", attempt)
                break  # non-retryable

        # 4. Store generation in MongoDB
        if parsed is None:
            # Generation failed
            response_payload = {
                "status": "failed",
                "error": last_error,
            }
            doc = self._repo.create(
                selection_id=selection_id,
                node_hashes=node_hashes,
                prompt=prompt_text,
                response=response_payload,
                model=settings.GEMINI_MODEL,
            )
            return {
                "id": doc["_id"],
                "selection_id": selection_id,
                "model_name": settings.GEMINI_MODEL,
                "retries": retries,
                "status": "failed",
                "error_message": last_error[:2000],
                "latency_ms": latency_ms,
                "created_at": doc["generated_at"],
                "test_cases": [],
            }

        # Generation succeeded
        response_payload = {
            "test_cases": [tc.model_dump() for tc in parsed.test_cases]
        }
        doc = self._repo.create(
            selection_id=selection_id,
            node_hashes=node_hashes,
            prompt=prompt_text,
            response=response_payload,
            model=settings.GEMINI_MODEL,
        )

        return {
            "id": doc["_id"],
            "selection_id": selection_id,
            "model_name": settings.GEMINI_MODEL,
            "retries": retries,
            "status": "success",
            "error_message": None,
            "latency_ms": latency_ms,
            "created_at": doc["generated_at"],
            "test_cases": response_payload["test_cases"],
        }

    # ------------------------------------------------------------------
    # Private — Gemini SDK call
    # ------------------------------------------------------------------

    def _call_gemini(
        self, prompt: str
    ) -> tuple[_LLMResponse, dict[str, int], int]:
        """
        Call the Gemini API and return (validated_response, token_info, latency_ms).
        """
        client = genai.Client(api_key=settings.GEMINI_API_KEY)

        start = time.perf_counter()
        response = client.models.generate_content(
            model=settings.GEMINI_MODEL,
            contents=prompt,
            config=types.GenerateContentConfig(
                system_instruction=_SYSTEM_INSTRUCTION,
                response_mime_type="application/json",
                temperature=0.3,
            ),
        )
        latency = int((time.perf_counter() - start) * 1000)

        # Extract token counts
        token_info: dict[str, int] = {}
        if response.usage_metadata:
            token_info["input"] = getattr(response.usage_metadata, "prompt_token_count", 0) or 0
            token_info["output"] = getattr(response.usage_metadata, "candidates_token_count", 0) or 0

        raw_text = response.text or ""
        if not raw_text.strip():
            raise ValueError("Gemini returned empty response.")

        data = json.loads(raw_text)
        validated = _LLMResponse.model_validate(data)

        return validated, token_info, latency
