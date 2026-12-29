"""Unit tests verifying correlation context propagation across entrypoints and worker thread pools."""

from __future__ import annotations

import io
import json
import logging
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver

from agents.orchestrator.graph import BizCareOrchestrator
from agents.orchestrator.review_store import ReviewStore
from agents.orchestrator.uc02 import FaqAnswerer
from agents.uc01_intent_extraction.schemas import Intent, LLMIntentOutput, Sentiment
from agents.uc01_intent_extraction.tenant import TenantProfile
from agents.uc01_intent_extraction.workflow import UC01Workflow
from api.deps import require_widget_session
from api.v1.endpoints import chat as chat_ep
from core.logging import (
    request_id_var,
    setup_logging,
    trace_id_var,
    workspace_id_var,
)
from core.middleware import HEADER_REQUEST_ID, RequestIDMiddleware
from observability.trace_writer import ManagedTraceWriter
from services import messenger
from services.knowledge.document_store import DocumentStore
from services.knowledge.schemas import (
    AuditEvent,
    AuditEventType,
    DocType,
    DocumentManifest,
    DocumentMetadata,
    DocumentState,
    KnowledgeQueryResult,
    QueryStatus,
)
from services.knowledge.service import KnowledgeService
from services.messenger import EventKind, InboundEvent, SendOutcome, SendStatus
from services.widget_security import WidgetSessionClaims


@pytest.fixture
def capture_json_logs():
    """Configure root stdlib logging with JsonFormatter writing to an in-memory buffer."""
    root = logging.getLogger()
    orig_level = root.level
    orig_handlers = list(root.handlers)
    tracked_names = ("uvicorn.access", "httpx", "httpcore", "urllib3", "qdrant_client")
    orig_levels = {name: logging.getLogger(name).level for name in tracked_names}
    orig_uvicorn_propagate = logging.getLogger("uvicorn.access").propagate

    buf = io.StringIO()
    with patch("sys.stdout", buf):
        setup_logging(level="INFO", log_format="json")
        try:
            yield buf
        finally:
            root.setLevel(orig_level)
            root.handlers.clear()
            for h in orig_handlers:
                root.addHandler(h)
            for name, lvl in orig_levels.items():
                logging.getLogger(name).setLevel(lvl)
            logging.getLogger("uvicorn.access").propagate = orig_uvicorn_propagate


def _parse_json_lines(buf: io.StringIO) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for line in buf.getvalue().splitlines():
        line = line.strip()
        if not line:
            continue
        records.append(json.loads(line))
    return records


# ---------------------------------------------------------------------------
# 1. Widget chat endpoints (without X-Workspace-ID)
# ---------------------------------------------------------------------------


def test_widget_chat_message_and_stream_emit_non_null_trace_and_workspace_id(
    capture_json_logs: io.StringIO,
    monkeypatch: pytest.MonkeyPatch,
):
    app = FastAPI()
    app.add_middleware(RequestIDMiddleware)
    app.include_router(chat_ep.router, prefix="/api")

    claims = WidgetSessionClaims(
        workspace_id="moc-mien-florist",
        session_id="sess-widget-01",
        public_key_hash="a" * 32,
        issued_at=1700000000,
        expires_at=9999999999,
    )
    app.dependency_overrides[require_widget_session] = lambda: claims

    test_logger = logging.getLogger("bizcare.test.widget_chat")

    class _FakeOrch:
        def handle(
            self,
            message: str,
            session_id: str,
            run_id: str | None = None,
            on_status: Any = None,
            on_part: Any = None,
        ) -> Any:
            test_logger.info("inside widget orchestrator handle")
            return SimpleNamespace(
                reply="Xin chào ạ.",
                run_id=run_id or "run-fallback",
                handler="fast_reply",
                intent={"primary_intent": "greeting"},
                review_status=None,
                review_id=None,
                tool_calls_count=0,
                is_resumed=False,
                citations=[],
                awaiting_confirmation=False,
                confirmation_actions=[],
            )

    monkeypatch.setattr(chat_ep, "get_orchestrator", lambda _ws: _FakeOrch())

    client = TestClient(app)

    # POST /api/chat/message without X-Workspace-ID header
    resp = client.post(
        "/api/chat/message",
        json={"workspace_id": "moc-mien-florist", "session_id": "sess-widget-01", "message": "Xin chào"},
        headers={HEADER_REQUEST_ID: "req-widget-msg-01"},
    )
    assert resp.status_code == 200
    msg_run_id = resp.json()["run_id"]

    # ContextVars must be reset after request completes
    assert workspace_id_var.get() is None
    assert trace_id_var.get() is None
    assert request_id_var.get() is None

    # POST /api/chat/message/stream without X-Workspace-ID header
    stream_resp = client.post(
        "/api/chat/message/stream",
        json={"workspace_id": "moc-mien-florist", "session_id": "sess-widget-01", "message": "Xin chào"},
        headers={HEADER_REQUEST_ID: "req-widget-stream-01"},
    )
    assert stream_resp.status_code == 200
    assert "event: done" in stream_resp.text

    assert workspace_id_var.get() is None
    assert trace_id_var.get() is None
    assert request_id_var.get() is None

    records = _parse_json_lines(capture_json_logs)
    msg_logs = [r for r in records if r["request_id"] == "req-widget-msg-01"]
    assert any(
        r["message"] == "inside widget orchestrator handle"
        and r["workspace_id"] == "moc-mien-florist"
        and r["trace_id"] == msg_run_id
        for r in msg_logs
    )
    assert any(
        r["message"].startswith("Chat message ws=moc-mien-florist")
        and r["workspace_id"] == "moc-mien-florist"
        and r["trace_id"] == msg_run_id
        for r in msg_logs
    )

    stream_logs = [r for r in records if r["request_id"] == "req-widget-stream-01"]
    stream_chat_log = next(r for r in stream_logs if r["message"].startswith("Chat stream ws=moc-mien-florist"))
    assert stream_chat_log["workspace_id"] == "moc-mien-florist"
    assert stream_chat_log["trace_id"] is not None
    assert any(
        r["message"] == "inside widget orchestrator handle"
        and r["workspace_id"] == "moc-mien-florist"
        and r["trace_id"] == stream_chat_log["trace_id"]
        for r in stream_logs
    )


# ---------------------------------------------------------------------------
# 2. Messenger background tasks
# ---------------------------------------------------------------------------


def test_messenger_handle_event_emits_non_null_workspace_and_trace_id_and_resets(
    capture_json_logs: io.StringIO,
    monkeypatch: pytest.MonkeyPatch,
):
    test_logger = logging.getLogger("bizcare.test.messenger_bg")
    sent_run_ids: list[str | None] = []

    class _FakeOrch:
        def handle(self, message: str, session_id: str, run_id: str | None = None) -> Any:
            test_logger.info("inside messenger orchestrator handle")
            return SimpleNamespace(reply="Dạ shop đã nhận tin nhắn ạ.", run_id=run_id or "run-msg-1")

    monkeypatch.setattr(messenger, "_last_inbound", lambda _ws, _conv: datetime.now(UTC))
    fake_ticket_svc = MagicMock()
    monkeypatch.setattr(messenger, "default_ticket_service", lambda: fake_ticket_svc)
    monkeypatch.setattr(messenger, "typing_on", lambda _ws, _psid: None)

    def _fake_send_text(ws: str, psid: str, text: str, *, kind: Any, run_id: str | None = None) -> SendOutcome:
        sent_run_ids.append(run_id)
        return SendOutcome(status=SendStatus.SENT)

    monkeypatch.setattr(messenger, "send_text", _fake_send_text)

    event = InboundEvent(
        page_id="page-1",
        psid="psid-123",
        mid="mid-1",
        kind=EventKind.TEXT,
        text="Chào shop",
    )

    outcome = messenger.handle_event("iron-viet-fitness", event, lambda _ws: _FakeOrch())
    assert outcome is not None
    assert outcome.status == SendStatus.SENT
    assert len(sent_run_ids) == 1
    assert sent_run_ids[0] is not None

    # ContextVars must be reset after background task finishes
    assert workspace_id_var.get() is None
    assert trace_id_var.get() is None

    records = _parse_json_lines(capture_json_logs)
    bg_logs = [r for r in records if r["message"] == "inside messenger orchestrator handle"]
    assert len(bg_logs) == 1
    assert bg_logs[0]["workspace_id"] == "iron-viet-fitness"
    assert bg_logs[0]["trace_id"] == sent_run_ids[0]
    assert bg_logs[0]["trace_id"] is not None


# ---------------------------------------------------------------------------
# 3. BizCareOrchestrator.handle and decide
# ---------------------------------------------------------------------------


def test_orchestrator_handle_and_decide_emit_matching_trace_id_and_workspace_id(
    capture_json_logs: io.StringIO,
    tmp_path,
):
    test_logger = logging.getLogger("bizcare.test.orchestrator")
    profile = TenantProfile(workspace_id="moc-mien-florist", name="Mộc Miên Florist", industry="florist")
    complaint_intent = LLMIntentOutput.model_validate(
        {
            "intents": [Intent.COMPLAINT],
            "primary_intent": Intent.COMPLAINT,
            "entities": {"order_id": "MM10131", "phone": "0393826437"},
            "sentiment": Sentiment.NEGATIVE,
            "confidence": 0.95,
            "rationale": "customer complaint triggers staff review",
        }
    )

    class _StubClassifier:
        def classify(self, message: str, prof: TenantProfile, *, history=None, config=None, **kwargs: Any):
            test_logger.info("orchestrator classify step")
            return complaint_intent

    class _StubFaq:
        def __init__(self, ws, ns, llm):
            pass

        def answer(self, question: str, history=None, *, config=None):
            return {"reply": "ok", "citations": [], "retrieved": [], "evidence": [], "no_info": False}

    class _StubUC03:
        def run(self, message: str, *, session_id: str, run_id: str | None = None, config: Any = None, **kwargs: Any):
            test_logger.info("orchestrator uc03 step")
            return {
                "reply": "Dạ shop đã ghi nhận khiếu nại đơn MM10131 ạ.",
                "tool_calls_count": 0,
                "agent_halted": False,
            }

    def _trace_writer(ws: str, rec: dict[str, Any]) -> None:
        test_logger.info("orchestrator write_trace node=%s", rec.get("node", "turn"))

    wf = UC01Workflow(classifier=cast(Any, _StubClassifier()), profile_loader=lambda _ws: profile)
    orch = BizCareOrchestrator(
        "moc-mien-florist",
        uc01=wf,
        uc03_factory=lambda _ws: cast(Any, _StubUC03()),
        faq=FaqAnswerer(factory=_StubFaq),
        reviews=ReviewStore(tmp_path / "reviews.db"),
        checkpointer=MemorySaver(),
        enable_reviewer=False,
        trace_writer=_trace_writer,
    )

    turn = orch.handle("Hoa MM10131 giao tới bị héo, sđt 0393826437", session_id="sess-orch-ctx-1")
    assert turn.review_status == "pending"
    assert turn.review_id is not None
    assert trace_id_var.get() is None
    assert workspace_id_var.get() is None

    settled = orch.decide(turn.review_id, "approve")
    assert settled.status == "approved"
    assert trace_id_var.get() is None
    assert workspace_id_var.get() is None

    records = _parse_json_lines(capture_json_logs)
    classify_log = next(r for r in records if r["message"] == "orchestrator classify step")
    uc03_log = next(r for r in records if r["message"] == "orchestrator uc03 step")
    decide_trace_log = next(r for r in records if r["message"] == "orchestrator write_trace node=review_decision")

    for rec in (classify_log, uc03_log, decide_trace_log):
        assert rec["trace_id"] == turn.run_id
        assert rec["workspace_id"] == "moc-mien-florist"


# ---------------------------------------------------------------------------
# 4. KnowledgeService worker threads preserve context without leaking
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_knowledge_service_executors_preserve_context_without_leaking(capture_json_logs: io.StringIO):
    test_logger = logging.getLogger("bizcare.test.kb_worker")
    observed_query_ctx: list[tuple[str | None, str | None, str | None]] = []
    observed_index_ctx: list[tuple[str | None, str | None, str | None]] = []

    fake_doc_store = MagicMock()

    def _fake_get_index(ws: str) -> Any:
        observed_index_ctx.append((request_id_var.get(), workspace_id_var.get(), trace_id_var.get()))
        test_logger.info("kb index worker ws=%s", ws)
        return SimpleNamespace(workspace_id=ws, documents=[])

    fake_doc_store.get_index.side_effect = _fake_get_index

    fake_pipeline = MagicMock()
    fake_pipeline.dry_run = False
    fake_pipeline.document_store = fake_doc_store
    fake_pipeline.vector_store = MagicMock()
    fake_pipeline.embedder = MagicMock()

    fake_retriever = MagicMock()

    def _fake_query(**kwargs: Any) -> KnowledgeQueryResult:
        observed_query_ctx.append((request_id_var.get(), workspace_id_var.get(), trace_id_var.get()))
        test_logger.info("kb query worker ws=%s", kwargs["workspace_id"])
        return KnowledgeQueryResult(
            workspace_id=kwargs["workspace_id"],
            status=QueryStatus.INSUFFICIENT_KNOWLEDGE,
            relevance_threshold=0.68,
            chunks=[],
        )

    fake_retriever.query.side_effect = _fake_query

    svc = KnowledgeService(
        pipeline=fake_pipeline,
        retriever=fake_retriever,
        max_workers=1,
        query_max_workers=1,
    )
    try:
        # Job 1 with correlation context bound
        req_tok = request_id_var.set("req-kb-1")
        ws_tok = workspace_id_var.set("ws-kb-1")
        tr_tok = trace_id_var.set("run-kb-1")
        try:
            await svc.query("ws-kb-1", "giờ mở cửa")
            await svc.list_documents("ws-kb-1")
        finally:
            trace_id_var.reset(tr_tok)
            workspace_id_var.reset(ws_tok)
            request_id_var.reset(req_tok)

        # Job 2 on the same single-worker pools with no correlation context bound -> must not leak
        await svc.query("ws-kb-2", "giờ đóng cửa")
        await svc.list_documents("ws-kb-2")
    finally:
        await svc.close()

    assert observed_query_ctx == [
        ("req-kb-1", "ws-kb-1", "run-kb-1"),
        (None, None, None),
    ]
    assert observed_index_ctx == [
        ("req-kb-1", "ws-kb-1", "run-kb-1"),
        (None, None, None),
    ]

    records = _parse_json_lines(capture_json_logs)
    q1 = next(r for r in records if r["message"] == "kb query worker ws=ws-kb-1")
    q2 = next(r for r in records if r["message"] == "kb query worker ws=ws-kb-2")
    assert (q1["request_id"], q1["workspace_id"], q1["trace_id"]) == ("req-kb-1", "ws-kb-1", "run-kb-1")
    assert (q2["request_id"], q2["workspace_id"], q2["trace_id"]) == (None, None, None)


# ---------------------------------------------------------------------------
# 5. DocumentStore worker threads preserve context across all 3 pools
# ---------------------------------------------------------------------------


def test_document_store_thread_pools_preserve_context_without_leaking():
    store = DocumentStore.__new__(DocumentStore)
    store._s3 = MagicMock()
    store.max_pool_connections = 8
    now_iso = datetime.now(UTC).isoformat()

    # 5a. list_version_metadata
    seen_versions: list[tuple[str | None, str | None, str | None]] = []

    def _fake_version_meta(bucket: str, doc_key: str, version: int) -> DocumentMetadata:
        seen_versions.append((request_id_var.get(), workspace_id_var.get(), trace_id_var.get()))
        return DocumentMetadata(
            doc_id="faq.md",
            doc_key=doc_key,
            version=version,
            filename="faq.md",
            doc_type=DocType.MARKDOWN,
            title="FAQ",
            size_bytes=10,
            sha256="a" * 64,
            content_key=f"documents/{doc_key}/versions/{version:06d}/content",
            created_at=now_iso,
            created_by="tester",
        )

    store.get_workspace_bucket = MagicMock(return_value="bucket-ws-ds")  # type: ignore[method-assign]
    store._get_version_metadata_from_bucket = MagicMock(side_effect=_fake_version_meta)  # type: ignore[method-assign]

    req_tok = request_id_var.set("req-ds-1")
    ws_tok = workspace_id_var.set("ws-ds")
    tr_tok = trace_id_var.set("run-ds-1")
    try:
        metas = store.list_version_metadata("ws-ds", "dk-1", latest_version=3, check_bucket=False, max_workers=3)
        assert len(metas) == 3

        # 5b. list_audit_events
        seen_audit: list[tuple[str | None, str | None, str | None]] = []
        store.is_bucket_exists = MagicMock(return_value=True)  # type: ignore[method-assign]
        store._s3.list_objects_v2.return_value = {
            "Contents": [
                {"Key": "audit/dk-1/2026-01-01T00:00:00Z-e1.json"},
                {"Key": "audit/dk-1/2026-01-01T00:00:01Z-e2.json"},
            ],
            "IsTruncated": False,
        }

        def _fake_get_object(*, Bucket: str, Key: str) -> dict[str, Any]:
            seen_audit.append((request_id_var.get(), workspace_id_var.get(), trace_id_var.get()))
            ev = AuditEvent(
                event_id=Key.rsplit("-", 1)[-1].removesuffix(".json"),
                at=now_iso,
                actor="tester",
                doc_id="faq.md",
                event=AuditEventType.INGEST,
                from_state=DocumentState.NONE,
                to_state=DocumentState.STORED,
                version=1,
                sha256="a" * 64,
            )
            return {"Body": io.BytesIO(ev.model_dump_json().encode("utf-8"))}

        store._s3.get_object.side_effect = _fake_get_object
        events = store.list_audit_events("ws-ds", "faq.md", limit=10, max_workers=2)
        assert len(events) == 2

        # 5c. rebuild_index
        seen_rebuild: list[tuple[str | None, str | None, str | None]] = []
        store.ensure_bucket_exists = MagicMock(return_value="bucket-ws-ds")  # type: ignore[method-assign]
        store._s3.list_objects_v2.return_value = {
            "CommonPrefixes": [{"Prefix": "documents/dk-1/"}, {"Prefix": "documents/dk-2/"}],
            "IsTruncated": False,
        }
        store._s3.put_object.return_value = {}

        def _fake_get_manifest(bucket: str, dk: str) -> DocumentManifest:
            seen_rebuild.append((request_id_var.get(), workspace_id_var.get(), trace_id_var.get()))
            return DocumentManifest(
                workspace_id="ws-ds",
                doc_id=f"{dk}.md",
                doc_key=dk,
                doc_type=DocType.MARKDOWN,
                state=DocumentState.ACTIVE,
                latest_version=1,
                latest_sha256="a" * 64,
                active_version=1,
                active_sha256="a" * 64,
                created_at=now_iso,
                updated_at=now_iso,
            )

        store._get_manifest_from_bucket = MagicMock(side_effect=_fake_get_manifest)  # type: ignore[method-assign]
        idx = store.rebuild_index("ws-ds", max_workers=2)
        assert len(idx.documents) == 2
    finally:
        trace_id_var.reset(tr_tok)
        workspace_id_var.reset(ws_tok)
        request_id_var.reset(req_tok)

    expected = ("req-ds-1", "ws-ds", "run-ds-1")
    assert seen_versions == [expected, expected, expected]
    assert seen_audit == [expected, expected]
    assert seen_rebuild == [expected, expected]


# ---------------------------------------------------------------------------
# 6. ManagedTraceWriter worker threads preserve context without leaking
# ---------------------------------------------------------------------------


def test_managed_trace_writer_preserves_context_without_leaking(capture_json_logs: io.StringIO):
    test_logger = logging.getLogger("bizcare.test.trace_writer")
    writer = ManagedTraceWriter(max_workers=1, thread_name_prefix="test-trace-ctx")
    writer.set_sync_mode(False)

    observed: list[tuple[str | None, str | None, str | None]] = []

    def _job(label: str) -> None:
        observed.append((request_id_var.get(), workspace_id_var.get(), trace_id_var.get()))
        test_logger.info("trace writer job=%s", label)

    try:
        req_tok = request_id_var.set("req-tw-1")
        ws_tok = workspace_id_var.set("ws-tw-1")
        tr_tok = trace_id_var.set("run-tw-1")
        try:
            assert writer.submit(_job, "first") is True
        finally:
            trace_id_var.reset(tr_tok)
            workspace_id_var.reset(ws_tok)
            request_id_var.reset(req_tok)

        assert writer.flush(timeout=5.0) is True

        # Second job on the same single worker thread with no context set -> must not leak
        assert writer.submit(_job, "second") is True
        assert writer.flush(timeout=5.0) is True
    finally:
        writer.shutdown(timeout=5.0)

    assert observed == [
        ("req-tw-1", "ws-tw-1", "run-tw-1"),
        (None, None, None),
    ]

    records = _parse_json_lines(capture_json_logs)
    first_log = next(r for r in records if r["message"] == "trace writer job=first")
    second_log = next(r for r in records if r["message"] == "trace writer job=second")
    assert (first_log["request_id"], first_log["workspace_id"], first_log["trace_id"]) == (
        "req-tw-1",
        "ws-tw-1",
        "run-tw-1",
    )
    assert (second_log["request_id"], second_log["workspace_id"], second_log["trace_id"]) == (None, None, None)


# ---------------------------------------------------------------------------
# 7. messenger.deliver_review_updates binds workspace_id and trace_id
# ---------------------------------------------------------------------------


def test_messenger_deliver_review_updates_binds_workspace_and_trace_id_and_resets(
    capture_json_logs: io.StringIO,
    monkeypatch: pytest.MonkeyPatch,
):
    from datetime import timedelta

    from services import fanpage

    test_logger = logging.getLogger("bizcare.test.review_delivery")
    review_open = SimpleNamespace(
        review_id="rev-open-1",
        run_id="run-rev-open-1",
        session_id="messenger-psid-99",
        final_reply="Dạ nhân viên đã duyệt đơn ạ.",
        delivered=False,
        status="approved",
    )
    review_blocked = SimpleNamespace(
        review_id="rev-blocked-1",
        run_id="run-rev-blocked-1",
        session_id="messenger-psid-99",
        final_reply="Dạ đơn đã quá 24h ạ.",
        delivered=False,
        status="approved",
    )

    monkeypatch.setattr(fanpage, "page_credentials", lambda _ws: ("page-1", "tok-1"))
    fake_store = MagicMock()
    monkeypatch.setattr(fanpage, "get_store", lambda: fake_store)
    monkeypatch.setattr(messenger, "_trace", lambda *_a, **_kw: None)

    # Case A: Open 24h window
    monkeypatch.setattr(messenger, "_last_inbound", lambda _ws, _conv: datetime.now(UTC))

    def _fake_deliver(ws: str, psid: str, text: str, client: Any) -> SendOutcome:
        test_logger.info("delivering review to psid=%s", psid)
        return SendOutcome(status=SendStatus.SENT, message_ids=("mid-r1",))

    monkeypatch.setattr(messenger, "_deliver", _fake_deliver)

    orch_open = SimpleNamespace(
        reviews=SimpleNamespace(list_undelivered=lambda _ws, _sid: []),
        take_updates=lambda _sid: [review_open],
    )
    outcomes = messenger.deliver_review_updates("moc-mien-florist", "messenger-psid-99", orch_open)
    assert len(outcomes) == 1 and outcomes[0].sent
    assert workspace_id_var.get() is None
    assert trace_id_var.get() is None

    # Case B: Outside 24h window -> blocked batch log still carries workspace_id and trace_id
    monkeypatch.setattr(messenger, "_last_inbound", lambda _ws, _conv: datetime.now(UTC) - timedelta(hours=30))
    orch_blocked = SimpleNamespace(
        reviews=SimpleNamespace(list_undelivered=lambda _ws, _sid: [review_blocked]),
        take_updates=lambda _sid: [],
    )
    blocked_outcomes = messenger.deliver_review_updates("iron-viet-fitness", "messenger-psid-99", orch_blocked)
    assert len(blocked_outcomes) == 1 and blocked_outcomes[0].status == SendStatus.BLOCKED
    assert workspace_id_var.get() is None
    assert trace_id_var.get() is None

    records = _parse_json_lines(capture_json_logs)
    open_log = next(r for r in records if r["message"] == "delivering review to psid=psid-99")
    assert open_log["workspace_id"] == "moc-mien-florist"
    assert open_log["trace_id"] == "run-rev-open-1"

    blocked_log = next(
        r for r in records if "run=run-rev-blocked-1" in r["message"] and "OUTSIDE_24H_WINDOW" in r["message"]
    )
    assert blocked_log["workspace_id"] == "iron-viet-fitness"
    assert blocked_log["trace_id"] == "run-rev-blocked-1"


# ---------------------------------------------------------------------------
# 8. SseDeliveryWorker._commit_batch binds workspace_id per workspace
# ---------------------------------------------------------------------------


def test_sse_delivery_worker_commit_batch_binds_workspace_id_and_resets(capture_json_logs: io.StringIO):
    from services.sse_delivery_worker import SseDeliveryWorker

    test_logger = logging.getLogger("bizcare.test.sse_commit")
    seen_notif_ws: list[tuple[str, str | None]] = []
    seen_rev_ws: list[tuple[str, str | None]] = []

    def _flush_notifs(ws: str, items: list[tuple[str, str]]) -> None:
        seen_notif_ws.append((ws, workspace_id_var.get()))
        test_logger.info("flushing %d notifs for %s", len(items), ws)
        if ws == "ws-err":
            raise RuntimeError("transient sqlite lock")

    def _flush_reviews(ws: str, review_ids: list[str]) -> None:
        seen_rev_ws.append((ws, workspace_id_var.get()))
        test_logger.info("flushing %d reviews for %s", len(review_ids), ws)

    worker = SseDeliveryWorker(
        auto_start=False,
        flush_notifications_fn=_flush_notifs,
        flush_reviews_fn=_flush_reviews,
    )
    worker.enqueue_notification("ws-alpha", "s1", "n1")
    worker.enqueue_notification("ws-err", "s2", "n2")
    worker.enqueue_review("ws-beta", "r1")
    assert worker.flush(timeout=2.0) is True

    assert workspace_id_var.get() is None
    assert seen_notif_ws == [("ws-alpha", "ws-alpha"), ("ws-err", "ws-err")]
    assert seen_rev_ws == [("ws-beta", "ws-beta")]

    records = _parse_json_lines(capture_json_logs)
    alpha_log = next(r for r in records if r["message"] == "flushing 1 notifs for ws-alpha")
    beta_log = next(r for r in records if r["message"] == "flushing 1 reviews for ws-beta")
    err_log = next(r for r in records if "Failed to flush 1 notification delivery update(s)" in r["message"])
    assert alpha_log["workspace_id"] == "ws-alpha"
    assert beta_log["workspace_id"] == "ws-beta"
    assert err_log["workspace_id"] == "ws-err"


# ---------------------------------------------------------------------------
# 9. CorrelationEnvelope, SseDeliveryWorker full envelope, approve_review, reconcile
# ---------------------------------------------------------------------------


def test_correlation_envelope_capture_roundtrip_and_bind() -> None:
    from core.logging import CorrelationEnvelope, langfuse_trace_id_var

    t_req = request_id_var.set("req-env-1")
    t_ws = workspace_id_var.set("ws-env-1")
    t_trace = trace_id_var.set("trace-env-1")
    t_lf = langfuse_trace_id_var.set("lf-env-1")
    try:
        captured = CorrelationEnvelope.capture()
    finally:
        langfuse_trace_id_var.reset(t_lf)
        trace_id_var.reset(t_trace)
        workspace_id_var.reset(t_ws)
        request_id_var.reset(t_req)

    assert captured == CorrelationEnvelope(
        request_id="req-env-1",
        workspace_id="ws-env-1",
        trace_id="trace-env-1",
        langfuse_trace_id="lf-env-1",
    )
    serialized = captured.to_dict()
    assert serialized == {
        "request_id": "req-env-1",
        "workspace_id": "ws-env-1",
        "trace_id": "trace-env-1",
        "langfuse_trace_id": "lf-env-1",
    }
    assert CorrelationEnvelope.from_dict(serialized) == captured
    assert CorrelationEnvelope.from_dict({"request_id": "  ", "workspace_id": "ws-only"}) == CorrelationEnvelope(
        request_id=None,
        workspace_id="ws-only",
        trace_id=None,
        langfuse_trace_id=None,
    )

    with captured.bind():
        assert request_id_var.get() == "req-env-1"
        assert workspace_id_var.get() == "ws-env-1"
        assert trace_id_var.get() == "trace-env-1"
        assert langfuse_trace_id_var.get() == "lf-env-1"

    assert request_id_var.get() is None
    assert workspace_id_var.get() is None
    assert trace_id_var.get() is None
    assert langfuse_trace_id_var.get() is None


def test_sse_delivery_worker_commit_batch_binds_full_correlation_envelope(capture_json_logs: io.StringIO) -> None:
    from core.logging import CorrelationEnvelope, langfuse_trace_id_var
    from services.sse_delivery_worker import SseDeliveryWorker

    test_logger = logging.getLogger("bizcare.test.sse_envelope")
    seen_notif: list[tuple[str | None, str | None, str | None, str | None]] = []
    seen_review: list[tuple[str | None, str | None, str | None, str | None]] = []

    def _flush_notifs(ws: str, items: list[tuple[str, str]]) -> None:
        seen_notif.append(
            (request_id_var.get(), workspace_id_var.get(), trace_id_var.get(), langfuse_trace_id_var.get())
        )
        test_logger.info("flushing notif batch ws=%s count=%d", ws, len(items))
        if ws == "ws-fail":
            raise RuntimeError("sqlite busy")

    def _flush_reviews(ws: str, review_ids: list[str]) -> None:
        seen_review.append(
            (request_id_var.get(), workspace_id_var.get(), trace_id_var.get(), langfuse_trace_id_var.get())
        )
        test_logger.info("flushing review batch ws=%s count=%d", ws, len(review_ids))

    worker = SseDeliveryWorker(
        auto_start=False,
        flush_notifications_fn=_flush_notifs,
        flush_reviews_fn=_flush_reviews,
    )
    env_ok = CorrelationEnvelope(
        request_id="req-sse-1",
        workspace_id="ws-ok",
        trace_id="trace-sse-1",
        langfuse_trace_id="lf-sse-1",
    )
    env_fail = CorrelationEnvelope(
        request_id="req-sse-err",
        workspace_id="ws-fail",
        trace_id="trace-sse-err",
        langfuse_trace_id="lf-sse-err",
    )
    with env_ok.bind():
        worker.enqueue_notification("ws-ok", "s1", "n1")
        worker.enqueue_review("ws-ok", "r1")
    with env_fail.bind():
        worker.enqueue_notification("ws-fail", "s2", "n2")

    assert worker.flush(timeout=2.0) is True
    assert request_id_var.get() is None
    assert workspace_id_var.get() is None
    assert trace_id_var.get() is None
    assert langfuse_trace_id_var.get() is None

    assert seen_notif == [
        ("req-sse-1", "ws-ok", "trace-sse-1", "lf-sse-1"),
        ("req-sse-err", "ws-fail", "trace-sse-err", "lf-sse-err"),
    ]
    assert seen_review == [("req-sse-1", "ws-ok", "trace-sse-1", "lf-sse-1")]

    records = _parse_json_lines(capture_json_logs)
    err_log = next(r for r in records if "Failed to flush 1 notification delivery update(s)" in r["message"])
    assert err_log["request_id"] == "req-sse-err"
    assert err_log["workspace_id"] == "ws-fail"
    assert err_log["trace_id"] == "trace-sse-err"
    assert err_log["langfuse_trace_id"] == "lf-sse-err"


def test_sse_delivery_worker_coalesces_multi_client_workspace_batches_and_deduplicates() -> None:
    from core.logging import CorrelationEnvelope, langfuse_trace_id_var
    from services.sse_delivery_worker import SseDeliveryWorker

    notif_flushes: list[tuple[str, list[tuple[str, str]], tuple[str | None, str | None, str | None, str | None]]] = []
    review_flushes: list[tuple[str, list[str], tuple[str | None, str | None, str | None, str | None]]] = []

    def _flush_notifs(ws: str, items: list[tuple[str, str]]) -> None:
        notif_flushes.append(
            (
                ws,
                list(items),
                (request_id_var.get(), workspace_id_var.get(), trace_id_var.get(), langfuse_trace_id_var.get()),
            )
        )

    def _flush_reviews(ws: str, review_ids: list[str]) -> None:
        review_flushes.append(
            (
                ws,
                list(review_ids),
                (request_id_var.get(), workspace_id_var.get(), trace_id_var.get(), langfuse_trace_id_var.get()),
            )
        )

    worker = SseDeliveryWorker(
        auto_start=False,
        flush_notifications_fn=_flush_notifs,
        flush_reviews_fn=_flush_reviews,
    )

    # 5 distinct SSE connections in ws-1 with shared trace_id but distinct request_id and langfuse_trace_id
    for idx in range(5):
        env = CorrelationEnvelope(
            request_id=f"req-client-{idx}",
            workspace_id="ws-1",
            trace_id="trace-shared",
            langfuse_trace_id=f"lf-{idx}",
        )
        with env.bind():
            worker.enqueue_notification("ws-1", f"s-{idx}", f"n-{idx}")
            worker.enqueue_review("ws-1", f"r-{idx}")

    # Duplicate items from a 6th connection must deduplicate across connections
    with CorrelationEnvelope(
        request_id="req-client-dup",
        workspace_id="ws-1",
        trace_id="trace-shared",
        langfuse_trace_id="lf-dup",
    ).bind():
        worker.enqueue_notification("ws-1", "s-0", "n-0")
        worker.enqueue_review("ws-1", "r-0")

    assert worker.flush(timeout=2.0) is True
    assert request_id_var.get() is None
    assert workspace_id_var.get() is None
    assert trace_id_var.get() is None
    assert langfuse_trace_id_var.get() is None

    assert len(notif_flushes) == 1
    assert notif_flushes[0] == (
        "ws-1",
        [("s-0", "n-0"), ("s-1", "n-1"), ("s-2", "n-2"), ("s-3", "n-3"), ("s-4", "n-4")],
        (None, "ws-1", "trace-shared", None),
    )

    assert len(review_flushes) == 1
    assert review_flushes[0] == (
        "ws-1",
        ["r-0", "r-1", "r-2", "r-3", "r-4"],
        (None, "ws-1", "trace-shared", None),
    )

    stats = worker.stats()
    assert stats.enqueued == 12
    assert stats.flushed == 12
    assert stats.errors == 0


def test_sse_delivery_worker_mixed_none_and_non_none_correlation_avoids_false_attribution() -> None:
    from core.logging import CorrelationEnvelope, langfuse_trace_id_var
    from services.sse_delivery_worker import SseDeliveryWorker

    seen_ctx: list[tuple[str | None, str | None, str | None, str | None]] = []

    def _flush_notifs(_ws: str, _items: list[tuple[str, str]]) -> None:
        seen_ctx.append((request_id_var.get(), workspace_id_var.get(), trace_id_var.get(), langfuse_trace_id_var.get()))

    worker = SseDeliveryWorker(
        auto_start=False,
        flush_notifications_fn=_flush_notifs,
        flush_reviews_fn=lambda _ws, _ids: None,
    )

    with CorrelationEnvelope(
        request_id="req-only-one",
        workspace_id="ws-mixed",
        trace_id="trace-only-one",
        langfuse_trace_id="lf-shared",
    ).bind():
        worker.enqueue_notification("ws-mixed", "s1", "n1")

    with CorrelationEnvelope(
        request_id=None,
        workspace_id="ws-mixed",
        trace_id=None,
        langfuse_trace_id="lf-shared",
    ).bind():
        worker.enqueue_notification("ws-mixed", "s2", "n2")

    assert worker.flush(timeout=2.0) is True
    assert seen_ctx == [(None, "ws-mixed", None, "lf-shared")]
    assert request_id_var.get() is None
    assert workspace_id_var.get() is None
    assert trace_id_var.get() is None
    assert langfuse_trace_id_var.get() is None


def test_sse_delivery_worker_failure_warning_logs_bounded_request_ids(capture_json_logs: io.StringIO) -> None:
    from core.logging import CorrelationEnvelope, langfuse_trace_id_var
    from services.sse_delivery_worker import MAX_LOGGED_REQUEST_IDS, SseDeliveryWorker

    def _fail_notifs(_ws: str, _items: list[tuple[str, str]]) -> None:
        raise RuntimeError("sqlite busy notif")

    def _fail_reviews(_ws: str, _ids: list[str]) -> None:
        raise RuntimeError("sqlite busy review")

    worker = SseDeliveryWorker(
        auto_start=False,
        flush_notifications_fn=_fail_notifs,
        flush_reviews_fn=_fail_reviews,
    )

    total_clients = MAX_LOGGED_REQUEST_IDS + 4
    for idx in range(total_clients):
        with CorrelationEnvelope(
            request_id=f"req-fail-{idx:02d}",
            workspace_id="ws-fail-multi",
            trace_id="trace-shared-fail",
            langfuse_trace_id=None,
        ).bind():
            worker.enqueue_notification("ws-fail-multi", f"s-{idx}", f"n-{idx}")

    # Repeat an existing request_id to confirm deduplication in logged request_ids
    with CorrelationEnvelope(
        request_id="req-fail-00",
        workspace_id="ws-fail-multi",
        trace_id="trace-shared-fail",
        langfuse_trace_id=None,
    ).bind():
        worker.enqueue_notification("ws-fail-multi", "s-dup", "n-dup")

    for rid in ("req-rev-1", "req-rev-2"):
        with CorrelationEnvelope(request_id=rid, workspace_id="ws-fail-multi").bind():
            worker.enqueue_review("ws-fail-multi", f"rev-{rid}")

    assert worker.flush(timeout=2.0) is True
    assert request_id_var.get() is None
    assert workspace_id_var.get() is None
    assert trace_id_var.get() is None
    assert langfuse_trace_id_var.get() is None

    records = _parse_json_lines(capture_json_logs)
    notif_err = next(r for r in records if "notification delivery update(s)" in r["message"])
    assert notif_err["workspace_id"] == "ws-fail-multi"
    assert notif_err["request_id"] is None
    assert notif_err["trace_id"] == "trace-shared-fail"
    assert notif_err["request_ids"] == [f"req-fail-{i:02d}" for i in range(MAX_LOGGED_REQUEST_IDS)]
    assert notif_err["request_id_count"] == total_clients
    assert notif_err["request_ids_truncated"] is True

    rev_err = next(r for r in records if "review delivery update(s)" in r["message"])
    assert rev_err["workspace_id"] == "ws-fail-multi"
    assert rev_err["request_id"] is None
    assert rev_err["request_ids"] == ["req-rev-1", "req-rev-2"]
    assert rev_err["request_id_count"] == 2
    assert "request_ids_truncated" not in rev_err


def test_approve_review_enqueues_messenger_delivery_with_review_run_id(monkeypatch: pytest.MonkeyPatch) -> None:
    from api.deps import require_staff
    from api.v1.endpoints import staff_reviews as sr_ep
    from schemas.auth import User, UserRole

    app = FastAPI()
    app.include_router(sr_ep.router, prefix="/api/v1")

    staff_user = User(
        user_id="usr_staff_1",
        username="staff1",
        email="staff1@example.com",
        role=UserRole.STAFF,
        full_name="Staff One",
        created_at="2026-01-01T00:00:00+00:00",
    )
    app.dependency_overrides[sr_ep.get_current_workspace_id] = lambda: "ws-rev"
    app.dependency_overrides[require_staff] = lambda: staff_user

    from agents.orchestrator.review_store import Review

    fake_review = Review(
        review_id="rev-101",
        workspace_id="ws-rev",
        session_id=messenger.conversation_id_for("psid1"),
        run_id="run-orig-999",
        customer_message="Giá bao nhiêu?",
        draft_reply="Giá 100k.",
        reason="price_check",
        status="approved",
        final_reply="Giá 100k ạ.",
        staff_note="ok",
        created_at="2026-01-01T00:00:00+00:00",
        decided_at="2026-01-01T00:01:00+00:00",
        delivered=False,
    )
    fake_orch = MagicMock()
    fake_orch.decide.return_value = fake_review

    fake_queue = MagicMock()
    fake_queue.is_running = True

    monkeypatch.setattr(sr_ep.chat, "get_orchestrator", lambda _ws: fake_orch)
    monkeypatch.setattr(sr_ep, "get_messenger_queue", lambda: fake_queue)

    client = TestClient(app)
    resp = client.post(
        "/api/v1/staff/reviews/rev-101/decision",
        json={"decision": "approve", "reply": "Giá 100k ạ.", "note": "ok"},
    )
    assert resp.status_code == 200
    fake_queue.enqueue_review_delivery.assert_called_once()
    call_kwargs = fake_queue.enqueue_review_delivery.call_args.kwargs
    assert call_kwargs["trace_id"] == "run-orig-999"


@pytest.mark.asyncio
async def test_knowledge_reconcile_binds_workspace_context_across_operations(capture_json_logs: io.StringIO) -> None:
    from services.knowledge.schemas import DirectoryIndex, IndexDocumentEntry

    rec_logger = logging.getLogger("bizcare.test.reconcile")
    seen_ws: list[tuple[str, str | None]] = []

    mock_doc_store = MagicMock(spec=DocumentStore)
    mock_vec_store = MagicMock()
    mock_embedder = MagicMock()
    mock_pipeline = MagicMock()
    mock_pipeline.dry_run = False
    mock_pipeline.document_store = mock_doc_store
    mock_pipeline.vector_store = mock_vec_store
    mock_pipeline.embedder = mock_embedder

    mock_doc_store.list_workspaces.return_value = ["ws-rec-a", "ws-rec-b"]

    def _rebuild_index(ws: str, *, max_workers: int, manifests_out: dict[str, DocumentManifest]) -> DirectoryIndex:
        seen_ws.append(("rebuild", workspace_id_var.get()))
        rec_logger.info("rebuilding index for %s", ws)
        if ws == "ws-rec-a":
            manifest = DocumentManifest(
                workspace_id=ws,
                doc_id="stored.md",
                doc_key="key-a",
                doc_type=DocType.MARKDOWN,
                state=DocumentState.STORED,
                latest_version=1,
                latest_sha256="a" * 64,
                active_version=0,
                active_sha256="",
                created_at="2026-01-01T00:00:00Z",
                updated_at="2026-01-01T00:00:00Z",
            )
            manifests_out["key-a"] = manifest
            entry = IndexDocumentEntry.from_manifest(manifest)
        else:
            manifest = DocumentManifest(
                workspace_id=ws,
                doc_id="retracted.md",
                doc_key="key-b",
                doc_type=DocType.MARKDOWN,
                state=DocumentState.RETRACTED,
                latest_version=1,
                latest_sha256="b" * 64,
                active_version=0,
                active_sha256="",
                created_at="2026-01-01T00:00:00Z",
                updated_at="2026-01-01T00:00:00Z",
            )
            manifests_out["key-b"] = manifest
            entry = IndexDocumentEntry.from_manifest(manifest)
        return DirectoryIndex(workspace_id=ws, updated_at="2026-01-01T00:00:00Z", documents=[entry])

    def _reindex(ws: str, doc_id: str, *, actor: str) -> None:
        seen_ws.append(("reindex", workspace_id_var.get()))
        rec_logger.info("reindexing %s/%s by %s", ws, doc_id, actor)

    def _delete_chunks(ws: str, doc_id: str) -> None:
        seen_ws.append(("purge", workspace_id_var.get()))
        rec_logger.info("purging %s/%s", ws, doc_id)

    mock_doc_store.rebuild_index.side_effect = _rebuild_index
    mock_vec_store.collection_exists.return_value = True
    mock_vec_store.count_points.return_value = 3
    mock_vec_store.delete_document_chunks.side_effect = _delete_chunks
    mock_pipeline.reindex.side_effect = _reindex

    service = KnowledgeService(pipeline=mock_pipeline, max_workers=2)
    try:
        summary = await service.reconcile()
    finally:
        await service.close()

    assert summary["resumed_stored"] == 1
    assert summary["purged_retracted"] == 1
    assert workspace_id_var.get() is None
    assert ("rebuild", "ws-rec-a") in seen_ws
    assert ("reindex", "ws-rec-a") in seen_ws
    assert ("rebuild", "ws-rec-b") in seen_ws
    assert ("purge", "ws-rec-b") in seen_ws

    records = _parse_json_lines(capture_json_logs)
    rec_logs = [r for r in records if r["logger"] == "bizcare.test.reconcile"]
    assert any("rebuilding index for ws-rec-a" in r["message"] and r["workspace_id"] == "ws-rec-a" for r in rec_logs)
    assert any("reindexing ws-rec-a/stored.md" in r["message"] and r["workspace_id"] == "ws-rec-a" for r in rec_logs)
    assert any("rebuilding index for ws-rec-b" in r["message"] and r["workspace_id"] == "ws-rec-b" for r in rec_logs)
    assert any("purging ws-rec-b/retracted.md" in r["message"] and r["workspace_id"] == "ws-rec-b" for r in rec_logs)
