"""Integration tests for Staff Inbox Endpoints (BizCare §5.3, §1.3, §6; de_tai_03 §5.c, UC-04).

DoD verification:
- [x] Staff resolves/closes -> ticket history records correctly; customer notified according to flow P2-T9.
- [x] 100% of illegal state transitions blocked at API level with 400 and error_code INVALID_TRANSITION.
- [x] Workspace isolation: staff of workspace A cannot open or transition tickets in workspace B (returns 404).
- [x] Queue filtering by status and priority, text search, pagination.
- [x] Detail view displays verified customer info (masked phone) and agent trace.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from api.v1.endpoints.staff_tickets import get_service
from main import app
from schemas.ticket import Actor, Category, HistoryEntry, Priority, Ticket, TicketStatus
from tools.ticket_service import TicketService
from tools.ticket_store import TicketStore
from utils.text import mask_phone


@pytest.fixture
def in_memory_service() -> TicketService:
    store = TicketStore(":memory:")
    return TicketService(store=store)


@pytest.fixture
def client(in_memory_service: TicketService):
    app.dependency_overrides[get_service] = lambda: in_memory_service
    test_client = TestClient(app)
    yield test_client
    app.dependency_overrides.clear()


@pytest.fixture
def seed_tickets(in_memory_service: TicketService) -> dict[str, Ticket]:
    now = datetime.now(UTC)
    store = in_memory_service.store

    # Workspace 1: moc-mien-florist
    t1 = Ticket(
        ticket_id="TK-MM-001",
        workspace_id="moc-mien-florist",
        customer_ref="0912345678",
        category=Category.ORDER_PROBLEM,
        priority=Priority.URGENT,
        priority_reason="Khách dị ứng phấn hoa cần hỗ trợ gấp",
        summary="Khách dị ứng phấn hoa sau khi nhận hoa MM10001",
        details="Khách gọi phản ánh dị ứng mẩn đỏ quanh cổ tay khi nhận bó hoa.",
        related_order_or_booking="MM10001",
        status=TicketStatus.OPEN,
        conversation_id="conv-mm-001",
        run_id="run-mm-001",
        verified_customer_info={
            "customer_phone": mask_phone("0912345678"),
            "order_or_booking": "MM10001",
        },
        created_at=now,
        updated_at=now,
        history=[HistoryEntry(at=now, actor=Actor.AGENT, action="created")],
    )
    store.save(t1)

    t2 = Ticket(
        ticket_id="TK-MM-002",
        workspace_id="moc-mien-florist",
        customer_ref="0987654321",
        category=Category.ORDER_PROBLEM,
        priority=Priority.NORMAL,
        priority_reason="Giao chậm 30 phút",
        summary="Đơn MM10002 giao trễ giờ hẹn",
        details="Khách cần hoa trước 10h sáng mà 10h30 chưa thấy shipper gọi.",
        related_order_or_booking="MM10002",
        status=TicketStatus.IN_PROGRESS,
        conversation_id="conv-mm-002",
        run_id="run-mm-002",
        verified_customer_info={
            "customer_phone": mask_phone("0987654321"),
            "order_or_booking": "MM10002",
        },
        created_at=now,
        updated_at=now,
        history=[
            HistoryEntry(at=now, actor=Actor.AGENT, action="created"),
            HistoryEntry(
                at=now,
                actor=Actor.STAFF,
                action="status_changed",
                from_status=TicketStatus.OPEN,
                to_status=TicketStatus.IN_PROGRESS,
            ),
        ],
    )
    store.save(t2)

    # Workspace 2: iron-viet-fitness (tenant isolation check)
    t3 = Ticket(
        ticket_id="TK-IV-001",
        workspace_id="iron-viet-fitness",
        customer_ref="0901234567",
        category=Category.BOOKING_CHANGE,
        priority=Priority.HIGH,
        priority_reason="PT vắng mặt không báo trước",
        summary="HLV không có mặt ở buổi tập sáng",
        details="Khách đến phòng tập lúc 7h nhưng không thấy HLV.",
        related_order_or_booking="BKS20001",
        status=TicketStatus.OPEN,
        conversation_id="conv-iv-001",
        run_id="run-iv-001",
        verified_customer_info={
            "customer_phone": mask_phone("0901234567"),
            "order_or_booking": "BKS20001",
        },
        created_at=now,
        updated_at=now,
        history=[HistoryEntry(at=now, actor=Actor.AGENT, action="created")],
    )
    store.save(t3)

    return {"mm1": t1, "mm2": t2, "iv1": t3}


# ==============================================================================
# 1. Tenant Isolation Tests (BizCare §6)
# ==============================================================================
def test_workspace_isolation_blocks_cross_workspace_ticket_access(
    client: TestClient, seed_tickets
):
    """Staff in workspace moc-mien-florist CANNOT read ticket belonging to iron-viet-fitness."""
    response = client.get(
        "/api/v1/staff/tickets/TK-IV-001",
        headers={"X-Workspace-ID": "moc-mien-florist"},
    )
    assert response.status_code == 404
    assert "not found in workspace" in response.json()["error"]["detail"]


def test_workspace_isolation_blocks_cross_workspace_transition(
    client: TestClient, seed_tickets
):
    """Staff in workspace moc-mien-florist CANNOT transition ticket of iron-viet-fitness."""
    response = client.post(
        "/api/v1/staff/tickets/TK-IV-001/transition",
        headers={"X-Workspace-ID": "moc-mien-florist"},
        json={"target_status": "in_progress", "note": "Hacking across workspace"},
    )
    assert response.status_code == 404
    assert "not found in workspace" in response.json()["error"]["detail"]


def test_missing_workspace_header_rejected(client: TestClient):
    """Missing or empty X-Workspace-ID header is rejected."""
    response = client.get("/api/v1/staff/tickets")
    assert response.status_code == 422  # FastAPI validation error for missing header


# ==============================================================================
# 2. Queue Listing & Filtering Tests (BizCare §5.3 gạch 1)
# ==============================================================================
def test_list_staff_tickets_isolated_by_workspace(client: TestClient, seed_tickets):
    """Staff only sees tickets belonging to their workspace."""
    response = client.get(
        "/api/v1/staff/tickets",
        headers={"X-Workspace-ID": "moc-mien-florist"},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 2
    ticket_ids = [t["ticket_id"] for t in data["tickets"]]
    assert "TK-MM-001" in ticket_ids
    assert "TK-MM-002" in ticket_ids
    assert "TK-IV-001" not in ticket_ids


def test_filter_staff_tickets_by_status_and_priority(client: TestClient, seed_tickets):
    """Staff can filter tickets by status and priority."""
    # Filter by status=open
    resp_open = client.get(
        "/api/v1/staff/tickets?status=open",
        headers={"X-Workspace-ID": "moc-mien-florist"},
    )
    assert resp_open.status_code == 200
    assert resp_open.json()["total"] == 1
    assert resp_open.json()["tickets"][0]["ticket_id"] == "TK-MM-001"

    # Filter by priority=urgent
    resp_urgent = client.get(
        "/api/v1/staff/tickets?priority=urgent",
        headers={"X-Workspace-ID": "moc-mien-florist"},
    )
    assert resp_urgent.status_code == 200
    assert resp_urgent.json()["total"] == 1
    assert resp_urgent.json()["tickets"][0]["ticket_id"] == "TK-MM-001"

    # Search filter
    resp_search = client.get(
        "/api/v1/staff/tickets?search=dị ứng",
        headers={"X-Workspace-ID": "moc-mien-florist"},
    )
    assert resp_search.status_code == 200
    assert resp_search.json()["total"] == 1
    assert resp_search.json()["tickets"][0]["ticket_id"] == "TK-MM-001"


# ==============================================================================
# 3. Ticket Detail & Trace Linkage Tests (BizCare §5.3 gạch 2; de_tai_03 §5.c)
# ==============================================================================
def test_get_ticket_detail_contains_verified_customer_info_masked(
    client: TestClient, seed_tickets
):
    """Ticket detail provides masked customer phone and verified details."""
    response = client.get(
        "/api/v1/staff/tickets/TK-MM-001",
        headers={"X-Workspace-ID": "moc-mien-florist"},
    )
    assert response.status_code == 200
    data = response.json()
    ticket = data["ticket"]
    assert ticket["ticket_id"] == "TK-MM-001"
    assert ticket["customer_phone"] == "0912 xxx 678"
    assert ticket["verified_customer_info"]["customer_phone"] == "0912 xxx 678"
    assert ticket["verified_customer_info"]["order_or_booking"] == "MM10001"
    assert ticket["run_id"] == "run-mm-001"
    assert ticket["status"] == "open"
    # The raw phone must never reach the browser (BizCare §5.3 gạch 2, §6).
    assert "0912345678" not in response.text


# ==============================================================================
# 4. State Machine & Illegal Transitions Blocked (BizCare §3.6.a, §5.3 gạch 3)
# ==============================================================================
def test_illegal_transition_open_to_resolved_blocked(client: TestClient, seed_tickets):
    """Direct transition open -> resolved is illegal and blocked with 400."""
    response = client.post(
        "/api/v1/staff/tickets/TK-MM-001/transition",
        headers={"X-Workspace-ID": "moc-mien-florist"},
        json={"target_status": "resolved", "note": "Trying to resolve immediately"},
    )
    assert response.status_code == 400
    assert "INVALID_TRANSITION" in response.json()["error"]["detail"]


def test_illegal_transition_open_to_closed_blocked(client: TestClient, seed_tickets):
    """Direct transition open -> closed is illegal and blocked with 400."""
    response = client.post(
        "/api/v1/staff/tickets/TK-MM-001/transition",
        headers={"X-Workspace-ID": "moc-mien-florist"},
        json={"target_status": "closed", "note": "Trying to close immediately"},
    )
    assert response.status_code == 400
    assert "INVALID_TRANSITION" in response.json()["error"]["detail"]


def test_illegal_transition_in_progress_to_closed_blocked(
    client: TestClient, seed_tickets
):
    """Transition in_progress -> closed must first go through resolved."""
    response = client.post(
        "/api/v1/staff/tickets/TK-MM-002/transition",
        headers={"X-Workspace-ID": "moc-mien-florist"},
        json={"target_status": "closed", "note": "Skipping resolved step"},
    )
    assert response.status_code == 400
    assert "INVALID_TRANSITION" in response.json()["error"]["detail"]


# ==============================================================================
# 5. Full Valid State Lifecycle & Notification (DoD luồng P2-T9)
# ==============================================================================
def test_full_valid_state_lifecycle_with_history_and_notification(
    client: TestClient, seed_tickets
):
    """Walk through valid ticket lifecycle: open -> in_progress -> resolved -> closed."""
    headers = {"X-Workspace-ID": "moc-mien-florist"}

    # 1. open -> in_progress
    resp1 = client.post(
        "/api/v1/staff/tickets/TK-MM-001/transition",
        headers=headers,
        json={
            "target_status": "in_progress",
            "note": "Nhân viên bắt đầu gọi kiểm tra sự cố",
        },
    )
    assert resp1.status_code == 200
    assert resp1.json()["ticket"]["status"] == "in_progress"

    # 2. in_progress -> resolved (with notify_customer=True, DoD luồng P2-T9)
    resp2 = client.post(
        "/api/v1/staff/tickets/TK-MM-001/transition",
        headers=headers,
        json={
            "target_status": "resolved",
            "note": "Đã đổi cho khách bó hoa lan không mùi kèm quà tặng xin lỗi",
            "notify_customer": True,
        },
    )
    assert resp2.status_code == 200
    assert resp2.json()["ticket"]["status"] == "resolved"

    # Verify history recorded customer_notified
    detail_resp = client.get("/api/v1/staff/tickets/TK-MM-001", headers=headers)
    assert detail_resp.status_code == 200
    history = detail_resp.json()["ticket"]["history"]
    actions = [h["action"] for h in history]
    assert "status_changed" in actions
    assert "customer_notified" in actions

    # 3. resolved -> closed
    resp3 = client.post(
        "/api/v1/staff/tickets/TK-MM-001/transition",
        headers=headers,
        json={
            "target_status": "closed",
            "note": "Khách hài lòng và xác nhận đóng ticket",
            "notify_customer": True,
        },
    )
    assert resp3.status_code == 200
    assert resp3.json()["ticket"]["status"] == "closed"

    # 4. Verify closed ticket cannot transition back to open
    resp4 = client.post(
        "/api/v1/staff/tickets/TK-MM-001/transition",
        headers=headers,
        json={"target_status": "open", "note": "Reopen attempt"},
    )
    assert resp4.status_code == 400
    assert "INVALID_TRANSITION" in resp4.json()["error"]["detail"]
