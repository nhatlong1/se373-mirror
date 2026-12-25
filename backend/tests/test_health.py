"""Unit tests for the /health and /health/ready probe endpoints."""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.v1.endpoints.health import router as health_router
from core.middleware import HEADER_REQUEST_ID, RequestIDMiddleware
from observability.langfuse_client import (
    record_langfuse_error,
    reset_langfuse_client,
    set_langfuse_auth_verified,
)


def test_health_endpoint():
    """Verify /health returns 200 with status ok and version."""
    app = FastAPI()
    app.add_middleware(RequestIDMiddleware)
    app.include_router(health_router)

    client = TestClient(app)
    response = client.get("/health")
    assert response.status_code == 200
    data = response.json()
    assert set(data.keys()) == {"status", "version", "timestamp"}
    assert data["status"] == "ok"
    assert "version" in data
    assert "timestamp" in data
    assert HEADER_REQUEST_ID in response.headers


def test_readiness_endpoint_reports_telemetry_status_and_never_leaks_secrets(monkeypatch):
    """Verify /health/ready exposes sanitized Langfuse status and degrades on auth/runtime errors."""
    reset_langfuse_client()
    for key in ("LANGFUSE_ENABLED", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY", "LANGFUSE_HOST"):
        monkeypatch.delenv(key, raising=False)

    app = FastAPI()
    app.add_middleware(RequestIDMiddleware)
    app.include_router(health_router)
    client = TestClient(app)

    try:
        # 1. Disabled & healthy
        set_langfuse_auth_verified(False)
        resp = client.get("/health/ready")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "ok"
        assert "version" in data
        assert "timestamp" in data
        assert data["telemetry"] == {
            "enabled": False,
            "auth_verified": False,
            "error_count": 0,
            "last_error": None,
        }

        # 2. Enabled + auth verified -> ok
        secret = "sk-lf-super-secret-value-99999"  # pragma: allowlist secret
        monkeypatch.setenv("LANGFUSE_ENABLED", "true")
        monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-ready-123456")  # pragma: allowlist secret
        monkeypatch.setenv("LANGFUSE_SECRET_KEY", secret)
        set_langfuse_auth_verified(True)

        resp_ok = client.get("/health/ready")
        assert resp_ok.status_code == 200
        data_ok = resp_ok.json()
        assert data_ok["status"] == "ok"
        assert data_ok["telemetry"]["enabled"] is True
        assert data_ok["telemetry"]["auth_verified"] is True
        assert data_ok["telemetry"]["error_count"] == 0
        assert data_ok["telemetry"]["last_error"] is None

        # 3. Runtime error with secret/PII in exception message -> degraded, sanitized summary only
        record_langfuse_error(
            "observation_update",
            RuntimeError(f"Export failed with key {secret} and phone 0901234567"),
            message="Langfuse observation update failed",
        )
        resp_deg = client.get("/health/ready")
        assert resp_deg.status_code == 200
        data_deg = resp_deg.json()
        assert data_deg["status"] == "degraded"
        assert data_deg["telemetry"]["error_count"] == 1
        assert data_deg["telemetry"]["last_error"] == "observation_update: RuntimeError"
        raw_body = resp_deg.text
        assert secret not in raw_body
        assert "0901234567" not in raw_body
        assert "Traceback" not in raw_body
    finally:
        reset_langfuse_client()
