"""Tests for POST /api/chat/message/stream SSE status streaming endpoint."""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import patch

from fastapi.testclient import TestClient
from widget_auth_helper import widget_session_headers

from agents.orchestrator.graph import TurnResult
from main import app


def _parse_sse(raw: str) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    for block in raw.replace("\r\n", "\n").split("\n\n"):
        if not block.strip():
            continue
        event_name = "message"
        data_lines: list[str] = []
        for line in block.split("\n"):
            if not line or line.startswith(":"):
                continue
            if line.startswith("event:"):
                event_name = line[6:].strip()
            elif line.startswith("data:"):
                val = line[5:]
                data_lines.append(val[1:] if val.startswith(" ") else val)
        if data_lines:
            events.append((event_name, json.loads("\n".join(data_lines))))
    return events


def test_chat_message_stream_emits_status_and_done() -> None:
    class FakeOrchestrator:
        def handle(
            self,
            *,
            message: str,
            session_id: str,
            run_id: str | None = None,
            on_status: Any = None,
        ) -> TurnResult:
            assert message == "Giờ mở cửa?"
            assert session_id == "sess-sse-1"
            if on_status:
                on_status("load_context", "Đang đọc ngữ cảnh hội thoại")
                on_status("classify", "Đang phân tích yêu cầu của bạn")
                on_status("uc02", "Đang tra cứu tài liệu và chính sách")
            return TurnResult(
                reply="Tiệm mở cửa từ 07:00 đến 21:00 ạ.",
                run_id=run_id or "run-test",
                handler="uc02",
                intent={"primary_intent": "faq"},
                tool_calls_count=0,
                is_resumed=False,
            )

    with patch("api.v1.endpoints.chat.get_orchestrator", return_value=FakeOrchestrator()):
        client = TestClient(app)
        resp = client.post(
            "/api/chat/message/stream",
            headers=widget_session_headers("moc-mien-florist", "sess-sse-1"),
            json={
                "workspace_id": "moc-mien-florist",
                "session_id": "sess-sse-1",
                "message": "Giờ mở cửa?",
            },
        )

    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")
    events = _parse_sse(resp.text)
    stages = [data["stage"] for name, data in events if name == "status"]
    assert stages == ["load_context", "classify", "uc02"]

    done_events = [data for name, data in events if name == "done"]
    assert len(done_events) == 1
    assert done_events[0]["reply"] == "Tiệm mở cửa từ 07:00 đến 21:00 ạ."
    assert done_events[0]["handler"] == "uc02"


def test_chat_message_stream_emits_error_event_on_failure() -> None:
    class FailingOrchestrator:
        def handle(self, **_kwargs: Any) -> TurnResult:
            raise RuntimeError("boom")

    with patch("api.v1.endpoints.chat.get_orchestrator", return_value=FailingOrchestrator()):
        client = TestClient(app)
        resp = client.post(
            "/api/chat/message/stream",
            headers=widget_session_headers("moc-mien-florist", "sess-sse-2"),
            json={
                "workspace_id": "moc-mien-florist",
                "session_id": "sess-sse-2",
                "message": "hello",
            },
        )

    assert resp.status_code == 200
    events = _parse_sse(resp.text)
    assert len(events) == 1
    assert events[0][0] == "error"
    assert "detail" in events[0][1]
