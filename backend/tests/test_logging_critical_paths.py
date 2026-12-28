"""Unit tests verifying __name__ logger emission across critical failure paths and AST guardrails."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import logging
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from starlette.exceptions import HTTPException as StarletteHTTPException

from agents.uc03_agent.agent import UC03Agent
from api.deps import require_portal_owner, require_staff
from api.v1.endpoints.auth import register
from business_api.contract import BusinessMeta, Endpoint, Location, OrderCapability, StockCapability
from core.exceptions import ForbiddenError, UnauthorizedError, register_exception_handlers
from core.url_validation import UnsafeUrlError
from observability.langfuse_client import get_langfuse_client, reset_langfuse_client
from observability.storage import get_workspace_traces
from observability.tracer import HelpdeskTraceCallbackHandler
from schemas.auth import RegisterRequest, User, UserRole
from schemas.common import TenantContext
from services.auth import AuthService
from tools.api_client import BusinessApiClient
from tools.confirmation import ConfirmationGate, PendingActionStore, TurnContext
from tools.identity import IdentityGuard
from tools.service import ToolService
from tools.workspace import Workspace
from utils import pii_mask

# ---------------------------------------------------------------------------
# Auth denials (services.auth)
# ---------------------------------------------------------------------------


def test_auth_denials_emit_pii_safe_warnings(tmp_path: Path, caplog: pytest.LogCaptureFixture):
    """Unknown account, wrong password, and locked account emit WARNING on services.auth without raw email/password."""
    auth_svc = AuthService(db_path=tmp_path / "auth.db")
    raw_email = "secret.owner@example.com"
    raw_password = "Str0ngPassword!123"  # pragma: allowlist secret
    wrong_password = "WrongPassword!999"  # pragma: allowlist secret

    _, user, _, _ = auth_svc.register_user_with_workspace(
        username="lockowner",
        email=raw_email,
        password=raw_password,
        role=UserRole.OWNER,
    )

    with caplog.at_level(logging.WARNING, logger="services.auth"):
        caplog.clear()
        with pytest.raises(UnauthorizedError):
            auth_svc.authenticate("missing.user@example.com", wrong_password)
        with pytest.raises(UnauthorizedError):
            auth_svc.authenticate(raw_email, wrong_password)

        # Lock the account and verify ForbiddenError + warning log
        with auth_svc._get_connection() as conn:
            conn.execute("UPDATE users SET is_active = 0 WHERE user_id = ?", (user.user_id,))
            conn.commit()
        with pytest.raises(ForbiddenError):
            auth_svc.authenticate(raw_email, raw_password)

    warn_messages = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warn_messages) == 3
    assert any("account not found" in m for m in warn_messages)
    assert any("invalid credentials" in m and user.user_id in m for m in warn_messages)
    assert any("inactive account" in m and user.user_id in m for m in warn_messages)
    for msg in warn_messages:
        assert "missing.user@example.com" not in msg
        assert raw_email not in msg
        assert raw_password not in msg
        assert wrong_password not in msg


# ---------------------------------------------------------------------------
# RBAC denials (api.deps)
# ---------------------------------------------------------------------------


def test_rbac_denials_log_warnings_on_api_deps(tmp_path: Path, caplog: pytest.LogCaptureFixture):
    """require_staff and require_portal_owner log WARNING on api.deps."""
    auth_svc = AuthService(db_path=tmp_path / "rbac.db")
    tenant = TenantContext(workspace_id="ws-alpha")

    now_iso = "2026-01-01T00:00:00+00:00"
    customer = User(
        user_id="u-cust", username="cust", email="c@example.com", role=UserRole.CUSTOMER, created_at=now_iso
    )
    staff_other = User(
        user_id="u-staff", username="staff1", email="s@example.com", role=UserRole.STAFF, created_at=now_iso
    )
    owner_other = User(
        user_id="u-owner-other", username="owner2", email="o2@example.com", role=UserRole.OWNER, created_at=now_iso
    )

    # Register an owner on ws-beta, then bind them only as staff on ws-alpha
    _, owner_as_staff, _, _ = auth_svc.register_user_with_workspace(
        username="owner_staff",
        email="owner_staff@example.com",
        password="Str0ngPassword!123",  # pragma: allowlist secret
        role=UserRole.OWNER,
        initial_workspace_id="ws-beta",
        initial_workspace_name="Beta",
    )
    with auth_svc._get_connection() as conn:
        conn.execute(
            "INSERT INTO user_workspaces (user_id, workspace_id, role) VALUES (?, ?, ?)",
            (owner_as_staff.user_id, "ws-alpha", UserRole.STAFF.value),
        )
        conn.commit()

    with caplog.at_level(logging.WARNING, logger="api.deps"):
        caplog.clear()
        with pytest.raises(ForbiddenError):
            require_staff(tenant=tenant, user=customer, auth_service=auth_svc)
        with pytest.raises(ForbiddenError):
            require_staff(tenant=tenant, user=staff_other, auth_service=auth_svc)
        with pytest.raises(ForbiddenError):
            require_portal_owner(tenant=tenant, user=staff_other, auth_service=auth_svc)
        with pytest.raises(ForbiddenError):
            require_portal_owner(tenant=tenant, user=owner_other, auth_service=auth_svc)
        with pytest.raises(ForbiddenError):
            require_portal_owner(tenant=tenant, user=owner_as_staff, auth_service=auth_svc)

    messages = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert len(messages) == 5
    assert any("staff inbox" in m and "u-cust" in m for m in messages)
    assert any("cross-workspace" in m and "u-staff" in m for m in messages)
    assert any("RBAC denied for portal" in m and "u-staff" in m for m in messages)
    assert any("cross-workspace denied for portal" in m and "u-owner-other" in m for m in messages)
    assert any("insufficient workspace role" in m and owner_as_staff.user_id in m for m in messages)


# ---------------------------------------------------------------------------
# Registration provisioning & rollback logging (api.v1.endpoints.auth)
# ---------------------------------------------------------------------------


def test_register_provisioning_failure_logs_exception(tmp_path: Path, caplog: pytest.LogCaptureFixture):
    """Provisioning failure during /register logs exception on api.v1.endpoints.auth and rolls back."""
    auth_svc = AuthService(db_path=tmp_path / "reg.db")
    payload = RegisterRequest(
        username="provfail",
        email="provfail@example.com",
        password="Str0ngPassword!123",  # pragma: allowlist secret
        role=UserRole.OWNER,
        initial_workspace_id="ws-prov-fail",
        initial_workspace_name="Prov Fail Shop",
    )

    with (
        patch("api.v1.endpoints.auth.WorkspaceProvisioner") as mock_prov_cls,
        caplog.at_level(logging.ERROR, logger="api.v1.endpoints.auth"),
    ):
        mock_prov_cls.return_value.provision.side_effect = RuntimeError("disk full")
        caplog.clear()
        with pytest.raises(RuntimeError, match="disk full"):
            asyncio.run(
                register(
                    payload=payload,
                    request=Request({"type": "http", "headers": []}),
                    auth_service=auth_svc,
                )
            )

    assert any("Workspace provisioning failed" in r.getMessage() and r.exc_info for r in caplog.records)


# ---------------------------------------------------------------------------
# Business API retries and failures (tools.api_client)
# ---------------------------------------------------------------------------


def test_business_api_client_logs_retries_and_failures(caplog: pytest.LogCaptureFixture):
    """BusinessApiClient logs WARNING on retries / blocked URLs and ERROR on terminal failures."""

    # 1. UnsafeUrlError
    def blocked_handler(_req: httpx.Request) -> httpx.Response:
        raise UnsafeUrlError("private ip")

    client_blocked = BusinessApiClient(
        "http://mock",
        http_client=httpx.Client(base_url="http://mock", transport=httpx.MockTransport(blocked_handler)),
        max_retries=1,
        sleep=lambda _: None,
    )

    # 2. ConnectError retry then fail
    def connect_handler(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=req)

    client_connect = BusinessApiClient(
        "http://mock",
        http_client=httpx.Client(base_url="http://mock", transport=httpx.MockTransport(connect_handler)),
        max_retries=1,
        sleep=lambda _: None,
    )

    # 3. TimeoutException retry then fail
    def timeout_handler(req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=req)

    client_timeout = BusinessApiClient(
        "http://mock",
        http_client=httpx.Client(base_url="http://mock", transport=httpx.MockTransport(timeout_handler)),
        max_retries=1,
        sleep=lambda _: None,
    )

    # 4. Generic TransportError retry then fail
    def transport_handler(req: httpx.Request) -> httpx.Response:
        raise httpx.RemoteProtocolError("disconnected", request=req)

    client_transport = BusinessApiClient(
        "http://mock",
        http_client=httpx.Client(base_url="http://mock", transport=httpx.MockTransport(transport_handler)),
        max_retries=1,
        sleep=lambda _: None,
    )

    # 5. 503 retry then fail
    def server_err_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"error": {"code": "INTERNAL", "message": "down"}})

    client_503 = BusinessApiClient(
        "http://mock",
        http_client=httpx.Client(base_url="http://mock", transport=httpx.MockTransport(server_err_handler)),
        max_retries=1,
        sleep=lambda _: None,
    )

    with caplog.at_level(logging.WARNING, logger="tools.api_client"):
        caplog.clear()
        res_blocked = client_blocked.get("/get_order")
        res_connect = client_connect.get("/get_order")
        res_timeout = client_timeout.get("/get_order")
        res_transport = client_transport.get("/get_order")
        res_503 = client_503.get("/get_order")
        assert res_blocked.error_code == "API_URL_BLOCKED"
        assert res_connect.error_code == "API_UNREACHABLE"
        assert res_timeout.error_code == "API_TIMEOUT"
        assert res_transport.error_code == "API_UNREACHABLE"
        assert not res_503.ok

    warns = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    errors = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
    assert any("blocked by URL guard" in m for m in warns)
    assert any("connect error" in m and "retrying" in m for m in warns)
    assert any("timeout" in m and "retrying" in m for m in warns)
    assert any("transport error" in m and "retrying" in m for m in warns)
    assert any("HTTP 503" in m and "retrying" in m for m in warns)
    assert any("unreachable" in m for m in errors)
    assert any("timed out" in m for m in errors)
    assert any("transport failed" in m for m in errors)
    assert any("HTTP 503 after" in m for m in errors)

    # Verify five-key structured extra payload on URL guard warning and terminal transport errors.
    blocked_rec = next(
        r for r in caplog.records if r.levelno == logging.WARNING and "blocked by URL guard" in r.getMessage()
    )
    connect_rec = next(r for r in caplog.records if r.levelno == logging.ERROR and "unreachable" in r.getMessage())
    timeout_rec = next(r for r in caplog.records if r.levelno == logging.ERROR and "timed out" in r.getMessage())
    transport_rec = next(
        r for r in caplog.records if r.levelno == logging.ERROR and "transport failed" in r.getMessage()
    )
    for rec, expected_code, expected_attempts, expected_latency in [
        (blocked_rec, "API_URL_BLOCKED", 1, res_blocked.latency_ms),
        (connect_rec, "API_UNREACHABLE", 2, res_connect.latency_ms),
        (timeout_rec, "API_TIMEOUT", 2, res_timeout.latency_ms),
        (transport_rec, "API_UNREACHABLE", 2, res_transport.latency_ms),
    ]:
        assert getattr(rec, "http_method", None) == "GET"
        assert getattr(rec, "http_path", None) == "/get_order"
        assert getattr(rec, "error_code", None) == expected_code
        assert getattr(rec, "attempts", None) == expected_attempts
        assert getattr(rec, "latency_ms", None) == expected_latency


# ---------------------------------------------------------------------------
# ToolService verification lockouts & contract violations (tools.service)
# ---------------------------------------------------------------------------


def test_tool_service_logs_verification_lockout_and_contract_violation(caplog: pytest.LogCaptureFixture):
    """ToolService logs WARNING on identity mismatch/lockout and ERROR on schema contract violation."""
    meta = BusinessMeta(
        workspace_id="test-shop",
        name="Test Shop",
        industry="Retail",
        locations=[Location(id="L1", name="Main", address="1 Main St")],
        order=OrderCapability(label="đơn hàng", code_example="TS001"),
        stock=StockCapability(label="sản phẩm"),
        max_failed_verifications=2,
    )

    def mismatch_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"error": {"code": "NOT_FOUND_OR_MISMATCH", "message": "No match"}})

    api_mismatch = BusinessApiClient(
        "http://mock",
        http_client=httpx.Client(base_url="http://mock", transport=httpx.MockTransport(mismatch_handler)),
        max_retries=0,
        sleep=lambda _: None,
    )
    svc = ToolService(
        Workspace(meta.workspace_id, api_mismatch, meta),
        ConfirmationGate(PendingActionStore()),
        IdentityGuard(),
    )
    ctx = TurnContext("test-shop", "conv-lock", 1, "check order", "run-1")
    args = svc.arg_models[Endpoint.GET_ORDER].model_validate({"order_code": "TS001", "phone": "0912345678"})

    with caplog.at_level(logging.WARNING, logger="tools.service"):
        caplog.clear()
        r1 = svc.run(ctx, Endpoint.GET_ORDER, args)
        r2 = svc.run(ctx, Endpoint.GET_ORDER, args)
        r3 = svc.run(ctx, Endpoint.GET_ORDER, args)

    assert r1.status == "not_found"
    assert r2.status == "verification_locked"
    assert r3.status == "verification_locked"
    warn_msgs = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any("verification mismatch" in m for m in warn_msgs)
    assert any("verification locked after 2 failed attempts" in m for m in warn_msgs)
    assert any("verification already locked" in m for m in warn_msgs)

    # Contract violation: Business API returns 200 with invalid schema
    def bad_schema_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"unexpected": "payload"})

    api_bad = BusinessApiClient(
        "http://mock",
        http_client=httpx.Client(base_url="http://mock", transport=httpx.MockTransport(bad_schema_handler)),
        max_retries=0,
        sleep=lambda _: None,
    )
    svc_bad = ToolService(
        Workspace(meta.workspace_id, api_bad, meta),
        ConfirmationGate(PendingActionStore()),
        IdentityGuard(),
    )
    ctx_bad = TurnContext("test-shop", "conv-bad", 1, "check stock", "run-2")
    stock_args = svc_bad.arg_models[Endpoint.CHECK_STOCK].model_validate({"query": "hoa"})

    with caplog.at_level(logging.ERROR, logger="tools.service"):
        caplog.clear()
        res = svc_bad.run(ctx_bad, Endpoint.CHECK_STOCK, stock_args)

    assert res.error_code == "CONTRACT_VIOLATION"
    assert any("contract violation" in r.getMessage() for r in caplog.records if r.levelno == logging.ERROR)


# ---------------------------------------------------------------------------
# Observability fallbacks (observability.tracer & observability.storage)
# ---------------------------------------------------------------------------


def test_observability_tracer_and_storage_log_warnings(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
):
    """Trace storage error, Langfuse fallback, and malformed JSONL lines emit WARNING records."""
    # 1. Trace persistence failure in HelpdeskTraceCallbackHandler._finalize_and_save
    tracer = HelpdeskTraceCallbackHandler(
        workspace_id="ws-obs",
        conversation_id="conv-obs",
        async_save=False,
        base_dir=str(tmp_path),
    )
    with (
        patch("observability.tracer.submit_trace_task", side_effect=OSError("disk full")),
        caplog.at_level(logging.WARNING, logger="observability.tracer"),
    ):
        caplog.clear()
        record = tracer._finalize_and_save(status="success")
    assert "storage_error" in record
    assert any("Failed to persist run trace" in r.getMessage() for r in caplog.records)

    # 2. Langfuse client initialization fallback
    reset_langfuse_client()
    monkeypatch.setenv("LANGFUSE_ENABLED", "true")
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-test-key")  # pragma: allowlist secret
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-lf-test-key")  # pragma: allowlist secret
    try:
        with (
            patch("langfuse.Langfuse", side_effect=RuntimeError("lf init failed")),
            caplog.at_level(logging.WARNING, logger="observability.langfuse_client"),
        ):
            caplog.clear()
            assert get_langfuse_client() is None
        assert any("Langfuse client initialization failed" in r.getMessage() for r in caplog.records)
    finally:
        reset_langfuse_client()

    # 3. Malformed legacy JSONL line imported via observability.storage.get_workspace_traces
    ws_dir = tmp_path / "ws-obs"
    ws_dir.mkdir(parents=True, exist_ok=True)
    trace_file = ws_dir / "trace.jsonl"
    trace_file.write_text(
        json.dumps({"run_id": "ok-1"}) + "\n{not valid json\n",
        encoding="utf-8",
    )
    with caplog.at_level(logging.WARNING, logger="observability.trace_index"):
        caplog.clear()
        traces = get_workspace_traces("ws-obs", "ws-obs", base_dir=str(tmp_path))
    assert len(traces) == 1
    assert any("Skipping malformed" in r.getMessage() for r in caplog.records)


# ---------------------------------------------------------------------------
# UC03 agent tool exception logging (agents.uc03_agent.agent)
# ---------------------------------------------------------------------------


def test_uc03_agent_logs_tool_execution_exception(caplog: pytest.LogCaptureFixture):
    """UC03Agent.run logs exception on agents.uc03_agent.agent when a tool raises an unexpected error."""
    mock_llm = MagicMock()
    mock_bound = MagicMock()
    mock_llm.bind_tools.return_value = mock_bound
    mock_bound.invoke.side_effect = [
        AIMessage(
            content="",
            tool_calls=[{"name": "check_stock", "args": {"query": "hoa hồng"}, "id": "call_boom"}],
        ),
        AIMessage(content="Xin lỗi, hệ thống tra cứu đang gặp sự cố.", tool_calls=[]),
    ]

    agent = UC03Agent(workspace_id="moc-mien-florist", llm=mock_llm)
    failing_tool = MagicMock()
    failing_tool.name = "check_stock"
    failing_tool.invoke.side_effect = RuntimeError("unexpected tool crash")

    with (
        patch("agents.uc03_agent.agent.build_tools", return_value=[failing_tool]),
        caplog.at_level(logging.ERROR, logger="agents.uc03_agent.agent"),
    ):
        caplog.clear()
        result = agent.run("Kiểm tra hoa hồng", session_id="sess-boom")

    assert "reply" in result
    assert any(
        "UC03 tool execution failed" in r.getMessage() and "check_stock" in r.getMessage() and r.exc_info
        for r in caplog.records
    )


# ---------------------------------------------------------------------------
# HTTPException 5xx logging (core.exceptions)
# ---------------------------------------------------------------------------


def test_http_exception_handler_logs_error_for_5xx(caplog: pytest.LogCaptureFixture):
    """StarletteHTTPException >= 500 logs ERROR on core.exceptions."""
    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/http-503")
    def trigger_http_503():
        raise StarletteHTTPException(status_code=503, detail="Backend overloaded")

    client = TestClient(app)
    with caplog.at_level(logging.ERROR, logger="core.exceptions"):
        caplog.clear()
        res = client.get("/http-503")

    assert res.status_code == 503
    assert any("HTTP error 503" in r.getMessage() for r in caplog.records if r.levelno == logging.ERROR)


# ---------------------------------------------------------------------------
# PII-Tracer fallback logging (utils.pii_mask)
# ---------------------------------------------------------------------------


def test_pii_mask_fallback_logs_warning_instead_of_stderr_print(
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
):
    """_regex_mask logs one-time degradation warning via utils.pii_mask logger rather than print(..., stderr)."""
    monkeypatch.setattr(pii_mask, "_degraded", False)
    with caplog.at_level(logging.WARNING, logger="utils.pii_mask"):
        caplog.clear()
        masked = pii_mask._regex_mask("Số điện thoại 0912345678")

    captured = capsys.readouterr()
    assert captured.err == ""
    assert "0912345678" not in masked
    assert any("PII-Tracer" in r.getMessage() for r in caplog.records if r.levelno == logging.WARNING)


# ---------------------------------------------------------------------------
# AST logger-name guardrail (backend/scripts/check_logger_names.py)
# ---------------------------------------------------------------------------


def test_check_logger_names_ast_guardrail(tmp_path: Path):
    """AST checker rejects ad-hoc logger names and accepts __name__ and 0-arg getLogger()."""
    script_path = Path(__file__).resolve().parents[1] / "scripts" / "check_logger_names.py"
    spec = importlib.util.spec_from_file_location("check_logger_names", script_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)

    good = tmp_path / "good.py"
    good.write_text(
        "import logging\nroot = logging.getLogger()\nlogger = logging.getLogger(__name__)\n",
        encoding="utf-8",
    )
    bad = tmp_path / "bad.py"
    bad.write_text(
        'import logging\nfrom logging import getLogger\na = logging.getLogger("bizcare.bad")\nb = getLogger("x")\n',
        encoding="utf-8",
    )

    assert mod.check_file(good, root=tmp_path) == []
    bad_findings = mod.check_file(bad, root=tmp_path)
    assert len(bad_findings) == 2
    assert mod.run() == []


def test_pii_redaction_preserves_digit_heavy_user_ids():
    """Generated usr_<hex> and usr_staff_<hex> IDs are never partially masked as CCCD/card/phone."""
    from security.pii_mask import mask_text_local

    cccd_like_uid = "usr_7a012345678901b9"
    card_like_uid = "usr_7012345678901234"
    phone_like_uid = "usr_7a0912345678b9"
    staff_uid = "usr_staff_012345678901"

    msg = (
        f"RBAC denied: user_id={cccd_like_uid} card_uid={card_like_uid} "
        f"phone_uid={phone_like_uid} staff_uid={staff_uid} real_cccd=079201012345"
    )
    masked = mask_text_local(msg)

    assert cccd_like_uid in masked
    assert card_like_uid in masked
    assert phone_like_uid in masked
    assert staff_uid in masked
    assert "079201012345" not in masked
    assert "[CCCD]" in masked
