"""Common result shape that every tool (read or write) returns to the LLM.

The LLM reads `status` to know what happened and `next_step` to know what to tell the customer.
`next_step` is set by code from the status, independent of the API data, so the guidance is always consistent.
"""

from __future__ import annotations

import json
from typing import Any, Literal

from pydantic import BaseModel, ValidationError

ToolStatus = Literal[
    "ok",  # tool đọc chạy xong
    "confirmation_required",  # đã xem trước, đang chờ khách xác nhận
    "done",  # tool ghi đã chạy thật
    "pending_approval",  # tiệm đã ghi nhận nhưng cần nhân viên duyệt (vd huỷ mất cọc)
    "declined",  # khách từ chối đề xuất
    "expired",  # đề xuất chờ quá hạn, chưa thực hiện gì
    "slot_unavailable",  # khung giờ đã kín, kèm alternatives
    "not_found",  # sai mã hoặc sai SĐT: không tiết lộ gì thêm
    "verification_locked",  # sai mã/SĐT quá số lần cho phép trong hội thoại
    "invalid_args",  # LLM điền tham số sai (thiếu, sai định dạng, nhầm tool): chưa gọi API
    "not_allowed",  # chính sách không cho phép / dữ liệu không hợp lệ
    "api_unavailable",  # API lỗi hoặc timeout sau khi đã retry
]

NEXT_STEP = {
    "ok": (
        "Trả lời khách chỉ bằng thông tin có trong data. Không thêm trạng thái, ngày giờ, số tiền "
        "nào không có trong data; thiếu thì nói là chưa có thông tin."
    ),
    "confirmation_required": (
        "CHƯA thực hiện gì. Hệ thống đã dừng lại để hỏi khách và sẽ tự thực hiện khi khách đồng ý "
        "rõ ràng, rồi đưa kết quả cho bạn. KHÔNG gọi lại tool để chốt, không nói là đã xong."
    ),
    "done": "Báo khách kết quả theo message, không thêm thông tin ngoài kết quả tool.",
    "pending_approval": (
        "Báo khách yêu cầu đã được ghi nhận và đang chờ nhân viên duyệt. Không hứa kết quả, "
        "không nói là đã huỷ/đổi xong."
    ),
    "declined": "Khách không đồng ý nên không thực hiện. Hỏi khách cần hỗ trợ gì thêm.",
    "expired": (
        "Đề xuất đã quá hạn nên CHƯA thực hiện gì. Báo khách biết. Nếu khách vẫn muốn làm thì gọi "
        "lại tool để kiểm tra lại, vì tình trạng có thể đã thay đổi."
    ),
    "slot_unavailable": (
        "CHƯA thực hiện gì. Báo khách khung giờ này đã kín và gợi ý các khung trong alternatives. "
        "Khi khách chọn khung mới thì gọi lại tool với giờ mới."
    ),
    "not_found": (
        "Thông tin chưa khớp. Không tiết lộ đơn/lịch có tồn tại hay không, không đoán trạng thái; "
        "nhờ khách kiểm tra lại mã và số điện thoại người đặt."
    ),
    "verification_locked": (
        "Khách đã nhập sai mã hoặc số điện thoại quá số lần cho phép. Không tra cứu thêm, không "
        "tiết lộ gì; xin lỗi khách và đề nghị chuyển nhân viên hỗ trợ."
    ),
    "invalid_args": (
        "Chưa gọi API vì tham số chưa hợp lệ (xem message). Sửa tham số hoặc đổi sang tool đúng; "
        "nếu thiếu thông tin thì hỏi khách, không tự đoán."
    ),
    "not_allowed": "Giải thích cho khách lý do trong message và gợi ý cách khác nếu có.",
    "api_unavailable": (
        "Xin lỗi khách vì hệ thống đang lỗi. Không bịa trạng thái đơn/lịch; đề nghị tạo ticket "
        "hoặc chuyển nhân viên hỗ trợ."
    ),
}


class ToolResult(BaseModel):
    status: ToolStatus
    message: str
    data: Any = None
    alternatives: list[dict] | None = None
    confirmation: dict | None = None
    error_code: str | None = None
    next_step: str | None = None
    attempts: int | None = None  # Business API calls made, set only when it had to retry (trace)

    def dump(self) -> dict[str, Any]:
        return self.model_dump(mode="json", exclude_none=True)


def tool_result(status: ToolStatus, message: str, **extra: Any) -> ToolResult:
    return ToolResult(status=status, message=message, next_step=NEXT_STEP.get(status), **extra)


def validation_message(exc: ValidationError) -> str:
    """Used by the tools' handle_validation_error: the LLM gets a specific reason so it can fix the parameters."""
    reasons = []
    for err in exc.errors():
        field = ".".join(str(part) for part in err["loc"])
        reason = err["msg"].removeprefix("Value error, ")
        reasons.append(f"{field}: {reason}" if field else reason)
    return json.dumps(tool_result("invalid_args", "; ".join(reasons)).dump(), ensure_ascii=False)
