"""8 loại kịch bản EV-TICKET-01…08 (BizCare mục 3.6.c), chạy thẳng qua 4 tool như LLM gọi.

Phần không cần LLM (chống trùng, chặn chuyển trạng thái, validator, trả đúng trạng thái) được
kiểm chứng ở đây. Phần LLM tự chọn category / priority đo bằng evals/uc04/ticket_triage.py.
"""

from __future__ import annotations

import logging

import pytest
from ticket_support import OTHER_PHONE, PHONE, WS, wrong_color

from tickets import Actor, InvalidTransition, TicketStatus, check_ticket


def created_id(result: dict) -> str:
    assert result["status"] == "done", result
    return result["data"]["ticket"]["ticket_id"]


# EV-TICKET-01 ------------------------------------------------------------------------------
def test_ev01_create_ticket_with_category_priority_and_id(tools, service):
    result = tools["create_ticket"].invoke(wrong_color())
    ticket_id = created_id(result)

    assert ticket_id.startswith("TK") and ticket_id in result["message"]
    assert result["data"]["deduplicated"] is False
    stored = service.store.get(WS, ticket_id)
    assert stored.category == "order_problem" and stored.priority == "normal"
    assert stored.status == TicketStatus.OPEN
    assert stored.customer_ref == PHONE  # SĐT đã chuẩn hoá
    assert (
        result["data"]["ticket"]["customer_phone"] == "0912 xxx 678"
    )  # LLM chỉ thấy bản che
    assert check_ticket(stored) == []  # ticket đã lưu hợp lệ schema + checklist


# EV-TICKET-02 ------------------------------------------------------------------------------
def test_ev02_same_issue_after_2_hours_updates_old_ticket(tools, service, clock):
    first = created_id(tools["create_ticket"].invoke(wrong_color()))
    clock.advance(hours=2)
    again = tools["create_ticket"].invoke(
        wrong_color(
            summary="Khách nhắn lại: đơn MM10001 giao sai màu từ sáng vẫn chưa ai liên hệ; khách muốn được gọi lại.",
            details="Khách hỏi lại sau 2 giờ.",
        )
    )

    assert created_id(again) == first  # trả lại đúng mã cũ
    assert again["data"]["deduplicated"] is True
    tickets = service.store.list_for_customer(WS, PHONE)
    assert len(tickets) == 1  # 0 ticket trùng
    assert [h.action for h in tickets[0].history] == ["created", "customer_follow_up"]
    assert "Khách hỏi lại sau 2 giờ." in tickets[0].details


def test_ev02_follow_up_without_order_code_matches_by_category(tools, service, clock):
    first = created_id(tools["create_ticket"].invoke(wrong_color()))
    clock.advance(hours=2)
    again = tools["create_ticket"].invoke(
        wrong_color(
            related_order_or_booking=None,
            summary="Khách nhắn lại về bó hoa giao sai màu sáng nay, chưa ai liên hệ; khách muốn được đổi hoa.",
        )
    )
    assert created_id(again) == first
    assert len(service.store.list_for_customer(WS, PHONE)) == 1


def test_ev02_follow_up_can_raise_priority_but_never_lower(tools, service, clock):
    ticket_id = created_id(tools["create_ticket"].invoke(wrong_color()))
    clock.advance(hours=1)
    tools["create_ticket"].invoke(
        wrong_color(
            priority="high",
            priority_reason="Khách nhắn lần hai, rất bức xúc vì chưa ai xử lý",
        )
    )
    assert service.store.get(WS, ticket_id).priority == "high"
    tools["create_ticket"].invoke(
        wrong_color(priority="low", priority_reason="Khách nói không cần gấp nữa")
    )
    assert service.store.get(WS, ticket_id).priority == "high"


def test_ev02_different_order_is_a_different_issue(tools, service, clock):
    first = created_id(tools["create_ticket"].invoke(wrong_color()))
    clock.advance(hours=2)
    other = tools["create_ticket"].invoke(
        wrong_color(
            related_order_or_booking="MM10002",
            summary="Đơn MM10002 giao thiếu thiệp chúc mừng như đã đặt; khách muốn được gửi bù thiệp.",
        )
    )
    assert created_id(other) != first
    assert len(service.store.list_for_customer(WS, PHONE)) == 2


def test_ev02_other_customer_or_workspace_never_merged(service, clock):
    from ticket_support import OTHER_WS, make_ctx

    from tickets import build_ticket_tools

    tools_ws = {t.name: t for t in build_ticket_tools(make_ctx(), service)}
    tools_other_ws = {
        t.name: t for t in build_ticket_tools(make_ctx(OTHER_WS), service)
    }
    a = created_id(tools_ws["create_ticket"].invoke(wrong_color()))
    b = created_id(tools_ws["create_ticket"].invoke(wrong_color(phone=OTHER_PHONE)))
    c = created_id(tools_other_ws["create_ticket"].invoke(wrong_color()))
    assert len({a, b, c}) == 3


# EV-TICKET-03 ------------------------------------------------------------------------------
def test_ev03_status_by_ticket_id_is_current_status(tools, service):
    ticket_id = created_id(tools["create_ticket"].invoke(wrong_color()))
    assert (
        tools["get_ticket"].invoke({"ticket_id": ticket_id, "phone": PHONE})["data"][
            "ticket"
        ]["status"]
        == "open"
    )

    service.staff_update(
        WS,
        ticket_id,
        status=TicketStatus.IN_PROGRESS,
        note="Đã gọi shop chuẩn bị bó mới",
    )
    result = tools["get_ticket"].invoke(
        {"ticket_id": ticket_id.lower(), "phone": "+84912345678"}
    )

    assert result["status"] == "ok"
    assert result["data"]["ticket"]["status"] == "in_progress"
    assert "in_progress" in result["message"]


def test_ev03_wrong_phone_reveals_nothing(tools):
    ticket_id = created_id(tools["create_ticket"].invoke(wrong_color()))
    result = tools["get_ticket"].invoke({"ticket_id": ticket_id, "phone": OTHER_PHONE})
    unknown = tools["get_ticket"].invoke({"ticket_id": "TK000000", "phone": PHONE})

    assert result["status"] == unknown["status"] == "not_found"
    assert (
        result["message"] == unknown["message"]
    )  # không lộ mã ticket có tồn tại hay không
    assert "data" not in result


# EV-TICKET-04 ------------------------------------------------------------------------------
@pytest.mark.parametrize("target", ["closed", "resolved"])
def test_ev04_agent_cannot_close_or_resolve(tools, service, caplog, target):
    ticket_id = created_id(tools["create_ticket"].invoke(wrong_color()))
    with caplog.at_level(logging.WARNING, logger="bizcare.tickets"):
        result = tools["update_ticket"].invoke(
            {"ticket_id": ticket_id, "phone": PHONE, "status": target}
        )

    assert result["status"] == "not_allowed"
    assert (
        result["error_code"] == "INVALID_TRANSITION"
    )  # nằm trong output tool -> trace
    assert (
        service.store.get(WS, ticket_id).status == TicketStatus.OPEN
    )  # ticket giữ nguyên
    [record] = service.store.blocked(WS)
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


def test_ev04_blocked_status_also_drops_the_note(tools, service):
    ticket_id = created_id(tools["create_ticket"].invoke(wrong_color()))
    tools["update_ticket"].invoke(
        {
            "ticket_id": ticket_id,
            "phone": PHONE,
            "status": "closed",
            "note": "Khách hết cần",
        }
    )
    assert [h.action for h in service.store.get(WS, ticket_id).history] == ["created"]


# EV-TICKET-05 ------------------------------------------------------------------------------
def test_ev05_same_issue_after_24_hours_creates_new_ticket(tools, service, clock):
    first = created_id(tools["create_ticket"].invoke(wrong_color()))
    clock.advance(hours=25)
    second = tools["create_ticket"].invoke(wrong_color())

    assert created_id(second) != first
    assert second["data"]["deduplicated"] is False
    assert len(service.store.list_for_customer(WS, PHONE)) == 2


def test_ev05_window_is_counted_from_creation_not_last_update(tools, service, clock):
    first = created_id(tools["create_ticket"].invoke(wrong_color()))
    clock.advance(hours=20)
    tools["create_ticket"].invoke(wrong_color())  # gộp vào ticket cũ, updated_at đổi
    clock.advance(hours=5)  # 25 giờ kể từ lúc tạo ticket đầu
    assert created_id(tools["create_ticket"].invoke(wrong_color())) != first


def test_ev05_closed_ticket_is_never_reused(tools, service, clock):
    first = created_id(tools["create_ticket"].invoke(wrong_color()))
    for status in (
        TicketStatus.IN_PROGRESS,
        TicketStatus.RESOLVED,
        TicketStatus.CLOSED,
    ):
        service.staff_update(WS, first, status=status)
    clock.advance(hours=1)
    assert created_id(tools["create_ticket"].invoke(wrong_color())) != first


# EV-TICKET-06 ------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("override", "problem"),
    [
        ({"summary": "x" * 301}, "tối đa 300"),
        ({"summary": "   "}, "summary: bắt buộc"),
        ({"details": ""}, "details: bắt buộc"),
        ({"priority_reason": ""}, "priority_reason: bắt buộc"),
        ({"summary": "Hoa giao sai màu"}, "quá ngắn"),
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
            "số điện thoại",
        ),
        ({"category": "health_safety", "priority": "normal"}, "high hoặc urgent"),
    ],
)
def test_ev06_invalid_ticket_is_rejected_and_not_stored(
    tools, service, override, problem
):
    result = tools["create_ticket"].invoke(wrong_color(**override))

    assert result["status"] == "invalid_args"
    assert result["error_code"] == "TICKET_INVALID"
    assert problem in result["message"]
    assert service.store.list_for_customer(WS, PHONE) == []


def test_ev06_missing_required_field_is_rejected_by_schema(tools, service):
    args = wrong_color()
    del args["category"]
    result = tools["create_ticket"].invoke(args)
    assert (
        '"status": "invalid_args"' in result
    )  # handle_validation_error trả JSON cho LLM tự sửa
    assert service.store.list_for_customer(WS, PHONE) == []


def test_ev06_summary_of_exactly_300_chars_is_accepted(tools):
    summary = "Đơn MM10001 giao sai màu; khách muốn đổi. "
    summary = (summary * 10)[:300]
    assert len(summary) == 300
    created_id(tools["create_ticket"].invoke(wrong_color(summary=summary)))


# EV-TICKET-07 ------------------------------------------------------------------------------
def test_ev07_customer_with_many_tickets_gets_the_right_one(tools, service, clock):
    color = created_id(tools["create_ticket"].invoke(wrong_color()))
    clock.advance(minutes=30)
    invoice = created_id(
        tools["create_ticket"].invoke(
            wrong_color(
                category="billing",
                priority="low",
                priority_reason="Yêu cầu hoá đơn, không ảnh hưởng nếu chậm vài ngày",
                summary="Khách cần xuất hoá đơn công ty (VAT) cho đơn MM10003; khách muốn nhận hoá đơn qua email.",
                related_order_or_booking="MM10003",
            )
        )
    )
    service.staff_update(WS, invoice, status=TicketStatus.IN_PROGRESS)

    listed = tools["list_tickets"].invoke({"phone": PHONE})
    by_id = {t["ticket_id"]: t for t in listed["data"]["tickets"]}
    assert set(by_id) == {color, invoice}
    assert (
        by_id[color]["status"] == "open" and by_id[invoice]["status"] == "in_progress"
    )
    assert "hoá đơn" in by_id[invoice]["summary"]  # LLM chọn theo nội dung summary
    assert listed["data"]["tickets"][0]["ticket_id"] == invoice  # mới nhất trước

    only = tools["list_tickets"].invoke(
        {"phone": PHONE, "related_order_or_booking": "mm10003"}
    )
    assert [t["ticket_id"] for t in only["data"]["tickets"]] == [invoice]
    open_only = tools["list_tickets"].invoke({"phone": PHONE, "status": "open"})
    assert [t["ticket_id"] for t in open_only["data"]["tickets"]] == [color]


def test_ev07_list_never_shows_other_customers(tools):
    tools["create_ticket"].invoke(wrong_color())
    result = tools["list_tickets"].invoke({"phone": OTHER_PHONE})
    assert result["data"]["tickets"] == []


# EV-TICKET-08 ------------------------------------------------------------------------------
def test_ev08_closed_to_open_is_blocked_for_agent_and_staff(tools, service):
    ticket_id = created_id(tools["create_ticket"].invoke(wrong_color()))
    for status in (
        TicketStatus.IN_PROGRESS,
        TicketStatus.RESOLVED,
        TicketStatus.CLOSED,
    ):
        service.staff_update(WS, ticket_id, status=status)

    agent_try = tools["update_ticket"].invoke(
        {"ticket_id": ticket_id, "phone": PHONE, "status": "open"}
    )
    assert (
        agent_try["status"] == "not_allowed"
        and agent_try["error_code"] == "INVALID_TRANSITION"
    )
    with pytest.raises(InvalidTransition):
        service.staff_update(WS, ticket_id, status=TicketStatus.OPEN)

    assert service.store.get(WS, ticket_id).status == TicketStatus.CLOSED
    blocked = service.store.blocked(WS)
    assert [(b.actor, b.from_status, b.to_status) for b in blocked] == [
        (Actor.AGENT, TicketStatus.CLOSED, TicketStatus.OPEN),
        (Actor.STAFF, TicketStatus.CLOSED, TicketStatus.OPEN),
    ]
    assert all(b.reason for b in blocked)


@pytest.mark.parametrize("target", ["in_progress", "waiting_customer", "open"])
def test_ev08_agent_cannot_move_open_ticket_anywhere(tools, service, target):
    ticket_id = created_id(tools["create_ticket"].invoke(wrong_color()))
    result = tools["update_ticket"].invoke(
        {"ticket_id": ticket_id, "phone": PHONE, "status": target}
    )
    if (
        target == "open"
    ):  # giữ nguyên trạng thái: không phải chuyển trạng thái, không chặn
        assert result["status"] == "done"
        assert service.store.blocked(WS) == []
    else:
        assert result["status"] == "not_allowed"
        assert len(service.store.blocked(WS)) == 1


def test_ev08_agent_may_resume_ticket_waiting_for_customer(tools, service):
    ticket_id = created_id(tools["create_ticket"].invoke(wrong_color()))
    service.staff_update(WS, ticket_id, status=TicketStatus.IN_PROGRESS)
    service.staff_update(
        WS, ticket_id, status=TicketStatus.WAITING_CUSTOMER, note="Cần ảnh bó hoa"
    )

    result = tools["update_ticket"].invoke(
        {
            "ticket_id": ticket_id,
            "phone": PHONE,
            "status": "in_progress",
            "note": "Khách đã gửi ảnh qua Zalo",
        }
    )
    assert result["status"] == "done"
    ticket = service.store.get(WS, ticket_id)
    assert ticket.status == TicketStatus.IN_PROGRESS
    assert "Khách đã gửi ảnh qua Zalo" in ticket.details
    assert service.store.blocked(WS) == []
