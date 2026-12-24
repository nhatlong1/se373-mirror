"""Integration tests for GET /api/v1/staff/conversations/{session_id}."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.checkpoint.sqlite import SqliteSaver

from api.v1.endpoints.staff_conversations import get_conversation_memory
from api.v1.endpoints.staff_tickets import get_current_workspace_id
from main import app
from memory.manager import ConversationMemoryManager
from memory.state import ConversationState

REAL_STAFF_AUTH = True


def _login(
    client: TestClient,
    username: str,
    workspace_id: str = "moc-mien-florist",
    password: str = "password123",  # pragma: allowlist secret
) -> dict[str, str]:
    response = client.post(
        "/api/v1/auth/login",
        json={"username_or_email": username, "password": password},
    )
    assert response.status_code == 200, response.text
    token = response.json()["token"]
    return {"Authorization": f"Bearer {token}", "X-Workspace-ID": workspace_id}


@pytest.fixture
def temp_checkpointer(tmp_path: Path):
    db_file = tmp_path / "conversations.sqlite"
    conn = sqlite3.connect(str(db_file), check_same_thread=False)
    saver = SqliteSaver(conn)
    saver.setup()
    yield saver
    conn.close()


@pytest.fixture
def client(temp_checkpointer: SqliteSaver):
    def _override_memory(workspace_id: str = Depends(get_current_workspace_id)) -> ConversationMemoryManager:
        return ConversationMemoryManager(workspace_id, checkpointer=temp_checkpointer)

    app.dependency_overrides[get_conversation_memory] = _override_memory
    test_client = TestClient(app)
    yield test_client
    app.dependency_overrides.pop(get_conversation_memory, None)


def test_requires_staff_auth(client: TestClient) -> None:
    res = client.get(
        "/api/v1/staff/conversations/sess-001",
        headers={"X-Workspace-ID": "moc-mien-florist"},
    )
    assert res.status_code == 401

    customer_headers = _login(client, "customer_mocmien", "moc-mien-florist")
    res_customer = client.get(
        "/api/v1/staff/conversations/sess-001",
        headers=customer_headers,
    )
    assert res_customer.status_code == 403


def test_returns_recent_turns_and_filters_internal_messages(client: TestClient, temp_checkpointer: SqliteSaver) -> None:
    mm = ConversationMemoryManager("moc-mien-florist", checkpointer=temp_checkpointer)
    mm.save_state(
        "sess-100",
        ConversationState(workspace_id="moc-mien-florist", conversation_id="sess-100", turn_count=2),
        messages=[
            SystemMessage(content="Internal system prompt should never be shown"),
            HumanMessage(content="Chào shop, hoa giao bị dập."),
            AIMessage(
                content="",
                tool_calls=[{"name": "lookup_order", "args": {"order_id": "DH-2048"}, "id": "call_1"}],
            ),
            ToolMessage(content='{"status":"delivered"}', tool_call_id="call_1"),
            AIMessage(content="Dạ shop xin lỗi ạ. Bạn cho mình xin mã đơn hàng nhé."),
            HumanMessage(content="Mã đơn là DH-2048."),
        ],
    )

    res = client.get(
        "/api/v1/staff/conversations/sess-100",
        headers=_login(client, "staff_mocmien", "moc-mien-florist"),
    )
    assert res.status_code == 200
    body = res.json()
    assert body["session_id"] == "sess-100"
    assert body["workspace_id"] == "moc-mien-florist"
    assert body["total_turns"] == 3
    assert body["has_more"] is False
    assert [t["role"] for t in body["turns"]] == ["customer", "assistant", "customer"]
    assert body["turns"][0]["content"] == "Chào shop, hoa giao bị dập."
    assert body["turns"][1]["content"] == "Dạ shop xin lỗi ạ. Bạn cho mình xin mã đơn hàng nhé."
    assert body["turns"][2]["content"] == "Mã đơn là DH-2048."


def test_workspace_isolation(client: TestClient, temp_checkpointer: SqliteSaver) -> None:
    mm = ConversationMemoryManager("moc-mien-florist", checkpointer=temp_checkpointer)
    mm.save_state(
        "shared-sess",
        ConversationState(workspace_id="moc-mien-florist", conversation_id="shared-sess", turn_count=1),
        messages=[HumanMessage(content="Tin nhắn bí mật của Mộc Miên")],
    )

    # Staff from moc-mien cannot spoof X-Workspace-ID for another workspace
    spoofed = _login(client, "staff_mocmien", "iron-viet-fitness")
    res_forbidden = client.get("/api/v1/staff/conversations/shared-sess", headers=spoofed)
    assert res_forbidden.status_code == 403

    # Staff from iron-viet-fitness sees empty transcript for same session_id
    other_headers = _login(client, "staff_ironviet", "iron-viet-fitness")
    res = client.get("/api/v1/staff/conversations/shared-sess", headers=other_headers)
    assert res.status_code == 200
    body = res.json()
    assert body["workspace_id"] == "iron-viet-fitness"
    assert body["turns"] == []
    assert body["total_turns"] == 0


def test_limits_to_latest_20_turns(client: TestClient, temp_checkpointer: SqliteSaver) -> None:
    mm = ConversationMemoryManager("moc-mien-florist", checkpointer=temp_checkpointer)
    msgs: list[BaseMessage] = [HumanMessage(content=f"Turn {i}") for i in range(1, 26)]
    mm.save_state(
        "long-sess",
        ConversationState(workspace_id="moc-mien-florist", conversation_id="long-sess", turn_count=25),
        messages=msgs,
    )

    headers = _login(client, "staff_mocmien", "moc-mien-florist")
    res = client.get("/api/v1/staff/conversations/long-sess", headers=headers)
    assert res.status_code == 200
    body = res.json()
    assert body["total_turns"] == 25
    assert body["has_more"] is True
    assert len(body["turns"]) == 20
    assert body["turns"][0]["content"] == "Turn 6"
    assert body["turns"][-1]["content"] == "Turn 25"

    # Rejects limit > 20
    res_invalid = client.get("/api/v1/staff/conversations/long-sess?limit=50", headers=headers)
    assert res_invalid.status_code == 422


def test_empty_session_returns_empty_turns(client: TestClient) -> None:
    res = client.get(
        "/api/v1/staff/conversations/non-existent-session",
        headers=_login(client, "staff_mocmien", "moc-mien-florist"),
    )
    assert res.status_code == 200
    body = res.json()
    assert body["turns"] == []
    assert body["total_turns"] == 0
    assert body["has_more"] is False
