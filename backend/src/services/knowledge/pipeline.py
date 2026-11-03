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
import threading
from datetime import UTC, datetime
from pathlib import Path

from services.knowledge.chunker import StructureAwareChunker
from services.knowledge.document_store import DocumentStore, normalize_doc_id
from services.knowledge.embedder import KnowledgeEmbedder
from services.knowledge.frontmatter import extract_and_strip_frontmatter
from services.knowledge.normalizer import DocumentNormalizer
from services.knowledge.reporter import Reporter
from services.knowledge.schemas import (
    ChunkMetadata,
    DocType,
    DocumentIngestionStatus,
    DocumentState,
    ErrorInfo,
    IngestionReport,
    IngestionStatus,
    OperationStage,
    OperationStatus,
    ProcessedChunk,
    RawChunk,
    make_chunk_id,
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
        embedding_limit: int = 2,
        embedding_semaphore: threading.BoundedSemaphore | None = None,
    ) -> None:
        self.normalizer = normalizer or DocumentNormalizer()
        self.chunker = chunker or StructureAwareChunker()
        self.dry_run = dry_run
        self.embedding_semaphore = (
            embedding_semaphore or threading.BoundedSemaphore(embedding_limit)
        )

        if not self.dry_run:
            self.embedder = embedder or KnowledgeEmbedder()
            self.document_store = document_store or DocumentStore()
            self.vector_store = vector_store or VectorStore()
        else:
            self.embedder = None
            self.document_store = None
            self.vector_store = None

    def ingest(
        self,
        file_path: Path,
        workspace_id: str,
        actor: str,
        ingestion_root: Path,
        reporter: Reporter | None = None,
    ) -> DocumentIngestionStatus:
        """Process a single document through steps 1 to 6 (discrete ingest).

        Args:
            file_path: Absolute or relative Path to document.
            workspace_id: Tenant workspace ID.
            actor: Identity of actor performing ingestion.
            ingestion_root: Directory root from which doc_id is derived.
            reporter: Optional Reporter protocol to bridge progress events.

        Returns:
            DocumentIngestionStatus recording the outcome.
        """
        filename = file_path.name
        title = filename

        if ".." in file_path.parts:
            if reporter is not None:
                reporter.report_terminal(
                    OperationStatus.FAILED,
                    failed_stage=OperationStage.ACCEPTED,
                    error=ErrorInfo(
                        code="PATH_TRAVERSAL",
                        message=f"File path contains traversal outside ingestion_root: {file_path}",
                    ),
                )
            return DocumentIngestionStatus(
                doc_id=filename,
                uri=filename,
                chunks_count=0,
                status=IngestionStatus.FAILED,
                error=f"File path contains traversal outside ingestion_root: {file_path}",
            )

        root_path = ingestion_root.resolve()
        try:
            resolved_file = file_path.resolve()
            rel_path = resolved_file.relative_to(root_path)
        except ValueError:
            if reporter is not None:
                reporter.report_terminal(
                    OperationStatus.FAILED,
                    failed_stage=OperationStage.ACCEPTED,
                    error=ErrorInfo(
                        code="PATH_OUTSIDE_ROOT",
                        message=f"File {file_path} is outside ingestion_root {ingestion_root}",
                    ),
                )
            return DocumentIngestionStatus(
                doc_id=filename,
                uri=filename,
                chunks_count=0,
                status=IngestionStatus.FAILED,
                error=f"File {file_path} is outside ingestion_root {ingestion_root}",
            )
        raw_doc_id = rel_path.as_posix()

        try:
            doc_id = normalize_doc_id(raw_doc_id)
        except (ValueError, TypeError) as exc:
            if reporter is not None:
                reporter.report_terminal(
                    OperationStatus.FAILED,
                    failed_stage=OperationStage.ACCEPTED,
                    error=ErrorInfo(
                        code="INVALID_DOC_ID",
                        message=f"Invalid doc_id: {exc}",
                    ),
                )
            return DocumentIngestionStatus(
                doc_id=raw_doc_id,
                uri=raw_doc_id,
                chunks_count=0,
                status=IngestionStatus.FAILED,
                error=f"Invalid doc_id: {exc}",
            )

        # Step 1: Input Check
        if not file_path.exists():
            if reporter is not None:
                reporter.report_terminal(
                    OperationStatus.FAILED,
                    failed_stage=OperationStage.ACCEPTED,
                    error=ErrorInfo(
                        code="FILE_NOT_FOUND",
                        message=f"File does not exist: {file_path}",
                    ),
                )
            return DocumentIngestionStatus(
                doc_id=doc_id,
                uri=doc_id,
                chunks_count=0,
                status=IngestionStatus.FAILED,
                error=f"File does not exist: {file_path}",
            )

        ext = file_path.suffix.lower()
        if ext not in SUPPORTED_EXTENSIONS:
            if reporter is not None:
                reporter.report_terminal(
                    OperationStatus.SKIPPED,
                    failed_stage=OperationStage.ACCEPTED,
                    error=ErrorInfo(
                        code="UNSUPPORTED_FORMAT",
                        message=f"Unsupported file format '{ext}'",
                    ),
                )
            return DocumentIngestionStatus(
                doc_id=doc_id,
                uri=doc_id,
                chunks_count=0,
                status=IngestionStatus.SKIPPED,
                error=f"Unsupported file format '{ext}'",
            )

        if file_path.stat().st_size == 0:
            if reporter is not None:
                reporter.report_terminal(
                    OperationStatus.FAILED,
                    failed_stage=OperationStage.ACCEPTED,
                    error=ErrorInfo(
                        code="EMPTY_FILE",
                        message="File is empty (0 bytes)",
                    ),
                )
            return DocumentIngestionStatus(
                doc_id=doc_id,
                uri=doc_id,
                chunks_count=0,
                status=IngestionStatus.FAILED,
                error="File is empty (0 bytes)",
            )

        doc_type = SUPPORTED_EXTENSIONS[ext]
        reported_terminal = False

        try:
            doc_key = DocumentStore.get_doc_key(doc_id)
            raw_bytes = file_path.read_bytes()
            content_sha256 = hashlib.sha256(raw_bytes).hexdigest()

            already_stored = False
            if not self.dry_run and self.document_store is not None:
                alloc_ver, is_unchanged, cur_state = (
                    self.document_store.check_ingest_candidate(
                        workspace_id, doc_id, raw_bytes
                    )
                )
                if is_unchanged:
                    if cur_state == DocumentState.ACTIVE:
                        if reporter is not None:
                            reporter.report_terminal(
                                OperationStatus.UNCHANGED,
                                stage=OperationStage.ACCEPTED,
                                doc_state=DocumentState.ACTIVE,
                                version=alloc_ver,
                            )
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
                target_version = 1

            # Normalisation & Chunking
            raw_chunks: list[RawChunk] = []

            if doc_type == DocType.TXT:
                # TXT carries no document structure to split on, so it is
                # neither normalised nor chunked.
                # If an oversized TXT document exceeds the embedding model
                # context length, the embedder call fails and will be caught.
                raw_text = file_path.read_text(encoding="utf-8-sig")
                if raw_text.strip():
                    raw_chunks = [
                        RawChunk(
                            text=raw_text,
                            location=title,
                            heading_path=[title],
                            page_content=raw_text,
                        )
                    ]
            elif doc_type == DocType.MARKDOWN:
                raw_text = self.normalizer.normalize_markdown(file_path)
                clean_text, frontmatter = extract_and_strip_frontmatter(raw_text)
                if frontmatter and "title" in frontmatter and frontmatter["title"]:
                    title = str(frontmatter["title"])
                raw_chunks = self.chunker.chunk_markdown(clean_text, title=title)
            elif doc_type == DocType.HTML:
                md_text = self.normalizer.normalize_html(file_path)
                raw_chunks = self.chunker.chunk_markdown(md_text, title=title)
            elif doc_type == DocType.PDF:
                md_text = self.normalizer.normalize_pdf(file_path)
                raw_chunks = self.chunker.chunk_markdown(md_text, title=title)
            elif doc_type == DocType.CSV:
                raw_text = self.normalizer.normalize_csv(file_path)
                raw_chunks = self.chunker.chunk_tabular_csv(raw_text, section_name=title)
            elif doc_type == DocType.XLSX:
                sheets = self.normalizer.normalize_xlsx(file_path)
                raw_chunks = self.chunker.chunk_tabular_xlsx(sheets)

            total_chunks = len(raw_chunks)
            if total_chunks == 0:
                if reporter is not None:
                    reporter.report_terminal(
                        OperationStatus.FAILED,
                        failed_stage=OperationStage.PARSED,
                        error=ErrorInfo(
                            code="ZERO_CHUNKS",
                            message="Document yielded 0 chunks (empty or only whitespace/headers)",
                        ),
                    )
                return DocumentIngestionStatus(
                    doc_id=doc_id,
                    uri=doc_id,
                    chunks_count=0,
                    status=IngestionStatus.FAILED,
                    error="Document yielded 0 chunks (empty or only whitespace/headers)",
                )

            # Pipeline is the single owner of ProcessedChunk and ChunkMetadata
            normalized_chunks: list[ProcessedChunk] = []
            for i, raw in enumerate(raw_chunks):
                breadcrumb = raw.location
                if breadcrumb:
                    embed_text = f"{breadcrumb}\n\n{raw.page_content}"
                else:
                    embed_text = raw.page_content

                chunk_meta = ChunkMetadata(
                    doc_id=doc_id,
                    content_sha256=content_sha256,
                    version=target_version,
                    title=title,
                    doc_type=doc_type,
                    location=raw.location,
                    heading_path=raw.heading_path,
                    chunk_index=i,
                    chunk_count=total_chunks,
                    embedding_model="",
                    indexed_at="",
                    page_content=raw.page_content,
                )
                normalized_chunks.append(
                    ProcessedChunk(
                        chunk_id=make_chunk_id(doc_key, i),
                        text=embed_text,
                        metadata=chunk_meta,
                    )
                )

            if reporter is not None:
                reporter.report(
                    OperationStage.PARSED,
                    progress=(total_chunks, total_chunks),
                )

            # Dry run returns simulated success ACTIVE
            if self.dry_run:
                if reporter is not None:
                    reporter.report(
                        OperationStage.EMBEDDED,
                        progress=(total_chunks, total_chunks),
                    )
                    reporter.report(
                        OperationStage.STORED,
                        doc_state=DocumentState.STORED,
                        version=target_version,
                    )
                    reporter.report(
                        OperationStage.ACTIVE,
                        doc_state=DocumentState.ACTIVE,
                        version=target_version,
                    )
                    reporter.report_terminal(
                        OperationStatus.SUCCEEDED,
                        stage=OperationStage.ACTIVE,
                        doc_state=DocumentState.ACTIVE,
                        version=target_version,
                    )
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

            # 4a. Embed chunk texts first under embedding concurrency cap E
            texts_to_embed = [c.text for c in normalized_chunks]
            with self.embedding_semaphore:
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

            if reporter is not None:
                reporter.report(
                    OperationStage.EMBEDDED,
                    progress=(total_chunks, total_chunks),
                )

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

            if reporter is not None:
                reporter.report(
                    OperationStage.STORED,
                    doc_state=DocumentState.STORED,
                    version=target_version,
                )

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
                if reporter is not None:
                    reporter.report_terminal(
                        OperationStatus.FAILED,
                        failed_stage=OperationStage.ACTIVE,
                        error=ErrorInfo(code="INDEX_FAILED", message=str(index_exc)),
                        doc_state=DocumentState.STORED if stored_in_s3 else None,
                        version=target_version if stored_in_s3 else None,
                    )
                    reported_terminal = True
                raise

            if reporter is not None:
                reporter.report(
                    OperationStage.ACTIVE,
                    doc_state=DocumentState.ACTIVE,
                    version=target_version,
                )
                reporter.report_terminal(
                    OperationStatus.SUCCEEDED,
                    stage=OperationStage.ACTIVE,
                    doc_state=DocumentState.ACTIVE,
                    version=target_version,
                )
                reported_terminal = True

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
            if reporter is not None and not reported_terminal:
                reporter.report_terminal(
                    OperationStatus.FAILED,
                    error=ErrorInfo(code="INGEST_FAILED", message=str(exc)),
                )
                reported_terminal = True
            return DocumentIngestionStatus(
                doc_id=doc_id,
                uri=doc_id,
                chunks_count=0,
                status=IngestionStatus.FAILED,
                error=str(exc),
            )

    def ingest_file(
        self,
        file_path: Path,
        workspace_id: str,
        actor: str,
        ingestion_root: Path,
        reporter: Reporter | None = None,
    ) -> DocumentIngestionStatus:
        """Process a single document through steps 1 to 6.

        Args:
            file_path: Absolute or relative Path to document.
            workspace_id: Tenant workspace ID.
            actor: Identity of actor performing ingestion.
            ingestion_root: Directory root from which doc_id is derived.
            reporter: Optional Reporter protocol to bridge progress events.

        Returns:
            DocumentIngestionStatus recording the outcome.
        """
        return self.ingest(
            file_path=file_path,
            workspace_id=workspace_id,
            actor=actor,
            ingestion_root=ingestion_root,
            reporter=reporter,
        )

    def ingest_directory(
        self,
        directory_path: Path,
        workspace_id: str,
        actor: str,
    ) -> IngestionReport:
        """Ingest all supported documents inside a directory for a workspace."""
        dir_path = directory_path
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
                    ingestion_root=dir_path,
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
