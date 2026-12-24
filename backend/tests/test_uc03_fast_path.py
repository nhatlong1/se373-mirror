"""UC-03 deterministic read fast path: bypass LLM tool choice only for clear, high-confidence lookups."""

from unittest.mock import MagicMock

import pytest
from langchain_core.messages import AIMessage

from agents.uc03_agent.agent import UC03Agent
from memory.customer_profile import CustomerProfileStore
from tools import (
    ConfirmationGate,
    IdentityGuard,
    PendingActionStore,
    ToolService,
    load_workspace,
)
from tools.api_client import BusinessApiClient

WS = "moc-mien-florist"
pytestmark = pytest.mark.slow


def intent(
    primary="order_status",
    *,
    entities=None,
    intents=None,
    confidence=0.95,
    route="lookup",
    missing_fields=None,
):
    return {
        "intents": intents or [primary],
        "primary_intent": primary,
        "entities": entities or {},
        "sentiment": "neutral",
        "confidence": confidence,
        "route": route,
        "missing_fields": missing_fields or [],
    }


def make_agent(api, mock_llm):
    client = BusinessApiClient(api.url, backoff_seconds=0)
    gate = ConfirmationGate(PendingActionStore())
    service = ToolService(load_workspace(api.workspace, api=client), gate, IdentityGuard())
    return UC03Agent(
        workspace_id=api.workspace,
        llm=mock_llm,
        service=service,
        profile_store=CustomerProfileStore(":memory:"),
    )


def mock_llm_with_reply(reply: str):
    llm = MagicMock()
    bound = MagicMock()
    llm.bind_tools.return_value = bound
    bound.invoke.return_value = AIMessage(content=reply, tool_calls=[])
    return llm, bound


def test_order_lookup_uses_fast_path_and_calls_llm_once(moc_mien):
    llm, bound = mock_llm_with_reply("Đơn MM10131 đang giao ạ.")
    agent = make_agent(moc_mien, llm)

    result = agent.run(
        "Đơn MM10131 sđt 0393826437 tới đâu rồi?",
        session_id="fast-order",
        intent_result=intent(
            entities={"order_id": "MM10131", "phone": "0393826437"}
        ),
    )

    assert result["tool_calls_count"] == 1
    assert result["fast_path"]["used"] is True
    assert result["fast_path"]["tool"] == "get_order"
    assert result["trace"]["fast_path"]["tool"] == "get_order"
    assert bound.invoke.call_count == 1  # only the final reply, no tool-selection call
    assert "đang giao" in result["reply"].lower()


def test_booking_lookup_uses_fast_path(moc_mien):
    llm, bound = mock_llm_with_reply("Lịch TV2002 của anh/chị là ngày 27/09/2026 ạ.")
    agent = make_agent(moc_mien, llm)

    result = agent.run(
        "Lịch tư vấn TV2002 sđt 0905678123 là ngày nào?",
        session_id="fast-booking",
        intent_result=intent(
            primary="booking",
            entities={"booking_id": "TV2002", "phone": "0905678123"},
        ),
    )

    assert result["tool_calls_count"] == 1
    assert result["fast_path"]["used"] is True
    assert result["fast_path"]["tool"] == "get_booking"
    assert bound.invoke.call_count == 1


def test_missing_phone_falls_back_to_llm(moc_mien):
    llm, bound = mock_llm_with_reply("Anh/chị cho em xin số điện thoại người đặt ạ.")
    agent = make_agent(moc_mien, llm)

    result = agent.run(
        "Đơn MM10131 tới đâu rồi?",
        session_id="fast-missing-phone",
        intent_result=intent(entities={"order_id": "MM10131"}),
    )

    assert result["tool_calls_count"] == 0
    assert result["fast_path"] == {}
    assert bound.invoke.call_count == 1


def test_low_confidence_or_multi_intent_falls_back(moc_mien):
    llm, bound = mock_llm_with_reply("Anh/chị cần kiểm tra đơn nào ạ?")
    agent = make_agent(moc_mien, llm)

    low = intent(
        entities={"order_id": "MM10131", "phone": "0393826437"},
        confidence=0.4,
    )
    result = agent.run(
        "Đơn MM10131 sđt 0393826437 tới đâu?",
        session_id="fast-low-confidence",
        intent_result=low,
    )
    assert result["tool_calls_count"] == 0
    assert result["fast_path"] == {}

    multi = intent(
        intents=["order_status", "complaint"],
        entities={"order_id": "MM10131", "phone": "0393826437"},
    )
    result = agent.run(
        "Đơn MM10131 sđt 0393826437 tới đâu, mà hoa bị dập nữa?",
        session_id="fast-multi-intent",
        intent_result=multi,
    )
    assert result["tool_calls_count"] == 0
    assert result["fast_path"] == {}
    assert bound.invoke.call_count == 2


def test_wrong_phone_uses_fast_read_but_reveals_nothing(moc_mien):
    llm, bound = mock_llm_with_reply("Em chưa xác minh được đơn này ạ.")
    agent = make_agent(moc_mien, llm)

    result = agent.run(
        "Đơn MM10131 sđt 0912345678 tới đâu rồi?",
        session_id="fast-wrong-phone",
        intent_result=intent(
            entities={"order_id": "MM10131", "phone": "0912345678"}
        ),
    )

    assert result["tool_calls_count"] == 1
    assert result["fast_path"]["used"] is True
    assert result["tool_outputs"][0]["status"] == "not_found"
    assert "Quách" not in result["reply"]  # no leaked customer name
    assert bound.invoke.call_count == 1


def test_complaint_does_not_use_fast_path(moc_mien):
    llm, bound = mock_llm_with_reply("Em đã ghi nhận phản ánh ạ.")
    agent = make_agent(moc_mien, llm)

    result = agent.run(
        "Hoa đơn MM10131 bị dập, sđt 0393826437",
        session_id="fast-complaint",
        intent_result=intent(
            primary="complaint",
            entities={"order_id": "MM10131", "phone": "0393826437"},
            route="ticket",
        ),
    )

    assert result["tool_calls_count"] == 0
    assert result["fast_path"] == {}
    assert bound.invoke.call_count == 1
