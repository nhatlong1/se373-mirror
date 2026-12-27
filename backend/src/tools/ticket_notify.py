"""Tell the customer when staff changes their ticket's status (de_tai_03 UC-04, BizCare §4.1 node 6).

    staff_update() changes the status -> TicketNotifier.status_changed() -> one Notification row:
        widget     -> pending in the outbox; the widget fetches it (GET /chat/notifications)
        messenger  -> only within 24 hours of the customer's last message, otherwise skipped
                      with reason OUTSIDE_24H_WINDOW (Meta rule, de_tai_03 §1.5: no proactive messages);
                      the channel sender (services/messenger.py, P3-T12) sends it right away and checks
                      the window again just before the Send API call -> delivered | skipped | failed
        no conversation known -> skipped (NO_CONVERSATION): staff contact the customer by phone

The text is written by code from fixed Vietnamese phrases, so it can never promise money, a refund
or a deadline (BizCare §6), and it never repeats staff notes, which may be internal.
"""

from __future__ import annotations

import logging
import secrets
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta

from schemas.ticket import (
    Channel,
    Notification,
    NotificationStatus,
    Ticket,
    TicketStatus,
)
from services.sse_events import get_sse_event_hub
from tools.ticket_store import TicketStore

logger = logging.getLogger(__name__)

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
    about = f" (liên quan {ticket.related_order_or_booking})" if ticket.related_order_or_booking else ""
    return (
        f"Dạ, em xin cập nhật yêu cầu hỗ trợ {ticket.ticket_id}{about} của anh/chị: "
        f"yêu cầu {STATUS_VI[ticket.status]} ạ."
    )


def messenger_window_open(last_inbound: datetime | None, now: datetime) -> bool:
    return last_inbound is not None and now - last_inbound < MESSENGER_WINDOW


# Pushes a pending notification out on its channel and returns it with the outcome
# (delivered / skipped / failed). Gets the time of the customer's last message for the window check.
ChannelSender = Callable[[Notification, datetime | None], Notification]


class TicketNotifier:
    def __init__(
        self,
        store: TicketStore,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        senders: Mapping[Channel, ChannelSender] | None = None,
    ) -> None:
        self.store = store
        self._clock = clock
        # Channels that push (Messenger). The widget has none: it fetches its outbox (fetch_pending).
        self.senders = dict(senders or {})

    def status_changed(self, ticket: Ticket, from_status: TicketStatus) -> Notification:
        return self._queue(
            ticket,
            notification_text(ticket),
            from_status=from_status,
            to_status=ticket.status,
        )

    def reply(self, ticket: Ticket, text: str) -> Notification:
        """A free-text reply written by staff (not a status change), delivered like any ticket update."""
        return self._queue(ticket, text, from_status=None, to_status=None)

    def _queue(
        self,
        ticket: Ticket,
        text: str,
        *,
        from_status: TicketStatus | None,
        to_status: TicketStatus | None,
    ) -> Notification:
        now = self._clock()
        status, reason = NotificationStatus.PENDING, None
        last_inbound = (
            self.store.last_inbound(ticket.workspace_id, ticket.conversation_id)
            if ticket.conversation_id and ticket.channel == Channel.MESSENGER
            else None
        )
        if not ticket.conversation_id:
            status, reason = NotificationStatus.SKIPPED, NO_CONVERSATION
        elif ticket.channel == Channel.MESSENGER and not messenger_window_open(last_inbound, now):
            status, reason = NotificationStatus.SKIPPED, OUTSIDE_24H_WINDOW
        note = Notification(
            notification_id=f"NT{secrets.token_hex(6)}",
            workspace_id=ticket.workspace_id,
            ticket_id=ticket.ticket_id,
            conversation_id=ticket.conversation_id,
            channel=ticket.channel,
            status=status,
            text=text,
            reason=reason,
            from_status=from_status,
            to_status=to_status,
            created_at=now,
        )
        sender = self.senders.get(note.channel)
        if sender is not None and note.status == NotificationStatus.PENDING:
            note = sender(note, last_inbound)
        self.store.save_notification(note)
        if note.channel == Channel.WIDGET and note.status == NotificationStatus.PENDING and note.conversation_id:
            get_sse_event_hub().publish_chat_event(
                note.workspace_id,
                note.conversation_id,
                "notification",
                {
                    "type": "notification",
                    "notification_id": note.notification_id,
                    "ticket_id": note.ticket_id,
                    "text": note.text,
                    "created_at": note.created_at.isoformat(),
                },
            )
        if note.status == NotificationStatus.FAILED:
            log_level = logging.ERROR
        elif note.status == NotificationStatus.SKIPPED:
            log_level = logging.WARNING
        else:
            log_level = logging.INFO
        logger.log(
            log_level,
            "Ticket %s %s -> %s: customer notification %s via %s%s",
            ticket.ticket_id,
            from_status,
            to_status,
            note.status,
            ticket.channel,
            f" ({note.reason})" if note.reason else "",
        )
        return note

    def fetch_pending(self, workspace_id: str, conversation_id: str) -> list[Notification]:
        """The widget asks for its conversation's updates: each one is handed out once."""
        now = self._clock()
        pending = self.store.notifications(
            workspace_id,
            conversation_id=conversation_id,
            status=NotificationStatus.PENDING,
        )
        delivered = []
        for note in pending:
            if note.channel != Channel.WIDGET:  # Messenger updates go through its own sender
                continue
            note = note.model_copy(update={"status": NotificationStatus.DELIVERED, "delivered_at": now})
            self.store.save_notification(note)
            delivered.append(note)
        return delivered

    def mark_delivered(self, workspace_id: str, conversation_id: str, notification_id: str) -> None:
        """Mark a single widget notification as delivered after pushing over SSE."""
        self.mark_delivered_batch(workspace_id, [(conversation_id, notification_id)])

    def mark_delivered_batch(self, workspace_id: str, items: list[tuple[str, str]]) -> int:
        """Mark multiple widget (conversation_id, notification_id) notifications delivered in one transaction."""
        if not items:
            return 0
        return self.store.mark_notifications_delivered(workspace_id, items, self._clock())
