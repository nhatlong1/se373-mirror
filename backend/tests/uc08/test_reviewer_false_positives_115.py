"""Regression tests for Issue #115: UC-08 false positives & grounding budget handling."""

from __future__ import annotations

from agents.uc08_reviewer.agent import ReviewerAgent, run_review_loop
from schemas.reply_review import ExtractedBrandVoiceRules, ReviewContext
from tools.grounding import find_ungrounded_facts


def test_ke_product_unit_and_name_not_flagged_without_tool_outputs() -> None:
    """Follow-up turn (`tool_outputs=[]`) with `1 kệ CB01 – Kệ Chia Buồn` must NOT trigger `brand_voice`."""
    reviewer = ReviewerAgent(workspace_id="moc-mien-florist")
    draft = (
        "Dạ, để đặt 1 kệ CB01 – Kệ Chia Buồn Tiễn Biệt (1.200.000đ/kệ, cần đặt trước 3 giờ), "
        "anh/chị cho em biết mình cần kệ/vòng hoa chia buồn nào ạ."
    )
    ctx = ReviewContext(
        workspace_id="moc-mien-florist",
        customer_message="đặt 1 bó CB01",
        draft=draft,
        brand_voice="Cấm từ ngữ thô lỗ, cộc lốc: kệ, mặc kệ, tự lo.",
        extracted_brand_voice=ExtractedBrandVoiceRules(forbidden_phrases=["kệ", "mặc kệ", "tự lo"]),
        tool_outputs=[],
        conversation_history=[
            {"role": "assistant", "content": "Hiện tiệm có CB01 Kệ Chia Buồn Tiễn Biệt – 1.200.000đ."}
        ],
    )
    trace = run_review_loop(reviewer, ctx, max_rounds=2)
    assert trace.final_verdict == "approve"
    assert "Dạ em xin phép hỗ trợ" not in trace.final_reply
    assert "Kệ Chia Buồn Tiễn Biệt" in trace.final_reply
    assert "1 kệ CB01" in trace.final_reply


def test_rude_slang_ke_is_still_caught() -> None:
    """Actual rude slang `kệ khách` / `mặc kệ` must still be flagged by `brand_voice`."""
    reviewer = ReviewerAgent(workspace_id="moc-mien-florist")
    ctx = ReviewContext(
        workspace_id="moc-mien-florist",
        customer_message="đơn tôi chậm quá",
        draft="Kệ bạn chứ, tôi không biết.",
        brand_voice="Cấm từ ngữ thô lỗ, cộc lốc: kệ, mặc kệ.",
        extracted_brand_voice=ExtractedBrandVoiceRules(forbidden_phrases=["kệ", "mặc kệ"]),
    )
    review = reviewer.review_context(ctx)
    assert any(f.rule == "brand_voice" for f in review.findings)


def test_budget_from_previous_turn_is_grounded_and_not_overwritten_with_min_price() -> None:
    """Customer budget `500k` from earlier turn must NOT be flagged or overwritten with `18.000đ`."""
    reviewer = ReviewerAgent(workspace_id="moc-mien-florist")
    catalog_output = {
        "status": "ok",
        "data": {
            "items": [
                {"sku": "HL01", "name": "Hồng đỏ Đà Lạt", "price_vnd": 18000},
                {"sku": "BH11", "name": "Bó Cẩm Tú Cầu Xanh", "price_vnd": 480000},
            ]
        },
    }
    draft = (
        "Dạ, trong các mẫu dưới 500.000đ mà em đã xem được, mẫu giá cao nhất là "
        "Bó Cẩm Tú Cầu Xanh (BH11): 480.000đ/bó ạ."
    )
    ctx = ReviewContext(
        workspace_id="moc-mien-florist",
        customer_message="lấy tôi cái mắc nhất",
        draft=draft,
        tool_outputs=[catalog_output],
        conversation_history=[
            {"role": "user", "content": "tư vấn một số mẫu phù hợp dưới 500k"},
        ],
    )
    trace = run_review_loop(reviewer, ctx, max_rounds=2)
    assert trace.final_verdict == "approve"
    assert "500.000đ" in trace.final_reply
    assert "18.000đ" not in trace.final_reply


def test_find_ungrounded_facts_allows_customer_budget_amount() -> None:
    """`find_ungrounded_facts` should not flag `500.000đ` when customer asked `dưới 500k`."""
    catalog_output = {
        "status": "ok",
        "data": {
            "items": [
                {"sku": "BH01", "name": "Bó Nắng Sớm", "price_vnd": 350000},
                {"sku": "BH11", "name": "Bó Cẩm Tú Cầu Xanh", "price_vnd": 480000},
            ]
        },
    }
    reply = "Dạ Mộc Miên có nhiều mẫu dưới 500.000đ: Bó Nắng Sớm 350.000đ, Bó Cẩm Tú Cầu Xanh 480.000đ."
    assert find_ungrounded_facts(reply, [catalog_output], customer_text="Có mẫu hoa nào giá dưới 500k không?") == []
    # Hallucinated amount NOT in customer_text or tool_outputs must still be caught
    bad_reply = "Dạ Mộc Miên có mẫu giá 999.000đ ạ."
    assert find_ungrounded_facts(bad_reply, [catalog_output], customer_text="Có mẫu hoa nào giá dưới 500k không?") == [
        "số tiền 999.000đ"
    ]
