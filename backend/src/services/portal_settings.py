"""Portal configuration of one workspace (P3-T11 S6, S7, S8): read and write the files the agent already reads.

Where each setting lives. The agent reads these files on every message, so a change applies to the next reply
without a redeploy:

- widget.json     public, shown to customers: brand_name, assistant_name, greeting, hotline, zalo,
                  public_key, allowed_domains (checked by /chat/widget-config on every widget load)
- brand_voice.md  brand voice (UC-02 / UC-03 prompts, UC-08 reviewer)
- agent.yaml      staff_hours, kb_relevance_threshold, profile_retention_days, review_triggers
                  (core/config.py WorkspaceAgentFile)

policy.yaml (request rules, money approval thresholds) is read by the agent but no longer edited on the portal.

agent.yaml is edited line by line so the owner's comments stay; every write is validated with the same schema
the backend uses at startup, then written atomically (temp file + replace).

STRICT CONSTRAINT: No regular expressions are used in this module.
"""

from __future__ import annotations

import json
import logging
import os
import secrets
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml
from pydantic import ValidationError

from business_api.contract import ENDPOINTS, BusinessMeta, Capability, Endpoint
from core.config import (
    AGENT_FILE,
    BRAND_VOICE_FILE,
    DEFAULT_BRAND_VOICE,
    META_FILE_NAME,
    WIDGET_FILE,
    WorkspaceAgentFile,
    load_agent_config,
    seal_secret,
    workspace_file,
)
from core.exceptions import BadRequestError, NotFoundError
from core.url_validation import UnsafeUrlError, validate_outbound_url
from schemas.portal_config import (
    AssistantConfig,
    AssistantConfigView,
    BusinessApiCapabilitiesView,
    BusinessApiCheckResult,
    BusinessApiExtraFieldView,
    BusinessApiUpdate,
    BusinessApiView,
    BusinessConfig,
    BusinessConfigView,
    ConnectionCheck,
    GenericToolStatus,
    WidgetConfigUpdate,
    WidgetConfigView,
    has_ai_notice,
    ordered_triggers,
)
from services.widget_security import invalidate_widget_security_cache
from tools.api_client import BusinessApiClient
from tools.langchain_tools import UC03_TOOLS
from tools.schemas import build_arg_models
from tools.workspace import invalidate_workspace, resolve_workspace_url

logger = logging.getLogger(__name__)

_write_lock = threading.Lock()
PUBLIC_KEY_PREFIX = "pk_live_"
PUBLIC_KEY_RANDOM_BYTES = 6


# ---------------------------------------------------------------------------------------------- file helpers
def _path(workspace_id: str, name: str) -> Path:
    path = workspace_file(workspace_id, name)
    if not path.parent.is_dir():
        raise NotFoundError(detail=f"Workspace '{workspace_id}' chưa có thư mục cấu hình.")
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
        logger.warning("Corrupt %s for workspace_id=%s: %s", WIDGET_FILE, workspace_id, exc)
        raise BadRequestError(detail=f"{WIDGET_FILE} của workspace bị hỏng: {exc}") from exc
    return data if isinstance(data, dict) else {"workspace_id": workspace_id}


def write_widget_file(workspace_id: str, data: dict[str, Any]) -> None:
    data["workspace_id"] = workspace_id
    _write_atomic(
        _path(workspace_id, WIDGET_FILE),
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
    )
    invalidate_widget_security_cache(workspace_id)
    logger.info("Updated %s for workspace_id=%s", WIDGET_FILE, workspace_id)


def new_public_key(workspace_id: str) -> str:
    """Public (not secret) key the embed script sends; rotating it breaks old embeds on purpose."""
    return f"{PUBLIC_KEY_PREFIX}{workspace_id.replace('-', '_')}_{secrets.token_hex(PUBLIC_KEY_RANDOM_BYTES)}"


def yaml_scalar_line(key: str, value: Any) -> str:
    if isinstance(value, list):  # one line ("key: [a, b]"), so the file stays editable line by line
        return f"{key}: {yaml.safe_dump(value, allow_unicode=True, default_flow_style=True).strip()}"
    return yaml.safe_dump({key: value}, allow_unicode=True, default_flow_style=False).strip()


def _value_end(lines: list[str], start: int) -> int:
    """Index after the value of the key on line `start`: a block list or mapping continues on indented / "- " lines."""
    end = start + 1
    while end < len(lines) and (lines[end].startswith((" ", "\t", "-")) and lines[end].strip()):
        end += 1
    return end


def set_yaml_keys(text: str, updates: dict[str, Any]) -> str:
    """Set top-level scalar keys in a YAML text, keeping comments and the order of other lines.

    value None comments the key out (the backend then falls back to .env / BizCare default).
    A key written as a comment ("# key: 30") is reused instead of appending a duplicate.
    """
    lines = text.splitlines()
    for key, value in updates.items():
        prefix = f"{key}:"
        active = next((i for i, line in enumerate(lines) if line.startswith(prefix)), None)
        commented = next(
            (i for i, line in enumerate(lines) if line.startswith("#") and line.lstrip("#").strip().startswith(prefix)),
            None,
        )
        if value is None:
            if active is not None:
                end = _value_end(lines, active)
                lines[active:end] = ["# " + line for line in lines[active:end]]
            continue
        new_line = yaml_scalar_line(key, value)
        if active is not None:
            lines[active : _value_end(lines, active)] = [new_line]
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
    voice = voice_path.read_text(encoding="utf-8").strip() if voice_path.is_file() else ""
    agent_file = read_agent_file(workspace_id)
    brand = str(widget.get("brand_name") or _api_profile(workspace_id).get("name") or workspace_id)
    greeting = str(widget.get("greeting") or f"Dạ, {brand} xin chào anh/chị ạ! Em là trợ lý AI của {brand}.")
    hours = agent_file.get("staff_hours")
    raw_theme = str(widget.get("widget_theme") or "").strip().lower()
    widget_theme = "dark" if raw_theme == "dark" else "light"
    return AssistantConfigView(
        assistant_name=str(widget.get("assistant_name") or f"Trợ lý {brand}"),
        greeting=greeting,
        brand_voice=voice or DEFAULT_BRAND_VOICE,
        staff_hours=str(hours) if hours else None,
        widget_theme=widget_theme,
        greeting_has_ai_notice=has_ai_notice(greeting),
    )


def save_assistant_config(workspace_id: str, cfg: AssistantConfig) -> AssistantConfigView:
    update_agent_file(workspace_id, {"staff_hours": cfg.staff_hours})
    widget = read_widget_file(workspace_id)
    widget["assistant_name"] = cfg.assistant_name
    widget["greeting"] = cfg.greeting
    widget["widget_theme"] = cfg.widget_theme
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


def get_business_config(workspace_id: str) -> BusinessConfigView:
    widget = read_widget_file(workspace_id)
    cfg = load_agent_config(workspace_id)
    api_profile = _api_profile(workspace_id)
    return BusinessConfigView(
        brand_name=str(widget.get("brand_name") or api_profile.get("name") or workspace_id),
        hotline=widget.get("hotline") or None,
        zalo=widget.get("zalo") or None,
        kb_relevance_threshold=cfg.kb_relevance_threshold,
        profile_retention_days=cfg.profile_retention_days,
        review_triggers=ordered_triggers(cfg.review_triggers),
        api_profile=api_profile,
    )


def save_business_config(workspace_id: str, cfg: BusinessConfig) -> BusinessConfigView:
    updates: dict[str, Any] = {
        "kb_relevance_threshold": cfg.kb_relevance_threshold,
        "profile_retention_days": cfg.profile_retention_days,
    }
    if cfg.review_triggers is not None:
        updates["review_triggers"] = [t.value for t in cfg.review_triggers]
    update_agent_file(workspace_id, updates)
    widget = read_widget_file(workspace_id)
    widget["brand_name"] = cfg.brand_name
    widget["hotline"] = cfg.hotline or ""
    widget["zalo"] = cfg.zalo or ""
    write_widget_file(workspace_id, widget)
    return get_business_config(workspace_id)


# ---------------------------------------------------------------------------------------------- S7 business API
def _capabilities_view(meta: BusinessMeta) -> BusinessApiCapabilitiesView:
    """What /meta enables: the same build_arg_models() that decides which UC-03 tools the agent gets."""
    extra_fields: list[BusinessApiExtraFieldView] = []
    if meta.booking is not None:
        extra_fields = [
            BusinessApiExtraFieldView(
                name=f.name,
                label=f.label,
                type=str(getattr(f.type, "value", f.type)),
                required=f.required,
                choices=f.choices,
                description=f.description,
            )
            for f in meta.booking.extra_fields
        ]
    return BusinessApiCapabilitiesView(
        has_order=meta.order is not None,
        has_booking=meta.booking is not None,
        has_stock=meta.stock is not None,
        has_product=meta.product is not None,
        request_types=[str(t.value) for t in meta.request_types],
        enabled_tools=[str(ep.value) for ep in build_arg_models(meta).keys()],
        booking_extra_fields=extra_fields,
    )


# Portal names of the generic tools. A tool missing here still shows, under its contract summary.
TOOL_LABELS: dict[Endpoint, str] = {
    Endpoint.GET_ORDER: "Tra cứu đơn",
    Endpoint.CREATE_ORDER: "Đặt đơn hàng",
    Endpoint.GET_BOOKING: "Tra cứu lịch hẹn",
    Endpoint.LIST_AVAILABLE_SLOTS: "Xem khung giờ trống",
    Endpoint.LIST_PRODUCTS: "Danh mục & giá sản phẩm",
    Endpoint.CHECK_STOCK: "Kiểm tra tồn kho",
    Endpoint.CREATE_BOOKING: "Đặt lịch",
    Endpoint.RESCHEDULE_BOOKING: "Dời lịch",
    Endpoint.CANCEL_BOOKING: "Huỷ lịch",
}
CAPABILITY_LABELS: dict[Capability, str] = {
    Capability.ORDER: "đơn hàng",
    Capability.BOOKING: "lịch hẹn",
    Capability.STOCK: "tồn kho",
    Capability.PRODUCT: "danh mục sản phẩm",
    Capability.REQUEST: "yêu cầu hoàn tiền / đổi trả",
}
TOOL_OFF_REASONS = {
    "not_connected": "Chưa kết nối Business API",
    "not_synced": "Đã lưu địa chỉ nhưng chưa đồng bộ /meta",
    "not_declared": "/meta chưa khai báo nhóm {capability} ({label})",
}


def _generic_tools(meta: BusinessMeta | None, *, connected: bool) -> list[GenericToolStatus]:
    """Every standard UC-03 tool of Contract v1.0 and whether this workspace has it on.

    The list (UC03_TOOLS), its details (ENDPOINTS) and the on / off state (build_arg_models) come from the same
    sources the agent uses, so a tool added to the contract shows up here without touching the portal.
    """
    enabled = set(build_arg_models(meta)) if meta is not None else set()
    if meta is not None:
        off_reason = "not_declared"
    else:
        off_reason = "not_synced" if connected else "not_connected"
    tools: list[GenericToolStatus] = []
    for endpoint in UC03_TOOLS:
        spec = ENDPOINTS[endpoint]
        on = endpoint in enabled
        reason_text = TOOL_OFF_REASONS[off_reason].format(
            capability=spec.capability.value, label=CAPABILITY_LABELS.get(spec.capability, spec.capability.value)
        )
        tools.append(
            GenericToolStatus(
                name=endpoint.value,
                label=TOOL_LABELS.get(endpoint, spec.summary),
                endpoint=f"POST /{endpoint.value}",
                capability=spec.capability.value,
                description=spec.summary,
                write=spec.write,
                enabled=on,
                reason=None if on else off_reason,
                reason_text=None if on else reason_text,
            )
        )
    return tools


def _business_api_client(url: str, *, timeout: float, token: str | None) -> BusinessApiClient:
    """One-shot client for the portal "check & sync" action (no retries: the owner is waiting)."""
    return BusinessApiClient(url, timeout=timeout, max_retries=0, token=token)


def _saved_meta(workspace_id: str) -> BusinessMeta | None:
    """meta.json of the workspace as a validated /meta, or None when absent/invalid."""
    try:
        path = _path(workspace_id, META_FILE_NAME)
    except NotFoundError:
        return None
    if not path.is_file():
        return None
    try:
        return BusinessMeta.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def get_business_api_config(workspace_id: str) -> BusinessApiView:
    agent_file = read_agent_file(workspace_id)
    url = agent_file.get("business_api_url") or resolve_workspace_url(workspace_id)
    token_saved = bool(agent_file.get("business_api_token"))
    meta = _saved_meta(workspace_id)
    return BusinessApiView(
        connected=bool(url),
        business_api_url=str(url) if url else None,
        token_saved=token_saved,
        meta_synced=meta is not None,
        api_profile=_api_profile(workspace_id) if meta is not None else {},
        capabilities=_capabilities_view(meta) if meta is not None else None,
        generic_tools=_generic_tools(meta, connected=bool(url)),
    )


def save_business_api_config(workspace_id: str, payload: BusinessApiUpdate) -> BusinessApiView:
    """Write the address / key into agent.yaml, seal the key, and drop the cached Workspace so the next turn uses it."""
    updates: dict[str, Any] = {"business_api_url": payload.business_api_url}
    if payload.business_api_url is None:
        # Disconnected: the key is useless without an address, and the saved /meta no longer describes it.
        updates["business_api_token"] = None
        _path(workspace_id, META_FILE_NAME).unlink(missing_ok=True)
    elif payload.clear_token:
        updates["business_api_token"] = None
    elif payload.business_api_token:
        updates["business_api_token"] = seal_secret(payload.business_api_token)
    update_agent_file(workspace_id, updates)
    invalidate_workspace(workspace_id)
    return get_business_api_config(workspace_id)


def _safe_unreachable_detail(error_code: str | None, status_code: int | None) -> str:
    """Map failed /meta check results to safe messages without reflecting raw remote error bodies."""
    if error_code == "API_URL_BLOCKED":
        return "Địa chỉ Business API không được phép truy cập"
    if error_code == "API_TIMEOUT":
        return "Hệ thống của doanh nghiệp phản hồi quá lâu"
    if error_code == "API_UNREACHABLE":
        return "Không kết nối được hệ thống của doanh nghiệp"
    if status_code is not None:
        return f"Hệ thống của doanh nghiệp trả về mã lỗi HTTP {status_code}"
    return "Không gọi được /meta"


def _safe_url_for_log(raw_url: str) -> str:
    """Return scheme://host[:port]/path with credentials, query string, and fragment stripped (no regex)."""
    parts = urlsplit(raw_url.strip())
    if not parts.scheme or not parts.hostname:
        return "<invalid-url>"
    try:
        port_segment = f":{parts.port}" if parts.port is not None else ""
    except ValueError:
        return "<invalid-url>"
    return f"{parts.scheme}://{parts.hostname}{port_segment}{parts.path or ''}"


def check_and_sync_business_api(workspace_id: str) -> BusinessApiCheckResult:
    """Call the business's GET /meta; on full success save it as meta.json so the agent works from it offline."""
    checked_at = datetime.now(UTC).isoformat()
    url = resolve_workspace_url(workspace_id)
    meta = _saved_meta(workspace_id)
    if not url:
        logger.info(
            "Business API check skipped: url not configured (workspace_id=%s)",
            workspace_id,
            extra={
                "workspace_id": workspace_id,
                "event": "business_api_check",
                "outcome": "url_not_configured",
            },
        )
        return BusinessApiCheckResult(
            ok=False,
            checked_at=checked_at,
            checks=[
                ConnectionCheck(
                    key="url_configured",
                    label="Đã cấu hình địa chỉ Business API",
                    ok=False,
                    detail="Chưa có địa chỉ Business API",
                ),
                ConnectionCheck(
                    key="reachable",
                    label="Gọi được /meta",
                    ok=False,
                    detail="Chưa có địa chỉ nên chưa gọi được",
                ),
                ConnectionCheck(
                    key="contract_valid",
                    label="/meta đúng chuẩn hợp đồng v1",
                    ok=False,
                    detail="Chưa kiểm tra được",
                ),
            ],
            capabilities=_capabilities_view(meta) if meta is not None else None,
            api_profile=_api_profile(workspace_id) if meta is not None else {},
            generic_tools=_generic_tools(meta, connected=False),
        )

    try:
        validated_url = validate_outbound_url(url, resolve_dns=False)
    except UnsafeUrlError as exc:
        safe_target = _safe_url_for_log(url)
        logger.warning(
            "Business API check blocked by SSRF guard (workspace_id=%s, target=%s, reason=%s)",
            workspace_id,
            safe_target,
            type(exc).__name__,
            extra={
                "workspace_id": workspace_id,
                "event": "business_api_check",
                "outcome": "ssrf_blocked",
                "target": safe_target,
            },
        )
        return BusinessApiCheckResult(
            ok=False,
            checked_at=checked_at,
            checks=[
                ConnectionCheck(
                    key="url_configured",
                    label="Đã cấu hình địa chỉ Business API",
                    ok=False,
                    detail="Địa chỉ Business API không được phép truy cập",
                ),
                ConnectionCheck(
                    key="reachable",
                    label="Gọi được /meta",
                    ok=False,
                    detail="Địa chỉ Business API không được phép truy cập",
                ),
                ConnectionCheck(
                    key="contract_valid",
                    label="/meta đúng chuẩn hợp đồng v1",
                    ok=False,
                    detail="Chưa gọi được /meta nên chưa kiểm tra",
                ),
            ],
            capabilities=_capabilities_view(meta) if meta is not None else None,
            api_profile=_api_profile(workspace_id) if meta is not None else {},
            generic_tools=_generic_tools(meta, connected=True),
        )

    # Never log or return the key: only the base address (without any query string) is reported.
    base = (validated_url or url).split("?", 1)[0]
    safe_target = _safe_url_for_log(base)
    cfg = load_agent_config(workspace_id)
    client = _business_api_client(validated_url or url, timeout=cfg.tool_timeout_seconds, token=cfg.business_api_token)
    try:
        resp = client.get(f"/{Endpoint.META}")
    finally:
        client.close()

    url_check = ConnectionCheck(
        key="url_configured",
        label="Đã cấu hình địa chỉ Business API",
        ok=True,
        detail=base,
    )
    reachable = resp.ok and isinstance(resp.data, dict)
    reachable_check = ConnectionCheck(
        key="reachable",
        label="Gọi được /meta",
        ok=reachable,
        detail=base if reachable else _safe_unreachable_detail(resp.error_code, resp.status_code),
    )

    checked_meta: BusinessMeta | None = None
    contract_detail = ""
    if not reachable:
        logger.warning(
            "Business API /meta unreachable (workspace_id=%s, target=%s, status_code=%s, error_code=%s)",
            workspace_id,
            safe_target,
            resp.status_code,
            resp.error_code,
            extra={
                "workspace_id": workspace_id,
                "event": "business_api_check",
                "outcome": "unreachable",
                "target": safe_target,
                "status_code": resp.status_code,
                "error_code": resp.error_code,
            },
        )
        contract_detail = "Chưa gọi được /meta nên chưa kiểm tra"
    else:
        try:
            candidate = BusinessMeta.model_validate(resp.data)
        except ValidationError as exc:
            logger.warning(
                "Business API /meta schema validation failed (workspace_id=%s, target=%s, error_count=%d)",
                workspace_id,
                safe_target,
                exc.error_count(),
                extra={
                    "workspace_id": workspace_id,
                    "event": "business_api_check",
                    "outcome": "validation_error",
                    "target": safe_target,
                    "error_count": exc.error_count(),
                },
            )
            contract_detail = f"/meta sai chuẩn: {str(exc).splitlines()[0]}"
        else:
            if candidate.workspace_id != workspace_id:
                # Another tenant's API: never overwrite this workspace's meta.json with it.
                logger.warning(
                    "Business API /meta cross-tenant workspace mismatch "
                    "(workspace_id=%s, returned_workspace_id=%s, target=%s)",
                    workspace_id,
                    candidate.workspace_id,
                    safe_target,
                    extra={
                        "workspace_id": workspace_id,
                        "event": "business_api_check",
                        "outcome": "workspace_mismatch",
                        "returned_workspace_id": candidate.workspace_id,
                        "target": safe_target,
                    },
                )
                contract_detail = f"/meta trả về workspace '{candidate.workspace_id}' không khớp '{workspace_id}'"
            else:
                checked_meta = candidate
    contract_ok = checked_meta is not None
    contract_check = ConnectionCheck(
        key="contract_valid",
        label="/meta đúng chuẩn hợp đồng v1",
        ok=contract_ok,
        detail="" if contract_ok else contract_detail,
    )
    checks = [url_check, reachable_check, contract_check]

    if contract_ok and checked_meta is not None:
        _write_atomic(
            _path(workspace_id, META_FILE_NAME),
            json.dumps(checked_meta.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n",
        )
        invalidate_workspace(workspace_id)
        meta = checked_meta
        enabled_capabilities = [
            name
            for name, active in (
                ("order", checked_meta.order is not None),
                ("booking", checked_meta.booking is not None),
                ("stock", checked_meta.stock is not None),
                ("product", checked_meta.product is not None),
                ("request", bool(checked_meta.request_types)),
            )
            if active
        ]
        logger.info(
            "Business API /meta synced successfully (workspace_id=%s, target=%s, capabilities=%d)",
            workspace_id,
            safe_target,
            len(enabled_capabilities),
            extra={
                "workspace_id": workspace_id,
                "event": "business_api_check",
                "outcome": "synced",
                "target": safe_target,
                "capability_count": len(enabled_capabilities),
            },
        )

    return BusinessApiCheckResult(
        ok=all(c.ok for c in checks),
        checked_at=checked_at,
        checks=checks,
        capabilities=_capabilities_view(meta) if meta is not None else None,
        api_profile=_api_profile(workspace_id) if meta is not None else {},
        generic_tools=_generic_tools(meta, connected=True),
    )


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


def save_widget_config(workspace_id: str, update: WidgetConfigUpdate) -> WidgetConfigView:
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
    for key in ("brand_name", "assistant_name", "greeting", "hotline", "zalo", "widget_theme"):
        value = str(widget.get(key) or "").strip()
        if value:
            out[key] = value
    return out
