"""The main workflow (agents/orchestrator) running offline: UC-01 uses a fake classifier, UC-03 is a fake agent writing
to the real conversation memory, with a real SQLite checkpointer (conftest's temp folder).

Checks: UC-01 -> UC-02/UC-03 routing, passing the intent hint, the staff review step (interrupt/resume),
surviving restarts, and UC-06 memory matching what the customer actually saw.
"""

from __future__ import annotations

import pytest
from langchain_core.messages import HumanMessage
from orch_fakes import WS, FakeKB, FakeUC03, build, complaint, intent, last_ai

from agents.orchestrator import HOLDING_REPLY, NO_INFO_REPLY, FaqAnswerer, ReviewStatus
from agents.orchestrator.graph import REJECTED_REPLY
from memory.checkpoint import close_all_checkpointers

# ---------------------------------------------------------------------- định tuyến


def test_order_status_goes_to_uc03_with_intent_hint():
    orch, _, uc03 = build(intent(["order_status"], {"order_id": "MM10131", "phone": "0393826437"}))
    res = orch.handle("Đơn MM10131 sđt 0393826437 tới đâu rồi", "s1")
    assert res.handler == "uc03" and res.review_status is None
    assert res.reply == uc03.reply and res.tool_calls_count == 1
    assert res.intent["primary_intent"] == "order_status" and res.intent["route"] == "lookup"
    assert "primary_intent=order_status" in uc03.calls[0]["intent_hint"]
    assert uc03.calls[0]["message"].startswith("Đơn MM10131")  # UC-03 nhận tin nhắn gốc, không phải bản đã che


def test_faq_without_uc02_agent_says_no_info_and_is_remembered():
    orch, _, uc03 = build(intent(["faq"]))
    res = orch.handle("Shop mở cửa mấy giờ?", "s2")
    assert (res.handler, res.reply) == ("uc02", NO_INFO_REPLY)
    assert not uc03.calls
    msgs = orch.memory.load_messages("s2")
    assert isinstance(msgs[-2], HumanMessage) and msgs[-1].content == NO_INFO_REPLY
    assert orch.memory.load_state("s2").primary_intent == "faq"


def test_faq_with_uc02_agent_appends_citations():
    orch, _, _ = build(intent(["pricing"]), faq=FaqAnswerer(factory=FakeKB))
    res = orch.handle("Phí ship nội thành bao nhiêu?", "s3")
    assert res.handler == "uc02"
    assert "30.000đ" in res.reply and "Nguồn:" in res.reply and "chinh-sach-giao-hang.md" in res.reply


def test_classification_failure_answers_from_uc01():
    boom = RuntimeError("model down")
    orch, _, uc03 = build(boom, boom, boom)
    res = orch.handle("ádfgh", "s4")
    assert res.handler == "uc01" and res.intent is None and res.reply
    assert not uc03.calls


def test_pending_write_confirmation_skips_classification():
    uc03 = FakeUC03(reply="Anh/chị xác nhận đổi lịch sang 14:00 nhé?", awaiting=True)
    orch, clf, _ = build(
        intent(["reschedule_cancel"], {"booking_id": "TV2003", "phone": "0939111222"}),
        uc03=uc03,
    )
    orch.handle("Đổi lịch TV2003 sđt 0939111222 sang 14h", "s5")
    uc03.reply, uc03.awaiting = "Dạ đã đổi lịch xong ạ.", False
    res = orch.handle("ok em", "s5")
    assert len(clf.calls) == 1  # lượt "ok em" không qua UC-01
    assert res.handler == "uc03" and res.reply == "Dạ đã đổi lịch xong ạ."


def test_pending_write_rejection_skips_classification():
    uc03 = FakeUC03(reply="Anh/chị xác nhận đặt đơn này không?", awaiting=True)
    orch, clf, _ = build(
        intent(["order_create"], {}),
        uc03=uc03,
    )
    orch.handle("Đặt giúp mình 1 bó BH01", "s5-rej")
    uc03.reply, uc03.awaiting = "Dạ em đã huỷ thao tác đặt đơn ạ.", False
    res = orch.handle("thôi không đặt nữa", "s5-rej")
    assert len(clf.calls) == 1  # lượt từ chối rõ không qua UC-01
    assert res.handler == "uc03" and res.awaiting_confirmation is False


def test_pending_write_side_faq_routes_to_uc02_and_preserves_confirmation():
    uc03 = FakeUC03(reply="Anh/chị xác nhận đặt 1 bó BH01 không?", awaiting=True)
    orch, clf, _ = build(
        intent(["order_create"], {}),
        intent(["pricing"], {}),
        uc03=uc03,
        faq=FaqAnswerer(factory=FakeKB),
    )
    # Turn 1: creates pending write awaiting confirmation
    t1 = orch.handle("Đặt giúp mình 1 bó BH01 giao Cái Răng", "s5-faq")
    assert t1.awaiting_confirmation is True
    assert orch.memory.load_state("s5-faq").next_step == "awaiting_confirmation:act-1"

    # Turn 2: customer asks a side FAQ question instead of yes/no -> goes through UC-01 -> UC-02 RAG
    t2 = orch.handle("Phí ship qua Cái Răng bao nhiêu vậy em?", "s5-faq")
    assert len(clf.calls) == 2
    assert t2.handler == "uc02"
    assert "30.000đ" in t2.reply
    assert "xác nhận" in t2.reply.lower()
    assert t2.citations
    assert t2.awaiting_confirmation is True
    assert t2.confirmation_actions == ["Đồng ý", "Không đồng ý"]
    assert orch.memory.load_state("s5-faq").next_step == "awaiting_confirmation:act-1"

    # Turn 3: customer now confirms -> skips UC-01 and commits directly in UC-03
    uc03.reply, uc03.awaiting = "Dạ em đã lên đơn xong ạ.", False
    t3 = orch.handle("ok em", "s5-faq")
    assert len(clf.calls) == 2  # Turn 3 bypassed UC-01
    assert t3.handler == "uc03"
    assert t3.reply == "Dạ em đã lên đơn xong ạ."
    assert t3.awaiting_confirmation is False


def test_history_is_passed_to_uc01():
    orch, clf, _ = build(
        intent(["order_status"], {"order_id": "MM10131", "phone": "0393826437"}),
        intent(["chitchat"]),
    )
    orch.handle("Đơn MM10131 sđt 0393826437", "s6")
    orch.handle("cảm ơn em", "s6")
    history = clf.calls[1]["history"]
    assert len(history) == 1 and history[0].startswith("Đơn MM10131")
    assert "0393826437" not in history[0]  # bộ nhớ UC-06 đã che SĐT trước khi lưu


# ---------------------------------------------------------------------- bước nhân viên duyệt


def test_complaint_pauses_for_review_then_approve_delivers_draft():
    uc03 = FakeUC03(reply="Dạ em xin lỗi, em đã tạo ticket TK-1 cho anh/chị ạ.")
    orch, _, _ = build(complaint(), uc03=uc03)
    res = orch.handle("Hoa MM10131 giao tới bị héo, sđt 0393826437", "r1")
    assert res.review_status == "pending" and res.reply == HOLDING_REPLY
    pending = orch.reviews.list(WS, "pending")
    assert [r.review_id for r in pending] == [res.review_id]
    assert pending[0].draft_reply == uc03.reply and "0393826437" not in pending[0].customer_message
    assert last_ai(orch, "r1") == HOLDING_REPLY  # khách chưa thấy bản nháp
    assert orch.take_updates("r1") == []

    review = orch.decide(res.review_id, "approve")
    assert review.status == ReviewStatus.APPROVED and review.final_reply == uc03.reply
    assert last_ai(orch, "r1") == uc03.reply
    updates = orch.take_updates("r1")
    assert [u.final_reply for u in updates] == [uc03.reply]
    assert orch.take_updates("r1") == []  # chỉ giao một lần


def test_edit_and_reject():
    orch, _, _ = build(complaint(), complaint())
    a = orch.handle("Hoa MM10131 héo hết rồi, sđt 0393826437", "r2")
    assert (
        orch.decide(a.review_id, "edit", "Dạ tiệm sẽ đổi bó mới trong hôm nay ạ.").final_reply
        == "Dạ tiệm sẽ đổi bó mới trong hôm nay ạ."
    )
    b = orch.handle("Hoa MM10131 héo hết rồi, sđt 0393826437", "r3")
    assert orch.decide(b.review_id, "reject").final_reply == REJECTED_REPLY


def test_decide_rules():
    orch, _, _ = build(complaint())
    res = orch.handle("Hoa MM10131 héo, sđt 0393826437", "r4")
    with pytest.raises(ValueError):
        orch.decide(res.review_id, "edit")  # sửa mà không có nội dung
    with pytest.raises(ValueError):
        orch.decide(res.review_id, "maybe")
    with pytest.raises(LookupError):
        orch.decide("rv-khong-co", "approve")
    orch.decide(res.review_id, "approve")
    with pytest.raises(ValueError):
        orch.decide(res.review_id, "approve")  # không duyệt hai lần


def test_pending_review_survives_restart():
    orch, _, uc03 = build(complaint())
    res = orch.handle("Hoa MM10131 héo, sđt 0393826437", "r5")
    close_all_checkpointers()  # giả lập tắt server: đóng mọi kết nối SQLite

    fresh, _, _ = build(uc03=uc03)
    assert [r.review_id for r in fresh.reviews.list(WS, "pending")] == [res.review_id]
    assert fresh.decide(res.review_id, "approve").final_reply == uc03.reply


def test_ungrounded_reply_is_reviewed_even_for_lookup():
    uc03 = FakeUC03(reply="Đơn của anh/chị giá 999.000đ ạ.", ungrounded=["số tiền 999.000đ"])
    orch, _, _ = build(
        intent(["order_status"], {"order_id": "MM10131", "phone": "0393826437"}),
        uc03=uc03,
    )
    res = orch.handle("Đơn MM10131 sđt 0393826437 bao nhiêu tiền", "r6")
    assert res.review_status == "pending"
    assert "999.000đ" in orch.reviews.get(res.review_id).reason


def test_clarify_and_confirmation_questions_are_not_reviewed():
    orch, _, _ = build(intent(["complaint"], sentiment="angry"))  # thiếu SĐT -> route clarify
    assert orch.handle("Dịch vụ tệ quá", "r7").review_status is None
    uc03 = FakeUC03(reply="Anh/chị xác nhận huỷ lịch nhé?", awaiting=True)
    orch2, _, _ = build(intent(["refund_return"], {"order_id": "MM10131"}), uc03=uc03)
    assert orch2.handle("Huỷ đơn MM10131 hoàn tiền cho tôi", "r8").review_status is None


def test_review_can_be_disabled(monkeypatch):
    monkeypatch.setenv("HUMAN_REVIEW_ENABLED", "false")
    orch, _, _ = build(complaint())
    assert orch.handle("Hoa MM10131 héo, sđt 0393826437", "r9").review_status is None


def test_check_review_does_not_use_customer_message_as_grounding_evidence():
    """Customer-claimed prices must not clear the ungrounded-facts review gate."""
    orch, _, _ = build(intent(["order_status"]), enable_reviewer=True)
    run_id = "run-review-customer-price"
    orch._inputs[run_id] = {
        "message": "Đơn MM10131 giá 150.000đ phải không shop?",
        "history": [],
    }
    state = {
        "agent_halted": False,
        "run_id": run_id,
        "draft": "Dạ đúng, giá 150.000đ ạ.",
        "details": {
            "ungrounded_facts": ["150.000đ"],
            "tool_outputs": [{"status": "ok", "data": {"order": {"total_vnd": 350000}}}],
        },
        "intent": intent(["order_status"]),
    }
    out = orch._check_review(state)
    assert out["review_reason"] is not None


def test_uc03_intent_hint_drops_already_verified_phone():
    """Once phone is verified in session state, UC-01's missing_fields=['phone'] must not tell UC-03 to ask again."""
    uc03 = FakeUC03(reply="Dạ em đã ghi nhận phản ánh của anh ạ.")
    orch, _, _ = build(
        intent(["complaint"], {"order_id": "MM10147"}, sentiment="negative"),
        uc03=uc03,
    )
    # Seed verified phone in memory (as happens after get_order / create_order succeeds on an earlier turn)
    st = orch.memory.load_state("s-verified-phone")
    st.update_verified_info("phone", "0912344456")
    st.update_verified_info("order_code", "MM10147")
    orch.memory.save_state("s-verified-phone", st, [], run_id="seed")

    orch.handle("mẫu baby trắng và tôi muốn gặp nhân viên", "s-verified-phone")
    hint = uc03.calls[0]["intent_hint"]
    assert "missing_fields" not in hint
    assert "route=clarify" not in hint
    assert "route=action" in hint


def test_orchestrator_caches_default_uc03_agent_and_pending_action_store(monkeypatch):
    """A turn hitting _pending_write and _uc03 must reuse one UC03Agent and one PendingActionStore per workspace."""
    from typing import Any, cast
    from unittest.mock import MagicMock

    from langchain_core.messages import AIMessage
    from orch_fakes import FakeClassifier

    from agents.orchestrator import graph as orch_graph
    from agents.uc01_intent_extraction.workflow import UC01Workflow
    from agents.uc03_agent import agent as uc03_mod

    created_agents: list[Any] = []
    created_stores: list[Any] = []

    real_uc03_cls = orch_graph.UC03Agent
    real_store_cls = uc03_mod.PendingActionStore

    class SpyPendingActionStore(real_store_cls):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            created_stores.append(self)

    class SpyUC03Agent(real_uc03_cls):
        def __init__(self, *args, **kwargs):
            mock_llm = MagicMock()
            mock_bound = MagicMock()
            mock_llm.bind_tools.return_value = mock_bound
            mock_bound.invoke.return_value = AIMessage(content="Dạ em đã kiểm tra đơn hàng ạ.", tool_calls=[])
            kwargs.setdefault("llm", mock_llm)
            super().__init__(*args, **kwargs)
            created_agents.append(self)

    monkeypatch.setattr(uc03_mod, "PendingActionStore", SpyPendingActionStore)
    monkeypatch.setattr(orch_graph, "UC03Agent", SpyUC03Agent)

    clf = FakeClassifier(
        intent(["order_status"], {"order_id": "MM10131", "phone": "0393826437"}),
        intent(["order_status"], {"order_id": "MM10131", "phone": "0393826437"}),
    )
    orch = orch_graph.BizCareOrchestrator(
        WS,
        enable_reviewer=False,
        uc01=UC01Workflow(classifier=cast(Any, clf)),
        trace_writer=lambda *args, **kwargs: None,
    )

    try:
        r1 = orch.handle("Đơn MM10131 sđt 0393826437 tới đâu rồi", "s-cache-1")
        r2 = orch.handle("Kiểm tra lại đơn MM10131 giúp mình", "s-cache-1")

        assert r1.handler == "uc03"
        assert r2.handler == "uc03"
        assert len(created_agents) == 1
        assert len(created_stores) == 1
        assert created_agents[0].memory is orch.memory
    finally:
        orch.close()


def test_all_digit_review_id_survives_checkpoint_redaction(monkeypatch):
    """A 12-digit hex review_id (rv-<12 digits>) must not be redacted as [CCCD] in checkpoints."""
    from agents.orchestrator import graph as orch_graph
    from security.pii_mask import mask_text_local

    all_digit_id = "rv-012345678901"
    monkeypatch.setattr(orch_graph, "new_review_id", lambda: all_digit_id)

    assert mask_text_local(all_digit_id) == all_digit_id

    orch, _, _ = build(complaint())
    turn = orch.handle("Hoa MM10131 héo hết rồi, sđt 0393826437", "r-digits")
    assert turn.review_id == all_digit_id

    decided = orch.decide(all_digit_id, "edit", "Dạ tiệm sẽ đổi bó mới trong hôm nay ạ.")
    assert decided.status == ReviewStatus.EDITED
    assert decided.final_reply == "Dạ tiệm sẽ đổi bó mới trong hôm nay ạ."
