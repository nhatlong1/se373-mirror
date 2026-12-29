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
import logging
import os
import stat
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import httpx
from pydantic import ValidationError

from business_api.contract import BusinessMeta, Endpoint
from core.config import (
    WIDGET_FILE,
    ConfigError,
    configured_workspaces,
    load_agent_config,
    workspace_config_dir,
    workspace_file,
)
from core.url_validation import UnsafeUrlError, validate_outbound_url
from tools.api_client import BusinessApiClient

logger = logging.getLogger(__name__)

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


_FileStatKey = tuple[str, int, int]
_MissingFileKey = tuple[str, None]

_loaded: dict[str, Workspace] = {}
# Fingerprint of the config a cached Workspace was built with: (url, short token hash). A portal change of the
# URL or the key makes the next load_workspace() read /meta again instead of serving the stale client.
_fingerprints: dict[str, tuple[str | None, str | None]] = {}
_local_meta_cache: dict[str, tuple[_FileStatKey, BusinessMeta | None]] = {}
_minimal_meta_cache: dict[str, tuple[_FileStatKey | _MissingFileKey, BusinessMeta]] = {}
_invalidation_hooks: list[Callable[[str], None]] = []


def _file_stat_key(path: Path) -> _FileStatKey | None:
    """Return `(resolved_path, st_mtime_ns, st_size)` for a regular file, or None when absent/unreadable."""
    try:
        resolved = path.resolve()
        st = resolved.stat()
    except OSError:
        return None
    if not stat.S_ISREG(st.st_mode):
        return None
    return (str(resolved), st.st_mtime_ns, st.st_size)


def register_workspace_invalidation_hook(hook: Callable[[str], None]) -> None:
    """Register a callback invoked by `invalidate_workspace(workspace_id)` to clear downstream caches."""
    if hook not in _invalidation_hooks:
        _invalidation_hooks.append(hook)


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
        # logging-guardrail: ignore[silent-except]: optional workspace directory scan returns discovered URLs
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
    """Forget the cached Workspace and offline metadata/policy entries of one workspace."""
    _loaded.pop(workspace_id, None)
    _fingerprints.pop(workspace_id, None)
    _local_meta_cache.pop(workspace_id, None)
    _minimal_meta_cache.pop(workspace_id, None)
    for hook in _invalidation_hooks:
        hook(workspace_id)


def known_workspace_names(exclude: str | None = None) -> dict[str, str]:
    """Display names of every registered workspace except `exclude` (workspace_id -> name).

    Discovery is offline-friendly: configured workspace directories, WORKSPACE_API_URLS, and
    already-loaded workspaces (never parsing agent.yaml or unsealing tokens). Names come from
    cached /meta or mtime-cached local meta.json / widget.json, so this never needs the network.
    Used to recognise a question about another business (BizCare §3.4.b#6).
    """
    ids: set[str] = set(_env_workspace_urls()) | set(_loaded)
    try:
        ids.update(configured_workspaces())
    except Exception:  # discovery must not break classification
        logger.warning("Failed to discover configured workspaces", exc_info=True)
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
        workspace_id=workspace_id,
    )


def _offline_client(workspace_id: str | None = None) -> BusinessApiClient:
    """No API address configured: every call fails as 'cannot connect' without touching the network."""

    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no API address configured", request=request)

    return BusinessApiClient(
        "http://offline.invalid",
        max_retries=0,
        http_client=httpx.Client(base_url="http://offline.invalid", transport=httpx.MockTransport(refuse)),
        async_http_client=httpx.AsyncClient(base_url="http://offline.invalid", transport=httpx.MockTransport(refuse)),
        workspace_id=workspace_id,
    )


def _local_meta(workspace_id: str) -> BusinessMeta | None:
    """The business's own description saved next to its config (used when its API is down)."""
    try:
        path = workspace_file(workspace_id, META_FILE)
    except ConfigError:
        return None
    stat_key = _file_stat_key(path)
    if stat_key is None:
        _local_meta_cache.pop(workspace_id, None)
        return None
    cached = _local_meta_cache.get(workspace_id)
    if cached is not None and cached[0] == stat_key:
        return cached[1]
    try:
        meta = BusinessMeta.model_validate_json(path.read_text(encoding="utf-8"))
    except (ValidationError, OSError, ValueError) as exc:
        logger.warning(
            "Failed to parse local %s for workspace_id=%s: %s",
            META_FILE,
            workspace_id,
            type(exc).__name__,
            extra={
                "workspace_id": workspace_id,
                "fallback_file": META_FILE,
                "error_type": type(exc).__name__,
            },
        )
        meta = None
    _local_meta_cache[workspace_id] = (stat_key, meta)
    return meta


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
    cache_key: _FileStatKey | _MissingFileKey | None = None
    path = None
    stat_key: _FileStatKey | None = None
    try:
        path = workspace_file(workspace_id, WIDGET_FILE)
        stat_key = _file_stat_key(path)
        cache_key = stat_key if stat_key is not None else (str(path.resolve()), None)
    except ConfigError:
        cache_key = None

    if cache_key is not None:
        cached = _minimal_meta_cache.get(workspace_id)
        if cached is not None and cached[0] == cache_key:
            return cached[1]

    name = workspace_id
    if path is not None and stat_key is not None:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and str(data.get("brand_name") or "").strip():
                name = str(data["brand_name"]).strip()
        except (ConfigError, OSError, ValueError) as exc:
            logger.warning(
                "Failed to parse local %s for minimal_meta (workspace_id=%s): %s",
                WIDGET_FILE,
                workspace_id,
                type(exc).__name__,
                extra={
                    "workspace_id": workspace_id,
                    "fallback_file": WIDGET_FILE,
                    "error_type": type(exc).__name__,
                },
            )
    meta = BusinessMeta(
        workspace_id=workspace_id,
        name=name,
        industry=DEFAULT_MINIMAL_INDUSTRY,
        order=None,
        booking=None,
        stock=None,
        request_types=[],
    )
    if cache_key is not None:
        _minimal_meta_cache[workspace_id] = (cache_key, meta)
    return meta


_minimal_meta = minimal_meta


def offline_workspace(workspace_id: str) -> Workspace:
    """A Workspace with no business tools but a usable /meta (for a workspace still connecting its API)."""
    return Workspace(workspace_id, _offline_client(workspace_id), minimal_meta(workspace_id), None)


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
        if meta is None:
            meta = _local_meta(workspace_id)
            if meta is not None:
                logger.warning(
                    "load_workspace falling back to local %s after /meta failure (workspace_id=%s)",
                    META_FILE,
                    workspace_id,
                    extra={
                        "workspace_id": workspace_id,
                        "fallback_mode": "local_meta",
                        "reason": "meta_api_failed",
                    },
                )
        if meta is None:
            raise WorkspaceUnavailable(f"Không đọc được /meta của {workspace_id!r}: {error}")
    else:
        api = _offline_client(workspace_id)
        meta = _local_meta(workspace_id)
        if meta is not None:
            logger.warning(
                "load_workspace using degraded offline mode with local %s "
                "(workspace_id=%s, reason=business_api_url_missing)",
                META_FILE,
                workspace_id,
                extra={
                    "workspace_id": workspace_id,
                    "fallback_mode": "local_meta",
                    "reason": "business_api_url_missing",
                },
            )
        else:
            if not _workspace_dir_exists(workspace_id):
                raise WorkspaceUnavailable(f"Không đọc được /meta của {workspace_id!r}: chưa cấu hình địa chỉ API")
            meta = minimal_meta(workspace_id)
            logger.warning(
                "load_workspace using degraded offline mode with minimal_meta "
                "(workspace_id=%s, reason=business_api_url_missing)",
                workspace_id,
                extra={
                    "workspace_id": workspace_id,
                    "fallback_mode": "minimal_meta",
                    "reason": "business_api_url_missing",
                },
            )

    if meta.workspace_id != workspace_id:
        raise WorkspaceUnavailable(f"/meta trả về workspace {meta.workspace_id!r}, không khớp.")

    signature = fingerprint if cache else None
    workspace = Workspace(workspace_id, api, meta, signature)
    if cache:
        _loaded[workspace_id] = workspace
        _fingerprints[workspace_id] = fingerprint
    return workspace
