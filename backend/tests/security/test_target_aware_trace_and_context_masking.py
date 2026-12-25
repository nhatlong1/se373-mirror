"""Tests for target-aware trace masking, isolated UC-03 customer context, fail-closed logging, and secret patterns."""

from __future__ import annotations

import io
import json
import logging
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock, patch

from langchain_core.messages import AIMessage, BaseMessage, SystemMessage

from agents.orchestrator.graph import _sanitize_verified_info_for_details
from agents.uc03_agent.agent import UC03Agent
from core.logging import (
    request_id_var,
    setup_logging,
    trace_id_var,
    workspace_id_var,
)
from memory.customer_profile import CustomerProfile, CustomerProfileStore
from memory.manager import ConversationMemoryManager
from memory.state import ConversationState
from observability.pii_masker import mask_sensitive_data
from observability.storage import export_workspace_traces_jsonl, save_run_trace
from observability.tracer import make_external_trace_masker
from security.constants import (
    CUSTOMER_CONTEXT_METADATA_KEY,
    REDACTED_ADDRESS,
    REDACTED_PERSON,
    REDACTED_PHONE,
    REDACTED_SECRET,
)
from security.hook import mask_for_checkpoint, mask_for_trace
from security.pii_mask import (
    mask_sensitive_payload,
    mask_text_comprehensive,
    mask_text_local,
    scan_for_unmasked_sensitive_data,
)
from tools.workspace import load_workspace
from utils import pii_mask as util_pm


@dataclass
class _FakeSpan:
    start: int
    end: int
    label: str
    score: float = 0.99


# ---------------------------------------------------------------------------
# 1. Target-aware verified_info phone masking (trace vs checkpoint)
# ---------------------------------------------------------------------------


def test_mask_for_trace_redacts_verified_info_phone_while_checkpoint_preserves_it(tmp_path):
    raw_phone = "0912345678"
    payload = {
        "workspace_id": "moc-mien-florist",
        "details": {
            "verified_info": {
                "phone": raw_phone,
                "customer_phone": "0987654321",
                "phone_masked": "091****678",
                "order_code": "MM10131",
                "customer_name": "Nguyễn Minh Quân",
            }
        },
    }

    # Trace target must redact raw phone fields in verified_info
    trace_masked = mask_for_trace(payload, workspace_id="moc-mien-florist")
    trace_vi = trace_masked["details"]["verified_info"]
    assert trace_vi["phone"] == REDACTED_PHONE
    assert trace_vi["customer_phone"] == REDACTED_PHONE
    assert trace_vi["phone_masked"] == "091****678"
    assert trace_vi["order_code"] == "MM10131"
    assert raw_phone not in json.dumps(trace_masked, ensure_ascii=False)
    assert "0987654321" not in json.dumps(trace_masked, ensure_ascii=False)

    # JSON-string payload via mask_for_trace also redacts verified_info phone
    json_trace_masked = mask_for_trace(json.dumps(payload, ensure_ascii=False), workspace_id="moc-mien-florist")
    assert raw_phone not in json_trace_masked
    assert REDACTED_PHONE in json_trace_masked

    # Checkpoint target must preserve raw phone for multi-turn lookup continuity
    chk_masked = mask_for_checkpoint(payload)
    chk_vi = chk_masked["details"]["verified_info"]
    assert chk_vi["phone"] == raw_phone
    assert chk_vi["customer_phone"] == "0987654321"
    assert chk_vi["order_code"] == "MM10131"

    # End-to-end SQLite checkpointer round-trip retains verified phone
    db_path = tmp_path / "checkpoints.sqlite"
    mgr = ConversationMemoryManager("moc-mien-florist", db_path=str(db_path))
    state = ConversationState(
        workspace_id="moc-mien-florist",
        conversation_id="sess-chk-01",
        verified_info={"phone": raw_phone, "order_code": "MM10131"},
    )
    mgr.save_state("sess-chk-01", state)
    loaded = mgr.load_state("sess-chk-01")
    assert loaded.verified_info["phone"] == raw_phone
    assert loaded.verified_info["order_code"] == "MM10131"


def test_orchestrator_sanitize_verified_info_for_details_redacts_raw_phones():
    raw = {
        "phone": "0912345678",
        "customer_phone": "+84987654321",
        "phone_masked": "091****678",
        "order_code": "MM10131",
        "customer_name": "Nguyễn Minh Quân",
    }
    sanitized = _sanitize_verified_info_for_details(raw)
    assert sanitized["phone"] == REDACTED_PHONE
    assert sanitized["customer_phone"] == REDACTED_PHONE
    assert sanitized["phone_masked"] == "091****678"
    assert sanitized["order_code"] == "MM10131"
    assert sanitized["customer_name"] == "Nguyễn Minh Quân"
    # Original dict is not mutated
    assert raw["phone"] == "0912345678"
    assert _sanitize_verified_info_for_details(None) == {}


# ---------------------------------------------------------------------------
# 2. Isolated UC-03 customer context SystemMessage & trace masking
# ---------------------------------------------------------------------------


def test_mask_sensitive_payload_masks_customer_context_system_message_and_skips_base_prompt(monkeypatch):
    util_pm.clear_pii_caches()
    remote_calls: list[str] = []

    class TrackingClient:
        def predict(self, text: str):
            remote_calls.append(text)
            spans: list[_FakeSpan] = []
            if "Nguyễn Minh Quân" in text:
                idx = text.index("Nguyễn Minh Quân")
                spans.append(_FakeSpan(idx, idx + len("Nguyễn Minh Quân"), "private_person"))
            if "0912345678" in text:
                idx = text.index("0912345678")
                spans.append(_FakeSpan(idx, idx + len("0912345678"), "private_phone"))
            return spans, 0.0

    monkeypatch.setattr(util_pm, "_client", TrackingClient())
    try:
        base_prompt = SystemMessage(content="Static shop rules: hotline 0909111222, never invent prices.")
        ctx_msg = SystemMessage(
            content="## THÔNG TIN ĐÃ XÁC MINH\n- Tên khách hàng: Nguyễn Minh Quân\n- Số điện thoại: 0912345678",
            additional_kwargs={CUSTOMER_CONTEXT_METADATA_KEY: True},
        )

        masked_messages = mask_for_trace([base_prompt, ctx_msg], workspace_id="moc-mien-florist")

        # Base SystemMessage is untouched and never sent to remote PII-Tracer
        assert masked_messages[0] is base_prompt
        assert "Static shop rules" in str(masked_messages[0].content)
        assert len(remote_calls) == 1
        assert "Static shop rules" not in remote_calls[0]

        # Customer context SystemMessage is masked
        masked_ctx = masked_messages[1]
        assert isinstance(masked_ctx, SystemMessage)
        assert masked_ctx.additional_kwargs.get(CUSTOMER_CONTEXT_METADATA_KEY) is True
        assert "Nguyễn Minh Quân" not in str(masked_ctx.content)
        assert "0912345678" not in str(masked_ctx.content)
        assert REDACTED_PERSON in str(masked_ctx.content)
        assert REDACTED_PHONE in str(masked_ctx.content)
    finally:
        util_pm.clear_pii_caches()


def test_uc03_agent_run_isolates_customer_context_and_masks_langfuse_and_local_traces(monkeypatch, tmp_path):
    """UC03Agent.run isolates customer context into a marked SystemMessage masked in Langfuse & local traces."""
    util_pm.clear_pii_caches()

    raw_phone = "0912345678"
    raw_name = "Nguyễn Minh Quân"
    raw_address = "số 42 đường Lý Tự Trọng, quận 1"
    raw_summary = f"Khách {raw_name} ({raw_phone}) hỏi đơn MM10131 giao tới {raw_address}."
    raw_pending_summary = f"Huỷ đơn MM10131 của {raw_name} sđt {raw_phone} giao tại {raw_address}"

    remote_calls: list[str] = []

    def _fake_predict(text: str):
        remote_calls.append(text)
        spans: list[_FakeSpan] = []
        for token, label in (
            (raw_name, "private_person"),
            (raw_phone, "private_phone"),
            (raw_address, "private_address"),
        ):
            start = 0
            while True:
                idx = text.find(token, start)
                if idx == -1:
                    break
                spans.append(_FakeSpan(idx, idx + len(token), label))
                start = idx + len(token)
        return spans, 0.0

    fake_pii_client = MagicMock()
    fake_pii_client.predict.side_effect = _fake_predict
    monkeypatch.setattr("utils.pii_mask._get_client", lambda: fake_pii_client)

    captured_llm_messages: list[list[BaseMessage]] = []

    class _FakeBoundLLM:
        def invoke(self, messages: list[BaseMessage], config: Any = None) -> AIMessage:
            captured_llm_messages.append(list(messages))
            return AIMessage(content="Dạ em đã ghi nhận yêu cầu cho đơn MM10131 ạ.")

    class _FakeLLM:
        def bind_tools(self, tools: Any) -> _FakeBoundLLM:
            return _FakeBoundLLM()

    workspace_id = "moc-mien-florist"
    session_id = "sess-uc03-trace-01"
    mem_mgr = ConversationMemoryManager(workspace_id, db_path=str(tmp_path / "uc03_mem.sqlite"))
    mem_mgr.save_state(
        session_id,
        ConversationState(
            workspace_id=workspace_id,
            conversation_id=session_id,
            summary=raw_summary,
            verified_info={"phone": raw_phone, "customer_name": raw_name, "order_code": "MM10131"},
            next_step="awaiting_confirmation:cancel_order",
        ),
    )

    profile_store = CustomerProfileStore(db_path=str(tmp_path / "profiles.sqlite"))
    profile_store.save_profile(
        CustomerProfile(
            workspace_id=workspace_id,
            customer_id=raw_phone,
            full_name=raw_name,
            salutation="Anh",
            preferred_services=["Bó hoa hồng pastel"],
            attributes={"dia_chi_giao": raw_address},
        )
    )

    pending_write = SimpleNamespace(
        action_id="act-001",
        tool_name="cancel_order",
        args={"order_code": "MM10131", "phone": raw_phone},
        summary=raw_pending_summary,
        trace_info=lambda: {"tool": "cancel_order", "order_code": "MM10131", "phone": raw_phone},
    )

    monkeypatch.setenv("LOCAL_TRACE_DIR", str(tmp_path / "agent_traces"))
    fake_service = SimpleNamespace(
        workspace=load_workspace(workspace_id),
        arg_models={},
        answer_pending=lambda ctx, callbacks=None: SimpleNamespace(
            verdict="unclear",
            summary=raw_pending_summary,
            args=None,
            action=pending_write,
            result=None,
            output={"status": "pending", "summary": raw_pending_summary},
        ),
        gate=SimpleNamespace(
            pending=lambda ctx, callbacks=None: SimpleNamespace(
                action=pending_write,
                summary=raw_pending_summary,
            ),
        ),
        api=MagicMock(),
    )

    agent = UC03Agent(
        workspace_id=workspace_id,
        llm=cast(Any, _FakeLLM()),
        service=cast(Any, fake_service),
        ticket_service=MagicMock(),
        memory_manager=mem_mgr,
        profile_store=profile_store,
    )

    try:
        agent.run(
            message="cho em hỏi thêm phí huỷ đơn nhé",
            session_id=session_id,
            run_id="run-uc03-trace-01",
        )

        assert len(captured_llm_messages) == 1
        sent = captured_llm_messages[0]
        system_msgs = [m for m in sent if isinstance(m, SystemMessage)]
        assert len(system_msgs) == 2

        base_sys_msg, ctx_sys_msg = system_msgs
        assert not base_sys_msg.additional_kwargs.get(CUSTOMER_CONTEXT_METADATA_KEY)
        assert ctx_sys_msg.additional_kwargs.get(CUSTOMER_CONTEXT_METADATA_KEY) is True
        assert raw_phone not in str(base_sys_msg.content)
        assert raw_name not in str(base_sys_msg.content)
        assert raw_phone in str(ctx_sys_msg.content)
        assert raw_name in str(ctx_sys_msg.content)
        assert raw_address in str(ctx_sys_msg.content)
        assert "TÓM TẮT HỘI THOẠI TRƯỚC ĐÓ" in str(ctx_sys_msg.content)
        assert "THAO TÁC ĐANG CHỜ KHÁCH XÁC NHẬN" in str(ctx_sys_msg.content)

        # 1. Langfuse external trace masker masks context SystemMessage & verified_info, leaves base prompt intact
        remote_calls.clear()
        lf_masker = make_external_trace_masker(workspace_id=workspace_id)
        lf_masked = lf_masker(
            {
                "messages": sent,
                "details": {"verified_info": {"phone": raw_phone, "order_code": "MM10131"}},
            }
        )
        lf_base, lf_ctx = lf_masked["messages"][0], lf_masked["messages"][1]
        assert lf_base is base_sys_msg
        assert str(lf_base.content) == str(base_sys_msg.content)
        assert all(str(base_sys_msg.content) != call for call in remote_calls)

        lf_ctx_text = str(lf_ctx.content)
        for leaked in (raw_phone, raw_name, raw_address):
            assert leaked not in lf_ctx_text
        assert REDACTED_PHONE in lf_ctx_text
        assert REDACTED_PERSON in lf_ctx_text
        assert REDACTED_ADDRESS in lf_ctx_text
        assert lf_masked["details"]["verified_info"]["phone"] == REDACTED_PHONE

        # 2. Local JSONL trace file persistence masks context & verified_info while keeping base prompt intact
        local_trace_path = save_run_trace(
            workspace_id=workspace_id,
            trace_data={
                "run_id": "run-uc03-trace-01",
                "base_system_prompt_preserved": str(lf_base.content),
                "context_system_message": str(ctx_sys_msg.content),
                "verified_info": {"phone": raw_phone, "order_code": "MM10131"},
            },
            base_dir=str(tmp_path / "local_traces"),
        )
        assert Path(local_trace_path).is_file()
        persisted_raw = export_workspace_traces_jsonl(
            workspace_id,
            workspace_id,
            base_dir=str(tmp_path / "local_traces"),
        )
        for leaked in (raw_phone, raw_name, raw_address):
            assert leaked not in persisted_raw
        assert REDACTED_PHONE in persisted_raw
        assert REDACTED_PERSON in persisted_raw
        assert REDACTED_ADDRESS in persisted_raw
    finally:
        util_pm.clear_pii_caches()


# ---------------------------------------------------------------------------
# 3. Fail-closed PiiRedactionFilter on redaction exception
# ---------------------------------------------------------------------------


def test_pii_redaction_filter_fails_closed_on_exception_json_and_text():
    """When mask_for_log raises, PiiRedactionFilter emits a redacted stub and drops raw message, traceback & extra."""
    root = logging.getLogger()
    orig_level = root.level
    orig_handlers = list(root.handlers)

    raw_phone = "0912345678"
    raw_email = "secret.customer@example.com"
    raw_exc_secret = "boom-cccd-079201012345"  # pragma: allowlist secret
    raw_extra_secret = "sk-proj-1234567890abcdefghijk"  # pragma: allowlist secret

    try:
        for fmt in ("json", "text"):
            stdout_buf = io.StringIO()
            stderr_buf = io.StringIO()
            with (
                patch("sys.stdout", stdout_buf),
                patch("sys.stderr", stderr_buf),
                patch("security.hook.mask_for_log", side_effect=RuntimeError(f"masker crashed on {raw_phone}")),
            ):
                setup_logging(level="INFO", log_format=fmt)
                req_tok = request_id_var.set("req-fail-closed-1")
                ws_tok = workspace_id_var.set("ws-fail-closed")
                tr_tok = trace_id_var.set("trace-fail-closed-9")
                try:
                    test_logger = logging.getLogger("bizcare.test.fail_closed")
                    try:
                        raise ValueError(f"Traceback leak {raw_exc_secret}")
                    except ValueError:
                        test_logger.exception(
                            "Raw user %s phone %s",
                            raw_email,
                            raw_phone,
                            stack_info=True,
                            extra={
                                "customer_email": raw_email,
                                "api_key": raw_extra_secret,
                                "raw_note": f"Call {raw_phone}",
                            },
                        )
                finally:
                    trace_id_var.reset(tr_tok)
                    workspace_id_var.reset(ws_tok)
                    request_id_var.reset(req_tok)

            raw_stdout = stdout_buf.getvalue()
            raw_stderr = stderr_buf.getvalue()

            # Zero raw PII/secrets anywhere in stdout or stderr
            for forbidden in (raw_phone, raw_email, raw_exc_secret, raw_extra_secret, "Raw user", "Traceback leak"):
                assert forbidden not in raw_stdout
                assert forbidden not in raw_stderr

            assert "PiiRedactionFilter failed: RuntimeError" in raw_stderr
            assert "[REDACTED: pii redaction error (RuntimeError)]" in raw_stdout

            if fmt == "json":
                lines = [line for line in raw_stdout.splitlines() if line.strip()]
                assert len(lines) == 1
                entry = json.loads(lines[0])
                assert entry["request_id"] == "req-fail-closed-1"
                assert entry["workspace_id"] == "ws-fail-closed"
                assert entry["trace_id"] == "trace-fail-closed-9"
                assert entry["level"] == "ERROR"
                assert entry["logger"] == "bizcare.test.fail_closed"
                assert "exception" not in entry
                assert "stack_info" not in entry
                assert "customer_email" not in entry
                assert "api_key" not in entry
                assert "raw_note" not in entry
            else:
                assert "request_id=req-fail-closed-1" in raw_stdout
                assert "workspace_id=ws-fail-closed" in raw_stdout
                assert "trace_id=trace-fail-closed-9" in raw_stdout
                assert "[ERROR]" in raw_stdout
                assert "bizcare.test.fail_closed" in raw_stdout
    finally:
        root.setLevel(orig_level)
        root.handlers.clear()
        for h in orig_handlers:
            root.addHandler(h)


# ---------------------------------------------------------------------------
# 4. Bare JWT, Gemini API key, and URL query secret redaction + audit
# ---------------------------------------------------------------------------


def test_secret_patterns_mask_and_audit_jwt_gemini_and_url_query_secrets():
    bare_jwt = (
        "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"  # pragma: allowlist secret
        ".eyJzdWIiOiIxMjM0NTY3ODkwIiwicm9sZSI6ImFkbWluIn0"  # pragma: allowlist secret
        ".SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"  # pragma: allowlist secret
    )
    gemini_key = "AIzaSyD-ExampleGeminiKey1234567890abcdef"  # pragma: allowlist secret
    secret_url = (
        "https://api.example.com/v1/orders"
        "?workspace=moc-mien-florist&api_key=super_secret_url_val_999&page=2&token=tok_abc123456789&sort=asc"
    )
    benign_url = "https://shop.example.com/catalog?workspace=moc-mien-florist&category=flowers&page=2&sort=price_asc"

    combined = f"JWT={bare_jwt} Gemini={gemini_key} URL={secret_url} Benign={benign_url}"

    # 1. Strict audit scanner detects all three unmasked secret classes
    violations_jwt = scan_for_unmasked_sensitive_data(f"token {bare_jwt}")
    violations_gemini = scan_for_unmasked_sensitive_data(f"key {gemini_key}")
    violations_url = scan_for_unmasked_sensitive_data(secret_url)
    assert any("JWT" in v for v in violations_jwt)
    assert any("SECRET_KEY" in v for v in violations_gemini)
    assert any("URL_SECRET" in v for v in violations_url)
    assert scan_for_unmasked_sensitive_data(benign_url) == []

    # 2. mask_text_local (used for logging)
    local_masked = mask_text_local(combined)
    for secret in (bare_jwt, gemini_key, "super_secret_url_val_999", "tok_abc123456789"):
        assert secret not in local_masked
    assert "workspace=moc-mien-florist" in local_masked
    assert "&page=2" in local_masked
    assert "&sort=asc" in local_masked
    assert benign_url in local_masked
    assert f"api_key={REDACTED_SECRET}" in local_masked
    assert f"token={REDACTED_SECRET}" in local_masked
    assert scan_for_unmasked_sensitive_data(local_masked) == []

    # 3. mask_text_comprehensive (used for traces/memory)
    util_pm.clear_pii_caches()
    with patch("utils.pii_mask._predict_spans_cached", side_effect=ConnectionError("offline")):
        comp_masked = mask_text_comprehensive(combined)
    for secret in (bare_jwt, gemini_key, "super_secret_url_val_999", "tok_abc123456789"):
        assert secret not in comp_masked
    assert "workspace=moc-mien-florist" in comp_masked
    assert "&page=2" in comp_masked
    assert "&sort=asc" in comp_masked
    assert benign_url in comp_masked
    assert scan_for_unmasked_sensitive_data(comp_masked) == []

    # 4. observability.pii_masker.mask_sensitive_data (regex fallback)
    obs_masked = mask_sensitive_data({"payload": combined, "benign": benign_url})
    for secret in (bare_jwt, gemini_key, "super_secret_url_val_999", "tok_abc123456789"):
        assert secret not in obs_masked["payload"]
    assert "workspace=moc-mien-florist" in obs_masked["payload"]
    assert "&page=2" in obs_masked["payload"]
    assert "&sort=asc" in obs_masked["payload"]
    assert "api_key=[REDACTED_SECRET]" in obs_masked["payload"]
    assert "token=[REDACTED_SECRET]" in obs_masked["payload"]
    assert obs_masked["benign"] == benign_url
    assert scan_for_unmasked_sensitive_data(obs_masked) == []

    # 5. mask_sensitive_payload also scrubs secrets inside nested dicts/lists
    nested_masked = mask_sensitive_payload({"urls": [secret_url, benign_url], "jwt": bare_jwt, "gemini": gemini_key})
    assert scan_for_unmasked_sensitive_data(nested_masked) == []
    assert nested_masked["urls"][1] == benign_url
