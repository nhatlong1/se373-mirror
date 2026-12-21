"""Workspace = a business's API address + the /meta the business uses to describe itself.

The platform has no business-specific code: it only needs `workspace_url`. Currently read from the
WORKSPACE_API_URLS environment variable (see .env.example); later a portal will store it when a business signs up.
workspace_id always comes from the chat session (sent by the widget, verified by the system), never from LLM parameters.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

import httpx
from pydantic import ValidationError

from business_api.contract import BusinessMeta, Endpoint
from core.config import load_agent_config, workspace_config_dir, workspace_file
from tools.api_client import BusinessApiClient


class WorkspaceUnavailable(Exception):
    """The business's /meta cannot be read: the agent has no business tools for this turn."""


@dataclass(frozen=True)
class Workspace:
    workspace_id: str
    api: BusinessApiClient
    meta: BusinessMeta


_loaded: dict[str, Workspace] = {}
META_FILE = "meta.json"


def workspace_urls() -> dict[str, str]:
    """WORKSPACE_API_URLS="<workspace_id>=<base url>,<workspace_id>=<base url>" (see .env.example)."""
    pairs = (
        item.split("=", 1)
        for item in os.getenv("WORKSPACE_API_URLS", "").split(",")
        if "=" in item
    )
    return {ws.strip(): url.strip() for ws, url in pairs}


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
            ids |= {
                p.name for p in root.iterdir() if p.is_dir() and not p.name.startswith(".")
            }
    except Exception:  # noqa: BLE001 - discovery must not break classification
        pass
    names: dict[str, str] = {}
    for ws in sorted(ids):
        if ws == exclude:
            continue
        meta = _loaded[ws].meta if ws in _loaded else _local_meta(ws)
        if meta is not None and meta.name:
            names[ws] = meta.name
    return names


def api_client_for(workspace_id: str, url: str) -> BusinessApiClient:
    """Client with the workspace's limits and (unsealed) API token from the agent config."""
    cfg = load_agent_config(workspace_id)
    return BusinessApiClient(
        url,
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
        http_client=httpx.Client(
            base_url="http://offline.invalid", transport=httpx.MockTransport(refuse)
        ),
    )


def _local_meta(workspace_id: str) -> BusinessMeta | None:
    """The business's own description saved next to its config (used when its API is down)."""
    path = workspace_file(workspace_id, META_FILE)
    if not path.is_file():
        return None
    try:
        return BusinessMeta.model_validate_json(path.read_text(encoding="utf-8"))
    except ValidationError:
        return None


def _read_meta(
    workspace_id: str, api: BusinessApiClient
) -> tuple[BusinessMeta | None, str]:
    resp = api.get(f"/{Endpoint.META}")
    if not resp.ok:
        return None, resp.message or ""
    try:
        return BusinessMeta.model_validate(resp.data), ""
    except ValidationError as exc:
        raise WorkspaceUnavailable(
            f"/meta của {workspace_id!r} sai chuẩn: {exc}"
        ) from exc


def load_workspace(
    workspace_id: str, *, api: BusinessApiClient | None = None, refresh: bool = False
) -> Workspace:
    """Read the business's /meta (cached for later turns; refresh=True to read it again)."""
    cache = api is None  # client truyền vào (test) thì không lưu lại
    if cache and not refresh and workspace_id in _loaded:
        return _loaded[workspace_id]

    if api is not None:
        meta, error = _read_meta(workspace_id, api)
        if meta is None:
            raise WorkspaceUnavailable(
                f"Không đọc được /meta của {workspace_id!r}: {error}"
            )
    else:
        url = workspace_urls().get(workspace_id)
        if url is not None:
            api = api_client_for(workspace_id, url)
            meta, error = _read_meta(workspace_id, api)
        else:
            api, meta, error = _offline_client(), None, "chưa cấu hình địa chỉ API"
        # API tắt / chưa cấu hình: vẫn dùng được mô tả doanh nghiệp đã lưu (tool sẽ báo api_unavailable).
        meta = meta or _local_meta(workspace_id)
        if meta is None:
            raise WorkspaceUnavailable(
                f"Không đọc được /meta của {workspace_id!r}: {error}"
            )

    if meta.workspace_id != workspace_id:
        raise WorkspaceUnavailable(
            f"/meta trả về workspace {meta.workspace_id!r}, không khớp."
        )

    workspace = Workspace(workspace_id, api, meta)
    if cache:
        _loaded[workspace_id] = workspace
    return workspace
