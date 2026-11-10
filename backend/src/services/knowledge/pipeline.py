"""Knowledge base ingestion pipeline orchestrating steps 1 to 6.

1. Input check
2. Normalisation
3. Structure-aware chunking
4. Embed and index
5. S3 document store upload and versioning
6. Report status
"""

import hashlib
import logging
from datetime import UTC, datetime
from pathlib import Path

from services.knowledge.chunker import StructureAwareChunker
from services.knowledge.document_store import DocumentStore, normalize_doc_id
from services.knowledge.embedder import KnowledgeEmbedder
from services.knowledge.frontmatter import extract_and_strip_frontmatter
from services.knowledge.normalizer import DocumentNormalizer
from services.knowledge.schemas import (
    ChunkMetadata,
    DocType,
    DocumentIngestionStatus,
    DocumentMetadata,
    DocumentState,
    IngestionReport,
    IngestionStatus,
    ProcessedChunk,
)
from services.knowledge.vector_store import VectorStore

logger = logging.getLogger(__name__)

SUPPORTED_EXTENSIONS = {
    ".md": DocType.MARKDOWN,
    ".markdown": DocType.MARKDOWN,
    ".html": DocType.HTML,
    ".pdf": DocType.PDF,
    ".csv": DocType.CSV,
    ".xlsx": DocType.XLSX,
    ".txt": DocType.TXT,
}


# Tài liệu đánh dấu hết hiệu lực trong frontmatter (status: superseded / valid_until: 2026-01-31) không được
# index; vector cũ của nó bị xoá để agent không truy xuất được (BizCare §2.3, UC-02 "tài liệu hết hiệu lực").
INACTIVE_STATUSES = {
    "superseded",
    "expired",
    "retracted",
    "inactive",
    "archived",
    "het-hieu-luc",
}


def frontmatter_inactive_reason(
    frontmatter: dict[str, str], today: str | None = None
) -> str | None:
    status = (frontmatter.get("status") or "").strip().lower()
    if status in INACTIVE_STATUSES:
        return f"status={status}"
    valid_until = (frontmatter.get("valid_until") or "").strip()
    if valid_until:
        today = today or datetime.now(UTC).date().isoformat()
        if valid_until[:10] < today:
            return f"valid_until={valid_until[:10]}"
    return None


class IngestionPipeline:
    """Coordinates end-to-end ingestion of documents into S3 document store and Qdrant."""

    def __init__(
        self,
        normalizer: DocumentNormalizer | None = None,
        chunker: StructureAwareChunker | None = None,
        embedder: KnowledgeEmbedder | None = None,
        document_store: DocumentStore | None = None,
        vector_store: VectorStore | None = None,
        dry_run: bool = False,
    ) -> None:
        self.normalizer = normalizer or DocumentNormalizer()
        self.chunker = chunker or StructureAwareChunker()
        self.dry_run = dry_run

        if not self.dry_run:
            self.embedder = embedder or KnowledgeEmbedder()
            self.document_store = document_store or DocumentStore()
            self.vector_store = vector_store or VectorStore()
        else:
            self.embedder = None
            self.document_store = None
            self.vector_store = None

    def ingest_file(
        self,
        file_path: Path,
        workspace_id: str,
        actor: str,
        custom_doc_id: str | None = None,
        custom_title: str | None = None,
        version: int | None = None,
    ) -> DocumentIngestionStatus:
        """Process a single document through steps 1 to 6.

        Args:
            file_path: Absolute or relative Path to document.
            workspace_id: Tenant workspace ID.
            actor: Identity of actor performing ingestion.
            custom_doc_id: Optional preset doc_id.
            custom_title: Optional preset customer-facing title.
            version: Optional positive integer document revision override.

        Returns:
            DocumentIngestionStatus recording the outcome.
        """
        file_path = Path(file_path)
        filename = file_path.name
        raw_doc_id = custom_doc_id or filename
        title = custom_title or filename

        try:
            doc_id = normalize_doc_id(raw_doc_id)
        except (ValueError, TypeError) as exc:
            return DocumentIngestionStatus(
                doc_id=raw_doc_id,
                uri=raw_doc_id,
                chunks_count=0,
                status=IngestionStatus.FAILED,
                error=f"Invalid doc_id: {exc}",
            )

        if version is not None and (not isinstance(version, int) or version < 1):
            return DocumentIngestionStatus(
                doc_id=doc_id,
                uri=doc_id,
                chunks_count=0,
                status=IngestionStatus.FAILED,
                error=f"version must be a positive integer >= 1, got {version!r}",
            )

        # Step 1: Input Check
        if not file_path.exists():
            return DocumentIngestionStatus(
                doc_id=doc_id,
                uri=doc_id,
                chunks_count=0,
                status=IngestionStatus.FAILED,
                error=f"File does not exist: {file_path}",
            )

        ext = file_path.suffix.lower()
        if ext not in SUPPORTED_EXTENSIONS:
            return DocumentIngestionStatus(
                doc_id=doc_id,
                uri=doc_id,
                chunks_count=0,
                status=IngestionStatus.SKIPPED,
                error=f"Unsupported file format '{ext}'",
            )

        if file_path.stat().st_size == 0:
            return DocumentIngestionStatus(
                doc_id=doc_id,
                uri=doc_id,
                chunks_count=0,
                status=IngestionStatus.FAILED,
                error="File is empty (0 bytes)",
            )

        doc_type = SUPPORTED_EXTENSIONS[ext]

        try:
            doc_key = DocumentStore.get_doc_key(doc_id)
            raw_bytes = file_path.read_bytes()
            content_sha256 = hashlib.sha256(raw_bytes).hexdigest()
            size_bytes = len(raw_bytes)

            already_stored = False
            if not self.dry_run and self.document_store is not None:
                alloc_ver, is_unchanged, cur_state = (
                    self.document_store.check_ingest_candidate(
                        workspace_id, doc_id, raw_bytes
                    )
                )
                if is_unchanged:
                    if cur_state == DocumentState.ACTIVE:
                        return DocumentIngestionStatus(
                            doc_id=doc_id,
                            uri=doc_id,
                            chunks_count=0,
                            status=IngestionStatus.UNCHANGED,
                        )
                    # STORED recovery path: content already in S3
                    target_version = alloc_ver
                    already_stored = cur_state == DocumentState.STORED
                else:
                    target_version = alloc_ver
            else:
                target_version = version or 1

            content_key = DocumentStore.get_content_key(doc_key, target_version)
            now_iso = datetime.now(UTC).isoformat()

            doc_meta = DocumentMetadata(
                schema_version=1,
                doc_id=doc_id,
                doc_key=doc_key,
                version=target_version,
                filename=filename,
                doc_type=doc_type,
                title=title,
                size_bytes=size_bytes,
                sha256=content_sha256,
                content_key=content_key,
                created_at=now_iso,
                created_by=actor,
            )

            # Normalisation & Chunking
            normalized_chunks: list[ProcessedChunk] = []

            if doc_type == DocType.TXT:
                # TXT carries no document structure to split on, so it is
                # neither normalised nor chunked.
                # If an oversized TXT document exceeds the embedding model
                # context length, the embedder call fails and will be caught.
                raw_text = file_path.read_text(encoding="utf-8-sig")
                if not raw_text.strip():
                    normalized_chunks = []
                else:
                    chunk_meta = ChunkMetadata(
                        doc_id=doc_id,
                        content_sha256=content_sha256,
                        version=target_version,
                        title=title,
                        doc_type=DocType.TXT,
                        location=title,
                        heading_path=[title],
                        chunk_index=0,
                        chunk_count=1,
                        embedding_model="",
                        indexed_at="",
                        page_content=raw_text,
                    )
                    normalized_chunks = [
                        ProcessedChunk(
                            chunk_id=f"{doc_key}_0",
                            text=raw_text,
                            metadata=chunk_meta,
                        )
                    ]
            elif doc_type == DocType.MARKDOWN:
                raw_text = self.normalizer.normalize_markdown(file_path)
                clean_text, frontmatter = extract_and_strip_frontmatter(raw_text)
                inactive = frontmatter_inactive_reason(frontmatter)
                if inactive:
                    self._purge_inactive(workspace_id, doc_id, actor, inactive)
                    return DocumentIngestionStatus(
                        doc_id=doc_id,
                        uri=doc_id,
                        chunks_count=0,
                        status=IngestionStatus.SKIPPED,
                        error=f"Document is no longer in effect ({inactive}); not indexed",
                    )
                if frontmatter and "title" in frontmatter and frontmatter["title"]:
                    title = str(frontmatter["title"])
                    doc_meta = doc_meta.model_copy(update={"title": title})
                normalized_chunks = self.chunker.chunk_markdown(doc_meta, clean_text)
            elif doc_type == DocType.HTML:
                md_text = self.normalizer.normalize_html(file_path)
                normalized_chunks = self.chunker.chunk_markdown(doc_meta, md_text)
            elif doc_type == DocType.PDF:
                md_text = self.normalizer.normalize_pdf(file_path)
                normalized_chunks = self.chunker.chunk_markdown(doc_meta, md_text)
            elif doc_type == DocType.CSV:
                raw_text = self.normalizer.normalize_csv(file_path)
                normalized_chunks = self.chunker.chunk_tabular_csv(doc_meta, raw_text)
            elif doc_type == DocType.XLSX:
                sheets = self.normalizer.normalize_xlsx(file_path)
                normalized_chunks = self.chunker.chunk_tabular_xlsx(doc_meta, sheets)

            total_chunks = len(normalized_chunks)
            if total_chunks == 0:
                return DocumentIngestionStatus(
                    doc_id=doc_id,
                    uri=doc_id,
                    chunks_count=0,
                    status=IngestionStatus.FAILED,
                    error="Document yielded 0 chunks (empty or only whitespace/headers)",
                )

            for i, chunk in enumerate(normalized_chunks):
                chunk.metadata.chunk_index = i
                chunk.metadata.chunk_count = total_chunks
                chunk.chunk_id = f"{doc_key}_{i}"
                breadcrumb = chunk.metadata.location
                if breadcrumb:
                    chunk.text = f"{breadcrumb}\n\n{chunk.metadata.page_content}"
                else:
                    chunk.text = chunk.metadata.page_content

            # Dry run returns simulated success ACTIVE
            if self.dry_run:
                return DocumentIngestionStatus(
                    doc_id=doc_id,
                    uri=doc_id,
                    chunks_count=len(normalized_chunks),
                    status=IngestionStatus.ACTIVE,
                )

            # Embed, store in S3, and index
            # Past self.dry_run, embedder, vector_store, and document_store must not be None
            # (read __init__). Assertion is done for the LSP and typechecker
            # In production run, start with `python -O` to strip assertions
            assert self.embedder is not None, "embedder cannot be empty"
            assert self.vector_store is not None, "vector_store cannot be empty"
            assert self.document_store is not None, "document_store cannot be empty"

            # 4a. Embed chunk texts first (both dense and sparse before any S3/Qdrant write)
            texts_to_embed = [c.text for c in normalized_chunks]
            embeddings = self.embedder.embed_texts(texts_to_embed)
            if len(embeddings) != len(normalized_chunks):
                raise ValueError(
                    f"Embedder returned {len(embeddings)} vectors for {len(normalized_chunks)} chunks"
                )
            for emb in embeddings:
                if len(emb) != 768:
                    raise ValueError(
                        f"Embedding dimension {len(emb)} != 768 required by schema"
                    )

            sparse_embeddings = self.embedder.embed_sparse_texts(texts_to_embed)
            if len(sparse_embeddings) != len(normalized_chunks):
                raise ValueError(
                    f"Sparse embedder returned {len(sparse_embeddings)} vectors for {len(normalized_chunks)} chunks"
                )

            now_utc = datetime.now(UTC).isoformat()
            for chunk, emb, sparse_emb in zip(
                normalized_chunks, embeddings, sparse_embeddings, strict=True
            ):
                chunk.embedding = emb
                chunk.sparse_embedding = sparse_emb
                chunk.metadata.embedding_model = self.embedder.model_name
                chunk.metadata.indexed_at = now_utc

            # 5. Store original file & audit entry in S3 (if not already stored during recovery)
            stored_in_s3 = already_stored
            if not already_stored:
                self.document_store.store_document(
                    workspace_id=workspace_id,
                    doc_id=doc_id,
                    version=target_version,
                    filename=filename,
                    content_bytes=raw_bytes,
                    actor=actor,
                    extra_metadata=None,
                    doc_type=doc_type,
                    title=title,
                )
                stored_in_s3 = True

            try:
                # 4b. Upsert chunks to Qdrant
                self.vector_store.upsert_chunks(workspace_id, normalized_chunks)

                # 4c. Delete stale points after successful upsert
                self.vector_store.delete_stale_chunks(
                    workspace_id, doc_id, content_sha256
                )

                # 4d. Transition to ACTIVE in DocumentStore
                self.document_store.record_indexed(
                    workspace_id=workspace_id,
                    doc_id=doc_id,
                    version=target_version,
                    chunk_count=len(normalized_chunks),
                    actor=actor,
                )
            except Exception as index_exc:
                if stored_in_s3:
                    try:
                        self.document_store.record_index_failed(
                            workspace_id=workspace_id,
                            doc_id=doc_id,
                            version=target_version,
                            error_message=str(index_exc),
                            actor=actor,
                        )
                    except Exception as rec_exc:  # noqa: BLE001
                        logger.error(
                            "Failed to record index failure for '%s': %s",
                            doc_id,
                            rec_exc,
                        )
                raise

            # Step 6: Report status
            return DocumentIngestionStatus(
                doc_id=doc_id,
                uri=doc_id,
                chunks_count=len(normalized_chunks),
                status=IngestionStatus.ACTIVE,
            )
        except Exception as exc:  # noqa: BLE001
            # any failure including embedding length exceeded generates
            # a failure event
            logger.error("Failed to ingest document '%s': %s", file_path, exc)
            return DocumentIngestionStatus(
                doc_id=doc_id,
                uri=doc_id,
                chunks_count=0,
                status=IngestionStatus.FAILED,
                error=str(exc),
            )

    def _purge_inactive(
        self, workspace_id: str, doc_id: str, actor: str, reason: str
    ) -> None:
        """Delete the vectors of an expired document and mark it RETRACTED if it is already in the store."""
        if self.dry_run:
            return
        assert self.vector_store is not None and self.document_store is not None
        try:
            self.vector_store.delete_document_chunks(workspace_id, doc_id)
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "Failed to purge vectors of inactive doc '%s': %s", doc_id, exc
            )
        try:
            self.document_store.retract(
                workspace_id, doc_id, actor=actor, reason=reason
            )
        except ValueError:
            pass  # chưa từng được nạp (hoặc đã xoá): không có gì để rút
        except Exception as exc:  # noqa: BLE001
            logger.error("Failed to retract inactive doc '%s': %s", doc_id, exc)

    def retract_document(
        self, workspace_id: str, doc_id: str, actor: str, reason: str = ""
    ) -> None:
        """Withdraw a document from the store: RETRACTED status in S3 and all of its vectors deleted from Qdrant.

        After this, related questions can no longer retrieve the old content (no re-indexing needed).
        """
        if self.dry_run:
            return
        assert self.vector_store is not None and self.document_store is not None
        norm = normalize_doc_id(doc_id)
        self.document_store.retract(workspace_id, norm, actor=actor, reason=reason)
        self.vector_store.delete_document_chunks(workspace_id, norm)

    def ingest_directory(
        self,
        directory_path: Path,
        workspace_id: str,
        actor: str,
        version: int | None = None,
    ) -> IngestionReport:
        """Ingest all supported documents inside a directory for a workspace."""
        dir_path = Path(directory_path)
        report = IngestionReport(workspace_id=workspace_id)

        if not dir_path.is_dir():
            logger.error("Directory not found: %s", directory_path)
            report.total_documents = 1
            report.failed_documents = 1
            report.documents.append(
                DocumentIngestionStatus(
                    doc_id=dir_path.as_posix(),
                    uri=dir_path.as_posix(),
                    chunks_count=0,
                    status=IngestionStatus.FAILED,
                    error=f"Directory not found: {directory_path}",
                )
            )
            return report

        # Collect and sort all files (including nested subdirectories)
        candidate_files = sorted([f for f in dir_path.rglob("*") if f.is_file()])

        report.total_documents = len(candidate_files)
        for f in candidate_files:
            rel_posix = f.relative_to(dir_path).as_posix()
            try:
                doc_status = self.ingest_file(
                    f,
                    workspace_id,
                    actor=actor,
                    custom_doc_id=rel_posix,
                    version=version,
                )
            except Exception as exc:  # noqa: BLE001
                doc_status = DocumentIngestionStatus(
                    doc_id=rel_posix,
                    uri=rel_posix,
                    chunks_count=0,
                    status=IngestionStatus.FAILED,
                    error=str(exc),
                )
            report.documents.append(doc_status)
            if doc_status.status in (IngestionStatus.ACTIVE, IngestionStatus.STORED):
                if doc_status.chunks_count > 0:
                    report.succeeded_documents += 1
                    report.total_chunks += doc_status.chunks_count
                else:
                    report.failed_documents += 1
            elif doc_status.status == IngestionStatus.UNCHANGED:
                report.unchanged_documents += 1
            elif doc_status.status == IngestionStatus.SKIPPED:
                report.skipped_documents += 1
            else:
                report.failed_documents += 1

        return report
