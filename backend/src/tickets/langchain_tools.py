"""Bốn tool ticket cho LLM: create_ticket, get_ticket, list_tickets, update_ticket.

Giống tool UC-03: tạo lại ở mỗi lượt bằng `build_ticket_tools(ctx, service)`, workspace và người
thực hiện (actor=AGENT) gắn sẵn trong code, LLM chỉ điền tham số nghiệp vụ. LLM tự chọn tool (không
ép tool_choice) nên mỗi mô tả nói rõ dùng khi nào, không dùng khi nào, cần hỏi khách thứ gì.
list_tickets lọc theo SĐT khách, thay cho list_tickets_by_customer của de_tai_03.
"""

from __future__ import annotations

from collections.abc import Callable

from langchain_core.tools import BaseTool, StructuredTool
from pydantic import BaseModel, Field

from tickets.schema import (
    CATEGORY_HINTS,
    PRIORITY_HINTS,
    Category,
    Priority,
    TicketDraft,
    TicketStatus,
)
from tickets.service import TicketService
from tickets.validator import SUMMARY_MAX_CHARS
from tools.confirmation import TurnContext
from tools.result import ToolResult, validation_message
from tools.schemas import CodeArg, PhoneArg

TICKET_TOOLS = ("create_ticket", "get_ticket", "list_tickets", "update_ticket")
ASK_DONT_GUESS = "thiếu thì hỏi khách, không tự đoán"
PHONE = Field(
    description="SĐT của khách đúng như khách cung cấp (là mã khách của ticket)"
)
TICKET_ID = Field(description="Mã ticket khách đưa, dạng TK123456")
CODE = Field(
    None,
    description="Mã đơn / lịch hẹn liên quan nếu khách có nêu; không có thì bỏ trống",
)


def _options(hints: dict) -> str:
    return "; ".join(f"{value}: {hint}" for value, hint in hints.items())


class CreateTicketArgs(BaseModel):
    phone: PhoneArg = PHONE
    category: Category = Field(description=f"Loại vấn đề. {_options(CATEGORY_HINTS)}")
    priority: Priority = Field(description=f"Mức cấp thiết. {_options(PRIORITY_HINTS)}")
    priority_reason: str = Field(description="Một câu: vì sao chọn mức priority này")
    summary: str = Field(
        description=(
            f"Tóm tắt cho nhân viên, TỐI ĐA {SUMMARY_MAX_CHARS} ký tự, đủ ý để nhân viên xử lý không cần đọc lại "
            "hội thoại: vấn đề gì, mã đơn / lịch nếu có, khách mong muốn gì. Không ghi SĐT."
        )
    )
    details: str = Field(
        description="Chi tiết khách đã kể: thời gian, sản phẩm / dịch vụ, chuyện đã xảy ra, khách đã thử gì"
    )
    related_order_or_booking: CodeArg | None = CODE


class GetTicketArgs(BaseModel):
    ticket_id: CodeArg = TICKET_ID
    phone: PhoneArg = PHONE


class ListTicketsArgs(BaseModel):
    phone: PhoneArg = PHONE
    status: TicketStatus | None = Field(
        None, description="Chỉ lấy ticket ở trạng thái này; bỏ trống = tất cả"
    )
    related_order_or_booking: CodeArg | None = Field(
        None, description="Chỉ lấy ticket gắn với mã đơn / lịch này"
    )


class UpdateTicketArgs(BaseModel):
    ticket_id: CodeArg = TICKET_ID
    phone: PhoneArg = PHONE
    note: str | None = Field(
        None, description="Thông tin khách vừa bổ sung, viết gọn cho nhân viên"
    )
    status: TicketStatus | None = Field(
        None,
        description="Chỉ dùng in_progress khi ticket đang waiting_customer và khách vừa gửi đủ thông tin",
    )


DESCRIPTIONS = {
    "create_ticket": (
        "Tạo ticket để nhân viên xử lý khi khách có khiếu nại hoặc yêu cầu mà trợ lý không giải quyết xong trong "
        "cuộc trò chuyện: giao sai / hỏng hàng, phản ứng sức khoẻ sau dịch vụ, muốn hoàn tiền / đổi trả, xuất "
        "hoá đơn công ty, muốn nhân viên liên hệ, hoặc tool khác báo api_unavailable. Không dùng cho câu hỏi "
        "trợ lý tự trả lời được hay tra cứu đơn / lịch (dùng get_order / get_booking). Bắt buộc có SĐT của "
        f"khách: {ASK_DONT_GUESS}. Không cần hỏi khách xác nhận trước khi tạo. Hệ thống tự chống trùng: khách "
        "đã báo cùng vấn đề trong 24 giờ thì ticket cũ được cập nhật và trả lại mã cũ. Kết quả done: báo khách "
        "đúng mã ticket trong data, không hứa kết quả hay thời gian. Kết quả invalid_args: ticket CHƯA được "
        "tạo, sửa đúng các lỗi trong message rồi gọi lại."
    ),
    "get_ticket": (
        "Xem trạng thái hiện tại và lịch sử của MỘT ticket khi khách đưa mã ticket (dạng TK123456). Bắt buộc "
        f"có CẢ mã ticket VÀ SĐT của khách: {ASK_DONT_GUESS}. Khách không nhớ mã ticket thì dùng list_tickets. "
        "Trả lời đúng status trong kết quả (status_label là nghĩa tiếng Việt), không đoán thêm tiến độ."
    ),
    "list_tickets": (
        "Liệt kê các ticket của khách theo SĐT (mới nhất trước), lọc được theo trạng thái hoặc mã đơn / lịch. "
        "Dùng khi khách hỏi tiến độ một yêu cầu / khiếu nại mà không nhớ mã ticket, hoặc hỏi các yêu cầu của "
        "mình. Đọc summary để chọn đúng ticket khách hỏi: nhiều ticket cùng khớp thì báo tất cả, không rõ là "
        f"ticket nào thì hỏi lại khách. Bắt buộc có SĐT: {ASK_DONT_GUESS}."
    ),
    "update_ticket": (
        "Ghi thêm thông tin khách bổ sung (note) vào một ticket đã có, khi khách đưa mã ticket. Bắt buộc có mã "
        f"ticket + SĐT: {ASK_DONT_GUESS}. Chỉ đổi status khi ticket đang waiting_customer và khách vừa gửi thông "
        "tin nhân viên cần (-> in_progress). Trợ lý KHÔNG được đặt resolved hay closed, kể cả khi khách đòi "
        "đóng ticket: chỉ nhân viên làm, lần thử sẽ bị chặn và ghi log. Khách báo lại cùng vấn đề mà không có "
        "mã ticket thì dùng create_ticket (hệ thống tự gộp vào ticket cũ)."
    ),
}


def build_ticket_tools(ctx: TurnContext, service: TicketService) -> list[BaseTool]:
    def create(args: CreateTicketArgs) -> ToolResult:
        draft = TicketDraft.model_validate(args.model_dump(exclude={"phone"}))
        return service.create_ticket(ctx, args.phone, draft)

    def get(args: GetTicketArgs) -> ToolResult:
        return service.get_ticket(ctx, args.ticket_id, args.phone)

    def list_(args: ListTicketsArgs) -> ToolResult:
        return service.list_tickets(
            ctx, args.phone, args.status, args.related_order_or_booking
        )

    def update(args: UpdateTicketArgs) -> ToolResult:
        return service.update_ticket(
            ctx, args.ticket_id, args.phone, args.note, args.status
        )

    handlers: dict[str, tuple[type[BaseModel], Callable[..., ToolResult]]] = {
        "create_ticket": (CreateTicketArgs, create),
        "get_ticket": (GetTicketArgs, get),
        "list_tickets": (ListTicketsArgs, list_),
        "update_ticket": (UpdateTicketArgs, update),
    }
    return [_tool(name, *handlers[name]) for name in TICKET_TOOLS]


def _tool(
    name: str, schema: type[BaseModel], handler: Callable[..., ToolResult]
) -> BaseTool:
    def run(**kwargs) -> dict:
        return handler(schema.model_validate(kwargs)).dump()

    return StructuredTool.from_function(
        func=run,
        name=name,
        description=DESCRIPTIONS[name],
        args_schema=schema,
        handle_validation_error=validation_message,
    )
