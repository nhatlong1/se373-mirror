"""Test helper for minting real signed widget session headers without bypassing auth."""

from __future__ import annotations

from api.deps import HEADER_WIDGET_SESSION_TOKEN
from services.widget_security import (
    get_workspace_security_config,
    issue_widget_session_token,
)


def widget_session_headers(workspace_id: str, session_id: str) -> dict[str, str]:
    """Issue a real signed widget session token header for (workspace_id, session_id)."""
    cfg = get_workspace_security_config(workspace_id)
    assert cfg is not None, f"Workspace {workspace_id!r} has no widget.json config"
    issued = issue_widget_session_token(
        workspace_id=cfg.workspace_id,
        public_key=cfg.public_key,
        session_id=session_id,
    )
    return {HEADER_WIDGET_SESSION_TOKEN: issued.token}
