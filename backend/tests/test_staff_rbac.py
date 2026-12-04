"""P3-T14 Staff Inbox RBAC and reply/trace endpoints (BizCare §5.3, §6; de_tai_03 §5.c)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from api.v1.endpoints.staff_tickets import get_service
from main import app
from schemas.ticket import Actor, Category, HistoryEntry, Priority, Ticket, TicketStatus
from tools.ticket_service import TicketService
from tools.ticket_store import TicketStore

REAL_STAFF_AUTH = True


def login(client: TestClient, username: str, password: str = "password123") -> dict[str, str]:
    response = client.post(
        "/api/v1/auth/login",
        json={"username_or_email": username, "password": password},
    )
    assert response.status_code == 200, response.text
    token = response.json()["token"]
    return {"Authorization": f"Bearer {token}", "X-Workspace-ID": "moc-mien-florist"}


def test_staff_routes_require_bearer_token():
    client = TestClient(app)
    for path in ("/api/v1/staff/tickets", "/api/v1/staff/traces"):
        response = client.get(path, headers={"X-Workspace-ID": "moc-mien-florist"})
        assert response.status_code == 401, (path, response.text)


def test_customer_cannot_enter_staff_inbox():
    client = TestClient(app)
    headers = login(client, "customer_mocmien")
    response = client.get("/api/v1/staff/tickets", headers=headers)
    assert response.status_code == 403
    assert "staff" in response.json()["error"]["detail"].lower()


def test_staff_cannot_read_another_workspace():
    client = TestClient(app)
    headers = login(client, "staff_mocmien")
    headers["X-Workspace-ID"] = "iron-viet-fitness"
    response = client.get("/api/v1/staff/tickets", headers=headers)
    assert response.status_code == 403
    assert "workspace" in response.json()["error"]["detail"].lower()


def test_owner_can_read_staff_inbox():
    client = TestClient(app)
    headers = login(client, "owner_mocmien")
    response = client.get("/api/v1/staff/tickets", headers=headers)
    assert response.status_code == 200
    assert "counts" in response.json()


def test_staff_trace_endpoints_are_workspace_scoped():
    client = TestClient(app)
    headers = login(client, "staff_mocmien")
    response = client.get("/api/v1/staff/traces", headers=headers)
    assert response.status_code == 200
    assert response.json()["workspace_id"] == "moc-mien-florist"

    missing = client.get("/api/v1/staff/traces/run-does-not-exist", headers=headers)
    assert missing.status_code == 404


@pytest.fixture
def in_memory_service() -> TicketService:
    return TicketService(store=TicketStore(":memory:"))


@pytest.fixture
def client_with_ticket(in_memory_service: TicketService):
    now = datetime.now(UTC)
    ticket = Ticket(
        ticket_id="TK-RBAC-001",
        workspace_id="moc-mien-florist",
        customer_ref="0912345678",
        category=Category.ORDER_PROBLEM,
        priority=Priority.NORMAL,
        priority_reason="test",
        summary="Test ticket",
        details="Test details",
        status=TicketStatus.OPEN,
        conversation_id="conv-rbac-001",
        created_at=now,
        updated_at=now,
        history=[HistoryEntry(at=now, actor=Actor.AGENT, action="created")],
    )
    in_memory_service.store.save(ticket)
    app.dependency_overrides[get_service] = lambda: in_memory_service
    try:
        yield TestClient(app), ticket
    finally:
        app.dependency_overrides.pop(get_service, None)


def test_staff_reply_is_sent_and_closed_ticket_is_rejected(client_with_ticket):
    client, ticket = client_with_ticket
    headers = login(client, "staff_mocmien")

    response = client.post(
        f"/api/v1/staff/tickets/{ticket.ticket_id}/reply",
        headers=headers,
        json={"message": "Dạ em đã kiểm tra và sẽ gọi lại cho anh/chị ạ."},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ticket"]["ticket_id"] == ticket.ticket_id
    assert any(h["action"] == "replied" for h in body["ticket"]["history"])

    in_memory_ticket = client_with_ticket[0].app.dependency_overrides[get_service]().store.get(
        ticket.workspace_id, ticket.ticket_id
    )
    assert in_memory_ticket is not None
    in_memory_ticket.status = TicketStatus.CLOSED
    client_with_ticket[0].app.dependency_overrides[get_service]().store.save(in_memory_ticket)

    blocked = client.post(
        f"/api/v1/staff/tickets/{ticket.ticket_id}/reply",
        headers=headers,
        json={"message": "still there?"},
    )
    assert blocked.status_code == 400
    assert "INVALID_TRANSITION" in blocked.json()["error"]["detail"]
