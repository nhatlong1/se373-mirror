"""Integration tests for the /api/chat/message endpoint."""

from unittest.mock import MagicMock, patch
from fastapi.testclient import TestClient

from main import app


client = TestClient(app)


def test_chat_message_success():
    """Verify that valid chat payload invokes UC03Agent and returns standard envelope."""
    mock_agent = MagicMock()
    mock_agent.run.return_value = {
        "reply": "Dạ em chào anh/chị, em kiểm tra đơn hoa MM10001 đang được giao ạ.",
        "run_id": "run-test-123",
        "tool_calls_count": 1,
    }

    with patch(
        "api.v1.endpoints.chat.get_agent", return_value=mock_agent
    ) as mock_get_agent:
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
        assert "reply" in data
        assert "timestamp" in data
        assert "run_id" in data
        assert "tool_calls_count" in data
        assert data["reply"] == mock_agent.run.return_value["reply"]
        assert data["tool_calls_count"] == 1

        mock_get_agent.assert_called_once_with("moc-mien-florist")
        mock_agent.run.assert_called_once()
        call_kwargs = mock_agent.run.call_args[1]
        assert call_kwargs["message"] == "Cho mình kiểm tra đơn hoa MM10001"
        assert call_kwargs["session_id"] == "sess-abc"


def test_chat_message_validation_error():
    """Verify that missing required fields return 422."""
    response = client.post(
        "/api/chat/message",
        json={"workspace_id": "moc-mien-florist"},
    )
    assert response.status_code == 422
