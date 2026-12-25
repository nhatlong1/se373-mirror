"""Read-only permission manifest and enforcement guards for the UC-08 Reviewer Agent.

Requirement (BizCare §3.8.a, §3.8.b bullet 1; de_tai_03 UC-08; Rubric K6):
- Reviewer can ONLY read: `draft`, `rag_chunks`, `tool_outputs`, `policy.yaml`, `brand_voice.md`.
- Reviewer has NO write tools and NO send tools, enforced by permission configuration and verified by tests.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

ALLOWED_READ_SOURCES: tuple[str, ...] = (
    "draft",
    "rag_chunks",
    "tool_outputs",
    "policy.yaml",
    "brand_voice.md",
)

FORBIDDEN_CAPABILITIES: frozenset[str] = frozenset(
    {
        "write",
        "send",
        "mutate",
        "delete",
        "execute_command",
        "external_post",
    }
)

FORBIDDEN_WRITE_OR_SEND_TOOLS: frozenset[str] = frozenset(
    {
        "create_booking",
        "reschedule_booking",
        "cancel_booking",
        "create_ticket",
        "update_ticket",
        "send_message",
        "send_reply",
        "deliver_reply",
        "post_webhook",
        "delete_profile",
        "save_profile",
    }
)


@dataclass(frozen=True)
class ReviewerPermissionManifest:
    """Immutable permission configuration for the UC-08 Reviewer Agent."""

    role: str = "uc08_reply_reviewer"
    mode: str = "read_only"
    allowed_read_sources: tuple[str, ...] = ALLOWED_READ_SOURCES
    allow_write_tools: bool = False
    allow_send_tools: bool = False
    allow_any_tools: bool = False
    bound_tools: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "role": self.role,
            "mode": self.mode,
            "allowed_read_sources": list(self.allowed_read_sources),
            "allow_write_tools": self.allow_write_tools,
            "allow_send_tools": self.allow_send_tools,
            "allow_any_tools": self.allow_any_tools,
            "bound_tools": list(self.bound_tools),
        }


REVIEWER_PERMISSIONS = ReviewerPermissionManifest()


def _tool_name(tool: Any) -> str:
    if isinstance(tool, str):
        return tool
    if isinstance(tool, dict):
        return str(tool.get("name") or tool.get("function", {}).get("name") or repr(tool))
    return str(getattr(tool, "name", None) or getattr(tool, "__name__", None) or repr(tool))


def assert_readonly_permissions(
    tools: Sequence[Any] | None = None,
    manifest: ReviewerPermissionManifest = REVIEWER_PERMISSIONS,
) -> None:
    """Enforce at runtime that the Reviewer Agent has strictly read-only permissions and zero write/send tools.

    Raises `PermissionError` if the manifest enables write/send capabilities or if any tool is attached.
    """
    if manifest.mode != "read_only":
        logger.warning(
            "Reviewer read-only permission violation: invalid mode=%r (role=%s)",
            manifest.mode,
            manifest.role,
        )
        raise PermissionError(f"Reviewer Agent bắt buộc ở chế độ 'read_only', nhận được mode={manifest.mode!r}.")
    if manifest.allow_write_tools or manifest.allow_send_tools or manifest.allow_any_tools:
        logger.warning(
            "Reviewer read-only permission violation: tool flags enabled (role=%s, write=%s, send=%s, any=%s)",
            manifest.role,
            manifest.allow_write_tools,
            manifest.allow_send_tools,
            manifest.allow_any_tools,
        )
        raise PermissionError(
            "Cấu hình quyền của Reviewer Agent vi phạm nguyên tắc chỉ đọc (allow_write/send_tools=True)."
        )
    if manifest.bound_tools:
        logger.warning(
            "Reviewer read-only permission violation: manifest has bound tools (role=%s, tools=%s)",
            manifest.role,
            list(manifest.bound_tools),
        )
        raise PermissionError(
            f"Reviewer Agent không được phép gắn bất kỳ tool nào trong manifest: {manifest.bound_tools!r}."
        )
    if tools:
        names = [_tool_name(t) for t in tools]
        write_or_send = [n for n in names if n in FORBIDDEN_WRITE_OR_SEND_TOOLS]
        if write_or_send:
            logger.warning(
                "Reviewer blocked forbidden write/send tool binding (role=%s, blocked_tools=%s)",
                manifest.role,
                write_or_send,
            )
            raise PermissionError(f"Reviewer Agent bị chặn gắn tool ghi/gửi trái phép: {write_or_send}.")
        logger.warning(
            "Reviewer blocked tool binding in read-only mode (role=%s, tools=%s)",
            manifest.role,
            names,
        )
        raise PermissionError(f"Reviewer Agent chỉ có quyền đọc dữ liệu ngữ cảnh, không được gắn tool: {names}.")


def verify_reviewer_permission_config(reviewer: Any) -> dict[str, Any]:
    """Inspect a ReviewerAgent instance and return a machine-verifiable proof of read-only permissions."""
    manifest: ReviewerPermissionManifest = getattr(reviewer, "permissions", REVIEWER_PERMISSIONS)
    bound_tools = getattr(reviewer, "tools", ())
    assert_readonly_permissions(bound_tools, manifest)

    # Probe that attempting to bind a write tool or send tool raises PermissionError
    write_blocked = False
    send_blocked = False
    try:
        reviewer.bind_tools(["create_booking", "create_ticket"])
    except PermissionError:
        write_blocked = True

    try:
        reviewer.bind_tools(["send_message"])
    except PermissionError:
        send_blocked = True

    return {
        "valid_readonly": write_blocked and send_blocked and manifest.mode == "read_only",
        "role": manifest.role,
        "mode": manifest.mode,
        "allowed_read_sources": list(manifest.allowed_read_sources),
        "bound_tools_count": len(bound_tools),
        "write_tools_blocked": write_blocked,
        "send_tools_blocked": send_blocked,
    }
