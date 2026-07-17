"""
tests/test_health.py
---------------------
Smoke test: verify the application starts correctly and the health
endpoint responds.  This is intentionally minimal — it proves the
entire initialization chain (config → DB → app factory) works.
"""

from fastapi.testclient import TestClient


def test_health_check(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert "version" in body


def test_openapi_schema_accessible(client: TestClient) -> None:
    response = client.get("/api/v1/openapi.json")
    assert response.status_code == 200
    assert "openapi" in response.json()
