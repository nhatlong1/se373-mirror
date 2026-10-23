"""Structure-aware chunking engine for Markdown documents and tabular datasets.

Implements structural splitting rules, currently defined:

1. Markdown: cuts along content sections, embedding full hierarchical section path into metadata.
2. CSV: every chunk strictly embeds the table's header row alongside row batches.
3. TXT: A single chunk.
4. HTML/PDF: Converted into Markdown.
5. XLSX: Each sheet converted into a CSV file.
"""

import csv
import io
import re

from services.knowledge.schemas import (
    ChunkMetadata,
    DocStatus,
    DocType,
    DocumentMetadata,
    ProcessedChunk,
)


class StructureAwareChunker:
    """Orchestrates structural chunking for Markdown text and tabular data."""

    def __init__(self, max_chunk_chars: int = 1200, table_batch_rows: int = 5) -> None:
        self.max_chunk_chars = max_chunk_chars
        self.table_batch_rows = table_batch_rows

    def chunk_markdown(
        self,
        doc_meta: DocumentMetadata,
        markdown_text: str,
    ) -> list[ProcessedChunk]:
        """Split Markdown along heading hierarchy (#, ##, ###) while building breadcrumbs.

        Args:
            doc_meta: Document level metadata.
            markdown_text: Cleaned normalized Markdown string.

        Returns:
            List of ProcessedChunk objects with hierarchical section paths.
        """
        lines = markdown_text.splitlines()
        chunks: list[ProcessedChunk] = []

        # Stack of (heading_level, heading_title)
        breadcrumb_stack: list[tuple[int, str]] = []
        current_section_lines: list[str] = []
        chunk_index = 0

        def current_section_path() -> str:
            if not breadcrumb_stack:
                return doc_meta.title or "Chung"
            return " > ".join(title for _, title in breadcrumb_stack)

        def flush_section_chunks():
            nonlocal chunk_index, current_section_lines
            if not current_section_lines:
                return

            # Exclude standalone heading lines without body content from creating empty chunks
            has_body = any(
                not re.match(r"^(#{1,6})\s+(.+)$", line.strip())
                for line in current_section_lines
                if line.strip()
            )
            if not has_body:
                current_section_lines = []
                return

            text_content = "\n".join(current_section_lines).strip()
            current_section_lines = []

            if not text_content:
                return

            # If section content is within max size, emit single chunk
            if len(text_content) <= self.max_chunk_chars:
                sec_path = current_section_path()
                chunk_id = f"{doc_meta.workspace_id}_{doc_meta.doc_id}_{chunk_index}"
                chunk_meta = ChunkMetadata(
                    **doc_meta.model_dump(),
                    section=sec_path,
                    chunk_index=chunk_index,
                )
                chunks.append(
                    ProcessedChunk(
                        chunk_id=chunk_id,
                        text=text_content,
                        metadata=chunk_meta,
                    )
                )
                chunk_index += 1
            else:
                # Split large section into paragraphs
                paragraphs = re.split(r"\n\s*\n", text_content)
                current_p_chunk: list[str] = []
                current_len = 0
                sec_path = current_section_path()

                for p in paragraphs:
                    p = p.strip()
                    if not p:
                        continue
                    if current_len + len(p) > self.max_chunk_chars and current_p_chunk:
                        chunk_id = (
                            f"{doc_meta.workspace_id}_{doc_meta.doc_id}_{chunk_index}"
                        )
                        sub_text = "\n\n".join(current_p_chunk).strip()
                        chunk_meta = ChunkMetadata(
                            **doc_meta.model_dump(),
                            section=sec_path,
                            chunk_index=chunk_index,
                        )
                        chunks.append(
                            ProcessedChunk(
                                chunk_id=chunk_id,
                                text=sub_text,
                                metadata=chunk_meta,
                            )
                        )
                        chunk_index += 1
                        current_p_chunk = []
                        current_len = 0

                    current_p_chunk.append(p)
                    current_len += len(p)

                if current_p_chunk:
                    chunk_id = (
                        f"{doc_meta.workspace_id}_{doc_meta.doc_id}_{chunk_index}"
                    )
                    sub_text = "\n\n".join(current_p_chunk).strip()
                    chunk_meta = ChunkMetadata(
                        **doc_meta.model_dump(),
                        section=sec_path,
                        chunk_index=chunk_index,
                    )
                    chunks.append(
                        ProcessedChunk(
                            chunk_id=chunk_id,
                            text=sub_text,
                            metadata=chunk_meta,
                        )
                    )
                    chunk_index += 1

        for line in lines:
            heading_match = re.match(r"^(#{1,6})\s+(.+)$", line)
            if heading_match:
                # Flush previous accumulated lines under prior heading
                flush_section_chunks()

                level = len(heading_match.group(1))
                title = heading_match.group(2).strip()

                # Pop headings of equal or deeper level
                while breadcrumb_stack and breadcrumb_stack[-1][0] >= level:
                    breadcrumb_stack.pop()

                breadcrumb_stack.append((level, title))
                current_section_lines.append(line)
            else:
                current_section_lines.append(line)

        # Flush any remaining lines
        flush_section_chunks()

        # If document had no headings at all, emit single chunk
        if not chunks and markdown_text.strip():
            chunk_id = f"{doc_meta.workspace_id}_{doc_meta.doc_id}_0"
            chunk_meta = ChunkMetadata(
                **doc_meta.model_dump(),
                section=doc_meta.title or "Nội dung",
                chunk_index=0,
            )
            chunks.append(
                ProcessedChunk(
                    chunk_id=chunk_id,
                    text=markdown_text.strip(),
                    metadata=chunk_meta,
                )
            )

        return chunks

    def chunk_tabular_csv(
        self,
        doc_meta: DocumentMetadata,
        csv_text: str,
        section_name: str | None = None,
        start_chunk_index: int = 0,
    ) -> list[ProcessedChunk]:
        """Split CSV into batches, ensuring every chunk embeds the complete header row.

        Args:
            doc_meta: Document level metadata.
            csv_text: Valid CSV string with header row.
            section_name: Optional section identifier (e.g. sheet name).
            start_chunk_index: Starting chunk sequence index for pagination/multi-sheet sets.

        Returns:
            List of ProcessedChunk objects, each embedding the header row.
        """
        reader = list(csv.reader(io.StringIO(csv_text)))
        if not reader or len(reader) < 2:
            # Empty or only header
            return []

        header = reader[0]
        data_rows = reader[1:]
        chunks: list[ProcessedChunk] = []
        chunk_index = start_chunk_index
        section = section_name or doc_meta.title or "Dữ liệu bảng"

        # Chunk in batches of rows
        for i in range(0, len(data_rows), self.table_batch_rows):
            batch = data_rows[i : i + self.table_batch_rows]
            output_buffer = io.StringIO()
            writer = csv.writer(output_buffer, lineterminator="\n")
            # Embed header row into every chunk
            writer.writerow(header)
            writer.writerows(batch)
            chunk_text = output_buffer.getvalue().strip()

            chunk_id = f"{doc_meta.workspace_id}_{doc_meta.doc_id}_{chunk_index}"
            chunk_meta = ChunkMetadata(
                **doc_meta.model_dump(),
                section=section,
                chunk_index=chunk_index,
            )
            chunks.append(
                ProcessedChunk(
                    chunk_id=chunk_id,
                    text=chunk_text,
                    metadata=chunk_meta,
                )
            )
            chunk_index += 1

        return chunks
