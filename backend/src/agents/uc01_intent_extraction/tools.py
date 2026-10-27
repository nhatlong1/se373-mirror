"""Read-only API tools for multi-tenant intent extraction workflow.

Uses BusinessApiClient with POST /get_order and POST /get_booking to adhere
to the unified Business API contract.
"""

from __future__ import annotations

from typing import Any

from tools.api_client import BusinessApiClient
from tools.workspace import workspace_urls


class MultiTenantAPI:
    """Read-only client supporting dynamic multi-tenant lookups."""

    def __init__(
        self,
        workspace_id: str = "iron-viet-fitness",
        base_url: str | None = None,
        timeout: float = 5.0,
    ):
        self.workspace_id = workspace_id
        if base_url:
            self.base_url = base_url.rstrip("/")
        else:
            urls = workspace_urls()
            self.base_url = urls.get(workspace_id, "http://127.0.0.1:8001").rstrip("/")
        self.client = BusinessApiClient(
            self.base_url, timeout_seconds=timeout, max_retries=1
        )

    def lookup_registration(
        self, code: str, phone: str = "", member_id: str = ""
    ) -> dict[str, Any]:
        resp = self.client.post("/get_order", {"order_code": code, "phone": phone})
        if not resp.ok:
            # Also try get_booking in case code was a booking identifier
            b_resp = self.client.post(
                "/get_booking", {"booking_code": code, "phone": phone}
            )
            if b_resp.ok:
                return b_resp.data
            return {"found": False, "message": resp.message}
        return resp.data

    def lookup_member(self, member_id: str) -> dict[str, Any]:
        return {"found": True, "member_id": member_id, "status": "active"}

    def lookup_subscription(self, code: str, phone: str = "") -> dict[str, Any]:
        return self.lookup_registration(code, phone=phone)

    def search_plans(self) -> dict[str, Any]:
        resp = self.client.post("/check_stock", {"query": "gói"})
        if resp.ok:
            return resp.data
        return {"items": [], "message": "Thông tin bảng giá công khai"}

    def search_faq(self, query: str) -> dict[str, Any]:
        resp = self.client.get("/meta")
        if resp.ok:
            return resp.data
        return {"message": "Chính sách dịch vụ"}


# Backward-compatibility alias
GymAPI = MultiTenantAPI
