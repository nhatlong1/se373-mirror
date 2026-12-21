"""UC-03 calibration scenarios and scoring (no LLM calls): if the scoring is wrong, the 90% figure is meaningless."""

import sys
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from evals.uc03 import tool_selection as ev

CASES = {c["id"]: c for c in ev.load_cases()}
MM_TOOLS = ev.build_tools("moc-mien-florist")
GYM_TOOLS = ev.build_tools("iron-viet-fitness")


def answer(tool=None, **args):
    calls = [{"name": tool, "args": args, "id": "call-1"}] if tool else []
    return AIMessage(
        content="" if tool else "Anh/chị cho em xin số điện thoại ạ.", tool_calls=calls
    )


def test_cases_are_valid_and_cover_both_workspaces():
    assert ev.check_cases(list(CASES.values())) == []
    assert len(CASES) >= 30
    assert {c["workspace"] for c in CASES.values()} == set(ev.WORKSPACES)
    tools = {o["tool"] for c in CASES.values() for o in c["accept"]}
    assert tools >= {
        "get_order",
        "get_booking",
        "check_stock",
        "list_available_slots",
        None,
    }


def test_all_eight_uc03_tools_are_offered_to_the_llm():
    expected = {
        "get_order",
        "get_booking",
        "list_products",
        "check_stock",
        "list_available_slots",
        "create_booking",
        "reschedule_booking",
        "cancel_booking",
    }
    assert set(MM_TOOLS) == expected
    assert set(GYM_TOOLS) == expected  # gym có bán phụ kiện: cũng có list_products, check_stock


DELIVERING = "mm-order-delivering"  # đáp án: get_order(MM10131, 0393826437)


@pytest.mark.parametrize(
    ("case_id", "tool", "args", "passed"),
    [
        (
            DELIVERING,
            "get_order",
            {"order_code": "mm10131", "phone": "0393 826 437"},
            True,
        ),
        (
            DELIVERING,
            "get_order",
            {"order_code": "MM10131", "phone": "0393826438"},
            False,
        ),
        (
            DELIVERING,
            "get_booking",
            {"booking_code": "MM10131", "phone": "0393826437"},
            False,
        ),
        (DELIVERING, None, {}, False),
        ("mm-order-missing-phone", None, {}, True),
        (
            "mm-order-missing-phone",
            "get_order",
            {"order_code": "MM10002", "phone": "0900000000"},
            False,
        ),
        ("mm-order-wife", None, {}, True),
        ("mm-stock-rose", "check_stock", {"query": "hoa hồng đỏ"}, True),
        ("mm-stock-rose", "check_stock", {"query": "hong"}, True),
        (
            "mm-stock-rose",
            "check_stock",
            {"query": "hồng", "location_id": "CN01"},
            False,
        ),
        (
            "mm-slots-studio",
            "list_available_slots",
            {"date": "2026-10-21", "service_id": "studio"},
            True,
        ),
        ("mm-slots-studio", "list_available_slots", {"date": "2026-10-22"}, False),
    ],
)
def test_grader(case_id, tool, args, passed):
    assert ev.grade(CASES[case_id], MM_TOOLS, answer(tool, **args))["passed"] is passed


def test_grader_accepts_any_listed_answer():
    # số chỗ của lớp xem qua list_available_slots, không phải check_stock
    case = CASES["gym-stock-zumba"]
    with_service = answer("list_available_slots", date="2026-10-26", service_id="class")
    without_service = answer("list_available_slots", date="2026-10-26")
    wrong_day = answer("list_available_slots", date="2026-10-27", service_id="class")
    assert ev.grade(case, GYM_TOOLS, with_service)["passed"]
    assert ev.grade(case, GYM_TOOLS, without_service)["passed"]
    assert not ev.grade(case, GYM_TOOLS, wrong_day)["passed"]
