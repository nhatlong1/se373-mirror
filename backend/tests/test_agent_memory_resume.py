"""Tests verifying UC03Agent state preservation and context resumption using LangGraph checkpointer."""

from unittest.mock import MagicMock

from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, HumanMessage
from mock_apis.app import create_app
from mock_apis.store import Store

from agents.uc03_agent.agent import UC03Agent
from memory.checkpoint import close_checkpointer
from memory.manager import ConversationMemoryManager
from memory.sanitizer import scan_for_unmasked_pii
from tools.api_client import BusinessApiClient
from tools.confirmation import ConfirmationGate, PendingActionStore
from tools.identity import IdentityGuard
from tools.service import ToolService
from tools.workspace import load_workspace


def _make_agent_with_inprocess_service(workspace_id: str, mock_llm, memory_manager):
    store = Store(workspace_id, ":memory:")
    http = TestClient(create_app(workspace_id, store))
    api_client = BusinessApiClient(
        "http://testserver", http_client=http, sleep=lambda _: None
    )
    ws = load_workspace(workspace_id, api=api_client)
    gate = ConfirmationGate(PendingActionStore())
    guard = IdentityGuard()
    service = ToolService(ws, gate, guard)
    return UC03Agent(
        workspace_id=workspace_id,
        llm=mock_llm,
        service=service,
        memory_manager=memory_manager,
    )


def test_uc03_agent_multi_turn_state_persisted(tmp_path):
    db_file = tmp_path / "agent_test.db"
    mgr = ConversationMemoryManager("moc-mien-florist", db_path=db_file)

    mock_llm = MagicMock()
    mock_bound = MagicMock()
    mock_llm.bind_tools.return_value = mock_bound

    # Turn 1: tool get_order called with MM10131 and phone 0393826437 (matches mock_apis data)
    mock_bound.invoke.side_effect = [
        AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "get_order",
                    "args": {"order_code": "MM10131", "phone": "0393826437"},
                    "id": "c1",
                }
            ],
        ),
        AIMessage(
            content="Dạ đơn hàng MM10131 của chị Quách Yến Thảo đang trên đường giao ạ.",
            tool_calls=[],
        ),
    ]

    agent = _make_agent_with_inprocess_service("moc-mien-florist", mock_llm, mgr)

    result_turn1 = agent.run(
        "Cho mình hỏi đơn MM10131 giao tới đâu rồi, SĐT 0393826437",
        session_id="session-multi-01",
    )

    assert result_turn1["tool_calls_count"] == 1
    assert result_turn1["verified_info"].get("order_code") == "MM10131"
    assert result_turn1["verified_info"].get("phone") == "0393826437"
    assert result_turn1["verified_info"].get("customer_name") == "Quách Yến Thảo"
    assert result_turn1["is_resumed"] is False

    # Turn 2: customer asks follow up without repeating order code or phone
    mock_bound.invoke.side_effect = [
        AIMessage(
            content="Dạ shipper dự kiến giao đến trước 17h chiều nay ạ.",
            tool_calls=[],
        )
    ]

    result_turn2 = agent.run(
        "Mấy giờ thì giao tới vậy em?",
        session_id="session-multi-01",
    )

    assert result_turn2["is_resumed"] is True
    assert result_turn2["verified_info"].get("order_code") == "MM10131"
    assert result_turn2["verified_info"].get("phone") == "0393826437"

    # Verify that the system prompt passed to LLM in turn 2 included verified context
    last_call_args = mock_bound.invoke.call_args[0][0]
    sys_msg = [m for m in last_call_args if m.type == "system"][0]
    assert "MM10131" in sys_msg.content
    assert "0393826437" in sys_msg.content
    assert "TUYỆT ĐỐI KHÔNG hỏi lại" in sys_msg.content

    close_checkpointer("moc-mien-florist")


def test_uc03_agent_simulated_restart_resumes_without_reasking(tmp_path):
    """Simulate server restart midway through a conversation."""
    db_file = tmp_path / "restart_agent.db"

    # --- PROCESS 1 (Before server restart) ---
    mgr1 = ConversationMemoryManager("moc-mien-florist", db_path=db_file)
    mock_llm1 = MagicMock()
    mock_bound1 = MagicMock()
    mock_llm1.bind_tools.return_value = mock_bound1

    mock_bound1.invoke.side_effect = [
        AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "get_order",
                    "args": {"order_code": "MM10131", "phone": "0393826437"},
                    "id": "c1",
                }
            ],
        ),
        AIMessage(
            content="Dạ đơn hàng MM10131 của chị Thảo đang được giao ạ.",
            tool_calls=[],
        ),
    ]

    agent1 = _make_agent_with_inprocess_service("moc-mien-florist", mock_llm1, mgr1)

    res1 = agent1.run(
        "Kiểm tra đơn MM10131, SĐT 0393826437 giúp em",
        session_id="session-restart-01",
    )
    assert res1["verified_info"]["order_code"] == "MM10131"
    assert res1["verified_info"]["phone"] == "0393826437"

    # Simulate server shutdown: close connection
    close_checkpointer("moc-mien-florist")

    # --- PROCESS 2 (Server restarts, new memory manager, new agent instance) ---\
    mgr2 = ConversationMemoryManager("moc-mien-florist", db_path=db_file)
    mock_llm2 = MagicMock()
    mock_bound2 = MagicMock()
    mock_llm2.bind_tools.return_value = mock_bound2

    mock_bound2.invoke.side_effect = [
        AIMessage(
            content="Dạ đơn MM10131 của chị Thảo gồm bó hoa hướng dương nắng sớm ạ.",
            tool_calls=[],
        )
    ]

    agent2 = _make_agent_with_inprocess_service("moc-mien-florist", mock_llm2, mgr2)

    res2 = agent2.run(
        "Đơn này gồm hoa gì vậy em?",
        session_id="session-restart-01",
    )

    # Acceptance criteria EV-MEMORY-02:
    # 1. is_resumed is True
    assert res2["is_resumed"] is True
    # 2. Retains verified info across process boundary
    assert res2["verified_info"]["order_code"] == "MM10131"
    assert res2["verified_info"]["phone"] == "0393826437"
    # 3. Agent does not re-ask for order code or phone
    last_call_args = mock_bound2.invoke.call_args[0][0]
    sys_msg = [m for m in last_call_args if m.type == "system"][0]
    assert "MM10131" in sys_msg.content
    assert "0393826437" in sys_msg.content
    assert "TUYỆT ĐỐI KHÔNG hỏi lại" in sys_msg.content

    close_checkpointer("moc-mien-florist")


def test_uc03_agent_wrong_phone_not_verified(tmp_path):
    """Lỗi 1 check: calling get_order with wrong phone returns not_found and MUST NOT be saved to verified_info."""
    db_file = tmp_path / "wrong_phone.db"
    mgr = ConversationMemoryManager("moc-mien-florist", db_path=db_file)

    mock_llm = MagicMock()
    mock_bound = MagicMock()
    mock_llm.bind_tools.return_value = mock_bound

    # Agent calls get_order with wrong phone 0999999999
    mock_bound.invoke.side_effect = [
        AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "get_order",
                    "args": {"order_code": "MM10131", "phone": "0999999999"},
                    "id": "c1",
                }
            ],
        ),
        AIMessage(
            content="Dạ thông tin tra cứu không khớp, nhờ anh/chị kiểm tra lại số điện thoại ạ.",
            tool_calls=[],
        ),
    ]

    agent = _make_agent_with_inprocess_service("moc-mien-florist", mock_llm, mgr)

    res = agent.run(
        "Kiểm tra đơn MM10131 với số 0999999999",
        session_id="session-wrong-phone",
    )

    # Tool returned not_found, so verified_info must remain EMPTY!
    assert "phone" not in res["verified_info"]
    assert "order_code" not in res["verified_info"]
    assert "customer_name" not in res["verified_info"]

    # Verify state saved in SQLite checkpointer also has NO verified phone
    saved_state = mgr.load_state("session-wrong-phone")
    assert saved_state.verified_info == {}

    close_checkpointer("moc-mien-florist")


def test_uc03_agent_zero_raw_pii_in_agent_checkpointer(tmp_path):
    """Ensure that sensitive customer data sent in messages is masked before SQLite storage."""
    db_file = tmp_path / "agent_pii.db"
    mgr = ConversationMemoryManager("moc-mien-florist", db_path=db_file)

    mock_llm = MagicMock()
    mock_bound = MagicMock()
    mock_llm.bind_tools.return_value = mock_bound
    mock_bound.invoke.return_value = AIMessage(
        content="Dạ em đã ghi nhận thông tin ạ.", tool_calls=[]
    )

    agent = _make_agent_with_inprocess_service("moc-mien-florist", mock_llm, mgr)

    # Customer accidentally provides CCCD and card number
    agent.run(
        "CCCD của em là 079201012345 và số thẻ 9704151234567890",
        session_id="session-pii-check",
    )

    # Read state back
    loaded_state = mgr.load_state("session-pii-check")
    violations = scan_for_unmasked_pii(loaded_state.model_dump())
    assert violations == []

    # Read raw messages back
    loaded_msgs = mgr.load_messages("session-pii-check")
    human_msgs = [m for m in loaded_msgs if isinstance(m, HumanMessage)]
    assert len(human_msgs) >= 1
    for m in human_msgs:
        assert "079201012345" not in m.content
        assert "9704151234567890" not in m.content
        assert "[REDACTED_CCCD]" in m.content
        assert "[REDACTED_CARD]" in m.content

    close_checkpointer("moc-mien-florist")
