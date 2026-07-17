"""
tests/conftest.py
------------------
Shared pytest fixtures for the entire test suite.

Design decisions:
- Tests use an in-memory SQLite database to avoid touching the real app.db
  file and to run in complete isolation with no cleanup required.
- `override_get_db` replaces the real DB dependency so every test client
  request hits the in-memory DB automatically.
- `client` is function-scoped (default) so each test gets a fresh DB.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, Session
from sqlalchemy.pool import StaticPool

from app.db.base import Base
from app.db.session import get_db
from app.main import create_application


# ---------------------------------------------------------------------------
# In-memory database fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(scope="function")
def db_engine():
    """
    Create a fresh in-memory SQLite engine for each test function.

    StaticPool ensures all connections within a test share the same
    in-memory database (important for SQLite's :memory: which normally
    creates a separate DB per connection).
    """
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    yield engine
    Base.metadata.drop_all(bind=engine)
    engine.dispose()


@pytest.fixture(scope="function")
def db_session(db_engine) -> Session:
    """Provide a database session bound to the in-memory engine."""
    TestingSessionLocal = sessionmaker(
        bind=db_engine, autocommit=False, autoflush=False
    )
    session = TestingSessionLocal()
    try:
        yield session
    finally:
        session.close()


# ---------------------------------------------------------------------------
# FastAPI test client
# ---------------------------------------------------------------------------

@pytest.fixture(scope="function")
def client(db_session: Session) -> TestClient:
    """
    Return a FastAPI TestClient with the DB dependency overridden.

    Every request made through this client will use the in-memory DB
    session, giving full integration coverage without touching real data.
    """
    app = create_application()

    def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db

    with TestClient(app) as test_client:
        yield test_client
