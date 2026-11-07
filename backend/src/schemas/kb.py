"""Pydantic schemas and payload contracts for Knowledge Base HTTP endpoints."""

from __future__ import annotations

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
