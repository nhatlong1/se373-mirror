"""Máy trạng thái (đủ mọi cặp), timeout + retry của DB, skill contract, và việc gắn tool vào agent."""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from langchain_core.messages import AIMessage
from ticket_support import PHONE, WS, make_ctx, wrong_color

from tickets import (
    TICKET_TOOLS,
    Actor,
    Category,
    Priority,
    TicketService,
    TicketStatus,
    TicketStore,
    TicketStoreUnavailable,
)
from tickets.state_machine import AGENT_TRANSITIONS, TRANSITIONS, blocked_reason
from utils.text import mask_phones

SKILL = Path(__file__).resolve().parents[3] / "skills" / "ticket-triage"
ALL_PAIRS = [(a, b) for a in TicketStatus for b in TicketStatus if a != b]


# ------------------------------------------------------------------ máy trạng thái
@pytest.mark.parametrize(("current", "target"), ALL_PAIRS)
def test_staff_follows_transition_table(current, target):
    allowed = target in TRANSITIONS[current]
    assert (blocked_reason(current, target, Actor.STAFF) is None) == allowed


@pytest.mark.parametrize(("current", "target"), ALL_PAIRS)
def test_agent_only_resumes_waiting_ticket(current, target):
    allowed = (current, target) in AGENT_TRANSITIONS
    assert (blocked_reason(current, target, Actor.AGENT) is None) == allowed


def test_agent_never_reaches_resolved_or_closed():
    for current in TicketStatus:
        for target in (TicketStatus.RESOLVED, TicketStatus.CLOSED):
            assert "chỉ nhân viên" in blocked_reason(current, target, Actor.AGENT)


def test_closed_is_final():
    assert TRANSITIONS[TicketStatus.CLOSED] == frozenset()


def test_happy_path_open_to_closed_for_staff():
    path = [
        "open",
        "in_progress",
        "waiting_customer",
        "in_progress",
        "resolved",
        "closed",
    ]
    for current, target in zip(path, path[1:], strict=False):
        assert (
            blocked_reason(TicketStatus(current), TicketStatus(target), Actor.STAFF)
            is None
        )


# ------------------------------------------------------------------ timeout + retry
class FlakyStore(TicketStore):
    """DB lỗi `failures` lần đầu (vd bị khoá quá timeout) rồi mới chạy được."""

    def __init__(self, failures: int) -> None:
        self.sleeps: list[float] = []
        super().__init__(":memory:", sleep=self.sleeps.append)
        self.failures = failures
        self.attempts = 0

    def _conn(self) -> sqlite3.Connection:
        self.attempts += 1
        if self.attempts <= self.failures:
            raise sqlite3.OperationalError("database is locked")
        return super()._conn()


def test_store_uses_5_second_timeout_and_2_retries_by_default():
    store = TicketStore(":memory:")
    assert (store.timeout, store.max_retries) == (5.0, 2)


def test_store_retries_then_succeeds():
    store = FlakyStore(failures=2)
    assert store.get(WS, "TK123456") is None
    assert store.attempts == 3 and len(store.sleeps) == 2


def test_store_gives_up_after_2_retries_and_tool_reports_unavailable():
    from tickets import build_ticket_tools

    store = FlakyStore(failures=99)
    tools = {
        t.name: t
        for t in build_ticket_tools(make_ctx(), TicketService(store, mask=mask_phones))
    }
    result = tools["create_ticket"].invoke(wrong_color())

    assert store.attempts == 3  # 1 lần + 2 lần thử lại
    assert result["status"] == "api_unavailable"
    assert result["error_code"] == "TICKET_STORE_UNAVAILABLE"
    with pytest.raises(TicketStoreUnavailable):
        FlakyStore(failures=99).list_for_customer(WS, PHONE)


def test_store_file_survives_restart(tmp_path):
    from tickets import build_ticket_tools

    path = tmp_path / "tickets.db"
    first = TicketService(TicketStore(path), mask=mask_phones)
    tools = {t.name: t for t in build_ticket_tools(make_ctx(), first)}
    ticket_id = tools["create_ticket"].invoke(wrong_color())["data"]["ticket"][
        "ticket_id"
    ]

    reopened = TicketStore(path)  # như server khởi động lại
    assert reopened.get(WS, ticket_id).summary.startswith("Đơn MM10001")
    assert reopened.get("iron-viet-fitness", ticket_id) is None  # tách theo workspace


# ------------------------------------------------------------------ skill contract
def test_skill_contract_has_all_required_sections():
    text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
    front = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    assert (
        front
        and "name: ticket-triage" in front.group(1)
        and "description:" in front.group(1)
    )
    for heading in (
        "Mô tả",
        "Khi nào dùng",
        "Đầu vào",
        "Đầu ra",
        "Các bước",
        "Ràng buộc",
        "Ví dụ",
        "Final check",
    ):
        assert re.search(rf"^##+ {heading}", text, re.M), heading


def test_skill_lists_exactly_the_code_enums_and_tools():
    text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
    for value in [*Category, *Priority, *TicketStatus]:
        assert f"`{value}`" in text, value
    for tool in TICKET_TOOLS:
        assert f"`{tool}" in text, tool


def test_skill_has_no_scripts_and_no_business_data():
    assert [p.name for p in SKILL.rglob("*") if p.is_file()] == ["SKILL.md"]
    text = (SKILL / "SKILL.md").read_text(encoding="utf-8").lower()
    for business in ("mộc miên", "iron việt", "moc-mien", "iron-viet"):
        assert business not in text


# ------------------------------------------------------------------ gắn vào agent
def test_agent_binds_ticket_tools_and_creates_ticket():
    from agents.uc03_agent.agent import UC03Agent

    llm = MagicMock()
    bound = MagicMock()
    llm.bind_tools.return_value = bound
    bound.invoke.side_effect = [
        AIMessage(
            content="",
            tool_calls=[
                {"name": "create_ticket", "args": wrong_color(), "id": "call_1"}
            ],
        ),
        AIMessage(content="Dạ em đã ghi nhận ticket ạ.", tool_calls=[]),
    ]
    tickets = TicketService(TicketStore(":memory:"), mask=mask_phones)

    agent = UC03Agent(workspace_id=WS, llm=llm, ticket_service=tickets)
    result = agent.run("Đơn MM10001 giao sai màu, sđt 0912345678", session_id="s-1")

    bound_names = {tool.name for tool in llm.bind_tools.call_args.args[0]}
    assert set(TICKET_TOOLS) <= bound_names and "get_order" in bound_names
    assert result["tool_calls_count"] == 1
    [ticket] = tickets.store.list_for_customer(WS, PHONE)
    assert ticket.category == Category.ORDER_PROBLEM
    [call] = [
        c for c in result["trace"]["tool_calls"] if c["tool_name"] == "create_ticket"
    ]
    assert ticket.ticket_id in str(call["output"])  # kết quả tool nằm trong trace


def test_agents_share_one_ticket_db_and_open_it_lazily():
    from agents.uc03_agent.agent import UC03Agent

    first, second = UC03Agent(WS, llm=MagicMock()), UC03Agent(WS, llm=MagicMock())
    assert first.tickets is second.tickets  # chat endpoint tạo agent mới mỗi tin nhắn
    assert first.tickets.store._db is None  # chưa có tool ticket chạy thì chưa mở file
