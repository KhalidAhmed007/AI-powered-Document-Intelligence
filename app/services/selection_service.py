"""
app/services/selection_service.py
----------------------------------
Business logic for named selections.
"""

from __future__ import annotations

import logging
from typing import Optional

from sqlalchemy.orm import Session, joinedload

from app.models.document import DocumentVersion
from app.models.node import Node
from app.models.selection import Selection, SelectionNode

logger = logging.getLogger(__name__)


class SelectionService:
    """Stateless service — receives a DB session per call."""

    def __init__(self, db: Session) -> None:
        self._db = db

    # ------------------------------------------------------------------
    # Create
    # ------------------------------------------------------------------

    def create_selection(
        self,
        *,
        name: str,
        version_id: int,
        node_ids: list[int],
        description: str | None = None,
    ) -> Selection:
        """
        Create a named selection pinned to *version_id*.

        Raises ValueError with a descriptive message on:
          - version_id not found
          - duplicate selection name within version
          - any node_id not belonging to the given version
        """
        # 1. Version must exist
        version = (
            self._db.query(DocumentVersion)
            .filter(DocumentVersion.id == version_id)
            .first()
        )
        if version is None:
            raise ValueError(f"DocumentVersion {version_id} not found.")

        # 2. Name must be unique within version
        existing = (
            self._db.query(Selection.id)
            .filter(Selection.version_id == version_id, Selection.name == name)
            .first()
        )
        if existing is not None:
            raise ValueError(
                f"Selection name '{name}' already exists for version {version_id}."
            )

        # 3. All node_ids must belong to this version
        valid_nodes = (
            self._db.query(Node)
            .filter(Node.id.in_(node_ids), Node.version_id == version_id)
            .all()
        )
        valid_ids = {n.id for n in valid_nodes}
        invalid = set(node_ids) - valid_ids
        if invalid:
            raise ValueError(
                f"Node IDs {sorted(invalid)} do not belong to version {version_id}."
            )

        # 4. Persist
        selection = Selection(
            name=name,
            version_id=version_id,
            description=description,
        )
        self._db.add(selection)
        self._db.flush()  # assigns selection.id

        for nid in node_ids:
            self._db.add(
                SelectionNode(selection_id=selection.id, node_id=nid)
            )

        self._db.commit()
        self._db.refresh(selection)
        logger.info("Created selection id=%d name=%r", selection.id, name)
        return selection

    # ------------------------------------------------------------------
    # Read
    # ------------------------------------------------------------------

    def get_selection(self, selection_id: int) -> Optional[Selection]:
        """Return a selection with its nodes eagerly loaded, or None."""
        return (
            self._db.query(Selection)
            .options(
                joinedload(Selection.selection_nodes).joinedload(
                    SelectionNode.node
                )
            )
            .filter(Selection.id == selection_id)
            .first()
        )
