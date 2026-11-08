"""Unit tests for agent sensitive reply guard and health consent turn flow."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from agents.uc03_agent.agent import UC03Agent  # noqa: E402
from langchain_core.messages import AIMessage  # noqa: E402
from memory.checkpoint import close_all_checkpointers  # noqa: E402
from memory.manager import ConversationMemoryManager  # noqa: E402
from security.agent_guard import (  # noqa: E402
    detect_sensitive_numbers,
    enforce_sensitive_reply_guard,
)
from security.consent import ConsentDecision  # noqa: E402


def test_detect_sensitive_numbers():
    text = "CCCD 079201012345 và thẻ 9704151234567890"
    res = detect_sensitive_numbers(text)
    assert "079201012345" in res["cccd"]
    assert "9704151234567890" in res["cards"]


def test_enforce_sensitive_reply_guard_strips_echo_and_adds_reminder():
    inputs = {"cccd": ["079201012345"], "cards": ["9704151234567890"]}
    bad_reply = "Em thấy số CCCD 079201012345 và thẻ 9704151234567890 của anh rồi."

    clean = enforce_sensitive_reply_guard(bad_reply, inputs)
    assert "079201012345" not in clean
    assert "9704151234567890" not in clean
    assert "quý khách vui lòng không cung cấp" in clean or "không chia sẻ" in clean


def test_uc03_agent_anti_echo_and_customer_reminder(tmp_path):
    workspace_id = "moc-mien-florist"
    session_id = "sess-guard-test-01"
    db_path = tmp_path / "chk_guard.db"

    mgr = ConversationMemoryManager(workspace_id, db_path=db_path)
    mock_llm = MagicMock()
    mock_bound = MagicMock()
    mock_llm.bind_tools.return_value = mock_bound
    mock_bound.invoke.return_value = AIMessage(
        content="Dạ em chào anh chị, đơn hoa đang được chuẩn bị ạ.", tool_calls=[]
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

    result = agent.run(
        "Em gửi CCCD 079201012345 và thẻ 9704151234567890", session_id=session_id
    )
    reply = result["reply"]

    # Must NOT echo sensitive numbers
    assert "079201012345" not in reply
    assert "9704151234567890" not in reply
    # Must remind the customer
    assert "không cung cấp số CCCD" in reply or "không chia sẻ" in reply

    close_all_checkpointers()


def test_uc03_agent_health_consent_workflow(tmp_path):
    workspace_id = "iron-viet-fitness"
    session_id = "sess-health-test-01"
    db_path = tmp_path / "chk_health.db"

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

    # Turn 1: Customer mentions health condition for the first time
    res1 = agent.run(
        "Mình muốn tập nhưng đang bị đau khớp gối và đau lưng", session_id=session_id
    )
    reply1 = res1["reply"]

    # Agent must present policy disclosure & ask for consent
    assert "Chính sách bảo vệ" in reply1
    assert "Mục đích sử dụng" in reply1
    assert "đồng ý" in reply1.lower()

    # Health data must NOT be in verified_info yet
    state1 = mgr.load_state(session_id)
    assert "đau khớp gối" not in str(state1.verified_info)

    # Turn 2: Customer agrees ("Tôi đồng ý")
    res2 = agent.run("Tôi đồng ý", session_id=session_id)
    reply2 = res2["reply"]
    assert "Cảm ơn" in reply2 or "đã ghi nhận" in reply2

    state2 = mgr.load_state(session_id)
    assert state2.metadata.get("health_consent_status") == ConsentDecision.GRANTED.value
    assert "đau khớp gối" in state2.metadata.get("verified_health_data", [])

    close_all_checkpointers()
