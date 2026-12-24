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
import re
import time
from functools import lru_cache
from typing import Any

from langchain_core.runnables import RunnableConfig
from pydantic import ValidationError

from core.config import load_agent_config, load_brand_voice
from core.llm import build_chat_model
from observability.middleware import get_trace_handler, propagate_config, supports_kwarg
from services.knowledge.citation import (
    CitationVerifier,
    CitedAnswerDraft,
)
from services.knowledge.retriever import KnowledgeRetriever
from services.knowledge.schemas import QueryStatus, RetrievedChunk

from .prompt import RETRY_FEEDBACK, SYSTEM_PROMPT, USER_TEMPLATE
from .sanitize import sanitize_context

logger = logging.getLogger("bizcare.uc02")

NO_INFO_REPLY = (
    "Dạ hiện em chưa có thông tin chính thức về nội dung này ạ. "
    "Anh/chị muốn em chuyển nhân viên hỗ trợ hoặc ghi nhận yêu cầu để nhân viên liên hệ lại thì cứ nhắn em nhé."
)

TOP_K = 10  # Number of chunks returned and passed to the LLM so all citations stay within top-10.
SHORT_FOLLOWUP_WORDS = 5

# Some OpenAI-compatible proxies ignore the structured-output response_format and return the JSON
# wrapped in a markdown fence (```json ... ```). The OpenAI client then raises a validation error
# before we ever see the draft, so a plain call + fence-tolerant parse keeps the FAQ answer alive.
RAW_JSON_INSTRUCTION = (
    "Return ONLY one raw JSON object with exactly this shape, without markdown fences or prose:\n"
    '{"answerable": true|false, "answer": "string", "citations": [{"source": 1, "quote": "string"}]}'
)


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


def _business_name(workspace_id: str) -> str:
    try:
        from agents.uc01_intent_extraction.tenant import load_profile

        return load_profile(workspace_id).name
    except Exception:  # noqa: BLE001 - continue answering even if the business API is unavailable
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
        retriever: KnowledgeRetriever | None = None,
        verifier: CitationVerifier | None = None,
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
        self._llm = llm
        self._structured = None
        self._business_name = business_name
        self.top_k = top_k
        # None = read agent.yaml on every question, so a threshold the owner changes on the portal applies
        # to the next question without a restart (the app keeps one FaqAgent per workspace).
        self._relevance_threshold = relevance_threshold
        # 1 initial draft plus up to max_repair_rounds repair attempts based on validator errors
        self.max_attempts = 1 + cfg.max_repair_rounds if max_attempts is None else max_attempts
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

    @property
    def structured(self):
        if self._structured is None:
            llm = self._llm if self._llm is not None else _default_llm()
            # Keep the raw model so a fence-wrapped JSON reply can be parsed on the repair path.
            self._llm = llm
            self._structured = llm.with_structured_output(CitedAnswerDraft)
        return self._structured

    @staticmethod
    def build_query(question: str, history: list[str]) -> str:
        """Short follow-up questions ("còn size 42 thì sao?") are joined with the previous question
        so retrieval stays on topic."""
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
        *,
        config: RunnableConfig | None = None,
    ) -> CitedAnswerDraft | None:
        messages = [
            (
                "system",
                SYSTEM_PROMPT.format(business_name=self.business_name, brand_voice=self.brand_voice),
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

    def _draft_with_retry(
        self,
        question,
        history,
        sources,
        problems,
        *,
        config: RunnableConfig | None = None,
    ) -> CitedAnswerDraft | None:
        """Transient errors (network, proxy, slow library loading) are retried exactly once;
        only a second failure returns 'no information yet'."""
        try:
            return self._draft(question, history, sources, problems, config=config)
        except Exception as exc:  # noqa: BLE001
            logger.warning("UC-02 LLM call failed (%s), retrying once", exc)
            return self._draft(question, history, sources, problems, config=config)

    def _result(self, reply: str, retrieved: list[dict[str, Any]], **meta: Any) -> dict[str, Any]:
        return {
            "reply": reply,
            "citations": meta.pop("citations", []),
            "retrieved": retrieved,
            "query": getattr(self, "_last_query", None),  # the text sent to the retriever (Portal trace)
            **meta,
        }

    # ------------------------------------------------------------------ main
    def answer(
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
        query_text = self.build_query(question, history)
        self._last_query = query_text
        if query_text:
            retriever_kwargs: dict[str, Any] = {}
            if trace_handler is not None and supports_kwarg(self.retriever.query, "trace_callback"):
                retriever_kwargs["trace_callback"] = trace_handler
            query_result = self.retriever.query(
                workspace_id=self.namespace,
                query_text=query_text,
                top_k=self.top_k,
                relevance_threshold=self.relevance_threshold,
                coalesce=self.coalesce,
                max_chunks_per_doc=self.max_chunks_per_doc,
                **retriever_kwargs,
            )
            hits = query_result.chunks
        else:
            query_result = None
            hits = []
        retrieved: list[dict[str, Any]] = []
        flagged: list[str] = []
        sources: list[tuple[int, str, str, str]] = []
        by_num: dict[int, tuple[RetrievedChunk, str]] = {}
        for n, hit in enumerate(hits, 1):
            meta = hit.chunk_metadata
            clean, bad = sanitize_context(meta.page_content)
            flagged.extend(bad)
            retrieved.append(_chunk_to_eval_dict(hit, clean))
            if not clean:
                continue
            sources.append((n, meta.title, meta.location, clean))
            by_num[n] = (hit, clean)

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

        if query_result is None or query_result.status == QueryStatus.INSUFFICIENT_KNOWLEDGE or not hits:
            return no_info("below_threshold")

        if not sources:
            return no_info("only_flagged_content", flagged=flagged)

        problems = ""
        for attempt in range(1, self.max_attempts + 1):
            try:
                draft = self._draft_with_retry(question, history, sources, problems, config=child_config)
            except Exception as exc:  # noqa: BLE001 - do not fabricate an answer when the LLM fails
                logger.warning("UC-02 LLM failed: %s", exc)
                return no_info("llm_error", flagged=flagged, attempts=attempt)
            if draft is None or not draft.answerable or not draft.answer.strip():
                return no_info("llm_unanswerable", flagged=flagged, attempts=attempt)
            verification = self.verifier.verify_draft(draft, by_num, question=question)
            if verification.is_valid:
                return self._result(
                    verification.answer,
                    retrieved,
                    citations=verification.citations,
                    no_info=False,
                    flagged=flagged,
                    attempts=attempt,
                    latency_ms=round((time.perf_counter() - t0) * 1000),
                )
            problems = "; ".join(verification.errors)
            logger.info("UC-02 draft rejected (attempt %d): %s", attempt, problems)
        return no_info(
            "validation_failed",
            flagged=flagged,
            attempts=self.max_attempts,
            problems=problems,
        )


def create(
    workspace_id: str,
    kb_namespace: str | None = None,
    llm: Any = None,
    *,
    coalesce: bool = True,
    max_chunks_per_doc: int = 3,
) -> FaqAgent:
    """Factory following the UC02_AGENT / EVAL_UC02_AGENT contract."""
    return FaqAgent(
        workspace_id,
        kb_namespace,
        llm,
        coalesce=coalesce,
        max_chunks_per_doc=max_chunks_per_doc,
    )
