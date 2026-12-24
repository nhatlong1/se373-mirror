"""Typed service ports shared by API v1 dependency providers and endpoint handlers."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any, Literal, Protocol

from services.knowledge.document_store import DEFAULT_AUDIT_EVENTS_LIMIT
from services.knowledge.schemas import (
    AuditEvent,
    DirectoryIndex,
    DocumentError,
    DocumentManifest,
    DocumentMetadata,
    KnowledgeQueryResult,
    OperationEvent,
    OperationHandle,
)

__all__ = ["KnowledgeServiceProtocol"]


class KnowledgeServiceProtocol(Protocol):
    """Typed boundary for KnowledgeService operations consumed by KB HTTP endpoints."""

    async def list_documents(self, workspace_id: str) -> DirectoryIndex:
        """Fetch raw S3 directory index directly."""
        ...

    async def get_document(self, workspace_id: str, doc_id: str) -> DocumentManifest | None:
        """Fetch raw S3 document manifest directly."""
        ...

    async def get_document_errors(self, workspace_id: str, doc_ids: list[str]) -> dict[str, DocumentError]:
        """Batch-fetch persisted last_error records for a bounded list of documents."""
        ...

    async def update_document_metadata(
        self,
        workspace_id: str,
        doc_id: str,
        *,
        source_url: str | None = ...,
        update_source_url: bool = ...,
        show_quote: bool | None = ...,
        actor: str = ...,
    ) -> DocumentManifest | None:
        """Update mutable business metadata (source_url, show_quote) without re-indexing."""
        ...

    async def list_versions(
        self,
        workspace_id: str,
        doc_id: str,
        *,
        manifest: DocumentManifest | None = None,
    ) -> list[DocumentMetadata]:
        """Fetch version history metadata for a document."""
        ...

    async def read_version(self, workspace_id: str, doc_id: str, version: int) -> bytes | None:
        """Read raw stored bytes for a document version."""
        ...

    async def list_audit_events(
        self,
        workspace_id: str,
        doc_id: str,
        *,
        limit: int = DEFAULT_AUDIT_EVENTS_LIMIT,
    ) -> list[AuditEvent]:
        """Fetch recent append-only audit trail events for a document."""
        ...

    async def ingest_file(
        self,
        workspace_id: str,
        file_path: Path | str,
        actor: str = ...,
        ingestion_root: Path | str | None = ...,
        cleanup_on_completion: bool = ...,
        source_url: str | None = ...,
        show_quote: bool | None = ...,
    ) -> OperationHandle:
        """Schedule single-file ingestion."""
        ...

    async def ingest_directory(
        self,
        workspace_id: str,
        dir_path: Path | str,
        actor: str = ...,
        recursive: bool = ...,
    ) -> OperationHandle:
        """Schedule directory batch ingestion."""
        ...

    async def reindex(self, workspace_id: str, doc_id: str, actor: str = ...) -> OperationHandle:
        """Schedule discrete reindex operation."""
        ...

    async def rollback(
        self,
        workspace_id: str,
        doc_id: str,
        target_version: int,
        actor: str = ...,
    ) -> OperationHandle:
        """Schedule discrete version rollback operation."""
        ...

    async def retract(self, workspace_id: str, doc_id: str, actor: str = ...) -> OperationHandle:
        """Schedule discrete retract operation."""
        ...

    async def delete(self, workspace_id: str, doc_id: str, actor: str = ...) -> OperationHandle:
        """Schedule discrete delete operation."""
        ...

    def get_operation(self, op_id: str) -> OperationEvent | None:
        """Retrieve latest snapshot of an operation."""
        ...

    def subscribe(self, op_id: str) -> AsyncIterator[str]:
        """Subscribe to SSE stream for a single operation."""
        ...

    def subscribe_workspace(self, workspace_id: str, keepalive_interval: float = ...) -> AsyncIterator[str]:
        """Subscribe to persistent workspace-wide SSE stream."""
        ...

    async def cancel(self, op_id: str) -> bool:
        """Signal cooperative cancellation for an operation."""
        ...

    async def reconcile(self, workspace_id: str | None = ..., actor: str = ...) -> dict[str, Any]:
        """Perform state reconciliation across workspaces."""
        ...

    async def query(
        self,
        workspace_id: str,
        query_text: str,
        top_k: int = ...,
        relevance_threshold: float | None = ...,
        prefetch_limit: int = ...,
        method: Literal["hybrid", "dense", "sparse"] = ...,
        task: str = ...,
        coalesce: bool = ...,
        max_chunks_per_doc: int = ...,
    ) -> KnowledgeQueryResult:
        """Execute knowledge retrieval query."""
        ...
