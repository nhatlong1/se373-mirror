"""Knowledge base retriever supporting hybrid search and dense relevance gating."""

import logging
import time
from collections.abc import Sequence
from typing import Any, Literal

import numpy as np
from pydantic import ValidationError

from core.config import load_agent_config
from observability.middleware import get_trace_handler, supports_kwarg
from observability.pii_masker import mask_sensitive_data
from security import mask_for_log
from services.knowledge.document_store import validate_workspace_id
from services.knowledge.embedder import KnowledgeEmbedder
from services.knowledge.schemas import (
    KnowledgeQueryResult,
    QueryStatus,
    RetrievedChunk,
)
from services.knowledge.vector_store import VectorStore

logger = logging.getLogger(__name__)

DEFAULT_PREFETCH_LIMIT: int = 50
DEFAULT_MAX_CHUNKS_PER_DOC: int = 2


def _emit_retrieval_trace(
    trace_callback: Any,
    *,
    query: str,
    chunks: Sequence[RetrievedChunk],
    latency_ms: float,
    status: str = "success",
    error: BaseException | str | None = None,
) -> None:
    """Emit structured retrieval telemetry to a HelpdeskTraceCallbackHandler, RunnableConfig, or callable hook."""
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
    except Exception:  # noqa: BLE001 - trace hooks must never break retrieval calls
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
) -> list[float] | None:
    """Validate and extract the named dense vector coordinates from a Qdrant ScoredPoint.

    Args:
        point: Qdrant scored point carrying the named "dense" vector.
        expected_dim: Query vector dimension the candidate must match.

    Returns:
        Dense coordinates as floats, or None when the vector is missing,
        non-numeric, or dimensionally incompatible.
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

    if not isinstance(raw_dense, (list, tuple, np.ndarray)):
        logger.warning(
            "Skipping candidate point '%s': dense vector has unsupported type %s",
            point_id,
            type(raw_dense),
        )
        return None

    if len(raw_dense) != expected_dim:
        logger.warning(
            "Skipping candidate point '%s': dense vector dimension %d does not match query dimension %d",
            point_id,
            len(raw_dense),
            expected_dim,
        )
        return None

    try:
        candidate_dense: list[float] = []
        for coord in raw_dense:
            if isinstance(coord, (int, float, np.number)):
                candidate_dense.append(float(coord))
            else:
                raise TypeError("dense coordinate must be numeric")
        return candidate_dense
    except (ValueError, TypeError):
        logger.warning(
            "Skipping candidate point '%s': dense vector coordinates contain non-numeric values",
            point_id,
        )
        return None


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
            or not isinstance(relevance_threshold, (int, float))
            or not (0.0 <= float(relevance_threshold) <= 1.0)
        ):
            raise ValueError(f"relevance_threshold must be between 0 and 1, got {relevance_threshold!r}")
        if isinstance(prefetch_limit, bool) or not isinstance(prefetch_limit, int) or prefetch_limit < top_k:
            raise ValueError(f"prefetch_limit ({prefetch_limit!r}) must be an integer >= top_k ({top_k})")
        if method not in ("hybrid", "dense", "sparse"):
            raise ValueError(f"Invalid query method '{method}', must be 'hybrid', 'dense', or 'sparse'.")
        if isinstance(max_chunks_per_doc, bool) or not isinstance(max_chunks_per_doc, int) or max_chunks_per_doc < 1:
            raise ValueError(f"max_chunks_per_doc must be an integer >= 1, got {max_chunks_per_doc!r}")

        masked_query = mask_for_log(query_text)
        logger.debug(
            "Executing knowledge query for workspace '%s' (method='%s', masked_query='%s', top_k=%d, threshold=%.2f)",
            valid_ws,
            method,
            masked_query,
            top_k,
            relevance_threshold,
        )

        t0 = time.perf_counter()
        try:
            needs_dense_query = method in ("hybrid", "dense") or relevance_threshold > 0.0
            dense_query_vec: list[float] | None = None
            if needs_dense_query:
                if trace_callback is not None and supports_kwarg(self.embedder.embed_query, "trace_callback"):
                    dense_query_vec = self.embedder.embed_query(query_text, task=task, trace_callback=trace_callback)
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
                )
            elif method == "sparse":
                sparse_query_vec = self.embedder.embed_sparse_query(query_text)
                candidates = self.vector_store.sparse_query(
                    workspace_id=valid_ws,
                    sparse_vector=sparse_query_vec,
                    limit=prefetch_limit,
                )
            else:  # hybrid
                # dense_query_vec cannot be None when method == "hybrid" (needs_dense_query is True).
                # Assert is used to narrow typing inference for static type checkers.
                assert dense_query_vec is not None
                sparse_query_vec = self.embedder.embed_sparse_query(query_text)
                candidates = self.vector_store.hybrid_query(
                    workspace_id=valid_ws,
                    dense_vector=dense_query_vec,
                    sparse_vector=sparse_query_vec,
                    prefetch_limit=prefetch_limit,
                )
        except Exception as exc:
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            _emit_retrieval_trace(
                trace_callback,
                query=query_text,
                chunks=(),
                latency_ms=elapsed_ms,
                status="error",
                error=exc,
            )
            logger.error(
                "Knowledge query failed for workspace '%s' (method='%s')",
                valid_ws,
                method,
                exc_info=True,
            )
            raise

        kept_chunks: list[RetrievedChunk] = []
        for fused_rank, point in enumerate(candidates):
            if dense_query_vec is None:
                # Pure CPU sparse mode (method="sparse", relevance_threshold=0.0):
                # bypass dense cosine gating and keep similarity bounded at 0.0.
                similarity = 0.0
            else:
                candidate_dense = _extract_candidate_dense_vector(point, len(dense_query_vec))
                if candidate_dense is None:
                    continue
                similarity = compute_cosine_similarity(dense_query_vec, candidate_dense)
                if similarity < relevance_threshold:
                    continue

            try:
                chunk = RetrievedChunk.from_scored_point(
                    point=point,
                    similarity=similarity,
                    fused_rank=fused_rank,
                )
                kept_chunks.append(chunk)
            except (ValueError, ValidationError) as exc:
                logger.warning(
                    "Skipping candidate point '%s': payload deserialization failed: %s",
                    getattr(point, "id", None),
                    exc,
                )
                continue

        if coalesce:
            coalesced = coalesce_retrieved_chunks(kept_chunks, max_chunks_per_doc=max_chunks_per_doc)
            final_chunks = coalesced[:top_k]
        else:
            final_chunks = pin_single_version_per_doc(kept_chunks)[:top_k]

        status = QueryStatus.RETRIEVED if final_chunks else QueryStatus.INSUFFICIENT_KNOWLEDGE
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        _emit_retrieval_trace(
            trace_callback,
            query=query_text,
            chunks=final_chunks,
            latency_ms=elapsed_ms,
            status="success",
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
