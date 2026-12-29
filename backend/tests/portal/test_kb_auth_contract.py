"""Contract tests for Knowledge Base authentication, authorization, and actor attribution."""

from __future__ import annotations

import hashlib
import inspect
import shutil
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import NamedTuple
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI, params
from fastapi.testclient import TestClient

from api import deps as deps_module
from api.deps import HEADER_WORKSPACE_ID, get_auth_service_dep, get_knowledge_service, require_portal_owner
from api.v1.endpoints import kb as kb_module
from main import create_app
from schemas.auth import User, UserRole, WorkspaceCreateRequest
from services.auth import AuthService
from services.knowledge.schemas import (
    DirectoryIndex,
    DocType,
    DocumentManifest,
    DocumentState,
    KnowledgeQueryResult,
    OperationHandle,
    OperationKind,
    OperationStatus,
    QueryStatus,
)


class AuthContractContext(NamedTuple):
    """Isolated HTTP test context with real AuthService and mocked KnowledgeService."""

    client: TestClient
    mock_service: MagicMock
    workspace_id: str
    owner_alpha_token: str
    owner_beta_token: str
    staff_alpha_token: str
    customer_alpha_token: str


@pytest.fixture
def auth_contract_ctx(tmp_path, monkeypatch) -> Iterator[AuthContractContext]:
    """Provide isolated app client with real AuthService and mocked KnowledgeService."""
    monkeypatch.setenv("WORKSPACE_CONFIG_DIR", str(tmp_path / "ws_configs"))
    monkeypatch.setattr(
        "services.knowledge.document_store.DocumentStore.ensure_bucket_exists",
        lambda self, ws_id: f"ws-{ws_id}",
    )

    auth_service = AuthService(db_path=tmp_path / "kb_auth_contract.db")
    kb_ingest_root = tmp_path / "kb_ingest"
    (kb_ingest_root / "ws-alpha" / "docs").mkdir(parents=True)
    monkeypatch.setenv("KB_INGEST_ROOT_DIR", str(kb_ingest_root))
    test_password = "test_password_123"  # pragma: allowlist secret

    _, owner_alpha, _, _ = auth_service.register_user_with_workspace(
        username="owner_alpha",
        email="owner_alpha@example.local",
        password=test_password,
        role=UserRole.OWNER,
        full_name="Chủ cửa hàng Alpha",
    )
    auth_service.create_workspace(
        owner_alpha,
        WorkspaceCreateRequest(
            workspace_id="ws-alpha",
            name="Cửa hàng Alpha",
            greeting="Xin chào từ Alpha!",
            hotline="0901000001",
        ),
    )
    owner_alpha_token, _, _ = auth_service.authenticate("owner_alpha", test_password)

    _, owner_beta, _, _ = auth_service.register_user_with_workspace(
        username="owner_beta",
        email="owner_beta@example.local",
        password=test_password,
        role=UserRole.OWNER,
        full_name="Chủ cửa hàng Beta",
    )
    auth_service.create_workspace(
        owner_beta,
        WorkspaceCreateRequest(
            workspace_id="ws-beta",
            name="Cửa hàng Beta",
            greeting="Xin chào từ Beta!",
            hotline="0901000002",
        ),
    )
    owner_beta_token, _, _ = auth_service.authenticate("owner_beta", test_password)

    auth_service.register_user_with_workspace(
        username="staff_alpha",
        email="staff_alpha@example.local",
        password=test_password,
        role=UserRole.STAFF,
        full_name="Nhân viên CSKH Alpha",
    )
    staff_alpha_token, _, _ = auth_service.authenticate("staff_alpha", test_password)

    auth_service.register_user_with_workspace(
        username="customer_alpha",
        email="customer_alpha@example.local",
        password=test_password,
        role=UserRole.CUSTOMER,
        full_name="Khách hàng Alpha",
    )
    customer_alpha_token, _, _ = auth_service.authenticate("customer_alpha", test_password)

    now = datetime.now(UTC)
    mock_service = MagicMock()
    mock_service.get_document = AsyncMock(return_value=None)
    mock_service.list_documents = AsyncMock(
        return_value=DirectoryIndex(
            workspace_id="ws-alpha",
            updated_at="2026-11-01T00:00:00Z",
            documents=[],
        )
    )
    mock_service.ingest_file = AsyncMock(
        return_value=OperationHandle(
            op_id="op-ingest-1",
            kind=OperationKind.INGEST,
            workspace_id="ws-alpha",
            doc_id="policies/faq.md",
            status=OperationStatus.QUEUED,
            submitted_at=now,
        )
    )
    mock_service.ingest_directory = AsyncMock(
        return_value=OperationHandle(
            op_id="op-dir-1",
            kind=OperationKind.INGEST,
            workspace_id="ws-alpha",
            doc_id="docs",
            status=OperationStatus.QUEUED,
            submitted_at=now,
        )
    )
    mock_service.reindex = AsyncMock(
        return_value=OperationHandle(
            op_id="op-index-1",
            kind=OperationKind.INDEX,
            workspace_id="ws-alpha",
            doc_id="policies/faq.md",
            status=OperationStatus.QUEUED,
            submitted_at=now,
        )
    )
    mock_service.rollback = AsyncMock(
        return_value=OperationHandle(
            op_id="op-rollback-1",
            kind=OperationKind.ROLLBACK,
            workspace_id="ws-alpha",
            doc_id="policies/faq.md",
            status=OperationStatus.QUEUED,
            submitted_at=now,
        )
    )
    mock_service.retract = AsyncMock(
        return_value=OperationHandle(
            op_id="op-retract-1",
            kind=OperationKind.RETRACT,
            workspace_id="ws-alpha",
            doc_id="policies/faq.md",
            status=OperationStatus.QUEUED,
            submitted_at=now,
        )
    )
    mock_service.delete = AsyncMock(
        return_value=OperationHandle(
            op_id="op-delete-1",
            kind=OperationKind.DELETE,
            workspace_id="ws-alpha",
            doc_id="policies/faq.md",
            status=OperationStatus.QUEUED,
            submitted_at=now,
        )
    )
    mock_service.query = AsyncMock(
        return_value=KnowledgeQueryResult(
            workspace_id="ws-alpha",
            status=QueryStatus.RETRIEVED,
            relevance_threshold=0.65,
            chunks=[],
        )
    )

    app = create_app()
    app.dependency_overrides[get_auth_service_dep] = lambda: auth_service
    app.dependency_overrides[get_knowledge_service] = lambda: mock_service

    client = TestClient(app)
    try:
        yield AuthContractContext(
            client=client,
            mock_service=mock_service,
            workspace_id="ws-alpha",
            owner_alpha_token=owner_alpha_token,
            owner_beta_token=owner_beta_token,
            staff_alpha_token=staff_alpha_token,
            customer_alpha_token=customer_alpha_token,
        )
    finally:
        app.dependency_overrides.clear()


def test_header_session_token_constant_removed_from_deps() -> None:
    """Verify HEADER_SESSION_TOKEN is removed from api.deps."""
    assert "HEADER_SESSION_TOKEN" not in vars(deps_module)


def test_x_session_token_rejected_without_bearer_header(
    auth_contract_ctx: AuthContractContext,
) -> None:
    """Verify X-Session-Token header cannot authenticate without Authorization Bearer."""
    client = auth_contract_ctx.client
    token = auth_contract_ctx.owner_alpha_token
    ws_id = auth_contract_ctx.workspace_id

    me_res = client.get("/api/v1/auth/me", headers={"X-Session-Token": token})
    assert me_res.status_code == 401
    assert me_res.json()["error"]["status"] == 401

    docs_res = client.get(
        "/api/v1/kb/documents",
        headers={HEADER_WORKSPACE_ID: ws_id, "X-Session-Token": token},
    )
    assert docs_res.status_code == 401
    assert docs_res.json()["error"]["status"] == 401

    query_res = client.post(
        "/api/v1/kb/query",
        headers={HEADER_WORKSPACE_ID: ws_id, "X-Session-Token": token},
        json={"query_text": "chính sách đổi trả"},
    )
    assert query_res.status_code == 401
    assert query_res.json()["error"]["status"] == 401
    auth_contract_ctx.mock_service.query.assert_not_called()

    invalid_bearer_res = client.get(
        "/api/v1/kb/documents",
        headers={
            HEADER_WORKSPACE_ID: ws_id,
            "Authorization": "Bearer invalid-token",
            "X-Session-Token": token,
        },
    )
    assert invalid_bearer_res.status_code == 401
    assert invalid_bearer_res.json()["error"]["status"] == 401

    valid_bearer_res = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert valid_bearer_res.status_code == 200
    assert valid_bearer_res.json()["username"] == "owner_alpha"


@pytest.mark.parametrize("path", ["/api/v1/kb/query", "/api/kb/query"])
def test_kb_query_enforces_owner_only_and_workspace_isolation(
    path: str,
    auth_contract_ctx: AuthContractContext,
) -> None:
    """Verify KB query rejects unauthenticated (401), non-owner (403), cross-workspace (403), and allows owner (200)."""
    client = auth_contract_ctx.client
    ws_id = auth_contract_ctx.workspace_id
    payload = {"query_text": "chính sách bảo hành sản phẩm"}

    res_unauth = client.post(
        path,
        headers={HEADER_WORKSPACE_ID: ws_id},
        json=payload,
    )
    assert res_unauth.status_code == 401
    auth_contract_ctx.mock_service.query.assert_not_called()

    res_staff = client.post(
        path,
        headers={
            HEADER_WORKSPACE_ID: ws_id,
            "Authorization": f"Bearer {auth_contract_ctx.staff_alpha_token}",
        },
        json=payload,
    )
    assert res_staff.status_code == 403
    auth_contract_ctx.mock_service.query.assert_not_called()

    res_customer = client.post(
        path,
        headers={
            HEADER_WORKSPACE_ID: ws_id,
            "Authorization": f"Bearer {auth_contract_ctx.customer_alpha_token}",
        },
        json=payload,
    )
    assert res_customer.status_code == 403
    auth_contract_ctx.mock_service.query.assert_not_called()

    res_cross_ws = client.post(
        path,
        headers={
            HEADER_WORKSPACE_ID: ws_id,
            "Authorization": f"Bearer {auth_contract_ctx.owner_beta_token}",
        },
        json=payload,
    )
    assert res_cross_ws.status_code == 403
    auth_contract_ctx.mock_service.query.assert_not_called()

    res_owner = client.post(
        path,
        headers={
            HEADER_WORKSPACE_ID: ws_id,
            "Authorization": f"Bearer {auth_contract_ctx.owner_alpha_token}",
        },
        json=payload,
    )
    assert res_owner.status_code == 200
    auth_contract_ctx.mock_service.query.assert_awaited_once()


@pytest.mark.parametrize("forged_actor", [None, "spoofed-actor", "owner", "system"])
def test_mutating_kb_routes_always_use_authenticated_owner_username(
    forged_actor: str | None,
    auth_contract_ctx: AuthContractContext,
) -> None:
    """Verify all 7 mutating KB endpoints plus delete alias always attribute actor to owner.username."""
    client = auth_contract_ctx.client
    mock_svc = auth_contract_ctx.mock_service
    ws_id = auth_contract_ctx.workspace_id
    headers = {
        HEADER_WORKSPACE_ID: ws_id,
        "Authorization": f"Bearer {auth_contract_ctx.owner_alpha_token}",
    }

    # 1. POST /api/v1/kb/documents/ingest
    ingest_res = client.post(
        "/api/v1/kb/documents/ingest",
        headers=headers,
        files={"file": ("faq.md", b"# FAQ\nNoi dung huong dan.", "text/markdown")},
        data={"actor": forged_actor, "doc_id": "policies/faq.md"}
        if forged_actor is not None
        else {"doc_id": "policies/faq.md"},
    )
    assert ingest_res.status_code == 202
    assert mock_svc.ingest_file.await_args.kwargs["actor"] == "owner_alpha"
    mock_svc.ingest_file.reset_mock()

    # 2. POST /api/v1/kb/documents/{doc_id}/edit
    old_sha = hashlib.sha256(b"# Old FAQ\nOld content.").hexdigest()
    mock_svc.get_document = AsyncMock(
        return_value=DocumentManifest(
            workspace_id=ws_id,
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
    edit_payload: dict[str, str] = {"content": "# Chính sách cập nhật\nNội dung mới."}
    if forged_actor is not None:
        edit_payload["actor"] = forged_actor
    try:
        edit_res = client.post(
            "/api/v1/kb/documents/policies/faq.md/edit",
            headers=headers,
            json=edit_payload,
        )
        assert edit_res.status_code == 202
        assert mock_svc.ingest_file.await_args.kwargs["actor"] == "owner_alpha"
    finally:
        if mock_svc.ingest_file.await_args is not None:
            staging_root = mock_svc.ingest_file.await_args.kwargs.get("ingestion_root")
            if staging_root is not None:
                shutil.rmtree(Path(staging_root), ignore_errors=True)
        mock_svc.ingest_file.reset_mock()
        mock_svc.get_document = AsyncMock(return_value=None)

    # 3. POST /api/v1/kb/documents/ingest-directory
    dir_payload: dict[str, object] = {"dir_path": "docs", "recursive": True}
    if forged_actor is not None:
        dir_payload["actor"] = forged_actor
    dir_res = client.post(
        "/api/v1/kb/documents/ingest-directory",
        headers=headers,
        json=dir_payload,
    )
    assert dir_res.status_code == 202
    assert mock_svc.ingest_directory.await_args.kwargs["actor"] == "owner_alpha"

    # 4. POST /api/v1/kb/documents/{doc_id}/index
    query_params = {"actor": forged_actor} if forged_actor is not None else None
    index_res = client.post(
        "/api/v1/kb/documents/policies/faq.md/index",
        headers=headers,
        params=query_params,
    )
    assert index_res.status_code == 202
    assert mock_svc.reindex.await_args.kwargs["actor"] == "owner_alpha"

    # 5. POST /api/v1/kb/documents/{doc_id}/rollback
    rollback_payload: dict[str, object] = {"target_version": 1}
    if forged_actor is not None:
        rollback_payload["actor"] = forged_actor
    rollback_res = client.post(
        "/api/v1/kb/documents/policies/faq.md/rollback",
        headers=headers,
        json=rollback_payload,
    )
    assert rollback_res.status_code == 202
    assert mock_svc.rollback.await_args.kwargs["actor"] == "owner_alpha"

    # 6. POST /api/v1/kb/documents/{doc_id}/retract
    retract_res = client.post(
        "/api/v1/kb/documents/policies/faq.md/retract",
        headers=headers,
        params=query_params,
    )
    assert retract_res.status_code == 202
    assert mock_svc.retract.await_args.kwargs["actor"] == "owner_alpha"

    # 7. DELETE /api/v1/kb/documents/{doc_id}
    delete_res = client.delete(
        "/api/v1/kb/documents/policies/faq.md",
        headers=headers,
        params=query_params,
    )
    assert delete_res.status_code == 202
    assert mock_svc.delete.await_args.kwargs["actor"] == "owner_alpha"
    mock_svc.delete.reset_mock()

    # 8. POST /api/v1/kb/documents/{doc_id}/delete alias
    delete_alias_res = client.post(
        "/api/v1/kb/documents/policies/faq.md/delete",
        headers=headers,
        params=query_params,
    )
    assert delete_alias_res.status_code == 202
    assert mock_svc.delete.await_args.kwargs["actor"] == "owner_alpha"


def test_kb_router_enforces_require_portal_owner_without_unused_handler_params() -> None:
    """Verify kb_router applies require_portal_owner at router level and drops unused owner params."""
    assert any(
        isinstance(dep, params.Depends) and dep.dependency is require_portal_owner
        for dep in kb_module.router.dependencies
    )

    non_mutating_handlers = [
        kb_module.list_documents,
        kb_module.read_version_content,
        kb_module.list_document_versions,
        kb_module.list_document_audit,
        kb_module.get_document,
        kb_module.subscribe_workspace_events,
        kb_module.subscribe_operation_events,
        kb_module.cancel_operation,
        kb_module.get_operation_snapshot,
        kb_module.reconcile_workspace,
        kb_module.query_knowledge_base,
    ]
    for handler in non_mutating_handlers:
        assert "owner" not in inspect.signature(handler).parameters

    mutating_handlers = [
        kb_module.ingest_document,
        kb_module.edit_document,
        kb_module.ingest_directory,
        kb_module.reindex_document,
        kb_module.rollback_document,
        kb_module.retract_document,
        kb_module.delete_document,
    ]
    for handler in mutating_handlers:
        assert "owner" in inspect.signature(handler).parameters


def test_router_and_mutating_handler_cache_require_portal_owner_once_per_request(
    auth_contract_ctx: AuthContractContext,
) -> None:
    """Verify FastAPI executes require_portal_owner once per request on read and mutating routes."""
    isolated_app = FastAPI()
    isolated_app.include_router(kb_module.router, prefix="/api/v1/kb")

    call_count = 0
    cached_owner = User(
        user_id="usr_cache_owner",
        username="owner_alpha",
        email="owner_alpha@example.local",
        role=UserRole.OWNER,
        full_name="Cache Check Owner",
        created_at="2026-11-01T00:00:00Z",
    )

    def counted_require_portal_owner() -> User:
        nonlocal call_count
        call_count += 1
        return cached_owner

    auth_contract_ctx.mock_service.reindex.reset_mock()
    isolated_app.dependency_overrides[require_portal_owner] = counted_require_portal_owner
    isolated_app.dependency_overrides[get_knowledge_service] = lambda: auth_contract_ctx.mock_service

    client = TestClient(isolated_app)
    read_res = client.get(
        "/api/v1/kb/documents",
        headers={HEADER_WORKSPACE_ID: auth_contract_ctx.workspace_id},
    )
    assert read_res.status_code == 200
    assert call_count == 1

    call_count = 0
    mutating_res = client.post(
        "/api/v1/kb/documents/policies/faq.md/index",
        headers={HEADER_WORKSPACE_ID: auth_contract_ctx.workspace_id},
    )
    assert mutating_res.status_code == 202
    assert call_count == 1
    assert auth_contract_ctx.mock_service.reindex.await_args.kwargs["actor"] == "owner_alpha"
