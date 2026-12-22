"""Staff Inbox returns unmasked customer contact info to authenticated staff while LLM views stay masked."""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi.testclient import TestClient

from api.v1.endpoints.staff_tickets import get_service
from main import app
from schemas.ticket import Actor, Category, Channel, HistoryEntry, Priority, Ticket, TicketStatus
from tools.ticket_service import TicketService, ticket_view
from tools.ticket_store import TicketStore
from utils.text import mask_phones

WS = "moc-mien-florist"


def test_staff_inbox_exposes_unmasked_contact_while_llm_view_stays_masked():
    store = TicketStore(":memory:")
    service = TicketService(store, mask=mask_phones)
    now = datetime(2026, 12, 22, 7, 0, tzinfo=UTC)
    ticket = Ticket(
        ticket_id="TK-CONTACT-1",
        workspace_id=WS,
        category=Category.ORDER_PROBLEM,
        priority=Priority.HIGH,
        priority_reason="Khách cần gọi lại xử lý đơn hoa bị dập.",
        summary="Đơn MM10004 hoa bị dập, khách yêu cầu gọi lại.",
        details="Hoa giao bị dập nhiều bông.",
        related_order_or_booking="MM10004",
        customer_ref="0912345678",
        verified_customer_info={"customer_phone": "0912 xxx 678"},
        entities={"email": "khang@example.com", "customer_name": "Trần Minh Khang"},
        status=TicketStatus.OPEN,
        channel=Channel.WIDGET,
        created_at=now,
        updated_at=now,
        history=[HistoryEntry(at=now, actor=Actor.AGENT, action="created")],
    )
    store.save(ticket)

    # LLM-facing view MUST still mask the phone number
    llm_view = ticket_view(ticket, full=True)
    assert llm_view["customer_phone"] == "0912 xxx 678"
    assert "customer_ref" not in llm_view

    # Authenticated Staff Inbox receives real unmasked contact info
    app.dependency_overrides[get_service] = lambda: service
    try:
        client = TestClient(app)
        headers = {"X-Workspace-ID": WS}

        list_res = client.get("/api/v1/staff/tickets", headers=headers)
        assert list_res.status_code == 200
        item = list_res.json()["tickets"][0]
        assert item["customer_phone"] == "0912345678"
        assert item["customer_ref"] == "0912345678"

        detail_res = client.get("/api/v1/staff/tickets/TK-CONTACT-1", headers=headers)
        assert detail_res.status_code == 200
        detail = detail_res.json()["ticket"]
        assert detail["customer_phone"] == "0912345678"
        assert detail["customer_ref"] == "0912345678"
        assert detail["verified_customer_info"]["customer_phone"] == "0912345678"
        assert detail["verified_customer_info"]["customer_email"] == "khang@example.com"
        assert detail["verified_customer_info"]["customer_name"] == "Trần Minh Khang"
    finally:
        app.dependency_overrides.pop(get_service, None)
