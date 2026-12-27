"""Knowledge base retriever supporting hybrid search and dense relevance gating."""

import asyncio
import logging
import math
import time
from collections.abc import Sequence
from typing import Any, Literal

import numpy as np
from pydantic import Field, ValidationError

from core.base_schema import BaseSchema
from core.config import load_agent_config
from observability.langfuse_client import langfuse_observation, update_langfuse_observation
from observability.middleware import get_trace_handler, supports_kwarg
from observability.pii_masker import mask_sensitive_data
from security import mask_for_log
from services.knowledge.document_store import validate_workspace_id
from services.knowledge.embedder import KnowledgeEmbedder
from services.knowledge.schemas import (
    ChunkReadResult,
    KnowledgeQueryResult,
    QueryStatus,
    RetrievedChunk,
)
from services.knowledge.vector_store import VectorStore, normalize_doc_ids

logger = logging.getLogger(__name__)

DEFAULT_PREFETCH_LIMIT: int = 50
DEFAULT_MAX_CHUNKS_PER_DOC: int = 2
DEFAULT_READ_CHUNKS_LIMIT: int = 10
READ_PIN_PAYLOAD_FIELDS: list[str] = [
    "doc_id",
    "content_sha256",
    "index_generation",
    "version",
    "indexed_at",
    "chunk_index",
]


class _ChunkPinMetadata(BaseSchema):
    """Lightweight metadata payload used to pin version identity before bounded reads."""

    doc_id: str
    content_sha256: str
    version: int = Field(ge=1)
    indexed_at: str
    chunk_index: int = Field(ge=0)
    index_generation: str | None = None


def _bounded_langfuse_docs(chunks: Sequence[RetrievedChunk]) -> list[dict[str, Any]]:
    """Return bounded document summaries (without raw chunk bodies) for Langfuse retrieval spans."""
    return [
        {
            "doc_id": chunk.chunk_metadata.doc_id,
            "title": mask_sensitive_data(chunk.chunk_metadata.title),
            "section": mask_sensitive_data(chunk.chunk_metadata.location or ""),
            "score": round(chunk.similarity, 4),
        }
        for chunk in chunks
    ]


def _emit_retrieval_trace(
    trace_callback: Any,
    *,
    query: str,
    chunks: Sequence[RetrievedChunk],
    latency_ms: float,
    status: str = "success",
    error: BaseException | str | None = None,
    operation: str = "retrieve",
    _emit_langfuse: bool = True,
) -> None:
    """Emit structured retrieval telemetry to Langfuse, HelpdeskTraceCallbackHandler,
    RunnableConfig, or a callable hook.
    """
    if _emit_langfuse:
        bounded_docs = _bounded_langfuse_docs(chunks)
        scores = [doc["score"] for doc in bounded_docs]
        lf_meta: dict[str, Any] = {
            "operation": operation,
            "documents_count": len(bounded_docs),
            "scores": scores,
            "latency_ms": round(latency_ms, 2),
            "status": status,
        }
        if error is not None:
            lf_meta["error"] = mask_sensitive_data(str(error))
        with langfuse_observation(
            f"kb.{operation}",
            as_type="retriever",
            input={"query": mask_sensitive_data(query)},
            metadata=lf_meta,
            trace_callback=trace_callback,
        ) as lf_obs:
            update_langfuse_observation(
                lf_obs,
                output={
                    "documents_count": len(bounded_docs),
                    "documents": bounded_docs,
                    "status": status,
                },
                metadata=lf_meta,
                level="ERROR" if status == "error" or error is not None else None,
                status_message=str(error) if error is not None else None,
            )

    if trace_callback is None:
        return
    docs = [
        {
            "doc_id": chunk.chunk_metadata.doc_id,
            "title": chunk.chunk_metadata.title,
            "source_url": "",
            "section": chunk.chunk_metadata.location,
            "chunk_text": chunk.chunk_metadata.page_content,
            "score": round(chunk.similarity, 4),
        }
        for chunk in chunks
    ]
    try:
        handler = get_trace_handler(trace_callback)
        if handler is not None:
            handler.record_retrieval(
                query=query,
                documents=docs,
                latency_ms=latency_ms,
                status=status,
                error=error,
            )
            return
        if callable(trace_callback):
            payload: dict[str, Any] = {
                "query": mask_sensitive_data(query),
                "documents_count": len(docs),
                "documents": mask_sensitive_data(docs),
                "latency_ms": round(latency_ms, 2),
                "status": status,
            }
            if error is not None:
                payload["error"] = mask_sensitive_data(str(error))
            trace_callback(payload)
    except Exception:  # trace hooks must never break retrieval calls
        logger.debug("Retrieval trace callback failed", exc_info=True)


def _chunk_version_identity(chunk: RetrievedChunk) -> tuple[str, str | None]:
    """Return the single-version identity key (content_sha256, index_generation) for a chunk.

    Args:
        chunk: Retrieved chunk carrying version metadata.

    Returns:
        Tuple of content hash and index generation identifying the chunk version.
    """
    meta = chunk.chunk_metadata
    return (meta.content_sha256, meta.index_generation)


def pin_single_version_per_doc(
    chunks: Sequence[RetrievedChunk],
) -> list[RetrievedChunk]:
    """Pin each doc_id to the version identity of its highest-ranked candidate.

    Preserves input rank order and drops chunks belonging to any other version
    identity (content_sha256, index_generation) of the same doc_id.

    Args:
        chunks: Candidate chunks ordered by retrieval rank.

    Returns:
        Chunks restricted to one version identity per document, in rank order.
    """
    pinned_version: dict[str, tuple[str, str | None]] = {}
    pinned: list[RetrievedChunk] = []

    for chunk in chunks:
        doc_id = chunk.chunk_metadata.doc_id
        version_id = _chunk_version_identity(chunk)
        if doc_id not in pinned_version:
            pinned_version[doc_id] = version_id
            pinned.append(chunk)
        elif pinned_version[doc_id] == version_id:
            pinned.append(chunk)

    return pinned


def coalesce_retrieved_chunks(
    chunks: Sequence[RetrievedChunk],
    max_chunks_per_doc: int = DEFAULT_MAX_CHUNKS_PER_DOC,
) -> list[RetrievedChunk]:
    """Coalesce chunks of the same document, capping at max_chunks_per_doc and dropping excess.

    Maintains document rank by first occurrence of any chunk from that document.
    Enforces single-version isolation per doc_id so chunks with mismatched
    (content_sha256, index_generation) are never merged into one RetrievedChunk.
    Chunks within each document are ordered by chunk_index, their text is merged
    with visible seam delimiters for RAG LLM comprehension, and coalesced_chunk_indices
    records every merged chunk index in seam order.

    Args:
        chunks: Gated candidate chunks ordered by retrieval rank.
        max_chunks_per_doc: Maximum number of chunks to keep per document (>= 1).

    Returns:
        List of coalesced RetrievedChunk instances (one per distinct document).
    """
    if not chunks:
        return []

    pinned_chunks = pin_single_version_per_doc(chunks)
    doc_chunks: dict[str, list[RetrievedChunk]] = {}
    doc_order: list[str] = []

    for chunk in pinned_chunks:
        doc_id = chunk.chunk_metadata.doc_id
        if doc_id not in doc_chunks:
            doc_chunks[doc_id] = []
            doc_order.append(doc_id)
        if len(doc_chunks[doc_id]) < max_chunks_per_doc:
            doc_chunks[doc_id].append(chunk)

    coalesced: list[RetrievedChunk] = []
    for doc_id in doc_order:
        group = doc_chunks[doc_id]
        if not group:
            continue

        sorted_group = sorted(
            group,
            key=lambda c: c.chunk_metadata.chunk_index if c.chunk_metadata.chunk_index is not None else 0,
        )

        seams: list[str] = []
        for ch in sorted_group:
            idx = ch.chunk_metadata.chunk_index
            score = ch.similarity
            loc = ch.chunk_metadata.location or ""
            content = ch.chunk_metadata.page_content
            header = f"=== CHUNK {idx} RELEVANCY SCORE {score:.2f} ==="
            if loc:
                seams.append(f"{header}\n{loc}\n\n{content}")
            else:
                seams.append(f"{header}\n{content}")

        merged_content = "\n\n".join(seams)

        best_similarity = max(c.similarity for c in group)
        best_fused_rank = min(c.fused_rank for c in group)
        primary_chunk = min(group, key=lambda c: c.fused_rank)

        merged_meta = primary_chunk.chunk_metadata.model_copy(
            update={
                "page_content": merged_content,
            }
        )
        coalesced_indices = [
            ch.chunk_metadata.chunk_index for ch in sorted_group if ch.chunk_metadata.chunk_index is not None
        ]

        coalesced.append(
            RetrievedChunk(
                similarity=best_similarity,
                fused_rank=best_fused_rank,
                coalesced_chunk_indices=coalesced_indices,
                chunk_metadata=merged_meta,
            )
        )

    return coalesced


def _extract_candidate_dense_vector(
    point: Any,
    expected_dim: int,
) -> np.ndarray | None:
    """Validate and extract the named dense vector coordinates as a 1D float64 NumPy array.

    Args:
        point: Qdrant scored point carrying the named "dense" vector.
        expected_dim: Query vector dimension the candidate must match.

    Returns:
        1D float64 NumPy array of dense coordinates, or None when the vector is missing,
        contains boolean/non-numeric/non-finite values, or is dimensionally incompatible.
    """
    point_id = getattr(point, "id", None)
    if not isinstance(point.vector, dict) or "dense" not in point.vector:
        logger.warning(
            "Skipping candidate point '%s': missing named dense vector in point.vector",
            point_id,
        )
        return None

    raw_dense = point.vector.get("dense")
    if raw_dense is None:
        logger.warning(
            "Skipping candidate point '%s': dense vector is None",
            point_id,
        )
        return None

    if not isinstance(raw_dense, list | tuple | np.ndarray):
        logger.warning(
            "Skipping candidate point '%s': dense vector has unsupported type %s",
            point_id,
            type(raw_dense),
        )
        return None

    if isinstance(raw_dense, np.ndarray):
        if raw_dense.ndim != 1 or raw_dense.shape[0] != expected_dim:
            got_dim = raw_dense.shape[0] if raw_dense.ndim == 1 else raw_dense.shape
            logger.warning(
                "Skipping candidate point '%s': dense vector dimension %s does not match query dimension %d",
                point_id,
                got_dim,
                expected_dim,
            )
            return None
        if raw_dense.dtype.kind == "b":
            logger.warning(
                "Skipping candidate point '%s': dense vector coordinates contain boolean values",
                point_id,
            )
            return None
        if raw_dense.dtype.kind == "O":
            elem_types = set(map(type, raw_dense))
            if any(
                t is bool or t is np.bool_ or not issubclass(t, int | float | np.integer | np.floating)
                for t in elem_types
            ):
                logger.warning(
                    "Skipping candidate point '%s': dense vector coordinates contain non-numeric values",
                    point_id,
                )
                return None
        elif raw_dense.dtype.kind not in ("i", "u", "f"):
            logger.warning(
                "Skipping candidate point '%s': dense vector coordinates contain non-numeric values",
                point_id,
            )
            return None
        arr = np.asarray(raw_dense, dtype=np.float64)
    else:
        if len(raw_dense) != expected_dim:
            logger.warning(
                "Skipping candidate point '%s': dense vector dimension %d does not match query dimension %d",
                point_id,
                len(raw_dense),
                expected_dim,
            )
            return None
        elem_types = set(map(type, raw_dense))
        if any(
            t is bool or t is np.bool_ or not issubclass(t, int | float | np.integer | np.floating) for t in elem_types
        ):
            logger.warning(
                "Skipping candidate point '%s': dense vector coordinates contain non-numeric values",
                point_id,
            )
            return None
        try:
            arr = np.asarray(raw_dense, dtype=np.float64)
        except (ValueError, TypeError):
            logger.warning(
                "Skipping candidate point '%s': dense vector coordinates contain non-numeric values",
                point_id,
            )
            return None
        if arr.ndim != 1 or arr.shape[0] != expected_dim:
            logger.warning(
                "Skipping candidate point '%s': dense vector dimension %s does not match query dimension %d",
                point_id,
                arr.shape,
                expected_dim,
            )
            return None

    if not bool(np.all(np.isfinite(arr))):
        logger.warning(
            "Skipping candidate point '%s': dense vector coordinates contain non-finite values",
            point_id,
        )
        return None

    return arr


def _extract_dense_point_score(point: Any) -> float | None:
    """Validate and clamp a Qdrant Cosine similarity score from a dense-query ScoredPoint.

    Args:
        point: Qdrant scored point returned by a Cosine dense search.

    Returns:
        Cosine similarity clamped to [-1.0, 1.0], or None if point.score is missing,
        boolean, non-numeric, or non-finite.
    """
    point_id = getattr(point, "id", None)
    raw_score = getattr(point, "score", None)
    if (
        raw_score is None
        or isinstance(raw_score, bool | np.bool_)
        or not isinstance(raw_score, int | float | np.integer | np.floating)
    ):
        logger.warning(
            "Skipping candidate point '%s': dense query score is missing or non-numeric (%r)",
            point_id,
            raw_score,
        )
        return None

    score = float(raw_score)
    if not math.isfinite(score):
        logger.warning(
            "Skipping candidate point '%s': dense query score is non-finite (%r)",
            point_id,
            raw_score,
        )
        return None

    return max(-1.0, min(1.0, score))


def _compute_cosine_similarity_precomputed(
    query_arr: np.ndarray,
    query_norm: float,
    candidate_arr: np.ndarray,
) -> float:
    """Compute cosine similarity against a precomputed query array and norm, clamped to [-1.0, 1.0]."""
    if query_norm == 0.0 or not math.isfinite(query_norm) or query_arr.shape != candidate_arr.shape:
        return 0.0
    candidate_norm = float(np.linalg.norm(candidate_arr))
    if candidate_norm == 0.0 or not math.isfinite(candidate_norm):
        return 0.0
    if np.array_equal(query_arr, candidate_arr):
        return 1.0
    if np.array_equal(query_arr, -candidate_arr):
        return -1.0
    val = float(np.dot(query_arr, candidate_arr) / (query_norm * candidate_norm))
    return float(np.clip(val, -1.0, 1.0))


def compute_cosine_similarity(vec_a: Sequence[float], vec_b: Sequence[float]) -> float:
    """Compute cosine similarity between two float vectors clamped to [-1.0, 1.0].

    Args:
        vec_a: First vector coordinates.
        vec_b: Second vector coordinates.

    Returns:
        Cosine similarity score in [-1.0, 1.0], or 0.0 if either vector has zero magnitude
        or dimensions do not match.
    """
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    # In exact arithmetic, cosine similarity is bounded in [-1.0, 1.0].
    # In IEEE 754 floating-point arithmetic, rounding in dot / (norm_a * norm_b)
    # for identical vectors can produce values slightly outside bounds (e.g. 1.0000000000000002)
    # or slightly below 1.0 (e.g. 0.9999999999999999).
    # We check array equality for exact identity and clamp to [-1.0, 1.0] to preserve mathematical invariants.
    a = np.asarray(vec_a, dtype=float)
    b = np.asarray(vec_b, dtype=float)
    norm_a = float(np.linalg.norm(a))
    norm_b = float(np.linalg.norm(b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    if np.array_equal(a, b):
        return 1.0
    if np.array_equal(a, -b):
        return -1.0
    val = float(np.dot(a, b) / (norm_a * norm_b))
    return float(np.clip(val, -1.0, 1.0))


class KnowledgeRetriever:
    """Retrieves ranked, relevance-gated document chunks using hybrid search."""

    def __init__(
        self,
        vector_store: VectorStore | None = None,
        embedder: KnowledgeEmbedder | None = None,
    ) -> None:
        """Initialize KnowledgeRetriever with vector store and embedder.

        Args:
            vector_store: VectorStore adapter instance (or default if None).
            embedder: KnowledgeEmbedder instance with EmbeddingSlotGate (or default if None).
        """
        self.vector_store = vector_store or VectorStore()
        self.embedder = embedder or KnowledgeEmbedder()

    def query(
        self,
        workspace_id: str,
        query_text: str,
        top_k: int = 5,
        relevance_threshold: float | None = None,
        prefetch_limit: int = DEFAULT_PREFETCH_LIMIT,
        method: Literal["hybrid", "dense", "sparse"] = "hybrid",
        task: str = "search",
        coalesce: bool = True,
        max_chunks_per_doc: int = DEFAULT_MAX_CHUNKS_PER_DOC,
        doc_ids: list[str] | None = None,
        trace_callback: Any = None,
    ) -> KnowledgeQueryResult:
        """Execute a knowledge query using hybrid, dense-only, or sparse-only search.

        Args:
            workspace_id: Tenant workspace identifier.
            query_text: Raw user question/query text.
            top_k: Maximum number of relevant chunks to return (>= 1).
            relevance_threshold: Minimum cosine similarity score in [0.0, 1.0].
                When method='sparse' and relevance_threshold=0.0, dense embedding
                and cosine gating are bypassed and similarity is reported as 0.0.
            prefetch_limit: Number of candidates to prefetch per branch (>= top_k).
            method: Retrieval method: 'hybrid' (dense+sparse RRF), 'dense', or 'sparse'.
            task: Task instruction prefix type identifier.
            coalesce: Whether to coalesce chunks of the same document to prevent overcrowding.
            max_chunks_per_doc: Max chunks to merge per document when coalescing (>= 1).

        Returns:
            KnowledgeQueryResult containing ranked RetrievedChunk instances or INSUFFICIENT_KNOWLEDGE.

        Raises:
            ValueError: If inputs fail validation constraints.
        """
        valid_ws = validate_workspace_id(workspace_id)
        if relevance_threshold is None:
            # Calibration of the runtime embedding model, overridable per workspace (BizCare §2.2.b).
            relevance_threshold = load_agent_config(valid_ws).kb_relevance_threshold

        if not isinstance(query_text, str) or not query_text.strip():
            raise ValueError("query_text must be a non-empty string.")
        if isinstance(top_k, bool) or not isinstance(top_k, int) or top_k < 1:
            raise ValueError(f"top_k must be an integer >= 1, got {top_k!r}")
        if (
            isinstance(relevance_threshold, bool)
            or not isinstance(relevance_threshold, int | float)
            or not (0.0 <= float(relevance_threshold) <= 1.0)
        ):
            raise ValueError(f"relevance_threshold must be between 0 and 1, got {relevance_threshold!r}")
        if isinstance(prefetch_limit, bool) or not isinstance(prefetch_limit, int) or prefetch_limit < top_k:
            raise ValueError(f"prefetch_limit ({prefetch_limit!r}) must be an integer >= top_k ({top_k})")
        if method not in ("hybrid", "dense", "sparse"):
            raise ValueError(f"Invalid query method '{method}', must be 'hybrid', 'dense', or 'sparse'.")
        if isinstance(max_chunks_per_doc, bool) or not isinstance(max_chunks_per_doc, int) or max_chunks_per_doc < 1:
            raise ValueError(f"max_chunks_per_doc must be an integer >= 1, got {max_chunks_per_doc!r}")

        normalized_doc_ids = normalize_doc_ids(doc_ids) if doc_ids is not None else None
        allowed_doc_ids = set(normalized_doc_ids) if normalized_doc_ids is not None else None
        if normalized_doc_ids is not None and not normalized_doc_ids:
            _emit_retrieval_trace(
                trace_callback,
                query=query_text,
                chunks=(),
                latency_ms=0.0,
                status="success",
            )
            return KnowledgeQueryResult(
                workspace_id=valid_ws,
                status=QueryStatus.INSUFFICIENT_KNOWLEDGE,
                relevance_threshold=relevance_threshold,
                chunks=[],
            )

        masked_query = mask_for_log(query_text)
        logger.debug(
            "Executing knowledge query for workspace '%s' (method='%s', masked_query='%s', "
            "top_k=%d, threshold=%.2f, doc_ids_count=%s)",
            valid_ws,
            method,
            masked_query,
            top_k,
            relevance_threshold,
            len(normalized_doc_ids) if normalized_doc_ids is not None else "all",
        )

        doc_id_kwargs: dict[str, list[str]] = {"doc_ids": normalized_doc_ids} if normalized_doc_ids is not None else {}

        t0 = time.perf_counter()
        with langfuse_observation(
            "kb.retrieve",
            as_type="retriever",
            input={
                "query": mask_sensitive_data(query_text),
                "workspace_id": valid_ws,
                "method": method,
                "top_k": top_k,
            },
            metadata={
                "workspace_id": valid_ws,
                "method": method,
                "top_k": top_k,
                "relevance_threshold": relevance_threshold,
            },
            trace_callback=trace_callback,
        ) as lf_obs:
            try:
                needs_dense_query = method in ("hybrid", "dense") or relevance_threshold > 0.0
                dense_query_vec: list[float] | None = None
                if needs_dense_query:
                    if trace_callback is not None and supports_kwarg(self.embedder.embed_query, "trace_callback"):
                        dense_query_vec = self.embedder.embed_query(
                            query_text, task=task, trace_callback=trace_callback
                        )
                    else:
                        dense_query_vec = self.embedder.embed_query(query_text, task=task)

                if method == "dense":
                    # dense_query_vec cannot be None when method == "dense" (needs_dense_query is True).
                    # Assert is used to narrow typing inference for static type checkers.
                    assert dense_query_vec is not None
                    candidates = self.vector_store.dense_query(
                        workspace_id=valid_ws,
                        dense_vector=dense_query_vec,
                        limit=prefetch_limit,
                        with_vectors=False,
                        **doc_id_kwargs,
                    )
                elif method == "sparse":
                    if trace_callback is not None and supports_kwarg(
                        self.embedder.embed_sparse_query, "trace_callback"
                    ):
                        sparse_query_vec = self.embedder.embed_sparse_query(query_text, trace_callback=trace_callback)
                    else:
                        sparse_query_vec = self.embedder.embed_sparse_query(query_text)
                    candidates = self.vector_store.sparse_query(
                        workspace_id=valid_ws,
                        sparse_vector=sparse_query_vec,
                        limit=prefetch_limit,
                        with_vectors=["dense"] if relevance_threshold > 0.0 else False,
                        **doc_id_kwargs,
                    )
                else:  # hybrid
                    # dense_query_vec cannot be None when method == "hybrid" (needs_dense_query is True).
                    # Assert is used to narrow typing inference for static type checkers.
                    assert dense_query_vec is not None
                    if trace_callback is not None and supports_kwarg(
                        self.embedder.embed_sparse_query, "trace_callback"
                    ):
                        sparse_query_vec = self.embedder.embed_sparse_query(query_text, trace_callback=trace_callback)
                    else:
                        sparse_query_vec = self.embedder.embed_sparse_query(query_text)
                    candidates = self.vector_store.hybrid_query(
                        workspace_id=valid_ws,
                        dense_vector=dense_query_vec,
                        sparse_vector=sparse_query_vec,
                        prefetch_limit=prefetch_limit,
                        **doc_id_kwargs,
                    )
            except Exception as exc:
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                update_langfuse_observation(
                    lf_obs,
                    output={"documents_count": 0, "status": "error"},
                    metadata={
                        "workspace_id": valid_ws,
                        "method": method,
                        "documents_count": 0,
                        "scores": [],
                        "latency_ms": round(elapsed_ms, 2),
                        "status": "error",
                        "error": mask_sensitive_data(str(exc)),
                    },
                    level="ERROR",
                    status_message=str(exc),
                )
                _emit_retrieval_trace(
                    trace_callback,
                    query=query_text,
                    chunks=(),
                    latency_ms=elapsed_ms,
                    status="error",
                    error=exc,
                    _emit_langfuse=False,
                )
                logger.error(
                    "Knowledge query failed for workspace '%s' (method='%s')",
                    valid_ws,
                    method,
                    exc_info=True,
                )
                raise

            query_arr: np.ndarray | None = None
            query_norm = 0.0
            query_dim = 0
            if method != "dense" and dense_query_vec is not None:
                query_arr = np.asarray(dense_query_vec, dtype=np.float64)
                query_norm = float(np.linalg.norm(query_arr))
                query_dim = len(dense_query_vec)

            kept_chunks: list[RetrievedChunk] = []
            for fused_rank, point in enumerate(candidates):
                if method == "dense":
                    dense_score = _extract_dense_point_score(point)
                    if dense_score is None:
                        continue
                    similarity = dense_score
                    if similarity < relevance_threshold:
                        continue
                elif query_arr is None:
                    # Pure CPU sparse mode (method="sparse", relevance_threshold=0.0):
                    # bypass dense cosine gating and keep similarity bounded at 0.0.
                    similarity = 0.0
                else:
                    candidate_dense = _extract_candidate_dense_vector(point, query_dim)
                    if candidate_dense is None:
                        continue
                    similarity = _compute_cosine_similarity_precomputed(query_arr, query_norm, candidate_dense)
                    if similarity < relevance_threshold:
                        continue

                try:
                    chunk = RetrievedChunk.from_scored_point(
                        point=point,
                        similarity=similarity,
                        fused_rank=fused_rank,
                    )
                except (ValueError, ValidationError) as exc:
                    logger.warning(
                        "Skipping candidate point '%s': payload deserialization failed: %s",
                        getattr(point, "id", None),
                        exc,
                    )
                    continue

                if allowed_doc_ids is not None and chunk.chunk_metadata.doc_id not in allowed_doc_ids:
                    continue

                kept_chunks.append(chunk)

            if coalesce:
                coalesced = coalesce_retrieved_chunks(kept_chunks, max_chunks_per_doc=max_chunks_per_doc)
                final_chunks = coalesced[:top_k]
            else:
                final_chunks = pin_single_version_per_doc(kept_chunks)[:top_k]

            status = QueryStatus.RETRIEVED if final_chunks else QueryStatus.INSUFFICIENT_KNOWLEDGE
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            bounded_docs = _bounded_langfuse_docs(final_chunks)
            update_langfuse_observation(
                lf_obs,
                output={
                    "documents_count": len(bounded_docs),
                    "documents": bounded_docs,
                    "status": status.value,
                },
                metadata={
                    "workspace_id": valid_ws,
                    "method": method,
                    "documents_count": len(bounded_docs),
                    "scores": [doc["score"] for doc in bounded_docs],
                    "latency_ms": round(elapsed_ms, 2),
                    "status": "success",
                    "query_status": status.value,
                },
            )
            _emit_retrieval_trace(
                trace_callback,
                query=query_text,
                chunks=final_chunks,
                latency_ms=elapsed_ms,
                status="success",
                _emit_langfuse=False,
            )
        logger.debug(
            "Completed knowledge query for workspace '%s' (status=%s, candidates=%d, returned=%d, elapsed_ms=%.1f)",
            valid_ws,
            status.value,
            len(candidates),
            len(final_chunks),
            elapsed_ms,
        )

        return KnowledgeQueryResult(
            workspace_id=valid_ws,
            status=status,
            relevance_threshold=relevance_threshold,
            chunks=final_chunks,
        )

    async def aquery(
        self,
        workspace_id: str,
        query_text: str,
        top_k: int = 5,
        relevance_threshold: float | None = None,
        prefetch_limit: int = DEFAULT_PREFETCH_LIMIT,
        method: Literal["hybrid", "dense", "sparse"] = "hybrid",
        task: str = "search",
        coalesce: bool = True,
        max_chunks_per_doc: int = DEFAULT_MAX_CHUNKS_PER_DOC,
        doc_ids: list[str] | None = None,
        trace_callback: Any = None,
    ) -> KnowledgeQueryResult:
        """Async non-blocking knowledge query offloading Qdrant and embedder I/O via asyncio.to_thread."""
        return await asyncio.to_thread(
            self.query,
            workspace_id=workspace_id,
            query_text=query_text,
            top_k=top_k,
            relevance_threshold=relevance_threshold,
            prefetch_limit=prefetch_limit,
            method=method,
            task=task,
            coalesce=coalesce,
            max_chunks_per_doc=max_chunks_per_doc,
            doc_ids=doc_ids,
            trace_callback=trace_callback,
        )

    async def aread_chunks(
        self,
        workspace_id: str,
        doc_id: str,
        start_chunk: int = 0,
        limit: int = DEFAULT_READ_CHUNKS_LIMIT,
        trace_callback: Any = None,
    ) -> ChunkReadResult:
        """Async non-blocking ordered chunk read offloading Qdrant I/O via asyncio.to_thread."""
        return await asyncio.to_thread(
            self.read_chunks,
            workspace_id=workspace_id,
            doc_id=doc_id,
            start_chunk=start_chunk,
            limit=limit,
            trace_callback=trace_callback,
        )

    def read_chunks(
        self,
        workspace_id: str,
        doc_id: str,
        start_chunk: int = 0,
        limit: int = DEFAULT_READ_CHUNKS_LIMIT,
        trace_callback: Any = None,
    ) -> ChunkReadResult:
        """Read ordered, version-pinned chunks for a single document without dense thresholding.

        Enforces tenant workspace isolation and pins to the latest active document
        version identity (content_sha256, index_generation) before ordering by
        chunk_index and slicing the requested window.

        Args:
            workspace_id: Tenant workspace identifier.
            doc_id: Target document identifier inside the workspace.
            start_chunk: Zero-based offset into the ordered version-pinned chunks.
            limit: Maximum number of chunks to return (non-positive returns empty).
            trace_callback: Optional trace handler, RunnableConfig, or callable hook.

        Returns:
            ChunkReadResult containing ordered chunks and total_chunks for pagination.

        Raises:
            ValueError: If workspace_id fails validation.
        """
        valid_ws = validate_workspace_id(workspace_id)
        cleaned_doc_id = doc_id.strip()
        safe_start = max(0, start_chunk)
        if not cleaned_doc_id or start_chunk < 0 or limit <= 0:
            return ChunkReadResult(
                workspace_id=valid_ws,
                doc_id=cleaned_doc_id,
                start_chunk=safe_start,
                limit=limit,
                total_chunks=0,
                chunks=[],
            )

        t0 = time.perf_counter()
        end_chunk = safe_start + limit
        trace_query = f"read_chunks:{cleaned_doc_id}[{safe_start}:{end_chunk}]"
        logger.debug(
            "Reading chunks for workspace '%s' (doc_id='%s', start_chunk=%d, limit=%d)",
            valid_ws,
            cleaned_doc_id,
            safe_start,
            limit,
        )
        with langfuse_observation(
            "kb.read_chunks",
            as_type="retriever",
            input={
                "query": mask_sensitive_data(trace_query),
                "workspace_id": valid_ws,
                "doc_id": cleaned_doc_id,
                "start_chunk": safe_start,
                "limit": limit,
            },
            metadata={
                "workspace_id": valid_ws,
                "doc_id": cleaned_doc_id,
                "start_chunk": safe_start,
                "limit": limit,
            },
            trace_callback=trace_callback,
        ) as lf_obs:
            try:
                page_chunks, total_chunks, doc_exists = self._execute_bounded_read_chunks(
                    valid_ws=valid_ws,
                    cleaned_doc_id=cleaned_doc_id,
                    safe_start=safe_start,
                    end_chunk=end_chunk,
                )
            except Exception as exc:
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                update_langfuse_observation(
                    lf_obs,
                    output={"documents_count": 0, "status": "error"},
                    metadata={
                        "workspace_id": valid_ws,
                        "doc_id": cleaned_doc_id,
                        "documents_count": 0,
                        "scores": [],
                        "latency_ms": round(elapsed_ms, 2),
                        "status": "error",
                        "error": mask_sensitive_data(str(exc)),
                    },
                    level="ERROR",
                    status_message=str(exc),
                )
                _emit_retrieval_trace(
                    trace_callback,
                    query=trace_query,
                    chunks=(),
                    latency_ms=elapsed_ms,
                    status="error",
                    error=exc,
                    operation="read_chunks",
                    _emit_langfuse=False,
                )
                logger.error(
                    "read_chunks failed for workspace '%s' (doc_id='%s')",
                    valid_ws,
                    cleaned_doc_id,
                    exc_info=True,
                )
                raise

            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            bounded_docs = _bounded_langfuse_docs(page_chunks)
            lf_metadata: dict[str, Any] = {
                "workspace_id": valid_ws,
                "doc_id": cleaned_doc_id,
                "documents_count": len(bounded_docs),
                "scores": [doc["score"] for doc in bounded_docs],
                "latency_ms": round(elapsed_ms, 2),
                "status": "success",
            }
            if doc_exists:
                lf_metadata["total_chunks"] = total_chunks
            update_langfuse_observation(
                lf_obs,
                output={
                    "documents_count": len(bounded_docs),
                    "documents": bounded_docs,
                    "status": "success",
                },
                metadata=lf_metadata,
            )
            _emit_retrieval_trace(
                trace_callback,
                query=trace_query,
                chunks=page_chunks,
                latency_ms=elapsed_ms,
                status="success",
                operation="read_chunks",
                _emit_langfuse=False,
            )
        if doc_exists:
            logger.debug(
                "Completed read_chunks for workspace '%s' (doc_id='%s', total_chunks=%d, returned=%d, elapsed_ms=%.1f)",
                valid_ws,
                cleaned_doc_id,
                total_chunks,
                len(page_chunks),
                elapsed_ms,
            )
        return ChunkReadResult(
            workspace_id=valid_ws,
            doc_id=cleaned_doc_id,
            start_chunk=safe_start,
            limit=limit,
            total_chunks=total_chunks,
            chunks=page_chunks,
        )

    @staticmethod
    def _extract_pin_entries(records: Sequence[Any], cleaned_doc_id: str) -> list[_ChunkPinMetadata]:
        """Validate lightweight pin metadata payloads for a single document."""
        pin_entries: list[_ChunkPinMetadata] = []
        for record in records:
            raw_payload = record.payload
            if not raw_payload:
                logger.warning(
                    "Skipping record '%s' during read_chunks: missing payload",
                    record.id,
                )
                continue
            subset = {key: raw_payload[key] for key in READ_PIN_PAYLOAD_FIELDS if key in raw_payload}
            try:
                pin_meta = _ChunkPinMetadata.model_validate(subset)
            except ValidationError as exc:
                logger.warning(
                    "Skipping record '%s' during read_chunks: metadata deserialization failed: %s",
                    record.id,
                    exc,
                )
                continue
            if pin_meta.doc_id != cleaned_doc_id:
                continue
            pin_entries.append(pin_meta)
        return pin_entries

    @staticmethod
    def _select_pinned_identity(pin_entries: Sequence[_ChunkPinMetadata]) -> tuple[str, str | None]:
        """Select active (content_sha256, index_generation) using the cutover tie-breaker.

        Orders newest indexed_at first (primary) so rollback cutovers (v2 -> v1 where
        v1 carries a newer indexed_at) select the active rolled-back version; breaks
        ties by version descending (secondary) and chunk_index ascending (tertiary).
        """
        ordered = list(pin_entries)
        ordered.sort(key=lambda m: m.chunk_index)
        ordered.sort(key=lambda m: m.version, reverse=True)
        ordered.sort(key=lambda m: m.indexed_at, reverse=True)
        return (ordered[0].content_sha256, ordered[0].index_generation)

    @staticmethod
    def _deserialize_chunks(records: Sequence[Any], cleaned_doc_id: str) -> list[RetrievedChunk]:
        """Deserialize Qdrant records into RetrievedChunk objects for one document."""
        chunks: list[RetrievedChunk] = []
        for record in records:
            try:
                chunk = RetrievedChunk.from_record(
                    record=record,
                    similarity=0.0,
                    fused_rank=0,
                )
            except (ValueError, ValidationError) as exc:
                logger.warning(
                    "Skipping record '%s' during read_chunks: payload deserialization failed: %s",
                    record.id,
                    exc,
                )
                continue
            if chunk.chunk_metadata.doc_id != cleaned_doc_id:
                continue
            chunks.append(chunk)
        return chunks

    @staticmethod
    def _filter_and_rank_slice(
        chunks: Sequence[RetrievedChunk],
        pinned_identity: tuple[str, str | None],
        safe_start: int,
        end_chunk: int,
    ) -> list[RetrievedChunk]:
        """Filter chunks to the pinned identity and requested range, sorted by chunk_index."""
        sliced = [
            chunk
            for chunk in chunks
            if _chunk_version_identity(chunk) == pinned_identity
            and safe_start <= chunk.chunk_metadata.chunk_index < end_chunk
        ]
        sliced.sort(key=lambda c: c.chunk_metadata.chunk_index)
        return [chunk.model_copy(update={"fused_rank": idx}) for idx, chunk in enumerate(sliced)]

    def _count_active_points(
        self,
        workspace_id: str,
        doc_id: str,
        content_sha256: str | None = None,
        index_generation: str | None = None,
    ) -> int | None:
        """Return exact active point count from Qdrant, or None if a test mock returns non-int."""
        raw_count = self.vector_store.count_points(
            workspace_id,
            doc_id=doc_id,
            content_sha256=content_sha256,
            index_generation=index_generation,
        )
        if isinstance(raw_count, int) and not isinstance(raw_count, bool):
            return raw_count
        return None

    def _legacy_unbounded_read_chunks(
        self,
        valid_ws: str,
        cleaned_doc_id: str,
        safe_start: int,
        end_chunk: int,
    ) -> tuple[list[RetrievedChunk], int, bool]:
        """Fallback for sparse legacy documents that lack chunk_index == 0."""
        meta_records = self.vector_store.scroll_document_chunks(
            workspace_id=valid_ws,
            doc_id=cleaned_doc_id,
            with_payload=READ_PIN_PAYLOAD_FIELDS,
        )
        pin_entries = self._extract_pin_entries(meta_records, cleaned_doc_id)
        if not pin_entries:
            return [], 0, False

        pinned_identity = self._select_pinned_identity(pin_entries)
        pinned_sha, pinned_gen = pinned_identity
        pinned_meta = [m for m in pin_entries if (m.content_sha256, m.index_generation) == pinned_identity]
        total_chunks = len(pinned_meta)
        if not any(safe_start <= m.chunk_index < end_chunk for m in pinned_meta):
            return [], total_chunks, True

        slice_records = self.vector_store.scroll_document_chunks(
            workspace_id=valid_ws,
            doc_id=cleaned_doc_id,
            start_chunk=safe_start,
            end_chunk=end_chunk,
            content_sha256=pinned_sha,
            index_generation=pinned_gen,
            with_payload=True,
        )
        chunks = self._deserialize_chunks(slice_records, cleaned_doc_id)
        return self._filter_and_rank_slice(chunks, pinned_identity, safe_start, end_chunk), total_chunks, True

    def _execute_bounded_read_chunks(
        self,
        *,
        valid_ws: str,
        cleaned_doc_id: str,
        safe_start: int,
        end_chunk: int,
    ) -> tuple[list[RetrievedChunk], int, bool]:
        """Execute bounded O(1) version pinning, exact count, and indexed slice scroll."""
        if safe_start == 0:
            # Combined pin + slice fetch in a single bounded scroll when starting at chunk 0.
            initial_records = self.vector_store.scroll_document_chunks(
                workspace_id=valid_ws,
                doc_id=cleaned_doc_id,
                start_chunk=0,
                end_chunk=end_chunk,
                with_payload=True,
            )
            candidate_chunks = self._deserialize_chunks(initial_records, cleaned_doc_id)
            if not candidate_chunks:
                doc_count = self._count_active_points(valid_ws, cleaned_doc_id)
                if doc_count is not None and doc_count > 0:
                    return self._legacy_unbounded_read_chunks(valid_ws, cleaned_doc_id, safe_start, end_chunk)
                return [], 0, False

            pin_entries = [
                _ChunkPinMetadata(
                    doc_id=c.chunk_metadata.doc_id,
                    content_sha256=c.chunk_metadata.content_sha256,
                    version=c.chunk_metadata.version,
                    indexed_at=c.chunk_metadata.indexed_at,
                    chunk_index=c.chunk_metadata.chunk_index,
                    index_generation=c.chunk_metadata.index_generation,
                )
                for c in candidate_chunks
            ]
            pinned_identity = self._select_pinned_identity(pin_entries)
            pinned_sha, pinned_gen = pinned_identity
            page_chunks = self._filter_and_rank_slice(candidate_chunks, pinned_identity, safe_start, end_chunk)
            exact_count = self._count_active_points(
                valid_ws,
                cleaned_doc_id,
                content_sha256=pinned_sha,
                index_generation=pinned_gen,
            )
            if exact_count is not None:
                total_chunks = exact_count
            else:
                total_chunks = sum(1 for c in candidate_chunks if _chunk_version_identity(c) == pinned_identity)
            return page_chunks, total_chunks, True

        # Phase 1: O(1) version-pinning probe on chunk_index == 0.
        probe_records = self.vector_store.scroll_document_chunks(
            workspace_id=valid_ws,
            doc_id=cleaned_doc_id,
            start_chunk=0,
            end_chunk=1,
            with_payload=READ_PIN_PAYLOAD_FIELDS,
        )
        pin_entries = self._extract_pin_entries(probe_records, cleaned_doc_id)
        if not pin_entries:
            doc_count = self._count_active_points(valid_ws, cleaned_doc_id)
            if doc_count is not None and doc_count > 0:
                return self._legacy_unbounded_read_chunks(valid_ws, cleaned_doc_id, safe_start, end_chunk)
            return [], 0, False

        pinned_identity = self._select_pinned_identity(pin_entries)
        pinned_sha, pinned_gen = pinned_identity
        exact_count = self._count_active_points(
            valid_ws,
            cleaned_doc_id,
            content_sha256=pinned_sha,
            index_generation=pinned_gen,
        )
        if exact_count is not None:
            total_chunks = exact_count
        else:
            total_chunks = sum(1 for m in pin_entries if (m.content_sha256, m.index_generation) == pinned_identity)

        if safe_start >= total_chunks:
            return [], total_chunks, True

        # Phase 2: fetch full payloads only for the requested bounded slice.
        slice_records = self.vector_store.scroll_document_chunks(
            workspace_id=valid_ws,
            doc_id=cleaned_doc_id,
            start_chunk=safe_start,
            end_chunk=end_chunk,
            content_sha256=pinned_sha,
            index_generation=pinned_gen,
            with_payload=True,
        )
        chunks = self._deserialize_chunks(slice_records, cleaned_doc_id)
        return self._filter_and_rank_slice(chunks, pinned_identity, safe_start, end_chunk), total_chunks, True
