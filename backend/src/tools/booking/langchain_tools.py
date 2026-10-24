"""Đóng gói BookingService thành 4 tool LangChain để LLM gọi.

Tool được tạo lại ở MỖI lượt chat bằng `build_booking_tools(ctx, service)`: ctx (workspace,
hội thoại, số lượt, tin nhắn của khách) được "đóng gói" sẵn trong tool, nên LLM chỉ điền được
các tham số nghiệp vụ trong args_schema, không điền được workspace hay "khách đã xác nhận".
Kết quả tool (kể cả phần `confirmation`) được tracer ghi lại qua callback on_tool_end.
LLM điền sai tham số thì nhận lại status=invalid_args kèm lý do để tự sửa hoặc hỏi khách.
"""

from __future__ import annotations

from langchain_core.tools import BaseTool, StructuredTool

from tools.booking.confirmation import TurnContext
from tools.booking.service import BookingService
from tools.result import validation_message

GATE_NOTE = (
    "Lần gọi đầu chỉ kiểm tra và trả về status=confirmation_required kèm bản tóm tắt để hỏi "
    "khách; hệ thống CHỈ thực hiện thật khi ở tin nhắn kế tiếp khách đồng ý rõ ràng và bạn gọi "
    "lại tool này với đúng các tham số cũ. Không bao giờ nói với khách là đã xong khi chưa có "
    "status=done."
)


def build_booking_tools(ctx: TurnContext, service: BookingService) -> list[BaseTool]:
    adapter = service.adapter
    label = adapter.booking_label

    def list_available_slots(**kwargs) -> dict:
        return service.list_available_slots(adapter.SlotQuery(**kwargs)).dump()

    def create_booking(**kwargs) -> dict:
        return service.create_booking(ctx, adapter.CreateArgs(**kwargs)).dump()

    def reschedule_booking(**kwargs) -> dict:
        return service.reschedule_booking(ctx, adapter.RescheduleArgs(**kwargs)).dump()

    def cancel_booking(**kwargs) -> dict:
        return service.cancel_booking(ctx, adapter.CancelArgs(**kwargs)).dump()

    return [
        StructuredTool.from_function(
            func=list_available_slots,
            name="list_available_slots",
            description=(
                f"Xem các khung giờ CÒN TRỐNG để đặt {label} trong một ngày (chỉ đọc, không cần "
                "SĐT). Dùng khi khách muốn đặt hoặc đổi lịch và hỏi ngày đó còn giờ nào; gọi trước "
                "create_booking / reschedule_booking để lấy đúng giờ. Không dùng để tra một lịch "
                "khách đã đặt: dùng get_booking."
            ),
            args_schema=adapter.SlotQuery,
            handle_validation_error=validation_message,
        ),
        StructuredTool.from_function(
            func=create_booking,
            name="create_booking",
            description=f"Đặt {label} mới cho khách. {GATE_NOTE}",
            args_schema=adapter.CreateArgs,
            handle_validation_error=validation_message,
        ),
        StructuredTool.from_function(
            func=reschedule_booking,
            name="reschedule_booking",
            description=(
                f"Đổi giờ một {label} đã có (cần mã lịch + SĐT người đặt). Nếu khung mới đã kín, "
                f"tool trả về các khung còn trống để gợi ý. {GATE_NOTE}"
            ),
            args_schema=adapter.RescheduleArgs,
            handle_validation_error=validation_message,
        ),
        StructuredTool.from_function(
            func=cancel_booking,
            name="cancel_booking",
            description=(
                f"Huỷ một {label} đã có (cần mã lịch + SĐT người đặt). Bản tóm tắt cho biết phí "
                f"huỷ / mất cọc theo chính sách và việc có phải chờ nhân viên duyệt. {GATE_NOTE}"
            ),
            args_schema=adapter.CancelArgs,
            handle_validation_error=validation_message,
        ),
    ]
