"""YAML frontmatter extraction and stripping utilities for Markdown ingestion."""

import re

FRONTMATTER_PATTERN = re.compile(r"^---\s*\r?\n(.*?)\r?\n---\s*(?:\r?\n|$)", re.DOTALL)


def extract_and_strip_frontmatter(text: str) -> tuple[str, dict[str, str]]:
    """Extract YAML frontmatter metadata and return stripped Markdown body.

    Args:
        text: Raw Markdown document string.

    Returns:
        A tuple of (cleaned_markdown_text, metadata_dict). If no frontmatter is found,
        returns (text, {}).
    """
    match = FRONTMATTER_PATTERN.match(text)
    if not match:
        return text, {}

    yaml_block = match.group(1)
    metadata: dict[str, str] = {}

    for line in yaml_block.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if ":" in line:
            key, val = line.split(":", 1)
            metadata[key.strip()] = val.strip().strip("'\"")

    cleaned_text = text[match.end():]
    return cleaned_text, metadata
