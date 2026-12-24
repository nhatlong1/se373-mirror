"""Workspace = a business's API address + the /meta the business uses to describe itself.

The platform has no business-specific code: it only needs `workspace_url`. The address comes from the portal
(agent.yaml `business_api_url`, written by P3-T11 S7/business API) or, for older setups and eval scripts, from
the WORKSPACE_API_URLS environment variable (see .env.example).
workspace_id always comes from the chat session (sent by the widget, verified by the system), never from LLM parameters.

A workspace that has a config folder but no Business API yet (just signed up on the portal) is still served: its
tools are the offline ones, and /meta is a minimal description read from widget.json, so FAQ / RAG / tickets keep
working while the owner is still connecting their own system.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass

import httpx
from pydantic import ValidationError

from business_api.contract import BusinessMeta, Endpoint
from core.config import (
    WIDGET_FILE,
    ConfigError,
    load_agent_config,
    workspace_config_dir,
    workspace_file,
)
from core.url_validation import UnsafeUrlError, validate_outbound_url
from tools.api_client import BusinessApiClient

# Businesses that have not declared their industry in /meta yet: the platform only knows it is customer support.
DEFAULT_MINIMAL_INDUSTRY = "Dịch vụ khách hàng"
META_FILE = "meta.json"


class WorkspaceUnavailable(Exception):
    """The business's /meta cannot be read: the agent has no business tools for this turn."""


@dataclass(frozen=True)
class Workspace:
    workspace_id: str
    api: BusinessApiClient
    meta: BusinessMeta
    # Identity of the client config this Workspace was built with (base URL + key digest). Archived runs keep
    # working with the old key, so the fingerprint travels with the object instead of being read again.
    api_header_signature: tuple[str | None, str | None] | None = None


_loaded: dict[str, Workspace] = {}
# Fingerprint of the config a cached Workspace was built with: (url, short token hash). A portal change of the
# URL or the key makes the next load_workspace() read /meta again instead of serving the stale client.
_fingerprints: dict[str, tuple[str | None, str | None]] = {}


def _env_workspace_urls() -> dict[str, str]:
    """WORKSPACE_API_URLS="<workspace_id>=<base url>,<workspace_id>=<base url>" (see .env.example)."""
    pairs = (item.split("=", 1) for item in os.getenv("WORKSPACE_API_URLS", "").split(",") if "=" in item)
    return {ws.strip(): url.strip() for ws, url in pairs if ws.strip() and url.strip()}


def workspace_urls() -> dict[str, str]:
    """Every workspace address the platform knows: WORKSPACE_API_URLS, then agent.yaml `business_api_url` wins.

    Reading the workspace folders never raises: a missing or unreadable folder is simply not discovered.
    """
    found = _env_workspace_urls()
    try:
        root = workspace_config_dir()
        if not root.is_dir():
            return found
        for child in root.iterdir():
            if not child.is_dir() or child.name.startswith("."):
                continue
            try:
                url = load_agent_config(child.name).business_api_url
            except ConfigError:
                continue
            if url:
                found[child.name] = url
    except (ConfigError, OSError):
        pass
    return found


def resolve_workspace_url(workspace_id: str) -> str | None:
    """The Business API base address of one workspace: agent.yaml first, then WORKSPACE_API_URLS."""
    try:
        url = load_agent_config(workspace_id).business_api_url
    except ConfigError:
        url = None
    if url:
        return url
    return _env_workspace_urls().get(workspace_id)


def _config_fingerprint(workspace_id: str, url: str | None) -> tuple[str | None, str | None]:
    """What a cached Workspace depends on: its address and a short hash of its (unsealed) API key."""
    try:
        token = load_agent_config(workspace_id).business_api_token
    except ConfigError:
        return (url, None)
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()[:16] if token else None
    return (url, digest)


def invalidate_workspace(workspace_id: str) -> None:
    """Forget the cached Workspace of one workspace (portal saved a new URL / key, or /meta was re-synced)."""
    _loaded.pop(workspace_id, None)
    _fingerprints.pop(workspace_id, None)


def known_workspace_names(exclude: str | None = None) -> dict[str, str]:
    """Display names of every registered workspace except `exclude` (workspace_id -> name).

    Discovery is offline-friendly: configured API addresses, already-loaded workspaces, and the
    workspace config directories. Names come from cached /meta or the local meta.json, so this never
    needs the network. Used to recognise a question about another business (BizCare §3.4.b#6).
    """
    ids = set(workspace_urls()) | set(_loaded)
    try:
        root = workspace_config_dir()
        if root.is_dir():
            ids |= {p.name for p in root.iterdir() if p.is_dir() and not p.name.startswith(".")}
    except Exception:  # noqa: BLE001 - discovery must not break classification
        pass
    names: dict[str, str] = {}
    for ws in sorted(ids):
        if ws == exclude:
            continue
        meta = _loaded[ws].meta if ws in _loaded else _local_meta_or_minimal(ws)
        if meta is not None and meta.name:
            names[ws] = meta.name
    return names


def api_client_for(workspace_id: str, url: str) -> BusinessApiClient:
    """Client with the workspace's limits and (unsealed) API token from the agent config."""
    safe_url = validate_outbound_url(url, resolve_dns=False)
    if not safe_url:
        raise UnsafeUrlError("business_api_url must not be empty")
    cfg = load_agent_config(workspace_id)
    return BusinessApiClient(
        safe_url,
        timeout=cfg.tool_timeout_seconds,
        max_retries=cfg.tool_max_retries,
        token=cfg.business_api_token,
    )


def _offline_client() -> BusinessApiClient:
    """No API address configured: every call fails as 'cannot connect' without touching the network."""

    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no API address configured", request=request)

    return BusinessApiClient(
        "http://offline.invalid",
        max_retries=0,
        http_client=httpx.Client(base_url="http://offline.invalid", transport=httpx.MockTransport(refuse)),
    )


def _local_meta(workspace_id: str) -> BusinessMeta | None:
    """The business's own description saved next to its config (used when its API is down)."""
    try:
        path = workspace_file(workspace_id, META_FILE)
    except ConfigError:
        return None
    if not path.is_file():
        return None
    try:
        return BusinessMeta.model_validate_json(path.read_text(encoding="utf-8"))
    except (ValidationError, OSError, ValueError):
        return None


def _local_meta_or_minimal(workspace_id: str) -> BusinessMeta | None:
    """meta.json when present, else the minimal description of a still-provisioning workspace (discovery only)."""
    meta = _local_meta(workspace_id)
    if meta is not None:
        return meta
    if _workspace_dir_exists(workspace_id):
        return minimal_meta(workspace_id)
    return None


def _workspace_dir_exists(workspace_id: str) -> bool:
    """True when the portal has a config folder for this workspace (it was registered on the portal)."""
    try:
        path = workspace_file(workspace_id, WIDGET_FILE)
    except ConfigError:
        return False
    return path.parent.is_dir()


def minimal_meta(workspace_id: str) -> BusinessMeta:
    """/meta of a workspace that has not connected its Business API yet: name from widget.json, no groups.

    with order / booking / stock all None, build_arg_models() gives no UC-03 tools, so the agent keeps the 4
    UC-04 ticket tools and answers policy questions from the knowledge base instead.
    """
    name = workspace_id
    try:
        path = workspace_file(workspace_id, WIDGET_FILE)
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and str(data.get("brand_name") or "").strip():
                name = str(data["brand_name"]).strip()
    except (ConfigError, OSError, ValueError):
        pass
    return BusinessMeta(
        workspace_id=workspace_id,
        name=name,
        industry=DEFAULT_MINIMAL_INDUSTRY,
        order=None,
        booking=None,
        stock=None,
        request_types=[],
    )


_minimal_meta = minimal_meta


def offline_workspace(workspace_id: str) -> Workspace:
    """A Workspace with no business tools but a usable /meta (for a workspace still connecting its API)."""
    return Workspace(workspace_id, _offline_client(), minimal_meta(workspace_id), None)


def _read_meta(workspace_id: str, api: BusinessApiClient) -> tuple[BusinessMeta | None, str]:
    resp = api.get(f"/{Endpoint.META}")
    if not resp.ok:
        return None, resp.message or ""
    try:
        return BusinessMeta.model_validate(resp.data), ""
    except ValidationError as exc:
        raise WorkspaceUnavailable(f"/meta của {workspace_id!r} sai chuẩn: {exc}") from exc


def load_workspace(workspace_id: str, *, api: BusinessApiClient | None = None, refresh: bool = False) -> Workspace:
    """Read the business's /meta (cached for later turns; refresh=True or a config change reads it again)."""
    cache = api is None  # client truyền vào (test) thì không lưu lại
    url: str | None = None
    fingerprint: tuple[str | None, str | None] = (None, None)
    if cache:
        url = resolve_workspace_url(workspace_id)
        fingerprint = _config_fingerprint(workspace_id, url)
        if not refresh and workspace_id in _loaded and _fingerprints.get(workspace_id) == fingerprint:
            return _loaded[workspace_id]

    if api is not None:
        meta, error = _read_meta(workspace_id, api)
        if meta is None:
            raise WorkspaceUnavailable(f"Không đọc được /meta của {workspace_id!r}: {error}")
    elif url is not None:
        try:
            api = api_client_for(workspace_id, url)
        except UnsafeUrlError as exc:
            raise WorkspaceUnavailable(f"Địa chỉ Business API của {workspace_id!r} không được phép truy cập") from exc
        # A Business API that answers with a /meta that is malformed or belongs to another workspace must NOT
        # fall back to a description the platform made up: that would silently enable the wrong tools.
        meta, error = _read_meta(workspace_id, api)
        # API tắt: vẫn dùng được mô tả doanh nghiệp đã lưu (tool sẽ báo api_unavailable).
        meta = meta or _local_meta(workspace_id)
        if meta is None:
            raise WorkspaceUnavailable(f"Không đọc được /meta của {workspace_id!r}: {error}")
    else:
        api = _offline_client()
        meta = _local_meta(workspace_id)
        if meta is None:
            if not _workspace_dir_exists(workspace_id):
                raise WorkspaceUnavailable(f"Không đọc được /meta của {workspace_id!r}: chưa cấu hình địa chỉ API")
            meta = minimal_meta(workspace_id)

    if meta.workspace_id != workspace_id:
        raise WorkspaceUnavailable(f"/meta trả về workspace {meta.workspace_id!r}, không khớp.")

    signature = fingerprint if cache else None
    workspace = Workspace(workspace_id, api, meta, signature)
    if cache:
        _loaded[workspace_id] = workspace
        _fingerprints[workspace_id] = fingerprint
    return workspace
