"""Plug-in point for UC-02 (FAQ / policy with citations). Default agent: agents.uc02_faq.agent:create.

Shares its contract with the eval suite (evals/harness/agent_adapters.py), so an agent written once runs
both in the app and in evals. Set the UC02_AGENT (or EVAL_UC02_AGENT) environment variable to "module:factory":

    factory(workspace_id: str, kb_namespace: str | None, llm) -> obj
    obj.answer(question: str, history: list[str]) -> {
        "reply": str,
        "citations": [{"doc_id": str, "section": str, "quote": str}],
        "retrieved": [...],
        "query": str | None,
        "queries": list[str],
        "retrieval_rounds": int,
        "reads": list[dict],
        "read_chunks_used": int,
        "list_documents_calls": int,
        "table_queries": list[dict],
    }

With no agent plugged in it returns the "no information yet" reply (the correct UC-02 behaviour for questions
outside the knowledge base) instead of letting the LLM make up a policy.
"""

from __future__ import annotations

import asyncio
import importlib
import logging
import os
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from langchain_core.runnables import RunnableConfig

from core.async_utils import acall_maybe_async
from observability.middleware import supports_kwarg
from services.knowledge.citation import CitationVerifier, dedupe_citations

logger = logging.getLogger(__name__)

NO_INFO_REPLY = (
    "Dạ hiện em chưa có thông tin chính thức về nội dung này ạ. "
    "Anh/chị cần tra cứu đơn hàng, lịch hẹn hoặc muốn em ghi nhận yêu cầu cho nhân viên thì cứ nhắn em nhé."
)


@dataclass
class FaqAnswer:
    reply: str
    citations: list[dict[str, Any]] = field(default_factory=list)
    available: bool = False  # False = chưa đặt UC02_AGENT (nhánh FAQ trả "chưa có thông tin")
    meta: dict[str, Any] = field(
        default_factory=dict
    )  # cho trace: no_info, reason, retrieved (metadata) + evidence (text cho UC-08)


def load_uc02_factory() -> Callable[..., Any] | None:
    spec = os.getenv("UC02_AGENT") or os.getenv("EVAL_UC02_AGENT") or ""
    if not spec:
        return None
    module, _, attr = spec.partition(":")
    return getattr(importlib.import_module(module), attr)


def _resolve_source_urls(workspace_id: str) -> dict[str, str]:
    """Fetch doc_id -> source_url mapping from the shared S3 document store; fails fast to {} if unavailable."""
    try:
        from services.knowledge.document_store import get_shared_document_store

        store = get_shared_document_store()
        return store.get_source_url_map(workspace_id)
    except Exception:  # S3 may be unconfigured in unit tests or offline evals
        logger.warning(
            "Failed to resolve source URLs from DocumentStore (workspace_id=%s)",
            workspace_id,
            exc_info=True,
        )
        return {}


def _resolve_citation_settings(workspace_id: str) -> tuple[dict[str, str], dict[str, bool]]:
    """Fetch (source_url_map, show_quote_map) from the shared S3 document store; fails fast to ({}, {})."""
    try:
        from services.knowledge.document_store import get_shared_document_store

        store = get_shared_document_store()
        return store.get_citation_settings_map(workspace_id)
    except Exception:  # S3 may be unconfigured in unit tests or offline evals
        logger.warning(
            "Failed to resolve citation settings from DocumentStore (workspace_id=%s)",
            workspace_id,
            exc_info=True,
        )
        return {}, {}


class FaqAnswerer:
    def __init__(
        self,
        factory: Callable[..., Any] | None = None,
        llm: Any = None,
        verifier: CitationVerifier | None = None,
    ) -> None:
        self._factory = factory if factory is not None else load_uc02_factory()
        self._llm = llm
        self._verifier = verifier or CitationVerifier()

    @property
    def available(self) -> bool:
        return self._factory is not None

    def _build_answer(
        self,
        out: dict[str, Any],
        source_urls: dict[str, str],
        show_quote_map: dict[str, bool],
    ) -> FaqAnswer:
        citations = list(out.get("citations") or [])
        enriched_citations = dedupe_citations(citations, source_urls, show_quote_map) if citations else []
        reply = str(out.get("reply") or NO_INFO_REPLY)
        meta = {
            "query": out.get("query"),
            "queries": list(out.get("queries") or []),
            "retrieval_rounds": int(out.get("retrieval_rounds") or 0),
            "reads": list(out.get("reads") or []),
            "read_chunks_used": int(out.get("read_chunks_used") or 0),
            "list_documents_calls": int(out.get("list_documents_calls") or 0),
            "table_queries": list(out.get("table_queries") or []),
            "preseeded": bool(out.get("preseeded", False)),
            "no_info": bool(out.get("no_info", not citations)),
            "reason": out.get("reason"),
            "attempts": out.get("attempts"),
            "flagged_injection": len(out.get("flagged") or []),
            "retrieved": [
                {
                    **{
                        k: r.get(k)
                        for k in (
                            "doc_id",
                            "version",
                            "title",
                            "section",
                            "chunk_index",
                            "score",
                            "dense_score",
                            "sparse_score",
                            "fused_rank",
                        )
                    },
                    # Citation settings of the document (#87), known when the answer cited sources.
                    "source_url": source_urls.get(r.get("doc_id")),
                    "show_quote": show_quote_map.get(r.get("doc_id")),
                }
                for r in out.get("retrieved") or []
            ],
            # Full chunk text is needed by the UC-08 reviewer to ground figures; the trace
            # builder selects only metadata from `retrieved`, so this stays out of trace files.
            "evidence": [
                {
                    "doc_id": r.get("doc_id"),
                    "section": r.get("section"),
                    "text": r.get("text"),
                }
                for r in out.get("retrieved") or []
                if r.get("text")
            ],
        }
        return FaqAnswer(
            reply + self._verifier.format_citations(enriched_citations),
            enriched_citations,
            available=True,
            meta=meta,
        )

    def answer(
        self,
        question: str,
        workspace_id: str,
        history: list[str],
        *,
        config: RunnableConfig | None = None,
    ) -> FaqAnswer:
        if self._factory is None:
            return FaqAnswer(NO_INFO_REPLY)
        try:
            agent = self._factory(workspace_id, None, self._llm)
            if config is not None and supports_kwarg(agent.answer, "config"):
                out = agent.answer(question, history, config=config)
            else:
                out = agent.answer(question, history)
        except Exception as exc:  # lỗi kho tri thức không được làm hỏng lượt chat
            logger.warning("UC-02 agent failed for %s: %s", workspace_id, exc, exc_info=True)
            return FaqAnswer(
                NO_INFO_REPLY,
                available=True,
                meta={"no_info": True, "reason": "agent_error", "error": type(exc).__name__},
            )
        citations = list(out.get("citations") or [])
        source_urls, show_quote_map = _resolve_citation_settings(workspace_id) if citations else ({}, {})
        return self._build_answer(out, source_urls, show_quote_map)

    async def aanswer(
        self,
        question: str,
        workspace_id: str,
        history: list[str],
        *,
        config: RunnableConfig | None = None,
    ) -> FaqAnswer:
        if self._factory is None:
            return FaqAnswer(NO_INFO_REPLY)
        try:
            agent = await asyncio.to_thread(self._factory, workspace_id, None, self._llm)
            aanswer_fn = getattr(agent, "aanswer", None)
            target_fn = aanswer_fn if aanswer_fn is not None else agent.answer
            if config is not None and supports_kwarg(target_fn, "config"):
                out = await acall_maybe_async(aanswer_fn, agent.answer, question, history, config=config)
            else:
                out = await acall_maybe_async(aanswer_fn, agent.answer, question, history)
        except Exception as exc:  # lỗi kho tri thức không được làm hỏng lượt chat
            logger.warning("UC-02 agent failed for %s: %s", workspace_id, exc, exc_info=True)
            return FaqAnswer(
                NO_INFO_REPLY,
                available=True,
                meta={"no_info": True, "reason": "agent_error", "error": type(exc).__name__},
            )
        citations = list(out.get("citations") or [])
        source_urls, show_quote_map = (
            await asyncio.to_thread(_resolve_citation_settings, workspace_id) if citations else ({}, {})
        )
        return self._build_answer(out, source_urls, show_quote_map)
