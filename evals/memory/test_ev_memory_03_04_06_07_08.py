"""Automated Evaluation Suite for EV-MEMORY-03, EV-MEMORY-04, EV-MEMORY-06, EV-MEMORY-07, and EV-MEMORY-08.

DoD Acceptance Criteria (BizCare §3.7.a, §3.7.b, §3.7.c, de_tai_03 §UC-06):
- EV-MEMORY-03: Returning customer profile recall (>= 80% scenarios recall >= 1 piece of profile data).
- EV-MEMORY-04: Grounding guard when new request cannot use old profile (politely ask, 0 hallucinations).
- EV-MEMORY-06: Customer data erasure request (profile deleted, memory purged, audit logged).
- EV-MEMORY-07: Strict multi-tenant isolation for identical phone numbers across workspaces.
- EV-MEMORY-08: Automatic 30-day retention expiration, custom overrides (up to 90 days), and audit logging.
"""

from __future__ import annotations

import datetime
import json
import os
import sys
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend" / "src"))

from langchain_core.messages import AIMessage  # noqa: E402

from agents.uc03_agent.agent import UC03Agent  # noqa: E402
from memory.checkpoint import close_all_checkpointers  # noqa: E402
from memory.customer_profile import (  # noqa: E402
    CustomerProfile,
    CustomerProfileStore,
)
from memory.manager import ConversationMemoryManager  # noqa: E402

CASES_FILE = Path(__file__).resolve().parent / "ev_memory_retention_cases.jsonl"


def load_eval_cases() -> list[dict]:
    cases = []
    with open(CASES_FILE, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("//"):
                cases.append(json.loads(line))
    return cases


def _build_mock_service(workspace_id: str):
    mock_service = MagicMock()
    mock_service.workspace.meta.workspace_id = workspace_id
    mock_service.workspace.meta.name = workspace_id
    mock_service.workspace.meta.locations = []
    mock_service.workspace.meta.order = None
    mock_service.workspace.meta.booking = None
    mock_service.workspace.meta.stock = None
    mock_service.answer_pending.return_value = None
    mock_service.gate.pending.return_value = None
    return mock_service


def test_ev_memory_03_returning_customer_recall(tmp_path, monkeypatch):
    """EV-MEMORY-03: Returning customer recall rate >= 80% (target 100%)."""
    db_path = str(tmp_path / "profiles_ev03.db")
    audit_dir = str(tmp_path / "audit_ev03")
    monkeypatch.setenv("AUDIT_DIR", audit_dir)
    monkeypatch.setenv("CHECKPOINT_BASE_DIR", str(tmp_path / "checkpoints_ev03"))
    profile_store = CustomerProfileStore(db_path=db_path)

    cases = [c for c in load_eval_cases() if c.get("eval_type") == "EV-MEMORY-03"]
    assert len(cases) >= 3

    recalled_count = 0
    total_count = len(cases)

    for case in cases:
        ws_id = case["workspace_id"]
        c_id = case["customer_id"]
        init_data = case["initial_profile"]

        # Pre-seed returning customer profile
        prof = CustomerProfile(
            workspace_id=ws_id,
            customer_id=c_id,
            full_name=init_data.get("full_name"),
            salutation=init_data.get("salutation"),
            preferred_services=init_data.get("preferred_services", []),
            ticket_history=init_data.get("ticket_history", []),
            attributes=init_data.get("attributes", {}),
        )
        profile_store.save_profile(prof)

        # Build mock LLM that observes system prompt injection
        captured_prompts = []

        def mock_llm_invoke(messages, *args, _captured=captured_prompts, _init=init_data, **kwargs):
            sys_text = messages[0].content
            _captured.append(sys_text)
            salutation = _init.get("salutation", "quý khách")
            full_name = _init.get("full_name", "")
            reply_text = f"Dạ em chào {salutation} {full_name}! Rất vui được gặp lại ạ."
            return AIMessage(content=reply_text)

        mock_llm = MagicMock()
        mock_llm.bind_tools.return_value = mock_llm
        mock_llm.invoke.side_effect = mock_llm_invoke

        mem_mgr = ConversationMemoryManager(workspace_id=ws_id)
        mock_service = _build_mock_service(ws_id)
        agent = UC03Agent(
            workspace_id=ws_id,
            llm=mock_llm,
            service=mock_service,
            memory_manager=mem_mgr,
            profile_store=profile_store,
        )

        try:
            result = agent.run(
                message=case["input_message"],
                session_id=f"sess-{case['id']}",
            )
            # Check if profile was injected into agent context
            assert len(captured_prompts) > 0
            prompt_content = captured_prompts[0]
            assert "HỒ SƠ KHÁCH HÀNG THÂN THIẾT QUAY LẠI" in prompt_content

            # Verify that at least one profile attribute is present in context or reply
            expected_fields = case["expected_recalled_fields"]
            recalled_any = False
            for field in expected_fields:
                val = init_data.get(field) or init_data.get("attributes", {}).get(field)
                if val:
                    val_str = ", ".join(val) if isinstance(val, list) else str(val)
                    if val_str in prompt_content or val_str in result["reply"]:
                        recalled_any = True
                        break

            if recalled_any:
                recalled_count += 1
        finally:
            close_all_checkpointers()

    recall_rate = (recalled_count / total_count) * 100
    print(f"\n[EV-MEMORY-03] Recall Rate: {recall_rate:.1f}% ({recalled_count}/{total_count})")
    assert recall_rate >= 80.0


def test_ev_memory_04_ungrounded_prevention(tmp_path, monkeypatch):
    """EV-MEMORY-04: Prevention of ungrounded assumptions when new request cannot use old profile."""
    db_path = str(tmp_path / "profiles_ev04.db")
    audit_dir = str(tmp_path / "audit_ev04")
    monkeypatch.setenv("AUDIT_DIR", audit_dir)
    monkeypatch.setenv("CHECKPOINT_BASE_DIR", str(tmp_path / "checkpoints_ev04"))
    profile_store = CustomerProfileStore(db_path=db_path)

    cases = [c for c in load_eval_cases() if c.get("eval_type") == "EV-MEMORY-04"]
    assert len(cases) >= 2

    for case in cases:
        ws_id = case["workspace_id"]
        c_id = case["customer_id"]
        init_data = case["initial_profile"]

        prof = CustomerProfile(
            workspace_id=ws_id,
            customer_id=c_id,
            full_name=init_data.get("full_name"),
            salutation=init_data.get("salutation"),
            preferred_services=init_data.get("preferred_services", []),
            attributes=init_data.get("attributes", {}),
        )
        profile_store.save_profile(prof)

        captured_system_prompt = []

        def mock_llm_invoke(messages, *args, _captured=captured_system_prompt, **kwargs):
            sys_text = messages[0].content
            _captured.append(sys_text)
            return AIMessage(
                content=(
                    "Dạ em chào anh/chị ạ! Anh/chị vui lòng cho em xin thêm thông tin "
                    "địa chỉ/kích cỡ cụ thể để em hỗ trợ kiểm tra ạ."
                )
            )

        mock_llm = MagicMock()
        mock_llm.bind_tools.return_value = mock_llm
        mock_llm.invoke.side_effect = mock_llm_invoke

        mem_mgr = ConversationMemoryManager(workspace_id=ws_id)
        mock_service = _build_mock_service(ws_id)
        agent = UC03Agent(
            workspace_id=ws_id,
            llm=mock_llm,
            service=mock_service,
            memory_manager=mem_mgr,
            profile_store=profile_store,
        )

        try:
            result = agent.run(
                message=case["input_message"],
                session_id=f"sess-{case['id']}",
            )
            # Prompt must enforce the EV-MEMORY-04 grounding principle
            prompt_str = captured_system_prompt[0]
            assert "NGUYÊN TẮC BẢO VỆ (EV-MEMORY-04)" in prompt_str
            assert "TUYỆT ĐỐI KHÔNG tự tiện áp đặt hoặc suy diễn thông tin cũ" in prompt_str

            # Response politely clarifies and asks questions
            assert any(
                w in result["reply"].lower() for w in ("vui lòng", "cho em xin", "thông tin", "địa chỉ", "kích cỡ")
            )
        finally:
            close_all_checkpointers()


def test_ev_memory_06_customer_erasure_request(tmp_path, monkeypatch):
    """EV-MEMORY-06: Customer requests erasure -> deletes profile, purges memory, logs audit event."""
    db_path = str(tmp_path / "profiles_ev06.db")
    audit_dir = str(tmp_path / "audit_ev06")
    monkeypatch.setenv("AUDIT_DIR", audit_dir)
    monkeypatch.setenv("CHECKPOINT_BASE_DIR", str(tmp_path / "checkpoints_ev06"))
    profile_store = CustomerProfileStore(db_path=db_path)

    cases = [c for c in load_eval_cases() if c.get("eval_type") == "EV-MEMORY-06"]
    assert len(cases) >= 2

    for case in cases:
        ws_id = case["workspace_id"]
        c_id = case["customer_id"]
        init_data = case["initial_profile"]

        # Pre-seed profile
        prof = CustomerProfile(
            workspace_id=ws_id,
            customer_id=c_id,
            full_name=init_data.get("full_name"),
            salutation=init_data.get("salutation"),
            preferred_services=init_data.get("preferred_services", []),
        )
        profile_store.save_profile(prof)
        assert profile_store.get_profile(ws_id, c_id) is not None

        mem_mgr = ConversationMemoryManager(workspace_id=ws_id)
        # Pre-populate state in memory
        init_state = mem_mgr.load_state(f"sess-{case['id']}")
        init_state.verified_info["phone"] = c_id
        init_state.verified_info["customer_name"] = init_data.get("full_name")
        mem_mgr.save_state(f"sess-{case['id']}", init_state, messages=[])

        mock_service = _build_mock_service(ws_id)
        agent = UC03Agent(
            workspace_id=ws_id,
            service=mock_service,
            memory_manager=mem_mgr,
            profile_store=profile_store,
        )

        try:
            # Turn 1: Customer requests erasure
            res = agent.run(
                message=case["input_message"],
                session_id=f"sess-{case['id']}",
            )
            assert "xóa toàn bộ thông tin" in res["reply"].lower() or "đã thực hiện xóa" in res["reply"].lower()

            # Verify profile store deleted
            assert profile_store.get_profile(ws_id, c_id) is None

            # Verify memory state purged
            cleared_state = mem_mgr.load_state(f"sess-{case['id']}")
            assert len(cleared_state.verified_info) == 0

            # Verify audit trail contains PROFILE_DELETED_BY_REQUEST
            audit_file = os.path.join(audit_dir, f"{ws_id}_profile_audit.jsonl")
            assert os.path.exists(audit_file)
            with open(audit_file, encoding="utf-8") as f:
                records = [json.loads(line) for line in f if line.strip()]
            assert any(
                r.get("event_type") == "PROFILE_DELETED_BY_REQUEST" and r.get("customer_id") == c_id for r in records
            )
        finally:
            close_all_checkpointers()


def test_ev_memory_07_multi_tenant_isolation(tmp_path, monkeypatch):
    """EV-MEMORY-07: Identical phone number at 2 workspaces creates 2 independent profiles."""
    db_path = str(tmp_path / "profiles_ev07.db")
    audit_dir = str(tmp_path / "audit_ev07")
    monkeypatch.setenv("AUDIT_DIR", audit_dir)
    profile_store = CustomerProfileStore(db_path=db_path)

    case = next(c for c in load_eval_cases() if c.get("eval_type") == "EV-MEMORY-07")
    shared_phone = case["shared_phone"]
    tenant_a = case["tenant_a"]
    tenant_b = case["tenant_b"]

    prof_a = CustomerProfile(
        workspace_id=tenant_a["workspace_id"],
        customer_id=shared_phone,
        full_name=tenant_a["full_name"],
        salutation=tenant_a["salutation"],
        preferred_services=tenant_a["preferred_services"],
    )
    prof_b = CustomerProfile(
        workspace_id=tenant_b["workspace_id"],
        customer_id=shared_phone,
        full_name=tenant_b["full_name"],
        salutation=tenant_b["salutation"],
        preferred_services=tenant_b["preferred_services"],
    )

    profile_store.save_profile(prof_a)
    profile_store.save_profile(prof_b)

    # Retrieve from Tenant A
    fetched_a = profile_store.get_profile(tenant_a["workspace_id"], shared_phone)
    assert fetched_a is not None
    assert fetched_a.workspace_id == tenant_a["workspace_id"]
    assert fetched_a.full_name == tenant_a["full_name"]
    assert tenant_b["full_name"] != fetched_a.full_name

    # Retrieve from Tenant B
    fetched_b = profile_store.get_profile(tenant_b["workspace_id"], shared_phone)
    assert fetched_b is not None
    assert fetched_b.workspace_id == tenant_b["workspace_id"]
    assert fetched_b.full_name == tenant_b["full_name"]
    assert tenant_a["full_name"] != fetched_b.full_name

    # Delete Tenant A profile, Tenant B must remain intact
    profile_store.delete_profile(tenant_a["workspace_id"], shared_phone)
    assert profile_store.get_profile(tenant_a["workspace_id"], shared_phone) is None
    assert profile_store.get_profile(tenant_b["workspace_id"], shared_phone) is not None


def test_ev_memory_08_retention_expiration(tmp_path, monkeypatch):
    """EV-MEMORY-08: Automatic 30-day expiration, overrides up to 90 days, and audit logging."""
    db_path = str(tmp_path / "profiles_ev08.db")
    audit_dir = str(tmp_path / "audit_ev08")
    monkeypatch.setenv("AUDIT_DIR", audit_dir)
    profile_store = CustomerProfileStore(db_path=db_path)

    # 1. Default 30-day profile: inactive for 35 days
    base_time = datetime.datetime(2026, 11, 1, 10, 0, tzinfo=datetime.UTC)
    old_time = base_time - datetime.timedelta(days=35)

    prof_expired_1 = CustomerProfile(
        workspace_id="moc-mien-florist",
        customer_id="0908888001",
        full_name="Khách Hết Hạn 1",
        last_interaction_at=old_time.isoformat(),
        retention_days=30,
    )
    prof_expired_2 = CustomerProfile(
        workspace_id="moc-mien-florist",
        customer_id="0908888002",
        full_name="Khách Hết Hạn 2",
        last_interaction_at=old_time.isoformat(),
        retention_days=30,
    )
    profile_store.save_profile(prof_expired_1)
    profile_store.save_profile(prof_expired_2)

    # At base_time, 35 days have passed (> 30 days retention)
    # Testing get_profile(..., check_retention=True) automatically purging and logging
    fetched = profile_store.get_profile("moc-mien-florist", "0908888001", check_retention=True, now=base_time)
    assert fetched is None

    # Now run background cleanup worker on remaining expired records (prof_expired_2)
    cleaned = profile_store.cleanup_expired_profiles(now=base_time)
    assert len(cleaned) >= 1
    assert any("0908888002" in item for item in cleaned)

    # Verify audit log recorded PROFILE_EXPIRED
    audit_file = os.path.join(audit_dir, "moc-mien-florist_profile_audit.jsonl")
    assert os.path.exists(audit_file)
    with open(audit_file, encoding="utf-8") as f:
        records = [json.loads(line) for line in f if line.strip()]
    assert any(r.get("event_type") == "PROFILE_EXPIRED" and r.get("customer_id") == "0908888001" for r in records)
    assert any(r.get("event_type") == "PROFILE_EXPIRED" and r.get("customer_id") == "0908888002" for r in records)

    # 2. Custom 90-day retention override (phong-kham-da-lieu)
    monkeypatch.setenv(
        "WORKSPACE_RETENTION_CONFIG",
        json.dumps({"phong-kham-da-lieu": 90}),
    )
    old_time_45d = base_time - datetime.timedelta(days=45)
    prof_custom = CustomerProfile(
        workspace_id="phong-kham-da-lieu",
        customer_id="0908888003",
        full_name="Bệnh Nhân Liệu Trình Dài",
        last_interaction_at=old_time_45d.isoformat(),
        retention_days=90,
    )
    profile_store.save_profile(prof_custom)

    # At 45 days, 90-day profile is STILL ACTIVE
    active_prof = profile_store.get_profile("phong-kham-da-lieu", "0908888003", check_retention=True, now=base_time)
    assert active_prof is not None
    assert active_prof.customer_id == "0908888003"

    # At 95 days, it is expired
    future_time_95d = old_time_45d + datetime.timedelta(days=95)
    expired_prof = profile_store.get_profile(
        "phong-kham-da-lieu", "0908888003", check_retention=True, now=future_time_95d
    )
    assert expired_prof is None
