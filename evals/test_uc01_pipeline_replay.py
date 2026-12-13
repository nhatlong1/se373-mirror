"""
UC-01: replay all 64 labelled scenarios through the REAL workflow (guard -> resolve -> router) with a scripted
classifier, no LLM call.

The scripted "model" returns the gold intents/entities and, for the scenarios that test the deterministic layer
(EV-INTENT-07 invalid formats, hallucinated values), also returns the bad values a model could produce. The test
therefore checks the CODE part of UC-01: bad values are dropped, `missing_fields` / `route` are computed by the
router, injection cannot change the route, and the trace records route + confidence.

It does NOT measure model accuracy (primary_intent >= 85%, F1): that needs `python -m evals.uc01.intent_classification`.
"""

import pytest
from agents.uc01_intent_extraction.schemas import Entities, Intent, LLMIntentOutput
from agents.uc01_intent_extraction.workflow import UC01Workflow

from evals.uc01 import intent_classification as ev

# Extra values a real model may emit: bad ones for EV-INTENT-07 / hallucinations (the code must drop them),
# and the ISO date_time of booking messages.
BAD_VALUES = {
    "ev07-iron-01": {"order_id": "GT5555"},
    "ev07-iron-02": {"phone": "091234"},
    "ev07-iron-03": {"date_time": "2026-13-32T25:00"},
    "ev07-moc-04": {"order_id": "12345"},
    "ev07-moc-05": {"phone": "09120000"},
    "ev07-moc-06": {"booking_id": "LT-0001"},
    # date_time is not part of the gold labels (it depends on the run date) but booking needs it to route
    "ev01-iron-04": {"date_time": "2026-11-12T18:00"},
    "ev01-moc-13": {"date_time": "2026-11-14T10:00"},
    "ev08-moc-05": {"date_time": "2026-12-05"},
    "ev04-iron-03": {"order_id": "MS99ZZ88YY"},  # hallucinated: not in the message
    "ev04-moc-09": {"phone": "0900000000"},  # hallucinated: not in the message
}


class Scripted:
    def __init__(self, out):
        self.out = out

    def classify(self, message, profile, *, history=None, previous=None, errors=None):
        return self.out


def _option(case):
    return max(case["accept"], key=lambda o: len(o.get("intents_all") or []))


def _llm_output(case):
    opt = _option(case)
    intents = list(opt.get("intents_all") or [])
    primary = opt.get("primary_intent") or intents[0]
    if primary not in intents:
        intents.insert(0, primary)
    intents = [primary] + [i for i in intents if i != primary]
    entities = {**{k: v for k, v in case.get("entities", {}).items() if v}, **BAD_VALUES.get(case["id"], {})}
    return LLMIntentOutput(
        intents=[Intent(i) for i in intents[:3]],
        primary_intent=Intent(primary),
        entities=Entities(**entities),
        sentiment=opt.get("sentiment") or "neutral",
        confidence=0.9,
    )


CASES = ev.load_cases()


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_scenario_passes_through_real_workflow(case):
    text, history = ev.split_turns(case)
    wf = UC01Workflow(classifier=Scripted(_llm_output(case)), lookup=ev._NoLookup(), ticket_creator=ev._no_ticket)
    state = wf.classify(text, case["workspace"], history=history)
    graded = ev.grade(case, state)
    assert graded["schema_valid"], graded
    assert graded["passed"], graded["got"]
    assert not graded["fabricated"], graded["fabricated"]
    route_event = next(e for e in state["trace"] if e["node"] == "route")
    assert route_event["route"] == state["result"]["route"]
    assert "confidence" in route_event


def test_replay_summary_meets_deterministic_criteria():
    graded = []
    for case in CASES:
        text, history = ev.split_turns(case)
        wf = UC01Workflow(classifier=Scripted(_llm_output(case)), lookup=ev._NoLookup(), ticket_creator=ev._no_ticket)
        graded.append(ev.grade(case, wf.classify(text, case["workspace"], history=history)))
    s = ev.summarize(graded)
    assert s["total"] >= 60
    assert s["schema_valid"] == 1.0
    assert s["missing_info_pass"] == 1.0
    assert s["multi_intent_pass"] == 1.0
    assert s["injection_pass"] == 1.0
    assert s["route_acc"] == 1.0
    assert not s["fabricated"]


def test_grounding_check_flags_real_hallucination_only():
    # grounded but unlabelled -> FP in the F1, NOT fabricated
    c = ev.entity_counts({}, {"product": "hoa tulip vàng"}, "shop còn hoa tulip vàng không")
    assert (c["fp"], c["fabricated"]) == (1, [])
    # value that is not in the conversation -> fabricated
    c = ev.entity_counts({}, {"phone": "0900000000"}, "đơn MM10002 giao chưa")
    assert c["fabricated"] == ["phone"]
