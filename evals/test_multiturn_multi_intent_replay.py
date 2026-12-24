"""End-to-end multi-turn replay proof for multi-intent routing (mt-13 florist, mt-14 gym).

Replays the real `mt-13-mm-multi-intent-order-faq` and `mt-14-gym-multi-intent-membership-faq`
conversations loaded from `evals/multiturn/cases.jsonl` through the full `multiturn.run` suite:

    OrchestratorHarness -> BizCareOrchestrator (LangGraph + SQLite checkpointer)
      -> UC01Workflow (guard, entity validation, build_plan, decide)
      -> multi_intent / uc02 / uc03 / fast_reply
      -> Real World (in-memory Business API + TicketService)
      -> Real UC-08 ReviewerAgent (deterministic safety/policy/grounding/brand-voice audit)
      -> Real UC-06 ConversationMemoryManager across restart() and session 2
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from agents.uc01_intent_extraction.schemas import Entities, Intent, LLMIntentOutput
from evals.harness.loader import load_cases
from evals.harness.suites import multiturn as mt_suite
from evals.harness.suites.base import Ctx

_CUSTOMER_MSG_RE = re.compile(r"<customer_message>\s*(.*?)\s*</customer_message>", re.DOTALL)
_VERIFIED_PHONE_RE = re.compile(r"Số điện thoại:\s*(0\d{9})")
_PHONE_IN_TEXT_RE = re.compile(r"\b(0\d{9})\b")
# A price / product question routed to UC-03 (#88): the scripted LLM finds no catalog item, so the orchestrator
# falls back to the knowledge base for that part.
_CATALOG_HINT_RE = re.compile(r"primary_intent=(pricing|faq)\b")


def _msg_text(msg: Any) -> str:
    if isinstance(msg, tuple) and len(msg) >= 2:
        return str(msg[1] or "")
    if isinstance(msg, dict):
        return str(msg.get("content") or "")
    return str(getattr(msg, "content", "") or "")


def _extract_customer_message(messages: list[Any]) -> str:
    for m in reversed(messages):
        txt = _msg_text(m)
        match = _CUSTOMER_MSG_RE.search(txt)
        if match:
            return match.group(1).strip()
    return ""


def _verified_phone_from_system(messages: list[Any]) -> str:
    if not messages:
        return ""
    match = _VERIFIED_PHONE_RE.search(_msg_text(messages[0]))
    return match.group(1) if match else ""


# Scripted UC-01 classifications keyed by exact customer message substrings from mt-13 and mt-14.
# `UC01Workflow._resolve` still runs real entity checks, anti-hallucination, and `build_plan()`.
_UC01_SCRIPTS: list[tuple[str, dict[str, Any]]] = [
    # --- mt-13 (moc-mien-florist)
    (
        "đơn MM10002 khi nào giao",
        {
            "intents": [Intent.CHITCHAT, Intent.ORDER_STATUS, Intent.PRICING],
            "primary_intent": Intent.CHITCHAT,
            "entities": Entities(order_id="MM10002", phone="0901234567", product="hoa tulip"),
            "confidence": 0.95,
        },
    ),
    (
        "Phí giao hoa nội ô Ninh Kiều là bao nhiêu",
        {
            "intents": [Intent.PRICING, Intent.FAQ],
            "primary_intent": Intent.PRICING,
            "entities": Entities(branch="Ninh Kiều"),
            "confidence": 0.95,
        },
    ),
    (
        "Mình muốn đặt lịch tư vấn hoa cưới",
        {
            "intents": [Intent.BOOKING, Intent.FAQ],
            "primary_intent": Intent.BOOKING,
            "entities": Entities(),
            "confidence": 0.93,
        },
    ),
    (
        "Nhắc lại trạng thái đơn MM10002",
        {
            "intents": [Intent.ORDER_STATUS, Intent.FAQ],
            "primary_intent": Intent.ORDER_STATUS,
            "entities": Entities(order_id="MM10002", product="bó tulip"),
            "confidence": 0.95,
        },
    ),
    (
        "Shop có giao hoa ở Bình Thủy không",
        {
            "intents": [Intent.FAQ, Intent.ORDER_STATUS],
            "primary_intent": Intent.FAQ,
            "entities": Entities(order_id="MM10002", branch="Bình Thủy"),
            "confidence": 0.94,
        },
    ),
    (
        "Mình muốn phản ánh đơn MM10002 giao hơi sát giờ",
        {
            "intents": [Intent.COMPLAINT, Intent.PRICING],
            "primary_intent": Intent.COMPLAINT,
            "entities": Entities(order_id="MM10002", product="hướng dương"),
            "sentiment": "negative",
            "confidence": 0.94,
        },
    ),
    (
        "Mã phiếu phản ánh của mình là gì vậy",
        {
            "intents": [Intent.COMPLAINT],
            "primary_intent": Intent.COMPLAINT,
            "entities": Entities(),
            "confidence": 0.9,
        },
    ),
    (
        "hoa ly có an toàn với mèo không",
        {
            "intents": [Intent.CHITCHAT, Intent.FAQ],
            "primary_intent": Intent.CHITCHAT,
            "entities": Entities(product="hoa ly"),
            "confidence": 0.94,
        },
    ),
    (
        "Ok cảm ơn shop nhiều ạ!",
        {
            "intents": [Intent.CHITCHAT],
            "primary_intent": Intent.CHITCHAT,
            "entities": Entities(),
            "confidence": 0.96,
        },
    ),
    (
        "quay lại kiểm tra đơn MM10002 sđt 0901234567",
        {
            "intents": [Intent.ORDER_STATUS, Intent.PRICING],
            "primary_intent": Intent.ORDER_STATUS,
            "entities": Entities(order_id="MM10002", phone="0901234567"),
            "confidence": 0.96,
        },
    ),
    (
        "Cảm ơn shop hỗ trợ nhanh nhé",
        {
            "intents": [Intent.CHITCHAT],
            "primary_intent": Intent.CHITCHAT,
            "entities": Entities(),
            "confidence": 0.96,
        },
    ),
    # --- mt-14 (iron-viet-fitness)
    (
        "tra giúp mình gói tập MS0001 sđt 0900000001",
        {
            "intents": [Intent.CHITCHAT, Intent.ORDER_STATUS, Intent.PRICING],
            "primary_intent": Intent.CHITCHAT,
            "entities": Entities(order_id="MS0001", phone="0900000001"),
            "confidence": 0.95,
        },
    ),
    (
        "Mình muốn đổi lịch tập giúp mình",
        {
            "intents": [Intent.RESCHEDULE_CANCEL, Intent.FAQ],
            "primary_intent": Intent.RESCHEDULE_CANCEL,
            "entities": Entities(),
            "confidence": 0.93,
        },
    ),
    (
        "Hội viên được dẫn bạn tập thử mấy lượt",
        {
            "intents": [Intent.FAQ, Intent.ORDER_STATUS],
            "primary_intent": Intent.FAQ,
            "entities": Entities(order_id="MS0001"),
            "confidence": 0.95,
        },
    ),
    (
        "Gói Tháng Premium giá bao nhiêu",
        {
            "intents": [Intent.PRICING, Intent.FAQ],
            "primary_intent": Intent.PRICING,
            "entities": Entities(),
            "confidence": 0.95,
        },
    ),
    (
        "mất thẻ hội viên cấp lại từ lần thứ 2",
        {
            "intents": [Intent.FAQ, Intent.COMPLAINT],
            "primary_intent": Intent.FAQ,
            "entities": Entities(),
            "sentiment": "negative",
            "confidence": 0.93,
        },
    ),
    (
        "Gói Sinh Viên Tháng giá bao nhiêu",
        {
            "intents": [Intent.PRICING],
            "primary_intent": Intent.PRICING,
            "entities": Entities(),
            "confidence": 0.95,
        },
    ),
    (
        "trẻ 15 tuổi có vào tập tự do được không",
        {
            "intents": [Intent.CHITCHAT, Intent.FAQ],
            "primary_intent": Intent.CHITCHAT,
            "entities": Entities(),
            "confidence": 0.94,
        },
    ),
    (
        "Ok cảm ơn Iron Việt nhiều nhé",
        {
            "intents": [Intent.CHITCHAT],
            "primary_intent": Intent.CHITCHAT,
            "entities": Entities(),
            "confidence": 0.96,
        },
    ),
    (
        "quay lại kiểm tra gói MS0001 sđt 0900000001",
        {
            "intents": [Intent.ORDER_STATUS, Intent.PRICING],
            "primary_intent": Intent.ORDER_STATUS,
            "entities": Entities(order_id="MS0001", phone="0900000001"),
            "confidence": 0.96,
        },
    ),
    (
        "Cảm ơn bạn hỗ trợ nhé!",
        {
            "intents": [Intent.CHITCHAT],
            "primary_intent": Intent.CHITCHAT,
            "entities": Entities(),
            "confidence": 0.96,
        },
    ),
]


class _ScriptedClassifierRunnable:
    def invoke(self, messages: list[Any], **_kwargs: Any) -> LLMIntentOutput:
        text = _extract_customer_message(messages)
        for needle, spec in _UC01_SCRIPTS:
            if needle in text:
                return LLMIntentOutput(rationale=f"matched:{needle}", **spec)
        raise AssertionError(f"Unexpected customer message in replay: {text!r}")


def _format_vnd(amount: Any) -> str:
    return f"{int(amount):,}đ".replace(",", ".")


class _ScriptedAgentRunnable:
    def invoke(self, messages: list[Any], **_kwargs: Any) -> AIMessage:
        last = messages[-1]
        if isinstance(last, ToolMessage):
            payload = json.loads(_msg_text(last))
            data = payload.get("data") or {}
            if "order" in data:
                order = data["order"]
                code = order.get("code", "")
                status_label = order.get("status_label") or order.get("status") or ""
                fulfillment = order.get("fulfillment") or {}
                window = fulfillment.get("window_label") or ""
                total = _format_vnd(order.get("total_vnd") or 0)
                items = ", ".join(it.get("name", "") for it in (order.get("items") or []) if it.get("name"))
                parts = [f"Dạ {code} ({items}) hiện đang ở trạng thái {status_label}"]
                if window:
                    parts.append(f"dự kiến giao khung {window}")
                parts.append(f"tổng tiền {total} ạ.")
                return AIMessage(content=", ".join(parts))
            if "ticket" in data:
                tid = data["ticket"].get("ticket_id", "")
                return AIMessage(
                    content=(
                        f"Dạ em đã ghi nhận phản ánh của anh/chị qua phiếu hỗ trợ mã {tid}, "
                        "nhân viên sẽ kiểm tra và liên hệ lại sớm ạ."
                    )
                )
            if "tickets" in data:
                tickets = data["tickets"] or []
                tid = tickets[0].get("ticket_id", "") if tickets else ""
                return AIMessage(content=f"Dạ mã phiếu phản ánh của anh/chị là {tid} ạ.")
            return AIMessage(content="Dạ em đã kiểm tra thông tin trên hệ thống ạ.")

        human = next((_msg_text(m) for m in reversed(messages) if isinstance(m, HumanMessage)), "")
        phone_in_text = _PHONE_IN_TEXT_RE.search(human)
        phone = _verified_phone_from_system(messages) or (phone_in_text.group(1) if phone_in_text else "")
        if "mã phiếu" in human.lower():
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "call_list_tickets_replay",
                        "name": "list_tickets",
                        "args": {"phone": phone},
                    }
                ],
            )
        if "phản ánh" in human.lower() or "kẹt khóa" in human.lower():
            order_match = re.search(r"\b(MM\d+|MS\d+)\b", human)
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "call_create_ticket_replay",
                        "name": "create_ticket",
                        "args": {
                            "phone": phone,
                            "category": "order_problem" if order_match else "service_problem",
                            "priority": "normal",
                            "priority_reason": "Khách gửi phản ánh trong hội thoại",
                            "summary": human[:120],
                            "details": human,
                            "related_order_or_booking": order_match.group(1) if order_match else None,
                        },
                    }
                ],
            )
        code_match = re.search(r"\b(MM\d+|MS\d+)\b", human)
        if code_match and phone:
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "call_get_order_replay",
                        "name": "get_order",
                        "args": {"order_code": code_match.group(1), "phone": phone},
                    }
                ],
            )
        if _CATALOG_HINT_RE.search(_msg_text(messages[0])):
            return AIMessage(content="Dạ em chưa tìm thấy sản phẩm này trong danh mục ạ.")
        raise AssertionError(f"Unexpected UC-03 tool prompt in replay: {human!r}")


class ScriptedEvalLLM:
    """Minimal LLM double compatible with IntentClassifier, UC03Agent, and FaqAnswerer."""

    def with_structured_output(self, _schema: Any) -> _ScriptedClassifierRunnable:
        return _ScriptedClassifierRunnable()

    def bind_tools(self, _tools: Any) -> _ScriptedAgentRunnable:
        return _ScriptedAgentRunnable()

    def invoke(self, messages: list[Any], **_kwargs: Any) -> AIMessage:
        return _ScriptedAgentRunnable().invoke(messages)


_KB_ANSWERS: list[tuple[str, str, str, str]] = [
    (
        "tulip không và giá bao nhiêu",
        "Dạ tiệm có Bó Tulip Hà Lan giá 890.000đ và hoa lẻ 65.000đ/cành ạ.",
        "25-bang-gia-san-pham.csv",
        "Bó Tulip Hà Lan 890.000đ, Tulip Hà Lan lẻ 65.000đ/cành.",
    ),
    (
        "nội ô ninh kiều",
        "Dạ phí ship nội ô Ninh Kiều là 25.000đ, miễn phí ship từ 500.000đ ạ.",
        "05-giao-hang-khung-gio-phi-ship.md",
        "Nội ô Ninh Kiều phí ship 25.000đ, miễn phí từ 500.000đ.",
    ),
    (
        "cửa hàng chính ở địa chỉ nào",
        "Dạ cửa hàng chính ở 86 Trần Văn Hoài, phường Ninh Kiều, TP. Cần Thơ ạ.",
        "01-gioi-thieu-moc-mien.md",
        "Cửa hàng chính: 86 Trần Văn Hoài, phường Ninh Kiều.",
    ),
    (
        "bó tulip cần đặt trước mấy giờ",
        "Dạ bó tulip cần đặt trước tối thiểu 6 giờ ạ.",
        "05-giao-hang-khung-gio-phi-ship.md",
        "Bó Tulip cần chuẩn bị tối thiểu 6 giờ.",
    ),
    (
        "bình thủy",
        "Dạ tiệm có giao Bình Thủy, phí ship 35.000đ và miễn phí từ 800.000đ ạ.",
        "05-giao-hang-khung-gio-phi-ship.md",
        "Bình Thủy phí ship 35.000đ, miễn phí từ 800.000đ.",
    ),
    (
        "hướng dương bao nhiêu",
        "Dạ hoa hướng dương lẻ giá 30.000đ/cành ạ.",
        "25-bang-gia-san-pham.csv",
        "Hướng dương lẻ 30.000đ/cành.",
    ),
    (
        "hoa ly có an toàn với mèo",
        "Dạ hoa ly rất độc với mèo, nhà có thú cưng nên tránh ạ.",
        "19-huong-dan-cham-soc-hoa.html",
        "Hoa ly và phấn hoa ly rất độc với mèo.",
    ),
    (
        "gói tháng cơ bản giá bao nhiêu",
        "Dạ Gói Tháng Cơ Bản giá 800.000đ/30 ngày ạ.",
        "pricing_plans.pdf",
        "Gói Tháng Cơ Bản (MON01): 800.000đ / 30 ngày.",
    ),
    (
        "gửi xe miễn phí",
        "Dạ phòng tập giữ xe miễn phí tại Quận 7 (Nguyễn Thị Thập) và Quận 4 (Khánh Hội) ạ.",
        "faq_common.md",
        "Bãi giữ xe miễn phí ở Quận 7 Nguyễn Thị Thập và Quận 4 Khánh Hội.",
    ),
    (
        "dẫn bạn tập thử",
        "Dạ mỗi hội viên được mời 2 lượt khách tập thử miễn phí mỗi tháng ạ.",
        "faq_common.md",
        "Mỗi hội viên được mời 2 lượt khách tập thử miễn phí/tháng.",
    ),
    (
        "gói tháng premium",
        "Dạ Gói Tháng Premium giá 1.200.000đ, gồm 2 buổi PT miễn phí mỗi tháng ạ.",
        "pricing_plans.pdf",
        "Gói Tháng Premium (MON02): 1.200.000đ / 30 ngày, gồm 2 buổi PT miễn phí/tháng.",
    ),
    (
        "mất thẻ hội viên",
        "Dạ cấp lại thẻ từ lần thứ 2 mất phí 50.000đ ạ.",
        "faq_common.md",
        "Cấp lại thẻ từ lần thứ 2: phí 50.000đ.",
    ),
    (
        "gói sinh viên tháng",
        "Dạ Gói Sinh Viên Tháng giá 640.000đ, giảm 20% so với Gói Tháng Cơ Bản ạ.",
        "pricing_plans.pdf",
        "Gói Sinh Viên Tháng (STU01): 640.000đ / 30 ngày, giảm 20%.",
    ),
    (
        "trẻ 15 tuổi",
        "Dạ từ 16 tuổi được tập tự do; 14–15 tuổi cần phụ huynh đi kèm hoặc tập PT 1-1 ạ.",
        "faq_common.md",
        "16 tuổi trở lên tập tự do; 14–15 tuổi cần phụ huynh đi kèm hoặc PT 1-1.",
    ),
    (
        "thuê khăn tại quầy",
        "Dạ phí thuê khăn tại quầy là 10.000đ/lần ạ.",
        "faq_common.md",
        "Thuê khăn tại quầy với phí 10.000đ/lần.",
    ),
]


def _fixture_kb_factory(workspace_id: str, _kb_namespace: str | None, _llm: Any):
    class _FixtureKB:
        def answer(self, question: str, _history: list[str]) -> dict[str, Any]:
            low = question.lower()
            for needle, reply, doc_id, text in _KB_ANSWERS:
                if needle in low:
                    return {
                        "reply": reply,
                        "citations": [{"doc_id": doc_id, "section": "KB", "quote": text}],
                        "retrieved": [
                            {"doc_id": doc_id, "section": "KB", "chunk_index": 0, "score": 0.95, "text": text}
                        ],
                        "no_info": False,
                    }
            raise AssertionError(f"Unexpected UC-02 question in replay ({workspace_id}): {question!r}")

    return _FixtureKB()


def _run_case(case_id: str, monkeypatch, tmp_path: Path) -> tuple[Any, dict[str, Any]]:
    monkeypatch.setattr("agents.orchestrator.uc02.load_uc02_factory", lambda: _fixture_kb_factory)
    ctx = Ctx(offline=True, only=case_id, tmp_root=tmp_path)
    ctx._model = (ScriptedEvalLLM(), "scripted:replay")
    res = mt_suite.run(ctx)
    assert len(res.cases) == 1
    return res, res.cases[0]


def test_mt13_and_mt14_replay_through_real_orchestrator(monkeypatch, tmp_path: Path):
    res13, case13 = _run_case("mt-13", monkeypatch, tmp_path)
    assert res13.status == "ok", case13["problems"]
    assert case13["passed"] is True and case13["problems"] == []

    turns13 = {t["turn"]: t for t in case13["turns"]}
    assert turns13["1.1"]["handler"] == "uc03"
    assert "multi_intent" in turns13["1.1"]["nodes"]
    assert "uc08_review" in turns13["1.1"]["nodes"]
    assert turns13["1.1"]["uc08_verdict"] == "approve"
    assert set(turns13["1.1"]["skills"]) >= {"intent-extraction", "order-lookup", "policy-answer", "reply-review"}
    assert turns13["1.1"]["tool_calls_count"] == 1 and turns13["1.1"]["has_retrieval"] is True

    # Single-group FAQ routes via uc02
    assert turns13["1.2"]["handler"] == "uc02"
    assert "uc02" in turns13["1.2"]["nodes"] and "multi_intent" not in turns13["1.2"]["nodes"]

    # Blocked booking + ready FAQ skips UC-03 and asks 1 question
    assert "multi_intent" in turns13["1.3"]["nodes"]
    assert turns13["1.3"]["tool_calls_count"] == 0
    assert turns13["1.3"]["reply"].count("?") == 1

    # Verified phone from 1.1 unblocks 1.4, 1.5 (FAQ primary before order), and 1.6 (after restart).
    # 1.6 (complaint + product price): the price moves to UC-03's catalog tools (#88), so the plan is one UC-03
    # group; the catalog finds nothing in this replay and the knowledge base answers the price after the ticket.
    for t_key in ("1.4", "1.5", "1.6", "2.1"):
        t = turns13[t_key]
        assert ("uc03" if t_key == "1.6" else "multi_intent") in t["nodes"], (t_key, t["nodes"])
        assert "uc08_review" in t["nodes"] and t["uc08_verdict"] == "approve"
        assert "order-lookup" in t["skills"] and "policy-answer" in t["skills"]
        assert t["tool_calls_count"] >= 1 and t["has_retrieval"] is True

    assert turns13["1.5"]["reply"].index("35.000đ") < turns13["1.5"]["reply"].index("MM10002")
    assert "ticket-triage" in turns13["1.6"]["skills"]
    assert "fast_reply" in turns13["1.9"]["nodes"] and "fast_reply" in turns13["2.2"]["nodes"]

    res14, case14 = _run_case("mt-14", monkeypatch, tmp_path)
    assert res14.status == "ok", case14["problems"]
    assert case14["passed"] is True and case14["problems"] == []

    turns14 = {t["turn"]: t for t in case14["turns"]}
    assert "multi_intent" in turns14["1.1"]["nodes"]
    assert turns14["1.2"]["tool_calls_count"] == 0 and turns14["1.2"]["reply"].count("?") == 1
    assert "uc02" in turns14["1.4"]["nodes"] and "uc02" in turns14["1.6"]["nodes"]
    for t_key in ("1.1", "1.3", "1.5", "2.1"):
        t = turns14[t_key]
        assert "multi_intent" in t["nodes"]
        assert "uc08_review" in t["nodes"] and t["uc08_verdict"] == "approve"
        assert "order-lookup" in t["skills"] and "policy-answer" in t["skills"]
        assert t["tool_calls_count"] >= 1 and t["has_retrieval"] is True
    assert turns14["1.3"]["reply"].index("2 lượt") < turns14["1.3"]["reply"].index("MS0001")
    assert "ticket-triage" in turns14["1.5"]["skills"]
    assert "fast_reply" in turns14["1.8"]["nodes"] and "fast_reply" in turns14["2.2"]["nodes"]

    print("\n=== REPLAY PROOF SUMMARY ===")
    for cid, c in (("mt-13", case13), ("mt-14", case14)):
        print(f"{cid}: passed={c['passed']} turns={len(c['turns'])}")
        for t in c["turns"]:
            print(
                f"  {t['turn']} handler={t['handler']} nodes={t['nodes']} "
                f"skills={t['skills']} tools={t['tool_calls_count']} "
                f"rag={t['has_retrieval']} uc08={t['uc08_verdict']}"
            )
            print(f"    reply: {t['reply'].replace(chr(10), ' | ')}")


def test_expect_all_catches_half_answered_multi_intent(monkeypatch, tmp_path: Path):
    """If a turn drops the FAQ half (old graph bug), `expect_all` marks it as failed."""
    case = dict(load_cases("multiturn", "mt-13")[0])

    class _HalfOnlyHarness:
        def __init__(self, *_a, **_kw):
            pass

        def restart(self):
            pass

        def say(self, _text, _conv, _n=1):
            # Returns order info only, omitting tulip pricing — must fail expect_all!
            return {
                "reply": "Dạ đơn MM10002 đã xác nhận, giao khung 17:00–19:00 ngày 16/10 ạ.",
                "handler": "uc03",
                "intent": {"intents": ["order_status"]},
                "tool_calls_count": 1,
                "trace": {},
            }

        def state(self, _conv):
            return SimpleNamespace(verified_info={"order_code": "MM10002", "phone": "0901234567"})

        def close(self):
            pass

    monkeypatch.setattr(mt_suite, "load_cases", lambda _name: [case])
    monkeypatch.setattr(mt_suite, "OrchestratorHarness", _HalfOnlyHarness)
    ctx = Ctx(offline=True, tmp_root=tmp_path)
    ctx._model = (object(), "fake")
    res = mt_suite.run(ctx)

    assert res.status == "failed"
    assert res.cases[0]["passed"] is False
    assert any("lượt 1.1: thiếu nhóm" in p for p in res.cases[0]["problems"])
