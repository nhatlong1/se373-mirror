"""Unit and integration tests for authentication, authorization, and RBAC isolation (BizCare §5.1, §6)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from main import app
from services.auth import AuthService


@pytest.fixture
def test_auth_service(tmp_path):
    """Provide isolated AuthService with temporary SQLite database."""
    db_file = tmp_path / "test_auth.db"
    return AuthService(db_path=db_file)


@pytest.fixture
def client(test_auth_service, monkeypatch, tmp_path):
    """Provide TestClient with isolated AuthService and WORKSPACE_CONFIG_DIR."""
    from api.deps import get_auth_service_dep

    monkeypatch.setenv("WORKSPACE_CONFIG_DIR", str(tmp_path / "ws_configs"))
    app.dependency_overrides[get_auth_service_dep] = lambda: test_auth_service
    test_client = TestClient(app)
    try:
        yield test_client
    finally:
        app.dependency_overrides.clear()


def test_auth_register_owner_and_login(client):
    """Test business owner registration, password authentication, and session token generation."""
    # 1. Register owner
    reg_res = client.post(
        "/api/v1/auth/register",
        json={
            "username": "hoang_owner",
            "email": "hoang@bizcare.vn",
            "password": "secure_password_123",  # pragma: allowlist secret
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
            "password": "secure_password_123",  # pragma: allowlist secret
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
            "password": "wrong_password",  # pragma: allowlist secret
        },
    )
    assert res.status_code == 401


def test_workspace_creation_by_owner_succeeds(client):
    """Test business owner creating a new workspace (S1)."""
    # Login as pre-seeded owner
    login_res = client.post(
        "/api/v1/auth/login",
        json={
            "username_or_email": "owner_mocmien",
            "password": "password123",  # pragma: allowlist secret
        },  # pragma: allowlist secret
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

    # Verify workspace config files provisioned under WORKSPACE_CONFIG_DIR
    import os

    ws_dir = Path(os.environ["WORKSPACE_CONFIG_DIR"]) / "hoa-sen-boutique"
    assert (ws_dir / "agent.yaml").is_file()
    assert (ws_dir / "policy.yaml").is_file()
    assert (ws_dir / "brand_voice.md").is_file()
    assert (ws_dir / "widget.json").is_file()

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
        json={
            "username_or_email": "staff_mocmien",
            "password": "password123",  # pragma: allowlist secret
        },  # pragma: allowlist secret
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
        json={
            "username_or_email": "customer_mocmien",
            "password": "password123",  # pragma: allowlist secret
        },  # pragma: allowlist secret
    )
    cust_token = cust_login.json()["token"]

    cust_ws_res = client.post(
        "/api/v1/workspaces",
        headers={"Authorization": f"Bearer {cust_token}"},
        json={"workspace_id": "illegal-cust-ws", "name": "Illegal WS"},
    )
    assert cust_ws_res.status_code == 403


def test_rbac_portal_access_denied_for_staff_and_customer(client):
    """Verify staff and customer accounts are denied access to portal endpoints (403)."""
    # 1. Staff accessing mutating KB endpoint
    staff_login = client.post(
        "/api/v1/auth/login",
        json={
            "username_or_email": "staff_mocmien",
            "password": "password123",  # pragma: allowlist secret
        },  # pragma: allowlist secret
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
        json={
            "username_or_email": "customer_mocmien",
            "password": "password123",  # pragma: allowlist secret
        },  # pragma: allowlist secret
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
    """Verify cross-workspace read and write access is rejected with 403."""
    # Owner of iron-viet-fitness tries to mutate or read moc-mien-florist
    login_res = client.post(
        "/api/v1/auth/login",
        json={
            "username_or_email": "owner_ironviet",
            "password": "password123",  # pragma: allowlist secret
        },  # pragma: allowlist secret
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


def test_register_owner_with_initial_workspace_provisions_config(client):
    """Owner registration with initial_workspace_name auto-creates and provisions the workspace."""
    import os

    res = client.post(
        "/api/v1/auth/register",
        json={
            "username": "lan_owner",
            "email": "lan@bizcare.vn",
            "password": "secure_password_123",  # pragma: allowlist secret
            "role": "owner",
            "full_name": "Lan Shop",
            "initial_workspace_name": "Tiệm Hoa Lan",
        },
    )
    assert res.status_code == 201
    data = res.json()
    assert len(data["workspaces"]) == 1
    ws_id = data["workspaces"][0]["workspace_id"]
    assert ws_id == "tiem-hoa-lan"

    ws_dir = Path(os.environ["WORKSPACE_CONFIG_DIR"]) / ws_id
    assert (ws_dir / "agent.yaml").is_file()
    assert (ws_dir / "policy.yaml").is_file()
    assert (ws_dir / "brand_voice.md").is_file()


def test_owner_can_delete_own_workspace_and_others_are_forbidden(client):
    """Owner can delete their own workspace (and deprovision config); staff and other owners get 403."""
    import os

    reg = client.post(
        "/api/v1/auth/register",
        json={
            "username": "del_owner",
            "email": "del_owner@bizcare.vn",
            "password": "secure_password_123",  # pragma: allowlist secret
            "role": "owner",
            "full_name": "Delete Owner",
            "initial_workspace_name": "Shop Test Xoa",
        },
    )
    assert reg.status_code == 201
    owner_token = reg.json()["token"]
    ws_id = reg.json()["workspaces"][0]["workspace_id"]
    ws_dir = Path(os.environ["WORKSPACE_CONFIG_DIR"]) / ws_id
    assert ws_dir.is_dir()

    # Staff cannot delete
    staff_token = client.post(
        "/api/v1/auth/login",
        json={"username_or_email": "staff_mocmien", "password": "password123"},  # pragma: allowlist secret
    ).json()["token"]
    assert (
        client.delete(f"/api/v1/workspaces/{ws_id}", headers={"Authorization": f"Bearer {staff_token}"}).status_code
        == 403
    )

    # Another owner cannot delete
    other_owner_token = client.post(
        "/api/v1/auth/login",
        json={"username_or_email": "owner_mocmien", "password": "password123"},  # pragma: allowlist secret
    ).json()["token"]
    assert (
        client.delete(
            f"/api/v1/workspaces/{ws_id}", headers={"Authorization": f"Bearer {other_owner_token}"}
        ).status_code
        == 403
    )

    # Actual owner deletes successfully and config directory is removed
    deleted = client.delete(f"/api/v1/workspaces/{ws_id}", headers={"Authorization": f"Bearer {owner_token}"})
    assert deleted.status_code == 200
    assert deleted.json() == {"deleted": True, "workspace_id": ws_id}
    assert not ws_dir.exists()

    # Deleting again returns 404
    again = client.delete(f"/api/v1/workspaces/{ws_id}", headers={"Authorization": f"Bearer {owner_token}"})
    assert again.status_code == 404


def test_kb_routes_reject_unauthenticated_and_spoofed_header(client):
    """KB routes strictly require Bearer token; X-User-Role header spoofing is rejected with 401."""
    res_anon = client.get(
        "/api/v1/kb/documents",
        headers={"X-Workspace-ID": "moc-mien-florist"},
    )
    assert res_anon.status_code == 401

    res_spoof = client.get(
        "/api/v1/kb/documents",
        headers={
            "X-Workspace-ID": "moc-mien-florist",
            "X-User-Role": "owner",
        },
    )
    assert res_spoof.status_code == 401

    # Staff & customer also denied READ endpoints with 403
    staff_token = client.post(
        "/api/v1/auth/login",
        json={
            "username_or_email": "staff_mocmien",
            "password": "password123",  # pragma: allowlist secret
        },  # pragma: allowlist secret
    ).json()["token"]
    res_staff_read = client.get(
        "/api/v1/kb/documents",
        headers={
            "X-Workspace-ID": "moc-mien-florist",
            "Authorization": f"Bearer {staff_token}",
        },
    )
    assert res_staff_read.status_code == 403

    cust_token = client.post(
        "/api/v1/auth/login",
        json={
            "username_or_email": "customer_mocmien",
            "password": "password123",  # pragma: allowlist secret
        },  # pragma: allowlist secret
    ).json()["token"]
    res_cust_read = client.get(
        "/api/v1/kb/documents",
        headers={
            "X-Workspace-ID": "moc-mien-florist",
            "Authorization": f"Bearer {cust_token}",
        },
    )
    assert res_cust_read.status_code == 403


def test_validate_workspace_slug_uses_shared_regex():
    """Workspace slug validation reuses WORKSPACE_ID_RE and removes duplicate char set."""
    import schemas.auth as auth_schemas
    from schemas.auth import validate_workspace_slug

    assert "_VALID_WORKSPACE_SLUG_CHARS" not in dir(auth_schemas)
    assert validate_workspace_slug("  Demo-Shop-01  ") == "demo-shop-01"
    for invalid_slug in ("ab", "-abc", "abc-", "bad_slug", "a" * 61):
        with pytest.raises(ValueError):
            validate_workspace_slug(invalid_slug)


def test_workspace_provisioner_writes_config_files(monkeypatch, tmp_path):
    """WorkspaceProvisioner writes agent.yaml, policy.yaml, brand_voice.md, and widget.json."""
    import asyncio
    import json

    from core.config import DEFAULT_WIDGET_HOST_DOMAIN
    from services.workspace_provisioning import WorkspaceProvisioner

    monkeypatch.setenv("WORKSPACE_CONFIG_DIR", str(tmp_path / "ws_cfg"))

    ws_dir = asyncio.run(
        WorkspaceProvisioner().provision(
            workspace_id="sen-hong-bakery",
            name="Tiệm Bánh Sen Hồng",
            # The greeting must say it is an AI assistant (de_tai_03 §1.5, P3-T11); otherwise the default one is used.
            greeting="Chào mừng đến Sen Hồng! Em là trợ lý AI của tiệm.",
            hotline="0901234567",
        )
    )
    assert (ws_dir / "agent.yaml").is_file()
    assert (ws_dir / "policy.yaml").is_file()
    assert (ws_dir / "brand_voice.md").is_file()
    widget_path = ws_dir / "widget.json"
    assert widget_path.is_file()

    widget_data = json.loads(widget_path.read_text(encoding="utf-8"))
    assert widget_data["workspace_id"] == "sen-hong-bakery"
    assert isinstance(widget_data["public_key"], str)
    assert widget_data["public_key"].startswith("pk_live_")
    assert len(widget_data["public_key"]) > len("pk_live_")
    assert widget_data["brand_name"] == "Tiệm Bánh Sen Hồng"
    assert widget_data["greeting"] == "Chào mừng đến Sen Hồng! Em là trợ lý AI của tiệm."
    assert widget_data["hotline"] == "0901234567"
    assert widget_data["allowed_domains"] == [DEFAULT_WIDGET_HOST_DOMAIN]
    assert widget_data["enabled"] is True


def test_auth_service_production_and_disabled_seed_gates(monkeypatch, tmp_path):
    """Default password123 fixtures must never seed in production or when dev fixtures are disabled."""
    import sqlite3

    import services.auth as auth_service_module
    from core.config import get_settings
    from core.exceptions import UnauthorizedError

    # 1. Production environment blocks fixture seeding even when seed_fixtures is not explicitly False
    monkeypatch.setenv("APP_ENV", "production")
    get_settings.cache_clear()
    try:
        prod_db = tmp_path / "prod_auth.db"
        prod_svc = AuthService(db_path=prod_db)
        with sqlite3.connect(prod_db) as conn:
            user_count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            ws_count = conn.execute("SELECT COUNT(*) FROM workspaces").fetchone()[0]
        assert user_count == 0
        assert ws_count == 0
        with pytest.raises(UnauthorizedError):
            prod_svc.authenticate("owner_mocmien", "password123")
    finally:
        monkeypatch.delenv("APP_ENV", raising=False)
        get_settings.cache_clear()

    # 2. Explicit seed_fixtures=False blocks fixture seeding
    no_seed_db = tmp_path / "no_seed_auth.db"
    AuthService(db_path=no_seed_db, seed_fixtures=False)
    with sqlite3.connect(no_seed_db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0

    # 3. Module-level ENABLE_DEV_AUTH_FIXTURES=False blocks fixture seeding
    monkeypatch.setattr(auth_service_module, "ENABLE_DEV_AUTH_FIXTURES", False)
    disabled_db = tmp_path / "disabled_auth.db"
    AuthService(db_path=disabled_db)
    with sqlite3.connect(disabled_db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0

    # 4. Non-dev staging environment fails closed without seeding fixtures
    monkeypatch.setattr(auth_service_module, "ENABLE_DEV_AUTH_FIXTURES", True)
    monkeypatch.setenv("APP_ENV", "staging")
    get_settings.cache_clear()
    try:
        staging_db = tmp_path / "staging_auth.db"
        AuthService(db_path=staging_db)
        with sqlite3.connect(staging_db) as conn:
            assert conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0
    finally:
        monkeypatch.delenv("APP_ENV", raising=False)
        get_settings.cache_clear()

    # 5. Unrecognized boolean string fails closed and settings lookup error fails closed
    assert auth_service_module._parse_bool_env("maybe") is False
    monkeypatch.setattr(
        auth_service_module,
        "get_settings",
        lambda: (_ for _ in ()).throw(RuntimeError("config unavailable")),
    )
    err_db = tmp_path / "err_auth.db"
    AuthService(db_path=err_db)
    with sqlite3.connect(err_db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0


def test_auth_service_boundaries_and_module_env_reads():
    """AuthService removes check_portal_access and reads env vars only at module import time."""
    import inspect

    import services.auth as auth_service_module

    assert "check_portal_access" not in dir(AuthService)
    assert isinstance(auth_service_module.AUTH_DB_PATH, str)
    assert isinstance(auth_service_module.APP_ENV, str)
    assert isinstance(auth_service_module.ENABLE_DEV_AUTH_FIXTURES, bool)

    src = inspect.getsource(AuthService)
    assert "os.getenv" not in src
    assert "os.environ" not in src


def test_register_user_with_workspace_is_atomic_and_rolls_back_on_error(tmp_path):
    """AuthService.register_user_with_workspace leaves zero orphaned rows when workspace checks fail."""
    import sqlite3

    from core.exceptions import BadRequestError
    from schemas.auth import UserRole

    db_file = tmp_path / "atomic_auth.db"
    svc = AuthService(db_path=db_file)

    # 1. Existing workspace slug fails before user insert
    with pytest.raises(BadRequestError):
        svc.register_user_with_workspace(
            username="atomic_fail_1",
            email="atomic_fail_1@bizcare.vn",
            password="secure_password_123",  # pragma: allowlist secret
            role=UserRole.OWNER,
            full_name="Atomic Fail 1",
            initial_workspace_id="moc-mien-florist",
        )
    with sqlite3.connect(db_file) as conn:
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM users WHERE username = ? OR email = ?",
                ("atomic_fail_1", "atomic_fail_1@bizcare.vn"),
            ).fetchone()[0]
            == 0
        )
        assert conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0

    # 2. Invalid workspace slug fails before user insert
    with pytest.raises(BadRequestError):
        svc.register_user_with_workspace(
            username="atomic_fail_2",
            email="atomic_fail_2@bizcare.vn",
            password="secure_password_123",  # pragma: allowlist secret
            role=UserRole.OWNER,
            full_name="Atomic Fail 2",
            initial_workspace_id="bad_slug!",
        )
    with sqlite3.connect(db_file) as conn:
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM users WHERE username = ? OR email = ?",
                ("atomic_fail_2", "atomic_fail_2@bizcare.vn"),
            ).fetchone()[0]
            == 0
        )
        assert conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0

    # 3. Valid registration + rollback_registration cleans up cleanly
    token, user, workspaces, created_ws = svc.register_user_with_workspace(
        username="atomic_ok",
        email="atomic_ok@bizcare.vn",
        password="secure_password_123",  # pragma: allowlist secret
        role=UserRole.OWNER,
        full_name="Atomic OK",
        initial_workspace_id="atomic-ok-shop",
        initial_workspace_name="Atomic OK Shop",
    )
    assert token
    assert created_ws is not None
    assert created_ws.workspace_id == "atomic-ok-shop"
    assert len(workspaces) == 1

    svc.rollback_registration(user.user_id, created_ws.workspace_id)
    with sqlite3.connect(db_file) as conn:
        assert conn.execute("SELECT COUNT(*) FROM users WHERE user_id = ?", (user.user_id,)).fetchone()[0] == 0
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM workspaces WHERE workspace_id = ?",
                (created_ws.workspace_id,),
            ).fetchone()[0]
            == 0
        )
        assert conn.execute("SELECT COUNT(*) FROM sessions WHERE user_id = ?", (user.user_id,)).fetchone()[0] == 0


def test_created_workspace_widget_config_endpoint_succeeds(client):
    """Created workspace provisions widget.json public_key and passes /chat/widget-config."""
    import json
    import os

    login_res = client.post(
        "/api/v1/auth/login",
        json={
            "username_or_email": "owner_mocmien",
            "password": "password123",  # pragma: allowlist secret
        },
    )
    token = login_res.json()["token"]

    create_res = client.post(
        "/api/v1/workspaces",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "workspace_id": "tram-tea-house",
            "name": "Trầm Tea House",
            "greeting": "Xin chào từ Trầm!",
            "hotline": "0909888777",
        },
    )
    assert create_res.status_code == 201

    widget_path = Path(os.environ["WORKSPACE_CONFIG_DIR"]) / "tram-tea-house" / "widget.json"
    assert widget_path.is_file()
    widget_data = json.loads(widget_path.read_text(encoding="utf-8"))
    assert isinstance(widget_data.get("public_key"), str)
    assert len(widget_data["public_key"]) > 0
    assert isinstance(widget_data.get("allowed_domains"), list)
    assert len(widget_data["allowed_domains"]) >= 1

    cfg_res = client.get(
        "/api/v1/chat/widget-config",
        params={
            "workspace_id": "tram-tea-house",
            "public_key": widget_data["public_key"],
            "domain": widget_data["allowed_domains"][0],
        },
    )
    assert cfg_res.status_code == 200
    cfg_body = cfg_res.json()
    assert cfg_body["workspace_id"] == "tram-tea-house"
    assert cfg_body["allowed"] is True


def test_register_owner_with_taken_initial_workspace_leaves_no_orphaned_user(client, test_auth_service):
    """Owner registration with an existing initial_workspace_id fails with 400 and leaves zero user rows."""
    import sqlite3

    reg_res = client.post(
        "/api/v1/auth/register",
        json={
            "username": "orphan_candidate",
            "email": "orphan@bizcare.vn",
            "password": "secure_password_123",  # pragma: allowlist secret
            "role": "owner",
            "full_name": "Orphan Candidate",
            "initial_workspace_id": "moc-mien-florist",
            "initial_workspace_name": "Duplicate Shop",
        },
    )
    assert reg_res.status_code == 400

    with sqlite3.connect(test_auth_service.db_path) as conn:
        user_count = conn.execute(
            "SELECT COUNT(*) FROM users WHERE username = ? OR email = ?",
            ("orphan_candidate", "orphan@bizcare.vn"),
        ).fetchone()[0]
        session_count = conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
    assert user_count == 0
    assert session_count == 0

    login_res = client.post(
        "/api/v1/auth/login",
        json={
            "username_or_email": "orphan_candidate",
            "password": "secure_password_123",  # pragma: allowlist secret
        },
    )
    assert login_res.status_code == 401


def test_provisioning_failure_rolls_back_registration_and_workspace_creation(client, test_auth_service, monkeypatch):
    """Unexpected WorkspaceProvisioner errors roll back SQLite writes on register and create_workspace."""
    import sqlite3

    from services.workspace_provisioning import WorkspaceProvisioner

    async def _failing_provision(*args, **kwargs):
        raise RuntimeError("disk write failed")

    monkeypatch.setattr(WorkspaceProvisioner, "provision", _failing_provision)

    non_raising_client = TestClient(app, raise_server_exceptions=False)
    reg_res = non_raising_client.post(
        "/api/v1/auth/register",
        json={
            "username": "rollback_owner",
            "email": "rollback_owner@bizcare.vn",
            "password": "secure_password_123",  # pragma: allowlist secret
            "role": "owner",
            "full_name": "Rollback Owner",
            "initial_workspace_id": "rollback-reg-ws",
            "initial_workspace_name": "Rollback Reg WS",
        },
    )
    assert reg_res.status_code == 500

    with sqlite3.connect(test_auth_service.db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM users WHERE username = ?", ("rollback_owner",)).fetchone()[0] == 0
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM workspaces WHERE workspace_id = ?",
                ("rollback-reg-ws",),
            ).fetchone()[0]
            == 0
        )
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM user_workspaces WHERE workspace_id = ?",
                ("rollback-reg-ws",),
            ).fetchone()[0]
            == 0
        )
        assert conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0

    login_res = client.post(
        "/api/v1/auth/login",
        json={
            "username_or_email": "owner_mocmien",
            "password": "password123",  # pragma: allowlist secret
        },
    )
    token = login_res.json()["token"]

    create_res = non_raising_client.post(
        "/api/v1/workspaces",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "workspace_id": "rollback-create-ws",
            "name": "Rollback Create WS",
        },
    )
    assert create_res.status_code == 500

    with sqlite3.connect(test_auth_service.db_path) as conn:
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM workspaces WHERE workspace_id = ?",
                ("rollback-create-ws",),
            ).fetchone()[0]
            == 0
        )
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM user_workspaces WHERE workspace_id = ?",
                ("rollback-create-ws",),
            ).fetchone()[0]
            == 0
        )


def test_auth_service_has_no_document_store_or_provisioning_coupling():
    """AuthService must not instantiate DocumentStore or provision workspace files directly."""
    import inspect

    import api.v1.endpoints.auth as auth_endpoints
    import services.auth as auth_service_module

    source = Path(auth_service_module.__file__).read_text(encoding="utf-8")
    assert "DocumentStore" not in source
    assert "workspace_config_dir" not in source
    assert "yaml" not in source
    assert "_provision_workspace_resources" not in dir(AuthService)

    endpoints_source = inspect.getsource(auth_endpoints)
    assert "asyncio.to_thread" in endpoints_source
    assert "WorkspaceProvisioner" in endpoints_source
    assert "get_knowledge_service" not in endpoints_source
    assert "BucketProvisionerProtocol" not in endpoints_source
