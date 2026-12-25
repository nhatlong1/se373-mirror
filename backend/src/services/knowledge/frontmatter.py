"""YAML frontmatter extraction and stripping utilities for Markdown ingestion."""

import logging
import re

import yaml

logger = logging.getLogger(__name__)

FRONTMATTER_PATTERN = re.compile(r"^---\s*\r?\n(.*?)\r?\n---\s*(?:\r?\n|$)", re.DOTALL)
MAX_FRONTMATTER_BYTES = 65536


def extract_and_strip_frontmatter(text: str) -> tuple[str, dict[str, str]]:
    """Extract YAML frontmatter metadata and return stripped Markdown body.

    Args:
        text: Raw Markdown document string.

    Returns:
        A tuple of (cleaned_markdown_text, metadata_dict). If no valid YAML mapping
        frontmatter is found, returns the original (text, {}).
    """
    match = FRONTMATTER_PATTERN.match(text)
    if not match:
        return text, {}

    yaml_block = match.group(1)
    if len(yaml_block.encode("utf-8")) > MAX_FRONTMATTER_BYTES:
        return text, {}

    try:
        parsed = yaml.load(yaml_block, Loader=yaml.BaseLoader)
        if not isinstance(parsed, dict):
            return text, {}
    except Exception:  # noqa: BLE001
        logger.warning("Failed to parse YAML frontmatter; returning raw markdown", exc_info=True)
        return text, {}

    metadata: dict[str, str] = {}
    for k, v in parsed.items():
        if v is None:
            continue
        if isinstance(v, str):
            val = v.strip()
            if not val or val.lower() == "null":
                continue
            metadata[str(k).strip()] = val
        elif isinstance(v, (int, float, bool)):
            metadata[str(k).strip()] = str(v)

    cleaned_text = text[match.end() :]
    return cleaned_text, metadata
