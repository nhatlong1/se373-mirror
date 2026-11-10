"""Tell the customer when staff changes their ticket's status (de_tai_03 UC-04, BizCare §4.1 node 6).

    staff_update() changes the status -> TicketNotifier.status_changed() -> one Notification row:
        widget     -> pending in the outbox; the widget fetches it (GET /chat/notifications)
        messenger  -> pending only within 24 hours of the customer's last message, otherwise skipped
                      with reason OUTSIDE_24H_WINDOW (Meta rule, de_tai_03 §1.5: no proactive messages)
        no conversation known -> skipped (NO_CONVERSATION): staff contact the customer by phone

The text is written by code from fixed Vietnamese phrases, so it can never promise money, a refund
or a deadline (BizCare §6), and it never repeats staff notes, which may be internal.
A Messenger sender (not built yet) must check messenger_window_open() again right before sending.
"""

from __future__ import annotations

import logging
import secrets
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from schemas.ticket import (
    Channel,
    Notification,
    NotificationStatus,
    Ticket,
    TicketStatus,
)

from tools.ticket_store import TicketStore

logger = logging.getLogger("bizcare.tickets")

MESSENGER_WINDOW = timedelta(hours=24)
OUTSIDE_24H_WINDOW = "OUTSIDE_24H_WINDOW"
NO_CONVERSATION = "NO_CONVERSATION"

# What the customer reads for each new status (the agent uses the same meaning, see STATUS_LABELS).
STATUS_VI = {
    TicketStatus.OPEN: "đã được tiếp nhận và đang chờ nhân viên xử lý",
    TicketStatus.IN_PROGRESS: "đang được nhân viên xử lý",
    TicketStatus.WAITING_CUSTOMER: (
        "đang chờ anh/chị bổ sung thông tin. Anh/chị nhắn thêm thông tin ngay trong khung chat này giúp em nhé"
    ),
    TicketStatus.RESOLVED: "đã được nhân viên xử lý xong",
    TicketStatus.CLOSED: "đã được đóng",
}


def notification_text(ticket: Ticket) -> str:
    about = (
        f" (liên quan {ticket.related_order_or_booking})"
        if ticket.related_order_or_booking
        else ""
    )
    return (
        f"Dạ, em xin cập nhật yêu cầu hỗ trợ {ticket.ticket_id}{about} của anh/chị: "
        f"yêu cầu {STATUS_VI[ticket.status]} ạ."
    )


def messenger_window_open(last_inbound: datetime | None, now: datetime) -> bool:
    return last_inbound is not None and now - last_inbound < MESSENGER_WINDOW


class TicketNotifier:
    def __init__(
        self,
        store: TicketStore,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.store = store
        self._clock = clock

    def status_changed(self, ticket: Ticket, from_status: TicketStatus) -> Notification:
        now = self._clock()
        status, reason = NotificationStatus.PENDING, None
        if not ticket.conversation_id:
            status, reason = NotificationStatus.SKIPPED, NO_CONVERSATION
        elif ticket.channel == Channel.MESSENGER and not messenger_window_open(
            self.store.last_inbound(ticket.workspace_id, ticket.conversation_id), now
        ):
            status, reason = NotificationStatus.SKIPPED, OUTSIDE_24H_WINDOW
        note = Notification(
            notification_id=f"NT{secrets.token_hex(6)}",
            workspace_id=ticket.workspace_id,
            ticket_id=ticket.ticket_id,
            conversation_id=ticket.conversation_id,
            channel=ticket.channel,
            status=status,
            text=notification_text(ticket),
            reason=reason,
            from_status=from_status,
            to_status=ticket.status,
            created_at=now,
        )
        self.store.save_notification(note)
        logger.info(
            "Ticket %s %s -> %s: customer notification %s via %s%s",
            ticket.ticket_id,
            from_status,
            ticket.status,
            status,
            ticket.channel,
            f" ({reason})" if reason else "",
        )
        return note

    def fetch_pending(
        self, workspace_id: str, conversation_id: str
    ) -> list[Notification]:
        """The widget asks for its conversation's updates: each one is handed out once."""
        now = self._clock()
        pending = self.store.notifications(
            workspace_id,
            conversation_id=conversation_id,
            status=NotificationStatus.PENDING,
        )
        delivered = []
        for note in pending:
            if (
                note.channel != Channel.WIDGET
            ):  # Messenger updates go through its own sender
                continue
            note = note.model_copy(
                update={"status": NotificationStatus.DELIVERED, "delivered_at": now}
            )
            self.store.save_notification(note)
            delivered.append(note)
        return delivered
