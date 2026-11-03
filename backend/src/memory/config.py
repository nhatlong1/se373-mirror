"""Configuration and directory resolution for LangGraph conversation checkpoints."""

from __future__ import annotations

import os
import re
from pathlib import Path

# Base directory for storing SQLite checkpoints per workspace
DEFAULT_CHECKPOINT_DIR = "data/checkpoints"

WORKSPACE_ID_PATTERN = re.compile(r"^[a-z0-9-]+$")


def get_checkpoint_base_dir() -> Path:
    """Return the base directory for storing checkpoints."""
    env_dir = os.getenv("CHECKPOINT_DIR")
    if env_dir:
        return Path(env_dir).resolve()
    return Path(DEFAULT_CHECKPOINT_DIR).resolve()


def get_checkpoint_dir(workspace_id: str, base_dir: Path | str | None = None) -> Path:
    """Return the workspace-specific directory for checkpoints, creating it if needed."""
    if not workspace_id or not workspace_id.strip():
        raise ValueError("workspace_id cannot be empty")
    clean_workspace_id = workspace_id.strip()
    if not WORKSPACE_ID_PATTERN.match(clean_workspace_id):
        raise ValueError(
            f"Invalid workspace_id: '{clean_workspace_id}'. Must match ^[a-z0-9-]+$"
        )
    root = Path(base_dir).resolve() if base_dir else get_checkpoint_base_dir()
    ws_dir = (root / clean_workspace_id).resolve()
    if not ws_dir.is_relative_to(root):
        raise ValueError(
            f"Path traversal detected for workspace_id: '{clean_workspace_id}'"
        )
    ws_dir.mkdir(parents=True, exist_ok=True)
    return ws_dir


def get_checkpoint_db_path(
    workspace_id: str, base_dir: Path | str | None = None
) -> Path:
    """Return the path to the workspace's checkpoints.db file."""
    return get_checkpoint_dir(workspace_id, base_dir) / "checkpoints.db"
