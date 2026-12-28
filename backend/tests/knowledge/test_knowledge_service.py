"""Unit and integration tests for the unified KnowledgeService domain class."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from services.knowledge.admission import AdmissionGate, QueueFullError
from services.knowledge.operations import OperationsRegistry
from services.knowledge.pipeline import IngestionPipeline
from services.knowledge.schemas import (
    DirectoryIndex,
    DocType,
    DocumentIngestionStatus,
    DocumentManifest,
    DocumentMetadata,
    DocumentState,
    IndexDocumentEntry,
    IngestionStatus,
    OperationHandle,
    OperationKind,
    OperationStage,
    OperationStatus,
)
from services.knowledge.service import KnowledgeService


@pytest.fixture
def mock_document_store() -> MagicMock:
    """Provide a mock DocumentStore returning valid domain models."""
    store = MagicMock()
    store.get_doc_key.side_effect = lambda doc_id: f"key_{doc_id}"
    store.get_index.return_value = DirectoryIndex(
        workspace_id="ws-test",
        updated_at="2026-11-07T00:00:00Z",
        documents=[
            IndexDocumentEntry(
                doc_id="doc1.md",
                doc_key="key_doc1.md",
                active_version=1,
                latest_version=1,
                state=DocumentState.ACTIVE,
                updated_at="2026-11-07T00:00:00Z",
            )
        ],
    )
    store.get_manifest.return_value = DocumentManifest(
        workspace_id="ws-test",
        doc_id="doc1.md",
        doc_key="key_doc1.md",
        doc_type=DocType.MARKDOWN,
        state=DocumentState.ACTIVE,
        latest_version=1,
        latest_sha256="abc123hash",
        active_version=1,
        active_sha256="abc123hash",
        indexed_version=1,
        created_at="2026-11-07T00:00:00Z",
        updated_at="2026-11-07T00:00:00Z",
    )
    store.get_version_metadata.return_value = DocumentMetadata(
        doc_id="doc1.md",
        doc_key="key_doc1.md",
        version=1,
        filename="doc1.md",
        doc_type=DocType.MARKDOWN,
        title="Doc 1",
        size_bytes=100,
        sha256="abc123hash",
        content_key="documents/key_doc1.md/versions/000001/content",
        created_at="2026-11-07T00:00:00Z",
        created_by="tester",
    )
    store.list_version_metadata.return_value = [store.get_version_metadata.return_value]
    store.read_version_content.return_value = b"# Sample Content"
    return store


@pytest.fixture
def mock_pipeline(mock_document_store: MagicMock) -> MagicMock:
    """Provide a mock IngestionPipeline returning successful statuses and updating reporters."""
    pipeline = MagicMock(spec=IngestionPipeline)
    pipeline.dry_run = False
    pipeline.document_store = mock_document_store
    pipeline.vector_store = MagicMock()
    pipeline.embedder = MagicMock()

    def fake_ingest(
        file_path,
        workspace_id,
        actor,
        ingestion_root,
        reporter=None,
        source_url=None,
        show_quote=None,
        *,
        update_index=True,
        index_entry_collector=None,
    ):
        if reporter:
            reporter.report_terminal(
                OperationStatus.SUCCEEDED,
                stage=OperationStage.ACTIVE,
                doc_state=DocumentState.ACTIVE,
                version=1,
            )
        return DocumentIngestionStatus(
            doc_id="test.md",
            uri="documents/key_test.md",
            status=IngestionStatus.ACTIVE,
            chunks_count=2,
        )

    def fake_reindex(workspace_id, doc_id, actor="system", reporter=None):
        if reporter:
            reporter.report_terminal(
                OperationStatus.SUCCEEDED,
                stage=OperationStage.ACTIVE,
                doc_state=DocumentState.ACTIVE,
                version=1,
            )
        return DocumentIngestionStatus(
            doc_id=doc_id,
            uri="documents/key_test.md",
            status=IngestionStatus.ACTIVE,
            chunks_count=2,
        )

    def fake_rollback(workspace_id, doc_id, target_version, actor="system", reason="", reporter=None):
        if reporter:
            reporter.report_terminal(
                OperationStatus.SUCCEEDED,
                stage=OperationStage.ACTIVE,
                doc_state=DocumentState.ACTIVE,
                version=target_version,
            )
        return DocumentIngestionStatus(
            doc_id=doc_id,
            uri="documents/key_test.md",
            status=IngestionStatus.ACTIVE,
            chunks_count=2,
        )

    def fake_retract(workspace_id, doc_id, actor="system", reason="", reporter=None):
        if reporter:
            reporter.report_terminal(
                OperationStatus.SUCCEEDED,
                stage=OperationStage.RETRACTED,
                doc_state=DocumentState.RETRACTED,
            )
        return DocumentIngestionStatus(
            doc_id=doc_id,
            uri="documents/key_test.md",
            status=IngestionStatus.RETRACTED,
            chunks_count=0,
        )

    def fake_delete(workspace_id, doc_id, actor="system", reason="", reporter=None):
        if reporter:
            reporter.report_terminal(
                OperationStatus.SUCCEEDED,
                stage=OperationStage.DELETED,
                doc_state=DocumentState.DELETED,
            )
        return DocumentIngestionStatus(
            doc_id=doc_id,
            uri="documents/key_test.md",
            status=IngestionStatus.DELETED,
            chunks_count=0,
        )

    pipeline.ingest.side_effect = fake_ingest
    pipeline.reindex.side_effect = fake_reindex
    pipeline.rollback.side_effect = fake_rollback
    pipeline.retract.side_effect = fake_retract
    pipeline.delete.side_effect = fake_delete
    return pipeline


@pytest.mark.asyncio
async def test_knowledge_service_lifecycle_and_threadpool():
    """Verify KnowledgeService manages dedicated ThreadPoolExecutor with proper sizing and prefix."""
    gate = AdmissionGate(
        global_limit=12,
        ws_limit=6,
        queue_limit=3,
        embed_limit=4,
    )
    service = KnowledgeService(gate=gate)
    assert isinstance(service.executor, ThreadPoolExecutor)
    # Capacity must be max(G, 10) = max(12, 10) = 12
    assert service.executor._max_workers == 12
    assert service.executor._thread_name_prefix == "kb-worker"
    assert service.gate.global_limit == 12
    assert service.gate.embed_limit == 4
    assert service.embedder.slot_gate.capacity == 4
    assert isinstance(service.operations, OperationsRegistry)

    await service.close()


@pytest.mark.asyncio
async def test_knowledge_service_default_dependencies():
    """Verify KnowledgeService initializes default gate, pipeline, and pool when omitted."""
    async with KnowledgeService() as service:
        assert isinstance(service.gate, AdmissionGate)
        assert service.gate.global_limit == 10
        assert service.gate.embed_limit == 2
        assert service.executor._max_workers == 10
        assert service.embedder.slot_gate.capacity == 2


@pytest.mark.asyncio
async def test_knowledge_service_context_manager():
    """Verify KnowledgeService supports async context manager protocol."""
    gate = AdmissionGate(global_limit=5)
    async with KnowledgeService(gate=gate) as service:
        assert service.executor._max_workers == 10  # max(5, 10) = 10


@pytest.mark.asyncio
async def test_ingest_file_dispatches_to_worker_pool_and_updates_registry(
    tmp_path: Path, mock_pipeline: MagicMock, monkeypatch: pytest.MonkeyPatch
):
    """Verify ingest_file immediately returns OperationHandle and worker executes pipeline in pool."""
    monkeypatch.setenv("KB_INGEST_ROOT_DIR", str(tmp_path))
    ws_root = tmp_path / "ws-test"
    ws_root.mkdir()
    test_file = ws_root / "guide.md"
    test_file.write_text("# Test Guide", encoding="utf-8")

    gate = AdmissionGate(global_limit=5, ws_limit=2, queue_limit=2)
    async with KnowledgeService(
        pipeline=mock_pipeline,
        gate=gate,
    ) as service:
        handle = await service.ingest_file(
            workspace_id="ws-test",
            file_path=test_file,
            actor="tester",
            ingestion_root=ws_root,
        )

        assert isinstance(handle, OperationHandle)
        assert handle.kind == OperationKind.INGEST
        assert handle.workspace_id == "ws-test"
        assert handle.doc_id == "guide.md"
        assert handle.status == OperationStatus.QUEUED

        # Allow background worker to complete
        await asyncio.sleep(0.05)

        # Verify pipeline.ingest was invoked
        mock_pipeline.ingest.assert_called_once()
        args, _ = mock_pipeline.ingest.call_args
        assert args[0] == test_file.resolve()
        assert args[1] == "ws-test"
        assert args[2] == "tester"
        assert args[3] == ws_root.resolve()

        # Verify operation registry snapshot updated to terminal state
        op_event = service.get_operation(handle.op_id)
        assert op_event is not None
        assert op_event.status == OperationStatus.SUCCEEDED
        assert op_event.doc_state == DocumentState.ACTIVE


@pytest.mark.asyncio
async def test_discrete_operations_dispatch(mock_pipeline: MagicMock):
    """Verify reindex, rollback, retract, and delete dispatch through admission and update registry."""
    gate = AdmissionGate(global_limit=5)
    async with KnowledgeService(
        pipeline=mock_pipeline,
        gate=gate,
    ) as service:
        # Reindex
        h_reindex = await service.reindex("ws-test", "guide.md", actor="tester")
        assert h_reindex.kind == OperationKind.INDEX
        await asyncio.sleep(0.05)
        mock_pipeline.reindex.assert_called_once()
        assert mock_pipeline.reindex.call_args.args[0] == "ws-test"
        assert mock_pipeline.reindex.call_args.args[1] == "guide.md"
        assert mock_pipeline.reindex.call_args.kwargs["actor"] == "tester"
        op_reindex = service.get_operation(h_reindex.op_id)
        assert op_reindex is not None
        assert op_reindex.status == OperationStatus.SUCCEEDED

        # Rollback
        h_rollback = await service.rollback("ws-test", "guide.md", target_version=1, actor="tester")
        assert h_rollback.kind == OperationKind.ROLLBACK
        await asyncio.sleep(0.05)
        mock_pipeline.rollback.assert_called_once()
        assert mock_pipeline.rollback.call_args.kwargs["actor"] == "tester"
        op_rollback = service.get_operation(h_rollback.op_id)
        assert op_rollback is not None
        assert op_rollback.status == OperationStatus.SUCCEEDED

        # Retract
        h_retract = await service.retract("ws-test", "guide.md", actor="tester")
        assert h_retract.kind == OperationKind.RETRACT
        await asyncio.sleep(0.05)
        mock_pipeline.retract.assert_called_once()
        assert mock_pipeline.retract.call_args.kwargs["actor"] == "tester"
        op_retract = service.get_operation(h_retract.op_id)
        assert op_retract is not None
        assert op_retract.status == OperationStatus.SUCCEEDED

        # Delete
        h_delete = await service.delete("ws-test", "guide.md", actor="tester")
        assert h_delete.kind == OperationKind.DELETE
        await asyncio.sleep(0.05)
        mock_pipeline.delete.assert_called_once()
        assert mock_pipeline.delete.call_args.kwargs["actor"] == "tester"
        op_delete = service.get_operation(h_delete.op_id)
        assert op_delete is not None
        assert op_delete.status == OperationStatus.SUCCEEDED


@pytest.mark.asyncio
async def test_queue_full_fast_fails_with_queue_full_error(
    tmp_path: Path, mock_pipeline: MagicMock, monkeypatch: pytest.MonkeyPatch
):
    """Submissions to saturated document queue or workspace queue fast-fail with QueueFullError."""
    monkeypatch.setenv("KB_INGEST_ROOT_DIR", str(tmp_path))
    ws_root = tmp_path / "ws-full"
    ws_root.mkdir()
    test_file = ws_root / "saturated.md"
    test_file.write_text("# Saturated", encoding="utf-8")

    # Queue limit Q=1, Workspace limit W=1
    gate = AdmissionGate(global_limit=5, ws_limit=1, queue_limit=1)

    async with KnowledgeService(
        pipeline=mock_pipeline,
        gate=gate,
    ) as service:
        # Manually occupy active doc and queue slot
        await gate.acquire("ws-full", "saturated.md")
        # Enqueue 1 waiter (reaching Q=1)
        waiter_task = asyncio.create_task(gate.acquire("ws-full", "saturated.md"))
        await asyncio.sleep(0.01)

        # Next submission for this document must raise QueueFullError immediately
        with pytest.raises(QueueFullError) as exc_info:
            await service.ingest_file(
                workspace_id="ws-full",
                file_path=test_file,
                ingestion_root=ws_root,
            )
        assert exc_info.value.workspace_id == "ws-full"
        assert exc_info.value.doc_id == "saturated.md"
        assert exc_info.value.limit == 1

        # Clean up
        waiter_task.cancel()
        gate.release("ws-full", "saturated.md")


@pytest.mark.asyncio
async def test_read_operations_bypass_admission_gate(mock_pipeline: MagicMock, mock_document_store: MagicMock):
    """Read operations (list_documents, get_document, list_versions, read_version) bypass AdmissionGate."""
    gate = MagicMock(spec=AdmissionGate)
    gate.global_limit = 10
    gate.embed_limit = 2

    async with KnowledgeService(
        pipeline=mock_pipeline,
        gate=gate,
    ) as service:
        # 1. list_documents
        index = await service.list_documents("ws-test")
        assert isinstance(index, DirectoryIndex)
        assert len(index.documents) == 1
        assert index.documents[0].doc_id == "doc1.md"
        mock_document_store.get_index.assert_called_once_with("ws-test")

        # 2. get_document
        manifest = await service.get_document("ws-test", "doc1.md")
        assert isinstance(manifest, DocumentManifest)
        assert manifest.doc_id == "doc1.md"
        mock_document_store.get_manifest.assert_called_once_with("ws-test", "key_doc1.md")

        # 3. list_versions (with and without pre-fetched manifest)
        versions = await service.list_versions("ws-test", "doc1.md")
        assert len(versions) == 1
        assert versions[0].version == 1

        mock_document_store.get_manifest.reset_mock()
        versions_with_manifest = await service.list_versions("ws-test", "doc1.md", manifest=manifest)
        assert len(versions_with_manifest) == 1
        mock_document_store.get_manifest.assert_not_called()
        mock_document_store.list_version_metadata.assert_called_with(
            "ws-test",
            "key_doc1.md",
            1,
            check_bucket=False,
        )

        # 4. read_version
        content = await service.read_version("ws-test", "doc1.md", version=1)
        assert content == b"# Sample Content"
        mock_document_store.read_version_content.assert_called_once_with("ws-test", "doc1.md", 1)

        # Verify AdmissionGate was never called for read operations
        gate.acquire.assert_not_called()
        gate.admit.assert_not_called()
        gate.admit_directory.assert_not_called()


@pytest.mark.asyncio
async def test_ingest_directory_scheduling_with_shadow_slots(
    tmp_path: Path, mock_pipeline: MagicMock, monkeypatch: pytest.MonkeyPatch
):
    """Ingest directory creates parent and child tasks adhering to shadow slot scheduling."""
    monkeypatch.setenv("KB_INGEST_ROOT_DIR", str(tmp_path))
    # Create directory with 3 files inside workspace root
    dir_path = tmp_path / "ws-dir" / "docs"
    dir_path.mkdir(parents=True)
    (dir_path / "f1.md").write_text("# File 1", encoding="utf-8")
    (dir_path / "f2.md").write_text("# File 2", encoding="utf-8")
    (dir_path / "f3.md").write_text("# File 3", encoding="utf-8")

    gate = AdmissionGate(global_limit=10, ws_limit=2)
    async with KnowledgeService(
        pipeline=mock_pipeline,
        gate=gate,
    ) as service:
        parent_handle = await service.ingest_directory(
            workspace_id="ws-dir",
            dir_path=dir_path,
            actor="tester",
        )

        assert isinstance(parent_handle, OperationHandle)
        assert parent_handle.kind == OperationKind.INGEST
        assert parent_handle.workspace_id == "ws-dir"

        # Allow child operations to run
        await asyncio.sleep(0.1)

        # Pipeline.ingest must have been called for all 3 files
        assert mock_pipeline.ingest.call_count == 3

        # Parent operation should be marked SUCCEEDED
        parent_event = service.get_operation(parent_handle.op_id)
        assert parent_event is not None
        assert parent_event.status == OperationStatus.SUCCEEDED


@pytest.mark.asyncio
async def test_cancel_directory_operation(tmp_path: Path, mock_pipeline: MagicMock, monkeypatch: pytest.MonkeyPatch):
    """Cancelling a directory operation signals cancellation on AdmissionGate."""
    monkeypatch.setenv("KB_INGEST_ROOT_DIR", str(tmp_path))
    dir_path = tmp_path / "ws-cancel" / "docs_cancel"
    dir_path.mkdir(parents=True)
    (dir_path / "1.md").write_text("# 1", encoding="utf-8")

    async with KnowledgeService(
        pipeline=mock_pipeline,
    ) as service:
        handle = await service.ingest_directory(
            workspace_id="ws-cancel",
            dir_path=dir_path,
        )
        cancelled = await service.cancel(handle.op_id)
        assert isinstance(cancelled, bool)


def test_knowledge_service_rejects_dry_run_pipeline():
    """KnowledgeService raises ValueError if IngestionPipeline has dry_run=True or missing components."""
    dry_pipeline = IngestionPipeline(dry_run=True)
    with pytest.raises(ValueError, match="dry_run mode is not supported"):
        KnowledgeService(pipeline=dry_pipeline)


def test_knowledge_service_shared_client_singletons():
    """KnowledgeService injects shared QdrantClient, VectorStore, and KnowledgeEmbedder into pipeline and retriever."""
    mock_pipeline = MagicMock(spec=IngestionPipeline)
    mock_pipeline.dry_run = False
    mock_client = MagicMock()
    mock_vector_store = MagicMock()
    mock_vector_store.client = mock_client
    mock_embedder = MagicMock()
    mock_doc_store = MagicMock()

    mock_pipeline.document_store = mock_doc_store
    mock_pipeline.vector_store = mock_vector_store
    mock_pipeline.embedder = mock_embedder

    service = KnowledgeService(pipeline=mock_pipeline)

    assert service.retriever is not None
    assert service.vector_store is mock_vector_store
    assert service.embedder is mock_embedder
    assert service.pipeline.vector_store is service.retriever.vector_store
    assert service.pipeline.embedder is service.retriever.embedder
    assert service.qdrant_client is mock_client


@pytest.mark.asyncio
async def test_knowledge_service_close_shuts_down_qdrant_client():
    """Closing KnowledgeService closes the shared QdrantClient and vector store on shutdown."""
    mock_pipeline = MagicMock(spec=IngestionPipeline)
    mock_pipeline.dry_run = False
    mock_vector_store = MagicMock()
    mock_pipeline.vector_store = mock_vector_store
    mock_pipeline.document_store = MagicMock()
    mock_pipeline.embedder = MagicMock()

    service = KnowledgeService(pipeline=mock_pipeline)

    await service.close()
    mock_vector_store.close.assert_called_once()


@pytest.mark.asyncio
async def test_knowledge_service_query_bypasses_admission_gate():
    """KnowledgeService.query executes on worker pool without acquiring AdmissionGate."""
    from services.knowledge.schemas import KnowledgeQueryResult, QueryStatus

    mock_retriever = MagicMock()
    expected_result = KnowledgeQueryResult(
        workspace_id="ws-test",
        status=QueryStatus.RETRIEVED,
        relevance_threshold=0.65,
        chunks=[],
    )
    mock_retriever.query.return_value = expected_result

    mock_gate = MagicMock()
    mock_gate.global_limit = 10
    mock_pipeline = MagicMock()
    mock_pipeline.dry_run = False
    mock_pipeline.document_store = MagicMock()
    mock_pipeline.vector_store = MagicMock()
    mock_pipeline.embedder = MagicMock()

    service = KnowledgeService(
        pipeline=mock_pipeline,
        gate=mock_gate,
        retriever=mock_retriever,
    )

    result = await service.query(
        workspace_id="ws-test",
        query_text="chính sách đổi trả",
        top_k=3,
        relevance_threshold=0.65,
    )

    assert result == expected_result
    mock_retriever.query.assert_called_once_with(
        workspace_id="ws-test",
        query_text="chính sách đổi trả",
        top_k=3,
        relevance_threshold=0.65,
        prefetch_limit=50,
        method="hybrid",
        task="search",
        coalesce=True,
        max_chunks_per_doc=2,
    )
    mock_gate.admit.assert_not_called()
    mock_gate.can_admit.assert_not_called()
    await service.close()


@pytest.mark.asyncio
async def test_saturated_ingestion_executor_does_not_block_query(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Saturating all ingestion worker threads must not block KnowledgeService.query()."""
    import threading

    from services.knowledge.schemas import KnowledgeQueryResult, QueryStatus

    workers_entered = threading.Barrier(3)  # 2 ingestion workers + test thread
    release_ingestion = threading.Event()

    mock_pipeline = MagicMock(spec=IngestionPipeline)
    mock_pipeline.dry_run = False
    mock_pipeline.document_store = MagicMock()
    mock_pipeline.vector_store = MagicMock()
    mock_pipeline.embedder = MagicMock()

    def blocking_ingest(
        file_path, workspace_id, actor, ingestion_root, reporter=None, source_url=None, show_quote=None
    ):
        workers_entered.wait(timeout=2.0)
        release_ingestion.wait(timeout=5.0)
        if reporter:
            reporter.report_terminal(
                OperationStatus.SUCCEEDED,
                stage=OperationStage.ACTIVE,
                doc_state=DocumentState.ACTIVE,
                version=1,
            )
        return DocumentIngestionStatus(
            doc_id=Path(file_path).name,
            uri="documents/key",
            status=IngestionStatus.ACTIVE,
            chunks_count=1,
        )

    mock_pipeline.ingest.side_effect = blocking_ingest

    mock_retriever = MagicMock()
    expected_result = KnowledgeQueryResult(
        workspace_id="ws-test",
        status=QueryStatus.RETRIEVED,
        relevance_threshold=0.65,
        chunks=[],
    )
    mock_retriever.query.return_value = expected_result

    monkeypatch.setenv("KB_INGEST_ROOT_DIR", str(tmp_path))
    ws_root = tmp_path / "ws-test"
    ws_root.mkdir()
    f1 = ws_root / "doc1.md"
    f2 = ws_root / "doc2.md"
    f1.write_text("# Doc 1", encoding="utf-8")
    f2.write_text("# Doc 2", encoding="utf-8")

    gate = AdmissionGate(global_limit=2, ws_limit=2, queue_limit=2)
    service = KnowledgeService(
        pipeline=mock_pipeline,
        retriever=mock_retriever,
        gate=gate,
        max_workers=2,
    )
    try:
        await service.ingest_file("ws-test", f1, ingestion_root=ws_root)
        await service.ingest_file("ws-test", f2, ingestion_root=ws_root)

        # Wait until both ingestion workers are occupying the entire ingestion pool
        await asyncio.to_thread(workers_entered.wait, 2.0)

        # Query must still complete immediately on its dedicated read executor
        result = await asyncio.wait_for(
            service.query(workspace_id="ws-test", query_text="chính sách đổi trả"),
            timeout=1.0,
        )
        assert result == expected_result
        mock_retriever.query.assert_called_once()
    finally:
        release_ingestion.set()
        await service.close()


@pytest.mark.asyncio
async def test_knowledge_service_close_shuts_down_both_executors_and_closes_embedder():
    """Closing KnowledgeService shuts down both executors and closes embedder and vector store."""
    mock_pipeline = MagicMock(spec=IngestionPipeline)
    mock_pipeline.dry_run = False
    mock_pipeline.document_store = MagicMock()
    mock_pipeline.vector_store = MagicMock()
    mock_pipeline.embedder = MagicMock()

    service = KnowledgeService(pipeline=mock_pipeline)
    assert isinstance(service.query_executor, ThreadPoolExecutor)
    assert service.query_executor is not service.executor

    await service.close()

    mock_pipeline.vector_store.close.assert_called_once()
    mock_pipeline.embedder.close.assert_called_once()
    with pytest.raises(RuntimeError):
        service.executor.submit(lambda: None)
    with pytest.raises(RuntimeError):
        service.query_executor.submit(lambda: None)


@pytest.mark.asyncio
async def test_ingest_file_cleanup_on_completion_runs_off_event_loop(
    tmp_path: Path,
    mock_pipeline: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
):
    """Verify cleanup_on_completion deletes staging root via asyncio.to_thread off the event loop."""
    import shutil
    import threading

    import services.knowledge.service as service_module

    monkeypatch.setenv("KB_INGEST_ROOT_DIR", str(tmp_path))
    staging_root = tmp_path / "ws-test" / "staging"
    staging_root.mkdir(parents=True)
    test_file = staging_root / "guide.md"
    test_file.write_text("# Cleanup Test", encoding="utf-8")

    loop_thread = threading.get_ident()
    rmtree_threads: list[int] = []
    real_rmtree = shutil.rmtree

    def tracked_rmtree(path: str | Path, ignore_errors: bool = False) -> None:
        if Path(path) == staging_root.resolve():
            rmtree_threads.append(threading.get_ident())
        real_rmtree(path, ignore_errors=ignore_errors)

    monkeypatch.setattr(service_module.shutil, "rmtree", tracked_rmtree)

    async with KnowledgeService(pipeline=mock_pipeline, gate=AdmissionGate(global_limit=5)) as service:
        await service.ingest_file(
            workspace_id="ws-test",
            file_path=test_file,
            actor="tester",
            ingestion_root=staging_root,
            cleanup_on_completion=True,
        )
        await asyncio.sleep(0.05)

    assert not staging_root.exists()
    assert len(rmtree_threads) == 1
    assert rmtree_threads[0] != loop_thread


@pytest.mark.asyncio
async def test_get_document_errors_single_bucket_check_and_bounded_concurrency(
    mock_pipeline: MagicMock,
):
    """KnowledgeService.get_document_errors checks bucket once, bounds concurrency, and omits healthy docs."""
    import threading
    import time

    from services.knowledge.document_store import MAX_DOCUMENT_ERRORS_BATCH_SIZE, DocumentStore
    from services.knowledge.schemas import DocumentError

    store = mock_pipeline.document_store
    store.get_doc_key.side_effect = DocumentStore.get_doc_key
    store.is_bucket_exists.return_value = True

    active_calls = 0
    max_observed_concurrency = 0
    lock = threading.Lock()

    err_a = DocumentError(stage="index", message="Embed failed A", at="2026-01-01T00:00:00Z")
    err_c = DocumentError(stage="index", message="Embed failed C", at="2026-01-01T00:00:01Z")
    errors_by_key = {
        DocumentStore.get_doc_key("a.md"): err_a,
        DocumentStore.get_doc_key("b.md"): None,
        DocumentStore.get_doc_key("c.md"): err_c,
        DocumentStore.get_doc_key("d.md"): None,
    }

    def _fake_get_document_error(ws_id: str, doc_key: str, *, check_bucket: bool = True):
        nonlocal active_calls, max_observed_concurrency
        assert check_bucket is False
        with lock:
            active_calls += 1
            max_observed_concurrency = max(max_observed_concurrency, active_calls)
        time.sleep(0.02)
        with lock:
            active_calls -= 1
        return errors_by_key.get(doc_key)

    store.get_document_error.side_effect = _fake_get_document_error

    async with KnowledgeService(pipeline=mock_pipeline, max_workers=4) as service:
        # Empty list performs zero S3 calls
        assert await service.get_document_errors("ws-test", []) == {}
        assert store.is_bucket_exists.call_count == 0

        # Batch with duplicates: single head_bucket check and bounded concurrency
        result = await service.get_document_errors(
            "ws-test",
            ["a.md", "b.md", "c.md", "d.md", "a.md"],
            max_concurrency=2,
        )
        assert result == {"a.md": err_a, "c.md": err_c}
        assert store.is_bucket_exists.call_count == 1
        assert store.get_document_error.call_count == 4
        assert max_observed_concurrency <= 2

        # Missing bucket short-circuits without calling get_document_error
        store.is_bucket_exists.reset_mock()
        store.get_document_error.reset_mock()
        store.is_bucket_exists.return_value = False
        assert await service.get_document_errors("ws-missing", ["a.md"]) == {}
        assert store.is_bucket_exists.call_count == 1
        assert store.get_document_error.call_count == 0

        # Enforces batch limit defense-in-depth
        with pytest.raises(ValueError, match="maximum batch size"):
            await service.get_document_errors(
                "ws-test",
                [f"doc_{i}.md" for i in range(MAX_DOCUMENT_ERRORS_BATCH_SIZE + 1)],
            )


@pytest.mark.asyncio
async def test_ingest_directory_batches_index_updates_and_matches_unbatched_index(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_s3,
):
    """ingest_directory never calls _upsert_index_entry per file and matches unbatched index.json."""
    from unittest.mock import patch

    from services.knowledge.document_store import DocumentStore

    monkeypatch.setenv("KB_INGEST_ROOT_DIR", str(tmp_path))

    def _make_store_and_s3():
        s3 = type(fake_s3)()
        store = DocumentStore(
            endpoint_url="http://fake-s3:8333",
            access_key="fake-key",
            secret_key="fake-secret",  # pragma: allowlist secret
            region_name="us-east-1",
        )
        store._s3 = s3  # type: ignore[assignment]
        return store, s3

    def _make_pipeline(store: DocumentStore) -> IngestionPipeline:
        embedder = MagicMock()
        embedder.model_name = "test-embed-model"
        embedder.embed_texts.side_effect = lambda texts, titles=None, **kwargs: [[0.1] * 768 for _ in texts]
        embedder.embed_sparse_texts.side_effect = lambda texts: [None for _ in texts]
        embedder.slot_gate = MagicMock()
        embedder.slot_gate.capacity = 4
        vector_store = MagicMock()
        return IngestionPipeline(
            document_store=store,
            vector_store=vector_store,
            embedder=embedder,
        )

    # Prepare identical files in two workspace directories
    ws_batched = "ws-batched"
    ws_unbatched = "ws-unbatched"
    dir_batched = tmp_path / ws_batched / "docs"
    dir_unbatched = tmp_path / ws_unbatched / "docs"
    for base_dir in (dir_batched, dir_unbatched):
        (base_dir / "nested").mkdir(parents=True)
        for i in range(8):
            (base_dir / f"doc_{i:02d}.md").write_text(f"# Doc {i}\n\nBody content for doc {i}.\n", encoding="utf-8")
        (base_dir / "nested" / "alpha.md").write_text("# Alpha\n\nNested alpha content.\n", encoding="utf-8")
        (base_dir / "nested" / "zeta.md").write_text("# Zeta\n\nNested zeta content.\n", encoding="utf-8")

    batched_store, batched_s3 = _make_store_and_s3()
    index_gets = 0
    index_puts = 0
    orig_get = batched_s3.get_object
    orig_put = batched_s3.put_object

    def _counting_get(*args, **kwargs):
        nonlocal index_gets
        if kwargs.get("Key") == "index.json":
            index_gets += 1
        return orig_get(*args, **kwargs)

    def _counting_put(*args, **kwargs):
        nonlocal index_puts
        if kwargs.get("Key") == "index.json":
            index_puts += 1
        return orig_put(*args, **kwargs)

    batched_s3.get_object = _counting_get  # type: ignore[method-assign]
    batched_s3.put_object = _counting_put  # type: ignore[method-assign]

    batched_pipeline = _make_pipeline(batched_store)
    gate = AdmissionGate(global_limit=8, ws_limit=8, embed_limit=4)

    with patch.object(
        batched_store,
        "_upsert_index_entry",
        wraps=batched_store._upsert_index_entry,
    ) as spy_single_upsert:
        async with KnowledgeService(pipeline=batched_pipeline, gate=gate) as service:
            handle = await service.ingest_directory(ws_batched, dir_batched, actor="tester")
            for _ in range(200):
                ev = service.get_operation(handle.op_id)
                if ev is not None and ev.status in (OperationStatus.SUCCEEDED, OperationStatus.FAILED):
                    break
                await asyncio.sleep(0.01)
            ev = service.get_operation(handle.op_id)
            assert ev is not None
            assert ev.status == OperationStatus.SUCCEEDED

        # Regression assertion: _upsert_index_entry must never be called per file
        spy_single_upsert.assert_not_called()

    # Single batched S3 GET + PUT for all 10 files
    assert index_gets == 1
    assert index_puts == 1

    # Compare against unbatched per-file ingestion
    unbatched_store, _ = _make_store_and_s3()
    unbatched_pipeline = _make_pipeline(unbatched_store)
    for file_path in sorted(dir_unbatched.rglob("*.md")):
        unbatched_pipeline.ingest(
            file_path,
            ws_unbatched,
            "tester",
            dir_unbatched,
            update_index=True,
        )

    batched_index = batched_store.get_index(ws_batched)
    unbatched_index = unbatched_store.get_index(ws_unbatched)

    assert len(batched_index.documents) == 10
    assert [
        (d.doc_id, d.doc_key, d.state, d.active_version, d.latest_version, d.source_url, d.show_quote, d.has_error)
        for d in batched_index.documents
    ] == [
        (d.doc_id, d.doc_key, d.state, d.active_version, d.latest_version, d.source_url, d.show_quote, d.has_error)
        for d in unbatched_index.documents
    ]


@pytest.mark.asyncio
async def test_ingest_directory_flushes_partial_batch_on_failure_and_cancellation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_s3,
):
    """ingest_directory flushes collected entries in finally even on child failures or mid-batch cancellation."""
    import threading
    from unittest.mock import patch

    from services.knowledge.document_store import DocumentStore

    monkeypatch.setenv("KB_INGEST_ROOT_DIR", str(tmp_path))

    # 1. Partial failure: one document fails Qdrant upsert (STORED + has_error=True), others succeed (ACTIVE)
    ws_fail = "ws-partial-fail"
    dir_fail = tmp_path / ws_fail / "docs"
    dir_fail.mkdir(parents=True)
    (dir_fail / "a_ok.md").write_text("# OK A\n\nValid content A.\n", encoding="utf-8")
    (dir_fail / "b_fail.md").write_text("# Fail B\n\nContent B fails indexing.\n", encoding="utf-8")
    (dir_fail / "c_ok.md").write_text("# OK C\n\nValid content C.\n", encoding="utf-8")

    s3_fail = type(fake_s3)()
    store_fail = DocumentStore(
        endpoint_url="http://fake-s3:8333",
        access_key="fake-key",
        secret_key="fake-secret",  # pragma: allowlist secret
        region_name="us-east-1",
    )
    store_fail._s3 = s3_fail  # type: ignore[assignment]

    embedder = MagicMock()
    embedder.model_name = "test-embed-model"
    embedder.embed_texts.side_effect = lambda texts, titles=None, **kwargs: [[0.1] * 768 for _ in texts]
    embedder.embed_sparse_texts.side_effect = lambda texts: [None for _ in texts]
    embedder.slot_gate = MagicMock()
    embedder.slot_gate.capacity = 4

    vector_store = MagicMock()

    def _fail_on_b(ws_id, chunks, staging=True):
        if any(c.metadata.doc_id == "b_fail.md" for c in chunks):
            raise RuntimeError("Simulated Qdrant failure")

    vector_store.upsert_chunks.side_effect = _fail_on_b
    pipeline_fail = IngestionPipeline(document_store=store_fail, vector_store=vector_store, embedder=embedder)

    with patch.object(store_fail, "_upsert_index_entry") as spy_upsert:
        async with KnowledgeService(pipeline=pipeline_fail) as service:
            handle = await service.ingest_directory(ws_fail, dir_fail, actor="tester")
            for _ in range(200):
                ev = service.get_operation(handle.op_id)
                if ev is not None and ev.status in (OperationStatus.SUCCEEDED, OperationStatus.FAILED):
                    break
                await asyncio.sleep(0.01)
        spy_upsert.assert_not_called()

    by_id = {d.doc_id: d for d in store_fail.get_index(ws_fail).documents}
    assert set(by_id.keys()) == {"a_ok.md", "b_fail.md", "c_ok.md"}
    assert by_id["a_ok.md"].state == DocumentState.ACTIVE
    assert by_id["a_ok.md"].has_error is False
    assert by_id["b_fail.md"].state == DocumentState.STORED
    assert by_id["b_fail.md"].has_error is True
    assert by_id["c_ok.md"].state == DocumentState.ACTIVE

    # 2. Mid-batch cancellation: first file completes, then directory op is cancelled while second file blocks
    ws_cancel = "ws-partial-cancel"
    dir_cancel = tmp_path / ws_cancel / "docs"
    dir_cancel.mkdir(parents=True)
    (dir_cancel / "01_first.md").write_text("# First\n\nFirst doc content.\n", encoding="utf-8")
    (dir_cancel / "02_second.md").write_text("# Second\n\nSecond doc content.\n", encoding="utf-8")

    s3_cancel = type(fake_s3)()
    store_cancel = DocumentStore(
        endpoint_url="http://fake-s3:8333",
        access_key="fake-key",
        secret_key="fake-secret",  # pragma: allowlist secret
        region_name="us-east-1",
    )
    store_cancel._s3 = s3_cancel  # type: ignore[assignment]

    first_done = threading.Event()
    second_started = threading.Event()
    release_second = threading.Event()

    cancel_embedder = MagicMock()
    cancel_embedder.model_name = "test-embed-model"

    def _embed_with_gate(texts, titles=None, **kwargs):
        if any("Second" in t for t in texts):
            second_started.set()
            release_second.wait(timeout=5.0)
        return [[0.1] * 768 for _ in texts]

    cancel_embedder.embed_texts.side_effect = _embed_with_gate
    cancel_embedder.embed_sparse_texts.side_effect = lambda texts: [None for _ in texts]
    cancel_embedder.slot_gate = MagicMock()
    cancel_embedder.slot_gate.capacity = 2

    cancel_vs = MagicMock()
    orig_record_indexed = store_cancel.record_indexed

    def _tracking_record_indexed(*args, **kwargs):
        res = orig_record_indexed(*args, **kwargs)
        if kwargs.get("doc_id") == "01_first.md":
            first_done.set()
        return res

    store_cancel.record_indexed = _tracking_record_indexed  # type: ignore[method-assign]
    pipeline_cancel = IngestionPipeline(
        document_store=store_cancel,
        vector_store=cancel_vs,
        embedder=cancel_embedder,
    )

    gate_cancel = AdmissionGate(global_limit=2, ws_limit=2, embed_limit=2)
    service_cancel = KnowledgeService(pipeline=pipeline_cancel, gate=gate_cancel, max_workers=2)
    try:
        await service_cancel.ingest_directory(ws_cancel, dir_cancel, actor="tester")
        assert await asyncio.to_thread(first_done.wait, 5.0)
        assert await asyncio.to_thread(second_started.wait, 5.0)
        # Cancel background directory task mid-batch via service.close()
        await service_cancel.close()
    finally:
        release_second.set()

    # Even though cancelled mid-batch, 01_first.md was flushed to index.json in finally
    flushed_ids = {d.doc_id: d.state for d in store_cancel.get_index(ws_cancel).documents}
    assert flushed_ids.get("01_first.md") == DocumentState.ACTIVE


@pytest.mark.asyncio
async def test_saturated_ingestion_executor_does_not_block_reads(
    mock_pipeline: MagicMock,
):
    """Saturating self._executor must not block any of the six KnowledgeService read methods."""
    import threading

    from services.knowledge.schemas import AuditEvent, DocumentError

    store = mock_pipeline.document_store
    index_obj = store.get_index.return_value
    manifest_obj = store.get_manifest.return_value
    versions_obj = store.list_version_metadata.return_value
    content_bytes = store.read_version_content.return_value
    err_obj = DocumentError(stage="index", message="Embed failed", at="2026-11-07T00:00:00Z")
    audit_events = [
        AuditEvent(
            event_id="evt-1",
            at="2026-11-07T00:00:00Z",
            event="ingest",
            actor="tester",
            doc_id="doc1.md",
            from_state=DocumentState.NONE,
            to_state=DocumentState.ACTIVE,
            version=1,
            sha256="abc123hash",
        )
    ]

    recorded_threads: dict[str, list[str]] = {
        "get_index": [],
        "get_manifest": [],
        "is_bucket_exists": [],
        "get_document_error": [],
        "list_version_metadata": [],
        "read_version_content": [],
        "list_audit_events": [],
    }
    lock = threading.Lock()

    def _track(name: str, return_value):
        def _fn(*args, **kwargs):
            with lock:
                recorded_threads[name].append(threading.current_thread().name)
            return return_value

        return _fn

    store.get_index.side_effect = _track("get_index", index_obj)
    store.get_manifest.side_effect = _track("get_manifest", manifest_obj)
    store.is_bucket_exists.side_effect = _track("is_bucket_exists", True)
    store.get_document_error.side_effect = _track("get_document_error", err_obj)
    store.list_version_metadata.side_effect = _track("list_version_metadata", versions_obj)
    store.read_version_content.side_effect = _track("read_version_content", content_bytes)
    store.list_audit_events.side_effect = _track("list_audit_events", audit_events)

    pool_size = 2
    workers_entered = threading.Barrier(pool_size + 1)
    release_ingestion = threading.Event()

    def _blocking_worker() -> None:
        workers_entered.wait(timeout=2.0)
        release_ingestion.wait(timeout=5.0)

    service = KnowledgeService(pipeline=mock_pipeline, max_workers=pool_size, query_max_workers=2)
    blocking_futures: list[asyncio.Future[None]] = []
    try:
        blocking_futures = [service._run_in_executor(service._executor, _blocking_worker) for _ in range(pool_size)]
        # Wait until every ingestion worker thread is occupied
        await asyncio.to_thread(workers_entered.wait, 2.0)

        # All six read methods must complete promptly on kb-worker-query threads
        assert await asyncio.wait_for(service.list_documents("ws-test"), timeout=1.0) == index_obj
        assert await asyncio.wait_for(service.get_document("ws-test", "doc1.md"), timeout=1.0) == manifest_obj
        assert await asyncio.wait_for(service.get_document_errors("ws-test", ["doc1.md"]), timeout=1.0) == {
            "doc1.md": err_obj
        }
        assert await asyncio.wait_for(service.list_versions("ws-test", "doc1.md"), timeout=1.0) == versions_obj
        assert await asyncio.wait_for(service.read_version("ws-test", "doc1.md", 1), timeout=1.0) == content_bytes
        assert await asyncio.wait_for(service.list_audit_events("ws-test", "doc1.md"), timeout=1.0) == audit_events

        for op_name, thread_names in recorded_threads.items():
            assert thread_names, f"Expected {op_name} to be invoked"
            assert all(t.startswith("kb-worker-query") for t in thread_names), (
                f"Expected {op_name} to run on kb-worker-query threads, got {thread_names}"
            )
    finally:
        release_ingestion.set()
        if blocking_futures:
            await asyncio.gather(*blocking_futures, return_exceptions=True)
        await service.close()


@pytest.mark.asyncio
async def test_default_document_store_s3_pool_sized_for_both_executors():
    """KnowledgeService sizes the default DocumentStore S3 pool to pool_workers + query_pool_workers."""
    from services.knowledge.document_store import DocumentStore

    async with KnowledgeService() as default_service:
        assert default_service.document_store.max_pool_connections == 20
        assert default_service.document_store._s3.meta.config.max_pool_connections == 20

    async with KnowledgeService(max_workers=12, query_max_workers=14) as custom_service:
        assert custom_service.document_store.max_pool_connections == 26
        assert custom_service.document_store._s3.meta.config.max_pool_connections == 26

    # Custom injected pipeline preserves its DocumentStore pool configuration unchanged
    custom_store = DocumentStore(
        endpoint_url="http://fake-s3:8333",
        access_key="fake-key",
        secret_key="fake-secret",  # pragma: allowlist secret
        region_name="us-east-1",
        max_pool_connections=12,
    )
    injected_pipeline = IngestionPipeline(
        document_store=custom_store,
        vector_store=MagicMock(),
        embedder=MagicMock(),
    )
    async with KnowledgeService(pipeline=injected_pipeline, max_workers=15, query_max_workers=15) as injected_service:
        assert injected_service.document_store is custom_store
        assert injected_service.document_store.max_pool_connections == 12
        assert injected_service.document_store._use_shared_index_cache is False


@pytest.mark.asyncio
async def test_default_knowledge_service_uses_shared_index_cache_and_invalidates_on_write(
    fake_s3,
    monkeypatch: pytest.MonkeyPatch,
):
    """Default KnowledgeService enables shared index caching and reuses cached DirectoryIndex until writes."""
    from services.knowledge.document_store import DocumentStore, get_shared_document_store, reset_shared_document_store
    from services.knowledge.index_cache import reset_shared_index_cache

    reset_shared_index_cache()
    reset_shared_document_store()
    try:
        # Standalone DocumentStore keeps isolated default False; shared store opts in via keyword arg
        isolated_store = DocumentStore(
            endpoint_url="http://fake-s3:8333",
            access_key="fake-key",
            secret_key="fake-secret",  # pragma: allowlist secret
            region_name="us-east-1",
        )
        assert isolated_store._use_shared_index_cache is False
        assert get_shared_document_store()._use_shared_index_cache is True

        ws = "ws-shared-cache"
        async with KnowledgeService() as service:
            assert service.document_store._use_shared_index_cache is True
            service.document_store._s3 = fake_s3  # type: ignore[assignment]

            service.document_store.store_document(
                workspace_id=ws,
                doc_id="doc1.md",
                version=1,
                filename="doc1.md",
                content_bytes=b"# Doc 1",
                actor="tester",
                doc_type=DocType.MARKDOWN,
                title="Doc 1",
            )

            s3_index_reads = 0
            orig_get_index_from_s3 = service.document_store._get_index_from_s3

            def spy_get_index_from_s3(workspace_id: str) -> DirectoryIndex:
                nonlocal s3_index_reads
                s3_index_reads += 1
                return orig_get_index_from_s3(workspace_id)

            monkeypatch.setattr(service.document_store, "_get_index_from_s3", spy_get_index_from_s3)

            idx_first = await service.list_documents(ws)
            idx_second = await service.list_documents(ws)
            assert [d.doc_id for d in idx_first.documents] == ["doc1.md"]
            assert [d.doc_id for d in idx_second.documents] == ["doc1.md"]
            assert s3_index_reads == 1

            # Writing a second document invalidates the shared index cache immediately
            service.document_store.store_document(
                workspace_id=ws,
                doc_id="doc2.md",
                version=1,
                filename="doc2.md",
                content_bytes=b"# Doc 2",
                actor="tester",
                doc_type=DocType.MARKDOWN,
                title="Doc 2",
            )

            s3_index_reads = 0
            idx_after_write = await service.list_documents(ws)
            idx_after_write_cached = await service.list_documents(ws)
            assert [d.doc_id for d in idx_after_write.documents] == ["doc1.md", "doc2.md"]
            assert [d.doc_id for d in idx_after_write_cached.documents] == ["doc1.md", "doc2.md"]
            assert s3_index_reads == 1
    finally:
        reset_shared_index_cache()
        reset_shared_document_store()


@pytest.mark.asyncio
async def test_schedule_document_operation_emits_terminal_and_unblocks_sse_on_failure_and_cancel() -> None:
    """Failing or cancelling _schedule_document_operation records a terminal event and unblocks SSE."""
    import json
    from typing import Any

    from services.knowledge.operations import stream_operation_events

    mock_pipeline = MagicMock(spec=IngestionPipeline)
    mock_pipeline.dry_run = False
    mock_pipeline.document_store = MagicMock()
    mock_pipeline.vector_store = MagicMock()
    mock_pipeline.embedder = MagicMock()

    service = KnowledgeService(pipeline=mock_pipeline, max_workers=2)
    try:
        # 1. Worker raises unexpectedly without calling report_terminal
        def failing_worker(_doc_id: str, _reporter: Any) -> None:
            raise RuntimeError("unexpected worker crash")

        fail_handle = service._schedule_document_operation(
            kind=OperationKind.INDEX,
            workspace_id="ws-term",
            doc_id="fail.md",
            operation_label="Index operation",
            worker=failing_worker,
        )

        fail_chunks: list[str] = []

        async def _consume(op_id: str, out: list[str]) -> None:
            async for chunk in stream_operation_events(service.operations, op_id):
                out.append(chunk)

        await asyncio.wait_for(_consume(fail_handle.op_id, fail_chunks), timeout=2.0)
        fail_events = [json.loads(c.removeprefix("data: ").strip()) for c in fail_chunks if c.startswith("data: ")]
        assert fail_events[-1]["status"] == OperationStatus.FAILED.value
        assert fail_events[-1]["error"]["code"] == "INTERNAL"
        assert service.operations.is_terminal(fail_handle.op_id)

        # 2. Operation cancelled while waiting on admission gate
        gate_entered = asyncio.Event()
        release_gate = asyncio.Event()

        async def _hold_doc() -> None:
            async with service._gate.admit("ws-term", "cancel.md"):
                gate_entered.set()
                await release_gate.wait()

        holder = asyncio.create_task(_hold_doc())
        await asyncio.wait_for(gate_entered.wait(), timeout=2.0)

        cancel_handle = service._schedule_document_operation(
            kind=OperationKind.INDEX,
            workspace_id="ws-term",
            doc_id="cancel.md",
            operation_label="Index operation",
            worker=lambda _d, _r: None,
        )
        # Cancel the scheduled background task while blocked in gate.admit
        bg_tasks = list(service._background_tasks)
        for t in bg_tasks:
            t.cancel()

        cancel_chunks: list[str] = []
        await asyncio.wait_for(_consume(cancel_handle.op_id, cancel_chunks), timeout=2.0)
        cancel_events = [json.loads(c.removeprefix("data: ").strip()) for c in cancel_chunks if c.startswith("data: ")]
        assert cancel_events[-1]["status"] == OperationStatus.CANCELLED.value
        assert service.operations.is_terminal(cancel_handle.op_id)

        release_gate.set()
        await holder
    finally:
        await service.close()


@pytest.mark.asyncio
async def test_ingest_directory_and_child_emit_terminal_on_failure_and_cancel(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Directory ingestion and child tasks emit terminal events on failure and cancellation."""
    import json

    from services.knowledge.operations import stream_operation_events

    monkeypatch.setenv("KB_INGEST_ROOT_DIR", str(tmp_path))
    ws_dir = tmp_path / "ws-dir-term" / "docs"
    ws_dir.mkdir(parents=True)
    (ws_dir / "a.md").write_text("# A", encoding="utf-8")

    mock_pipeline = MagicMock(spec=IngestionPipeline)
    mock_pipeline.dry_run = False
    mock_pipeline.document_store = MagicMock()
    mock_pipeline.vector_store = MagicMock()
    mock_pipeline.embedder = MagicMock()
    mock_pipeline.ingest.side_effect = RuntimeError("child crash without report_terminal")

    service = KnowledgeService(pipeline=mock_pipeline, max_workers=2)
    try:
        parent_handle = await service.ingest_directory("ws-dir-term", ws_dir)
        chunks: list[str] = []

        async def _consume(op_id: str, out: list[str]) -> None:
            async for chunk in stream_operation_events(service.operations, op_id):
                out.append(chunk)

        await asyncio.wait_for(_consume(parent_handle.op_id, chunks), timeout=2.0)
        events = [json.loads(c.removeprefix("data: ").strip()) for c in chunks if c.startswith("data: ")]
        assert events[-1]["status"] == OperationStatus.FAILED.value

        # Verify child operation also reached terminal FAILED state
        child_ops = [ev for ev in service.operations._operations.values() if ev.parent_id == parent_handle.op_id]
        assert len(child_ops) == 1
        assert child_ops[0].status == OperationStatus.FAILED

        # Verify parent admission failure emits FAILED and unblocks SSE
        monkeypatch.setattr(
            service._gate,
            "admit_directory",
            MagicMock(side_effect=RuntimeError("admission boom")),
        )
        fail_parent = await service.ingest_directory("ws-dir-term", ws_dir)
        fail_chunks: list[str] = []
        await asyncio.wait_for(_consume(fail_parent.op_id, fail_chunks), timeout=2.0)
        fail_events = [json.loads(c.removeprefix("data: ").strip()) for c in fail_chunks if c.startswith("data: ")]
        assert fail_events[-1]["status"] == OperationStatus.FAILED.value
    finally:
        await service.close()
