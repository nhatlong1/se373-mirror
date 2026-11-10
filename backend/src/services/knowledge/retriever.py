"""Knowledge-base retrieval for UC-02: hybrid (dense + BM25) on the workspace's own collection.

- Reads only the ``ws-<workspace_id>`` collection: there is no way to get chunks from another workspace.
- Merges the two rankings with Reciprocal Rank Fusion (RRF): semantic search catches questions phrased differently
  from the documents, BM25 catches product names, codes and figures.
- Excludes expired documents: RETRACTED / DELETED documents in the DocumentStore are filtered out directly in the
  Qdrant filter (second line of defence; the first is the pipeline deleting vectors when a document expires).
- Relevance threshold: if the best cosine score is below ``min_dense_score`` and there is no strong enough keyword
  match, the knowledge base is treated as having no information and the agent must not answer from it.
"""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

RRF_K = 60


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, ""))
    except ValueError:
        return default


@dataclass
class RetrievedChunk:
    doc_id: str
    title: str
    location: str
    chunk_index: int
    text: str  # page_content: nội dung gốc của chunk, không kèm breadcrumb
    score: float = 0.0  # điểm RRF sau khi gộp
    dense_score: float | None = None  # cosine
    sparse_score: float | None = None  # BM25
    version: int | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def key(self) -> tuple[str, int]:
        return (self.doc_id, self.chunk_index)

    def as_eval_dict(self) -> dict[str, Any]:
        """The `retrieved` shape of the UC-02 contract (evals/harness/agent_adapters.py)."""
        return {
            "doc_id": self.doc_id,
            "chunk_index": self.chunk_index,
            "score": round(self.score, 6),
            "dense_score": self.dense_score,
            "sparse_score": self.sparse_score,
            "section": self.location,
            "text": self.text,
        }


def _from_point(point: Any) -> RetrievedChunk:
    p = point.payload or {}
    return RetrievedChunk(
        doc_id=str(p.get("doc_id", "")),
        title=str(p.get("title", "") or p.get("doc_id", "")),
        location=str(p.get("location", "") or ""),
        chunk_index=int(p.get("chunk_index", 0) or 0),
        text=str(p.get("page_content", "") or ""),
        version=p.get("version"),
    )


def rrf_fuse(
    dense: list[Any], sparse: list[Any], k: int = RRF_K
) -> list[RetrievedChunk]:
    """Merge two ScoredPoint lists with RRF, keeping each side's original score for thresholding."""
    merged: dict[tuple[str, int], RetrievedChunk] = {}
    for rank, point in enumerate(dense):
        c = _from_point(point)
        c = merged.setdefault(c.key, c)
        c.dense_score = float(point.score)
        c.score += 1.0 / (k + rank + 1)
    for rank, point in enumerate(sparse):
        c = _from_point(point)
        c = merged.setdefault(c.key, c)
        c.sparse_score = float(point.score)
        c.score += 1.0 / (k + rank + 1)
    return sorted(merged.values(), key=lambda c: c.score, reverse=True)


BLOCKED_TTL_SECONDS = 60.0
_blocked_cache: dict[str, tuple[float, set[str]]] = {}


def _default_blocked_docs(workspace_id: str) -> set[str]:
    """Documents withdrawn / deleted per the DocumentStore, cached for 60 seconds (reading the S3 index costs ~0.8 s each time).

    Returns an empty set if unreadable: the pipeline already deleted the vectors of expired documents; this is only the second line of defence.
    """
    now = time.monotonic()
    hit = _blocked_cache.get(workspace_id)
    if hit and now - hit[0] < BLOCKED_TTL_SECONDS:
        return hit[1]
    blocked = _read_blocked_docs(workspace_id)
    _blocked_cache[workspace_id] = (now, blocked)
    return blocked


def _read_blocked_docs(workspace_id: str) -> set[str]:
    try:
        from services.knowledge.document_store import DocumentStore
        from services.knowledge.schemas import DocumentState

        index = DocumentStore().get_index(workspace_id)
        return {
            e.doc_id
            for e in index.documents
            if e.state in (DocumentState.RETRACTED, DocumentState.DELETED)
        }
    except Exception as exc:  # noqa: BLE001 - S3 tắt không được làm hỏng lượt chat
        logger.debug("Cannot read document index for %s: %s", workspace_id, exc)
        return set()


class KnowledgeRetriever:
    def __init__(
        self,
        workspace_id: str,
        *,
        vector_store: Any | None = None,
        embedder: Any | None = None,
        blocked_docs: Callable[[str], set[str]] | None = None,
        candidates: int = 20,
        min_dense_score: float | None = None,
        min_sparse_score: float | None = None,
    ) -> None:
        self.workspace_id = workspace_id
        self._vector_store = vector_store
        self._embedder = embedder
        self._blocked_docs = blocked_docs or _default_blocked_docs
        self.candidates = candidates
        self.min_dense_score = (
            min_dense_score
            if min_dense_score is not None
            else _env_float("KB_MIN_DENSE_SCORE", 0.68)
        )
        self.min_sparse_score = (
            min_sparse_score
            if min_sparse_score is not None
            else _env_float("KB_MIN_SPARSE_SCORE", 15.0)
        )

    @property
    def vector_store(self):
        if self._vector_store is None:
            from services.knowledge.vector_store import VectorStore

            self._vector_store = VectorStore()
        return self._vector_store

    @property
    def embedder(self):
        if self._embedder is None:
            from services.knowledge.embedder import KnowledgeEmbedder

            self._embedder = KnowledgeEmbedder()
        return self._embedder

    def search(self, query: str, k: int = 5) -> list[RetrievedChunk]:
        """Top-k chunks by RRF score. An empty question returns nothing."""
        query = (query or "").strip()
        if not query:
            return []
        blocked = self._blocked_docs(self.workspace_id)
        dense = self.vector_store.search_dense(
            self.workspace_id,
            self.embedder.embed_query(query),
            limit=self.candidates,
            exclude_doc_ids=blocked,
        )
        sv = self.embedder.embed_sparse_query(query)
        sparse = self.vector_store.search_sparse(
            self.workspace_id,
            sv.indices,
            sv.values,
            limit=self.candidates,
            exclude_doc_ids=blocked,
        )
        return rrf_fuse(dense, sparse)[:k]

    def is_relevant(self, hits: list[RetrievedChunk]) -> bool:
        """At least one chunk passes the semantic threshold or has a strong enough keyword match."""
        best_dense = max((h.dense_score or 0.0 for h in hits), default=0.0)
        best_sparse = max((h.sparse_score or 0.0 for h in hits), default=0.0)
        return (
            best_dense >= self.min_dense_score or best_sparse >= self.min_sparse_score
        )
