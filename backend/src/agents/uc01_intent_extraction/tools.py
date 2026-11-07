"""
READ-ONLY lookup via the Business API standard; the API endpoint is resolved using the workspace associated with each request.

Reuse `BusinessApiClient` (with timeout and bounded retries) and `load_workspace` (workspace_id → API endpoint) from UC-03.

No "mock tools": errors and not-found responses return their original error codes. No statuses are fabricated.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from tools.api_client import BusinessApiClient
from tools.workspace import load_workspace


def _default_api_for(workspace_id: str) -> BusinessApiClient:
    return load_workspace(workspace_id).api


class BusinessLookup:
    def __init__(self, api_for: Callable[[str], BusinessApiClient] = _default_api_for):
        self._api_for = api_for

    def _read(self, workspace_id: str, path: str, body: dict) -> dict[str, Any]:
        resp = self._api_for(workspace_id).post(path, body, idempotent=True)
        if resp.ok:
            return {"ok": True, "data": resp.data}
        return {
            "ok": False,
            "error_code": resp.error_code,
            "message": resp.message,
            "unavailable": resp.unavailable,
        }

    def get_order(self, workspace_id: str, order_id: str, phone: str) -> dict:
        return self._read(
            workspace_id, "/get_order", {"order_code": order_id, "phone": phone}
        )

    def get_booking(self, workspace_id: str, booking_id: str, phone: str) -> dict:
        return self._read(
            workspace_id, "/get_booking", {"booking_code": booking_id, "phone": phone}
        )
