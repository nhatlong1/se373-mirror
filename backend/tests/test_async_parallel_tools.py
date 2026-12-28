"""Async parallel tool execution tests, latency benchmarks, and determinism regressions.

Verifies:
- BusinessApiClient httpx.AsyncClient concurrent GETs (5x200ms <= 250ms, no worker threads for HTTP)
- Async retry semantics (GET retries on 5xx/ConnectError; POST never retries)
- KnowledgeRetriever.aquery / aread_chunks non-blocking offloading + contextvars
- FaqAgent.aanswer 5x200ms parallel read batch <= 250ms, deterministic ToolMessage / EvidencePool order,
  submit_answer barrier, contextvars propagation, and sync wrapper inside an active event loop
- UC03Agent.arun 5x200ms parallel read batch <= 250ms via httpx.AsyncClient, deterministic ordering,
  ConfirmationGate write barrier + SKIPPED_WHILE_PAUSED, max_tool_calls + SKIPPED_AT_LIMIT,
  and sync wrapper inside an active event loop
- BizCareOrchestrator.ahandle invoking async uc02/uc03 nodes with RedactingSqliteSaver
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
import time
from pathlib import Path
from typing import Any, cast
from unittest.mock import patch

import httpx
import pytest
from langchain_core.messages import AIMessage, ToolMessage
from qdrant_client import models as qdrant_models

from agents.orchestrator.graph import BizCareOrchestrator
from agents.orchestrator.review_store import ReviewStore
from agents.orchestrator.uc02 import FaqAnswerer
from agents.uc02_faq.agent import FaqAgent
from agents.uc03_agent.agent import SKIPPED_AT_LIMIT, SKIPPED_WHILE_PAUSED, UC03Agent
from business_api.contract import BusinessMeta
from core.logging import trace_id_var, workspace_id_var
from memory.checkpoint import RedactingSqliteSaver
from memory.manager import ConversationMemoryManager
from services.knowledge.retriever import KnowledgeRetriever
from services.knowledge.schemas import (
    ChunkMetadata,
    ChunkReadResult,
    DocType,
    KnowledgeQueryResult,
    QueryStatus,
    RetrievedChunk,
    SparseVector,
)
from tools.api_client import ApiResponse, BusinessApiClient
from tools.confirmation import ConfirmationGate, PendingActionStore
from tools.identity import IdentityGuard
from tools.service import ToolService
from tools.ticket_service import TicketService
from tools.ticket_store import TicketStore
from tools.workspace import Workspace

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _sample_meta() -> BusinessMeta:
    return BusinessMeta.model_validate(
        {
            "workspace_id": "ws-async",
            "name": "Async Test Shop",
            "industry": "Tiệm hoa",
            "timezone": "Asia/Ho_Chi_Minh",
            "product": {"label": "hoa tươi"},
            "booking": {
                "label": "lịch tư vấn",
                "code_example": "TV2001",
                "services": [{"id": "studio", "label": "Tư vấn tại studio"}],
            },
        }
    )


def _make_chunk_metadata(doc_id: str, title: str, section: str, text: str, chunk_index: int = 0) -> ChunkMetadata:
    return ChunkMetadata(
        doc_id=doc_id,
        content_sha256="a" * 64,
        version=1,
        title=title,
        doc_type=DocType.MARKDOWN,
        location=section,
        heading_path=[section],
        chunk_index=chunk_index,
        chunk_count=1,
        embedding_model="test-embed",
        indexed_at="2026-01-01T00:00:00Z",
        page_content=text,
    )


async def _measure_event_loop_lag(stop: asyncio.Event, interval: float = 0.01) -> float:
    """Measure maximum event-loop scheduling lag while an async workload runs."""
    max_lag = 0.0
    while not stop.is_set():
        t0 = time.perf_counter()
        await asyncio.sleep(interval)
        lag = (time.perf_counter() - t0) - interval
        if lag > max_lag:
            max_lag = lag
    return max_lag


class _ScriptedAsyncLLM:
    """Minimal LangChain-compatible fake chat model with native async ainvoke."""

    def __init__(self, responses: list[AIMessage]) -> None:
        self._responses = list(responses)
        self.calls: list[list[Any]] = []

    def bind_tools(self, tools: Any, **kwargs: Any) -> _ScriptedAsyncLLM:
        return self

    def invoke(self, messages: Any, config: Any = None, **kwargs: Any) -> AIMessage:
        self.calls.append(list(messages))
        return self._responses.pop(0) if self._responses else AIMessage(content="done")

    async def ainvoke(self, messages: Any, config: Any = None, **kwargs: Any) -> AIMessage:
        self.calls.append(list(messages))
        await asyncio.sleep(0)
        return self._responses.pop(0) if self._responses else AIMessage(content="done")


class _AsyncDelayedRetriever:
    """Fake KnowledgeRetriever supporting both sync and native async methods with per-query delays."""

    def __init__(
        self, delays: dict[str, float], context_capture: list[tuple[str | None, str | None]] | None = None
    ) -> None:
        self._delays = delays
        self._context_capture = context_capture
        self.async_calls: list[str] = []
        self.sync_calls: list[str] = []

    def query(
        self, workspace_id: str, query_text: str, *, top_k: int = 5, doc_id: str | None = None, **kwargs: Any
    ) -> KnowledgeQueryResult:
        if query_text not in self._delays:
            return KnowledgeQueryResult(
                workspace_id=workspace_id,
                status=QueryStatus.INSUFFICIENT_KNOWLEDGE,
                relevance_threshold=0.0,
                chunks=[],
            )
        self.sync_calls.append(query_text)
        return KnowledgeQueryResult(
            workspace_id=workspace_id,
            status=QueryStatus.RETRIEVED,
            relevance_threshold=0.0,
            chunks=self._make_hits(query_text),
        )

    async def aquery(
        self, workspace_id: str, query_text: str, *, top_k: int = 5, doc_id: str | None = None, **kwargs: Any
    ) -> KnowledgeQueryResult:
        if query_text not in self._delays:
            return KnowledgeQueryResult(
                workspace_id=workspace_id,
                status=QueryStatus.INSUFFICIENT_KNOWLEDGE,
                relevance_threshold=0.0,
                chunks=[],
            )
        self.async_calls.append(query_text)
        if self._context_capture is not None:
            self._context_capture.append((trace_id_var.get(), workspace_id_var.get()))
        await asyncio.sleep(self._delays[query_text])
        return KnowledgeQueryResult(
            workspace_id=workspace_id,
            status=QueryStatus.RETRIEVED,
            relevance_threshold=0.0,
            chunks=self._make_hits(query_text),
        )

    def read_chunks(
        self, workspace_id: str, doc_id: str, start_chunk: int = 0, limit: int = 4, **kwargs: Any
    ) -> ChunkReadResult:
        chunks = self._make_read(doc_id, start_chunk)
        return ChunkReadResult(
            workspace_id=workspace_id,
            doc_id=doc_id,
            start_chunk=start_chunk,
            limit=limit,
            total_chunks=len(chunks),
            chunks=chunks,
        )

    async def aread_chunks(
        self, workspace_id: str, doc_id: str, start_chunk: int = 0, limit: int = 4, **kwargs: Any
    ) -> ChunkReadResult:
        if self._context_capture is not None:
            self._context_capture.append((trace_id_var.get(), workspace_id_var.get()))
        await asyncio.sleep(self._delays.get(doc_id, 0.2))
        chunks = self._make_read(doc_id, start_chunk)
        return ChunkReadResult(
            workspace_id=workspace_id,
            doc_id=doc_id,
            start_chunk=start_chunk,
            limit=limit,
            total_chunks=len(chunks),
            chunks=chunks,
        )

    def _make_hits(self, question: str) -> list[RetrievedChunk]:
        meta = _make_chunk_metadata(
            doc_id=f"doc-{question}",
            title=f"Policy {question}",
            section=f"Section {question}",
            text=f"Chính sách chính thức cho {question}: hỗ trợ đổi trả trong 7 ngày.",
        )
        return [RetrievedChunk(similarity=0.9, fused_rank=0, chunk_metadata=meta)]

    def _make_read(self, doc_id: str, start_index: int) -> list[RetrievedChunk]:
        meta = _make_chunk_metadata(
            doc_id=doc_id,
            title=f"Title {doc_id}",
            section=f"Read {doc_id}",
            text=f"Nội dung chi tiết của {doc_id} chunk {start_index}.",
            chunk_index=start_index,
        )
        return [RetrievedChunk(similarity=0.9, fused_rank=0, chunk_metadata=meta)]


# ---------------------------------------------------------------------------
# 1. BusinessApiClient async HTTP tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_business_api_client_async_5x200ms_parallel_no_worker_threads() -> None:
    """5 concurrent async GET calls at 200ms each complete in <= 250ms with zero asyncio.to_thread calls."""

    async def handler(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.2)
        return httpx.Response(200, json={"path": request.url.path, "query": str(request.url.query)})

    async_client = httpx.AsyncClient(
        base_url="https://api.example.test",
        transport=httpx.MockTransport(handler),
    )
    api = BusinessApiClient(
        base_url="https://api.example.test",
        token="test-key",
        async_http_client=async_client,
    )

    try:
        with patch.object(
            BusinessApiClient, "request", side_effect=AssertionError("Sync HTTP request must not be called")
        ):
            stop = asyncio.Event()
            lag_task = asyncio.create_task(_measure_event_loop_lag(stop))
            t0 = time.perf_counter()
            results = await asyncio.gather(*(api.aget(f"/items/{i}", params={"i": i}) for i in range(5)))
            elapsed = time.perf_counter() - t0
            stop.set()
            max_lag = await lag_task

        assert len(results) == 5
        assert all(isinstance(r, ApiResponse) and r.ok for r in results)
        assert [r.data["path"] for r in results] == [f"/items/{i}" for i in range(5)]
        assert elapsed <= 0.25, f"Expected <= 0.25s for 5x200ms parallel async GETs, got {elapsed:.3f}s"
        assert max_lag < 0.05, f"Event loop stalled (max_lag={max_lag:.3f}s)"
    finally:
        await api.aclose()


@pytest.mark.asyncio
async def test_business_api_client_async_retry_read_not_write() -> None:
    """GET retries on 503; non-idempotent POST never retries."""
    get_attempts = 0
    post_attempts = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal get_attempts, post_attempts
        if request.method == "GET":
            get_attempts += 1
            if get_attempts == 1:
                return httpx.Response(503, json={"error": "temporary"})
            return httpx.Response(200, json={"ok": True})
        post_attempts += 1
        return httpx.Response(503, json={"error": "down"})

    async def _no_sleep(_seconds: float) -> None:
        return None

    api = BusinessApiClient(
        base_url="https://api.example.test",
        token="test-key",
        async_http_client=httpx.AsyncClient(
            base_url="https://api.example.test",
            transport=httpx.MockTransport(handler),
        ),
        async_sleep=_no_sleep,
    )
    try:
        res = await api.aget("/orders/ORD-1")
        assert res.ok is True
        assert res.data == {"ok": True}
        assert get_attempts == 2

        write_res = await api.apost("/bookings", json={"date": "2026-05-01"}, idempotent=False)
        assert write_res.ok is False
        assert write_res.status_code == 503
        assert post_attempts == 1
    finally:
        await api.aclose()


# ---------------------------------------------------------------------------
# 2. KnowledgeRetriever async offloading + contextvars
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_knowledge_retriever_aquery_non_blocking_and_preserves_contextvars() -> None:
    """KnowledgeRetriever.aquery offloads blocking vector store calls without stalling the event loop."""
    seen_ctx: list[tuple[str | None, str | None]] = []

    class _BlockingVectorStore:
        def hybrid_query(
            self,
            *,
            workspace_id: str,
            dense_vector: list[float],
            sparse_vector: SparseVector,
            prefetch_limit: int,
            **kwargs: Any,
        ) -> list[qdrant_models.ScoredPoint]:
            seen_ctx.append((trace_id_var.get(), workspace_id_var.get()))
            time.sleep(0.2)
            meta = _make_chunk_metadata(
                doc_id="doc-1",
                title="Shipping",
                section="Fees",
                text="Phí ship nội thành 20.000đ.",
            )
            return [
                qdrant_models.ScoredPoint(
                    id="pt-1",
                    version=1,
                    score=0.91,
                    payload=meta.model_dump(),
                    vector={"dense": [0.1, 0.2, 0.3]},
                )
            ]

    class _FakeEmbedder:
        def embed_query(self, text: str, **kwargs: Any) -> list[float]:
            return [0.1, 0.2, 0.3]

        def embed_sparse_query(self, text: str, **kwargs: Any) -> SparseVector:
            return SparseVector(indices=[1], values=[1.0])

    retriever = KnowledgeRetriever(
        vector_store=cast(Any, _BlockingVectorStore()),
        embedder=cast(Any, _FakeEmbedder()),
    )
    t_tok = trace_id_var.set("trace-kr-1")
    w_tok = workspace_id_var.set("ws-kr")
    try:
        stop = asyncio.Event()
        lag_task = asyncio.create_task(_measure_event_loop_lag(stop))
        res = await retriever.aquery("ws-kr", "phí ship", top_k=3, relevance_threshold=0.0)
        stop.set()
        max_lag = await lag_task
    finally:
        workspace_id_var.reset(w_tok)
        trace_id_var.reset(t_tok)

    assert res.status == QueryStatus.RETRIEVED
    assert len(res.chunks) == 1
    assert res.chunks[0].chunk_metadata.doc_id == "doc-1"
    assert seen_ctx == [("trace-kr-1", "ws-kr")]
    assert max_lag < 0.05, f"Blocking retriever stalled event loop (max_lag={max_lag:.3f}s)"


# ---------------------------------------------------------------------------
# 3. FaqAgent parallel read-only batch, ordering, barrier, contextvars, sync wrapper
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_faq_agent_5x200ms_parallel_batch_and_deterministic_order(monkeypatch: pytest.MonkeyPatch) -> None:
    """5 search_kb calls with reversed delays (200ms..40ms) run in <= 250ms and preserve call order."""
    monkeypatch.setenv("UC02_SINGLE_CALL_SUBMIT_ENABLED", "true")
    delays = {
        "q0": 0.20,
        "q1": 0.16,
        "q2": 0.12,
        "q3": 0.08,
        "q4": 0.04,
    }
    captured_ctx: list[tuple[str | None, str | None]] = []
    retriever = _AsyncDelayedRetriever(delays=delays, context_capture=captured_ctx)

    tool_calls = [{"id": f"tc-{i}", "name": "search_kb", "args": {"query": f"q{i}"}} for i in range(5)]
    submit_call = {
        "id": "tc-submit",
        "name": "submit_answer",
        "args": {
            "answerable": True,
            "answer": "Theo chính sách, hỗ trợ đổi trả trong 7 ngày [1].",
            "citations": [
                {
                    "source": 1,
                    "quote": "Chính sách chính thức cho q0: hỗ trợ đổi trả trong 7 ngày.",
                }
            ],
        },
    }
    llm = _ScriptedAsyncLLM(
        [
            AIMessage(content="", tool_calls=tool_calls),
            AIMessage(content="", tool_calls=[submit_call]),
        ]
    )
    agent = FaqAgent(
        workspace_id="ws-faq",
        llm=llm,
        retriever=retriever,  # type: ignore[arg-type]
        catalog_provider=lambda _ws: [],
    )
    agent.max_retrieval_rounds = 5
    agent.max_tool_concurrency = 5

    t_tok = trace_id_var.set("trace-faq-parallel")
    w_tok = workspace_id_var.set("ws-faq")
    try:
        stop = asyncio.Event()
        lag_task = asyncio.create_task(_measure_event_loop_lag(stop))
        t0 = time.perf_counter()
        result = await agent.aanswer("Chính sách đổi trả thế nào?", history=[])
        elapsed = time.perf_counter() - t0
        stop.set()
        max_lag = await lag_task
    finally:
        workspace_id_var.reset(w_tok)
        trace_id_var.reset(t_tok)

    assert elapsed <= 0.25, f"Expected <= 0.25s for 5x200ms FaqAgent batch, got {elapsed:.3f}s"
    assert max_lag < 0.05, f"Event loop stalled (max_lag={max_lag:.3f}s)"
    assert result["no_info"] is False
    # Deterministic commit order matches tool_calls [q0..q4], NOT reverse completion order [q4..q0].
    assert result["queries"] == ["q0", "q1", "q2", "q3", "q4"]
    assert [r["doc_id"] for r in result["retrieved"]] == ["doc-q0", "doc-q1", "doc-q2", "doc-q3", "doc-q4"]
    assert result["citations"][0]["doc_id"] == "doc-q0"
    # Second LLM call received ToolMessages in exact tool_call_id order.
    second_call_msgs = llm.calls[1]
    tool_msgs = [m for m in second_call_msgs if isinstance(m, ToolMessage)]
    assert [m.tool_call_id for m in tool_msgs] == ["tc-0", "tc-1", "tc-2", "tc-3", "tc-4"]
    # contextvars propagated into all 5 concurrent tasks.
    assert len(captured_ctx) == 5
    assert all(ctx == ("trace-faq-parallel", "ws-faq") for ctx in captured_ctx)


@pytest.mark.asyncio
async def test_faq_agent_submit_answer_barrier_and_sync_wrapper_in_running_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Read calls before submit_answer commit before validation; sync .answer() works inside a running loop."""
    monkeypatch.setenv("UC02_SINGLE_CALL_SUBMIT_ENABLED", "true")
    retriever = _AsyncDelayedRetriever(delays={"q0": 0.02, "q1": 0.01})
    llm = _ScriptedAsyncLLM(
        [
            AIMessage(
                content="",
                tool_calls=[
                    {"id": "tc-0", "name": "search_kb", "args": {"query": "q0"}},
                    {"id": "tc-1", "name": "search_kb", "args": {"query": "q1"}},
                    {
                        "id": "tc-submit",
                        "name": "submit_answer",
                        "args": {
                            "answerable": True,
                            "answer": "Hỗ trợ đổi trả trong 7 ngày [2].",
                            "citations": [
                                {
                                    "source": 2,
                                    "quote": "Chính sách chính thức cho q1: hỗ trợ đổi trả trong 7 ngày.",
                                }
                            ],
                        },
                    },
                ],
            )
        ]
    )
    agent = FaqAgent(
        workspace_id="ws-faq",
        llm=llm,
        retriever=retriever,  # type: ignore[arg-type]
        catalog_provider=lambda _ws: [],
    )
    # Calling sync .answer() while an asyncio event loop is already running must not crash.
    result = agent.answer("Đổi trả sao?", history=[])
    assert result["no_info"] is False
    assert result["citations"][0]["doc_id"] == "doc-q1"


# ---------------------------------------------------------------------------
# 4. UC03Agent parallel read batch, ConfirmationGate barrier, max_tool_calls, sync wrapper
# ---------------------------------------------------------------------------


def _build_uc03_agent(
    tmp_path: Path,
    *,
    llm: Any,
    async_handler: Any,
    max_tool_calls: int = 8,
    max_tool_concurrency: int = 5,
) -> UC03Agent:
    # Use in-memory SQLite to avoid cross-worker disk fsync contention under pytest-xdist.
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    saver = RedactingSqliteSaver(conn, workspace_id="ws-async")
    saver.setup()
    memory = ConversationMemoryManager(workspace_id="ws-async", checkpointer=saver)
    gate = ConfirmationGate(PendingActionStore(tmp_path / "pending.db"), checkpointer=saver)
    guard = IdentityGuard(tmp_path / "identity.db")
    tickets = TicketService(TicketStore(tmp_path / "tickets.db"))

    api = BusinessApiClient(
        base_url="https://api.example.test",
        token="test-key",
        async_http_client=httpx.AsyncClient(
            base_url="https://api.example.test",
            transport=httpx.MockTransport(async_handler),
        ),
    )
    workspace = Workspace(workspace_id="ws-async", meta=_sample_meta(), api=api)
    service = ToolService(workspace, gate, guard)
    return UC03Agent(
        workspace_id="ws-async",
        llm=llm,
        service=service,
        max_tool_calls=max_tool_calls,
        max_tool_concurrency=max_tool_concurrency,
        confirmation_gate=gate,
        identity_guard=guard,
        memory_manager=memory,
        checkpointer=saver,
        ticket_service=tickets,
    )


@pytest.mark.asyncio
async def test_uc03_agent_5x200ms_parallel_read_batch_and_deterministic_order(tmp_path: Path) -> None:
    """5 read-only tool calls via httpx.AsyncClient at 200ms..40ms complete in <= 250ms with exact order."""
    delays = {"p0": 0.20, "p1": 0.16, "p2": 0.12, "p3": 0.08, "p4": 0.04}

    async def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode() or "{}")
        q = body.get("query", "p0")
        await asyncio.sleep(delays.get(q, 0.20))
        return httpx.Response(
            200,
            json={"items": [{"sku": q, "name": f"Product {q}", "price_vnd": 100000}], "total": 1},
        )

    tool_calls = [{"id": f"call-{i}", "name": "list_products", "args": {"query": f"p{i}"}} for i in range(5)]
    llm = _ScriptedAsyncLLM(
        [
            AIMessage(content="Xin chào! Em có thể hỗ trợ gì ạ?"),
            AIMessage(content="", tool_calls=tool_calls),
            AIMessage(content="Đã tìm thấy đầy đủ 5 sản phẩm ạ."),
        ]
    )
    agent = _build_uc03_agent(tmp_path, llm=llm, async_handler=handler, max_tool_calls=8, max_tool_concurrency=5)
    try:
        with (
            patch.object(
                BusinessApiClient, "request", side_effect=AssertionError("Sync HTTP request must not be called")
            ),
            patch("agents.uc03_agent.agent.detect_sensitive_pii", return_value={}),
            patch("utils.pii_mask._get_client", side_effect=RuntimeError("offline")),
        ):
            # Warm up lazy module imports & SQLite page cache before timing the 5x200ms batch.
            await agent.arun("Xin chào", session_id="s-warmup")
            llm.calls.clear()

            stop = asyncio.Event()
            lag_task = asyncio.create_task(_measure_event_loop_lag(stop))
            t0 = time.perf_counter()
            out = await agent.arun("Tìm 5 sản phẩm giúp em", session_id="s-par")
            elapsed = time.perf_counter() - t0
            stop.set()
            max_lag = await lag_task

        assert elapsed <= 0.25, f"Expected <= 0.25s for 5x200ms UC03 read batch, got {elapsed:.3f}s"
        assert max_lag < 0.05, f"Event loop stalled (max_lag={max_lag:.3f}s)"
        assert out["tool_calls_count"] == 5
        skus = [o["data"]["items"][0]["sku"] for o in out["tool_outputs"]]
        assert skus == ["p0", "p1", "p2", "p3", "p4"]
        tool_msgs = [m for m in llm.calls[1] if isinstance(m, ToolMessage)]
        assert [m.tool_call_id for m in tool_msgs] == [f"call-{i}" for i in range(5)]
    finally:
        await agent.aclose()


@pytest.mark.asyncio
async def test_uc03_agent_write_barrier_skips_trailing_reads(tmp_path: Path) -> None:
    """A write tool pausing for ConfirmationGate prevents trailing read tools from running (SKIPPED_WHILE_PAUSED)."""
    executed_queries: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode() or "{}")
        if request.url.path == "/list_products":
            q = body.get("query", "")
            executed_queries.append(q)
            await asyncio.sleep(0.02)
            return httpx.Response(
                200,
                json={"items": [{"sku": q, "name": f"Product {q}", "price_vnd": 100000}], "total": 1},
            )
        if request.url.path == "/create_booking":
            return httpx.Response(
                200,
                json={
                    "outcome": "preview",
                    "summary": "Đặt lịch tư vấn khung SLOT-1 cho An (0901234567).",
                },
            )
        return httpx.Response(200, json={"ok": True})

    llm = _ScriptedAsyncLLM(
        [
            AIMessage(
                content="",
                tool_calls=[
                    {"id": "c-r1", "name": "list_products", "args": {"query": "before-1"}},
                    {"id": "c-r2", "name": "list_products", "args": {"query": "before-2"}},
                    {
                        "id": "c-w1",
                        "name": "create_booking",
                        "args": {
                            "slot_id": "SLOT-1",
                            "customer": {"full_name": "An", "phone": "0901234567"},
                        },
                    },
                    {"id": "c-r3", "name": "list_products", "args": {"query": "after-write"}},
                ],
            )
        ]
    )
    agent = _build_uc03_agent(tmp_path, llm=llm, async_handler=handler, max_tool_calls=8)
    try:
        with patch("agents.uc03_agent.agent.detect_sensitive_pii", return_value={}):
            out = await agent.arun("Xem sản phẩm rồi đặt lịch", session_id="s-barrier")
        assert set(executed_queries) == {"before-1", "before-2"}
        assert "after-write" not in executed_queries
        # c-r3 must receive SKIPPED_WHILE_PAUSED ToolMessage
        tool_msgs = [m for m in out["messages"] if isinstance(m, dict) and m.get("type") == "tool"]
        assert [m["tool_call_id"] for m in tool_msgs] == ["c-r1", "c-r2", "c-w1", "c-r3"]
        last_payload = json.loads(tool_msgs[-1]["content"])
        assert last_payload == {"status": "skipped", "message": SKIPPED_WHILE_PAUSED}
    finally:
        await agent.aclose()


@pytest.mark.asyncio
async def test_uc03_agent_max_tool_calls_limit_and_sync_wrapper_in_running_loop(tmp_path: Path) -> None:
    """Overflow calls beyond max_tool_calls get SKIPPED_AT_LIMIT; sync .run() works inside a running loop."""
    executed: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode() or "{}")
        q = body.get("query", "")
        executed.append(q)
        return httpx.Response(
            200,
            json={"items": [{"sku": q, "name": f"Product {q}", "price_vnd": 100000}], "total": 1},
        )

    llm = _ScriptedAsyncLLM(
        [
            AIMessage(
                content="",
                tool_calls=[
                    {"id": "c-0", "name": "list_products", "args": {"query": "q0"}},
                    {"id": "c-1", "name": "list_products", "args": {"query": "q1"}},
                    {"id": "c-2", "name": "list_products", "args": {"query": "q2"}},
                ],
            ),
            AIMessage(content="Đã trả lời theo giới hạn."),
        ]
    )
    agent = _build_uc03_agent(tmp_path, llm=llm, async_handler=handler, max_tool_calls=2)
    try:
        # Calling sync .run() inside an active asyncio event loop must not raise nested-loop errors.
        with patch("agents.uc03_agent.agent.detect_sensitive_pii", return_value={}):
            out = agent.run("Tìm 3 sản phẩm", session_id="s-limit")
        assert out["tool_calls_count"] == 2
        assert len(executed) == 2
        tool_msgs = [m for m in out["messages"] if isinstance(m, dict) and m.get("type") == "tool"]
        assert [m["tool_call_id"] for m in tool_msgs] == ["c-0", "c-1", "c-2"]
        overflow_payload = json.loads(tool_msgs[-1]["content"])
        assert overflow_payload == {"status": "skipped", "message": SKIPPED_AT_LIMIT.format(max=2)}
    finally:
        await agent.aclose()


# ---------------------------------------------------------------------------
# 5. BizCareOrchestrator.ahandle + RedactingSqliteSaver async integration
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_orchestrator_ahandle_invokes_async_uc02_and_uc03_nodes(tmp_path: Path) -> None:
    """BizCareOrchestrator.ahandle runs async _auc02 and _auc03 nodes via RedactingSqliteSaver."""
    uc02_async_called = False
    uc03_async_called = False

    class _FakeUC01:
        def classify(self, message: str, workspace_id: str, **kwargs: Any) -> dict[str, Any]:
            if "chính sách" in message.lower():
                return {
                    "result": {
                        "primary_intent": "faq",
                        "intents": ["faq"],
                        "confidence": 0.95,
                        "route": "answer",
                        "entities": {},
                        "missing_fields": [],
                    },
                    "plan": [{"intent": "faq", "route": "answer"}],
                    "route": "answer",
                }
            return {
                "result": {
                    "primary_intent": "order_status",
                    "intents": ["order_status"],
                    "confidence": 0.95,
                    "route": "action",
                    "entities": {},
                    "missing_fields": [],
                },
                "plan": [{"intent": "order_status", "route": "action"}],
                "route": "action",
            }

    class _AsyncFaqAgent:
        def answer(self, question: str, history: list[str], **kwargs: Any) -> dict[str, Any]:
            raise AssertionError("Sync answer() should not be called when aanswer() is available")

        async def aanswer(self, question: str, history: list[str], **kwargs: Any) -> dict[str, Any]:
            nonlocal uc02_async_called
            uc02_async_called = True
            await asyncio.sleep(0.01)
            return {
                "reply": "Chính sách đổi trả trong 7 ngày ạ.",
                "citations": [],
                "retrieved": [],
                "no_info": False,
            }

    class _AsyncUC03Agent:
        def run(self, **kwargs: Any) -> dict[str, Any]:
            raise AssertionError("Sync run() should not be called when arun() is available")

        async def arun(self, **kwargs: Any) -> dict[str, Any]:
            nonlocal uc03_async_called
            uc03_async_called = True
            await asyncio.sleep(0.01)
            return {
                "reply": "Đơn hàng của anh/chị đang được giao ạ.",
                "tool_calls_count": 2,
                "tool_outputs": [],
                "verified_info": {},
                "ungrounded_facts": [],
            }

    conn = sqlite3.connect(str(tmp_path / "orch.db"), check_same_thread=False)
    saver = RedactingSqliteSaver(conn, workspace_id="ws-orch")
    saver.setup()
    memory = ConversationMemoryManager(workspace_id="ws-orch", checkpointer=saver)
    reviews = ReviewStore(tmp_path / "reviews.db")
    traces: list[dict[str, Any]] = []

    orch = BizCareOrchestrator(
        "ws-orch",
        enable_reviewer=False,
        uc01=cast(Any, _FakeUC01()),
        uc03_factory=cast(Any, lambda _ws: _AsyncUC03Agent()),
        faq=FaqAnswerer(factory=lambda _ws, _ns, _llm: _AsyncFaqAgent()),
        memory=memory,
        reviews=reviews,
        checkpointer=saver,
        trace_writer=lambda _ws, rec: traces.append(rec),
    )

    res_faq = await orch.ahandle("Cho em hỏi chính sách đổi trả", session_id="s-orch")
    res_order = await orch.ahandle("Kiểm tra đơn hàng giúp em", session_id="s-orch")

    assert uc02_async_called is True
    assert uc03_async_called is True
    assert res_faq.handler == "uc02"
    assert "7 ngày" in res_faq.reply
    assert res_order.handler == "uc03"
    assert res_order.tool_calls_count == 2
    assert len(traces) == 2
