"""Regression tests for issue #89: UC-08 deterministic repair (used when the LLM rewrite is unavailable).

1. A forbidden word (`kệ`) that is part of a product name from the tool output / RAG evidence must not be
   replaced ("Kệ Hoa Chia Buồn Tiễn Biệt" used to become "Dạ em xin phép hỗ trợ anh/chị Hoa Chia Buồn...").
2. A reply that already opens politely (`Dạ,`, `Xin chào`, `Em chào`...) must not get the extra prefix
   "Dạ em xin thông tin tới anh/chị:".
3. The review step itself must not flag `kệ` inside such a name as a forbidden word.
4. The repair must load `brand_voice.md` when the ctx carries no brand voice (orchestrator default `""`).
5. Length repairs: no "Dạ Dạ ..." for a short reply, and no word cut in half for a long one.
"""

from __future__ import annotations

import pytest

from agents.uc08_reviewer import (
    ReplyReview,
    ReviewContext,
    ReviewerAgent,
    ReviewFinding,
    default_reviser,
    load_workspace_brand_voice,
    run_review_loop,
)

WS = "moc-mien-florist"
PREFIX = "Dạ em xin thông tin tới anh/chị:"
FORBIDDEN_REPLACEMENT = "Dạ em xin phép hỗ trợ anh/chị"
# Span absent from the draft: only the polite-prefix step runs, not the span replacement.
NOT_IN_DRAFT = "<span không có trong bản nháp>"


def _product_draft(product: str) -> str:
    return (
        "Dạ, em xin gửi anh/chị 5 sản phẩm cụ thể ạ: Bó Nắng Sớm – 350.000đ, Bó Hồng Phấn – 550.000đ, "
        f"Hộp Hoa Ngọt Ngào – 520.000đ, {product} – 1.200.000đ và Lan Hồ Điệp 3 Cành Trắng – 1.350.000đ ạ."
    )


def _product_tool_output(product: str) -> dict:
    return {
        "tool": "search_products",
        "data": {
            "products": [
                {"name": "Bó Nắng Sớm", "price": 350000},
                {"name": "Bó Hồng Phấn", "price": 550000},
                {"name": "Hộp Hoa Ngọt Ngào", "price": 520000},
                {"name": product, "price": 1200000},
                {"name": "Lan Hồ Điệp 3 Cành Trắng", "price": 1350000},
            ]
        },
    }


def _forbidden_finding(span: str) -> ReviewFinding:
    return ReviewFinding(
        rule="brand_voice",
        severity="high",
        span=span,
        message=f"Bản nháp chứa từ ngữ/cụm từ bị cấm ('{span}') theo quy định trong brand_voice.md.",
        suggestion="Xưng 'em', gọi khách là 'anh/chị', dùng lời lẽ lịch sự, tôn trọng.",
    )


def _revise(ctx: ReviewContext, findings: list[ReviewFinding]) -> str:
    """Run the deterministic repair path (llm=None means no LLM rewrite)."""
    review = ReplyReview(findings=findings, verdict="revise")
    return default_reviser(ctx, llm=None)(ctx.draft, review, 1)


@pytest.mark.parametrize("product", ["Kệ Hoa Chia Buồn Tiễn Biệt", "Kệ Chia Buồn Tiễn Biệt"])
@pytest.mark.parametrize("evidence_in", ["tool_outputs", "rag_chunks"])
def test_forbidden_word_inside_product_name_is_not_replaced(product: str, evidence_in: str):
    draft = _product_draft(product)
    evidence = (
        {"tool_outputs": [_product_tool_output(product)]}
        if evidence_in == "tool_outputs"
        else {"rag_chunks": [{"doc_id": "catalog.md", "text": f"{product}: 1.200.000đ, hoa chia buồn."}]}
    )
    ctx = ReviewContext(
        workspace_id=WS,
        draft=draft,
        brand_voice=load_workspace_brand_voice(WS),
        **evidence,
    )

    repaired = _revise(ctx, [_forbidden_finding("Kệ")])

    assert f"{product} – 1.200.000đ" in repaired
    assert FORBIDDEN_REPLACEMENT not in repaired
    assert repaired == draft


def test_issue_89_reply_keeps_product_and_gets_no_duplicate_prefix():
    """The exact case from the issue: no brand voice on the ctx (rules empty) + product with `Kệ`."""
    product = "Kệ Hoa Chia Buồn Tiễn Biệt"
    draft = _product_draft(product)
    ctx = ReviewContext(workspace_id=WS, draft=draft, tool_outputs=[_product_tool_output(product)])

    repaired = _revise(ctx, [_forbidden_finding("Kệ")])

    assert not repaired.startswith(PREFIX)
    assert repaired.startswith("Dạ, em xin gửi anh/chị")
    assert f"{product} – 1.200.000đ" in repaired
    assert FORBIDDEN_REPLACEMENT not in repaired


@pytest.mark.parametrize(
    "draft",
    [
        "Dạ, Bó Nắng Sớm hiện còn hàng, giá 350.000đ.",
        "Xin chào, Bó Nắng Sớm hiện còn hàng, giá 350.000đ.",
        "Em chào anh/chị, Bó Nắng Sớm hiện còn hàng, giá 350.000đ.",
    ],
)
def test_no_prefix_when_reply_already_opens_politely(draft: str):
    # Empty brand voice → no polite-word list: the old code prefixed every reply in this case.
    ctx = ReviewContext(workspace_id=WS, draft=draft)
    finding = ReviewFinding(
        rule="brand_voice",
        severity="medium",
        span=NOT_IN_DRAFT,
        message="Bản nháp thiếu đại từ xưng hô lịch sự theo quy chuẩn trong brand_voice.md.",
        suggestion="Sử dụng đại từ xưng hô lịch sự theo đúng quy chuẩn trong brand_voice.md.",
    )

    repaired = _revise(ctx, [finding])

    assert PREFIX not in repaired


def test_forbidden_word_outside_any_name_is_still_replaced():
    draft = "Phần phí giao hàng anh/chị cứ kệ đi, Bó Nắng Sớm giá 350.000đ."
    product = "Bó Nắng Sớm"
    ctx = ReviewContext(
        workspace_id=WS,
        draft=draft,
        brand_voice=load_workspace_brand_voice(WS),
        tool_outputs=[{"tool": "search_products", "data": {"products": [{"name": product, "price": 350000}]}}],
    )

    repaired = _revise(ctx, [_forbidden_finding("kệ")])

    assert "kệ" not in repaired
    assert FORBIDDEN_REPLACEMENT in repaired
    assert product in repaired


def test_impolite_opening_still_gets_prefix():
    draft = "Bó Nắng Sớm giá 350.000đ."
    ctx = ReviewContext(workspace_id=WS, draft=draft, brand_voice=load_workspace_brand_voice(WS))
    finding = ReviewFinding(
        rule="brand_voice",
        severity="medium",
        span=NOT_IN_DRAFT,
        message="Bản nháp thiếu đại từ xưng hô lịch sự theo quy chuẩn trong brand_voice.md.",
        suggestion="Sử dụng đại từ xưng hô lịch sự theo đúng quy chuẩn trong brand_voice.md.",
    )

    repaired = _revise(ctx, [finding])

    assert repaired.startswith(PREFIX)


def _brand_voice_findings(review: ReplyReview) -> list[ReviewFinding]:
    return [f for f in review.findings if f.rule == "brand_voice"]


def test_review_does_not_flag_forbidden_word_inside_product_name():
    product = "Kệ Chia Buồn Tiễn Biệt"
    ctx = ReviewContext(workspace_id=WS, draft=_product_draft(product), tool_outputs=[_product_tool_output(product)])

    review = ReviewerAgent(workspace_id=WS).review_context(ctx)

    assert _brand_voice_findings(review) == []


def test_review_still_flags_forbidden_word_used_rudely_next_to_product_name():
    product = "Kệ Chia Buồn Tiễn Biệt"
    draft = f"Dạ {product} giá 1.200.000đ, còn phí giao thì anh/chị kệ đi ạ."
    ctx = ReviewContext(workspace_id=WS, draft=draft, tool_outputs=[_product_tool_output(product)])

    findings = _brand_voice_findings(ReviewerAgent(workspace_id=WS).review_context(ctx))

    assert [f.span for f in findings] == ["kệ"]


def test_review_loop_like_orchestrator_keeps_issue_89_reply_intact():
    """Same ctx shape as the orchestrator's UC-08 node: no brand_voice, evidence in tool_outputs."""
    product = "Kệ Hoa Chia Buồn Tiễn Biệt"
    draft = _product_draft(product)
    ctx = ReviewContext(workspace_id=WS, draft=draft, tool_outputs=[_product_tool_output(product)])

    trace = run_review_loop(ReviewerAgent(workspace_id=WS), ctx, max_rounds=2)

    assert trace.final_verdict == "approve"
    assert trace.final_reply == draft


def test_repair_loads_brand_voice_when_ctx_has_none():
    # Polite words in the middle, not at the start: with brand_voice.md loaded this is polite enough.
    draft = "Bó Nắng Sớm giá 350.000đ, em gửi anh/chị tham khảo ạ."
    ctx = ReviewContext(workspace_id=WS, draft=draft)  # brand_voice="" like the orchestrator
    finding = ReviewFinding(
        rule="brand_voice",
        severity="low",
        span=NOT_IN_DRAFT,
        message="Kiểm tra giọng thương hiệu.",
        suggestion="Giữ xưng hô lịch sự.",
    )

    repaired = _revise(ctx, [finding])

    assert repaired == draft


def test_short_reply_that_opens_politely_gets_no_second_da():
    draft = "Dạ vâng."  # shorter than min_chars (15) in brand_voice.md
    ctx = ReviewContext(workspace_id=WS, draft=draft, brand_voice=load_workspace_brand_voice(WS))
    finding = ReviewFinding(
        rule="brand_voice",
        severity="medium",
        span=NOT_IN_DRAFT,
        message="Bản nháp quá ngắn.",
        suggestion="Viết câu trả lời đầy đủ.",
    )

    repaired = _revise(ctx, [finding])

    assert not repaired.lower().startswith("dạ dạ")
    assert repaired.count("Dạ") == 1


def test_long_reply_is_cut_at_a_word_boundary():
    names = ["Bó Nắng Sớm", "Bó Hồng Phấn", "Hộp Hoa Ngọt Ngào", "Kệ Chia Buồn Tiễn Biệt", "Lan Hồ Điệp 3 Cành Trắng"]
    items = ", ".join(f"{n} – {350_000 + 10_000 * i:,}đ".replace(",", ".") for i, n in enumerate(names * 6))
    draft = f"Dạ, em gửi anh/chị các sản phẩm ạ: {items}."
    assert len(draft) > 650
    # The old repair cut at a fixed 625 chars, which here lands inside "Trắng" of a product name.
    assert draft[624].isalnum() and draft[625].isalnum()
    ctx = ReviewContext(workspace_id=WS, draft=draft, brand_voice=load_workspace_brand_voice(WS))
    finding = ReviewFinding(
        rule="brand_voice",
        severity="low",
        span=NOT_IN_DRAFT,
        message="Bản nháp vượt quá độ dài khuyến nghị.",
        suggestion="Rút gọn câu trả lời.",
    )

    repaired = _revise(ctx, [finding])

    body = repaired.removesuffix(" ạ.")
    assert len(repaired) <= 650
    assert draft.startswith(body)
    assert not draft[len(body)].isalnum()  # the cut falls between words, not inside one
