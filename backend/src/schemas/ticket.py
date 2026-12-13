"""UC-04 ticket schema (de_tai_03 UC-04, BizCare §3.6.a).

Tickets belong to BizCare (the staff inbox, BizCare §5.3), not to a business API, so every
workspace shares the same Category / Priority vocabulary below. The *_HINTS texts are copied
into the ticket tool descriptions for the LLM and listed again in skills/ticket-triage/.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class Category(StrEnum):
    ORDER_PROBLEM = "order_problem"
    SERVICE_PROBLEM = "service_problem"
    HEALTH_SAFETY = "health_safety"
    BILLING = "billing"
    REFUND_RETURN = "refund_return"
    BOOKING_CHANGE = "booking_change"
    ACCOUNT_DATA = "account_data"
    OTHER = "other"


CATEGORY_HINTS = {
    Category.ORDER_PROBLEM: (
        "problem with an order or product: wrong color/model, missing, damaged, wilted, late, not delivered"
    ),
    Category.SERVICE_PROBLEM: (
        "problem with a service: session/consultation quality, staff attitude, a trainer or staff not showing "
        "up, dirty or broken facilities"
    ),
    Category.HEALTH_SAFETY: (
        "health or safety: allergy, skin reaction after a treatment, injury, accident on site, harassment or "
        "being filmed without consent"
    ),
    Category.BILLING: "payment, wrong or double charge (also auto-renewal), invoice request (VAT / company invoice)",
    Category.REFUND_RETURN: (
        "money back, a return or compensation is what the customer mainly wants (staff must approve)"
    ),
    Category.BOOKING_CHANGE: (
        "booking work the assistant cannot do itself: staff must book/move/cancel, booking system down"
    ),
    Category.ACCOUNT_DATA: "account, membership card locked or not working, edit/delete personal data",
    Category.OTHER: "none of the above",
}
# Same order as skills/ticket-triage/references/triage-taxonomy.md (tie-break).
CATEGORY_TIE_BREAK = (
    "If several fit: health_safety first; then refund_return only when money back or compensation is what the "
    "customer mainly wants (not when a redelivery, exchange or fix would do); otherwise what actually happened."
)


class Priority(StrEnum):
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    URGENT = "urgent"


PRIORITY_HINTS = {
    Priority.URGENT: (
        "the customer's health or safety is affected: any allergy, skin or body reaction, injury, harassment or "
        "danger linked to the business's product, service or premises, even if it sounds mild; or their event "
        "in the next few hours is ruined"
    ),
    Priority.HIGH: (
        "money taken wrongly (double or disputed charge, paid but not delivered, refund short), repeated "
        "complaint, very upset or threatens to post publicly, event in the next 1-2 days is affected"
    ),
    Priority.NORMAL: (
        "ordinary complaint or request that is not time-critical: a wrong, damaged or wilted item, rude staff, "
        "a missed session, broken facilities, a booking change. Having paid for the order does not by itself "
        "make it high"
    ),
    Priority.LOW: "information request, small feedback the customer says is fine, nothing is harmed if handled later",
}
PRIORITY_RANK = {
    Priority.LOW: 0,
    Priority.NORMAL: 1,
    Priority.HIGH: 2,
    Priority.URGENT: 3,
}


class TicketStatus(StrEnum):
    OPEN = "open"
    IN_PROGRESS = "in_progress"
    WAITING_CUSTOMER = "waiting_customer"
    RESOLVED = "resolved"
    CLOSED = "closed"


STATUS_LABELS = {
    TicketStatus.OPEN: "received, waiting for staff",
    TicketStatus.IN_PROGRESS: "staff is working on it",
    TicketStatus.WAITING_CUSTOMER: "waiting for more information from the customer",
    TicketStatus.RESOLVED: "resolved by staff",
    TicketStatus.CLOSED: "closed",
}


class Channel(StrEnum):
    """Where the customer talks to the assistant; decides how staff updates can reach them."""

    WIDGET = "widget"
    MESSENGER = "messenger"


# A Messenger conversation id is this prefix + the customer's page-scoped id (PSID). Only the webhook
# creates such ids; the widget endpoints refuse them (services/messenger.py, api/v1/endpoints/chat.py).
MESSENGER_SESSION_PREFIX = "messenger-"


def conversation_channel(conversation_id: str | None) -> Channel:
    """The channel a conversation runs on, read from its id."""
    if conversation_id and conversation_id.startswith(MESSENGER_SESSION_PREFIX):
        return Channel.MESSENGER
    return Channel.WIDGET


class Actor(StrEnum):
    """Who performs an action. Agent tools always act as AGENT (set by code, never by the LLM)."""

    AGENT = "agent"
    STAFF = "staff"


class HistoryEntry(BaseModel):
    at: datetime
    actor: Actor
    action: str  # created | customer_follow_up | note | status_changed
    note: str | None = None
    from_status: TicketStatus | None = None
    to_status: TicketStatus | None = None


class TicketDraft(BaseModel):
    """The part of a ticket the LLM writes (create_ticket arguments, no id / status yet)."""

    category: Category
    priority: Priority
    priority_reason: str
    summary: str
    details: str
    related_order_or_booking: str | None = None


class Ticket(TicketDraft):
    ticket_id: str
    workspace_id: str
    customer_ref: str = Field(description="Normalized customer phone (10 digits); always masked in tool output")
    status: TicketStatus = TicketStatus.OPEN
    created_at: datetime
    updated_at: datetime
    history: list[HistoryEntry] = Field(default_factory=list)
    conversation_id: str | None = None
    run_id: str | None = None
    verified_customer_info: dict[str, Any] = Field(default_factory=dict)
    # Set by code, never by the LLM: what UC-01 extracted from the chat (order / booking code, product,
    # size, date_time, branch, email...; the phone is customer_ref), and the channel to notify on.
    entities: dict[str, str] = Field(default_factory=dict)
    channel: Channel = Channel.WIDGET


class BlockedTransition(BaseModel):
    """One attempt to make an invalid status change: blocked, ticket unchanged, this record kept."""

    at: datetime
    workspace_id: str
    ticket_id: str
    actor: Actor
    from_status: TicketStatus
    to_status: TicketStatus
    reason: str
    conversation_id: str | None = None
    run_id: str | None = None


class NotificationStatus(StrEnum):
    PENDING = "pending"  # waiting in the outbox for the customer's channel to pick it up
    DELIVERED = "delivered"  # the channel took it (widget fetched / Meta accepted)
    SKIPPED = "skipped"  # not allowed on this channel (e.g. Messenger outside the 24h window)
    FAILED = "failed"  # allowed, but the channel refused it (e.g. Send API error)


class Notification(BaseModel):
    """A message to the customer about their ticket, written by code (never by the LLM)."""

    notification_id: str
    workspace_id: str
    ticket_id: str
    conversation_id: str | None = None
    channel: Channel
    status: NotificationStatus
    text: str
    reason: str | None = None  # why it was skipped
    from_status: TicketStatus | None = None
    to_status: TicketStatus | None = None
    created_at: datetime
    delivered_at: datetime | None = None
