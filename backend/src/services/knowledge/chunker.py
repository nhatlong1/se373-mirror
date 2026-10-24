"""Structure-aware chunking engine for Markdown documents and tabular datasets.

Implements structural splitting rules:
1. Markdown: AST-based parsing with mistletoe, preserving breadcrumb hierarchy and atomic blocks.
2. Tabular CSV: Every chunk strictly embeds the table header row.
"""

import csv
import io

import mistletoe
from mistletoe.block_token import Heading, SetextHeading
from mistletoe.token import Token

from services.knowledge.frontmatter import extract_and_strip_frontmatter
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

    def __init__(self, max_chunk_chars: int = 1200, table_batch_rows: int = 5) -> None:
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
            markdown_text: Raw Markdown string (may contain YAML frontmatter).

        Returns:
            List of ProcessedChunk objects with hierarchical section paths and intact blocks.
        """
        cleaned_md, frontmatter = extract_and_strip_frontmatter(markdown_text)
        if frontmatter:
            updates: dict[str, str] = {}
            if "doc_id" in frontmatter:
                updates["doc_id"] = frontmatter["doc_id"]
            if "title" in frontmatter:
                updates["title"] = frontmatter["title"]
            if "version" in frontmatter:
                updates["version"] = frontmatter["version"]
            if updates:
                doc_meta = doc_meta.model_copy(update=updates)

        if not cleaned_md.strip():
            return []

        doc = mistletoe.Document(cleaned_md)
        lines = cleaned_md.splitlines()
        chunks: list[ProcessedChunk] = []
        chunk_index = 0

        # Stack of (heading_level, heading_title)
        breadcrumb_stack: list[tuple[int, str]] = []

        def current_section_path() -> str:
            if not breadcrumb_stack:
                return doc_meta.title or "Chung"
            return " > ".join(title for _, title in breadcrumb_stack)

        def emit_chunk(text_content: str, sec_path: str) -> None:
            nonlocal chunk_index
            text_content = text_content.strip()
            if not text_content:
                return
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

        def flush_blocks(blocks: list[str], sec_path: str) -> None:
            if not blocks:
                return
            # If all blocks are headings (no body content), do not emit chunk
            if all(Heading.pattern.match(b.split("\n", 1)[0] + "\n") for b in blocks):
                return

            total_len = sum(len(b) for b in blocks)
            if total_len <= self.max_chunk_chars:
                emit_chunk("\n\n".join(blocks), sec_path)
                return

            # Greedy packing with atomic block preservation
            curr_chunk: list[str] = []
            curr_len = 0

            for b in blocks:
                b_len = len(b)
                is_only_heading = curr_chunk and all(
                    Heading.pattern.match(item.split("\n", 1)[0] + "\n")
                    for item in curr_chunk
                )
                if (
                    curr_chunk
                    and not is_only_heading
                    and (curr_len + b_len > self.max_chunk_chars)
                ):
                    emit_chunk("\n\n".join(curr_chunk), sec_path)
                    curr_chunk = []
                    curr_len = 0

                curr_chunk.append(b)
                curr_len += b_len

            if curr_chunk and not all(
                Heading.pattern.match(item.split("\n", 1)[0] + "\n")
                for item in curr_chunk
            ):
                emit_chunk("\n\n".join(curr_chunk), sec_path)

        current_blocks: list[str] = []
        current_sec_path = current_section_path()
        children: list[Token] = list(doc.children or [])

        for i, child in enumerate(children):
            start_line = int(getattr(child, "line_number", 1)) - 1
            end_line = (
                int(getattr(children[i + 1], "line_number", len(lines) + 1)) - 1
                if i + 1 < len(children)
                else len(lines)
            )
            block_raw = "\n".join(lines[start_line:end_line]).strip()

            if isinstance(child, (Heading, SetextHeading)):
                # Flush previous section blocks
                flush_blocks(current_blocks, current_sec_path)
                current_blocks = []

                # Update breadcrumb stack
                level = child.level
                title = _extract_text(child).strip()
                while breadcrumb_stack and breadcrumb_stack[-1][0] >= level:
                    breadcrumb_stack.pop()
                breadcrumb_stack.append((level, title))
                current_sec_path = current_section_path()

                # Keep heading for current section
                current_blocks.append(block_raw)
            else:
                if block_raw:
                    current_blocks.append(block_raw)

        # Flush any remaining blocks
        flush_blocks(current_blocks, current_sec_path)

        # If document had no headings and no chunks were emitted yet
        if not chunks and cleaned_md.strip():
            emit_chunk(cleaned_md.strip(), doc_meta.title or "Nội dung")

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
            return []

        header = reader[0]
        data_rows = reader[1:]
        chunks: list[ProcessedChunk] = []
        chunk_index = start_chunk_index
        section = section_name or doc_meta.title or "Dữ liệu bảng"

        for i in range(0, len(data_rows), self.table_batch_rows):
            batch = data_rows[i : i + self.table_batch_rows]
            output_buffer = io.StringIO()
            writer = csv.writer(output_buffer, lineterminator="\n")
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
