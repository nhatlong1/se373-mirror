"""Unit and integration tests for authentication, authorization, and RBAC isolation (BizCare §5.1, §6).

STRICT CONSTRAINT: No regular expressions are used in this test file.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core.exceptions import ForbiddenError
from main import app
from schemas.auth import UserRole
from services.auth import AuthService


@pytest.fixture
def test_auth_service(tmp_path):
    """Provide isolated AuthService with temporary SQLite database."""
    db_file = tmp_path / "test_auth.db"
    return AuthService(db_path=db_file)


@pytest.fixture
def client(test_auth_service, monkeypatch):
    """Provide TestClient with test auth service dependency override."""
    from api.deps import get_auth_service_dep

    app.dependency_overrides[get_auth_service_dep] = lambda: test_auth_service
    client = TestClient(app)
    yield client
    app.dependency_overrides.clear()


def test_auth_register_owner_and_login(client):
    """Test business owner registration, password authentication, and session token generation."""
    # 1. Register owner
    reg_res = client.post(
        "/api/v1/auth/register",
        json={
            "username": "hoang_owner",
            "email": "hoang@bizcare.vn",
            "password": "secure_password_123",
            "role": "owner",
            "full_name": "Hoàng Chủ DN",
        },
    )
    assert reg_res.status_code == 201
    data = reg_res.json()
    assert data["user"]["username"] == "hoang_owner"
    assert data["user"]["role"] == "owner"
    assert "token" in data
    token = data["token"]

    # 2. Login
    login_res = client.post(
        "/api/v1/auth/login",
        json={
            "username_or_email": "hoang_owner",
            "password": "secure_password_123",
        },
    )
    assert login_res.status_code == 200
    login_data = login_res.json()
    assert login_data["user"]["email"] == "hoang@bizcare.vn"
    assert login_data["token"] is not None

    # 3. Check /me
    me_res = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert me_res.status_code == 200
    assert me_res.json()["username"] == "hoang_owner"


def test_auth_login_invalid_credentials_rejected(client):
    """Test authentication failure on invalid password."""
    res = client.post(
        "/api/v1/auth/login",
        json={
            "username_or_email": "owner_mocmien",
            "password": "wrong_password",
        },
    )
    assert res.status_code == 401


def test_workspace_creation_by_owner_succeeds(client):
    """Test business owner creating a new workspace (S1)."""
    # Login as pre-seeded owner
    login_res = client.post(
        "/api/v1/auth/login",
        json={"username_or_email": "owner_mocmien", "password": "password123"},
    )
    token = login_res.json()["token"]

    # Create workspace
    create_res = client.post(
        "/api/v1/workspaces",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "workspace_id": "hoa-sen-boutique",
            "name": "Hoa Sen Boutique",
            "greeting": "Xin chào từ Hoa Sen!",
            "hotline": "0909123456",
        },
    )
    assert create_res.status_code == 201
    ws_data = create_res.json()
    assert ws_data["workspace_id"] == "hoa-sen-boutique"
    assert ws_data["name"] == "Hoa Sen Boutique"

    # List workspaces
    list_res = client.get(
        "/api/v1/workspaces",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert list_res.status_code == 200
    ws_ids = [w["workspace_id"] for w in list_res.json()]
    assert "hoa-sen-boutique" in ws_ids


def test_workspace_creation_by_staff_or_customer_rejected(client):
    """Staff and customer roles are strictly forbidden from creating workspaces."""
    # Login as staff
    staff_login = client.post(
        "/api/v1/auth/login",
        json={"username_or_email": "staff_mocmien", "password": "password123"},
    )
    staff_token = staff_login.json()["token"]

    staff_ws_res = client.post(
        "/api/v1/workspaces",
        headers={"Authorization": f"Bearer {staff_token}"},
        json={"workspace_id": "illegal-staff-ws", "name": "Illegal WS"},
    )
    assert staff_ws_res.status_code == 403

    # Login as customer
    cust_login = client.post(
        "/api/v1/auth/login",
        json={"username_or_email": "customer_mocmien", "password": "password123"},
    )
    cust_token = cust_login.json()["token"]

    cust_ws_res = client.post(
        "/api/v1/workspaces",
        headers={"Authorization": f"Bearer {cust_token}"},
        json={"workspace_id": "illegal-cust-ws", "name": "Illegal WS"},
    )
    assert cust_ws_res.status_code == 403


def test_rbac_portal_access_denied_for_staff_and_customer(client):
    """DoD: Tài khoản nhân viên/khách không truy cập được màn Portal (test phân quyền)."""
    # 1. Staff accessing mutating KB endpoint
    staff_login = client.post(
        "/api/v1/auth/login",
        json={"username_or_email": "staff_mocmien", "password": "password123"},
    )
    staff_token = staff_login.json()["token"]

    res_staff = client.post(
        "/api/v1/kb/documents/test_doc.md/index",
        headers={
            "X-Workspace-ID": "moc-mien-florist",
            "Authorization": f"Bearer {staff_token}",
        },
    )
    assert res_staff.status_code == 403
    assert "Chủ doanh nghiệp" in res_staff.json()["error"]["detail"]

    # 2. Customer accessing mutating KB endpoint
    cust_login = client.post(
        "/api/v1/auth/login",
        json={"username_or_email": "customer_mocmien", "password": "password123"},
    )
    cust_token = cust_login.json()["token"]

    res_cust = client.post(
        "/api/v1/kb/documents/test_doc.md/index",
        headers={
            "X-Workspace-ID": "moc-mien-florist",
            "Authorization": f"Bearer {cust_token}",
        },
    )
    assert res_cust.status_code == 403
    assert "Chủ doanh nghiệp" in res_cust.json()["error"]["detail"]


def test_cross_workspace_access_denied(client):
    """DoD: Test truy cập chéo workspace bị từ chối (API + UI)."""
    # Owner of iron-viet-fitness tries to mutate or read moc-mien-florist
    login_res = client.post(
        "/api/v1/auth/login",
        json={"username_or_email": "owner_ironviet", "password": "password123"},
    )
    token = login_res.json()["token"]

    # 1. Mutate moc-mien-florist
    res_mutate = client.post(
        "/api/v1/kb/documents/sample.md/index",
        headers={
            "X-Workspace-ID": "moc-mien-florist",
            "Authorization": f"Bearer {token}",
        },
    )
    assert res_mutate.status_code == 403
    assert "Truy cập chéo workspace bị từ chối" in res_mutate.json()["error"]["detail"]

    # 2. Read moc-mien-florist
    res_read = client.get(
        "/api/v1/kb/documents",
        headers={
            "X-Workspace-ID": "moc-mien-florist",
            "Authorization": f"Bearer {token}",
        },
    )
    assert res_read.status_code == 403
    assert "Truy cập chéo workspace bị từ chối" in res_read.json()["error"]["detail"]
