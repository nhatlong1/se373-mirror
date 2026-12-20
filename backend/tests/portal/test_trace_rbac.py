"""Traces / process logs are for the business owner only (Portal > Tiến trình).

Staff work with tickets and review approvals: they get 403 on /portal/traces* and the ticket detail
of the Staff Inbox carries no agent trace. The owner still sees the full trace in the portal.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.deps import get_auth_service_dep
from api.v1.endpoints.staff_tickets import get_service
from main import app
from schemas.ticket import Actor, Category, HistoryEntry, Priority, Ticket, TicketStatus
from services.auth import AuthService
from tools.ticket_service import TicketService
from tools.ticket_store import TicketStore

REAL_STAFF_AUTH = True  # tests/conftest.py: use the real require_staff, not the bypass

MM = "moc-mien-florist"
RUN = "run-rbac-001"


@pytest.fixture
def env(tmp_path: Path):
    auth = AuthService(db_path=tmp_path / "auth.db", seed_fixtures=True)
    tickets = TicketService(store=TicketStore(":memory:"))
    now = datetime.now(UTC)
    tickets.store.save(
        Ticket(
            ticket_id="TK-RBAC-1",
            workspace_id=MM,
            customer_ref="0912345678",
            category=Category.ORDER_PROBLEM,
            priority=Priority.HIGH,
            priority_reason="test",
            summary="Hoa giao trễ",
            details="Khách phản ánh hoa giao trễ.",
            status=TicketStatus.OPEN,
            conversation_id="conv-rbac",
            run_id=RUN,
            created_at=now,
            updated_at=now,
            history=[HistoryEntry(at=now, actor=Actor.AGENT, action="created")],
        )
    )
    trace_dir = Path(os.environ["LOCAL_TRACE_DIR"]) / MM  # set per test by tests/conftest.py
    trace_dir.mkdir(parents=True, exist_ok=True)
    (trace_dir / "trace.jsonl").write_text(
        json.dumps(
            {
                "run_id": RUN,
                "node": "workflow",
                "workspace_id": MM,
                "conversation_id": "conv-rbac",
                "timestamp": now.isoformat(),
                "handler": "uc03",
                "input_message": "Hoa giao trễ quá",
                "nodes": [{"node": "classify", "latency_ms": 1.0, "status": "success"}],
                "routing": [{"after": "classify", "route": "uc03", "reason": "tra cứu"}],
                "tool_calls": [],
            },
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    app.dependency_overrides[get_auth_service_dep] = lambda: auth
    app.dependency_overrides[get_service] = lambda: tickets
    try:
        yield TestClient(app), auth
    finally:
        app.dependency_overrides.clear()


def _headers(client: TestClient, username: str, workspace: str = MM) -> dict[str, str]:
    res = client.post("/api/v1/auth/login", json={"username_or_email": username, "password": "password123"})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}", "X-Workspace-ID": workspace}


def test_staff_cannot_read_traces_in_portal(env):
    client, _ = env
    staff = _headers(client, "staff_mocmien")
    assert client.get("/api/v1/portal/traces", headers=staff).status_code == 403
    assert client.get(f"/api/v1/portal/traces/{RUN}", headers=staff).status_code == 403


def test_staff_ticket_detail_has_no_agent_trace(env):
    client, _ = env
    res = client.get("/api/v1/staff/tickets/TK-RBAC-1", headers=_headers(client, "staff_mocmien"))
    assert res.status_code == 200, res.text
    body = res.json()
    assert "agent_trace" not in body
    assert body["ticket"]["run_id"] == RUN  # the owner can open this run in the portal
    assert "Hoa giao trễ quá" not in res.text  # nothing from the trace leaks through the ticket


def test_owner_sees_full_trace_in_portal(env):
    client, _ = env
    owner = _headers(client, "owner_mocmien")
    runs = client.get("/api/v1/portal/traces", headers=owner)
    assert runs.status_code == 200 and [r["run_id"] for r in runs.json()["runs"]] == [RUN]
    detail = client.get(f"/api/v1/portal/traces/{RUN}", headers=owner)
    assert detail.status_code == 200
    assert detail.json()["routing"] == [{"after": "classify", "route": "uc03", "reason": "tra cứu"}]
    assert detail.json()["input_message"] == "Hoa giao trễ quá"


def test_owner_bound_only_as_staff_cannot_open_that_portal(env):
    """The portal checks the role inside the workspace, not only the account's global role."""
    client, auth = env
    owner_iv = _headers(client, "owner_ironviet", workspace=MM)
    assert client.get("/api/v1/portal/traces", headers=owner_iv).status_code == 403  # not bound at all
    with auth._get_connection() as conn:  # owner of Iron Việt added to Mộc Miên as staff only
        user_id = conn.execute("SELECT user_id FROM users WHERE username = 'owner_ironviet'").fetchone()[0]
        conn.execute("INSERT INTO user_workspaces (user_id, workspace_id, role) VALUES (?, ?, 'staff')", (user_id, MM))
        conn.commit()
    res = client.get("/api/v1/portal/traces", headers=owner_iv)
    assert res.status_code == 403
    assert "chỉ là 'staff'" in res.json()["error"]["detail"]
