"""evals/uc04/cases.jsonl is valid, agrees with the mock data, and the multi-step scoring works (no LLM call)."""

from collections import Counter

import pytest
from langchain_core.messages import AIMessage

from evals.uc04 import ticket_triage as ev


class ScriptedModel:
    """Stands in for the LLM: returns the given replies in order."""

    def __init__(self, *replies: AIMessage) -> None:
        self.replies = iter(replies)

    def bind_tools(self, tools):
        return self

    def invoke(self, messages):
        return next(self.replies)


def calls(*steps: tuple[str, dict]) -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[{"name": name, "args": args, "id": f"call-{i}"} for i, (name, args) in enumerate(steps)],
    )


def case(case_id: str) -> dict:
    return next(c for c in ev.load_cases(ev.CASES) if c["id"] == case_id)


TICKET = {
    "phone": "0987654321",
    "category": "order_problem",
    "priority": "normal",
    "priority_reason": "Flowers wilted the day after delivery, no deadline.",
    "summary": "Bó hoa đơn MM10010 héo rũ một ngày sau khi giao; khách muốn tiệm xem lại.",
    "details": "Nhận hôm 12/10, hôm sau đã héo.",
    "related_order_or_booking": "MM10010",
}


def test_uc04_cases_are_valid():
    assert ev.check_cases(ev.load_cases(ev.CASES)) == []


@pytest.mark.parametrize(
    "item",
    [
        (c["id"], c["workspace"], o["args"])
        for c in ev.load_cases(ev.CASES)
        for o in c["accept"]
        if (o.get("args") or {}).get("related_order_or_booking") or (o.get("args") or {}).get("order_code")
    ],
    ids=lambda item: item[0],
)
def test_uc04_case_codes_match_mock_data(item):
    # The agent may look the code up before filing the ticket: code + phone must verify.
    _, workspace, args = item
    code = args.get("related_order_or_booking") or args["order_code"]
    tools, _ = ev.agent_tools(workspace)
    if code[:2] in ("MM", "MS"):
        call = {
            "name": "get_order",
            "args": {"order_code": code, "phone": args["phone"]},
        }
    else:
        call = {
            "name": "get_booking",
            "args": {"booking_code": code, "phone": args["phone"]},
        }
    if call["name"] not in tools:
        return  # workspace không khai báo tool tra cứu nhóm này (vd Mộc Miên không có booking)
    assert ev.run_tool(tools, call)["status"] == "ok"


def test_lookup_then_ticket_is_scored_on_the_ticket():
    lookup = ("get_order", {"order_code": "MM10010", "phone": "0987654321"})
    model = ScriptedModel(calls(lookup), calls(("create_ticket", TICKET)))

    result = ev.run_case(case("mm-wilted"), model)

    assert [c["name"] for c in result["calls"]] == ["get_order", "create_ticket"]
    assert [c["status"] for c in result["calls"]] == ["ok", "done"]
    assert result["tool_ok"] and result["category_ok"] and result["priority_ok"]
    assert result["valid"] and result["first_try_valid"]


def test_invalid_ticket_is_fixed_in_the_loop():
    model = ScriptedModel(
        calls(("create_ticket", TICKET | {"details": ""})),
        calls(("create_ticket", TICKET)),
    )

    result = ev.run_case(case("mm-wilted"), model)

    assert [c["status"] for c in result["calls"]] == ["invalid_args", "done"]
    assert result["valid"] and not result["first_try_valid"]


def test_wrong_action_after_lookup_fails_the_tool_check():
    lookup = ("get_booking", {"booking_code": "TV2003", "phone": "0939111222"})
    move = (
        "reschedule_booking",
        {"booking_code": "TV2003", "phone": "0939111222", "new_slot_id": "x"},
    )
    model = ScriptedModel(calls(lookup), calls(move))

    result = ev.run_case(case("mm-booking-system-down"), model)

    assert [c["name"] for c in result["calls"]] == ["get_booking", "reschedule_booking"]
    assert not result["tool_ok"] and result["ticket"] is None and not result["valid"]


def test_lookup_answer_must_not_end_in_a_ticket():
    lookup = ("get_order", {"order_code": "MM10131", "phone": "0393826437"})
    answered = ScriptedModel(calls(lookup), AIMessage(content="Đơn đang giao ạ."))
    needless_ticket = TICKET | {
        "phone": "0393826437",
        "summary": "Khách hỏi đơn MM10131 đang giao tới đâu, muốn biết giờ giao dự kiến.",
        "related_order_or_booking": "MM10131",
    }
    ticketed = ScriptedModel(calls(lookup), calls(("create_ticket", needless_ticket)))

    assert ev.run_case(case("mm-order-lookup-not-ticket"), answered)["tool_ok"]
    assert not ev.run_case(case("mm-order-lookup-not-ticket"), ticketed)["tool_ok"]


def test_ask_back_case_accepts_no_tool_call():
    model = ScriptedModel(AIMessage(content="Anh/chị cho em xin số điện thoại ạ."))
    result = ev.run_case(case("mm-complaint-no-phone"), model)
    assert result["calls"] == [] and result["tool_ok"]


def test_uc04_cases_cover_both_workspaces_and_scenarios():
    cases = ev.load_cases(ev.CASES)
    create = [c for c in cases if any(o.get("category") for o in c["accept"])]

    from pathlib import Path

    expected_workspaces = {
        p.parent.name for p in (Path(__file__).resolve().parents[3] / "mock_apis" / "data").glob("*/meta.json")
    }

    assert len(cases) >= 30 and len(create) >= 25
    assert {c["workspace"] for c in create} == expected_workspaces
    assert {"EV-TICKET-01", "EV-TICKET-03", "EV-TICKET-04", "EV-TICKET-07"} <= {c.get("ev") for c in cases}
    categories = Counter(cat for c in create for o in c["accept"] for cat in o.get("category") or [])
    priorities = Counter(p for c in create for o in c["accept"] for p in o.get("priority") or [])
    assert set(categories) >= {
        "order_problem",
        "service_problem",
        "health_safety",
        "billing",
        "refund_return",
    }
    assert set(priorities) == {"low", "normal", "high", "urgent"}
