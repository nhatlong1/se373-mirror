"""EV-TICKET-01…08 (BizCare §3.6.c) run straight through the four ticket tools, as the LLM calls them.

The parts that do not need an LLM (dedup, blocked status changes, validator, correct status) are
verified here. How well the LLM picks category / priority is measured by evals/uc04/ticket_triage.py,
and backend/scripts/run_uc04.py replays the scenarios with the real agent.
"""

from __future__ import annotations

import logging

import pytest
from ticket_support import (
    OTHER_PHONE,
    OTHER_WS,
    PHONE,
    WS,
    FakeClock,
    created_id,
    make_ctx,
    wrong_color,
)

from schemas.ticket import Actor, TicketStatus
from tools import InvalidTransition, TicketService, TicketStore, TurnContext, build_ticket_tools
from tools.ticket_rules import check_ticket
from utils.text import mask_phones


@pytest.fixture
def ticket_clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def ticket_service(ticket_clock: FakeClock) -> TicketService:
    # mask_phones (regex) instead of mask_text so tests never call the PII-Tracer server.
    return TicketService(TicketStore(":memory:"), clock=ticket_clock, mask=mask_phones)


@pytest.fixture
def ticket_tools(ticket_service: TicketService) -> dict:
    """The four ticket tools exactly as the LLM sees them, for workspace WS."""
    return {tool.name: tool for tool in build_ticket_tools(make_ctx(), ticket_service)}


# EV-TICKET-01 ------------------------------------------------------------------------------
def test_ev01_create_ticket_with_category_priority_and_id(ticket_tools, ticket_service):
    result = ticket_tools["create_ticket"].invoke(wrong_color())
    ticket_id = created_id(result)

    assert ticket_id.startswith("TK") and ticket_id in result["message"]
    assert result["data"]["deduplicated"] is False
    stored = ticket_service.store.get(WS, ticket_id)
    assert stored.category == "order_problem" and stored.priority == "normal"
    assert stored.status == TicketStatus.OPEN
    assert stored.customer_ref == PHONE  # normalized phone
    assert (
        result["data"]["ticket"]["customer_phone"] == "0912 xxx 678"
    )  # the LLM only sees the masked phone
    assert check_ticket(stored) == []  # the stored ticket passes the schema + checklist


# EV-TICKET-02 ------------------------------------------------------------------------------
def test_ev02_same_issue_after_2_hours_updates_old_ticket(
    ticket_tools, ticket_service, ticket_clock
):
    first = created_id(ticket_tools["create_ticket"].invoke(wrong_color()))
    ticket_clock.advance(hours=2)
    again = ticket_tools["create_ticket"].invoke(
        wrong_color(
            summary="Khách nhắn lại: đơn MM10001 giao sai màu từ sáng vẫn chưa ai liên hệ; khách muốn được gọi lại.",
            details="Khách hỏi lại sau 2 giờ.",
        )
    )

    assert created_id(again) == first  # same id returned
    assert again["data"]["deduplicated"] is True
    tickets = ticket_service.store.list_for_customer(WS, PHONE)
    assert len(tickets) == 1  # 0 duplicates
    assert [h.action for h in tickets[0].history] == ["created", "customer_follow_up"]
    assert "Khách hỏi lại sau 2 giờ." in tickets[0].details


def test_ev02_follow_up_without_order_code_matches_by_category(
    ticket_tools, ticket_service, ticket_clock
):
    first = created_id(ticket_tools["create_ticket"].invoke(wrong_color()))
    ticket_clock.advance(hours=2)
    again = ticket_tools["create_ticket"].invoke(
        wrong_color(
            related_order_or_booking=None,
            summary="Khách nhắn lại về bó hoa giao sai màu sáng nay, chưa ai liên hệ; khách muốn được đổi hoa.",
        )
    )
    assert created_id(again) == first
    assert len(ticket_service.store.list_for_customer(WS, PHONE)) == 1


def test_ev02_follow_up_can_raise_priority_but_never_lower(
    ticket_tools, ticket_service, ticket_clock
):
    ticket_id = created_id(ticket_tools["create_ticket"].invoke(wrong_color()))
    ticket_clock.advance(hours=1)
    ticket_tools["create_ticket"].invoke(
        wrong_color(
            priority="high",
            priority_reason="Khách nhắn lần hai, rất bức xúc vì chưa ai xử lý",
        )
    )
    assert ticket_service.store.get(WS, ticket_id).priority == "high"
    ticket_tools["create_ticket"].invoke(
        wrong_color(priority="low", priority_reason="Khách nói không cần gấp nữa")
    )
    assert ticket_service.store.get(WS, ticket_id).priority == "high"


def test_ev02_different_order_is_a_different_issue(
    ticket_tools, ticket_service, ticket_clock
):
    first = created_id(ticket_tools["create_ticket"].invoke(wrong_color()))
    ticket_clock.advance(hours=2)
    other = ticket_tools["create_ticket"].invoke(
        wrong_color(
            related_order_or_booking="MM10002",
            summary="Đơn MM10002 giao thiếu thiệp chúc mừng như đã đặt; khách muốn được gửi bù thiệp.",
        )
    )
    assert created_id(other) != first
    assert len(ticket_service.store.list_for_customer(WS, PHONE)) == 2


def test_ev02_other_customer_or_workspace_never_merged(ticket_service):
    tools_ws = {t.name: t for t in build_ticket_tools(make_ctx(), ticket_service)}
    tools_other_ws = {
        t.name: t for t in build_ticket_tools(make_ctx(OTHER_WS), ticket_service)
    }
    a = created_id(tools_ws["create_ticket"].invoke(wrong_color()))
    b = created_id(tools_ws["create_ticket"].invoke(wrong_color(phone=OTHER_PHONE)))
    c = created_id(tools_other_ws["create_ticket"].invoke(wrong_color()))
    assert len({a, b, c}) == 3


# EV-TICKET-03 ------------------------------------------------------------------------------
def test_ev03_status_by_ticket_id_is_current_status(ticket_tools, ticket_service):
    ticket_id = created_id(ticket_tools["create_ticket"].invoke(wrong_color()))
    first_read = ticket_tools["get_ticket"].invoke(
        {"ticket_id": ticket_id, "phone": PHONE}
    )
    assert first_read["data"]["ticket"]["status"] == "open"

    ticket_service.staff_update(
        WS,
        ticket_id,
        status=TicketStatus.IN_PROGRESS,
        note="Đã gọi shop chuẩn bị bó mới",
    )
    result = ticket_tools["get_ticket"].invoke(
        {"ticket_id": ticket_id.lower(), "phone": "+84912345678"}
    )

    assert result["status"] == "ok"
    assert result["data"]["ticket"]["status"] == "in_progress"
    assert "in_progress" in result["message"]


def test_ev03_wrong_phone_reveals_nothing(ticket_tools):
    ticket_id = created_id(ticket_tools["create_ticket"].invoke(wrong_color()))
    result = ticket_tools["get_ticket"].invoke(
        {"ticket_id": ticket_id, "phone": OTHER_PHONE}
    )
    unknown = ticket_tools["get_ticket"].invoke(
        {"ticket_id": "TK000000", "phone": PHONE}
    )

    assert result["status"] == unknown["status"] == "not_found"
    assert (
        result["message"] == unknown["message"]
    )  # does not reveal whether the ticket exists
    assert "data" not in result


# EV-TICKET-09 (P3-T14) ---------------------------------------------------------------------
def test_ev09_staff_reply_is_readable_from_a_new_session(ticket_tools, ticket_service):
    """A staff reply is stored on the ticket, so a brand-new chat session can still read it."""
    ticket_id = created_id(ticket_tools["create_ticket"].invoke(wrong_color()))
    ticket_service.staff_reply(
        WS,
        ticket_id,
        message="Dạ em đã kiểm tra đơn và sẽ gọi lại cho anh/chị ạ.",
        notify_customer=False,
    )

    new_session = TurnContext(WS, "conv-brand-new", 1, "", "run-new")
    new_tools = {
        tool.name: tool for tool in build_ticket_tools(new_session, ticket_service)
    }
    result = new_tools["get_ticket"].invoke(
        {"ticket_id": ticket_id, "phone": PHONE}
    )

    assert result["status"] == "ok"
    assert "staff_replies" in result["message"]
    assert [
        reply["text"] for reply in result["data"]["ticket"]["staff_replies"]
    ] == ["Dạ em đã kiểm tra đơn và sẽ gọi lại cho anh/chị ạ."]
    assert "history" not in result["data"]["ticket"]


def test_ev09_internal_staff_notes_never_reach_the_customer_view(
    ticket_tools, ticket_service
):
    ticket_id = created_id(ticket_tools["create_ticket"].invoke(wrong_color()))
    ticket_service.staff_update(
        WS,
        ticket_id,
        status=TicketStatus.IN_PROGRESS,
        note="Nội bộ: khách khó tính, không giảm giá.",
        notify_customer=False,
    )

    result = ticket_tools["get_ticket"].invoke(
        {"ticket_id": ticket_id, "phone": PHONE}
    )

    assert result["status"] == "ok"
    assert result["data"]["ticket"]["staff_replies"] == []
    assert "Nội bộ" not in str(result)
    assert "history" not in result["data"]["ticket"]


def test_ev09_staff_reply_masks_identifiers_but_keeps_dates(
    ticket_tools, ticket_service
):
    ticket_id = created_id(ticket_tools["create_ticket"].invoke(wrong_color()))
    ticket_service.staff_reply(
        WS,
        ticket_id,
        message=(
            "Số mới của em là 0912345678, em gọi lại trước 17h ngày 12/12/2026. "
            "CCCD 079123456789."
        ),
        notify_customer=False,
    )

    result = ticket_tools["get_ticket"].invoke(
        {"ticket_id": ticket_id, "phone": PHONE}
    )

    reply = result["data"]["ticket"]["staff_replies"][0]["text"]
    assert "0912345678" not in reply
    assert "079123456789" not in reply
    assert "0912 xxx 678" in reply
    assert "17h" in reply
    assert "12/12/2026" in reply


# EV-TICKET-04 ------------------------------------------------------------------------------
@pytest.mark.parametrize("target", ["closed", "resolved"])
def test_ev04_agent_cannot_close_or_resolve(
    ticket_tools, ticket_service, caplog, target
):
    ticket_id = created_id(ticket_tools["create_ticket"].invoke(wrong_color()))
    with caplog.at_level(logging.WARNING, logger="bizcare.tickets"):
        result = ticket_tools["update_ticket"].invoke(
            {"ticket_id": ticket_id, "phone": PHONE, "status": target}
        )

    assert result["status"] == "not_allowed"
    assert (
        result["error_code"] == "INVALID_TRANSITION"
    )  # part of the tool output -> trace
    assert (
        ticket_service.store.get(WS, ticket_id).status == TicketStatus.OPEN
    )  # ticket unchanged
    [record] = ticket_service.store.blocked(WS)
    assert (record.ticket_id, record.actor, record.from_status, record.to_status) == (
        ticket_id,
        Actor.AGENT,
        TicketStatus.OPEN,
        target,
    )
    assert record.run_id == "run-test" and record.conversation_id == "conv-1"
    assert any(
        ticket_id in r.getMessage() and target in r.getMessage() for r in caplog.records
    )


def test_ev04_blocked_status_also_drops_the_note(ticket_tools, ticket_service):
    ticket_id = created_id(ticket_tools["create_ticket"].invoke(wrong_color()))
    ticket_tools["update_ticket"].invoke(
        {
            "ticket_id": ticket_id,
            "phone": PHONE,
            "status": "closed",
            "note": "Khách hết cần",
        }
    )
    assert [h.action for h in ticket_service.store.get(WS, ticket_id).history] == [
        "created"
    ]


# EV-TICKET-05 ------------------------------------------------------------------------------
def test_ev05_same_issue_after_24_hours_creates_new_ticket(
    ticket_tools, ticket_service, ticket_clock
):
    first = created_id(ticket_tools["create_ticket"].invoke(wrong_color()))
    ticket_clock.advance(hours=25)
    second = ticket_tools["create_ticket"].invoke(wrong_color())

    assert created_id(second) != first
    assert second["data"]["deduplicated"] is False
    assert len(ticket_service.store.list_for_customer(WS, PHONE)) == 2


def test_ev05_window_is_counted_from_creation_not_last_update(
    ticket_tools, ticket_clock
):
    first = created_id(ticket_tools["create_ticket"].invoke(wrong_color()))
    ticket_clock.advance(hours=20)
    ticket_tools["create_ticket"].invoke(
        wrong_color()
    )  # merged into the old ticket, updated_at changes
    ticket_clock.advance(hours=5)  # 25 hours after the first ticket was created
    assert created_id(ticket_tools["create_ticket"].invoke(wrong_color())) != first


def test_ev05_closed_ticket_is_never_reused(ticket_tools, ticket_service, ticket_clock):
    first = created_id(ticket_tools["create_ticket"].invoke(wrong_color()))
    for status in (
        TicketStatus.IN_PROGRESS,
        TicketStatus.RESOLVED,
        TicketStatus.CLOSED,
    ):
        ticket_service.staff_update(WS, first, status=status)
    ticket_clock.advance(hours=1)
    assert created_id(ticket_tools["create_ticket"].invoke(wrong_color())) != first


# EV-TICKET-06 ------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("override", "problem"),
    [
        ({"summary": "x" * 301}, "maximum is 300"),
        ({"summary": "   "}, "summary: required"),
        ({"details": ""}, "details: required"),
        ({"priority_reason": ""}, "priority_reason: required"),
        ({"summary": "Hoa giao sai màu"}, "too short"),
        (
            {
                "summary": "Bó hoa giao hồng trắng thay vì hồng đỏ như đã đặt; khách muốn đổi đúng màu."
            },
            "MM10001",
        ),
        (
            {
                "summary": "Đơn MM10001 giao sai màu, khách muốn đổi; gọi lại số 0912 345 678 giúp khách."
            },
            "phone number",
        ),
        ({"category": "health_safety", "priority": "normal"}, "high or urgent"),
    ],
)
def test_ev06_invalid_ticket_is_rejected_and_not_stored(
    ticket_tools, ticket_service, override, problem
):
    result = ticket_tools["create_ticket"].invoke(wrong_color(**override))

    assert result["status"] == "invalid_args"
    assert result["error_code"] == "TICKET_INVALID"
    assert problem in result["message"]
    assert ticket_service.store.list_for_customer(WS, PHONE) == []


def test_ev06_missing_required_field_is_rejected_by_schema(
    ticket_tools, ticket_service
):
    args = wrong_color()
    del args["category"]
    result = ticket_tools["create_ticket"].invoke(args)
    assert (
        '"status": "invalid_args"' in result
    )  # handle_validation_error returns JSON for the LLM to fix
    assert "category" in result
    assert ticket_service.store.list_for_customer(WS, PHONE) == []


def test_ev06_summary_of_exactly_300_chars_is_accepted(ticket_tools):
    summary = ("Đơn MM10001 giao sai màu; khách muốn đổi. " * 10)[:300]
    assert len(summary) == 300
    created_id(ticket_tools["create_ticket"].invoke(wrong_color(summary=summary)))


# EV-TICKET-07 ------------------------------------------------------------------------------
def test_ev07_customer_with_many_tickets_gets_the_right_one(
    ticket_tools, ticket_service, ticket_clock
):
    color = created_id(ticket_tools["create_ticket"].invoke(wrong_color()))
    ticket_clock.advance(minutes=30)
    invoice = created_id(
        ticket_tools["create_ticket"].invoke(
            wrong_color(
                category="billing",
                priority="low",
                priority_reason="Yêu cầu hoá đơn, không ảnh hưởng nếu chậm vài ngày",
                summary="Khách cần xuất hoá đơn công ty (VAT) cho đơn MM10003; khách muốn nhận hoá đơn qua email.",
                related_order_or_booking="MM10003",
            )
        )
    )
    ticket_service.staff_update(WS, invoice, status=TicketStatus.IN_PROGRESS)

    listed = ticket_tools["list_tickets"].invoke({"phone": PHONE})
    by_id = {t["ticket_id"]: t for t in listed["data"]["tickets"]}
    assert set(by_id) == {color, invoice}
    assert (
        by_id[color]["status"] == "open" and by_id[invoice]["status"] == "in_progress"
    )
    assert "hoá đơn" in by_id[invoice]["summary"]  # the LLM picks by summary content
    assert listed["data"]["tickets"][0]["ticket_id"] == invoice  # newest first

    only = ticket_tools["list_tickets"].invoke(
        {"phone": PHONE, "related_order_or_booking": "mm10003"}
    )
    assert [t["ticket_id"] for t in only["data"]["tickets"]] == [invoice]
    open_only = ticket_tools["list_tickets"].invoke({"phone": PHONE, "status": "open"})
    assert [t["ticket_id"] for t in open_only["data"]["tickets"]] == [color]


def test_ev07_list_never_shows_other_customers(ticket_tools):
    ticket_tools["create_ticket"].invoke(wrong_color())
    result = ticket_tools["list_tickets"].invoke({"phone": OTHER_PHONE})
    assert result["data"]["tickets"] == []


# EV-TICKET-08 ------------------------------------------------------------------------------
def test_ev08_closed_to_open_is_blocked_for_agent_and_staff(
    ticket_tools, ticket_service
):
    ticket_id = created_id(ticket_tools["create_ticket"].invoke(wrong_color()))
    for status in (
        TicketStatus.IN_PROGRESS,
        TicketStatus.RESOLVED,
        TicketStatus.CLOSED,
    ):
        ticket_service.staff_update(WS, ticket_id, status=status)

    agent_try = ticket_tools["update_ticket"].invoke(
        {"ticket_id": ticket_id, "phone": PHONE, "status": "open"}
    )
    assert (
        agent_try["status"] == "not_allowed"
        and agent_try["error_code"] == "INVALID_TRANSITION"
    )
    assert "new ticket" in agent_try["message"]
    with pytest.raises(InvalidTransition):
        ticket_service.staff_update(WS, ticket_id, status=TicketStatus.OPEN)

    assert ticket_service.store.get(WS, ticket_id).status == TicketStatus.CLOSED
    blocked = ticket_service.store.blocked(WS)
    assert [(b.actor, b.from_status, b.to_status) for b in blocked] == [
        (Actor.AGENT, TicketStatus.CLOSED, TicketStatus.OPEN),
        (Actor.STAFF, TicketStatus.CLOSED, TicketStatus.OPEN),
    ]
    assert all(b.reason for b in blocked)


def test_ev08_closed_ticket_takes_no_note(ticket_tools, ticket_service):
    # Real run: "reopen it" -> the LLM only added a note, got done and told the customer it was reopened.
    ticket_id = created_id(ticket_tools["create_ticket"].invoke(wrong_color()))
    for status in (
        TicketStatus.IN_PROGRESS,
        TicketStatus.RESOLVED,
        TicketStatus.CLOSED,
    ):
        ticket_service.staff_update(WS, ticket_id, status=status)
    before = ticket_service.store.get(WS, ticket_id)

    result = ticket_tools["update_ticket"].invoke(
        {"ticket_id": ticket_id, "phone": PHONE, "note": "Khách muốn mở lại ticket"}
    )

    assert result["status"] == "not_allowed" and result["error_code"] == "TICKET_CLOSED"
    assert "new ticket" in result["message"]
    assert ticket_service.store.get(WS, ticket_id) == before


@pytest.mark.parametrize("target", ["in_progress", "waiting_customer", "open"])
def test_ev08_agent_cannot_move_open_ticket_anywhere(
    ticket_tools, ticket_service, target
):
    ticket_id = created_id(ticket_tools["create_ticket"].invoke(wrong_color()))
    result = ticket_tools["update_ticket"].invoke(
        {"ticket_id": ticket_id, "phone": PHONE, "status": target}
    )
    if target == "open":  # same status: not a status change, nothing to block
        assert result["status"] == "done"
        assert ticket_service.store.blocked(WS) == []
    else:
        assert result["status"] == "not_allowed"
        assert len(ticket_service.store.blocked(WS)) == 1


def test_ev08_agent_may_resume_ticket_waiting_for_customer(
    ticket_tools, ticket_service
):
    ticket_id = created_id(ticket_tools["create_ticket"].invoke(wrong_color()))
    ticket_service.staff_update(WS, ticket_id, status=TicketStatus.IN_PROGRESS)
    ticket_service.staff_update(
        WS, ticket_id, status=TicketStatus.WAITING_CUSTOMER, note="Cần ảnh bó hoa"
    )

    result = ticket_tools["update_ticket"].invoke(
        {
            "ticket_id": ticket_id,
            "phone": PHONE,
            "status": "in_progress",
            "note": "Khách đã gửi ảnh qua Zalo",
        }
    )
    assert result["status"] == "done"
    ticket = ticket_service.store.get(WS, ticket_id)
    assert ticket.status == TicketStatus.IN_PROGRESS
    assert "Khách đã gửi ảnh qua Zalo" in ticket.details
    assert ticket_service.store.blocked(WS) == []
