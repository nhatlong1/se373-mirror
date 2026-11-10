"""Truy xuất kho tri thức cho UC-02: hybrid (dense + BM25) trên đúng collection của workspace.

- Chỉ đọc collection ``ws-<workspace_id>``: không có cách nào lấy chunk của workspace khác.
- Gộp hai danh sách xếp hạng bằng Reciprocal Rank Fusion (RRF): ngữ nghĩa bắt câu hỏi diễn đạt khác tài liệu,
  BM25 bắt tên sản phẩm, mã, con số.
- Bỏ tài liệu đã hết hiệu lực: tài liệu RETRACTED / DELETED trong DocumentStore bị loại ngay trong bộ lọc Qdrant
  (lớp phòng thủ thứ hai; lớp thứ nhất là pipeline xoá vector khi tài liệu hết hiệu lực).
- Ngưỡng liên quan: điểm cosine cao nhất dưới ``min_dense_score`` và không có khớp từ khoá đủ mạnh thì coi như
  kho không có thông tin, agent không được trả lời từ tri thức.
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
        """Dạng `retrieved` trong hợp đồng UC-02 (evals/harness/agent_adapters.py)."""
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
    """Gộp hai danh sách ScoredPoint theo RRF, giữ lại điểm gốc của từng phía để đặt ngưỡng."""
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
    """Tài liệu đã rút / xoá theo DocumentStore, lưu tạm 60 giây (đọc index S3 tốn ~0,8 s mỗi lần).

    Không đọc được thì trả rỗng: pipeline đã xoá vector của tài liệu hết hiệu lực, đây chỉ là lớp phòng thủ thứ hai.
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
        """Top-k chunk theo điểm RRF. Câu hỏi rỗng trả rỗng."""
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
        """Có ít nhất một chunk vượt ngưỡng ngữ nghĩa hoặc khớp từ khoá đủ mạnh."""
        best_dense = max((h.dense_score or 0.0 for h in hits), default=0.0)
        best_sparse = max((h.sparse_score or 0.0 for h in hits), default=0.0)
        return best_dense >= self.min_dense_score or best_sparse >= self.min_sparse_score
