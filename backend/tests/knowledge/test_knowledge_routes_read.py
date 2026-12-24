"""Unit tests for read, observability, and administrative knowledge HTTP routes under /api/v1/kb."""

import ast
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.deps import HEADER_WORKSPACE_ID, get_knowledge_service, require_portal_owner
from api.v1 import ports as ports_module
from api.v1.endpoints import kb as kb_module
from api.v1.endpoints.kb import router as kb_router
from core.exceptions import register_exception_handlers
from schemas.auth import User, UserRole
from services.knowledge.schemas import (
    AuditEvent,
    AuditEventType,
    DirectoryIndex,
    DocType,
    DocumentError,
    DocumentManifest,
    DocumentMetadata,
    DocumentState,
    IndexDocumentEntry,
    OperationEvent,
    OperationKind,
    OperationStage,
    OperationStatus,
)


def create_test_app(mock_service: object) -> FastAPI:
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
    """Provide a mock KnowledgeService with async read and observability methods."""
    service = MagicMock()
    service.list_documents = AsyncMock()
    service.get_document = AsyncMock()
    service.get_document_errors = AsyncMock()
    service.list_versions = AsyncMock()
    service.read_version = AsyncMock()
    service.list_audit_events = AsyncMock()
    service.get_operation = MagicMock()
    service.subscribe = MagicMock()
    service.subscribe_workspace = MagicMock()
    service.cancel = AsyncMock()
    service.reconcile = AsyncMock()
    return service


def test_list_documents_success(mock_knowledge_service: MagicMock) -> None:
    """Verify GET /documents returns 200 with DirectoryIndex."""
    mock_index = DirectoryIndex(
        workspace_id="test-workspace",
        documents=[
            IndexDocumentEntry(
                doc_id="policy.md",
                doc_key="abcdef123456",  # pragma: allowlist secret
                state=DocumentState.ACTIVE,
                active_version=1,
                latest_version=1,
                updated_at=datetime.now(UTC).isoformat(),
            )
        ],
        updated_at=datetime.now(UTC).isoformat(),
    )
    mock_knowledge_service.list_documents.return_value = mock_index

    app = create_test_app(mock_knowledge_service)
    client = TestClient(app)

    response = client.get(
        "/api/v1/kb/documents",
        headers={HEADER_WORKSPACE_ID: "test-workspace"},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["workspace_id"] == "test-workspace"
    assert len(data["documents"]) == 1
    assert data["documents"][0]["doc_id"] == "policy.md"
    assert data["documents"][0]["state"] == "ACTIVE"
    assert "index_status" not in data["documents"][0]
    assert "error_reason" not in data["documents"][0]

    mock_knowledge_service.list_documents.assert_awaited_once_with("test-workspace")


def test_get_document_success(mock_knowledge_service: MagicMock) -> None:
    """Verify GET /documents/{doc_id} returns 200 with DocumentManifest."""
    manifest = DocumentManifest(
        workspace_id="test-workspace",
        doc_id="policies/refund.md",
        doc_key="abcdef123456",  # pragma: allowlist secret
        doc_type=DocType.MARKDOWN,
        state=DocumentState.ACTIVE,
        latest_version=2,
        latest_sha256="sha-latest",
        active_version=2,
        active_sha256="sha-active",
        created_at=datetime.now(UTC).isoformat(),
        updated_at=datetime.now(UTC).isoformat(),
    )
    mock_knowledge_service.get_document.return_value = manifest

    app = create_test_app(mock_knowledge_service)
    client = TestClient(app)

    response = client.get(
        "/api/v1/kb/documents/policies/refund.md",
        headers={HEADER_WORKSPACE_ID: "test-workspace"},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["doc_id"] == "policies/refund.md"
    assert data["state"] == "ACTIVE"
    assert data["active_version"] == 2
    assert "index_status" not in data
    assert "error_reason" not in data

    mock_knowledge_service.get_document.assert_awaited_once_with("test-workspace", "policies/refund.md")


def test_get_document_not_found(mock_knowledge_service: MagicMock) -> None:
    """Verify GET /documents/{doc_id} returns 404 when document does not exist."""
    mock_knowledge_service.get_document.return_value = None

    app = create_test_app(mock_knowledge_service)
    client = TestClient(app)

    response = client.get(
        "/api/v1/kb/documents/nonexistent.md",
        headers={HEADER_WORKSPACE_ID: "test-workspace"},
    )
    assert response.status_code == 404
    data = response.json()
    assert "error" in data
    assert data["error"]["status"] == 404
    assert "not found" in data["error"]["detail"].lower()
    mock_knowledge_service.get_document.assert_awaited_once_with("test-workspace", "nonexistent.md")


def test_list_versions_success(mock_knowledge_service: MagicMock) -> None:
    """Verify GET /documents/{doc_id}/versions returns 200 with list[DocumentMetadata]."""
    meta1 = DocumentMetadata(
        doc_id="policies/refund.md",
        doc_key="abcdef123456",  # pragma: allowlist secret
        version=1,
        filename="refund.md",
        doc_type=DocType.MARKDOWN,
        title="Refund Policy v1",
        size_bytes=1024,
        sha256="sha111",
        content_key="versions/000001/content",
        created_at=datetime.now(UTC).isoformat(),
        created_by="system",
    )
    mock_knowledge_service.list_versions.return_value = [meta1]

    app = create_test_app(mock_knowledge_service)
    client = TestClient(app)

    response = client.get(
        "/api/v1/kb/documents/policies/refund.md/versions",
        headers={HEADER_WORKSPACE_ID: "test-workspace"},
    )
    assert response.status_code == 200
    data = response.json()
    assert len(data) == 1
    assert data[0]["version"] == 1
    assert data[0]["title"] == "Refund Policy v1"

    mock_knowledge_service.list_versions.assert_awaited_once_with(
        "test-workspace",
        "policies/refund.md",
        manifest=mock_knowledge_service.get_document.return_value,
    )


def test_list_document_versions_single_manifest_and_no_bucket_check(fake_s3) -> None:
    """GET /documents/{doc_id}/versions performs 1 manifest lookup and 0 head_bucket calls across V versions."""
    from services.knowledge.document_store import DocumentStore
    from services.knowledge.service import KnowledgeService

    ws = "test-workspace"
    doc_id = "policies/refund.md"
    store = DocumentStore(
        endpoint_url="http://fake-s3:8333",
        access_key="fake-key",
        secret_key="fake-secret",  # pragma: allowlist secret
        region_name="us-east-1",
    )
    store._s3 = fake_s3  # type: ignore[assignment]
    for v in range(1, 7):
        store.store_document(ws, doc_id, v, "refund.md", f"# v{v}".encode(), "tester", doc_type=DocType.MARKDOWN)

    head_bucket_calls = 0
    manifest_get_calls = 0
    meta_get_calls = 0
    orig_head = fake_s3.head_bucket
    orig_get = fake_s3.get_object

    def _counting_head(*args, **kwargs):
        nonlocal head_bucket_calls
        head_bucket_calls += 1
        return orig_head(*args, **kwargs)

    def _counting_get(*args, **kwargs):
        nonlocal manifest_get_calls, meta_get_calls
        key = kwargs.get("Key", "")
        if key.endswith("/manifest.json"):
            manifest_get_calls += 1
        elif key.endswith("/meta.json"):
            meta_get_calls += 1
        return orig_get(*args, **kwargs)

    fake_s3.head_bucket = _counting_head
    fake_s3.get_object = _counting_get

    pipeline = MagicMock()
    pipeline.dry_run = False
    pipeline.document_store = store
    pipeline.vector_store = MagicMock()
    pipeline.embedder = MagicMock()
    real_service = KnowledgeService(pipeline=pipeline, retriever=MagicMock())
    try:
        app = create_test_app(real_service)
        client = TestClient(app)
        response = client.get(
            f"/api/v1/kb/documents/{doc_id}/versions",
            headers={HEADER_WORKSPACE_ID: ws},
        )
        assert response.status_code == 200
        data = response.json()
        assert [item["version"] for item in data] == [1, 2, 3, 4, 5, 6]
        assert head_bucket_calls == 0
        assert manifest_get_calls == 1
        assert meta_get_calls == 6
    finally:
        real_service._executor.shutdown(wait=False)
        real_service._query_executor.shutdown(wait=False)


def test_read_version_content_success(mock_knowledge_service: MagicMock) -> None:
    """Verify GET /documents/{doc_id}/versions/{v}/content streams raw bytes."""
    mock_knowledge_service.read_version.return_value = b"# Return Policy Content"

    app = create_test_app(mock_knowledge_service)
    client = TestClient(app)

    response = client.get(
        "/api/v1/kb/documents/policies/refund.md/versions/1/content",
        headers={HEADER_WORKSPACE_ID: "test-workspace"},
    )
    assert response.status_code == 200
    assert response.content == b"# Return Policy Content"

    mock_knowledge_service.read_version.assert_awaited_once_with("test-workspace", "policies/refund.md", 1)


def test_read_version_content_not_found(mock_knowledge_service: MagicMock) -> None:
    """Verify GET /documents/{doc_id}/versions/{v}/content returns 404 if content missing."""
    mock_knowledge_service.read_version.return_value = None

    app = create_test_app(mock_knowledge_service)
    client = TestClient(app)

    response = client.get(
        "/api/v1/kb/documents/policies/refund.md/versions/99/content",
        headers={HEADER_WORKSPACE_ID: "test-workspace"},
    )
    assert response.status_code == 404
    assert "error" in response.json()


def test_get_operation_snapshot_success(mock_knowledge_service: MagicMock) -> None:
    """Verify GET /operations/{op_id} returns 200 with OperationEvent."""
    op_id = f"op-{uuid4().hex[:8]}"
    event = OperationEvent(
        op_id=op_id,
        kind=OperationKind.INGEST,
        status=OperationStatus.RUNNING,
        stage=OperationStage.EMBEDDED,
        stage_index=2,
        stage_count=5,
        workspace_id="test-workspace",
        doc_id="policies/refund.md",
        seq=1,
        at=datetime.now(UTC).isoformat(),
    )
    mock_knowledge_service.get_operation.return_value = event

    app = create_test_app(mock_knowledge_service)
    client = TestClient(app)

    response = client.get(
        f"/api/v1/kb/operations/{op_id}",
        headers={HEADER_WORKSPACE_ID: "test-workspace"},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["op_id"] == op_id
    assert data["status"] == "RUNNING"
    assert data["stage"] == "EMBEDDED"

    mock_knowledge_service.get_operation.assert_called_once_with(op_id)


def test_get_operation_snapshot_not_found(mock_knowledge_service: MagicMock) -> None:
    """Verify GET /operations/{op_id} returns 404 when op_id does not exist."""
    mock_knowledge_service.get_operation.return_value = None

    app = create_test_app(mock_knowledge_service)
    client = TestClient(app)

    response = client.get(
        "/api/v1/kb/operations/unknown-op",
        headers={HEADER_WORKSPACE_ID: "test-workspace"},
    )
    assert response.status_code == 404
    assert "error" in response.json()


def test_subscribe_operation_sse(mock_knowledge_service: MagicMock) -> None:
    """Verify GET /operations/{op_id}/events returns text/event-stream."""
    valid_op = OperationEvent(
        op_id="op-test",
        kind=OperationKind.INGEST,
        status=OperationStatus.RUNNING,
        stage=OperationStage.PARSED,
        stage_index=1,
        stage_count=5,
        workspace_id="test-workspace",
        doc_id="policy.md",
        seq=1,
        at=datetime.now(UTC).isoformat(),
    )
    mock_knowledge_service.get_operation.return_value = valid_op

    async def _mock_events(*args, **kwargs):
        yield f"data: {valid_op.model_dump_json()}\n\n"

    mock_knowledge_service.subscribe.side_effect = _mock_events

    app = create_test_app(mock_knowledge_service)
    client = TestClient(app)

    response = client.get(
        "/api/v1/kb/operations/op-test/events",
        headers={HEADER_WORKSPACE_ID: "test-workspace"},
    )
    assert response.status_code == 200
    assert "text/event-stream" in response.headers.get("content-type", "")
    assert response.headers.get("cache-control") == "no-cache"
    assert response.headers.get("connection") == "keep-alive"
    assert response.headers.get("x-accel-buffering") == "no"
    assert valid_op.op_id in response.text


def test_subscribe_workspace_sse(mock_knowledge_service: MagicMock) -> None:
    """Verify GET /operations/events returns text/event-stream for workspace."""

    async def _mock_events(*args, **kwargs):
        yield ": keepalive\n\n"

    mock_knowledge_service.subscribe_workspace.side_effect = _mock_events

    app = create_test_app(mock_knowledge_service)
    client = TestClient(app)

    response = client.get(
        "/api/v1/kb/operations/events",
        headers={HEADER_WORKSPACE_ID: "test-workspace"},
    )
    assert response.status_code == 200
    assert "text/event-stream" in response.headers.get("content-type", "")
    assert response.headers.get("cache-control") == "no-cache"
    assert response.headers.get("connection") == "keep-alive"
    assert response.headers.get("x-accel-buffering") == "no"
    assert ": keepalive" in response.text


def test_cancel_operation_success(mock_knowledge_service: MagicMock) -> None:
    """Verify POST /operations/{op_id}/cancel returns 200 with CancelOperationResponse."""
    valid_op = OperationEvent(
        op_id="op-dir-123",
        kind=OperationKind.INGEST,
        status=OperationStatus.RUNNING,
        stage=OperationStage.PARSED,
        stage_index=1,
        stage_count=5,
        workspace_id="test-workspace",
        doc_id="dir",
        seq=1,
        at=datetime.now(UTC).isoformat(),
    )
    mock_knowledge_service.get_operation.return_value = valid_op
    mock_knowledge_service.cancel.return_value = True

    app = create_test_app(mock_knowledge_service)
    client = TestClient(app)

    response = client.post(
        "/api/v1/kb/operations/op-dir-123/cancel",
        headers={HEADER_WORKSPACE_ID: "test-workspace"},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["op_id"] == "op-dir-123"
    assert data["cancelled"] is True

    mock_knowledge_service.cancel.assert_awaited_once_with("op-dir-123")


def test_reconcile_workspace_success(mock_knowledge_service: MagicMock) -> None:
    """Verify POST /reconcile returns 200 with ReconcileResponse."""
    mock_knowledge_service.reconcile.return_value = {
        "documents_checked": 5,
        "resumed_stored": 1,
        "stale_points_purged": 0,
    }

    app = create_test_app(mock_knowledge_service)
    client = TestClient(app)

    response = client.post(
        "/api/v1/kb/reconcile",
        headers={HEADER_WORKSPACE_ID: "test-workspace"},
        params={"actor": "ops-admin"},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["workspace_id"] == "test-workspace"
    assert data["actor"] == "ops-admin"
    assert data["stats"]["documents_checked"] == 5
    assert data["stats"]["resumed_stored"] == 1

    mock_knowledge_service.reconcile.assert_awaited_once_with(
        workspace_id="test-workspace",
        actor="ops-admin",
    )


def test_get_operation_cross_tenant_returns_404(
    mock_knowledge_service: MagicMock,
) -> None:
    """Verify GET /operations/{op_id} with foreign workspace returns 404."""
    op_id = f"op-{uuid4().hex[:8]}"
    foreign_event = OperationEvent(
        op_id=op_id,
        kind=OperationKind.INGEST,
        status=OperationStatus.RUNNING,
        stage=OperationStage.EMBEDDED,
        stage_index=2,
        stage_count=5,
        workspace_id="other-workspace",
        doc_id="policies/secret.md",
        seq=1,
        at=datetime.now(UTC).isoformat(),
    )
    mock_knowledge_service.get_operation.return_value = foreign_event

    app = create_test_app(mock_knowledge_service)
    client = TestClient(app)

    response = client.get(
        f"/api/v1/kb/operations/{op_id}",
        headers={HEADER_WORKSPACE_ID: "tenant-a"},
    )
    assert response.status_code == 404
    assert "error" in response.json()


def test_subscribe_operation_sse_cross_tenant_returns_404(
    mock_knowledge_service: MagicMock,
) -> None:
    """Verify GET /operations/{op_id}/events with foreign workspace returns 404."""
    op_id = f"op-{uuid4().hex[:8]}"
    foreign_event = OperationEvent(
        op_id=op_id,
        kind=OperationKind.INGEST,
        status=OperationStatus.RUNNING,
        stage=OperationStage.EMBEDDED,
        stage_index=2,
        stage_count=5,
        workspace_id="other-workspace",
        doc_id="policies/secret.md",
        seq=1,
        at=datetime.now(UTC).isoformat(),
    )
    mock_knowledge_service.get_operation.return_value = foreign_event

    app = create_test_app(mock_knowledge_service)
    client = TestClient(app)

    response = client.get(
        f"/api/v1/kb/operations/{op_id}/events",
        headers={HEADER_WORKSPACE_ID: "tenant-a"},
    )
    assert response.status_code == 404
    assert "error" in response.json()


def test_cancel_operation_cross_tenant_returns_404(
    mock_knowledge_service: MagicMock,
) -> None:
    """Verify POST /operations/{op_id}/cancel with foreign workspace returns 404."""
    op_id = f"op-{uuid4().hex[:8]}"
    foreign_event = OperationEvent(
        op_id=op_id,
        kind=OperationKind.INGEST,
        status=OperationStatus.RUNNING,
        stage=OperationStage.EMBEDDED,
        stage_index=2,
        stage_count=5,
        workspace_id="other-workspace",
        doc_id="policies/secret.md",
        seq=1,
        at=datetime.now(UTC).isoformat(),
    )
    mock_knowledge_service.get_operation.return_value = foreign_event

    app = create_test_app(mock_knowledge_service)
    client = TestClient(app)

    response = client.post(
        f"/api/v1/kb/operations/{op_id}/cancel",
        headers={HEADER_WORKSPACE_ID: "tenant-a"},
    )
    assert response.status_code == 404
    assert "error" in response.json()
    mock_knowledge_service.cancel.assert_not_called()


def test_list_audit_events_success(mock_knowledge_service: MagicMock) -> None:
    """Verify GET /documents/{doc_id}/audit returns 200 with list[AuditEvent]."""
    manifest = DocumentManifest(
        workspace_id="test-workspace",
        doc_id="policies/refund.md",
        doc_key="abcdef123456",  # pragma: allowlist secret
        doc_type=DocType.MARKDOWN,
        state=DocumentState.ACTIVE,
        latest_version=1,
        latest_sha256="sha-latest",
        active_version=1,
        active_sha256="sha-active",
        created_at=datetime.now(UTC).isoformat(),
        updated_at=datetime.now(UTC).isoformat(),
    )
    audit = AuditEvent(
        event_id="evt-001",
        at="2026-11-01T00:00:00Z",
        actor="test_owner",
        doc_id="policies/refund.md",
        event=AuditEventType.INGEST,
        from_state=DocumentState.NONE,
        to_state=DocumentState.STORED,
        version=1,
        sha256="sha-active",
        detail={},
    )
    mock_knowledge_service.get_document.return_value = manifest
    mock_knowledge_service.list_audit_events.return_value = [audit]

    app = create_test_app(mock_knowledge_service)
    client = TestClient(app)

    response = client.get(
        "/api/v1/kb/documents/policies/refund.md/audit",
        headers={HEADER_WORKSPACE_ID: "test-workspace"},
    )
    assert response.status_code == 200
    data = response.json()
    assert len(data) == 1
    assert data[0]["actor"] == "test_owner"
    assert data[0]["event"] == "ingest"
    mock_knowledge_service.list_audit_events.assert_awaited_once_with("test-workspace", "policies/refund.md", limit=50)


def test_list_audit_events_custom_limit_forwarded(
    mock_knowledge_service: MagicMock,
) -> None:
    """Verify GET /documents/{doc_id}/audit forwards custom ?limit=5 to KnowledgeService."""
    manifest = DocumentManifest(
        workspace_id="test-workspace",
        doc_id="policies/refund.md",
        doc_key="abcdef123456",  # pragma: allowlist secret
        doc_type=DocType.MARKDOWN,
        state=DocumentState.ACTIVE,
        latest_version=1,
        latest_sha256="sha-latest",
        active_version=1,
        active_sha256="sha-active",
        created_at=datetime.now(UTC).isoformat(),
        updated_at=datetime.now(UTC).isoformat(),
    )
    mock_knowledge_service.get_document.return_value = manifest
    mock_knowledge_service.list_audit_events.return_value = []

    app = create_test_app(mock_knowledge_service)
    client = TestClient(app)

    response = client.get(
        "/api/v1/kb/documents/policies/refund.md/audit",
        headers={HEADER_WORKSPACE_ID: "test-workspace"},
        params={"limit": 5},
    )
    assert response.status_code == 200
    assert response.json() == []
    mock_knowledge_service.list_audit_events.assert_awaited_once_with("test-workspace", "policies/refund.md", limit=5)


@pytest.mark.parametrize("invalid_limit", [0, -1, 201])
def test_list_audit_events_invalid_limit_returns_422(
    invalid_limit: int,
    mock_knowledge_service: MagicMock,
) -> None:
    """Verify GET /documents/{doc_id}/audit rejects out-of-range limit values with HTTP 422."""
    app = create_test_app(mock_knowledge_service)
    client = TestClient(app)

    response = client.get(
        "/api/v1/kb/documents/policies/refund.md/audit",
        headers={HEADER_WORKSPACE_ID: "test-workspace"},
        params={"limit": invalid_limit},
    )
    assert response.status_code == 422
    data = response.json()
    assert data["error"]["status"] == 422
    mock_knowledge_service.list_audit_events.assert_not_called()


def test_kb_module_has_zero_getattr_isinstance_or_legacy_helpers() -> None:
    """Verify kb.py uses KnowledgeServiceProtocol without getattr, isinstance, or legacy helpers."""
    assert kb_module.__file__ is not None
    source = Path(kb_module.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)

    forbidden_calls: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in (
                "getattr",
                "isinstance",
            ):
                forbidden_calls.append(f"{node.func.id}:{node.lineno}")
            elif isinstance(node.func, ast.Attribute) and node.func.attr in (
                "getattr",
                "isinstance",
            ):
                forbidden_calls.append(f"{node.func.attr}:{node.lineno}")

    assert forbidden_calls == []
    assert "_resolve_manifest_safely" not in vars(kb_module)
    assert "_resolve_portal_status" not in vars(kb_module)
    assert "_normalize_rel_doc_id" not in vars(kb_module)
    assert kb_module.KnowledgeServiceProtocol is ports_module.KnowledgeServiceProtocol


def test_post_document_errors_batch_projection_success(mock_knowledge_service: MagicMock) -> None:
    """Verify POST /documents/errors returns only {errors: {doc_id: DocumentError}}."""
    err = DocumentError(stage="index", message="Embedding 503", at="2026-11-01T00:00:00Z")
    mock_knowledge_service.get_document_errors.return_value = {"failed.md": err}

    app = create_test_app(mock_knowledge_service)
    client = TestClient(app)

    response = client.post(
        "/api/v1/kb/documents/errors",
        headers={HEADER_WORKSPACE_ID: "test-workspace"},
        json={"doc_ids": ["failed.md", "healthy.md"]},
    )
    assert response.status_code == 200
    data = response.json()
    assert data == {
        "errors": {
            "failed.md": {
                "stage": "index",
                "message": "Embedding 503",
                "at": "2026-11-01T00:00:00Z",
            }
        }
    }
    mock_knowledge_service.get_document_errors.assert_awaited_once_with(
        "test-workspace",
        ["failed.md", "healthy.md"],
    )


def test_post_document_errors_enforces_batch_limit_422(mock_knowledge_service: MagicMock) -> None:
    """Verify POST /documents/errors rejects batches larger than 50 doc_ids with HTTP 422."""
    app = create_test_app(mock_knowledge_service)
    client = TestClient(app)

    response = client.post(
        "/api/v1/kb/documents/errors",
        headers={HEADER_WORKSPACE_ID: "test-workspace"},
        json={"doc_ids": [f"doc_{i}.md" for i in range(51)]},
    )
    assert response.status_code == 422
    data = response.json()
    assert data["error"]["status"] == 422
    mock_knowledge_service.get_document_errors.assert_not_called()
