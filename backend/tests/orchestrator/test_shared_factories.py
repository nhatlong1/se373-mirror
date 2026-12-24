"""Unit tests for shared production factories (build_reviewer, build_uc01_workflow) and eval wiring."""

from __future__ import annotations

from agents.orchestrator import BizCareOrchestrator, build_reviewer, build_uc01_workflow
from agents.orchestrator import graph as orch_graph
from agents.uc01_intent_extraction.tenant import load_profile
from agents.uc01_intent_extraction.workflow import UC01Workflow
from agents.uc08_reviewer import ReviewerAgent


def test_build_reviewer_defaults_deterministic(monkeypatch):
    monkeypatch.delenv("UC08_LLM_REVIEW", raising=False)
    reviewer = build_reviewer("an-nhien-clinic", llm=object())
    assert isinstance(reviewer, ReviewerAgent)
    assert reviewer.workspace_id == "an-nhien-clinic"
    assert reviewer.llm is None


def test_build_reviewer_respects_env_opt_in_and_explicit_override(monkeypatch):
    sentinel = object()
    monkeypatch.setenv("UC08_LLM_REVIEW", "true")

    # Uses caller-provided llm when UC08_LLM_REVIEW=true
    reviewer = build_reviewer("an-nhien-clinic", llm=sentinel)
    assert reviewer.llm is sentinel

    # Explicit enable_llm_review=False overrides env flag (used by --offline)
    offline_reviewer = build_reviewer("an-nhien-clinic", llm=sentinel, enable_llm_review=False)
    assert offline_reviewer.llm is None

    # Falls back to make_reviewer_llm() when no llm is supplied
    made = object()
    monkeypatch.setattr(orch_graph, "make_reviewer_llm", lambda: made)
    prod_reviewer = build_reviewer("an-nhien-clinic")
    assert prod_reviewer.llm is made


def test_build_uc01_workflow_defaults_and_overrides():
    wf = build_uc01_workflow()
    assert isinstance(wf, UC01Workflow)
    assert wf.profile_loader is load_profile

    custom_loader = lambda ws: load_profile(ws)  # noqa: E731
    wf_custom = build_uc01_workflow(profile_loader=custom_loader)
    assert wf_custom.profile_loader is custom_loader


def test_orchestrator_uses_shared_factories(monkeypatch):
    calls: list[str] = []
    real_build_reviewer = orch_graph.build_reviewer
    real_build_uc01 = orch_graph.build_uc01_workflow

    def _spy_reviewer(ws, **kw):
        calls.append(f"reviewer:{ws}")
        return real_build_reviewer(ws, **kw)

    def _spy_uc01(**kw):
        calls.append("uc01")
        return real_build_uc01(**kw)

    monkeypatch.delenv("UC08_LLM_REVIEW", raising=False)
    monkeypatch.setattr(orch_graph, "build_reviewer", _spy_reviewer)
    monkeypatch.setattr(orch_graph, "build_uc01_workflow", _spy_uc01)

    orch = BizCareOrchestrator("an-nhien-clinic")
    assert "reviewer:an-nhien-clinic" in calls
    _ = orch.uc01
    assert "uc01" in calls
