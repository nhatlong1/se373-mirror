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
def __init__(self, max_chunk_chars: int = 4000, table_batch_rows: int = 1000) -> None:
```

- Parameters:
  - `max_chunk_chars` (`int`): Soft maximum character budget per chunk (default `4000`). Used as a greedy packing bound.
  - `table_batch_rows` (`int`): Quality guard defining maximum data rows per tabular chunk (default `1000`).

### Method specifications

#### Method: chunk_markdown

```python
def chunk_markdown(
    self,
    markdown_text: str,
    title: str = "Chung",
) -> list[RawChunk]:
    """Split Markdown along heading hierarchy while preserving atomic blocks.

    Args:
        markdown_text: Raw Markdown string.
        title: Section or document title for top-level breadcrumb.

    Returns:
        List of RawChunk objects with hierarchical section paths and intact blocks.
    """
```

- Parameters:
  - `markdown_text` (`str`): Clean Markdown body string.
  - `title` (`str`): Section or document title used for top-level breadcrumb fallback (default `"Chung"`).
- Return value:
  - `list[RawChunk]`: Structural chunks containing clean raw text, hierarchical `location` breadcrumb, and `heading_path` list. Decoupled from `DocumentMetadata`.
- Processing mechanics:
  - Builds a Mistletoe AST document.
  - Validates that AST tokens contain monotonically increasing line numbers.
  - Tracks a breadcrumb stack of `(heading_level, heading_title)`. When higher-level headings appear, lower levels are popped.
  - Flushes accumulated block tokens when section boundaries change or when character size exceeds `max_chunk_chars`. Never splits an atomic block across chunks.
  - Emits clean raw chunk content in `text` and `page_content`. Contextual breadcrumb embedding preparation is owned by the ingestion pipeline.

#### Method: chunk_tabular_csv

```python
def chunk_tabular_csv(
    self,
    csv_text: str,
    section_name: str = "Dữ liệu bảng",
) -> list[RawChunk]:
    """Split CSV into batches, ensuring every chunk embeds the complete header row."""
```

- Parameters:
  - `csv_text` (`str`): Comma-separated CSV string with a header row.
  - `section_name` (`str`): Section title or sheet identifier (default `"Dữ liệu bảng"`).
- Return value:
  - `list[RawChunk]`: Tabular chunks embedding header row and contiguous data rows.
- Invariants enforced:
  - Every chunk contains the complete CSV header row on line 1.
  - Batches emit when `len(curr_batch) >= table_batch_rows`.
  - When character count exceeds `max_chunk_chars`, the chunk ends immediately after that row (never truncating or cutting mid-row).

#### Method: chunk_tabular_xlsx

```python
def chunk_tabular_xlsx(
    self,
    sheets: list[tuple[str, str]],
) -> list[RawChunk]:
    """Split multi-sheet XLSX into batches across all sheets with contiguous indices."""
```

- Parameters:
  - `sheets` (`list[tuple[str, str]]`): List of `(sheet_name, sheet_csv_text)` pairs.
- Return value:
  - `list[RawChunk]`: Continuous sequence of chunks across sheets, delegating each sheet to `chunk_tabular_csv`.
