"""YAML frontmatter extraction and stripping utilities for Markdown ingestion."""

import re

import yaml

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

    try:
        parsed = yaml.safe_load(yaml_block)
        if isinstance(parsed, dict):
            metadata = {str(k): str(v) for k, v in parsed.items()}
    except yaml.YAMLError:
        metadata = {}

    cleaned_text = text[match.end():]
    return cleaned_text, metadata
