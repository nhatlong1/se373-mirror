"""Structure-aware chunking engine for Markdown documents and tabular datasets.

Implements structural splitting rules:
1. Markdown: AST-based parsing with mistletoe, preserving breadcrumb hierarchy and atomic blocks.
2. Tabular CSV: Every chunk strictly embeds the table header row, bounded by:
   - Row count (`table_batch_rows`): Quality guard against packing too many facts into embedding space.
   - Character count (`max_chunk_chars`): Context guard against multiple large cells exploding context window.
     When the budget is exceeded, ends the chunk after that row without truncating or cutting mid-row.
"""

import csv
import io

import mistletoe
from mistletoe.block_token import Heading, SetextHeading
from mistletoe.token import Token

from services.knowledge.schemas import (
    ChunkMetadata,
    DocumentMetadata,
    ProcessedChunk,
)


def _extract_text(node) -> str:
    """Extract plain text recursively from a Mistletoe AST token."""
    if hasattr(node, "children") and node.children:
        return "".join(_extract_text(c) for c in node.children)
    if hasattr(node, "content"):
        return str(node.content)
    return ""


class StructureAwareChunker:
    """Orchestrates structural chunking for Markdown text and tabular data."""

    def __init__(self, max_chunk_chars: int = 4000, table_batch_rows: int = 10) -> None:
        self.max_chunk_chars = max_chunk_chars
        self.table_batch_rows = table_batch_rows

    def chunk_markdown(
        self,
        doc_meta: DocumentMetadata,
        markdown_text: str,
    ) -> list[ProcessedChunk]:
        """Split Markdown along heading hierarchy while preserving atomic blocks.

        Args:
            doc_meta: Document level metadata.
            markdown_text: Raw Markdown string.

        Returns:
            List of ProcessedChunk objects with hierarchical section paths and intact blocks.
        """
        if not markdown_text or not markdown_text.strip():
            return []

        doc = mistletoe.Document(markdown_text)
        lines = markdown_text.splitlines()
        children: list[Token] = list(doc.children or [])

        # Validate mistletoe AST line numbers
        prev_line = 0
        for child in children:
            line_no = getattr(child, "line_number")
            if line_no is None or not isinstance(line_no, int) or line_no <= prev_line:
                raise ValueError(
                    f"Corrupted mistletoe AST line_number: expected line > {prev_line}, got {line_no}"
                )
            prev_line = line_no

        raw_chunks: list[tuple[str, str, list[str]]] = []

        # Stack of (heading_level, heading_title)
        breadcrumb_stack: list[tuple[int, str]] = []

        def current_section_path() -> str:
            if not breadcrumb_stack:
                return doc_meta.title or "Chung"
            return " > ".join(title for _, title in breadcrumb_stack)

        def emit_chunk(text_content: str, sec_path: str) -> None:
            # Drop payloads that are nothing but whitespace
            if not text_content.strip():
                return
            # Strip only leading and trailing newlines to preserve indentation
            # (e.g. 4-space indented code blocks or paragraphs on line 1)
            text_content = text_content.strip("\r\n")
            if not text_content:
                return

            heading_hierarchy = (
                [title for _, title in breadcrumb_stack]
                if breadcrumb_stack
                else ([sec_path] if sec_path else [])
            )
            raw_chunks.append((text_content, sec_path, heading_hierarchy))

        def flush_blocks(blocks: list[tuple[Token, str]], sec_path: str) -> None:
            if not blocks:
                return

            # Test using AST token types instead of regex pattern
            if all(isinstance(t, (Heading, SetextHeading)) for t, _ in blocks):
                return

            total_len = sum(len(b) for _, b in blocks)
            if total_len <= self.max_chunk_chars:
                emit_chunk("\n\n".join(b for _, b in blocks), sec_path)
                return

            # Greedy packing with atomic block preservation
            curr_chunk: list[tuple[Token, str]] = []
            curr_len = 0

            for token, b in blocks:
                b_len = len(b)
                is_only_heading = curr_chunk and all(
                    isinstance(t, (Heading, SetextHeading)) for t, _ in curr_chunk
                )
                if (
                    curr_chunk
                    and not is_only_heading
                    and (curr_len + b_len > self.max_chunk_chars)
                ):
                    emit_chunk(
                        "\n\n".join(b_text for _, b_text in curr_chunk), sec_path
                    )
                    curr_chunk = []
                    curr_len = 0

                curr_chunk.append((token, b))
                curr_len += b_len

            if curr_chunk and not all(
                isinstance(t, (Heading, SetextHeading)) for t, _ in curr_chunk
            ):
                emit_chunk("\n\n".join(b_text for _, b_text in curr_chunk), sec_path)

        current_blocks: list[tuple[Token, str]] = []
        current_sec_path = current_section_path()

        for i, child in enumerate(children):
            start_line = int(getattr(child, "line_number", 1)) - 1
            end_line = (
                int(getattr(children[i + 1], "line_number", len(lines) + 1)) - 1
                if i + 1 < len(children)
                else len(lines)
            )
            block_raw = "\n".join(lines[start_line:end_line]).strip("\n")

            if isinstance(child, (Heading, SetextHeading)):
                # Flush previous section body blocks
                flush_blocks(current_blocks, current_sec_path)
                current_blocks = []

                # Update breadcrumb stack
                level = child.level
                title = _extract_text(child).strip()
                while breadcrumb_stack and breadcrumb_stack[-1][0] >= level:
                    breadcrumb_stack.pop()
                breadcrumb_stack.append((level, title))
                current_sec_path = current_section_path()

                # Keep heading at top of section blocks
                current_blocks.append((child, block_raw))
            else:
                if block_raw:
                    current_blocks.append((child, block_raw))

        # Flush any remaining blocks
        flush_blocks(current_blocks, current_sec_path)

        # If document had no headings and no chunks were emitted yet
        if not raw_chunks and markdown_text.strip():
            emit_chunk(markdown_text.strip(), doc_meta.title or "Nội dung")

        total_chunks = len(raw_chunks)
        chunks: list[ProcessedChunk] = []
        for idx, (clean_text, sec_path, heading_hierarchy) in enumerate(raw_chunks):
            chunk_id = f"{doc_meta.doc_key}_{idx}"
            embed_text = f"{sec_path}\n\n{clean_text}" if sec_path else clean_text
            chunk_meta = ChunkMetadata(
                doc_id=doc_meta.doc_id,
                content_sha256=doc_meta.sha256,
                version=doc_meta.version,
                title=doc_meta.title,
                doc_type=doc_meta.doc_type,
                location=sec_path,
                heading_path=heading_hierarchy,
                chunk_index=idx,
                chunk_count=total_chunks,
                embedding_model="",
                indexed_at="",
                page_content=clean_text,
            )
            chunks.append(
                ProcessedChunk(
                    chunk_id=chunk_id,
                    text=embed_text,
                    metadata=chunk_meta,
                )
            )

        return chunks

    def chunk_tabular_csv(
        self,
        doc_meta: DocumentMetadata,
        csv_text: str,
        section_name: str | None = None,
    ) -> list[ProcessedChunk]:
        """Split CSV into batches, ensuring every chunk embeds the complete header row.

        Guards:
        - Row count (`table_batch_rows`): Quality guard against packing too many facts.
        - Char count (`max_chunk_chars`): Guard against multiple big cells exploding context window.
        - When char budget is exceeded, ends chunk after that row (never cut mid-row or truncate).

        Args:
            doc_meta: Document level metadata.
            csv_text: Valid CSV string with header row.
            section_name: Optional section identifier (e.g. sheet name).

        Returns:
            List of ProcessedChunk objects, each embedding the header row.
        """
        if not csv_text or not csv_text.strip():
            return []

        reader = list(csv.reader(io.StringIO(csv_text)))
        while reader and not any(cell.strip() for cell in reader[0]):
            reader.pop(0)
        if not reader or len(reader) < 2:
            return []

        header = reader[0]
        data_rows = reader[1:]
        section = section_name or doc_meta.title or "Dữ liệu bảng"

        # Calculate base header size
        header_buf = io.StringIO()
        header_writer = csv.writer(header_buf, lineterminator="\n")
        header_writer.writerow(header)
        header_str = header_buf.getvalue()
        header_len = len(header_str)

        raw_batches: list[str] = []
        curr_batch: list[list[str]] = []
        curr_len = header_len

        for row in data_rows:
            row_buf = io.StringIO()
            row_writer = csv.writer(row_buf, lineterminator="\n")
            row_writer.writerow(row)
            row_str = row_buf.getvalue()
            row_len = len(row_str)

            # Quality guard: If curr_batch has reached table_batch_rows, emit chunk
            if len(curr_batch) >= self.table_batch_rows:
                out_buf = io.StringIO()
                w = csv.writer(out_buf, lineterminator="\n")
                w.writerow(header)
                w.writerows(curr_batch)
                chunk_str = out_buf.getvalue().strip()
                if chunk_str:
                    raw_batches.append(chunk_str)
                curr_batch = []
                curr_len = header_len

            # Append current row to curr_batch
            curr_batch.append(row)
            curr_len += row_len

            # Context guard: If char budget exceeded, end chunk after that row (never cut mid-row)
            if curr_len > self.max_chunk_chars:
                out_buf = io.StringIO()
                w = csv.writer(out_buf, lineterminator="\n")
                w.writerow(header)
                w.writerows(curr_batch)
                chunk_str = out_buf.getvalue().strip()
                if chunk_str:
                    raw_batches.append(chunk_str)
                curr_batch = []
                curr_len = header_len

        # Flush any remaining rows
        if curr_batch:
            out_buf = io.StringIO()
            w = csv.writer(out_buf, lineterminator="\n")
            w.writerow(header)
            w.writerows(curr_batch)
            chunk_str = out_buf.getvalue().strip()
            if chunk_str:
                raw_batches.append(chunk_str)

        total_chunks = len(raw_batches)
        chunks: list[ProcessedChunk] = []
        for idx, chunk_text in enumerate(raw_batches):
            chunk_id = f"{doc_meta.doc_key}_{idx}"
            chunk_meta = ChunkMetadata(
                doc_id=doc_meta.doc_id,
                content_sha256=doc_meta.sha256,
                version=doc_meta.version,
                title=doc_meta.title,
                doc_type=doc_meta.doc_type,
                location=section,
                heading_path=[section] if section else [],
                chunk_index=idx,
                chunk_count=total_chunks,
                embedding_model="",
                indexed_at="",
                page_content=chunk_text,
            )
            chunks.append(
                ProcessedChunk(
                    chunk_id=chunk_id,
                    text=chunk_text,
                    metadata=chunk_meta,
                )
            )

        return chunks

    def chunk_tabular_xlsx(
        self,
        doc_meta: DocumentMetadata,
        sheets: list[tuple[str, str]],
    ) -> list[ProcessedChunk]:
        """Split multi-sheet XLSX into batches across all sheets with contiguous indices.

        Args:
            doc_meta: Document level metadata.
            sheets: List of (sheet_name, sheet_csv_text) pairs.

        Returns:
            List of ProcessedChunk objects across all sheets.
        """
        all_batches: list[tuple[str, str]] = []
        for sheet_name, sheet_csv in sheets:
            sheet_chunks = self.chunk_tabular_csv(
                doc_meta, sheet_csv, section_name=sheet_name
            )
            for c in sheet_chunks:
                all_batches.append((sheet_name, c.text))

        if not all_batches:
            return []

        total_chunks = len(all_batches)
        chunks: list[ProcessedChunk] = []
        for idx, (sheet_name, chunk_text) in enumerate(all_batches):
            chunk_id = f"{doc_meta.doc_key}_{idx}"
            chunk_meta = ChunkMetadata(
                doc_id=doc_meta.doc_id,
                content_sha256=doc_meta.sha256,
                version=doc_meta.version,
                title=doc_meta.title,
                doc_type=doc_meta.doc_type,
                location=sheet_name,
                heading_path=[sheet_name],
                chunk_index=idx,
                chunk_count=total_chunks,
                embedding_model="",
                indexed_at="",
                page_content=chunk_text,
            )
            chunks.append(
                ProcessedChunk(
                    chunk_id=chunk_id,
                    text=chunk_text,
                    metadata=chunk_meta,
                )
            )

        return chunks
