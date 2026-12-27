"""Tests for POST /api/chat/message/stream SSE status streaming endpoint."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient
from widget_auth_helper import widget_session_headers

from agents.orchestrator.graph import TurnResult
from api.v1.endpoints import chat as chat_ep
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


def test_chat_message_stream_rejects_unconfigured_workspace_with_403() -> None:
    from api.deps import require_widget_session
    from services.widget_security import WidgetSessionClaims

    fake_claims = WidgetSessionClaims(
        workspace_id="unconfigured-ws-xyz",
        session_id="sess-sse-403",
        public_key_hash="pk-test-hash",
        issued_at=0,
        expires_at=9999999999,
    )
    app.dependency_overrides[require_widget_session] = lambda: fake_claims
    try:
        client = TestClient(app)
        resp = client.post(
            "/api/v1/chat/message/stream",
            json={
                "workspace_id": "unconfigured-ws-xyz",
                "session_id": "sess-sse-403",
                "message": "hello",
            },
        )
    finally:
        app.dependency_overrides.pop(require_widget_session, None)

    assert resp.status_code == 403
    assert not resp.headers["content-type"].startswith("text/event-stream")


def test_get_orchestrator_per_workspace_locks_do_not_block_other_workspaces(
    monkeypatch: Any,
    tmp_path: Any,
) -> None:
    monkeypatch.setenv("WORKSPACE_CONFIG_DIR", str(tmp_path))
    (tmp_path / "ws-alpha").mkdir()
    (tmp_path / "ws-beta").mkdir()

    alpha_started = threading.Event()
    release_alpha = threading.Event()
    init_counts: dict[str, int] = {"ws-alpha": 0, "ws-beta": 0}
    count_lock = threading.Lock()

    class ControlledOrchestrator:
        def __init__(self, workspace_id: str) -> None:
            with count_lock:
                init_counts[workspace_id] = init_counts.get(workspace_id, 0) + 1
            self.workspace_id = workspace_id
            if workspace_id == "ws-alpha":
                alpha_started.set()
                assert release_alpha.wait(timeout=5.0), "Timed out waiting to release ws-alpha init"

    monkeypatch.setattr(chat_ep, "_orchestrators", {})
    monkeypatch.setattr(chat_ep, "_workspace_locks", {})
    monkeypatch.setattr(chat_ep, "BizCareOrchestrator", ControlledOrchestrator)

    with ThreadPoolExecutor(max_workers=4) as pool:
        fut_alpha_1 = pool.submit(chat_ep.get_orchestrator, "ws-alpha")
        assert alpha_started.wait(timeout=2.0), "ws-alpha did not enter constructor"

        # A second concurrent request for ws-alpha should wait on ws-alpha's lock and reuse the same instance.
        fut_alpha_2 = pool.submit(chat_ep.get_orchestrator, "ws-alpha")

        # Meanwhile, cold-start and cached lookups for ws-beta must complete without waiting on ws-alpha.
        t0 = time.perf_counter()
        beta_1 = pool.submit(chat_ep.get_orchestrator, "ws-beta").result(timeout=1.0)
        beta_2 = pool.submit(chat_ep.get_orchestrator, "ws-beta").result(timeout=1.0)
        beta_elapsed = time.perf_counter() - t0

        assert beta_1 is beta_2
        assert beta_elapsed < 1.0
        assert not fut_alpha_1.done()
        assert not fut_alpha_2.done()

        release_alpha.set()
        alpha_1 = fut_alpha_1.result(timeout=2.0)
        alpha_2 = fut_alpha_2.result(timeout=2.0)

    assert alpha_1 is alpha_2
    assert init_counts["ws-alpha"] == 1
    assert init_counts["ws-beta"] == 1


def test_stream_chat_message_offloads_cold_start_without_stalling_event_loop(
    monkeypatch: Any,
) -> None:
    init_delay = 0.20
    heartbeat_interval = 0.01

    class SlowOrchestrator:
        def __init__(self, workspace_id: str) -> None:
            self.workspace_id = workspace_id
            time.sleep(init_delay)

        def handle(
            self,
            *,
            message: str,
            session_id: str,
            run_id: str | None = None,
            on_status: Any = None,
        ) -> TurnResult:
            if on_status:
                on_status("classify", "Đang phân tích")
            return TurnResult(
                reply="Xin chào ạ.",
                run_id=run_id or "run-cold-start",
                handler="uc02",
                intent={"primary_intent": "faq"},
                tool_calls_count=0,
            )

    monkeypatch.setattr(chat_ep, "_orchestrators", {})
    monkeypatch.setattr(chat_ep, "_workspace_locks", {})
    monkeypatch.setattr(chat_ep, "BizCareOrchestrator", SlowOrchestrator)

    async def _run() -> tuple[float, int]:
        ws = "moc-mien-florist"
        sid = "sess-sse-cold-start"
        headers = widget_session_headers(ws, sid)

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # Warm up route/middleware once, then clear cache to force a cold-start orchestrator init.
            warm_resp = await client.get("/health")
            assert warm_resp.status_code == 200
            warm_stream = await client.post(
                "/api/v1/chat/message/stream",
                headers=headers,
                json={"workspace_id": ws, "session_id": sid, "message": "warm"},
            )
            assert warm_stream.status_code == 200
            chat_ep._orchestrators.clear()

            stalls_ms: list[float] = []
            health_ok = 0
            stop = asyncio.Event()

            async def heartbeat() -> None:
                while not stop.is_set():
                    t0 = time.perf_counter()
                    await asyncio.sleep(heartbeat_interval)
                    lag_ms = max(0.0, (time.perf_counter() - t0 - heartbeat_interval) * 1000.0)
                    stalls_ms.append(lag_ms)

            async def probe_health() -> None:
                nonlocal health_ok
                while not stop.is_set():
                    r = await client.get("/health")
                    assert r.status_code == 200
                    health_ok += 1
                    await asyncio.sleep(0.01)

            hb_task = asyncio.create_task(heartbeat())
            hp_task = asyncio.create_task(probe_health())
            await asyncio.sleep(0.02)

            resp = await client.post(
                "/api/v1/chat/message/stream",
                headers=headers,
                json={"workspace_id": ws, "session_id": sid, "message": "Giờ mở cửa?"},
            )
            assert resp.status_code == 200
            events = _parse_sse(resp.text)
            assert any(name == "done" and data["reply"] == "Xin chào ạ." for name, data in events)

            stop.set()
            await asyncio.gather(hb_task, hp_task)
            return max(stalls_ms), health_ok

    max_stall_ms, health_ok = asyncio.run(_run())
    # If get_orchestrator ran synchronously on the event loop, max_stall_ms would be ~200 ms.
    assert max_stall_ms < 50.0, f"Event loop stalled for {max_stall_ms:.2f} ms during cold start"
    assert health_ok >= 5, f"Expected concurrent /health probes during cold start, got {health_ok}"


def test_chat_message_stream_emits_part_events_incrementally_before_done() -> None:
    release_second_group = threading.Event()

    class MultiIntentStreamOrchestrator:
        def handle(
            self,
            *,
            message: str,
            session_id: str,
            run_id: str | None = None,
            on_status: Any = None,
            on_part: Any = None,
        ) -> TurnResult:
            assert on_part is not None
            if on_status:
                on_status("uc02", "Đang tra cứu tài liệu và chính sách")
            on_part(
                {
                    "index": 0,
                    "handler": "uc02",
                    "text": "Dạ tiệm có hoa tulip vàng giá từ 350.000đ ạ.",
                    "citations": [
                        {
                            "index": 1,
                            "doc_id": "san-pham.md",
                            "title": "Danh mục hoa",
                            "section": "Hoa theo loại",
                            "quote": "Tulip vàng giá từ 350.000đ",
                        }
                    ],
                }
            )
            if on_status:
                on_status("uc03", "Đang kiểm tra thông tin trên hệ thống")
            assert release_second_group.wait(timeout=5.0), "Timed out waiting for client to receive first part"
            on_part(
                {
                    "index": 1,
                    "handler": "uc03",
                    "text": "Dạ đơn MM10002 đang trên đường giao ạ.",
                    "citations": [],
                }
            )
            return TurnResult(
                reply="Dạ tiệm có hoa tulip vàng giá từ 350.000đ ạ.\n\nDạ đơn MM10002 đang trên đường giao ạ.",
                run_id=run_id or "run-multi-sse",
                handler="uc03",
                intent={"primary_intent": "faq", "intents": ["faq", "order_status"]},
                tool_calls_count=1,
                citations=[
                    {
                        "index": 1,
                        "doc_id": "san-pham.md",
                        "title": "Danh mục hoa",
                        "section": "Hoa theo loại",
                        "quote": "Tulip vàng giá từ 350.000đ",
                    }
                ],
            )

    async def _run() -> list[tuple[str, dict[str, Any]]]:
        from services.widget_security import WidgetSessionClaims

        ws = "moc-mien-florist"
        sid = "sess-sse-multi-part"
        claims = WidgetSessionClaims(
            workspace_id=ws,
            session_id=sid,
            public_key_hash="pk-test-hash",
            issued_at=0,
            expires_at=9999999999,
        )
        req = chat_ep.ChatRequest(
            workspace_id=ws,
            session_id=sid,
            message="Có tulip vàng không và đơn MM10002?",
        )
        resp = await chat_ep.stream_chat_message(req, claims)
        events: list[tuple[str, dict[str, Any]]] = []
        buffer = ""

        async for chunk in resp.body_iterator:
            text = chunk.decode("utf-8") if isinstance(chunk, bytes) else str(chunk)
            buffer += text
            while "\n\n" in buffer:
                frame, buffer = buffer.split("\n\n", 1)
                parsed = _parse_sse(frame + "\n\n")
                events.extend(parsed)
                if any(name == "part" and data.get("index") == 0 for name, data in parsed):
                    # Release the second group only AFTER the stream yielded part 0!
                    release_second_group.set()
        return events

    with patch("api.v1.endpoints.chat.get_orchestrator", return_value=MultiIntentStreamOrchestrator()):
        events = asyncio.run(_run())

    event_names = [name for name, _ in events]
    part_events = [data for name, data in events if name == "part"]
    done_events = [data for name, data in events if name == "done"]

    assert len(part_events) == 2
    assert part_events[0]["handler"] == "uc02"
    assert "tulip vàng" in part_events[0]["text"]
    assert part_events[0]["citations"][0]["doc_id"] == "san-pham.md"
    assert part_events[1]["handler"] == "uc03"
    assert "MM10002" in part_events[1]["text"]
    assert len(done_events) == 1
    assert event_names.index("part") < event_names.index("done")


def test_chat_message_stream_logs_app_exception_with_severity_and_metadata(caplog: Any) -> None:
    import logging

    from core.exceptions import AppException

    cases = [
        (422, "Invalid input payload", logging.WARNING),
        (503, "Upstream LLM unavailable", logging.ERROR),
    ]

    for status_code, detail, expected_level in cases:

        class AppErrorOrchestrator:
            def __init__(self, code: int, msg: str) -> None:
                self._code = code
                self._msg = msg

            def handle(self, **_kwargs: Any) -> TurnResult:
                raise AppException(detail=self._msg, status_code=self._code)

        caplog.clear()
        with (
            caplog.at_level(logging.WARNING, logger="api.v1.endpoints.chat"),
            patch("api.v1.endpoints.chat.get_orchestrator", return_value=AppErrorOrchestrator(status_code, detail)),
        ):
            client = TestClient(app)
            resp = client.post(
                "/api/chat/message/stream",
                headers=widget_session_headers("moc-mien-florist", f"sess-app-exc-{status_code}"),
                json={
                    "workspace_id": "moc-mien-florist",
                    "session_id": f"sess-app-exc-{status_code}",
                    "message": "hello",
                },
            )

        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/event-stream")
        events = _parse_sse(resp.text)
        assert events == [("error", {"detail": detail, "status_code": status_code})]

        app_records = [r for r in caplog.records if getattr(r, "status_code", None) == status_code]
        assert len(app_records) == 1
        rec = app_records[0]
        assert rec.levelno == expected_level
        assert getattr(rec, "workspace_id", None) == "moc-mien-florist"
        assert getattr(rec, "run_id", None)
        assert getattr(rec, "detail", None) == detail


def test_chat_message_stream_app_exception_log_passes_through_filters() -> None:
    import logging

    from core.exceptions import AppException
    from core.logging import CorrelationFilter, PiiRedactionFilter

    raw_phone = "0901234567"

    class PiiAppErrorOrchestrator:
        def handle(self, **_kwargs: Any) -> TurnResult:
            raise AppException(detail=f"Cannot reach phone {raw_phone}", status_code=400)

    captured: list[logging.LogRecord] = []

    class _ListHandler(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            captured.append(record)

    chat_logger = logging.getLogger("api.v1.endpoints.chat")
    handler = _ListHandler(level=logging.WARNING)
    handler.addFilter(CorrelationFilter())
    handler.addFilter(PiiRedactionFilter())
    chat_logger.addHandler(handler)
    try:
        with patch("api.v1.endpoints.chat.get_orchestrator", return_value=PiiAppErrorOrchestrator()):
            client = TestClient(app)
            resp = client.post(
                "/api/chat/message/stream",
                headers=widget_session_headers("moc-mien-florist", "sess-app-exc-pii"),
                json={
                    "workspace_id": "moc-mien-florist",
                    "session_id": "sess-app-exc-pii",
                    "message": "hello",
                },
            )
    finally:
        chat_logger.removeHandler(handler)

    assert resp.status_code == 200
    app_records = [r for r in captured if getattr(r, "status_code", None) == 400]
    assert len(app_records) == 1
    rec = app_records[0]
    assert raw_phone not in rec.getMessage()
    assert raw_phone not in str(getattr(rec, "detail", ""))
    assert getattr(rec, "workspace_id", None) == "moc-mien-florist"
    assert getattr(rec, "trace_id", None) == getattr(rec, "run_id", None)
