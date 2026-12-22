"""Wiring tests for running the UC-08 reviewer with an LLM in the chat workflow.

The production orchestrator must bind the reviewer LLM and hand the same model to the revision
loop, so a `revise` verdict is rewritten by the LLM instead of the deterministic repair path.
"""

from __future__ import annotations

from langchain_core.messages import AIMessage

import agents.orchestrator.graph as graph_module
from agents.orchestrator.graph import BizCareOrchestrator
from agents.uc08_reviewer import (
    ExtractedBrandVoiceRules,
    ReviewContext,
    ReviewerAgent,
    load_workspace_brand_voice,
    load_workspace_policy,
    run_review_loop,
)

WS = "moc-mien-florist"


class _FakeRevisionLLM:
    def __init__(self, reply: str) -> None:
        self.reply = reply
        self.calls: list[object] = []

    def invoke(self, messages, *_args, **_kwargs):  # noqa: ANN001, ANN002, ANN003
        self.calls.append(messages)
        return AIMessage(content=self.reply)


def test_orchestrator_defaults_to_deterministic_reviewer(monkeypatch):
    sentinel = object()
    monkeypatch.delenv("UC08_LLM_REVIEW", raising=False)
    monkeypatch.setattr(graph_module, "make_reviewer_llm", lambda: sentinel)

    orch = BizCareOrchestrator(WS, trace_writer=lambda _ws, _record: None)

    assert orch.reviewer.llm is None


def test_orchestrator_binds_reviewer_llm_when_opted_in(monkeypatch):
    sentinel = object()
    monkeypatch.setenv("UC08_LLM_REVIEW", "true")
    monkeypatch.setattr(graph_module, "make_reviewer_llm", lambda: sentinel)

    orch = BizCareOrchestrator(WS, trace_writer=lambda _ws, _record: None)

    assert orch.reviewer.llm is sentinel


def test_review_loop_uses_llm_revision_when_bound():
    llm_reply = "Dạ em xin ghi nhận yêu cầu và chuyển nhân viên hỗ trợ anh/chị ạ."
    llm = _FakeRevisionLLM(llm_reply)
    ctx = ReviewContext(
        workspace_id=WS,
        customer_message="Hoàn tiền ngay cho tôi!",
        draft="Dạ em cam kết sẽ hoàn tiền 100% ngay lập tức ạ.",
        policy=load_workspace_policy(WS),
        brand_voice=load_workspace_brand_voice(WS),
        extracted_brand_voice=ExtractedBrandVoiceRules(
            polite_words=["dạ", "em"],
            polite_phrases=["anh/chị"],
            forbidden_phrases=[],
            min_chars=15,
            max_chars=650,
        ),
    )

    trace = run_review_loop(ReviewerAgent(workspace_id=WS), ctx, max_rounds=2, llm=llm)

    assert len(llm.calls) == 1
    assert trace.final_verdict == "approve"
    assert trace.final_reply == llm_reply
    assert trace.rounds[0].review.verdict == "revise"
