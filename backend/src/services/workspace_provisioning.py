"""Workspace configuration directory provisioning service."""

from __future__ import annotations

import asyncio
import json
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
            # Imported here: portal_settings imports core/schemas modules that import this one indirectly.
            from schemas.portal_config import has_ai_notice
            from services.portal_settings import new_public_key

            default_greeting = (
                f"Dạ, {name} xin chào anh/chị ạ! Em là trợ lý AI của {name}, em có thể hỗ trợ gì cho mình ạ?"
            )
            widget_payload = {
                "workspace_id": workspace_id,
                # Same format as the portal's "đổi public key" (P3-T11 S8)
                "public_key": new_public_key(workspace_id),
                "brand_name": name,
                "assistant_name": f"Trợ lý {name}",
                # de_tai_03 §1.5: the greeting must say the customer talks to an AI assistant (same rule as portal S6)
                "greeting": greeting if greeting and has_ai_notice(greeting) else default_greeting,
                "hotline": hotline or "",
                "allowed_domains": [DEFAULT_WIDGET_HOST_DOMAIN],
                "enabled": True,
            }
            widget_path.write_text(
                json.dumps(widget_payload, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )

        return ws_dir
