"""Unit and endpoint tests for shared workspace context binding across param-driven and webhook routes."""

from __future__ import annotations

import hashlib
import hmac
import io
import json
import logging
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.deps import get_auth_service_dep, get_current_user
from api.v1.endpoints import auth as auth_ep
from api.v1.endpoints import chat as chat_ep
from api.v1.endpoints import webhook as webhook_ep
from core.exceptions import ForbiddenError, register_exception_handlers
from core.logging import bind_workspace_context, setup_logging, workspace_id_var
from core.middleware import AccessLogMiddleware, RequestIDMiddleware
from schemas.auth import User, UserRole
from services.messenger import EventKind, InboundEvent


@pytest.fixture
def capture_json_logs():
    """Configure root stdlib logging with JsonFormatter writing to an in-memory buffer."""
    root = logging.getLogger()
    orig_level = root.level
    orig_handlers = list(root.handlers)
    tracked_names = ("uvicorn", "uvicorn.error", "uvicorn.access", "httpx", "httpcore", "urllib3", "qdrant_client")
    orig_levels = {name: logging.getLogger(name).level for name in tracked_names}
    uvicorn_names = ("uvicorn", "uvicorn.error", "uvicorn.access")
    orig_uvicorn_propagate = {name: logging.getLogger(name).propagate for name in uvicorn_names}
    orig_uvicorn_handlers = {name: list(logging.getLogger(name).handlers) for name in uvicorn_names}

    buf = io.StringIO()
    with patch("sys.stdout", buf):
        setup_logging(level="INFO", log_format="json")
        try:
            yield buf
        finally:
            root.setLevel(orig_level)
            root.handlers.clear()
            for h in orig_handlers:
                root.addHandler(h)
            for name, lvl in orig_levels.items():
                logging.getLogger(name).setLevel(lvl)
            for name in uvicorn_names:
                uv_logger = logging.getLogger(name)
                uv_logger.propagate = orig_uvicorn_propagate[name]
                uv_logger.handlers.clear()
                for h in orig_uvicorn_handlers[name]:
                    uv_logger.addHandler(h)


def _parse_json_lines(buf: io.StringIO) -> list[dict[str, Any]]:
    return [json.loads(line) for line in buf.getvalue().splitlines() if line.strip()]


def test_bind_workspace_context_sets_state_and_resets_contextvar() -> None:
    """bind_workspace_context sets both workspace_id_var and request.state.workspace_id, resetting var on exit."""
    req = SimpleNamespace(state=SimpleNamespace(workspace_id=None))
    assert workspace_id_var.get() is None

    with bind_workspace_context("ws-bound-01", request=req) as bound:
        assert bound == "ws-bound-01"
        assert workspace_id_var.get() == "ws-bound-01"
        assert req.state.workspace_id == "ws-bound-01"

    assert workspace_id_var.get() is None
    # request.state.workspace_id remains set for AccessLogMiddleware
    assert req.state.workspace_id == "ws-bound-01"


def test_get_widget_config_binds_workspace_on_app_and_access_logs(capture_json_logs: io.StringIO) -> None:
    """GET /api/v1/chat/widget-config binds validated workspace_id on both app and AccessLogMiddleware logs."""
    app = FastAPI()
    app.add_middleware(AccessLogMiddleware)
    app.add_middleware(RequestIDMiddleware)
    register_exception_handlers(app)
    app.include_router(chat_ep.router, prefix="/api/v1")

    fake_cfg = SimpleNamespace(
        workspace_id="ws-widget-tenant",
        public_key="pub_test_123",
        allowed_domains=["shop.example.com"],
    )
    fake_issued = SimpleNamespace(
        session_id="sess_01",
        token="tok_signed_01",
        expires_at="2026-12-31T00:00:00Z",
    )

    client = TestClient(app)
    with (
        patch.object(chat_ep, "verify_widget_access", return_value=fake_cfg),
        patch.object(chat_ep, "resolve_refreshable_session_id", return_value=None),
        patch.object(chat_ep, "issue_widget_session_token", return_value=fake_issued),
        patch.object(chat_ep, "public_profile", return_value={"brand_name": "Shop"}),
    ):
        resp = client.get("/api/v1/chat/widget-config", params={"workspace_id": "ws-widget-tenant"})

    assert resp.status_code == 200
    assert workspace_id_var.get() is None
    records = _parse_json_lines(capture_json_logs)
    app_logs = [r for r in records if r["logger"] == "api.v1.endpoints.chat"]
    access_logs = [r for r in records if r["logger"] == "core.middleware"]
    assert any(r["workspace_id"] == "ws-widget-tenant" for r in app_logs)
    assert any(r["workspace_id"] == "ws-widget-tenant" and "/chat/widget-config" in r["message"] for r in access_logs)


def test_get_widget_config_does_not_bind_unvalidated_workspace_id(capture_json_logs: io.StringIO) -> None:
    """Rejected widget-config requests must never bind unvalidated workspace_id query params."""
    app = FastAPI()
    app.add_middleware(AccessLogMiddleware)
    app.add_middleware(RequestIDMiddleware)
    register_exception_handlers(app)
    app.include_router(chat_ep.router, prefix="/api/v1")

    client = TestClient(app)
    with patch.object(chat_ep, "verify_widget_access", side_effect=ForbiddenError(detail="Invalid public key")):
        resp = client.get("/api/v1/chat/widget-config", params={"workspace_id": "untrusted-evil-ws"})

    assert resp.status_code == 403
    records = _parse_json_lines(capture_json_logs)
    access_logs = [r for r in records if r["logger"] == "core.middleware"]
    assert access_logs
    assert all(r["workspace_id"] is None for r in access_logs)


def test_delete_workspace_binds_workspace_on_app_and_access_logs(capture_json_logs: io.StringIO) -> None:
    """DELETE /api/v1/workspaces/{workspace_id} binds validated workspace_id on both app and access logs."""
    app = FastAPI()
    app.add_middleware(AccessLogMiddleware)
    app.add_middleware(RequestIDMiddleware)
    register_exception_handlers(app)
    app.include_router(auth_ep.workspaces_router, prefix="/api/v1/workspaces")

    owner = User(
        user_id="usr_owner_1",
        username="owner1",
        email="owner1@example.com",
        role=UserRole.OWNER,
        full_name="Owner One",
        created_at="2026-01-01T00:00:00+00:00",
    )
    fake_auth_service = MagicMock()
    fake_auth_service.delete_workspace_for_owner.return_value = "ws-delete-target"
    app.dependency_overrides[get_current_user] = lambda: owner
    app.dependency_overrides[get_auth_service_dep] = lambda: fake_auth_service

    fake_provisioner = MagicMock()
    fake_provisioner.deprovision = AsyncMock(return_value=None)

    client = TestClient(app)
    with patch.object(auth_ep, "WorkspaceProvisioner", return_value=fake_provisioner):
        resp = client.delete("/api/v1/workspaces/ws-delete-target")

    assert resp.status_code == 200
    assert resp.json() == {"deleted": True, "workspace_id": "ws-delete-target"}
    assert workspace_id_var.get() is None
    records = _parse_json_lines(capture_json_logs)
    app_logs = [r for r in records if r["logger"] == "api.v1.endpoints.auth"]
    access_logs = [r for r in records if r["logger"] == "core.middleware"]
    assert any(r["workspace_id"] == "ws-delete-target" for r in app_logs)
    assert any(r["workspace_id"] == "ws-delete-target" and "DELETE" in r["message"] for r in access_logs)


def _sign_webhook_body(body: bytes, secret: str) -> str:
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def test_messenger_webhook_single_and_multi_tenant_workspace_binding(capture_json_logs: io.StringIO) -> None:
    """Single-tenant webhooks bind app + access logs; multi-tenant batches bind per-event logs and log tenant counts."""
    app = FastAPI()
    app.add_middleware(AccessLogMiddleware)
    app.add_middleware(RequestIDMiddleware)
    register_exception_handlers(app)
    app.include_router(webhook_ep.router, prefix="/api/v1")

    secret = "test-webhook-secret-value"  # pragma: allowlist secret
    body = json.dumps({"object": "page", "entry": []}).encode("utf-8")
    sig = _sign_webhook_body(body, secret)

    fake_queue = MagicMock()
    fake_queue.is_running = True

    ev_a = InboundEvent(page_id="page_a", psid="psid_1", kind=EventKind.TEXT, text="hi", mid="m1")
    ev_b = InboundEvent(page_id="page_b", psid="psid_2", kind=EventKind.TEXT, text="hello", mid="m2")

    client = TestClient(app)

    # 1. Single-tenant batch
    single_batch = SimpleNamespace(accepted=[("ws-single-hook", ev_a)], duplicates=0, unrouted=0)
    with (
        patch.object(webhook_ep, "get_messenger_app_secret", return_value=secret),
        patch.object(webhook_ep.messenger, "intake", return_value=single_batch),
        patch.object(webhook_ep, "get_messenger_queue", return_value=fake_queue),
    ):
        resp_single = client.post(
            "/api/v1/webhook/messenger",
            content=body,
            headers={"X-Hub-Signature-256": sig, "Content-Type": "application/json"},
        )

    assert resp_single.status_code == 200
    assert workspace_id_var.get() is None
    single_records = _parse_json_lines(capture_json_logs)
    webhook_logs = [r for r in single_records if r["logger"] == "api.v1.endpoints.webhook"]
    access_logs = [r for r in single_records if r["logger"] == "core.middleware"]
    assert any(
        r["workspace_id"] == "ws-single-hook" and r.get("tenant_counts") == {"ws-single-hook": 1} for r in webhook_logs
    )
    assert any(r["workspace_id"] == "ws-single-hook" and "/webhook/messenger" in r["message"] for r in access_logs)

    # 2. Multi-tenant batch
    capture_json_logs.truncate(0)
    capture_json_logs.seek(0)
    multi_batch = SimpleNamespace(accepted=[("ws-tenant-a", ev_a), ("ws-tenant-b", ev_b)], duplicates=0, unrouted=0)
    with (
        patch.object(webhook_ep, "get_messenger_app_secret", return_value=secret),
        patch.object(webhook_ep.messenger, "intake", return_value=multi_batch),
        patch.object(webhook_ep, "get_messenger_queue", return_value=fake_queue),
    ):
        resp_multi = client.post(
            "/api/v1/webhook/messenger",
            content=body,
            headers={"X-Hub-Signature-256": sig, "Content-Type": "application/json"},
        )

    assert resp_multi.status_code == 200
    assert workspace_id_var.get() is None
    multi_records = _parse_json_lines(capture_json_logs)
    multi_webhook_logs = [r for r in multi_records if r["logger"] == "api.v1.endpoints.webhook"]
    bound_workspaces = {r["workspace_id"] for r in multi_webhook_logs if r["workspace_id"]}
    assert bound_workspaces == {"ws-tenant-a", "ws-tenant-b"}
    summary_logs = [r for r in multi_webhook_logs if "tenants=2" in r["message"]]
    assert len(summary_logs) == 1
    assert summary_logs[0].get("tenant_counts") == {"ws-tenant-a": 1, "ws-tenant-b": 1}


def test_register_and_create_workspace_bind_workspace_context_on_success_and_rollback(
    capture_json_logs: io.StringIO,
) -> None:
    """POST /auth/register and POST /workspaces bind workspace_id_var and request.state.workspace_id."""
    from schemas.auth import WorkspaceInfo

    app = FastAPI()
    app.add_middleware(AccessLogMiddleware)
    app.add_middleware(RequestIDMiddleware)
    register_exception_handlers(app)
    app.include_router(auth_ep.router, prefix="/api/v1/auth")
    app.include_router(auth_ep.workspaces_router, prefix="/api/v1/workspaces")

    owner = User(
        user_id="usr_owner_bind",
        username="ownerbind",
        email="ownerbind@example.com",
        role=UserRole.OWNER,
        full_name="Owner Bind",
        created_at="2026-01-01T00:00:00+00:00",
    )
    created_ws = WorkspaceInfo(
        workspace_id="ws-reg-bind",
        name="Reg Bind Shop",
        owner_id=owner.user_id,
        greeting="Hello",
        hotline="0900000000",
        created_at="2026-01-01T00:00:00+00:00",
    )
    created_ws_2 = WorkspaceInfo(
        workspace_id="ws-create-bind",
        name="Create Bind Shop",
        owner_id=owner.user_id,
        greeting="Hello",
        hotline="0900000001",
        created_at="2026-01-01T00:00:00+00:00",
    )

    observed_ws_during_provision: list[str | None] = []
    observed_ws_during_rollback: list[str | None] = []

    fake_auth_service = MagicMock()
    fake_auth_service.register_user_with_workspace.return_value = ("tok-1", owner, [created_ws], created_ws)
    fake_auth_service.create_workspace.return_value = created_ws_2

    def _rollback_reg(_uid: str, _ws_id: str) -> None:
        observed_ws_during_rollback.append(workspace_id_var.get())

    def _delete_ws(_ws_id: str) -> None:
        observed_ws_during_rollback.append(workspace_id_var.get())

    fake_auth_service.rollback_registration.side_effect = _rollback_reg
    fake_auth_service.delete_workspace.side_effect = _delete_ws
    app.dependency_overrides[get_current_user] = lambda: owner
    app.dependency_overrides[get_auth_service_dep] = lambda: fake_auth_service

    client = TestClient(app, raise_server_exceptions=False)

    # 1. register success
    async def _provision_ok(**_kwargs: Any) -> None:
        observed_ws_during_provision.append(workspace_id_var.get())

    fake_prov_ok = MagicMock()
    fake_prov_ok.provision = AsyncMock(side_effect=_provision_ok)
    with patch.object(auth_ep, "WorkspaceProvisioner", return_value=fake_prov_ok):
        resp_reg = client.post(
            "/api/v1/auth/register",
            json={
                "username": "ownerbind",
                "email": "ownerbind@example.com",
                "password": "Str0ngPassword!123",  # pragma: allowlist secret
                "role": "owner",
                "initial_workspace_id": "ws-reg-bind",
                "initial_workspace_name": "Reg Bind Shop",
            },
        )
    assert resp_reg.status_code == 201
    assert workspace_id_var.get() is None
    assert observed_ws_during_provision == ["ws-reg-bind"]

    # 2. create_workspace failure + rollback
    async def _provision_fail(**_kwargs: Any) -> None:
        observed_ws_during_provision.append(workspace_id_var.get())
        raise RuntimeError("disk full")

    fake_prov_fail = MagicMock()
    fake_prov_fail.provision = AsyncMock(side_effect=_provision_fail)
    with patch.object(auth_ep, "WorkspaceProvisioner", return_value=fake_prov_fail):
        resp_create = client.post(
            "/api/v1/workspaces",
            json={"workspace_id": "ws-create-bind", "name": "Create Bind Shop"},
        )
    assert resp_create.status_code == 500
    assert workspace_id_var.get() is None
    assert observed_ws_during_provision == ["ws-reg-bind", "ws-create-bind"]
    assert observed_ws_during_rollback == ["ws-create-bind"]

    records = _parse_json_lines(capture_json_logs)
    access_logs = [r for r in records if r["logger"] == "core.middleware"]
    auth_logs = [r for r in records if r["logger"] == "api.v1.endpoints.auth"]
    assert any(r["workspace_id"] == "ws-reg-bind" and "/auth/register" in r["message"] for r in access_logs)
    assert any(r["workspace_id"] == "ws-create-bind" and "/workspaces" in r["message"] for r in access_logs)
    assert any(
        r["workspace_id"] == "ws-create-bind" and "Workspace provisioning failed" in r["message"] for r in auth_logs
    )
