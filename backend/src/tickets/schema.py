"""Schema ticket của UC-04 (de_tai_03 UC-04, BizCare mục 3.6.a).

Ticket là dữ liệu của BizCare (Inbox nhân viên, BizCare mục 5.3), không phải của doanh nghiệp,
nên mọi tiệm dùng chung một bộ phân loại (Category) và mức cấp thiết (Priority) dưới đây.
Mô tả của từng giá trị (CATEGORY_HINTS, PRIORITY_HINTS) được đưa thẳng vào mô tả tool cho LLM
và được liệt kê lại trong skills/ticket-triage/SKILL.md.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field


class Category(StrEnum):
    ORDER_PROBLEM = "order_problem"
    SERVICE_PROBLEM = "service_problem"
    HEALTH_SAFETY = "health_safety"
    BILLING = "billing"
    REFUND_RETURN = "refund_return"
    BOOKING_CHANGE = "booking_change"
    ACCOUNT_DATA = "account_data"
    OTHER = "other"


CATEGORY_HINTS = {
    Category.ORDER_PROBLEM: "hàng / đơn có vấn đề: giao sai màu, sai mẫu, thiếu, hỏng, héo, giao trễ",
    Category.SERVICE_PROBLEM: (
        "dịch vụ có vấn đề: chất lượng buổi tập / buổi tư vấn, thái độ nhân viên, cơ sở vật chất"
    ),
    Category.HEALTH_SAFETY: (
        "sức khoẻ, an toàn: dị ứng, phản ứng da sau liệu trình, chấn thương, tai nạn tại cơ sở"
    ),
    Category.BILLING: "thanh toán, trừ tiền sai, xuất hoá đơn (VAT / hoá đơn công ty)",
    Category.REFUND_RETURN: "khách muốn hoàn tiền, đổi trả, bồi thường (nhân viên xét duyệt)",
    Category.BOOKING_CHANGE: (
        "lịch hẹn mà trợ lý không tự làm được: cần nhân viên đặt / đổi / huỷ, hệ thống đặt lịch lỗi"
    ),
    Category.ACCOUNT_DATA: "tài khoản, thẻ hội viên, sửa / xoá dữ liệu cá nhân",
    Category.OTHER: "không thuộc loại nào ở trên",
}


class Priority(StrEnum):
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    URGENT = "urgent"


PRIORITY_HINTS = {
    Priority.URGENT: (
        "sức khoẻ / an toàn của khách đang bị ảnh hưởng, hoặc sự kiện của khách diễn ra trong vài "
        "giờ tới bị hỏng"
    ),
    Priority.HIGH: (
        "khách mất tiền / bị trừ tiền sai, khiếu nại lặp lại, khách rất bức xúc hoặc doạ đăng "
        "mạng, sự kiện trong 1-2 ngày tới bị ảnh hưởng"
    ),
    Priority.NORMAL: "khiếu nại hoặc yêu cầu thông thường, không gấp",
    Priority.LOW: "hỏi thông tin, góp ý, yêu cầu không ảnh hưởng gì nếu xử lý chậm",
}
PRIORITY_RANK = {
    Priority.LOW: 0,
    Priority.NORMAL: 1,
    Priority.HIGH: 2,
    Priority.URGENT: 3,
}


class TicketStatus(StrEnum):
    OPEN = "open"
    IN_PROGRESS = "in_progress"
    WAITING_CUSTOMER = "waiting_customer"
    RESOLVED = "resolved"
    CLOSED = "closed"


STATUS_LABELS = {
    TicketStatus.OPEN: "đã tiếp nhận, chờ nhân viên xử lý",
    TicketStatus.IN_PROGRESS: "nhân viên đang xử lý",
    TicketStatus.WAITING_CUSTOMER: "đang chờ khách bổ sung thông tin",
    TicketStatus.RESOLVED: "nhân viên đã giải quyết",
    TicketStatus.CLOSED: "đã đóng",
}


class Actor(StrEnum):
    """Ai thực hiện thao tác. Tool của agent luôn là AGENT (code gắn, LLM không điền được)."""

    AGENT = "agent"
    STAFF = "staff"


class HistoryEntry(BaseModel):
    at: datetime
    actor: Actor
    action: str  # created | customer_follow_up | note | status_changed
    note: str | None = None
    from_status: TicketStatus | None = None
    to_status: TicketStatus | None = None


class TicketDraft(BaseModel):
    """Phần ticket do LLM viết (tham số của create_ticket, chưa có mã / trạng thái)."""

    category: Category
    priority: Priority
    priority_reason: str
    summary: str
    details: str
    related_order_or_booking: str | None = None


class Ticket(TicketDraft):
    ticket_id: str
    workspace_id: str
    customer_ref: str = Field(
        description="SĐT khách đã chuẩn hoá (10 số); ra ngoài luôn bị che"
    )
    status: TicketStatus = TicketStatus.OPEN
    created_at: datetime
    updated_at: datetime
    history: list[HistoryEntry] = Field(default_factory=list)


class BlockedTransition(BaseModel):
    """Một lần cố chuyển trạng thái không hợp lệ: bị chặn, ticket giữ nguyên, bản ghi này lưu lại."""

    at: datetime
    workspace_id: str
    ticket_id: str
    actor: Actor
    from_status: TicketStatus
    to_status: TicketStatus
    reason: str
    conversation_id: str | None = None
    run_id: str | None = None
