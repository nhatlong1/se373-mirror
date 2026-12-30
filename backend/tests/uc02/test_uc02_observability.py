"""Unit tests for UC-02 Langfuse tool/catalog spans, OTel propagation, and retrieval round history."""

from __future__ import annotations

import asyncio
import contextvars
import logging
import time
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from langchain_core.messages import AIMessage
from opentelemetry import context as otel_context
from opentelemetry import trace as otel_trace

from agents.uc02_faq.agent import (
    _CATALOG_CACHE,
    FaqAgent,
    _catalog_from_document_store,
    _EvidencePool,
)
from observability.langfuse_client import reset_langfuse_client
from observability.tracer import HelpdeskTraceCallbackHandler
from services.knowledge.document_store import DocumentStore
from services.knowledge.retriever import _emit_retrieval_trace
from services.knowledge.schemas import (
    ChunkMetadata,
    ChunkReadResult,
    DirectoryIndex,
    DocType,
    DocumentMetadata,
    DocumentState,
    IndexDocumentEntry,
    KnowledgeQueryResult,
    QueryStatus,
    RetrievedChunk,
)
from services.knowledge.table_query import build_tables_payload_from_csv

if TYPE_CHECKING:
    from tests.conftest import FakeS3Client

WS = "moc-mien-florist"


class _FakeOtelSpan(otel_trace.NonRecordingSpan):
    """Minimal OTel Span stub accepted by ``opentelemetry.trace.get_current_span``."""

    def __init__(self, name: str) -> None:
        super().__init__(otel_trace.INVALID_SPAN_CONTEXT)
        self.name = name


class _FakeLangfuseObservation:
    """In-memory Langfuse observation recording start, update, and end-timestamp payloads."""

    def __init__(self, start_kwargs: dict[str, Any]) -> None:
        self.start_kwargs = dict(start_kwargs)
        self.updates: list[dict[str, Any]] = []
        self.start_time_ns: int = time.time_ns()
        self.end_time_ns: int | None = None
        self.exited = False
        self._otel_span = _FakeOtelSpan(str(start_kwargs.get("name") or ""))

    def update(self, **kwargs: Any) -> None:
        self.updates.append(dict(kwargs))

    def end(self, *, end_time: int | None = None) -> None:
        self.end_time_ns = end_time if end_time is not None else time.time_ns()
        self.exited = True

    @property
    def duration_ms(self) -> float:
        assert self.end_time_ns is not None
        return (self.end_time_ns - self.start_time_ns) / 1_000_000

    @property
    def last_update(self) -> dict[str, Any]:
        return self.updates[-1] if self.updates else {}


class _FakeLangfuseClient:
    """Minimal Langfuse v3 client stub capturing all started observations."""

    def __init__(self) -> None:
        self.observations: list[_FakeLangfuseObservation] = []

    def start_observation(self, **kwargs: Any) -> _FakeLangfuseObservation:
        obs = _FakeLangfuseObservation(kwargs)
        self.observations.append(obs)
        return obs

    def start_as_current_observation(self, **kwargs: Any) -> Any:
        obs = _FakeLangfuseObservation(kwargs)
        self.observations.append(obs)

        @contextmanager
        def _cm():
            try:
                yield obs
            finally:
                obs.end()

        return _cm()


def _make_store(fake_s3: FakeS3Client) -> DocumentStore:
    store = DocumentStore(
        endpoint_url="http://fake-s3:8333",
        access_key="fake-key",
        secret_key="fake-secret",  # pragma: allowlist secret
        region_name="us-east-1",
    )
    store._s3 = fake_s3  # type: ignore[assignment]
    return store


def _seed_csv(store: DocumentStore, ws: str, doc_id: str, csv_text: str, title: str = "Bảng giá") -> None:
    tables_payload = build_tables_payload_from_csv(csv_text.lstrip("\ufeff"), sheet_name=title)
    store.store_document(
        workspace_id=ws,
        doc_id=doc_id,
        version=1,
        filename=Path(doc_id).name,
        content_bytes=csv_text.encode("utf-8"),
        actor="tester",
        doc_type=DocType.CSV,
        title=title,
        tables_payload=tables_payload,
    )
    store.record_indexed(ws, doc_id, 1, chunk_count=1, actor="tester")


def _make_hit(
    doc_id: str, idx: int, text: str, title: str = "Chính sách", doc_type: DocType = DocType.MARKDOWN
) -> RetrievedChunk:
    return RetrievedChunk(
        similarity=0.92,
        fused_rank=0,
        chunk_metadata=ChunkMetadata(
            doc_id=doc_id,
            content_sha256="sha-" + doc_id,
            version=1,
            title=title,
            doc_type=doc_type,
            location=title,
            heading_path=[title],
            chunk_index=idx,
            chunk_count=2,
            embedding_model="test",
            indexed_at="2026-10-19T00:00:00Z",
            page_content=text,
        ),
    )


class _TracingStubRetriever:
    """Stub retriever that emits retrieval traces through _emit_retrieval_trace like KnowledgeRetriever."""

    def __init__(
        self,
        search_hits: list[RetrievedChunk] | None = None,
        read_hits: list[RetrievedChunk] | None = None,
    ) -> None:
        self.search_hits = list(search_hits or [])
        self.read_hits = list(read_hits or [])
        self.queries: list[str] = []
        self.reads: list[tuple[str, int, int]] = []

    def query(
        self,
        workspace_id: str,
        query_text: str,
        *,
        trace_callback: Any = None,
        **kwargs: Any,
    ) -> KnowledgeQueryResult:
        self.queries.append(query_text)
        _emit_retrieval_trace(
            trace_callback,
            query=query_text,
            chunks=self.search_hits,
            latency_ms=5.0,
            status="success" if self.search_hits else "insufficient_knowledge",
            operation="query",
        )
        return KnowledgeQueryResult(
            workspace_id=workspace_id,
            status=QueryStatus.RETRIEVED if self.search_hits else QueryStatus.INSUFFICIENT_KNOWLEDGE,
            relevance_threshold=0.05,
            chunks=list(self.search_hits),
        )

    def read_chunks(
        self,
        workspace_id: str,
        doc_id: str,
        start_chunk: int = 0,
        limit: int = 10,
        *,
        trace_callback: Any = None,
    ) -> ChunkReadResult:
        self.reads.append((doc_id, start_chunk, limit))
        _emit_retrieval_trace(
            trace_callback,
            query=f"read_chunks:{doc_id}[{start_chunk}:{start_chunk + limit}]",
            chunks=self.read_hits,
            latency_ms=3.5,
            status="success",
            operation="read_chunks",
        )
        return ChunkReadResult(
            workspace_id=workspace_id,
            doc_id=doc_id,
            start_chunk=start_chunk,
            limit=limit,
            total_chunks=len(self.read_hits),
            chunks=list(self.read_hits),
        )


class _ScriptedLLM:
    def __init__(self, tool_responses: list[AIMessage], drafts: list[dict[str, Any]] | None = None) -> None:
        self._tool_responses = list(tool_responses)
        self._drafts = list(drafts or [])

    def bind_tools(self, tools: list[Any]) -> _ScriptedLLM:
        return self

    def with_structured_output(self, schema: Any) -> Any:
        parent = self

        class _Structured:
            def invoke(self, messages: Any) -> Any:
                raw = parent._drafts.pop(0)
                return schema.model_validate(raw)

        return _Structured()

    def invoke(self, messages: Any) -> AIMessage:
        if self._tool_responses:
            return self._tool_responses.pop(0)
        return AIMessage(content="", tool_calls=[])


@pytest.fixture(autouse=True)
def _reset_caches():
    _CATALOG_CACHE.clear()
    reset_langfuse_client()
    yield
    _CATALOG_CACHE.clear()
    reset_langfuse_client()


def test_uc02_all_tools_emit_langfuse_tool_spans_and_local_tool_calls(
    monkeypatch: pytest.MonkeyPatch,
    fake_s3: FakeS3Client,
    tmp_path: Path,
):
    """Full UC-02 turn calling list_documents, query_table, search_kb, read_chunks, and submit_answer."""
    monkeypatch.setenv("UC02_SINGLE_CALL_SUBMIT_ENABLED", "true")
    fake_lf = _FakeLangfuseClient()
    monkeypatch.setattr("observability.langfuse_client.get_langfuse_client", lambda: fake_lf)

    store = _make_store(fake_s3)
    csv_text = "Tên sản phẩm,Giá bán\nBó hoa hồng,250.000đ\nBó hoa hướng dương,180.000đ\n"
    _seed_csv(store, WS, "25-bang-gia.csv", csv_text, title="Bảng giá hoa")

    search_hit = _make_hit("01-policy.md", 0, "Giao hàng nội thành trong 2 giờ.", title="Chính sách giao hàng")
    read_hit = _make_hit("01-policy.md", 1, "Miễn phí giao hàng cho đơn từ 500.000đ.", title="Chính sách giao hàng")
    retriever = _TracingStubRetriever(search_hits=[search_hit], read_hits=[read_hit])

    llm = _ScriptedLLM(
        tool_responses=[
            AIMessage(
                content="",
                tool_calls=[
                    {"id": "c1", "name": "list_documents", "args": {"limit": 10}},
                    {"id": "c2", "name": "query_table", "args": {"doc_id": "25-bang-gia.csv", "limit": 10}},
                    {"id": "c3", "name": "search_kb", "args": {"query": "chính sách giao hàng"}},
                    {
                        "id": "c4",
                        "name": "read_chunks",
                        "args": {"doc_id": "01-policy.md", "start_chunk": 1, "limit": 1},
                    },
                ],
            ),
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "c5",
                        "name": "submit_answer",
                        "args": {
                            "answerable": True,
                            "answer": "Bó hoa hồng giá 250.000đ và giao hàng nội thành trong 2 giờ.",
                            "citations": [
                                {"source": 1, "quote": "Bó hoa hồng"},
                                {"source": 1, "quote": "250.000đ"},
                                {"source": 2, "quote": "Giao hàng nội thành trong 2 giờ."},
                            ],
                        },
                    }
                ],
            ),
        ]
    )

    handler = HelpdeskTraceCallbackHandler(
        workspace_id=WS,
        conversation_id="conv-all-tools",
        base_dir=str(tmp_path),
        async_save=False,
    )
    agent = FaqAgent(WS, llm=llm, retriever=retriever, document_store=store)
    result = agent.answer("Giá bó hoa hồng và giao hàng?", history=["Xin chào"], config={"callbacks": [handler]})

    assert result["no_info"] is False
    assert result["single_call_submit_used"] is True

    # Every tool call emits a Langfuse tool observation
    tool_obs = [o for o in fake_lf.observations if o.start_kwargs.get("as_type") == "tool"]
    tool_names = [o.start_kwargs["name"] for o in tool_obs]
    assert tool_names == [
        "uc02.tool.list_documents",
        "uc02.tool.query_table",
        "uc02.tool.search_kb",
        "uc02.tool.read_chunks",
        "uc02.tool.submit_answer",
    ]
    assert all(o.exited for o in tool_obs)

    # Structured metadata on list_documents, query_table, submit_answer spans
    list_meta = tool_obs[0].last_update["metadata"]
    assert list_meta["total_active"] == 1
    assert list_meta["budget_skipped"] is False
    assert list_meta["unproductive"] is False

    table_meta = tool_obs[1].last_update["metadata"]
    assert table_meta["matched_rows"] == 2
    assert table_meta["total_rows"] == 2
    assert table_meta["budget_skipped"] is False
    assert table_meta["unproductive"] is False

    submit_meta = tool_obs[4].last_update["metadata"]
    assert submit_meta["verified"] is True
    assert submit_meta["answerable"] is True
    assert submit_meta["unproductive"] is False

    # Catalog load emitted a child span
    catalog_obs = [o for o in fake_lf.observations if o.start_kwargs.get("name") == "uc02.catalog.load"]
    assert len(catalog_obs) == 1
    assert catalog_obs[0].start_kwargs["as_type"] == "span"
    assert catalog_obs[0].last_update["metadata"]["cache_outcome"] == "miss"

    # Local HelpdeskTraceCallbackHandler recorded every tool call
    local_names = [c["tool_name"] for c in handler.tool_calls]
    assert local_names == ["list_documents", "query_table", "search_kb", "read_chunks", "submit_answer"]
    assert handler.tool_calls[0]["metadata"]["total_active"] == 1
    assert handler.tool_calls[1]["metadata"]["matched_rows"] == 2
    assert handler.tool_calls[4]["metadata"]["verified"] is True


def test_catalog_span_reports_cache_tiers_workers_errors_and_otel_context(
    monkeypatch: pytest.MonkeyPatch,
):
    """_catalog_from_document_store emits child spans with cache_outcome, worker_count, error_count, and OTel ctx."""
    fake_lf = _FakeLangfuseClient()
    monkeypatch.setattr("observability.langfuse_client.get_langfuse_client", lambda: fake_lf)

    otel_key = otel_context.create_key("uc02_test_trace_marker")
    seen_otel_markers: list[Any] = []

    class _ProbeStore:
        max_pool_connections = 4

        def __init__(self, fail_doc_id: str | None = None) -> None:
            self.fail_doc_id = fail_doc_id

        def get_index(self, workspace_id: str) -> DirectoryIndex:
            return DirectoryIndex(
                workspace_id=workspace_id,
                updated_at="2026-10-19T00:00:00Z",
                documents=[
                    IndexDocumentEntry(
                        doc_id="doc-a.md",
                        doc_key="doc-a",
                        state=DocumentState.ACTIVE,
                        active_version=1,
                        latest_version=1,
                        updated_at="2026-10-19T00:00:00Z",
                    ),
                    IndexDocumentEntry(
                        doc_id="doc-b.md",
                        doc_key="doc-b",
                        state=DocumentState.ACTIVE,
                        active_version=1,
                        latest_version=1,
                        updated_at="2026-10-19T00:00:00Z",
                    ),
                    IndexDocumentEntry(
                        doc_id="doc-c.md",
                        doc_key="doc-c",
                        state=DocumentState.ACTIVE,
                        active_version=1,
                        latest_version=1,
                        updated_at="2026-10-19T00:00:00Z",
                    ),
                ],
            )

        def get_version_metadata(self, workspace_id: str, doc_key: str, version: int) -> DocumentMetadata | None:
            seen_otel_markers.append(otel_context.get_value(otel_key))
            if self.fail_doc_id and doc_key == self.fail_doc_id:
                raise RuntimeError("S3 timeout")
            return DocumentMetadata(
                doc_id=f"{doc_key}.md",
                doc_key=doc_key,
                version=version,
                filename=f"{doc_key}.md",
                title=f"Title {doc_key}",
                doc_type=DocType.MARKDOWN,
                sha256="a" * 64,
                size_bytes=100,
                content_key=f"{workspace_id}/{doc_key}/v{version}/content.md",
                chunk_count=2,
                created_at="2026-10-19T00:00:00Z",
                created_by="tester",
            )

    # 1. Miss with 1 per-document metadata error + OTel context propagated to ThreadPoolExecutor workers
    token = otel_context.attach(otel_context.set_value(otel_key, "parent-otel-ctx"))
    try:
        store_with_err = _ProbeStore(fail_doc_id="doc-b")
        entries = _catalog_from_document_store(store_with_err, WS)
    finally:
        otel_context.detach(token)

    assert len(entries) == 3
    assert seen_otel_markers == ["parent-otel-ctx", "parent-otel-ctx", "parent-otel-ctx"]

    miss_err_span = fake_lf.observations[-1]
    assert miss_err_span.start_kwargs["name"] == "uc02.catalog.load"
    assert miss_err_span.start_kwargs["as_type"] == "span"
    assert miss_err_span.last_update["metadata"]["cache_outcome"] == "miss"
    assert miss_err_span.last_update["metadata"]["active_documents"] == 3
    assert miss_err_span.last_update["metadata"]["worker_count"] == 3
    assert miss_err_span.last_update["metadata"]["error_count"] == 1
    assert miss_err_span.last_update["level"] == "WARNING"

    # 2. Clean miss populates cache, then second call on custom store hits fingerprint_hit
    store_clean = _ProbeStore(fail_doc_id=None)
    _catalog_from_document_store(store_clean, WS)
    clean_miss_span = fake_lf.observations[-1]
    assert clean_miss_span.last_update["metadata"]["cache_outcome"] == "miss"
    assert clean_miss_span.last_update["metadata"]["error_count"] == 0

    _catalog_from_document_store(store_clean, WS)
    fp_span = fake_lf.observations[-1]
    assert fp_span.last_update["metadata"]["cache_outcome"] == "fingerprint_hit"
    assert fp_span.last_update["metadata"]["worker_count"] == 0
    assert fp_span.last_update["metadata"]["error_count"] == 0

    # 3. Shared store hits l1_ttl_hit without calling get_index again
    monkeypatch.setattr("services.knowledge.document_store.is_shared_document_store", lambda s: s is store_clean)
    _catalog_from_document_store(store_clean, WS)  # populates ("shared", WS)
    _catalog_from_document_store(store_clean, WS)  # hits L1 TTL
    l1_span = fake_lf.observations[-1]
    assert l1_span.last_update["metadata"]["cache_outcome"] == "l1_ttl_hit"
    assert l1_span.last_update["metadata"]["worker_count"] == 0
    assert l1_span.last_update["metadata"]["error_count"] == 0


def test_uc02_tool_errors_budget_skips_and_pii_masking(
    monkeypatch: pytest.MonkeyPatch,
    fake_s3: FakeS3Client,
    tmp_path: Path,
):
    """Validation errors, TableQuerySchemaError, CitationVerifier rejections, and budget skips are traced & masked."""
    monkeypatch.setenv("UC02_SINGLE_CALL_SUBMIT_ENABLED", "true")
    fake_lf = _FakeLangfuseClient()
    monkeypatch.setattr("observability.langfuse_client.get_langfuse_client", lambda: fake_lf)

    store = _make_store(fake_s3)
    csv_text = "Tên sản phẩm,Giá bán\nBó hoa hồng,250.000đ\n"
    _seed_csv(store, WS, "25-bang-gia.csv", csv_text, title="Bảng giá hoa")

    retriever = _TracingStubRetriever(
        search_hits=[_make_hit("01-policy.md", 0, "Bó hoa hồng có giá 250.000đ.", title="Chính sách")]
    )

    llm = _ScriptedLLM(
        tool_responses=[
            AIMessage(
                content="",
                tool_calls=[
                    # 1. Validation error with PII in args
                    {"id": "e1", "name": "list_documents", "args": {"limit": 999, "query": "0901234567"}},
                    # 2. TableQuerySchemaError with invalid column containing PII
                    {
                        "id": "e2",
                        "name": "query_table",
                        "args": {
                            "doc_id": "25-bang-gia.csv",
                            "sort_by": "cot_khong_ton_tai_0901234567",
                        },
                    },
                    # 3. Duplicate list_documents call -> second is budget_skipped
                    {"id": "b1", "name": "list_documents", "args": {"query": "hoa"}},
                    {"id": "b2", "name": "list_documents", "args": {"query": "hoa"}},
                    # 4. Valid search to populate pool
                    {"id": "s1", "name": "search_kb", "args": {"query": "giá hoa hồng"}},
                ],
            ),
            AIMessage(
                content="",
                tool_calls=[
                    # 5. CitationVerifier rejection (fabricated figure + PII in answer)
                    {
                        "id": "sub1",
                        "name": "submit_answer",
                        "args": {
                            "answerable": True,
                            "answer": "Giá 999.000đ, gọi 0901234567 để đặt.",
                            "citations": [{"source": 1, "quote": "không tồn tại trong nguồn"}],
                        },
                    }
                ],
            ),
            AIMessage(
                content="",
                tool_calls=[
                    # 6. Valid submit_answer after rejection
                    {
                        "id": "sub2",
                        "name": "submit_answer",
                        "args": {
                            "answerable": True,
                            "answer": "Bó hoa hồng có giá 250.000đ.",
                            "citations": [{"source": 1, "quote": "Bó hoa hồng có giá 250.000đ."}],
                        },
                    }
                ],
            ),
        ]
    )

    handler = HelpdeskTraceCallbackHandler(
        workspace_id=WS,
        conversation_id="conv-errors",
        base_dir=str(tmp_path),
        async_save=False,
    )
    agent = FaqAgent(WS, llm=llm, retriever=retriever, document_store=store)
    result = agent.answer("Giá hoa?", history=["Hi"], config={"callbacks": [handler]})

    # Loop did not crash and recovered on second submit_answer
    assert result["no_info"] is False

    # Inspect local tool_calls entries
    by_idx = handler.tool_calls
    assert len(by_idx) == 7

    # 1. Validation error on list_documents
    assert by_idx[0]["tool_name"] == "list_documents"
    assert by_idx[0]["status"] == "error"
    assert by_idx[0]["metadata"]["unproductive"] is True
    assert "0901234567" not in str(by_idx[0]["arguments"])

    # 2. TableQuerySchemaError on query_table
    assert by_idx[1]["tool_name"] == "query_table"
    assert by_idx[1]["status"] == "error"
    assert by_idx[1]["metadata"]["unproductive"] is True
    assert by_idx[1]["metadata"]["error_type"] == "table_schema_error"
    assert "0901234567" not in by_idx[1]["error"]

    # 3 & 4. Duplicate list_documents -> budget_skipped
    assert by_idx[3]["tool_name"] == "list_documents"
    assert by_idx[3]["status"] == "skipped"
    assert by_idx[3]["metadata"]["budget_skipped"] is True
    assert by_idx[3]["metadata"]["unproductive"] is True

    # 5. CitationVerifier rejection on submit_answer
    assert by_idx[5]["tool_name"] == "submit_answer"
    assert by_idx[5]["status"] == "error"
    assert by_idx[5]["metadata"]["unproductive"] is True
    assert by_idx[5]["metadata"]["verified"] is False
    assert len(by_idx[5]["metadata"]["citation_errors"]) >= 1
    assert "0901234567" not in str(by_idx[5]["arguments"])

    # Verify Langfuse tool spans mirror ERROR level and PII masking
    tool_obs = [o for o in fake_lf.observations if o.start_kwargs.get("as_type") == "tool"]
    assert len(tool_obs) == 7

    validation_obs = next(
        o
        for o in tool_obs
        if o.start_kwargs["name"] == "uc02.tool.list_documents"
        and o.last_update.get("metadata", {}).get("error_type") == "validation_error"
    )
    assert validation_obs.last_update["level"] == "ERROR"

    table_err_obs = next(o for o in tool_obs if o.start_kwargs["name"] == "uc02.tool.query_table")
    assert table_err_obs.last_update["level"] == "ERROR"
    assert "0901234567" not in str(table_err_obs.last_update["status_message"])

    dup_skip_obs = next(
        o
        for o in tool_obs
        if o.start_kwargs["name"] == "uc02.tool.list_documents"
        and o.last_update.get("metadata", {}).get("budget_skipped") is True
    )
    assert dup_skip_obs.last_update["level"] == "WARNING"
    assert dup_skip_obs.last_update["metadata"]["budget_skipped"] is True

    submit_err_obs = next(
        o
        for o in tool_obs
        if o.start_kwargs["name"] == "uc02.tool.submit_answer" and o.last_update.get("level") == "ERROR"
    )
    assert submit_err_obs.last_update["level"] == "ERROR"
    assert submit_err_obs.last_update["metadata"]["unproductive"] is True
    assert "0901234567" not in str(submit_err_obs.start_kwargs["input"])


def test_uc02_multi_round_turn_stores_all_retrieval_rounds_in_local_trace(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    """Round-1 pre-seeding + follow-up search_kb + read_chunks all appear in handler.rag_retrievals."""
    monkeypatch.setenv("UC02_SINGLE_CALL_SUBMIT_ENABLED", "false")
    hit1 = _make_hit("01-policy.md", 0, "Chính sách đổi trả trong 7 ngày.", title="Chính sách")
    hit2 = _make_hit("01-policy.md", 1, "Khách hàng giữ hoá đơn khi đổi trả.", title="Chính sách")
    retriever = _TracingStubRetriever(search_hits=[hit1], read_hits=[hit2])

    llm = _ScriptedLLM(
        tool_responses=[
            AIMessage(
                content="",
                tool_calls=[
                    {"id": "s1", "name": "search_kb", "args": {"query": "điều kiện đổi trả"}},
                    {
                        "id": "r1",
                        "name": "read_chunks",
                        "args": {"doc_id": "01-policy.md", "start_chunk": 1, "limit": 1},
                    },
                ],
            ),
            AIMessage(content="", tool_calls=[]),
        ],
        drafts=[
            {
                "answerable": True,
                "answer": "Shop hỗ trợ đổi trả trong 7 ngày khi có hoá đơn.",
                "citations": [
                    {"source": 1, "quote": "Chính sách đổi trả trong 7 ngày."},
                    {"source": 2, "quote": "Khách hàng giữ hoá đơn khi đổi trả."},
                ],
            }
        ],
    )

    handler = HelpdeskTraceCallbackHandler(
        workspace_id=WS,
        conversation_id="conv-multi",
        base_dir=str(tmp_path),
        async_save=False,
    )
    agent = FaqAgent(WS, llm=llm, retriever=retriever)
    # >= 4 words with empty history triggers Round-1 pre-seeding before iterative tools
    result = agent.answer(
        "Chính sách đổi trả hàng của shop như thế nào?",
        history=[],
        config={"callbacks": [handler]},
    )

    assert result["no_info"] is False
    assert result["preseeded"] is True
    assert len(handler.rag_retrievals) == 3
    assert handler.rag_retrievals[0]["query"] == "Chính sách đổi trả hàng của shop như thế nào?"
    assert handler.rag_retrievals[1]["query"] == "điều kiện đổi trả"
    assert handler.rag_retrievals[2]["query"] == "read_chunks:01-policy.md[1:2]"

    trace_record = handler._finalize_and_save(status="success")
    assert len(trace_record["retrievals"]) == 3
    assert trace_record["retrieval"] == handler.rag_retrievals[-1]


def test_uc02_telemetry_fails_open_when_langfuse_or_masker_raises(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    """Langfuse outages or masking errors must never fail a customer FAQ turn."""
    monkeypatch.setenv("UC02_SINGLE_CALL_SUBMIT_ENABLED", "true")

    def _boom(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("Telemetry / masker outage")

    monkeypatch.setattr("agents.uc02_faq.agent.langfuse_observation", _boom)

    hit = _make_hit("01-policy.md", 0, "Shop mở cửa từ 8h đến 21h.", title="Giờ mở cửa")
    retriever = _TracingStubRetriever(search_hits=[hit])
    llm = _ScriptedLLM(
        tool_responses=[
            AIMessage(content="", tool_calls=[{"id": "s1", "name": "search_kb", "args": {"query": "giờ mở cửa"}}]),
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "sub1",
                        "name": "submit_answer",
                        "args": {
                            "answerable": True,
                            "answer": "Shop mở cửa từ 8h đến 21h.",
                            "citations": [{"source": 1, "quote": "Shop mở cửa từ 8h đến 21h."}],
                        },
                    }
                ],
            ),
        ]
    )

    handler = HelpdeskTraceCallbackHandler(
        workspace_id=WS,
        conversation_id="conv-fail-open",
        base_dir=str(tmp_path),
        async_save=False,
    )
    # Also simulate local tracer failing on record_tool_call
    monkeypatch.setattr(handler, "record_tool_call", _boom)

    agent = FaqAgent(WS, llm=llm, retriever=retriever)
    result = agent.answer("Giờ mở cửa?", history=["Hi"], config={"callbacks": [handler]})

    assert result["no_info"] is False
    assert "8h" in result["reply"]


class _NestedFakeLangfuseClient(_FakeLangfuseClient):
    """Fake Langfuse client tracking parent-child nesting via contextvars across tasks and threads."""

    def __init__(self) -> None:
        super().__init__()
        self._active_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
            "uc02_fake_lf_active_obs", default=None
        )
        self.parent_by_obs: dict[int, str | None] = {}

    def current_name(self) -> str | None:
        active = self._active_var.get()
        if active is not None:
            return active
        otel_name = getattr(otel_trace.get_current_span(), "name", None)
        return str(otel_name) if isinstance(otel_name, str) and otel_name else None

    def start_observation(self, **kwargs: Any) -> _FakeLangfuseObservation:
        obs = _FakeLangfuseObservation(kwargs)
        self.observations.append(obs)
        self.parent_by_obs[id(obs)] = self.current_name()
        return obs

    def start_as_current_observation(self, **kwargs: Any) -> Any:
        obs = _FakeLangfuseObservation(kwargs)
        self.observations.append(obs)
        self.parent_by_obs[id(obs)] = self.current_name()

        @contextmanager
        def _cm():
            token = self._active_var.set(str(kwargs.get("name") or ""))
            try:
                yield obs
            finally:
                self._active_var.reset(token)
                obs.end()

        return _cm()


@pytest.mark.asyncio
async def test_uc02_parallel_tools_run_inside_active_langfuse_tool_spans(
    monkeypatch: pytest.MonkeyPatch,
    fake_s3: FakeS3Client,
    tmp_path: Path,
):
    """Parallel search_kb, read_chunks, list_documents, and query_table execute inside active uc02.tool.* spans."""
    fake_lf = _NestedFakeLangfuseClient()
    monkeypatch.setattr("observability.langfuse_client.get_langfuse_client", lambda: fake_lf)

    store = _make_store(fake_s3)
    csv_text = "Tên sản phẩm,Giá bán\nBó hoa hồng,250.000đ\n"
    _seed_csv(store, WS, "25-bang-gia.csv", csv_text, title="Bảng giá hoa")

    search_hit = _make_hit("01-policy.md", 0, "Giao hàng nội thành trong 2 giờ.", title="Chính sách giao hàng")
    read_hit = _make_hit("01-policy.md", 1, "Miễn phí giao hàng cho đơn từ 500.000đ.", title="Chính sách giao hàng")
    active_span_during_io: dict[str, str | None] = {}

    class _ActiveSpanProbeRetriever:
        def query(self, *args: Any, **kwargs: Any) -> KnowledgeQueryResult:
            raise AssertionError("expected async aquery")

        def read_chunks(self, *args: Any, **kwargs: Any) -> ChunkReadResult:
            raise AssertionError("expected async aread_chunks")

        async def aquery(
            self,
            workspace_id: str,
            query_text: str,
            *,
            trace_callback: Any = None,
            **kwargs: Any,
        ) -> KnowledgeQueryResult:
            active_span_during_io["search_kb"] = fake_lf.current_name()
            await asyncio.sleep(0.01)
            return KnowledgeQueryResult(
                workspace_id=workspace_id,
                status=QueryStatus.RETRIEVED,
                relevance_threshold=0.05,
                chunks=[search_hit],
            )

        async def aread_chunks(
            self,
            workspace_id: str,
            doc_id: str,
            start_chunk: int = 0,
            limit: int = 10,
            *,
            trace_callback: Any = None,
        ) -> ChunkReadResult:
            active_span_during_io["read_chunks"] = fake_lf.current_name()
            await asyncio.sleep(0.01)
            return ChunkReadResult(
                workspace_id=workspace_id,
                doc_id=doc_id,
                start_chunk=start_chunk,
                limit=limit,
                total_chunks=2,
                chunks=[read_hit],
            )

    agent = FaqAgent(WS, llm=_ScriptedLLM([]), retriever=_ActiveSpanProbeRetriever(), document_store=store)
    table_svc = agent._get_table_query_service()
    assert table_svc is not None
    orig_table_query = table_svc.query

    def _probed_table_query(workspace_id: str, parsed: Any) -> Any:
        active_span_during_io["query_table"] = fake_lf.current_name()
        return orig_table_query(workspace_id, parsed)

    monkeypatch.setattr(table_svc, "query", _probed_table_query)

    orig_load_catalog = agent._load_document_catalog

    def _probed_load_catalog(*, trace_callback: Any = None) -> Any:
        active_span_during_io["list_documents"] = fake_lf.current_name()
        return orig_load_catalog(trace_callback=trace_callback)

    monkeypatch.setattr(agent, "_load_document_catalog", _probed_load_catalog)

    handler = HelpdeskTraceCallbackHandler(
        workspace_id=WS,
        conversation_id="conv-parallel-spans",
        base_dir=str(tmp_path),
        async_save=False,
    )
    pool = _EvidencePool()
    segment = [
        (0, {"id": "c1", "name": "search_kb", "args": {"query": "chính sách giao hàng"}}),
        (1, {"id": "c2", "name": "read_chunks", "args": {"doc_id": "01-policy.md", "start_chunk": 1, "limit": 1}}),
        (2, {"id": "c3", "name": "list_documents", "args": {"limit": 10}}),
        (3, {"id": "c4", "name": "query_table", "args": {"doc_id": "25-bang-gia.csv", "limit": 10}}),
        # Immediate item (duplicate list_documents) must still open its own span in Phase 3
        (4, {"id": "c5", "name": "list_documents", "args": {"limit": 10}}),
    ]

    outcomes = await agent._aexecute_read_segment(
        segment,
        pool,
        step=0,
        enabled_tools=("search_kb", "read_chunks", "list_documents", "query_table"),
        trace_callback=handler,
        semaphore=asyncio.Semaphore(4),
    )

    assert len(outcomes) == 5
    assert active_span_during_io == {
        "search_kb": "uc02.tool.search_kb",
        "read_chunks": "uc02.tool.read_chunks",
        "list_documents": "uc02.tool.list_documents",
        "query_table": "uc02.tool.query_table",
    }

    # Child catalog span nested under uc02.tool.list_documents
    catalog_obs = [o for o in fake_lf.observations if o.start_kwargs.get("name") == "uc02.catalog.load"]
    assert len(catalog_obs) == 1
    assert fake_lf.parent_by_obs[id(catalog_obs[0])] == "uc02.tool.list_documents"

    # Exactly 5 tool spans (4 from Phase 2 + 1 immediate from Phase 3); none reopened
    tool_obs = [o for o in fake_lf.observations if o.start_kwargs.get("as_type") == "tool"]
    assert len(tool_obs) == 5
    assert all(o.exited for o in tool_obs)

    # Every parallel and immediate tool span records output matching its _ToolOutcome.observation
    outcomes_by_call = [(name, outcome) for _, name, outcome in outcomes]
    parallel_obs_by_name = {
        o.start_kwargs["name"]: o
        for o in tool_obs
        if o.last_update is not None and not o.last_update["metadata"].get("budget_skipped")
    }
    for name, outcome in outcomes_by_call[:4]:
        obs = parallel_obs_by_name[f"uc02.tool.{name}"]
        assert obs.last_update is not None
        assert obs.last_update["output"] == outcome.observation

    immediate_obs = next(
        o for o in tool_obs if o.last_update is not None and o.last_update["metadata"].get("budget_skipped")
    )
    assert immediate_obs.last_update["output"] == outcomes[4][2].observation

    # Parallel search_kb and read_chunks spans record _EvidencePool merge counts
    search_meta = parallel_obs_by_name["uc02.tool.search_kb"].last_update["metadata"]
    assert search_meta["added_count"] == 1
    assert search_meta["duplicate_count"] == 0

    read_meta = parallel_obs_by_name["uc02.tool.read_chunks"].last_update["metadata"]
    assert read_meta["added_count"] == 1
    assert read_meta["duplicate_count"] == 0


@pytest.mark.asyncio
async def test_uc02_parallel_fast_tool_latency_excludes_slow_sibling(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    """Fast parallel tools report their own I/O latency rather than absorbing a slow sibling's duration."""
    fake_lf = _FakeLangfuseClient()
    monkeypatch.setattr("observability.langfuse_client.get_langfuse_client", lambda: fake_lf)

    search_hit = _make_hit("01-policy.md", 0, "Giao hàng nội thành.", title="Chính sách")
    read_hit = _make_hit("01-policy.md", 1, "Miễn phí giao hàng.", title="Chính sách")

    class _FastSlowRetriever:
        def query(self, *args: Any, **kwargs: Any) -> KnowledgeQueryResult:
            raise AssertionError("expected async aquery")

        def read_chunks(self, *args: Any, **kwargs: Any) -> ChunkReadResult:
            raise AssertionError("expected async aread_chunks")

        async def aquery(self, workspace_id: str, query_text: str, **kwargs: Any) -> KnowledgeQueryResult:
            await asyncio.sleep(0.15)
            return KnowledgeQueryResult(
                workspace_id=workspace_id,
                status=QueryStatus.RETRIEVED,
                relevance_threshold=0.05,
                chunks=[search_hit],
            )

        async def aread_chunks(
            self, workspace_id: str, doc_id: str, start_chunk: int = 0, limit: int = 10, **kwargs: Any
        ) -> ChunkReadResult:
            await asyncio.sleep(0.005)
            return ChunkReadResult(
                workspace_id=workspace_id,
                doc_id=doc_id,
                start_chunk=start_chunk,
                limit=limit,
                total_chunks=2,
                chunks=[read_hit],
            )

    handler = HelpdeskTraceCallbackHandler(
        workspace_id=WS,
        conversation_id="conv-timing",
        base_dir=str(tmp_path),
        async_save=False,
    )
    agent = FaqAgent(WS, llm=_ScriptedLLM([]), retriever=_FastSlowRetriever())
    pool = _EvidencePool()
    segment = [
        (0, {"id": "slow", "name": "search_kb", "args": {"query": "giao hàng"}}),
        (1, {"id": "fast", "name": "read_chunks", "args": {"doc_id": "01-policy.md", "start_chunk": 1, "limit": 1}}),
    ]

    outcomes = await agent._aexecute_read_segment(
        segment,
        pool,
        step=0,
        enabled_tools=("search_kb", "read_chunks"),
        trace_callback=handler,
        semaphore=asyncio.Semaphore(4),
    )

    assert [name for _, name, _ in outcomes] == ["search_kb", "read_chunks"]
    assert [c["tool_name"] for c in handler.tool_calls] == ["search_kb", "read_chunks"]

    slow_local_ms = handler.tool_calls[0]["latency_ms"]
    fast_local_ms = handler.tool_calls[1]["latency_ms"]
    assert slow_local_ms >= 100.0
    assert fast_local_ms < 80.0
    assert fast_local_ms < slow_local_ms * 0.5

    tool_obs_by_name = {
        o.start_kwargs["name"]: o for o in fake_lf.observations if o.start_kwargs.get("as_type") == "tool"
    }
    slow_obs = tool_obs_by_name["uc02.tool.search_kb"]
    fast_obs = tool_obs_by_name["uc02.tool.read_chunks"]
    slow_update = slow_obs.last_update
    fast_update = fast_obs.last_update
    slow_lf_ms = slow_update["metadata"]["latency_ms"]
    fast_lf_ms = fast_update["metadata"]["latency_ms"]
    assert slow_lf_ms == slow_local_ms
    assert fast_lf_ms == fast_local_ms
    assert slow_obs.duration_ms >= 100.0
    assert fast_obs.duration_ms < 80.0
    assert fast_obs.duration_ms < slow_obs.duration_ms * 0.5
    assert slow_update["output"] == outcomes[0][2].observation
    assert fast_update["output"] == outcomes[1][2].observation
    assert slow_update["metadata"]["added_count"] == 1
    assert slow_update["metadata"]["duplicate_count"] == 0
    assert fast_update["metadata"]["added_count"] == 1
    assert fast_update["metadata"]["duplicate_count"] == 0


@pytest.mark.asyncio
async def test_uc02_parallel_ordered_pool_commit_records_duplicate_counts_deterministically(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    """A fast second tool waits for a slow first tool's pool commit so added/duplicate counts stay deterministic."""
    fake_lf = _FakeLangfuseClient()
    monkeypatch.setattr("observability.langfuse_client.get_langfuse_client", lambda: fake_lf)

    shared_hit = _make_hit("01-policy.md", 0, "Giao hàng nội thành trong 2 giờ.", title="Chính sách")

    class _DuplicateFastSlowRetriever:
        def query(self, *args: Any, **kwargs: Any) -> KnowledgeQueryResult:
            raise AssertionError("expected async aquery")

        def read_chunks(self, *args: Any, **kwargs: Any) -> ChunkReadResult:
            raise AssertionError("expected async aread_chunks")

        async def aquery(self, workspace_id: str, query_text: str, **kwargs: Any) -> KnowledgeQueryResult:
            await asyncio.sleep(0.12)
            return KnowledgeQueryResult(
                workspace_id=workspace_id,
                status=QueryStatus.RETRIEVED,
                relevance_threshold=0.05,
                chunks=[shared_hit],
            )

        async def aread_chunks(
            self, workspace_id: str, doc_id: str, start_chunk: int = 0, limit: int = 10, **kwargs: Any
        ) -> ChunkReadResult:
            await asyncio.sleep(0.005)
            return ChunkReadResult(
                workspace_id=workspace_id,
                doc_id=doc_id,
                start_chunk=start_chunk,
                limit=limit,
                total_chunks=1,
                chunks=[shared_hit],
            )

    handler = HelpdeskTraceCallbackHandler(
        workspace_id=WS,
        conversation_id="conv-ordered-dup",
        base_dir=str(tmp_path),
        async_save=False,
    )
    agent = FaqAgent(WS, llm=_ScriptedLLM([]), retriever=_DuplicateFastSlowRetriever())
    pool = _EvidencePool()
    segment = [
        (0, {"id": "slow", "name": "search_kb", "args": {"query": "giao hàng"}}),
        (1, {"id": "fast", "name": "read_chunks", "args": {"doc_id": "01-policy.md", "start_chunk": 0, "limit": 1}}),
    ]

    outcomes = await agent._aexecute_read_segment(
        segment,
        pool,
        step=0,
        enabled_tools=("search_kb", "read_chunks"),
        trace_callback=handler,
        semaphore=asyncio.Semaphore(4),
    )

    tool_obs_by_name = {
        o.start_kwargs["name"]: o for o in fake_lf.observations if o.start_kwargs.get("as_type") == "tool"
    }
    search_obs = tool_obs_by_name["uc02.tool.search_kb"]
    read_obs = tool_obs_by_name["uc02.tool.read_chunks"]
    search_update = search_obs.last_update
    read_update = read_obs.last_update

    # Item 0 (search_kb) committed first -> added=1, duplicate=0
    assert search_update["output"] == outcomes[0][2].observation
    assert search_update["metadata"]["added_count"] == 1
    assert search_update["metadata"]["duplicate_count"] == 0

    # Item 1 (read_chunks) finished I/O faster but committed second -> added=0, duplicate=1
    assert read_update["output"] == outcomes[1][2].observation
    assert read_update["metadata"]["added_count"] == 0
    assert read_update["metadata"]["duplicate_count"] == 1
    assert read_update["metadata"]["latency_ms"] < search_update["metadata"]["latency_ms"] * 0.5
    assert search_obs.duration_ms >= 90.0
    assert read_obs.duration_ms < 60.0
    assert read_obs.duration_ms < search_obs.duration_ms * 0.5


@pytest.mark.asyncio
async def test_uc02_semaphore_contention_excludes_queue_wait_and_avoids_deadlock(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    """Under Semaphore(1), queued tool spans open after acquiring the slot and release it before commit wait."""
    fake_lf = _FakeLangfuseClient()
    monkeypatch.setattr("observability.langfuse_client.get_langfuse_client", lambda: fake_lf)

    shared_hit = _make_hit("01-policy.md", 0, "Giao hàng nội thành trong 2 giờ.", title="Chính sách")

    class _ContendedRetriever:
        def query(self, *args: Any, **kwargs: Any) -> KnowledgeQueryResult:
            raise AssertionError("expected async aquery")

        def read_chunks(self, *args: Any, **kwargs: Any) -> ChunkReadResult:
            raise AssertionError("expected async aread_chunks")

        async def aquery(self, workspace_id: str, query_text: str, **kwargs: Any) -> KnowledgeQueryResult:
            await asyncio.sleep(0.12)
            return KnowledgeQueryResult(
                workspace_id=workspace_id,
                status=QueryStatus.RETRIEVED,
                relevance_threshold=0.05,
                chunks=[shared_hit],
            )

        async def aread_chunks(
            self, workspace_id: str, doc_id: str, start_chunk: int = 0, limit: int = 10, **kwargs: Any
        ) -> ChunkReadResult:
            await asyncio.sleep(0.005)
            return ChunkReadResult(
                workspace_id=workspace_id,
                doc_id=doc_id,
                start_chunk=start_chunk,
                limit=limit,
                total_chunks=1,
                chunks=[shared_hit],
            )

    handler = HelpdeskTraceCallbackHandler(
        workspace_id=WS,
        conversation_id="conv-sem-contention",
        base_dir=str(tmp_path),
        async_save=False,
    )
    agent = FaqAgent(WS, llm=_ScriptedLLM([]), retriever=_ContendedRetriever())
    pool = _EvidencePool()
    segment = [
        (0, {"id": "slow", "name": "search_kb", "args": {"query": "giao hàng"}}),
        (1, {"id": "fast", "name": "read_chunks", "args": {"doc_id": "01-policy.md", "start_chunk": 0, "limit": 1}}),
    ]

    outcomes = await asyncio.wait_for(
        agent._aexecute_read_segment(
            segment,
            pool,
            step=0,
            enabled_tools=("search_kb", "read_chunks"),
            trace_callback=handler,
            semaphore=asyncio.Semaphore(1),
        ),
        timeout=2.0,
    )

    assert [name for _, name, _ in outcomes] == ["search_kb", "read_chunks"]
    tool_obs_by_name = {
        o.start_kwargs["name"]: o for o in fake_lf.observations if o.start_kwargs.get("as_type") == "tool"
    }
    search_obs = tool_obs_by_name["uc02.tool.search_kb"]
    read_obs = tool_obs_by_name["uc02.tool.read_chunks"]

    assert search_obs.exited is True
    assert read_obs.exited is True
    # read_chunks queued behind search_kb on Semaphore(1), so its span opened after search_kb finished I/O
    assert read_obs.start_time_ns >= (search_obs.end_time_ns or 0) - 5_000_000
    assert search_obs.duration_ms >= 90.0
    assert read_obs.duration_ms < 60.0
    assert read_obs.duration_ms < search_obs.duration_ms * 0.5
    # Deterministic pool commit counts still recorded on the spans
    assert search_obs.last_update["metadata"]["added_count"] == 1
    assert search_obs.last_update["metadata"]["duplicate_count"] == 0
    assert read_obs.last_update["metadata"]["added_count"] == 0
    assert read_obs.last_update["metadata"]["duplicate_count"] == 1


@pytest.mark.asyncio
async def test_uc02_cancel_before_semaphore_skips_span_and_cancel_after_io_uses_io_end_time(
    monkeypatch: pytest.MonkeyPatch,
):
    """Cancellation before semaphore skips opening a span; cancellation during commit wait keeps I/O end_time."""
    fake_lf = _FakeLangfuseClient()
    monkeypatch.setattr("observability.langfuse_client.get_langfuse_client", lambda: fake_lf)

    search_started = asyncio.Event()
    read_finished_io = asyncio.Event()
    release_search = asyncio.Event()

    class _CancelPhaseRetriever:
        def query(self, *args: Any, **kwargs: Any) -> KnowledgeQueryResult:
            raise AssertionError("expected async aquery")

        def read_chunks(self, *args: Any, **kwargs: Any) -> ChunkReadResult:
            raise AssertionError("expected async aread_chunks")

        async def aquery(self, workspace_id: str, query_text: str, **kwargs: Any) -> KnowledgeQueryResult:
            search_started.set()
            await release_search.wait()
            return KnowledgeQueryResult(
                workspace_id=workspace_id,
                status=QueryStatus.INSUFFICIENT_KNOWLEDGE,
                relevance_threshold=0.05,
                chunks=[],
            )

        async def aread_chunks(
            self, workspace_id: str, doc_id: str, start_chunk: int = 0, limit: int = 10, **kwargs: Any
        ) -> ChunkReadResult:
            await asyncio.sleep(0.005)
            read_finished_io.set()
            return ChunkReadResult(
                workspace_id=workspace_id,
                doc_id=doc_id,
                start_chunk=start_chunk,
                limit=limit,
                total_chunks=0,
                chunks=[],
            )

    agent = FaqAgent(WS, llm=_ScriptedLLM([]), retriever=_CancelPhaseRetriever())
    pool = _EvidencePool()
    # Case A: Semaphore(1) already held -> item 0 cancelled before acquiring semaphore -> no span opened.
    sem_blocked = asyncio.Semaphore(1)
    await sem_blocked.acquire()
    task_blocked = asyncio.create_task(
        agent._aexecute_read_segment(
            [(0, {"id": "c0", "name": "search_kb", "args": {"query": "blocked"}})],
            pool,
            step=0,
            enabled_tools=("search_kb",),
            trace_callback=None,
            semaphore=sem_blocked,
        )
    )
    await asyncio.sleep(0.02)
    task_blocked.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task_blocked
    assert fake_lf.observations == []
    sem_blocked.release()

    # Case B: Item 1 finishes I/O fast (~5ms) then waits on prev_event for ~100ms before cancellation.
    task_post_io = asyncio.create_task(
        agent._aexecute_read_segment(
            [
                (0, {"id": "c1", "name": "search_kb", "args": {"query": "slow"}}),
                (
                    1,
                    {
                        "id": "c2",
                        "name": "read_chunks",
                        "args": {"doc_id": "01-policy.md", "start_chunk": 0, "limit": 1},
                    },
                ),
            ],
            pool,
            step=0,
            enabled_tools=("search_kb", "read_chunks"),
            trace_callback=None,
            semaphore=asyncio.Semaphore(2),
        )
    )
    await asyncio.wait_for(search_started.wait(), timeout=1.0)
    await asyncio.wait_for(read_finished_io.wait(), timeout=1.0)
    await asyncio.sleep(0.1)
    task_post_io.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task_post_io

    read_obs = next(o for o in fake_lf.observations if o.start_kwargs.get("name") == "uc02.tool.read_chunks")
    assert read_obs.exited is True
    assert read_obs.last_update["level"] == "ERROR"
    # Even though cancelled ~100ms after I/O finished, span ended with the captured I/O timestamp (~5ms)
    assert read_obs.duration_ms < 60.0


@pytest.mark.asyncio
async def test_uc02_parallel_read_segment_propagates_cancelled_error(
    monkeypatch: pytest.MonkeyPatch,
):
    """asyncio.CancelledError raised inside a parallel tool must propagate out of _aexecute_read_segment."""
    fake_lf = _FakeLangfuseClient()
    monkeypatch.setattr("observability.langfuse_client.get_langfuse_client", lambda: fake_lf)

    class _CancellingRetriever:
        def query(self, *args: Any, **kwargs: Any) -> KnowledgeQueryResult:
            raise AssertionError("expected async aquery")

        def read_chunks(self, *args: Any, **kwargs: Any) -> ChunkReadResult:
            raise AssertionError("expected async aread_chunks")

        async def aquery(self, workspace_id: str, query_text: str, **kwargs: Any) -> KnowledgeQueryResult:
            raise asyncio.CancelledError("client disconnected")

        async def aread_chunks(
            self, workspace_id: str, doc_id: str, start_chunk: int = 0, limit: int = 10, **kwargs: Any
        ) -> ChunkReadResult:
            return ChunkReadResult(
                workspace_id=workspace_id,
                doc_id=doc_id,
                start_chunk=start_chunk,
                limit=limit,
                total_chunks=0,
                chunks=[],
            )

    agent = FaqAgent(WS, llm=_ScriptedLLM([]), retriever=_CancellingRetriever())
    pool = _EvidencePool()
    segment = [
        (0, {"id": "c1", "name": "search_kb", "args": {"query": "test cancel"}}),
        (1, {"id": "c2", "name": "read_chunks", "args": {"doc_id": "01-policy.md", "start_chunk": 0, "limit": 1}}),
    ]

    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(
            agent._aexecute_read_segment(
                segment,
                pool,
                step=0,
                enabled_tools=("search_kb", "read_chunks"),
                trace_callback=None,
                semaphore=asyncio.Semaphore(4),
            ),
            timeout=2.0,
        )

    # Cancelled tool span closed cleanly with ERROR status and sibling did not deadlock
    search_obs = next(o for o in fake_lf.observations if o.start_kwargs.get("name") == "uc02.tool.search_kb")
    assert search_obs.exited is True
    assert search_obs.last_update["level"] == "ERROR"
    assert search_obs.last_update["metadata"]["status"] == "error"

    read_obs = next(o for o in fake_lf.observations if o.start_kwargs.get("name") == "uc02.tool.read_chunks")
    assert read_obs.exited is True


@pytest.mark.asyncio
async def test_uc02_parallel_list_documents_failure_logs_warning_and_marks_error(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
):
    """A failing parallel list_documents call logs a warning, returns an error outcome, and sets ERROR on the span."""
    fake_lf = _FakeLangfuseClient()
    monkeypatch.setattr("observability.langfuse_client.get_langfuse_client", lambda: fake_lf)

    def _failing_catalog(_workspace_id: str) -> Any:
        raise RuntimeError("catalog storage unreachable")

    handler = HelpdeskTraceCallbackHandler(
        workspace_id=WS,
        conversation_id="conv-list-err",
        base_dir=str(tmp_path),
        async_save=False,
    )
    agent = FaqAgent(
        WS,
        llm=_ScriptedLLM([]),
        retriever=_TracingStubRetriever(),
        catalog_provider=_failing_catalog,
    )
    pool = _EvidencePool()
    segment = [(0, {"id": "c1", "name": "list_documents", "args": {"limit": 10}})]

    with caplog.at_level(logging.WARNING, logger="agents.uc02_faq.agent"):
        outcomes = await agent._aexecute_read_segment(
            segment,
            pool,
            step=0,
            enabled_tools=("list_documents",),
            trace_callback=handler,
            semaphore=asyncio.Semaphore(4),
        )

    assert len(outcomes) == 1
    _, tool_name, outcome = outcomes[0]
    assert tool_name == "list_documents"
    assert outcome.status == "error"
    assert outcome.unproductive is True
    assert outcome.error == "catalog storage unreachable"
    assert pool.list_documents_calls == 1

    assert any(
        rec.levelno == logging.WARNING
        and "UC-02 list_documents failed" in rec.getMessage()
        and "catalog storage unreachable" in rec.getMessage()
        for rec in caplog.records
    )

    list_obs = next(o for o in fake_lf.observations if o.start_kwargs.get("name") == "uc02.tool.list_documents")
    assert list_obs.exited is True
    assert list_obs.last_update["output"] == outcome.observation
    assert list_obs.last_update["level"] == "ERROR"
    assert list_obs.last_update["metadata"]["status"] == "error"
    assert list_obs.last_update["status_message"] == "catalog storage unreachable"

    assert len(handler.tool_calls) == 1
    assert handler.tool_calls[0]["status"] == "error"
    assert handler.tool_calls[0]["error"] == "catalog storage unreachable"
