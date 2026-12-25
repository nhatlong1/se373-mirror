"""Unit and agent loop tests for UC03Agent."""

from unittest.mock import MagicMock

from langchain_core.messages import AIMessage

from agents.uc03_agent.agent import UC03Agent
from agents.uc03_agent.prompt import build_uc03_system_prompt
from business_api.contract import (
    BusinessMeta,
    Location,
    OrderCapability,
    StockCapability,
)


def test_build_uc03_system_prompt_dynamic():
    meta = BusinessMeta(
        workspace_id="test-ws",
        name="Test Business",
        industry="Retail & Services",
        locations=[Location(id="LOC1", name="Branch 1", address="123 Street")],
        order=OrderCapability(label="đơn hàng", code_example="ORD123"),
        stock=StockCapability(label="phụ kiện"),
    )
    prompt = build_uc03_system_prompt(meta, today="2026-10-27")
    assert "Test Business" in prompt
    assert "Retail & Services" in prompt
    assert "Branch 1" in prompt
    assert "ORD123" in prompt
    assert "2026-10-27" in prompt


def test_uc03_agent_direct_response():
    mock_llm = MagicMock()
    mock_bound = MagicMock()
    mock_llm.bind_tools.return_value = mock_bound

    mock_bound.invoke.return_value = AIMessage(
        content="Dạ em có thể hỗ trợ anh/chị tra cứu đơn hàng hoặc đặt lịch hẹn ạ.",
        tool_calls=[],
    )

    agent = UC03Agent(workspace_id="moc-mien-florist", llm=mock_llm)
    result = agent.run("Xin chào", session_id="test-session")

    assert result["reply"] == "Dạ em có thể hỗ trợ anh/chị tra cứu đơn hàng hoặc đặt lịch hẹn ạ."
    assert result["tool_calls_count"] == 0
    assert "run_id" in result
    mock_bound.invoke.assert_called_once()


def test_uc03_agent_tool_execution_loop():
    mock_llm = MagicMock()
    mock_bound = MagicMock()
    mock_llm.bind_tools.return_value = mock_bound

    # Step 1: LLM decides to call check_stock
    # Step 2: LLM generates final synthesized answer
    mock_bound.invoke.side_effect = [
        AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "check_stock",
                    "args": {"query": "hoa hồng"},
                    "id": "call_123",
                }
            ],
        ),
        AIMessage(
            content="Dạ tiệm hiện còn 12 bó hoa hồng đỏ giá 350.000đ ạ.",
            tool_calls=[],
        ),
    ]

    agent = UC03Agent(workspace_id="moc-mien-florist", llm=mock_llm)
    result = agent.run("Tiệm còn hoa hồng không?", session_id="test-session")

    assert "350.000đ" in result["reply"]
    assert result["tool_calls_count"] == 1
    assert len(result["messages"]) >= 3  # System + Human + AI + Tool + AI


def test_uc03_agent_finalizes_partial_trace_on_bound_llm_exception():
    import pytest

    from observability.storage import get_workspace_traces
    from observability.trace_writer import flush_trace_writer

    mock_llm = MagicMock()
    mock_bound = MagicMock()
    mock_llm.bind_tools.return_value = mock_bound

    # Step 1: tool call succeeds; Step 2: bound_llm.invoke crashes mid-loop
    mock_bound.invoke.side_effect = [
        AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "check_stock",
                    "args": {"query": "hoa hồng"},
                    "id": "call_partial_1",
                }
            ],
        ),
        RuntimeError("mid-loop LLM crash"),
    ]

    agent = UC03Agent(workspace_id="moc-mien-florist", llm=mock_llm)
    with pytest.raises(RuntimeError, match="mid-loop LLM crash"):
        agent.run("Tiệm còn hoa hồng không?", session_id="sess-bound-err")

    flush_trace_writer()
    traces = get_workspace_traces("moc-mien-florist", "moc-mien-florist")
    err_traces = [t for t in traces if t.get("conversation_id") == "sess-bound-err"]
    assert len(err_traces) == 1
    saved = err_traces[0]
    assert saved["status"] == "error"
    assert "mid-loop LLM crash" in (saved.get("error") or "")
    assert any(tc.get("tool_name") == "check_stock" for tc in saved.get("tool_calls") or [])


def test_uc03_agent_finalizes_trace_on_final_llm_invoke_exception():
    import pytest

    from observability.storage import get_workspace_traces
    from observability.trace_writer import flush_trace_writer

    mock_llm = MagicMock()
    mock_bound = MagicMock()
    mock_llm.bind_tools.return_value = mock_bound

    # bound_llm returns empty content with no tool_calls -> triggers self.llm.invoke fallback
    mock_bound.invoke.return_value = AIMessage(content="", tool_calls=[])
    mock_llm.invoke.side_effect = RuntimeError("final reply LLM crash")

    agent = UC03Agent(workspace_id="moc-mien-florist", llm=mock_llm)
    with pytest.raises(RuntimeError, match="final reply LLM crash"):
        agent.run("Xin chào", session_id="sess-final-err")

    flush_trace_writer()
    traces = get_workspace_traces("moc-mien-florist", "moc-mien-florist")
    err_traces = [t for t in traces if t.get("conversation_id") == "sess-final-err"]
    assert len(err_traces) == 1
    saved = err_traces[0]
    assert saved["status"] == "error"
    assert "final reply LLM crash" in (saved.get("error") or "")


def test_uc03_agent_coalesces_returning_customer_profile_io(tmp_path):
    """Returning-customer turn must execute at most 1 get_profile and 1 save_profile while refreshing all fields."""
    import datetime

    from memory.customer_profile import CustomerProfile, CustomerProfileStore
    from tools.ticket_service import TicketService
    from tools.ticket_store import TicketStore

    store = CustomerProfileStore(tmp_path / "profiles.db")
    ticket_store = TicketStore(":memory:")
    ticket_service = TicketService(ticket_store)
    phone = "0909123456"
    old_ts = (datetime.datetime.now(datetime.UTC) - datetime.timedelta(days=5)).isoformat()
    store.save_profile(
        CustomerProfile(
            workspace_id="moc-mien-florist",
            customer_id=phone,
            full_name=None,
            last_interaction_at=old_ts,
            ticket_history=[],
        )
    )

    counts = {"get": 0, "save": 0, "update": 0}
    real_get = store.get_profile
    real_save = store.save_profile
    real_update = store.update_interaction

    def spy_get(*args, **kwargs):
        counts["get"] += 1
        return real_get(*args, **kwargs)

    def spy_save(*args, **kwargs):
        counts["save"] += 1
        return real_save(*args, **kwargs)

    def spy_update(*args, **kwargs):
        counts["update"] += 1
        return real_update(*args, **kwargs)

    store.get_profile = spy_get  # type: ignore[method-assign]
    store.save_profile = spy_save  # type: ignore[method-assign]
    store.update_interaction = spy_update  # type: ignore[method-assign]

    mock_llm = MagicMock()
    mock_bound = MagicMock()
    mock_llm.bind_tools.return_value = mock_bound
    mock_bound.invoke.side_effect = [
        AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "create_ticket",
                    "args": {
                        "phone": phone,
                        "customer_name": "Nguyễn Văn An",
                        "category": "other",
                        "priority": "normal",
                        "priority_reason": "Yêu cầu hỗ trợ thông thường.",
                        "summary": "Khách hỏi về giao hàng đơn hoa trong ngày",
                        "details": "Khách nhờ kiểm tra lại thông tin giao hàng hôm nay.",
                    },
                    "id": "call_tkt_1",
                }
            ],
        ),
        AIMessage(content="Dạ em đã tạo phiếu hỗ trợ cho anh Nguyễn Văn An ạ.", tool_calls=[]),
    ]

    agent = UC03Agent(
        workspace_id="moc-mien-florist",
        llm=mock_llm,
        profile_store=store,
        ticket_service=ticket_service,
    )
    state = agent.memory.load_state("sess-coalesce")
    state.verified_info["phone"] = phone
    state.verified_info["customer_name"] = "Nguyễn Văn An"
    agent.memory.save_state("sess-coalesce", state, [], run_id="seed")

    result = agent.run("Nhờ shop kiểm tra giúp anh", session_id="sess-coalesce")
    assert result["tool_calls_count"] == 1
    assert counts["get"] == 1
    assert counts["save"] == 1
    assert counts["update"] == 0

    persisted = real_get("moc-mien-florist", phone)
    assert persisted is not None
    assert persisted.last_interaction_at > old_ts
    assert persisted.full_name == "Nguyễn Văn An"
    assert len(persisted.ticket_history) == 1

    agent.close()
    ticket_store.close()
    store.close()


def test_uc03_agent_cross_phone_verified_update_persists_new_phone(tmp_path):
    """When verified phone at turn end differs from the phone loaded at turn start, persist the verified phone."""
    from memory.customer_profile import CustomerProfile, CustomerProfileStore
    from tools.ticket_service import TicketService
    from tools.ticket_store import TicketStore

    store = CustomerProfileStore(tmp_path / "profiles_cross.db")
    ticket_store = TicketStore(":memory:")
    ticket_service = TicketService(ticket_store)
    start_phone = "0901111111"
    verified_phone = "0902222222"
    store.save_profile(CustomerProfile(workspace_id="moc-mien-florist", customer_id=start_phone, full_name="Khách Cũ"))

    mock_llm = MagicMock()
    mock_bound = MagicMock()
    mock_llm.bind_tools.return_value = mock_bound
    mock_bound.invoke.side_effect = [
        AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "create_ticket",
                    "args": {
                        "phone": verified_phone,
                        "customer_name": "Khách Mới",
                        "category": "other",
                        "priority": "normal",
                        "priority_reason": "Yêu cầu hỗ trợ thông thường.",
                        "summary": "Khách cần hỗ trợ đơn mới bằng số điện thoại khác",
                        "details": "Khách đổi sang số điện thoại mới để nhận hỗ trợ.",
                    },
                    "id": "call_tkt_2",
                }
            ],
        ),
        AIMessage(content="Dạ em đã ghi nhận phiếu hỗ trợ cho số mới ạ.", tool_calls=[]),
    ]

    agent = UC03Agent(
        workspace_id="moc-mien-florist",
        llm=mock_llm,
        profile_store=store,
        ticket_service=ticket_service,
    )
    agent.run(f"Số cũ của anh là {start_phone}, nhờ tạo ticket", session_id="sess-cross")

    new_prof = store.get_profile("moc-mien-florist", verified_phone)
    assert new_prof is not None
    assert new_prof.customer_id == verified_phone
    assert len(new_prof.ticket_history) == 1

    agent.close()
    ticket_store.close()
    store.close()
