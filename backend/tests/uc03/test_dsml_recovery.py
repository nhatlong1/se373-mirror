"""Unit tests for DeepSeek DSML tool-call recovery and XML stripping in UC03Agent."""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import httpx
from langchain_core.messages import AIMessage

from agents.uc03_agent.agent import UC03Agent, _recover_leaked_dsml_tool_calls
from business_api.contract import BusinessMeta
from memory.manager import ConversationMemoryManager
from tools import ConfirmationGate, IdentityGuard, PendingActionStore, ToolService
from tools.api_client import BusinessApiClient
from tools.workspace import Workspace

_REPO_ROOT = Path(__file__).resolve().parents[3]


def _make_an_nhien_service() -> ToolService:
    meta_path = _REPO_ROOT / "mock_apis" / "data" / "an-nhien-clinic" / "meta.json"
    meta = BusinessMeta.model_validate_json(meta_path.read_text(encoding="utf-8"))

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/orders/AN3001":
            return httpx.Response(
                200,
                json={
                    "code": "AN3001",
                    "status": "delivering",
                    "status_label": "Đang giao hàng",
                    "customer": {"full_name": "Nguyễn Thảo Vy", "phone": "0905111222"},
                    "items": [{"name": "Kem Chống Nắng SPF50+", "quantity": 1, "amount_vnd": 490000}],
                    "total_vnd": 810000,
                    "payment_status": "paid",
                },
            )
        return httpx.Response(404, json={"detail": "not found"})

    api = BusinessApiClient(
        "http://mock.invalid",
        max_retries=0,
        http_client=httpx.Client(base_url="http://mock.invalid", transport=httpx.MockTransport(_handler)),
    )
    return ToolService(
        Workspace("an-nhien-clinic", api, meta),
        ConfirmationGate(PendingActionStore()),
        IdentityGuard(),
    )


def test_recover_leaked_dsml_function_calls_strips_xml_and_extracts_tool_call():
    raw = (
        "Em kiểm tra ngay ạ. "
        "<｜DSML｜function_calls>"
        '<｜DSML｜invoke name="get_order">'
        '<｜DSML｜parameter name="order_code" string="true">AN3001</｜DSML｜parameter>'
        '<｜DSML｜parameter name="phone" string="true">0905111222</｜DSML｜parameter>'
        "</｜DSML｜invoke>"
        "</｜DSML｜function_calls>"
    )
    msg = _recover_leaked_dsml_tool_calls(AIMessage(content=raw))
    assert msg.content == "Em kiểm tra ngay ạ."
    assert "DSML" not in msg.content
    assert "function_calls" not in msg.content
    assert len(msg.tool_calls) == 1
    assert msg.tool_calls[0]["name"] == "get_order"
    assert msg.tool_calls[0]["args"] == {"order_code": "AN3001", "phone": "0905111222"}


def test_recover_leaked_dsml_legacy_calls_and_ascii_pipes():
    raw = (
        "<|DSML|calls>"
        '<|DSML|invoke name="list_products">'
        '<|DSML|parameter name="max_price_vnd" string="false">500000</|DSML|parameter>'
        "</|DSML|invoke>"
        "</|DSML|calls>"
    )
    msg = _recover_leaked_dsml_tool_calls(AIMessage(content=raw))
    assert msg.content == ""
    assert len(msg.tool_calls) == 1
    assert msg.tool_calls[0]["name"] == "list_products"
    assert msg.tool_calls[0]["args"] == {"max_price_vnd": 500000}


def test_recover_leaked_dsml_strips_content_even_when_tool_calls_present():
    raw = (
        "Đang tra cứu "
        '<｜DSML｜function_calls><｜DSML｜invoke name="get_order"></｜DSML｜invoke></｜DSML｜function_calls>'
    )
    existing_calls = [{"name": "get_order", "args": {"order_code": "AN3001"}, "id": "call_1", "type": "tool_call"}]
    msg = _recover_leaked_dsml_tool_calls(AIMessage(content=raw, tool_calls=existing_calls))
    assert msg.content == "Đang tra cứu"
    assert "DSML" not in msg.content
    assert msg.tool_calls == existing_calls


def test_uc03_agent_strips_dsml_on_main_loop_and_post_loop_fallback(tmp_path):
    class _FakeDsmlLLM:
        def __init__(self) -> None:
            self.calls = 0

        def bind_tools(self, _tools):
            return self

        def invoke(self, _messages, config=None):
            self.calls += 1
            if self.calls == 1:
                return AIMessage(
                    content=(
                        "<｜DSML｜function_calls>"
                        '<｜DSML｜invoke name="get_order">'
                        '<｜DSML｜parameter name="order_code" string="true">AN3001</｜DSML｜parameter>'
                        '<｜DSML｜parameter name="phone" string="true">0905111222</｜DSML｜parameter>'
                        "</｜DSML｜invoke>"
                        "</｜DSML｜function_calls>"
                    )
                )
            # Second call is the post-loop fallback (max_tool_calls=1 exhausted)
            return AIMessage(
                content=(
                    "Dạ đơn AN3001 đang giao hàng trong khung 14:00–17:00 ạ. "
                    "<｜DSML｜function_calls>"
                    '<｜DSML｜invoke name="get_order">'
                    '<｜DSML｜parameter name="order_code" string="true">AN3001</｜DSML｜parameter>'
                    "</｜DSML｜invoke>"
                    "</｜DSML｜function_calls>"
                )
            )

    mgr = ConversationMemoryManager("an-nhien-clinic", db_path=tmp_path / "memory.db")
    agent = UC03Agent(
        "an-nhien-clinic",
        llm=cast(Any, _FakeDsmlLLM()),
        service=_make_an_nhien_service(),
        max_tool_calls=1,
        memory_manager=mgr,
    )
    out = agent.run("Tra đơn AN3001 SĐT 0905111222", session_id="test-dsml-fallback", turn_id=1)
    assert out["tool_calls_count"] == 1
    assert "DSML" not in out["reply"]
    assert "function_calls" not in out["reply"]
    assert "AN3001" in out["reply"]
