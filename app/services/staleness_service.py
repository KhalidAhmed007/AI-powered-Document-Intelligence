"""
app/services/staleness_service.py
----------------------------------
Staleness detection service.

Compares stored node hashes of a QA generation run in MongoDB with the latest
parsed document version hashes in SQLite to determine if they are stale.
"""

from __future__ import annotations

import logging
from typing import Any

from pymongo.database import Database
from sqlalchemy.orm import Session

from app.models.document import DocumentVersion, ParseStatus
from app.models.node import Node
from app.models.selection import Selection
from app.repositories.testcase_repository import TestCaseRepository

logger = logging.getLogger(__name__)


class StalenessService:
    """Detects content/hierarchy staleness for a selection's generated QA."""

    def __init__(self, db: Session, mongo_db: Database) -> None:
        self._db = db
        self._repo = TestCaseRepository(mongo_db)

    def check_staleness(self, selection_id: int) -> dict[str, Any]:
        """
        Retrieves the latest QA generation run for selection_id and evaluates
        whether the selected nodes have changed in the latest version of the document.

        Returns a dictionary shaped to serialize as QACombinedResponse.
        """
        # 1. Retrieve latest generation record
        generations = self._repo.get_by_selection_id(selection_id)
        if not generations:
            raise ValueError(f"No QA generation found for selection {selection_id}")

        generations.sort(key=lambda g: g["generated_at"], reverse=True)
        gen = generations[0]

        # 2. Retrieve selection from SQLite
        sel = self._db.query(Selection).filter(Selection.id == selection_id).first()
        if not sel:
            raise ValueError(f"Selection {selection_id} not found")

        # 3. Retrieve nodes in original selection
        nodes = [sn.node for sn in sel.selection_nodes]
        if not nodes:
            # Empty selection is considered CURRENT (though practically not useful)
            return {
                "status": "CURRENT",
                "reason": None,
                "diff_summary": None,
                "generation": self._build_gen_read(gen, selection_id),
            }

        # 4. Locate latest version of the document
        latest_version = (
            self._db.query(DocumentVersion)
            .filter(
                DocumentVersion.document_id == sel.version.document_id,
                DocumentVersion.parse_status == ParseStatus.DONE,
            )
            .order_by(DocumentVersion.version_number.desc())
            .first()
        )
        if not latest_version or latest_version.id == sel.version_id:
            # No newer version or we are already on the latest version
            return {
                "status": "CURRENT",
                "reason": None,
                "diff_summary": None,
                "generation": self._build_gen_read(gen, selection_id),
            }

        # 5. Compare original hashes with latest version hashes
        stored_hashes = gen.get("node_hashes", [])
        stored_map = {}
        for i, node in enumerate(nodes):
            if i < len(stored_hashes):
                stored_map[node.logical_node_id] = stored_hashes[i]

        latest_nodes = (
            self._db.query(Node)
            .filter(Node.version_id == latest_version.id)
            .all()
        )
        latest_map = {n.logical_node_id: n for n in latest_nodes}

        modified = 0
        removed = 0
        moved = 0
        reasons: list[str] = []

        for logical_id, stored_hash in stored_map.items():
            latest_node = latest_map.get(logical_id)
            if latest_node is None:
                removed += 1
                reasons.append(f"Node '{logical_id}' was removed")
            else:
                # Check for modification
                if latest_node.content_hash != stored_hash:
                    modified += 1
                    reasons.append(f"Node '{logical_id}' was modified")

                # Check for structural moves (immediate parent logical_node_id changed)
                orig_node = next((n for n in nodes if n.logical_node_id == logical_id), None)
                if orig_node:
                    orig_parent_logical = self._get_parent_logical_id(orig_node.parent_id)
                    latest_parent_logical = self._get_parent_logical_id(latest_node.parent_id)
                    if orig_parent_logical != latest_parent_logical:
                        moved += 1
                        reasons.append(f"Node '{logical_id}' was moved")

        is_stale = (modified > 0 or removed > 0 or moved > 0)
        gen_read = self._build_gen_read(gen, selection_id)

        if is_stale:
            return {
                "status": "STALE",
                "reason": "Selection nodes have changed in the latest version: " + "; ".join(reasons),
                "diff_summary": {
                    "modified": modified,
                    "removed": removed,
                    "moved": moved,
                },
                "generation": gen_read,
            }

        return {
            "status": "CURRENT",
            "reason": None,
            "diff_summary": None,
            "generation": gen_read,
        }

    def _get_parent_logical_id(self, parent_id: int | None) -> str | None:
        """Helper to get parent's logical_node_id."""
        if parent_id is None:
            return None
        parent = self._db.query(Node).filter(Node.id == parent_id).first()
        return parent.logical_node_id if parent else None

    def _build_gen_read(self, gen: dict[str, Any], selection_id: int) -> dict[str, Any]:
        """Convert raw MongoDB dict into QAGenerationRead shape."""
        response = gen.get("response", {})
        status_str = response.get("status", "success")
        err_msg = response.get("error") if status_str == "failed" else None
        test_cases = response.get("test_cases", []) if status_str == "success" else []

        return {
            "id": gen["_id"],
            "selection_id": selection_id,
            "model_name": gen["model"],
            "retries": gen.get("retries", 0),
            "status": status_str,
            "error_message": err_msg,
            "latency_ms": gen.get("latency_ms"),
            "created_at": gen["generated_at"],
            "test_cases": test_cases,
        }
