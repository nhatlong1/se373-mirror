"""Knowledge base ingestion pipeline orchestrating steps 1 to 6.

1. Input check
2. Normalisation
3. Structure-aware chunking
4. Embed and index
5. Supersede / Document store upload
6. Report status
"""

import hashlib
import logging
from datetime import datetime
from pathlib import Path

from services.knowledge.chunker import StructureAwareChunker
from services.knowledge.document_store import DocumentStore
from services.knowledge.embedder import KnowledgeEmbedder
from services.knowledge.normalizer import DocumentNormalizer
from services.knowledge.schemas import (
    ChunkMetadata,
    DocStatus,
    DocType,
    DocumentIngestionStatus,
    DocumentMetadata,
    IngestionReport,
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
        version: str = "1.0.0",
    ) -> DocumentIngestionStatus:
        """Process a single document through steps 1 to 6.

        Args:
            file_path: Absolute or relative Path to document.
            workspace_id: Tenant workspace ID.
            actor: Identity of actor performing ingestion.
            custom_doc_id: Optional preset doc_id.
            custom_title: Optional preset customer-facing title.
            version: Document revision string (defaults to '1.0.0').

        Returns:
            DocumentIngestionStatus recording the outcome.
        """
        file_path = Path(file_path)
        filename = file_path.name
        doc_id = custom_doc_id or filename
        title = custom_title or filename
        rel_uri = str(file_path).replace("\\", "/")

        # Step 1: Input Check
        if not file_path.exists():
            return DocumentIngestionStatus(
                doc_id=doc_id,
                uri=rel_uri,
                status="failed",
                error=f"File does not exist: {file_path}",
            )

        ext = file_path.suffix.lower()
        if ext not in SUPPORTED_EXTENSIONS:
            return DocumentIngestionStatus(
                doc_id=doc_id,
                uri=rel_uri,
                status="failed",
                error=f"Unsupported file format '{ext}'",
            )

        if file_path.stat().st_size == 0:
            return DocumentIngestionStatus(
                doc_id=doc_id,
                uri=rel_uri,
                status="failed",
                error="File is empty (0 bytes)",
            )

        doc_type = SUPPORTED_EXTENSIONS[ext]

        try:
            # Normalisation & Chunking
            normalized_chunks: list[ProcessedChunk] = []

            if doc_type == DocType.TXT:
                raw_text = file_path.read_text(encoding="utf-8-sig")
                doc_meta = DocumentMetadata(
                    doc_id=doc_id,
                    workspace_id=workspace_id,
                    title=title,
                    uri=rel_uri,
                    doc_type=DocType.TXT,
                    version=version,
                    status=DocStatus.ACTIVE,
                )
                chunk_meta = ChunkMetadata(
                    **doc_meta.model_dump(),
                    section=title,
                    chunk_index=0,
                )
                normalized_chunks = [
                    ProcessedChunk(
                        chunk_id=f"{workspace_id}_{doc_id}_0",
                        text=raw_text,
                        metadata=chunk_meta,
                    )
                ]

            elif doc_type == DocType.MARKDOWN:
                raw_text = self.normalizer.normalize_markdown(file_path)
                doc_meta = DocumentMetadata(
                    doc_id=doc_id,
                    workspace_id=workspace_id,
                    title=title,
                    uri=rel_uri,
                    doc_type=DocType.MARKDOWN,
                    version=version,
                    status=DocStatus.ACTIVE,
                )
                normalized_chunks = self.chunker.chunk_markdown(doc_meta, raw_text)

            elif doc_type == DocType.HTML:
                md_text = self.normalizer.normalize_html(file_path)
                doc_meta = DocumentMetadata(
                    doc_id=doc_id,
                    workspace_id=workspace_id,
                    title=title,
                    uri=rel_uri,
                    doc_type=DocType.HTML,
                    version=version,
                    status=DocStatus.ACTIVE,
                )
                normalized_chunks = self.chunker.chunk_markdown(doc_meta, md_text)

            elif doc_type == DocType.PDF:
                md_text = self.normalizer.normalize_pdf(file_path)
                doc_meta = DocumentMetadata(
                    doc_id=doc_id,
                    workspace_id=workspace_id,
                    title=title,
                    uri=rel_uri,
                    doc_type=DocType.PDF,
                    version=version,
                    status=DocStatus.ACTIVE,
                )
                normalized_chunks = self.chunker.chunk_markdown(doc_meta, md_text)

            elif doc_type == DocType.CSV:
                raw_text = file_path.read_text(encoding="utf-8-sig")
                doc_meta = DocumentMetadata(
                    doc_id=doc_id,
                    workspace_id=workspace_id,
                    title=title,
                    uri=rel_uri,
                    doc_type=DocType.CSV,
                    version=version,
                    status=DocStatus.ACTIVE,
                )
                normalized_chunks = self.chunker.chunk_tabular_csv(doc_meta, raw_text)

            elif doc_type == DocType.XLSX:
                sheets = self.normalizer.normalize_xlsx(file_path)
                chunk_offset = 0
                for sheet_name, sheet_csv in sheets:
                    sub_title = f"{title} - {sheet_name}"
                    doc_meta = DocumentMetadata(
                        doc_id=doc_id,
                        workspace_id=workspace_id,
                        title=sub_title,
                        uri=rel_uri,
                        doc_type=DocType.XLSX,
                        version=version,
                        status=DocStatus.ACTIVE,
                    )
                    sheet_chunks = self.chunker.chunk_tabular_csv(
                        doc_meta,
                        sheet_csv,
                        section_name=sheet_name,
                        start_chunk_index=chunk_offset,
                    )
                    chunk_offset += len(sheet_chunks)
                    normalized_chunks.extend(sheet_chunks)

            # Embed, store in S3, and index
            if not self.dry_run:
                assert self.embedder
                assert self.vector_store
                assert self.document_store
                # 4a. Embed chunk texts
                texts_to_embed = [c.text for c in normalized_chunks]
                embeddings = self.embedder.embed_texts(texts_to_embed)
                for chunk, emb in zip(normalized_chunks, embeddings):
                    chunk.embedding = emb

                # 5. Store original file & audit entry in S3
                raw_bytes = file_path.read_bytes()
                self.document_store.store_document(
                    workspace_id=workspace_id,
                    doc_id=doc_id,
                    version=version,
                    filename=filename,
                    content_bytes=raw_bytes,
                    actor=actor,
                    extra_metadata={"chunks_count": len(normalized_chunks)},
                )

                # 4b. Purge any stale vectors synchronously, then upsert new chunks
                self.vector_store.delete_document_chunks(workspace_id, doc_id)
                self.vector_store.upsert_chunks(workspace_id, normalized_chunks)

            # Step 6: Report status
            return DocumentIngestionStatus(
                doc_id=doc_id,
                uri=rel_uri,
                chunks_count=len(normalized_chunks),
                status="indexed",
            )

        except Exception as exc:
            logger.exception("Failed to ingest document '%s': %s", file_path, exc)
            return DocumentIngestionStatus(
                doc_id=doc_id,
                uri=rel_uri,
                chunks_count=0,
                status="failed",
                error=str(exc),
            )

    def ingest_directory(
        self,
        directory_path: Path,
        workspace_id: str,
        actor: str,
        version: str = "1.0.0",
    ) -> IngestionReport:
        """Ingest all supported documents inside a directory for a workspace."""
        dir_path = Path(directory_path)
        report = IngestionReport(workspace_id=workspace_id)

        if not dir_path.is_dir():
            logger.error("Directory not found: %s", directory_path)
            return report

        # Collect and sort files (including nested subdirectories)
        candidate_files = sorted(
            [
                f
                for f in dir_path.rglob("*")
                if f.is_file() and f.suffix.lower() in SUPPORTED_EXTENSIONS
            ]
        )

        report.total_documents = len(candidate_files)
        for f in candidate_files:
            doc_status = self.ingest_file(
                f, workspace_id, actor=actor, version=version
            )
            report.documents.append(doc_status)
            if doc_status.status == "indexed":
                report.succeeded_documents += 1
                report.total_chunks += doc_status.chunks_count
            else:
                report.failed_documents += 1

        return report
