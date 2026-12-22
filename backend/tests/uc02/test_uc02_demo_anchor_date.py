"""Demo Anchor Date hook: resolved runtime date injected into the UC-02 FAQ agent context."""

from __future__ import annotations

from datetime import date

import pytest
from langchain_core.messages import AIMessage

from agents.uc02_faq.agent import FaqAgent
from core.config import ConfigError, current_date, demo_anchor_date
from services.knowledge.citation import FaqDraft
from services.knowledge.schemas import (
    ChunkMetadata,
    DocType,
    KnowledgeQueryResult,
    QueryStatus,
    RetrievedChunk,
)

WS = "iron-viet-fitness"


class _BoundLLM:
    """Single-round tool-calling adapter that searches once, then stops."""

    def __init__(self, parent: "_ScriptedLLM") -> None:
        self._parent = parent
        self._step = 0

    def invoke(self, messages):
        self._parent.search_calls.append(list(messages))
        if self._step == 0:
            self._step += 1
            return AIMessage(
                content="",
                tool_calls=[
                    {"name": "search_kb", "args": {"query": "khuyến mãi"}, "id": "call-1"}
                ],
            )
        return AIMessage(content="", tool_calls=[])


class _ScriptedLLM:
    """Fake LLM supporting bind_tools and with_structured_output(CitedAnswerDraft)."""

    def __init__(self, draft: dict) -> None:
        self.draft = draft
        self.search_calls: list[list] = []
        self.draft_calls: list[list] = []

    def bind_tools(self, tools):
        return _BoundLLM(self)

    def with_structured_output(self, schema):
        assert schema is FaqDraft
        return self

    def invoke(self, messages):
        self.draft_calls.append(list(messages))
        return FaqDraft.model_validate(self.draft)


class _ScriptedRetriever:
    """Fake retriever returning one promotion passage for any query."""

    def query(
        self,
        workspace_id: str,
        query_text: str,
        top_k: int = 5,
        relevance_threshold: float = 0.25,
        *,
        coalesce: bool = True,
        max_chunks_per_doc: int = 3,
    ) -> KnowledgeQueryResult:
        chunk = RetrievedChunk(
            similarity=0.9,
            fused_rank=0,
            chunk_metadata=ChunkMetadata(
                doc_id="promotions_current.pdf",
                content_sha256="sha-promotions",
                version=1,
                title="Chương trình khuyến mãi",
                doc_type=DocType.PDF,
                location="Khuyến mãi",
                heading_path=[],
                chunk_index=0,
                chunk_count=1,
                embedding_model="fake-embed",
                indexed_at="2026-10-19T00:00:00Z",
                page_content="KM-01: Thời gian 01/10/2026 – 30/11/2026.",
            ),
        )
        return KnowledgeQueryResult(
            workspace_id=workspace_id,
            status=QueryStatus.RETRIEVED,
            relevance_threshold=relevance_threshold,
            chunks=[chunk],
        )


def _faq_answer_prompts() -> tuple[str, str]:
    """Run FaqAgent.answer and return (search_system_prompt, draft_system_prompt)."""
    llm = _ScriptedLLM(
        {
            "answerable": True,
            "answer": "Dạ khuyến mãi KM-01 áp dụng từ 01/10/2026 đến 30/11/2026 ạ.",
            "citations": [
                {"source": 1, "quote": "KM-01: Thời gian 01/10/2026 – 30/11/2026."}
            ],
        }
    )
    faq = FaqAgent(
        WS,
        None,
        llm,
        retriever=_ScriptedRetriever(),
        business_name="Iron Việt Fitness",
        relevance_threshold=0.05,
    )
    out = faq.answer("Khuyến mãi KM-01 còn hiệu lực không?", [])
    assert out["no_info"] is False
    assert llm.search_calls, "retrieval LLM was not called"
    assert llm.draft_calls, "drafting LLM was not called"
    search_system = next(
        str(msg.content) for msg in llm.search_calls[0] if msg.type == "system"
    )
    draft_system = next(
        str(content) for role, content in llm.draft_calls[0] if role == "system"
    )
    return search_system, draft_system


def test_faq_agent_context_uses_configured_demo_anchor_date(monkeypatch):
    monkeypatch.setenv("DEMO_ANCHOR_DATE", "2026-10-19")
    search_prompt, draft_prompt = _faq_answer_prompts()
    assert "2026-10-19" in search_prompt
    assert "2026-10-19" in draft_prompt


def test_faq_agent_context_defaults_to_system_date_when_anchor_unset(monkeypatch):
    monkeypatch.delenv("DEMO_ANCHOR_DATE", raising=False)
    expected = date.today().isoformat()
    search_prompt, draft_prompt = _faq_answer_prompts()
    assert expected in search_prompt
    assert expected in draft_prompt


def test_faq_agent_invalid_demo_anchor_date_raises_config_error(monkeypatch):
    monkeypatch.setenv("DEMO_ANCHOR_DATE", "19/10/2026")
    llm = _ScriptedLLM(
        {
            "answerable": True,
            "answer": "Dạ có ạ.",
            "citations": [{"source": 1, "quote": "KM-01"}],
        }
    )
    faq = FaqAgent(
        WS,
        None,
        llm,
        retriever=_ScriptedRetriever(),
        business_name="Iron Việt Fitness",
        relevance_threshold=0.05,
    )
    with pytest.raises(ConfigError):
        faq.answer("Khuyến mãi KM-01 còn hiệu lực không?", [])
    assert llm.search_calls == []
    assert llm.draft_calls == []


def test_demo_anchor_date_blank_falls_back_to_none(monkeypatch):
    monkeypatch.setenv("DEMO_ANCHOR_DATE", "   ")
    assert demo_anchor_date() is None
    assert current_date() == date.today()


def test_demo_anchor_date_invalid_raises_config_error(monkeypatch):
    monkeypatch.setenv("DEMO_ANCHOR_DATE", "19/10/2026")
    with pytest.raises(ConfigError):
        demo_anchor_date()


def test_citation_verifier_allows_current_date_but_rejects_non_date_same_number(monkeypatch):
    monkeypatch.setenv("DEMO_ANCHOR_DATE", "2026-10-19")
    ok_llm = _ScriptedLLM(
        {
            "answerable": True,
            "answer": "Hôm nay ngày 19/10/2026, khuyến mãi KM-01 đang áp dụng từ 01/10/2026 đến 30/11/2026 ạ.",
            "citations": [
                {"source": 1, "quote": "KM-01: Thời gian 01/10/2026 – 30/11/2026."}
            ],
        }
    )
    faq = FaqAgent(
        WS,
        None,
        ok_llm,
        retriever=_ScriptedRetriever(),
        business_name="Iron Việt Fitness",
        relevance_threshold=0.05,
    )
    out = faq.answer("Khuyến mãi KM-01 còn hiệu lực không?", [])
    assert out["no_info"] is False
    assert "19/10/2026" in out["reply"]

    bad_llm = _ScriptedLLM(
        {
            "answerable": True,
            "answer": "Hôm nay ngày 19/10/2026, khuyến mãi KM-01 giảm 19% đến 30/11/2026 ạ.",
            "citations": [
                {"source": 1, "quote": "KM-01: Thời gian 01/10/2026 – 30/11/2026."}
            ],
        }
    )
    bad_faq = FaqAgent(
        WS,
        None,
        bad_llm,
        retriever=_ScriptedRetriever(),
        business_name="Iron Việt Fitness",
        relevance_threshold=0.05,
    )
    bad_out = bad_faq.answer("Khuyến mãi KM-01 còn hiệu lực không?", [])
    assert bad_out["no_info"] is True
    assert bad_out["reason"] == "validation_failed"


def test_current_date_mask_does_not_corrupt_cited_doc_dates():
    from services.knowledge.citation import unsupported_numbers

    # All supported formats of current_date are allowed
    for expr in (
        "22/12",
        "22/12/2026",
        "2026-12-22",
        "Ngày 22 tháng 12",
        "22.12.2026",
        "22/12/26",
        "tháng 12/2026",
        "năm 2026",
    ):
        assert unsupported_numbers(
            f"Hôm nay {expr}, áp dụng bình thường.",
            ["Áp dụng bình thường."],
            current_date="2026-12-22",
        ) == [], f"expected {expr!r} to be allowed"

    # Wrong day/year still flagged
    assert unsupported_numbers(
        "Hạn 23/12/2026.", ["Áp dụng."], current_date="2026-12-22"
    ) == ["12", "2026", "23"]
    assert unsupported_numbers(
        "Áp dụng ngày 22 tháng 12 năm 2025.", ["Áp dụng."], current_date="2026-12-22"
    ) == ["12", "2025", "22"]

    # Cited doc dates sharing day/month substring are untouched
    assert unsupported_numbers(
        "Hôm nay 1/10/2026, chương trình áp dụng đến 21/10/2026.",
        ["Chương trình áp dụng đến 21/10/2026."],
        current_date="2026-10-01",
    ) == []
