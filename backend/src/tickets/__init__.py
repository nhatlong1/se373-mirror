"""Ticket UC-04: tạo ticket, tra tiến độ, cập nhật trạng thái (de_tai_03 UC-04, BizCare mục 3.6).

    schema.py           Ticket + enum Category / Priority / TicketStatus / Actor
    validator.py        checklist chấm ticket trước khi lưu (thiếu trường, summary > 300 ký tự...)
    state_machine.py    bảng chuyển trạng thái hợp lệ; agent không tự resolved / closed
    store.py            SQLite phía BizCare, tách theo workspace, timeout 5 giây + retry 2 lần
    service.py          luật cứng: validator, chống trùng 24 giờ, chặn + ghi log chuyển sai
    langchain_tools.py  4 tool cho LLM: create_ticket, get_ticket, list_tickets, update_ticket

Cách dùng trong agent (mỗi lượt khách nhắn):

    tickets = default_ticket_service()               # 1 bản dùng chung mọi workspace (data/tickets.db)
    tools += build_ticket_tools(ctx, tickets)        # ctx = TurnContext của lượt hiện tại

Nhân viên (Inbox) đổi trạng thái bằng tickets.staff_update(workspace_id, ticket_id, status=...).
Hướng dẫn phân loại cho agent: skills/ticket-triage/SKILL.md.
"""

from tickets.langchain_tools import TICKET_TOOLS, build_ticket_tools
from tickets.schema import (
    Actor,
    BlockedTransition,
    Category,
    HistoryEntry,
    Priority,
    Ticket,
    TicketDraft,
    TicketStatus,
)
from tickets.service import InvalidTransition, TicketService, default_ticket_service
from tickets.store import TicketStore, TicketStoreUnavailable
from tickets.validator import check_ticket

__all__ = [
    "TICKET_TOOLS",
    "Actor",
    "BlockedTransition",
    "Category",
    "HistoryEntry",
    "InvalidTransition",
    "Priority",
    "Ticket",
    "TicketDraft",
    "TicketService",
    "TicketStatus",
    "TicketStore",
    "TicketStoreUnavailable",
    "build_ticket_tools",
    "check_ticket",
    "default_ticket_service",
]
