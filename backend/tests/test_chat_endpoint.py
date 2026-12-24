"""/api/chat/message: the endpoint hands the message to the main workflow and returns the widget's contract."""

from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
from widget_auth_helper import widget_session_headers

from agents.orchestrator import TurnResult
from main import app

client = TestClient(app)


def test_chat_message_success():
    orchestrator = MagicMock()
    orchestrator.handle.return_value = TurnResult(
        reply="Dạ em kiểm tra đơn hoa MM10001 đang được giao ạ.",
        run_id="run-test-123",
        handler="uc03",
        intent={"primary_intent": "order_status"},
        tool_calls_count=1,
    )
    with patch("api.v1.endpoints.chat.get_orchestrator", return_value=orchestrator) as factory:
        response = client.post(
            "/api/chat/message",
            headers=widget_session_headers("moc-mien-florist", "sess-abc"),
            json={
                "workspace_id": "moc-mien-florist",
                "session_id": "sess-abc",
                "message": "Cho mình kiểm tra đơn hoa MM10001",
            },
        )

    assert response.status_code == 200
    data = response.json()
    assert data["reply"] == orchestrator.handle.return_value.reply
    assert data["tool_calls_count"] == 1 and data["handler"] == "uc03"
    assert {
        "timestamp",
        "run_id",
        "thread_id",
        "intent",
        "review_status",
    } <= data.keys()
    factory.assert_called_once_with("moc-mien-florist")
    kwargs = orchestrator.handle.call_args.kwargs
    assert kwargs["message"] == "Cho mình kiểm tra đơn hoa MM10001" and kwargs["session_id"] == "sess-abc"


def test_chat_message_validation_error():
    response = client.post(
        "/api/chat/message",
        headers=widget_session_headers("moc-mien-florist", "sess-validation"),
        json={"workspace_id": "moc-mien-florist"},
    )
    assert response.status_code == 422


def test_chat_message_surfaces_awaiting_confirmation_and_action_labels():
    orchestrator = MagicMock()
    orchestrator.handle.return_value = TurnResult(
        reply="Anh/chị xác nhận đặt lịch tư vấn lúc 14:00 ngày 22/10 nhé?",
        run_id="run-confirm-01",
        handler="uc03",
        intent={"primary_intent": "booking"},
        tool_calls_count=1,
        awaiting_confirmation=True,
        confirmation_actions=["Đồng ý", "Không đồng ý"],
    )
    with patch("api.v1.endpoints.chat.get_orchestrator", return_value=orchestrator):
        response = client.post(
            "/api/chat/message",
            headers=widget_session_headers("moc-mien-florist", "sess-confirm-01"),
            json={
                "workspace_id": "moc-mien-florist",
                "session_id": "sess-confirm-01",
                "message": "Đặt lịch tư vấn lúc 14h ngày 22/10",
            },
        )

    assert response.status_code == 200
    data = response.json()
    assert data["awaiting_confirmation"] is True
    assert data["confirmation_actions"] == ["Đồng ý", "Không đồng ý"]


def test_chat_message_stream_done_event_includes_awaiting_confirmation():
    import json

    orchestrator = MagicMock()
    orchestrator.handle.return_value = TurnResult(
        reply="Xác nhận hủy lịch BKS001 giúp em nhé?",
        run_id="run-confirm-sse-01",
        handler="uc03",
        intent={"primary_intent": "reschedule_cancel"},
        tool_calls_count=1,
        awaiting_confirmation=True,
    )
    with patch("api.v1.endpoints.chat.get_orchestrator", return_value=orchestrator):
        response = client.post(
            "/api/chat/message/stream",
            headers=widget_session_headers("iron-viet-fitness", "sess-confirm-sse"),
            json={
                "workspace_id": "iron-viet-fitness",
                "session_id": "sess-confirm-sse",
                "message": "Hủy lịch BKS001",
            },
        )

    assert response.status_code == 200
    body = response.text
    done_lines = [block for block in body.split("\n\n") if block.startswith("event: done\n")]
    assert len(done_lines) == 1
    payload_str = done_lines[0].split("data: ", 1)[1]
    done_data = json.loads(payload_str)
    assert done_data["awaiting_confirmation"] is True
    assert done_data["confirmation_actions"] == ["Đồng ý", "Không đồng ý"]
