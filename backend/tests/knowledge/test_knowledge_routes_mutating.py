"""Unit tests for mutating knowledge HTTP routes under /api/v1/kb returning 202 Accepted and RFC 9457 429 mapping."""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.deps import HEADER_WORKSPACE_ID, get_knowledge_service, require_portal_owner
from api.v1.endpoints.kb import router as kb_router
from core.exceptions import register_exception_handlers
from schemas.auth import User, UserRole
from services.knowledge.admission import QueueFullError
from services.knowledge.schemas import OperationHandle, OperationKind, OperationStatus


def create_test_app(mock_service: MagicMock) -> FastAPI:
    """Create a FastAPI application with kb_router and mock KnowledgeService dependency."""
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(kb_router, prefix="/api/v1/kb")

    mock_owner = User(
        user_id="usr_test_owner",
        username="test_owner",
        email="owner@test.local",
        role=UserRole.OWNER,
        full_name="Test Owner",
        created_at="2026-11-01T00:00:00Z",
    )
    app.dependency_overrides[get_knowledge_service] = lambda: mock_service
    app.dependency_overrides[require_portal_owner] = lambda: mock_owner
    return app


@pytest.fixture
def mock_knowledge_service() -> MagicMock:
    """Provide a mock KnowledgeService with async mutating methods returning OperationHandle."""
    service = MagicMock()
    service.ingest_file = AsyncMock()
    service.ingest_directory = AsyncMock()
    service.reindex = AsyncMock()
    service.rollback = AsyncMock()
    service.retract = AsyncMock()
    service.delete = AsyncMock()
    return service


def test_missing_workspace_header_returns_400(
    mock_knowledge_service: MagicMock,
) -> None:
    """Verify missing X-Workspace-ID header returns RFC 9457 400 Bad Request."""
    app = create_test_app(mock_knowledge_service)
    client = TestClient(app)

    response = client.post(
        "/api/v1/kb/documents/ingest-directory", json={"dir_path": "/tmp/test"}
    )
    assert response.status_code == 400
    data = response.json()
    assert "error" in data
    assert data["error"]["status"] == 400
    assert "X-Workspace-ID" in data["error"]["detail"]


def test_ingest_file_returns_202_accepted(
    mock_knowledge_service: MagicMock,
    tmp_path,
) -> None:
    """Verify POST /documents/ingest returns 202 Accepted with OperationHandle."""
    op_id = f"op-{uuid4().hex[:8]}"
    handle = OperationHandle(
        op_id=op_id,
        kind=OperationKind.INGEST,
        status=OperationStatus.QUEUED,
        workspace_id="test-workspace",
        doc_id="policy.md",
        submitted_at=datetime.now(UTC),
    )
    mock_knowledge_service.ingest_file.return_value = handle

    app = create_test_app(mock_knowledge_service)
    client = TestClient(app)

    file_content = b"# Return Policy\nValid content."
    files = {"file": ("policy.md", file_content, "text/markdown")}
    headers = {HEADER_WORKSPACE_ID: "test-workspace"}

    response = client.post(
        "/api/v1/kb/documents/ingest",
        headers=headers,
        files=files,
        data={"actor": "admin-user"},
    )

    assert response.status_code == 202
    data = response.json()
    assert data["op_id"] == op_id
    assert data["kind"] == "ingest"
    assert data["status"] == OperationStatus.QUEUED.value
    assert data["workspace_id"] == "test-workspace"
    assert data["doc_id"] == "policy.md"

    mock_knowledge_service.ingest_file.assert_awaited_once()
    kwargs = mock_knowledge_service.ingest_file.await_args.kwargs
    assert kwargs["workspace_id"] == "test-workspace"
    assert kwargs["actor"] == "admin-user"


def test_ingest_directory_returns_202_accepted(
    mock_knowledge_service: MagicMock,
) -> None:
    """Verify POST /documents/ingest-directory returns 202 Accepted with OperationHandle."""
    op_id = f"op-{uuid4().hex[:8]}"
    handle = OperationHandle(
        op_id=op_id,
        kind=OperationKind.INGEST,
        status=OperationStatus.QUEUED,
        workspace_id="test-workspace",
        doc_id="docs_folder",
        submitted_at=datetime.now(UTC),
    )
    mock_knowledge_service.ingest_directory.return_value = handle

    app = create_test_app(mock_knowledge_service)
    client = TestClient(app)

    headers = {HEADER_WORKSPACE_ID: "test-workspace"}
    payload = {
        "dir_path": "/var/data/docs",
        "recursive": True,
        "actor": "admin-sync",
    }

    response = client.post(
        "/api/v1/kb/documents/ingest-directory",
        headers=headers,
        json=payload,
    )

    assert response.status_code == 202
    data = response.json()
    assert data["op_id"] == op_id
    assert data["kind"] == "ingest"
    assert data["status"] == OperationStatus.QUEUED.value

    mock_knowledge_service.ingest_directory.assert_awaited_once_with(
        workspace_id="test-workspace",
        dir_path="/var/data/docs",
        actor="admin-sync",
        recursive=True,
    )


def test_reindex_returns_202_accepted(mock_knowledge_service: MagicMock) -> None:
    """Verify POST /documents/{doc_id}/index returns 202 Accepted with OperationHandle."""
    op_id = f"op-{uuid4().hex[:8]}"
    handle = OperationHandle(
        op_id=op_id,
        kind=OperationKind.INDEX,
        status=OperationStatus.QUEUED,
        workspace_id="test-workspace",
        doc_id="policies/refund.md",
        submitted_at=datetime.now(UTC),
    )
    mock_knowledge_service.reindex.return_value = handle

    app = create_test_app(mock_knowledge_service)
    client = TestClient(app)

    headers = {HEADER_WORKSPACE_ID: "test-workspace"}
    response = client.post(
        "/api/v1/kb/documents/policies/refund.md/index",
        headers=headers,
        params={"actor": "ops-user"},
    )

    assert response.status_code == 202
    data = response.json()
    assert data["op_id"] == op_id
    assert data["kind"] == "index"
    assert data["doc_id"] == "policies/refund.md"

    mock_knowledge_service.reindex.assert_awaited_once_with(
        workspace_id="test-workspace",
        doc_id="policies/refund.md",
        actor="ops-user",
    )


def test_rollback_returns_202_accepted(mock_knowledge_service: MagicMock) -> None:
    """Verify POST /documents/{doc_id}/rollback returns 202 Accepted with OperationHandle."""
    op_id = f"op-{uuid4().hex[:8]}"
    handle = OperationHandle(
        op_id=op_id,
        kind=OperationKind.ROLLBACK,
        status=OperationStatus.QUEUED,
        workspace_id="test-workspace",
        doc_id="policies/refund.md",
        submitted_at=datetime.now(UTC),
    )
    mock_knowledge_service.rollback.return_value = handle

    app = create_test_app(mock_knowledge_service)
    client = TestClient(app)

    headers = {HEADER_WORKSPACE_ID: "test-workspace"}
    payload = {"target_version": 2, "actor": "rollback-actor"}
    response = client.post(
        "/api/v1/kb/documents/policies/refund.md/rollback",
        headers=headers,
        json=payload,
    )

    assert response.status_code == 202
    data = response.json()
    assert data["op_id"] == op_id
    assert data["kind"] == "rollback"
    assert data["doc_id"] == "policies/refund.md"

    mock_knowledge_service.rollback.assert_awaited_once_with(
        workspace_id="test-workspace",
        doc_id="policies/refund.md",
        target_version=2,
        actor="rollback-actor",
    )


def test_retract_returns_202_accepted(mock_knowledge_service: MagicMock) -> None:
    """Verify POST /documents/{doc_id}/retract returns 202 Accepted with OperationHandle."""
    op_id = f"op-{uuid4().hex[:8]}"
    handle = OperationHandle(
        op_id=op_id,
        kind=OperationKind.RETRACT,
        status=OperationStatus.QUEUED,
        workspace_id="test-workspace",
        doc_id="policies/obsolete.md",
        submitted_at=datetime.now(UTC),
    )
    mock_knowledge_service.retract.return_value = handle

    app = create_test_app(mock_knowledge_service)
    client = TestClient(app)

    headers = {HEADER_WORKSPACE_ID: "test-workspace"}
    response = client.post(
        "/api/v1/kb/documents/policies/obsolete.md/retract",
        headers=headers,
        params={"actor": "compliance-officer"},
    )

    assert response.status_code == 202
    data = response.json()
    assert data["op_id"] == op_id
    assert data["kind"] == "retract"

    mock_knowledge_service.retract.assert_awaited_once_with(
        workspace_id="test-workspace",
        doc_id="policies/obsolete.md",
        actor="compliance-officer",
    )


def test_delete_returns_202_accepted(mock_knowledge_service: MagicMock) -> None:
    """Verify DELETE /documents/{doc_id} returns 202 Accepted with OperationHandle."""
    op_id = f"op-{uuid4().hex[:8]}"
    handle = OperationHandle(
        op_id=op_id,
        kind=OperationKind.DELETE,
        status=OperationStatus.QUEUED,
        workspace_id="test-workspace",
        doc_id="policies/purged.md",
        submitted_at=datetime.now(UTC),
    )
    mock_knowledge_service.delete.return_value = handle

    app = create_test_app(mock_knowledge_service)
    client = TestClient(app)

    headers = {HEADER_WORKSPACE_ID: "test-workspace"}
    response = client.delete(
        "/api/v1/kb/documents/policies/purged.md",
        headers=headers,
        params={"actor": "admin-purge"},
    )

    assert response.status_code == 202
    data = response.json()
    assert data["op_id"] == op_id
    assert data["kind"] == "delete"

    mock_knowledge_service.delete.assert_awaited_once_with(
        workspace_id="test-workspace",
        doc_id="policies/purged.md",
        actor="admin-purge",
    )


def test_delete_post_alias_returns_202_accepted(
    mock_knowledge_service: MagicMock,
) -> None:
    """Verify POST /documents/{doc_id}/delete alias returns 202 Accepted with OperationHandle."""
    op_id = f"op-{uuid4().hex[:8]}"
    handle = OperationHandle(
        op_id=op_id,
        kind=OperationKind.DELETE,
        status=OperationStatus.QUEUED,
        workspace_id="test-workspace",
        doc_id="policies/purged.md",
        submitted_at=datetime.now(UTC),
    )
    mock_knowledge_service.delete.return_value = handle

    app = create_test_app(mock_knowledge_service)
    client = TestClient(app)

    headers = {HEADER_WORKSPACE_ID: "test-workspace"}
    response = client.post(
        "/api/v1/kb/documents/policies/purged.md/delete",
        headers=headers,
        params={"actor": "admin-purge"},
    )

    assert response.status_code == 202
    data = response.json()
    assert data["op_id"] == op_id
    assert data["kind"] == "delete"


def test_main_app_mounts_kb_router_canonical_and_alias(
    mock_knowledge_service: MagicMock,
) -> None:
    """Verify create_app mounts kb router at /api/v1/kb and /api/kb."""
    from main import create_app

    mock_owner = User(
        user_id="usr_test_owner",
        username="test_owner",
        email="owner@test.local",
        role=UserRole.OWNER,
        full_name="Test Owner",
        created_at="2026-11-01T00:00:00Z",
    )
    app = create_app()
    app.dependency_overrides[get_knowledge_service] = lambda: mock_knowledge_service
    app.dependency_overrides[require_portal_owner] = lambda: mock_owner

    op_id = f"op-{uuid4().hex[:8]}"
    handle = OperationHandle(
        op_id=op_id,
        kind=OperationKind.INDEX,
        status=OperationStatus.QUEUED,
        workspace_id="test-workspace",
        doc_id="guide.md",
        submitted_at=datetime.now(UTC),
    )
    mock_knowledge_service.reindex.return_value = handle

    client = TestClient(app)
    headers = {HEADER_WORKSPACE_ID: "test-workspace"}

    # Canonical versioned route
    res1 = client.post("/api/v1/kb/documents/guide.md/index", headers=headers)
    assert res1.status_code == 202
    assert res1.json()["op_id"] == op_id

    # Unversioned alias route
    res2 = client.post("/api/kb/documents/guide.md/index", headers=headers)
    assert res2.status_code == 202
    assert res2.json()["op_id"] == op_id


def test_queue_full_error_maps_to_http_429_rfc_9457(
    mock_knowledge_service: MagicMock,
) -> None:
    """Verify QueueFullError is mapped to HTTP 429 with Retry-After: 5 and RFC 9457 ErrorEnvelope."""
    mock_knowledge_service.reindex.side_effect = QueueFullError(
        workspace_id="test-workspace",
        doc_id="busy.md",
        limit=5,
    )

    app = create_test_app(mock_knowledge_service)
    client = TestClient(app)

    headers = {HEADER_WORKSPACE_ID: "test-workspace"}
    response = client.post(
        "/api/v1/kb/documents/busy.md/index",
        headers=headers,
    )

    assert response.status_code == 429
    assert response.headers.get("Retry-After") == "5"

    data = response.json()
    assert "error" in data
    error = data["error"]
    assert error["status"] == 429
    assert error["title"] in ("Too Many Requests", "Workspace Queue Full")
    assert "Queue full" in error["detail"]
    assert error["type"] in ("about:blank", "urn:problem:queue-full")


def test_kb_schemas_inherit_base_schema() -> None:
    """Verify KB schemas inherit BaseSchema, forbid extra fields, and strip strings."""
    from pydantic import ValidationError

    from schemas.base import BaseSchema
    from schemas.kb import IngestDirectoryRequest, RollbackRequest

    assert issubclass(IngestDirectoryRequest, BaseSchema)
    assert issubclass(RollbackRequest, BaseSchema)

    req = IngestDirectoryRequest(dir_path="  /docs  ", actor="  admin  ")
    assert req.dir_path == "/docs"
    assert req.actor == "admin"

    with pytest.raises(ValidationError):
        IngestDirectoryRequest.model_validate(
            {"dir_path": "/docs", "extra_field": "forbidden"}
        )

    with pytest.raises(ValidationError):
        RollbackRequest(target_version=0)  # ge=1 violated


def test_ingest_file_rejects_path_traversal(
    mock_knowledge_service: MagicMock,
    tmp_path,
) -> None:
    """Verify POST /documents/ingest rejects doc_id or filename attempting path traversal."""
    app = create_test_app(mock_knowledge_service)
    client = TestClient(app)

    file_content = b"# Traversal Test"
    files = {"file": ("normal.md", file_content, "text/markdown")}
    headers = {HEADER_WORKSPACE_ID: "test-workspace"}

    # Relative path traversal
    res = client.post(
        "/api/v1/kb/documents/ingest",
        headers=headers,
        files=files,
        data={"doc_id": "../../etc/evil.md"},
    )
    assert res.status_code == 400
    assert "Path traversal" in res.json()["error"]["detail"]

    # Absolute path traversal
    files2 = {"file": ("normal.md", file_content, "text/markdown")}
    res2 = client.post(
        "/api/v1/kb/documents/ingest",
        headers=headers,
        files=files2,
        data={"doc_id": "/root/secret.md"},
    )
    assert res2.status_code == 400
    assert "Path traversal" in res2.json()["error"]["detail"]
