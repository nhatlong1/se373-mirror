"""Tests for customer profile REST endpoints, RBAC authentication, tenant isolation, and audit logging."""

import json
import os

from fastapi.testclient import TestClient

from api.v1.endpoints.profile import get_profile_store
from main import app
from memory.customer_profile import CustomerProfile, CustomerProfileStore

REAL_STAFF_AUTH = True

client = TestClient(app)


def _login_headers(
    username: str,
    workspace_id: str = "moc-mien-florist",
    password: str = "password123",  # pragma: allowlist secret
) -> dict[str, str]:
    response = client.post(
        "/api/v1/auth/login",
        json={"username_or_email": username, "password": password},
    )
    assert response.status_code == 200, response.text
    token = response.json()["token"]
    return {
        "Authorization": f"Bearer {token}",
        "X-Workspace-ID": workspace_id,
    }


def _read_audit_records(audit_dir: str, workspace_id: str) -> list[dict]:
    audit_file = os.path.join(audit_dir, f"{workspace_id}_profile_audit.jsonl")
    assert os.path.exists(audit_file)
    with open(audit_file, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def test_unauthenticated_get_and_delete_return_401_and_preserve_profile(tmp_path):
    """Unauthenticated callers receive 401 before any lookup (no 404 enumeration) and cannot delete profiles."""
    db_path = str(tmp_path / "profiles.db")
    store = CustomerProfileStore(db_path=db_path)

    prof = CustomerProfile(
        workspace_id="moc-mien-florist",
        customer_id="0901234567",
        full_name="Nguyễn Văn A",
    )
    store.save_profile(prof)

    app.dependency_overrides[get_profile_store] = lambda: store
    try:
        headers = {"X-Workspace-ID": "moc-mien-florist"}
        invalid_headers = {
            "X-Workspace-ID": "moc-mien-florist",
            "Authorization": "Bearer invalid-token",
        }

        for base_path in (
            "/api/v1/workspaces/moc-mien-florist/customers/0901234567/profile",
            "/api/workspaces/moc-mien-florist/customers/0901234567/profile",
            "/api/v1/workspaces/moc-mien-florist/customers/nonexistent-999/profile",
        ):
            assert client.get(base_path, headers=headers).status_code == 401
            assert client.delete(base_path, headers=headers).status_code == 401
            assert client.get(base_path, headers=invalid_headers).status_code == 401
            assert client.delete(base_path, headers=invalid_headers).status_code == 401

        # Seeded profile must remain intact after rejected DELETE attempts
        remaining = store.get_profile("moc-mien-florist", "0901234567", check_retention=False)
        assert remaining is not None
        assert remaining.full_name == "Nguyễn Văn A"
    finally:
        app.dependency_overrides.pop(get_profile_store, None)


def test_customer_role_forbidden_on_get_and_delete(tmp_path):
    """Customer accounts are rejected with 403 on both GET and DELETE profile endpoints."""
    db_path = str(tmp_path / "profiles.db")
    store = CustomerProfileStore(db_path=db_path)
    store.save_profile(
        CustomerProfile(
            workspace_id="moc-mien-florist",
            customer_id="0901234567",
            full_name="Nguyễn Văn A",
        )
    )

    app.dependency_overrides[get_profile_store] = lambda: store
    try:
        headers = _login_headers("customer_mocmien", "moc-mien-florist")
        url = "/api/v1/workspaces/moc-mien-florist/customers/0901234567/profile"

        assert client.get(url, headers=headers).status_code == 403
        assert client.delete(url, headers=headers).status_code == 403
        assert store.get_profile("moc-mien-florist", "0901234567", check_retention=False) is not None
    finally:
        app.dependency_overrides.pop(get_profile_store, None)


def test_non_member_staff_and_owner_forbidden(tmp_path):
    """Staff and owners from another workspace are rejected with 403 even with matching X-Workspace-ID."""
    db_path = str(tmp_path / "profiles.db")
    store = CustomerProfileStore(db_path=db_path)
    store.save_profile(
        CustomerProfile(
            workspace_id="moc-mien-florist",
            customer_id="0901234567",
            full_name="Nguyễn Văn A",
        )
    )

    app.dependency_overrides[get_profile_store] = lambda: store
    try:
        url = "/api/v1/workspaces/moc-mien-florist/customers/0901234567/profile"
        for username in ("staff_ironviet", "owner_ironviet"):
            headers = _login_headers(username, "moc-mien-florist")
            assert client.get(url, headers=headers).status_code == 403
            assert client.delete(url, headers=headers).status_code == 403
        assert store.get_profile("moc-mien-florist", "0901234567", check_retention=False) is not None
    finally:
        app.dependency_overrides.pop(get_profile_store, None)


def test_get_customer_profile_success(tmp_path, monkeypatch):
    """Authorized workspace staff can retrieve a customer profile and audit log records the staff username."""
    db_path = str(tmp_path / "profiles.db")
    audit_dir = str(tmp_path / "audit")
    monkeypatch.setenv("AUDIT_DIR", audit_dir)
    store = CustomerProfileStore(db_path=db_path)

    prof = CustomerProfile(
        workspace_id="moc-mien-florist",
        customer_id="0901234567",
        full_name="Nguyễn Văn A",
        salutation="anh",
        preferred_services=["hoa_sinh_nhat", "lan_ho_diep"],
        ticket_history=["TCK-1001"],
        attributes={"preferred_branch": "Chi nhánh 1"},
    )
    store.save_profile(prof)

    app.dependency_overrides[get_profile_store] = lambda: store
    try:
        headers = _login_headers("staff_mocmien", "moc-mien-florist")
        response = client.get(
            "/api/v1/workspaces/moc-mien-florist/customers/0901234567/profile",
            headers=headers,
        )
        assert response.status_code == 200
        data = response.json()
        assert data["workspace_id"] == "moc-mien-florist"
        assert data["customer_id"] == "0901234567"
        assert data["full_name"] == "Nguyễn Văn A"
        assert data["salutation"] == "anh"
        assert "hoa_sinh_nhat" in data["preferred_services"]
        assert "TCK-1001" in data["ticket_history"]
        assert data["attributes"]["preferred_branch"] == "Chi nhánh 1"

        # Verify audit log recorded VIEW_PROFILE with authenticated operator
        records = _read_audit_records(audit_dir, "moc-mien-florist")
        view_records = [r for r in records if r["event_type"] == "VIEW_PROFILE"]
        assert view_records
        assert view_records[-1]["operator"] == "staff_mocmien"
        assert view_records[-1]["details"]["operator"] == "staff_mocmien"
    finally:
        app.dependency_overrides.pop(get_profile_store, None)


def test_owner_can_get_and_delete_customer_profile_with_audit_operator(tmp_path, monkeypatch):
    """Authorized workspace owner can view and delete a customer profile and is recorded as audit operator."""
    db_path = str(tmp_path / "profiles.db")
    audit_dir = str(tmp_path / "audit")
    monkeypatch.setenv("AUDIT_DIR", audit_dir)
    store = CustomerProfileStore(db_path=db_path)

    store.save_profile(
        CustomerProfile(
            workspace_id="moc-mien-florist",
            customer_id="0907654321",
            full_name="Trần Thị B",
        )
    )

    app.dependency_overrides[get_profile_store] = lambda: store
    try:
        headers = _login_headers("owner_mocmien", "moc-mien-florist")
        url = "/api/v1/workspaces/moc-mien-florist/customers/0907654321/profile"  # pragma: allowlist secret

        get_resp = client.get(url, headers=headers)
        assert get_resp.status_code == 200
        assert get_resp.json()["full_name"] == "Trần Thị B"

        del_resp = client.delete(url, headers=headers)
        assert del_resp.status_code == 200
        assert del_resp.json()["status"] == "deleted"

        records = _read_audit_records(audit_dir, "moc-mien-florist")
        view_records = [r for r in records if r["event_type"] == "VIEW_PROFILE"]
        del_records = [r for r in records if r["event_type"] == "PROFILE_DELETED_BY_REQUEST"]
        assert view_records and view_records[-1]["operator"] == "owner_mocmien"
        assert del_records and del_records[-1]["operator"] == "owner_mocmien"
    finally:
        app.dependency_overrides.pop(get_profile_store, None)


def test_cross_tenant_access_forbidden(tmp_path):
    """Authenticated staff of tenant B cannot view tenant A customer profile when X-Workspace-ID mismatches path."""
    db_path = str(tmp_path / "profiles.db")
    store = CustomerProfileStore(db_path=db_path)

    prof = CustomerProfile(
        workspace_id="moc-mien-florist",
        customer_id="0901234567",
        full_name="Nguyễn Văn A",
    )
    store.save_profile(prof)

    app.dependency_overrides[get_profile_store] = lambda: store
    try:
        headers = _login_headers("staff_ironviet", "iron-viet-fitness")
        response = client.get(
            "/api/v1/workspaces/moc-mien-florist/customers/0901234567/profile",
            headers=headers,
        )
        assert response.status_code == 403
    finally:
        app.dependency_overrides.pop(get_profile_store, None)


def test_get_customer_profile_not_found(tmp_path):
    """Authorized workspace staff retrieving non-existent profile receives 404."""
    db_path = str(tmp_path / "profiles.db")
    store = CustomerProfileStore(db_path=db_path)

    app.dependency_overrides[get_profile_store] = lambda: store
    try:
        headers = _login_headers("staff_mocmien", "moc-mien-florist")
        response = client.get(
            "/api/v1/workspaces/moc-mien-florist/customers/0999999999/profile",
            headers=headers,
        )
        assert response.status_code == 404
    finally:
        app.dependency_overrides.pop(get_profile_store, None)


def test_delete_customer_profile_success(tmp_path, monkeypatch):
    """Authorized workspace staff can delete a customer profile and audit log records the staff username."""
    db_path = str(tmp_path / "profiles.db")
    audit_dir = str(tmp_path / "audit")
    monkeypatch.setenv("AUDIT_DIR", audit_dir)
    store = CustomerProfileStore(db_path=db_path)

    prof = CustomerProfile(
        workspace_id="moc-mien-florist",
        customer_id="0901234567",
        full_name="Nguyễn Văn A",
    )
    store.save_profile(prof)

    app.dependency_overrides[get_profile_store] = lambda: store
    try:
        headers = _login_headers("staff_mocmien", "moc-mien-florist")
        del_resp = client.delete(
            "/api/v1/workspaces/moc-mien-florist/customers/0901234567/profile",
            headers=headers,
        )
        assert del_resp.status_code == 200
        del_data = del_resp.json()
        assert del_data["status"] == "deleted"

        # Subsequent GET should return 404
        get_resp = client.get(
            "/api/v1/workspaces/moc-mien-florist/customers/0901234567/profile",
            headers=headers,
        )
        assert get_resp.status_code == 404

        # Verify audit log recorded PROFILE_DELETED_BY_REQUEST with authenticated operator
        records = _read_audit_records(audit_dir, "moc-mien-florist")
        del_records = [r for r in records if r["event_type"] == "PROFILE_DELETED_BY_REQUEST"]
        assert del_records
        assert del_records[-1]["operator"] == "staff_mocmien"
    finally:
        app.dependency_overrides.pop(get_profile_store, None)


def test_delete_customer_profile_cross_tenant_forbidden(tmp_path):
    """Authenticated staff deleting profile with mismatched tenant header is rejected with 403."""
    db_path = str(tmp_path / "profiles.db")
    store = CustomerProfileStore(db_path=db_path)

    app.dependency_overrides[get_profile_store] = lambda: store
    try:
        headers = _login_headers("staff_ironviet", "iron-viet-fitness")
        response = client.delete(
            "/api/v1/workspaces/moc-mien-florist/customers/0901234567/profile",
            headers=headers,
        )
        assert response.status_code == 403
    finally:
        app.dependency_overrides.pop(get_profile_store, None)
