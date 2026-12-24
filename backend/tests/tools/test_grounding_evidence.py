"""Grounding evidence seam: configured workspace facts (staff hours) and policy are legitimate sources.

Regression for the reviewer false-positive that destroyed a correct duplicate-ticket reply:
staff hours come from agent.yaml, not from tool outputs, so they must still count as grounded.
"""

from __future__ import annotations

from tools.grounding import find_ungrounded_facts, grounding_evidence

ORDER_RESULT = {
    "status": "ok",
    "data": {
        "order": {
            "code": "MM10001",
            "status": "confirmed",
            "total_vnd": 418000,
            "fulfillment": {"window_label": "10:00-12:00"},
        }
    },
}


def test_configured_staff_hours_are_grounded(monkeypatch):
    monkeypatch.setenv("STAFF_HOURS", "07:00-21:00")
    reply = "Dạ nhân viên hỗ trợ trong khung 07:00-21:00 ạ."
    evidence = grounding_evidence(None, [ORDER_RESULT])
    assert find_ungrounded_facts(reply, evidence) == []


def test_staff_hours_flagged_when_config_not_in_evidence(monkeypatch):
    monkeypatch.delenv("STAFF_HOURS", raising=False)
    reply = "Dạ nhân viên hỗ trợ trong khung 07:00-21:00 ạ."
    # The engine itself is unchanged: without the configured hours in evidence they are ungrounded.
    assert find_ungrounded_facts(reply, [ORDER_RESULT]) != []


def test_workspace_agent_file_staff_hours_are_grounded():
    # moc-mien-florist/agent.yaml sets staff_hours 07:00-21:00.
    reply = "Dạ nhân viên hỗ trợ trong khung 07:00-21:00 ạ."
    evidence = grounding_evidence("moc-mien-florist", [ORDER_RESULT])
    assert find_ungrounded_facts(reply, evidence) == []


def test_invented_figure_still_flagged_with_full_evidence(monkeypatch):
    monkeypatch.setenv("STAFF_HOURS", "07:00-21:00")
    reply = "Dạ phí giao là 999.000đ ạ."
    assert find_ungrounded_facts(reply, grounding_evidence(None, [ORDER_RESULT])) != []
