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
