"""Tests for Valkey-backed durable async Messenger queue, WAL FanpageStore, pooled Graph API client,
and session-scoped undelivered reviews.

STRICT CONSTRAINT: No regular expressions are used in this test file.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import shutil
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

import core.config as core_config
from agents.orchestrator.review_store import Review, ReviewStatus, ReviewStore, new_review_id
from api.v1.endpoints import chat as chat_ep
from core.logging import request_id_var, trace_id_var, workspace_id_var
from main import app
from schemas.portal_config import FanpageUpdate
from schemas.ticket import Channel
from services import fanpage, messenger
from services.messenger import EventKind, InboundEvent, SendKind, SendReason, SendStatus
from services.messenger_queue import (
    MessengerJob,
    MessengerJobQueue,
    QueueMode,
    set_messenger_queue,
)
from tools.ticket_service import default_ticket_service

REPO_ROOT = Path(__file__).resolve().parents[3]
SAMPLE_DATA = REPO_ROOT / "mock_apis" / "data"
MM = "moc-mien-florist"
MM_PAGE = "112233445566778"
PSID = "7001002003004005"
APP_SECRET = "test-app-secret"  # pragma: allowlist secret
PAGE_TOKEN = "EAAtestPAGEtoken1234567890abcdef"  # pragma: allowlist secret
WEBHOOK_PATH = "/api/webhook/messenger"


# ---------------------------------------------------------------------------------------------- Fake Valkey Streams
class _FakePipeline:
    def __init__(self, backend: FakeValkeyStreams) -> None:
        self._backend = backend
        self._ops: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []

    def xadd(self, name: str, fields: dict[str, str], **kwargs: Any) -> _FakePipeline:
        self._ops.append(("xadd", (name, fields), kwargs))
        return self

    def xack(self, name: str, groupname: str, *ids: str) -> _FakePipeline:
        self._ops.append(("xack", (name, groupname, *ids), {}))
        return self

    def execute(self) -> list[Any]:
        results: list[Any] = []
        for op, args, kwargs in self._ops:
            results.append(getattr(self._backend, op)(*args, **kwargs))
        self._ops.clear()
        return results


class FakeValkeyStreams:
    """Thread-safe in-memory Valkey Streams implementation for testing consumer groups, PEL, and DLQ."""

    def __init__(self, *, fail_ping: bool = False, fail_xadd: bool = False) -> None:
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._streams: dict[str, list[tuple[str, dict[str, str]]]] = {}
        self._seq: dict[str, int] = {}
        self._groups: dict[tuple[str, str], dict[str, Any]] = {}
        self.fail_ping = fail_ping
        self.fail_xadd = fail_xadd

    def ping(self) -> bool:
        if self.fail_ping:
            raise ConnectionError("Valkey connection refused")
        return True

    def close(self) -> None:
        return None

    def pipeline(self) -> _FakePipeline:
        return _FakePipeline(self)

    def xgroup_create(self, name: str, groupname: str, id: str = "0", mkstream: bool = False) -> bool:
        with self._lock:
            key = (name, groupname)
            if key in self._groups:
                raise RuntimeError("BUSYGROUP Consumer Group name already exists")
            if mkstream:
                self._streams.setdefault(name, [])
            elif name not in self._streams:
                raise RuntimeError("ERR The XGROUP subcommand requires the key to exist")
            last_idx = len(self._streams[name]) if id == "$" else 0
            self._groups[key] = {
                "next_idx": last_idx,
                "pel": {},  # entry_id -> {consumer, delivered_at_ms, times_delivered, fields}
            }
            return True

    def xadd(self, name: str, fields: dict[str, str], **_kwargs: Any) -> str:
        if self.fail_xadd:
            raise ConnectionError("Valkey XADD connection lost")
        with self._cond:
            seq = self._seq.get(name, 0) + 1
            self._seq[name] = seq
            entry_id = f"{int(time.time() * 1000)}-{seq}"
            copied = {str(k): str(v) for k, v in fields.items()}
            self._streams.setdefault(name, []).append((entry_id, copied))
            self._cond.notify_all()
            return entry_id

    def xreadgroup(
        self,
        groupname: str,
        consumername: str,
        streams: dict[str, str],
        count: int | None = None,
        block: int | None = None,
    ) -> list[tuple[str, list[tuple[str, dict[str, str]]]]]:
        deadline = time.monotonic() + (block / 1000.0) if block else 0.0
        limit = count or 100
        while True:
            with self._cond:
                results: list[tuple[str, list[tuple[str, dict[str, str]]]]] = []
                now_ms = int(time.monotonic() * 1000)
                for stream_name, start_id in streams.items():
                    group = self._groups.get((stream_name, groupname))
                    if group is None:
                        raise RuntimeError("NOGROUP No such key or consumer group")
                    delivered: list[tuple[str, dict[str, str]]] = []
                    if start_id == ">":
                        entries = self._streams.get(stream_name, [])
                        idx = group["next_idx"]
                        while idx < len(entries) and len(delivered) < limit:
                            eid, fields = entries[idx]
                            idx += 1
                            group["pel"][eid] = {
                                "consumer": consumername,
                                "delivered_at_ms": now_ms,
                                "times_delivered": 1,
                                "fields": dict(fields),
                            }
                            delivered.append((eid, dict(fields)))
                        group["next_idx"] = idx
                    else:
                        min_key = (0, 0) if start_id == "0" else self._stream_id_key(start_id)
                        for eid, meta in sorted(group["pel"].items(), key=lambda pair: self._stream_id_key(pair[0])):
                            if (
                                meta["consumer"] == consumername
                                and self._stream_id_key(eid) > min_key
                                and len(delivered) < limit
                            ):
                                delivered.append((eid, dict(meta["fields"])))
                    if delivered:
                        results.append((stream_name, delivered))
                if results or not block:
                    return results
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return []
                self._cond.wait(timeout=remaining)

    def xack(self, name: str, groupname: str, *ids: str) -> int:
        with self._lock:
            group = self._groups.get((name, groupname))
            if group is None:
                return 0
            acked = 0
            for eid in ids:
                if eid in group["pel"]:
                    del group["pel"][eid]
                    acked += 1
            return acked

    def xautoclaim(
        self,
        name: str,
        groupname: str,
        consumername: str,
        min_idle_time: int,
        start_id: str = "0-0",
        count: int = 100,
    ) -> list[Any]:
        with self._lock:
            group = self._groups.get((name, groupname))
            if group is None:
                return ["0-0", [], []]
            now_ms = int(time.monotonic() * 1000)
            claimed: list[tuple[str, dict[str, str]]] = []
            for eid, meta in list(group["pel"].items()):
                if len(claimed) >= count:
                    break
                idle_ms = now_ms - int(meta["delivered_at_ms"])
                if idle_ms >= min_idle_time:
                    meta["consumer"] = consumername
                    meta["delivered_at_ms"] = now_ms
                    meta["times_delivered"] = int(meta["times_delivered"]) + 1
                    claimed.append((eid, dict(meta["fields"])))
            return ["0-0", claimed, []]

    @staticmethod
    def _stream_id_key(entry_id: str) -> tuple[int, int]:
        ms_part, sep, seq_part = entry_id.partition("-")
        if sep and ms_part.isdigit() and seq_part.isdigit():
            return int(ms_part), int(seq_part)
        return (0, 0)

    def xpending_range(
        self,
        name: str,
        groupname: str,
        min: str = "-",
        max: str = "+",
        count: int = 100,
    ) -> list[dict[str, Any]]:
        with self._lock:
            group = self._groups.get((name, groupname))
            if group is None:
                return []
            now_ms = int(time.monotonic() * 1000)
            min_key = None if min == "-" else self._stream_id_key(min)
            max_key = None if max == "+" else self._stream_id_key(max)
            out: list[dict[str, Any]] = []
            for eid, meta in sorted(group["pel"].items(), key=lambda pair: self._stream_id_key(pair[0])):
                eid_key = self._stream_id_key(eid)
                if min_key is not None and eid_key < min_key:
                    continue
                if max_key is not None and eid_key > max_key:
                    continue
                out.append(
                    {
                        "message_id": eid,
                        "consumer": meta["consumer"],
                        "time_since_delivered": now_ms - int(meta["delivered_at_ms"]),
                        "times_delivered": int(meta["times_delivered"]),
                    }
                )
                if len(out) >= count:
                    break
            return out

    def xrange(self, name: str) -> list[tuple[str, dict[str, str]]]:
        with self._lock:
            return [(eid, dict(fields)) for eid, fields in self._streams.get(name, [])]

    def pending_count(self, name: str, groupname: str) -> int:
        with self._lock:
            group = self._groups.get((name, groupname))
            return len(group["pel"]) if group else 0


# ---------------------------------------------------------------------------------------------- Fixtures & helpers
@pytest.fixture
def env(tmp_path, monkeypatch):
    cfg_dir = tmp_path / "ws"
    shutil.copytree(SAMPLE_DATA / MM, cfg_dir / MM)
    monkeypatch.setenv("WORKSPACE_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("LOCAL_TRACE_DIR", str(tmp_path / "traces"))
    monkeypatch.setenv("MESSENGER_APP_SECRET", APP_SECRET)
    monkeypatch.setenv("MESSENGER_VERIFY_TOKEN", "test-verify-token")  # pragma: allowlist secret
    monkeypatch.delenv("VALKEY_URL", raising=False)
    core_config.get_settings.cache_clear()
    yield tmp_path
    fanpage.close_graph_client()
    fanpage.close_all_stores()
    set_messenger_queue(None)
    core_config.get_settings.cache_clear()


def _signed_post(client: TestClient, payload: dict[str, Any]) -> Any:
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    sig = "sha256=" + hmac.new(APP_SECRET.encode(), raw, hashlib.sha256).hexdigest()
    return client.post(
        WEBHOOK_PATH,
        content=raw,
        headers={"Content-Type": "application/json", "X-Hub-Signature-256": sig},
    )


def _batch_payload(count: int, *, same_psid: bool = False, prefix: str = "m") -> dict[str, Any]:
    messaging = []
    for i in range(count):
        psid = PSID if same_psid else f"700100200300{i:04d}"
        messaging.append(
            {
                "sender": {"id": psid},
                "recipient": {"id": MM_PAGE},
                "timestamp": 1764400000000 + i,
                "message": {"mid": f"{prefix}_{i}", "text": f"msg-{i}"},
            }
        )
    return {
        "object": "page",
        "entry": [{"id": MM_PAGE, "time": 1764400000000, "messaging": messaging}],
    }


def _make_review(
    workspace_id: str,
    session_id: str,
    run_id: str,
    customer_message: str,
    draft_reply: str,
    reason: str,
) -> Review:
    return Review(
        review_id=new_review_id(),
        workspace_id=workspace_id,
        session_id=session_id,
        run_id=run_id,
        customer_message=customer_message,
        draft_reply=draft_reply,
        reason=reason,
        status=ReviewStatus.PENDING.value,
    )


def _backdate(workspace_id: str, psid: str, hours: float) -> None:
    default_ticket_service().store.record_inbound(
        workspace_id,
        messenger.conversation_id_for(psid),
        Channel.MESSENGER,
        datetime.now(UTC) - timedelta(hours=hours),
    )


# ---------------------------------------------------------------------------- 1. Valkey enqueue & concurrency
def test_valkey_stream_processes_distinct_conversations_concurrently_without_storing_tokens():
    fake_valkey = FakeValkeyStreams()
    processed: list[str] = []
    lock = threading.Lock()

    def slow_handler(ws: str, event: InboundEvent, _orch_for: Any) -> None:
        time.sleep(0.08)
        with lock:
            processed.append(event.psid)

    queue = MessengerJobQueue(
        command_client=fake_valkey,
        worker_concurrency=10,
        block_ms=50,
        webhook_handler=slow_handler,
    )
    queue.start_sync()
    try:
        assert queue.mode == QueueMode.VALKEY
        items = [(MM, InboundEvent(MM_PAGE, f"psid-{i}", EventKind.TEXT, f"hello {i}", f"mid-{i}")) for i in range(10)]
        t0 = time.perf_counter()
        enqueued = queue.enqueue_webhook_batch(items)
        assert enqueued == 10

        # Inspect raw Valkey stream entries: no token or secret field may exist.
        stream_entries = fake_valkey.xrange(queue.stream_key)
        assert len(stream_entries) == 10
        serialized = json.dumps(stream_entries)
        assert PAGE_TOKEN not in serialized
        assert "token" not in serialized.lower()

        deadline = time.monotonic() + 3.0
        while len(processed) < 10 and time.monotonic() < deadline:
            time.sleep(0.01)
        elapsed = time.perf_counter() - t0
        assert len(processed) == 10
        # 10 x 80ms sequentially would be >= 800ms; concurrent should finish well under 450ms.
        assert elapsed < 0.45, f"Expected concurrent execution, took {elapsed:.3f}s"
        assert queue.wait_idle(timeout=2.0)
        assert fake_valkey.pending_count(queue.stream_key, queue.group_name) == 0
    finally:
        queue.stop_sync()


# ---------------------------------------------------------------------------- 2. Per-conversation FIFO ordering
def test_per_conversation_fifo_ordering_preserved_while_distinct_conversations_run_concurrently():
    fake_valkey = FakeValkeyStreams()
    same_order: list[str] = []
    overlap_detected = False
    in_same_conv = False
    other_started = threading.Event()
    same_first_started = threading.Event()
    lock = threading.Lock()

    def ordered_handler(_ws: str, event: InboundEvent, _orch_for: Any) -> None:
        nonlocal overlap_detected, in_same_conv
        if event.psid == "psid-same":
            with lock:
                if in_same_conv:
                    overlap_detected = True
                in_same_conv = True
            if event.text == "m0":
                same_first_started.set()
            time.sleep(0.03)
            with lock:
                same_order.append(event.text)
                in_same_conv = False
        else:
            same_first_started.wait(timeout=1.0)
            other_started.set()
            time.sleep(0.01)

    queue = MessengerJobQueue(
        command_client=fake_valkey,
        worker_concurrency=4,
        block_ms=50,
        webhook_handler=ordered_handler,
    )
    queue.start_sync()
    try:
        items = [
            (MM, InboundEvent(MM_PAGE, "psid-same", EventKind.TEXT, f"m{i}", f"mid-same-{i}")) for i in range(5)
        ] + [(MM, InboundEvent(MM_PAGE, "psid-other", EventKind.TEXT, "other", "mid-other"))]
        queue.enqueue_webhook_batch(items)

        deadline = time.monotonic() + 3.0
        while (len(same_order) < 5 or not other_started.is_set()) and time.monotonic() < deadline:
            time.sleep(0.01)

        assert same_order == ["m0", "m1", "m2", "m3", "m4"]
        assert overlap_detected is False
        assert other_started.is_set()
    finally:
        queue.stop_sync()


# ---------------------------------------------------------------------------------------------- 3. Restart recovery
def test_unacknowledged_valkey_entries_recover_after_worker_restart():
    fake_valkey = FakeValkeyStreams()
    fake_valkey.xgroup_create("messenger:jobs", "messenger-workers", id="0", mkstream=True)

    # Enqueue a job and simulate Worker 1 reading it and crashing before XACK.
    job = MessengerJob.for_webhook_event(
        MM,
        InboundEvent(MM_PAGE, PSID, EventKind.TEXT, "survives restart", "mid-restart-1"),
    )
    fake_valkey.xadd("messenger:jobs", job.to_stream_fields())
    read = fake_valkey.xreadgroup("messenger-workers", "dead-worker-1", {"messenger:jobs": ">"}, count=1)
    assert len(read) == 1
    assert fake_valkey.pending_count("messenger:jobs", "messenger-workers") == 1

    # Wait past claim_idle_ms (50ms) and start Worker 2 on the same group.
    time.sleep(0.07)
    recovered: list[str] = []

    def recover_handler(_ws: str, event: InboundEvent, _orch_for: Any) -> None:
        recovered.append(event.text)

    worker2 = MessengerJobQueue(
        command_client=fake_valkey,
        consumer_name="recovered-worker-2",
        claim_idle_ms=50,
        block_ms=50,
        webhook_handler=recover_handler,
    )
    worker2.start_sync()
    try:
        deadline = time.monotonic() + 2.0
        while not recovered and time.monotonic() < deadline:
            time.sleep(0.01)
        assert recovered == ["survives restart"]
        assert worker2.wait_idle(timeout=2.0)
        assert fake_valkey.pending_count("messenger:jobs", "messenger-workers") == 0
    finally:
        worker2.stop_sync()


# ---------------------------------------------------------------------------- 4. Dead-letter & terminal timeout
def test_repeated_failures_route_to_dlq_and_terminal_send_timeout_is_not_retried(env, monkeypatch):
    fake_valkey = FakeValkeyStreams()
    attempts = {"count": 0}

    def always_fail(_ws: str, _event: InboundEvent, _orch_for: Any) -> None:
        attempts["count"] += 1
        raise RuntimeError("transient worker crash")

    queue = MessengerJobQueue(
        command_client=fake_valkey,
        max_retries=3,
        block_ms=40,
        webhook_handler=always_fail,
    )
    queue.start_sync()
    try:
        queue.enqueue_webhook_batch([(MM, InboundEvent(MM_PAGE, PSID, EventKind.TEXT, "boom", "mid-dlq-1"))])
        deadline = time.monotonic() + 3.0
        while len(fake_valkey.xrange(queue.dlq_stream_key)) < 1 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert attempts["count"] == 3
        dlq_entries = fake_valkey.xrange(queue.dlq_stream_key)
        assert len(dlq_entries) == 1
        _, dlq_fields = dlq_entries[0]
        assert dlq_fields["error_type"] == "RuntimeError"
        assert dlq_fields["attempts"] == "3"
        assert fake_valkey.pending_count(queue.stream_key, queue.group_name) == 0
    finally:
        queue.stop_sync()

    # Now verify a ReadTimeout after Meta Send API is acknowledged once (NOT retried).
    fanpage.save(MM, FanpageUpdate(page_id=MM_PAGE, page_access_token=PAGE_TOKEN))
    _backdate(MM, PSID, hours=1)
    send_calls = {"n": 0}

    def timeout_transport(request: httpx.Request) -> httpx.Response:
        send_calls["n"] += 1
        raise httpx.ReadTimeout("timed out after send", request=request)

    monkeypatch.setattr(
        fanpage,
        "graph_client",
        lambda: httpx.Client(base_url="https://graph.test/v24.0", transport=httpx.MockTransport(timeout_transport)),
    )
    outcome = messenger.send_text(MM, PSID, "no duplicate", kind=SendKind.MANUAL)
    assert outcome.status == SendStatus.FAILED and outcome.reason == SendReason.NETWORK_ERROR
    assert send_calls["n"] == 1  # ReadTimeout is NEVER retried


# ---------------------------------------------------------------------------- 5. 24h window expiry while queued
def test_queued_review_delivery_blocks_when_24h_window_expires_before_execution(env):
    fanpage.save(MM, FanpageUpdate(page_id=MM_PAGE, page_access_token=PAGE_TOKEN))
    conv = messenger.conversation_id_for(PSID)
    store = ReviewStore(env / "reviews.db")
    review = store.create(_make_review(MM, conv, "run-r1", "khách hỏi", "draft", "reason"))
    store.decide(review.review_id, ReviewStatus.APPROVED, "Dạ shop hỗ trợ ạ.")

    orch = SimpleNamespace(
        reviews=store,
        take_updates=lambda sid: store.take_undelivered(MM, sid),
    )

    fake_valkey = FakeValkeyStreams()
    fake_valkey.xgroup_create("messenger:jobs", "messenger-workers", id="0", mkstream=True)

    # Enqueue while window is still open (1 hour ago).
    _backdate(MM, PSID, hours=1)
    job = MessengerJob.for_review_delivery(MM, conv, review_id=review.review_id)
    fake_valkey.xadd("messenger:jobs", job.to_stream_fields())

    # Before worker executes, 24h window expires!
    _backdate(MM, PSID, hours=25)

    queue = MessengerJobQueue(
        command_client=fake_valkey,
        block_ms=40,
        orchestrator_for=lambda _ws: orch,
    )
    queue.start_sync()
    try:
        deadline = time.monotonic() + 2.0
        while (
            fake_valkey.pending_count(queue.stream_key, queue.group_name) > 0 or not fanpage.get_view(MM).recent_sends
        ):
            if time.monotonic() >= deadline:
                break
            time.sleep(0.01)
        assert queue.wait_idle(timeout=2.0)
        sends = fanpage.get_view(MM).recent_sends
        assert len(sends) == 1
        assert sends[0].status == "blocked"
        assert sends[0].reason == "OUTSIDE_24H_WINDOW"
        # Review stays undelivered so it is not lost.
        saved_review = store.get(review.review_id)
        assert saved_review is not None and saved_review.delivered is False
    finally:
        queue.stop_sync()


# ---------------------------------------------------------------------------------------------- 6. Fail-open fallback
def test_fail_open_fallback_when_valkey_unset_unreachable_or_xadd_fails():
    # Case A: VALKEY_URL unset
    done_a: list[str] = []
    q_unset = MessengerJobQueue(
        valkey_url=None,
        worker_concurrency=4,
        webhook_handler=lambda _ws, ev, _o: done_a.append(ev.mid),
    )
    q_unset.start_sync()
    try:
        assert q_unset.mode == QueueMode.IN_PROCESS
        q_unset.enqueue_webhook_batch([(MM, InboundEvent(MM_PAGE, PSID, EventKind.TEXT, "hi", "m-unset"))])
        assert q_unset.wait_idle(timeout=2.0)
        assert done_a == ["m-unset"]
    finally:
        q_unset.stop_sync()

    # Case B: Valkey unreachable at startup
    done_b: list[str] = []
    q_down = MessengerJobQueue(
        command_client=FakeValkeyStreams(fail_ping=True),
        worker_concurrency=4,
        webhook_handler=lambda _ws, ev, _o: done_b.append(ev.mid),
    )
    q_down.start_sync()
    try:
        assert q_down.mode == QueueMode.IN_PROCESS
        q_down.enqueue_webhook_batch([(MM, InboundEvent(MM_PAGE, PSID, EventKind.TEXT, "hi", "m-down"))])
        assert q_down.wait_idle(timeout=2.0)
        assert done_b == ["m-down"]
    finally:
        q_down.stop_sync()

    # Case C: Valkey XADD fails at runtime -> fails open to in-process pool
    done_c: list[str] = []
    flaky_valkey = FakeValkeyStreams(fail_ping=False, fail_xadd=False)
    q_flaky = MessengerJobQueue(
        command_client=flaky_valkey,
        worker_concurrency=4,
        block_ms=40,
        webhook_handler=lambda _ws, ev, _o: done_c.append(ev.mid),
    )
    q_flaky.start_sync()
    try:
        assert q_flaky.mode == QueueMode.VALKEY
        flaky_valkey.fail_xadd = True
        assert q_flaky.enqueue_webhook_batch([(MM, InboundEvent(MM_PAGE, PSID, EventKind.TEXT, "hi", "m-flaky"))]) == 1
        assert q_flaky.wait_idle(timeout=2.0)
        assert done_c == ["m-flaky"]
    finally:
        q_flaky.stop_sync()


# ---------------------------------------------------------------------------- 7. Non-blocking HTTP endpoints
def test_webhook_and_staff_review_endpoints_return_immediately_when_queue_running(env, monkeypatch):
    fanpage.save(MM, FanpageUpdate(page_id=MM_PAGE, page_access_token=PAGE_TOKEN))
    handled_webhooks: list[str] = []
    delivered_reviews: list[str] = []
    release_workers = threading.Event()

    def slow_webhook_handler(_ws: str, event: InboundEvent, _orch_for: Any) -> None:
        assert release_workers.wait(timeout=5.0)
        handled_webhooks.append(event.psid)

    def slow_review_handler(_ws: str, session_id: str, _orch: Any) -> None:
        assert release_workers.wait(timeout=5.0)
        delivered_reviews.append(session_id)

    fake_valkey = FakeValkeyStreams()
    queue = MessengerJobQueue(
        command_client=fake_valkey,
        worker_concurrency=10,
        block_ms=40,
        webhook_handler=slow_webhook_handler,
        review_handler=slow_review_handler,
    )
    queue.start_sync()
    set_messenger_queue(queue)

    try:
        client = TestClient(app)
        # Warm up TestClient/app cold-start (middleware stack & lazy imports) before timing.
        client.get("/health/live")

        t0 = time.perf_counter()
        res = _signed_post(client, _batch_payload(10, same_psid=False, prefix="nb"))
        webhook_ms = (time.perf_counter() - t0) * 1000
        assert res.status_code == 200
        assert res.json() == {"status": "ok", "accepted": 10, "duplicates": 0, "unrouted": 0}
        # Must return before gated workers complete (never block on worker execution)
        assert handled_webhooks == []
        assert webhook_ms < 1000.0, f"Webhook blocked for {webhook_ms:.1f}ms"

        # Staff review decision on a Messenger session also returns immediately
        conv = messenger.conversation_id_for(PSID)
        store = ReviewStore(env / "reviews_ep.db")
        rev = store.create(_make_review(MM, conv, "run-ep-1", "hỏi", "nháp", "reason"))

        class _FakeOrch:
            reviews = store

            def decide(self, review_id: str, decision: str, reply: str | None, note: str) -> Any:
                store.decide(review_id, ReviewStatus.APPROVED, reply or rev.draft_reply, note)
                return store.get(review_id)

        monkeypatch.setattr(chat_ep, "get_orchestrator", lambda _ws: _FakeOrch())
        t1 = time.perf_counter()
        rev_res = client.post(
            f"/api/v1/staff/reviews/{rev.review_id}/decision",
            headers={"X-Workspace-ID": MM},
            json={"decision": "approve", "note": "ok"},
        )
        review_ms = (time.perf_counter() - t1) * 1000
        assert rev_res.status_code == 200
        assert delivered_reviews == []
        assert review_ms < 1000.0, f"Review decision blocked for {review_ms:.1f}ms"

        # Release gated workers and wait for async workers to finish both
        release_workers.set()
        deadline = time.monotonic() + 3.0
        while (len(handled_webhooks) < 10 or len(delivered_reviews) < 1) and time.monotonic() < deadline:
            time.sleep(0.01)
        assert len(handled_webhooks) == 10
        assert delivered_reviews == [conv]
    finally:
        release_workers.set()
        queue.stop_sync()
        set_messenger_queue(None)


# ---------------------------------------------------------------------------- 8. WAL FanpageStore & list_undelivered
def test_fanpage_store_wal_mode_persistent_connection_and_batched_ops(env):
    store = fanpage.get_store()
    journal_mode = store._run(lambda db: db.execute("PRAGMA journal_mode").fetchone()[0], write=False)
    busy_timeout = store._run(lambda db: db.execute("PRAGMA busy_timeout").fetchone()[0], write=False)
    synchronous = store._run(lambda db: db.execute("PRAGMA synchronous").fetchone()[0], write=False)
    assert str(journal_mode).lower() == "wal"
    assert int(busy_timeout) == 5000
    assert int(synchronous) == 1  # NORMAL

    conn_id_1 = id(store._conn)
    fanpage.save(MM, FanpageUpdate(page_id=MM_PAGE, page_access_token=PAGE_TOKEN))
    conn_id_2 = id(store._conn)
    assert conn_id_1 == conn_id_2

    # Batched intake with in-batch duplicate mid
    payload = _batch_payload(3, same_psid=False, prefix="dup")
    payload["entry"][0]["messaging"].append(payload["entry"][0]["messaging"][0])
    batch = messenger.intake(payload)
    assert len(batch.accepted) == 3
    assert batch.duplicates == 1
    assert batch.unrouted == 0

    # Session-scoped ReviewStore.list_undelivered avoids scanning 200 workspace reviews
    rstore = ReviewStore(env / "reviews_scoped.db")
    conv_a = messenger.conversation_id_for("111")
    conv_b = messenger.conversation_id_for("222")
    r_a1 = rstore.create(_make_review(MM, conv_a, "run-a1", "m1", "d1", "r"))
    rstore.create(_make_review(MM, conv_a, "run-a2", "m2", "d2", "r"))
    r_b1 = rstore.create(_make_review(MM, conv_b, "run-b1", "m3", "d3", "r"))
    rstore.decide(r_a1.review_id, ReviewStatus.APPROVED, "ok-a1")
    rstore.decide(r_b1.review_id, ReviewStatus.APPROVED, "ok-b1")
    # r_a2 remains pending; only r_a1 should appear for conv_a
    undelivered_a = rstore.list_undelivered(MM, conv_a)
    assert [r.review_id for r in undelivered_a] == [r_a1.review_id]
    saved_a1 = rstore.get(r_a1.review_id)
    assert saved_a1 is not None and saved_a1.delivered is False  # read-only!


# ---------------------------------------------------------------------------- 9. Pooled HTTP & single-per-turn creds
def test_pooled_graph_client_and_single_credential_fetch_per_turn(env, monkeypatch):
    fanpage.save(MM, FanpageUpdate(page_id=MM_PAGE, page_access_token=PAGE_TOKEN))

    c1 = fanpage.get_shared_graph_client()
    c2 = fanpage.get_shared_graph_client()
    assert c1 is c2
    fanpage.close_graph_client()
    assert c1.is_closed
    c3 = fanpage.get_shared_graph_client()
    assert c3 is not c1 and not c3.is_closed

    # Track page_credentials calls during a full Messenger turn (greeting + typing_on + reply = 3 Meta calls)
    cred_calls = {"n": 0}
    real_creds = fanpage.page_credentials

    def counted_creds(ws: str) -> tuple[str | None, str | None]:
        cred_calls["n"] += 1
        return real_creds(ws)

    monkeypatch.setattr(fanpage, "page_credentials", counted_creds)
    requests_seen: list[str] = []

    def ok_transport(request: httpx.Request) -> httpx.Response:
        requests_seen.append(request.url.path)
        return httpx.Response(200, json={"message_id": f"m_{len(requests_seen)}"})

    monkeypatch.setattr(
        fanpage,
        "graph_client",
        lambda: httpx.Client(base_url="https://graph.test/v24.0", transport=httpx.MockTransport(ok_transport)),
    )

    fake_orch = SimpleNamespace(
        handle=lambda message, session_id, run_id=None: SimpleNamespace(reply="Xin chào ạ", run_id=run_id or "run-1")
    )
    event = InboundEvent(MM_PAGE, PSID, EventKind.TEXT, "Chào shop", "mid-cred-1")
    outcome = messenger.handle_event(MM, event, lambda _ws: fake_orch)
    assert outcome is not None and outcome.sent
    assert len(requests_seen) == 3  # greeting + typing_on + reply
    assert cred_calls["n"] == 1  # fetched and unsealed exactly once for the entire turn!


# ------------------------------------------------------------ 10. Correlation serialization, latency, stats & real DLQ
def test_messenger_job_stream_fields_round_trip_correlation_and_accept_legacy_entries():
    req_tok = request_id_var.set("req-meta-123")
    tr_tok = trace_id_var.set("run-trace-456")
    try:
        wh_job = MessengerJob.for_webhook_event(
            MM,
            InboundEvent(MM_PAGE, PSID, EventKind.TEXT, "xin chào", "mid-corr-1"),
        )
        rv_job = MessengerJob.for_review_delivery(MM, messenger.conversation_id_for(PSID), review_id="rev-99")
    finally:
        trace_id_var.reset(tr_tok)
        request_id_var.reset(req_tok)

    assert wh_job.request_id == "req-meta-123"
    assert wh_job.trace_id == "run-trace-456"
    assert rv_job.request_id == "req-meta-123"
    assert rv_job.trace_id == "run-trace-456"

    wh_fields = wh_job.to_stream_fields()
    assert wh_fields["request_id"] == "req-meta-123"
    assert wh_fields["trace_id"] == "run-trace-456"
    assert MessengerJob.from_stream_fields(wh_fields) == wh_job

    rv_fields = rv_job.to_stream_fields()
    assert rv_fields["request_id"] == "req-meta-123"
    assert rv_fields["trace_id"] == "run-trace-456"
    assert MessengerJob.from_stream_fields(rv_fields) == rv_job

    # Legacy Valkey stream entries without request_id or trace_id must deserialize cleanly.
    legacy_fields = {
        "job_type": "webhook_event",
        "workspace_id": MM,
        "conversation_id": messenger.conversation_id_for(PSID),
        "page_id": MM_PAGE,
        "psid": PSID,
        "kind": "text",
        "text": "legacy message",
        "mid": "mid-legacy-1",
        "attempt": "1",
        "enqueued_at": "2026-01-01T00:00:00+00:00",
    }
    legacy_job = MessengerJob.from_stream_fields(legacy_fields)
    assert legacy_job.request_id == ""
    assert legacy_job.trace_id == ""
    assert legacy_job.workspace_id == MM


def test_messenger_queue_binds_correlation_emits_latency_and_tracks_stats(caplog):
    import logging

    observed_ctx: list[tuple[str | None, str | None, str | None]] = []

    def inspecting_handler(_ws: str, _event: InboundEvent, _orch_for: Any) -> None:
        observed_ctx.append((request_id_var.get(), workspace_id_var.get(), trace_id_var.get()))

    queue = MessengerJobQueue(
        valkey_url=None,
        worker_concurrency=1,
        max_in_process_jobs=1,
        webhook_handler=inspecting_handler,
    )
    queue.start_sync()
    try:
        with caplog.at_level(logging.INFO, logger="services.messenger_queue"):
            # Job 1 with explicit correlation context
            req_tok = request_id_var.set("req-q-1")
            tr_tok = trace_id_var.set("trace-q-1")
            try:
                assert (
                    queue.enqueue_webhook_batch([(MM, InboundEvent(MM_PAGE, PSID, EventKind.TEXT, "one", "m-1"))]) == 1
                )
            finally:
                trace_id_var.reset(tr_tok)
                request_id_var.reset(req_tok)
            assert queue.wait_idle(timeout=2.0)

            # Job 2 on the same single worker thread with no correlation context -> must NOT leak job 1 context
            assert queue.enqueue_webhook_batch([(MM, InboundEvent(MM_PAGE, PSID, EventKind.TEXT, "two", "m-2"))]) == 1
            assert queue.wait_idle(timeout=2.0)

        assert observed_ctx == [
            ("req-q-1", MM, "trace-q-1"),
            (None, MM, None),
        ]
        assert request_id_var.get() is None
        assert workspace_id_var.get() is None
        assert trace_id_var.get() is None

        completed_records = [r for r in caplog.records if "Messenger queue job completed" in r.getMessage()]
        assert len(completed_records) == 2
        for rec in completed_records:
            assert getattr(rec, "queue_wait_ms", None) is not None
            assert getattr(rec, "exec_duration_ms", None) is not None

        stats = queue.stats()
        assert stats.mode == "in_process"
        assert stats.running is True
        assert stats.enqueued == 2
        assert stats.succeeded == 2
        assert stats.retried == 0
        assert stats.dead_lettered == 0
        assert stats.dropped == 0
        assert stats.pending == 0
    finally:
        queue.stop_sync()

    stopped_stats = queue.stats()
    assert stopped_stats.running is False
    # Enqueuing while stopped drops bounded in-process jobs and increments dropped counter.
    assert queue.enqueue_webhook_batch([(MM, InboundEvent(MM_PAGE, PSID, EventKind.TEXT, "three", "m-3"))]) == 0
    assert queue.stats().dropped == 1


def test_real_handle_event_retries_retryable_error_to_dlq_and_acks_post_send_read_timeout_once(env, monkeypatch):
    fanpage.save(MM, FanpageUpdate(page_id=MM_PAGE, page_access_token=PAGE_TOKEN))

    # Part A: Retryable unhandled exception inside messenger.handle_event retries up to max_retries then routes to DLQ.
    fake_valkey = FakeValkeyStreams()
    attempts = {"n": 0}

    def failing_record_inbound(*_args: Any, **_kwargs: Any) -> None:
        attempts["n"] += 1
        raise RuntimeError("transient sqlite busy")

    fake_ticket_svc = SimpleNamespace(
        store=SimpleNamespace(last_inbound=lambda _ws, _conv: datetime.now(UTC)),
        record_inbound=failing_record_inbound,
    )
    with monkeypatch.context() as mp:
        mp.setattr(messenger, "default_ticket_service", lambda: fake_ticket_svc)

        queue = MessengerJobQueue(
            command_client=fake_valkey,
            max_retries=3,
            block_ms=40,
            # Explicitly use the real messenger.handle_event handler!
            webhook_handler=messenger.handle_event,
        )
        queue.start_sync()
        try:
            req_tok = request_id_var.set("req-dlq-real-1")
            try:
                assert (
                    queue.enqueue_webhook_batch(
                        [(MM, InboundEvent(MM_PAGE, PSID, EventKind.TEXT, "retry me", "mid-r-1"))]
                    )
                    == 1
                )
            finally:
                request_id_var.reset(req_tok)

            deadline = time.monotonic() + 3.0
            while len(fake_valkey.xrange(queue.dlq_stream_key)) < 1 and time.monotonic() < deadline:
                time.sleep(0.01)

            assert attempts["n"] == 3
            dlq_entries = fake_valkey.xrange(queue.dlq_stream_key)
            assert len(dlq_entries) == 1
            _, dlq_fields = dlq_entries[0]
            assert dlq_fields["error_type"] == "RuntimeError"
            assert dlq_fields["attempts"] == "3"
            assert dlq_fields["request_id"] == "req-dlq-real-1"
            assert PAGE_TOKEN not in json.dumps(dlq_fields)
            assert fake_valkey.pending_count(queue.stream_key, queue.group_name) == 0

            stats = queue.stats()
            assert stats.enqueued == 1
            assert stats.retried == 2
            assert stats.dead_lettered == 1
            assert stats.succeeded == 0
        finally:
            queue.stop_sync()

    # Part B: Post-send httpx.ReadTimeout inside real messenger.handle_event acknowledges once WITHOUT retry.
    fanpage.save(MM, FanpageUpdate(page_id=MM_PAGE, page_access_token=PAGE_TOKEN))
    _backdate(MM, PSID, hours=1)

    send_calls = {"n": 0}

    def timeout_transport(request: httpx.Request) -> httpx.Response:
        if request.content and b"typing_on" in request.content:
            return httpx.Response(200, json={"result": "ok"})
        send_calls["n"] += 1
        raise httpx.ReadTimeout("timed out after Meta received message", request=request)

    monkeypatch.setattr(
        fanpage,
        "graph_client",
        lambda: httpx.Client(base_url="https://graph.test/v24.0", transport=httpx.MockTransport(timeout_transport)),
    )
    fake_orch = SimpleNamespace(
        handle=lambda message, session_id, run_id=None: SimpleNamespace(
            reply="Dạ shop đã nhận ạ",
            run_id=run_id or "run-timeout-1",
        )
    )

    fake_valkey_2 = FakeValkeyStreams()
    queue2 = MessengerJobQueue(
        command_client=fake_valkey_2,
        max_retries=3,
        block_ms=40,
        orchestrator_for=lambda _ws: fake_orch,
        webhook_handler=messenger.handle_event,
    )
    queue2.start_sync()
    try:
        assert (
            queue2.enqueue_webhook_batch([(MM, InboundEvent(MM_PAGE, PSID, EventKind.TEXT, "timeout me", "mid-t-1"))])
            == 1
        )
        deadline = time.monotonic() + 3.0
        while queue2.stats().succeeded < 1 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert queue2.wait_idle(timeout=2.0)
        assert send_calls["n"] == 1
        assert fake_valkey_2.pending_count(queue2.stream_key, queue2.group_name) == 0
        assert fake_valkey_2.xrange(queue2.dlq_stream_key) == []
        stats2 = queue2.stats()
        assert stats2.succeeded == 1
        assert stats2.retried == 0
        assert stats2.dead_lettered == 0
    finally:
        queue2.stop_sync()


def test_webhook_background_tasks_fallback_suppresses_errors(env, monkeypatch):
    fanpage.save(MM, FanpageUpdate(page_id=MM_PAGE, page_access_token=PAGE_TOKEN))
    # Ensure queue is not running so webhook.py uses BackgroundTasks fallback.
    set_messenger_queue(None)

    def boom_record_inbound(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("background fallback db failure")

    fake_ticket_svc = SimpleNamespace(
        store=SimpleNamespace(last_inbound=lambda _ws, _conv: datetime.now(UTC)),
        record_inbound=boom_record_inbound,
    )
    monkeypatch.setattr(messenger, "default_ticket_service", lambda: fake_ticket_svc)

    client = TestClient(app)
    res = _signed_post(client, _batch_payload(1, same_psid=True, prefix="bg-safe"))
    assert res.status_code == 200
    assert res.json()["accepted"] == 1


def test_in_process_and_valkey_unhandled_failures_increment_failed_counter():
    def always_boom(_ws: str, _event: InboundEvent, _orch_for: Any) -> None:
        raise RuntimeError("unhandled in-process worker failure")

    # 1. IN_PROCESS mode: work.entry_id is None, failed counter must still increment monotonically.
    in_proc_queue = MessengerJobQueue(
        valkey_url=None,
        worker_concurrency=1,
        webhook_handler=always_boom,
    )
    in_proc_queue.start_sync()
    try:
        assert in_proc_queue.mode == QueueMode.IN_PROCESS
        items = [
            (MM, InboundEvent(MM_PAGE, PSID, EventKind.TEXT, "fail-1", "mid-fail-1")),
            (MM, InboundEvent(MM_PAGE, PSID, EventKind.TEXT, "fail-2", "mid-fail-2")),
        ]
        assert in_proc_queue.enqueue_webhook_batch(items) == 2
        assert in_proc_queue.wait_idle(timeout=2.0)

        stats = in_proc_queue.stats()
        assert stats.mode == "in_process"
        assert stats.enqueued == 2
        assert stats.succeeded == 0
        assert stats.failed == 2
        assert stats.retried == 0
        assert stats.dead_lettered == 0
        assert stats.dropped == 0
        assert stats.pending == 0
    finally:
        in_proc_queue.stop_sync()

    # 2. VALKEY mode: failed counter increments on each unhandled execution failure alongside retry/DLQ counters.
    fake_valkey = FakeValkeyStreams()
    valkey_queue = MessengerJobQueue(
        command_client=fake_valkey,
        max_retries=2,
        block_ms=40,
        webhook_handler=always_boom,
    )
    valkey_queue.start_sync()
    try:
        assert valkey_queue.mode == QueueMode.VALKEY
        assert (
            valkey_queue.enqueue_webhook_batch(
                [(MM, InboundEvent(MM_PAGE, PSID, EventKind.TEXT, "fail-vk", "mid-fail-vk"))]
            )
            == 1
        )
        deadline = time.monotonic() + 3.0
        while len(fake_valkey.xrange(valkey_queue.dlq_stream_key)) < 1 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert valkey_queue.wait_idle(timeout=2.0)

        vstats = valkey_queue.stats()
        assert vstats.enqueued == 1
        assert vstats.succeeded == 0
        assert vstats.failed == 2
        assert vstats.retried == 1
        assert vstats.dead_lettered == 1
    finally:
        valkey_queue.stop_sync()


def test_recovery_and_xautoclaim_batch_xpending_range_and_preserve_dlq_routing():
    # Part A: _recover_own_pending() issues 1 xpending_range RPC for a 5-entry batch.
    fake_valkey = FakeValkeyStreams()
    fake_valkey.xgroup_create("messenger:jobs", "messenger-workers", id="0", mkstream=True)
    xpending_calls = {"n": 0}
    real_xpending = fake_valkey.xpending_range

    def counted_xpending(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        xpending_calls["n"] += 1
        return real_xpending(*args, **kwargs)

    fake_valkey.xpending_range = counted_xpending  # type: ignore[method-assign]

    entry_ids: list[str] = []
    for i in range(5):
        job = MessengerJob.for_webhook_event(
            MM,
            InboundEvent(MM_PAGE, f"psid-own-{i}", EventKind.TEXT, f"own-{i}", f"mid-own-{i}"),
        )
        entry_ids.append(fake_valkey.xadd("messenger:jobs", job.to_stream_fields()))
    fake_valkey.xreadgroup("messenger-workers", "worker-own", {"messenger:jobs": ">"}, count=5)
    pel = fake_valkey._groups[("messenger:jobs", "messenger-workers")]["pel"]
    pel[entry_ids[1]]["times_delivered"] = 3
    pel[entry_ids[3]]["times_delivered"] = 3

    succeeded: list[str] = []
    lock = threading.Lock()

    def selective_handler(_ws: str, event: InboundEvent, _orch_for: Any) -> None:
        if event.mid in {"mid-own-1", "mid-own-3"}:
            raise RuntimeError("poison recovered entry")
        with lock:
            succeeded.append(event.mid)

    own_queue = MessengerJobQueue(
        command_client=fake_valkey,
        consumer_name="worker-own",
        worker_concurrency=4,
        max_retries=3,
        claim_idle_ms=60_000,
        block_ms=40,
        webhook_handler=selective_handler,
    )
    own_queue.start_sync()
    try:
        deadline = time.monotonic() + 3.0
        while (len(succeeded) < 3 or len(fake_valkey.xrange(own_queue.dlq_stream_key)) < 2) and (
            time.monotonic() < deadline
        ):
            time.sleep(0.01)
        assert own_queue.wait_idle(timeout=2.0)
        assert sorted(succeeded) == ["mid-own-0", "mid-own-2", "mid-own-4"]
        dlq_entries = fake_valkey.xrange(own_queue.dlq_stream_key)
        assert len(dlq_entries) == 2
        assert all(fields["attempts"] == "3" for _, fields in dlq_entries)
        assert fake_valkey.pending_count(own_queue.stream_key, own_queue.group_name) == 0
        # 5 recovered entries must trigger 1 batched xpending_range call, not 5.
        assert xpending_calls["n"] == 1
    finally:
        own_queue.stop_sync()

    # Part B: _reclaim_idle_entries() xautoclaim branch issues 1 xpending_range RPC for a 5-entry batch.
    fake_valkey_b = FakeValkeyStreams()
    fake_valkey_b.xgroup_create("messenger:jobs", "messenger-workers", id="0", mkstream=True)
    xpending_calls_b = {"n": 0}
    real_xpending_b = fake_valkey_b.xpending_range

    def counted_xpending_b(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        xpending_calls_b["n"] += 1
        return real_xpending_b(*args, **kwargs)

    fake_valkey_b.xpending_range = counted_xpending_b  # type: ignore[method-assign]

    reclaim_ids: list[str] = []
    for i in range(5):
        job = MessengerJob.for_webhook_event(
            MM,
            InboundEvent(MM_PAGE, f"psid-dead-{i}", EventKind.TEXT, f"dead-{i}", f"mid-dead-{i}"),
        )
        reclaim_ids.append(fake_valkey_b.xadd("messenger:jobs", job.to_stream_fields()))
    fake_valkey_b.xreadgroup("messenger-workers", "dead-worker", {"messenger:jobs": ">"}, count=5)
    pel_b = fake_valkey_b._groups[("messenger:jobs", "messenger-workers")]["pel"]
    for eid in reclaim_ids:
        pel_b[eid]["times_delivered"] = 2  # xautoclaim increments to 3 == max_retries

    time.sleep(0.07)

    def always_fail(_ws: str, _event: InboundEvent, _orch_for: Any) -> None:
        raise RuntimeError("reclaimed failure")

    reclaim_queue = MessengerJobQueue(
        command_client=fake_valkey_b,
        consumer_name="worker-reclaim",
        worker_concurrency=4,
        max_retries=3,
        claim_idle_ms=50,
        block_ms=40,
        webhook_handler=always_fail,
    )
    reclaim_queue.start_sync()
    try:
        deadline = time.monotonic() + 3.0
        while len(fake_valkey_b.xrange(reclaim_queue.dlq_stream_key)) < 5 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert reclaim_queue.wait_idle(timeout=2.0)
        dlq_b = fake_valkey_b.xrange(reclaim_queue.dlq_stream_key)
        assert len(dlq_b) == 5
        assert all(fields["attempts"] == "3" for _, fields in dlq_b)
        assert fake_valkey_b.pending_count(reclaim_queue.stream_key, reclaim_queue.group_name) == 0
        # 5 reclaimed entries must trigger 1 batched xpending_range call, not 5.
        assert xpending_calls_b["n"] == 1
    finally:
        reclaim_queue.stop_sync()

    # Part C: Interleaved entries from another consumer paginate cleanly across >64 PEL items.
    fake_valkey_c = FakeValkeyStreams()
    fake_valkey_c.xgroup_create("messenger:jobs", "messenger-workers", id="0", mkstream=True)
    xpending_calls_c = {"n": 0}
    real_xpending_c = fake_valkey_c.xpending_range

    def counted_xpending_c(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        xpending_calls_c["n"] += 1
        return real_xpending_c(*args, **kwargs)

    fake_valkey_c.xpending_range = counted_xpending_c  # type: ignore[method-assign]

    all_ids: list[str] = []
    for i in range(72):
        job = MessengerJob.for_webhook_event(
            MM,
            InboundEvent(MM_PAGE, f"psid-p-{i}", EventKind.TEXT, f"p-{i}", f"mid-p-{i}"),
        )
        all_ids.append(fake_valkey_c.xadd("messenger:jobs", job.to_stream_fields()))
    fake_valkey_c.xreadgroup("messenger-workers", "worker-target", {"messenger:jobs": ">"}, count=1)
    fake_valkey_c.xreadgroup("messenger-workers", "other-consumer", {"messenger:jobs": ">"}, count=70)
    fake_valkey_c.xreadgroup("messenger-workers", "worker-target", {"messenger:jobs": ">"}, count=1)
    pel_c = fake_valkey_c._groups[("messenger:jobs", "messenger-workers")]["pel"]
    pel_c[all_ids[0]]["times_delivered"] = 4
    pel_c[all_ids[-1]]["times_delivered"] = 5

    paginated_queue = MessengerJobQueue(
        command_client=fake_valkey_c,
        consumer_name="worker-target",
        worker_concurrency=2,
    )
    paginated_queue._command_client = fake_valkey_c
    counts = paginated_queue._delivery_counts_for([all_ids[-1], all_ids[0]])
    assert counts == {all_ids[-1]: 5, all_ids[0]: 4}
    assert xpending_calls_c["n"] == 2


def test_messenger_job_correlation_envelope_roundtrip_legacy_compat_and_execute_work() -> None:
    """MessengerJob round-trips all four IDs, tolerates legacy entries, and binds vars in _execute_work."""
    from core.logging import langfuse_trace_id_var, request_id_var, trace_id_var, workspace_id_var
    from services.messenger_queue import _QueuedWork

    t_req = request_id_var.set("req-mq-1")
    t_ws = workspace_id_var.set(MM)
    t_trace = trace_id_var.set("trace-mq-1")
    t_lf = langfuse_trace_id_var.set("lf-mq-1")
    try:
        job = MessengerJob.for_review_delivery(MM, "fb:page:psid", review_id="rev-mq-1")
    finally:
        langfuse_trace_id_var.reset(t_lf)
        trace_id_var.reset(t_trace)
        workspace_id_var.reset(t_ws)
        request_id_var.reset(t_req)

    fields = job.to_stream_fields()
    assert fields["request_id"] == "req-mq-1"
    assert fields["workspace_id"] == MM
    assert fields["trace_id"] == "trace-mq-1"
    assert fields["langfuse_trace_id"] == "lf-mq-1"

    restored = MessengerJob.from_stream_fields(fields)
    assert restored.request_id == "req-mq-1"
    assert restored.workspace_id == MM
    assert restored.trace_id == "trace-mq-1"
    assert restored.langfuse_trace_id == "lf-mq-1"

    # Backward compatibility with older Valkey Stream entries lacking langfuse_trace_id
    legacy_fields = dict(fields)
    legacy_fields.pop("langfuse_trace_id")
    legacy_job = MessengerJob.from_stream_fields(legacy_fields)
    assert legacy_job.langfuse_trace_id == ""
    assert legacy_job.correlation.langfuse_trace_id is None

    # _execute_work binds all four ContextVars and resets cleanly
    observed: list[tuple[str | None, str | None, str | None, str | None]] = []

    def _capture_review_handler(_ws: str, _conv: str, _orch: Any) -> None:
        observed.append(
            (
                request_id_var.get(),
                workspace_id_var.get(),
                trace_id_var.get(),
                langfuse_trace_id_var.get(),
            )
        )

    queue = MessengerJobQueue(
        orchestrator_for=lambda _ws: object(),
        review_handler=_capture_review_handler,
    )
    queue._execute_work(_QueuedWork(job=restored))

    assert observed == [("req-mq-1", MM, "trace-mq-1", "lf-mq-1")]
    assert request_id_var.get() is None
    assert workspace_id_var.get() is None
    assert trace_id_var.get() is None
    assert langfuse_trace_id_var.get() is None
