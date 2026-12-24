"""Human-review gate must ground the FINAL draft, not UC-03's stale pre-review facts (BizCare §3.6/§3.8).

Regression: a stale `ungrounded_facts` list (e.g. configured staff hours) forced a needless human
review with a reason that no longer matched the reply the customer actually receives.
"""

from __future__ import annotations

from orch_fakes import FakeUC03, build, intent


def test_gate_does_not_review_when_final_draft_is_grounded():
    # UC-03 flagged the configured staff hours, but they are legitimate workspace config.
    uc03 = FakeUC03(
        reply="Dạ em đã ghi nhận phiếu TK542665 ạ. Nhân viên hỗ trợ trong khung 07:00-21:00 ạ.",
        ungrounded=["giờ 07:00", "giờ 21:00"],
    )
    orch, _, _ = build(
        intent(["order_status"], {"order_id": "MM10131", "phone": "0393826437"}),
        uc03=uc03,
        enable_reviewer=False,
    )
    res = orch.handle("Đơn MM10131 sđt 0393826437 tới đâu rồi?", "s-gate-final")
    assert res.review_status is None
    assert res.review_id is None


def test_gate_still_reviews_a_genuinely_ungrounded_final_draft():
    uc03 = FakeUC03(
        reply="Dạ đơn của anh/chị dự kiến giao lúc 23:45 ngày 31/12 ạ.",
        ungrounded=["giờ 23:45", "ngày 31/12"],
    )
    orch, _, _ = build(
        intent(["order_status"], {"order_id": "MM10131", "phone": "0393826437"}),
        uc03=uc03,
        enable_reviewer=False,
    )
    res = orch.handle("Đơn MM10131 sđt 0393826437 tới đâu rồi?", "s-gate-still")
    assert res.review_status == "pending"
