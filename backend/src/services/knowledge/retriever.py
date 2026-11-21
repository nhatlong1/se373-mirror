"""Knowledge base retriever supporting hybrid search and dense relevance gating."""

import logging
from collections.abc import Sequence
from typing import Literal

import numpy as np
from pydantic import ValidationError

from core.config import DEFAULT_KB_RELEVANCE_THRESHOLD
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

# Default only; the threshold the agent uses comes from the workspace config (BizCare §2.2.b).
DEFAULT_RELEVANCE_THRESHOLD: float = DEFAULT_KB_RELEVANCE_THRESHOLD
DEFAULT_PREFETCH_LIMIT: int = 50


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
        relevance_threshold: float = DEFAULT_RELEVANCE_THRESHOLD,
        prefetch_limit: int = DEFAULT_PREFETCH_LIMIT,
        method: Literal["hybrid", "dense", "sparse"] = "hybrid",
        task: str = "search",
    ) -> KnowledgeQueryResult:
        """Execute a knowledge query using hybrid, dense-only, or sparse-only search.

        Args:
            workspace_id: Tenant workspace identifier.
            query_text: Raw user question/query text.
            top_k: Maximum number of relevant chunks to return (>= 1).
            relevance_threshold: Minimum cosine similarity score in [0.0, 1.0].
            prefetch_limit: Number of candidates to prefetch per branch (>= top_k).
            method: Retrieval method: 'hybrid' (dense+sparse RRF), 'dense', or 'sparse'.

        Returns:
            KnowledgeQueryResult containing ranked RetrievedChunk instances or INSUFFICIENT_KNOWLEDGE.

        Raises:
            ValueError: If inputs fail validation constraints.
        """
        valid_ws = validate_workspace_id(workspace_id)

        if not isinstance(query_text, str) or not query_text.strip():
            raise ValueError("query_text must be a non-empty string.")
        if isinstance(top_k, bool) or not isinstance(top_k, int) or top_k < 1:
            raise ValueError(f"top_k must be an integer >= 1, got {top_k!r}")
        if (
            isinstance(relevance_threshold, bool)
            or not isinstance(relevance_threshold, (int, float))
            or not (0.0 <= float(relevance_threshold) <= 1.0)
        ):
            raise ValueError(
                f"relevance_threshold must be between 0 and 1, got {relevance_threshold!r}"
            )
        if (
            isinstance(prefetch_limit, bool)
            or not isinstance(prefetch_limit, int)
            or prefetch_limit < top_k
        ):
            raise ValueError(
                f"prefetch_limit ({prefetch_limit!r}) must be an integer >= top_k ({top_k})"
            )
        if method not in ("hybrid", "dense", "sparse"):
            raise ValueError(
                f"Invalid query method '{method}', must be 'hybrid', 'dense', or 'sparse'."
            )

        masked_query = mask_for_log(query_text)
        logger.info(
            "Executing knowledge query for workspace '%s' (method='%s', masked_query='%s', top_k=%d, threshold=%.2f)",
            valid_ws,
            method,
            masked_query,
            top_k,
            relevance_threshold,
        )

        dense_query_vec: list[float] | None = None
        if method in ("hybrid", "dense") or relevance_threshold > 0.0:
            dense_query_vec = self.embedder.embed_query(query_text, task=task)
            if method == "dense":
                candidates = self.vector_store.dense_query(
                    workspace_id=valid_ws,
                    dense_vector=dense_query_vec,
                    limit=prefetch_limit,
                )
            else:  # hybrid
                sparse_query_vec = self.embedder.embed_sparse_query(query_text)
                candidates = self.vector_store.hybrid_query(
                    workspace_id=valid_ws,
                    dense_vector=dense_query_vec,
                    sparse_vector=sparse_query_vec,
                    prefetch_limit=prefetch_limit,
                )
        else:  # sparse
            sparse_query_vec = self.embedder.embed_sparse_query(query_text)
            candidates = self.vector_store.sparse_query(
                workspace_id=valid_ws,
                sparse_vector=sparse_query_vec,
                limit=prefetch_limit,
            )

        kept_chunks: list[RetrievedChunk] = []
        for fused_rank, point in enumerate(candidates):
            if not isinstance(point.vector, dict) or "dense" not in point.vector:
                logger.warning(
                    "Skipping candidate point '%s': missing named dense vector in point.vector",
                    getattr(point, "id", None),
                )
                continue

            raw_dense = point.vector.get("dense")
            if raw_dense is None:
                logger.warning(
                    "Skipping candidate point '%s': dense vector is None",
                    getattr(point, "id", None),
                )
                continue
            assert dense_query_vec is not None  # for ty typechecker narrowing
            if not isinstance(raw_dense, (list, tuple, np.ndarray)):
                logger.warning(
                    "Skipping candidate point '%s': dense vector has unsupported type %s",
                    getattr(point, "id", None),
                    type(raw_dense),
                )
                continue
            if len(raw_dense) != len(dense_query_vec):
                logger.warning(
                    "Skipping candidate point '%s': dense vector dimension %d does not match query dimension %d",
                    getattr(point, "id", None),
                    len(raw_dense),
                    len(dense_query_vec),
                )
                continue

            try:
                candidate_dense: list[float] = []
                for x in raw_dense:
                    if isinstance(x, (int, float, np.number)):
                        candidate_dense.append(float(x))
                    else:
                        raise TypeError("dense coordinate must be numeric")
            except (ValueError, TypeError):
                logger.warning(
                    "Skipping candidate point '%s': dense vector coordinates contain non-numeric values",
                    getattr(point, "id", None),
                )
                continue

            similarity = compute_cosine_similarity(dense_query_vec, candidate_dense)

            if similarity >= relevance_threshold:
                try:
                    chunk = RetrievedChunk.from_scored_point(
                        point=point,
                        similarity=similarity,
                        fused_rank=fused_rank,
                    )
                    kept_chunks.append(chunk)
                except (ValueError, ValidationError) as exc:
                    logger.error(
                        "Skipping candidate point '%s': payload deserialization failed: %s",
                        getattr(point, "id", None),
                        exc,
                    )
                    continue

        final_chunks = kept_chunks[:top_k]
        status = (
            QueryStatus.RETRIEVED
            if final_chunks
            else QueryStatus.INSUFFICIENT_KNOWLEDGE
        )

        return KnowledgeQueryResult(
            workspace_id=valid_ws,
            status=status,
            relevance_threshold=relevance_threshold,
            chunks=final_chunks,
        )
