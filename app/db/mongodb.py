"""
app/db/mongodb.py
------------------
MongoDB client and database provider.
"""

from __future__ import annotations

from collections.abc import Generator
from typing import Annotated

from fastapi import Depends
from pymongo import MongoClient
from pymongo.database import Database

from app.core.config import settings

_client: MongoClient | None = None


def get_mongo_client() -> MongoClient:
    """Retrieve or initialize the global MongoClient singleton."""
    global _client
    if _client is None:
        _client = MongoClient(settings.MONGO_URI)
    return _client


def get_mongo_db() -> Database:
    """Retrieve the configured MongoDB Database instance."""
    client = get_mongo_client()
    return client[settings.MONGO_DB_NAME]


def get_mongodb() -> Generator[Database, None, None]:
    """FastAPI dependency for accessing the MongoDB database."""
    db = get_mongo_db()
    yield db


# Dependency alias for inject-friendly routes
MongoDb = Annotated[Database, Depends(get_mongodb)]
