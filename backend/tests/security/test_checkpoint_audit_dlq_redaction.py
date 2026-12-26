"""End-to-end regression tests for checkpointer, profile audit, and Messenger DLQ redaction.

Verifies:
1. RedactingSqliteSaver wraps SqliteSaver and locally redacts orchestrator TurnState checkpoints
   and pending writes (including rejected compaction summaries and UC-08 safety findings) with
   zero raw phones, OTPs, CCCDs, or API secrets in SQLite tables or raw DB bytes.
2. ConversationMemoryManager preserves verified_info["phone"] across restarts while redacting
   non-phone PII/secrets without triggering remote PII-Tracer calls in RedactingSqliteSaver.
3. Profile audit logs (save_profile, delete_profile, GET /profile) route through PiiSecurityHook
   target="audit", pseudonymize customer_id deterministically per workspace, and write zero raw
   phone numbers or unmasked sensitive data to {workspace_id}_profile_audit.jsonl.
4. MessengerJobQueue._dead_letter_raw() routes raw_fields and error_detail through PiiSecurityHook
   target="dlq" and writes only canonical placeholders to messenger:jobs:dlq.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, cast
from unittest.mock import patch

from fastapi.testclient import TestClient
from langchain_core.messages import HumanMessage
from langchain_core.runnables import RunnableConfig

from agents.orchestrator.graph import BizCareOrchestrator
from agents.uc01_intent_extraction.schemas import Intent
from agents.uc08_reviewer.agent import ReviewerAgent, run_review_loop
from api.v1.endpoints.profile import get_profile_store
from main import app
from memory.checkpoint import RedactingSqliteSaver, close_all_checkpointers, get_checkpointer
from memory.compaction import ContextSummary, validate_summary
from memory.customer_profile import CustomerProfile, CustomerProfileStore, log_profile_audit_event
from memory.manager import ConversationMemoryManager
from memory.state import ConversationState
from schemas.reply_review import ReviewContext
from security.constants import (
    REDACTED_CCCD,
    REDACTED_OTP,
    REDACTED_PHONE,
    REDACTED_SECRET,
)
from security.hook import (
    get_security_hook,
    mask_for_audit,
    mask_for_dlq,
    pseudonymize_audit_customer_id,
)
from security.pii_mask import scan_for_unmasked_sensitive_data
from services.messenger_queue import MessengerJobQueue

REAL_STAFF_AUTH = True

_RAW_PHONE = "0933445566"
_RAW_OTP = "849201"
_RAW_CCCD = "079201012345"
_RAW_API_KEY = "sk-proj-AbCdEfGhIjKlMnOpQrStUvWxYz1234"  # pragma: allowlist secret


def _dump_sqlite_strings(db_path: Path) -> tuple[list[str], str]:
    conn = sqlite3.connect(str(db_path))
    cursor = conn.cursor()
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")
    tables = [row[0] for row in cursor.fetchall()]
    all_strings: list[str] = []
    for table in tables:
        cursor.execute(f"SELECT * FROM {table}")
        for row in cursor.fetchall():
            for cell in row:
                if isinstance(cell, str):
                    all_strings.append(cell)
                elif isinstance(cell, bytes):
                    all_strings.append(cell.decode("utf-8", errors="ignore"))
    conn.close()
    raw_bytes_text = db_path.read_bytes().decode("utf-8", errors="ignore")
    return all_strings, raw_bytes_text


def test_security_hook_audit_and_dlq_targets_are_local_and_deterministic():
    hook = get_security_hook()
    hook.reset_stats()

    with patch("security.pii_mask.mask_text_comprehensive", side_effect=AssertionError("no remote PII-Tracer")):
        audit_payload = {
            "workspace_id": "moc-mien-florist",
            "customer_id": _RAW_PHONE,
            "reason": f"Khách {_RAW_PHONE} yêu cầu xóa hồ sơ, OTP {_RAW_OTP}",
            "details": {"note": f"CCCD {_RAW_CCCD} key {_RAW_API_KEY}"},
        }
        clean_audit = mask_for_audit(audit_payload, workspace_id="moc-mien-florist")
        assert clean_audit["customer_id"] == pseudonymize_audit_customer_id(_RAW_PHONE, workspace_id="moc-mien-florist")
        assert _RAW_PHONE not in json.dumps(clean_audit, ensure_ascii=False)
        assert _RAW_OTP not in json.dumps(clean_audit, ensure_ascii=False)
        assert _RAW_CCCD not in json.dumps(clean_audit, ensure_ascii=False)
        assert _RAW_API_KEY not in json.dumps(clean_audit, ensure_ascii=False)
        assert scan_for_unmasked_sensitive_data(clean_audit) == []

        # Deterministic within workspace, isolated across workspaces
        same_ws = pseudonymize_audit_customer_id(_RAW_PHONE, workspace_id="moc-mien-florist")
        other_ws = pseudonymize_audit_customer_id(_RAW_PHONE, workspace_id="iron-viet-fitness")
        assert clean_audit["customer_id"] == same_ws
        assert same_ws != other_ws

        dlq_payload = {
            "workspace_id": "moc-mien-florist",
            "text": f"SĐT {_RAW_PHONE}, OTP là {_RAW_OTP}, CCCD {_RAW_CCCD}",
            "error_detail": f"Upstream failed with {_RAW_API_KEY}",
        }
        clean_dlq = mask_for_dlq(dlq_payload, workspace_id="moc-mien-florist")
        assert REDACTED_PHONE in clean_dlq["text"]
        assert REDACTED_OTP in clean_dlq["text"]
        assert REDACTED_CCCD in clean_dlq["text"]
        assert REDACTED_SECRET in clean_dlq["error_detail"]
        assert _RAW_PHONE not in json.dumps(clean_dlq, ensure_ascii=False)
        assert scan_for_unmasked_sensitive_data(clean_dlq) == []

    assert hook.total_intercepts >= 2


def test_compaction_validation_and_uc08_trace_exclude_raw_sensitive_values():
    summary = ContextSummary(
        customer_need="Kiểm tra đơn hàng",
        verified_info={"customer_name": "Nguyễn Văn A"},
        completed_actions=["Đã tiếp nhận"],
        pending_actions=["Không"],
        in_progress_actions=["Không"],
        next_step="Hoàn tất",
    )
    val_res = validate_summary(summary, expected_verified_info={"phone": _RAW_PHONE, "order_code": "MM10131"})
    assert val_res.is_valid is False
    joined_reasons = "; ".join(val_res.reasons)
    assert _RAW_PHONE not in joined_reasons
    assert REDACTED_PHONE in joined_reasons
    assert "MM10131" in joined_reasons

    # UC-08 safety finding message and CoordinationTrace must not expose raw PII/OTP/secrets
    unsafe_draft = f"Dạ SĐT của anh/chị là {_RAW_PHONE}, mã OTP là {_RAW_OTP}, CCCD {_RAW_CCCD}, khóa {_RAW_API_KEY} ạ."
    reviewer = ReviewerAgent(workspace_id="moc-mien-florist")
    ctx = ReviewContext(
        workspace_id="moc-mien-florist",
        session_id="sess-uc08-redaction",
        customer_message="Kiểm tra giúp mình",
        draft=unsafe_draft,
    )
    with patch("agents.uc08_reviewer.agent.detect_pii", return_value=[]):
        trace = run_review_loop(reviewer, ctx, max_rounds=1)

    assert trace.final_verdict == "block"
    dumped_trace = trace.model_dump()
    serialized = json.dumps(dumped_trace, ensure_ascii=False)
    for raw_secret in (_RAW_PHONE, _RAW_OTP, _RAW_CCCD, _RAW_API_KEY):
        assert raw_secret not in serialized
    assert scan_for_unmasked_sensitive_data(dumped_trace) == []


def test_orchestrator_checkpoint_writes_zero_raw_pii_on_rejected_compaction_and_uc08_finding(tmp_path):
    """Acceptance Criterion 1 & 4: LangGraph orchestrator run with rejected compaction summary and
    UC-08 safety finding writes zero raw phones, OTPs, CCCDs, or API keys to SQLite checkpoint rows.
    """
    close_all_checkpointers()
    db_file = tmp_path / "orchestrator_checkpoints.db"
    checkpointer = get_checkpointer("moc-mien-florist", db_path=db_file, force_new=True)
    assert isinstance(checkpointer, RedactingSqliteSaver)

    # Simulate a UC-03 agent returning a rejected compaction diagnostic AND an unsafe draft
    # that triggers UC-08 safety findings.
    val_res = validate_summary(
        ContextSummary(
            customer_need="Kiểm tra đơn",
            verified_info={},
            completed_actions=["Tra cứu"],
            pending_actions=["Không"],
            in_progress_actions=["Không"],
            next_step="Hoàn tất",
        ),
        expected_verified_info={"phone": _RAW_PHONE},
    )

    class _StubUC01:
        def classify(self, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
            return {
                "route": "handle",
                "result": {
                    "primary_intent": Intent.ORDER_STATUS.value,
                    "intents": [Intent.ORDER_STATUS.value],
                    "entities": {"order_code": "MM10131"},
                    "missing_fields": [],
                    "sentiment": "neutral",
                    "confidence": 0.95,
                    "should_escalate": False,
                },
                "plan": [{"intent": Intent.ORDER_STATUS.value, "action": "uc03", "missing_fields": []}],
            }

    class _StubUC03:
        def run(self, **_kwargs: Any) -> dict[str, Any]:
            return {
                "reply": (f"Dạ SĐT {_RAW_PHONE}, mã OTP là {_RAW_OTP}, CCCD {_RAW_CCCD}, khóa {_RAW_API_KEY} ạ."),
                "tool_calls_count": 1,
                "tool_outputs": [
                    {
                        "tool": "get_order",
                        "status": "ok",
                        "data": {"order": {"code": "MM10131", "phone": _RAW_PHONE}},
                    }
                ],
                "verified_info": {"order_code": "MM10131", "phone": _RAW_PHONE},
                "ungrounded_facts": [],
                "compaction": {
                    "compacted": False,
                    "rejected": "; ".join(val_res.reasons),
                    "raw_leak_probe": f"phone={_RAW_PHONE} key={_RAW_API_KEY}",
                },
            }

    mem_mgr = ConversationMemoryManager("moc-mien-florist", checkpointer=checkpointer)
    orch = BizCareOrchestrator(
        workspace_id="moc-mien-florist",
        uc01=cast(Any, _StubUC01()),
        uc03_factory=cast(Any, lambda _ws: _StubUC03()),
        memory=mem_mgr,
        checkpointer=checkpointer,
        trace_writer=lambda _ws, _rec: None,
    )

    with (
        patch("agents.uc08_reviewer.agent.detect_pii", return_value=[]),
        patch("utils.pii_mask._predict_spans_cached", side_effect=ConnectionError("offline")),
    ):
        result = orch.handle(
            session_id="conv-orch-redact-1",
            message=f"Kiểm tra đơn MM10131 giúp em, SĐT {_RAW_PHONE}, CCCD {_RAW_CCCD}",
        )

    assert result.handler == "uc03"
    close_all_checkpointers()

    # Verify raw DB bytes and SQLite table cells contain zero raw sensitive values
    table_strings, raw_db_text = _dump_sqlite_strings(db_file)
    assert table_strings, "Expected checkpoint rows written to SQLite"

    for secret in (_RAW_PHONE, _RAW_OTP, _RAW_CCCD, _RAW_API_KEY):
        assert secret not in raw_db_text, f"Raw sensitive value {secret!r} leaked into SQLite checkpoint DB"
        for cell in table_strings:
            assert secret not in cell, f"Raw sensitive value {secret!r} leaked into SQLite table cell"

    # Deserialize all persisted checkpoints, metadata, and writes and run scan_for_unmasked_sensitive_data()
    reopened = get_checkpointer("moc-mien-florist", db_path=db_file, force_new=True)
    tuples = list(reopened.list(None))
    assert tuples, "Expected persisted LangGraph checkpoint tuples"
    for chk_tuple in tuples:
        assert scan_for_unmasked_sensitive_data(chk_tuple.checkpoint.get("channel_values", {})) == []
        assert scan_for_unmasked_sensitive_data(chk_tuple.metadata or {}) == []
        if chk_tuple.pending_writes:
            assert scan_for_unmasked_sensitive_data(chk_tuple.pending_writes) == []
    close_all_checkpointers()


def test_redacting_checkpointer_preserves_memory_manager_phone_and_redacts_put_writes(tmp_path):
    """Requirement 1 & 2: ConversationMemoryManager keeps verified_info['phone'] across restarts
    while put_writes and non-memory-manager checkpoints redact phones and secrets locally.
    """
    close_all_checkpointers()
    db_file = tmp_path / "mgr_and_writes.db"
    saver = get_checkpointer("moc-mien-florist", db_path=db_file, force_new=True)
    assert isinstance(saver, RedactingSqliteSaver)

    with patch("security.pii_mask.mask_text_comprehensive", side_effect=AssertionError("no remote PII-Tracer")):
        # 1. put_writes with raw sensitive values
        cfg = cast(
            RunnableConfig,
            {"configurable": {"thread_id": "orch:conv-1", "checkpoint_ns": "", "checkpoint_id": "chk-w1"}},
        )
        saver.put_writes(
            cfg,
            [
                ("draft", f"SĐT {_RAW_PHONE}, OTP là {_RAW_OTP}, CCCD {_RAW_CCCD}"),
                ("details", {"api_key": _RAW_API_KEY, "messages": [HumanMessage(content=f"Gọi {_RAW_PHONE}")]}),
            ],
            task_id="task-1",
        )

    # 2. ConversationMemoryManager preserves verified_info["phone"] across restart
    mgr = ConversationMemoryManager("moc-mien-florist", checkpointer=saver)
    mgr.save_state(
        "conv-verify",
        ConversationState(
            workspace_id="moc-mien-florist",
            conversation_id="conv-verify",
            primary_intent="order_status",
            verified_info={"order_code": "MM10131", "phone": _RAW_PHONE, "cccd": _RAW_CCCD},
            metadata={"api_key": _RAW_API_KEY},
        ),
        messages=[HumanMessage(content=f"CCCD {_RAW_CCCD}, OTP là {_RAW_OTP}")],
    )
    close_all_checkpointers()

    # Reload after restart
    mgr2 = ConversationMemoryManager("moc-mien-florist", db_path=db_file)
    recovered = mgr2.load_state("conv-verify")
    assert recovered.verified_info["phone"] == _RAW_PHONE
    assert recovered.verified_info["cccd"] == REDACTED_CCCD
    assert recovered.metadata["api_key"] == REDACTED_SECRET
    close_all_checkpointers()

    # Verify writes table has zero raw phones, OTPs, CCCDs, or API keys
    conn = sqlite3.connect(str(db_file))
    cursor = conn.cursor()
    cursor.execute("SELECT value FROM writes")
    write_blobs = [row[0].decode("utf-8", errors="ignore") for row in cursor.fetchall() if row[0]]
    conn.close()
    for secret in (_RAW_PHONE, _RAW_OTP, _RAW_CCCD, _RAW_API_KEY):
        for blob in write_blobs:
            assert secret not in blob
    assert scan_for_unmasked_sensitive_data(write_blobs) == []


def test_profile_store_and_endpoint_audit_logs_contain_zero_raw_phones(tmp_path, monkeypatch):
    """Acceptance Criterion 2 & 4: save_profile(), delete_profile(), and GET profile endpoint
    write zero raw phone numbers to {workspace_id}_profile_audit.jsonl and correlate deterministically.
    """
    audit_dir = tmp_path / "audit"
    monkeypatch.setenv("AUDIT_DIR", str(audit_dir))
    store = CustomerProfileStore(tmp_path / "profiles.db")
    ws = "moc-mien-florist"

    store.save_profile(
        CustomerProfile(
            workspace_id=ws,
            customer_id=_RAW_PHONE,
            full_name="Nguyễn Văn A",
            preferred_services=["Hoa hướng dương"],
        )
    )

    client = TestClient(app)
    app.dependency_overrides[get_profile_store] = lambda: store
    try:
        login_resp = client.post(
            "/api/v1/auth/login",
            json={"username_or_email": "staff_mocmien", "password": "password123"},  # pragma: allowlist secret
        )
        assert login_resp.status_code == 200
        token = login_resp.json()["token"]
        headers = {"Authorization": f"Bearer {token}", "X-Workspace-ID": ws}

        get_resp = client.get(f"/api/v1/workspaces/{ws}/customers/{_RAW_PHONE}/profile", headers=headers)
        assert get_resp.status_code == 200
    finally:
        app.dependency_overrides.pop(get_profile_store, None)

    store.delete_profile(
        ws,
        _RAW_PHONE,
        reason=f"customer_request from {_RAW_PHONE}",
        operator="customer",
    )
    # Also verify direct log_profile_audit_event with sensitive details
    log_profile_audit_event(
        workspace_id=ws,
        customer_id=_RAW_PHONE,
        event_type="CUSTOM_AUDIT",
        reason=f"OTP là {_RAW_OTP}",
        details={"note": f"CCCD {_RAW_CCCD}, key {_RAW_API_KEY}"},
    )
    store.close()

    audit_file = audit_dir / f"{ws}_profile_audit.jsonl"
    assert audit_file.exists()
    raw_content = audit_file.read_text(encoding="utf-8")
    for secret in (_RAW_PHONE, _RAW_OTP, _RAW_CCCD, _RAW_API_KEY):
        assert secret not in raw_content

    records = [json.loads(line) for line in raw_content.strip().splitlines() if line.strip()]
    event_types = {r["event_type"] for r in records}
    assert {"PROFILE_SAVED", "VIEW_PROFILE", "PROFILE_DELETED_BY_REQUEST", "CUSTOM_AUDIT"}.issubset(event_types)

    expected_pseudo = pseudonymize_audit_customer_id(_RAW_PHONE, workspace_id=ws)
    assert all(r["customer_id"] == expected_pseudo for r in records)
    assert scan_for_unmasked_sensitive_data(records) == []


def test_messenger_dlq_redacts_phone_otp_cccd_and_exception_secret():
    """Acceptance Criterion 3 & 4: Dead-lettering a Messenger job with Vietnamese phone, OTP, CCCD,
    and exception secret writes only canonical placeholders to messenger:jobs:dlq.
    """

    class _FakeDLQClient:
        def __init__(self) -> None:
            self.entries: list[tuple[str, dict[str, str]]] = []

        def xadd(self, name: str, fields: dict[str, str], **_kwargs: Any) -> str:
            self.entries.append((name, {str(k): str(v) for k, v in fields.items()}))
            return "1700000000000-1"

    fake_client = _FakeDLQClient()
    queue = MessengerJobQueue(command_client=fake_client, max_retries=1, block_ms=10)
    queue._command_client = fake_client
    raw_fields = {
        "job_type": "webhook_event",
        "workspace_id": "moc-mien-florist",
        "conversation_id": "conv-dlq-1",
        "page_id": "112233445566778",
        "psid": "7001002003004005",
        "kind": "text",
        "text": f"Chào shop, SĐT mình là {_RAW_PHONE}, mã OTP là {_RAW_OTP}, CCCD {_RAW_CCCD}",
        "mid": "mid-dlq-redact-1",
        "page_access_token": "EAAGm0PX4ZCpsSecretToken1234567890",  # pragma: allowlist secret
        "api_key": _RAW_API_KEY,
    }
    exc = RuntimeError(f"Upstream error using {_RAW_API_KEY} for phone {_RAW_PHONE} and OTP là {_RAW_OTP}")

    with patch("security.pii_mask.mask_text_comprehensive", side_effect=AssertionError("no remote PII-Tracer")):
        queue._dead_letter_raw("1700000000000-1", raw_fields, exc, attempts=3)

    assert len(fake_client.entries) == 1
    stream_name, dlq_fields = fake_client.entries[0]
    assert stream_name == queue.dlq_stream_key
    assert "page_access_token" not in dlq_fields
    assert dlq_fields["api_key"] == REDACTED_SECRET
    assert REDACTED_PHONE in dlq_fields["text"]
    assert REDACTED_OTP in dlq_fields["text"]
    assert REDACTED_CCCD in dlq_fields["text"]
    assert REDACTED_SECRET in dlq_fields["error_detail"]
    assert REDACTED_PHONE in dlq_fields["error_detail"]
    assert dlq_fields["error_type"] == "RuntimeError"
    assert dlq_fields["attempts"] == "3"

    serialized = json.dumps(dlq_fields, ensure_ascii=False)
    raw_fb_token = "EAAGm0PX4ZCpsSecretToken1234567890"  # pragma: allowlist secret
    for secret in (_RAW_PHONE, _RAW_OTP, _RAW_CCCD, _RAW_API_KEY, raw_fb_token):
        assert secret not in serialized
    assert scan_for_unmasked_sensitive_data(dlq_fields) == []
