"""Tool tra cứu cho UC-03: get_order, get_booking, check_stock (+ list_available_slots ở booking/).

get_order / get_booking chỉ trả dữ liệu khi mã tra cứu + SĐT khớp (xác minh 2 lớp, xem identity.py).

Cách dùng trong graph (mỗi lượt khách nhắn):

    guard = IdentityGuard("data/identity_attempts.db")  # tạo 1 lần
    ctx = TurnContext(workspace_id, conversation_id, turn_id, customer_message, run_id)
    tools = build_lookup_tools(ctx, build_lookup_service(workspace_id, guard))
          + build_booking_tools(ctx, build_booking_service(workspace_id, gate))

Sau khi LLM soạn câu trả lời, gọi find_ungrounded_facts(reply, tool_outputs) để chặn câu trả lời
có trạng thái / ngày giờ / số tiền không xuất hiện trong kết quả tool.
"""

from tools.lookup.grounding import find_ungrounded_facts
from tools.lookup.identity import MAX_FAILED_ATTEMPTS, IdentityGuard, VerificationAttempt
from tools.lookup.langchain_tools import build_lookup_tools
from tools.lookup.service import LookupService
from tools.lookup.workspaces import LOOKUP_ADAPTERS, build_lookup_service

__all__ = [
    "LOOKUP_ADAPTERS",
    "MAX_FAILED_ATTEMPTS",
    "IdentityGuard",
    "LookupService",
    "VerificationAttempt",
    "build_lookup_service",
    "build_lookup_tools",
    "find_ungrounded_facts",
]
