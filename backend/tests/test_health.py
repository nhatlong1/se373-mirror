"""Unit tests for the /health probe endpoint."""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.v1.endpoints.health import router as health_router
from core.middleware import HEADER_REQUEST_ID, RequestIDMiddleware


def test_health_endpoint():
    """Verify /health returns 200 with status ok and version."""
    app = FastAPI()
    app.add_middleware(RequestIDMiddleware)
    app.include_router(health_router)

    client = TestClient(app)
    response = client.get("/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert "version" in data
    assert "timestamp" in data
    assert HEADER_REQUEST_ID in response.headers
