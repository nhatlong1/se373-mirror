"""Workspace = địa chỉ API của một doanh nghiệp + /meta doanh nghiệp tự mô tả.

Platform không có code riêng cho tiệm nào: chỉ cần `workspace_url`. Hiện đọc từ biến môi trường
WORKSPACE_API_URLS (xem .env.example); sau này portal lưu khi doanh nghiệp đăng ký.
workspace_id luôn lấy từ phiên chat (widget gửi lên, hệ thống xác thực), không lấy từ tham số LLM.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from pydantic import ValidationError

from business_api.contract import BusinessMeta, Endpoint
from tools.api_client import BusinessApiClient


class WorkspaceUnavailable(Exception):
    """Không đọc được /meta của doanh nghiệp: agent không có tool nghiệp vụ cho lượt này."""


@dataclass(frozen=True)
class Workspace:
    workspace_id: str
    api: BusinessApiClient
    meta: BusinessMeta


_loaded: dict[str, Workspace] = {}


def workspace_urls() -> dict[str, str]:
    """WORKSPACE_API_URLS="moc-mien-florist=http://127.0.0.1:8010,iron-viet-fitness=http://..."."""
    pairs = (
        item.split("=", 1)
        for item in os.getenv("WORKSPACE_API_URLS", "").split(",")
        if item
    )
    return {ws.strip(): url.strip() for ws, url in pairs}


def load_workspace(
    workspace_id: str, *, api: BusinessApiClient | None = None, refresh: bool = False
) -> Workspace:
    """Đọc /meta của doanh nghiệp (lưu lại dùng cho các lượt sau, refresh=True để đọc lại)."""
    cache = api is None  # client truyền vào (test) thì không lưu lại
    if cache and not refresh and workspace_id in _loaded:
        return _loaded[workspace_id]

    meta: BusinessMeta | None = None
    url = workspace_urls().get(workspace_id)

    if api is not None:
        resp = api.get(f"/{Endpoint.META}")
        if not resp.ok:
            raise WorkspaceUnavailable(
                f"Không đọc được /meta của {workspace_id!r}: {resp.message}"
            )
        try:
            meta = BusinessMeta.model_validate(resp.data)
        except ValidationError as exc:
            raise WorkspaceUnavailable(
                f"/meta của {workspace_id!r} sai chuẩn: {exc}"
            ) from exc
    elif url is not None:
        api = BusinessApiClient(url)
        resp = api.get(f"/{Endpoint.META}")
        if resp.ok:
            try:
                meta = BusinessMeta.model_validate(resp.data)
            except ValidationError as exc:
                raise WorkspaceUnavailable(
                    f"/meta của {workspace_id!r} sai chuẩn: {exc}"
                ) from exc
        else:
            from pathlib import Path

            candidates = [
                Path(__file__).resolve().parents[3]
                / "mock_apis"
                / "data"
                / workspace_id
                / "meta.json",
                Path("mock_apis/data") / workspace_id / "meta.json",
            ]
            for p in candidates:
                if p.exists():
                    try:
                        meta = BusinessMeta.model_validate_json(
                            p.read_text(encoding="utf-8")
                        )
                        break
                    except Exception:  # noqa: BLE001, S110
                        pass
            if meta is None:
                raise WorkspaceUnavailable(
                    f"Không đọc được /meta của {workspace_id!r}: {resp.message}"
                )
    else:
        # Fallback to local meta.json file only if no server is configured
        from pathlib import Path

        candidates = [
            Path(__file__).resolve().parents[3]
            / "mock_apis"
            / "data"
            / workspace_id
            / "meta.json",
            Path("mock_apis/data") / workspace_id / "meta.json",
        ]
        for p in candidates:
            if p.exists():
                try:
                    meta = BusinessMeta.model_validate_json(
                        p.read_text(encoding="utf-8")
                    )
                    api = BusinessApiClient("http://127.0.0.1:8001")
                    break
                except Exception:  # noqa: BLE001, S110
                    pass

        if meta is None or api is None:
            raise WorkspaceUnavailable(
                f"Chưa cấu hình địa chỉ API cho workspace {workspace_id!r}."
            )

    if meta.workspace_id != workspace_id:
        raise WorkspaceUnavailable(
            f"/meta trả về workspace {meta.workspace_id!r}, không khớp."
        )

    workspace = Workspace(workspace_id, api, meta)
    if cache:
        _loaded[workspace_id] = workspace
    return workspace
