"""Unified KnowledgeService facade orchestrating thread pool execution, admission control, and lifecycle operations."""

import asyncio
import logging
import shutil
import threading
from collections.abc import AsyncIterator, Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any, Literal, Self, TypeVar

from qdrant_client import QdrantClient

from core.config import get_settings
from core.logging import bind_workspace_context, with_current_context
from observability.langfuse_client import (
    langfuse_observation,
    run_with_otel_context,
    update_langfuse_observation,
    update_langfuse_trace,
)
from observability.tracer import sanitize_trace_payload
from services.knowledge.admission import AdmissionGate, QueueFullError
from services.knowledge.document_store import (
    DEFAULT_AUDIT_EVENTS_LIMIT,
    DEFAULT_DOCUMENT_ERRORS_CONCURRENCY,
    MAX_DOCUMENT_ERRORS_BATCH_SIZE,
    DocumentStore,
    normalize_doc_id,
    resolve_reconcile_workers,
)
from services.knowledge.embedder import KnowledgeEmbedder
from services.knowledge.operations import (
    OperationsRegistry,
    stream_operation_events,
    stream_workspace_operations,
)
from services.knowledge.path_guard import (
    iter_confined_files,
    resolve_workspace_directory,
    resolve_workspace_file,
)
from services.knowledge.pipeline import SUPPORTED_EXTENSIONS, IngestionPipeline
from services.knowledge.reporter import ThreadSafeReporter
from services.knowledge.retriever import (
    DEFAULT_MAX_CHUNKS_PER_DOC,
    DEFAULT_PREFETCH_LIMIT,
    KnowledgeRetriever,
)
from services.knowledge.schemas import (
    AuditEvent,
    DirectoryIndex,
    DocumentError,
    DocumentManifest,
    DocumentMetadata,
    DocumentState,
    ErrorInfo,
    IndexDocumentEntry,
    KnowledgeQueryResult,
    OperationErrorCode,
    OperationEvent,
    OperationHandle,
    OperationKind,
    OperationStage,
    OperationStatus,
)
from services.knowledge.vector_store import VectorStore

logger = logging.getLogger(__name__)

_T = TypeVar("_T")

__all__ = ["KnowledgeService"]


class KnowledgeService:
    """Unified domain facade managing document lifecycles, background worker execution, and admission control."""

    def __init__(
        self,
        pipeline: IngestionPipeline | None = None,
        retriever: KnowledgeRetriever | None = None,
        gate: AdmissionGate | None = None,
        operations: OperationsRegistry | None = None,
        max_workers: int | None = None,
        query_max_workers: int | None = None,
        thread_name_prefix: str = "kb-worker",
    ) -> None:
        """Initialize KnowledgeService facade, dedicated worker thread pools, and concurrency gates.

        Args:
            pipeline: Optional IngestionPipeline instance. If None, default pipeline is created.
            retriever: Optional KnowledgeRetriever instance. If None, default retriever is created.
            gate: Optional AdmissionGate instance. If None, default gate is created.
            operations: Optional OperationsRegistry instance. If None, default registry is created.
            max_workers: Ingestion/mutation ThreadPoolExecutor capacity, defaulting to max(gate.global_limit, 10).
            query_max_workers: Dedicated read/query ThreadPoolExecutor capacity,
                defaulting to max(gate.global_limit, 10).
            thread_name_prefix: Thread name prefix for worker threads.

        Raises:
            ValueError: If the supplied pipeline is in dry-run mode.
        """
        self._gate = gate or AdmissionGate()
        pool_workers = max_workers or max(self._gate.global_limit, 10)
        query_pool_workers = query_max_workers or max(self._gate.global_limit, 10)
        self._pipeline = pipeline or IngestionPipeline(
            document_store=DocumentStore(
                max_pool_connections=pool_workers + query_pool_workers,
                use_shared_index_cache=True,
            ),
            embedding_limit=self._gate.embed_limit,
        )
        if self._pipeline.dry_run:
            raise ValueError("KnowledgeService requires an active IngestionPipeline (dry_run mode is not supported).")
        # Document store, vector store, and embedder cannot be None if the pipeline is active
        # Assert is used to narrow typing inference for static type checkers.
        assert self._pipeline.document_store is not None
        assert self._pipeline.vector_store is not None
        assert self._pipeline.embedder is not None
        self._document_store = self._pipeline.document_store
        self._vector_store = self._pipeline.vector_store
        self._embedder = self._pipeline.embedder

        self._retriever = retriever or KnowledgeRetriever(
            vector_store=self._vector_store,
            embedder=self._embedder,
        )

        self._operations = operations or OperationsRegistry()

        self._max_workers = pool_workers
        self._executor = ThreadPoolExecutor(
            max_workers=pool_workers,
            thread_name_prefix=thread_name_prefix,
        )
        self._query_executor = ThreadPoolExecutor(
            max_workers=query_pool_workers,
            thread_name_prefix=f"{thread_name_prefix}-query",
        )
        self._background_tasks: set[asyncio.Task] = set()

    def _run_in_executor(
        self,
        executor: ThreadPoolExecutor,
        fn: Callable[..., _T],
        *args: Any,
    ) -> asyncio.Future[_T]:
        """Submit ``fn(*args)`` to ``executor`` while preserving the caller's contextvars."""
        loop = asyncio.get_running_loop()
        return loop.run_in_executor(executor, with_current_context(fn, *args))

    @property
    def executor(self) -> ThreadPoolExecutor:
        """Expose internal worker thread pool.

        Returns:
            Thread pool executing ingestion and mutation work.
        """
        return self._executor

    @property
    def query_executor(self) -> ThreadPoolExecutor:
        """Expose dedicated read/query worker thread pool.

        Returns:
            Thread pool executing read and query work.
        """
        return self._query_executor

    @property
    def gate(self) -> AdmissionGate:
        """Expose admission concurrency gate.

        Returns:
            Admission gate regulating ingestion concurrency.
        """
        return self._gate

    @property
    def operations(self) -> OperationsRegistry:
        """Expose operations registry.

        Returns:
            Registry holding operation snapshots and subscribers.
        """
        return self._operations

    @property
    def pipeline(self) -> IngestionPipeline:
        """Expose underlying ingestion pipeline.

        Returns:
            Ingestion pipeline owned by the service.
        """
        return self._pipeline

    @property
    def document_store(self) -> DocumentStore:
        """Expose underlying document store.

        Returns:
            S3 document store owned by the pipeline.
        """
        return self._document_store

    @property
    def vector_store(self) -> VectorStore:
        """Expose underlying vector store.

        Returns:
            Qdrant vector store owned by the pipeline.
        """
        return self._vector_store

    @property
    def embedder(self) -> KnowledgeEmbedder:
        """Expose underlying embedder.

        Returns:
            Embedder owned by the pipeline.
        """
        return self._embedder

    @property
    def retriever(self) -> KnowledgeRetriever:
        """Expose underlying knowledge retriever.

        Returns:
            Retriever used for knowledge queries.
        """
        return self._retriever

    @property
    def qdrant_client(self) -> QdrantClient:
        """Expose underlying shared Qdrant client.

        Returns:
            Qdrant client held by the vector store.
        """
        return self._vector_store.client

    async def __aenter__(self) -> Self:
        """Support async context manager entry.

        Returns:
            This service instance.
        """
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        """Support async context manager exit with clean shutdown.

        Args:
            exc_type: Exception type raised inside the context, if any.
            exc_val: Exception instance raised inside the context, if any.
            exc_tb: Traceback of the exception raised inside the context, if any.
        """
        await self.close()

    async def close(self) -> None:
        """Cleanly close service, cancelling active tasks and shutting down thread pool."""
        for task in list(self._background_tasks):
            if not task.done():
                task.cancel()
        if self._background_tasks:
            await asyncio.gather(
                *self._background_tasks,
                return_exceptions=True,
            )  # logging-guardrail: ignore[discarded-gather]: shutting down cancelled background tasks
            self._background_tasks.clear()
        self._executor.shutdown(wait=False, cancel_futures=True)
        self._query_executor.shutdown(wait=False, cancel_futures=True)
        self._vector_store.close()
        self._embedder.close()

    def _track_task(self, task: asyncio.Task) -> None:
        """Track background task to avoid premature garbage collection.

        Args:
            task: Background task retained until completion.
        """
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)

    def _assert_admissible(self, workspace_id: str, doc_id: str | None = None) -> None:
        """Validate admission capacity using boolean check, raising QueueFullError if saturated.

        Args:
            workspace_id: Tenant workspace ID.
            doc_id: Optional document identifier included in the rejection.

        Raises:
            QueueFullError: If the workspace or document queue is saturated.
        """
        if not self._gate.can_admit(workspace_id, doc_id):
            limit = (
                self._gate.workspace_limit
                if self._gate.get_workspace_queue_depth(workspace_id) >= self._gate.workspace_limit
                else self._gate.queue_limit
            )
            raise QueueFullError(
                workspace_id=workspace_id,
                doc_id=doc_id or "",
                limit=limit,
            )

    # -------------------------------------------------------------------------
    # Mutating Lifecycle Operations
    # -------------------------------------------------------------------------

    def _ensure_terminal(
        self,
        op_id: str,
        status: OperationStatus,
        *,
        error_message: str | None = None,
    ) -> None:
        """Record a fallback terminal event if the operation has not already reached a terminal state."""
        if self._operations.is_terminal(op_id):
            return
        current = self._operations.get(op_id)
        if current is None:
            return
        failed_stage = current.stage if status == OperationStatus.FAILED else None
        error = (
            ErrorInfo(
                code=OperationErrorCode.INTERNAL,
                message=error_message or "Operation failed unexpectedly.",
            )
            if status == OperationStatus.FAILED
            else None
        )
        self._operations.record(
            OperationEvent(
                op_id=current.op_id,
                parent_id=current.parent_id,
                kind=current.kind,
                workspace_id=current.workspace_id,
                doc_id=current.doc_id,
                seq=current.seq + 1,
                at=datetime.now(UTC),
                status=status,
                stage=current.stage,
                stage_index=current.stage_index,
                stage_count=current.stage_count,
                failed_stage=failed_stage,
                error=error,
            )
        )

    def _schedule_document_operation(
        self,
        *,
        kind: OperationKind,
        workspace_id: str,
        doc_id: str,
        operation_label: str,
        worker: Callable[[str, ThreadSafeReporter], Any],
        on_finally: Callable[[], Awaitable[None]] | None = None,
    ) -> OperationHandle:
        """Normalize doc_id, check admission, register operation, and schedule background execution.

        Args:
            kind: OperationKind recorded in the operations registry and reporter.
            workspace_id: Tenant workspace ID.
            doc_id: Raw relative document POSIX path to normalize.
            operation_label: Prefix used in cancellation and failure log messages.
            worker: Synchronous callable invoked on the worker pool with ``(norm_doc_id, reporter)``.
            on_finally: Optional async cleanup callback awaited after admission exits.

        Returns:
            OperationHandle recording initial QUEUED state.

        Raises:
            QueueFullError: If admission wait queue is saturated.
        """
        norm_doc_id = normalize_doc_id(doc_id)
        self._assert_admissible(workspace_id, norm_doc_id)

        handle = self._operations.register(
            kind=kind,
            workspace_id=workspace_id,
            doc_id=norm_doc_id,
        )

        async def _run() -> None:
            """Execute the admitted operation on the worker pool."""
            try:
                async with self._gate.admit(workspace_id, norm_doc_id):
                    loop = asyncio.get_running_loop()
                    reporter = ThreadSafeReporter(
                        op_id=handle.op_id,
                        kind=kind,
                        workspace_id=workspace_id,
                        doc_id=norm_doc_id,
                        loop=loop,
                        on_event=self._operations.record,
                    )
                    await self._run_in_executor(
                        self._executor,
                        worker,
                        norm_doc_id,
                        reporter,
                    )
            except asyncio.CancelledError:
                logger.info("%s %s cancelled", operation_label, handle.op_id)
                self._ensure_terminal(handle.op_id, OperationStatus.CANCELLED)
            except Exception as exc:
                logger.exception("%s %s failed", operation_label, handle.op_id)
                self._ensure_terminal(
                    handle.op_id,
                    OperationStatus.FAILED,
                    error_message=f"{operation_label} failed unexpectedly ({type(exc).__name__}).",
                )
            finally:
                if on_finally is not None:
                    await on_finally()

        task = asyncio.create_task(_run())

        def _on_done(done_task: asyncio.Task[None]) -> None:
            if done_task.cancelled():
                self._ensure_terminal(handle.op_id, OperationStatus.CANCELLED)
            elif (exc := done_task.exception()) is not None:
                self._ensure_terminal(
                    handle.op_id,
                    OperationStatus.FAILED,
                    error_message=f"{operation_label} failed unexpectedly ({type(exc).__name__}).",
                )

        task.add_done_callback(_on_done)
        self._track_task(task)
        return handle

    async def ingest_file(
        self,
        workspace_id: str,
        file_path: Path | str,
        actor: str = "system",
        ingestion_root: Path | str | None = None,
        cleanup_on_completion: bool = False,
        source_url: str | None = None,
        show_quote: bool | None = None,
    ) -> OperationHandle:
        """Schedule a single file ingestion through admission and worker pool.

        Args:
            workspace_id: Tenant workspace ID.
            file_path: Path to target document file.
            actor: Identity of actor initiating ingestion.
            ingestion_root: Optional root directory to derive doc_id.
            cleanup_on_completion: Whether to delete the ingestion root staging dir after completion.

        Returns:
            OperationHandle recording initial QUEUED state.

        Raises:
            QueueFullError: If admission wait queue is saturated.
        """
        allowed_root, root, path = resolve_workspace_file(
            workspace_id,
            file_path,
            ingestion_root=ingestion_root,
            allow_upload_staging=cleanup_on_completion,
        )
        rel_path = path.relative_to(root).as_posix()

        on_finally: Callable[[], Awaitable[None]] | None = None
        if cleanup_on_completion and root != allowed_root:

            async def _cleanup() -> None:
                try:
                    await asyncio.to_thread(shutil.rmtree, root, ignore_errors=True)
                except asyncio.CancelledError:
                    shutil.rmtree(root, ignore_errors=True)

            on_finally = _cleanup

        return self._schedule_document_operation(
            kind=OperationKind.INGEST,
            workspace_id=workspace_id,
            doc_id=rel_path,
            operation_label="Ingest file operation",
            worker=lambda _doc_id, reporter: self._pipeline.ingest(
                path,
                workspace_id,
                actor,
                root,
                reporter,
                source_url,
                show_quote,
            ),
            on_finally=on_finally,
        )

    async def ingest_directory(
        self,
        workspace_id: str,
        dir_path: Path | str,
        actor: str = "system",
        recursive: bool = True,
    ) -> OperationHandle:
        """Schedule a directory batch ingestion using shadow slot admission.

        Args:
            workspace_id: Tenant workspace ID.
            dir_path: Directory path to scan and ingest.
            actor: Identity of actor initiating ingestion.
            recursive: Whether to scan subdirectories recursively.

        Returns:
            OperationHandle recording parent directory operation in QUEUED state.

        Raises:
            QueueFullError: If workspace admission capacity is saturated.
        """
        allowed_root, path = resolve_workspace_directory(
            workspace_id,
            dir_path,
            require_relative=False,
        )
        doc_id = path.name
        self._assert_admissible(workspace_id, doc_id)

        parent_handle = self._operations.register(
            kind=OperationKind.INGEST,
            workspace_id=workspace_id,
            doc_id=doc_id,
        )

        async def _run_dir() -> None:
            """Execute the admitted directory ingestion across its child tasks."""
            try:
                async with self._gate.admit_directory(workspace_id, parent_handle.op_id) as session:
                    loop = asyncio.get_running_loop()
                    reporter = ThreadSafeReporter(
                        op_id=parent_handle.op_id,
                        kind=OperationKind.INGEST,
                        workspace_id=workspace_id,
                        doc_id=doc_id,
                        loop=loop,
                        on_event=self._operations.record,
                    )

                    if not path.is_dir():
                        reporter.report_terminal(
                            OperationStatus.FAILED,
                            stage=OperationStage.ACCEPTED,
                            error=ErrorInfo(
                                code=OperationErrorCode.NOT_FOUND,
                                message="Ingestion directory does not exist or is not a directory.",
                            ),
                        )
                        return

                    all_files = iter_confined_files(
                        path,
                        allowed_root,
                        recursive=recursive,
                        extensions=SUPPORTED_EXTENSIONS,
                    )

                    if not all_files:
                        reporter.report_terminal(
                            OperationStatus.SUCCEEDED,
                            stage=OperationStage.ACCEPTED,
                        )
                        return

                    entries_lock = threading.Lock()
                    collected_entries: list[IndexDocumentEntry] = []

                    def _collect_index_entry(entry: IndexDocumentEntry) -> None:
                        with entries_lock:
                            collected_entries.append(entry)

                    async def _flush_collected_entries() -> None:
                        with entries_lock:
                            if not collected_entries:
                                return
                            pending = list(collected_entries)
                            collected_entries.clear()
                        try:
                            await asyncio.shield(
                                self._run_in_executor(
                                    self._executor,
                                    self._document_store.batch_upsert_index_entries,
                                    workspace_id,
                                    pending,
                                )
                            )
                        except (asyncio.CancelledError, RuntimeError):
                            self._document_store.batch_upsert_index_entries(workspace_id, pending)

                    child_tasks: list[tuple[str, asyncio.Task[None]]] = []
                    child_failures: list[tuple[str, BaseException]] = []
                    try:
                        for file in all_files:
                            if session.is_cancelled:
                                break
                            rel = file.relative_to(path).as_posix()
                            child_doc_id = normalize_doc_id(rel)

                            async def _process_child(f: Path = file, c_id: str = child_doc_id) -> None:
                                """Ingest one child document under the directory session.

                                Args:
                                    f: Child file to ingest.
                                    c_id: Normalized document identifier for the child.
                                """
                                c_handle = self._operations.register(
                                    kind=OperationKind.INGEST,
                                    workspace_id=workspace_id,
                                    doc_id=c_id,
                                    parent_id=parent_handle.op_id,
                                )
                                try:
                                    async with session.admit_child(c_id):
                                        c_reporter = ThreadSafeReporter(
                                            op_id=c_handle.op_id,
                                            kind=OperationKind.INGEST,
                                            workspace_id=workspace_id,
                                            doc_id=c_id,
                                            loop=loop,
                                            on_event=self._operations.record,
                                            parent_id=parent_handle.op_id,
                                        )
                                        await self._run_in_executor(
                                            self._executor,
                                            partial(
                                                self._pipeline.ingest,
                                                f,
                                                workspace_id,
                                                actor,
                                                path,
                                                c_reporter,
                                                update_index=False,
                                                index_entry_collector=_collect_index_entry,
                                            ),
                                        )
                                except asyncio.CancelledError:
                                    self._ensure_terminal(c_handle.op_id, OperationStatus.CANCELLED)
                                    raise
                                except Exception as exc:  # logging-guardrail: ignore[broad-except]: re-raised to parent
                                    self._ensure_terminal(
                                        c_handle.op_id,
                                        OperationStatus.FAILED,
                                        error_message=f"Child ingestion failed unexpectedly ({type(exc).__name__}).",
                                    )
                                    raise

                            child_tasks.append((child_doc_id, asyncio.create_task(_process_child())))

                        if child_tasks:
                            results = await asyncio.gather(
                                *(task for _, task in child_tasks),
                                return_exceptions=True,
                            )
                            for (failed_doc_id, _), result in zip(child_tasks, results, strict=True):
                                if isinstance(result, BaseException):
                                    child_failures.append((failed_doc_id, result))
                                    logger.error(
                                        "Directory ingest %s child task failed for doc_id=%s",
                                        parent_handle.op_id,
                                        failed_doc_id,
                                        exc_info=result,
                                    )
                    finally:
                        await _flush_collected_entries()

                    if child_failures:
                        reporter.report_terminal(
                            OperationStatus.FAILED,
                            stage=OperationStage.ACTIVE,
                            failed_stage=OperationStage.ACTIVE,
                            error=ErrorInfo(
                                code=OperationErrorCode.INTERNAL,
                                message=(
                                    f"Directory ingest failed for {len(child_failures)} "
                                    f"of {len(child_tasks)} document(s)."
                                ),
                            ),
                        )
                    else:
                        reporter.report_terminal(
                            OperationStatus.SUCCEEDED,
                            stage=OperationStage.ACTIVE,
                        )
            except asyncio.CancelledError:
                logger.info("Directory ingest %s cancelled", parent_handle.op_id)
                self._ensure_terminal(parent_handle.op_id, OperationStatus.CANCELLED)
            except Exception as exc:
                logger.exception("Directory ingest %s failed", parent_handle.op_id)
                self._ensure_terminal(
                    parent_handle.op_id,
                    OperationStatus.FAILED,
                    error_message=f"Directory ingest failed unexpectedly ({type(exc).__name__}).",
                )

        task = asyncio.create_task(_run_dir())

        def _on_dir_done(done_task: asyncio.Task[None]) -> None:
            if done_task.cancelled():
                self._ensure_terminal(parent_handle.op_id, OperationStatus.CANCELLED)
            elif (exc := done_task.exception()) is not None:
                self._ensure_terminal(
                    parent_handle.op_id,
                    OperationStatus.FAILED,
                    error_message=f"Directory ingest failed unexpectedly ({type(exc).__name__}).",
                )

        task.add_done_callback(_on_dir_done)
        self._track_task(task)
        return parent_handle

    async def reindex(
        self,
        workspace_id: str,
        doc_id: str,
        actor: str = "system",
    ) -> OperationHandle:
        """Schedule discrete reindex operation through admission and worker pool.

        Args:
            workspace_id: Tenant workspace ID.
            doc_id: Relative document POSIX path.
            actor: Identity of the actor initiating re-indexing.

        Returns:
            OperationHandle recording the queued reindex operation.
        """
        return self._schedule_document_operation(
            kind=OperationKind.INDEX,
            workspace_id=workspace_id,
            doc_id=doc_id,
            operation_label="Reindex operation",
            worker=lambda norm_doc_id, reporter: self._pipeline.reindex(
                workspace_id,
                norm_doc_id,
                actor=actor,
                reporter=reporter,
            ),
        )

    async def rollback(
        self,
        workspace_id: str,
        doc_id: str,
        target_version: int,
        actor: str = "system",
    ) -> OperationHandle:
        """Schedule discrete rollback operation through admission and worker pool.

        Args:
            workspace_id: Tenant workspace ID.
            doc_id: Relative document POSIX path.
            target_version: Version to restore as the active version.
            actor: Identity of the actor initiating the rollback.

        Returns:
            OperationHandle recording the queued rollback operation.
        """
        return self._schedule_document_operation(
            kind=OperationKind.ROLLBACK,
            workspace_id=workspace_id,
            doc_id=doc_id,
            operation_label="Rollback operation",
            worker=lambda norm_doc_id, reporter: self._pipeline.rollback(
                workspace_id,
                norm_doc_id,
                target_version,
                actor=actor,
                reporter=reporter,
            ),
        )

    async def retract(
        self,
        workspace_id: str,
        doc_id: str,
        actor: str = "system",
    ) -> OperationHandle:
        """Schedule discrete retract operation through admission and worker pool.

        Args:
            workspace_id: Tenant workspace ID.
            doc_id: Relative document POSIX path.
            actor: Identity of the actor initiating the retraction.

        Returns:
            OperationHandle recording the queued retract operation.
        """
        return self._schedule_document_operation(
            kind=OperationKind.RETRACT,
            workspace_id=workspace_id,
            doc_id=doc_id,
            operation_label="Retract operation",
            worker=lambda norm_doc_id, reporter: self._pipeline.retract(
                workspace_id,
                norm_doc_id,
                actor=actor,
                reporter=reporter,
            ),
        )

    async def delete(
        self,
        workspace_id: str,
        doc_id: str,
        actor: str = "system",
    ) -> OperationHandle:
        """Schedule discrete delete operation through admission and worker pool.

        Args:
            workspace_id: Tenant workspace ID.
            doc_id: Relative document POSIX path.
            actor: Identity of the actor initiating the deletion.

        Returns:
            OperationHandle recording the queued delete operation.
        """
        return self._schedule_document_operation(
            kind=OperationKind.DELETE,
            workspace_id=workspace_id,
            doc_id=doc_id,
            operation_label="Delete operation",
            worker=lambda norm_doc_id, reporter: self._pipeline.delete(
                workspace_id,
                norm_doc_id,
                actor=actor,
                reporter=reporter,
            ),
        )

    # -------------------------------------------------------------------------
    # Read Operations (Direct; Bypass AdmissionGate)
    # -------------------------------------------------------------------------

    async def list_documents(self, workspace_id: str) -> DirectoryIndex:
        """Fetch fast directory index cache directly from S3, bypassing admission gate.

        Args:
            workspace_id: Tenant workspace ID.

        Returns:
            DirectoryIndex describing the workspace documents.
        """
        return await self._run_in_executor(
            self._query_executor,
            self.document_store.get_index,
            workspace_id,
        )

    async def get_document(self, workspace_id: str, doc_id: str) -> DocumentManifest | None:
        """Fetch document manifest directly, bypassing admission gate.

        Args:
            workspace_id: Tenant workspace ID.
            doc_id: Relative document POSIX path.

        Returns:
            DocumentManifest for the document, or None when it does not exist.
        """
        doc_key = self.document_store.get_doc_key(doc_id)
        return await self._run_in_executor(
            self._query_executor,
            self.document_store.get_manifest,
            workspace_id,
            doc_key,
        )

    async def get_document_errors(
        self,
        workspace_id: str,
        doc_ids: list[str],
        *,
        max_concurrency: int = DEFAULT_DOCUMENT_ERRORS_CONCURRENCY,
    ) -> dict[str, DocumentError]:
        """Batch-fetch persisted last_error records for a bounded list of documents.

        Performs at most one S3 bucket existence check per batch and bounds concurrent
        manifest reads with an asyncio.Semaphore.

        Args:
            workspace_id: Tenant workspace ID.
            doc_ids: Bounded list of relative document POSIX paths.
            max_concurrency: Maximum concurrent S3 manifest reads per batch.

        Returns:
            Mapping from normalized doc_id to its persisted DocumentError (omitting
            documents without an error or not found).

        Raises:
            ValueError: If doc_ids exceeds MAX_DOCUMENT_ERRORS_BATCH_SIZE.
            InvalidDocIdError: If any doc_id fails path normalization.
        """
        if len(doc_ids) > MAX_DOCUMENT_ERRORS_BATCH_SIZE:
            raise ValueError(
                f"Too many doc_ids ({len(doc_ids)}); maximum batch size is {MAX_DOCUMENT_ERRORS_BATCH_SIZE}."
            )
        normalized_ids = list(dict.fromkeys(normalize_doc_id(doc_id) for doc_id in doc_ids))
        if not normalized_ids:
            return {}

        bucket_exists = await self._run_in_executor(
            self._query_executor,
            self.document_store.is_bucket_exists,
            workspace_id,
        )
        if not bucket_exists:
            return {}

        semaphore = asyncio.Semaphore(max(1, max_concurrency))

        async def _fetch_one(norm_doc_id: str) -> tuple[str, DocumentError | None]:
            doc_key = self.document_store.get_doc_key(norm_doc_id)
            async with semaphore:
                err = await self._run_in_executor(
                    self._query_executor,
                    partial(
                        self.document_store.get_document_error,
                        workspace_id,
                        doc_key,
                        check_bucket=False,
                    ),
                )
                return norm_doc_id, err

        results = await asyncio.gather(*(_fetch_one(doc_id) for doc_id in normalized_ids))
        return {doc_id: err for doc_id, err in results if err is not None}

    async def update_document_metadata(
        self,
        workspace_id: str,
        doc_id: str,
        *,
        source_url: str | None = None,
        update_source_url: bool = True,
        show_quote: bool | None = None,
        actor: str = "system",
    ) -> DocumentManifest | None:
        """Update mutable business metadata (source_url, show_quote) directly in S3 without re-indexing."""
        norm_doc_id = normalize_doc_id(doc_id)
        doc_key = self.document_store.get_doc_key(norm_doc_id)
        existing = await self._run_in_executor(
            self._executor,
            self.document_store.get_manifest,
            workspace_id,
            doc_key,
        )
        if existing is None or existing.state == DocumentState.DELETED:
            return None

        def _update() -> DocumentManifest:
            kwargs: dict[str, Any] = {"actor": actor}
            if update_source_url:
                kwargs["source_url"] = source_url
            if show_quote is not None:
                kwargs["show_quote"] = show_quote
            return self.document_store.update_document_metadata(
                workspace_id,
                norm_doc_id,
                **kwargs,
            )

        return await self._run_in_executor(self._executor, _update)

    async def list_versions(
        self,
        workspace_id: str,
        doc_id: str,
        *,
        manifest: DocumentManifest | None = None,
    ) -> list[DocumentMetadata]:
        """Fetch version history and metadata directly, bypassing admission gate.

        Args:
            workspace_id: Tenant workspace ID.
            doc_id: Relative document POSIX path.
            manifest: Optional pre-fetched DocumentManifest to avoid a duplicate S3 read.

        Returns:
            Metadata for each stored version, ordered by version number.
        """
        if manifest is None:
            manifest = await self.get_document(workspace_id, doc_id)
        if manifest is None or manifest.latest_version <= 0:
            return []

        doc_key = self.document_store.get_doc_key(doc_id)
        return await self._run_in_executor(
            self._query_executor,
            partial(
                self.document_store.list_version_metadata,
                workspace_id,
                doc_key,
                manifest.latest_version,
                check_bucket=False,
            ),
        )

    async def read_version(
        self,
        workspace_id: str,
        doc_id: str,
        version: int,
    ) -> bytes | None:
        """Stream raw stored content bytes directly, bypassing admission gate.

        Args:
            workspace_id: Tenant workspace ID.
            doc_id: Relative document POSIX path.
            version: Version whose content bytes are read.

        Returns:
            Raw content bytes of the requested version.
        """
        return await self._run_in_executor(
            self._query_executor,
            self.document_store.read_version_content,
            workspace_id,
            doc_id,
            version,
        )

    async def list_audit_events(
        self,
        workspace_id: str,
        doc_id: str,
        *,
        limit: int = DEFAULT_AUDIT_EVENTS_LIMIT,
    ) -> list[AuditEvent]:
        """Fetch recent append-only audit trail events for a document directly, bypassing admission gate.

        Args:
            workspace_id: Tenant workspace ID.
            doc_id: Relative document POSIX path.
            limit: Maximum number of most recent audit events to return.

        Returns:
            Chronologically ordered list of up to ``limit`` recent AuditEvent records.
        """
        return await self._run_in_executor(
            self._query_executor,
            partial(
                self.document_store.list_audit_events,
                workspace_id,
                doc_id,
                limit=limit,
            ),
        )

    async def query(
        self,
        workspace_id: str,
        query_text: str,
        top_k: int = 5,
        relevance_threshold: float | None = None,
        prefetch_limit: int = DEFAULT_PREFETCH_LIMIT,
        method: Literal["hybrid", "dense", "sparse"] = "hybrid",
        task: str = "search",
        coalesce: bool = True,
        max_chunks_per_doc: int = DEFAULT_MAX_CHUNKS_PER_DOC,
    ) -> KnowledgeQueryResult:
        """Execute knowledge retrieval query on the service worker pool without acquiring AdmissionGate.

        Args:
            workspace_id: Tenant workspace identifier.
            query_text: Raw user question/query text.
            top_k: Maximum number of relevant chunks to return (>= 1).
            relevance_threshold: Minimum cosine similarity score in [0.0, 1.0]; None uses the
                workspace's configured calibration.
            prefetch_limit: Number of candidates to prefetch per branch (>= top_k).
            method: Retrieval method: 'hybrid', 'dense', or 'sparse'.
            task: Task prompting prefix identifier.
            coalesce: Whether to coalesce chunks of the same document to prevent overcrowding.
            max_chunks_per_doc: Maximum chunks to merge per document when coalescing.

        Returns:
            KnowledgeQueryResult containing ranked RetrievedChunk instances or INSUFFICIENT_KNOWLEDGE.
        """
        masked_query = sanitize_trace_payload(query_text, workspace_id=workspace_id)
        base_meta: dict[str, Any] = {
            "workspace_id": workspace_id,
            "method": method,
            "top_k": top_k,
            "task": task,
        }
        obs_input = {"query": masked_query, "workspace_id": workspace_id, "method": method, "top_k": top_k}
        with langfuse_observation(
            "kb.query",
            as_type="span",
            input=obs_input,
            metadata=base_meta,
            trace_name="kb.query",
            trace_tags=[f"ws:{workspace_id}", "op:kb_query"],
            trace_metadata=base_meta,
            trace_input=obs_input,
            only_if_no_active_trace=True,
        ) as lf_obs:
            query_call = run_with_otel_context(
                partial(
                    self._retriever.query,
                    workspace_id=workspace_id,
                    query_text=query_text,
                    top_k=top_k,
                    relevance_threshold=relevance_threshold,
                    prefetch_limit=prefetch_limit,
                    method=method,
                    task=task,
                    coalesce=coalesce,
                    max_chunks_per_doc=max_chunks_per_doc,
                )
            )
            try:
                result = await self._run_in_executor(self._query_executor, query_call)
            except Exception as exc:
                update_langfuse_observation(
                    lf_obs,
                    output={"status": "error", "documents_count": 0},
                    metadata={**base_meta, "status": "error", "error": str(exc)},
                    level="ERROR",
                    status_message=str(exc),
                )
                raise
            scores = [round(chunk.similarity, 4) for chunk in result.chunks]
            result_output = {
                "status": result.status.value,
                "documents_count": len(result.chunks),
                "scores": scores,
            }
            update_langfuse_trace(
                lf_obs,
                metadata={**base_meta, **result_output},
                output=result_output,
            )
            update_langfuse_observation(
                lf_obs,
                output=result_output,
                metadata={**base_meta, **result_output},
            )
            return result

    # -------------------------------------------------------------------------
    # Observability & Administration
    # -------------------------------------------------------------------------

    def get_operation(self, op_id: str) -> OperationEvent | None:
        """Retrieve latest snapshot of an operation from memory registry.

        Args:
            op_id: Operation identifier to look up.

        Returns:
            Latest OperationEvent snapshot, or None when unknown.
        """
        return self._operations.get(op_id)

    async def subscribe(self, op_id: str) -> AsyncIterator[str]:
        """Subscribe to SSE stream for a single operation until it terminates.

        Args:
            op_id: Operation identifier to stream.

        Yields:
            SSE formatted text chunks for each operation event.
        """
        async for chunk in stream_operation_events(self._operations, op_id):
            yield chunk

    async def subscribe_workspace(
        self,
        workspace_id: str,
        keepalive_interval: float = 15.0,
    ) -> AsyncIterator[str]:
        """Subscribe to persistent workspace-wide SSE stream.

        Args:
            workspace_id: Workspace identifier to stream.
            keepalive_interval: Inactivity timeout in seconds before a keepalive comment.

        Yields:
            SSE formatted event chunks and keepalive comments.
        """
        async for chunk in stream_workspace_operations(
            self._operations, workspace_id, keepalive_interval=keepalive_interval
        ):
            yield chunk

    async def cancel(self, op_id: str) -> bool:
        """Signal cooperative cancellation for an operation.

        Args:
            op_id: Operation identifier to cancel.

        Returns:
            True if a cancellable directory session was signalled.
        """
        return self._gate.cancel_directory(op_id)

    async def startup(self) -> None:
        """Perform startup initialization and conditional crash recovery reconciliation."""
        settings = get_settings()
        if settings.knowledge_reconcile_on_startup:
            try:
                await self.reconcile()
            except Exception as exc:
                logger.warning(
                    "Startup knowledge reconciliation pass skipped or failed: %s",
                    exc,
                    exc_info=True,
                )

    async def reconcile(
        self,
        workspace_id: str | None = None,
        actor: str = "reconcile",
        *,
        max_workers: int | None = None,
    ) -> dict[str, Any]:
        """Perform crash recovery and state reconciliation across workspaces.

        Recovers stranded STORED documents by triggering indexing under admission gate
        concurrency limits, repairs ACTIVE documents with point count desynchronization,
        purges stale vectors only when outdated or stranded staging points exist, and
        cleans up lingering points for RETRACTED documents. Yields cleanly to any documents
        actively executing in AdmissionGate.

        Args:
            workspace_id: Optional workspace to reconcile; all workspaces when None.
            actor: Identity recorded in audit events for recovery actions.
            max_workers: Optional concurrency override for manifest reads and per-document
                reconciliation checks. When None, scaled dynamically from host/container
                CPU limits, executor capacity, and AdmissionGate limits.

        Returns:
            Dictionary of reconciliation counters describing the actions taken.
        """
        reconcile_concurrency = resolve_reconcile_workers(
            max_workers=max_workers,
            pool_cap=self._max_workers,
            gate_limit=self._gate.global_limit,
        )

        workspaces = (
            [workspace_id]
            if workspace_id is not None
            else await self._run_in_executor(self._executor, self.document_store.list_workspaces)
        )
        documents_checked = 0
        resumed_stored = 0
        repaired_active = 0
        skipped_in_flight = 0
        purged_retracted = 0

        for ws in workspaces:
            with bind_workspace_context(ws):
                manifests_by_key: dict[str, DocumentManifest] = {}
                idx = await self._run_in_executor(
                    self._executor,
                    partial(
                        self.document_store.rebuild_index,
                        ws,
                        max_workers=reconcile_concurrency,
                        manifests_out=manifests_by_key,
                    ),
                )
                if not idx.documents:
                    continue

                collection_exists = bool(
                    await self._run_in_executor(
                        self._executor,
                        self.vector_store.collection_exists,
                        ws,
                    )
                )
                semaphore = asyncio.Semaphore(reconcile_concurrency)

                async def _reconcile_entry(
                    entry_doc_key: str,
                    *,
                    ws_id: str = ws,
                    cached_manifests: dict[str, DocumentManifest] = manifests_by_key,
                    has_collection: bool = collection_exists,
                    sem: asyncio.Semaphore = semaphore,
                ) -> tuple[int, int, int, int]:
                    manifest = cached_manifests.get(entry_doc_key)
                    if manifest is None:
                        async with sem:
                            manifest = await self._run_in_executor(
                                self._executor,
                                self.document_store.get_manifest,
                                ws_id,
                                entry_doc_key,
                            )
                    if manifest is None:
                        return (0, 0, 0, 0)

                    # In-flight guard: skip documents currently undergoing active processing
                    if self._gate.is_active(ws_id, manifest.doc_id):
                        return (0, 0, 1, 0)

                    if manifest.state == DocumentState.STORED:
                        async with self._gate.admit(ws_id, manifest.doc_id):
                            await self._run_in_executor(
                                self._executor,
                                partial(
                                    self._pipeline.reindex,
                                    ws_id,
                                    manifest.doc_id,
                                    actor=actor,
                                ),
                            )
                        return (1, 0, 0, 0)

                    if manifest.state == DocumentState.ACTIVE:
                        if manifest.active_version is not None:
                            needs_repair = False
                            async with sem:
                                meta = await self._run_in_executor(
                                    self._executor,
                                    self.document_store.get_version_metadata,
                                    ws_id,
                                    entry_doc_key,
                                    manifest.active_version,
                                )
                                if meta is not None and meta.chunk_count is not None:
                                    if not has_collection:
                                        pt_count = 0
                                    else:
                                        pt_count = await self._run_in_executor(
                                            self._executor,
                                            partial(
                                                self.vector_store.count_points,
                                                ws_id,
                                                doc_id=manifest.doc_id,
                                                content_sha256=manifest.active_sha256,
                                            ),
                                        )
                                    if pt_count != meta.chunk_count:
                                        needs_repair = True
                                    elif has_collection and manifest.active_sha256 is not None:
                                        total_pt_count = await self._run_in_executor(
                                            self._executor,
                                            partial(
                                                self.vector_store.count_points,
                                                ws_id,
                                                doc_id=manifest.doc_id,
                                                include_staging=True,
                                            ),
                                        )
                                        if total_pt_count > pt_count:
                                            await self._run_in_executor(
                                                self._executor,
                                                self.vector_store.delete_stale_chunks,
                                                ws_id,
                                                manifest.doc_id,
                                                manifest.active_sha256,
                                            )
                            if needs_repair:
                                async with self._gate.admit(ws_id, manifest.doc_id):
                                    await self._run_in_executor(
                                        self._executor,
                                        partial(
                                            self._pipeline.reindex,
                                            ws_id,
                                            manifest.doc_id,
                                            actor=actor,
                                        ),
                                    )
                                return (0, 1, 0, 0)
                        return (0, 0, 0, 0)

                    if manifest.state == DocumentState.RETRACTED and has_collection:
                        async with sem:
                            pt_count = await self._run_in_executor(
                                self._executor,
                                partial(
                                    self.vector_store.count_points,
                                    ws_id,
                                    doc_id=manifest.doc_id,
                                    include_staging=True,
                                ),
                            )
                            if pt_count > 0:
                                await self._run_in_executor(
                                    self._executor,
                                    self.vector_store.delete_document_chunks,
                                    ws_id,
                                    manifest.doc_id,
                                )
                                return (0, 0, 0, 1)

                    return (0, 0, 0, 0)

                documents_checked += len(idx.documents)
                results = await asyncio.gather(*(_reconcile_entry(entry.doc_key) for entry in idx.documents))
                for resumed, repaired, skipped, purged in results:
                    resumed_stored += resumed
                    repaired_active += repaired
                    skipped_in_flight += skipped
                    purged_retracted += purged

        summary = {
            "workspaces": workspaces,
            "documents_checked": documents_checked,
            "resumed_stored": resumed_stored,
            "repaired_active": repaired_active,
            "skipped_in_flight": skipped_in_flight,
            "purged_retracted": purged_retracted,
        }
        logger.info(
            "Knowledge reconciliation completed across %d workspace(s): "
            "checked=%d resumed=%d repaired=%d skipped=%d purged=%d",
            len(workspaces),
            documents_checked,
            resumed_stored,
            repaired_active,
            skipped_in_flight,
            purged_retracted,
        )
        return summary
