"""UC-02 — Answer FAQ / pricing / policy questions with source citations.

Flow for one question (each step has a code-level gate; the LLM only writes the answer):

    retrieval loop (`search_kb` up to 3 Retrieval Rounds + `list_documents` up to 1 call
        + `read_chunks` up to 10-chunk Read Quota)
      └─ sanitize & deduplicate Source Passages by constituent (doc_id, chunk_index) keys across all tool calls
      └─ no usable passages after retrieval ───────────────────► "no information yet"
    draft (LLM, structured output: answerable, answer, citations[source, quote])
      └─ answerable = false ──────────────────────────────────► "no information yet"
    validate (code): citations are verbatim from the source, figures match the source
      └─ invalid → one or more repair rounds (errors fed back) → still invalid ─► "no information yet"
    return {reply, citations[doc_id, section, quote], retrieved, query, queries,
        retrieval_rounds, reads, read_chunks_used, list_documents_calls}

Contract shared by the app (orchestrator/uc02.py, UC02_AGENT variable) and evals (EVAL_UC02_AGENT):
    create(workspace_id, kb_namespace, llm) -> FaqAgent;  FaqAgent.answer(question, history) -> dict
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import re
import threading
import time
import weakref
from collections.abc import Awaitable, Callable, Generator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from functools import lru_cache
from typing import Any, Literal, Protocol

from langchain_core.messages import (
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool, StructuredTool
from pydantic import ConfigDict, Field, ValidationError

from core.async_utils import acall_maybe_async, ainvoke_runnable, run_coro_sync
from core.base_schema import BaseSchema
from core.config import UC02_TOOL_NAMES, current_date, load_agent_config, load_brand_voice
from core.llm import build_chat_model
from core.logging import with_current_context
from observability.langfuse_client import (
    langfuse_observation,
    run_with_otel_context,
    update_langfuse_observation,
)
from observability.middleware import get_trace_handler, propagate_config, supports_kwarg
from services.knowledge.citation import (
    CitationVerificationResult,
    CitationVerifier,
    CitedAnswerDraft,
)
from services.knowledge.index_cache import register_index_invalidation_hook
from services.knowledge.retriever import KnowledgeRetriever
from services.knowledge.schemas import (
    ChunkMetadata,
    DirectoryIndex,
    DocumentMetadata,
    DocumentState,
    IndexDocumentEntry,
    QueryStatus,
    RetrievedChunk,
)
from services.knowledge.table_query import (
    QueryTableInput,
    TableQueryResult,
    TableQuerySchemaError,
    TableQueryService,
    format_table_result,
)
from utils.text import fold

from .prompt import (
    RETRY_FEEDBACK,
    SEARCH_USER_TEMPLATE,
    SYSTEM_PROMPT,
    USER_TEMPLATE,
    build_search_system_prompt,
)
from .sanitize import sanitize_context

logger = logging.getLogger(__name__)

NO_INFO_REPLY = (
    "Dạ hiện em chưa có thông tin chính thức về nội dung này ạ. "
    "Anh/chị muốn em chuyển nhân viên hỗ trợ hoặc ghi nhận yêu cầu để nhân viên liên hệ lại thì cứ nhắn em nhé."
)

TOP_K = 10  # Number of chunks returned and passed to the LLM so all citations stay within top-10.
MAX_RETRIEVAL_ROUNDS = 3  # Hard per-turn cap on `search_kb` executions.
MAX_LIST_DOCUMENTS_CALLS = 3  # Hard per-turn cap on `list_documents` executions.
MAX_READ_QUOTA = 10  # Hard per-turn cap on Source Passages returned by `read_chunks`.
MAX_TABLE_QUERIES = 5  # Hard per-turn cap on `query_table` executions.
MAX_TOOL_STEPS = 6  # Shared per-turn cap on retrieval tool-calling steps.
MAX_CONSECUTIVE_UNPRODUCTIVE_STEPS = 2  # Stop early after consecutive invalid/empty/failed steps.
CATALOG_CACHE_TTL_SECONDS = 60.0  # Bound Document Catalog reuse when index.updated_at is unchanged.

# Some OpenAI-compatible proxies ignore the structured-output response_format and return the JSON
# wrapped in a markdown fence (```json ... ```). The OpenAI client then raises a validation error
# before we ever see the draft, so a plain call + fence-tolerant parse keeps the FAQ answer alive.
RAW_JSON_INSTRUCTION = (
    "Return ONLY one raw JSON object with exactly this shape, without markdown fences or prose:\n"
    '{"answerable": true|false, "answer": "string", "citations": [{"source": 1, "quote": "string"}]}'
)


class DocumentCatalogEntry(BaseSchema):
    """Deterministic catalog row describing one active workspace document."""

    doc_id: str
    title: str
    doc_type: str = "unknown"
    chunk_count: int | None = None


class DocumentStoreProtocol(Protocol):
    """Minimal synchronous document-store contract used to build the Document Catalog."""

    def get_index(self, workspace_id: str) -> DirectoryIndex: ...

    def get_version_metadata(self, workspace_id: str, doc_key: str, version: int) -> DocumentMetadata | None: ...


class SearchKbInput(BaseSchema):
    """Input schema for the UC-02 hybrid knowledge base search tool."""

    query: str = Field(
        min_length=1,
        description="Concise Vietnamese keywords for the product, service, or policy to search.",
    )
    doc_ids: list[str] | None = Field(
        default=None,
        description=(
            "Optional list of one or more exact doc_id values from list_documents "
            "to restrict hybrid search to specific documents."
        ),
    )


class ListDocumentsInput(BaseSchema):
    """Input schema for the UC-02 scalable active-document catalog tool."""

    query: str | None = Field(
        default=None,
        description="Optional accent-insensitive substring filter on doc_id and title.",
    )
    doc_type: str | None = Field(
        default=None,
        description="Optional exact doc_type filter (e.g. csv, xlsx, pdf, markdown).",
    )
    offset: int = Field(
        default=0,
        ge=0,
        description="Zero-based pagination offset into matched documents.",
    )
    limit: int = Field(
        default=50,
        ge=1,
        le=50,
        description="Maximum documents to return per call (1..50).",
    )


class ReadChunksInput(BaseSchema):
    """Input schema for the UC-02 quota-bounded ordered chunk reader tool."""

    doc_id: str = Field(
        min_length=1,
        description="Exact doc_id from list_documents or an earlier search_kb result.",
    )
    start_chunk: int = Field(
        default=0,
        ge=0,
        description="Zero-based starting chunk index inside the document.",
    )
    limit: int = Field(
        default=MAX_READ_QUOTA,
        ge=1,
        description=(
            "Maximum number of source passages to read in this call "
            f"(clamped to remaining per-turn read quota; max {MAX_READ_QUOTA} chunks per turn)."
        ),
    )


class ChunkReadRecord(BaseSchema):
    """Trace entry capturing one bounded read_chunks execution during a turn."""

    doc_id: str
    start_chunk: int = Field(ge=0)
    limit: int = Field(ge=1)
    returned: int = Field(ge=0)
    total_chunks: int = Field(ge=0)
    remaining_quota: int = Field(ge=0)


class TableQueryRecord(BaseSchema):
    """Trace entry capturing one deterministic query_table execution during a turn."""

    doc_id: str
    sheet_name: str | None = None
    filters: list[dict[str, Any]] = Field(default_factory=list)
    group_by: str | None = None
    sort_by: str | None = None
    sort_dir: str = "asc"
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=20, ge=1)
    total_rows: int = Field(default=0, ge=0)
    matched_rows: int = Field(default=0, ge=0)
    shown_rows: int = Field(default=0, ge=0)
    remaining_quota: int = Field(default=0, ge=0)


class _ToolOutcome(BaseSchema):
    """Result of dispatching one retrieval tool call inside the bounded search loop."""

    model_config = ConfigDict(frozen=True)

    observation: str
    budget_skipped: bool = False
    unproductive: bool = False
    status: str = "success"
    error: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


@contextmanager
def _safe_langfuse_observation(
    name: str,
    *,
    as_type: Literal["span", "tool"] = "span",
    input: Any = None,
    metadata: dict[str, Any] | None = None,
    trace_callback: Any = None,
) -> Generator[Any | None, None, None]:
    """Open a fail-open Langfuse observation that also swallows masking or wrapper errors."""
    cm: Any | None = None
    observation: Any | None = None
    try:
        cm = langfuse_observation(
            name,
            as_type=as_type,
            input=input,
            metadata=metadata,
            trace_callback=trace_callback,
        )
        observation = cm.__enter__()
    except Exception:  # telemetry and masking failures must never break FAQ turns
        logger.debug("UC-02 Langfuse observation '%s' failed to start", name, exc_info=True)
        cm = None
        observation = None

    exc_info: tuple[Any, Any, Any] = (None, None, None)
    try:
        yield observation
    except BaseException as exc:
        exc_info = (type(exc), exc, exc.__traceback__)
        raise
    finally:
        if cm is not None:
            try:
                cm.__exit__(*exc_info)
            except Exception:  # telemetry failures must never break FAQ turns
                logger.debug("UC-02 Langfuse observation '%s' failed to close", name, exc_info=True)


def _safe_update_langfuse_observation(
    observation: Any | None,
    *,
    output: Any = None,
    metadata: dict[str, Any] | None = None,
    level: Literal["DEBUG", "DEFAULT", "WARNING", "ERROR"] | None = None,
    status_message: str | None = None,
) -> None:
    """Update a Langfuse observation fail-open, swallowing telemetry and masking errors."""
    if observation is None:
        return
    try:
        update_langfuse_observation(
            observation,
            output=output,
            metadata=metadata,
            level=level,
            status_message=status_message,
        )
    except Exception:  # telemetry and masking failures must never break FAQ turns
        logger.debug("UC-02 Langfuse observation update failed", exc_info=True)


class _EvidencePool:
    """Per-turn accumulator of sanitized, deduplicated Source Passages and retrieval telemetry."""

    def __init__(self) -> None:
        self.queries: list[str] = []
        self.retrieval_rounds: int = 0
        self.list_documents_calls: int = 0
        self.reads: list[ChunkReadRecord] = []
        self.read_chunks_used: int = 0
        self.table_queries: list[TableQueryRecord] = []
        self.preseeded: bool = False
        self.submitted_verification: CitationVerificationResult | None = None
        self.submitted_unanswerable: bool = False
        self.submit_attempts: int = 0
        self.seen_list_calls: set[tuple[str, str, int, int]] = set()
        self.seen_table_calls: set[str] = set()
        self._next_table_chunk_index: int = 0
        self.saw_any_hit: bool = False
        self.all_hits: list[tuple[RetrievedChunk, str]] = []
        self.sources: list[tuple[int, str, str, str]] = []
        self.by_num: dict[int, tuple[RetrievedChunk, str]] = {}
        self.flagged: list[str] = []
        self.seen_keys: dict[tuple[str, int], int] = {}
        self.dropped_keys: set[tuple[str, int]] = set()

    @property
    def last_query(self) -> str | None:
        return self.queries[-1] if self.queries else None

    def record_query(self, query: str) -> None:
        self.queries.append(query)
        self.retrieval_rounds += 1

    def record_list_documents(self) -> None:
        self.list_documents_calls += 1

    def record_read(
        self,
        *,
        doc_id: str,
        start_chunk: int,
        limit: int,
        returned: int,
        total_chunks: int,
        max_read_quota: int,
    ) -> int:
        self.read_chunks_used += returned
        remaining = max(0, max_read_quota - self.read_chunks_used)
        self.reads.append(
            ChunkReadRecord(
                doc_id=doc_id,
                start_chunk=start_chunk,
                limit=limit,
                returned=returned,
                total_chunks=total_chunks,
                remaining_quota=remaining,
            )
        )
        return remaining

    def add_chunks(self, hits: list[RetrievedChunk]) -> tuple[list[tuple[int, str, str, str]], list[int]]:
        """Sanitize, deduplicate by constituent (doc_id, chunk_index) keys, and merge into the pool.

        Returns:
            Tuple of (newly added sanitized source tuples, existing source numbers matched).
        """
        added: list[tuple[int, str, str, str]] = []
        duplicate_nums: list[int] = []
        for hit in hits:
            meta = hit.chunk_metadata
            keys = list(
                dict.fromkeys((meta.doc_id, idx) for idx in (hit.coalesced_chunk_indices or [meta.chunk_index]))
            )
            if all(k in self.seen_keys or k in self.dropped_keys for k in keys):
                for k in keys:
                    if k in self.seen_keys:
                        duplicate_nums.append(self.seen_keys[k])
                continue
            self.saw_any_hit = True
            clean, bad = sanitize_context(meta.page_content)
            self.flagged.extend(bad)
            self.all_hits.append((hit, clean))
            if not clean:
                self.dropped_keys.update(keys)
                continue
            num = len(self.sources) + 1
            source_tuple = (num, meta.title, meta.location, clean)
            for k in keys:
                if k not in self.dropped_keys:
                    self.seen_keys.setdefault(k, num)
            self.sources.append(source_tuple)
            self.by_num[num] = (hit, clean)
            added.append(source_tuple)
        return added, duplicate_nums

    def add_table_result(
        self, result: TableQueryResult, *, group_by: str | None = None
    ) -> tuple[list[tuple[int, str, str, str]], list[int]]:
        """Inject deterministic table query output as a citable Source Passage for strict grounding."""
        rendered = format_table_result(result, group_by=group_by)
        chunk_idx = 100_000 + self._next_table_chunk_index
        self._next_table_chunk_index += 1
        hit = RetrievedChunk(
            similarity=1.0,
            fused_rank=0,
            chunk_metadata=ChunkMetadata(
                doc_id=result.doc_id,
                content_sha256=result.content_sha256,
                version=result.version,
                title=result.title or result.doc_id,
                doc_type=result.doc_type,
                location=result.sheet_name or result.title or result.doc_id,
                heading_path=[result.title or result.doc_id],
                chunk_index=chunk_idx,
                chunk_count=1,
                embedding_model="deterministic-table-query",
                indexed_at="",
                page_content=rendered,
            ),
        )
        return self.add_chunks([hit])


def _parse_draft_text(content: str) -> CitedAnswerDraft:
    """Parse a draft from model text, tolerating ```json fences and surrounding prose."""
    text = (content or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text).strip()
    if not text.startswith("{"):
        start, end = text.find("{"), text.rfind("}")
        if start != -1 and end > start:
            text = text[start : end + 1]
    return CitedAnswerDraft.model_validate_json(text)


def _default_llm():
    cfg = load_agent_config()
    return build_chat_model(cfg, model=cfg.uc02_model or cfg.llm_model)


@lru_cache(maxsize=1)
def _shared_kb_clients():
    """One QdrantClient + one embedder (heavy BM25 model) shared by every chat turn."""
    from services.knowledge.embedder import KnowledgeEmbedder
    from services.knowledge.vector_store import VectorStore

    return VectorStore(), KnowledgeEmbedder()


class _CatalogCacheEntry(BaseSchema):
    """Cached Document Catalog entry scoped to one store instance and workspace."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    store_ref: Any = None
    index_updated_at: str
    active_fingerprint: tuple[tuple[str, str, int, str], ...]
    expires_at: float
    entries: list[DocumentCatalogEntry]


_CatalogCacheKey = tuple[str, str] | tuple[str, int, str]
_CATALOG_CACHE: dict[_CatalogCacheKey, _CatalogCacheEntry] = {}
_CATALOG_CACHE_LOCK = threading.Lock()


def _invalidate_catalog_cache(workspace_id: str, store: Any | None = None) -> None:
    """Evict cached Document Catalog entries for a workspace on DocumentStore index writes."""
    with _CATALOG_CACHE_LOCK:
        _CATALOG_CACHE.pop(("shared", workspace_id), None)
        if store is not None:
            _CATALOG_CACHE.pop(("store", id(store), workspace_id), None)


register_index_invalidation_hook(_invalidate_catalog_cache)


def _shared_document_store() -> DocumentStoreProtocol:
    """One fail-fast S3 DocumentStore client shared across UC-02 FAQ and orchestrator turns."""
    from services.knowledge.document_store import get_shared_document_store

    return get_shared_document_store()


def _default_document_store() -> DocumentStoreProtocol | None:
    """Return the shared fail-fast S3 DocumentStore client, or None if S3 config is unavailable."""
    try:
        return _shared_document_store()
    except Exception as exc:  # S3 may be unconfigured in unit tests or offline evals
        logger.warning("UC-02 document store unavailable: %s", exc, exc_info=True)
        return None


def _weak_store_ref(document_store: DocumentStoreProtocol) -> Any:
    try:
        return weakref.ref(document_store)
    except TypeError:
        return None


def _catalog_from_document_store(
    document_store: DocumentStoreProtocol,
    workspace_id: str,
    *,
    trace_callback: Any = None,
) -> list[DocumentCatalogEntry]:
    """Read active workspace documents and metadata synchronously with zero LLM calls."""
    from services.knowledge.document_store import (
        DEFAULT_S3_READ_CONCURRENCY,
        DocumentStore,
        is_shared_document_store,
    )

    is_shared = is_shared_document_store(document_store)
    is_real_store = isinstance(document_store, DocumentStore)
    cache_key: _CatalogCacheKey = ("shared", workspace_id) if is_shared else ("store", id(document_store), workspace_id)

    with _safe_langfuse_observation(
        "uc02.catalog.load",
        as_type="span",
        input={"workspace_id": workspace_id},
        metadata={"workspace_id": workspace_id, "shared_store": is_shared},
        trace_callback=trace_callback,
    ) as lf_obs:
        try:
            now = time.monotonic()

            if is_shared or is_real_store:
                with _CATALOG_CACHE_LOCK:
                    cached = _CATALOG_CACHE.get(cache_key)
                    if (
                        cached is not None
                        and (is_shared or cached.store_ref is None or cached.store_ref() is document_store)
                        and now < cached.expires_at
                    ):
                        entries = list(cached.entries)
                        _safe_update_langfuse_observation(
                            lf_obs,
                            output={
                                "cache_outcome": "l1_ttl_hit",
                                "active_documents": len(entries),
                            },
                            metadata={
                                "workspace_id": workspace_id,
                                "shared_store": is_shared,
                                "cache_outcome": "l1_ttl_hit",
                                "active_documents": len(entries),
                                "worker_count": 0,
                                "error_count": 0,
                            },
                        )
                        return entries

            directory_index = document_store.get_index(workspace_id)
            active_items = [item for item in directory_index.documents if item.state == DocumentState.ACTIVE]
            active_fingerprint = tuple(
                sorted((item.doc_id, item.doc_key, item.active_version, item.updated_at) for item in active_items)
            )
            now = time.monotonic()
            with _CATALOG_CACHE_LOCK:
                cached = _CATALOG_CACHE.get(cache_key)
                if (
                    cached is not None
                    and (is_shared or cached.store_ref is None or cached.store_ref() is document_store)
                    and cached.index_updated_at == directory_index.updated_at
                    and cached.active_fingerprint == active_fingerprint
                    and (is_shared or is_real_store or now < cached.expires_at)
                ):
                    if is_shared or is_real_store:
                        _CATALOG_CACHE[cache_key] = cached.model_copy(
                            update={"expires_at": now + CATALOG_CACHE_TTL_SECONDS}
                        )
                    entries = list(cached.entries)
                    _safe_update_langfuse_observation(
                        lf_obs,
                        output={
                            "cache_outcome": "fingerprint_hit",
                            "active_documents": len(entries),
                        },
                        metadata={
                            "workspace_id": workspace_id,
                            "shared_store": is_shared,
                            "cache_outcome": "fingerprint_hit",
                            "active_documents": len(entries),
                            "worker_count": 0,
                            "error_count": 0,
                        },
                    )
                    return entries

            def _load_entry(item: IndexDocumentEntry) -> tuple[DocumentCatalogEntry, bool]:
                meta: DocumentMetadata | None = None
                item_had_error = False
                if item.active_version >= 1:
                    try:
                        meta = document_store.get_version_metadata(workspace_id, item.doc_key, item.active_version)
                    except Exception as exc:  # isolate single-document metadata failure
                        item_had_error = True
                        logger.warning(
                            "UC-02 failed to load document metadata ws=%s doc_id=%s v=%d: %s",
                            workspace_id,
                            item.doc_id,
                            item.active_version,
                            exc,
                            exc_info=True,
                        )
                if meta is None:
                    return (
                        DocumentCatalogEntry(
                            doc_id=item.doc_id,
                            title=item.doc_id,
                            doc_type="unknown",
                            chunk_count=None,
                        ),
                        item_had_error,
                    )
                return (
                    DocumentCatalogEntry(
                        doc_id=item.doc_id,
                        title=meta.title,
                        doc_type=str(meta.doc_type),
                        chunk_count=meta.chunk_count,
                    ),
                    item_had_error,
                )

            raw_pool_cap = getattr(document_store, "max_pool_connections", DEFAULT_S3_READ_CONCURRENCY)
            try:
                resolved_pool_cap = max(1, int(raw_pool_cap))
            except (TypeError, ValueError):
                resolved_pool_cap = DEFAULT_S3_READ_CONCURRENCY

            fetchable_count = sum(1 for item in active_items if item.active_version >= 1)
            worker_count = min(fetchable_count, DEFAULT_S3_READ_CONCURRENCY, resolved_pool_cap)
            if worker_count <= 1:
                results = [_load_entry(item) for item in active_items]
            else:
                with ThreadPoolExecutor(
                    max_workers=worker_count,
                    thread_name_prefix="uc02-catalog-meta",
                ) as pool:
                    futures = [
                        pool.submit(with_current_context(run_with_otel_context(_load_entry, item)))
                        for item in active_items
                    ]
                    results = [future.result() for future in futures]

            entries = [entry for entry, _ in results]
            error_count = sum(1 for _, item_error in results if item_error)
            had_error = error_count > 0
            entries.sort(key=lambda e: e.doc_id)
            if not had_error:
                with _CATALOG_CACHE_LOCK:
                    _CATALOG_CACHE[cache_key] = _CatalogCacheEntry(
                        store_ref=None if is_shared else _weak_store_ref(document_store),
                        index_updated_at=directory_index.updated_at,
                        active_fingerprint=active_fingerprint,
                        expires_at=time.monotonic() + CATALOG_CACHE_TTL_SECONDS,
                        entries=list(entries),
                    )
            _safe_update_langfuse_observation(
                lf_obs,
                output={
                    "cache_outcome": "miss",
                    "active_documents": len(entries),
                    "error_count": error_count,
                },
                metadata={
                    "workspace_id": workspace_id,
                    "shared_store": is_shared,
                    "cache_outcome": "miss",
                    "active_documents": len(entries),
                    "worker_count": worker_count,
                    "error_count": error_count,
                },
                level="WARNING" if had_error else None,
                status_message=f"{error_count} document metadata read(s) failed" if had_error else None,
            )
            return entries
        except Exception as exc:
            _safe_update_langfuse_observation(
                lf_obs,
                metadata={
                    "workspace_id": workspace_id,
                    "shared_store": is_shared,
                    "cache_outcome": "error",
                },
                level="ERROR",
                status_message=str(exc),
            )
            raise


def _format_document_catalog(catalog: list[DocumentCatalogEntry]) -> str:
    """Render active workspace documents deterministically for retrieval prompt context."""
    if not catalog:
        return "(none)"
    lines: list[str] = []
    for entry in catalog:
        clean_title, _ = sanitize_context(entry.title)
        title_text = " ".join(clean_title.split()) or entry.doc_id
        chunk_text = str(entry.chunk_count) if entry.chunk_count is not None else "unknown"
        lines.append(f"- doc_id={entry.doc_id} | title={title_text} | type={entry.doc_type} | chunks={chunk_text}")
    return "\n".join(lines)


def _business_name(workspace_id: str) -> str:
    try:
        from agents.uc01_intent_extraction.tenant import load_profile

        return load_profile(workspace_id).name
    except Exception:
        logger.warning(
            "Failed to load tenant profile for workspace_id=%s; falling back to workspace_id",
            workspace_id,
            exc_info=True,
        )
        return workspace_id


def _chunk_to_eval_dict(hit: RetrievedChunk, text: str | None = None) -> dict[str, Any]:
    meta = hit.chunk_metadata
    return {
        "doc_id": meta.doc_id,
        "version": meta.version,
        "title": meta.title,
        "section": meta.location,
        "location": meta.location,
        "chunk_index": meta.chunk_index,
        "doc_type": meta.doc_type,
        "coalesced_chunk_indices": hit.coalesced_chunk_indices,
        "text": meta.page_content if text is None else text,
        "similarity": hit.similarity,
        "score": hit.similarity,
        "dense_score": hit.similarity,
        "fused_rank": hit.fused_rank,
    }


class FaqAgent:
    def __init__(
        self,
        workspace_id: str,
        kb_namespace: str | None = None,
        llm: Any = None,
        *,
        retriever: Any = None,
        verifier: CitationVerifier | None = None,
        document_store: DocumentStoreProtocol | None = None,
        catalog_provider: Callable[[str], list[DocumentCatalogEntry]] | None = None,
        table_query_service: TableQueryService | None = None,
        business_name: str | None = None,
        top_k: int = TOP_K,
        relevance_threshold: float | None = None,
        max_attempts: int | None = None,
        coalesce: bool = True,
        max_chunks_per_doc: int = 3,
    ) -> None:
        if max_chunks_per_doc < 1:
            raise ValueError(f"max_chunks_per_doc must be >= 1, got {max_chunks_per_doc!r}")
        self.workspace_id = workspace_id
        # Threshold set by the business owner (agent.yaml, BizCare §2.2.b); repair rounds from MAX_REPAIR_ROUNDS.
        cfg = load_agent_config(workspace_id)
        # Eval uses a dedicated namespace (eval-<run>-<ws>); the app uses workspace_id directly.
        self.namespace = kb_namespace or workspace_id
        if retriever is None:
            vector_store, embedder = _shared_kb_clients()
            retriever = KnowledgeRetriever(vector_store=vector_store, embedder=embedder)
        self.retriever = retriever
        self.verifier = verifier or CitationVerifier()
        self._document_store = document_store
        self._catalog_provider = catalog_provider
        self._table_query_service = table_query_service
        self._llm = llm
        self._structured = None
        self._business_name = business_name
        self.top_k = top_k
        # None = read agent.yaml on every question, so a threshold the owner changes on the portal applies
        # to the next question without a restart (the app keeps one FaqAgent per workspace).
        self._relevance_threshold = relevance_threshold
        # 1 initial draft plus up to max_repair_rounds repair attempts based on validator errors
        self.max_attempts = 1 + cfg.max_repair_rounds if max_attempts is None else max_attempts
        self.max_retrieval_rounds = MAX_RETRIEVAL_ROUNDS
        self.max_list_documents_calls = MAX_LIST_DOCUMENTS_CALLS
        self.max_read_quota = MAX_READ_QUOTA
        self.max_table_queries = MAX_TABLE_QUERIES
        self.max_tool_steps = MAX_TOOL_STEPS
        self.max_tool_concurrency = 5
        self.coalesce = coalesce
        self.max_chunks_per_doc = max_chunks_per_doc

    # ------------------------------------------------------------------ parts
    @property
    def relevance_threshold(self) -> float:
        if self._relevance_threshold is not None:
            return self._relevance_threshold
        return load_agent_config(self.workspace_id).kb_relevance_threshold

    @relevance_threshold.setter
    def relevance_threshold(self, value: float | None) -> None:
        self._relevance_threshold = value

    @property
    def business_name(self) -> str:
        if self._business_name is None:
            self._business_name = _business_name(self.workspace_id)
        return self._business_name

    @property
    def brand_voice(self) -> str:
        # Read on every answer (small file): a brand voice edited on the portal applies to the next reply.
        return load_brand_voice(self.workspace_id)

    def _ensure_llm(self) -> Any:
        if self._llm is None:
            self._llm = _default_llm()
        return self._llm

    @property
    def structured(self):
        if self._structured is None:
            # Keep the raw model so a fence-wrapped JSON reply can be parsed on the repair path.
            llm = self._ensure_llm()
            self._structured = llm.with_structured_output(CitedAnswerDraft)
        return self._structured

    def _get_table_query_service(self) -> TableQueryService | None:
        if self._table_query_service is not None:
            return self._table_query_service
        if self._document_store is not None and hasattr(self._document_store, "get_manifest"):
            self._table_query_service = TableQueryService(self._document_store)
            return self._table_query_service
        return None

    def _load_document_catalog(
        self,
        *,
        trace_callback: Any = None,
        raise_on_error: bool = False,
    ) -> list[DocumentCatalogEntry]:
        """Synchronously load active workspace documents without any LLM calls."""
        try:
            if self._catalog_provider is not None:
                return sorted(self._catalog_provider(self.namespace), key=lambda e: e.doc_id)
            if self._document_store is None:
                return []
            return _catalog_from_document_store(self._document_store, self.namespace, trace_callback=trace_callback)
        except Exception as exc:  # catalog outage must not break customer chat turns
            if raise_on_error:
                raise
            logger.warning("UC-02 failed to load document catalog for %s: %s", self.namespace, exc, exc_info=True)
            return []

    def _build_search_messages(
        self,
        question: str,
        history: list[str],
        current_date_iso: str,
        *,
        enabled_tools: tuple[str, ...],
        preseeded_sources: list[tuple[int, str, str, str]] | None = None,
        single_call_submit: bool = False,
    ) -> list[BaseMessage]:
        """Build the initial messages for the bounded retrieval tool-calling loop."""
        preseeded_block = ""
        if preseeded_sources:
            preseeded_block = f"<sources>\n{self.verifier.format_sources(preseeded_sources)}\n</sources>\n\n"
        return [
            SystemMessage(
                content=build_search_system_prompt(
                    business_name=self.business_name,
                    current_date=current_date_iso,
                    enabled_tools=enabled_tools,
                    max_retrieval_rounds=self.max_retrieval_rounds,
                    max_list_documents_calls=self.max_list_documents_calls,
                    max_read_quota=self.max_read_quota,
                    max_table_queries=self.max_table_queries,
                    single_call_submit=single_call_submit,
                    brand_voice=self.brand_voice if single_call_submit else "",
                )
            ),
            HumanMessage(
                content=SEARCH_USER_TEMPLATE.format(
                    preseeded_sources=preseeded_block,
                    history="\n".join(f"- {h}" for h in history[-4:]) or "(none)",
                    question=question,
                )
            ),
        ]

    def _build_retrieval_tools(
        self, enabled_tools: tuple[str, ...], *, single_call_submit: bool = False
    ) -> list[BaseTool]:
        """Declare only enabled read-only retrieval tools exposed during evidence gathering."""
        enabled = set(enabled_tools)
        all_tools: dict[str, BaseTool] = {
            "search_kb": StructuredTool.from_function(
                func=lambda query, doc_ids=None: query,
                name="search_kb",
                description=(
                    "Default hybrid semantic and keyword search over the workspace knowledge base. "
                    "Pass concise Vietnamese keywords; optionally pass exact `doc_ids` to scope search. "
                    f"Per-turn cap: maximum {self.max_retrieval_rounds} search_kb retrieval rounds."
                ),
                args_schema=SearchKbInput,
            ),
            "list_documents": StructuredTool.from_function(
                func=lambda query=None, doc_type=None, offset=0, limit=50: "",
                name="list_documents",
                description=(
                    "List active workspace documents (`doc_id`, `title`, `doc_type`, `chunk_count`) "
                    "with optional accent-insensitive `query` filter, `doc_type` filter, "
                    "and pagination (`limit <= 50`). "
                    f"Per-turn cap: maximum {self.max_list_documents_calls} calls; duplicate calls are skipped."
                ),
                args_schema=ListDocumentsInput,
            ),
            "query_table": StructuredTool.from_function(
                func=lambda doc_id, **_kwargs: doc_id,
                name="query_table",
                description=(
                    "Deterministic read-only query over active CSV and XLSX files ONLY. "
                    "Use ONLY for exact row counting, grouping (`group_by`), sorting (`sort_by`), "
                    "or numeric/category filtering (`filters`, supporting Vietnamese prices "
                    "like '70.000đ' or '70k'). "
                    f"Per-turn cap: maximum {self.max_table_queries} queries "
                    "(validation/schema errors do not charge quota); limit <= 50."
                ),
                args_schema=QueryTableInput,
            ),
            "read_chunks": StructuredTool.from_function(
                func=lambda doc_id, start_chunk=0, limit=MAX_READ_QUOTA: doc_id,
                name="read_chunks",
                description=(
                    "Read ordered source passages from one document by exact `doc_id`, bypassing dense thresholding. "
                    "Use ONLY for adjacent chunk expansion (`limit=1..3`) or compact non-tabular reads "
                    "when `search_kb` misses. "
                    f"Per-turn read quota: maximum {self.max_read_quota} source passages total."
                ),
                args_schema=ReadChunksInput,
            ),
        }
        tools = [all_tools[name] for name in UC02_TOOL_NAMES if name in enabled]
        if single_call_submit:
            tools.append(
                StructuredTool.from_function(
                    func=lambda answerable, answer="", citations=None: answer,
                    name="submit_answer",
                    description=(
                        "Submit the final grounded customer reply directly once <sources> has enough evidence "
                        "(or answerable=false, answer='', citations=[] when unanswerable). "
                        "Every citation must reference a numbered source and quote it verbatim (<= 30 words); "
                        "every number in answer must appear verbatim in cited sources."
                    ),
                    args_schema=CitedAnswerDraft,
                )
            )
        return tools

    def _format_pool_update(
        self,
        added: list[tuple[int, str, str, str]],
        duplicate_nums: list[int],
    ) -> str:
        """Render newly added and deduplicated evidence pool entries for a tool observation."""
        parts: list[str] = []
        if added:
            parts.append(self.verifier.format_sources(added))
        if duplicate_nums:
            refs = ", ".join(f"[{n}]" for n in dict.fromkeys(duplicate_nums))
            if added:
                parts.append(f"(Already in evidence pool: {refs})")
            else:
                parts.append(
                    f"No new passages found. Matching passages are already in the evidence pool as: {refs}. "
                    "Try a different query or stop searching if you already have enough information."
                )
        if not parts:
            return "Retrieved passages were rejected by safety filtering. Try a different query or stop searching."
        return "\n\n".join(parts)

    def _run_list_documents(self, raw_args: Any, pool: _EvidencePool, *, trace_callback: Any = None) -> _ToolOutcome:
        """Return filtered, paginated active-document catalog up to MAX_LIST_DOCUMENTS_CALLS."""
        remaining_before = max(0, self.max_list_documents_calls - pool.list_documents_calls)
        if remaining_before <= 0:
            return _ToolOutcome(
                observation=(
                    f"Skipped: maximum of {self.max_list_documents_calls} list_documents calls per turn reached. "
                    f"(list_calls_remaining=0/{self.max_list_documents_calls})"
                ),
                budget_skipped=True,
                unproductive=True,
                status="skipped",
                metadata={"budget_skipped": True, "unproductive": True, "reason": "quota_exhausted"},
            )
        try:
            parsed = ListDocumentsInput.model_validate(raw_args if raw_args is not None else {})
        except ValidationError as exc:
            return _ToolOutcome(
                observation=(
                    f"Invalid list_documents arguments: {exc} "
                    f"(list_calls_remaining={remaining_before}/{self.max_list_documents_calls})"
                ),
                unproductive=True,
                status="error",
                error=str(exc),
                metadata={"budget_skipped": False, "unproductive": True, "error_type": "validation_error"},
            )
        norm_query = fold(parsed.query or "").strip()
        norm_type = (parsed.doc_type or "").strip().lower()
        call_key = (norm_query, norm_type, parsed.offset, parsed.limit)
        if call_key in pool.seen_list_calls:
            return _ToolOutcome(
                observation=(
                    "Skipped: duplicate list_documents call with identical filters and pagination. "
                    f"(list_calls_remaining={remaining_before}/{self.max_list_documents_calls})"
                ),
                budget_skipped=True,
                unproductive=True,
                status="skipped",
                metadata={"budget_skipped": True, "unproductive": True, "reason": "duplicate_call"},
            )
        pool.seen_list_calls.add(call_key)
        pool.record_list_documents()
        remaining_after = max(0, self.max_list_documents_calls - pool.list_documents_calls)
        catalog = self._load_document_catalog(trace_callback=trace_callback)
        total_active = len(catalog)
        matched = [
            entry
            for entry in catalog
            if (not norm_query or norm_query in fold(entry.doc_id) or norm_query in fold(entry.title))
            and (not norm_type or entry.doc_type.lower() == norm_type)
        ]
        page = matched[parsed.offset : parsed.offset + parsed.limit]
        start = parsed.offset + 1 if page else 0
        end = parsed.offset + len(page) if page else 0
        formatted = _format_document_catalog(page)
        return _ToolOutcome(
            observation=(
                f"Document catalog (showing={start}..{end} of {len(matched)} "
                f"(total_active={total_active}); "
                f"list_calls_remaining={remaining_after}/{self.max_list_documents_calls}):\n"
                f"{formatted}"
            ),
            metadata={
                "total_active": total_active,
                "matched_count": len(matched),
                "shown_count": len(page),
                "budget_skipped": False,
                "unproductive": False,
            },
        )

    def _run_query_table(self, raw_args: Any, pool: _EvidencePool) -> _ToolOutcome:
        """Execute one deterministic CSV/XLSX query and inject grounded output into `pool`."""
        remaining_before = max(0, self.max_table_queries - len(pool.table_queries))
        if remaining_before <= 0:
            return _ToolOutcome(
                observation=(
                    f"Skipped: maximum of {self.max_table_queries} query_table calls per turn reached. "
                    f"(table_queries_remaining=0/{self.max_table_queries})"
                ),
                budget_skipped=True,
                unproductive=True,
                status="skipped",
                metadata={"budget_skipped": True, "unproductive": True, "reason": "quota_exhausted"},
            )
        try:
            parsed = QueryTableInput.model_validate(raw_args if raw_args is not None else {})
        except ValidationError as exc:
            return _ToolOutcome(
                observation=(
                    f"Invalid query_table arguments: {exc} "
                    f"(table_queries_remaining={remaining_before}/{self.max_table_queries})"
                ),
                unproductive=True,
                status="error",
                error=str(exc),
                metadata={"budget_skipped": False, "unproductive": True, "error_type": "validation_error"},
            )
        call_key = parsed.model_dump_json()
        if call_key in pool.seen_table_calls:
            return _ToolOutcome(
                observation=(
                    "Skipped: duplicate query_table call with identical parameters. "
                    f"(table_queries_remaining={remaining_before}/{self.max_table_queries})"
                ),
                budget_skipped=True,
                unproductive=True,
                status="skipped",
                metadata={
                    "doc_id": parsed.doc_id,
                    "budget_skipped": True,
                    "unproductive": True,
                    "reason": "duplicate_call",
                },
            )
        table_svc = self._get_table_query_service()
        if table_svc is None:
            return _ToolOutcome(
                observation=(
                    "Table query service is unavailable because no document store is configured. "
                    f"(table_queries_remaining={remaining_before}/{self.max_table_queries})"
                ),
                unproductive=True,
                status="error",
                error="Table query service is unavailable because no document store is configured.",
                metadata={
                    "doc_id": parsed.doc_id,
                    "budget_skipped": False,
                    "unproductive": True,
                    "error_type": "service_unavailable",
                },
            )
        try:
            result = table_svc.query(self.namespace, parsed)
        except TableQuerySchemaError as exc:
            return _ToolOutcome(
                observation=(
                    f"Table schema error: {exc} (table_queries_remaining={remaining_before}/{self.max_table_queries})"
                ),
                unproductive=True,
                status="error",
                error=str(exc),
                metadata={
                    "doc_id": parsed.doc_id,
                    "budget_skipped": False,
                    "unproductive": True,
                    "error_type": "table_schema_error",
                },
            )
        except Exception as exc:  # isolate bad doc_id or store hiccup
            logger.warning(
                "UC-02 query_table failed ws=%s doc_id=%s: %s",
                self.namespace,
                parsed.doc_id,
                exc,
                exc_info=True,
            )
            return _ToolOutcome(
                observation=(
                    f"Could not query table doc_id='{parsed.doc_id}': {exc} "
                    f"(table_queries_remaining={remaining_before}/{self.max_table_queries})"
                ),
                unproductive=True,
                status="error",
                error=str(exc),
                metadata={
                    "doc_id": parsed.doc_id,
                    "budget_skipped": False,
                    "unproductive": True,
                    "error_type": type(exc).__name__,
                },
            )

        pool.seen_table_calls.add(call_key)
        remaining_after = max(0, self.max_table_queries - (len(pool.table_queries) + 1))
        pool.table_queries.append(
            TableQueryRecord(
                doc_id=result.doc_id,
                sheet_name=result.sheet_name,
                filters=[f.model_dump() for f in parsed.filters],
                group_by=parsed.group_by,
                sort_by=parsed.sort_by,
                sort_dir=parsed.sort_dir,
                offset=result.offset,
                limit=parsed.limit,
                total_rows=result.total_rows,
                matched_rows=result.matched_rows,
                shown_rows=result.shown_rows,
                remaining_quota=remaining_after,
            )
        )
        added, duplicate_nums = pool.add_table_result(result, group_by=parsed.group_by)
        start = result.offset + 1 if result.shown_rows > 0 else 0
        end = result.offset + result.shown_rows if result.shown_rows > 0 else 0
        status_line = (
            f"Table query completed on doc_id='{result.doc_id}' "
            f"(showing={start}..{end} of {result.matched_rows}, total_rows={result.total_rows}, "
            f"table_queries_remaining={remaining_after}/{self.max_table_queries})."
        )
        return _ToolOutcome(
            observation=f"{status_line}\n\n{self._format_pool_update(added, duplicate_nums)}",
            metadata={
                "doc_id": result.doc_id,
                "sheet_name": result.sheet_name,
                "total_rows": result.total_rows,
                "matched_rows": result.matched_rows,
                "shown_rows": result.shown_rows,
                "budget_skipped": False,
                "unproductive": False,
            },
        )

    def _run_search_kb(self, raw_args: Any, pool: _EvidencePool, *, trace_callback: Any = None) -> _ToolOutcome:
        """Execute one bounded hybrid search round and merge sanitized passages into `pool`."""
        remaining_before = max(0, self.max_retrieval_rounds - pool.retrieval_rounds)
        if remaining_before <= 0:
            return _ToolOutcome(
                observation=(
                    f"Skipped: maximum of {self.max_retrieval_rounds} search_kb calls per turn reached. "
                    f"(search_rounds_remaining=0/{self.max_retrieval_rounds})"
                ),
                budget_skipped=True,
                unproductive=True,
                status="skipped",
                metadata={"budget_skipped": True, "unproductive": True, "reason": "quota_exhausted"},
            )
        try:
            parsed = SearchKbInput.model_validate(raw_args if raw_args is not None else {})
        except ValidationError as exc:
            return _ToolOutcome(
                observation=(
                    f"Invalid search_kb arguments: {exc} "
                    f"(search_rounds_remaining={remaining_before}/{self.max_retrieval_rounds})"
                ),
                unproductive=True,
                status="error",
                error=str(exc),
                metadata={"budget_skipped": False, "unproductive": True, "error_type": "validation_error"},
            )
        pool.record_query(parsed.query)
        remaining_after = max(0, self.max_retrieval_rounds - pool.retrieval_rounds)
        quota_note = f"search_rounds_remaining={remaining_after}/{self.max_retrieval_rounds}"
        retriever_kwargs: dict[str, Any] = {"doc_ids": parsed.doc_ids} if parsed.doc_ids is not None else {}
        if trace_callback is not None and supports_kwarg(self.retriever.query, "trace_callback"):
            retriever_kwargs["trace_callback"] = trace_callback
        try:
            result = self.retriever.query(
                workspace_id=self.namespace,
                query_text=parsed.query,
                top_k=self.top_k,
                relevance_threshold=self.relevance_threshold,
                coalesce=self.coalesce,
                max_chunks_per_doc=self.max_chunks_per_doc,
                **retriever_kwargs,
            )
        except Exception as exc:  # retriever error must preserve earlier evidence
            logger.warning(
                "UC-02 search_kb failed ws=%s query=%r: %s",
                self.namespace,
                parsed.query,
                exc,
                exc_info=True,
            )
            return _ToolOutcome(
                observation=(
                    f"Could not search knowledge base for query='{parsed.query}'. "
                    "Try a different query or proceed with the evidence already gathered. "
                    f"({quota_note})"
                ),
                status="error",
                error=str(exc),
                metadata={"budget_skipped": False, "unproductive": False, "error_type": type(exc).__name__},
            )
        if result.status == QueryStatus.INSUFFICIENT_KNOWLEDGE or not result.chunks:
            return _ToolOutcome(
                observation=(
                    "No relevant passages passed the relevance threshold for this query. "
                    "Try reformulating with different keywords or stop searching if the question "
                    f"is outside the knowledge base. ({quota_note})"
                ),
                metadata={
                    "chunks_count": 0,
                    "query_status": str(result.status),
                    "budget_skipped": False,
                    "unproductive": False,
                },
            )
        added, duplicate_nums = pool.add_chunks(result.chunks)
        return _ToolOutcome(
            observation=(f"Search completed ({quota_note}).\n\n{self._format_pool_update(added, duplicate_nums)}"),
            metadata={
                "chunks_count": len(result.chunks),
                "added_count": len(added),
                "duplicate_count": len(duplicate_nums),
                "budget_skipped": False,
                "unproductive": False,
            },
        )

    def _run_read_chunks(self, raw_args: Any, pool: _EvidencePool, *, trace_callback: Any = None) -> _ToolOutcome:
        """Execute one quota-bounded ordered chunk read and merge sanitized passages into `pool`."""
        remaining = max(0, self.max_read_quota - pool.read_chunks_used)
        if remaining <= 0:
            return _ToolOutcome(
                observation=(
                    f"Skipped: per-turn read quota exhausted (0/{self.max_read_quota} source passages "
                    "remaining). Stop calling read_chunks and proceed with the evidence already gathered."
                ),
                budget_skipped=True,
                unproductive=True,
                status="skipped",
                metadata={"budget_skipped": True, "unproductive": True, "reason": "quota_exhausted"},
            )
        try:
            parsed = ReadChunksInput.model_validate(raw_args if raw_args is not None else {})
        except ValidationError as exc:
            return _ToolOutcome(
                observation=f"Invalid read_chunks arguments: {exc}",
                unproductive=True,
                status="error",
                error=str(exc),
                metadata={"budget_skipped": False, "unproductive": True, "error_type": "validation_error"},
            )
        effective_limit = min(parsed.limit, remaining)
        read_kwargs: dict[str, Any] = {}
        if trace_callback is not None and supports_kwarg(self.retriever.read_chunks, "trace_callback"):
            read_kwargs["trace_callback"] = trace_callback
        try:
            result = self.retriever.read_chunks(
                workspace_id=self.namespace,
                doc_id=parsed.doc_id,
                start_chunk=parsed.start_chunk,
                limit=effective_limit,
                **read_kwargs,
            )
        except Exception as exc:  # bad doc_id or store hiccup must not break the turn
            logger.warning(
                "UC-02 read_chunks failed ws=%s doc_id=%s: %s",
                self.namespace,
                parsed.doc_id,
                exc,
                exc_info=True,
            )
            return _ToolOutcome(
                observation=(
                    f"Could not read doc_id='{parsed.doc_id}'. "
                    f"(Read quota remaining: {remaining}/{self.max_read_quota})"
                ),
                unproductive=True,
                status="error",
                error=str(exc),
                metadata={
                    "doc_id": parsed.doc_id,
                    "budget_skipped": False,
                    "unproductive": True,
                    "error_type": type(exc).__name__,
                },
            )
        returned = len(result.chunks)
        remaining_after = pool.record_read(
            doc_id=parsed.doc_id,
            start_chunk=result.start_chunk,
            limit=effective_limit,
            returned=returned,
            total_chunks=result.total_chunks,
            max_read_quota=self.max_read_quota,
        )
        if result.total_chunks == 0 and returned == 0:
            return _ToolOutcome(
                observation=(
                    f"No chunks found for doc_id='{parsed.doc_id}'. Check the exact doc_id in the "
                    f"document catalog. (Read quota remaining: {remaining_after}/{self.max_read_quota}; "
                    "total_chunks=0)"
                ),
                unproductive=True,
                metadata={
                    "doc_id": parsed.doc_id,
                    "returned": 0,
                    "total_chunks": 0,
                    "budget_skipped": False,
                    "unproductive": True,
                },
            )
        if returned == 0:
            return _ToolOutcome(
                observation=(
                    f"No chunks returned for doc_id='{parsed.doc_id}' at start_chunk={result.start_chunk}. "
                    f"(total_chunks={result.total_chunks}; read_quota_remaining="
                    f"{remaining_after}/{self.max_read_quota})"
                ),
                unproductive=True,
                metadata={
                    "doc_id": parsed.doc_id,
                    "start_chunk": result.start_chunk,
                    "returned": 0,
                    "total_chunks": result.total_chunks,
                    "budget_skipped": False,
                    "unproductive": True,
                },
            )
        added, duplicate_nums = pool.add_chunks(result.chunks)
        status_line = (
            f"Read {returned} chunk(s) from doc_id='{result.doc_id}' "
            f"(start_chunk={result.start_chunk}, total_chunks={result.total_chunks}, "
            f"read_quota_remaining={remaining_after}/{self.max_read_quota})."
        )
        return _ToolOutcome(
            observation=f"{status_line}\n\n{self._format_pool_update(added, duplicate_nums)}",
            metadata={
                "doc_id": result.doc_id,
                "start_chunk": result.start_chunk,
                "returned": returned,
                "total_chunks": result.total_chunks,
                "added_count": len(added),
                "duplicate_count": len(duplicate_nums),
                "budget_skipped": False,
                "unproductive": False,
            },
        )

    def _record_local_tool_call(
        self,
        *,
        trace_callback: Any,
        tool_name: str,
        raw_args: Any,
        outcome: _ToolOutcome,
        latency_ms: float,
    ) -> None:
        """Fail-open helper to record a UC-02 tool execution in HelpdeskTraceCallbackHandler."""
        if trace_callback is None:
            return
        try:
            handler = get_trace_handler(trace_callback)
            if handler is None:
                return
            meta: dict[str, Any] = {
                "budget_skipped": outcome.budget_skipped,
                "unproductive": outcome.unproductive,
                **outcome.metadata,
            }
            handler.record_tool_call(
                tool_name,
                raw_args if raw_args is not None else {},
                outcome.observation,
                latency_ms,
                status=outcome.status,
                error=outcome.error,
                metadata=meta,
            )
        except Exception:  # telemetry failures must never break customer FAQ turns
            logger.debug("UC-02 local tool trace recording failed tool=%s", tool_name, exc_info=True)

    def _finalize_tool_telemetry(
        self,
        lf_obs: Any | None,
        *,
        trace_callback: Any,
        tool_name: str,
        raw_args: Any,
        outcome: _ToolOutcome,
        t0: float | None = None,
        latency_ms: float | None = None,
    ) -> None:
        """Update Langfuse tool span and local tracer for one completed UC-02 tool execution."""
        if latency_ms is None:
            resolved_latency_ms = round((time.perf_counter() - t0) * 1000, 2) if t0 is not None else 0.0
        else:
            resolved_latency_ms = round(float(latency_ms), 2)
        if lf_obs is not None:
            span_metadata: dict[str, Any] = {
                "workspace_id": self.workspace_id,
                "tool_name": tool_name,
                "status": outcome.status,
                "latency_ms": resolved_latency_ms,
                "budget_skipped": outcome.budget_skipped,
                "unproductive": outcome.unproductive,
                **outcome.metadata,
            }
            level: Literal["DEBUG", "DEFAULT", "WARNING", "ERROR"] | None = None
            if outcome.status == "error" or outcome.error is not None:
                level = "ERROR"
            elif outcome.budget_skipped:
                level = "WARNING"
            _safe_update_langfuse_observation(
                lf_obs,
                output=outcome.observation,
                metadata=span_metadata,
                level=level,
                status_message=outcome.error,
            )
        self._record_local_tool_call(
            trace_callback=trace_callback,
            tool_name=tool_name,
            raw_args=raw_args,
            outcome=outcome,
            latency_ms=resolved_latency_ms,
        )

    def _dispatch_tool_call(
        self,
        name: str,
        raw_args: Any,
        pool: _EvidencePool,
        *,
        enabled_tools: tuple[str, ...] = UC02_TOOL_NAMES,
        trace_callback: Any = None,
    ) -> _ToolOutcome:
        """Route one tool call emitted during evidence gathering to its handler."""
        t0 = time.perf_counter()
        input_payload = raw_args if raw_args is not None else {}
        with _safe_langfuse_observation(
            f"uc02.tool.{name}",
            as_type="tool",
            input=input_payload,
            metadata={"workspace_id": self.workspace_id, "tool_name": name},
            trace_callback=trace_callback,
        ) as lf_obs:
            if name in UC02_TOOL_NAMES and name not in enabled_tools:
                outcome = _ToolOutcome(
                    observation=f"Tool '{name}' is disabled for this workspace.",
                    unproductive=True,
                    status="error",
                    error=f"Tool '{name}' is disabled for this workspace.",
                    metadata={"budget_skipped": False, "unproductive": True, "error_type": "tool_disabled"},
                )
            elif name == "search_kb":
                outcome = self._run_search_kb(raw_args, pool, trace_callback=trace_callback)
            elif name == "read_chunks":
                outcome = self._run_read_chunks(raw_args, pool, trace_callback=trace_callback)
            elif name == "list_documents":
                outcome = self._run_list_documents(raw_args, pool, trace_callback=trace_callback)
            elif name == "query_table":
                outcome = self._run_query_table(raw_args, pool)
            else:
                outcome = _ToolOutcome(
                    observation=f"Unknown tool: {name}",
                    unproductive=True,
                    status="error",
                    error=f"Unknown tool: {name}",
                    metadata={"budget_skipped": False, "unproductive": True, "error_type": "unknown_tool"},
                )
            self._finalize_tool_telemetry(
                lf_obs,
                trace_callback=trace_callback,
                tool_name=name,
                raw_args=raw_args,
                outcome=outcome,
                t0=t0,
            )
            return outcome

    def _invoke_with_retry(self, invoke_fn: Callable[[], Any]) -> Any:
        """Retry one transient LLM failure before propagating the error."""
        try:
            return invoke_fn()
        except Exception as exc:
            logger.warning("UC-02 LLM call failed (%s), retrying once", exc, exc_info=True)
            return invoke_fn()

    async def _ainvoke_with_retry(self, invoke_fn: Callable[[], Awaitable[Any]]) -> Any:
        """Async variant of _invoke_with_retry: retry one transient LLM failure before propagating."""
        try:
            return await invoke_fn()
        except Exception as exc:
            logger.warning("UC-02 async LLM call failed (%s), retrying once", exc, exc_info=True)
            return await invoke_fn()

    async def _apreseed_round1(
        self,
        question: str,
        pool: _EvidencePool,
        *,
        record_round: bool,
        trace_callback: Any = None,
    ) -> None:
        """Async deterministic Round-1 hybrid search pre-seed into `pool`."""
        pool.preseeded = True
        if record_round:
            pool.record_query(question)
        aquery = getattr(self.retriever, "aquery", None)
        use_async = inspect.iscoroutinefunction(aquery)
        target_fn = aquery if use_async else self.retriever.query
        retriever_kwargs: dict[str, Any] = {}
        if trace_callback is not None and supports_kwarg(target_fn, "trace_callback"):
            retriever_kwargs["trace_callback"] = trace_callback
        try:
            result = await acall_maybe_async(
                aquery,
                self.retriever.query,
                workspace_id=self.namespace,
                query_text=question,
                top_k=self.top_k,
                relevance_threshold=self.relevance_threshold,
                coalesce=self.coalesce,
                max_chunks_per_doc=self.max_chunks_per_doc,
                **retriever_kwargs,
            )
        except Exception as exc:  # pre-seed failure must not crash the turn
            logger.warning("UC-02 Round-1 pre-seed failed ws=%s: %s", self.namespace, exc, exc_info=True)
            return
        if result.status != QueryStatus.INSUFFICIENT_KNOWLEDGE and result.chunks:
            pool.add_chunks(result.chunks)

    def _preseed_round1(
        self,
        question: str,
        pool: _EvidencePool,
        *,
        record_round: bool,
        trace_callback: Any = None,
    ) -> None:
        """Run deterministic Round-1 hybrid search pre-seed into `pool`."""
        pool.preseeded = True
        if record_round:
            pool.record_query(question)
        retriever_kwargs: dict[str, Any] = {}
        if trace_callback is not None and supports_kwarg(self.retriever.query, "trace_callback"):
            retriever_kwargs["trace_callback"] = trace_callback
        try:
            result = self.retriever.query(
                workspace_id=self.namespace,
                query_text=question,
                top_k=self.top_k,
                relevance_threshold=self.relevance_threshold,
                coalesce=self.coalesce,
                max_chunks_per_doc=self.max_chunks_per_doc,
                **retriever_kwargs,
            )
        except Exception as exc:  # pre-seed failure must not crash the turn
            logger.warning("UC-02 Round-1 pre-seed failed ws=%s: %s", self.namespace, exc, exc_info=True)
            return
        if result.status != QueryStatus.INSUFFICIENT_KNOWLEDGE and result.chunks:
            pool.add_chunks(result.chunks)

    def _run_submit_answer(
        self,
        raw_args: Any,
        pool: _EvidencePool,
        *,
        question: str,
        current_date: str | None = None,
        trace_callback: Any = None,
    ) -> tuple[_ToolOutcome, bool]:
        """Validate an experimental 1-call `submit_answer` tool exit under strict CitationVerifier."""
        t0 = time.perf_counter()
        input_payload = raw_args if raw_args is not None else {}
        with _safe_langfuse_observation(
            "uc02.tool.submit_answer",
            as_type="tool",
            input=input_payload,
            metadata={"workspace_id": self.workspace_id, "tool_name": "submit_answer"},
            trace_callback=trace_callback,
        ) as lf_obs:
            pool.submit_attempts += 1
            done = False
            try:
                draft = CitedAnswerDraft.model_validate(input_payload)
            except ValidationError as exc:
                outcome = _ToolOutcome(
                    observation=f"Invalid submit_answer arguments: {exc}",
                    unproductive=True,
                    status="error",
                    error=str(exc),
                    metadata={
                        "attempt": pool.submit_attempts,
                        "budget_skipped": False,
                        "unproductive": True,
                        "error_type": "validation_error",
                    },
                )
            else:
                if not draft.answerable or not draft.answer.strip():
                    pool.submitted_unanswerable = True
                    done = True
                    outcome = _ToolOutcome(
                        observation="Submitted unanswerable.",
                        metadata={
                            "attempt": pool.submit_attempts,
                            "answerable": False,
                            "verified": True,
                            "budget_skipped": False,
                            "unproductive": False,
                        },
                    )
                else:
                    verification = self.verifier.verify_draft(
                        draft, pool.by_num, question=question, current_date=current_date
                    )
                    if verification.is_valid:
                        pool.submitted_verification = verification
                        done = True
                        outcome = _ToolOutcome(
                            observation="Answer verified.",
                            metadata={
                                "attempt": pool.submit_attempts,
                                "answerable": True,
                                "verified": True,
                                "citations_count": len(verification.citations),
                                "budget_skipped": False,
                                "unproductive": False,
                            },
                        )
                    else:
                        problems = "; ".join(verification.errors)
                        outcome = _ToolOutcome(
                            observation=(
                                f"submit_answer rejected by CitationVerifier: {problems}. "
                                "Fix the citations/figures verbatim from <sources>, gather more evidence, "
                                "or call submit_answer(answerable=false, answer='', citations=[])."
                            ),
                            unproductive=True,
                            status="error",
                            error=problems,
                            metadata={
                                "attempt": pool.submit_attempts,
                                "answerable": True,
                                "verified": False,
                                "citation_errors": list(verification.errors),
                                "budget_skipped": False,
                                "unproductive": True,
                                "error_type": "citation_verification_failed",
                            },
                        )
            self._finalize_tool_telemetry(
                lf_obs,
                trace_callback=trace_callback,
                tool_name="submit_answer",
                raw_args=raw_args,
                outcome=outcome,
                t0=t0,
            )
            return outcome, done

    async def _aexecute_read_segment(
        self,
        segment: list[tuple[int, dict[str, Any]]],
        pool: _EvidencePool,
        *,
        step: int,
        enabled_tools: tuple[str, ...],
        trace_callback: Any,
        semaphore: asyncio.Semaphore,
    ) -> list[tuple[str, str, _ToolOutcome]]:
        """Execute a contiguous read-only tool segment concurrently with deterministic in-order pool commit."""
        reserved_search = pool.retrieval_rounds
        reserved_list = pool.list_documents_calls
        reserved_list_keys = set(pool.seen_list_calls)
        reserved_read = pool.read_chunks_used
        reserved_table = len(pool.table_queries)
        reserved_table_keys = set(pool.seen_table_calls)

        planned: list[dict[str, Any]] = []
        scheduled_indices: list[int] = []

        # Phase 1: In-order validation, quota admission, and duplicate filtering.
        for idx, call in segment:
            tool_name = str(call.get("name") or "")
            call_id = str(call.get("id") or f"call_{step}_{idx}")
            raw_args = call.get("args")
            entry: dict[str, Any] = {
                "call_id": call_id,
                "tool_name": tool_name,
                "raw_args": raw_args,
                "kind": "immediate",
                "t0": time.perf_counter(),
            }

            if tool_name in UC02_TOOL_NAMES and tool_name not in enabled_tools:
                entry["outcome"] = _ToolOutcome(
                    observation=f"Tool '{tool_name}' is disabled for this workspace.",
                    unproductive=True,
                    status="error",
                    error=f"Tool '{tool_name}' is disabled for this workspace.",
                    metadata={"budget_skipped": False, "unproductive": True, "error_type": "tool_disabled"},
                )
            elif tool_name == "search_kb":
                remaining_before = max(0, self.max_retrieval_rounds - reserved_search)
                if remaining_before <= 0:
                    entry["outcome"] = _ToolOutcome(
                        observation=(
                            f"Skipped: maximum of {self.max_retrieval_rounds} search_kb calls per turn reached. "
                            f"(search_rounds_remaining=0/{self.max_retrieval_rounds})"
                        ),
                        budget_skipped=True,
                        unproductive=True,
                        status="skipped",
                        metadata={"budget_skipped": True, "unproductive": True, "reason": "quota_exhausted"},
                    )
                else:
                    try:
                        parsed_search = SearchKbInput.model_validate(raw_args if raw_args is not None else {})
                    except ValidationError as exc:
                        entry["outcome"] = _ToolOutcome(
                            observation=(
                                f"Invalid search_kb arguments: {exc} "
                                f"(search_rounds_remaining={remaining_before}/{self.max_retrieval_rounds})"
                            ),
                            unproductive=True,
                            status="error",
                            error=str(exc),
                            metadata={"budget_skipped": False, "unproductive": True, "error_type": "validation_error"},
                        )
                    else:
                        reserved_search += 1
                        entry["kind"] = "search_kb"
                        entry["parsed"] = parsed_search
                        scheduled_indices.append(len(planned))
            elif tool_name == "list_documents":
                remaining_before = max(0, self.max_list_documents_calls - reserved_list)
                if remaining_before <= 0:
                    entry["outcome"] = _ToolOutcome(
                        observation=(
                            f"Skipped: maximum of {self.max_list_documents_calls} list_documents calls per turn "
                            f"reached. (list_calls_remaining=0/{self.max_list_documents_calls})"
                        ),
                        budget_skipped=True,
                        unproductive=True,
                        status="skipped",
                        metadata={"budget_skipped": True, "unproductive": True, "reason": "quota_exhausted"},
                    )
                else:
                    try:
                        parsed_list = ListDocumentsInput.model_validate(raw_args if raw_args is not None else {})
                    except ValidationError as exc:
                        entry["outcome"] = _ToolOutcome(
                            observation=(
                                f"Invalid list_documents arguments: {exc} "
                                f"(list_calls_remaining={remaining_before}/{self.max_list_documents_calls})"
                            ),
                            unproductive=True,
                            status="error",
                            error=str(exc),
                            metadata={"budget_skipped": False, "unproductive": True, "error_type": "validation_error"},
                        )
                    else:
                        norm_query = fold(parsed_list.query or "").strip()
                        norm_type = (parsed_list.doc_type or "").strip().lower()
                        call_key = (norm_query, norm_type, parsed_list.offset, parsed_list.limit)
                        if call_key in reserved_list_keys:
                            entry["outcome"] = _ToolOutcome(
                                observation=(
                                    "Skipped: duplicate list_documents call with identical filters and pagination. "
                                    f"(list_calls_remaining={remaining_before}/{self.max_list_documents_calls})"
                                ),
                                budget_skipped=True,
                                unproductive=True,
                                status="skipped",
                                metadata={"budget_skipped": True, "unproductive": True, "reason": "duplicate_call"},
                            )
                        else:
                            reserved_list_keys.add(call_key)
                            reserved_list += 1
                            entry["kind"] = "list_documents"
                            entry["parsed"] = parsed_list
                            entry["norm_query"] = norm_query
                            entry["norm_type"] = norm_type
                            entry["call_key"] = call_key
                            scheduled_indices.append(len(planned))
            elif tool_name == "read_chunks":
                remaining = max(0, self.max_read_quota - reserved_read)
                if remaining <= 0:
                    entry["outcome"] = _ToolOutcome(
                        observation=(
                            f"Skipped: per-turn read quota exhausted (0/{self.max_read_quota} source passages "
                            "remaining). Stop calling read_chunks and proceed with the evidence already gathered."
                        ),
                        budget_skipped=True,
                        unproductive=True,
                        status="skipped",
                        metadata={"budget_skipped": True, "unproductive": True, "reason": "quota_exhausted"},
                    )
                else:
                    try:
                        parsed_read = ReadChunksInput.model_validate(raw_args if raw_args is not None else {})
                    except ValidationError as exc:
                        entry["outcome"] = _ToolOutcome(
                            observation=f"Invalid read_chunks arguments: {exc}",
                            unproductive=True,
                            status="error",
                            error=str(exc),
                            metadata={"budget_skipped": False, "unproductive": True, "error_type": "validation_error"},
                        )
                    else:
                        effective_limit = min(parsed_read.limit, remaining)
                        reserved_read += effective_limit
                        entry["kind"] = "read_chunks"
                        entry["parsed"] = parsed_read
                        entry["effective_limit"] = effective_limit
                        scheduled_indices.append(len(planned))
            elif tool_name == "query_table":
                remaining_before = max(0, self.max_table_queries - reserved_table)
                if remaining_before <= 0:
                    entry["outcome"] = _ToolOutcome(
                        observation=(
                            f"Skipped: maximum of {self.max_table_queries} query_table calls per turn reached. "
                            f"(table_queries_remaining=0/{self.max_table_queries})"
                        ),
                        budget_skipped=True,
                        unproductive=True,
                        status="skipped",
                        metadata={"budget_skipped": True, "unproductive": True, "reason": "quota_exhausted"},
                    )
                else:
                    try:
                        parsed_table = QueryTableInput.model_validate(raw_args if raw_args is not None else {})
                    except ValidationError as exc:
                        entry["outcome"] = _ToolOutcome(
                            observation=(
                                f"Invalid query_table arguments: {exc} "
                                f"(table_queries_remaining={remaining_before}/{self.max_table_queries})"
                            ),
                            unproductive=True,
                            status="error",
                            error=str(exc),
                            metadata={"budget_skipped": False, "unproductive": True, "error_type": "validation_error"},
                        )
                    else:
                        table_key = parsed_table.model_dump_json()
                        if table_key in reserved_table_keys:
                            entry["outcome"] = _ToolOutcome(
                                observation=(
                                    "Skipped: duplicate query_table call with identical parameters. "
                                    f"(table_queries_remaining={remaining_before}/{self.max_table_queries})"
                                ),
                                budget_skipped=True,
                                unproductive=True,
                                status="skipped",
                                metadata={
                                    "doc_id": parsed_table.doc_id,
                                    "budget_skipped": True,
                                    "unproductive": True,
                                    "reason": "duplicate_call",
                                },
                            )
                        else:
                            table_svc = self._get_table_query_service()
                            if table_svc is None:
                                entry["outcome"] = _ToolOutcome(
                                    observation=(
                                        "Table query service is unavailable because no document store is configured. "
                                        f"(table_queries_remaining={remaining_before}/{self.max_table_queries})"
                                    ),
                                    unproductive=True,
                                    status="error",
                                    error="Table query service is unavailable because no document store is configured.",
                                    metadata={
                                        "doc_id": parsed_table.doc_id,
                                        "budget_skipped": False,
                                        "unproductive": True,
                                        "error_type": "service_unavailable",
                                    },
                                )
                            else:
                                reserved_table_keys.add(table_key)
                                reserved_table += 1
                                entry["kind"] = "query_table"
                                entry["parsed"] = parsed_table
                                entry["call_key"] = table_key
                                entry["table_svc"] = table_svc
                                scheduled_indices.append(len(planned))
            else:
                entry["outcome"] = _ToolOutcome(
                    observation=f"Unknown tool: {tool_name}",
                    unproductive=True,
                    status="error",
                    error=f"Unknown tool: {tool_name}",
                    metadata={"budget_skipped": False, "unproductive": True, "error_type": "unknown_tool"},
                )
            planned.append(entry)

        # Phase 2: Bounded parallel I/O under asyncio.Semaphore with per-coroutine tool spans and timing.
        async def _run_io(item: dict[str, Any]) -> Any:
            async with semaphore:
                t0 = time.perf_counter()
                item["t0"] = t0
                tool_name = item["tool_name"]
                raw_args = item["raw_args"]
                input_payload = raw_args if raw_args is not None else {}
                kind = item["kind"]

                with _safe_langfuse_observation(
                    f"uc02.tool.{tool_name}",
                    as_type="tool",
                    input=input_payload,
                    metadata={"workspace_id": self.workspace_id, "tool_name": tool_name},
                    trace_callback=trace_callback,
                ) as lf_obs:
                    io_res: Any = None
                    try:
                        if kind == "search_kb":
                            parsed = item["parsed"]
                            aquery = getattr(self.retriever, "aquery", None)
                            target_fn = aquery if inspect.iscoroutinefunction(aquery) else self.retriever.query
                            retriever_kwargs: dict[str, Any] = (
                                {"doc_ids": parsed.doc_ids} if parsed.doc_ids is not None else {}
                            )
                            if trace_callback is not None and supports_kwarg(target_fn, "trace_callback"):
                                retriever_kwargs["trace_callback"] = trace_callback
                            io_res = await acall_maybe_async(
                                aquery,
                                self.retriever.query,
                                workspace_id=self.namespace,
                                query_text=parsed.query,
                                top_k=self.top_k,
                                relevance_threshold=self.relevance_threshold,
                                coalesce=self.coalesce,
                                max_chunks_per_doc=self.max_chunks_per_doc,
                                **retriever_kwargs,
                            )
                        elif kind == "read_chunks":
                            parsed = item["parsed"]
                            aread = getattr(self.retriever, "aread_chunks", None)
                            target_fn = aread if inspect.iscoroutinefunction(aread) else self.retriever.read_chunks
                            read_kwargs: dict[str, Any] = {}
                            if trace_callback is not None and supports_kwarg(target_fn, "trace_callback"):
                                read_kwargs["trace_callback"] = trace_callback
                            io_res = await acall_maybe_async(
                                aread,
                                self.retriever.read_chunks,
                                workspace_id=self.namespace,
                                doc_id=parsed.doc_id,
                                start_chunk=parsed.start_chunk,
                                limit=item["effective_limit"],
                                **read_kwargs,
                            )
                        elif kind == "list_documents":
                            catalog_kwargs: dict[str, Any] = {"trace_callback": trace_callback}
                            if supports_kwarg(self._load_document_catalog, "raise_on_error"):
                                catalog_kwargs["raise_on_error"] = True
                            io_res = await asyncio.to_thread(self._load_document_catalog, **catalog_kwargs)
                        elif kind == "query_table":
                            io_res = await asyncio.to_thread(item["table_svc"].query, self.namespace, item["parsed"])
                    except BaseException as exc:
                        elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
                        item["latency_ms"] = elapsed_ms
                        error_type = (
                            "table_schema_error" if isinstance(exc, TableQuerySchemaError) else type(exc).__name__
                        )
                        err_meta: dict[str, Any] = {
                            "workspace_id": self.workspace_id,
                            "tool_name": tool_name,
                            "status": "error",
                            "latency_ms": elapsed_ms,
                            "budget_skipped": False,
                            "unproductive": kind != "search_kb",
                            "error_type": error_type,
                        }
                        if kind in ("read_chunks", "query_table") and "parsed" in item:
                            err_meta["doc_id"] = item["parsed"].doc_id
                        _safe_update_langfuse_observation(
                            lf_obs,
                            metadata=err_meta,
                            level="ERROR",
                            status_message=str(exc) or type(exc).__name__,
                        )
                        raise

                    elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
                    item["latency_ms"] = elapsed_ms
                    result_obj: Any = io_res
                    span_metadata: dict[str, Any] = {
                        "workspace_id": self.workspace_id,
                        "tool_name": tool_name,
                        "status": "success",
                        "latency_ms": elapsed_ms,
                        "budget_skipped": False,
                        "unproductive": False,
                    }
                    if kind == "search_kb" and result_obj is not None:
                        span_metadata["chunks_count"] = len(result_obj.chunks)
                        if result_obj.status == QueryStatus.INSUFFICIENT_KNOWLEDGE or not result_obj.chunks:
                            span_metadata["query_status"] = str(result_obj.status)
                    elif kind == "read_chunks" and result_obj is not None:
                        returned = len(result_obj.chunks)
                        span_metadata.update(
                            {
                                "doc_id": result_obj.doc_id,
                                "start_chunk": result_obj.start_chunk,
                                "returned": returned,
                                "total_chunks": result_obj.total_chunks,
                                "unproductive": returned == 0,
                            }
                        )
                    elif kind == "list_documents":
                        catalog = result_obj or []
                        parsed = item["parsed"]
                        norm_query = item["norm_query"]
                        norm_type = item["norm_type"]
                        matched = [
                            e
                            for e in catalog
                            if (not norm_query or norm_query in fold(e.doc_id) or norm_query in fold(e.title))
                            and (not norm_type or e.doc_type.lower() == norm_type)
                        ]
                        page = matched[parsed.offset : parsed.offset + parsed.limit]
                        span_metadata.update(
                            {
                                "total_active": len(catalog),
                                "matched_count": len(matched),
                                "shown_count": len(page),
                            }
                        )
                    elif kind == "query_table" and result_obj is not None:
                        span_metadata.update(
                            {
                                "doc_id": result_obj.doc_id,
                                "sheet_name": result_obj.sheet_name,
                                "total_rows": result_obj.total_rows,
                                "matched_rows": result_obj.matched_rows,
                                "shown_rows": result_obj.shown_rows,
                            }
                        )
                    _safe_update_langfuse_observation(lf_obs, metadata=span_metadata)
                    return io_res

        if scheduled_indices:
            io_results = await asyncio.gather(
                *(_run_io(planned[i]) for i in scheduled_indices),
                return_exceptions=True,
            )
            for raw_res in io_results:
                if isinstance(raw_res, BaseException) and not isinstance(raw_res, Exception):
                    raise raw_res
            for idx_pos, raw_res in zip(scheduled_indices, io_results, strict=True):
                planned[idx_pos]["io_result"] = raw_res

        # Phase 3: Deterministic in-order commit into _EvidencePool + telemetry.
        results: list[tuple[str, str, _ToolOutcome]] = []
        for item in planned:
            tool_name = item["tool_name"]
            call_id = item["call_id"]
            raw_args = item["raw_args"]
            kind = item["kind"]

            if kind == "immediate":
                input_payload = raw_args if raw_args is not None else {}
                outcome = item["outcome"]
                with _safe_langfuse_observation(
                    f"uc02.tool.{tool_name}",
                    as_type="tool",
                    input=input_payload,
                    metadata={"workspace_id": self.workspace_id, "tool_name": tool_name},
                    trace_callback=trace_callback,
                ) as lf_obs:
                    self._finalize_tool_telemetry(
                        lf_obs,
                        trace_callback=trace_callback,
                        tool_name=tool_name,
                        raw_args=raw_args,
                        outcome=outcome,
                        t0=item["t0"],
                    )
                results.append((call_id, tool_name, outcome))
                continue

            if kind == "search_kb":
                parsed = item["parsed"]
                pool.record_query(parsed.query)
                remaining_after = max(0, self.max_retrieval_rounds - pool.retrieval_rounds)
                quota_note = f"search_rounds_remaining={remaining_after}/{self.max_retrieval_rounds}"
                io_res = item["io_result"]
                if isinstance(io_res, Exception):
                    logger.warning(
                        "UC-02 search_kb failed ws=%s query=%r: %s",
                        self.namespace,
                        parsed.query,
                        io_res,
                        exc_info=io_res,
                    )
                    outcome = _ToolOutcome(
                        observation=(
                            f"Could not search knowledge base for query='{parsed.query}'. "
                            "Try a different query or proceed with the evidence already gathered. "
                            f"({quota_note})"
                        ),
                        status="error",
                        error=str(io_res),
                        metadata={
                            "budget_skipped": False,
                            "unproductive": False,
                            "error_type": type(io_res).__name__,
                        },
                    )
                elif io_res.status == QueryStatus.INSUFFICIENT_KNOWLEDGE or not io_res.chunks:
                    outcome = _ToolOutcome(
                        observation=(
                            "No relevant passages passed the relevance threshold for this query. "
                            "Try reformulating with different keywords or stop searching if the question "
                            f"is outside the knowledge base. ({quota_note})"
                        ),
                        metadata={
                            "chunks_count": 0,
                            "query_status": str(io_res.status),
                            "budget_skipped": False,
                            "unproductive": False,
                        },
                    )
                else:
                    added, duplicate_nums = pool.add_chunks(io_res.chunks)
                    outcome = _ToolOutcome(
                        observation=(
                            f"Search completed ({quota_note}).\n\n{self._format_pool_update(added, duplicate_nums)}"
                        ),
                        metadata={
                            "chunks_count": len(io_res.chunks),
                            "added_count": len(added),
                            "duplicate_count": len(duplicate_nums),
                            "budget_skipped": False,
                            "unproductive": False,
                        },
                    )
            elif kind == "list_documents":
                parsed = item["parsed"]
                pool.seen_list_calls.add(item["call_key"])
                pool.record_list_documents()
                remaining_after = max(0, self.max_list_documents_calls - pool.list_documents_calls)
                io_res = item["io_result"]
                if isinstance(io_res, Exception):
                    logger.warning(
                        "UC-02 list_documents failed ws=%s: %s",
                        self.namespace,
                        io_res,
                        exc_info=io_res,
                    )
                    outcome = _ToolOutcome(
                        observation=(
                            "Could not load the document catalog right now. "
                            "Try searching directly with search_kb or proceed with the evidence already gathered. "
                            f"(list_calls_remaining={remaining_after}/{self.max_list_documents_calls})\n(none)"
                        ),
                        unproductive=True,
                        status="error",
                        error=str(io_res),
                        metadata={
                            "budget_skipped": False,
                            "unproductive": True,
                            "error_type": type(io_res).__name__,
                        },
                    )
                else:
                    catalog = io_res
                    total_active = len(catalog)
                    norm_query = item["norm_query"]
                    norm_type = item["norm_type"]
                    matched = [
                        e
                        for e in catalog
                        if (not norm_query or norm_query in fold(e.doc_id) or norm_query in fold(e.title))
                        and (not norm_type or e.doc_type.lower() == norm_type)
                    ]
                    page = matched[parsed.offset : parsed.offset + parsed.limit]
                    start = parsed.offset + 1 if page else 0
                    end = parsed.offset + len(page) if page else 0
                    formatted = _format_document_catalog(page)
                    outcome = _ToolOutcome(
                        observation=(
                            f"Document catalog (showing={start}..{end} of {len(matched)} "
                            f"(total_active={total_active}); "
                            f"list_calls_remaining={remaining_after}/{self.max_list_documents_calls}):\n"
                            f"{formatted}"
                        ),
                        metadata={
                            "total_active": total_active,
                            "matched_count": len(matched),
                            "shown_count": len(page),
                            "budget_skipped": False,
                            "unproductive": False,
                        },
                    )
            elif kind == "read_chunks":
                parsed = item["parsed"]
                effective_limit = item["effective_limit"]
                remaining_before = max(0, self.max_read_quota - pool.read_chunks_used)
                io_res = item["io_result"]
                if isinstance(io_res, Exception):
                    logger.warning(
                        "UC-02 read_chunks failed ws=%s doc_id=%s: %s",
                        self.namespace,
                        parsed.doc_id,
                        io_res,
                        exc_info=io_res,
                    )
                    outcome = _ToolOutcome(
                        observation=(
                            f"Could not read doc_id='{parsed.doc_id}'. "
                            f"(Read quota remaining: {remaining_before}/{self.max_read_quota})"
                        ),
                        unproductive=True,
                        status="error",
                        error=str(io_res),
                        metadata={
                            "doc_id": parsed.doc_id,
                            "budget_skipped": False,
                            "unproductive": True,
                            "error_type": type(io_res).__name__,
                        },
                    )
                else:
                    returned = len(io_res.chunks)
                    remaining_after = pool.record_read(
                        doc_id=parsed.doc_id,
                        start_chunk=io_res.start_chunk,
                        limit=effective_limit,
                        returned=returned,
                        total_chunks=io_res.total_chunks,
                        max_read_quota=self.max_read_quota,
                    )
                    if io_res.total_chunks == 0 and returned == 0:
                        outcome = _ToolOutcome(
                            observation=(
                                f"No chunks found for doc_id='{parsed.doc_id}'. Check the exact doc_id in the "
                                f"document catalog. (Read quota remaining: "
                                f"{remaining_after}/{self.max_read_quota}; total_chunks=0)"
                            ),
                            unproductive=True,
                            metadata={
                                "doc_id": parsed.doc_id,
                                "returned": 0,
                                "total_chunks": 0,
                                "budget_skipped": False,
                                "unproductive": True,
                            },
                        )
                    elif returned == 0:
                        outcome = _ToolOutcome(
                            observation=(
                                f"No chunks returned for doc_id='{parsed.doc_id}' at "
                                f"start_chunk={io_res.start_chunk}. "
                                f"(total_chunks={io_res.total_chunks}; read_quota_remaining="
                                f"{remaining_after}/{self.max_read_quota})"
                            ),
                            unproductive=True,
                            metadata={
                                "doc_id": parsed.doc_id,
                                "start_chunk": io_res.start_chunk,
                                "returned": 0,
                                "total_chunks": io_res.total_chunks,
                                "budget_skipped": False,
                                "unproductive": True,
                            },
                        )
                    else:
                        added, duplicate_nums = pool.add_chunks(io_res.chunks)
                        status_line = (
                            f"Read {returned} chunk(s) from doc_id='{io_res.doc_id}' "
                            f"(start_chunk={io_res.start_chunk}, total_chunks={io_res.total_chunks}, "
                            f"read_quota_remaining={remaining_after}/{self.max_read_quota})."
                        )
                        outcome = _ToolOutcome(
                            observation=f"{status_line}\n\n{self._format_pool_update(added, duplicate_nums)}",
                            metadata={
                                "doc_id": io_res.doc_id,
                                "start_chunk": io_res.start_chunk,
                                "returned": returned,
                                "total_chunks": io_res.total_chunks,
                                "added_count": len(added),
                                "duplicate_count": len(duplicate_nums),
                                "budget_skipped": False,
                                "unproductive": False,
                            },
                        )
            else:  # query_table
                parsed = item["parsed"]
                remaining_before = max(0, self.max_table_queries - len(pool.table_queries))
                io_res = item["io_result"]
                if isinstance(io_res, TableQuerySchemaError):
                    outcome = _ToolOutcome(
                        observation=(
                            f"Table schema error: {io_res} "
                            f"(table_queries_remaining={remaining_before}/{self.max_table_queries})"
                        ),
                        unproductive=True,
                        status="error",
                        error=str(io_res),
                        metadata={
                            "doc_id": parsed.doc_id,
                            "budget_skipped": False,
                            "unproductive": True,
                            "error_type": "table_schema_error",
                        },
                    )
                elif isinstance(io_res, Exception):
                    logger.warning(
                        "UC-02 query_table failed ws=%s doc_id=%s: %s",
                        self.namespace,
                        parsed.doc_id,
                        io_res,
                        exc_info=io_res,
                    )
                    outcome = _ToolOutcome(
                        observation=(
                            f"Could not query table doc_id='{parsed.doc_id}': {io_res} "
                            f"(table_queries_remaining={remaining_before}/{self.max_table_queries})"
                        ),
                        unproductive=True,
                        status="error",
                        error=str(io_res),
                        metadata={
                            "doc_id": parsed.doc_id,
                            "budget_skipped": False,
                            "unproductive": True,
                            "error_type": type(io_res).__name__,
                        },
                    )
                else:
                    pool.seen_table_calls.add(item["call_key"])
                    remaining_after = max(0, self.max_table_queries - (len(pool.table_queries) + 1))
                    pool.table_queries.append(
                        TableQueryRecord(
                            doc_id=io_res.doc_id,
                            sheet_name=io_res.sheet_name,
                            filters=[f.model_dump() for f in parsed.filters],
                            group_by=parsed.group_by,
                            sort_by=parsed.sort_by,
                            sort_dir=parsed.sort_dir,
                            offset=io_res.offset,
                            limit=parsed.limit,
                            total_rows=io_res.total_rows,
                            matched_rows=io_res.matched_rows,
                            shown_rows=io_res.shown_rows,
                            remaining_quota=remaining_after,
                        )
                    )
                    added, duplicate_nums = pool.add_table_result(io_res, group_by=parsed.group_by)
                    start = io_res.offset + 1 if io_res.shown_rows > 0 else 0
                    end = io_res.offset + io_res.shown_rows if io_res.shown_rows > 0 else 0
                    status_line = (
                        f"Table query completed on doc_id='{io_res.doc_id}' "
                        f"(showing={start}..{end} of {io_res.matched_rows}, total_rows={io_res.total_rows}, "
                        f"table_queries_remaining={remaining_after}/{self.max_table_queries})."
                    )
                    outcome = _ToolOutcome(
                        observation=f"{status_line}\n\n{self._format_pool_update(added, duplicate_nums)}",
                        metadata={
                            "doc_id": io_res.doc_id,
                            "sheet_name": io_res.sheet_name,
                            "total_rows": io_res.total_rows,
                            "matched_rows": io_res.matched_rows,
                            "shown_rows": io_res.shown_rows,
                            "budget_skipped": False,
                            "unproductive": False,
                        },
                    )

            self._finalize_tool_telemetry(
                None,
                trace_callback=trace_callback,
                tool_name=tool_name,
                raw_args=raw_args,
                outcome=outcome,
                t0=item["t0"],
                latency_ms=item.get("latency_ms"),
            )
            results.append((call_id, tool_name, outcome))
        return results

    async def _agather_evidence(
        self,
        question: str,
        history: list[str],
        current_date_iso: str,
        *,
        config: RunnableConfig | None = None,
        trace_callback: Any = None,
    ) -> tuple[_EvidencePool, Exception | None]:
        """Async Round-1 pre-seed and bounded parallel retrieval tool-calling loop."""
        pool = _EvidencePool()
        effective_trace_callback = trace_callback if trace_callback is not None else config
        cfg = load_agent_config(self.workspace_id)
        enabled_tools = cfg.enabled_uc02_tools
        single_call_submit = bool(cfg.uc02_single_call_submit_enabled and enabled_tools)

        if not enabled_tools:
            await self._apreseed_round1(question, pool, record_round=True, trace_callback=effective_trace_callback)
            return pool, None

        if not history and len(question.strip().split()) >= 4:
            await self._apreseed_round1(question, pool, record_round=False, trace_callback=effective_trace_callback)

        tools = self._build_retrieval_tools(enabled_tools, single_call_submit=single_call_submit)
        try:
            bound = self._ensure_llm().bind_tools(tools)
        except Exception as exc:  # do not fabricate an answer when the LLM fails
            logger.warning("UC-02 retrieval LLM setup failed: %s", exc, exc_info=True)
            return pool, exc
        messages = self._build_search_messages(
            question,
            history,
            current_date_iso,
            enabled_tools=enabled_tools,
            preseeded_sources=pool.sources or None,
            single_call_submit=single_call_submit,
        )
        semaphore = asyncio.Semaphore(max(1, self.max_tool_concurrency))
        consecutive_unproductive = 0
        for step in range(self.max_tool_steps):
            try:
                ainvoke_fn = getattr(bound, "ainvoke", None)
                check_fn = ainvoke_fn if inspect.iscoroutinefunction(ainvoke_fn) else bound.invoke
                if config is not None and supports_kwarg(check_fn, "config"):
                    response = await self._ainvoke_with_retry(lambda: ainvoke_runnable(bound, messages, config=config))
                else:
                    response = await self._ainvoke_with_retry(lambda: ainvoke_runnable(bound, messages))
            except Exception as exc:  # do not fabricate an answer when the LLM fails
                logger.warning("UC-02 retrieval LLM failed: %s", exc, exc_info=True)
                return pool, exc
            tool_calls = response.tool_calls or []
            if not tool_calls:
                break
            messages.append(response)
            all_budget_skipped = True
            all_unproductive = True
            submit_done = False

            # Partition tool_calls into contiguous read-only segments and sequential submit_answer barriers.
            read_segment: list[tuple[int, dict[str, Any]]] = []

            async def _flush_read_segment(
                seg: list[tuple[int, dict[str, Any]]] = read_segment,
                current_step: int = step,
            ) -> None:
                nonlocal all_budget_skipped, all_unproductive
                if not seg:
                    return
                seg_outcomes = await self._aexecute_read_segment(
                    seg,
                    pool,
                    step=current_step,
                    enabled_tools=enabled_tools,
                    trace_callback=effective_trace_callback,
                    semaphore=semaphore,
                )
                seg.clear()
                for call_id, tool_name, outcome in seg_outcomes:
                    if not outcome.budget_skipped:
                        all_budget_skipped = False
                    if not outcome.unproductive:
                        all_unproductive = False
                    messages.append(ToolMessage(content=outcome.observation, tool_call_id=call_id, name=tool_name))

            for idx, call in enumerate(tool_calls):
                tool_name = str(call.get("name") or "")
                call_id = str(call.get("id") or f"call_{step}_{idx}")
                if single_call_submit and tool_name == "submit_answer":
                    await _flush_read_segment()
                    outcome, done = self._run_submit_answer(
                        call.get("args"),
                        pool,
                        question=question,
                        current_date=current_date_iso,
                        trace_callback=effective_trace_callback,
                    )
                    if done:
                        submit_done = True
                        break
                    if not outcome.budget_skipped:
                        all_budget_skipped = False
                    if not outcome.unproductive:
                        all_unproductive = False
                    messages.append(ToolMessage(content=outcome.observation, tool_call_id=call_id, name=tool_name))
                else:
                    read_segment.append((idx, call))

            if not submit_done:
                await _flush_read_segment()
            if submit_done:
                break
            if all_budget_skipped:
                break
            if all_unproductive:
                consecutive_unproductive += 1
                if consecutive_unproductive >= MAX_CONSECUTIVE_UNPRODUCTIVE_STEPS:
                    logger.info(
                        "UC-02 stopping retrieval loop after %d consecutive unproductive steps ws=%s",
                        consecutive_unproductive,
                        self.namespace,
                    )
                    break
            else:
                consecutive_unproductive = 0
        return pool, None

    def _gather_evidence(
        self,
        question: str,
        history: list[str],
        current_date_iso: str,
        *,
        config: RunnableConfig | None = None,
        trace_callback: Any = None,
    ) -> tuple[_EvidencePool, Exception | None]:
        """Synchronous compatibility wrapper delegating to `_agather_evidence`."""
        return run_coro_sync(
            self._agather_evidence(
                question,
                history,
                current_date_iso,
                config=config,
                trace_callback=trace_callback,
            )
        )

    def _draft(
        self,
        question: str,
        history: list[str],
        sources: list[tuple[int, str, str, str]],
        problems: str,
        current_date_iso: str | None = None,
        *,
        config: RunnableConfig | None = None,
    ) -> CitedAnswerDraft | None:
        resolved_date_iso = current_date_iso or current_date().isoformat()
        messages = [
            (
                "system",
                SYSTEM_PROMPT.format(
                    business_name=self.business_name,
                    brand_voice=self.brand_voice,
                    current_date=resolved_date_iso,
                ),
            ),
            (
                "human",
                USER_TEMPLATE.format(
                    history="\n".join(f"- {h}" for h in history[-4:]) or "(none)",
                    sources=self.verifier.format_sources(sources),
                    question=question,
                    feedback=RETRY_FEEDBACK.format(problems=problems) if problems else "",
                ),
            ),
        ]
        try:
            if config is not None and supports_kwarg(self.structured.invoke, "config"):
                out = self.structured.invoke(messages, config=config)
            else:
                out = self.structured.invoke(messages)
        except ValidationError as exc:
            # The proxy/model wrapped the JSON in a markdown fence. Retry once without the
            # structured-output response_format so we can strip the fence ourselves.
            logger.warning("UC-02 structured draft unparseable (%s); retrying with raw JSON", exc)
            raw_msgs = [*messages, ("human", RAW_JSON_INSTRUCTION)]
            if config is not None and supports_kwarg(self._llm.invoke, "config"):
                raw = self._llm.invoke(raw_msgs, config=config)
            else:
                raw = self._llm.invoke(raw_msgs)
            content = getattr(raw, "content", raw)
            if not isinstance(content, str):
                raise exc
            out = _parse_draft_text(content)
        if isinstance(out, dict):
            out = CitedAnswerDraft.model_validate(out)
        return out

    async def _adraft(
        self,
        question: str,
        history: list[str],
        sources: list[tuple[int, str, str, str]],
        problems: str,
        current_date_iso: str | None = None,
        *,
        config: RunnableConfig | None = None,
    ) -> CitedAnswerDraft | None:
        resolved_date_iso = current_date_iso or current_date().isoformat()
        messages = [
            (
                "system",
                SYSTEM_PROMPT.format(
                    business_name=self.business_name,
                    brand_voice=self.brand_voice,
                    current_date=resolved_date_iso,
                ),
            ),
            (
                "human",
                USER_TEMPLATE.format(
                    history="\n".join(f"- {h}" for h in history[-4:]) or "(none)",
                    sources=self.verifier.format_sources(sources),
                    question=question,
                    feedback=RETRY_FEEDBACK.format(problems=problems) if problems else "",
                ),
            ),
        ]
        try:
            struct_ainvoke = getattr(self.structured, "ainvoke", None)
            struct_check = struct_ainvoke if inspect.iscoroutinefunction(struct_ainvoke) else self.structured.invoke
            if config is not None and supports_kwarg(struct_check, "config"):
                out = await ainvoke_runnable(self.structured, messages, config=config)
            else:
                out = await ainvoke_runnable(self.structured, messages)
        except ValidationError as exc:
            logger.warning("UC-02 structured draft unparseable (%s); retrying with raw JSON", exc)
            raw_msgs = [*messages, ("human", RAW_JSON_INSTRUCTION)]
            llm = self._ensure_llm()
            llm_ainvoke = getattr(llm, "ainvoke", None)
            llm_check = llm_ainvoke if inspect.iscoroutinefunction(llm_ainvoke) else llm.invoke
            if config is not None and supports_kwarg(llm_check, "config"):
                raw = await ainvoke_runnable(llm, raw_msgs, config=config)
            else:
                raw = await ainvoke_runnable(llm, raw_msgs)
            content = getattr(raw, "content", raw)
            if not isinstance(content, str):
                raise exc
            out = _parse_draft_text(content)
        if isinstance(out, dict):
            out = CitedAnswerDraft.model_validate(out)
        return out

    async def _adraft_with_retry(
        self,
        question: str,
        history: list[str],
        sources: list[tuple[int, str, str, str]],
        problems: str,
        current_date_iso: str,
        *,
        config: RunnableConfig | None = None,
    ) -> CitedAnswerDraft | None:
        return await self._ainvoke_with_retry(
            lambda: self._adraft(question, history, sources, problems, current_date_iso, config=config)
        )

    def _draft_with_retry(
        self,
        question,
        history,
        sources,
        problems,
        current_date_iso: str,
        *,
        config: RunnableConfig | None = None,
    ) -> CitedAnswerDraft | None:
        """Transient errors (network, proxy, slow library loading) are retried exactly once;
        only a second failure returns 'no information yet'."""
        return self._invoke_with_retry(
            lambda: self._draft(question, history, sources, problems, current_date_iso, config=config)
        )

    def _result(
        self,
        reply: str,
        retrieved: list[dict[str, Any]],
        *,
        query: str | None = None,
        queries: list[str] | None = None,
        retrieval_rounds: int = 0,
        reads: list[dict[str, Any]] | None = None,
        read_chunks_used: int = 0,
        list_documents_calls: int = 0,
        table_queries: list[dict[str, Any]] | None = None,
        preseeded: bool = False,
        **meta: Any,
    ) -> dict[str, Any]:
        return {
            "reply": reply,
            "citations": meta.pop("citations", []),
            "retrieved": retrieved,
            "query": query,  # latest search query executed (Portal trace compatibility)
            "queries": list(queries or []),  # all queries executed during this turn
            "retrieval_rounds": retrieval_rounds,
            "reads": list(reads or []),  # all bounded read_chunks calls executed during this turn
            "read_chunks_used": read_chunks_used,
            "list_documents_calls": list_documents_calls,
            "table_queries": list(table_queries or []),
            "preseeded": preseeded,
            **meta,
        }

    # ------------------------------------------------------------------ main
    async def aanswer(
        self,
        question: str,
        history: list[str] | None = None,
        *,
        config: RunnableConfig | None = None,
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        history = list(history or [])
        child_config = propagate_config(config)
        trace_handler = get_trace_handler(config)
        resolved_date = current_date().isoformat()

        def no_info(
            reason: str,
            retrieved_items: list[dict[str, Any]],
            *,
            pool: _EvidencePool | None = None,
            **extra: Any,
        ) -> dict[str, Any]:
            logger.info("UC-02 no-info (%s) ws=%s", reason, self.workspace_id)
            return self._result(
                NO_INFO_REPLY,
                retrieved_items,
                query=pool.last_query if pool is not None else None,
                queries=pool.queries if pool is not None else [],
                retrieval_rounds=pool.retrieval_rounds if pool is not None else 0,
                reads=[r.model_dump() for r in pool.reads] if pool is not None else [],
                read_chunks_used=pool.read_chunks_used if pool is not None else 0,
                list_documents_calls=pool.list_documents_calls if pool is not None else 0,
                table_queries=[t.model_dump() for t in pool.table_queries] if pool is not None else [],
                preseeded=pool.preseeded if pool is not None else False,
                no_info=True,
                reason=reason,
                latency_ms=round((time.perf_counter() - t0) * 1000),
                **extra,
            )

        if not (question or "").strip():
            return no_info("below_threshold", [])

        pool, retrieval_error = await self._agather_evidence(
            question,
            history,
            resolved_date,
            config=child_config,
            trace_callback=child_config if child_config is not None else trace_handler,
        )
        retrieved = [_chunk_to_eval_dict(h, clean) for h, clean in pool.all_hits]

        if retrieval_error is not None:
            return no_info("llm_error", retrieved, pool=pool, flagged=pool.flagged)
        if pool.submitted_unanswerable:
            return no_info(
                "llm_unanswerable",
                retrieved,
                pool=pool,
                flagged=pool.flagged,
                single_call_submit_used=True,
                attempts=pool.submit_attempts,
            )
        if pool.submitted_verification is not None:
            return self._result(
                pool.submitted_verification.answer,
                retrieved,
                query=pool.last_query,
                queries=pool.queries,
                retrieval_rounds=pool.retrieval_rounds,
                reads=[r.model_dump() for r in pool.reads],
                read_chunks_used=pool.read_chunks_used,
                list_documents_calls=pool.list_documents_calls,
                table_queries=[t.model_dump() for t in pool.table_queries],
                preseeded=pool.preseeded,
                single_call_submit_used=True,
                citations=pool.submitted_verification.citations,
                no_info=False,
                flagged=pool.flagged,
                attempts=pool.submit_attempts,
                latency_ms=round((time.perf_counter() - t0) * 1000),
            )
        if not pool.sources:
            if pool.retrieval_rounds == 0 and not pool.reads and not pool.table_queries and not pool.preseeded:
                return no_info("llm_unanswerable", retrieved, pool=pool, flagged=pool.flagged)
            if pool.saw_any_hit:
                return no_info("only_flagged_content", retrieved, pool=pool, flagged=pool.flagged)
            return no_info("below_threshold", retrieved, pool=pool, flagged=pool.flagged)

        problems = ""
        for attempt in range(1, self.max_attempts + 1):
            try:
                draft = await self._adraft_with_retry(
                    question,
                    history,
                    pool.sources,
                    problems,
                    resolved_date,
                    config=child_config,
                )
            except Exception as exc:  # do not fabricate an answer when the LLM fails
                logger.warning("UC-02 LLM failed: %s", exc, exc_info=True)
                return no_info("llm_error", retrieved, pool=pool, flagged=pool.flagged, attempts=attempt)
            if draft is None or not draft.answerable or not draft.answer.strip():
                return no_info("llm_unanswerable", retrieved, pool=pool, flagged=pool.flagged, attempts=attempt)
            verification = self.verifier.verify_draft(draft, pool.by_num, question=question, current_date=resolved_date)
            if verification.is_valid:
                return self._result(
                    verification.answer,
                    retrieved,
                    query=pool.last_query,
                    queries=pool.queries,
                    retrieval_rounds=pool.retrieval_rounds,
                    reads=[r.model_dump() for r in pool.reads],
                    read_chunks_used=pool.read_chunks_used,
                    list_documents_calls=pool.list_documents_calls,
                    table_queries=[t.model_dump() for t in pool.table_queries],
                    preseeded=pool.preseeded,
                    citations=verification.citations,
                    no_info=False,
                    flagged=pool.flagged,
                    attempts=attempt,
                    latency_ms=round((time.perf_counter() - t0) * 1000),
                )
            problems = "; ".join(verification.errors)
            logger.info("UC-02 draft rejected (attempt %d): %s", attempt, problems)
        return no_info(
            "validation_failed",
            retrieved,
            pool=pool,
            flagged=pool.flagged,
            attempts=self.max_attempts,
            problems=problems,
        )

    def answer(
        self,
        question: str,
        history: list[str] | None = None,
        *,
        config: RunnableConfig | None = None,
    ) -> dict[str, Any]:
        """Synchronous compatibility wrapper delegating to `aanswer`."""
        return run_coro_sync(self.aanswer(question, history, config=config))


def create(
    workspace_id: str,
    kb_namespace: str | None = None,
    llm: Any = None,
    *,
    coalesce: bool = True,
    max_chunks_per_doc: int = 3,
    document_store: DocumentStoreProtocol | None = None,
    catalog_provider: Callable[[str], list[DocumentCatalogEntry]] | None = None,
    table_query_service: TableQueryService | None = None,
) -> FaqAgent:
    """Factory following the UC02_AGENT / EVAL_UC02_AGENT contract."""
    resolved_store = document_store
    if resolved_store is None and catalog_provider is None:
        resolved_store = _default_document_store()
    return FaqAgent(
        workspace_id,
        kb_namespace,
        llm,
        document_store=resolved_store,
        catalog_provider=catalog_provider,
        table_query_service=table_query_service,
        coalesce=coalesce,
        max_chunks_per_doc=max_chunks_per_doc,
    )
