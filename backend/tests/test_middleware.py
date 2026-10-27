"""Unit tests for Request-ID correlation and HTTP logging middleware."""

import uuid

from fastapi import FastAPI
from fastapi.testclient import TestClient

from core.middleware import (
    HEADER_REQUEST_ID,
    AccessLogMiddleware,
    RequestIDMiddleware,
)


def create_test_app() -> FastAPI:
    """Create a test FastAPI instance with middleware attached."""
    app = FastAPI()
    app.add_middleware(AccessLogMiddleware)
    app.add_middleware(RequestIDMiddleware)

    @app.get("/test")
    def test_endpoint():
        return {"status": "ok"}

    return app


def test_request_id_generated_when_missing():
    """Verify that a UUID4 request ID is generated and returned in headers."""
    client = TestClient(create_test_app())
    response = client.get("/test")
    assert response.status_code == 200
    assert HEADER_REQUEST_ID in response.headers
    req_id = response.headers[HEADER_REQUEST_ID]
    # Check valid UUID
    parsed = uuid.UUID(req_id)
    assert str(parsed) == req_id


def test_request_id_preserved_when_provided():
    """Verify that a client-provided X-Request-ID is preserved and propagated."""
    client = TestClient(create_test_app())
    custom_id = "client-trace-12345"
    response = client.get("/test", headers={HEADER_REQUEST_ID: custom_id})
    assert response.status_code == 200
    assert response.headers.get(HEADER_REQUEST_ID) == custom_id


def test_request_id_regenerated_when_unsafe():
    """Verify that an unsafe/malformed X-Request-ID is discarded and replaced with UUID4."""
    client = TestClient(create_test_app())
    unsafe_id = "bad\r\nheader: injection; <script>"
    response = client.get("/test", headers={HEADER_REQUEST_ID: unsafe_id})
    assert response.status_code == 200
    assert HEADER_REQUEST_ID in response.headers
    generated_id = response.headers[HEADER_REQUEST_ID]
    assert generated_id != unsafe_id
    parsed = uuid.UUID(generated_id)
    assert str(parsed) == generated_id
