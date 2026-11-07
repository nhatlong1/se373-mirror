"""Pydantic schemas and payload contracts for Knowledge Base HTTP endpoints."""

from __future__ import annotations

from typing import Any

from pydantic import Field

from schemas.base import BaseSchema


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
