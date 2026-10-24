"""Bảng workspace -> adapter tra cứu. workspace_id lấy từ phiên chat, không lấy từ tham số LLM."""

from __future__ import annotations

from tools.api_client import BusinessApiClient
from tools.booking.workspaces import business_api
from tools.lookup.adapters import IronVietLookup, LookupAdapter, MocMienLookup
from tools.lookup.identity import IdentityGuard
from tools.lookup.service import LookupService

LOOKUP_ADAPTERS: dict[str, type[LookupAdapter]] = {
    "moc-mien-florist": MocMienLookup,
    "iron-viet-fitness": IronVietLookup,
}


def build_lookup_service(
    workspace_id: str, guard: IdentityGuard, *, api: BusinessApiClient | None = None
) -> LookupService:
    adapter_cls = LOOKUP_ADAPTERS.get(workspace_id)
    if adapter_cls is None:
        raise KeyError(f"Workspace {workspace_id!r} chưa hỗ trợ tool tra cứu.")
    return LookupService(adapter_cls(), api or business_api(workspace_id), guard)
