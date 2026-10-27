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

    assert (
        result["reply"]
        == "Dạ em có thể hỗ trợ anh/chị tra cứu đơn hàng hoặc đặt lịch hẹn ạ."
    )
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
