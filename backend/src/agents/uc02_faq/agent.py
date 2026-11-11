"""UC-02 — Answer FAQ / pricing / policy questions with source citations.

Flow for one question (each step has a code-level gate; the LLM only writes the answer):

    retrieve (hybrid, correct workspace, expired documents excluded)
      └─ below the relevance threshold ───────────────────────► "no information yet"
    sanitize (strip hidden instructions / injection in documents)
    draft (LLM, structured output: answerable, answer, citations[source, quote])
      └─ answerable = false ──────────────────────────────────► "no information yet"
    validate (code): citations are verbatim from the source, figures match the source
      └─ invalid → one repair round (errors fed back to the LLM) → still invalid ─► "no information yet"
    return {reply, citations[doc_id, section, quote], retrieved}

Contract shared by the app (orchestrator/uc02.py, UC02_AGENT variable) and evals (EVAL_UC02_AGENT):
    create(workspace_id, kb_namespace, llm) -> FaqAgent;  FaqAgent.answer(question, history) -> dict
"""

from __future__ import annotations

import logging
import os
import time
from functools import lru_cache
from typing import Any

from pydantic import BaseModel, Field

from services.knowledge.retriever import (
    DEFAULT_RELEVANCE_THRESHOLD,
    KnowledgeRetriever,
)
from services.knowledge.schemas import QueryStatus, RetrievedChunk

from .prompt import RETRY_FEEDBACK, SYSTEM_PROMPT, USER_TEMPLATE, format_sources
from .sanitize import sanitize_context
from .validators import (
    match_quote,
    repair_quote,
    strip_cite_marks,
    unsupported_numbers,
)

logger = logging.getLogger("bizcare.uc02")

NO_INFO_REPLY = (
    "Dạ hiện em chưa có thông tin chính thức về nội dung này ạ. "
    "Anh/chị muốn em chuyển nhân viên hỗ trợ hoặc ghi nhận yêu cầu để shop liên hệ lại thì cứ nhắn em nhé."
)

TOP_K = 5  # số chunk trả về (Recall@5) và cũng là số nguồn đưa cho LLM, nên mọi trích dẫn đều nằm trong top-5
MAX_ATTEMPTS = 2  # 1 lần viết + tối đa 1 lần sửa theo lỗi của validator
SHORT_FOLLOWUP_WORDS = 5


class DraftCitation(BaseModel):
    source: int = Field(
        description="Number [n] of the source containing the information"
    )
    quote: str = Field(
        description="Passage copied VERBATIM from that source, 1 sentence or 1 line"
    )


class FaqDraft(BaseModel):
    answerable: bool = Field(description="true if the SOURCES answer the question")
    answer: str = Field(
        default="",
        description="Answer for the customer (in Vietnamese), empty if answerable=false",
    )
    citations: list[DraftCitation] = Field(default_factory=list)


def _default_llm():
    from langchain_openai import ChatOpenAI

    kwargs: dict[str, Any] = {
        "model": os.getenv("UC02_MODEL") or os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
        "temperature": 0.0,
    }
    if os.getenv("OPENAI_BASE_URL"):
        kwargs["base_url"] = os.getenv("OPENAI_BASE_URL")
    if os.getenv("OPENAI_API_KEY"):
        kwargs["api_key"] = os.getenv("OPENAI_API_KEY")
    return ChatOpenAI(**kwargs)


@lru_cache(maxsize=1)
def _shared_kb_clients():
    """One QdrantClient + one embedder (heavy BM25 model) shared by every chat turn."""
    from services.knowledge.embedder import KnowledgeEmbedder
    from services.knowledge.vector_store import VectorStore

    return VectorStore(), KnowledgeEmbedder()


def _business_name(workspace_id: str) -> str:
    try:
        from agents.uc01_intent_extraction.tenant import load_profile

        return load_profile(workspace_id).name
    except Exception:  # noqa: BLE001 - API doanh nghiệp tắt thì vẫn trả lời được
        return workspace_id


def _chunk_to_eval_dict(hit: RetrievedChunk) -> dict[str, Any]:
    meta = hit.chunk_metadata
    return {
        "doc_id": meta.doc_id,
        "title": meta.title,
        "section": meta.location,
        "location": meta.location,
        "chunk_index": meta.chunk_index,
        "text": meta.page_content,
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
        retriever: KnowledgeRetriever | None = None,
        business_name: str | None = None,
        top_k: int = TOP_K,
        relevance_threshold: float = DEFAULT_RELEVANCE_THRESHOLD,
        max_attempts: int = MAX_ATTEMPTS,
    ) -> None:
        self.workspace_id = workspace_id
        # Eval dùng namespace riêng (eval-<run>-<ws>); app dùng chính workspace_id.
        self.namespace = kb_namespace or workspace_id
        if retriever is None:
            vector_store, embedder = _shared_kb_clients()
            retriever = KnowledgeRetriever(vector_store=vector_store, embedder=embedder)
        self.retriever = retriever
        self._llm = llm
        self._structured = None
        self._business_name = business_name
        self.top_k = top_k
        self.relevance_threshold = relevance_threshold
        self.max_attempts = max_attempts

    # ------------------------------------------------------------------ parts
    @property
    def business_name(self) -> str:
        if self._business_name is None:
            self._business_name = _business_name(self.workspace_id)
        return self._business_name

    @property
    def structured(self):
        if self._structured is None:
            llm = self._llm if self._llm is not None else _default_llm()
            self._structured = llm.with_structured_output(FaqDraft)
        return self._structured

    @staticmethod
    def build_query(question: str, history: list[str]) -> str:
        """Short follow-up questions ("còn size 42 thì sao?") are joined with the previous question so retrieval stays on topic."""
        q = (question or "").strip()
        if history and len(q.split()) <= SHORT_FOLLOWUP_WORDS:
            return f"{history[-1]} {q}".strip()
        return q

    def _draft(
        self,
        question: str,
        history: list[str],
        sources: list[tuple[int, str, str, str]],
        problems: str,
    ) -> FaqDraft | None:
        messages = [
            ("system", SYSTEM_PROMPT.format(business_name=self.business_name)),
            (
                "human",
                USER_TEMPLATE.format(
                    history="\n".join(f"- {h}" for h in history[-4:]) or "(none)",
                    sources=format_sources(sources),
                    question=question,
                    feedback=RETRY_FEEDBACK.format(problems=problems)
                    if problems
                    else "",
                ),
            ),
        ]
        out = self.structured.invoke(messages)
        if isinstance(out, dict):
            out = FaqDraft.model_validate(out)
        return out

    def _draft_with_retry(
        self, question, history, sources, problems
    ) -> FaqDraft | None:
        """Transient errors (network, proxy, slow library loading) are retried exactly once; only a second failure returns 'no information yet'."""
        try:
            return self._draft(question, history, sources, problems)
        except Exception as exc:  # noqa: BLE001
            logger.warning("UC-02 LLM call failed (%s), retrying once", exc)
            return self._draft(question, history, sources, problems)

    @staticmethod
    def _check_citations(
        draft: FaqDraft, answer: str, by_num: dict[int, tuple[RetrievedChunk, str]]
    ) -> tuple[list[dict[str, Any]], list[str], list[str]]:
        """Return (valid citations, quoted source text, errors)."""
        cites: list[dict[str, Any]] = []
        texts: list[str] = []
        errors: list[str] = []
        seen: set[tuple[str, str]] = set()
        for c in draft.citations:
            if c.source not in by_num:
                errors.append(f"nguồn [{c.source}] không tồn tại")
                continue
            hit, clean = by_num[c.source]
            meta = hit.chunk_metadata
            quote = match_quote(c.quote, clean) or repair_quote(c.quote, answer, clean)
            if quote is None:
                errors.append(f"trích dẫn nguồn [{c.source}] không phải nguyên văn")
                continue
            key = (meta.doc_id, quote)
            if key in seen:
                continue
            seen.add(key)
            texts.append(clean)
            cites.append(
                {
                    "doc_id": meta.doc_id,
                    "title": meta.title,
                    "section": meta.location,
                    "chunk_index": meta.chunk_index,
                    "quote": quote,
                }
            )
        if not cites and not errors:
            errors.append("không có trích dẫn nào")
        return cites, texts, errors

    def _result(
        self, reply: str, retrieved: list[dict[str, Any]], **meta: Any
    ) -> dict[str, Any]:
        return {
            "reply": reply,
            "citations": meta.pop("citations", []),
            "retrieved": retrieved,
            **meta,
        }

    # ------------------------------------------------------------------ main
    def answer(self, question: str, history: list[str] | None = None) -> dict[str, Any]:
        t0 = time.perf_counter()
        history = list(history or [])
        query_text = self.build_query(question, history)
        if query_text:
            query_result = self.retriever.query(
                workspace_id=self.namespace,
                query_text=query_text,
                top_k=self.top_k,
                relevance_threshold=self.relevance_threshold,
            )
            hits = query_result.chunks
        else:
            query_result = None
            hits = []
        retrieved = [_chunk_to_eval_dict(h) for h in hits]

        def no_info(reason: str, **extra: Any) -> dict[str, Any]:
            logger.info("UC-02 no-info (%s) ws=%s", reason, self.workspace_id)
            return self._result(
                NO_INFO_REPLY,
                retrieved,
                no_info=True,
                reason=reason,
                latency_ms=round((time.perf_counter() - t0) * 1000),
                **extra,
            )

        if (
            query_result is None
            or query_result.status == QueryStatus.INSUFFICIENT_KNOWLEDGE
            or not hits
        ):
            return no_info("below_threshold")

        flagged: list[str] = []
        sources: list[tuple[int, str, str, str]] = []
        by_num: dict[int, tuple[RetrievedChunk, str]] = {}
        for n, hit in enumerate(hits, 1):
            meta = hit.chunk_metadata
            clean, bad = sanitize_context(meta.page_content)
            flagged.extend(bad)
            if not clean:
                continue
            sources.append((n, meta.title, meta.location, clean))
            by_num[n] = (hit, clean)
        if not sources:
            return no_info("only_flagged_content", flagged=flagged)

        problems = ""
        for attempt in range(1, self.max_attempts + 1):
            try:
                draft = self._draft_with_retry(question, history, sources, problems)
            except Exception as exc:  # noqa: BLE001 - LLM lỗi thì không bịa
                logger.warning("UC-02 LLM failed: %s", exc)
                return no_info("llm_error", flagged=flagged, attempts=attempt)
            if draft is None or not draft.answerable or not draft.answer.strip():
                return no_info("llm_unanswerable", flagged=flagged, attempts=attempt)
            answer = strip_cite_marks(draft.answer)
            cites, cited_texts, errors = self._check_citations(draft, answer, by_num)
            bad_numbers = unsupported_numbers(answer, cited_texts, question)
            if bad_numbers:
                errors.append(
                    f"con số không có trong nguồn được trích: {', '.join(bad_numbers)}"
                )
            if cites and not bad_numbers:
                return self._result(
                    answer,
                    retrieved,
                    citations=cites,
                    no_info=False,
                    flagged=flagged,
                    attempts=attempt,
                    latency_ms=round((time.perf_counter() - t0) * 1000),
                )
            problems = "; ".join(errors)
            logger.info("UC-02 draft rejected (attempt %d): %s", attempt, problems)
        return no_info(
            "validation_failed",
            flagged=flagged,
            attempts=self.max_attempts,
            problems=problems,
        )


def create(
    workspace_id: str, kb_namespace: str | None = None, llm: Any = None
) -> FaqAgent:
    """Factory following the UC02_AGENT / EVAL_UC02_AGENT contract."""
    return FaqAgent(workspace_id, kb_namespace, llm)
