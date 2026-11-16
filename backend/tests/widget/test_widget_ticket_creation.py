"""Test suite for Widget Support Ticket Creation (W4, BizCare §1.4.3, §5.2, §5.3, de_tai_03 §5.b).

Verifies:
1. Nút hỗ trợ W4 gửi yêu cầu -> tạo ticket với channel=widget, KHÔNG dựng luồng handoff.
2. Từ chối số điện thoại không hợp lệ hoặc thông tin rỗng (kiểm tra không dùng regex).
3. Ticket từ W4 hiển thị ngay trên Inbox nhân viên (/api/v1/staff/tickets).
4. Nhân viên xem được chi tiết và chuyển đổi trạng thái thành công (I4 kiểm chéo role).

STRICT CONSTRAINT: No regular expressions are used in this test file.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from main import app
from schemas.ticket import Channel, TicketStatus
from tools.ticket_service import default_ticket_service
from tools.ticket_store import TicketStore


@pytest.fixture
def clean_ticket_store(tmp_path):
    """Ensure an isolated ticket store for the test turn."""
    service = default_ticket_service()
    original_store = service.store
    test_db = tmp_path / "test_widget_tickets.db"
    isolated_store = TicketStore(str(test_db))
    service.store = isolated_store
    yield isolated_store
    service.store = original_store


def test_widget_support_ticket_creation_success(clean_ticket_store):
    client = TestClient(app)
    ws_id = "moc-mien-florist"
    session_id = "session-widget-w4-001"

    # 1. Khách gửi yêu cầu hỗ trợ qua nút W4
    res = client.post(
        "/api/chat/tickets",
        json={
            "workspace_id": ws_id,
            "session_id": session_id,
            "phone": "0912345678",
            "customer_name": "Nguyễn Văn Khách",
            "summary": "Hoa giao bị dập cánh, cần đổi bó mới",
            "details": "Đơn hoa sinh nhật giao lúc 10h sáng bị dập nát 3 bông hồng.",
            "category": "order_problem",
        },
    )

    assert res.status_code == 201
    data = res.json()
    assert "ticket_id" in data
    ticket_id = data["ticket_id"]
    assert ticket_id.startswith("TICK-")
    assert data["status"] == "open"
    # SĐT được che bớt bảo mật trong thông báo phản hồi
    assert "0912" in data["message"]
    assert "678" in data["message"]

    # 2. Kiểm tra ticket trong TicketStore: channel phải là WIDGET
    stored_ticket = clean_ticket_store.get(ws_id, ticket_id)
    assert stored_ticket is not None
    assert stored_ticket.channel == Channel.WIDGET
    assert stored_ticket.status == TicketStatus.OPEN
    assert stored_ticket.customer_ref == "0912345678"
    assert stored_ticket.summary == "Hoa giao bị dập cánh, cần đổi bó mới"
    assert stored_ticket.conversation_id == session_id

    # 3. Kiểm tra liên kết chéo role: Ticket hiển thị ngay ở Inbox nhân viên (P3-T14 I1)
    inbox_res = client.get(
        "/api/v1/staff/tickets",
        headers={"X-Workspace-ID": ws_id},
    )
    assert inbox_res.status_code == 200
    inbox_data = inbox_res.json()
    assert inbox_data["total"] >= 1
    found_in_inbox = False
    for t in inbox_data["tickets"]:
        if t["ticket_id"] == ticket_id:
            found_in_inbox = True
            assert t["summary"] == "Hoa giao bị dập cánh, cần đổi bó mới"
            assert t["status"] == "open"
            break
    assert found_in_inbox is True

    # 4. Nhân viên xem chi tiết ticket
    detail_res = client.get(
        f"/api/v1/staff/tickets/{ticket_id}",
        headers={"X-Workspace-ID": ws_id},
    )
    assert detail_res.status_code == 200
    detail_data = detail_res.json()
    assert detail_data["ticket"]["ticket_id"] == ticket_id
    assert (
        detail_data["ticket"]["details"]
        == "Đơn hoa sinh nhật giao lúc 10h sáng bị dập nát 3 bông hồng."
    )

    # 5. Nhân viên xử lý chuyển trạng thái (I4): OPEN -> IN_PROGRESS
    trans_res = client.post(
        f"/api/v1/staff/tickets/{ticket_id}/transition",
        headers={"X-Workspace-ID": ws_id},
        json={
            "target_status": "in_progress",
            "note": "Nhân viên Mộc Miên đang chuẩn bị bó hoa mới thay thế.",
            "notify_customer": True,
        },
    )
    assert trans_res.status_code == 200
    trans_data = trans_res.json()
    assert trans_data["ticket"]["status"] == "in_progress"


def test_widget_support_ticket_rejects_invalid_phone():
    client = TestClient(app)
    ws_id = "moc-mien-florist"

    # Trường hợp 1: SĐT chứa chữ cái
    res1 = client.post(
        "/api/chat/tickets",
        json={
            "workspace_id": ws_id,
            "session_id": "session-1",
            "phone": "0912abc678",
            "summary": "Cần hỗ trợ",
        },
    )
    assert res1.status_code == 400
    assert "Số điện thoại" in res1.json()["error"]["detail"]

    # Trường hợp 2: SĐT quá ngắn (dưới 10 số)
    res2 = client.post(
        "/api/chat/tickets",
        json={
            "workspace_id": ws_id,
            "session_id": "session-1",
            "phone": "09123",
            "summary": "Cần hỗ trợ",
        },
    )
    assert res2.status_code == 400

    # Trường hợp 3: SĐT không bắt đầu bằng số 0
    res3 = client.post(
        "/api/chat/tickets",
        json={
            "workspace_id": ws_id,
            "session_id": "session-1",
            "phone": "1912345678",
            "summary": "Cần hỗ trợ",
        },
    )
    assert res3.status_code == 400


def test_widget_support_ticket_rejects_empty_summary():
    client = TestClient(app)
    ws_id = "moc-mien-florist"

    res = client.post(
        "/api/chat/tickets",
        json={
            "workspace_id": ws_id,
            "session_id": "session-1",
            "phone": "0909123456",
            "summary": "   ",
        },
    )
    assert res.status_code == 400
    assert "tóm tắt" in res.json()["error"]["detail"]
