"""Bảng workspace -> adapter + địa chỉ API giả lập.

workspace_id luôn lấy từ phiên chat (widget gửi lên, hệ thống xác thực), không bao giờ lấy từ
tham số LLM sinh ra, nên khách ở tiệm này không gọi được API của tiệm kia.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from tools.api_client import BusinessApiClient
from tools.booking.adapters import BookingAdapter, IronVietAdapter, MocMienAdapter
from tools.booking.confirmation import ConfirmationGate
from tools.booking.service import BookingService


@dataclass(frozen=True)
class WorkspaceConfig:
    adapter_cls: type[BookingAdapter]
    base_url_env: str
    default_base_url: str


WORKSPACES: dict[str, WorkspaceConfig] = {
    "moc-mien-florist": WorkspaceConfig(
        MocMienAdapter, "MOC_MIEN_API_URL", "http://127.0.0.1:8010"
    ),
    "iron-viet-fitness": WorkspaceConfig(
        IronVietAdapter, "IRON_VIET_API_URL", "http://127.0.0.1:8001"
    ),
}


def business_api(workspace_id: str) -> BusinessApiClient:
    """Client gọi API giả lập của tiệm; địa chỉ đọc từ biến môi trường (xem .env.example)."""
    config = WORKSPACES[workspace_id]
    return BusinessApiClient(os.getenv(config.base_url_env, config.default_base_url))


def build_booking_service(
    workspace_id: str, gate: ConfirmationGate, *, api: BusinessApiClient | None = None
) -> BookingService:
    config = WORKSPACES.get(workspace_id)
    if config is None:
        raise KeyError(f"Workspace {workspace_id!r} chưa hỗ trợ tool đặt lịch.")
    return BookingService(config.adapter_cls(), api or business_api(workspace_id), gate)
