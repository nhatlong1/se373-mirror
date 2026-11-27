"""Unit tests for RFC 9457 centralized exception handlers."""

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import BaseModel

from core.exceptions import (
    BadRequestError,
    NotFoundError,
    PayloadTooLargeError,
    UnauthorizedError,
    register_exception_handlers,
)
from services.knowledge.document_store import InvalidDocIdError


class SamplePayload(BaseModel):
    """Sample model for testing validation errors."""

    count: int


def create_app_with_handlers() -> FastAPI:
    """Create test FastAPI application with registered exception handlers."""
    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/not-found")
    def trigger_not_found():
        raise NotFoundError(detail="Requested resource was not found.")

    @app.get("/bad-request")
    def trigger_bad_request():
        raise BadRequestError(detail="The parameter is invalid.")

    @app.get("/http-error")
    def trigger_http_error():
        raise HTTPException(status_code=403, detail="Access denied.")

    @app.get("/auth-error")
    def trigger_auth_error():
        raise HTTPException(
            status_code=401,
            detail="Unauthorized",
            headers={"WWW-Authenticate": "Bearer realm='BizCare'"},
        )

    @app.get("/custom-auth-error")
    def trigger_custom_auth_error():
        raise UnauthorizedError(
            detail="Authentication token required.",
            headers={"WWW-Authenticate": "Bearer realm='BizCare'"},
        )

    @app.post("/validate")
    def trigger_validation(payload: SamplePayload):
        return {"count": payload.count}

    @app.get("/crash")
    def trigger_crash():
        raise RuntimeError("Unexpected failure")

    @app.get("/invalid-doc-id")
    def trigger_invalid_doc_id():
        raise InvalidDocIdError("Invalid doc_id '/root/secret.md': Path traversal or absolute path is not allowed.")

    @app.get("/payload-too-large")
    def trigger_payload_too_large():
        raise PayloadTooLargeError(detail="Uploaded file exceeds limit.")

    return app


def test_custom_not_found_exception():
    """Verify custom NotFoundError yields RFC 9457 formatted response."""
    client = TestClient(create_app_with_handlers())
    response = client.get("/not-found")
    assert response.status_code == 404
    data = response.json()
    assert "error" in data
    error = data["error"]
    assert error["status"] == 404
    assert error["title"] == "Not Found"
    assert error["detail"] == "Requested resource was not found."
    assert error["instance"] == "/not-found"


def test_custom_bad_request_exception():
    """Verify custom BadRequestError yields RFC 9457 formatted response."""
    client = TestClient(create_app_with_handlers())
    response = client.get("/bad-request")
    assert response.status_code == 400
    data = response.json()
    assert "error" in data
    error = data["error"]
    assert error["status"] == 400
    assert error["title"] == "Bad Request"
    assert error["detail"] == "The parameter is invalid."


def test_standard_http_exception():
    """Verify Starlette/FastAPI HTTPException yields RFC 9457 error."""
    client = TestClient(create_app_with_handlers())
    response = client.get("/http-error")
    assert response.status_code == 403
    data = response.json()
    assert "error" in data
    error = data["error"]
    assert error["status"] == 403
    assert error["title"] == "Forbidden"
    assert error["detail"] == "Access denied."


def test_http_exception_preserves_headers():
    """Verify HTTPException response preserves custom headers like WWW-Authenticate."""
    client = TestClient(create_app_with_handlers())
    response = client.get("/auth-error")
    assert response.status_code == 401
    assert "www-authenticate" in response.headers
    assert response.headers["www-authenticate"] == "Bearer realm='BizCare'"
    data = response.json()
    assert "error" in data
    assert data["error"]["status"] == 401
    assert data["error"]["title"] == "Unauthorized"


def test_custom_unauthorized_exception_preserves_headers():
    """Verify custom UnauthorizedError response preserves custom headers like WWW-Authenticate."""
    client = TestClient(create_app_with_handlers())
    response = client.get("/custom-auth-error")
    assert response.status_code == 401
    assert "www-authenticate" in response.headers
    assert response.headers["www-authenticate"] == "Bearer realm='BizCare'"
    data = response.json()
    assert "error" in data
    assert data["error"]["status"] == 401
    assert data["error"]["title"] == "Unauthorized"
    assert data["error"]["detail"] == "Authentication token required."


def test_validation_error_rfc9457():
    """Verify RequestValidationError yields 422 with invalid_params list."""
    client = TestClient(create_app_with_handlers())
    response = client.post("/validate", json={"count": "not-a-number"})
    assert response.status_code == 422
    data = response.json()
    assert "error" in data
    error = data["error"]
    assert error["status"] == 422
    assert error["title"] == "Unprocessable Entity"
    assert error["invalid_params"] is not None
    assert len(error["invalid_params"]) > 0


def test_unhandled_exception_rfc9457():
    """Verify unhandled Exception yields RFC 9457 500 Internal Server Error."""
    client = TestClient(create_app_with_handlers(), raise_server_exceptions=False)
    response = client.get("/crash")
    assert response.status_code == 500
    data = response.json()
    assert "error" in data
    error = data["error"]
    assert error["status"] == 500
    assert error["title"] == "Internal Server Error"


def test_routing_404_catches_http_exception():
    """Verify unrouted path triggers 404 instead of falling back to 500 unhandled."""
    client = TestClient(create_app_with_handlers(), raise_server_exceptions=False)
    response = client.get("/non-existent-route")
    assert response.status_code == 404
    data = response.json()
    assert "error" in data
    error = data["error"]
    assert error["status"] == 404
    assert error["title"] == "Not Found"


def test_invalid_doc_id_error_rfc9457_400():
    """Verify domain InvalidDocIdError maps to RFC 9457 400 Bad Request."""
    client = TestClient(create_app_with_handlers())
    response = client.get("/invalid-doc-id")
    assert response.status_code == 400
    error = response.json()["error"]
    assert error["status"] == 400
    assert error["title"] == "Bad Request"
    assert "Invalid doc_id" in error["detail"]
    assert error["instance"] == "/invalid-doc-id"


def test_payload_too_large_error_rfc9457_413():
    """Verify PayloadTooLargeError maps to RFC 9457 413 Payload Too Large."""
    client = TestClient(create_app_with_handlers())
    response = client.get("/payload-too-large")
    assert response.status_code == 413
    error = response.json()["error"]
    assert error["status"] == 413
    assert error["title"] == "Payload Too Large"
    assert error["detail"] == "Uploaded file exceeds limit."
    assert error["instance"] == "/payload-too-large"
