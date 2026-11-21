"""Tests for Knowledge Service logging severity policy across embedder, admission, pipeline, and service."""

from __future__ import annotations

import asyncio
import logging
from unittest.mock import MagicMock

import httpx
import pytest

from services.knowledge.admission import AdmissionGate, QueueFullError
from services.knowledge.embedder import KnowledgeEmbedder
from services.knowledge.pipeline import IngestionPipeline
from services.knowledge.schemas import DocumentState, OperationStage
from services.knowledge.service import KnowledgeService


def test_embedder_logs_warning_on_template_fallback_and_retryable_http(
    caplog: pytest.LogCaptureFixture,
):
    """Template formatting fallback and 429/5xx HTTP responses emit WARNING."""
    embedder = KnowledgeEmbedder(
        endpoint_url="http://mock-host:8980",
        model_name="mock-model",
        use_task_prompting=True,
        indexing_prompt="bad {unknown_key} {content}",
        task_prompts={"search": "bad {unknown_key} {query}"},
        sparse_model=MagicMock(),
    )

    with caplog.at_level(logging.WARNING, logger="services.knowledge.embedder"):
        caplog.clear()
        assert embedder._format_indexing_texts(["hello"]) == ["hello"]
        assert embedder._format_query_text("q", "search") == "q"
        resp = httpx.Response(
            status_code=503,
            request=httpx.Request("POST", "http://mock-host:8980/embeddings"),
        )
        embedder._on_http_response(resp)
        warn_msgs = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
        assert len(warn_msgs) >= 3
        assert any("503" in m and "mock-host:8980" in m for m in warn_msgs)


def test_embedder_logs_error_on_client_failure(caplog: pytest.LogCaptureFixture):
    """Embedder logs ERROR with exc_info when underlying embedding call fails."""
    embedder = KnowledgeEmbedder(
        endpoint_url="http://mock-host:8980",
        model_name="mock-model",
        sparse_model=MagicMock(),
    )
    embedder._client = MagicMock()
    embedder._client.embed_query.side_effect = RuntimeError("upstream down")

    with caplog.at_level(logging.ERROR, logger="services.knowledge.embedder"):
        caplog.clear()
        with pytest.raises(RuntimeError, match="upstream down"):
            embedder.embed_query("test query")
        err_records = [r for r in caplog.records if r.levelno == logging.ERROR]
        assert len(err_records) == 1
        assert err_records[0].exc_info is not None


def test_admission_gate_logs_warning_on_queue_full_and_debug_on_acquire(
    caplog: pytest.LogCaptureFixture,
):
    """QueueFullError emits WARNING; normal acquire/release emits DEBUG only."""

    async def _run() -> None:
        gate = AdmissionGate(global_limit=5, ws_limit=5, queue_limit=1)
        entered = asyncio.Event()
        release = asyncio.Event()

        async def holder() -> None:
            async with gate.admit("ws-adm", "doc.md"):
                entered.set()
                await release.wait()

        async def waiter() -> None:
            async with gate.admit("ws-adm", "doc.md"):
                pass

        t_hold = asyncio.create_task(holder())
        await asyncio.wait_for(entered.wait(), timeout=2.0)
        t_wait = asyncio.create_task(waiter())
        await asyncio.sleep(0.02)
        try:
            with pytest.raises(QueueFullError):
                await asyncio.wait_for(gate.acquire("ws-adm", "doc.md"), timeout=2.0)
        finally:
            release.set()
            await asyncio.wait_for(t_hold, timeout=2.0)
            await asyncio.wait_for(t_wait, timeout=2.0)

    with caplog.at_level(logging.DEBUG, logger="services.knowledge.admission"):
        caplog.clear()
        asyncio.run(_run())
        info_msgs = [r for r in caplog.records if r.levelno == logging.INFO]
        warn_msgs = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
        debug_msgs = [r.getMessage() for r in caplog.records if r.levelno == logging.DEBUG]
        assert info_msgs == []
        assert len(warn_msgs) == 1
        assert "doc.md" in warn_msgs[0]
        assert "ws-adm" in warn_msgs[0]
        assert len(debug_msgs) >= 1


def test_pipeline_fail_exc_info_captured(caplog: pytest.LogCaptureFixture):
    """IngestionPipeline._fail includes exc_info=True when given an Exception."""
    pipe = IngestionPipeline(
        document_store=MagicMock(),
        vector_store=MagicMock(),
        embedder=MagicMock(),
    )
    with caplog.at_level(logging.ERROR, logger="services.knowledge.pipeline"):
        caplog.clear()
        try:
            raise ValueError("parse crash")
        except ValueError as err:
            pipe._fail(
                "doc.md",
                "ERR",
                "failed",
                failed_stage=OperationStage.ACCEPTED,
                doc_state=DocumentState.STORED,
                version=1,
                exc=err,
            )
        err_records = [r for r in caplog.records if r.levelno == logging.ERROR]
        assert len(err_records) == 1
        assert err_records[0].exc_info is not None


def test_knowledge_service_reconcile_logs_info_summary(
    caplog: pytest.LogCaptureFixture,
):
    """KnowledgeService.reconcile emits an INFO summary upon completion."""
    doc_store = MagicMock()
    doc_store.list_workspaces.return_value = ["ws-rec"]
    doc_store.rebuild_index.return_value = MagicMock(documents=[])
    pipeline = MagicMock(
        dry_run=False,
        document_store=doc_store,
        vector_store=MagicMock(),
        embedder=MagicMock(),
    )
    svc = KnowledgeService(
        pipeline=pipeline,
        retriever=MagicMock(),
    )
    try:
        with caplog.at_level(logging.INFO, logger="services.knowledge.service"):
            caplog.clear()
            summary = asyncio.run(svc.reconcile())
            assert summary["workspaces"] == ["ws-rec"]
            info_msgs = [r.getMessage() for r in caplog.records if r.levelno == logging.INFO]
            assert any("reconcil" in m.lower() and "1" in m for m in info_msgs)
    finally:
        svc.executor.shutdown(wait=False)
