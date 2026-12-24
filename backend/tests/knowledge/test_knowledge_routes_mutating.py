"""Unit tests for mutating knowledge HTTP routes under /api/v1/kb returning 202 Accepted and RFC 9457 429 mapping."""

import hashlib
import shutil
from datetime import UTC, datetime
from pathlib import Path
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
from services.knowledge.schemas import (
    DocType,
    DocumentManifest,
    DocumentState,
    OperationHandle,
    OperationKind,
    OperationStatus,
)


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
    service.get_document = AsyncMock(return_value=None)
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

    response = client.post("/api/v1/kb/documents/ingest-directory", json={"dir_path": "/tmp/test"})
    assert response.status_code == 400
    data = response.json()
    assert "error" in data
    assert data["error"]["status"] == 400
    assert "X-Workspace-ID" in data["error"]["detail"]


@pytest.mark.parametrize("client_actor", [None, "admin-user", "owner", "spoofed-actor"])
def test_ingest_file_returns_202_accepted(
    client_actor: str | None,
    mock_knowledge_service: MagicMock,
    tmp_path,
) -> None:
    """Verify POST /documents/ingest returns 202 Accepted and attributes action to owner.username."""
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
    form_data = {"actor": client_actor} if client_actor is not None else None

    response = client.post(
        "/api/v1/kb/documents/ingest",
        headers=headers,
        files=files,
        data=form_data,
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
    assert kwargs["actor"] == "test_owner"


@pytest.mark.parametrize("client_actor", [None, "owner", "spoofed-actor"])
def test_edit_document_returns_202_accepted(
    client_actor: str | None,
    mock_knowledge_service: MagicMock,
) -> None:
    """Verify POST /documents/{doc_id}/edit returns 202 Accepted and attributes action to owner.username."""
    op_id = f"op-{uuid4().hex[:8]}"
    handle = OperationHandle(
        op_id=op_id,
        kind=OperationKind.INGEST,
        status=OperationStatus.QUEUED,
        workspace_id="test-workspace",
        doc_id="policies/faq.md",
        submitted_at=datetime.now(UTC),
    )
    old_sha = hashlib.sha256(b"# Old policy\nOld body.").hexdigest()
    mock_knowledge_service.get_document = AsyncMock(
        return_value=DocumentManifest(
            workspace_id="test-workspace",
            doc_id="policies/faq.md",
            doc_key="key-policies-faq",
            doc_type=DocType.MARKDOWN,
            state=DocumentState.ACTIVE,
            latest_version=1,
            latest_sha256=old_sha,
            active_version=1,
            active_sha256=old_sha,
            indexed_version=1,
            created_at="2026-11-01T00:00:00Z",
            updated_at="2026-11-01T00:00:00Z",
        )
    )
    mock_knowledge_service.ingest_file.return_value = handle

    app = create_test_app(mock_knowledge_service)
    client = TestClient(app)

    headers = {HEADER_WORKSPACE_ID: "test-workspace"}
    payload: dict[str, str] = {"content": "# Chính sách cập nhật\nNội dung mới."}
    if client_actor is not None:
        payload["actor"] = client_actor

    response = client.post(
        "/api/v1/kb/documents/policies/faq.md/edit",
        headers=headers,
        json=payload,
    )

    try:
        assert response.status_code == 202
        data = response.json()
        assert data["op_id"] == op_id
        assert data["kind"] == "ingest"
        assert data["status"] == OperationStatus.QUEUED.value

        mock_knowledge_service.ingest_file.assert_awaited_once()
        kwargs = mock_knowledge_service.ingest_file.await_args.kwargs
        assert kwargs["workspace_id"] == "test-workspace"
        assert kwargs["actor"] == "test_owner"
    finally:
        if mock_knowledge_service.ingest_file.await_args is not None:
            staging_root = mock_knowledge_service.ingest_file.await_args.kwargs.get("ingestion_root")
            if staging_root is not None:
                shutil.rmtree(Path(staging_root), ignore_errors=True)


@pytest.mark.parametrize("client_actor", [None, "admin-sync", "spoofed-actor"])
def test_ingest_directory_returns_202_accepted(
    client_actor: str | None,
    mock_knowledge_service: MagicMock,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify POST /documents/ingest-directory returns 202 Accepted and attributes action to owner.username."""
    monkeypatch.setenv("KB_INGEST_ROOT_DIR", str(tmp_path))
    (tmp_path / "test-workspace" / "docs").mkdir(parents=True)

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
    payload: dict[str, object] = {
        "dir_path": "docs",
        "recursive": True,
    }
    if client_actor is not None:
        payload["actor"] = client_actor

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
        dir_path="docs",
        actor="test_owner",
        recursive=True,
    )


@pytest.mark.parametrize("client_actor", [None, "ops-user", "spoofed-actor"])
def test_reindex_returns_202_accepted(
    client_actor: str | None,
    mock_knowledge_service: MagicMock,
) -> None:
    """Verify POST /documents/{doc_id}/index returns 202 Accepted and attributes action to owner.username."""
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
    query_params = {"actor": client_actor} if client_actor is not None else None
    response = client.post(
        "/api/v1/kb/documents/policies/refund.md/index",
        headers=headers,
        params=query_params,
    )

    assert response.status_code == 202
    data = response.json()
    assert data["op_id"] == op_id
    assert data["kind"] == "index"
    assert data["doc_id"] == "policies/refund.md"

    mock_knowledge_service.reindex.assert_awaited_once_with(
        workspace_id="test-workspace",
        doc_id="policies/refund.md",
        actor="test_owner",
    )


@pytest.mark.parametrize("client_actor", [None, "rollback-actor", "spoofed-actor"])
def test_rollback_returns_202_accepted(
    client_actor: str | None,
    mock_knowledge_service: MagicMock,
) -> None:
    """Verify POST /documents/{doc_id}/rollback returns 202 Accepted and attributes action to owner.username."""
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
    payload: dict[str, object] = {"target_version": 2}
    if client_actor is not None:
        payload["actor"] = client_actor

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
        actor="test_owner",
    )


@pytest.mark.parametrize("client_actor", [None, "compliance-officer", "spoofed-actor"])
def test_retract_returns_202_accepted(
    client_actor: str | None,
    mock_knowledge_service: MagicMock,
) -> None:
    """Verify POST /documents/{doc_id}/retract returns 202 Accepted and attributes action to owner.username."""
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
    query_params = {"actor": client_actor} if client_actor is not None else None
    response = client.post(
        "/api/v1/kb/documents/policies/obsolete.md/retract",
        headers=headers,
        params=query_params,
    )

    assert response.status_code == 202
    data = response.json()
    assert data["op_id"] == op_id
    assert data["kind"] == "retract"

    mock_knowledge_service.retract.assert_awaited_once_with(
        workspace_id="test-workspace",
        doc_id="policies/obsolete.md",
        actor="test_owner",
    )


@pytest.mark.parametrize("client_actor", [None, "admin-purge", "spoofed-actor"])
def test_delete_returns_202_accepted(
    client_actor: str | None,
    mock_knowledge_service: MagicMock,
) -> None:
    """Verify DELETE /documents/{doc_id} returns 202 Accepted and attributes action to owner.username."""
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
    query_params = {"actor": client_actor} if client_actor is not None else None
    response = client.delete(
        "/api/v1/kb/documents/policies/purged.md",
        headers=headers,
        params=query_params,
    )

    assert response.status_code == 202
    data = response.json()
    assert data["op_id"] == op_id
    assert data["kind"] == "delete"

    mock_knowledge_service.delete.assert_awaited_once_with(
        workspace_id="test-workspace",
        doc_id="policies/purged.md",
        actor="test_owner",
    )


@pytest.mark.parametrize("client_actor", [None, "admin-purge", "spoofed-actor"])
def test_delete_post_alias_returns_202_accepted(
    client_actor: str | None,
    mock_knowledge_service: MagicMock,
) -> None:
    """Verify POST /documents/{doc_id}/delete alias returns 202 Accepted and attributes action to owner.username."""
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
    query_params = {"actor": client_actor} if client_actor is not None else None
    response = client.post(
        "/api/v1/kb/documents/policies/purged.md/delete",
        headers=headers,
        params=query_params,
    )

    assert response.status_code == 202
    data = response.json()
    assert data["op_id"] == op_id
    assert data["kind"] == "delete"

    mock_knowledge_service.delete.assert_awaited_once_with(
        workspace_id="test-workspace",
        doc_id="policies/purged.md",
        actor="test_owner",
    )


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
    """Verify KB schemas inherit BaseSchema, default actor to None, forbid extras, and strip strings."""
    from pydantic import ValidationError

    from core.base_schema import BaseSchema
    from schemas.kb import EditDocumentRequest, IngestDirectoryRequest, RollbackRequest

    assert issubclass(IngestDirectoryRequest, BaseSchema)
    assert issubclass(RollbackRequest, BaseSchema)
    assert issubclass(EditDocumentRequest, BaseSchema)

    default_dir_req = IngestDirectoryRequest(dir_path="/docs")
    default_rollback_req = RollbackRequest(target_version=1)
    default_edit_req = EditDocumentRequest(content="Nội dung chính sách")
    assert default_dir_req.actor is None
    assert default_rollback_req.actor is None
    assert default_edit_req.actor is None

    req = IngestDirectoryRequest(dir_path="  /docs  ", actor="  admin  ")
    assert req.dir_path == "/docs"
    assert req.actor == "admin"

    assert IngestDirectoryRequest(dir_path="/docs", actor=None).actor is None
    assert RollbackRequest(target_version=1, actor=None).actor is None
    assert EditDocumentRequest(content="Nội dung chính sách", actor=None).actor is None

    with pytest.raises(ValidationError):
        IngestDirectoryRequest.model_validate({"dir_path": "/docs", "extra_field": "forbidden"})

    with pytest.raises(ValidationError):
        RollbackRequest(target_version=0)  # ge=1 violated


def test_edit_document_request_preserves_whitespace_and_rejects_blank() -> None:
    """Verify EditDocumentRequest preserves leading/trailing whitespace and newlines while rejecting blank content."""
    from pydantic import ValidationError

    from schemas.kb import EditDocumentRequest

    raw_content = "  # Tiêu đề\nNội dung có khoảng trắng cuối.  \n"
    req = EditDocumentRequest(content=raw_content)
    assert req.content == raw_content
    assert req.actor is None

    for blank_value in ("", "   ", "\n\t  \n"):
        with pytest.raises(ValidationError):
            EditDocumentRequest(content=blank_value)

    with pytest.raises(ValidationError):
        EditDocumentRequest.model_validate({"content": "Hợp lệ", "extra_field": "forbidden"})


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

    # Leading backslash path
    files3 = {"file": ("normal.md", file_content, "text/markdown")}
    res3 = client.post(
        "/api/v1/kb/documents/ingest",
        headers=headers,
        files=files3,
        data={"doc_id": "\\root\\secret.md"},
    )
    assert res3.status_code == 400
    assert "Path traversal" in res3.json()["error"]["detail"]

    # Windows drive letter path
    files4 = {"file": ("normal.md", file_content, "text/markdown")}
    res4 = client.post(
        "/api/v1/kb/documents/ingest",
        headers=headers,
        files=files4,
        data={"doc_id": "C:/secret.md"},
    )
    assert res4.status_code == 400
    assert "Path traversal" in res4.json()["error"]["detail"]
