"""Integration tests for logout and session revocation endpoints."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from main import app
from services.auth import AuthService

REGISTER_PAYLOAD = {
    "username": "session_owner",
    "email": "session_owner@bizcare.vn",
    "password": "secure_password_123",  # pragma: allowlist secret
    "role": "owner",
    "full_name": "Session Owner",
}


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


def _register(client: TestClient, username: str = "session_owner", email: str = "session_owner@bizcare.vn") -> str:
    """Register an owner without a workspace and return the issued bearer token."""
    res = client.post(
        "/api/v1/auth/register",
        json={**REGISTER_PAYLOAD, "username": username, "email": email},
    )
    assert res.status_code == 201
    return res.json()["token"]


def _login(client: TestClient, username: str = "session_owner") -> str:
    """Log in an existing user and return the newly issued bearer token."""
    res = client.post(
        "/api/v1/auth/login",
        json={
            "username_or_email": username,
            "password": "secure_password_123",  # pragma: allowlist secret
        },
    )
    assert res.status_code == 200
    return res.json()["token"]


def _me(client: TestClient, token: str):
    """Call /me with the given bearer token."""
    return client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})


def test_logout_revokes_token(client):
    """POST /logout revokes the calling token so /me afterwards returns 401."""
    token = _register(client)
    assert _me(client, token).status_code == 200

    res = client.post("/api/v1/auth/logout", headers={"Authorization": f"Bearer {token}"})
    assert res.status_code == 200
    assert res.json()["status"] == "logged_out"

    assert _me(client, token).status_code == 401


def test_logout_is_idempotent(client):
    """A second logout with the same token still returns 200."""
    token = _register(client)

    first = client.post("/api/v1/auth/logout", headers={"Authorization": f"Bearer {token}"})
    assert first.status_code == 200

    second = client.post("/api/v1/auth/logout", headers={"Authorization": f"Bearer {token}"})
    assert second.status_code == 200
    assert second.json()["status"] == "logged_out"


def test_logout_without_authorization_returns_401(client):
    """POST /logout without an Authorization header is rejected with 401."""
    res = client.post("/api/v1/auth/logout")
    assert res.status_code == 401


def test_revoke_others_keeps_current_session(client):
    """keep_current=true revokes sibling sessions but leaves the caller authenticated."""
    token_a = _register(client)
    token_b = _login(client)
    assert token_a != token_b

    res = client.post(
        "/api/v1/auth/sessions/revoke",
        headers={"Authorization": f"Bearer {token_a}"},
        json={"keep_current": True},
    )
    assert res.status_code == 200
    assert res.json()["revoked_count"] == 1

    assert _me(client, token_a).status_code == 200
    assert _me(client, token_b).status_code == 401


def test_revoke_all_kills_current_session(client):
    """keep_current=false revokes every session including the caller's token."""
    token_a = _register(client)
    token_b = _login(client)

    res = client.post(
        "/api/v1/auth/sessions/revoke",
        headers={"Authorization": f"Bearer {token_a}"},
        json={"keep_current": False},
    )
    assert res.status_code == 200
    assert res.json()["revoked_count"] == 2

    assert _me(client, token_a).status_code == 401
    assert _me(client, token_b).status_code == 401


def test_list_sessions_returns_safe_summaries(client):
    """GET /sessions exposes token-free summaries with exactly one current session."""
    token = _register(client)
    _login(client)

    res = client.get("/api/v1/auth/sessions", headers={"Authorization": f"Bearer {token}"})
    assert res.status_code == 200
    body = res.json()
    assert isinstance(body, list)
    assert len(body) >= 1

    for session in body:
        assert set(session) == {"session_id", "created_at", "expires_at", "is_current"}
        assert isinstance(session["session_id"], str)
        assert len(session["session_id"]) == 12
        assert session["created_at"]
        assert session["expires_at"]

    assert sum(1 for session in body if session["is_current"]) == 1
    assert token not in res.text
    assert all("token" not in session for session in body)


def test_list_sessions_is_scoped_to_caller(client):
    """Each user only sees their own session summaries."""
    token_a = _register(client, username="session_owner_a", email="session_owner_a@bizcare.vn")
    token_b = _register(client, username="session_owner_b", email="session_owner_b@bizcare.vn")

    sessions_a = client.get("/api/v1/auth/sessions", headers={"Authorization": f"Bearer {token_a}"}).json()
    sessions_b = client.get("/api/v1/auth/sessions", headers={"Authorization": f"Bearer {token_b}"}).json()

    ids_a = {session["session_id"] for session in sessions_a}
    ids_b = {session["session_id"] for session in sessions_b}
    assert ids_a
    assert ids_b
    assert ids_a.isdisjoint(ids_b)
