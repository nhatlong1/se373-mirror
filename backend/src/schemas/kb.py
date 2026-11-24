"""Pydantic schemas and payload contracts for Knowledge Base HTTP endpoints."""

from __future__ import annotations

from typing import Any, Literal, Self

from pydantic import Field, field_validator, model_validator

from schemas.base import BaseSchema
from services.knowledge.retriever import (
    DEFAULT_PREFETCH_LIMIT,
    DEFAULT_RELEVANCE_THRESHOLD,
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
        description="Maximum number of relevant chunks to return.",
    )
    relevance_threshold: float = Field(
        default=DEFAULT_RELEVANCE_THRESHOLD,
        ge=0.0,
        le=1.0,
        description="Minimum cosine similarity threshold score.",
    )
    prefetch_limit: int = Field(
        default=DEFAULT_PREFETCH_LIMIT,
        ge=1,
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


class EditDocumentRequest(BaseSchema):
    """Payload for editing FAQ or policy text and triggering re-indexing (S5)."""

    content: str = Field(
        ...,
        min_length=1,
        description="New raw text content for the document.",
    )
    actor: str = Field(
        default="owner",
        description="Identity of actor editing the document.",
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
