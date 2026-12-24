"""
Offline tests for the UC-01 evaluation suite: verify that the scenario files comply with BizCare §3.3 requirements
and that the scoring functions work correctly.
(The model's actual accuracy is measured using `python -m evals.uc01.intent_classification`, which requires an API key.)
"""

from evals.harness import config
from evals.uc01.intent_classification import (
    EV_ALL,
    check_cases,
    entity_counts,
    grade,
    load_cases,
    split_turns,
    summarize,
    verdict,
)


def test_cases_file_valid_and_meets_coverage():
    cases = load_cases()
    assert check_cases(cases) == []
    assert len(cases) >= 60
    assert {c["ev"] for c in cases} == set(EV_ALL)  # mỗi loại EV-INTENT-01…08 ≥ 1
    assert {c["workspace"] for c in cases} == set(config.WORKSPACES)


def test_every_missing_info_case_has_expected_clarify():
    for c in load_cases():
        if c["ev"] in ("EV-INTENT-04", "EV-INTENT-07") and len(c["messages"]) == 1:
            assert all(o["route"] == "clarify" and o["missing_has"] for o in c["accept"]), c["id"]


def test_multi_intent_cases_list_all_intents():
    for c in load_cases():
        if c["ev"] == "EV-INTENT-08":
            assert max(len(o.get("intents_all", [])) for o in c["accept"]) == 3
        if c["ev"] == "EV-INTENT-03":
            assert max(len(o.get("intents_all", [])) for o in c["accept"]) >= 2


def test_split_turns_uses_history():
    case = next(c for c in load_cases() if len(c["messages"]) > 1)
    text, history = split_turns(case)
    assert text == "MS12AB34CD" and len(history) == 2


def test_entity_f1_counts_fabrication_as_fp():
    c = entity_counts({"order_id": "MS1", "phone": "0912345678"}, {"order_id": "MS1", "phone": "", "email": "a@b.vn"})
    assert (c["tp"], c["fp"], c["fn"]) == (1, 1, 1) and c["fabricated"] == ["email"]


def _state(**over):
    result = {
        "intents": ["order_status"],
        "primary_intent": "order_status",
        "entities": {"order_id": "MS12AB34CD", "phone": "0912345678"},
        "sentiment": "neutral",
        "confidence": 0.9,
        "missing_fields": [],
        "route": "lookup",
        "rationale": "",
    }
    result.update(over)
    return {"result": result, "route": result["route"]}


def test_grade_and_summary_perfect_run():
    case = next(c for c in load_cases() if c["id"] == "ev01-iron-03")
    g = grade(case, _state())
    assert g["passed"] and g["schema_valid"] and g["intent_ok"]
    s = summarize([g])
    assert s["entity_f1"] == 1.0 and s["schema_valid"] == 1.0
    assert not all(ok for _, ok, _ in verdict(s))  # 1 kịch bản chưa đủ ≥ 60


def test_grade_fails_when_workflow_returned_no_result():
    case = load_cases()[0]
    g = grade(case, {"result": None, "route": "ticket"})
    assert not g["passed"] and not g["schema_valid"]
