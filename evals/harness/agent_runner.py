"""Run the real UC03Agent (one message = one turn) on an isolated World, with simulated server restarts."""

from __future__ import annotations

import os
from contextlib import contextmanager
from typing import Any

from evals.harness.world import World


@contextmanager
def isolated_env(world: World, *, disable_human_review: bool = False):
    """Everything the agent writes to disk (checkpoints, traces, audit) goes into the case's temp folder."""
    keys = {
        "LOCAL_TRACE_DIR": world.tmp / "traces",
        "CHECKPOINT_DIR": world.tmp / "checkpoints",
        "AUDIT_DIR": world.tmp / "audit",
    }
    if disable_human_review:
        keys["HUMAN_REVIEW_ENABLED"] = "false"
    old = {k: os.environ.get(k) for k in keys}
    for k, v in keys.items():
        if isinstance(v, os.PathLike):
            v.mkdir(parents=True, exist_ok=True)
        os.environ[k] = str(v)
    try:
        yield
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


class AgentHarness:
    def __init__(self, world: World, model, compaction_threshold: int | None = None):
        self.world, self.model, self.threshold = world, model, compaction_threshold
        self.agent = None
        self.restart()

    def restart(self) -> None:
        """Simulate a server restart: close the checkpoint connection and build a new agent from the SQLite file."""
        from agents.uc03_agent.agent import UC03Agent
        from memory.checkpoint import close_checkpointer
        from memory.manager import ConversationMemoryManager

        close_checkpointer(self.world.workspace)
        mgr = ConversationMemoryManager(self.world.workspace, db_path=self.world.memory_db())
        self.agent = UC03Agent(
            self.world.workspace,
            llm=self.model,
            service=self.world.service,
            memory_manager=mgr,
            ticket_service=self.world.tickets,
            compaction_threshold=self.threshold,
        )

    def say(self, text: str, conversation_id: str, turn_id: int = 1) -> dict[str, Any]:
        return self.agent.run(text, session_id=conversation_id, turn_id=turn_id)

    def state(self, conversation_id: str):
        return self.agent.memory.load_state(conversation_id)

    def close(self) -> None:
        from memory.checkpoint import close_checkpointer

        close_checkpointer(self.world.workspace)


class OrchestratorHarness:
    """Run full BizCareOrchestrator (UC-01 -> UC-02 / UC-03 / multi_intent -> UC-08 -> UC-06) on World."""

    def __init__(
        self,
        world: World,
        model,
        compaction_threshold: int | None = None,
        faq_factory: Any = None,
    ):
        self.world, self.model, self.threshold = world, model, compaction_threshold
        self.faq_factory = faq_factory
        self.orch = None
        self._reviews = None
        self.traces: list[dict[str, Any]] = []
        self.restart()

    def restart(self) -> None:
        from agents.orchestrator import BizCareOrchestrator, FaqAnswerer
        from agents.orchestrator.review_store import ReviewStore
        from agents.orchestrator.uc02 import load_uc02_factory
        from agents.uc01_intent_extraction.classifier import IntentClassifier
        from agents.uc01_intent_extraction.tenant import TenantProfile
        from agents.uc01_intent_extraction.workflow import UC01Workflow
        from agents.uc03_agent.agent import UC03Agent
        from agents.uc08_reviewer import ReviewerAgent
        from memory.customer_profile import CustomerProfileStore
        from memory.manager import ConversationMemoryManager

        self.close()
        mgr = ConversationMemoryManager(self.world.workspace, db_path=self.world.memory_db())
        profile_store = CustomerProfileStore(self.world.tmp / "customer_profiles.db")
        profile = TenantProfile.from_meta(self.world.service.workspace.meta)
        uc01 = UC01Workflow(
            classifier=IntentClassifier(client=self.model),
            profile_loader=lambda _ws: profile,
        )
        uc02_factory = self.faq_factory if self.faq_factory is not None else load_uc02_factory()
        faq = (
            FaqAnswerer(factory=uc02_factory, llm=self.model) if uc02_factory is not None else FaqAnswerer(factory=None)
        )
        self._reviews = ReviewStore(self.world.tmp / "reviews.db")
        self.orch = BizCareOrchestrator(
            self.world.workspace,
            enable_reviewer=True,
            reviewer=ReviewerAgent(workspace_id=self.world.workspace, llm=None),
            uc01=uc01,
            uc03_factory=lambda _ws: UC03Agent(
                self.world.workspace,
                llm=self.model,
                service=self.world.service,
                memory_manager=mgr,
                ticket_service=self.world.tickets,
                compaction_threshold=self.threshold,
                profile_store=profile_store,
            ),
            faq=faq,
            memory=mgr,
            reviews=self._reviews,
            trace_writer=lambda _ws, rec: self.traces.append(rec),
        )

    def say(self, text: str, conversation_id: str, turn_id: int = 1) -> dict[str, Any]:
        before = len(self.traces)
        res = self.orch.handle(text, session_id=conversation_id)
        trace = self.traces[-1] if len(self.traces) > before else {}
        return {
            "reply": res.reply,
            "handler": res.handler,
            "intent": res.intent,
            "tool_calls_count": res.tool_calls_count,
            "trace": trace,
        }

    def state(self, conversation_id: str):
        return self.orch.memory.load_state(conversation_id)

    def close(self) -> None:
        from memory.checkpoint import close_checkpointer

        if self._reviews is not None:
            try:
                self._reviews._conn.close()
            except Exception:  # noqa: BLE001, S110
                pass
            self._reviews = None
        close_checkpointer(self.world.workspace)
