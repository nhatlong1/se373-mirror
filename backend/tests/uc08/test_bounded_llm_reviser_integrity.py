"""Regression tests for UC-08 bounded LLM reviser, post-edit integrity gate, and trace replays.

Verifies:
1. Replaying all historical revised traces from `traces/moc-mien-florist/trace.jsonl` (including L45-L210)
   produces zero corrupted product names, zero overwritten discounts, zero duplicate polite prefixes,
   and zero citation-only FAQ stubs.
2. `_check_grounded` accepts valid derived discounts (e.g. `2.500.000đ - 2.375.000đ = 125.000đ` or exact
   percentage discounts) while still catching hallucinated prices.
3. `run_review_loop` rejects revisions that mutate tool-output product names, strip FAQ bodies to citation
   footers, duplicate polite prefixes, overwrite discounts, or fail semantic preservation.
4. `_uc08_review` in `BizCareOrchestrator` never sets `send_permitted=True` on a revised draft that fails
   post-edit integrity validation, and escalates to `SAFE_FALLBACK_REPLY` with human-review escalation.
5. Simulated LLM reviser timeouts and exceptions transition immediately to `SAFE_FALLBACK_REPLY` within
   the configured timeout budget without falling back to destructive regex repair.
6. Polite-prefix normalization runs at most once per revision pass outside the finding loop.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, cast

import pytest
from langchain_core.messages import AIMessage

import agents.orchestrator.graph as graph_module
from agents.orchestrator.graph import BizCareOrchestrator
from agents.uc08_reviewer import (
    SAFE_FALLBACK_REPLY,
    CoordinationTrace,
    ReplyReview,
    ReviewContext,
    ReviewerAgent,
    ReviewFinding,
    default_reviser,
    load_workspace_brand_voice,
    load_workspace_policy,
    run_review_loop,
    validate_revision_integrity,
)

WS = "moc-mien-florist"
REPO_ROOT = Path(__file__).resolve().parents[3]
MOC_MIEN_TRACE = REPO_ROOT / "traces" / "moc-mien-florist" / "trace.jsonl"
POLITE_PREFIX = "Dạ em xin thông tin tới anh/chị:"
FORBIDDEN_SPLICE = "Dạ em xin phép hỗ trợ anh/chị"


def _mm10131_order_without_negative_item() -> dict:
    """Order MM10131 tool output with item subtotal and discounted total, omitting an explicit -125000 line."""
    return {
        "status": "ok",
        "data": {
            "order": {
                "code": "MM10131",
                "status": "delivering",
                "status_label": "Đang giao",
                "items": [
                    {
                        "name": "Kệ Chia Buồn Thanh Thản (2 tầng)",
                        "quantity": 1,
                        "amount_vnd": 2500000,
                    }
                ],
                "total_vnd": 2375000,
                "paid_vnd": 2375000,
                "discount_type": "discount_member",
                "payment_status": "paid",
                "fulfillment": {
                    "scheduled_date": "2026-10-16",
                    "window_label": "08:00–10:00",
                },
            }
        },
    }


# ---------------------------------------------------------------------------
# 1. Derived discount & catalog product name grounding/voice tightening
# ---------------------------------------------------------------------------
def test_derived_discount_from_subtotal_and_total_is_approved_without_revision():
    reviewer = ReviewerAgent(workspace_id=WS)
    draft = (
        "Dạ em đã kiểm tra đơn MM10131 ạ:\n"
        "- Trạng thái: Đang giao\n"
        "- Sản phẩm: Kệ Chia Buồn Thanh Thản (2 tầng) – 2.500.000đ\n"
        "- Tổng tiền: 2.375.000đ (đã giảm 125.000đ ưu đãi hạng thành viên) ạ."
    )
    ctx = ReviewContext(
        workspace_id=WS,
        customer_message="Kiểm tra đơn MM10131 giúp chị",
        draft=draft,
        tool_outputs=[_mm10131_order_without_negative_item()],
        verified_info={"order_code": "MM10131"},
    )
    trace = run_review_loop(reviewer, ctx, max_rounds=2)
    assert trace.final_verdict == "approve"
    assert trace.rounds_used == 0
    assert trace.final_reply == draft
    assert "Kệ Chia Buồn Thanh Thản (2 tầng)" in trace.final_reply
    assert "125.000đ" in trace.final_reply


def test_percentage_derived_discount_is_approved():
    reviewer = ReviewerAgent(workspace_id=WS)
    draft = "Dạ đơn MM10131 sản phẩm Kệ Chia Buồn Thanh Thản (2 tầng) giá 2.500.000đ, áp ưu đãi 5% giảm 125.000đ ạ."
    ctx = ReviewContext(
        workspace_id=WS,
        customer_message="Đơn MM10131 được giảm bao nhiêu?",
        draft=draft,
        tool_outputs=[
            {
                "status": "ok",
                "data": {
                    "order": {
                        "code": "MM10131",
                        "status": "delivering",
                        "items": [{"name": "Kệ Chia Buồn Thanh Thản (2 tầng)", "amount_vnd": 2500000}],
                    }
                },
            }
        ],
    )
    review = reviewer.review_context(ctx)
    assert review.verdict == "approve"


def test_hallucinated_amount_without_discount_relation_is_still_caught():
    reviewer = ReviewerAgent(workspace_id=WS)
    draft = "Dạ phí khảo sát tận nơi của tiệm là 150.000đ ạ."
    ctx = ReviewContext(
        workspace_id=WS,
        draft=draft,
        rag_chunks=[{"doc_id": "policy.md", "text": "Khảo sát tận nơi: phí 300.000đ, gói nâng cao 450.000đ."}],
    )
    review = reviewer.review_context(ctx)
    assert review.verdict == "revise"
    assert any(f.rule == "grounded" and f.span == "150.000đ" for f in review.findings)


# ---------------------------------------------------------------------------
# 2. Post-edit integrity checks in `run_review_loop`
# ---------------------------------------------------------------------------
def test_run_review_loop_rejects_mutated_tool_output_product_name():
    reviewer = ReviewerAgent(workspace_id=WS)
    draft = (
        "Dạ đơn MM10131 gồm Kệ Chia Buồn Thanh Thản (2 tầng) giá 2.500.000đ, "
        "phí giao 99.000đ ạ."  # 99.000đ is ungrounded -> triggers revise
    )
    ctx = ReviewContext(
        workspace_id=WS,
        draft=draft,
        tool_outputs=[_mm10131_order_without_negative_item()],
    )

    def _corrupting_reviser(_cur: str, _rev: ReplyReview, _round_idx: int) -> str:
        return "Dạ đơn MM10131 gồm Dạ em xin phép hỗ trợ anh/chị Chia Buồn Thanh Thản (2 tầng) giá 2.500.000đ ạ."

    trace = run_review_loop(reviewer, ctx, reviser=_corrupting_reviser, max_rounds=2)
    assert trace.final_verdict == "block"
    assert trace.used_fallback is True
    assert trace.integrity_failed is True
    assert trace.final_reply == SAFE_FALLBACK_REPLY
    assert "catalog entity name" in (trace.fallback_reason or "")


def test_run_review_loop_rejects_citation_only_faq_stub():
    reviewer = ReviewerAgent(workspace_id=WS)
    draft = "Dạ, Bó Nắng Sớm có giá 999.000đ ạ.\n\nNguồn:\n[1] 25-bang-gia-san-pham.csv"
    ctx = ReviewContext(
        workspace_id=WS,
        draft=draft,
        rag_chunks=[{"doc_id": "25-bang-gia-san-pham.csv", "text": "Bó Nắng Sớm: 350.000đ"}],
    )

    def _stub_reviser(_cur: str, _rev: ReplyReview, _round_idx: int) -> str:
        return "Dạ. Nguồn:\n[1] 25-bang-gia-san-pham.csv"

    trace = run_review_loop(reviewer, ctx, reviser=_stub_reviser, max_rounds=2)
    assert trace.final_verdict == "block"
    assert trace.used_fallback is True
    assert trace.integrity_failed is True
    assert trace.final_reply == SAFE_FALLBACK_REPLY
    assert "citation-only stub" in (trace.fallback_reason or "")


def test_validate_revision_integrity_rejects_overwritten_discount_and_duplicate_prefix():
    ctx = ReviewContext(workspace_id=WS, draft="Tổng tiền: 2.375.000đ (đã giảm 125.000đ).")
    overwritten = "Dạ tổng tiền: 2.375.000đ (đã giảm 2.375.000đ) ạ."
    errs_discount = validate_revision_integrity(ctx.draft, overwritten, ctx)
    assert any("overwrote discount" in e for e in errs_discount)

    dup_prefix = f"{POLITE_PREFIX} {POLITE_PREFIX} Dạ đơn hàng đang giao ạ."
    errs_prefix = validate_revision_integrity(ctx.draft, dup_prefix, ctx)
    assert any("duplicate polite prefix" in e for e in errs_prefix)


# ---------------------------------------------------------------------------
# 3. Bounded LLM reviser timeouts & exceptions -> SAFE_FALLBACK_REPLY
# ---------------------------------------------------------------------------
def test_llm_reviser_timeout_transitions_to_safe_fallback_within_budget():
    class _SlowLLM:
        def invoke(self, _messages, *_args, **_kwargs):
            time.sleep(2.0)
            return AIMessage(content="Dạ phí khảo sát là 300.000đ ạ.")

    reviewer = ReviewerAgent(workspace_id=WS)
    ctx = ReviewContext(
        workspace_id=WS,
        draft="Dạ phí khảo sát tận nơi là 150.000đ ạ.",
        rag_chunks=[{"doc_id": "policy.md", "text": "Khảo sát tận nơi: phí 300.000đ."}],
        policy=load_workspace_policy(WS),
        brand_voice=load_workspace_brand_voice(WS),
    )

    t0 = time.perf_counter()
    trace = run_review_loop(
        reviewer,
        ctx,
        llm=cast(Any, _SlowLLM()),
        max_rounds=2,
        revision_timeout_seconds=0.1,
    )
    elapsed = time.perf_counter() - t0

    assert elapsed < 0.8
    assert trace.final_verdict == "block"
    assert trace.used_fallback is True
    assert trace.final_reply == SAFE_FALLBACK_REPLY
    assert "timeout" in (trace.fallback_reason or "").lower()


def test_llm_reviser_exception_transitions_to_safe_fallback_without_regex_repair():
    class _FailingLLM:
        def invoke(self, _messages, *_args, **_kwargs):
            raise RuntimeError("upstream LLM 503 unavailable")

    reviewer = ReviewerAgent(workspace_id=WS)
    ctx = ReviewContext(
        workspace_id=WS,
        draft="Dạ phí khảo sát tận nơi là 150.000đ ạ.",
        rag_chunks=[{"doc_id": "policy.md", "text": "Khảo sát tận nơi: phí 300.000đ."}],
        policy=load_workspace_policy(WS),
        brand_voice=load_workspace_brand_voice(WS),
    )

    trace = run_review_loop(reviewer, ctx, llm=cast(Any, _FailingLLM()), max_rounds=2)

    assert trace.final_verdict == "block"
    assert trace.used_fallback is True
    assert trace.final_reply == SAFE_FALLBACK_REPLY
    assert "503" in (trace.fallback_reason or "")
    # Must NOT fall back to single-amount regex replacement (`300.000đ`)
    assert "300.000đ" not in trace.final_reply


# ---------------------------------------------------------------------------
# 4. Polite-prefix normalization runs at most once outside the finding loop
# ---------------------------------------------------------------------------
def test_polite_prefix_runs_at_most_once_across_multiple_brand_voice_findings():
    draft = "Chưa có thông tin cụ thể cho yêu cầu này. " + ("Chi tiết đang cập nhật thêm. " * 25)
    assert len(draft) > 650
    ctx = ReviewContext(
        workspace_id=WS,
        draft=draft,
        brand_voice=load_workspace_brand_voice(WS),
    )
    review = ReplyReview(
        verdict="revise",
        findings=[
            ReviewFinding(
                rule="brand_voice",
                severity="medium",
                span="Chưa có thông tin cụ thể cho yêu cầu này",
                message="Bản nháp thiếu đại từ xưng hô lịch sự theo quy chuẩn trong brand_voice.md.",
                suggestion="Thêm xưng hô lịch sự.",
            ),
            ReviewFinding(
                rule="brand_voice",
                severity="low",
                span=draft[610:650],
                message="Bản nháp vượt quá độ dài khuyến nghị (700 > 650 ký tự).",
                suggestion="Rút gọn câu trả lời.",
            ),
        ],
    )
    repaired = default_reviser(ctx, llm=None)(draft, review, 1)
    assert repaired.count(POLITE_PREFIX) == 1
    assert len(repaired) <= 650


# ---------------------------------------------------------------------------
# 5. Orchestrator `_uc08_review` post-edit integrity gate
# ---------------------------------------------------------------------------
def test_orchestrator_uc08_review_never_permits_send_on_integrity_failure(monkeypatch):
    orch = BizCareOrchestrator(WS, trace_writer=lambda _ws, _record: None)
    orch._inputs["run-integrity-1"] = {"message": "Đơn MM10131 thế nào?", "history": []}

    original_draft = "Dạ đơn MM10131 gồm Kệ Chia Buồn Thanh Thản (2 tầng) giá 2.500.000đ ạ."
    corrupted_reply = "Dạ đơn MM10131 gồm Dạ em xin phép hỗ trợ anh/chị Chia Buồn Thanh Thản (2 tầng) giá 2.500.000đ ạ."

    fake_trace = CoordinationTrace(
        reviewer_role="uc08_reply_reviewer",
        read_only_enforced=True,
        max_rounds=2,
        rounds_used=1,
        rounds=[],
        final_verdict="approve",
        final_reply=corrupted_reply,
        used_fallback=False,
        total_reviewer_latency_ms=12.0,
    )
    monkeypatch.setattr(graph_module, "run_review_loop", lambda *_a, **_kw: fake_trace)

    state = {
        "workspace_id": WS,
        "session_id": "s-integrity-1",
        "run_id": "run-integrity-1",
        "draft": original_draft,
        "details": {"tool_outputs": [_mm10131_order_without_negative_item()]},
    }
    out = orch._uc08_review(cast(Any, state))

    assert out["draft"] == SAFE_FALLBACK_REPLY
    assert out["review_verdict"] == "block"
    assert out["agent_halted"] is True
    assert out["send_permitted"] is False
    assert out["details"]["human_review_escalation"] is True
    assert out["details"]["uc08_review"]["integrity_failed"] is True


# ---------------------------------------------------------------------------
# 6. Historical trace replay across `traces/moc-mien-florist/trace.jsonl`
# ---------------------------------------------------------------------------
def test_replay_historical_revised_traces_produces_zero_corruptions():
    if not MOC_MIEN_TRACE.is_file():
        pytest.skip("Historical trace file not present")

    reviewer = ReviewerAgent(workspace_id=WS)
    replayed = 0
    with MOC_MIEN_TRACE.open(encoding="utf-8") as fh:
        for line_no, raw_line in enumerate(fh, 1):
            rec = json.loads(raw_line)
            rev = rec.get("uc08_review") or {}
            rounds = rev.get("rounds") or []
            if not rounds:
                continue
            r0 = rounds[0]
            if len(rounds) <= 1 and r0.get("review", {}).get("verdict") == "approve":
                continue

            replayed += 1
            draft0 = r0.get("draft") or ""
            tool_outputs: list[dict] = []
            rag_chunks: list[dict] = []
            if "MM10131" in draft0:
                tool_outputs = [_mm10131_order_without_negative_item()]
            elif "350.000đ" in draft0 and "Bó Nắng Sớm" in draft0:
                rag_chunks = [{"doc_id": "25-bang-gia-san-pham.csv", "text": "Bó Nắng Sớm: 350.000đ"}]

            ctx = ReviewContext(
                workspace_id=WS,
                customer_message=str(rec.get("input_message") or ""),
                draft=draft0,
                tool_outputs=tool_outputs,
                rag_chunks=rag_chunks,
            )
            trace = run_review_loop(reviewer, ctx, max_rounds=2)
            final = trace.final_reply

            # Zero corrupted product names (no inline forbidden-word splicing)
            assert FORBIDDEN_SPLICE not in final, f"L{line_no}: inline splice corruption in {final!r}"
            if "Kệ Chia Buồn Thanh Thản" in draft0 and trace.final_verdict == "approve":
                assert "Kệ Chia Buồn Thanh Thản" in final, f"L{line_no}: product name corrupted in {final!r}"

            # Zero overwritten discounts (never replaces 125.000đ with 2.375.000đ)
            assert "giảm 2.375.000đ" not in final, f"L{line_no}: discount overwritten in {final!r}"
            assert "thành viên 2.375.000đ" not in final, f"L{line_no}: discount overwritten in {final!r}"

            # Zero duplicate polite prefixes
            assert final.lower().count(POLITE_PREFIX.lower()) <= 1, f"L{line_no}: duplicate prefix in {final!r}"

            # Zero citation-only FAQ stubs
            assert not final.strip().startswith("Dạ. Nguồn:"), f"L{line_no}: citation-only stub in {final!r}"
            assert not final.strip().startswith("Nguồn:"), f"L{line_no}: citation-only stub in {final!r}"

    # All 27 non-approved/revised historical traces in moc-mien-florist/trace.jsonl were replayed
    assert replayed == 27
