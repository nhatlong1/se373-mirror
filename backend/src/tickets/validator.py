"""Validator ticket: checklist cố định chấm nội dung ticket do agent viết TRƯỚC khi lưu.

Ticket nào còn lỗi thì KHÔNG được tạo (EV-TICKET-06): tool trả status=invalid_args kèm danh
sách lỗi cụ thể để LLM tự sửa hoặc hỏi thêm khách. Checklist (BizCare mục 3.6.a, de_tai_03 UC-04
"chấm bằng checklist trường bắt buộc"):

    1. summary, details, priority_reason không được trống
    2. summary <= 300 ký tự
    3. summary >= 30 ký tự (ngắn hơn thì chưa đủ ý để nhân viên xử lý)
    4. summary nêu mã đơn / lịch nếu ticket gắn với một đơn / lịch
    5. summary không chứa số điện thoại (ticket đã gắn SĐT khách, không lặp PII)
    6. priority_reason đủ dài để nhân viên hiểu vì sao chọn mức đó
    7. vấn đề sức khoẻ / an toàn phải có priority high hoặc urgent
"""

from __future__ import annotations

from tickets.schema import PRIORITY_RANK, Category, Priority, TicketDraft
from utils.text import mask_phones, normalize_code

SUMMARY_MAX_CHARS = 300
SUMMARY_MIN_CHARS = 30
REASON_MIN_CHARS = 10
REQUIRED_TEXT = ("summary", "details", "priority_reason")
SUMMARY_SHOULD_SAY = "vấn đề gì, mã đơn / lịch nếu có, khách mong muốn gì"


def check_ticket(draft: TicketDraft) -> list[str]:
    """Danh sách lỗi (rỗng = hợp lệ). Dùng cho cả ticket mới và ticket đã lưu."""
    problems = [
        f"{field}: bắt buộc, không được để trống."
        for field in REQUIRED_TEXT
        if not getattr(draft, field).strip()
    ]
    summary = draft.summary.strip()
    if len(summary) > SUMMARY_MAX_CHARS:
        problems.append(
            f"summary: dài {len(summary)} ký tự, tối đa {SUMMARY_MAX_CHARS}. Rút gọn nhưng vẫn giữ: {SUMMARY_SHOULD_SAY}."
        )
    elif summary and len(summary) < SUMMARY_MIN_CHARS:
        problems.append(
            f"summary: quá ngắn ({len(summary)} ký tự), chưa đủ ý để nhân viên xử lý mà không đọc lại "
            f"hội thoại. Cần nêu: {SUMMARY_SHOULD_SAY}."
        )
    code = draft.related_order_or_booking
    if summary and code and code not in normalize_code(summary):
        problems.append(f"summary: phải nêu mã {code} để nhân viên tra được ngay.")
    if mask_phones(summary) != summary:
        problems.append(
            "summary: không ghi số điện thoại vào summary (ticket đã gắn SĐT của khách)."
        )
    reason = draft.priority_reason.strip()
    if reason and len(reason) < REASON_MIN_CHARS:
        problems.append(
            "priority_reason: quá ngắn, nêu rõ vì sao chọn mức priority này."
        )
    if (
        draft.category == Category.HEALTH_SAFETY
        and PRIORITY_RANK[draft.priority] < PRIORITY_RANK[Priority.HIGH]
    ):
        problems.append("priority: vấn đề sức khoẻ / an toàn phải là high hoặc urgent.")
    return problems
