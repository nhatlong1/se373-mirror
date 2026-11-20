# Document normalizer module specification

This document specifies the format normalization service that converts heterogeneous source documents into uniform Markdown and tabular CSV representations. The implementation resides in [src/services/knowledge/normalizer.py](../../../src/services/knowledge/normalizer.py).

## Module overview

The `services.knowledge.normalizer` module provides format conversion engines for Markdown, HTML, PDF, CSV, and XLSX documents. It extracts textual semantics, preserves tables and headings, standardizes delimiters, and normalizes encodings.

- Source path: [src/services/knowledge/normalizer.py](../../../src/services/knowledge/normalizer.py)
- Dependencies: `csv`, `io`, `pathlib.Path`, `openpyxl`, `pymupdf4llm`, `markitdown.MarkItDown`

## Module-level helper functions

### Function: _normalize_csv_text

```python
def _normalize_csv_text(raw_content: str) -> str:
    """Clean leading blank rows and normalize delimiters ([, ; \\t |]) to standard comma CSV."""
```

- Parameters:
  - `raw_content` (`str`): Raw CSV text content.
- Return value:
  - `str`: Standardized comma-delimited CSV text without leading blank rows.
- Behavior:
  - Identifies first non-empty line.
  - Samples up to 10 lines using `csv.Sniffer` across candidate delimiters `[, ; \t |]`.
  - Re-serializes non-empty rows using standard comma separation with whitespace stripped per cell.

## Class specification: DocumentNormalizer

`DocumentNormalizer` encapsulates format conversion drivers.

```python
class DocumentNormalizer:
```

### Initializer: __init__

```python
def __init__(self) -> None:
```

- Initializes `self._converter = MarkItDown()`.

### Method specifications

#### Method: normalize_markdown

```python
def normalize_markdown(self, file_path: Path) -> str:
    """Read Markdown file contents as string."""
```

- Parameters:
  - `file_path` (`Path`): Path to Markdown document.
- Return value:
  - `str`: UTF-8 decoded text content (handling UTF-8 BOM via `utf-8-sig`).

#### Method: normalize_html

```python
def normalize_html(self, file_path: Path) -> str:
    """Convert HTML file to Markdown."""
```

- Parameters:
  - `file_path` (`Path`): Path to HTML document.
- Return value:
  - `str`: Extracted Markdown representation converted via `MarkItDown`.

#### Method: normalize_pdf

```python
def normalize_pdf(self, file_path: Path) -> str:
    """Convert PDF file to Markdown preserving headings and tables using PyMuPDF4LLM."""
```

- Parameters:
  - `file_path` (`Path`): Path to PDF document.
- Return value:
  - `str`: Structural Markdown representation generated via `pymupdf4llm.to_markdown`.
- Exceptions raised:
  - `FileNotFoundError`: If `file_path` does not exist on disk.

#### Method: normalize_csv

```python
def normalize_csv(self, file_path: Path) -> str:
    """Read CSV file, sniff delimiter, skip leading blank lines, and return normalized comma-separated CSV."""
```

- Parameters:
  - `file_path` (`Path`): Path to CSV file.
- Return value:
  - `str`: Comma-separated CSV string.

#### Method: normalize_xlsx

```python
def normalize_xlsx(self, file_path: Path) -> list[tuple[str, str]]:
    """Extract multi-sheet XLSX file into CSV text per sheet."""
```

- Parameters:
  - `file_path` (`Path`): Path to XLSX workbook.
- Return value:
  - `list[tuple[str, str]]`: List of pairs containing `(sheet_name, sheet_csv_text)`. Sheets without data are excluded.
