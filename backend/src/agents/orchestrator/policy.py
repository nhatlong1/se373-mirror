"""Luật quyết định lượt nào phải qua nhân viên duyệt trước khi gửi khách (bước người duyệt).

Luật cố định trong code, không do LLM quyết, để kiểm thử được và khách không "nói khéo" để né duyệt.
"""

from __future__ import annotations

import os
from typing import Any

from agents.uc01_intent_extraction.schemas import Intent, Route, Sentiment

# Ý định nhạy cảm: khiếu nại, hoàn tiền/đổi trả, đòi gặp người thật.
REVIEW_INTENTS: dict[str, str] = {
    Intent.COMPLAINT.value: "Khách khiếu nại",
    Intent.REFUND_RETURN.value: "Khách yêu cầu hoàn tiền / đổi trả",
    Intent.HUMAN_REQUEST.value: "Khách muốn gặp nhân viên",
}


def review_enabled() -> bool:
    """Tắt bằng HUMAN_REVIEW_ENABLED=false (vd khi chạy eval tự động)."""
    return os.getenv("HUMAN_REVIEW_ENABLED", "true").strip().lower() not in (
        "0",
        "false",
        "no",
        "off",
    )


def review_reason(
    intent: dict[str, Any] | None,
    *,
    ungrounded_facts: list[str] | None = None,
    awaiting_confirmation: bool = False,
) -> str | None:
    """Lý do cần nhân viên duyệt, hoặc None nếu gửi thẳng cho khách.

    - Câu trả lời có số liệu không khớp kết quả tool (grounding check của UC-03) -> luôn duyệt.
    - Agent đang hỏi khách xác nhận thao tác ghi, hoặc đang hỏi thêm thông tin còn thiếu -> không duyệt
      (đó là câu hỏi, chưa phải câu trả lời; bắt duyệt chỉ làm khách chờ vô ích).
    - Khách rất bức xúc, hoặc ý định nằm trong REVIEW_INTENTS -> duyệt.
    """
    if not review_enabled():
        return None
    if ungrounded_facts:
        return "Câu trả lời có thông tin chưa khớp dữ liệu hệ thống: " + ", ".join(
            ungrounded_facts[:3]
        )
    if awaiting_confirmation or not intent:
        return None
    if intent.get("route") == Route.CLARIFY.value:
        return None
    if intent.get("sentiment") == Sentiment.ANGRY.value:
        return "Khách đang rất bức xúc"
    return REVIEW_INTENTS.get(str(intent.get("primary_intent")))
