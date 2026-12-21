"""#90: a request the business did not implement in /meta gets a clear reply, a ticket offer and a smooth ticket flow.

- order / booking switched off -> fixed reply naming the request, the "Gặp nhân viên" button and the hotline / Zalo,
  then the customer's phone number goes to UC-03 to open a ticket (no second refusal);
- next to a request UC-03 runs anyway, UC-03 answers that one and the fixed reply follows (unless UC-03 already
  said it), with the same ticket offer;
- stock switched off -> UC-03's prompt lists it as not supported and check_stock is not offered;
- /meta unreadable (WorkspaceUnavailable) -> the "system under maintenance" reply, never "not supported".
"""

from __future__ import annotations

import json
from typing import Any

from orch_fakes import WS, FakeClassifier, FakeKB, FakeUC03, build, intent, last_ai

from agents.orchestrator import BizCareOrchestrator, FaqAnswerer
from agents.orchestrator.graph import TICKET_OFFER, WORKSPACE_UNAVAILABLE_REPLY
from agents.uc01_intent_extraction.router import build_plan
from agents.uc01_intent_extraction.schemas import Entities, Intent
from agents.uc01_intent_extraction.tenant import TenantProfile
from agents.uc01_intent_extraction.workflow import UC01Workflow
from agents.uc03_agent.prompt import build_uc03_system_prompt
from business_api.contract import BusinessMeta, Endpoint
from core.config import contact_phrase, workspace_contacts
from tools.schemas import build_arg_models
from tools.workspace import WorkspaceUnavailable

ORDER = {"label": "đơn hoa", "code_example": "MM10001"}
BOOKING = {"label": "lịch tư vấn", "code_example": "TV2001", "services": [{"id": "s", "label": "s"}]}
STOCK = {"label": "hoa tươi"}
# moc-mien-florist's widget.json (mock_apis/data) publishes both contacts.
CONTACTS = "hotline 0292 3 868 186 / Zalo 0939 868 186"
TICKET_REPLY = "Dạ em đã tạo phiếu hỗ trợ TK-0001, nhân viên sẽ liên hệ anh/chị sớm ạ."
MAINTENANCE = f"{WORKSPACE_UNAVAILABLE_REPLY} Anh/chị cũng có thể liên hệ {CONTACTS} ạ."


def _meta(**groups: Any) -> BusinessMeta:
    return BusinessMeta.model_validate(
        {"workspace_id": WS, "name": "Mộc Miên Florist", "industry": "florist", "locations": [], **groups}
    )


NO_ORDER = TenantProfile.from_meta(_meta(booking=BOOKING))
NO_BOOKING = TenantProfile.from_meta(_meta(order=ORDER))


def _next_step(orch: BizCareOrchestrator, session: str) -> str | None:
    return orch.memory.load_state(session).next_step


class SpyReviewer:
    def __init__(self) -> None:
        self.calls = 0

    def review(self, ctx: Any) -> Any:
        self.calls += 1
        raise AssertionError("a fixed reply skips the UC-08 reviewer")


# ---------------------------------------------------------------------- order switched off


def test_order_off_names_the_request_and_offers_ticket_button_and_contacts():
    orch, _, uc03 = build(intent(["order_status"], {"order_id": "MM10001"}), profile=NO_ORDER)

    res = orch.handle("Kiểm tra giúp em đơn MM10001", "unsup-order-1")

    assert not uc03.calls
    assert res.handler == "uc01"
    assert "Mộc Miên Florist chưa hỗ trợ tra cứu đơn hàng tự động qua kênh chat này" in res.reply
    assert "để lại số điện thoại" in res.reply
    assert '"Gặp nhân viên"' in res.reply
    assert CONTACTS in res.reply
    assert _next_step(orch, "unsup-order-1") == f"{TICKET_OFFER}order_status"
    trace = orch.traces[-1]
    assert trace["fast_path"]["kind"] == "unsupported_by_tenant"
    assert trace["unsupported"] == {
        "reason": "unsupported_by_tenant",
        "requests": ["order_status"],
        "ticket_offer": True,
    }


def test_fixed_reply_skips_the_reviewer():
    orch, _, _ = build(intent(["order_status"], {"order_id": "MM10001"}), profile=NO_ORDER, enable_reviewer=True)
    orch.reviewer = SpyReviewer()

    res = orch.handle("Đơn MM10001 của em sao rồi", "unsup-order-2")

    assert orch.reviewer.calls == 0
    assert "chưa hỗ trợ tra cứu đơn hàng" in res.reply


def test_phone_after_the_offer_opens_a_ticket_in_uc03_instead_of_refusing_again():
    uc03 = FakeUC03(reply=TICKET_REPLY)
    orch, _, _ = build(
        intent(["order_status"], {"order_id": "MM10001"}),
        # UC-01 reads the history: still the order question, now with a phone number.
        intent(["order_status"], {"order_id": "MM10001", "phone": "0901234567"}),
        profile=NO_ORDER,
        uc03=uc03,
    )
    orch.handle("Kiểm tra giúp em đơn MM10001", "unsup-order-3")

    res = orch.handle("0901234567", "unsup-order-3")

    assert res.handler == "uc03"
    assert res.reply == TICKET_REPLY
    assert "chưa hỗ trợ" not in res.reply
    hint = uc03.calls[0]["intent_hint"]
    assert "create_ticket" in hint
    assert "tra cứu đơn hàng" in hint
    assert "missing_fields" not in hint  # the bare-phone classification is not passed on
    assert _next_step(orch, "unsup-order-3") is None  # UC-03 ran: the offer is used up
    assert orch.traces[-1]["unsupported"] == {"ticket_follow_up": True, "requests": ["order_status"]}


def test_phone_found_in_the_text_counts_when_uc01_missed_it():
    uc03 = FakeUC03(reply=TICKET_REPLY)
    orch, _, _ = build(
        intent(["order_status"], {"order_id": "MM10001"}),
        intent(["chitchat"]),
        profile=NO_ORDER,
        uc03=uc03,
    )
    orch.handle("Kiểm tra giúp em đơn MM10001", "unsup-order-4")

    res = orch.handle("ok sđt em 0901 234 567 nhé", "unsup-order-4")

    assert res.handler == "uc03"
    assert len(uc03.calls) == 1


def test_phone_in_the_first_message_does_not_open_a_ticket_unasked():
    orch, _, uc03 = build(
        intent(["order_status"], {"order_id": "MM10001", "phone": "0901234567"}),
        profile=NO_ORDER,
    )

    res = orch.handle("Đơn MM10001 sđt 0901234567 giao chưa ạ", "unsup-order-5")

    assert not uc03.calls
    assert "chưa hỗ trợ tra cứu đơn hàng" in res.reply


def test_the_offer_lasts_one_turn():
    orch, _, uc03 = build(
        intent(["order_status"], {"order_id": "MM10001"}),
        intent(["chitchat"]),
        intent(["order_status"], {"phone": "0901234567"}),
        profile=NO_ORDER,
    )
    orch.handle("Kiểm tra giúp em đơn MM10001", "unsup-order-6")
    orch.handle("Cảm ơn shop", "unsup-order-6")
    assert _next_step(orch, "unsup-order-6") is None

    orch.handle("0901234567", "unsup-order-6")

    assert not uc03.calls  # no open offer any more: answered by the fixed reply again


def test_a_knowledge_question_with_a_phone_is_not_a_ticket_answer():
    orch, _, uc03 = build(
        intent(["order_status"], {"order_id": "MM10001"}),
        intent(["faq"], {"phone": "0901234567"}),
        profile=NO_ORDER,
        faq=FaqAnswerer(factory=FakeKB),
    )
    orch.handle("Kiểm tra giúp em đơn MM10001", "unsup-order-7")

    res = orch.handle("Phí giao bao nhiêu, sđt em 0901234567", "unsup-order-7")

    assert res.handler == "uc02"
    assert not uc03.calls


# ---------------------------------------------------------------------- booking switched off


def test_booking_off_next_to_a_supported_order_lookup():
    uc03 = FakeUC03(reply="Dạ đơn MM10001 đang giao ạ.")
    orch, _, _ = build(
        intent(
            ["order_status", "booking"],
            {"order_id": "MM10001", "phone": "0901234567", "date_time": "2026-12-20 09:00"},
        ),
        profile=NO_BOOKING,
        uc03=uc03,
    )

    res = orch.handle("Đơn MM10001 sđt 0901234567 sao rồi, và đặt lịch tư vấn sáng mai", "unsup-booking-1")

    assert res.handler == "uc03"
    # UC-03 answers the order and leaves the booking part to the fixed reply that follows its answer.
    assert "yêu cầu đặt lịch hẹn: chat chưa xử lý được" in uc03.calls[0]["intent_hint"]
    assert res.reply.startswith("Dạ đơn MM10001 đang giao ạ.\n\n")
    assert "chưa hỗ trợ đặt lịch hẹn tự động qua kênh chat này" in res.reply
    stored = last_ai(orch, "unsup-booking-1")  # one AI message for the turn in memory (phones masked)
    assert stored.startswith("Dạ đơn MM10001 đang giao ạ.")
    assert "chưa hỗ trợ đặt lịch hẹn" in stored
    assert _next_step(orch, "unsup-booking-1") == f"{TICKET_OFFER}booking"


def test_no_second_paragraph_when_uc03_already_said_it_is_not_supported():
    said = "Dạ đơn MM10001 đang giao ạ. Riêng đặt lịch thì tiệm chưa hỗ trợ qua chat, anh/chị để lại SĐT giúp em nhé."
    orch, _, _ = build(
        intent(
            ["order_status", "booking"],
            {"order_id": "MM10001", "phone": "0901234567", "date_time": "2026-12-20 09:00"},
        ),
        profile=NO_BOOKING,
        uc03=FakeUC03(reply=said),
    )

    res = orch.handle("Đơn MM10001 sđt 0901234567 sao rồi, và đặt lịch tư vấn sáng mai", "unsup-booking-5")

    assert res.reply == said
    assert _next_step(orch, "unsup-booking-5") == f"{TICKET_OFFER}booking"


def test_booking_off_with_an_order_and_a_faq_puts_the_fixed_reply_after_uc03():
    uc03 = FakeUC03(reply="Dạ đơn MM10001 đang giao ạ.")
    orch, _, _ = build(
        intent(["order_status", "booking", "faq"], {"order_id": "MM10001", "phone": "0901234567"}),
        profile=NO_BOOKING,
        uc03=uc03,
        faq=FaqAnswerer(factory=FakeKB),
    )

    res = orch.handle("Đơn MM10001 sđt 0901234567 sao rồi, đặt lịch tư vấn, phí giao bao nhiêu?", "unsup-booking-4")

    assert orch.traces[-1]["nodes"][2]["node"] == "multi_intent"
    assert "yêu cầu đặt lịch hẹn: chat chưa xử lý được" in uc03.calls[0]["intent_hint"]
    order = res.reply.index("Dạ đơn MM10001 đang giao ạ.")
    assert order < res.reply.index("chưa hỗ trợ đặt lịch hẹn tự động") < res.reply.index("30.000đ")
    assert res.reply.count("chưa hỗ trợ") == 1
    assert _next_step(orch, "unsup-booking-4") == f"{TICKET_OFFER}booking"


def test_booking_off_next_to_a_faq_runs_the_knowledge_base_only():
    orch, _, uc03 = build(
        intent(["booking", "faq"], {"date_time": "2026-12-20 09:00"}),
        profile=NO_BOOKING,
        faq=FaqAnswerer(factory=FakeKB),
    )

    res = orch.handle("Đặt lịch tư vấn sáng mai, phí giao bao nhiêu?", "unsup-booking-2")

    assert not uc03.calls
    assert res.handler == "uc02"
    assert "chưa hỗ trợ đặt lịch hẹn" in res.reply
    assert "30.000đ" in res.reply
    assert res.reply.count("chưa hỗ trợ") == 1
    assert _next_step(orch, "unsup-booking-2") == f"{TICKET_OFFER}booking"


def test_reschedule_and_booking_off_are_named_in_one_sentence():
    orch, _, _ = build(
        intent(["booking", "reschedule_cancel"], {"booking_id": "TV2001", "phone": "0901234567"}),
        profile=NO_BOOKING,
    )

    res = orch.handle("Đặt lịch mới và huỷ lịch TV2001", "unsup-booking-3")

    assert "chưa hỗ trợ đặt lịch hẹn và đổi / huỷ lịch hẹn tự động" in res.reply
    assert res.reply.count("chưa hỗ trợ") == 1


# ---------------------------------------------------------------------- stock switched off


def test_stock_off_is_listed_as_unsupported_in_the_uc03_prompt_and_check_stock_is_not_offered():
    meta = _meta(order=ORDER, booking=BOOKING)

    prompt = build_uc03_system_prompt(meta, today="2026-12-19", contacts=CONTACTS)

    assert "Not supported automatically in this chat: kiểm tra tồn kho." in prompt
    assert "Gặp nhân viên" in prompt
    assert CONTACTS in prompt
    assert "create_ticket" in prompt
    assert Endpoint.CHECK_STOCK not in build_arg_models(meta)


def test_every_missing_group_is_listed_and_a_full_meta_lists_none():
    bare = build_uc03_system_prompt(_meta(), today="2026-12-19")
    full = build_uc03_system_prompt(_meta(order=ORDER, booking=BOOKING, stock=STOCK), today="2026-12-19")

    assert "tra cứu đơn hàng, đặt / đổi / huỷ lịch hẹn, kiểm tra tồn kho" in bare
    assert "business's contacts" not in bare  # no contacts passed: none mentioned
    assert "Not supported" not in full


# ---------------------------------------------------------------------- /meta unreadable != not implemented


def test_build_plan_tells_unreadable_meta_from_a_missing_group():
    import dataclasses

    down = dataclasses.replace(NO_ORDER, meta_unavailable=True)
    entities = Entities(order_id="MM10001")

    assert build_plan([Intent.ORDER_STATUS], Intent.ORDER_STATUS, entities, NO_ORDER)[0].reason == (
        "unsupported_by_tenant"
    )
    assert build_plan([Intent.ORDER_STATUS], Intent.ORDER_STATUS, entities, down)[0].reason == ("workspace_unavailable")


def _orch_with_unreadable_meta(*outs: Any, uc03: FakeUC03 | None = None) -> tuple[BizCareOrchestrator, FakeUC03]:
    def down(_ws: str) -> TenantProfile:
        raise WorkspaceUnavailable("Business API offline")

    uc03 = uc03 or FakeUC03()
    traces: list[dict] = []
    orch = BizCareOrchestrator(
        WS,
        enable_reviewer=False,
        uc01=UC01Workflow(classifier=FakeClassifier(*outs), profile_loader=down, ticket_creator=lambda *a: {}),
        uc03_factory=uc03,
        faq=FaqAnswerer(factory=None),
        trace_writer=lambda _ws, rec: traces.append(rec),
    )
    orch.traces = traces
    return orch, uc03


def test_unreadable_meta_gets_the_maintenance_reply_not_unsupported():
    orch, uc03 = _orch_with_unreadable_meta(intent(["order_status"], {"order_id": "MM10001"}))

    res = orch.handle("Kiểm tra giúp em đơn MM10001", "meta-down-1")

    assert not uc03.calls
    assert res.reply == MAINTENANCE
    assert "chưa hỗ trợ" not in res.reply
    assert orch.traces[-1]["unsupported"]["reason"] == "workspace_unavailable"
    # The maintenance reply asks for a phone number too: the next one opens a ticket.
    assert _next_step(orch, "meta-down-1") == f"{TICKET_OFFER}order_status"


def test_unreadable_meta_next_to_a_complaint_still_lets_uc03_open_the_ticket():
    uc03 = FakeUC03(reply=TICKET_REPLY)
    orch, _ = _orch_with_unreadable_meta(
        intent(["order_status", "complaint"], {"order_id": "MM10001", "phone": "0901234567"}, "negative"),
        uc03=uc03,
    )

    res = orch.handle("Hoa giao trễ, kiểm tra đơn MM10001 giúp em, sđt 0901234567", "meta-down-2")

    assert len(uc03.calls) == 1
    assert "yêu cầu tra cứu đơn hàng: chat chưa xử lý được" in uc03.calls[0]["intent_hint"]
    assert res.reply == f"{TICKET_REPLY}\n\n{MAINTENANCE}"
    assert "chưa hỗ trợ" not in res.reply


def test_unreadable_meta_is_not_called_unsupported_in_the_uc03_prompt():
    prompt = build_uc03_system_prompt(_meta(), today="2026-12-19", contacts=CONTACTS, meta_unavailable=True)

    assert "Not supported" not in prompt


# ---------------------------------------------------------------------- contacts from the portal (widget.json)


def test_contact_phrase_reads_the_published_hotline_and_zalo(tmp_path, monkeypatch):
    assert contact_phrase(WS) == CONTACTS
    assert contact_phrase("iron-viet-fitness") == "hotline 1900 8686 88"  # no Zalo published

    (tmp_path / "new-shop").mkdir()
    (tmp_path / "new-shop" / "widget.json").write_text(json.dumps({"zalo": " 0911 222 333 "}), encoding="utf-8")
    monkeypatch.setenv("WORKSPACE_CONFIG_DIR", str(tmp_path))
    assert contact_phrase("new-shop") == "Zalo 0911 222 333"
    assert contact_phrase("no-widget") == ""
    assert workspace_contacts("../escape") == {}
