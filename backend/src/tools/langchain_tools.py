"""Đóng gói ToolService thành tool LangChain cho LLM.

Tool được tạo lại ở MỖI lượt chat bằng `build_tools(ctx, service)`: workspace, hội thoại, số lượt
và tin nhắn của khách được đóng gói sẵn trong tool, nên LLM chỉ điền được tham số nghiệp vụ, không
điền được workspace hay "khách đã xác nhận". Tiệm không khai báo nhóm nào trong /meta thì không có
tool của nhóm đó (vd phòng gym không bán hàng -> không có check_stock).
LLM điền sai tham số thì nhận status=invalid_args kèm lý do để tự sửa hoặc hỏi khách.
"""

from __future__ import annotations

from langchain_core.tools import BaseTool, StructuredTool
from pydantic import BaseModel

from business_api.contract import Endpoint
from tools.confirmation import TurnContext
from tools.descriptions import describe
from tools.result import validation_message
from tools.service import ToolService

# 7 tool của UC-03, theo thứ tự hiện cho LLM. create_request thuộc UC-07, chưa bật ở đây.
UC03_TOOLS = (
    Endpoint.GET_ORDER,
    Endpoint.GET_BOOKING,
    Endpoint.LIST_AVAILABLE_SLOTS,
    Endpoint.CHECK_STOCK,
    Endpoint.CREATE_BOOKING,
    Endpoint.RESCHEDULE_BOOKING,
    Endpoint.CANCEL_BOOKING,
)


def _tool(
    ctx: TurnContext, service: ToolService, endpoint: Endpoint, schema: type[BaseModel]
) -> BaseTool:
    def run(**kwargs) -> dict:
        return service.run(ctx, endpoint, schema.model_validate(kwargs)).dump()

    return StructuredTool.from_function(
        func=run,
        name=str(endpoint),
        description=describe(endpoint, service.meta),
        args_schema=schema,
        handle_validation_error=validation_message,
    )


def build_tools(ctx: TurnContext, service: ToolService) -> list[BaseTool]:
    return [
        _tool(ctx, service, endpoint, service.arg_models[endpoint])
        for endpoint in UC03_TOOLS
        if endpoint in service.arg_models
    ]
