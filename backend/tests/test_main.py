"""Integration tests for FastAPI application factory and server entrypoint."""

from unittest.mock import patch

from fastapi.testclient import TestClient

from core.middleware import HEADER_REQUEST_ID
from main import app, create_app, main


def test_create_app_metadata():
    """Verify application metadata and OpenAPI configurations."""
    test_app = create_app()
    assert test_app.title == "BizCare API"
    assert test_app.version == "0.1.0"
    assert test_app.docs_url == "/docs"


def test_app_health_endpoint():
    """Verify default app instance serves /health with Request-ID."""
    client = TestClient(app)
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert HEADER_REQUEST_ID in response.headers


def test_app_cors_headers():
    """Verify CORS middleware is active on application."""
    client = TestClient(app)
    response = client.options(
        "/health",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert response.status_code == 200
    assert "access-control-allow-origin" in response.headers

    get_response = client.get("/health", headers={"Origin": "http://localhost:3000"})
    assert "access-control-expose-headers" in get_response.headers
    assert (
        HEADER_REQUEST_ID.lower()
        in get_response.headers["access-control-expose-headers"].lower()
    )


def test_health_only_on_global_route():
    """Verify /health is available only at global root, not /api/v1/health."""
    client = TestClient(app, raise_server_exceptions=False)
    global_res = client.get("/health")
    assert global_res.status_code == 200
    assert global_res.json()["status"] == "ok"

    v1_res = client.get("/api/v1/health")
    assert v1_res.status_code == 404


def test_main_disables_uvicorn_proxy_headers():
    """Verify uvicorn.run is invoked with proxy_headers=False so RateLimitMiddleware owns proxy trust."""
    with patch("main.uvicorn.run") as mock_run:
        main()
    mock_run.assert_called_once()
    assert mock_run.call_args.kwargs["proxy_headers"] is False
