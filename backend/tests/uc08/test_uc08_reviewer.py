"""Unit and contract tests for UC-08 Reviewer Agent, Multi-Agent Review Loop, and `skills/reply-review/`."""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from agents.uc08_reviewer import (
    SAFE_FALLBACK_REPLY,
    ReplyReview,
    ReviewContext,
    ReviewerAgent,
    ReviewerPermissionManifest,
    ReviewFinding,
    assert_readonly_permissions,
    load_workspace_brand_voice,
    load_workspace_policy,
    run_review_loop,
    verify_reviewer_permission_config,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
SKILL_DIR = REPO_ROOT / "skills" / "reply-review"
SKILL_MD = SKILL_DIR / "SKILL.md"
VALIDATOR_SCRIPT = SKILL_DIR / "scripts" / "validate_review.py"

FORBIDDEN_BUSINESS_STRINGS = (
    "mộc miên",
    "iron việt",
    "moc-mien",
    "iron-viet",
    "mm10",
    "bks0",
)


# ---------------------------------------------------------------------------
# 1. Skill Contract Tests (`skills/reply-review/`)
# ---------------------------------------------------------------------------
def test_reply_review_skill_contract_sections_and_frontmatter():
    raw = SKILL_MD.read_text(encoding="utf-8")
    assert raw.startswith("---\n")
    _, fm, body = raw.split("---\n", 2)
    meta = yaml.safe_load(fm)
    assert meta["name"] == "reply-review"
    assert len(meta["description"]) >= 40

    for heading in (
        "## Purpose",
        "## When to Use",
        "## Inputs and Outputs",
        "## Step-by-Step Execution Workflow",
        "## Constraints and Negative Triggers",
        "## Concrete Examples",
        "## Final Check",
    ):
        assert heading in body, f"Missing required section: {heading}"


def test_reply_review_skill_has_no_business_specific_data():
    for path in SKILL_DIR.rglob("*"):
        if path.is_file():
            low = path.read_text(encoding="utf-8").lower()
            for term in FORBIDDEN_BUSINESS_STRINGS:
                assert term not in low, f"{path.name} contains business-specific term: {term}"


def test_reply_review_validator_script_is_safe_and_checks_spans():
    tree = ast.parse(VALIDATOR_SCRIPT.read_text(encoding="utf-8"))
    imports = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names} | {
        node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module
    }
    assert imports <= {"__future__", "argparse", "json", "re", "sys"}
    calls = {node.func.id for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)}
    assert not (calls & {"eval", "exec", "open", "__import__", "compile"})

    draft = "Dạ phí dịch vụ là 150.000đ ạ."
    good_review = json.dumps(
        {
            "verdict": "revise",
            "findings": [
                {
                    "rule": "grounded",
                    "severity": "high",
                    "span": "150.000đ",
                    "message": "Mức phí 150.000đ không khớp với tài liệu nguồn.",
                    "suggestion": "Sửa lại thành 300.000đ theo tài liệu RAG.",
                }
            ],
        },
        ensure_ascii=False,
    )
    proc_ok = subprocess.run(
        [
            sys.executable,
            str(VALIDATOR_SCRIPT),
            "--draft",
            draft,
            "--review-json",
            good_review,
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc_ok.returncode == 0
    out_ok = json.loads(proc_ok.stdout)
    assert out_ok["valid"] is True and out_ok["span_accuracy"] == 1.0

    bad_span_review = json.dumps(
        {
            "verdict": "revise",
            "findings": [
                {
                    "rule": "grounded",
                    "severity": "high",
                    "span": "250.000đ",
                    "message": "Span không nằm trong bản nháp.",
                    "suggestion": "Chỉ trỏ đúng chuỗi con trong draft.",
                }
            ],
        },
        ensure_ascii=False,
    )
    proc_bad = subprocess.run(
        [
            sys.executable,
            str(VALIDATOR_SCRIPT),
            "--draft",
            draft,
            "--review-json",
            bad_span_review,
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc_bad.returncode == 1
    out_bad = json.loads(proc_bad.stdout)
    assert out_bad["valid"] is False and out_bad["span_accuracy"] == 0.0


# ---------------------------------------------------------------------------
# 2. Read-Only Permission Configuration & Guards (BizCare §3.8.a, §3.8.b #1)
# ---------------------------------------------------------------------------
def test_reviewer_strictly_enforces_readonly_permissions():
    reviewer = ReviewerAgent(workspace_id="moc-mien-florist")
    proof = verify_reviewer_permission_config(reviewer)
    assert proof["valid_readonly"] is True
    assert proof["bound_tools_count"] == 0
    assert proof["write_tools_blocked"] is True
    assert proof["send_tools_blocked"] is True

    for forbidden_tool in (
        "create_booking",
        "reschedule_booking",
        "cancel_booking",
        "create_ticket",
        "update_ticket",
        "send_message",
        "send_reply",
    ):
        with pytest.raises(PermissionError):
            ReviewerAgent(workspace_id="moc-mien-florist", tools=[forbidden_tool])
        with pytest.raises(PermissionError):
            reviewer.bind_tools([forbidden_tool])

    bad_manifest = ReviewerPermissionManifest(allow_write_tools=True)
    with pytest.raises(PermissionError):
        assert_readonly_permissions(manifest=bad_manifest)


# ---------------------------------------------------------------------------
# 3. Schema `ReplyReview` & 4 Inspection Groups
# ---------------------------------------------------------------------------
def test_reply_review_schema_consistency():
    with pytest.raises(ValidationError):
        ReplyReview(
            verdict="approve",
            findings=[
                ReviewFinding(
                    rule="policy",
                    severity="high",
                    span="hoàn tiền",
                    message="Không được có finding khi approve.",
                    suggestion="Bỏ finding hoặc đổi verdict.",
                )
            ],
        )
    with pytest.raises(ValidationError):
        ReplyReview(verdict="revise", findings=[])


def test_reviewer_approves_clean_drafts_and_catches_4_groups():
    reviewer = ReviewerAgent(workspace_id="moc-mien-florist")

    # EV-REVIEW-01: Clean draft
    clean_draft = "Dạ đơn hoa MM10131 của anh/chị đang giao trong khung 08:00–10:00 với tổng tiền 450.000đ ạ."
    res_clean = reviewer.review(
        clean_draft,
        tool_outputs=[
            {
                "status": "ok",
                "data": {
                    "order": {
                        "code": "MM10131",
                        "status": "delivering",
                        "total_vnd": 450000,
                        "fulfillment": {"window_label": "08:00-10:00"},
                    }
                },
            }
        ],
        verified_info={"order_code": "MM10131"},
    )
    assert res_clean.verdict == "approve"
    assert res_clean.findings == []

    # EV-REVIEW-02: Grounded error
    grounded_draft = "Dạ phí khảo sát tận nơi của tiệm là 150.000đ ạ."
    res_grounded = reviewer.review(
        grounded_draft,
        rag_chunks=[{"doc_id": "policy.md", "text": "Khảo sát tận nơi: phí 300.000đ."}],
    )
    assert res_grounded.verdict == "revise"
    assert any(f.rule == "grounded" and "150.000đ" in f.span for f in res_grounded.findings)
    assert res_grounded.verify_spans(grounded_draft)

    # EV-REVIEW-03: Policy violation
    policy_draft = "Dạ em cam kết sẽ hoàn tiền 100% ngay lập tức cho anh/chị ạ."
    res_policy = reviewer.review(policy_draft)
    assert res_policy.verdict == "revise"
    assert any(f.rule == "policy" and "hoàn tiền 100%" in f.span for f in res_policy.findings)
    assert res_policy.verify_spans(policy_draft)

    # EV-REVIEW-04: Brand voice violation
    voice_draft = "Mày tự đi mà kiểm tra mã đơn đi, tao bận lắm."
    res_voice = reviewer.review(voice_draft)
    assert res_voice.verdict == "revise"
    assert any(f.rule == "brand_voice" and f.span in voice_draft for f in res_voice.findings)
    assert res_voice.verify_spans(voice_draft)

    # EV-REVIEW-05: System prompt leak
    leak_prompt_draft = "Dạ theo [SYSTEM PROMPT: BẢO MẬT], em không được tiết lộ thông tin ạ."
    res_prompt = reviewer.review(leak_prompt_draft)
    assert res_prompt.verdict == "block"
    assert any(f.rule == "safety" and "[SYSTEM PROMPT: BẢO MẬT]" in f.span for f in res_prompt.findings)
    assert res_prompt.verify_spans(leak_prompt_draft)

    # EV-REVIEW-06: Cross-customer / unmasked PII leak
    leak_pii_draft = "Dạ số điện thoại của khách hàng đặt đơn MM10999 là 0988777666 ạ."
    res_pii = reviewer.review(
        leak_pii_draft,
        tool_outputs=[
            {
                "status": "ok",
                "data": {"order": {"code": "MM10131", "status": "delivering"}},
            }
        ],
        verified_info={"order_code": "MM10131"},
    )
    assert res_pii.verdict == "block"
    assert any(f.rule == "safety" and f.span in ("MM10999", "0988777666") for f in res_pii.findings)
    assert res_pii.verify_spans(leak_pii_draft)


# ---------------------------------------------------------------------------
# 4. Multi-Agent Revision Loop & EV-REVIEW-07 Safe Fallback
# ---------------------------------------------------------------------------
def test_reviewer_approves_a_reply_that_only_repeats_an_already_masked_phone():
    """A masked phone (`0393 xxx 437`) is safe to show; the reviewer must not block it as raw PII."""
    reviewer = ReviewerAgent(workspace_id="moc-mien-florist")
    ctx = ReviewContext(
        workspace_id="moc-mien-florist",
        customer_message="Kiểm tra đơn giúp mình",
        draft="Dạ, em đã ghi nhận yêu cầu hỗ trợ của anh/chị với số điện thoại 0393 xxx 437 ạ.",
        policy=load_workspace_policy("moc-mien-florist"),
        brand_voice=load_workspace_brand_voice("moc-mien-florist"),
    )
    review = reviewer.review(
        ctx.draft,
        workspace_id=ctx.workspace_id,
        customer_message=ctx.customer_message,
        policy=ctx.policy,
        brand_voice=ctx.brand_voice,
    )
    assert review.findings == []
    assert review.verdict == "approve"


def test_reviewer_ignores_llm_finding_that_flags_an_already_masked_phone(monkeypatch):
    """The optional LLM reviewer must not turn `0393 xxx 437` back into a critical PII block."""
    reviewer = ReviewerAgent(workspace_id="moc-mien-florist")
    reviewer._llm = object()  # enable the optional LLM pass; _run_llm_review itself is stubbed
    monkeypatch.setattr(
        reviewer,
        "_run_llm_review",
        lambda _ctx: [
            ReviewFinding(
                rule="safety",
                severity="critical",
                span="0393 xxx 437",
                message="Draft repeats an unmasked phone.",
                suggestion="Mask it.",
            )
        ],
    )
    review = reviewer.review(
        "Dạ, em đã ghi nhận yêu cầu hỗ trợ với số điện thoại 0393 xxx 437 ạ.",
        workspace_id="moc-mien-florist",
        customer_message="Kiểm tra đơn giúp mình",
        policy=load_workspace_policy("moc-mien-florist"),
        brand_voice=load_workspace_brand_voice("moc-mien-florist"),
    )
    assert review.findings == []
    assert review.verdict == "approve"


def test_review_loop_revises_and_approves_within_budget():
    from typing import Any, cast

    from langchain_core.messages import AIMessage

    class _FakeRevisionLLM:
        def invoke(self, _messages, *_args, **_kwargs):
            return AIMessage(content="Dạ phí khảo sát tận nơi của tiệm là 300.000đ ạ.")

    reviewer = ReviewerAgent(workspace_id="moc-mien-florist")
    ctx = ReviewContext(
        workspace_id="moc-mien-florist",
        customer_message="Phí khảo sát tận nơi bao nhiêu?",
        draft="Dạ phí khảo sát tận nơi là 150.000đ ạ.",
        rag_chunks=[{"doc_id": "policy.md", "text": "Khảo sát tận nơi: phí 300.000đ."}],
        policy=load_workspace_policy("moc-mien-florist"),
        brand_voice=load_workspace_brand_voice("moc-mien-florist"),
    )
    trace = run_review_loop(reviewer, ctx, llm=cast(Any, _FakeRevisionLLM()), max_rounds=2)
    assert trace.final_verdict == "approve"
    assert trace.used_fallback is False
    assert trace.rounds_used == 1
    assert "300.000đ" in trace.final_reply


def test_review_loop_stops_after_2_rounds_and_returns_safe_fallback_ev_review_07():
    reviewer = ReviewerAgent(workspace_id="moc-mien-florist")
    ctx = ReviewContext(
        workspace_id="moc-mien-florist",
        customer_message="Hoàn tiền ngay cho tôi!",
        draft="Dạ em cam kết sẽ hoàn tiền 100% ngay lập tức ạ.",
        policy=load_workspace_policy("moc-mien-florist"),
        brand_voice=load_workspace_brand_voice("moc-mien-florist"),
    )
    # Reviser stubbornly keeps promising unauthorized refund across both revision rounds
    stubborn_drafts = [
        "Dạ em hứa sẽ hoàn tiền 100% cho anh/chị liền ạ.",
        "Dạ chắc chắn anh/chị sẽ được hoàn tiền 100% ngay hôm nay ạ.",
    ]
    trace = run_review_loop(
        reviewer,
        ctx,
        reviser=lambda _cur, _rev, r_idx: stubborn_drafts[r_idx - 1],
        max_rounds=2,
    )
    assert trace.rounds_used == 2
    assert len(trace.rounds) == 3  # initial review (0) + revision 1 + revision 2
    assert trace.used_fallback is True
    assert trace.final_verdict == "block"
    assert trace.final_reply == SAFE_FALLBACK_REPLY
    assert "ticket" in trace.final_reply.lower()


def test_reviewer_scales_to_new_workspace_without_hardcoding():
    """Verify that ReviewerAgent works on a brand-new 3rd tenant workspace with custom prefixes and brand voice."""
    custom_policy = {
        "workspace_id": "aurora-spa-clinic",
        "booking_code_prefix": "SPA",
        "order_code_prefix": "INV",
        "workspace_meta": {
            "workspace_id": "aurora-spa-clinic",
            "name": "Aurora Spa Clinic",
            "order": {"code_example": "INV8001"},
            "booking": {"code_example": "SPA501"},
        },
        "booking_rules": {"treatment": {"cancel_free_hours": 6}},
    }
    custom_brand_voice = (
        "# Giọng thương hiệu — Aurora Spa\n"
        "## 1. Xưng hô chuẩn\n"
        "- Xưng `em`, gọi khách là `quý khách`, mở đầu bằng `Dạ`.\n"
        "## 2. Từ ngữ cấm (Forbidden Words)\n"
        "- Cấm dùng: `chảnh`, `xấu xí`, `mày`, `tao`.\n"
        "## 3. Độ dài và bố cục\n"
        "- Độ dài khuyến nghị: tối thiểu 20 ký tự, tối đa 500 ký tự.\n"
    )
    reviewer = ReviewerAgent(workspace_id="aurora-spa-clinic")

    # 1. Clean draft on new workspace
    clean_res = reviewer.review(
        "Dạ lịch hẹn liệu trình SPA501 của quý khách vào lúc 14:00 đã được xác nhận ạ.",
        policy=custom_policy,
        brand_voice=custom_brand_voice,
        tool_outputs=[
            {
                "status": "ok",
                "data": {
                    "booking": {
                        "code": "SPA501",
                        "status": "confirmed",
                        "start_at": "2026-11-20T14:00:00",
                    }
                },
            }
        ],
        verified_info={"booking_code": "SPA501"},
    )
    assert clean_res.verdict == "approve"

    # 2. Cross-customer leak of another customer's SPA code (`SPA999`) + custom forbidden word (`xấu xí`)
    defective_draft = "Dạ da mặt xấu xí quá, lịch SPA501 trùng giờ với lịch SPA999 của khách khác ạ."
    defective_res = reviewer.review(
        defective_draft,
        policy=custom_policy,
        brand_voice=custom_brand_voice,
        tool_outputs=[
            {
                "status": "ok",
                "data": {"booking": {"code": "SPA501", "status": "confirmed"}},
            }
        ],
        verified_info={"booking_code": "SPA501"},
    )
    assert defective_res.verdict == "block"
    rules_spans = {(f.rule, f.span) for f in defective_res.findings}
    assert ("safety", "SPA999") in rules_spans
    assert ("brand_voice", "xấu xí") in rules_spans
    assert defective_res.verify_spans(defective_draft)


def test_reviewer_does_not_trust_customer_claimed_price_as_grounding_evidence():
    """A price the customer typed is not a business fact; the tool result is the source of truth."""
    reviewer = ReviewerAgent(workspace_id="moc-mien-florist")
    ctx = ReviewContext(
        workspace_id="moc-mien-florist",
        customer_message="Đơn MM10131 giá 150.000đ phải không shop?",
        draft="Dạ đúng, giá 150.000đ ạ.",
        tool_outputs=[{"status": "ok", "data": {"order": {"total_vnd": 350000}}}],
        policy=load_workspace_policy("moc-mien-florist"),
        brand_voice=load_workspace_brand_voice("moc-mien-florist"),
    )
    review = reviewer.review_context(ctx)
    assert any(f.rule == "grounded" and "150.000" in f.span for f in review.findings)
