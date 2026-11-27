"""Unit tests for centralized FastAPI dependencies and tenant extraction."""

from typing import Annotated, get_type_hints

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from api.deps import (
    HEADER_WORKSPACE_ID,
    get_knowledge_service,
    get_optional_tenant_context,
    get_tenant_context,
)
from api.v1.ports import KnowledgeServiceProtocol
from core.config import Settings, get_settings
from core.exceptions import register_exception_handlers
from schemas.common import TenantContext


def create_deps_app() -> FastAPI:
    """Create test application using centralized dependencies."""
    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/tenant-protected")
    def protected_route(
        tenant: Annotated[TenantContext, Depends(get_tenant_context)],
    ):
        return {"workspace_id": tenant.workspace_id}

    @app.get("/tenant-optional")
    def optional_route(
        tenant: Annotated[TenantContext | None, Depends(get_optional_tenant_context)],
    ):
        return {"workspace_id": tenant.workspace_id if tenant else None}

    @app.get("/settings-route")
    def settings_route(
        settings: Annotated[Settings, Depends(get_settings)],
    ):
        return {"app_name": settings.app_name}

    return app


def test_tenant_context_success():
    """Verify tenant context is extracted when valid X-Workspace-ID is passed."""
    client = TestClient(create_deps_app())
    response = client.get(
        "/tenant-protected",
        headers={HEADER_WORKSPACE_ID: "tenant-abc-123"},
    )
    assert response.status_code == 200
    assert response.json() == {"workspace_id": "tenant-abc-123"}


def test_tenant_context_missing_header():
    """Verify 400 Bad Request is returned when X-Workspace-ID header is missing."""
    client = TestClient(create_deps_app())
    response = client.get("/tenant-protected")
    assert response.status_code == 400
    data = response.json()
    assert "error" in data
    assert data["error"]["status"] == 400
    assert "X-Workspace-ID" in data["error"]["detail"]


def test_tenant_context_empty_header():
    """Verify 400 Bad Request when X-Workspace-ID is blank."""
    client = TestClient(create_deps_app())
    response = client.get(
        "/tenant-protected",
        headers={HEADER_WORKSPACE_ID: "   "},
    )
    assert response.status_code == 400
    data = response.json()
    assert "error" in data
    assert data["error"]["status"] == 400


def test_get_settings_dependency():
    """Verify settings dependency returns active Settings instance."""
    client = TestClient(create_deps_app())
    response = client.get("/settings-route")
    assert response.status_code == 200
    assert response.json() == {"app_name": "BizCare API"}


def test_tenant_context_invalid_characters():
    """Verify 400 Bad Request when X-Workspace-ID contains invalid characters."""
    client = TestClient(create_deps_app())
    response = client.get(
        "/tenant-protected",
        headers={HEADER_WORKSPACE_ID: "../../invalid/tenant!"},
    )
    assert response.status_code == 400
    data = response.json()
    assert "error" in data
    assert data["error"]["status"] == 400
    assert "Invalid 'X-Workspace-ID' format" in data["error"]["detail"]


def test_optional_tenant_context_provided():
    """Verify optional tenant dependency returns context when header is provided."""
    client = TestClient(create_deps_app())
    response = client.get(
        "/tenant-optional",
        headers={HEADER_WORKSPACE_ID: "tenant-opt-999"},
    )
    assert response.status_code == 200
    assert response.json() == {"workspace_id": "tenant-opt-999"}


def test_optional_tenant_context_omitted():
    """Verify optional tenant dependency returns None when header is missing."""
    client = TestClient(create_deps_app())
    response = client.get("/tenant-optional")
    assert response.status_code == 200
    assert response.json() == {"workspace_id": None}


def test_get_knowledge_service_return_type_uses_port_protocol():
    """Verify get_knowledge_service declares KnowledgeServiceProtocol as its return type."""
    hints = get_type_hints(get_knowledge_service)
    assert hints["return"] is KnowledgeServiceProtocol
