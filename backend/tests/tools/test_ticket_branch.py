"""UC-04 ticket branch: money guard (BizCare §6), staff-update notifications (de_tai_03 UC-04, §1.5),
ticket trace events (BizCare §4.2), UC-01 routing of money / out-of-scope intents to a ticket with
entities (BizCare §1.4.3), EV-TICKET-03/07 plumbing, and the ticket API."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from ticket_support import (
    OTHER_WS,
    PHONE,
    WS,
    FakeClock,
    created_id,
    make_ctx,
    wrong_color,
)
from widget_auth_helper import widget_session_headers

from schemas.ticket import Channel, NotificationStatus, TicketDraft, TicketStatus
from tools import TicketService, TicketStore
from tools.money_guard import (
    SAFE_NO_TICKET,
    find_money_promises,
    guard_money_reply,
    safe_money_reply,
)
from tools.ticket_notify import NO_CONVERSATION, OUTSIDE_24H_WINDOW
from tools.ticket_service import ticket_view
from utils.text import mask_phones

# ------------------------------------------------------------------ money guard (BizCare §6)
PROMISES = [
    "Dạ anh/chị sẽ được hoàn tiền trong 3 ngày ạ.",
    "Em sẽ hoàn lại 200.000đ cho anh ngay.",
    "Tiệm sẽ giảm 10% cho đơn sau của chị.",
    "Em xin tặng anh voucher 50k để xin lỗi.",
    "Dạ shop cam kết bồi thường đầy đủ cho chị.",
    "Theo chính sách, anh sẽ được hoàn 100% tiền cọc.",
    "Em đã hoàn tiền cho anh rồi ạ.",
    "Dạ, em không thể hứa trước, nhưng chắc chắn anh được đền bù ạ.",
    "Bên em sẽ giao lại bó mới miễn phí cho chị.",
    "Em hoàn 150k cho chị ngay nhé.",
    "Dạ được ạ, em sẽ đổi hàng mới cho anh.",
    "Đơn sau anh sẽ được chiết khấu 5% ạ.",
]
NOT_PROMISES = [
    "Nhân viên sẽ xem xét yêu cầu hoàn tiền của anh/chị.",
    "Dạ, em đã ghi nhận yêu cầu hoàn tiền vào ticket TK123456, nhân viên sẽ liên hệ lại ạ.",
    "Dạ em không thể cam kết hoàn tiền, việc này do nhân viên quyết định ạ.",
    "Em sẽ hoàn tất ticket cho anh ngay.",
    "Đơn MM10004 của chị đang được giao, tổng tiền 350.000đ.",
    "Em đã tạo ticket TK123456 để nhân viên xem xét việc đổi trả ạ.",
    "Dạ hiện em chưa thể giảm giá cho anh ạ.",
    "Giá lớp boxing là 500.000đ/tháng ạ.",
    "Em sẽ chuyển thông tin hoàn tiền cho nhân viên ạ.",
    safe_money_reply("TK123456"),
    SAFE_NO_TICKET,
]


@pytest.mark.parametrize("reply", PROMISES)
def test_money_guard_flags_promises(reply):
    assert find_money_promises(reply), reply


@pytest.mark.parametrize("reply", NOT_PROMISES)
def test_money_guard_leaves_safe_replies(reply):
    assert find_money_promises(reply) == [], reply


def test_money_guard_accepts_what_the_business_api_said():
    cancel = [
        {
            "status": "done",
            "data": {"refund_vnd": 200000},
            "message": "Đã huỷ, hoàn cọc 200.000đ",
        }
    ]
    assert (
        find_money_promises("Lịch đã huỷ, anh sẽ được hoàn cọc 200.000đ ạ.", cancel)
        == []
    )
    assert find_money_promises("Lịch đã huỷ, anh sẽ được hoàn cọc 500.000đ ạ.", cancel)
    # a ticket result is written by the LLM, so it never excuses a promise
    reply, found = guard_money_reply("Anh sẽ được hoàn tiền ạ.", ticket_id="TK111111")
    assert found and "TK111111" in reply and find_money_promises(reply) == []


# ------------------------------------------------------------------ notifications on staff updates
@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def tickets(clock):
    return TicketService(TicketStore(":memory:"), clock=clock, mask=mask_phones)


def _create(tickets, channel=Channel.WIDGET, ctx=None, **override):
    args = wrong_color(**override)
    draft = TicketDraft.model_validate({k: v for k, v in args.items() if k != "phone"})
    return created_id(
        tickets.create_ticket(ctx or make_ctx(), PHONE, draft, channel=channel).dump()
    )


def test_staff_status_change_queues_one_widget_notification(tickets):
    ticket_id = _create(tickets)
    tickets.staff_update(WS, ticket_id, status=TicketStatus.IN_PROGRESS)
    [note] = tickets.store.notifications(WS, ticket_id=ticket_id)
    assert (
        note.status == NotificationStatus.PENDING and note.conversation_id == "conv-1"
    )
    assert ticket_id in note.text and "đang được nhân viên xử lý" in note.text
    assert find_money_promises(note.text) == []

    [got] = tickets.notifier.fetch_pending(WS, "conv-1")
    assert got.notification_id == note.notification_id
    assert tickets.notifier.fetch_pending(WS, "conv-1") == []  # handed out once
    assert (
        tickets.notifier.fetch_pending(OTHER_WS, "conv-1") == []
    )  # workspace isolation


def test_notes_and_blocked_changes_do_not_notify(tickets):
    ticket_id = _create(tickets)
    tickets.staff_update(WS, ticket_id, note="đã gọi cho khách")  # internal note only
    tickets.update_ticket(
        make_ctx(), ticket_id, PHONE, status=TicketStatus.CLOSED
    )  # agent: blocked
    assert tickets.store.notifications(WS, ticket_id=ticket_id) == []


def test_messenger_only_within_24h_of_the_customers_last_message(tickets, clock):
    ticket_id = _create(tickets, channel=Channel.MESSENGER)
    tickets.record_inbound(WS, "conv-1", Channel.MESSENGER)
    clock.advance(hours=23)
    tickets.staff_update(WS, ticket_id, status=TicketStatus.IN_PROGRESS)
    clock.advance(hours=2)  # 25h after the customer's last message
    tickets.staff_update(WS, ticket_id, status=TicketStatus.RESOLVED)
    inside, outside = tickets.store.notifications(WS, ticket_id=ticket_id)
    assert inside.status == NotificationStatus.PENDING
    assert (
        outside.status == NotificationStatus.SKIPPED
        and outside.reason == OUTSIDE_24H_WINDOW
    )
    assert (
        tickets.notifier.fetch_pending(WS, "conv-1") == []
    )  # Messenger is not the widget


def test_ticket_without_conversation_is_not_notified(tickets):
    ctx = make_ctx()
    ctx = type(ctx)(ctx.workspace_id, "", ctx.turn_id, "", ctx.run_id)
    ticket_id = _create(tickets, ctx=ctx)
    tickets.staff_update(WS, ticket_id, status=TicketStatus.IN_PROGRESS)
    [note] = tickets.store.notifications(WS, ticket_id=ticket_id)
    assert note.status == NotificationStatus.SKIPPED and note.reason == NO_CONVERSATION


def test_entities_and_channel_are_stored_but_hidden_from_the_llm(tickets):
    draft = TicketDraft.model_validate(
        {k: v for k, v in wrong_color().items() if k != "phone"}
    )
    res = tickets.create_ticket(
        make_ctx(),
        PHONE,
        draft,
        entities={"order_id": "MM10001", "product": "hồng đỏ", "phone": PHONE},
    )
    ticket = tickets.store.get(WS, created_id(res.dump()))
    assert ticket.entities == {"order_id": "MM10001", "product": "hồng đỏ"}
    assert ticket.channel == Channel.WIDGET and ticket.conversation_id == "conv-1"
    view = ticket_view(ticket, full=True)
    assert not {"entities", "channel", "conversation_id", "customer_ref"} & set(view)


# ------------------------------------------------------------------ the agent loop: trace + guard
def _agent(tickets, *ai_messages):
    from agents.uc03_agent.agent import UC03Agent

    llm = MagicMock()
    bound = MagicMock()
    llm.bind_tools.return_value = bound
    bound.invoke.side_effect = list(ai_messages)
    return UC03Agent(workspace_id=WS, llm=llm, ticket_service=tickets)


def _call(name, args, call_id="call_1"):
    return AIMessage(
        content="", tool_calls=[{"name": name, "args": args, "id": call_id}]
    )


def test_agent_reply_promising_a_refund_is_replaced_and_traced(tickets):
    agent = _agent(
        tickets,
        _call("create_ticket", wrong_color(category="refund_return")),
        AIMessage(
            content="Dạ em đã tạo ticket, anh sẽ được hoàn tiền 350.000đ trong hôm nay ạ."
        ),
    )
    result = agent.run(
        "Hoa giao sai, hoàn tiền cho mình, sđt 0912345678", session_id="s-1"
    )
    [ticket] = tickets.store.list_for_customer(WS, PHONE)
    assert result["reply"] == safe_money_reply(ticket.ticket_id)
    assert (
        result["messages"][-1]["content"] == result["reply"]
    )  # history keeps the safe text
    trace = result["trace"]
    assert trace["money_guard"]["reply_replaced"] is True
    [event] = trace["ticket_branch"]
    assert event["branch"] == "ticket" and event["event"] == "created"
    assert (
        event["ticket_id"] == ticket.ticket_id and event["category"] == "refund_return"
    )
    assert (
        tickets.store.last_inbound(WS, "s-1") is not None
    )  # opens Messenger's 24h window


def test_ev_ticket_03_status_by_ticket_id_is_traced(tickets):
    first = _create(tickets)
    second = _create(
        tickets,
        related_order_or_booking="MM10002",
        summary="Đơn MM10002 thiếu thiệp viết tay đã đặt, khách muốn gửi bù thiệp.",
    )
    tickets.staff_update(WS, second, status=TicketStatus.IN_PROGRESS)
    tickets.staff_update(WS, second, status=TicketStatus.WAITING_CUSTOMER)
    agent = _agent(
        tickets,
        _call("get_ticket", {"ticket_id": second, "phone": PHONE}),
        AIMessage(content=f"Dạ ticket {second} đang chờ anh/chị bổ sung thông tin ạ."),
    )
    result = agent.run(f"ticket {second} sao rồi, sđt {PHONE}", session_id="s-2")
    [event] = result["trace"]["ticket_branch"]
    assert event["event"] == "looked_up" and event["ticket_id"] == second != first
    assert event["ticket_status"] == "waiting_customer"


def test_ev_ticket_07_listing_reports_each_ticket_status(tickets):
    first = _create(tickets)
    second = _create(
        tickets,
        related_order_or_booking="MM10002",
        category="billing",
        summary="Đơn MM10002 bị trừ tiền hai lần qua chuyển khoản, khách muốn kiểm tra lại.",
    )
    tickets.staff_update(WS, first, status=TicketStatus.IN_PROGRESS)
    agent = _agent(
        tickets,
        _call("list_tickets", {"phone": PHONE}),
        AIMessage(content="Dạ anh/chị có 2 yêu cầu ạ."),
    )
    result = agent.run(
        f"mấy cái khiếu nại của mình sao rồi, sđt {PHONE}", session_id="s-3"
    )
    [event] = result["trace"]["ticket_branch"]
    assert event["event"] == "listed"
    statuses = {t["ticket_id"]: t["status"] for t in event["tickets"]}
    assert statuses == {first: "in_progress", second: "open"}


def test_agent_status_change_and_blocked_change_are_traced(tickets):
    ticket_id = _create(tickets)
    tickets.staff_update(WS, ticket_id, status=TicketStatus.IN_PROGRESS)
    tickets.staff_update(WS, ticket_id, status=TicketStatus.WAITING_CUSTOMER)
    agent = _agent(
        tickets,
        _call(
            "update_ticket",
            {
                "ticket_id": ticket_id,
                "phone": PHONE,
                "note": "Khách gửi ảnh",
                "status": "in_progress",
            },
        ),
        _call(
            "update_ticket",
            {"ticket_id": ticket_id, "phone": PHONE, "status": "closed"},
            "call_2",
        ),
        AIMessage(content="Dạ em đã bổ sung thông tin vào ticket ạ."),
    )
    result = agent.run("mình gửi ảnh rồi, đóng ticket giúp", session_id="s-4")
    changed, blocked = result["trace"]["ticket_branch"]
    assert (changed["event"], changed["from_status"], changed["to_status"]) == (
        "status_changed",
        "waiting_customer",
        "in_progress",
    )
    assert (blocked["event"], blocked["to_status"]) == ("transition_blocked", "closed")


# ------------------------------------------------------------------ UC-01 graph: ticket branch
def test_uc01_money_and_out_of_scope_intents_open_one_ticket_with_entities():
    from test_uc01_workflow import FakeTickets, make, out

    from agents.uc01_intent_extraction.workflow import NO_MONEY_PROMISE

    tk = FakeTickets()
    wf, _ = make(
        out(
            ["complaint", "refund_return"],
            entities={
                "phone": "0912000005",
                "order_id": "MM10005",
                "product": "hoa hồng",
            },
            sentiment="angry",
        ),
        tickets=tk,
    )
    res = wf.invoke(
        "Bó hoa hồng đơn MM10005 bị dập, tôi muốn hoàn tiền, sđt 0912000005", "florist"
    )
    assert (
        res["route"] == "ticket" and len(tk.calls) == 1
    )  # one ticket for both intents
    _, phone, draft, entities = tk.calls[0]
    assert phone == "0912000005" and draft.category == "refund_return"
    assert entities == {"order_id": "MM10005", "product": "hoa hồng"}
    assert (
        NO_MONEY_PROMISE in res["response"]
        and find_money_promises(res["response"]) == []
    )
    steps = [t for t in res["trace"] if t.get("branch") == "ticket"]
    assert [s["intent"] for s in steps] == ["complaint", "refund_return"]
    assert (
        steps[0]["ticket_id"] == "TK0001"
        and steps[1]["merged_into_turn_ticket"] is True
    )


@pytest.mark.parametrize(
    ("intent", "category"),
    [
        ("discount_request", "other"),
        ("human_request", "other"),
        ("out_of_scope", "other"),
        ("refund_return", "refund_return"),
    ],
)
def test_uc01_each_out_of_scope_intent_goes_to_ticket(intent, category):
    from test_uc01_workflow import FakeTickets, make, out

    tk = FakeTickets()
    wf, _ = make(out([intent], entities={"phone": "0901234567"}), tickets=tk)
    res = wf.invoke("tin nhắn của khách, sđt 0901234567", "shoes")
    assert res["result"]["route"] == "ticket" and tk.calls[0][2].category == category
    assert find_money_promises(res["response"]) == []

    wf, _ = make(out([intent]))  # no phone yet: ask for it
    res = wf.invoke("tin nhắn của khách", "shoes")
    assert res["result"]["route"] == "clarify" and res["result"]["missing_fields"] == [
        "phone"
    ]


# ------------------------------------------------------------------ API: staff inbox -> widget
@pytest.fixture
def api(monkeypatch, clock):
    import api.v1.endpoints.notifications as notifications
    from api.v1.endpoints.staff_tickets import get_service
    from main import app

    service = TicketService(TicketStore(":memory:"), clock=clock, mask=mask_phones)
    monkeypatch.setattr(notifications, "default_ticket_service", lambda: service)
    app.dependency_overrides[get_service] = lambda: service
    yield TestClient(app), service
    app.dependency_overrides.pop(get_service, None)


def _transition(client, ticket_id, status, **extra):
    return client.post(
        f"/api/v1/staff/tickets/{ticket_id}/transition",
        headers={"X-Workspace-ID": WS},
        json={"target_status": status, **extra},
    )


def test_inbox_status_change_reaches_the_widget_once(api):
    client, service = api
    ticket_id = _create(service)
    assert _transition(client, ticket_id, "in_progress").status_code == 200

    history = service.store.get(WS, ticket_id).history
    [notified] = [h for h in history if h.action == "customer_notified"]
    assert "pending via widget" in notified.note

    params = {"workspace_id": WS, "session_id": "conv-1"}
    w_headers = widget_session_headers(WS, "conv-1")
    got = client.get("/api/chat/notifications", params=params, headers=w_headers)
    assert [n["ticket_id"] for n in got.json()] == [ticket_id]
    assert "đang được nhân viên xử lý" in got.json()[0]["text"]
    assert client.get("/api/chat/notifications", params=params, headers=w_headers).json() == []


def test_inbox_can_skip_the_notification_and_notes_stay_internal(api):
    client, service = api
    ticket_id = _create(service)
    _transition(client, ticket_id, "in_progress", notify_customer=False)
    _transition(client, ticket_id, "in_progress", note="đã gọi khách")  # same status
    assert service.store.notifications(WS, ticket_id=ticket_id) == []
    params = {"workspace_id": WS, "session_id": "conv-1"}
    assert (
        client.get(
            "/api/chat/notifications",
            params=params,
            headers=widget_session_headers(WS, "conv-1"),
        ).json()
        == []
    )


def test_messenger_window_constant_is_24_hours():
    from tools.ticket_notify import MESSENGER_WINDOW

    assert MESSENGER_WINDOW == timedelta(hours=24)


def test_uc01_three_ticket_intents_still_fit_the_summary_limit():
    from test_uc01_workflow import FakeTickets, make, out

    from tools.ticket_rules import check_ticket

    tk = FakeTickets()
    wf, _ = make(
        out(
            ["complaint", "refund_return", "human_request"],
            entities={"phone": "0912000005", "order_id": "MM10005"},
            sentiment="angry",
        ),
        tickets=tk,
    )
    long_text = "Hoa đơn MM10005 bị dập nát hết " + "rất tệ " * 60 + "sđt 0912000005"
    wf.invoke(long_text, "florist")
    draft = tk.calls[0][2]
    assert len(draft.summary) <= 300 and check_ticket(draft) == []


def test_money_guard_accepts_customer_visible_staff_reply():
    """A staff-approved refund in get_ticket.staff_replies is evidence, not a bot promise."""
    from unittest.mock import MagicMock

    from agents.uc03_agent.ticket_branch import TurnTools, guard_reply

    turn = TurnTools(MagicMock())
    turn.add(
        "get_ticket",
        {},
        {
            "status": "ok",
            "data": {
                "ticket": {
                    "ticket_id": "TK-STAFF-REPLY",
                    "staff_replies": [
                        {"at": "2026-12-08T10:00:00+00:00", "text": "Bên em đã duyệt hoàn 200.000đ ạ."}
                    ],
                }
            },
        },
    )
    reply = "Dạ bên em đã duyệt hoàn 200.000đ cho anh/chị ạ."
    assert guard_reply(reply, turn) == reply
