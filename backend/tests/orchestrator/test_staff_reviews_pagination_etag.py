"""Tests for staff reviews count endpoint, offset pagination, and ETag/304 conditional responses."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from agents.orchestrator.review_store import Review, ReviewStatus, ReviewStore
from api.v1.endpoints import chat
from main import app

WS = "moc-mien-florist"
HEADERS = {"X-Workspace-ID": WS}


class _StubOrchestrator:
    def __init__(self, reviews: ReviewStore) -> None:
        self.reviews = reviews

    def decide(
        self,
        review_id: str,
        decision: str,
        reply: str | None = None,
        note: str = "",
    ) -> Review:
        review = self.reviews.get(review_id)
        if review is None:
            raise LookupError(f"Not found: {review_id}")
        status_map = {
            "approve": ReviewStatus.APPROVED,
            "edit": ReviewStatus.EDITED,
            "reject": ReviewStatus.REJECTED,
        }
        status = status_map[decision]
        final_reply = reply if decision == "edit" and reply else (review.draft_reply if decision == "approve" else "")
        ok = self.reviews.decide(review_id, status, final_reply, note)
        if not ok:
            raise ValueError("Already decided")
        updated = self.reviews.get(review_id)
        assert updated is not None
        return updated


def _seed_reviews(store: ReviewStore, pending_count: int, approved_count: int) -> None:
    total = pending_count + approved_count
    for i in range(total):
        is_pending = i < pending_count
        status = ReviewStatus.PENDING.value if is_pending else ReviewStatus.APPROVED.value
        store.create(
            Review(
                review_id=f"rv-{i:04d}",
                workspace_id=WS,
                session_id=f"sess-{i:04d}",
                run_id=f"run-{i:04d}",
                customer_message=f"Khách nhắn #{i}",
                draft_reply=f"Bản nháp #{i}",
                reason="complaint",
                intent="order_complaint",
                status=status,
                final_reply="" if is_pending else f"Phản hồi cuối #{i}",
                staff_note="",
                created_at=f"2026-06-01T10:{i:02d}:00+00:00",
                decided_at="" if is_pending else f"2026-06-01T11:{i:02d}:00+00:00",
                delivered=not is_pending,
            )
        )


@pytest.fixture
def review_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, ReviewStore]:
    store = ReviewStore(tmp_path / "reviews.db")
    orch = _StubOrchestrator(store)
    monkeypatch.setattr(chat, "get_orchestrator", lambda ws: orch)
    return TestClient(app), store


def test_review_store_count_and_offset_pagination(tmp_path: Path) -> None:
    store = ReviewStore(tmp_path / "reviews.db")
    _seed_reviews(store, pending_count=15, approved_count=5)

    assert store.count(WS) == 20
    assert store.count(WS, ReviewStatus.PENDING.value) == 15
    assert store.count(WS, ReviewStatus.APPROVED.value) == 5
    assert store.count("other-workspace") == 0

    page1 = store.list(WS, ReviewStatus.PENDING.value, limit=10, offset=0)
    page2 = store.list(WS, ReviewStatus.PENDING.value, limit=10, offset=10)
    assert len(page1) == 10
    assert len(page2) == 5
    assert set(r.review_id for r in page1).isdisjoint(r.review_id for r in page2)


def test_count_endpoint_uses_count_without_reading_review_bodies(
    review_client: tuple[TestClient, ReviewStore],
) -> None:
    client, store = review_client
    _seed_reviews(store, pending_count=12, approved_count=3)

    with patch.object(store, "_row", side_effect=AssertionError("Should not deserialize full review rows")):
        resp = client.get("/api/v1/staff/reviews/count", headers=HEADERS)

    assert resp.status_code == 200
    assert resp.json() == {"pending": 12, "total": 15}


def test_list_endpoint_offset_pagination_and_metadata(
    review_client: tuple[TestClient, ReviewStore],
) -> None:
    client, store = review_client
    _seed_reviews(store, pending_count=25, approved_count=5)

    p1 = client.get(
        "/api/v1/staff/reviews",
        params={"status": "pending", "limit": 10, "offset": 0},
        headers=HEADERS,
    )
    assert p1.status_code == 200
    d1 = p1.json()
    assert len(d1["items"]) == 10
    assert d1["total"] == 25
    assert d1["pending_count"] == 25

    p2 = client.get(
        "/api/v1/staff/reviews",
        params={"status": "pending", "limit": 10, "offset": 10},
        headers=HEADERS,
    )
    assert p2.status_code == 200
    d2 = p2.json()
    assert len(d2["items"]) == 10
    assert d2["total"] == 25
    assert d2["pending_count"] == 25
    assert {i["review_id"] for i in d1["items"]}.isdisjoint({i["review_id"] for i in d2["items"]})

    all_p3 = client.get(
        "/api/v1/staff/reviews",
        params={"status": "all", "limit": 10, "offset": 20},
        headers=HEADERS,
    )
    assert all_p3.status_code == 200
    d_all = all_p3.json()
    assert len(d_all["items"]) == 10
    assert d_all["total"] == 30
    assert d_all["pending_count"] == 25

    # Default limit=50, offset=0 remains backward compatible
    default_resp = client.get("/api/v1/staff/reviews", headers=HEADERS)
    assert default_resp.status_code == 200
    assert len(default_resp.json()["items"]) == 25


def test_list_endpoint_etag_304_and_invalidation(
    review_client: tuple[TestClient, ReviewStore],
) -> None:
    client, store = review_client
    _seed_reviews(store, pending_count=3, approved_count=1)

    first = client.get(
        "/api/v1/staff/reviews",
        params={"status": "pending", "limit": 10, "offset": 0},
        headers=HEADERS,
    )
    assert first.status_code == 200
    etag1 = first.headers.get("etag")
    assert etag1 is not None and etag1.startswith('W/"')

    # Matching If-None-Match returns 304 without reading full review rows
    with patch.object(store, "list", side_effect=AssertionError("Should not query full rows on 304")):
        second = client.get(
            "/api/v1/staff/reviews",
            params={"status": "pending", "limit": 10, "offset": 0},
            headers={**HEADERS, "If-None-Match": etag1},
        )
    assert second.status_code == 304
    assert second.content == b""
    assert second.headers.get("etag") == etag1

    # Creating a new review invalidates the ETag
    store.create(
        Review(
            review_id="rv-new",
            workspace_id=WS,
            session_id="sess-new",
            run_id="run-new",
            customer_message="Tin nhắn mới",
            draft_reply="Bản nháp mới",
            reason="complaint",
            status=ReviewStatus.PENDING.value,
            created_at="2026-06-01T12:00:00+00:00",
        )
    )
    after_create = client.get(
        "/api/v1/staff/reviews",
        params={"status": "pending", "limit": 10, "offset": 0},
        headers={**HEADERS, "If-None-Match": etag1},
    )
    assert after_create.status_code == 200
    etag2 = after_create.headers.get("etag")
    assert etag2 is not None and etag2 != etag1
    assert after_create.json()["total"] == 4

    # Deciding a review invalidates the ETag
    decide_resp = client.post(
        "/api/v1/staff/reviews/rv-new/decision",
        headers=HEADERS,
        json={"decision": "approve"},
    )
    assert decide_resp.status_code == 200

    after_decide = client.get(
        "/api/v1/staff/reviews",
        params={"status": "pending", "limit": 10, "offset": 0},
        headers={**HEADERS, "If-None-Match": etag2},
    )
    assert after_decide.status_code == 200
    etag3 = after_decide.headers.get("etag")
    assert etag3 is not None and etag3 != etag2
    assert after_decide.json()["total"] == 3


def test_cors_allows_if_none_match_and_exposes_etag() -> None:
    client = TestClient(app)
    preflight = client.options(
        "/api/v1/staff/reviews",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "Authorization, X-Workspace-ID, If-None-Match",
        },
    )
    assert preflight.status_code == 200
    assert "if-none-match" in preflight.headers.get("access-control-allow-headers", "").lower()

    get_res = client.get("/health", headers={"Origin": "http://localhost:3000"})
    assert "etag" in get_res.headers.get("access-control-expose-headers", "").lower()
