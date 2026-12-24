"""UC-08 reviewer grounding regressions (BizCare §3.8).

1. Configured staff hours are legitimate evidence -> no false grounded finding.
2. A grounded revision must never destroy a verified ticket ID (duplicate-ticket reply).

The tool evidence deliberately contains a known delivery window/date so the reviewer's
time/date grounding checks actually run (they are skipped when evidence has no times/dates).
"""

from __future__ import annotations

from agents.uc08_reviewer import ReviewContext, ReviewerAgent, run_review_loop
from tools.grounding import find_ungrounded_facts

WS = "moc-mien-florist"  # agent.yaml: staff_hours 07:00-21:00


def _tool_outputs(ticket_id: str = "TK542665") -> list[dict]:
    return [
        {
            "status": "done",
            "message": f"Created ticket {ticket_id}",
            "data": {"ticket": {"ticket_id": ticket_id, "status": "open"}},
        },
        {
            "status": "ok",
            "data": {
                "order": {
                    "code": "MM10004",
                    "status": "completed",
                    "fulfillment": {
                        "scheduled_date": "2026-10-15",
                        "window_label": "15:00-17:00",
                    },
                }
            },
        },
    ]


def test_configured_staff_hours_are_not_a_grounding_finding():
    reviewer = ReviewerAgent(workspace_id=WS)  # no LLM: deterministic checks only
    draft = "Dạ em đã ghi nhận phiếu TK542665 ạ. Nhân viên sẽ phản hồi trong khung 07:00-21:00 ạ."
    ctx = ReviewContext(
        workspace_id=WS,
        draft=draft,
        customer_message="Đơn MM10004 sđt 0912345678 bị dập, phiếu TK542665",
        tool_outputs=_tool_outputs(),
    )
    review = reviewer.review_context(ctx)
    grounded = [f.span for f in review.findings if f.rule == "grounded"]
    assert "07:00" not in grounded
    assert "21:00" not in grounded
    assert review.verdict == "approve"


def test_grounded_revision_preserves_verified_ticket_id():
    from typing import Any, cast

    from langchain_core.messages import AIMessage

    class _FakeRevisionLLM:
        def invoke(self, _messages, *_args, **_kwargs):
            return AIMessage(content="Dạ phiếu TK542665 đã được ghi nhận ạ. Nhân viên sẽ liên hệ hỗ trợ anh/chị ạ.")

    reviewer = ReviewerAgent(workspace_id=WS)
    # A genuinely unsupported time/date, but the ticket ID is verified by the tool result.
    draft = "Dạ phiếu TK542665 đã được ghi nhận ạ. Nhân viên gọi lại lúc 23:45 ngày 31/12 ạ."
    ctx = ReviewContext(
        workspace_id=WS,
        draft=draft,
        customer_message="phiếu TK542665 của tôi tới đâu rồi",
        tool_outputs=_tool_outputs(),
    )
    trace = run_review_loop(reviewer, ctx, llm=cast(Any, _FakeRevisionLLM()), max_rounds=2)
    assert trace.final_verdict == "approve"
    assert "TK542665" in trace.final_reply


def test_bare_integer_in_money_column_grounds_formatted_price():
    reviewer = ReviewerAgent(workspace_id=WS)
    pipe_table = "sku | ten_san_pham | gia_vnd\nHL01 | Hoa lan | 18000\nDP01 | Day Pass | 150000"
    ctx = ReviewContext(
        workspace_id=WS,
        draft="Dạ Hoa lan giá 18.000đ và Day Pass giá 150k ạ.",
        customer_message="Hoa lan và Day Pass giá bao nhiêu?",
        rag_chunks=[{"content": pipe_table}],
    )
    assert reviewer.review_context(ctx).verdict == "approve"

    bad_ctx = ReviewContext(
        workspace_id=WS,
        draft="Dạ Hoa lan giá 99.000đ ạ.",
        customer_message="Hoa lan giá bao nhiêu?",
        rag_chunks=[{"content": pipe_table}],
    )
    bad_review = reviewer.review_context(bad_ctx)
    assert bad_review.verdict == "revise"
    assert any(f.rule == "grounded" and "99.000đ" in f.span for f in bad_review.findings)


def test_bare_integer_in_csv_and_scaled_money_column():
    reviewer = ReviewerAgent(workspace_id=WS)
    csv_chunk = "sku,ten_san_pham,gia_vnd\nHL01,Hoa lan,10000\n"
    ctx = ReviewContext(
        workspace_id=WS,
        draft="Dạ Hoa lan giá 10.000đ (10k) ạ.",
        customer_message="Hoa lan giá bao nhiêu?",
        rag_chunks=[{"content": csv_chunk}],
    )
    assert reviewer.review_context(ctx).verdict == "approve"

    scaled_table = "goi | gia_k\nDay Pass | 150"
    scaled_ctx = ReviewContext(
        workspace_id=WS,
        draft="Dạ gói Day Pass giá 150.000đ ạ.",
        customer_message="Gói Day Pass giá bao nhiêu?",
        rag_chunks=[{"content": scaled_table}],
    )
    assert reviewer.review_context(scaled_ctx).verdict == "approve"


def test_bare_integer_in_non_money_column_never_grounds_price():
    reviewer = ReviewerAgent(workspace_id=WS)
    non_money_table = "id | so_luong | discount_pct\n150000 | 18000 | 20"
    ctx = ReviewContext(
        workspace_id=WS,
        draft="Dạ sản phẩm giá 150.000đ ạ.",
        customer_message="Sản phẩm giá bao nhiêu?",
        rag_chunks=[{"content": non_money_table}],
    )
    review = reviewer.review_context(ctx)
    assert review.verdict == "revise"
    assert any(f.rule == "grounded" and "150.000đ" in f.span for f in review.findings)


def test_money_normalizer_compound_ambiguous_and_header_hints():
    from tools.money import money, unit_from_header, unsupported

    assert money("1 triệu 200 nghìn") == [(1_200_000, "VND")]
    assert money("1,500 triệu") == [(None, "VND")]
    assert money("1 triệu rưỡi") == [(None, "VND")]
    assert money("150", assume=unit_from_header("gia_k")) == [(150_000, "VND")]
    assert unit_from_header("discount_pct") is None
    assert unit_from_header("so_luong") is None
    assert unsupported("Các mẫu dưới 70.000đ gồm 18.000đ", "HL01 | 18000", "dưới 70k") == []
    assert unsupported("Giá 99.000đ", "HL01 | 18000") == [(99_000, "VND")]


def test_money_normalizer_kill_switch_restores_legacy_behavior(monkeypatch):
    monkeypatch.setenv("GROUNDING_MONEY_NORMALIZER_ENABLED", "false")
    reviewer = ReviewerAgent(workspace_id=WS)
    pipe_table = "sku | ten_san_pham | gia_vnd\nHL01 | Hoa lan | 18000"
    ctx = ReviewContext(
        workspace_id=WS,
        draft="Dạ Hoa lan giá 18.000đ ạ.",
        customer_message="Hoa lan giá bao nhiêu?",
        rag_chunks=[{"content": pipe_table}],
    )
    review = reviewer.review_context(ctx)
    assert review.verdict == "revise"
    assert any(f.rule == "grounded" and "18.000đ" in f.span for f in review.findings)


def test_negative_discount_amount_is_grounded_by_magnitude():
    """Tool outputs store discounts as negative amounts but customers see "125.000đ", not "-125.000đ"."""
    order = {
        "code": "MM10131",
        "status": "delivering",
        "items": [
            {"name": "Kệ Chia Buồn Thanh Thản (2 tầng)", "quantity": 1, "amount_vnd": 2500000},
            {"name": "Giảm giá (ưu đãi hạng thành viên)", "quantity": 1, "amount_vnd": -125000},
        ],
        "total_vnd": 2375000,
        "paid_vnd": 2375000,
        "payment_status": "paid",
    }
    tool_outputs = [{"status": "ok", "data": {"order": order}}]
    draft = (
        "Dạ em chào chị Thảo, em đã kiểm tra đơn MM10131 của chị ạ:\n"
        "- Sản phẩm: Kệ Chia Buồn Thanh Thản (2 tầng) – 2.500.000đ, "
        "giảm giá ưu đãi hạng thành viên – 125.000đ\n"
        "- Tổng thanh toán: 2.375.000đ (đã thanh toán đủ) ạ."
    )

    review = ReviewerAgent(workspace_id=WS).review_context(
        ReviewContext(
            workspace_id=WS,
            draft=draft,
            customer_message="Đơn MM10131 sđt 0393826437 tới đâu rồi?",
            tool_outputs=tool_outputs,
        )
    )

    assert [f.span for f in review.findings if f.rule == "grounded"] == []
    assert review.verdict == "approve"
    assert find_ungrounded_facts(draft, tool_outputs) == []
