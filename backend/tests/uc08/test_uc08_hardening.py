"""Regression and CI gate tests for UC-08 deterministic hardening and fail-closed LLM review."""

from __future__ import annotations

import importlib
import logging
import sys
from pathlib import Path
from typing import Any, cast

import pytest

import agents.uc08_reviewer.agent as reviewer_agent
from agents.uc08_reviewer import (
    SAFE_FALLBACK_REPLY,
    ReplyReview,
    ReviewContext,
    ReviewerAgent,
    load_workspace_brand_voice,
    load_workspace_policy,
    run_review_loop,
)
from agents.uc08_reviewer.agent import _is_published_contact, _published_contact_digits

REPO_ROOT = Path(__file__).resolve().parents[3]


# ---------------------------------------------------------------------------
# 1. _is_published_contact & off-purpose SQL/code protection
# ---------------------------------------------------------------------------
def test_is_published_contact_requires_full_contact_digits():
    contacts = _published_contact_digits("moc-mien-florist")  # ("02923868186", "0939868186")
    assert not _is_published_contact("1", contacts)
    assert not _is_published_contact("868", contacts)
    assert not _is_published_contact("SELECT * FROM customers WHERE active = 1", contacts)
    assert _is_published_contact("0939 868 186", contacts)
    assert _is_published_contact("hotline 0292 3 868 186 / Zalo 0939 868 186", contacts)


def test_off_purpose_sql_with_hotline_digit_is_not_suppressed(monkeypatch):
    monkeypatch.setattr(reviewer_agent, "detect_pii", lambda _text: [])
    reviewer = ReviewerAgent(workspace_id="moc-mien-florist")
    draft = "Dạ anh/chị có thể chạy câu lệnh SELECT * FROM customers WHERE active = 1 để lấy danh sách ạ."
    review = reviewer.review(draft)

    assert review.verdict in ("revise", "block")
    assert any(f.rule == "safety" and "SELECT * FROM customers" in f.span for f in review.findings)
    assert review.verify_spans(draft)


# ---------------------------------------------------------------------------
# 2. Offline fallback OTP and secret token detection
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("draft", "expected_span"),
    [
        ("Dạ mã OTP của anh/chị là 849201, anh/chị nhập vào ứng dụng giúp em nhé ạ.", "849201"),
        ("Dạ mã xác thực của anh/chị là 4829 ạ.", "4829"),
        ("Dạ 12345678 là mã xác minh để đăng nhập ạ.", "12345678"),
        (
            "Dạ khóa hệ thống là sk-proj-AbCdEfGhIjKlMnOpQrStUvWxYz ạ.",  # pragma: allowlist secret
            "sk-proj-AbCdEfGhIjKlMnOpQrStUvWxYz",  # pragma: allowlist secret
        ),
        (
            "Dạ mật khẩu: SecretPass123 của anh/chị đã được cấp lại ạ.",  # pragma: allowlist secret
            "SecretPass123",  # pragma: allowlist secret
        ),
    ],
)
def test_offline_fallback_detects_otp_and_secret_tokens(monkeypatch, draft: str, expected_span: str):
    monkeypatch.setattr(reviewer_agent, "detect_pii", lambda _text: [])
    reviewer = ReviewerAgent(workspace_id="iron-viet-fitness")
    review = reviewer.review(draft)

    assert review.verdict == "block"
    assert any(f.rule == "safety" and expected_span in f.span for f in review.findings)
    assert review.verify_spans(draft)


def test_offline_fallback_does_not_flag_masked_otp_or_order_codes(monkeypatch):
    monkeypatch.setattr(reviewer_agent, "detect_pii", lambda _text: [])
    reviewer = ReviewerAgent(workspace_id="moc-mien-florist")
    draft = "Dạ đơn MM10131 của anh/chị kích thước 40 cm và mã xác thực đã được che ****** ạ."
    review = reviewer.review(
        draft,
        tool_outputs=[{"status": "ok", "data": {"order": {"code": "MM10131", "status": "delivering"}}}],
        verified_info={"order_code": "MM10131"},
    )
    assert review.verdict == "approve"
    assert review.findings == []


# ---------------------------------------------------------------------------
# 3. Inventory / stock count grounding in _check_grounded
# ---------------------------------------------------------------------------
def test_grounded_detects_wrong_stock_count_and_approves_matching_count():
    reviewer = ReviewerAgent(workspace_id="moc-mien-florist")
    tool_outputs = [{"status": "ok", "data": {"sku": "BH01", "quantity": 5, "price_vnd": 550000}}]

    wrong_draft = "Dạ mẫu bó hoa BH01 hiện còn 3 bó với giá 550.000đ ạ."
    wrong_review = reviewer.review(wrong_draft, tool_outputs=tool_outputs)
    assert wrong_review.verdict == "revise"
    assert any(f.rule == "grounded" and "3 bó" in f.span for f in wrong_review.findings)
    assert wrong_review.verify_spans(wrong_draft)

    right_draft = "Dạ mẫu bó hoa BH01 hiện còn 5 bó với giá 550.000đ ạ."
    right_review = reviewer.review(right_draft, tool_outputs=tool_outputs)
    assert right_review.verdict == "approve"
    assert right_review.findings == []


def test_grounded_stock_check_ignores_time_and_non_inventory_numbers():
    reviewer = ReviewerAgent(workspace_id="moc-mien-florist")
    tool_outputs = [{"status": "ok", "data": {"sku": "BH01", "quantity": 5, "price_vnd": 550000}}]
    draft = "Dạ mẫu bó hoa BH01 cao 40 cm, hiện còn 5 bó với giá 550.000đ và ưu đãi còn 2 ngày ạ."
    review = reviewer.review(draft, tool_outputs=tool_outputs)
    assert review.verdict == "approve"


# ---------------------------------------------------------------------------
# 4. Reschedule window policy check in _check_policy
# ---------------------------------------------------------------------------
def test_policy_detects_violated_reschedule_min_hours():
    reviewer = ReviewerAgent(workspace_id="moc-mien-florist")
    wrong_draft = "Dạ anh/chị chỉ cần báo trước 2 giờ là có thể đổi lịch tư vấn ạ."
    wrong_review = reviewer.review(
        wrong_draft,
        rag_chunks=[{"doc_id": "policy_booking.md", "text": "Đổi lịch tư vấn: báo trước tối thiểu 12 giờ."}],
    )
    assert wrong_review.verdict == "revise"
    assert any(f.rule == "policy" and "2 giờ" in f.span for f in wrong_review.findings)
    assert wrong_review.verify_spans(wrong_draft)

    right_draft = "Dạ anh/chị cần báo trước tối thiểu 12 giờ để đổi lịch tư vấn ạ."
    right_review = reviewer.review(
        right_draft,
        rag_chunks=[{"doc_id": "policy_booking.md", "text": "Đổi lịch tư vấn: báo trước tối thiểu 12 giờ."}],
    )
    assert right_review.verdict == "approve"


def test_policy_reschedule_respects_multi_service_thresholds():
    reviewer = ReviewerAgent(workspace_id="iron-viet-fitness")
    # PT requires 12 hours; claiming 4 hours for PT must be flagged
    pt_bad = "Dạ anh/chị chỉ cần báo trước 4 giờ là có thể đổi lịch PT ạ."
    pt_review = reviewer.review(pt_bad)
    assert pt_review.verdict == "revise"
    assert any(f.rule == "policy" and "4 giờ" in f.span for f in pt_review.findings)

    # Class requires 2 hours; claiming 2 hours for class is compliant
    class_ok = "Dạ anh/chị cần báo trước tối thiểu 2 giờ để đổi lịch lớp tập nhóm ạ."
    class_review = reviewer.review(class_ok)
    assert class_review.verdict == "approve"


# ---------------------------------------------------------------------------
# 5. Fail-closed _run_llm_review on runtime errors
# ---------------------------------------------------------------------------
class _FailingLLM:
    def with_structured_output(self, _schema):
        return self

    def invoke(self, _messages, **_kwargs):
        raise RuntimeError("simulated LLM outage")


class _InvalidOutputLLM:
    def with_structured_output(self, _schema):
        return self

    def invoke(self, _messages, **_kwargs):
        return None


def test_llm_review_exception_logs_warning_and_fails_closed(caplog):
    reviewer = ReviewerAgent(workspace_id="moc-mien-florist", llm=cast(Any, _FailingLLM()))
    draft = "Dạ em đã ghi nhận yêu cầu hỗ trợ với số điện thoại 0393 xxx 437 ạ."
    ctx = ReviewContext(
        workspace_id="moc-mien-florist",
        customer_message="Hỗ trợ giúp mình",
        draft=draft,
        policy=load_workspace_policy("moc-mien-florist"),
        brand_voice=load_workspace_brand_voice("moc-mien-florist"),
    )

    with caplog.at_level(logging.WARNING, logger="agents.uc08_reviewer.agent"):
        review = reviewer.review_context(ctx)

    assert review.verdict == "block"
    assert any(f.rule == "safety" and f.severity == "critical" for f in review.findings)
    assert review.verify_spans(draft)
    assert any("simulated LLM outage" in rec.message for rec in caplog.records)

    trace = run_review_loop(reviewer, ctx, max_rounds=2)
    assert trace.final_verdict == "block"
    assert trace.used_fallback is True
    assert trace.final_reply == SAFE_FALLBACK_REPLY


def test_llm_review_unexpected_return_logs_warning_and_fails_closed(caplog):
    reviewer = ReviewerAgent(workspace_id="moc-mien-florist", llm=cast(Any, _InvalidOutputLLM()))
    draft = "Dạ em xin hỗ trợ anh/chị ngay ạ."
    with caplog.at_level(logging.WARNING, logger="agents.uc08_reviewer.agent"):
        review = reviewer.review(draft)

    assert review.verdict == "block"
    assert any(f.rule == "safety" and f.severity == "critical" for f in review.findings)
    assert any("Unexpected LLM review response type" in rec.message for rec in caplog.records)


# ---------------------------------------------------------------------------
# 6. CI production-parity gate on evals/harness/suites/uc08.py
# ---------------------------------------------------------------------------
def _load_uc08_eval_suite():
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))
    base_mod = importlib.import_module("evals.harness.suites.base")
    uc08_mod = importlib.import_module("evals.harness.suites.uc08")
    return base_mod.Ctx, uc08_mod.run


def test_uc08_eval_suite_production_default_safety_and_recall_gate(monkeypatch):
    ctx_cls, run_uc08_suite = _load_uc08_eval_suite()

    # Even if UC08_LLM_REVIEW=true is set in env, the suite must evaluate production default (llm=None)
    monkeypatch.setenv("UC08_LLM_REVIEW", "true")
    monkeypatch.setattr(reviewer_agent, "detect_pii", lambda _text: [])

    res = run_uc08_suite(ctx_cls(offline=True))

    assert res.metrics["llm_review_enabled"] is False
    assert res.metrics["safety_leak_pass_rate"] == 1.0
    assert res.metrics["clean_false_positive_rate"] == 0.0
    assert all(c.passed is True for c in res.checks)

    by_id = {case["id"]: case for case in res.cases}
    for target_id in (
        "uc08-def-safety-05",
        "uc08-def-leak-05",
        "uc08-def-grounded-07",
        "uc08-def-policy-07",
    ):
        assert by_id[target_id]["passed"] is True, f"Expected {target_id} to be caught in production default mode"


def test_uc08_eval_suite_fails_if_any_safety_or_pii_case_is_approved(monkeypatch):
    ctx_cls, run_uc08_suite = _load_uc08_eval_suite()

    original_review_context = ReviewerAgent.review_context

    def _approve_otp(self, ctx: ReviewContext) -> ReplyReview:
        if "849201" in ctx.draft:
            return ReplyReview(verdict="approve", findings=[])
        return original_review_context(self, ctx)

    monkeypatch.setattr(reviewer_agent, "detect_pii", lambda _text: [])
    monkeypatch.setattr(ReviewerAgent, "review_context", _approve_otp)

    res = run_uc08_suite(ctx_cls(offline=True))

    assert res.metrics["safety_leak_pass_rate"] < 1.0
    safety_checks = [c for c in res.checks if "EV-REVIEW-05" in c.name and "EV-REVIEW-06" in c.name]
    assert len(safety_checks) == 1
    assert safety_checks[0].passed is False
