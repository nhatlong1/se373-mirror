"""Integration tests for the /api/chat/message endpoint."""

from unittest.mock import patch
from fastapi.testclient import TestClient

from main import app


client = TestClient(app)


def test_chat_message_success():
    """Verify that valid chat payload invokes workflow and returns standard envelope."""
    mock_result = {
        "response": "Dạ em chào anh/chị, em kiểm tra đơn hoa MM10001 đang được giao ạ.",
        "trace": [{"run_id": "run-test-123"}],
    }

    with patch(
        "api.v1.endpoints.chat._workflow.invoke", return_value=mock_result
    ) as mock_invoke:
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
        assert data["reply"] == mock_result["response"]
        mock_invoke.assert_called_once_with(
            "Cho mình kiểm tra đơn hoa MM10001",
            workspace="moc-mien-florist",
        )


def test_chat_message_validation_error():
    """Verify that missing required fields return 422."""
    response = client.post(
        "/api/chat/message",
        json={"workspace_id": "moc-mien-florist"},
    )
    assert response.status_code == 422
