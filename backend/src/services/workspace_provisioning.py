"""Workspace configuration directory provisioning service."""

from __future__ import annotations

import asyncio
import json
import secrets
from pathlib import Path

import yaml

from core.config import (
    AGENT_FILE,
    BRAND_VOICE_FILE,
    DEFAULT_BRAND_VOICE,
    DEFAULT_WIDGET_HOST_DOMAIN,
    POLICY_FILE,
    WIDGET_FILE,
    load_agent_config,
    workspace_config_dir,
)


class WorkspaceProvisioner:
    """Provision per-workspace configuration files asynchronously."""

    async def provision(
        self,
        workspace_id: str,
        name: str,
        greeting: str | None = None,
        hotline: str | None = None,
    ) -> Path:
        """Write workspace configuration files off the event loop.

        Creates `agent.yaml`, `policy.yaml`, `brand_voice.md`, and `widget.json`
        when missing under the configured workspace config directory.
        """
        return await asyncio.to_thread(
            self._write_workspace_files,
            workspace_id,
            name,
            greeting,
            hotline,
        )

    def _write_workspace_files(
        self,
        workspace_id: str,
        name: str,
        greeting: str | None,
        hotline: str | None,
    ) -> Path:
        """Create standard workspace configuration files under the configured workspace root."""
        ws_dir = workspace_config_dir() / workspace_id
        ws_dir.mkdir(parents=True, exist_ok=True)

        agent_path = ws_dir / AGENT_FILE
        if not agent_path.exists():
            agent_payload = {
                "kb_relevance_threshold": load_agent_config().kb_relevance_threshold,
            }
            agent_path.write_text(
                yaml.safe_dump(agent_payload, allow_unicode=True, sort_keys=False),
                encoding="utf-8",
            )

        policy_path = ws_dir / POLICY_FILE
        if not policy_path.exists():
            policy_payload: dict[str, str] = {
                "workspace_id": workspace_id,
                "name": name,
            }
            if hotline:
                policy_payload["hotline"] = hotline
            policy_path.write_text(
                yaml.safe_dump(policy_payload, allow_unicode=True, sort_keys=False),
                encoding="utf-8",
            )

        voice_path = ws_dir / BRAND_VOICE_FILE
        if not voice_path.exists():
            voice_path.write_text(
                f"# Giọng thương hiệu — {name}\n\n{DEFAULT_BRAND_VOICE}\n",
                encoding="utf-8",
            )

        widget_path = ws_dir / WIDGET_FILE
        if not widget_path.exists():
            widget_payload = {
                "workspace_id": workspace_id,
                "public_key": f"pk_live_{secrets.token_hex(16)}",
                "brand_name": name,
                "greeting": greeting or f"Dạ, {name} xin chào anh/chị ạ! Em có thể hỗ trợ gì cho mình ạ?",
                "hotline": hotline or "",
                "allowed_domains": [DEFAULT_WIDGET_HOST_DOMAIN],
                "enabled": True,
            }
            widget_path.write_text(
                json.dumps(widget_payload, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )

        return ws_dir
