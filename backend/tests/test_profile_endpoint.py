"""Tests for customer profile REST endpoints, tenant isolation, and audit logging."""

import os

from fastapi.testclient import TestClient

from api.v1.endpoints.profile import get_profile_store
from main import app
from memory.customer_profile import CustomerProfile, CustomerProfileStore

client = TestClient(app)


def test_get_customer_profile_success(tmp_path, monkeypatch):
    """Test retrieving an existing customer profile with correct workspace header."""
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
        response = client.get(
            "/api/v1/workspaces/moc-mien-florist/customers/0901234567/profile",
            headers={"X-Workspace-ID": "moc-mien-florist"},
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

        # Verify audit log recorded VIEW_PROFILE
        audit_file = os.path.join(audit_dir, "moc-mien-florist_profile_audit.jsonl")
        assert os.path.exists(audit_file)
        with open(audit_file, "r", encoding="utf-8") as f:
            lines = f.readlines()
        assert any("VIEW_PROFILE" in line for line in lines)
    finally:
        app.dependency_overrides.clear()


def test_cross_tenant_access_forbidden(tmp_path):
    """Test that caller from tenant B cannot view tenant A customer profile (403 Forbidden)."""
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
        response = client.get(
            "/api/v1/workspaces/moc-mien-florist/customers/0901234567/profile",
            headers={"X-Workspace-ID": "phong-kham-da-lieu"},
        )
        assert response.status_code == 403
    finally:
        app.dependency_overrides.clear()


def test_get_customer_profile_not_found(tmp_path):
    """Test retrieving non-existent profile returns 404."""
    db_path = str(tmp_path / "profiles.db")
    store = CustomerProfileStore(db_path=db_path)

    app.dependency_overrides[get_profile_store] = lambda: store
    try:
        response = client.get(
            "/api/v1/workspaces/moc-mien-florist/customers/0999999999/profile",
            headers={"X-Workspace-ID": "moc-mien-florist"},
        )
        assert response.status_code == 404
    finally:
        app.dependency_overrides.clear()


def test_delete_customer_profile_success(tmp_path, monkeypatch):
    """Test deleting customer profile via API and verifying audit log & deletion."""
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
        del_resp = client.delete(
            "/api/v1/workspaces/moc-mien-florist/customers/0901234567/profile",
            headers={"X-Workspace-ID": "moc-mien-florist"},
        )
        assert del_resp.status_code == 200
        del_data = del_resp.json()
        assert del_data["status"] == "deleted"

        # Subsequent GET should return 404
        get_resp = client.get(
            "/api/v1/workspaces/moc-mien-florist/customers/0901234567/profile",
            headers={"X-Workspace-ID": "moc-mien-florist"},
        )
        assert get_resp.status_code == 404

        # Verify audit log recorded PROFILE_DELETED_BY_REQUEST
        audit_file = os.path.join(audit_dir, "moc-mien-florist_profile_audit.jsonl")
        assert os.path.exists(audit_file)
        with open(audit_file, "r", encoding="utf-8") as f:
            lines = f.readlines()
        assert any("PROFILE_DELETED_BY_REQUEST" in line for line in lines)
    finally:
        app.dependency_overrides.clear()


def test_delete_customer_profile_cross_tenant_forbidden(tmp_path):
    """Test deleting profile with mismatched tenant header is rejected with 403."""
    db_path = str(tmp_path / "profiles.db")
    store = CustomerProfileStore(db_path=db_path)

    app.dependency_overrides[get_profile_store] = lambda: store
    try:
        response = client.delete(
            "/api/v1/workspaces/moc-mien-florist/customers/0901234567/profile",
            headers={"X-Workspace-ID": "tiem-giay-sneaker"},
        )
        assert response.status_code == 403
    finally:
        app.dependency_overrides.clear()
