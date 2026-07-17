"""
app/repositories/testcase_repository.py
-----------------------------------------
Repository pattern implementation for storing generated test cases in MongoDB.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, List, Optional

from bson import ObjectId
from pymongo.database import Database


class TestCaseRepository:
    """Handles CRUD operations for generated test cases in MongoDB."""

    def __init__(self, db: Database) -> None:
        self.collection = db["generated_testcases"]

    def create(
        self,
        *,
        selection_id: int,
        node_hashes: List[str],
        prompt: str,
        response: dict[str, Any],
        model: str,
        generated_at: Optional[datetime] = None,
    ) -> dict[str, Any]:
        """
        Store a new generation run in MongoDB.
        Returns the created document with its ID converted to a string.
        """
        doc = {
            "selection_id": selection_id,
            "node_hashes": node_hashes,
            "prompt": prompt,
            "response": response,
            "generated_at": generated_at or datetime.now(timezone.utc),
            "model": model,
        }
        result = self.collection.insert_one(doc)
        doc["_id"] = str(result.inserted_id)
        return doc

    def get_by_id(self, doc_id: str) -> dict[str, Any] | None:
        """Retrieve a generation run by its MongoDB ObjectId string."""
        try:
            doc = self.collection.find_one({"_id": ObjectId(doc_id)})
            if doc:
                doc["_id"] = str(doc["_id"])
                return doc
            return None
        except Exception:
            return None

    def get_by_selection_id(self, selection_id: int) -> List[dict[str, Any]]:
        """Retrieve all generation runs for a given selection_id."""
        docs = list(self.collection.find({"selection_id": selection_id}))
        for d in docs:
            d["_id"] = str(d["_id"])
        return docs
