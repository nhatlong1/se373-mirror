"""Regression tests ensuring end-to-end FAQ and UC-03 turns read the memory checkpoint at most once."""

from __future__ import annotations

import asyncio
from typing import Any, cast
from unittest.mock import MagicMock, patch

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langgraph.checkpoint.sqlite import SqliteSaver
from orch_fakes import PROFILE, WS, FakeClassifier, FakeKB, intent

from agents.orchestrator import BizCareOrchestrator, FaqAnswerer
from agents.uc01_intent_extraction.workflow import UC01Workflow
from agents.uc03_agent.agent import UC03Agent
from memory.checkpoint import close_all_checkpointers
from memory.manager import ConversationMemoryManager
from memory.state import ConversationState
from memory.thread import build_thread_id


def _seed_history(memory: ConversationMemoryManager, session_id: str, turns: int = 3) -> None:
    messages: list[BaseMessage] = []
    for i in range(1, turns + 1):
        messages.append(HumanMessage(content=f"Khách hỏi lượt {i}"))
        messages.append(AIMessage(content=f"Dạ em hỗ trợ lượt {i} ạ."))
    memory.save_state(
        session_id,
        ConversationState(
            workspace_id=memory.workspace_id,
            conversation_id=session_id,
            primary_intent="faq",
            turn_count=turns,
        ),
        messages=messages,
    )


def test_faq_turn_reads_memory_checkpoint_at_most_once(tmp_path):
    """A full FAQ turn via BizCareOrchestrator.handle must invoke SqliteSaver.get_tuple at most once for memory."""
    session_id = "sess-faq-once"
    memory = ConversationMemoryManager(WS, db_path=tmp_path / "faq_mem.db")
    _seed_history(memory, session_id, turns=3)

    clf = FakeClassifier(intent(["pricing"]))
    uc01 = UC01Workflow(
        classifier=cast(Any, clf),
        profile_loader=lambda ws: PROFILE,
        ticket_creator=lambda *a: {"ok": True, "ticket_id": "TK1"},
    )
    traces: list[dict] = []
    orch = BizCareOrchestrator(
        WS,
        enable_reviewer=False,
        uc01=uc01,
        faq=FaqAnswerer(factory=FakeKB),
        memory=memory,
        trace_writer=lambda ws, record: traces.append(record),
    )

    memory_thread_id = build_thread_id(WS, session_id)
    orig_get_tuple = SqliteSaver.get_tuple
    memory_reads = 0

    def _counting_get_tuple(self, config):
        nonlocal memory_reads
        tid = (config.get("configurable") or {}).get("thread_id") if isinstance(config, dict) else None
        if tid == memory_thread_id:
            memory_reads += 1
        return orig_get_tuple(self, config)

    try:
        with patch.object(SqliteSaver, "get_tuple", _counting_get_tuple):
            res = orch.handle("Phí ship nội thành bao nhiêu?", session_id)

        assert res.handler == "uc02"
        assert "30.000đ" in res.reply
        assert res.is_resumed is True
        assert memory_reads <= 1, f"Expected at most 1 memory get_tuple call on FAQ turn, got {memory_reads}"
        assert memory_reads == 1

        # Verify turn was persisted to SQLite
        reloaded = memory.load_state(session_id)
        assert reloaded.turn_count == 4
        assert reloaded.primary_intent == "pricing"
    finally:
        orch.close()
        close_all_checkpointers()


def test_uc03_turn_reads_memory_checkpoint_at_most_once_and_sees_write_through_state(tmp_path):
    """A full UC-03 turn via BizCareOrchestrator.handle must invoke SqliteSaver.get_tuple at most once for memory."""
    session_id = "sess-uc03-once"
    memory = ConversationMemoryManager(WS, db_path=tmp_path / "uc03_mem.db")
    _seed_history(memory, session_id, turns=3)

    mock_llm = MagicMock()
    mock_bound = MagicMock()
    mock_llm.bind_tools.return_value = mock_bound
    mock_bound.invoke.return_value = AIMessage(
        content="Dạ tiệm hiện còn nhiều bó hoa hồng tươi ạ.",
        tool_calls=[],
    )

    clf = FakeClassifier(intent(["order_status"], {"order_id": "MM10131"}))
    uc01 = UC01Workflow(
        classifier=cast(Any, clf),
        profile_loader=lambda ws: PROFILE,
        ticket_creator=lambda *a: {"ok": True, "ticket_id": "TK1"},
    )
    traces: list[dict] = []
    shared_uc03: list[UC03Agent] = []

    def _uc03_factory(ws: str) -> UC03Agent:
        if not shared_uc03:
            shared_uc03.append(
                UC03Agent(
                    workspace_id=ws,
                    llm=mock_llm,
                    memory_manager=memory,
                    checkpointer=memory.checkpointer,
                )
            )
        return shared_uc03[0]

    orch = BizCareOrchestrator(
        WS,
        enable_reviewer=False,
        uc01=uc01,
        uc03_factory=_uc03_factory,
        memory=memory,
        trace_writer=lambda ws, record: traces.append(record),
    )

    memory_thread_id = build_thread_id(WS, session_id)
    orig_get_tuple = SqliteSaver.get_tuple
    memory_reads = 0

    def _counting_get_tuple(self, config):
        nonlocal memory_reads
        tid = (config.get("configurable") or {}).get("thread_id") if isinstance(config, dict) else None
        if tid == memory_thread_id:
            memory_reads += 1
        return orig_get_tuple(self, config)

    try:
        with patch.object(SqliteSaver, "get_tuple", _counting_get_tuple):
            res = orch.handle("Kiểm tra giúp mình đơn MM10131", session_id)

        assert res.handler == "uc03"
        assert "hoa hồng" in res.reply
        assert res.is_resumed is True
        assert memory_reads <= 1, f"Expected at most 1 memory get_tuple call on UC-03 turn, got {memory_reads}"
        assert memory_reads == 1

        # Verify updated state persisted to SQLite
        reloaded = memory.load_state(session_id)
        assert reloaded.turn_count == 4
    finally:
        for agent in shared_uc03:
            agent.close()
        orch.close()
        close_all_checkpointers()


def test_standalone_uc03_run_reads_memory_checkpoint_at_most_once(tmp_path):
    """Standalone UC03Agent.run collapses its load_state + has_state + load_messages reads into one get_tuple call."""
    session_id = "sess-uc03-standalone"
    memory = ConversationMemoryManager(WS, db_path=tmp_path / "uc03_standalone.db")
    _seed_history(memory, session_id, turns=2)

    mock_llm = MagicMock()
    mock_bound = MagicMock()
    mock_llm.bind_tools.return_value = mock_bound
    mock_bound.invoke.return_value = AIMessage(
        content="Dạ em có thể hỗ trợ anh/chị kiểm tra đơn hàng ạ.",
        tool_calls=[],
    )

    agent = UC03Agent(
        workspace_id=WS,
        llm=mock_llm,
        memory_manager=memory,
        checkpointer=memory.checkpointer,
    )

    memory_thread_id = build_thread_id(WS, session_id)
    orig_get_tuple = SqliteSaver.get_tuple
    memory_reads = 0

    def _counting_get_tuple(self, config):
        nonlocal memory_reads
        tid = (config.get("configurable") or {}).get("thread_id") if isinstance(config, dict) else None
        if tid == memory_thread_id:
            memory_reads += 1
        return orig_get_tuple(self, config)

    try:
        with patch.object(SqliteSaver, "get_tuple", _counting_get_tuple):
            out = agent.run("Xin chào", session_id=session_id)

        assert "hỗ trợ" in out["reply"]
        assert out["is_resumed"] is True
        assert memory_reads == 1, f"Expected 1 memory get_tuple call in standalone UC03Agent.run, got {memory_reads}"
    finally:
        agent.close()
        close_all_checkpointers()


def test_async_uc03_turn_reads_memory_checkpoint_at_most_once(tmp_path):
    """An async UC-03 turn via BizCareOrchestrator.ahandle must invoke SqliteSaver.get_tuple at most once for memory."""
    session_id = "sess-async-uc03-once"
    memory = ConversationMemoryManager(WS, db_path=tmp_path / "async_uc03_mem.db")
    _seed_history(memory, session_id, turns=3)

    mock_llm = MagicMock()
    mock_bound = MagicMock()
    mock_llm.bind_tools.return_value = mock_bound
    mock_bound.invoke.return_value = AIMessage(
        content="Dạ tiệm hiện còn nhiều bó hoa hồng tươi ạ.",
        tool_calls=[],
    )

    clf = FakeClassifier(intent(["order_status"], {"order_id": "MM10131"}))
    uc01 = UC01Workflow(
        classifier=cast(Any, clf),
        profile_loader=lambda ws: PROFILE,
        ticket_creator=lambda *a: {"ok": True, "ticket_id": "TK1"},
    )
    traces: list[dict] = []
    shared_uc03: list[UC03Agent] = []

    def _uc03_factory(ws: str) -> UC03Agent:
        if not shared_uc03:
            shared_uc03.append(
                UC03Agent(
                    workspace_id=ws,
                    llm=mock_llm,
                    memory_manager=memory,
                    checkpointer=memory.checkpointer,
                )
            )
        return shared_uc03[0]

    orch = BizCareOrchestrator(
        WS,
        enable_reviewer=False,
        uc01=uc01,
        uc03_factory=_uc03_factory,
        memory=memory,
        trace_writer=lambda ws, record: traces.append(record),
    )

    memory_thread_id = build_thread_id(WS, session_id)
    orig_get_tuple = SqliteSaver.get_tuple
    memory_reads = 0

    def _counting_get_tuple(self, config):
        nonlocal memory_reads
        tid = (config.get("configurable") or {}).get("thread_id") if isinstance(config, dict) else None
        if tid == memory_thread_id:
            memory_reads += 1
        return orig_get_tuple(self, config)

    try:
        with patch.object(SqliteSaver, "get_tuple", _counting_get_tuple):
            res = asyncio.run(orch.ahandle("Kiểm tra giúp mình đơn MM10131", session_id))

        assert res.handler == "uc03"
        assert "hoa hồng" in res.reply
        assert res.is_resumed is True
        assert memory_reads == 1, f"Expected 1 memory get_tuple call on async UC-03 turn, got {memory_reads}"

        reloaded = memory.load_state(session_id)
        assert reloaded.turn_count == 4
    finally:
        for agent in shared_uc03:
            agent.close()
        orch.close()
        close_all_checkpointers()
