"""Test suite for Widget Public Key and Domain Allowlist Security (de_tai_03 §1.5, BizCare §6).

Verifies:
1. Widget chỉ dùng public key của workspace kèm allowlist domain.
2. Domain ngoài allowlist bị chặn hoàn toàn (HTTP 403).
3. Public key sai hoặc thiếu bị từ chối (HTTP 401).
4. Subdomain hợp lệ (ví dụ: shop.mocmien.vn) được chấp nhận.

STRICT CONSTRAINT: No regular expressions are used in this test file.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from main import app


def test_widget_config_success_for_allowed_domains():
    client = TestClient(app)
    ws_id = "moc-mien-florist"
    pub_key = "pk_live_moc_mien_florist_98f12"

    allowed_cases = [
        "localhost",
        "127.0.0.1",
        "mocmien.vn",
        "shop.mocmien.vn",
        "tiemhoamocmien.com",
        "demo.bizcare.vn",
        "http://localhost:3000",
        "https://mocmien.vn:8080",
    ]

    for domain in allowed_cases:
        res = client.get(
            "/api/chat/widget-config",
            params={
                "workspace_id": ws_id,
                "public_key": pub_key,
                "domain": domain,
            },
        )
        assert res.status_code == 200, f"Domain {domain} should be allowed"
        data = res.json()
        assert data["allowed"] is True
        assert data["workspace_id"] == ws_id
        assert data["public_key"] == pub_key


def test_widget_config_rejects_unauthorized_domain():
    client = TestClient(app)
    ws_id = "moc-mien-florist"
    pub_key = "pk_live_moc_mien_florist_98f12"

    blocked_cases = [
        "evil.com",
        "phishing-mocmien.xyz",
        "hackersite.org",
        "not-mocmien.vn",
        "fake-domain.com:8000",
    ]

    for domain in blocked_cases:
        res = client.get(
            "/api/chat/widget-config",
            params={
                "workspace_id": ws_id,
                "public_key": pub_key,
                "domain": domain,
            },
        )
        assert res.status_code == 403, f"Domain {domain} should be blocked with 403"
        detail = res.json()["error"]["detail"]
        assert "không nằm trong danh sách được phép nhúng" in detail


def test_widget_config_rejects_invalid_or_missing_public_key():
    client = TestClient(app)
    ws_id = "moc-mien-florist"

    # Missing public key
    res1 = client.get(
        "/api/chat/widget-config",
        params={
            "workspace_id": ws_id,
            "domain": "mocmien.vn",
        },
    )
    assert res1.status_code == 401

    # Wrong public key
    res2 = client.get(
        "/api/chat/widget-config",
        params={
            "workspace_id": ws_id,
            "public_key": "pk_wrong_fake_key",
            "domain": "mocmien.vn",
        },
    )
    assert res2.status_code == 401


def test_widget_config_rejects_unknown_workspace():
    client = TestClient(app)

    res = client.get(
        "/api/chat/widget-config",
        params={
            "workspace_id": "non-existent-workspace",
            "public_key": "some_key",
            "domain": "localhost",
        },
    )
    assert res.status_code == 403


def test_widget_config_rejects_missing_or_empty_domain():
    import pytest

    from core.exceptions import ForbiddenError
    from services.widget_security import verify_widget_access

    client = TestClient(app)
    ws_id = "moc-mien-florist"
    pub_key = "pk_live_moc_mien_florist_98f12"

    # Missing domain query parameter must fail closed (never default to localhost)
    res_missing = client.get(
        "/api/chat/widget-config",
        params={
            "workspace_id": ws_id,
            "public_key": pub_key,
        },
    )
    assert res_missing.status_code == 403

    # Empty or whitespace-only domain must fail closed
    for raw_domain in ("", "   ", "https://", "http:///path"):
        res = client.get(
            "/api/chat/widget-config",
            params={
                "workspace_id": ws_id,
                "public_key": pub_key,
                "domain": raw_domain,
            },
        )
        assert res.status_code == 403, f"Empty/malformed domain {raw_domain!r} should be blocked with 403"

        with pytest.raises(ForbiddenError):
            verify_widget_access(ws_id, pub_key, raw_domain)

    with pytest.raises(ForbiddenError):
        verify_widget_access(ws_id, pub_key, None)
