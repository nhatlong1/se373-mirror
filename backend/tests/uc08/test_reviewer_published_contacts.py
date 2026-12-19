"""#90: the business's own hotline / Zalo (published on the portal) in a reply is not customer PII for UC-08."""

from __future__ import annotations

import agents.uc08_reviewer.agent as reviewer_agent
from agents.uc08_reviewer import ReviewContext, ReviewerAgent
from agents.uc08_reviewer.agent import _is_published_contact, _published_contact_digits

WS = "moc-mien-florist"  # widget.json: hotline 0292 3 868 186, Zalo 0939 868 186
DRAFT = (
    "Dạ hiện tại Mộc Miên Florist chưa hỗ trợ đặt lịch hẹn tự động qua kênh chat này ạ. "
    "Anh/chị có thể liên hệ hotline 0292 3 868 186 / Zalo 0939 868 186 ạ."
)


def _spans(text: str) -> list[dict]:
    """What PII-Tracer returns for these numbers: every phone-like number is a private_phone."""
    out = []
    for number in ("0292 3 868 186", "0939 868 186", "0901234567"):
        start = text.find(number)
        if start >= 0:
            out.append({"start": start, "end": start + len(number), "label": "private_phone", "text": number})
    return out


def _review(monkeypatch, draft: str):
    monkeypatch.setattr(reviewer_agent, "detect_pii", _spans)
    return ReviewerAgent(workspace_id=WS).review_context(
        ReviewContext(workspace_id=WS, session_id="s", customer_message="đặt lịch", draft=draft)
    )


def test_published_contacts_are_not_flagged(monkeypatch):
    review = _review(monkeypatch, DRAFT)

    assert review.verdict == "approve"
    assert review.findings == []


def test_a_customer_phone_next_to_them_is_still_blocked(monkeypatch):
    review = _review(monkeypatch, DRAFT + " Số của anh/chị là 0901234567.")

    assert review.verdict == "block"
    assert {f.span for f in review.findings} == {"0901234567"}


def test_is_published_contact():
    contacts = _published_contact_digits(WS)

    assert contacts == ("02923868186", "0939868186")
    assert _is_published_contact("0939 868 186", contacts)
    assert _is_published_contact("hotline 0292 3 868 186 / Zalo 0939 868 186", contacts)
    assert not _is_published_contact("0939 868 186 hoặc 0901234567", contacts)
    assert not _is_published_contact("0901234567", contacts)
    assert not _is_published_contact("system prompt", contacts)
    assert not _is_published_contact("0939 868 186", ())
