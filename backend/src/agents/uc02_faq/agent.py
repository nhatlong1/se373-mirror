"""UC-02 — Answer FAQ / pricing / policy questions with source citations.

Flow for one question (each step has a code-level gate; the LLM only writes the answer):

    search loop (tool-calling `search_kb`, hard cap of 3 Retrieval Rounds per turn)
      └─ sanitize & deduplicate Source Passages by (doc_id, chunk_index) across rounds
      └─ no usable passages after search ──────────────────────► "no information yet"
    draft (LLM, structured output: answerable, answer, citations[source, quote])
      └─ answerable = false ──────────────────────────────────► "no information yet"
    validate (code): citations are verbatim from the source, figures match the source
      └─ invalid → one or more repair rounds (errors fed back) → still invalid ─► "no information yet"
    return {reply, citations[doc_id, section, quote], retrieved, query, queries, retrieval_rounds}

Contract shared by the app (orchestrator/uc02.py, UC02_AGENT variable) and evals (EVAL_UC02_AGENT):
    create(workspace_id, kb_namespace, llm) -> FaqAgent;  FaqAgent.answer(question, history) -> dict
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable
from functools import lru_cache
from typing import Any

from langchain_core.messages import (
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.tools import BaseTool, StructuredTool
from pydantic import Field, ValidationError

from core.base_schema import BaseSchema
from core.config import load_agent_config, load_brand_voice
from core.llm import build_chat_model
from services.knowledge.citation import (
    CitationVerifier,
    CitedAnswerDraft,
)
from services.knowledge.retriever import KnowledgeRetriever
from services.knowledge.schemas import QueryStatus, RetrievedChunk

from .prompt import (
    RETRY_FEEDBACK,
    SEARCH_SYSTEM_PROMPT,
    SEARCH_USER_TEMPLATE,
    SYSTEM_PROMPT,
    USER_TEMPLATE,
)
from .sanitize import sanitize_context

logger = logging.getLogger("bizcare.uc02")

NO_INFO_REPLY = (
    "Dạ hiện em chưa có thông tin chính thức về nội dung này ạ. "
    "Anh/chị muốn em chuyển nhân viên hỗ trợ hoặc ghi nhận yêu cầu để nhân viên liên hệ lại thì cứ nhắn em nhé."
)

TOP_K = 10  # Number of chunks returned and passed to the LLM so all citations stay within top-10.
MAX_RETRIEVAL_ROUNDS = 3  # Hard per-turn cap on `search_kb` executions.
SHORT_FOLLOWUP_WORDS = 5

# Some OpenAI-compatible proxies ignore the structured-output response_format and return the JSON
# wrapped in a markdown fence (```json ... ```). The OpenAI client then raises a validation error
# before we ever see the draft, so a plain call + fence-tolerant parse keeps the FAQ answer alive.
RAW_JSON_INSTRUCTION = (
    "Return ONLY one raw JSON object with exactly this shape, without markdown fences or prose:\n"
    '{"answerable": true|false, "answer": "string", "citations": [{"source": 1, "quote": "string"}]}'
)


class SearchKbInput(BaseSchema):
    """Input schema for the UC-02 hybrid knowledge base search tool."""

    query: str = Field(
        min_length=1,
        description="Concise Vietnamese keywords for the product, service, or policy to search.",
    )


class _EvidencePool:
    """Per-turn accumulator of sanitized, deduplicated Source Passages and search telemetry."""

    def __init__(self) -> None:
        self.queries: list[str] = []
        self.retrieval_rounds: int = 0
        self.saw_any_hit: bool = False
        self.all_hits: list[RetrievedChunk] = []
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

    def add_chunks(
        self, hits: list[RetrievedChunk]
    ) -> tuple[list[tuple[int, str, str, str]], list[int]]:
        """Sanitize, deduplicate by (doc_id, chunk_index), and merge chunks into the pool.

        Returns:
            Tuple of (newly added sanitized source tuples, existing source numbers matched).
        """
        added: list[tuple[int, str, str, str]] = []
        duplicate_nums: list[int] = []
        for hit in hits:
            meta = hit.chunk_metadata
            key = (meta.doc_id, meta.chunk_index)
            if key in self.seen_keys:
                duplicate_nums.append(self.seen_keys[key])
                continue
            if key in self.dropped_keys:
                continue
            self.saw_any_hit = True
            self.all_hits.append(hit)
            clean, bad = sanitize_context(meta.page_content)
            self.flagged.extend(bad)
            if not clean:
                self.dropped_keys.add(key)
                continue
            num = len(self.sources) + 1
            source_tuple = (num, meta.title, meta.location, clean)
            self.seen_keys[key] = num
            self.sources.append(source_tuple)
            self.by_num[num] = (hit, clean)
            added.append(source_tuple)
        return added, duplicate_nums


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


def _chunk_to_eval_dict(hit: RetrievedChunk) -> dict[str, Any]:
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
        self.max_retrieval_rounds = MAX_RETRIEVAL_ROUNDS
        self.coalesce = coalesce
        self.max_chunks_per_doc = max_chunks_per_doc
        self._last_query: str | None = None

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

    @staticmethod
    def build_query(question: str, history: list[str]) -> str:
        """Short follow-up questions ("còn size 42 thì sao?") are joined with the previous question
        so retrieval stays on topic."""
        q = (question or "").strip()
        if history and len(q.split()) <= SHORT_FOLLOWUP_WORDS:
            return f"{history[-1]} {q}".strip()
        return q

    def _build_search_messages(self, question: str, history: list[str]) -> list[BaseMessage]:
        """Build the initial messages for the bounded retrieval tool-calling loop."""
        return [
            SystemMessage(
                content=SEARCH_SYSTEM_PROMPT.format(
                    business_name=self.business_name,
                    max_retrieval_rounds=self.max_retrieval_rounds,
                )
            ),
            HumanMessage(
                content=SEARCH_USER_TEMPLATE.format(
                    history="\n".join(f"- {h}" for h in history[-4:]) or "(none)",
                    question=question,
                )
            ),
        ]

    def _build_retrieval_tools(self) -> list[BaseTool]:
        """Declare read-only retrieval tools exposed to the assistant during evidence gathering."""
        return [
            StructuredTool.from_function(
                func=lambda query: query,
                name="search_kb",
                description=(
                    "Search the workspace knowledge base using hybrid semantic and keyword search. "
                    "Pass concise Vietnamese keywords for the product, service, or policy you need."
                ),
                args_schema=SearchKbInput,
            )
        ]

    def _run_search_kb(self, raw_args: Any, pool: _EvidencePool) -> str:
        """Execute one bounded hybrid search round and merge sanitized passages into `pool`."""
        if pool.retrieval_rounds >= self.max_retrieval_rounds:
            return (
                f"Skipped: maximum of {self.max_retrieval_rounds} search_kb calls per turn reached."
            )
        try:
            parsed = SearchKbInput.model_validate(raw_args if raw_args is not None else {})
        except ValidationError as exc:
            return f"Invalid search_kb arguments: {exc}"
        pool.record_query(parsed.query)
        result = self.retriever.query(
            workspace_id=self.namespace,
            query_text=parsed.query,
            top_k=self.top_k,
            relevance_threshold=self.relevance_threshold,
            coalesce=self.coalesce,
            max_chunks_per_doc=self.max_chunks_per_doc,
        )
        if result.status == QueryStatus.INSUFFICIENT_KNOWLEDGE or not result.chunks:
            return (
                "No relevant passages passed the relevance threshold for this query. "
                "Try reformulating with different keywords or stop searching if the question "
                "is outside the knowledge base."
            )
        added, duplicate_nums = pool.add_chunks(result.chunks)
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
            return (
                "Retrieved passages were rejected by safety filtering. "
                "Try a different query or stop searching."
            )
        return "\n\n".join(parts)

    def _dispatch_tool_call(self, name: str, raw_args: Any, pool: _EvidencePool) -> str:
        """Route one tool call emitted during evidence gathering to its handler."""
        handlers: dict[str, Callable[[Any, _EvidencePool], str]] = {
            "search_kb": self._run_search_kb,
        }
        handler = handlers.get(name)
        if handler is None:
            return f"Unknown tool: {name}"
        return handler(raw_args, pool)

    def _invoke_with_retry(self, invoke_fn: Callable[[], Any]) -> Any:
        """Retry one transient LLM failure before propagating the error."""
        try:
            return invoke_fn()
        except Exception as exc:  # noqa: BLE001
            logger.warning("UC-02 LLM call failed (%s), retrying once", exc)
            return invoke_fn()

    def _gather_evidence(
        self, question: str, history: list[str]
    ) -> tuple[_EvidencePool, Exception | None]:
        """Run the bounded tool-calling retrieval loop (at most max_retrieval_rounds search_kb calls)."""
        pool = _EvidencePool()
        tools = self._build_retrieval_tools()
        bound = self._ensure_llm().bind_tools(tools)
        messages = self._build_search_messages(question, history)
        # Separate step counter keeps Ticket 04 free to add non-search tools (e.g. read_chunks)
        # without rewriting the loop control flow.
        max_tool_steps = self.max_retrieval_rounds
        for step in range(max_tool_steps):
            try:
                response = self._invoke_with_retry(lambda: bound.invoke(messages))
            except Exception as exc:  # noqa: BLE001 - do not fabricate an answer when the LLM fails
                logger.warning("UC-02 retrieval LLM failed: %s", exc)
                return pool, exc
            tool_calls = response.tool_calls or []
            if not tool_calls:
                break
            messages.append(response)
            for idx, call in enumerate(tool_calls):
                tool_name = str(call.get("name") or "")
                call_id = str(call.get("id") or f"call_{step}_{idx}")
                observation = self._dispatch_tool_call(tool_name, call.get("args"), pool)
                messages.append(
                    ToolMessage(content=observation, tool_call_id=call_id, name=tool_name)
                )
            if pool.retrieval_rounds >= self.max_retrieval_rounds:
                break
        return pool, None

    def _draft(
        self,
        question: str,
        history: list[str],
        sources: list[tuple[int, str, str, str]],
        problems: str,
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
            out = self.structured.invoke(messages)
        except ValidationError as exc:
            # The proxy/model wrapped the JSON in a markdown fence. Retry once without the
            # structured-output response_format so we can strip the fence ourselves.
            logger.warning("UC-02 structured draft unparseable (%s); retrying with raw JSON", exc)
            raw = self._llm.invoke([*messages, ("human", RAW_JSON_INSTRUCTION)])
            content = getattr(raw, "content", raw)
            if not isinstance(content, str):
                raise exc
            out = _parse_draft_text(content)
        if isinstance(out, dict):
            out = CitedAnswerDraft.model_validate(out)
        return out

    def _draft_with_retry(self, question, history, sources, problems) -> CitedAnswerDraft | None:
        """Transient errors (network, proxy, slow library loading) are retried exactly once;
        only a second failure returns 'no information yet'."""
        return self._invoke_with_retry(lambda: self._draft(question, history, sources, problems))

    def _result(
        self,
        reply: str,
        retrieved: list[dict[str, Any]],
        *,
        query: str | None = None,
        queries: list[str] | None = None,
        retrieval_rounds: int = 0,
        **meta: Any,
    ) -> dict[str, Any]:
        return {
            "reply": reply,
            "citations": meta.pop("citations", []),
            "retrieved": retrieved,
            "query": query,  # latest search query executed (Portal trace compatibility)
            "queries": list(queries or []),  # all queries executed during this turn
            "retrieval_rounds": retrieval_rounds,
            **meta,
        }

    # ------------------------------------------------------------------ main
    def answer(self, question: str, history: list[str] | None = None) -> dict[str, Any]:
        t0 = time.perf_counter()
        history = list(history or [])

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
                no_info=True,
                reason=reason,
                latency_ms=round((time.perf_counter() - t0) * 1000),
                **extra,
            )

        if not (question or "").strip():
            self._last_query = None
            return no_info("below_threshold", [])

        pool, retrieval_error = self._gather_evidence(question, history)
        self._last_query = pool.last_query
        retrieved = [_chunk_to_eval_dict(h) for h in pool.all_hits]

        if retrieval_error is not None:
            return no_info("llm_error", retrieved, pool=pool, flagged=pool.flagged)
        if not pool.sources:
            if pool.retrieval_rounds == 0:
                return no_info("llm_unanswerable", retrieved, pool=pool, flagged=pool.flagged)
            if pool.saw_any_hit:
                return no_info("only_flagged_content", retrieved, pool=pool, flagged=pool.flagged)
            return no_info("below_threshold", retrieved, pool=pool, flagged=pool.flagged)

        problems = ""
        for attempt in range(1, self.max_attempts + 1):
            try:
                draft = self._draft_with_retry(question, history, pool.sources, problems)
            except Exception as exc:  # noqa: BLE001 - do not fabricate an answer when the LLM fails
                logger.warning("UC-02 LLM failed: %s", exc)
                return no_info("llm_error", retrieved, pool=pool, flagged=pool.flagged, attempts=attempt)
            if draft is None or not draft.answerable or not draft.answer.strip():
                return no_info(
                    "llm_unanswerable", retrieved, pool=pool, flagged=pool.flagged, attempts=attempt
                )
            verification = self.verifier.verify_draft(draft, pool.by_num, question=question)
            if verification.is_valid:
                return self._result(
                    verification.answer,
                    retrieved,
                    query=pool.last_query,
                    queries=pool.queries,
                    retrieval_rounds=pool.retrieval_rounds,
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
