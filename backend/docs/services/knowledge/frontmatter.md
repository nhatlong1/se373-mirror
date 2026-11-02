# Frontmatter extraction module specification

This document specifies the YAML frontmatter parsing and stripping utility used during Markdown document ingestion. The implementation resides in [src/services/knowledge/frontmatter.py](../../../src/services/knowledge/frontmatter.py).

## Module overview

The `services.knowledge.frontmatter` module strips document headers enclosed in triple-dash delimiter blocks (`---`), extracts metadata attributes (such as `title`), and returns the cleaned Markdown text for structural chunking.

- Source path: [src/services/knowledge/frontmatter.py](../../../src/services/knowledge/frontmatter.py)
- Dependencies: `re`, `yaml`

## Module-level constants

- `FRONTMATTER_PATTERN`: Compiled regular expression `r"^---\s*\r?\n(.*?)\r?\n---\s*(?:\r?\n|$)"` with `re.DOTALL`. Matches opening and closing `---` fences at the beginning of the file.
- `MAX_FRONTMATTER_BYTES`: `65536` (64 KiB). Security boundary preventing YAML parser denial-of-service from oversized or malicious frontmatter headers.

## Function specifications

### Function: extract_and_strip_frontmatter

```python
def extract_and_strip_frontmatter(text: str) -> tuple[str, dict[str, str]]:
    """Extract YAML frontmatter metadata and return stripped Markdown body.

    Args:
        text: Raw Markdown document string.

    Returns:
        A tuple of (cleaned_markdown_text, metadata_dict). If no valid YAML mapping
        frontmatter is found, returns the original (text, {}).
    """
```

- Parameters:
  - `text` (`str`): Inbound raw Markdown text.
- Return value:
  - `tuple[str, dict[str, str]]`: A pair comprising:
    1. Cleaned Markdown body with the leading YAML fence removed.
    2. Dictionary mapping metadata keys to string values.
- Behavior:
  - If no opening fence matches, returns `(text, {})`.
  - If the matched YAML block exceeds `MAX_FRONTMATTER_BYTES`, returns `(text, {})`.
  - Uses `yaml.load(..., Loader=yaml.BaseLoader)` to prevent arbitrary object instantiation.
  - Rejects non-dictionary YAML structures.
  - Filters out `None` values and `"null"` string literals. Converts numbers and booleans to string representations.
