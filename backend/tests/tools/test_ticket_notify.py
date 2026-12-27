"""Tests for TicketNotifier post-sender logging status, reason, and log levels."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from schemas.ticket import (
    Category,
    Channel,
    Notification,
    NotificationStatus,
    Priority,
    Ticket,
    TicketStatus,
)
from tools.ticket_notify import NO_CONVERSATION, OUTSIDE_24H_WINDOW, TicketNotifier
from tools.ticket_store import TicketStore


def _make_ticket(
    *,
    channel: Channel = Channel.MESSENGER,
    conversation_id: str | None = "messenger:psid-123",
    status: TicketStatus = TicketStatus.IN_PROGRESS,
) -> Ticket:
    now = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
    return Ticket(
        ticket_id="TK-1001",
        workspace_id="moc-mien-florist",
        conversation_id=conversation_id,
        channel=channel,
        category=Category.ORDER_PROBLEM,
        priority=Priority.NORMAL,
        priority_reason="normal complaint",
        status=status,
        summary="Khách hỏi tiến độ đơn hàng",
        details="Khách muốn kiểm tra trạng thái giao hàng",
        customer_ref="cust-123",
        created_at=now,
        updated_at=now,
    )


@pytest.mark.parametrize(
    ("outcome_status", "outcome_reason", "expected_level"),
    [
        (NotificationStatus.DELIVERED, None, logging.INFO),
        (NotificationStatus.SKIPPED, OUTSIDE_24H_WINDOW, logging.WARNING),
        (NotificationStatus.FAILED, "NETWORK_ERROR", logging.ERROR),
    ],
)
def test_ticket_notifier_logs_post_sender_status_reason_and_level(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    outcome_status: NotificationStatus,
    outcome_reason: str | None,
    expected_level: int,
) -> None:
    now = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
    store = TicketStore(tmp_path / "tickets.db")
    ticket = _make_ticket(channel=Channel.MESSENGER, conversation_id="messenger:psid-123")
    store.record_inbound(ticket.workspace_id, ticket.conversation_id or "", Channel.MESSENGER, now - timedelta(hours=1))

    def fake_sender(note: Notification, _last_inbound: datetime | None) -> Notification:
        return note.model_copy(update={"status": outcome_status, "reason": outcome_reason})

    notifier = TicketNotifier(
        store,
        clock=lambda: now,
        senders={Channel.MESSENGER: fake_sender},
    )

    with caplog.at_level(logging.INFO, logger="tools.ticket_notify"):
        caplog.clear()
        result = notifier.status_changed(ticket, TicketStatus.OPEN)

    assert result.status == outcome_status
    assert result.reason == outcome_reason
    assert len(caplog.records) == 1
    rec = caplog.records[0]
    assert rec.levelno == expected_level
    msg = rec.getMessage()
    assert f"customer notification {outcome_status}" in msg
    assert "customer notification pending" not in msg
    if outcome_reason:
        assert f"({outcome_reason})" in msg
    else:
        assert "(" not in msg


def test_ticket_notifier_logs_pre_sender_skip_at_warning_and_widget_pending_at_info(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    now = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
    store = TicketStore(tmp_path / "tickets_other.db")
    notifier = TicketNotifier(store, clock=lambda: now)

    no_conv_ticket = _make_ticket(channel=Channel.MESSENGER, conversation_id=None)
    widget_ticket = _make_ticket(channel=Channel.WIDGET, conversation_id="sess-widget-1")

    with caplog.at_level(logging.INFO, logger="tools.ticket_notify"):
        caplog.clear()
        skipped_note = notifier.status_changed(no_conv_ticket, TicketStatus.OPEN)
        pending_note = notifier.status_changed(widget_ticket, TicketStatus.OPEN)

    assert skipped_note.status == NotificationStatus.SKIPPED
    assert skipped_note.reason == NO_CONVERSATION
    assert pending_note.status == NotificationStatus.PENDING

    assert len(caplog.records) == 2
    assert caplog.records[0].levelno == logging.WARNING
    assert f"customer notification {NotificationStatus.SKIPPED}" in caplog.records[0].getMessage()
    assert f"({NO_CONVERSATION})" in caplog.records[0].getMessage()

    assert caplog.records[1].levelno == logging.INFO
    assert f"customer notification {NotificationStatus.PENDING}" in caplog.records[1].getMessage()
