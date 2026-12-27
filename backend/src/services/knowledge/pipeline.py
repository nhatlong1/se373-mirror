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
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from core.logging import with_current_context
from observability.langfuse_client import (
    langfuse_observation,
    update_langfuse_observation,
    update_langfuse_trace,
)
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
    IndexDocumentEntry,
    IngestionReport,
    IngestionStatus,
    OperationErrorCode,
    OperationStage,
    OperationStatus,
    ProcessedChunk,
    RawChunk,
    make_chunk_id,
)
from services.knowledge.table_query import (
    build_tables_payload_from_csv,
    build_tables_payload_from_xlsx_sheets,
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
    ) -> None:
        """Initialize the pipeline with its collaborators and dry-run mode.

        Args:
            normalizer: Optional document normalizer; defaults to a new instance.
            chunker: Optional structure-aware chunker; defaults to a new instance.
            embedder: Optional embedder used when not in dry-run mode.
            document_store: Optional S3 document store used when not in dry-run mode.
            vector_store: Optional Qdrant vector store used when not in dry-run mode.
            dry_run: Whether to skip constructing external service clients.
            embedding_limit: Concurrency cap passed to a default embedder.
        """
        self.normalizer = normalizer or DocumentNormalizer()
        self.chunker = chunker or StructureAwareChunker()
        self.dry_run = dry_run

        if not self.dry_run:
            self.embedder = embedder or KnowledgeEmbedder(embedding_limit=embedding_limit)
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
        failed_stage: OperationStage = OperationStage.ACCEPTED,
        doc_state: DocumentState | None = None,
        version: int | None = None,
        document_entry: IndexDocumentEntry | None = None,
        exc: BaseException | None = None,
        error_detail: str | None = None,
    ) -> DocumentIngestionStatus:
        """Log failure, report terminal FAILED event, and construct DocumentIngestionStatus.

        Args:
            doc_id: Document identifier recorded in the failure status.
            code: OperationErrorCode classifying the failure.
            message: Human-readable failure message.
            reporter: Optional Reporter receiving the terminal FAILED event.
            failed_stage: Stage at which the operation failed.
            doc_state: Optional resulting DocumentState.
            version: Optional revision number affected by the failure.
            document_entry: Optional IndexDocumentEntry snapshot for incremental client updates.
            exc: Optional exception logged with its traceback.
            error_detail: Optional detail logged when no exception is supplied.

        Returns:
            Failed DocumentIngestionStatus for the pipeline caller.
        """
        if exc is not None:
            logger.error(
                "Operation failed [code=%s stage=%s doc_id=%s]: %s (%s)",
                code,
                failed_stage,
                doc_id,
                message,
                exc,
                exc_info=exc,
            )
        elif error_detail is not None:
            logger.error(
                "Operation failed [code=%s stage=%s doc_id=%s]: %s (%s)",
                code,
                failed_stage,
                doc_id,
                message,
                error_detail,
            )
        else:
            logger.warning(
                "Operation rejected [code=%s stage=%s doc_id=%s]: %s",
                code,
                failed_stage,
                doc_id,
                message,
            )
        if reporter is not None:
            reporter.report_terminal(
                OperationStatus.FAILED,
                failed_stage=failed_stage,
                error=ErrorInfo(code=code, message=message),
                doc_state=doc_state,
                version=version,
                document_entry=document_entry,
            )
        return DocumentIngestionStatus(
            doc_id=doc_id,
            uri=doc_id,
            chunks_count=0,
            status=IngestionStatus.FAILED,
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
        """Normalize doc_id and fetch non-deleted DocumentManifest, or return failure status.

        Args:
            workspace_id: Tenant workspace ID.
            doc_id: Document identifier to normalize and resolve.
            reporter: Optional Reporter receiving a failure event.
            allow_deleted: Whether DELETED manifests are accepted.

        Returns:
            Tuple of normalized doc_id, document key, and manifest, or a failed
            DocumentIngestionStatus.
        """
        assert self.document_store is not None, "document_store cannot be empty"
        try:
            norm_doc_id = normalize_doc_id(doc_id)
        except (ValueError, TypeError):
            return self._fail(
                doc_id,
                OperationErrorCode.INVALID_PATH,
                "Invalid document path identifier.",
                reporter=reporter,
            )

        doc_key = self.document_store.get_doc_key(norm_doc_id)
        manifest = self.document_store.get_manifest(workspace_id, doc_key)
        if manifest is None:
            return self._fail(
                norm_doc_id,
                OperationErrorCode.NOT_FOUND,
                f"Document '{norm_doc_id}' not found.",
                reporter=reporter,
            )

        if not allow_deleted and manifest.state == DocumentState.DELETED:
            return self._fail(
                norm_doc_id,
                OperationErrorCode.STATE_CONFLICT,
                f"Document '{norm_doc_id}' has been deleted.",
                reporter=reporter,
                doc_state=DocumentState.DELETED,
            )

        return norm_doc_id, doc_key, manifest

    def _extract_raw_chunks_with_derived(
        self,
        file_path: Path,
        doc_type: DocType,
        default_title: str,
    ) -> tuple[list[RawChunk], str, str | None, dict[str, Any] | None]:
        """Normalize, chunk, and capture ingest-time derived artifacts (normalized.md / tables.json)."""
        title = default_title
        raw_chunks: list[RawChunk] = []
        normalized_md: str | None = None
        tables_payload: dict[str, Any] | None = None

        if doc_type == DocType.TXT:
            raw_text = file_path.read_text(encoding="utf-8-sig")
            if raw_text.strip():
                normalized_md = raw_text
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
            normalized_md = clean_text
            raw_chunks = self.chunker.chunk_markdown(clean_text, title=title)
        elif doc_type == DocType.HTML:
            md_text = self.normalizer.normalize_html(file_path)
            normalized_md = md_text
            raw_chunks = self.chunker.chunk_markdown(md_text, title=title)
        elif doc_type == DocType.PDF:
            md_text = self.normalizer.normalize_pdf(file_path)
            normalized_md = md_text
            raw_chunks = self.chunker.chunk_markdown(md_text, title=title)
        elif doc_type == DocType.CSV:
            raw_text = self.normalizer.normalize_csv(file_path)
            tables_payload = build_tables_payload_from_csv(raw_text, sheet_name=title)
            raw_chunks = self.chunker.chunk_tabular_csv(raw_text, section_name=title)
        elif doc_type == DocType.XLSX:
            sheets = self.normalizer.normalize_xlsx(file_path)
            tables_payload = build_tables_payload_from_xlsx_sheets(sheets)
            raw_chunks = self.chunker.chunk_tabular_xlsx(sheets)

        return raw_chunks, title, normalized_md, tables_payload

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
    ) -> tuple[list[ProcessedChunk], str, str | None, dict[str, Any] | None] | DocumentIngestionStatus:
        """Normalize, chunk, stamp ChunkMetadata, capture derived artifacts, and report PARSED."""
        try:
            raw_chunks, title, normalized_md, tables_payload = self._extract_raw_chunks_with_derived(
                file_path=file_path,
                doc_type=doc_type,
                default_title=default_title,
            )
        except Exception as exc:  # noqa: BLE001
            # logging-guardrail: ignore[broad-except]: delegated to self._fail
            return self._fail(
                doc_id,
                OperationErrorCode.PARSE_FAILED,
                f"Failed to parse or chunk document '{doc_id}'.",
                reporter=reporter,
                failed_stage=OperationStage.PARSED,
                exc=exc,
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
        run_generation = uuid.uuid4().hex
        normalized_chunks: list[ProcessedChunk] = []
        for i, raw in enumerate(raw_chunks):
            breadcrumb = raw.location
            embed_text = f"{breadcrumb}\n\n{raw.page_content}" if breadcrumb else raw.page_content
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
                index_generation=run_generation,
            )
            normalized_chunks.append(
                ProcessedChunk(
                    chunk_id=make_chunk_id(
                        doc_key,
                        i,
                        content_sha256=content_sha256,
                        index_generation=run_generation,
                    ),
                    text=embed_text,
                    metadata=chunk_meta,
                )
            )

        if reporter is not None:
            reporter.report(
                OperationStage.PARSED,
                progress=(total_chunks, total_chunks),
            )

        return normalized_chunks, title, normalized_md, tables_payload

    def _embed_chunks(
        self,
        doc_id: str,
        normalized_chunks: list[ProcessedChunk],
        reporter: Reporter | None,
        *,
        workspace_id: str | None = None,
    ) -> DocumentIngestionStatus | None:
        """Generate dense and sparse embeddings concurrently under semaphore cap E and report EMBEDDED.

        Args:
            doc_id: Document identifier used in failure messages.
            normalized_chunks: Processed chunks to embed in place.
            reporter: Optional Reporter receiving the EMBEDDED stage event.
            workspace_id: Optional tenant workspace ID forwarded for fair-share embedding slots.

        Returns:
            A failed DocumentIngestionStatus on embedding failure, otherwise None.
        """
        assert self.embedder is not None, "embedder cannot be empty"
        total_chunks = len(normalized_chunks)
        texts_to_embed = [c.text for c in normalized_chunks]
        titles_to_embed = [c.metadata.title for c in normalized_chunks]

        with langfuse_observation(
            "kb.embed_chunks",
            as_type="span",
            metadata={"doc_id": doc_id, "chunks_count": total_chunks},
        ) as lf_obs:
            try:
                with ThreadPoolExecutor(max_workers=1, thread_name_prefix="kb-sparse-embed") as sparse_executor:
                    sparse_future = sparse_executor.submit(
                        with_current_context(self.embedder.embed_sparse_texts, texts_to_embed)
                    )
                    try:
                        embeddings = self.embedder.embed_texts(
                            texts_to_embed,
                            titles=titles_to_embed,
                            workspace_id=workspace_id,
                        )
                    except BaseException:
                        sparse_future.cancel()
                        raise

                    if len(embeddings) != total_chunks:
                        sparse_future.cancel()
                        msg = f"Embedder returned {len(embeddings)} vectors for {total_chunks} chunks"
                        update_langfuse_observation(
                            lf_obs,
                            output={"status": "error", "chunks_count": total_chunks},
                            metadata={"doc_id": doc_id, "chunks_count": total_chunks, "error": msg},
                            level="ERROR",
                            status_message=msg,
                        )
                        return self._fail(
                            doc_id,
                            OperationErrorCode.EMBED_REJECTED,
                            f"Embedding count mismatch for '{doc_id}'.",
                            reporter=reporter,
                            failed_stage=OperationStage.EMBEDDED,
                            error_detail=msg,
                        )
                    for emb in embeddings:
                        if len(emb) != 768:
                            sparse_future.cancel()
                            msg = f"Embedding dimension {len(emb)} != 768 required by schema"
                            update_langfuse_observation(
                                lf_obs,
                                output={"status": "error", "chunks_count": total_chunks},
                                metadata={"doc_id": doc_id, "chunks_count": total_chunks, "error": msg},
                                level="ERROR",
                                status_message=msg,
                            )
                            return self._fail(
                                doc_id,
                                OperationErrorCode.EMBED_DIM_MISMATCH,
                                "Embedding dimension mismatch (expected 768).",
                                reporter=reporter,
                                failed_stage=OperationStage.EMBEDDED,
                                error_detail=msg,
                            )

                    sparse_embeddings = sparse_future.result()
                    if len(sparse_embeddings) != total_chunks:
                        msg = f"Sparse embedder returned {len(sparse_embeddings)} vectors for {total_chunks} chunks"
                        update_langfuse_observation(
                            lf_obs,
                            output={"status": "error", "chunks_count": total_chunks},
                            metadata={"doc_id": doc_id, "chunks_count": total_chunks, "error": msg},
                            level="ERROR",
                            status_message=msg,
                        )
                        return self._fail(
                            doc_id,
                            OperationErrorCode.EMBED_REJECTED,
                            f"Sparse embedding count mismatch for '{doc_id}'.",
                            reporter=reporter,
                            failed_stage=OperationStage.EMBEDDED,
                            error_detail=msg,
                        )
            except Exception as exc:  # noqa: BLE001
                # logging-guardrail: ignore[broad-except]: delegated to self._fail
                update_langfuse_observation(
                    lf_obs,
                    output={"status": "error", "chunks_count": total_chunks},
                    metadata={"doc_id": doc_id, "chunks_count": total_chunks, "error": str(exc)},
                    level="ERROR",
                    status_message=str(exc),
                )
                return self._fail(
                    doc_id,
                    OperationErrorCode.EMBED_REJECTED,
                    f"Embedding request failed for document '{doc_id}'.",
                    reporter=reporter,
                    failed_stage=OperationStage.EMBEDDED,
                    exc=exc,
                )
            update_langfuse_observation(
                lf_obs,
                output={"status": "success", "chunks_count": total_chunks},
                metadata={"doc_id": doc_id, "chunks_count": total_chunks, "status": "success"},
            )

        now_utc = datetime.now(UTC).isoformat()
        for chunk, emb, sparse_emb in zip(normalized_chunks, embeddings, sparse_embeddings, strict=True):
            chunk.embedding = emb
            chunk.sparse_embedding = sparse_emb
            chunk.metadata.embedding_model = self.embedder.model_name
            chunk.metadata.indexed_at = now_utc

        if reporter is not None:
            reporter.report(
                OperationStage.EMBEDDED,
                progress=(total_chunks, total_chunks),
            )
        return None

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
        *,
        workspace_id: str | None = None,
    ) -> list[ProcessedChunk] | DocumentIngestionStatus:
        """Write stored S3 bytes to a temporary file, parse, chunk, and embed.

        Args:
            raw_bytes: Stored document bytes read from S3.
            filename: Original filename used to derive the temporary suffix.
            doc_id: Document identifier recorded in chunk metadata.
            doc_key: Canonical document key used for chunk identifiers.
            doc_type: Document type selecting the normalizer and chunker.
            default_title: Fallback title when the document declares none.
            target_version: Revision number assigned to the new chunks.
            content_sha256: Content hash identifying the document version.
            reporter: Optional Reporter receiving progress events.
            zero_chunks_message: Failure message used when parsing yields no chunks.
            workspace_id: Optional tenant workspace ID forwarded for fair-share embedding slots.

        Returns:
            Embedded processed chunks, or a failed DocumentIngestionStatus.
        """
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

            normalized_chunks, _, _, _ = parsed
            embed_err = self._embed_chunks(doc_id, normalized_chunks, reporter, workspace_id=workspace_id)
            if embed_err is not None:
                return embed_err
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
        update_index: bool = True,
        index_entry_collector: Callable[[IndexDocumentEntry], None] | None = None,
    ) -> DocumentIngestionStatus:
        """Upsert chunks to Qdrant, purge stale points, transition manifest to ACTIVE, and report ACTIVE.

        Args:
            workspace_id: Tenant workspace ID.
            doc_id: Document identifier being indexed.
            target_version: Revision number being activated.
            content_sha256: Content hash identifying the indexed version.
            normalized_chunks: Embedded chunks written to Qdrant.
            actor: Identity of the actor triggering the index.
            reporter: Optional Reporter receiving progress events.
            stored_in_s3: Whether the version content is already stored in S3.
            failure_doc_state: Document state reported when indexing fails.

        Returns:
            DocumentIngestionStatus recording the outcome.
        """
        assert self.vector_store is not None, "vector_store cannot be empty"
        assert self.document_store is not None, "document_store cannot be empty"

        index_generation = normalized_chunks[0].metadata.index_generation if normalized_chunks else None
        active_entry: IndexDocumentEntry | None = None

        def _capture_active_entry(entry: IndexDocumentEntry) -> None:
            nonlocal active_entry
            active_entry = entry
            if index_entry_collector is not None:
                index_entry_collector(entry)

        try:
            self.vector_store.upsert_chunks(workspace_id, normalized_chunks, staging=True)
            self.vector_store.activate_document_chunks(
                workspace_id,
                doc_id,
                content_sha256,
                index_generation=index_generation,
            )
            self.vector_store.delete_stale_chunks(
                workspace_id,
                doc_id,
                content_sha256,
                current_generation=index_generation,
            )
            self.document_store.record_indexed(
                workspace_id=workspace_id,
                doc_id=doc_id,
                version=target_version,
                chunk_count=len(normalized_chunks),
                actor=actor,
                update_index=update_index,
                index_entry_collector=_capture_active_entry,
            )
        except Exception as index_exc:  # noqa: BLE001
            # logging-guardrail: ignore[broad-except]: delegated to self._fail
            failed_entry: IndexDocumentEntry | None = None

            def _capture_failed_entry(entry: IndexDocumentEntry) -> None:
                nonlocal failed_entry
                failed_entry = entry
                if index_entry_collector is not None:
                    index_entry_collector(entry)

            if stored_in_s3:
                try:
                    self.document_store.record_index_failed(
                        workspace_id=workspace_id,
                        doc_id=doc_id,
                        version=target_version,
                        error_message=str(index_exc),
                        actor=actor,
                        update_index=update_index,
                        index_entry_collector=_capture_failed_entry,
                    )
                except Exception as rec_exc:
                    logger.error(
                        "Failed to record index failure for '%s': %s",
                        doc_id,
                        rec_exc,
                        exc_info=True,
                    )
            return self._fail(
                doc_id,
                OperationErrorCode.INDEX_FAILED,
                f"Failed to index document '{doc_id}'.",
                reporter=reporter,
                failed_stage=OperationStage.ACTIVE,
                doc_state=failure_doc_state if stored_in_s3 else None,
                version=target_version if stored_in_s3 else None,
                document_entry=failed_entry,
                exc=index_exc,
            )

        if reporter is not None:
            reporter.report(
                OperationStage.ACTIVE,
                doc_state=DocumentState.ACTIVE,
                version=target_version,
                document_entry=active_entry,
            )
            reporter.report_terminal(
                OperationStatus.SUCCEEDED,
                stage=OperationStage.ACTIVE,
                doc_state=DocumentState.ACTIVE,
                version=target_version,
                document_entry=active_entry,
            )

        return DocumentIngestionStatus(
            doc_id=doc_id,
            uri=doc_id,
            chunks_count=len(normalized_chunks),
            status=IngestionStatus.ACTIVE,
        )

    def _run_traced_operation(
        self,
        *,
        operation: str,
        workspace_id: str,
        doc_id: str,
        actor: str,
        extra_metadata: dict[str, Any] | None = None,
        fn: Callable[[], DocumentIngestionStatus],
    ) -> DocumentIngestionStatus:
        """Execute a pipeline lifecycle operation inside a root Langfuse trace with bounded metadata."""
        base_meta: dict[str, Any] = {
            "workspace_id": workspace_id,
            "doc_id": doc_id,
            "operation": operation,
        }
        if extra_metadata:
            base_meta.update(extra_metadata)
        obs_input = {"workspace_id": workspace_id, "doc_id": doc_id, "operation": operation}
        with langfuse_observation(
            f"kb.{operation}",
            as_type="span",
            input=obs_input,
            metadata=base_meta,
            trace_name=f"kb.{operation}",
            trace_tags=[f"ws:{workspace_id}", f"op:{operation}"],
            trace_user_id=actor,
            trace_metadata=base_meta,
            trace_input=obs_input,
        ) as lf_obs:
            try:
                result = fn()
            except Exception as exc:
                update_langfuse_observation(
                    lf_obs,
                    output={"status": "error", "doc_id": doc_id},
                    metadata={**base_meta, "status": "error", "error": str(exc)},
                    level="ERROR",
                    status_message=str(exc),
                )
                raise
            terminal_meta: dict[str, Any] = {
                **base_meta,
                "doc_id": result.doc_id,
                "status": result.status.value,
                "chunks_count": result.chunks_count,
            }
            if result.error:
                terminal_meta["error"] = result.error
            is_failed = result.status == IngestionStatus.FAILED
            error_msg = result.error
            update_langfuse_trace(
                lf_obs,
                metadata=terminal_meta,
                output={
                    "doc_id": result.doc_id,
                    "status": result.status.value,
                    "chunks_count": result.chunks_count,
                },
            )
            update_langfuse_observation(
                lf_obs,
                output={
                    "doc_id": result.doc_id,
                    "status": result.status.value,
                    "chunks_count": result.chunks_count,
                },
                metadata=terminal_meta,
                level="ERROR" if is_failed else None,
                status_message=error_msg if is_failed and error_msg else None,
            )
            return result

    def ingest(
        self,
        file_path: Path,
        workspace_id: str,
        actor: str,
        ingestion_root: Path,
        reporter: Reporter | None = None,
        source_url: str | None = None,
        show_quote: bool | None = None,
        *,
        update_index: bool = True,
        index_entry_collector: Callable[[IndexDocumentEntry], None] | None = None,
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
        return self._run_traced_operation(
            operation="ingest",
            workspace_id=workspace_id,
            doc_id=file_path.name,
            actor=actor,
            fn=lambda: self._ingest_impl(
                file_path=file_path,
                workspace_id=workspace_id,
                actor=actor,
                ingestion_root=ingestion_root,
                reporter=reporter,
                source_url=source_url,
                show_quote=show_quote,
                update_index=update_index,
                index_entry_collector=index_entry_collector,
            ),
        )

    def _ingest_impl(
        self,
        file_path: Path,
        workspace_id: str,
        actor: str,
        ingestion_root: Path,
        reporter: Reporter | None = None,
        source_url: str | None = None,
        show_quote: bool | None = None,
        *,
        update_index: bool = True,
        index_entry_collector: Callable[[IndexDocumentEntry], None] | None = None,
    ) -> DocumentIngestionStatus:
        filename = file_path.name

        if ".." in file_path.parts:
            return self._fail(
                filename,
                OperationErrorCode.INVALID_PATH,
                "File path contains traversal outside ingestion_root.",
                reporter=reporter,
            )

        try:
            root_path = ingestion_root.resolve(strict=True)
        except OSError:
            return self._fail(
                filename,
                OperationErrorCode.INVALID_PATH,
                "Ingestion root is not accessible.",
                reporter=reporter,
            )
        try:
            resolved_file = file_path.resolve()
            rel_path = resolved_file.relative_to(root_path)
        except ValueError:
            return self._fail(
                filename,
                OperationErrorCode.INVALID_PATH,
                "File is outside ingestion_root.",
                reporter=reporter,
            )
        raw_doc_id = rel_path.as_posix()

        try:
            doc_id = normalize_doc_id(raw_doc_id)
        except (ValueError, TypeError):
            return self._fail(
                raw_doc_id,
                OperationErrorCode.INVALID_PATH,
                "Invalid document path identifier.",
                reporter=reporter,
            )

        # Step 1: Input Check
        if not file_path.exists():
            return self._fail(
                doc_id,
                OperationErrorCode.NOT_FOUND,
                f"File not found: '{doc_id}'.",
                reporter=reporter,
            )

        try:
            strict_file = file_path.resolve(strict=True)
        except OSError:
            return self._fail(
                doc_id,
                OperationErrorCode.NOT_FOUND,
                f"File not found: '{doc_id}'.",
                reporter=reporter,
            )
        if not strict_file.is_relative_to(root_path):
            return self._fail(
                filename,
                OperationErrorCode.INVALID_PATH,
                "File is outside ingestion_root.",
                reporter=reporter,
            )
        file_path = strict_file

        ext = file_path.suffix.lower()
        if ext not in SUPPORTED_EXTENSIONS:
            skip_msg = f"Unsupported file format '{ext}'"
            logger.warning(
                "Operation skipped [code=%s doc_id=%s]: %s",
                OperationErrorCode.UNSUPPORTED_TYPE,
                doc_id,
                skip_msg,
            )
            if reporter is not None:
                reporter.report_terminal(
                    OperationStatus.SKIPPED,
                    error=ErrorInfo(
                        code=OperationErrorCode.UNSUPPORTED_TYPE,
                        message=skip_msg,
                    ),
                )
            return DocumentIngestionStatus(
                doc_id=doc_id,
                uri=doc_id,
                chunks_count=0,
                status=IngestionStatus.SKIPPED,
                error=skip_msg,
            )

        if file_path.stat().st_size == 0:
            return self._fail(
                doc_id,
                OperationErrorCode.ZERO_CHUNKS,
                "File is empty (0 bytes)",
                reporter=reporter,
            )

        doc_type = SUPPORTED_EXTENSIONS[ext]
        current_stage = OperationStage.ACCEPTED

        try:
            doc_key = DocumentStore.get_doc_key(doc_id)
            raw_bytes = file_path.read_bytes()
            content_sha256 = hashlib.sha256(raw_bytes).hexdigest()

            if not self.dry_run and self.document_store is not None:
                alloc_ver, is_unchanged, cur_state = self.document_store.check_ingest_candidate(
                    workspace_id,
                    doc_id,
                    raw_bytes,
                    update_index=update_index,
                    index_entry_collector=index_entry_collector,
                )
                if is_unchanged:
                    unchanged_entry: IndexDocumentEntry | None = None

                    def _capture_unchanged_entry(entry: IndexDocumentEntry) -> None:
                        nonlocal unchanged_entry
                        unchanged_entry = entry
                        if index_entry_collector is not None:
                            index_entry_collector(entry)

                    if source_url is not None or show_quote is not None:
                        meta_kwargs: dict[str, object] = {
                            "actor": actor,
                            "update_index": update_index,
                            "index_entry_collector": _capture_unchanged_entry,
                        }
                        if source_url is not None:
                            meta_kwargs["source_url"] = source_url
                        if show_quote is not None:
                            meta_kwargs["show_quote"] = show_quote
                        self.document_store.update_document_metadata(
                            workspace_id=workspace_id,
                            doc_id=doc_id,
                            **meta_kwargs,
                        )
                    if cur_state == DocumentState.STORED:
                        logger.info(
                            "Document '%s' is STORED with matching content hash; resuming indexing via reindex.",
                            doc_id,
                        )
                        return self.reindex(
                            workspace_id=workspace_id,
                            doc_id=doc_id,
                            actor=actor,
                            reporter=reporter,
                            update_index=update_index,
                            index_entry_collector=index_entry_collector,
                        )
                    if reporter is not None:
                        if unchanged_entry is None:
                            existing_manifest = self.document_store.get_manifest(workspace_id, doc_key)
                            if isinstance(existing_manifest, DocumentManifest):
                                unchanged_entry = IndexDocumentEntry.from_manifest(existing_manifest)
                        reporter.report_terminal(
                            OperationStatus.UNCHANGED,
                            stage=OperationStage.ACCEPTED,
                            doc_state=cur_state,
                            version=alloc_ver,
                            document_entry=unchanged_entry,
                        )
                    return DocumentIngestionStatus(
                        doc_id=doc_id,
                        uri=doc_id,
                        chunks_count=0,
                        status=IngestionStatus.UNCHANGED,
                    )
                target_version = alloc_ver
            else:
                target_version = 1

            current_stage = OperationStage.PARSED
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

            normalized_chunks, title, normalized_md, tables_payload = parsed
            total_chunks = len(normalized_chunks)

            # Dry run returns simulated success ACTIVE
            if self.dry_run:
                if reporter is not None:
                    now_iso = datetime.now(UTC).isoformat()
                    dry_stored_entry = IndexDocumentEntry(
                        doc_id=doc_id,
                        doc_key=doc_key,
                        state=DocumentState.STORED,
                        active_version=target_version,
                        latest_version=target_version,
                        updated_at=now_iso,
                        source_url=source_url,
                        show_quote=True if show_quote is None else show_quote,
                        has_error=False,
                    )
                    dry_active_entry = dry_stored_entry.model_copy(update={"state": DocumentState.ACTIVE})
                    reporter.report(
                        OperationStage.EMBEDDED,
                        progress=(total_chunks, total_chunks),
                    )
                    reporter.report(
                        OperationStage.STORED,
                        doc_state=DocumentState.STORED,
                        version=target_version,
                        document_entry=dry_stored_entry,
                    )
                    reporter.report(
                        OperationStage.ACTIVE,
                        doc_state=DocumentState.ACTIVE,
                        version=target_version,
                        document_entry=dry_active_entry,
                    )
                    reporter.report_terminal(
                        OperationStatus.SUCCEEDED,
                        stage=OperationStage.ACTIVE,
                        doc_state=DocumentState.ACTIVE,
                        version=target_version,
                        document_entry=dry_active_entry,
                    )
                return DocumentIngestionStatus(
                    doc_id=doc_id,
                    uri=doc_id,
                    chunks_count=total_chunks,
                    status=IngestionStatus.ACTIVE,
                )

            assert self.document_store is not None, "document_store cannot be empty"
            current_stage = OperationStage.EMBEDDED
            embed_err = self._embed_chunks(doc_id, normalized_chunks, reporter, workspace_id=workspace_id)
            if embed_err is not None:
                return embed_err

            current_stage = OperationStage.STORED
            stored_entry: IndexDocumentEntry | None = None

            def _capture_stored_entry(entry: IndexDocumentEntry) -> None:
                nonlocal stored_entry
                stored_entry = entry
                if index_entry_collector is not None:
                    index_entry_collector(entry)

            try:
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
                    source_url=source_url,
                    show_quote=show_quote,
                    normalized_markdown=normalized_md,
                    tables_payload=tables_payload,
                    update_index=update_index,
                    index_entry_collector=_capture_stored_entry,
                )
            except Exception as store_exc:  # noqa: BLE001
                # logging-guardrail: ignore[broad-except]: delegated to self._fail
                return self._fail(
                    doc_id,
                    OperationErrorCode.S3_WRITE_FAILED,
                    f"Failed to store document '{doc_id}'.",
                    reporter=reporter,
                    failed_stage=OperationStage.STORED,
                    exc=store_exc,
                )

            if reporter is not None:
                reporter.report(
                    OperationStage.STORED,
                    doc_state=DocumentState.STORED,
                    version=target_version,
                    document_entry=stored_entry,
                )

            current_stage = OperationStage.ACTIVE
            return self._index_and_activate(
                workspace_id=workspace_id,
                doc_id=doc_id,
                target_version=target_version,
                content_sha256=content_sha256,
                normalized_chunks=normalized_chunks,
                actor=actor,
                reporter=reporter,
                stored_in_s3=True,
                failure_doc_state=DocumentState.STORED,
                update_index=update_index,
                index_entry_collector=index_entry_collector,
            )
        except Exception as exc:  # noqa: BLE001
            # logging-guardrail: ignore[broad-except]: delegated to self._fail
            return self._fail(
                doc_id,
                OperationErrorCode.INTERNAL,
                f"Internal error while ingesting '{doc_id}'.",
                reporter=reporter,
                failed_stage=current_stage,
                exc=exc,
            )

    def reindex(
        self,
        workspace_id: str,
        doc_id: str,
        actor: str,
        reporter: Reporter | None = None,
        *,
        update_index: bool = True,
        index_entry_collector: Callable[[IndexDocumentEntry], None] | None = None,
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

        Raises:
            RuntimeError: If the document store, vector store, or embedder is not configured.
        """
        return self._run_traced_operation(
            operation="reindex",
            workspace_id=workspace_id,
            doc_id=doc_id,
            actor=actor,
            fn=lambda: self._reindex_impl(
                workspace_id=workspace_id,
                doc_id=doc_id,
                actor=actor,
                reporter=reporter,
                update_index=update_index,
                index_entry_collector=index_entry_collector,
            ),
        )

    def _reindex_impl(
        self,
        workspace_id: str,
        doc_id: str,
        actor: str,
        reporter: Reporter | None = None,
        *,
        update_index: bool = True,
        index_entry_collector: Callable[[IndexDocumentEntry], None] | None = None,
    ) -> DocumentIngestionStatus:
        if self.document_store is None:
            raise RuntimeError("DocumentStore is required for reindex operation.")
        if self.vector_store is None:
            raise RuntimeError("VectorStore is required for reindex operation.")
        if self.embedder is None:
            raise RuntimeError("KnowledgeEmbedder is required for reindex operation.")

        validated = self._validate_existing_document(workspace_id, doc_id, reporter)
        if isinstance(validated, DocumentIngestionStatus):
            return validated
        norm_doc_id, doc_key, manifest = validated

        if manifest.state == DocumentState.RETRACTED:
            return self._fail(
                norm_doc_id,
                OperationErrorCode.STATE_CONFLICT,
                f"Cannot reindex document '{norm_doc_id}' in RETRACTED state.",
                reporter=reporter,
                failed_stage=OperationStage.ACCEPTED,
                doc_state=DocumentState.RETRACTED,
            )

        target_version = manifest.active_version
        content_sha256 = manifest.active_sha256

        try:
            raw_bytes = self.document_store.read_version_content(workspace_id, norm_doc_id, target_version)
        except Exception as exc:  # noqa: BLE001
            # logging-guardrail: ignore[broad-except]: delegated to self._fail
            return self._fail(
                norm_doc_id,
                OperationErrorCode.NOT_FOUND,
                f"Stored content not found for '{norm_doc_id}' v{target_version}.",
                reporter=reporter,
                exc=exc,
            )

        meta = self.document_store.get_version_metadata(workspace_id, doc_key, target_version)
        if meta is not None:
            doc_type = meta.doc_type
            filename = meta.filename
            title = meta.title or meta.filename
        else:
            filename = Path(norm_doc_id).name
            title = filename
            ext = Path(norm_doc_id).suffix.lower()
            doc_type = SUPPORTED_EXTENSIONS.get(ext, DocType.MARKDOWN)

        current_stage = OperationStage.PARSED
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
                workspace_id=workspace_id,
            )
            if isinstance(embedded, DocumentIngestionStatus):
                return embedded

            current_stage = OperationStage.STORED
            if reporter is not None:
                stored_entry = (
                    IndexDocumentEntry.from_manifest(manifest) if isinstance(manifest, DocumentManifest) else None
                )
                reporter.report(
                    OperationStage.STORED,
                    doc_state=manifest.state,
                    version=target_version,
                    document_entry=stored_entry,
                )

            current_stage = OperationStage.ACTIVE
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
                update_index=update_index,
                index_entry_collector=index_entry_collector,
            )
        except Exception as exc:  # noqa: BLE001
            # logging-guardrail: ignore[broad-except]: delegated to self._fail
            return self._fail(
                norm_doc_id,
                OperationErrorCode.INTERNAL,
                f"Internal error while re-indexing '{norm_doc_id}'.",
                reporter=reporter,
                failed_stage=current_stage,
                exc=exc,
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

        Raises:
            RuntimeError: If the document store, vector store, or embedder is not configured.
        """
        return self._run_traced_operation(
            operation="rollback",
            workspace_id=workspace_id,
            doc_id=doc_id,
            actor=actor,
            extra_metadata={"target_version": target_version},
            fn=lambda: self._rollback_impl(
                workspace_id=workspace_id,
                doc_id=doc_id,
                target_version=target_version,
                actor=actor,
                reason=reason,
                reporter=reporter,
            ),
        )

    def _rollback_impl(
        self,
        workspace_id: str,
        doc_id: str,
        target_version: int,
        actor: str,
        reason: str = "",
        reporter: Reporter | None = None,
    ) -> DocumentIngestionStatus:
        if self.document_store is None:
            raise RuntimeError("DocumentStore is required for rollback operation.")
        if self.vector_store is None:
            raise RuntimeError("VectorStore is required for rollback operation.")
        if self.embedder is None:
            raise RuntimeError("KnowledgeEmbedder is required for rollback operation.")

        validated = self._validate_existing_document(workspace_id, doc_id, reporter)
        if isinstance(validated, DocumentIngestionStatus):
            return validated
        norm_doc_id, doc_key, manifest = validated

        if target_version < 1 or target_version > manifest.latest_version:
            return self._fail(
                norm_doc_id,
                OperationErrorCode.STATE_CONFLICT,
                f"target_version {target_version} is out of range (1..{manifest.latest_version})",
                reporter=reporter,
                doc_state=manifest.state,
            )

        if target_version == manifest.active_version and manifest.state == DocumentState.ACTIVE:
            return self._fail(
                norm_doc_id,
                OperationErrorCode.STATE_CONFLICT,
                f"Version {target_version} is already active for '{norm_doc_id}'",
                reporter=reporter,
                doc_state=manifest.state,
                version=target_version,
            )

        meta = self.document_store.get_version_metadata(workspace_id, doc_key, target_version)
        if meta is None or meta.content_deleted_at is not None:
            return self._fail(
                norm_doc_id,
                OperationErrorCode.NOT_FOUND,
                f"Version {target_version} content has been deleted or is missing",
                reporter=reporter,
            )

        try:
            raw_bytes = self.document_store.read_version_content(workspace_id, norm_doc_id, target_version)
        except Exception as exc:  # noqa: BLE001
            # logging-guardrail: ignore[broad-except]: delegated to self._fail
            return self._fail(
                norm_doc_id,
                OperationErrorCode.NOT_FOUND,
                f"Stored content not found for '{norm_doc_id}' v{target_version}.",
                reporter=reporter,
                exc=exc,
            )

        doc_type = meta.doc_type
        filename = meta.filename
        title = meta.title or meta.filename
        content_sha256 = meta.sha256

        current_stage = OperationStage.PARSED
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
                workspace_id=workspace_id,
            )
            if isinstance(embedded, DocumentIngestionStatus):
                return embedded

            current_stage = OperationStage.STORED
            try:
                rolled_back_manifest = self.document_store.rollback(
                    workspace_id=workspace_id,
                    doc_id=norm_doc_id,
                    target_version=target_version,
                    actor=actor,
                    reason=reason,
                )
            except Exception as store_exc:  # noqa: BLE001
                # logging-guardrail: ignore[broad-except]: delegated to self._fail
                return self._fail(
                    norm_doc_id,
                    OperationErrorCode.S3_WRITE_FAILED,
                    f"Failed to update manifest during rollback for '{norm_doc_id}'.",
                    reporter=reporter,
                    failed_stage=OperationStage.STORED,
                    exc=store_exc,
                )

            if reporter is not None:
                rolled_back_entry = (
                    IndexDocumentEntry.from_manifest(rolled_back_manifest)
                    if isinstance(rolled_back_manifest, DocumentManifest)
                    else None
                )
                reporter.report(
                    OperationStage.STORED,
                    doc_state=DocumentState.STORED,
                    version=target_version,
                    document_entry=rolled_back_entry,
                )

            current_stage = OperationStage.ACTIVE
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
            # logging-guardrail: ignore[broad-except]: delegated to self._fail
            return self._fail(
                norm_doc_id,
                OperationErrorCode.INTERNAL,
                f"Internal error while rolling back '{norm_doc_id}'.",
                reporter=reporter,
                failed_stage=current_stage,
                exc=exc,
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

        Raises:
            RuntimeError: If the document store or vector store is not configured.
        """
        return self._run_traced_operation(
            operation="retract_document",
            workspace_id=workspace_id,
            doc_id=doc_id,
            actor=actor,
            fn=lambda: self._retract_impl(
                workspace_id=workspace_id,
                doc_id=doc_id,
                actor=actor,
                reason=reason,
                reporter=reporter,
            ),
        )

    def _retract_impl(
        self,
        *,
        workspace_id: str,
        doc_id: str,
        actor: str,
        reason: str = "",
        reporter: Reporter | None = None,
    ) -> DocumentIngestionStatus:
        if self.document_store is None:
            raise RuntimeError("DocumentStore is required for retract operation.")
        if self.vector_store is None:
            raise RuntimeError("VectorStore is required for retract operation.")

        validated = self._validate_existing_document(workspace_id, doc_id, reporter)
        if isinstance(validated, DocumentIngestionStatus):
            return validated
        norm_doc_id, _, _ = validated

        try:
            self.vector_store.delete_document_chunks(workspace_id, norm_doc_id)
        except Exception as vec_exc:  # noqa: BLE001
            # logging-guardrail: ignore[broad-except]: delegated to self._fail
            return self._fail(
                norm_doc_id,
                OperationErrorCode.INDEX_FAILED,
                f"Failed to purge vectors for '{norm_doc_id}'.",
                reporter=reporter,
                failed_stage=OperationStage.RETRACTED,
                exc=vec_exc,
            )

        try:
            retracted_manifest = self.document_store.retract(
                workspace_id=workspace_id,
                doc_id=norm_doc_id,
                actor=actor,
                reason=reason,
            )

            if reporter is not None:
                retracted_entry = (
                    IndexDocumentEntry.from_manifest(retracted_manifest)
                    if isinstance(retracted_manifest, DocumentManifest)
                    else None
                )
                reporter.report(
                    OperationStage.RETRACTED,
                    doc_state=DocumentState.RETRACTED,
                    version=retracted_manifest.active_version,
                    document_entry=retracted_entry,
                )
                reporter.report_terminal(
                    OperationStatus.SUCCEEDED,
                    stage=OperationStage.RETRACTED,
                    doc_state=DocumentState.RETRACTED,
                    version=retracted_manifest.active_version,
                    document_entry=retracted_entry,
                )

            return DocumentIngestionStatus(
                doc_id=norm_doc_id,
                uri=norm_doc_id,
                chunks_count=0,
                status=IngestionStatus.RETRACTED,
            )
        except Exception as exc:  # noqa: BLE001
            # logging-guardrail: ignore[broad-except]: delegated to self._fail
            return self._fail(
                norm_doc_id,
                OperationErrorCode.S3_WRITE_FAILED,
                f"Failed to retract document '{norm_doc_id}'.",
                reporter=reporter,
                failed_stage=OperationStage.RETRACTED,
                exc=exc,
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

        Raises:
            RuntimeError: If the document store is not configured.
        """
        return self._run_traced_operation(
            operation="delete_document",
            workspace_id=workspace_id,
            doc_id=doc_id,
            actor=actor,
            fn=lambda: self._delete_impl(
                workspace_id=workspace_id,
                doc_id=doc_id,
                actor=actor,
                reason=reason,
                reporter=reporter,
            ),
        )

    def _delete_impl(
        self,
        *,
        workspace_id: str,
        doc_id: str,
        actor: str,
        reason: str = "",
        reporter: Reporter | None = None,
    ) -> DocumentIngestionStatus:
        if self.document_store is None:
            raise RuntimeError("DocumentStore is required for delete operation.")

        validated = self._validate_existing_document(workspace_id, doc_id, reporter, allow_deleted=True)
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
                deleted_entry = (
                    IndexDocumentEntry.from_manifest(deleted_manifest)
                    if isinstance(deleted_manifest, DocumentManifest)
                    else None
                )
                reporter.report(
                    OperationStage.DELETED,
                    doc_state=DocumentState.DELETED,
                    version=deleted_manifest.active_version,
                    document_entry=deleted_entry,
                )
                reporter.report_terminal(
                    OperationStatus.SUCCEEDED,
                    stage=OperationStage.DELETED,
                    doc_state=DocumentState.DELETED,
                    version=deleted_manifest.active_version,
                    document_entry=deleted_entry,
                )

            return DocumentIngestionStatus(
                doc_id=norm_doc_id,
                uri=norm_doc_id,
                chunks_count=0,
                status=IngestionStatus.DELETED,
            )
        except Exception as exc:  # noqa: BLE001
            # logging-guardrail: ignore[broad-except]: delegated to self._fail
            return self._fail(
                norm_doc_id,
                OperationErrorCode.S3_WRITE_FAILED,
                f"Failed to delete document '{norm_doc_id}'.",
                reporter=reporter,
                failed_stage=OperationStage.DELETED,
                exc=exc,
            )

    def ingest_directory(
        self,
        directory_path: Path,
        workspace_id: str,
        actor: str,
    ) -> IngestionReport:
        """Ingest all supported documents inside a directory for a workspace.

        Args:
            directory_path: Directory scanned recursively for supported documents.
            workspace_id: Tenant workspace ID.
            actor: Identity of the actor triggering the ingestion.

        Returns:
            IngestionReport aggregating per-document outcomes.
        """
        from services.knowledge.path_guard import (
            iter_confined_files,
            resolve_workspace_directory,
        )

        allowed_root, dir_path = resolve_workspace_directory(
            workspace_id,
            directory_path,
            require_relative=False,
            allow_missing_within_root=True,
        )
        report = IngestionReport(workspace_id=workspace_id)

        if not dir_path.is_dir():
            rel_display = dir_path.relative_to(allowed_root).as_posix()
            logger.warning("Directory not found in workspace '%s': %s", workspace_id, rel_display)
            report.total_documents = 1
            report.failed_documents = 1
            report.documents.append(
                DocumentIngestionStatus(
                    doc_id=rel_display,
                    uri=rel_display,
                    chunks_count=0,
                    status=IngestionStatus.FAILED,
                    error=f"Directory not found: '{rel_display}'.",
                )
            )
            return report

        # Collect and sort all confined files (skipping escaping symlinks)
        candidate_files = iter_confined_files(dir_path, allowed_root, recursive=True)

        report.total_documents = len(candidate_files)
        batch_index = not self.dry_run and self.document_store is not None
        collected_entries: list[IndexDocumentEntry] = []
        collector = collected_entries.append if batch_index else None

        try:
            for f in candidate_files:
                rel_posix = f.relative_to(dir_path).as_posix()
                try:
                    doc_status = self.ingest(
                        f,
                        workspace_id,
                        actor=actor,
                        ingestion_root=dir_path,
                        update_index=not batch_index,
                        index_entry_collector=collector,
                    )
                except Exception as exc:
                    logger.warning(
                        "Directory ingest failed for '%s': %s",
                        rel_posix,
                        exc,
                        exc_info=True,
                    )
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
        finally:
            if batch_index and collected_entries and self.document_store is not None:
                self.document_store.batch_upsert_index_entries(workspace_id, collected_entries)

        return report
