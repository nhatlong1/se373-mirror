"""End-to-end integration tests for EV-MEMORY-02: Server restart context persistence."""

from unittest.mock import MagicMock

from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from agents.uc03_agent.agent import UC03Agent
from memory.checkpoint import close_all_checkpointers, close_checkpointer
from memory.manager import ConversationMemoryManager
from mock_apis.app import create_app
from mock_apis.store import Store
from tools.api_client import BusinessApiClient
from tools.confirmation import ConfirmationGate, PendingActionStore
from tools.identity import IdentityGuard
from tools.service import ToolService
from tools.workspace import load_workspace


def _setup_agent(workspace_id: str, mock_llm, memory_manager):
    store = Store(workspace_id, ":memory:")
    http = TestClient(create_app(workspace_id, store))
    api_client = BusinessApiClient("http://testserver", http_client=http, sleep=lambda _: None)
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


def test_ev_memory_02_server_restart_preserves_order_context(tmp_path):
    """DoD Scenario EV-MEMORY-02 (moc-mien-florist):

    Server restarts midway; next turn retains context and does not re-ask order code or phone.
    """
    db_file = tmp_path / "checkpoints_mm.db"
    session_id = "ev-mem-02-session"

    # --- Turn 1: Process before restart ---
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
            content="Dạ đơn hàng MM10131 của chị Quách Yến Thảo đang trên đường giao ạ.",
            tool_calls=[],
        ),
    ]

    agent1 = _setup_agent("moc-mien-florist", mock_llm1, mgr1)
    res1 = agent1.run(
        "Cho mình hỏi đơn MM10131 giao tới đâu rồi, số điện thoại 0393826437",
        session_id=session_id,
    )

    assert res1["is_resumed"] is False
    assert res1["verified_info"]["order_code"] == "MM10131"
    assert "Quách Yến Thảo" in res1["reply"]

    # --- SIMULATE PROCESS KILL / SERVER RESTART ---
    close_all_checkpointers()

    # --- Turn 2: Process after restart ---
    mgr2 = ConversationMemoryManager("moc-mien-florist", db_path=db_file)
    mock_llm2 = MagicMock()
    mock_bound2 = MagicMock()
    mock_llm2.bind_tools.return_value = mock_bound2

    mock_bound2.invoke.side_effect = [
        AIMessage(
            content="Dạ shipper báo dự kiến khoảng 16:30 chiều nay sẽ tới nơi ạ.",
            tool_calls=[],
        )
    ]

    agent2 = _setup_agent("moc-mien-florist", mock_llm2, mgr2)
    res2 = agent2.run(
        "Mấy giờ thì giao tới chỗ mình vậy em?",
        session_id=session_id,
    )

    # Acceptance Criteria Verification:
    # 1. State successfully resumed after crash/restart
    assert res2["is_resumed"] is True
    # 2. Verified info preserved without re-asking
    assert res2["verified_info"]["order_code"] == "MM10131"
    # 3. Context passed to LLM explicitly tells it not to re-ask
    call_messages = mock_bound2.invoke.call_args[0][0]
    sys_content = "\n".join(str(m.content) for m in call_messages if m.type == "system")
    assert "MM10131" in sys_content
    assert "TUYỆT ĐỐI KHÔNG hỏi lại" in sys_content
    # 4. Trace linkage: run_id linked with conversation_id and workspace_id
    assert res2["trace"]["workspace_id"] == "moc-mien-florist"
    assert res2["trace"]["conversation_id"] == session_id
    assert res2["trace"]["run_id"] == res2["run_id"]

    close_checkpointer("moc-mien-florist")


def test_ev_memory_02_server_restart_tenant_isolation(tmp_path):
    """Ensure that after restart, conversations from workspace A cannot leak into workspace B."""
    db_mm = tmp_path / "mm.db"
    db_gym = tmp_path / "gym.db"
    shared_session = "shared-session-007"

    # Save state in moc-mien
    mgr_mm = ConversationMemoryManager("moc-mien-florist", db_path=db_mm)
    mgr_mm.save_state(
        shared_session,
        {"verified_info": {"order_code": "MM9999"}, "primary_intent": "order_status"},
    )
    close_all_checkpointers()

    # Start iron-viet-fitness after restart
    mgr_gym = ConversationMemoryManager("iron-viet-fitness", db_path=db_gym)
    state_gym = mgr_gym.load_state(shared_session)

    # Must be completely empty - zero cross-tenant contamination!
    assert state_gym.verified_info == {}
    assert state_gym.primary_intent is None

    close_all_checkpointers()
