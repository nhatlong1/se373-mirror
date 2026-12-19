"""RBAC & cross-tenant isolation tests for Owner Staff Management (Issue #92)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.deps import get_auth_service_dep
from main import app
from services.auth import AuthService


@pytest.fixture
def staff_client(tmp_path: Path):
    """TestClient backed by an isolated seeded AuthService SQLite database."""
    db_file = tmp_path / "auth_staff_mgmt.db"
    svc = AuthService(db_path=db_file, seed_fixtures=True)
    app.dependency_overrides[get_auth_service_dep] = lambda: svc
    client = TestClient(app)
    yield client, svc
    app.dependency_overrides.clear()


def _login(client: TestClient, username: str, password: str = "password123") -> tuple[str, dict]:
    res = client.post(
        "/api/v1/auth/login",
        json={"username_or_email": username, "password": password},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    return body["token"], body["user"]


def test_owner_crud_staff_lifecycle_and_session_revocation(staff_client) -> None:
    client, _ = staff_client
    owner_token, _ = _login(client, "owner_mocmien")
    headers = {
        "Authorization": f"Bearer {owner_token}",
        "X-Workspace-ID": "moc-mien-florist",
    }

    # 1. List initial seeded staff for moc-mien-florist
    res_list = client.get("/api/v1/portal/staff", headers=headers)
    assert res_list.status_code == 200
    data = res_list.json()
    assert data["workspace_id"] == "moc-mien-florist"
    assert any(m["username"] == "staff_mocmien" for m in data["staff"])

    # 2. Owner creates a new staff member bound directly to moc-mien-florist
    res_create = client.post(
        "/api/v1/portal/staff",
        headers=headers,
        json={
            "username": "staff_hoa_moi",
            "email": "hoamoi@mocmien.vn",
            "password": "tempPass123",  # pragma: allowlist secret
            "full_name": "Nguyễn Hoa Mới",
        },
    )
    assert res_create.status_code == 201, res_create.text
    created = res_create.json()
    staff_id = created["user_id"]
    assert created["username"] == "staff_hoa_moi"
    assert created["role"] == "staff"
    assert created["is_active"] is True
    assert created["workspace_id"] == "moc-mien-florist"

    # Duplicate username/email rejected
    res_dup = client.post(
        "/api/v1/portal/staff",
        headers=headers,
        json={
            "username": "staff_hoa_moi",
            "email": "other@mocmien.vn",
            "password": "tempPass123",  # pragma: allowlist secret
        },
    )
    assert res_dup.status_code == 400

    # 3. Newly created staff can log in and only has access to moc-mien-florist, NOT owner portal endpoints
    staff_token, staff_user = _login(client, "staff_hoa_moi", "tempPass123")
    assert staff_user["role"] == "staff"
    res_staff_portal = client.get(
        "/api/v1/portal/staff",
        headers={"Authorization": f"Bearer {staff_token}", "X-Workspace-ID": "moc-mien-florist"},
    )
    assert res_staff_portal.status_code == 403
    res_staff_traces = client.get(
        "/api/v1/portal/traces",
        headers={"Authorization": f"Bearer {staff_token}", "X-Workspace-ID": "moc-mien-florist"},
    )
    assert res_staff_traces.status_code == 403

    # 4. Owner locks staff -> active token immediately invalid + login returns 403
    res_lock = client.patch(
        f"/api/v1/portal/staff/{staff_id}",
        headers=headers,
        json={"is_active": False},
    )
    assert res_lock.status_code == 200
    assert res_lock.json()["is_active"] is False

    res_me_locked = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {staff_token}"},
    )
    assert res_me_locked.status_code == 401

    res_login_locked = client.post(
        "/api/v1/auth/login",
        json={"username_or_email": "staff_hoa_moi", "password": "tempPass123"},  # pragma: allowlist secret
    )
    assert res_login_locked.status_code == 403

    # 5. Owner unlocks + resets temporary password -> old password fails, new password works
    res_unlock = client.patch(
        f"/api/v1/portal/staff/{staff_id}",
        headers=headers,
        json={
            "is_active": True,
            "password": "resetPass456",  # pragma: allowlist secret
            "full_name": "Nguyễn Hoa Đã Sửa",
        },
    )
    assert res_unlock.status_code == 200
    assert res_unlock.json()["is_active"] is True
    assert res_unlock.json()["full_name"] == "Nguyễn Hoa Đã Sửa"

    assert (
        client.post(
            "/api/v1/auth/login",
            json={"username_or_email": "staff_hoa_moi", "password": "tempPass123"},  # pragma: allowlist secret
        ).status_code
        == 401
    )
    new_staff_token, _ = _login(client, "staff_hoa_moi", "resetPass456")

    # 6. Owner removes staff -> removed from list & session revoked
    res_del = client.delete(f"/api/v1/portal/staff/{staff_id}", headers=headers)
    assert res_del.status_code == 200
    assert res_del.json()["status"] == "removed"

    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {new_staff_token}"}).status_code == 401
    res_after = client.get("/api/v1/portal/staff", headers=headers)
    assert all(m["user_id"] != staff_id for m in res_after.json()["staff"])


def test_staff_management_strict_rbac_and_cross_tenant_isolation(staff_client) -> None:
    client, _ = staff_client

    # Unauthenticated -> 401
    assert client.get("/api/v1/portal/staff", headers={"X-Workspace-ID": "moc-mien-florist"}).status_code == 401

    # Customer -> 403
    cust_token, _ = _login(client, "customer_mocmien")
    assert (
        client.get(
            "/api/v1/portal/staff",
            headers={"Authorization": f"Bearer {cust_token}", "X-Workspace-ID": "moc-mien-florist"},
        ).status_code
        == 403
    )

    # Staff -> 403
    staff_token, staff_user = _login(client, "staff_mocmien")
    moc_staff_id = staff_user["user_id"]
    assert (
        client.post(
            "/api/v1/portal/staff",
            headers={"Authorization": f"Bearer {staff_token}", "X-Workspace-ID": "moc-mien-florist"},
            json={
                "username": "evil_staff",
                "email": "evil@mocmien.vn",
                "password": "password123",  # pragma: allowlist secret
            },
        ).status_code
        == 403
    )

    # Owner of iron-viet-fitness cannot access moc-mien-florist header (403)
    iron_token, _ = _login(client, "owner_ironviet")
    assert (
        client.get(
            "/api/v1/portal/staff",
            headers={"Authorization": f"Bearer {iron_token}", "X-Workspace-ID": "moc-mien-florist"},
        ).status_code
        == 403
    )

    # Owner of iron-viet-fitness cannot view, lock, or delete moc-mien-florist's staff using their own workspace header
    iron_headers = {
        "Authorization": f"Bearer {iron_token}",
        "X-Workspace-ID": "iron-viet-fitness",
    }
    res_iron_list = client.get("/api/v1/portal/staff", headers=iron_headers)
    assert res_iron_list.status_code == 200
    assert all(m["user_id"] != moc_staff_id for m in res_iron_list.json()["staff"])

    assert (
        client.patch(
            f"/api/v1/portal/staff/{moc_staff_id}",
            headers=iron_headers,
            json={"is_active": False},
        ).status_code
        == 404
    )
    assert (
        client.delete(
            f"/api/v1/portal/staff/{moc_staff_id}",
            headers=iron_headers,
        ).status_code
        == 404
    )

    # Verify moc-mien-florist's staff is completely untouched and still active
    _login(client, "staff_mocmien")
