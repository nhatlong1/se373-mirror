"""Pydantic schemas and payload contracts for Knowledge Base HTTP endpoints."""

from __future__ import annotations

from typing import Any, Literal, Self

from pydantic import Field, field_validator, model_validator

from core.base_schema import BaseSchema
from services.knowledge.retriever import (
    DEFAULT_MAX_CHUNKS_PER_DOC,
    DEFAULT_PREFETCH_LIMIT,
)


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
        description="Absolute or relative path to directory on server.",
    )
    recursive: bool = Field(
        default=True,
        description="Whether to scan subdirectories recursively.",
    )
    actor: str = Field(
        default="system",
        description="Identity of actor initiating ingestion.",
    )


class RollbackRequest(BaseSchema):
    """Payload for document version rollback."""

    target_version: int = Field(
        ...,
        ge=1,
        description="Target version number to rollback to.",
    )
    actor: str = Field(
        default="system",
        description="Identity of actor initiating rollback.",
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
