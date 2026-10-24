"""Đóng gói LookupService thành 3 tool LangChain để LLM gọi: get_order, get_booking, check_stock.

Giống tool đặt lịch, tool được tạo lại ở MỖI lượt chat bằng `build_lookup_tools(ctx, service)`:
workspace và hội thoại được đóng gói sẵn trong tool, LLM chỉ điền được tham số nghiệp vụ.
LLM điền sai tham số (thiếu SĐT, mã sai định dạng, nhầm mã đơn với mã lịch) thì nhận lại
status=invalid_args kèm lý do để tự sửa hoặc hỏi khách, chưa có lời gọi API nào.
"""

from __future__ import annotations

from langchain_core.tools import BaseTool, StructuredTool

from tools.booking.confirmation import TurnContext
from tools.lookup.service import LookupService
from tools.result import validation_message


def build_lookup_tools(ctx: TurnContext, service: LookupService) -> list[BaseTool]:
    adapter = service.adapter

    def get_order(**kwargs) -> dict:
        return service.get_order(ctx, adapter.OrderQuery(**kwargs)).dump()

    def get_booking(**kwargs) -> dict:
        return service.get_booking(ctx, adapter.BookingQuery(**kwargs)).dump()

    def check_stock(**kwargs) -> dict:
        return service.check_stock(adapter.StockQuery(**kwargs)).dump()

    specs = [
        (get_order, adapter.OrderQuery),
        (get_booking, adapter.BookingQuery),
        (check_stock, adapter.StockQuery),
    ]
    return [
        StructuredTool.from_function(
            func=func,
            name=func.__name__,
            description=adapter.descriptions[func.__name__],
            args_schema=schema,
            handle_validation_error=validation_message,
        )
        for func, schema in specs
    ]
