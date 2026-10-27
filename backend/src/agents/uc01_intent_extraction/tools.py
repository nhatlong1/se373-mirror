"""Read-only API tools for Iron Việt Fitness. Mutating endpoints are intentionally excluded."""

import os

import httpx


class GymAPI:
    def __init__(self, base_url: str | None = None, timeout: float = 8.0):
        self.base_url = (
            base_url or os.getenv("GYM_API_BASE_URL", "http://127.0.0.1:8001")
        ).rstrip("/")
        self.timeout = timeout

    def _get(self, path: str, params: dict | None = None):
        response = httpx.get(
            f"{self.base_url}{path}", params=params, timeout=self.timeout
        )
        if response.status_code == 404:
            return {"found": False, "message": "Không tìm thấy dữ liệu phù hợp."}
        response.raise_for_status()
        return response.json()

    def lookup_registration(self, code: str, member_id: str = ""):
        params = {"member_id": member_id} if member_id else None
        return self._get(f"/orders/{code}", params)

    def lookup_member(self, member_id: str):
        return self._get(f"/members/{member_id}")

    def lookup_subscription(self, code: str):
        return self._get(f"/subscriptions/{code}")

    def search_plans(self):
        return self._get("/subscriptions/plans")

    def search_faq(self, query: str):
        # FAQ retrieval uses the API's policy/catalog endpoints only as a fallback;
        # knowledge-base retrieval can be plugged in without changing graph state.
        return self._get("/policy")
