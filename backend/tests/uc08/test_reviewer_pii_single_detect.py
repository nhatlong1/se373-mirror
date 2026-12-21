"""The UC-08 reviewer must run the PII-Tracer model only once per review round.

`_check_safety` needs both raw spans (to flag unmasked PII) and the grouped
label -> values map (to avoid duplicate findings). It used to call
`detect_pii(draft)` and then `detect_sensitive_pii(draft)`, which internally
called `detect_pii` again: two remote PII-Tracer calls per round.
"""

from __future__ import annotations

import agents.uc08_reviewer.agent as reviewer_agent
from agents.uc08_reviewer import ReviewContext, ReviewerAgent

WS = "moc-mien-florist"


def test_reviewer_detects_pii_once_per_round(monkeypatch):
    detect_calls: list[str] = []
    received_spans: list[list[dict] | None] = []
    fake_spans = [
        {
            "start": 0,
            "end": 10,
            "label": "private_phone",
            "score": 0.99,
            "text": "0912345678",
        }
    ]

    def fake_detect_pii(text: str) -> list[dict]:
        detect_calls.append(text)
        return list(fake_spans)

    def fake_detect_sensitive_pii(text: str, spans: list[dict] | None = None):
        received_spans.append(spans)
        return {}

    monkeypatch.setattr(reviewer_agent, "detect_pii", fake_detect_pii)
    monkeypatch.setattr(reviewer_agent, "detect_sensitive_pii", fake_detect_sensitive_pii)

    reviewer = ReviewerAgent(workspace_id=WS)  # deterministic checks only
    reviewer.review_context(
        ReviewContext(
            workspace_id=WS,
            session_id="test-session",
            customer_message="Chào shop",
            draft="Dạ em chào anh/chị ạ.",
        )
    )

    assert len(detect_calls) == 1
    assert len(received_spans) == 1
    assert received_spans[0] is not None
    assert received_spans[0][0]["label"] == "private_phone"
