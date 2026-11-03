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
import tempfile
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
    DocumentManifest,
    DocumentState,
    ErrorInfo,
    IngestionReport,
    IngestionStatus,
    OperationErrorCode,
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

    @staticmethod
    def _fail(
        doc_id: str,
        code: OperationErrorCode,
        message: str,
        *,
        reporter: Reporter | None = None,
        failed_stage: OperationStage | None = OperationStage.ACCEPTED,
        status: IngestionStatus = IngestionStatus.FAILED,
        op_status: OperationStatus = OperationStatus.FAILED,
        doc_state: DocumentState | None = None,
        version: int | None = None,
    ) -> DocumentIngestionStatus:
        """Report terminal failure/skip event and construct DocumentIngestionStatus."""
        if reporter is not None:
            reporter.report_terminal(
                op_status,
                failed_stage=failed_stage,
                error=ErrorInfo(code=code, message=message),
                doc_state=doc_state,
                version=version,
            )
        return DocumentIngestionStatus(
            doc_id=doc_id,
            uri=doc_id,
            chunks_count=0,
            status=status,
            error=message,
        )

    def _validate_existing_document(
        self,
        workspace_id: str,
        doc_id: str,
        reporter: Reporter | None,
        *,
        allow_deleted: bool = False,
    ) -> tuple[str, str, DocumentManifest] | DocumentIngestionStatus:
        """Normalize doc_id and fetch non-deleted DocumentManifest, or return failure status."""
        assert self.document_store is not None, "document_store cannot be empty"
        try:
            norm_doc_id = normalize_doc_id(doc_id)
        except (ValueError, TypeError) as exc:
            return self._fail(
                doc_id,
                OperationErrorCode.INVALID_DOC_ID,
                f"Invalid doc_id: {exc}",
                reporter=reporter,
            )

        doc_key = self.document_store.get_doc_key(norm_doc_id)
        manifest = self.document_store.get_manifest(workspace_id, doc_key)
        if manifest is None:
            return self._fail(
                norm_doc_id,
                OperationErrorCode.DOC_NOT_FOUND,
                f"Document '{norm_doc_id}' not found.",
                reporter=reporter,
            )

        if not allow_deleted and manifest.state == DocumentState.DELETED:
            return self._fail(
                norm_doc_id,
                OperationErrorCode.DOC_DELETED,
                f"Document '{norm_doc_id}' has been deleted.",
                reporter=reporter,
            )

        return norm_doc_id, doc_key, manifest

    def _extract_raw_chunks(
        self,
        file_path: Path,
        doc_type: DocType,
        default_title: str,
    ) -> tuple[list[RawChunk], str]:
        """Normalize and chunk a file on disk according to its DocType."""
        title = default_title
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

        return raw_chunks, title

    def _parse_and_build_chunks(
        self,
        file_path: Path,
        doc_id: str,
        doc_key: str,
        doc_type: DocType,
        default_title: str,
        target_version: int,
        content_sha256: str,
        reporter: Reporter | None,
        zero_chunks_message: str,
    ) -> tuple[list[ProcessedChunk], str] | DocumentIngestionStatus:
        """Normalize, chunk, stamp ChunkMetadata, and report PARSED stage."""
        raw_chunks, title = self._extract_raw_chunks(
            file_path=file_path,
            doc_type=doc_type,
            default_title=default_title,
        )
        total_chunks = len(raw_chunks)
        if total_chunks == 0:
            return self._fail(
                doc_id,
                OperationErrorCode.ZERO_CHUNKS,
                zero_chunks_message,
                reporter=reporter,
                failed_stage=OperationStage.PARSED,
            )

        # Pipeline is the single owner of ProcessedChunk and ChunkMetadata
        normalized_chunks: list[ProcessedChunk] = []
        for i, raw in enumerate(raw_chunks):
            breadcrumb = raw.location
            embed_text = (
                f"{breadcrumb}\n\n{raw.page_content}"
                if breadcrumb
                else raw.page_content
            )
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

        return normalized_chunks, title

    def _embed_chunks(
        self,
        normalized_chunks: list[ProcessedChunk],
        reporter: Reporter | None,
    ) -> None:
        """Generate dense and sparse embeddings under semaphore cap E and report EMBEDDED."""
        assert self.embedder is not None, "embedder cannot be empty"
        total_chunks = len(normalized_chunks)
        texts_to_embed = [c.text for c in normalized_chunks]

        with self.embedding_semaphore:
            embeddings = self.embedder.embed_texts(texts_to_embed)
            if len(embeddings) != total_chunks:
                raise ValueError(
                    f"Embedder returned {len(embeddings)} vectors for {total_chunks} chunks"
                )
            for emb in embeddings:
                if len(emb) != 768:
                    raise ValueError(
                        f"Embedding dimension {len(emb)} != 768 required by schema"
                    )

            sparse_embeddings = self.embedder.embed_sparse_texts(texts_to_embed)
            if len(sparse_embeddings) != total_chunks:
                raise ValueError(
                    f"Sparse embedder returned {len(sparse_embeddings)} vectors for {total_chunks} chunks"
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

    def _parse_and_embed_bytes(
        self,
        raw_bytes: bytes,
        filename: str,
        doc_id: str,
        doc_key: str,
        doc_type: DocType,
        default_title: str,
        target_version: int,
        content_sha256: str,
        reporter: Reporter | None,
        zero_chunks_message: str,
    ) -> list[ProcessedChunk] | DocumentIngestionStatus:
        """Write stored S3 bytes to a temporary file, parse, chunk, and embed."""
        suffix = Path(filename).suffix or f".{doc_type.value}"
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp_f:
            tmp_f.write(raw_bytes)
            tmp_file_path = Path(tmp_f.name)

        try:
            parsed = self._parse_and_build_chunks(
                file_path=tmp_file_path,
                doc_id=doc_id,
                doc_key=doc_key,
                doc_type=doc_type,
                default_title=default_title,
                target_version=target_version,
                content_sha256=content_sha256,
                reporter=reporter,
                zero_chunks_message=zero_chunks_message,
            )
            if isinstance(parsed, DocumentIngestionStatus):
                return parsed

            normalized_chunks, _ = parsed
            self._embed_chunks(normalized_chunks, reporter)
            return normalized_chunks
        finally:
            tmp_file_path.unlink(missing_ok=True)

    def _index_and_activate(
        self,
        workspace_id: str,
        doc_id: str,
        target_version: int,
        content_sha256: str,
        normalized_chunks: list[ProcessedChunk],
        actor: str,
        reporter: Reporter | None,
        *,
        stored_in_s3: bool = True,
        failure_doc_state: DocumentState | None = DocumentState.STORED,
    ) -> DocumentIngestionStatus:
        """Upsert chunks to Qdrant, purge stale points, transition manifest to ACTIVE, and report ACTIVE."""
        assert self.vector_store is not None, "vector_store cannot be empty"
        assert self.document_store is not None, "document_store cannot be empty"

        try:
            self.vector_store.upsert_chunks(workspace_id, normalized_chunks)
            self.vector_store.delete_stale_chunks(
                workspace_id, doc_id, content_sha256
            )
            self.document_store.record_indexed(
                workspace_id=workspace_id,
                doc_id=doc_id,
                version=target_version,
                chunk_count=len(normalized_chunks),
                actor=actor,
            )
        except Exception as index_exc:  # noqa: BLE001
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
            logger.error("Failed to index document '%s': %s", doc_id, index_exc)
            return self._fail(
                doc_id,
                OperationErrorCode.INDEX_FAILED,
                str(index_exc),
                reporter=reporter,
                failed_stage=OperationStage.ACTIVE,
                doc_state=failure_doc_state if stored_in_s3 else None,
                version=target_version if stored_in_s3 else None,
            )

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

        return DocumentIngestionStatus(
            doc_id=doc_id,
            uri=doc_id,
            chunks_count=len(normalized_chunks),
            status=IngestionStatus.ACTIVE,
        )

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

        if ".." in file_path.parts:
            return self._fail(
                filename,
                OperationErrorCode.PATH_TRAVERSAL,
                f"File path contains traversal outside ingestion_root: {file_path}",
                reporter=reporter,
            )

        root_path = ingestion_root.resolve()
        try:
            resolved_file = file_path.resolve()
            rel_path = resolved_file.relative_to(root_path)
        except ValueError:
            return self._fail(
                filename,
                OperationErrorCode.PATH_OUTSIDE_ROOT,
                f"File {file_path} is outside ingestion_root {ingestion_root}",
                reporter=reporter,
            )
        raw_doc_id = rel_path.as_posix()

        try:
            doc_id = normalize_doc_id(raw_doc_id)
        except (ValueError, TypeError) as exc:
            return self._fail(
                raw_doc_id,
                OperationErrorCode.INVALID_DOC_ID,
                f"Invalid doc_id: {exc}",
                reporter=reporter,
            )

        # Step 1: Input Check
        if not file_path.exists():
            return self._fail(
                doc_id,
                OperationErrorCode.FILE_NOT_FOUND,
                f"File does not exist: {file_path}",
                reporter=reporter,
            )

        ext = file_path.suffix.lower()
        if ext not in SUPPORTED_EXTENSIONS:
            return self._fail(
                doc_id,
                OperationErrorCode.UNSUPPORTED_FORMAT,
                f"Unsupported file format '{ext}'",
                reporter=reporter,
                status=IngestionStatus.SKIPPED,
                op_status=OperationStatus.SKIPPED,
            )

        if file_path.stat().st_size == 0:
            return self._fail(
                doc_id,
                OperationErrorCode.EMPTY_FILE,
                "File is empty (0 bytes)",
                reporter=reporter,
            )

        doc_type = SUPPORTED_EXTENSIONS[ext]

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
                    target_version = alloc_ver
                    already_stored = cur_state == DocumentState.STORED
                else:
                    target_version = alloc_ver
            else:
                target_version = 1

            parsed = self._parse_and_build_chunks(
                file_path=file_path,
                doc_id=doc_id,
                doc_key=doc_key,
                doc_type=doc_type,
                default_title=filename,
                target_version=target_version,
                content_sha256=content_sha256,
                reporter=reporter,
                zero_chunks_message="Document yielded 0 chunks (empty or only whitespace/headers)",
            )
            if isinstance(parsed, DocumentIngestionStatus):
                return parsed

            normalized_chunks, title = parsed
            total_chunks = len(normalized_chunks)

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
                    chunks_count=total_chunks,
                    status=IngestionStatus.ACTIVE,
                )

            assert self.document_store is not None, "document_store cannot be empty"
            self._embed_chunks(normalized_chunks, reporter)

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

            return self._index_and_activate(
                workspace_id=workspace_id,
                doc_id=doc_id,
                target_version=target_version,
                content_sha256=content_sha256,
                normalized_chunks=normalized_chunks,
                actor=actor,
                reporter=reporter,
                stored_in_s3=stored_in_s3,
                failure_doc_state=DocumentState.STORED,
            )
        except Exception as exc:  # noqa: BLE001
            logger.error("Failed to ingest document '%s': %s", file_path, exc)
            return self._fail(
                doc_id,
                OperationErrorCode.INGEST_FAILED,
                str(exc),
                reporter=reporter,
                failed_stage=None,
            )

    def reindex(
        self,
        workspace_id: str,
        doc_id: str,
        actor: str,
        reporter: Reporter | None = None,
    ) -> DocumentIngestionStatus:
        """Execute discrete re-indexing for an existing document.

        Re-parses and re-embeds stored `versions/{active_version}/content` from S3,
        upserts vectors to Qdrant, deletes stale points, updates DocumentStore
        to ACTIVE (`indexed_version = active_version`), and reports lifecycle progress.

        Args:
            workspace_id: Tenant workspace ID.
            doc_id: POSIX relative document ID.
            actor: Identity of actor triggering re-indexing.
            reporter: Optional Reporter protocol to bridge progress events.

        Returns:
            DocumentIngestionStatus recording the outcome.
        """
        if self.document_store is None:
            raise RuntimeError("DocumentStore is required for reindex operation.")
        if self.vector_store is None:
            raise RuntimeError("VectorStore is required for reindex operation.")
        if self.embedder is None:
            raise RuntimeError("KnowledgeEmbedder is required for reindex operation.")

        validated = self._validate_existing_document(
            workspace_id, doc_id, reporter
        )
        if isinstance(validated, DocumentIngestionStatus):
            return validated
        norm_doc_id, doc_key, manifest = validated

        target_version = manifest.active_version
        content_sha256 = manifest.active_sha256

        try:
            raw_bytes = self.document_store.read_version_content(
                workspace_id, norm_doc_id, target_version
            )
        except Exception as exc:  # noqa: BLE001
            return self._fail(
                norm_doc_id,
                OperationErrorCode.CONTENT_NOT_FOUND,
                f"Failed to read content for '{norm_doc_id}' v{target_version}: {exc}",
                reporter=reporter,
            )

        meta = self.document_store.get_version_metadata(
            workspace_id, doc_key, target_version
        )
        if meta is not None:
            doc_type = meta.doc_type
            filename = meta.filename
            title = meta.title or meta.filename
        else:
            filename = Path(norm_doc_id).name
            title = filename
            ext = Path(norm_doc_id).suffix.lower()
            doc_type = SUPPORTED_EXTENSIONS.get(ext, DocType.MARKDOWN)

        try:
            embedded = self._parse_and_embed_bytes(
                raw_bytes=raw_bytes,
                filename=filename,
                doc_id=norm_doc_id,
                doc_key=doc_key,
                doc_type=doc_type,
                default_title=title,
                target_version=target_version,
                content_sha256=content_sha256,
                reporter=reporter,
                zero_chunks_message="Document yielded 0 chunks during re-indexing",
            )
            if isinstance(embedded, DocumentIngestionStatus):
                return embedded

            if reporter is not None:
                reporter.report(
                    OperationStage.STORED,
                    doc_state=manifest.state,
                    version=target_version,
                )

            return self._index_and_activate(
                workspace_id=workspace_id,
                doc_id=norm_doc_id,
                target_version=target_version,
                content_sha256=content_sha256,
                normalized_chunks=embedded,
                actor=actor,
                reporter=reporter,
                stored_in_s3=True,
                failure_doc_state=manifest.state,
            )
        except Exception as exc:  # noqa: BLE001
            logger.error("Failed to reindex document '%s': %s", norm_doc_id, exc)
            return self._fail(
                norm_doc_id,
                OperationErrorCode.REINDEX_FAILED,
                str(exc),
                reporter=reporter,
                failed_stage=None,
            )

    def rollback(
        self,
        workspace_id: str,
        doc_id: str,
        target_version: int,
        actor: str,
        reason: str = "",
        reporter: Reporter | None = None,
    ) -> DocumentIngestionStatus:
        """Execute discrete rollback to a target version.

        Embeds target version k first, switches manifest to STORED (active_version = k),
        then indexes into Qdrant to ACTIVE.

        Args:
            workspace_id: Tenant workspace ID.
            doc_id: POSIX relative document ID.
            target_version: Target contiguous positive integer version.
            actor: Identity of actor triggering rollback.
            reason: Optional explanation for rollback.
            reporter: Optional Reporter protocol to bridge progress events.

        Returns:
            DocumentIngestionStatus recording the outcome.
        """
        if self.document_store is None:
            raise RuntimeError("DocumentStore is required for rollback operation.")
        if self.vector_store is None:
            raise RuntimeError("VectorStore is required for rollback operation.")
        if self.embedder is None:
            raise RuntimeError("KnowledgeEmbedder is required for rollback operation.")

        validated = self._validate_existing_document(
            workspace_id, doc_id, reporter
        )
        if isinstance(validated, DocumentIngestionStatus):
            return validated
        norm_doc_id, doc_key, manifest = validated

        if target_version < 1 or target_version > manifest.latest_version:
            return self._fail(
                norm_doc_id,
                OperationErrorCode.OUT_OF_RANGE,
                f"target_version {target_version} is out of range (1..{manifest.latest_version})",
                reporter=reporter,
            )

        if target_version == manifest.active_version and manifest.state == DocumentState.ACTIVE:
            return self._fail(
                norm_doc_id,
                OperationErrorCode.ALREADY_ACTIVE,
                f"Version {target_version} is already active for '{norm_doc_id}'",
                reporter=reporter,
            )

        meta = self.document_store.get_version_metadata(
            workspace_id, doc_key, target_version
        )
        if meta is None or meta.content_deleted_at is not None:
            return self._fail(
                norm_doc_id,
                OperationErrorCode.CONTENT_NOT_FOUND,
                f"Version {target_version} content has been deleted or is missing",
                reporter=reporter,
            )

        try:
            raw_bytes = self.document_store.read_version_content(
                workspace_id, norm_doc_id, target_version
            )
        except Exception as exc:  # noqa: BLE001
            return self._fail(
                norm_doc_id,
                OperationErrorCode.CONTENT_NOT_FOUND,
                f"Failed to read content for '{norm_doc_id}' v{target_version}: {exc}",
                reporter=reporter,
            )

        doc_type = meta.doc_type
        filename = meta.filename
        title = meta.title or meta.filename
        content_sha256 = meta.sha256

        try:
            embedded = self._parse_and_embed_bytes(
                raw_bytes=raw_bytes,
                filename=filename,
                doc_id=norm_doc_id,
                doc_key=doc_key,
                doc_type=doc_type,
                default_title=title,
                target_version=target_version,
                content_sha256=content_sha256,
                reporter=reporter,
                zero_chunks_message="Document yielded 0 chunks during rollback",
            )
            if isinstance(embedded, DocumentIngestionStatus):
                return embedded

            self.document_store.rollback(
                workspace_id=workspace_id,
                doc_id=norm_doc_id,
                target_version=target_version,
                actor=actor,
                reason=reason,
            )

            if reporter is not None:
                reporter.report(
                    OperationStage.STORED,
                    doc_state=DocumentState.STORED,
                    version=target_version,
                )

            return self._index_and_activate(
                workspace_id=workspace_id,
                doc_id=norm_doc_id,
                target_version=target_version,
                content_sha256=content_sha256,
                normalized_chunks=embedded,
                actor=actor,
                reporter=reporter,
                stored_in_s3=True,
                failure_doc_state=DocumentState.STORED,
            )
        except Exception as exc:  # noqa: BLE001
            logger.error("Failed to rollback document '%s': %s", norm_doc_id, exc)
            return self._fail(
                norm_doc_id,
                OperationErrorCode.ROLLBACK_FAILED,
                str(exc),
                reporter=reporter,
                failed_stage=None,
            )

    def retract(
        self,
        workspace_id: str,
        doc_id: str,
        actor: str,
        reason: str = "",
        reporter: Reporter | None = None,
    ) -> DocumentIngestionStatus:
        """Execute discrete retract operation for a document.

        Purges all points for doc_id from Qdrant, transitions document to RETRACTED
        in DocumentStore (indexed_version = None), and reports lifecycle progress.

        Args:
            workspace_id: Tenant workspace ID.
            doc_id: POSIX relative document ID.
            actor: Identity of actor triggering retraction.
            reason: Optional explanation for retraction.
            reporter: Optional Reporter protocol to bridge progress events.

        Returns:
            DocumentIngestionStatus recording the outcome.
        """
        if self.document_store is None:
            raise RuntimeError("DocumentStore is required for retract operation.")
        if self.vector_store is None:
            raise RuntimeError("VectorStore is required for retract operation.")

        validated = self._validate_existing_document(
            workspace_id, doc_id, reporter
        )
        if isinstance(validated, DocumentIngestionStatus):
            return validated
        norm_doc_id, _, _ = validated

        try:
            self.vector_store.delete_document_chunks(workspace_id, norm_doc_id)
            retracted_manifest = self.document_store.retract(
                workspace_id=workspace_id,
                doc_id=norm_doc_id,
                actor=actor,
                reason=reason,
            )

            if reporter is not None:
                reporter.report(
                    OperationStage.RETRACTED,
                    doc_state=DocumentState.RETRACTED,
                    version=retracted_manifest.active_version,
                )
                reporter.report_terminal(
                    OperationStatus.SUCCEEDED,
                    stage=OperationStage.RETRACTED,
                    doc_state=DocumentState.RETRACTED,
                    version=retracted_manifest.active_version,
                )

            return DocumentIngestionStatus(
                doc_id=norm_doc_id,
                uri=norm_doc_id,
                chunks_count=0,
                status=IngestionStatus.RETRACTED,
            )
        except Exception as exc:  # noqa: BLE001
            logger.error("Failed to retract document '%s': %s", norm_doc_id, exc)
            return self._fail(
                norm_doc_id,
                OperationErrorCode.RETRACT_FAILED,
                str(exc),
                reporter=reporter,
                failed_stage=OperationStage.RETRACTED,
            )

    def delete(
        self,
        workspace_id: str,
        doc_id: str,
        actor: str,
        reason: str = "",
        reporter: Reporter | None = None,
    ) -> DocumentIngestionStatus:
        """Execute discrete delete operation for a document.

        Requires RETRACTED state. Deletes all version content bytes in S3, marks
        content_deleted_at in meta.json, transitions manifest to DELETED, and removes
        index.json cache entry.

        Args:
            workspace_id: Tenant workspace ID.
            doc_id: POSIX relative document ID.
            actor: Identity of actor triggering deletion.
            reason: Optional explanation for deletion.
            reporter: Optional Reporter protocol to bridge progress events.

        Returns:
            DocumentIngestionStatus recording the outcome.
        """
        if self.document_store is None:
            raise RuntimeError("DocumentStore is required for delete operation.")

        validated = self._validate_existing_document(
            workspace_id, doc_id, reporter, allow_deleted=True
        )
        if isinstance(validated, DocumentIngestionStatus):
            return validated
        norm_doc_id, _, manifest = validated

        if manifest.state not in (DocumentState.RETRACTED, DocumentState.DELETED):
            return self._fail(
                norm_doc_id,
                OperationErrorCode.STATE_CONFLICT,
                f"Document '{norm_doc_id}' must be in RETRACTED state before delete (current: {manifest.state}).",
                reporter=reporter,
            )

        try:
            deleted_manifest = self.document_store.delete_document(
                workspace_id=workspace_id,
                doc_id=norm_doc_id,
                actor=actor,
                reason=reason,
            )

            if reporter is not None:
                reporter.report(
                    OperationStage.DELETED,
                    doc_state=DocumentState.DELETED,
                    version=deleted_manifest.active_version,
                )
                reporter.report_terminal(
                    OperationStatus.SUCCEEDED,
                    stage=OperationStage.DELETED,
                    doc_state=DocumentState.DELETED,
                    version=deleted_manifest.active_version,
                )

            return DocumentIngestionStatus(
                doc_id=norm_doc_id,
                uri=norm_doc_id,
                chunks_count=0,
                status=IngestionStatus.DELETED,
            )
        except Exception as exc:  # noqa: BLE001
            logger.error("Failed to delete document '%s': %s", norm_doc_id, exc)
            return self._fail(
                norm_doc_id,
                OperationErrorCode.DELETE_FAILED,
                str(exc),
                reporter=reporter,
                failed_stage=OperationStage.DELETED,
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
                doc_status = self.ingest(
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
