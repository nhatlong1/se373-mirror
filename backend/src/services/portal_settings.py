"""Portal configuration of one workspace (P3-T11 S6, S7, S8): read and write the files the agent already reads.

Where each setting lives. The agent reads these files on every message, so a change applies to the next reply
without a redeploy:

- widget.json     public, shown to customers: brand_name, assistant_name, greeting, hotline, zalo,
                  public_key, allowed_domains (checked by /chat/widget-config on every widget load)
- brand_voice.md  brand voice (UC-02 / UC-03 prompts, UC-08 reviewer)
- agent.yaml      staff_hours, kb_relevance_threshold, profile_retention_days (core/config.py WorkspaceAgentFile)
- policy.yaml     request_rules.<type>.auto_approve_max_vnd (approval thresholds, read by the reviewer)

agent.yaml is edited line by line so the owner's comments stay; every write is validated with the same schema
the backend uses at startup, then written atomically (temp file + replace).

STRICT CONSTRAINT: No regular expressions are used in this module.
"""

from __future__ import annotations

import json
import os
import secrets
import threading
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from business_api.contract import RequestType
from core.config import (
    AGENT_FILE,
    BRAND_VOICE_FILE,
    DEFAULT_BRAND_VOICE,
    META_FILE_NAME,
    POLICY_FILE,
    WIDGET_FILE,
    WorkspaceAgentFile,
    load_agent_config,
    load_policy,
    workspace_file,
)
from core.exceptions import BadRequestError, NotFoundError
from schemas.portal_config import (
    ApprovalThreshold,
    AssistantConfig,
    AssistantConfigView,
    BusinessConfig,
    BusinessConfigView,
    WidgetConfigUpdate,
    WidgetConfigView,
    has_ai_notice,
)

_write_lock = threading.Lock()
PUBLIC_KEY_PREFIX = "pk_live_"
PUBLIC_KEY_RANDOM_BYTES = 6


# ---------------------------------------------------------------------------------------------- file helpers
def _path(workspace_id: str, name: str) -> Path:
    path = workspace_file(workspace_id, name)
    if not path.parent.is_dir():
        raise NotFoundError(
            detail=f"Workspace '{workspace_id}' chưa có thư mục cấu hình."
        )
    return path


def _write_atomic(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with _write_lock:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)


def read_widget_file(workspace_id: str) -> dict[str, Any]:
    path = _path(workspace_id, WIDGET_FILE)
    if not path.is_file():
        return {"workspace_id": workspace_id}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise BadRequestError(
            detail=f"{WIDGET_FILE} của workspace bị hỏng: {exc}"
        ) from exc
    return data if isinstance(data, dict) else {"workspace_id": workspace_id}


def write_widget_file(workspace_id: str, data: dict[str, Any]) -> None:
    data["workspace_id"] = workspace_id
    _write_atomic(
        _path(workspace_id, WIDGET_FILE),
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
    )


def new_public_key(workspace_id: str) -> str:
    """Public (not secret) key the embed script sends; rotating it breaks old embeds on purpose."""
    return f"{PUBLIC_KEY_PREFIX}{workspace_id.replace('-', '_')}_{secrets.token_hex(PUBLIC_KEY_RANDOM_BYTES)}"


def yaml_scalar_line(key: str, value: Any) -> str:
    return yaml.safe_dump(
        {key: value}, allow_unicode=True, default_flow_style=False
    ).strip()


def set_yaml_keys(text: str, updates: dict[str, Any]) -> str:
    """Set top-level scalar keys in a YAML text, keeping comments and the order of other lines.

    value None comments the key out (the backend then falls back to .env / BizCare default).
    A key written as a comment ("# key: 30") is reused instead of appending a duplicate.
    """
    lines = text.splitlines()
    for key, value in updates.items():
        prefix = f"{key}:"
        active = next(
            (i for i, line in enumerate(lines) if line.startswith(prefix)), None
        )
        commented = next(
            (
                i
                for i, line in enumerate(lines)
                if line.startswith("#") and line.lstrip("#").strip().startswith(prefix)
            ),
            None,
        )
        if value is None:
            if active is not None:
                lines[active] = "# " + lines[active]
            continue
        new_line = yaml_scalar_line(key, value)
        if active is not None:
            lines[active] = new_line
        elif commented is not None:
            lines[commented] = new_line
        else:
            lines.append(new_line)
    return "\n".join(lines) + "\n"


def update_agent_file(workspace_id: str, updates: dict[str, Any]) -> None:
    path = _path(workspace_id, AGENT_FILE)
    old = path.read_text(encoding="utf-8") if path.is_file() else ""
    new = set_yaml_keys(old, updates)
    try:
        WorkspaceAgentFile.model_validate(yaml.safe_load(new) or {})
    except (yaml.YAMLError, ValidationError) as exc:
        raise BadRequestError(detail=f"Cấu hình agent không hợp lệ: {exc}") from exc
    _write_atomic(path, new)


def read_agent_file(workspace_id: str) -> dict[str, Any]:
    path = _path(workspace_id, AGENT_FILE)
    if not path.is_file():
        return {}
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return data if isinstance(data, dict) else {}


# ---------------------------------------------------------------------------------------------- S6 assistant
def get_assistant_config(workspace_id: str) -> AssistantConfigView:
    widget = read_widget_file(workspace_id)
    voice_path = _path(workspace_id, BRAND_VOICE_FILE)
    voice = (
        voice_path.read_text(encoding="utf-8").strip() if voice_path.is_file() else ""
    )
    agent_file = read_agent_file(workspace_id)
    brand = str(
        widget.get("brand_name")
        or _api_profile(workspace_id).get("name")
        or workspace_id
    )
    greeting = str(
        widget.get("greeting")
        or f"Dạ, {brand} xin chào anh/chị ạ! Em là trợ lý AI của {brand}."
    )
    hours = agent_file.get("staff_hours")
    return AssistantConfigView(
        assistant_name=str(widget.get("assistant_name") or f"Trợ lý {brand}"),
        greeting=greeting,
        brand_voice=voice or DEFAULT_BRAND_VOICE,
        staff_hours=str(hours) if hours else None,
        greeting_has_ai_notice=has_ai_notice(greeting),
    )


def save_assistant_config(
    workspace_id: str, cfg: AssistantConfig
) -> AssistantConfigView:
    update_agent_file(workspace_id, {"staff_hours": cfg.staff_hours})
    widget = read_widget_file(workspace_id)
    widget["assistant_name"] = cfg.assistant_name
    widget["greeting"] = cfg.greeting
    write_widget_file(workspace_id, widget)
    _write_atomic(_path(workspace_id, BRAND_VOICE_FILE), cfg.brand_voice.strip() + "\n")
    return get_assistant_config(workspace_id)


# ---------------------------------------------------------------------------------------------- S7 business
def _api_profile(workspace_id: str) -> dict[str, Any]:
    """Read-only facts from the business's own API description (meta.json saved next to its config)."""
    path = workspace_file(workspace_id, META_FILE_NAME)
    if not path.is_file():
        return {}
    try:
        meta = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return {}
    return {
        "name": meta.get("name"),
        "industry": meta.get("industry"),
        "timezone": meta.get("timezone"),
        "locations": [
            {
                "id": loc.get("id"),
                "name": loc.get("name"),
                "address": loc.get("address"),
            }
            for loc in meta.get("locations") or []
            if isinstance(loc, dict)
        ],
    }


def _approval_thresholds(policy: dict[str, Any]) -> list[ApprovalThreshold]:
    rules = policy.get("request_rules") or {}
    out: list[ApprovalThreshold] = []
    for request_type in RequestType:
        rule = rules.get(request_type.value)
        if isinstance(rule, dict):
            out.append(
                ApprovalThreshold(
                    request_type=request_type,
                    auto_approve_max_vnd=rule.get("auto_approve_max_vnd"),
                )
            )
    return out


def get_business_config(workspace_id: str) -> BusinessConfigView:
    widget = read_widget_file(workspace_id)
    cfg = load_agent_config(workspace_id)
    api_profile = _api_profile(workspace_id)
    return BusinessConfigView(
        brand_name=str(
            widget.get("brand_name") or api_profile.get("name") or workspace_id
        ),
        hotline=widget.get("hotline") or None,
        zalo=widget.get("zalo") or None,
        kb_relevance_threshold=cfg.kb_relevance_threshold,
        profile_retention_days=cfg.profile_retention_days,
        approval_thresholds=_approval_thresholds(load_policy(workspace_id)),
        api_profile=api_profile,
    )


def save_business_config(workspace_id: str, cfg: BusinessConfig) -> BusinessConfigView:
    update_agent_file(
        workspace_id,
        {
            "kb_relevance_threshold": cfg.kb_relevance_threshold,
            "profile_retention_days": cfg.profile_retention_days,
        },
    )
    widget = read_widget_file(workspace_id)
    widget["brand_name"] = cfg.brand_name
    widget["hotline"] = cfg.hotline or ""
    widget["zalo"] = cfg.zalo or ""
    write_widget_file(workspace_id, widget)

    if cfg.approval_thresholds:
        policy = load_policy(workspace_id)
        rules = policy.setdefault("request_rules", {})
        for item in cfg.approval_thresholds:
            rule = rules.setdefault(item.request_type.value, {})
            rule["auto_approve_max_vnd"] = item.auto_approve_max_vnd
            rule.setdefault("agent_may_promise", False)
        _write_atomic(
            _path(workspace_id, POLICY_FILE),
            yaml.safe_dump(policy, allow_unicode=True, sort_keys=False),
        )
    return get_business_config(workspace_id)


# ---------------------------------------------------------------------------------------------- S8 widget
def ensure_public_key(workspace_id: str) -> dict[str, Any]:
    """widget.json with a public key (workspaces created before P3-T11 had none, which broke the widget)."""
    widget = read_widget_file(workspace_id)
    if not str(widget.get("public_key") or "").strip():
        widget["public_key"] = new_public_key(workspace_id)
        widget.setdefault("allowed_domains", [])
        write_widget_file(workspace_id, widget)
    return widget


def get_widget_config(workspace_id: str) -> WidgetConfigView:
    widget = ensure_public_key(workspace_id)
    return WidgetConfigView(
        workspace_id=workspace_id,
        public_key=str(widget["public_key"]),
        allowed_domains=[str(d) for d in widget.get("allowed_domains") or []],
    )


def save_widget_config(
    workspace_id: str, update: WidgetConfigUpdate
) -> WidgetConfigView:
    widget = ensure_public_key(workspace_id)
    widget["allowed_domains"] = update.allowed_domains
    write_widget_file(workspace_id, widget)
    return get_widget_config(workspace_id)


def rotate_public_key(workspace_id: str) -> WidgetConfigView:
    widget = ensure_public_key(workspace_id)
    widget["public_key"] = new_public_key(workspace_id)
    write_widget_file(workspace_id, widget)
    return get_widget_config(workspace_id)


def public_profile(workspace_id: str) -> dict[str, str]:
    """What the widget may show (no secret): name, assistant name, greeting with AI notice, contacts."""
    widget = read_widget_file(workspace_id)
    out: dict[str, str] = {}
    for key in ("brand_name", "assistant_name", "greeting", "hotline", "zalo"):
        value = str(widget.get(key) or "").strip()
        if value:
            out[key] = value
    return out
