"""TicketService: vòng đời ticket UC-04. Mọi luật cứng nằm ở đây, LLM không lách được.

    create_ticket()  validator (validator.py) -> chống trùng 24 giờ -> tạo mới hoặc cập nhật ticket cũ
    get_ticket()     mã ticket + SĐT phải khớp, không khớp thì không tiết lộ gì
    list_tickets()   ticket của khách (theo SĐT), lọc theo trạng thái / mã đơn
    update_ticket()  agent thêm thông tin khách bổ sung; đổi trạng thái phải qua state_machine.py
    staff_update()   nhân viên đổi trạng thái (Inbox, BizCare mục 5.3)

Mọi lần chuyển trạng thái bị chặn: ticket giữ nguyên, ghi log (logger "bizcare.tickets"), lưu
vào bảng blocked_transitions, và kết quả tool (error_code=INVALID_TRANSITION) nằm trong trace.

Chống trùng (BizCare mục 3.6.a): cùng workspace + cùng SĐT + ticket chưa closed + tạo cách đây
dưới 24 giờ + cùng vấn đề (cùng mã đơn / lịch; nếu một bên không có mã thì cùng category)
-> cập nhật ticket cũ, trả lại mã cũ, không tạo ticket mới.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from functools import cache, wraps

from tickets.schema import (
    PRIORITY_RANK,
    STATUS_LABELS,
    Actor,
    BlockedTransition,
    HistoryEntry,
    Ticket,
    TicketDraft,
    TicketStatus,
)
from tickets.state_machine import STAFF_ONLY, blocked_reason
from tickets.store import TicketStore, TicketStoreUnavailable
from tickets.validator import check_ticket
from tools.confirmation import TurnContext
from tools.result import ToolResult, tool_result
from utils.pii_mask import mask_text
from utils.text import mask_phone

logger = logging.getLogger("bizcare.tickets")

DUPLICATE_WINDOW = timedelta(hours=24)
LIST_LIMIT = 10
# Câu cố định khi không khớp: không lộ mã ticket có tồn tại hay không.
NOT_FOUND = "Không tìm thấy ticket nào khớp mã ticket và số điện thoại này."
STORE_DOWN_NEXT_STEP = (
    "Xin lỗi khách vì hệ thống ghi nhận yêu cầu đang lỗi. Không bịa mã ticket hay trạng thái; "
    "đề nghị khách thử lại sau ít phút hoặc chuyển nhân viên hỗ trợ."
)


class InvalidTransition(Exception):
    """Nhân viên chuyển trạng thái không hợp lệ (đã bị chặn và ghi log)."""


def utc_now() -> datetime:
    return datetime.now(UTC)


def same_issue(old: TicketDraft, new: TicketDraft) -> bool:
    if old.related_order_or_booking and new.related_order_or_booking:
        return old.related_order_or_booking == new.related_order_or_booking
    return old.category == new.category


def ticket_view(ticket: Ticket, *, full: bool = False) -> dict:
    """Phần ticket LLM được thấy: SĐT luôn che; danh sách thì bỏ details / history cho gọn."""
    hidden = {"customer_ref"} if full else {"customer_ref", "details", "history"}
    data = ticket.model_dump(mode="json", exclude=hidden, exclude_none=True)
    data["customer_phone"] = mask_phone(ticket.customer_ref)
    data["status_label"] = STATUS_LABELS[ticket.status]
    return data


def _store_errors(method: Callable[..., ToolResult]) -> Callable[..., ToolResult]:
    """DB vẫn lỗi sau khi đã retry -> api_unavailable, không để lỗi thô tới LLM."""

    @wraps(method)
    def run(*args, **kwargs) -> ToolResult:
        try:
            return method(*args, **kwargs)
        except TicketStoreUnavailable as err:
            logger.error("Ticket store không dùng được: %s", err)
            return ToolResult(
                status="api_unavailable",
                message="Hệ thống ghi nhận ticket đang lỗi, chưa thực hiện được.",
                error_code="TICKET_STORE_UNAVAILABLE",
                next_step=STORE_DOWN_NEXT_STEP,
            )

    return run


class TicketService:
    def __init__(
        self,
        store: TicketStore,
        *,
        clock: Callable[[], datetime] = utc_now,
        mask: Callable[[str], str] = mask_text,
    ) -> None:
        self.store = store
        self._clock = clock
        self._mask = mask  # che PII trong chữ tự do trước khi lưu

    # ------------------------------------------------------------------ tool của agent
    @_store_errors
    def create_ticket(
        self, ctx: TurnContext, phone: str, draft: TicketDraft
    ) -> ToolResult:
        problems = check_ticket(draft)
        if problems:
            return tool_result(
                "invalid_args",
                "Ticket chưa hợp lệ nên CHƯA được tạo. " + " ".join(problems),
                error_code="TICKET_INVALID",
            )
        now = self._clock()
        draft = draft.model_copy(update={"details": self._mask(draft.details)})
        old = self._find_duplicate(ctx.workspace_id, phone, draft, now)
        if old:
            ticket = self._follow_up(old, draft, now)
            self.store.save(ticket)
            return tool_result(
                "done",
                f"Khách đã báo cùng vấn đề này trong ticket {ticket.ticket_id} (tạo chưa tới 24 giờ) nên KHÔNG "
                f"tạo ticket mới; đã cập nhật thông tin mới vào ticket {ticket.ticket_id}. Báo khách đúng mã này.",
                data={"ticket": ticket_view(ticket), "deduplicated": True},
            )
        ticket = Ticket(
            **draft.model_dump(),
            ticket_id=self.store.new_ticket_id(),
            workspace_id=ctx.workspace_id,
            customer_ref=phone,
            created_at=now,
            updated_at=now,
            history=[HistoryEntry(at=now, actor=Actor.AGENT, action="created")],
        )
        self.store.save(ticket)
        logger.info(
            "Tạo ticket %s (%s) run=%s", ticket.ticket_id, ctx.workspace_id, ctx.run_id
        )
        return tool_result(
            "done",
            f"Đã tạo ticket {ticket.ticket_id} ({ticket.category}, priority {ticket.priority}). Báo khách mã "
            "ticket; nhân viên sẽ xử lý, không hứa kết quả hay thời gian cụ thể.",
            data={"ticket": ticket_view(ticket), "deduplicated": False},
        )

    @_store_errors
    def get_ticket(self, ctx: TurnContext, ticket_id: str, phone: str) -> ToolResult:
        ticket = self._customer_ticket(ctx.workspace_id, ticket_id, phone)
        if ticket is None:
            return tool_result("not_found", NOT_FOUND)
        return tool_result(
            "ok",
            f"Ticket {ticket.ticket_id}: trạng thái hiện tại là {ticket.status} ({STATUS_LABELS[ticket.status]}).",
            data={"ticket": ticket_view(ticket, full=True)},
        )

    @_store_errors
    def list_tickets(
        self,
        ctx: TurnContext,
        phone: str,
        status: TicketStatus | None = None,
        related_order_or_booking: str | None = None,
    ) -> ToolResult:
        tickets = [
            t
            for t in self.store.list_for_customer(ctx.workspace_id, phone)
            if (status is None or t.status == status)
            and (
                related_order_or_booking is None
                or t.related_order_or_booking == related_order_or_booking
            )
        ]
        if not tickets:
            return tool_result(
                "ok", "Số điện thoại này chưa có ticket nào khớp.", data={"tickets": []}
            )
        return tool_result(
            "ok",
            f"Có {len(tickets)} ticket (mới nhất trước). Chọn ticket khớp điều khách hỏi; nhiều ticket cùng khớp "
            "thì báo tất cả, không rõ khách hỏi ticket nào thì hỏi lại khách.",
            data={"tickets": [ticket_view(t) for t in tickets[:LIST_LIMIT]]},
        )

    @_store_errors
    def update_ticket(
        self,
        ctx: TurnContext,
        ticket_id: str,
        phone: str,
        note: str | None = None,
        status: TicketStatus | None = None,
    ) -> ToolResult:
        ticket = self._customer_ticket(ctx.workspace_id, ticket_id, phone)
        if ticket is None:
            return tool_result("not_found", NOT_FOUND)
        if not (note and note.strip()) and status is None:
            return tool_result(
                "invalid_args", "Cần note (thông tin khách bổ sung) hoặc status."
            )
        if status is not None:
            reason = self._transition_problem(ticket, status, Actor.AGENT)
            if reason:
                self._log_blocked(ticket, status, Actor.AGENT, reason, ctx)
                return tool_result(
                    "not_allowed",
                    f"{reason} Ticket {ticket.ticket_id} giữ nguyên trạng thái '{ticket.status}'. Không nói với "
                    "khách là đã đổi trạng thái; nhân viên sẽ xử lý.",
                    error_code="INVALID_TRANSITION",
                    data={"ticket_id": ticket.ticket_id, "status": ticket.status},
                )
        now = self._clock()
        ticket = ticket.model_copy(deep=True)
        if note and note.strip():
            self._add_note(ticket, note, Actor.AGENT, now)
        if status is not None and status != ticket.status:
            self._set_status(ticket, status, Actor.AGENT, now)
        self.store.save(ticket)
        return tool_result(
            "done",
            f"Đã cập nhật ticket {ticket.ticket_id}, trạng thái hiện tại: {ticket.status}.",
            data={"ticket": ticket_view(ticket)},
        )

    # ------------------------------------------------------------------ nhân viên (Inbox)
    def staff_update(
        self,
        workspace_id: str,
        ticket_id: str,
        *,
        status: TicketStatus | None = None,
        note: str | None = None,
    ) -> Ticket:
        ticket = self.store.get(workspace_id, ticket_id)
        if ticket is None:
            raise KeyError(ticket_id)
        if status is not None:
            reason = self._transition_problem(ticket, status, Actor.STAFF)
            if reason:
                self._log_blocked(ticket, status, Actor.STAFF, reason)
                raise InvalidTransition(reason)
        now = self._clock()
        ticket = ticket.model_copy(deep=True)
        if note and note.strip():
            self._add_note(ticket, note, Actor.STAFF, now)
        if status is not None and status != ticket.status:
            self._set_status(ticket, status, Actor.STAFF, now)
        self.store.save(ticket)
        return ticket

    # ------------------------------------------------------------------ nội bộ
    def _customer_ticket(
        self, workspace_id: str, ticket_id: str, phone: str
    ) -> Ticket | None:
        ticket = self.store.get(workspace_id, ticket_id)
        return ticket if ticket and ticket.customer_ref == phone else None

    def _find_duplicate(
        self, workspace_id: str, phone: str, draft: TicketDraft, now: datetime
    ) -> Ticket | None:
        for ticket in self.store.list_for_customer(
            workspace_id, phone
        ):  # mới nhất trước
            if (
                ticket.status != TicketStatus.CLOSED
                and now - ticket.created_at < DUPLICATE_WINDOW
                and same_issue(ticket, draft)
            ):
                return ticket
        return None

    def _follow_up(self, old: Ticket, draft: TicketDraft, now: datetime) -> Ticket:
        """Khách báo lại cùng vấn đề: gộp vào ticket cũ thay vì tạo ticket mới."""
        ticket = old.model_copy(deep=True)
        ticket.details = f"{ticket.details}\n[Khách nhắn lại] {draft.details}"
        ticket.history.append(
            HistoryEntry(
                at=now,
                actor=Actor.AGENT,
                action="customer_follow_up",
                note=draft.summary,
            )
        )
        if (
            PRIORITY_RANK[draft.priority] > PRIORITY_RANK[ticket.priority]
        ):  # chỉ nâng, không hạ
            ticket.priority, ticket.priority_reason = (
                draft.priority,
                draft.priority_reason,
            )
        if not ticket.related_order_or_booking:
            ticket.related_order_or_booking = draft.related_order_or_booking
        if (
            ticket.status == TicketStatus.WAITING_CUSTOMER
        ):  # khách đã phản hồi: bước agent được làm
            self._set_status(ticket, TicketStatus.IN_PROGRESS, Actor.AGENT, now)
        ticket.updated_at = now
        return ticket

    def _add_note(self, ticket: Ticket, note: str, actor: Actor, now: datetime) -> None:
        note = self._mask(note.strip())
        if actor == Actor.AGENT:
            ticket.details = f"{ticket.details}\n[Khách bổ sung] {note}"
        ticket.history.append(
            HistoryEntry(at=now, actor=actor, action="note", note=note)
        )
        ticket.updated_at = now

    @staticmethod
    def _set_status(
        ticket: Ticket, status: TicketStatus, actor: Actor, now: datetime
    ) -> None:
        ticket.history.append(
            HistoryEntry(
                at=now,
                actor=actor,
                action="status_changed",
                from_status=ticket.status,
                to_status=status,
            )
        )
        ticket.status = status
        ticket.updated_at = now

    @staticmethod
    def _transition_problem(
        ticket: Ticket, target: TicketStatus, actor: Actor
    ) -> str | None:
        if target == ticket.status and not (
            actor == Actor.AGENT and target in STAFF_ONLY
        ):
            return None  # giữ nguyên trạng thái: không phải một lần chuyển
        return blocked_reason(ticket.status, target, actor)

    def _log_blocked(
        self,
        ticket: Ticket,
        target: TicketStatus,
        actor: Actor,
        reason: str,
        ctx: TurnContext | None = None,
    ) -> None:
        record = BlockedTransition(
            at=self._clock(),
            workspace_id=ticket.workspace_id,
            ticket_id=ticket.ticket_id,
            actor=actor,
            from_status=ticket.status,
            to_status=target,
            reason=reason,
            conversation_id=ctx.conversation_id if ctx else None,
            run_id=ctx.run_id if ctx else None,
        )
        logger.warning(
            "Chặn chuyển trạng thái ticket %s: %s -> %s (actor=%s, run=%s): %s",
            ticket.ticket_id,
            ticket.status,
            target,
            actor,
            record.run_id,
            reason,
        )
        self.store.log_blocked(record)


@cache
def default_ticket_service() -> TicketService:
    """Một TicketService dùng chung cả server (agent được tạo lại mỗi tin nhắn, DB thì không)."""
    return TicketService(TicketStore())
