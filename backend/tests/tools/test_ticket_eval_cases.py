"""evals/uc04/cases.jsonl is valid and covers the scenario types (no LLM call)."""

from collections import Counter

from evals.uc04 import ticket_triage as ev


def test_uc04_cases_are_valid():
    assert ev.check_cases(ev.load_cases(ev.CASES)) == []


def test_uc04_cases_cover_both_workspaces_and_scenarios():
    cases = ev.load_cases(ev.CASES)
    create = [c for c in cases if any(o.get("category") for o in c["accept"])]

    assert len(cases) >= 30 and len(create) >= 25
    assert {c["workspace"] for c in create} == {"iron-viet-fitness", "moc-mien-florist"}
    assert {"EV-TICKET-01", "EV-TICKET-03", "EV-TICKET-04", "EV-TICKET-07"} <= {
        c.get("ev") for c in cases
    }
    categories = Counter(
        cat for c in create for o in c["accept"] for cat in o.get("category") or []
    )
    priorities = Counter(
        p for c in create for o in c["accept"] for p in o.get("priority") or []
    )
    assert set(categories) >= {
        "order_problem",
        "service_problem",
        "health_safety",
        "billing",
        "refund_return",
    }
    assert set(priorities) == {"low", "normal", "high", "urgent"}
