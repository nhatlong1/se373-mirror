"""Pydantic schemas and metadata contracts for knowledge base ingestion."""

from datetime import datetime
from enum import StrEnum
from typing import Any
from urllib.parse import urlsplit

from pydantic import Field
from qdrant_client import models

from core.base_schema import BaseSchema

MAX_SOURCE_URL_LENGTH = 2048


def normalize_source_url(url: str | None) -> str | None:
    """Validate and normalize an optional business-configured document URL.

    Allows only the http and https schemes, with a valid network location.
    Blank strings normalize to None.
    """
    if url is None:
        return None
    cleaned = url.strip()
    if not cleaned:
        return None
    if len(cleaned) > MAX_SOURCE_URL_LENGTH:
        raise ValueError(f"URL tài liệu quá dài (tối đa {MAX_SOURCE_URL_LENGTH} ký tự).")
    parsed = urlsplit(cleaned)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        raise ValueError("URL tài liệu phải dùng giao thức http hoặc https và có tên miền hợp lệ.")
    return cleaned


class DocType(StrEnum):
    """Document format types supported by the knowledge base."""

    MARKDOWN = "markdown"
    HTML = "html"
    PDF = "pdf"
    CSV = "csv"
    XLSX = "xlsx"
    TXT = "txt"


class DocumentState(StrEnum):
    """S3 Document Store lifecycle states."""

    NONE = "NONE"
    STORED = "STORED"
    ACTIVE = "ACTIVE"
    RETRACTED = "RETRACTED"
    DELETED = "DELETED"


class IngestionStatus(StrEnum):
    """Per-document ingestion outcome and lifecycle state."""

    STORED = "STORED"
    ACTIVE = "ACTIVE"
    RETRACTED = "RETRACTED"
    DELETED = "DELETED"
    FAILED = "FAILED"
    UNCHANGED = "UNCHANGED"
    SKIPPED = "SKIPPED"


class DocumentMetadata(BaseSchema):
    """Metadata for a document version, stored as versions/{n:06d}/meta.json in S3."""

    schema_version: int = Field(default=1, description="Schema revision number.")
    doc_id: str = Field(description="Normalized relative POSIX path from ingestion root.")
    doc_key: str = Field(description="SHA-256 hexadecimal digest of doc_id.")
    version: int = Field(ge=1, description="Contiguous positive integer version.")
    filename: str = Field(description="Original filename.")
    doc_type: DocType = Field(description="Document source type.")
    title: str = Field(description="Customer-facing document title for citations.")
    size_bytes: int = Field(ge=0, description="Raw document file size in bytes.")
    sha256: str = Field(description="SHA-256 hex digest of the raw content bytes.")
    content_key: str = Field(description="S3 object key for raw content bytes.")
    created_at: str = Field(description="ISO-8601 UTC creation timestamp.")
    created_by: str = Field(description="Actor identifier who ingested this version.")
    indexed_at: str | None = Field(default=None, description="ISO-8601 UTC indexing timestamp.")
    chunk_count: int | None = Field(default=None, description="Number of vector chunks indexed.")
    content_deleted_at: str | None = Field(default=None, description="ISO-8601 UTC deletion timestamp.")


class DocumentError(BaseSchema):
    """Error record tracking the last failure in document processing."""

    stage: str = Field(description="Stage where the error occurred (e.g., 'index').")
    message: str = Field(description="Descriptive error message.")
    at: str = Field(description="ISO-8601 UTC timestamp of the error.")


class DocumentManifest(BaseSchema):
    """Document manifest stored as documents/{doc_key}/manifest.json."""

    schema_version: int = Field(default=1, description="Schema revision number.")
    workspace_id: str = Field(description="Owning workspace identifier.")
    doc_id: str = Field(description="Normalized relative POSIX path.")
    doc_key: str = Field(description="SHA-256 hex digest of doc_id.")
    doc_type: DocType = Field(description="Document source type.")
    state: DocumentState = Field(description="Current document lifecycle state.")
    latest_version: int = Field(ge=0, description="Highest contiguous version allocated.")
    latest_sha256: str = Field(description="Content SHA-256 hex of latest_version.")
    active_version: int = Field(ge=0, description="Currently active version for search.")
    active_sha256: str = Field(description="Content SHA-256 hex of active_version.")
    indexed_version: int | None = Field(default=None, description="Version currently indexed in Qdrant.")
    created_at: str = Field(description="ISO-8601 UTC creation timestamp.")
    updated_at: str = Field(description="ISO-8601 UTC update timestamp.")
    retracted_at: str | None = Field(default=None, description="ISO-8601 UTC retraction timestamp.")
    retracted_by: str | None = Field(default=None, description="Actor who retracted the document.")
    deleted_at: str | None = Field(default=None, description="ISO-8601 UTC deletion timestamp.")
    deleted_by: str | None = Field(default=None, description="Actor who deleted the document.")
    last_error: DocumentError | None = Field(default=None, description="Last recorded processing error.")
    source_url: str | None = Field(
        default=None,
        description="Optional business-configured public URL for opening this document from citations.",
    )
    show_quote: bool = Field(
        default=True,
        description="Whether verbatim excerpt (quote) from this document may be displayed in customer citations.",
    )


class IndexDocumentEntry(BaseSchema):
    """Entry for a single document inside index.json."""

    doc_id: str = Field(description="Normalized relative POSIX path.")
    doc_key: str = Field(description="SHA-256 hex digest of doc_id.")
    state: DocumentState = Field(description="Current document state.")
    active_version: int = Field(ge=0, description="Active version number.")
    latest_version: int = Field(ge=0, description="Latest version number.")
    updated_at: str = Field(description="ISO-8601 UTC update timestamp.")
    source_url: str | None = Field(
        default=None,
        description="Optional business-configured public URL for this document.",
    )
    show_quote: bool = Field(
        default=True,
        description="Whether verbatim excerpt (quote) from this document may be displayed in customer citations.",
    )
    has_error: bool = Field(
        default=False,
        description="Whether the document manifest currently records a processing error.",
    )

    @classmethod
    def from_manifest(cls, manifest: DocumentManifest) -> "IndexDocumentEntry":
        """Build an IndexDocumentEntry snapshot from a DocumentManifest.

        Args:
            manifest: Source document manifest containing lifecycle metadata.

        Returns:
            IndexDocumentEntry containing only index metadata (no body text or PII).
        """
        active_version = 0 if manifest.state == DocumentState.DELETED else manifest.active_version
        return cls(
            doc_id=manifest.doc_id,
            doc_key=manifest.doc_key,
            state=manifest.state,
            active_version=active_version,
            latest_version=manifest.latest_version,
            updated_at=manifest.updated_at,
            source_url=manifest.source_url,
            show_quote=manifest.show_quote,
            has_error=manifest.last_error is not None,
        )


class DirectoryIndex(BaseSchema):
    """Directory cache stored as index.json in the workspace bucket."""

    schema_version: int = Field(default=1, description="Schema revision number.")
    workspace_id: str = Field(description="Owning workspace identifier.")
    updated_at: str = Field(description="ISO-8601 UTC update timestamp.")
    documents: list[IndexDocumentEntry] = Field(default_factory=list, description="List of document entries.")


class AuditEventType(StrEnum):
    """Lifecycle event names for document audit trail."""

    INGEST = "ingest"
    INDEX = "index"
    INDEX_FAILED = "index_failed"
    ROLLBACK = "rollback"
    RETRACT = "retract"
    DELETE = "delete"
    UPDATE_METADATA = "update_metadata"


class AuditEvent(BaseSchema):
    """Append-only audit event record stored under audit/{doc_key}/{utc_ts}-{event_id}.json in S3.

    Captures document lifecycle transitions (ingest, index, index_failed, rollback, retract, delete).
    Resurrections are recorded as an ingest event with from_state=DELETED.
    """

    event_id: str = Field(description="Unique UUID string for the event.")
    at: str = Field(description="ISO-8601 UTC timestamp of the event.")
    actor: str = Field(description="Actor or process initiating the transition.")
    doc_id: str = Field(description="Normalized relative POSIX path.")
    event: AuditEventType = Field(description="Lifecycle event name.")
    from_state: DocumentState = Field(description="Pre-transition lifecycle state.")
    to_state: DocumentState = Field(description="Post-transition lifecycle state.")
    version: int = Field(ge=1, description="Version associated with this event.")
    sha256: str = Field(description="Content SHA-256 hex digest.")
    detail: dict[str, Any] = Field(default_factory=dict, description="Transition metadata or reason.")

    def format_key(self, doc_key: str) -> str:
        """Derive the standard S3 key for this audit event entry.

        Args:
            doc_key: SHA-256 hex digest of doc_id.

        Returns:
            Formatted S3 key matching 'audit/{doc_key}/{utc_ts}-{event_id}.json'.
        """
        utc_ts = self.at.replace("-", "").replace(":", "")
        return f"audit/{doc_key}/{utc_ts}-{self.event_id}.json"


class ChunkMetadata(BaseSchema):
    """Metadata accompanying an embedded vector chunk in Qdrant."""

    doc_id: str = Field(description="Unique document identifier POSIX path (Keyword index).")
    content_sha256: str = Field(description="SHA-256 hex digest of the document content (Keyword index).")
    version: int = Field(
        ge=1,
        description="The document version this chunk belongs to (plain metadata).",
    )
    title: str = Field(description="Customer-facing document title for citations.")
    doc_type: DocType = Field(description="Document source format.")
    location: str = Field(description="Hierarchical section breadcrumb display string (e.g., 'Chính sách > Đổi trả').")
    heading_path: list[str] = Field(
        default_factory=list,
        description="Breadcrumb hierarchy as a list of heading strings.",
    )
    chunk_index: int = Field(
        ge=0,
        description="Zero-based sequence index within document.",
    )
    chunk_count: int = Field(
        ge=1,
        description="Total number of chunks produced for this document version.",
    )
    embedding_model: str = Field(
        description="Model identifier used to produce dense vector coordinates.",
    )
    indexed_at: str = Field(
        description="Timestamp when the chunk was indexed in UTC ISO-8601.",
    )
    page_content: str = Field(
        description="Clean raw chunk text content without prepended breadcrumb.",
    )
    is_staging: bool = Field(
        default=False,
        description="Whether this chunk is staged and excluded from active retrieval queries (Bool index).",
    )
    index_generation: str | None = Field(
        default=None,
        description="Per-indexing-run generation identifier for same-content reindex isolation (Keyword index).",
    )


class SparseVector(BaseSchema):
    """Sparse vector coordinates for keyword/BM25 retrieval."""

    indices: list[int] = Field(description="Sparse dimension indices.")
    values: list[float] = Field(description="Sparse dimension values.")


def make_chunk_id(
    doc_key: str,
    index: int,
    content_sha256: str | None = None,
    index_generation: str | None = None,
) -> str:
    """Generate a deterministic chunk identifier scoped by document key, version, and run generation.

    Args:
        doc_key: Document identity key (e.g. SHA-256 hex digest of doc_id).
        index: Zero-based sequence index of the chunk within the document.
        content_sha256: Optional content SHA-256 hex digest for version-disjoint point IDs.
        index_generation: Optional per-run generation identifier for same-content reindex isolation.

    Returns:
        Deterministic string identifier:
        - '{doc_key}_{index}' when neither content_sha256 nor index_generation is supplied.
        - '{doc_key}_{content_sha256}_{index}' when only content_sha256 is supplied.
        - '{doc_key}_{content_sha256}_{index_generation}_{index}' when both are supplied.
        - '{doc_key}_{index_generation}_{index}' when only index_generation is supplied.

    Raises:
        ValueError: If doc_key is empty, index is negative, or an optional scope argument is blank.
    """
    if not doc_key or not doc_key.strip():
        raise ValueError("doc_key must be a non-empty string.")
    if index < 0:
        raise ValueError("Chunk index must be non-negative.")

    parts = [doc_key.strip()]
    if content_sha256 is not None:
        clean_sha = content_sha256.strip()
        if not clean_sha:
            raise ValueError("content_sha256 must be a non-empty string when provided.")
        parts.append(clean_sha)
    if index_generation is not None:
        clean_gen = index_generation.strip()
        if not clean_gen:
            raise ValueError("index_generation must be a non-empty string when provided.")
        parts.append(clean_gen)
    parts.append(str(index))
    return "_".join(parts)


class RawChunk(BaseSchema):
    """Structural chunk emitted by StructureAwareChunker before pipeline metadata stamping."""

    text: str = Field(description="Raw chunk text content.")
    location: str = Field(description="Hierarchical section breadcrumb display string.")
    heading_path: list[str] = Field(
        default_factory=list,
        description="Breadcrumb hierarchy as a list of heading strings.",
    )
    page_content: str = Field(
        description="Clean raw chunk text content without prepended breadcrumb.",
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
    sparse_embedding: SparseVector | None = Field(
        default=None,
        description="Sparse vector coordinates for BM25.",
    )


class DocumentIngestionStatus(BaseSchema):
    """Per-document ingestion outcome."""

    doc_id: str
    uri: str
    chunks_count: int = 0
    status: IngestionStatus = IngestionStatus.STORED
    error: str | None = None


class IngestionReport(BaseSchema):
    """Comprehensive summary of an ingestion run."""

    workspace_id: str
    total_documents: int = 0
    succeeded_documents: int = 0
    failed_documents: int = 0
    unchanged_documents: int = 0
    skipped_documents: int = 0
    total_chunks: int = 0
    documents: list[DocumentIngestionStatus] = Field(default_factory=list)


class OperationKind(StrEnum):
    """Supported lifecycle operation kinds."""

    INGEST = "ingest"
    INDEX = "index"
    ROLLBACK = "rollback"
    RETRACT = "retract"
    DELETE = "delete"
    UPDATE_METADATA = "update_metadata"
    INGEST_DIRECTORY = "ingest_directory"


class OperationStage(StrEnum):
    """Static stage progression states."""

    ACCEPTED = "ACCEPTED"
    PARSED = "PARSED"
    EMBEDDED = "EMBEDDED"
    STORED = "STORED"
    ACTIVE = "ACTIVE"
    RETRACTED = "RETRACTED"
    DELETED = "DELETED"


class OperationStatus(StrEnum):
    """Execution and outcome status for operations."""

    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    UNCHANGED = "UNCHANGED"
    SKIPPED = "SKIPPED"
    CANCELLED = "CANCELLED"


STAGE_SEQUENCES: dict[OperationKind, list[OperationStage]] = {
    OperationKind.INGEST: [
        OperationStage.ACCEPTED,
        OperationStage.PARSED,
        OperationStage.EMBEDDED,
        OperationStage.STORED,
        OperationStage.ACTIVE,
    ],
    OperationKind.INDEX: [
        OperationStage.ACCEPTED,
        OperationStage.PARSED,
        OperationStage.EMBEDDED,
        OperationStage.STORED,
        OperationStage.ACTIVE,
    ],
    OperationKind.ROLLBACK: [
        OperationStage.ACCEPTED,
        OperationStage.PARSED,
        OperationStage.EMBEDDED,
        OperationStage.STORED,
        OperationStage.ACTIVE,
    ],
    OperationKind.RETRACT: [
        OperationStage.ACCEPTED,
        OperationStage.RETRACTED,
    ],
    OperationKind.DELETE: [
        OperationStage.ACCEPTED,
        OperationStage.DELETED,
    ],
}


class OperationErrorCode(StrEnum):
    """Stable machine-readable error codes for knowledge operations."""

    INVALID_PATH = "INVALID_PATH"
    INVALID_WORKSPACE = "INVALID_WORKSPACE"
    UNSUPPORTED_TYPE = "UNSUPPORTED_TYPE"
    PARSE_FAILED = "PARSE_FAILED"
    ZERO_CHUNKS = "ZERO_CHUNKS"
    EMBED_REJECTED = "EMBED_REJECTED"
    EMBED_DIM_MISMATCH = "EMBED_DIM_MISMATCH"
    S3_WRITE_FAILED = "S3_WRITE_FAILED"
    INDEX_FAILED = "INDEX_FAILED"
    QUEUE_FULL = "QUEUE_FULL"
    STATE_CONFLICT = "STATE_CONFLICT"
    NOT_FOUND = "NOT_FOUND"
    INTERNAL = "INTERNAL"


class ErrorInfo(BaseSchema):
    """Stable error details for failed operation events."""

    code: OperationErrorCode = Field(description="Stable machine-readable error code.")
    message: str = Field(description="Human-readable safe error message.")


class OperationEvent(BaseSchema):
    """Snapshot event emitted during or at completion of an operation."""

    op_id: str = Field(description="Unique operation identifier.")
    parent_id: str | None = Field(
        default=None,
        description="Parent operation identifier for child directory tasks.",
    )
    kind: OperationKind = Field(description="Operation kind.")
    workspace_id: str = Field(description="Workspace identifier.")
    doc_id: str = Field(description="Document identifier.")
    seq: int = Field(
        ge=0,
        description="Monotonically increasing sequence number per operation.",
    )
    at: datetime = Field(description="UTC timestamp of the event.")
    status: OperationStatus = Field(description="Current status of the operation.")
    stage: OperationStage = Field(description="Current stage in the operation pipeline.")
    stage_index: int = Field(
        ge=0,
        description="Zero-based index of the current stage.",
    )
    stage_count: int = Field(
        ge=1,
        description="Total number of stages in the operation sequence.",
    )
    progress: tuple[int, int] | None = Field(
        default=None,
        description="Sub-stage progress counter, e.g. (completed_units, total_units).",
    )
    failed_stage: OperationStage | None = Field(
        default=None,
        description="Stage where a failure occurred if status is FAILED.",
    )
    error: ErrorInfo | None = Field(
        default=None,
        description="Structured error details if status is FAILED.",
    )
    doc_state: DocumentState | None = Field(
        default=None,
        description="S3 document store lifecycle state after this event.",
    )
    version: int | None = Field(
        default=None,
        ge=1,
        description="Document version associated with this event.",
    )
    document_entry: IndexDocumentEntry | None = Field(
        default=None,
        description="Optional IndexDocumentEntry snapshot for incremental client updates.",
    )


class OperationHandle(BaseSchema):
    """Handle returned upon asynchronous admission of an operation."""

    op_id: str = Field(description="Unique operation identifier.")
    workspace_id: str = Field(description="Workspace identifier.")
    doc_id: str = Field(description="Document identifier.")
    kind: OperationKind = Field(description="Operation kind.")
    parent_id: str | None = Field(
        default=None,
        description="Parent operation identifier for child directory tasks.",
    )
    status: OperationStatus = Field(
        default=OperationStatus.QUEUED,
        description="Initial status of the operation upon admission.",
    )
    submitted_at: datetime = Field(
        description="UTC timestamp when the operation was accepted.",
    )


class QueryStatus(StrEnum):
    """Status outcome of a knowledge query."""

    RETRIEVED = "RETRIEVED"
    INSUFFICIENT_KNOWLEDGE = "INSUFFICIENT_KNOWLEDGE"


class RetrievedChunk(BaseSchema):
    """Individual retrieved and gated passage chunk."""

    similarity: float = Field(
        description=(
            "Cosine similarity between query dense vector and chunk dense vector, "
            "or 0.0 when dense cosine gating is bypassed (method='sparse' with relevance_threshold=0.0)."
        )
    )
    fused_rank: int = Field(
        ge=0,
        description="Pre-gate zero-based RRF position in Qdrant's fused response.",
    )
    coalesced_chunk_indices: list[int] = Field(
        default_factory=list,
        description=(
            "Ordered zero-based chunk indices merged when coalescing is enabled; empty list when uncoalesced."
        ),
    )
    chunk_metadata: ChunkMetadata = Field(description="Structured chunk metadata payload stored in Qdrant.")

    @classmethod
    def from_scored_point(
        cls,
        point: models.ScoredPoint,
        similarity: float,
        fused_rank: int,
    ) -> "RetrievedChunk":
        """Strictly deserialize a Qdrant ScoredPoint into a RetrievedChunk.

        Args:
            point: ScoredPoint returned by Qdrant hybrid query.
            similarity: Cosine similarity computed against dense query vector.
            fused_rank: Pre-gate zero-based RRF position in Qdrant response.

        Returns:
            RetrievedChunk instance containing similarity, fused_rank, and ChunkMetadata.

        Raises:
            ValueError: If point has no payload.
            ValidationError: If payload violates ChunkMetadata schema.
        """
        if not point.payload:
            raise ValueError(f"Candidate point '{point.id}' has no payload.")
        metadata = ChunkMetadata.model_validate(point.payload)
        return cls(
            similarity=similarity,
            fused_rank=fused_rank,
            chunk_metadata=metadata,
        )

    @classmethod
    def from_record(
        cls,
        record: models.Record,
        *,
        similarity: float = 0.0,
        fused_rank: int = 0,
    ) -> "RetrievedChunk":
        """Strictly deserialize a Qdrant Record into a RetrievedChunk.

        Args:
            record: Record returned by Qdrant scroll.
            similarity: Similarity score to attach (0.0 when dense gating is bypassed).
            fused_rank: Zero-based position to attach.

        Returns:
            RetrievedChunk instance containing similarity, fused_rank, and ChunkMetadata.

        Raises:
            ValueError: If record has no payload.
            ValidationError: If payload violates ChunkMetadata schema.
        """
        if not record.payload:
            raise ValueError(f"Record '{record.id}' has no payload.")
        metadata = ChunkMetadata.model_validate(record.payload)
        return cls(
            similarity=similarity,
            fused_rank=fused_rank,
            chunk_metadata=metadata,
        )


class KnowledgeQueryResult(BaseSchema):
    """Typed result of a knowledge base query."""

    workspace_id: str = Field(description="Owning workspace identifier.")
    status: QueryStatus = Field(description="Query outcome status.")
    relevance_threshold: float = Field(description="Relevance threshold applied to candidate chunks.")
    chunks: list[RetrievedChunk] = Field(
        default_factory=list,
        description="Compact list of 0 .. top_k kept chunks, never padded with None.",
    )


class ChunkReadResult(BaseSchema):
    """Typed result of an ordered, version-pinned bounded chunk read."""

    workspace_id: str = Field(description="Owning workspace identifier.")
    doc_id: str = Field(description="Requested document identifier.")
    start_chunk: int = Field(
        ge=0,
        description="Requested zero-based start chunk offset (clamped to >= 0).",
    )
    limit: int = Field(
        description="Requested maximum number of chunks to return.",
    )
    total_chunks: int = Field(
        ge=0,
        description="Total number of active, version-pinned chunks available for the document.",
    )
    chunks: list[RetrievedChunk] = Field(
        default_factory=list,
        description="Ordered source passages sorted by chunk_index ascending (empty when none match).",
    )


class DraftCitation(BaseSchema):
    """Citation reference emitted in a structured RAG answer draft."""

    source: int = Field(description="Number [n] of the source containing the information")
    quote: str = Field(description="Passage copied VERBATIM from that source, 1 sentence or 1 line")


class CitedAnswerDraft(BaseSchema):
    """Structured answer draft with source citations verified by Knowledge Service."""

    answerable: bool = Field(description="true if the SOURCES answer the question")
    answer: str = Field(
        default="",
        description="Answer for the customer (in Vietnamese), empty if answerable=false",
    )
    citations: list[DraftCitation] = Field(default_factory=list)


FaqDraft = CitedAnswerDraft


class CitationVerificationResult(BaseSchema):
    """Outcome of deterministic citation and numerical grounding verification."""

    is_valid: bool = Field(
        description="True when at least one valid citation is verified and no unsupported numbers exist."
    )
    answer: str = Field(
        default="",
        description="Cleaned answer text with inline numeric citation markers stripped.",
    )
    citations: list[dict[str, Any]] = Field(
        default_factory=list,
        description="Deduplicated verified citation records.",
    )
    cited_texts: list[str] = Field(
        default_factory=list,
        description="Sanitized source texts backing the verified citations.",
    )
    errors: list[str] = Field(
        default_factory=list,
        description="Verification errors in Vietnamese for retry feedback.",
    )
