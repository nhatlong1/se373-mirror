"""Tool UC-03 của agent: MỘT bộ tool dùng chung cho mọi doanh nghiệp, không có code riêng từng tiệm.

Mỗi tool gọi endpoint cùng tên của chuẩn API nghiệp vụ (business_api/, docs/business-api/).
Phần khác nhau giữa các tiệm (nhãn, mã mẫu, dịch vụ, trường riêng, tool nào được bật) đọc từ /meta.
Hàm xử lý chữ dùng chung nằm ở utils/text.py; che PII (pii_mask) nằm ở utils/pii_mask.py.

    get_order, get_booking            tra cứu, bắt buộc mã + SĐT khớp (identity.py)
    list_available_slots, check_stock dữ liệu công khai
    create / reschedule / cancel_booking  ghi, phải qua confirmation gate (confirmation.py)
    create / get / list / update_ticket   UC-04 tickets stored by BizCare (ticket_service.py,
                                          ticket_rules.py, ticket_store.py; schema: schemas/ticket.py)

Cách dùng trong graph (mỗi lượt khách nhắn):

    gate = ConfirmationGate(                                                 # tạo 1 lần
        PendingActionStore("data/pending_actions.db"), checkpointer=checkpointer
    )
    guard = IdentityGuard("data/identity_attempts.db")                       # tạo 1 lần
    service = ToolService(load_workspace(workspace_id), gate, guard)
    ctx = TurnContext(workspace_id, conversation_id, turn_id, customer_message, run_id)
    outcome = service.answer_pending(ctx)   # trước LLM: khách đang trả lời đề xuất ghi nào không
    tools = build_tools(ctx, service) + build_ticket_tools(ctx, default_ticket_service())

Sau khi LLM soạn câu trả lời: find_ungrounded_facts(reply, tool_outputs) chặn thông tin bịa.
"""

from tools.confirmation import (
    ConfirmationGate,
    PendingAction,
    PendingActionStore,
    PendingWrite,
    ReplyOutcome,
    TurnContext,
    classify_confirmation,
    confirmation_question,
)
from tools.grounding import find_ungrounded_facts
from tools.identity import IdentityGuard, VerificationAttempt
from tools.langchain_tools import (
    TICKET_TOOLS,
    UC03_TOOLS,
    build_ticket_tools,
    build_tools,
)
from tools.result import ToolResult
from tools.service import ToolService
from tools.ticket_service import (
    InvalidTransition,
    TicketService,
    default_ticket_service,
)
from tools.ticket_store import TicketStore, TicketStoreUnavailable
from tools.workspace import Workspace, WorkspaceUnavailable, load_workspace

__all__ = [
    "TICKET_TOOLS",
    "UC03_TOOLS",
    "ConfirmationGate",
    "IdentityGuard",
    "InvalidTransition",
    "PendingAction",
    "PendingActionStore",
    "PendingWrite",
    "ReplyOutcome",
    "TicketService",
    "TicketStore",
    "TicketStoreUnavailable",
    "ToolResult",
    "ToolService",
    "TurnContext",
    "VerificationAttempt",
    "Workspace",
    "WorkspaceUnavailable",
    "build_ticket_tools",
    "build_tools",
    "classify_confirmation",
    "confirmation_question",
    "default_ticket_service",
    "find_ungrounded_facts",
    "load_workspace",
]
