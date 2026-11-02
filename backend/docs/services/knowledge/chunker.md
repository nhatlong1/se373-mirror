# Structural chunking module specification

This document specifies the structure-aware chunking engine for hierarchical Markdown documents and tabular CSV/XLSX datasets. The implementation resides in [src/services/knowledge/chunker.py](../../../src/services/knowledge/chunker.py).

## Module overview

The `services.knowledge.chunker` module parses text into semantically cohesive passages suitable for vector search. It enforces two core invariants:

1. Atomic structure preservation: Headings, paragraphs, tables, and code blocks remain intact. Document structures are never bisected mid-paragraph or mid-row to satisfy arbitrary character thresholds.
2. Contextual breadcrumb injection: Maintains a hierarchical heading stack (e.g. `Policy > Return`) and prepends it to chunk text for dense embedding, while retaining clean raw text for citations.
3. Tabular header duplication: Every tabular chunk embeds the table header row, bounded by row counts and character budgets without cutting mid-row.

- Source path: [src/services/knowledge/chunker.py](../../../src/services/knowledge/chunker.py)
- Dependencies: `csv`, `io`, `mistletoe`, `mistletoe.block_token.Heading`, `mistletoe.block_token.SetextHeading`, [src/services/knowledge/schemas.py](../../../src/services/knowledge/schemas.py)

## Module-level helper functions

### Function: _extract_text

```python
def _extract_text(node) -> str:
    """Extract plain text recursively from a Mistletoe AST token."""
```

- Traverses child AST tokens recursively to extract the plain string content of Markdown headings and formatted spans.

## Class specification: StructureAwareChunker

`StructureAwareChunker` orchestrates AST-based Markdown splitting and row-budgeted tabular chunking.

```python
class StructureAwareChunker:
```

### Initializer: __init__

```python
def __init__(self, max_chunk_chars: int = 4000, table_batch_rows: int = 10) -> None:
```

- Parameters:
  - `max_chunk_chars` (`int`): Soft maximum character budget per chunk (default `4000`). Used as a greedy packing bound.
  - `table_batch_rows` (`int`): Quality guard defining maximum data rows per tabular chunk (default `10`).

### Method specifications

#### Method: chunk_markdown

```python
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
```

- Parameters:
  - `doc_meta` (`DocumentMetadata`): Document metadata containing `doc_id`, `doc_key`, `version`, `title`, and `doc_type`.
  - `markdown_text` (`str`): Clean Markdown body string.
- Return value:
  - `list[ProcessedChunk]`: Processed chunks populated with deterministic `chunk_id` (`{doc_key}_{index}`), hierarchical `location` breadcrumb, and structured `ChunkMetadata`.
- Processing mechanics:
  - Builds a Mistletoe AST document.
  - Validates that AST tokens contain monotonically increasing line numbers.
  - Tracks a breadcrumb stack of `(heading_level, heading_title)`. When higher-level headings appear, lower levels are popped.
  - Flushes accumulated block tokens when section boundaries change or when character size exceeds `max_chunk_chars`. Never splits an atomic block across chunks.
  - Injects `location` breadcrumbs into `chunk.text` for embedding: `f"{sec_path}\n\n{clean_text}"`.

#### Method: chunk_tabular_csv

```python
def chunk_tabular_csv(
    self,
    doc_meta: DocumentMetadata,
    csv_text: str,
    section_name: str | None = None,
) -> list[ProcessedChunk]:
    """Split CSV into batches, ensuring every chunk embeds the complete header row."""
```

- Parameters:
  - `doc_meta` (`DocumentMetadata`): Document metadata.
  - `csv_text` (`str`): Comma-separated CSV string with a header row.
  - `section_name` (`str | None`): Optional section title (e.g., sheet name).
- Return value:
  - `list[ProcessedChunk]`: Tabular chunks embedding header row and contiguous data rows.
- Invariants enforced:
  - Every chunk contains the complete CSV header row on line 1.
  - Batches emit when `len(curr_batch) >= table_batch_rows`.
  - When character count exceeds `max_chunk_chars`, the chunk ends immediately after that row (never truncating or cutting mid-row).

#### Method: chunk_tabular_xlsx

```python
def chunk_tabular_xlsx(
    self,
    doc_meta: DocumentMetadata,
    sheets: list[tuple[str, str]],
) -> list[ProcessedChunk]:
    """Split multi-sheet XLSX into batches across all sheets with contiguous indices."""
```

- Parameters:
  - `doc_meta` (`DocumentMetadata`): Document metadata.
  - `sheets` (`list[tuple[str, str]]`): List of `(sheet_name, sheet_csv_text)` pairs.
- Return value:
  - `list[ProcessedChunk]`: Continuous sequence of chunks across sheets, using sheet names as location breadcrumbs.
