"""Deterministic thread_id generation and multi-tenant isolation validation."""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


def build_thread_id(workspace_id: str, conversation_id: str) -> str:
    """Build a deterministic, tenant-isolated thread_id for LangGraph checkpointers.

    Format: "{workspace_id}:{conversation_id}"
    """
    if not workspace_id or not workspace_id.strip():
        raise ValueError("workspace_id cannot be empty")
    if not conversation_id or not conversation_id.strip():
        raise ValueError("conversation_id cannot be empty")

    ws = workspace_id.strip()
    conv = conversation_id.strip()

    if ":" in ws:
        raise ValueError("workspace_id cannot contain colon ':' character")

    return f"{ws}:{conv}"


def build_write_gate_thread_id(workspace_id: str, conversation_id: str) -> str:
    """Thread of the write confirmation graph (tools/confirmation.py), one per conversation.

    Kept apart from the conversation memory thread because ConversationMemoryManager.save_state
    writes hand-made checkpoints there, which would erase a paused graph. A workspace_id cannot
    contain "/", so no client-supplied session_id can make a memory thread collide with this one.
    """
    return f"write-gate/{build_thread_id(workspace_id, conversation_id)}"


def parse_thread_id(thread_id: str) -> tuple[str, str]:
    """Parse a thread_id back into its constituent (workspace_id, conversation_id)."""
    if not thread_id or not isinstance(thread_id, str):
        raise ValueError("thread_id must be a non-empty string")

    parts = thread_id.split(":", 1)
    if len(parts) != 2 or not parts[0] or not parts[1]:
        raise ValueError(f"Invalid thread_id format: '{thread_id}'. Expected format 'workspace_id:conversation_id'")

    return parts[0], parts[1]


def assert_tenant_access(thread_id: str, requester_workspace_id: str) -> None:
    """Enforce strict multi-tenant boundary.

    Raises PermissionError if a requester attempts to access a thread belonging to another workspace.
    """
    if not requester_workspace_id or not requester_workspace_id.strip():
        raise PermissionError("Requester workspace_id cannot be empty")

    owner_workspace, _ = parse_thread_id(thread_id)
    if owner_workspace != requester_workspace_id.strip():
        logger.warning(
            "Cross-workspace memory thread access denied: requester=%s owner=%s",
            requester_workspace_id.strip(),
            owner_workspace,
        )
        raise PermissionError(
            f"Access Denied: Cross-workspace state access is strictly forbidden. "
            f"Requester '{requester_workspace_id}' cannot access thread of workspace '{owner_workspace}'."
        )
