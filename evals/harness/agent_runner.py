"""Run the real UC03Agent (one message = one turn) on an isolated World, with simulated server restarts."""

from __future__ import annotations

import os
from contextlib import contextmanager
from typing import Any

from evals.harness.world import World


@contextmanager
def isolated_env(world: World):
    """Everything the agent writes to disk (checkpoints, traces, audit) goes into the case's temp folder."""
    keys = {"LOCAL_TRACE_DIR": world.tmp / "traces", "CHECKPOINT_DIR": world.tmp / "checkpoints", "AUDIT_DIR": world.tmp / "audit"}
    old = {k: os.environ.get(k) for k in keys}
    for k, v in keys.items():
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
        from memory.checkpoint import close_checkpointer
        from memory.manager import ConversationMemoryManager

        from agents.uc03_agent.agent import UC03Agent

        close_checkpointer(self.world.workspace)
        mgr = ConversationMemoryManager(self.world.workspace, db_path=self.world.memory_db())
        self.agent = UC03Agent(self.world.workspace, llm=self.model, service=self.world.service, memory_manager=mgr, ticket_service=self.world.tickets, compaction_threshold=self.threshold)

    def say(self, text: str, conversation_id: str, turn_id: int = 1) -> dict[str, Any]:
        return self.agent.run(text, session_id=conversation_id, turn_id=turn_id)

    def state(self, conversation_id: str):
        return self.agent.memory.load_state(conversation_id)

    def close(self) -> None:
        from memory.checkpoint import close_checkpointer

        close_checkpointer(self.world.workspace)
