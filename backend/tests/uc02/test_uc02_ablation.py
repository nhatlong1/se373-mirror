"""Unit tests for FaqAgent coalescing and max_chunks_per_doc ablation wiring."""

from __future__ import annotations

import pytest

from langchain_core.messages import AIMessage

from agents.uc02_faq.agent import FaqAgent, create
from services.knowledge.schemas import KnowledgeQueryResult, QueryStatus


class _OneShotSearchLLM:
    def __init__(self) -> None:
        self._step = 0

    def bind_tools(self, tools):
        return self

    def invoke(self, messages):
        if self._step == 0:
            self._step += 1
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "search_kb",
                        "args": {"query": "chính sách đổi trả"},
                        "id": "c1",
                    }
                ],
            )
        return AIMessage(content="", tool_calls=[])


class _RecordingRetriever:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    def query(
        self,
        workspace_id: str,
        query_text: str,
        top_k: int = 5,
        relevance_threshold: float = 0.25,
        *,
        coalesce: bool = True,
        max_chunks_per_doc: int = 2,
    ) -> KnowledgeQueryResult:
        self.calls.append(
            {
                "workspace_id": workspace_id,
                "query_text": query_text,
                "top_k": top_k,
                "relevance_threshold": relevance_threshold,
                "coalesce": coalesce,
                "max_chunks_per_doc": max_chunks_per_doc,
            }
        )
        return KnowledgeQueryResult(
            workspace_id=workspace_id,
            status=QueryStatus.INSUFFICIENT_KNOWLEDGE,
            relevance_threshold=relevance_threshold,
            chunks=[],
        )


def test_faq_agent_forwards_default_coalesce_and_max_chunks_per_doc() -> None:
    retriever = _RecordingRetriever()
    agent = FaqAgent("moc-mien-florist", llm=_OneShotSearchLLM(), retriever=retriever)

    agent.answer("Chính sách đổi trả là gì?")

    # Round-1 pre-seed + 1 scripted search_kb call both forward the ablation params.
    assert len(retriever.calls) == 2
    assert all(c["coalesce"] is True and c["max_chunks_per_doc"] == 3 for c in retriever.calls)


def test_faq_agent_forwards_coalesce_false() -> None:
    retriever = _RecordingRetriever()
    agent = FaqAgent(
        "moc-mien-florist",
        llm=_OneShotSearchLLM(),
        retriever=retriever,
        coalesce=False,
    )

    agent.answer("Chính sách đổi trả là gì?")

    assert len(retriever.calls) == 2
    assert all(c["coalesce"] is False and c["max_chunks_per_doc"] == 3 for c in retriever.calls)


def test_faq_agent_forwards_coalesce_true_max_chunks_one() -> None:
    retriever = _RecordingRetriever()
    agent = FaqAgent(
        "moc-mien-florist",
        llm=_OneShotSearchLLM(),
        retriever=retriever,
        coalesce=True,
        max_chunks_per_doc=1,
    )

    agent.answer("Chính sách đổi trả là gì?")

    assert len(retriever.calls) == 2
    assert all(c["coalesce"] is True and c["max_chunks_per_doc"] == 1 for c in retriever.calls)


def test_faq_agent_rejects_invalid_max_chunks_per_doc() -> None:
    retriever = _RecordingRetriever()
    with pytest.raises(ValueError, match="max_chunks_per_doc"):
        FaqAgent("moc-mien-florist", retriever=retriever, max_chunks_per_doc=0)


def test_create_factory_accepts_ablation_params() -> None:
    agent = create(
        "moc-mien-florist",
        "eval-ns",
        None,
        coalesce=False,
        max_chunks_per_doc=1,
    )
    assert agent.coalesce is False
    assert agent.max_chunks_per_doc == 1
