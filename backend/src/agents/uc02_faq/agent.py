"""UC-02 — Trả lời FAQ / giá / chính sách có trích dẫn nguồn.

Luồng một câu hỏi (mỗi bước có cổng kiểm tra bằng code, LLM chỉ viết câu trả lời):

    retrieve (hybrid, đúng workspace, bỏ tài liệu hết hiệu lực)
      └─ dưới ngưỡng liên quan ───────────────────────────────► "chưa có thông tin"
    sanitize (bỏ chỉ dẫn ẩn / injection trong tài liệu)
    draft (LLM, structured output: answerable, answer, citations[source, quote])
      └─ answerable = false ──────────────────────────────────► "chưa có thông tin"
    validate (code): trích dẫn là nguyên văn nguồn, con số khớp nguồn
      └─ sai → sửa 1 lần (đưa lỗi cho LLM) → vẫn sai ─────────► "chưa có thông tin"
    trả {reply, citations[doc_id, section, quote], retrieved}

Hợp đồng dùng chung cho app (orchestrator/uc02.py, biến UC02_AGENT) và eval (EVAL_UC02_AGENT):
    create(workspace_id, kb_namespace, llm) -> FaqAgent;  FaqAgent.answer(question, history) -> dict
"""

from __future__ import annotations

import logging
import os
import time
from functools import lru_cache
from typing import Any

from pydantic import BaseModel, Field

from services.knowledge.retriever import KnowledgeRetriever, RetrievedChunk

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
    source: int = Field(description="Số thứ tự nguồn [n] chứa thông tin")
    quote: str = Field(description="Đoạn chép NGUYÊN VĂN từ nguồn đó, 1 câu hoặc 1 dòng")


class FaqDraft(BaseModel):
    answerable: bool = Field(description="true nếu NGUỒN trả lời được câu hỏi")
    answer: str = Field(default="", description="Câu trả lời cho khách, rỗng nếu answerable=false")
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
    """Một QdrantClient + một embedder (model BM25 nặng) dùng chung cho mọi lượt chat."""
    from services.knowledge.embedder import KnowledgeEmbedder
    from services.knowledge.vector_store import VectorStore

    return VectorStore(), KnowledgeEmbedder()


def _business_name(workspace_id: str) -> str:
    try:
        from agents.uc01_intent_extraction.tenant import load_profile

        return load_profile(workspace_id).name
    except Exception:  # noqa: BLE001 - API doanh nghiệp tắt thì vẫn trả lời được
        return workspace_id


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
        max_attempts: int = MAX_ATTEMPTS,
    ) -> None:
        self.workspace_id = workspace_id
        # Eval dùng namespace riêng (eval-<run>-<ws>); app dùng chính workspace_id.
        self.namespace = kb_namespace or workspace_id
        if retriever is None:
            vector_store, embedder = _shared_kb_clients()
            retriever = KnowledgeRetriever(self.namespace, vector_store=vector_store, embedder=embedder)
        self.retriever = retriever
        self._llm = llm
        self._structured = None
        self._business_name = business_name
        self.top_k = top_k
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
        """Câu hỏi nối tiếp ngắn ("còn size 42 thì sao?") được ghép với câu trước để truy xuất đúng chủ đề."""
        q = (question or "").strip()
        if history and len(q.split()) <= SHORT_FOLLOWUP_WORDS:
            return f"{history[-1]} {q}".strip()
        return q

    def _draft(self, question: str, history: list[str], sources: list[tuple[int, str, str, str]], problems: str) -> FaqDraft | None:
        messages = [
            ("system", SYSTEM_PROMPT.format(business_name=self.business_name)),
            (
                "human",
                USER_TEMPLATE.format(
                    history="\n".join(f"- {h}" for h in history[-4:]) or "(không có)",
                    sources=format_sources(sources),
                    question=question,
                    feedback=RETRY_FEEDBACK.format(problems=problems) if problems else "",
                ),
            ),
        ]
        out = self.structured.invoke(messages)
        if isinstance(out, dict):
            out = FaqDraft.model_validate(out)
        return out

    def _draft_with_retry(self, question, history, sources, problems) -> FaqDraft | None:
        """Lỗi tạm thời (mạng, proxy, thư viện nạp chậm) thử lại đúng 1 lần; lỗi lần 2 mới trả 'chưa có thông tin'."""
        try:
            return self._draft(question, history, sources, problems)
        except Exception as exc:  # noqa: BLE001
            logger.warning("UC-02 LLM call failed (%s), retrying once", exc)
            return self._draft(question, history, sources, problems)

    @staticmethod
    def _check_citations(
        draft: FaqDraft, answer: str, by_num: dict[int, tuple[RetrievedChunk, str]]
    ) -> tuple[list[dict[str, Any]], list[str], list[str]]:
        """Trả (trích dẫn hợp lệ, văn bản nguồn đã trích, lỗi)."""
        cites: list[dict[str, Any]] = []
        texts: list[str] = []
        errors: list[str] = []
        seen: set[tuple[str, str]] = set()
        for c in draft.citations:
            if c.source not in by_num:
                errors.append(f"nguồn [{c.source}] không tồn tại")
                continue
            hit, clean = by_num[c.source]
            quote = match_quote(c.quote, clean) or repair_quote(c.quote, answer, clean)
            if quote is None:
                errors.append(f"trích dẫn nguồn [{c.source}] không phải nguyên văn")
                continue
            key = (hit.doc_id, quote)
            if key in seen:
                continue
            seen.add(key)
            texts.append(clean)
            cites.append(
                {
                    "doc_id": hit.doc_id,
                    "title": hit.title,
                    "section": hit.location,
                    "chunk_index": hit.chunk_index,
                    "quote": quote,
                }
            )
        if not cites and not errors:
            errors.append("không có trích dẫn nào")
        return cites, texts, errors

    def _result(self, reply: str, retrieved: list[dict[str, Any]], **meta: Any) -> dict[str, Any]:
        return {"reply": reply, "citations": meta.pop("citations", []), "retrieved": retrieved, **meta}

    # ------------------------------------------------------------------ main
    def answer(self, question: str, history: list[str] | None = None) -> dict[str, Any]:
        t0 = time.perf_counter()
        history = list(history or [])
        hits = self.retriever.search(self.build_query(question, history), k=self.top_k)
        retrieved = [h.as_eval_dict() for h in hits]

        def no_info(reason: str, **extra: Any) -> dict[str, Any]:
            logger.info("UC-02 no-info (%s) ws=%s", reason, self.workspace_id)
            return self._result(
                NO_INFO_REPLY, retrieved, no_info=True, reason=reason,
                latency_ms=round((time.perf_counter() - t0) * 1000), **extra,
            )

        if not hits or not self.retriever.is_relevant(hits):
            return no_info("below_threshold")

        flagged: list[str] = []
        sources: list[tuple[int, str, str, str]] = []
        by_num: dict[int, tuple[RetrievedChunk, str]] = {}
        for n, hit in enumerate(hits, 1):
            clean, bad = sanitize_context(hit.text)
            flagged.extend(bad)
            if not clean:
                continue
            sources.append((n, hit.title, hit.location, clean))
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
                errors.append(f"con số không có trong nguồn được trích: {', '.join(bad_numbers)}")
            if cites and not bad_numbers:
                return self._result(
                    answer, retrieved, citations=cites, no_info=False, flagged=flagged,
                    attempts=attempt, latency_ms=round((time.perf_counter() - t0) * 1000),
                )
            problems = "; ".join(errors)
            logger.info("UC-02 draft rejected (attempt %d): %s", attempt, problems)
        return no_info("validation_failed", flagged=flagged, attempts=self.max_attempts, problems=problems)


def create(workspace_id: str, kb_namespace: str | None = None, llm: Any = None) -> FaqAgent:
    """Factory theo hợp đồng UC02_AGENT / EVAL_UC02_AGENT."""
    return FaqAgent(workspace_id, kb_namespace, llm)
