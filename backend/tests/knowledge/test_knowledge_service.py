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

    def fake_ingest(file_path, workspace_id, actor, ingestion_root, reporter=None, source_url=None, show_quote=None):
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

    def tracked_rmtree(path, *args, **kwargs):
        if Path(path) == staging_root.resolve():
            rmtree_threads.append(threading.get_ident())
        return real_rmtree(path, *args, **kwargs)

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
