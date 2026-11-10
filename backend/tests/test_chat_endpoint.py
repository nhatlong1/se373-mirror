"""/api/chat/message: the endpoint hands the message to the main workflow and returns the widget's contract."""

from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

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
    with patch(
        "api.v1.endpoints.chat.get_orchestrator", return_value=orchestrator
    ) as factory:
        response = client.post(
            "/api/chat/message",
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
    assert (
        kwargs["message"] == "Cho mình kiểm tra đơn hoa MM10001"
        and kwargs["session_id"] == "sess-abc"
    )


def test_chat_message_validation_error():
    response = client.post(
        "/api/chat/message", json={"workspace_id": "moc-mien-florist"}
    )
    assert response.status_code == 422
