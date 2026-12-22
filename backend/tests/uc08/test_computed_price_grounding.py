"""Regression tests for exact computed price subtotals in grounding & UC-08 reviewer."""

from __future__ import annotations

from agents.uc08_reviewer.agent import ReviewerAgent, run_review_loop
from schemas.reply_review import ReviewContext
from tools.grounding import find_ungrounded_facts, is_computed_subtotal

WS = "moc-mien-florist"


def test_is_computed_subtotal_accepts_exact_multiplication_and_two_item_sum():
    # 30 cành × 18.000đ = 540.000đ
    assert is_computed_subtotal(540_000, {18_000, 300, 150}, "30 cành hồng đỏ giá 18.000đ/cành, tạm tính 540.000đ")
    # 1 bó 350.000đ + 1 bó 420.000đ = 770.000đ
    assert is_computed_subtotal(770_000, {350_000, 420_000}, "Tổng 2 bó là 770.000đ")
    # 2 bó 350.000đ + 1 bó 420.000đ = 1.120.000đ
    assert is_computed_subtotal(1_120_000, {350_000, 420_000}, "2 bó BH01 và 1 bó BH02 tổng 1.120.000đ")


def test_is_computed_subtotal_rejects_wrong_math_or_invented_prices():
    # Wrong math: 30 × 18.000đ != 500.000đ
    assert not is_computed_subtotal(500_000, {18_000}, "30 cành hồng đỏ giá 18.000đ/cành, tạm tính 500.000đ")
    # Invented price not divisible by any grounded unit price
    assert not is_computed_subtotal(250_000, {18_000}, "tạm tính 250.000đ")
    # Quantity not mentioned in text
    assert not is_computed_subtotal(540_000, {18_000}, "tạm tính 540.000đ")


def test_find_ungrounded_facts_allows_exact_computed_subtotal():
    tool_outputs = [
        {
            "items": [
                {
                    "sku": "HL01",
                    "name": "Hồng đỏ Đà Lạt",
                    "price_vnd": 18000,
                    "stock": [{"location_id": "CN01", "quantity": 300}, {"location_id": "CN02", "quantity": 150}],
                }
            ]
        }
    ]
    draft = (
        "Dạ, 15 cành nhân đôi là 30 cành hồng đỏ Đà Lạt (HL01) — giá 18.000đ/cành, "
        "tạm tính 540.000đ (chưa gồm phí giao hàng)."
    )
    assert find_ungrounded_facts(draft, tool_outputs, customer_text="15 cành nhân đôi bao nhiêu tiền?") == []

    wrong_draft = "Dạ, 30 cành hồng đỏ Đà Lạt (HL01) — giá 18.000đ/cành, tạm tính 500.000đ."
    problems = find_ungrounded_facts(wrong_draft, tool_outputs)
    assert any("500.000đ" in p for p in problems)


def test_uc08_keeps_sentence_with_valid_computed_subtotal():
    reviewer = ReviewerAgent(workspace_id=WS)
    draft = (
        "Dạ, 15 cành nhân đôi là **30 cành hồng đỏ Đà Lạt (HL01)** — giá 18.000đ/cành, "
        "tạm tính 540.000đ (chưa gồm phí giao hàng). Tồn kho hiện đủ: CN01 Ninh Kiều còn 300 cành."
    )
    ctx = ReviewContext(
        workspace_id=WS,
        customer_message="Cho mình hỏi 15 cành nhân đôi hồng đỏ Đà Lạt bao nhiêu tiền?",
        draft=draft,
        tool_outputs=[
            {
                "items": [
                    {
                        "sku": "HL01",
                        "name": "Hồng đỏ Đà Lạt",
                        "price_vnd": 18000,
                        "stock": [{"location_id": "CN01", "quantity": 300}],
                    }
                ]
            }
        ],
    )
    trace = run_review_loop(reviewer, ctx, max_rounds=2)
    assert trace.final_verdict == "approve"
    assert "540.000đ" in trace.final_reply
    assert "18.000đ" in trace.final_reply
