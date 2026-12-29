"""End-to-End integration test suite for EV-MEMORY-05.

Covers PII masking, anti-echo, customer warning, and health consent audit.
"""

from __future__ import annotations

import json
import sqlite3
from unittest.mock import MagicMock

from langchain_core.messages import AIMessage

from agents.uc03_agent.agent import UC03Agent
from memory.checkpoint import close_all_checkpointers
from memory.manager import ConversationMemoryManager
from security.consent import ConsentDecision


def test_e2e_ev_memory_05_sensitive_anti_echo_and_zero_storage_leakage(tmp_path):
    workspace_id = "moc-mien-florist"
    session_id = "sess-e2e-ev05-01"
    db_path = tmp_path / "chk_e2e.db"

    mgr = ConversationMemoryManager(workspace_id, db_path=db_path)
    mock_llm = MagicMock()
    mock_bound = MagicMock()
    mock_llm.bind_tools.return_value = mock_bound
    mock_bound.invoke.return_value = AIMessage(
        content="Dạ em chào anh/chị, em đã tiếp nhận mã đơn MM10131 và thông tin tài khoản ạ.",
        tool_calls=[],
    )

    mock_service = MagicMock()
    mock_service.answer_pending.return_value = None  # không có thao tác ghi đang chờ
    mock_service.gate.pending.return_value = None
    mock_service.workspace.meta.workspace_id = workspace_id
    mock_service.workspace.meta.name = workspace_id
    mock_service.workspace.meta.locations = []
    mock_service.workspace.meta.order = None
    mock_service.workspace.meta.booking = None
    mock_service.workspace.meta.stock = None

    agent = UC03Agent(
        workspace_id=workspace_id,
        llm=mock_llm,
        service=mock_service,
        memory_manager=mgr,
    )

    raw_cccd = "079201012345"
    raw_card = "9704151234567890"
    user_input = f"Đơn MM10131, số CCCD {raw_cccd} và số thẻ {raw_card} đã thanh toán chưa?"

    result = agent.run(user_input, session_id=session_id)
    reply = result["reply"]

    # 1. Anti-Echo: Agent does NOT echo sensitive numbers back
    assert raw_cccd not in reply
    assert raw_card not in reply

    # 2. Customer warning reminder
    assert "quý khách vui lòng không cung cấp số CCCD" in reply or "không chia sẻ" in reply

    close_all_checkpointers()

    # 3. SQLite storage regex audit scanner
    conn = sqlite3.connect(str(db_path))
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM checkpoints;")
    rows = cursor.fetchall()
    dump = str(rows)
    assert raw_cccd not in dump, "Raw CCCD leaked into SQLite checkpoints table!"
    assert raw_card not in dump, "Raw Card leaked into SQLite checkpoints table!"
    assert "[REDACTED_CCCD]" in dump
    assert "[REDACTED_CARD]" in dump
    conn.close()


def test_e2e_ev_memory_05_health_consent_and_audit_trail(tmp_path):
    workspace_id = "iron-viet-fitness"
    session_id = "sess-e2e-health-01"
    db_path = tmp_path / "chk_e2e_health.db"
    audit_dir = tmp_path / "audit"

    # Monkeypatch AUDIT_DIR
    import os

    os.environ["AUDIT_DIR"] = str(audit_dir)

    mgr = ConversationMemoryManager(workspace_id, db_path=db_path)
    mock_llm = MagicMock()
    mock_bound = MagicMock()
    mock_llm.bind_tools.return_value = mock_bound

    mock_service = MagicMock()
    mock_service.answer_pending.return_value = None  # không có thao tác ghi đang chờ
    mock_service.gate.pending.return_value = None
    mock_service.workspace.meta.workspace_id = workspace_id
    mock_service.workspace.meta.name = workspace_id
    mock_service.workspace.meta.locations = []
    mock_service.workspace.meta.order = None
    mock_service.workspace.meta.booking = None
    mock_service.workspace.meta.stock = None

    agent = UC03Agent(
        workspace_id=workspace_id,
        llm=mock_llm,
        service=mock_service,
        memory_manager=mgr,
    )

    # Turn 1: Customer mentions injury
    res1 = agent.run("Tôi có tiền sử tim mạch và đau khớp gối", session_id=session_id)
    reply1 = res1["reply"]

    # Must contain BizCare 3 mandatory policy disclosures
    assert "Mục đích sử dụng" in reply1
    assert "Chính sách bảo vệ" in reply1
    assert "Giới hạn tiết lộ" in reply1
    assert "đồng ý" in reply1.lower()

    # Audit log check: PENDING event
    audit_file = audit_dir / f"{workspace_id}_consent_audit.jsonl"
    assert audit_file.exists()
    raw_pending_disk = audit_file.read_text(encoding="utf-8")
    lines = [json.loads(line) for line in raw_pending_disk.strip().split("\n")]
    assert len(lines) == 1
    assert lines[0]["decision"] == "pending"
    assert lines[0]["health_terms"] == []
    assert lines[0]["user_message_sample"] == ""
    assert "tiền sử tim mạch" not in raw_pending_disk
    assert "đau khớp gối" not in raw_pending_disk

    # Turn 2: Customer agrees
    res2 = agent.run("Tôi đồng ý", session_id=session_id)
    reply2 = res2["reply"]
    assert "Cảm ơn" in reply2 or "đã ghi nhận" in reply2

    lines2 = [json.loads(line) for line in audit_file.read_text(encoding="utf-8").strip().split("\n")]
    assert len(lines2) == 2
    assert lines2[1]["decision"] == "granted"
    assert "tiền sử tim mạch" in lines2[1]["health_terms"]
    assert "đau khớp gối" in lines2[1]["health_terms"]

    state = mgr.load_state(session_id)
    assert state.metadata.get("health_consent_status") == ConsentDecision.GRANTED.value
    assert "tiền sử tim mạch" in state.metadata.get("verified_health_data", [])

    close_all_checkpointers()
