"""Offline unit tests for multi-intent execution in BizCareOrchestrator."""

from __future__ import annotations

import threading
import time
from typing import Any
from unittest.mock import patch

from langchain_core.messages import AIMessage, HumanMessage
from orch_fakes import WS, FakeClassifier, FakeUC03, build, intent, last_ai

from agents.orchestrator import HOLDING_REPLY, BizCareOrchestrator, FaqAnswerer
from agents.orchestrator.graph import WORKSPACE_UNAVAILABLE_REPLY
from agents.orchestrator.uc02 import NO_INFO_REPLY, FaqAnswer
from agents.uc01_intent_extraction.tenant import TenantProfile
from agents.uc01_intent_extraction.workflow import UC01Workflow
from agents.uc08_reviewer import ReviewerAgent
from business_api.contract import BusinessMeta
from memory.manager import ConversationMemoryManager
from schemas.reply_review import ReplyReview, ReviewFinding
from tools.workspace import WorkspaceUnavailable


class RecordingUC03(FakeUC03):
    """FakeUC03 that records `intent_result`, `tool_outputs`, and execution order."""

    def __init__(
        self,
        reply: str = "Dạ đơn MM10002 đang giao trong chiều nay ạ.",
        *,
        ungrounded: list[str] | None = None,
        awaiting: bool = False,
        tool_outputs: list[dict[str, Any]] | None = None,
        order_log: list[str] | None = None,
    ) -> None:
        super().__init__(reply=reply, ungrounded=ungrounded, awaiting=awaiting)
        self.tool_outputs = tool_outputs or [
            {"status": "ok", "data": {"order": {"code": "MM10002", "status": "delivering"}}}
        ]
        self.order_log = order_log

    def run(self, message, session_id, run_id=None, intent_hint=None, **kwargs):
        if self.order_log is not None:
            self.order_log.append("uc03")
        intent_result = kwargs.get("intent_result")
        res = super().run(
            message,
            session_id,
            run_id=run_id,
            intent_hint=intent_hint,
            **kwargs,
        )
        self.calls[-1]["intent_result"] = intent_result
        res["tool_outputs"] = list(self.tool_outputs)
        res["verified_info"] = dict(ConversationMemoryManager(WS).load_state(session_id).verified_info)
        return res


def _make_kb_factory(
    *,
    reply: str = "Dạ tiệm có hoa tulip vàng tươi mỗi ngày, giá bó từ 350.000đ ạ.",
    citations: list[dict[str, Any]] | None = None,
    retrieved: list[dict[str, Any]] | None = None,
    order_log: list[str] | None = None,
    calls_log: list[dict[str, Any]] | None = None,
):
    cites = (
        citations
        if citations is not None
        else [
            {
                "doc_id": "san-pham.md",
                "title": "Danh mục hoa",
                "section": "Hoa theo loại",
                "quote": "Hoa tulip vàng giá từ 350.000đ",
            }
        ]
    )
    chunks = (
        retrieved
        if retrieved is not None
        else [
            {
                "doc_id": "san-pham.md",
                "section": "Hoa theo loại",
                "chunk_index": 0,
                "score": 0.91,
                "text": "Hoa tulip vàng giá từ 350.000đ mỗi bó.",
            }
        ]
    )

    class SpyKB:
        def __init__(self, workspace_id, kb_namespace, llm) -> None:
            self.workspace_id = workspace_id

        def answer(self, question: str, history: list[str]) -> dict[str, Any]:
            if order_log is not None:
                order_log.append("uc02")
            if calls_log is not None:
                calls_log.append({"question": question, "history": list(history)})
            return {
                "reply": reply,
                "citations": cites,
                "retrieved": chunks,
                "no_info": False,
            }

    return SpyKB


def _turn_messages(orch: BizCareOrchestrator, session_id: str) -> tuple[list[HumanMessage], list[AIMessage]]:
    msgs = orch.memory.load_messages(session_id)
    humans = [m for m in msgs if isinstance(m, HumanMessage)]
    ais = [m for m in msgs if isinstance(m, AIMessage)]
    return humans, ais


# ---------------------------------------------------------------------- 1. single-group unchanged


def test_single_group_multi_intent_keeps_existing_single_node_path():
    # Two knowledge intents -> still routes directly to `uc02` (not `multi_intent`)
    kb_calls: list[dict[str, Any]] = []
    orch_faq, _, uc03_a = build(
        intent(["faq", "pricing"]),
        faq=FaqAnswerer(factory=_make_kb_factory(calls_log=kb_calls)),
    )
    res_faq = orch_faq.handle("Shop mở cửa mấy giờ và phí ship bao nhiêu?", "sg-1")
    assert res_faq.handler == "uc02"
    assert len(kb_calls) == 1
    assert not uc03_a.calls
    nodes_faq = [n["node"] for n in orch_faq.traces[-1]["nodes"]]
    assert "uc02" in nodes_faq and "multi_intent" not in nodes_faq

    # Two business intents -> still routes directly to `uc03` (not `multi_intent`)
    uc03_b = RecordingUC03(reply="Đơn MM10002 đang giao và em đã tạo ticket phản ánh ạ.")
    orch_biz, _, _ = build(
        intent(["order_status", "complaint"], {"order_id": "MM10002", "phone": "0912000002"}),
        uc03=uc03_b,
    )
    res_biz = orch_biz.handle("Đơn MM10002 giao trễ quá, sđt 0912000002", "sg-2")
    assert res_biz.handler == "uc03"
    assert len(uc03_b.calls) == 1
    nodes_biz = [n["node"] for n in orch_biz.traces[-1]["nodes"]]
    assert "uc03" in nodes_biz and "multi_intent" not in nodes_biz


# ---------------------------------------------------------------------- 2. order_status + faq (sequential)


def test_order_status_plus_faq_runs_sequentially_and_saves_one_turn():
    order_log: list[str] = []
    kb_calls: list[dict[str, Any]] = []
    uc03 = RecordingUC03(
        reply="Dạ đơn MM10002 dự kiến giao trong chiều nay ạ.",
        order_log=order_log,
    )
    orch, _, _ = build(
        intent(["order_status", "faq"], {"order_id": "MM10002", "phone": "0912000002"}),
        uc03=uc03,
        faq=FaqAnswerer(factory=_make_kb_factory(order_log=order_log, calls_log=kb_calls)),
    )

    msg = "Đơn MM10002 khi nào giao, sđt 0912000002, tiện hỏi có tulip vàng không?"
    res = orch.handle(msg, "mi-order-faq")

    assert sorted(order_log) == ["uc02", "uc03"]
    assert len(uc03.calls) == 1 and len(kb_calls) == 1
    assert res.handler == "uc03"
    assert res.tool_calls_count == 1
    assert "MM10002" in res.reply and "tulip vàng" in res.reply and "Nguồn:" in res.reply
    assert res.reply.index("MM10002") < res.reply.index("tulip vàng")

    # Scoped intent sent to UC-03 covers only the business intent and excludes FAQ
    scoped = uc03.calls[0]["intent_result"]
    assert scoped["intents"] == ["order_status"]
    assert scoped["primary_intent"] == "order_status"
    assert "KHÔNG trả lời phần hỏi FAQ/giá" in (uc03.calls[0]["intent_hint"] or "")

    # Memory stores exactly 1 turn matching the combined reply
    assert orch.memory.load_state("mi-order-faq").turn_count == 1
    humans, ais = _turn_messages(orch, "mi-order-faq")
    assert len(humans) == 1 and len(ais) == 1 and ais[0].content == res.reply

    # Trace records multi_intent node, both skills in execution order, and RAG retrieval
    tr = orch.traces[-1]
    assert "multi_intent" in [n["node"] for n in tr["nodes"]]
    assert tr["skills"] == [
        {"skill": "intent-extraction", "node": "classify"},
        {"skill": "order-lookup", "node": "uc03"},
        {"skill": "policy-answer", "node": "uc02"},
    ]
    assert tr["retrieval"]["documents"][0]["doc_id"] == "san-pham.md"


# ---------------------------------------------------------------------- 3. faq (primary) + order_status


def test_faq_primary_plus_order_status_runs_uc02_then_uc03():
    order_log: list[str] = []
    uc03 = RecordingUC03(
        reply="Dạ đơn MM10002 đang trên đường giao ạ.",
        order_log=order_log,
    )
    orch, _, _ = build(
        intent(["faq", "order_status"], {"order_id": "MM10002", "phone": "0912000002"}),
        uc03=uc03,
        faq=FaqAnswerer(factory=_make_kb_factory(order_log=order_log)),
    )

    res = orch.handle("Tiệm có tulip vàng không, với xem giúp đơn MM10002 sđt 0912000002", "mi-faq-order")

    assert sorted(order_log) == ["uc02", "uc03"]
    assert res.reply.index("tulip vàng") < res.reply.index("MM10002")
    assert orch.memory.load_state("mi-faq-order").turn_count == 1
    humans, ais = _turn_messages(orch, "mi-faq-order")
    assert len(humans) == 1 and len(ais) == 1 and ais[0].content == res.reply


# ---------------------------------------------------------------------- 4. 3 intents in 2 groups (1 call per group)


def test_three_intents_in_two_groups_call_each_group_once():
    order_log: list[str] = []
    kb_calls: list[dict[str, Any]] = []
    uc03 = RecordingUC03(
        reply="Đơn MM10002 đang giao và em đã ghi nhận phản ánh mã TK-2 ạ.",
        order_log=order_log,
    )
    orch, _, _ = build(
        intent(
            ["order_status", "faq", "complaint"],
            {"order_id": "MM10002", "phone": "0912000002"},
            sentiment="negative",
        ),
        uc03=uc03,
        faq=FaqAnswerer(factory=_make_kb_factory(order_log=order_log, calls_log=kb_calls)),
    )

    res = orch.handle(
        "Đơn MM10002 sđt 0912000002 giao trễ quá, tiện hỏi giá tulip vàng?",
        "mi-3in2",
    )

    assert sorted(order_log) == ["uc02", "uc03"]
    assert len(uc03.calls) == 1
    assert len(kb_calls) == 1
    assert uc03.calls[0]["intent_result"]["intents"] == ["order_status", "complaint"]
    assert "TK-2" in res.reply and "tulip vàng" in res.reply
    assert orch.memory.load_state("mi-3in2").turn_count == 1


# ---------------------------------------------------------------------- 5. 3 groups + closing chitchat


def test_three_groups_greeting_order_faq_and_closing_chitchat():
    order_log: list[str] = []
    uc03 = RecordingUC03(reply="Đơn MM10002 đang giao ạ.", order_log=order_log)
    orch, _, _ = build(
        intent(["chitchat", "order_status", "faq"], {"order_id": "MM10002", "phone": "0912000002"}),
        uc03=uc03,
        faq=FaqAnswerer(factory=_make_kb_factory(order_log=order_log)),
    )

    res = orch.handle("Chào shop, kiểm tra đơn MM10002 sđt 0912000002 và hỏi có tulip vàng không", "mi-3grp")
    assert sorted(order_log) == ["uc02", "uc03"]
    idx_hi = res.reply.index("chào anh/chị")
    idx_order = res.reply.index("MM10002")
    idx_faq = res.reply.index("tulip vàng")
    assert idx_hi < idx_order < idx_faq

    # Closing chitchat when chitchat comes after business reply
    uc03_b = RecordingUC03(reply="Đơn MM10002 đang giao ạ.")
    orch_b, _, _ = build(
        intent(["order_status", "chitchat"], {"order_id": "MM10002", "phone": "0912000002"}),
        uc03=uc03_b,
    )
    res_b = orch_b.handle("Đơn MM10002 sđt 0912000002 giao chưa, cảm ơn shop!", "mi-close")
    assert res_b.reply.index("MM10002") < res_b.reply.index("rất vui được hỗ trợ")
    assert orch_b.memory.load_state("mi-close").turn_count == 1


# ---------------------------------------------------------------------- 6. chitchat + faq


def test_chitchat_plus_faq_skips_uc03_and_returns_uc02_handler():
    kb_calls: list[dict[str, Any]] = []
    orch, _, uc03 = build(
        intent(["chitchat", "faq"]),
        faq=FaqAnswerer(factory=_make_kb_factory(calls_log=kb_calls)),
    )

    res = orch.handle("Chào shop, có tulip vàng không?", "mi-chat-faq")

    assert res.handler == "uc02"
    assert not uc03.calls and len(kb_calls) == 1
    assert res.reply.index("chào anh/chị") < res.reply.index("tulip vàng")
    assert orch.memory.load_state("mi-chat-faq").turn_count == 1
    humans, ais = _turn_messages(orch, "mi-chat-faq")
    assert len(humans) == 1 and len(ais) == 1 and ais[0].content == res.reply


# ---------------------------------------------------------------------- 7. missing info in UC-03 + ready FAQ


def test_blocked_uc03_plus_ready_faq_skips_uc03_and_asks_one_question():
    kb_calls: list[dict[str, Any]] = []
    orch, _, uc03 = build(
        intent(["order_status", "faq"]),
        faq=FaqAnswerer(factory=_make_kb_factory(calls_log=kb_calls)),
    )

    res = orch.handle("Kiểm tra đơn giúp em và hỏi có tulip vàng không?", "mi-missing-1")

    assert not uc03.calls
    assert len(kb_calls) == 1
    assert res.handler == "uc02"
    assert "tulip vàng" in res.reply
    assert "đơn hoa" in res.reply and "MM10001" in res.reply
    assert res.reply.count("?") == 1
    assert orch.memory.load_state("mi-missing-1").turn_count == 1


# ---------------------------------------------------------------------- 8. multiple blocked UC-03 steps + pricing


def test_multiple_blocked_uc03_steps_ask_only_one_question_for_first_step():
    orch, _, uc03 = build(
        intent(["booking", "complaint", "pricing"]),
        faq=FaqAnswerer(factory=_make_kb_factory(reply="Dạ giá gói tư vấn từ 350.000đ ạ.")),
    )

    res = orch.handle("Mình muốn đặt lịch tư vấn, góp ý dịch vụ và hỏi giá", "mi-missing-2")

    assert not uc03.calls
    assert "350.000đ" in res.reply
    assert res.reply.count("?") == 1
    assert "ngày giờ" in res.reply
    assert "số điện thoại" not in res.reply.lower()
    assert orch.memory.load_state("mi-missing-2").turn_count == 1


# ---------------------------------------------------------------------- 9. verified_info in UC-06 unblocks UC-03


def test_verified_info_from_prior_turn_unblocks_uc03_in_multi_intent():
    uc03 = RecordingUC03(reply="Dạ đơn MM10002 đang được giao tới anh/chị ạ.")
    orch, _, _ = build(
        intent(["order_status", "faq"]),
        uc03=uc03,
        faq=FaqAnswerer(factory=_make_kb_factory()),
    )
    mem_state = orch.memory.load_state("mi-verified")
    mem_state.verified_info = {"phone": "0912000002", "order_code": "MM10002"}
    orch.memory.save_state("mi-verified", mem_state, [], run_id="seed")

    res = orch.handle("Xem lại đơn đó giúp em và hỏi có tulip vàng không?", "mi-verified")

    assert len(uc03.calls) == 1
    assert "MM10002" in res.reply and "tulip vàng" in res.reply
    assert res.reply.count("?") == 0


# ---------------------------------------------------------------------- 10. UC-08 reviewer passes & revises


def test_multi_intent_passes_through_uc08_reviewer_with_both_evidences():
    captured_contexts: list[Any] = []

    class SpyReviewer(ReviewerAgent):
        def review_context(self, ctx):
            captured_contexts.append(ctx)
            if "tự chịu đi" in ctx.draft:
                return ReplyReview(
                    verdict="revise",
                    findings=[
                        ReviewFinding(
                            rule="brand_voice",
                            severity="low",
                            span="anh/chị tự chịu đi",
                            message="Cụm từ bị cấm, thiếu lịch sự.",
                            suggestion="Thay bằng lời xin lỗi lịch sự.",
                        )
                    ],
                )
            return ReplyReview(verdict="approve", findings=[])

    uc03 = RecordingUC03(
        reply="Dạ đơn MM10002 đang giao, anh/chị tự chịu đi ạ.",
        tool_outputs=[{"status": "ok", "data": {"order": {"code": "MM10002", "status": "delivering"}}}],
    )
    orch, _, _ = build(
        intent(["order_status", "faq"], {"order_id": "MM10002", "phone": "0912000002"}),
        uc03=uc03,
        faq=FaqAnswerer(factory=_make_kb_factory()),
        enable_reviewer=True,
    )
    from typing import cast

    from langchain_core.messages import AIMessage

    class _FakeRevisionLLM:
        def invoke(self, _messages, *_args, **_kwargs):
            return AIMessage(
                content=(
                    "Dạ đơn MM10002 của anh/chị đang trên đường giao ạ. "
                    "Về hoa tulip vàng, bên em có giá từ 350.000đ mỗi bó ạ."
                )
            )

    orch.reviewer = SpyReviewer(workspace_id=WS, llm=cast(Any, _FakeRevisionLLM()))

    res = orch.handle("Đơn MM10002 sđt 0912000002 giao chưa, có tulip vàng không?", "mi-uc08")

    assert captured_contexts
    ctx = captured_contexts[0]
    assert ctx.tool_outputs and ctx.rag_chunks
    assert any(c.get("text") == "Hoa tulip vàng giá từ 350.000đ mỗi bó." for c in ctx.rag_chunks)
    tr = orch.traces[-1]
    assert tr["send_permitted"] is True
    assert tr["review_verdict"] == "approve"
    assert tr["uc08_review"]["rounds_used"] == 1
    assert "tự chịu đi" not in res.reply

    # Even after UC-08 revision, memory keeps strictly 1 turn equal to the revised reply
    assert orch.memory.load_state("mi-uc08").turn_count == 1
    humans, ais = _turn_messages(orch, "mi-uc08")
    assert len(humans) == 1 and len(ais) == 1 and ais[0].content == res.reply


# ---------------------------------------------------------------------- 11. staff human review (complaint + faq)


def test_multi_intent_with_complaint_pauses_and_delivers_combined_reply_in_place():
    uc03 = RecordingUC03(reply="Dạ em đã tạo ticket TK-77 ghi nhận phản ánh của anh/chị ạ.")
    orch, _, _ = build(
        intent(["complaint", "faq"], {"phone": "0912000002"}, sentiment="negative"),
        uc03=uc03,
        faq=FaqAnswerer(factory=_make_kb_factory()),
    )

    paused = orch.handle("Hoa giao bị héo, sđt 0912000002, có tulip vàng không?", "mi-staff")
    assert paused.review_status == "pending"
    assert paused.reply == HOLDING_REPLY
    pending = orch.reviews.list(WS, "pending")
    assert len(pending) == 1
    assert "TK-77" in pending[0].draft_reply and "tulip vàng" in pending[0].draft_reply
    assert last_ai(orch, "mi-staff") == HOLDING_REPLY

    approved = orch.decide(paused.review_id, "approve")
    assert "TK-77" in approved.final_reply and "tulip vàng" in approved.final_reply
    assert orch.memory.load_state("mi-staff").turn_count == 1
    humans, ais = _turn_messages(orch, "mi-staff")
    assert len(humans) == 1 and len(ais) == 1 and ais[0].content == approved.final_reply


# ---------------------------------------------------------------------- 12. _check_review uses rag.evidence


def test_check_review_uses_rag_evidence_for_combined_draft():
    uc03 = RecordingUC03(
        reply="Dạ đơn MM10002 đang giao ạ.",
        ungrounded=["giờ 07:00"],  # stale UC-03 fact; real draft uses UC-02 price grounded in rag.evidence
        tool_outputs=[{"status": "ok", "data": {"order": {"code": "MM10002", "status": "delivering"}}}],
    )
    orch, _, _ = build(
        intent(["order_status", "faq"], {"order_id": "MM10002", "phone": "0912000002"}),
        uc03=uc03,
        faq=FaqAnswerer(
            factory=_make_kb_factory(
                reply="Dạ hoa tulip vàng giá 350.000đ ạ.",
                citations=[{"doc_id": "san-pham.md", "section": "Giá"}],
                retrieved=[{"doc_id": "san-pham.md", "section": "Giá", "text": "Tulip vàng giá 350.000đ."}],
            )
        ),
        enable_reviewer=False,
    )

    res = orch.handle("Đơn MM10002 sđt 0912000002, tulip vàng giá bao nhiêu?", "mi-ground")
    assert res.review_status is None
    assert res.review_id is None


# ---------------------------------------------------------------------- 13. unsupported_by_tenant + faq


def test_unsupported_business_intent_plus_faq_skips_uc03():
    no_order_profile = TenantProfile.from_meta(
        BusinessMeta.model_validate(
            {
                "workspace_id": WS,
                "name": "Test Tenant",
                "industry": "services",
                "locations": [],
                "order": None,
                "booking": None,
                "request_types": ["refund"],
            }
        )
    )
    clf = FakeClassifier(intent(["order_status", "faq"]))
    uc01 = UC01Workflow(
        classifier=clf,
        profile_loader=lambda _ws: no_order_profile,
        ticket_creator=lambda *a: {"ok": True, "ticket_id": "TK1"},
    )
    uc03 = RecordingUC03()
    traces: list[dict[str, Any]] = []
    orch = BizCareOrchestrator(
        WS,
        enable_reviewer=False,
        uc01=uc01,
        uc03_factory=uc03,
        faq=FaqAnswerer(factory=_make_kb_factory()),
        trace_writer=lambda _ws, rec: traces.append(rec),
    )

    res = orch.handle("Kiểm tra đơn và hỏi có tulip vàng không?", "mi-unsup")

    assert not uc03.calls
    assert res.handler == "uc02"
    assert "chưa hỗ trợ tra cứu đơn" in res.reply
    assert "tulip vàng" in res.reply
    assert res.reply.index("chưa hỗ trợ") < res.reply.index("tulip vàng")
    assert orch.memory.load_state("mi-unsup").turn_count == 1


# ---------------------------------------------------------------------- 14. WorkspaceUnavailable in multi-intent


def test_multi_intent_degrades_gracefully_when_uc03_workspace_unavailable():
    def _broken_uc03(_ws: str):
        raise WorkspaceUnavailable("Business API offline")

    orch, _, _ = build(
        intent(["order_status", "faq"], {"order_id": "MM10002", "phone": "0912000002"}),
        uc03=_broken_uc03,
        faq=FaqAnswerer(factory=_make_kb_factory()),
    )

    res = orch.handle("Đơn MM10002 sđt 0912000002 khi nào giao, có tulip vàng không?", "mi-unavail")

    assert res.handler == "uc03"
    assert WORKSPACE_UNAVAILABLE_REPLY in res.reply
    assert "tulip vàng" in res.reply
    assert res.reply.index("tạm bảo trì") < res.reply.index("tulip vàng")
    run_id = orch.traces[-1]["run_id"]
    final_state = orch.graph.get_state(orch._config("mi-unavail", run_id)).values
    assert final_state["details"]["workspace_unavailable"] is True
    assert orch.traces[-1]["handler"] == "uc03"
    assert orch.traces[-1]["retrieval"]["documents"][0]["doc_id"] == "san-pham.md"
    assert orch.memory.load_state("mi-unavail").turn_count == 1
    humans, ais = _turn_messages(orch, "mi-unavail")
    assert len(humans) == 1 and len(ais) == 1
    # Memory masks every phone number, the published hotline / Zalo in the maintenance reply included.
    assert ais[0].content.startswith(WORKSPACE_UNAVAILABLE_REPLY) and "tulip vàng" in ais[0].content


# ---------------------------------------------------------------------- 15. Concurrency & equivalence tests


def _multi_intent_state(
    orch: BizCareOrchestrator,
    *,
    session_id: str,
    run_id: str,
    message: str,
    intent_dict: dict[str, Any],
    plan: list[dict[str, Any]],
) -> dict[str, Any]:
    orch._inputs[run_id] = {"message": message, "history": []}
    return {
        "workspace_id": orch.workspace_id,
        "session_id": session_id,
        "run_id": run_id,
        "message_masked": message,
        "intent": intent_dict,
        "plan": plan,
    }


def test_multi_intent_runs_uc02_and_uc03_concurrently_with_overlap_under_240ms():
    delay_s = 0.15
    barrier = threading.Barrier(2, timeout=1.0)
    intervals: dict[str, tuple[float, float]] = {}
    thread_ids: dict[str, int] = {}

    class SlowUC03(RecordingUC03):
        def run(self, message, session_id, run_id=None, intent_hint=None, **kwargs):
            t0 = time.perf_counter()
            thread_ids["uc03"] = threading.get_ident()
            barrier.wait()
            time.sleep(delay_s)
            res = super().run(message, session_id, run_id=run_id, intent_hint=intent_hint, **kwargs)
            intervals["uc03"] = (t0, time.perf_counter())
            return res

    class SlowFaqAnswerer(FaqAnswerer):
        def answer(self, question, workspace_id, history, *, config=None):
            t0 = time.perf_counter()
            thread_ids["uc02"] = threading.get_ident()
            barrier.wait()
            time.sleep(delay_s)
            intervals["uc02"] = (t0, time.perf_counter())
            return FaqAnswer(
                reply="Dạ tiệm có hoa tulip vàng ạ.",
                citations=[{"doc_id": "san-pham.md", "section": "Hoa theo loại"}],
                available=True,
                meta={"no_info": False},
            )

    uc03 = SlowUC03(reply="Dạ đơn MM10002 đang giao ạ.")
    orch, _, _ = build(
        intent(["order_status", "faq"], {"order_id": "MM10002", "phone": "0912000002"}),
        uc03=uc03,
        faq=SlowFaqAnswerer(factory=None),
    )
    # Warm up memory sanitizer once before timing the concurrent turn.
    orch.memory.load_state("mi-conc-warmup")

    state = _multi_intent_state(
        orch,
        session_id="mi-conc",
        run_id="run-conc",
        message="Đơn MM10002 khi nào giao, tiện hỏi có tulip vàng không?",
        intent_dict=intent(["order_status", "faq"], {"order_id": "MM10002", "phone": "0912000002"}),
        plan=[
            {"intent": "order_status", "route": "action", "missing_fields": []},
            {"intent": "faq", "route": "faq", "missing_fields": []},
        ],
    )

    started = time.perf_counter()
    out = orch._multi_intent(state)
    elapsed_ms = (time.perf_counter() - started) * 1000

    assert elapsed_ms < 240.0, f"Expected concurrent execution < 240ms, got {elapsed_ms:.1f}ms"
    assert thread_ids["uc02"] != thread_ids["uc03"]
    # Intervals must overlap: max(start_a, start_b) < min(end_a, end_b)
    assert max(intervals["uc02"][0], intervals["uc03"][0]) < min(intervals["uc02"][1], intervals["uc03"][1])
    assert out["handler"] == "uc03"
    assert out["draft"].index("MM10002") < out["draft"].index("tulip vàng")
    assert out["details"]["groups_executed"] == ["uc03", "uc02"]


def test_multi_intent_exact_output_equivalence_across_group_orders_and_chitchat_or_skipped():
    from concurrent.futures import ThreadPoolExecutor as RealThreadPoolExecutor

    cases = [
        (
            "uc02-before-uc03",
            ["faq", "order_status"],
            [
                {"intent": "faq", "route": "faq", "missing_fields": []},
                {"intent": "order_status", "route": "action", "missing_fields": []},
            ],
            ["uc02", "uc03"],
        ),
        (
            "uc03-before-uc02",
            ["order_status", "faq"],
            [
                {"intent": "order_status", "route": "action", "missing_fields": []},
                {"intent": "faq", "route": "faq", "missing_fields": []},
            ],
            ["uc03", "uc02"],
        ),
        (
            "chitchat-uc02-uc03",
            ["chitchat", "faq", "order_status"],
            [
                {"intent": "chitchat", "route": "chitchat", "missing_fields": []},
                {"intent": "faq", "route": "faq", "missing_fields": []},
                {"intent": "order_status", "route": "action", "missing_fields": []},
            ],
            ["chitchat", "uc02", "uc03"],
        ),
        (
            "uc02-uc03-with-skipped",
            ["faq", "order_status", "booking"],
            [
                {"intent": "faq", "route": "faq", "missing_fields": []},
                {"intent": "order_status", "route": "action", "missing_fields": []},
                {"intent": "booking", "route": "skip", "reason": "unsupported_by_tenant", "missing_fields": []},
            ],
            ["uc02", "uc03"],
        ),
    ]

    for name, intents_list, plan, expected_groups in cases:
        intent_dict = intent(intents_list, {"order_id": "MM10002", "phone": "0912000002"})
        msg = "Kiểm tra đơn MM10002 và hỏi có tulip vàng không?"

        # Concurrent run (default max_workers=2)
        orch_conc, _, _ = build(
            intent_dict,
            uc03=RecordingUC03(reply="Dạ đơn MM10002 đang giao trong chiều nay ạ."),
            faq=FaqAnswerer(factory=_make_kb_factory()),
        )
        state_conc = _multi_intent_state(
            orch_conc,
            session_id=f"mi-eq-conc-{name}",
            run_id=f"run-eq-conc-{name}",
            message=msg,
            intent_dict=intent_dict,
            plan=plan,
        )
        conc_out = orch_conc._multi_intent(state_conc)

        # Sequential reference run (max_workers=1)
        orch_seq, _, _ = build(
            intent_dict,
            uc03=RecordingUC03(reply="Dạ đơn MM10002 đang giao trong chiều nay ạ."),
            faq=FaqAnswerer(factory=_make_kb_factory()),
        )
        state_seq = _multi_intent_state(
            orch_seq,
            session_id=f"mi-eq-seq-{name}",
            run_id=f"run-eq-seq-{name}",
            message=msg,
            intent_dict=intent_dict,
            plan=plan,
        )
        with patch(
            "agents.orchestrator.graph.ThreadPoolExecutor",
            side_effect=lambda max_workers=2: RealThreadPoolExecutor(max_workers=1),
        ):
            seq_out = orch_seq._multi_intent(state_seq)

        assert conc_out == seq_out
        assert conc_out["handler"] == "uc03"
        assert conc_out["details"]["groups_executed"] == expected_groups
        assert conc_out["details"]["uc02_available"] is True
        assert conc_out["details"]["tool_calls_count"] == 1
        assert conc_out["details"]["citations"][0]["doc_id"] == "san-pham.md"
        if expected_groups.index("uc02") < expected_groups.index("uc03"):
            assert conc_out["draft"].index("tulip vàng") < conc_out["draft"].index("MM10002")
        else:
            assert conc_out["draft"].index("MM10002") < conc_out["draft"].index("tulip vàng")
        if name == "uc02-uc03-with-skipped":
            assert "chưa hỗ trợ" in conc_out["draft"]
            assert conc_out["details"]["unsupported"] == {"requests": ["booking"], "ticket_offer": True}


def test_multi_intent_does_not_spawn_thread_pool_for_single_external_branch():
    with patch("agents.orchestrator.graph.ThreadPoolExecutor") as mock_pool:
        # 1) chitchat + faq -> only UC-02 runs
        orch_a, _, _ = build(
            intent(["chitchat", "faq"]),
            faq=FaqAnswerer(factory=_make_kb_factory()),
        )
        res_a = orch_a.handle("Chào shop, có tulip vàng không?", "mi-nopool-1")
        assert res_a.handler == "uc02"
        mock_pool.assert_not_called()

        # 2) blocked UC-03 + faq -> only UC-02 runs
        orch_b, _, _ = build(
            intent(["order_status", "faq"]),
            faq=FaqAnswerer(factory=_make_kb_factory()),
        )
        res_b = orch_b.handle("Kiểm tra đơn và hỏi có tulip vàng không?", "mi-nopool-2")
        assert res_b.handler == "uc02"
        mock_pool.assert_not_called()

        # 3) chitchat + ready UC-03 -> only UC-03 runs
        orch_c, _, _ = build(
            intent(["chitchat", "order_status"], {"order_id": "MM10002", "phone": "0912000002"}),
            uc03=RecordingUC03(reply="Đơn MM10002 đang giao ạ."),
        )
        res_c = orch_c.handle("Chào shop, đơn MM10002 sđt 0912000002 tới đâu rồi?", "mi-nopool-3")
        assert res_c.handler == "uc03"
        mock_pool.assert_not_called()


def test_multi_intent_isolates_uc02_failure_without_aborting_uc03():
    # Case A: inner UC-02 agent raises
    class FailingKB:
        def __init__(self, workspace_id, kb_namespace, llm) -> None:
            pass

        def answer(self, question: str, history: list[str]) -> dict[str, Any]:
            raise RuntimeError("Qdrant connection reset")

    uc03_a = RecordingUC03(reply="Dạ đơn MM10002 đang giao trong chiều nay ạ.")
    orch_a, _, _ = build(
        intent(["order_status", "faq"], {"order_id": "MM10002", "phone": "0912000002"}),
        uc03=uc03_a,
        faq=FaqAnswerer(factory=FailingKB),
    )
    res_a = orch_a.handle("Đơn MM10002 sđt 0912000002 giao chưa, có tulip vàng không?", "mi-uc02-err-a")
    assert res_a.handler == "uc03"
    assert len(uc03_a.calls) == 1
    assert "MM10002" in res_a.reply
    assert NO_INFO_REPLY in res_a.reply
    assert res_a.reply.index("MM10002") < res_a.reply.index(NO_INFO_REPLY)

    # Case B: self.faq.answer itself raises directly
    class RaisingFaqAnswerer(FaqAnswerer):
        def answer(self, question, workspace_id, history, *, config=None):
            raise RuntimeError("Unexpected FAQ failure")

    uc03_b = RecordingUC03(reply="Dạ đơn MM10002 đang giao trong chiều nay ạ.")
    orch_b, _, _ = build(
        intent(["faq", "order_status"], {"order_id": "MM10002", "phone": "0912000002"}),
        uc03=uc03_b,
        faq=RaisingFaqAnswerer(factory=None),
    )
    res_b = orch_b.handle("Có tulip vàng không, và kiểm tra đơn MM10002 sđt 0912000002", "mi-uc02-err-b")
    assert res_b.handler == "uc03"
    assert len(uc03_b.calls) == 1
    assert NO_INFO_REPLY in res_b.reply
    assert "MM10002" in res_b.reply
    assert res_b.reply.index(NO_INFO_REPLY) < res_b.reply.index("MM10002")


def test_multi_intent_uc02_before_uc03_workspace_unavailable_preserves_plan_order():
    def _broken_uc03(_ws: str):
        raise WorkspaceUnavailable("Business API offline")

    orch, _, _ = build(
        intent(["faq", "order_status"], {"order_id": "MM10002", "phone": "0912000002"}),
        uc03=_broken_uc03,
        faq=FaqAnswerer(factory=_make_kb_factory()),
    )
    res = orch.handle("Có tulip vàng không, và đơn MM10002 sđt 0912000002 khi nào giao?", "mi-faq-unavail")
    assert res.handler == "uc03"
    assert "tulip vàng" in res.reply
    assert WORKSPACE_UNAVAILABLE_REPLY in res.reply
    assert res.reply.index("tulip vàng") < res.reply.index("tạm bảo trì")


def test_multi_intent_memory_mutations_run_strictly_on_main_thread():
    main_tid = threading.get_ident()
    mutation_threads: list[tuple[str, int]] = []

    uc03 = RecordingUC03(reply="Dạ đơn MM10002 đang giao ạ.")
    orch, _, _ = build(
        intent(["order_status", "faq"], {"order_id": "MM10002", "phone": "0912000002"}),
        uc03=uc03,
        faq=FaqAnswerer(factory=_make_kb_factory()),
    )

    orig_replace = orch._replace_reply
    orig_remember = orch._remember_turn
    orig_offer = orch._offer_ticket
    orig_mark = orch._mark_pending_confirmation

    def wrap(name, fn):
        def _wrapped(*args, **kwargs):
            mutation_threads.append((name, threading.get_ident()))
            return fn(*args, **kwargs)

        return _wrapped

    orch._replace_reply = wrap("_replace_reply", orig_replace)  # type: ignore[method-assign]
    orch._remember_turn = wrap("_remember_turn", orig_remember)  # type: ignore[method-assign]
    orch._offer_ticket = wrap("_offer_ticket", orig_offer)  # type: ignore[method-assign]
    orch._mark_pending_confirmation = wrap("_mark_pending_confirmation", orig_mark)  # type: ignore[method-assign]

    orch.handle("Đơn MM10002 sđt 0912000002 khi nào giao, có tulip vàng không?", "mi-main-tid")
    assert mutation_threads
    assert all(tid == main_tid for _, tid in mutation_threads)


# ---------------------------------------------------------------------- 16. Eager partial streaming (SSE)


def test_multi_intent_emits_first_completed_branch_eagerly_while_other_branch_runs():
    timeline: list[str] = []
    emitted_parts: list[dict[str, Any]] = []
    statuses: list[tuple[str, str]] = []
    release_uc03 = threading.Event()

    class SlowUC03(RecordingUC03):
        def run(self, message, session_id, run_id=None, intent_hint=None, **kwargs):
            # Wait until UC-02 has already completed AND emitted its partial part eagerly.
            assert release_uc03.wait(timeout=5.0), "Timed out waiting for UC-02 eager partial emission"
            res = super().run(message, session_id, run_id=run_id, intent_hint=intent_hint, **kwargs)
            timeline.append("uc03_end")
            return res

    base_kb = _make_kb_factory(
        reply="Dạ tiệm có hoa tulip vàng tươi mỗi ngày, giá bó từ 350.000đ ạ.",
    )

    class TimelineKB(base_kb):  # type: ignore[misc,valid-type]
        def answer(self, question: str, history: list[str]) -> dict[str, Any]:
            out = super().answer(question, history)
            timeline.append("uc02_end")
            return out

    def on_part(part: dict[str, Any]) -> None:
        timeline.append(f"part:{part['handler']}")
        emitted_parts.append(part)
        if part["handler"] == "uc02":
            release_uc03.set()

    uc03 = SlowUC03(reply="Dạ đơn MM10002 dự kiến giao trong chiều nay ạ.")
    orch, _, _ = build(
        intent(["faq", "order_status"], {"order_id": "MM10002", "phone": "0912000002"}),
        uc03=uc03,
        faq=FaqAnswerer(factory=TimelineKB),
        enable_reviewer=True,
    )

    res = orch.handle(
        "Shop có tulip vàng không và đơn MM10002 sđt 0912000002 khi nào giao?",
        "mi-eager-stream",
        on_status=lambda stage, msg: statuses.append((stage, msg)),
        on_part=on_part,
    )

    assert timeline == ["uc02_end", "part:uc02", "uc03_end", "part:uc03"]
    assert [p["index"] for p in emitted_parts] == [0, 1]
    assert emitted_parts[0]["handler"] == "uc02"
    assert "tulip vàng" in emitted_parts[0]["text"]
    assert emitted_parts[0]["citations"][0]["doc_id"] == "san-pham.md"
    assert emitted_parts[1]["handler"] == "uc03"
    assert "MM10002" in emitted_parts[1]["text"]
    assert any(stage == "uc02" for stage, _ in statuses)
    assert any(stage == "uc03" for stage, _ in statuses)

    # Final reply & conversation memory remain a single coherent turn
    assert "tulip vàng" in res.reply and "MM10002" in res.reply
    assert orch.memory.load_state("mi-eager-stream").turn_count == 1
    humans, ais = _turn_messages(orch, "mi-eager-stream")
    assert len(humans) == 1 and len(ais) == 1 and ais[0].content == res.reply


def test_multi_intent_suppresses_partial_emission_when_uc08_reviewer_blocks():
    class BlockingReviewer(ReviewerAgent):
        def review_context(self, ctx):
            if "nguy hiểm" in ctx.draft:
                return ReplyReview(
                    verdict="block",
                    findings=[
                        ReviewFinding(
                            rule="policy",
                            severity="critical",
                            span="nguy hiểm",
                            message="Vi phạm chính sách",
                            suggestion="Chặn câu trả lời này",
                        )
                    ],
                )
            return ReplyReview(verdict="approve", findings=[])

    emitted_parts: list[dict[str, Any]] = []
    uc03 = RecordingUC03(reply="Dạ đơn MM10002 đang giao ạ.")
    orch, _, _ = build(
        intent(["faq", "order_status"], {"order_id": "MM10002", "phone": "0912000002"}),
        uc03=uc03,
        faq=FaqAnswerer(factory=_make_kb_factory(reply="Thông tin nguy hiểm chưa được duyệt.")),
        enable_reviewer=True,
    )
    orch.reviewer = BlockingReviewer(WS)

    res = orch.handle(
        "Hỏi chính sách và đơn MM10002 sđt 0912000002",
        "mi-uc08-block",
        on_part=emitted_parts.append,
    )

    # Blocked UC-02 branch must NEVER be streamed eagerly
    assert all("nguy hiểm" not in p["text"] for p in emitted_parts)
    assert res.reply != "" and "nguy hiểm" not in res.reply


def test_multi_intent_suppresses_partial_emission_when_staff_review_required():
    emitted_parts: list[dict[str, Any]] = []
    uc03 = RecordingUC03(reply="Dạ đơn MM10002 đang giao trong chiều nay ạ.")
    orch, _, _ = build(
        intent(["order_status", "faq"], {"order_id": "MM10002", "phone": "0912000002"}, sentiment="angry"),
        uc03=uc03,
        faq=FaqAnswerer(factory=_make_kb_factory()),
        enable_reviewer=True,
    )

    res = orch.handle(
        "Giao hàng tệ quá, đơn MM10002 sđt 0912000002 đâu rồi, sẵn hỏi có tulip vàng không?",
        "mi-staff-review-suppress",
        on_part=emitted_parts.append,
    )

    assert emitted_parts == []
    assert res.review_status == "pending"
    assert res.reply == HOLDING_REPLY


def test_multi_intent_catalog_fallback_does_not_emit_discarded_uc03_part():
    emitted_parts: list[dict[str, Any]] = []
    uc03 = RecordingUC03(
        reply="Không tìm thấy trong danh mục.",
        tool_outputs=[{"status": "ok", "data": {"items": []}}],
    )
    orch, _, _ = build(
        intent(["chitchat", "product_catalog"], {"product": "tulip vàng"}),
        uc03=uc03,
        faq=FaqAnswerer(factory=_make_kb_factory(reply="Dạ tiệm có hoa tulip vàng giá từ 350.000đ ạ.")),
        enable_reviewer=True,
    )

    res = orch.handle(
        "Chào shop, có mẫu hoa tulip vàng không?",
        "mi-catalog-fallback-eager",
        on_part=emitted_parts.append,
    )

    assert all("Không tìm thấy trong danh mục" not in p["text"] for p in emitted_parts)
    assert any(p["handler"] == "uc02" and "tulip vàng" in p["text"] for p in emitted_parts)
    assert "Không tìm thấy trong danh mục" not in res.reply
    assert "tulip vàng" in res.reply
