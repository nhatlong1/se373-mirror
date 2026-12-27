"""Pydantic schemas and payload contracts for Knowledge Base HTTP endpoints."""

from __future__ import annotations

from typing import Annotated, Any, Literal, Self

from pydantic import Field, StringConstraints, field_validator, model_validator

from core.base_schema import BaseSchema
from services.knowledge.document_store import MAX_DOCUMENT_ERRORS_BATCH_SIZE
from services.knowledge.retriever import (
    DEFAULT_MAX_CHUNKS_PER_DOC,
    DEFAULT_PREFETCH_LIMIT,
)
from services.knowledge.schemas import DocumentError, OperationEvent, normalize_source_url

MAX_OPERATIONS_STATUS_BATCH_SIZE = 50


class KnowledgeQueryRequest(BaseSchema):
    """Payload contract for knowledge base retrieval query."""

    query_text: str = Field(
        ...,
        description="Raw search query or question text.",
    )
    top_k: int = Field(
        default=5,
        ge=1,
        le=100,
        description="Maximum number of relevant chunks to return.",
    )
    relevance_threshold: float | None = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description="Minimum cosine similarity threshold score; None uses the workspace's configured calibration.",
    )
    prefetch_limit: int = Field(
        default=DEFAULT_PREFETCH_LIMIT,
        ge=1,
        le=200,
        description="Number of candidate points to prefetch per branch.",
    )
    method: Literal["hybrid", "dense", "sparse"] = Field(
        default="hybrid",
        description="Retrieval search strategy.",
    )
    task: str = Field(
        default="search",
        description="Task instruction prompt template identifier.",
    )
    coalesce: bool = Field(
        default=True,
        description="Whether to coalesce chunks of the same document to prevent overcrowding.",
    )
    max_chunks_per_doc: int = Field(
        default=DEFAULT_MAX_CHUNKS_PER_DOC,
        ge=1,
        le=10,
        description="Maximum chunks to merge per document when coalescing.",
    )

    @field_validator("query_text")
    @classmethod
    def validate_query_text_not_blank(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("query_text must be a non-empty string.")
        return v.strip()

    @model_validator(mode="after")
    def validate_prefetch_limit_ge_top_k(self) -> Self:
        if self.prefetch_limit < self.top_k:
            raise ValueError(
                f"prefetch_limit ({self.prefetch_limit}) must be greater than or equal to top_k ({self.top_k})."
            )
        return self


class IngestDirectoryRequest(BaseSchema):
    """Payload for directory batch ingestion."""

    dir_path: str = Field(
        ...,
        description="Relative subpath to directory within the workspace ingestion root.",
    )
    recursive: bool = Field(
        default=True,
        description="Whether to scan subdirectories recursively.",
    )
    actor: str | None = Field(
        default=None,
        deprecated=True,
        description="Deprecated ignored client actor field; authenticated owner username is always used.",
    )


class RollbackRequest(BaseSchema):
    """Payload for document version rollback."""

    target_version: int = Field(
        ...,
        ge=1,
        description="Target version number to rollback to.",
    )
    actor: str | None = Field(
        default=None,
        deprecated=True,
        description="Deprecated ignored client actor field; authenticated owner username is always used.",
    )


class EditDocumentRequest(BaseSchema):
    """Payload for editing FAQ or policy text and triggering re-indexing (S5)."""

    content: Annotated[str, StringConstraints(strip_whitespace=False)] = Field(
        ...,
        min_length=1,
        description="New raw text content for the document.",
    )
    actor: str | None = Field(
        default=None,
        deprecated=True,
        description="Deprecated ignored client actor field; authenticated owner username is always used.",
    )

    @field_validator("content")
    @classmethod
    def validate_content_not_blank(cls, v: str) -> str:
        """Reject empty or whitespace-only document content while preserving surrounding whitespace."""
        if not v or not v.strip():
            raise ValueError("Nội dung tài liệu không được để trống.")
        return v


class UpdateDocumentMetadataRequest(BaseSchema):
    """Payload for updating mutable document metadata (source_url, show_quote) without re-indexing."""

    source_url: str | None = Field(
        default=None,
        description="Optional public business URL (http/https) for clickable citations. Empty string clears it.",
    )
    show_quote: bool | None = Field(
        default=None,
        description="Optional toggle controlling whether verbatim citation excerpts (quote) are shown to customers.",
    )

    @field_validator("source_url")
    @classmethod
    def validate_source_url(cls, v: str | None) -> str | None:
        return normalize_source_url(v)


class DocumentErrorsBatchRequest(BaseSchema):
    """Payload for batch-fetching persisted last_error projections for documents."""

    doc_ids: list[str] = Field(
        ...,
        max_length=MAX_DOCUMENT_ERRORS_BATCH_SIZE,
        description=f"Bounded list of document identifiers (max {MAX_DOCUMENT_ERRORS_BATCH_SIZE}).",
    )


class DocumentErrorsBatchResponse(BaseSchema):
    """Projection response mapping doc_id to its persisted DocumentError."""

    errors: dict[str, DocumentError] = Field(
        default_factory=dict,
        description="Mapping from doc_id to persisted last_error for documents that have an error.",
    )


class OperationsStatusBatchRequest(BaseSchema):
    """Payload for batch-fetching latest OperationEvent snapshots."""

    op_ids: list[str] = Field(
        ...,
        max_length=MAX_OPERATIONS_STATUS_BATCH_SIZE,
        description=f"Bounded list of operation identifiers (max {MAX_OPERATIONS_STATUS_BATCH_SIZE}).",
    )


class OperationsStatusBatchResponse(BaseSchema):
    """Batch response mapping found op_ids to snapshots and listing missing/unauthorized IDs."""

    operations: dict[str, OperationEvent] = Field(
        default_factory=dict,
        description="Mapping from op_id to latest OperationEvent snapshot for matching workspace operations.",
    )
    missing_op_ids: list[str] = Field(
        default_factory=list,
        description="Requested op_ids that were not found or do not belong to the caller's workspace.",
    )


class CancelOperationResponse(BaseSchema):
    """Response for operation cancellation."""

    op_id: str = Field(
        ...,
        description="Operation identifier.",
    )
    cancelled: bool = Field(
        ...,
        description="Whether cancellation flag was successfully set.",
    )


class ReconcileResponse(BaseSchema):
    """Response for administrative workspace reconciliation."""

    workspace_id: str | None = Field(
        default=None,
        description="Reconciled workspace identifier.",
    )
    actor: str = Field(
        default="reconcile",
        description="Actor who initiated reconciliation.",
    )
    stats: dict[str, Any] = Field(
        default_factory=dict,
        description="Reconciliation summary statistics.",
    )
