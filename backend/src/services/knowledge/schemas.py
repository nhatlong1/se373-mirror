"""Pydantic schemas and metadata contracts for knowledge base ingestion."""

from datetime import datetime, timezone
from enum import StrEnum

from pydantic import Field

from schemas.base import BaseSchema


class DocType(StrEnum):
    """Document format types supported by the knowledge base."""

    MARKDOWN = "markdown"
    HTML = "html"
    PDF = "pdf"
    CSV = "csv"
    XLSX = "xlsx"
    TXT = "txt"


class DocStatus(StrEnum):
    """Lifecycle status of a document chunk."""

    ACTIVE = "active"
    SUPERSEDED = "superseded"


class DocumentMetadata(BaseSchema):
    """Metadata representing an ingested source document."""

    doc_id: str = Field(
        description="Unique document identifier, shared with document store."
    )
    workspace_id: str = Field(description="Owning tenant workspace identifier.")
    title: str = Field(description="Customer-facing document title for citations.")
    uri: str = Field(description="Original file path or location URI.")
    doc_type: DocType = Field(description="Document source type.")
    version: str = Field(
        default="1.0.0", description="Document revision version string."
    )
    status: DocStatus = Field(default=DocStatus.ACTIVE, description="Lifecycle status.")
    updated_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description="Timestamp of last update in UTC.",
    )


class ChunkMetadata(DocumentMetadata):
    """Metadata accompanying an embedded vector chunk in Qdrant."""

    section: str = Field(
        description="Hierarchical section path in normalized text (e.g., 'Chính sách > Thời hạn')."
    )
    chunk_index: int = Field(
        ge=0, description="Zero-based sequence index within document."
    )


class ProcessedChunk(BaseSchema):
    """Represents a chunk prepared for vector indexing."""

    chunk_id: str = Field(description="Deterministic unique ID for the chunk point.")
    text: str = Field(description="Payload text content to be embedded and retrieved.")
    metadata: ChunkMetadata = Field(description="Structured metadata payload.")
    embedding: list[float] | None = Field(
        default=None,
        description="Vector embedding coordinates (length 768).",
    )


class DocumentIngestionStatus(BaseSchema):
    """Per-document ingestion outcome."""

    doc_id: str
    uri: str
    chunks_count: int = 0
    status: str = "indexed"  # 'indexed' | 'failed' | 'pending'
    error: str | None = None


class IngestionReport(BaseSchema):
    """Comprehensive summary of an ingestion run across workspaces."""

    workspace_id: str
    total_documents: int = 0
    succeeded_documents: int = 0
    failed_documents: int = 0
    total_chunks: int = 0
    documents: list[DocumentIngestionStatus] = Field(default_factory=list)
