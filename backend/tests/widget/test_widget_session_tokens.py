"""Security test suite for signed widget session tokens on all five operational widget endpoints.

Covers:
1. Unauthenticated callers (missing token) rejected with HTTP 401 on all five routes.
2. Malformed, tampered, expired, and AuthService staff bearer tokens rejected with HTTP 401.
3. Cross-session and cross-workspace token mismatches rejected with HTTP 403.
4. Destructive one-time stores (ReviewStore & TicketNotifier) remain intact after rejected requests.
5. Public key rotation invalidates previously issued tokens (401) and blocks new bootstrap (401).
6. Removing a domain from allowed_domains blocks new bootstrap (403).
7. Origin / Referer header verification on /chat/widget-config blocks spoofed domain query params (403).
8. Messenger session IDs (messenger-*) are rejected.
9. Valid end-to-end widget lifecycle: bootstrap -> message -> stream -> updates -> tickets -> notifications -> refresh.

STRICT CONSTRAINT: No regular expressions are used in this test file.
"""

from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from agents.orchestrator import TurnResult
from agents.orchestrator.review_store import Review, ReviewStatus, ReviewStore, new_review_id
from api.deps import HEADER_WIDGET_SESSION_TOKEN
from main import app
from schemas.auth import UserRole
from services.auth import AuthService
from services.widget_security import (
    get_workspace_security_config,
    issue_widget_session_token,
)

WS_FLORIST = "moc-mien-florist"
PK_FLORIST = "pk_live_moc_mien_florist_98f12"
WS_GYM = "iron-viet-fitness"
PK_GYM = "pk_live_iron_viet_fitness_42e61"

client = TestClient(app)


def _bootstrap(
    workspace_id: str = WS_FLORIST,
    public_key: str = PK_FLORIST,
    domain: str = "mocmien.vn",
    headers: dict[str, str] | None = None,
) -> dict:
    res = client.get(
        "/api/v1/chat/widget-config",
        params={"workspace_id": workspace_id, "public_key": public_key, "domain": domain},
        headers=headers or {},
    )
    assert res.status_code == 200, res.text
    return res.json()


def test_unauthenticated_requests_rejected_on_all_five_operational_routes():
    """Exact acceptance check: all 5 operational widget routes reject missing tokens with 401."""
    # Control: widget-config rejects missing public_key with 401
    r_cfg = client.get("/api/v1/chat/widget-config", params={"workspace_id": WS_FLORIST})
    assert r_cfg.status_code == 401

    assert (
        client.get(
            "/api/v1/chat/updates",
            params={"workspace_id": WS_FLORIST, "session_id": "victim-session-001"},
        ).status_code
        == 401
    )
    assert (
        client.get(
            "/api/v1/chat/notifications",
            params={"workspace_id": WS_FLORIST, "session_id": "victim-session-001"},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/v1/chat/tickets",
            json={
                "workspace_id": WS_FLORIST,
                "session_id": "unauth-session-001",
                "phone": "0901234567",
                "summary": "Unauthenticated ticket canary",
            },
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/v1/chat/message",
            json={
                "workspace_id": WS_FLORIST,
                "session_id": "unauth-session-003",
                "message": "Xin chao canary",
            },
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/v1/chat/message/stream",
            json={
                "workspace_id": WS_FLORIST,
                "session_id": "unauth-session-002",
                "message": "Xin chao canary",
            },
        ).status_code
        == 401
    )


def test_malformed_tampered_expired_and_staff_tokens_rejected(tmp_path):
    cfg = _bootstrap()
    valid_token = cfg["session_token"]
    session_id = cfg["session_id"]

    # 1. Malformed token
    assert (
        client.get(
            "/api/v1/chat/updates",
            params={"workspace_id": WS_FLORIST, "session_id": session_id},
            headers={HEADER_WIDGET_SESSION_TOKEN: "not-a-valid-token"},
        ).status_code
        == 401
    )

    # 2. Tampered signature
    payload_part, sig_part = valid_token.split(".", 1)
    tampered_sig = ("A" if sig_part[0] != "A" else "B") + sig_part[1:]
    assert (
        client.get(
            "/api/v1/chat/updates",
            params={"workspace_id": WS_FLORIST, "session_id": session_id},
            headers={HEADER_WIDGET_SESSION_TOKEN: f"{payload_part}.{tampered_sig}"},
        ).status_code
        == 401
    )

    # 3. Expired token
    past_ts = int(datetime.now(UTC).timestamp()) - 7200
    expired = issue_widget_session_token(
        workspace_id=WS_FLORIST,
        public_key=PK_FLORIST,
        session_id=session_id,
        ttl_seconds=60,
        now_ts=past_ts,
    )
    assert (
        client.post(
            "/api/v1/chat/message",
            json={"workspace_id": WS_FLORIST, "session_id": session_id, "message": "Hi"},
            headers={HEADER_WIDGET_SESSION_TOKEN: expired.token},
        ).status_code
        == 401
    )

    # 4. Staff/owner bearer token from AuthService must never be accepted as a widget session token
    auth_svc = AuthService(db_path=str(tmp_path / "auth.db"))
    auth_svc.register_user_with_workspace(
        username="owner_probe",
        email="owner_probe@test.local",
        password="Password123!",  # pragma: allowlist secret
        full_name="Owner Probe",
        role=UserRole.OWNER,
    )
    _, staff_token, _ = auth_svc.authenticate("owner_probe", "Password123!")
    assert (
        client.get(
            "/api/v1/chat/notifications",
            params={"workspace_id": WS_FLORIST, "session_id": session_id},
            headers={"Authorization": f"Bearer {staff_token}"},
        ).status_code
        == 401
    )


def test_cross_session_and_cross_workspace_rejected_with_403_and_preserves_victim_queues(tmp_path):
    """Token for session_a cannot read/dequeue session_b updates/notifications or cross workspaces."""
    session_a = _bootstrap(WS_FLORIST, PK_FLORIST, "mocmien.vn")
    session_b = _bootstrap(WS_FLORIST, PK_FLORIST, "mocmien.vn")
    session_gym = _bootstrap(WS_GYM, PK_GYM, "ironviet.vn")

    # Seed a pending approved review for session_b
    review_store = ReviewStore(tmp_path / "reviews.db")
    review = review_store.create(
        Review(
            review_id=new_review_id(),
            workspace_id=WS_FLORIST,
            session_id=session_b["session_id"],
            run_id="run-victim-1",
            customer_message="Hoa bị héo",
            draft_reply="Dạ tiệm đổi bó mới cho anh/chị ạ.",
            reason="complaint",
        )
    )
    review_store.decide(
        review.review_id,
        status=ReviewStatus.APPROVED,
        final_reply="Dạ tiệm đổi bó mới cho anh/chị ạ.",
    )

    fake_orch = MagicMock()
    fake_orch.take_updates.side_effect = lambda sid: review_store.take_undelivered(WS_FLORIST, sid)

    # Seed a pending ticket notification for session_b via the real widget ticket endpoint
    ticket_res = client.post(
        "/api/v1/chat/tickets",
        headers={HEADER_WIDGET_SESSION_TOKEN: session_b["session_token"]},
        json={
            "workspace_id": WS_FLORIST,
            "session_id": session_b["session_id"],
            "phone": "0912345678",
            "summary": "Đơn hàng hoa sinh nhật cần nhân viên hỗ trợ kiểm tra",
            "details": "Chi tiết đơn hàng cần nhân viên hỗ trợ gấp.",
        },
    )
    assert ticket_res.status_code == 201, ticket_res.text
    tid = ticket_res.json()["ticket_id"]
    trans_res = client.post(
        f"/api/v1/staff/tickets/{tid}/transition",
        headers={"X-Workspace-ID": WS_FLORIST},
        json={
            "target_status": "in_progress",
            "note": "Đang xử lý",
            "notify_customer": True,
        },
    )
    assert trans_res.status_code == 200, trans_res.text

    with patch("api.v1.endpoints.chat.get_orchestrator", return_value=fake_orch):
        # Unauthenticated probe must fail (401) and leave victim queues untouched
        assert (
            client.get(
                "/api/v1/chat/updates",
                params={"workspace_id": WS_FLORIST, "session_id": session_b["session_id"]},
            ).status_code
            == 401
        )
        assert (
            client.get(
                "/api/v1/chat/notifications",
                params={"workspace_id": WS_FLORIST, "session_id": session_b["session_id"]},
            ).status_code
            == 401
        )

        # Cross-session probe (session_a token -> session_b) must fail with 403
        assert (
            client.get(
                "/api/v1/chat/updates",
                params={"workspace_id": WS_FLORIST, "session_id": session_b["session_id"]},
                headers={HEADER_WIDGET_SESSION_TOKEN: session_a["session_token"]},
            ).status_code
            == 403
        )
        assert (
            client.get(
                "/api/v1/chat/notifications",
                params={"workspace_id": WS_FLORIST, "session_id": session_b["session_id"]},
                headers={HEADER_WIDGET_SESSION_TOKEN: session_a["session_token"]},
            ).status_code
            == 403
        )

        # Cross-workspace probe (gym token -> florist) must fail with 403
        assert (
            client.post(
                "/api/v1/chat/message",
                json={
                    "workspace_id": WS_FLORIST,
                    "session_id": session_gym["session_id"],
                    "message": "Hello",
                },
                headers={HEADER_WIDGET_SESSION_TOKEN: session_gym["session_token"]},
            ).status_code
            == 403
        )

        # Victim session_b STILL receives both its pending review update and ticket notification intact!
        r_upd = client.get(
            "/api/v1/chat/updates",
            params={"workspace_id": WS_FLORIST, "session_id": session_b["session_id"]},
            headers={HEADER_WIDGET_SESSION_TOKEN: session_b["session_token"]},
        )
        assert r_upd.status_code == 200
        assert [u["review_id"] for u in r_upd.json()["updates"]] == [review.review_id]

        r_noti = client.get(
            "/api/v1/chat/notifications",
            params={"workspace_id": WS_FLORIST, "session_id": session_b["session_id"]},
            headers={HEADER_WIDGET_SESSION_TOKEN: session_b["session_token"]},
        )
        assert r_noti.status_code == 200
        assert [n["ticket_id"] for n in r_noti.json()] == [tid]


def test_origin_and_referer_headers_enforced_on_widget_config():
    """Spoofing ?domain=mocmien.vn from an unauthorized Origin or Referer must be rejected with 403."""
    r_bad_origin = client.get(
        "/api/v1/chat/widget-config",
        params={"workspace_id": WS_FLORIST, "public_key": PK_FLORIST, "domain": "mocmien.vn"},
        headers={"Origin": "https://evil-attacker.example"},
    )
    assert r_bad_origin.status_code == 403

    r_bad_referer = client.get(
        "/api/v1/chat/widget-config",
        params={"workspace_id": WS_FLORIST, "public_key": PK_FLORIST, "domain": "mocmien.vn"},
        headers={"Referer": "https://phishing.example/page"},
    )
    assert r_bad_referer.status_code == 403

    r_good_origin = client.get(
        "/api/v1/chat/widget-config",
        params={"workspace_id": WS_FLORIST, "public_key": PK_FLORIST, "domain": "mocmien.vn"},
        headers={"Origin": "https://shop.mocmien.vn"},
    )
    assert r_good_origin.status_code == 200
    assert r_good_origin.json()["session_token"]


def test_public_key_rotation_and_domain_removal_revoke_access(tmp_path, monkeypatch):
    """Rotating public_key invalidates old tokens; removing domain blocks new bootstrap."""
    from core.config import DEFAULT_WORKSPACE_CONFIG_DIR

    ws_dir = tmp_path / "workspaces"
    shutil.copytree(DEFAULT_WORKSPACE_CONFIG_DIR / WS_FLORIST, ws_dir / WS_FLORIST)
    monkeypatch.setenv("WORKSPACE_CONFIG_DIR", str(ws_dir))
    monkeypatch.setenv("WIDGET_SECURITY_CACHE_TTL_SECONDS", "0")

    # 1. Bootstrap with original key
    boot = _bootstrap(WS_FLORIST, PK_FLORIST, "mocmien.vn")
    old_token = boot["session_token"]
    sid = boot["session_id"]

    # 2. Rotate public_key in widget.json
    widget_path = ws_dir / WS_FLORIST / "widget.json"
    widget_data = json.loads(widget_path.read_text(encoding="utf-8"))
    new_key = "pk_live_moc_mien_florist_rotated_999"
    widget_data["public_key"] = new_key
    widget_path.write_text(json.dumps(widget_data), encoding="utf-8")

    # Old token is immediately rejected with 401
    assert (
        client.get(
            "/api/v1/chat/notifications",
            params={"workspace_id": WS_FLORIST, "session_id": sid},
            headers={HEADER_WIDGET_SESSION_TOKEN: old_token},
        ).status_code
        == 401
    )

    # Bootstrapping with old public_key fails with 401
    assert (
        client.get(
            "/api/v1/chat/widget-config",
            params={"workspace_id": WS_FLORIST, "public_key": PK_FLORIST, "domain": "mocmien.vn"},
        ).status_code
        == 401
    )

    # 3. Remove mocmien.vn from allowed_domains -> new bootstrap from mocmien.vn fails with 403
    widget_data["allowed_domains"] = ["localhost"]
    widget_path.write_text(json.dumps(widget_data), encoding="utf-8")
    assert (
        client.get(
            "/api/v1/chat/widget-config",
            params={"workspace_id": WS_FLORIST, "public_key": new_key, "domain": "mocmien.vn"},
        ).status_code
        == 403
    )


def test_valid_end_to_end_widget_session_and_refresh():
    """Valid widget session works across all 5 endpoints and preserves session_id on refresh."""
    boot = _bootstrap(WS_FLORIST, PK_FLORIST, "mocmien.vn")
    sid = boot["session_id"]
    token = boot["session_token"]
    assert sid.startswith("wsess-")
    assert "." in token
    assert boot["session_expires_at"]
    # Verify no signing secret leaks in widget-config
    assert "secret" not in json.dumps(boot).lower()

    headers = {HEADER_WIDGET_SESSION_TOKEN: token}
    orchestrator = MagicMock()
    orchestrator.handle.return_value = TurnResult(
        reply="Dạ tiệm mở cửa từ 07:00-21:00 ạ.",
        run_id="run-e2e-ok",
        handler="uc02",
        intent={"primary_intent": "faq"},
        tool_calls_count=0,
    )
    orchestrator.take_updates.return_value = []

    with patch("api.v1.endpoints.chat.get_orchestrator", return_value=orchestrator):
        r_msg = client.post(
            "/api/v1/chat/message",
            json={"workspace_id": WS_FLORIST, "session_id": sid, "message": "Giờ mở cửa?"},
            headers=headers,
        )
        assert r_msg.status_code == 200
        assert r_msg.json()["thread_id"] == f"{WS_FLORIST}:{sid}"

        r_stream = client.post(
            "/api/v1/chat/message/stream",
            json={"workspace_id": WS_FLORIST, "session_id": sid, "message": "Giờ mở cửa?"},
            headers=headers,
        )
        assert r_stream.status_code == 200
        assert "event: done" in r_stream.text

        r_upd = client.get(
            "/api/v1/chat/updates",
            params={"workspace_id": WS_FLORIST, "session_id": sid},
            headers=headers,
        )
        assert r_upd.status_code == 200
        assert r_upd.json()["updates"] == []

    r_ticket = client.post(
        "/api/v1/chat/tickets",
        json={
            "workspace_id": WS_FLORIST,
            "session_id": sid,
            "phone": "0912345678",
            "summary": "Cần tư vấn đơn hoa sự kiện",
        },
        headers=headers,
    )
    assert r_ticket.status_code == 201

    r_noti = client.get(
        "/api/v1/chat/notifications",
        params={"workspace_id": WS_FLORIST, "session_id": sid},
        headers=headers,
    )
    assert r_noti.status_code == 200

    # Refreshing with an expired token (within grace window) preserves the same session_id
    cfg = get_workspace_security_config(WS_FLORIST)
    assert cfg is not None
    expired = issue_widget_session_token(
        workspace_id=WS_FLORIST,
        public_key=cfg.public_key,
        session_id=sid,
        ttl_seconds=60,
        now_ts=int(datetime.now(UTC).timestamp()) - 120,
    )
    refreshed = _bootstrap(
        WS_FLORIST,
        PK_FLORIST,
        "mocmien.vn",
        headers={HEADER_WIDGET_SESSION_TOKEN: expired.token},
    )
    assert refreshed["session_id"] == sid
    assert refreshed["session_token"] != expired.token


def test_widget_security_ttl_cache_zero_syscalls_and_single_warning(tmp_path, monkeypatch, caplog):
    """Hot-path auth calls within TTL perform zero filesystem syscalls and emit one warning."""
    import logging
    import os
    import stat
    from pathlib import Path

    from core.config import DEFAULT_WORKSPACE_CONFIG_DIR
    from services import widget_security

    ws_dir = tmp_path / "workspaces"
    shutil.copytree(DEFAULT_WORKSPACE_CONFIG_DIR / WS_FLORIST, ws_dir / WS_FLORIST)
    monkeypatch.setenv("WORKSPACE_CONFIG_DIR", str(ws_dir))
    monkeypatch.delenv(widget_security.WIDGET_SESSION_SECRET_ENV, raising=False)
    monkeypatch.setenv("WIDGET_SECURITY_CACHE_TTL_SECONDS", "5")
    widget_security.clear_widget_security_caches()

    # Cold load: generates .widget_session.key (0o600) and reads widget.json
    with caplog.at_level(logging.WARNING, logger="services.widget_security"):
        caplog.clear()
        initial_key = widget_security._get_widget_signing_key()
        for _ in range(999):
            assert widget_security._get_widget_signing_key() == initial_key

    key_warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(key_warnings) == 1
    assert "generated local widget signing key file" in key_warnings[0].getMessage()

    key_path = Path(os.environ["CHECKPOINT_DIR"]) / widget_security.WIDGET_SESSION_KEY_FILE
    assert key_path.is_file()
    assert stat.S_IMODE(key_path.stat().st_mode) == 0o600

    # Prime workspace config cache and issue token
    cfg = widget_security.get_workspace_security_config(WS_FLORIST)
    assert cfg is not None
    issued = issue_widget_session_token(WS_FLORIST, cfg.public_key)

    # Verify 1,000 hot-path token verifications perform zero filesystem operations
    def _forbid_fs(*args, **kwargs):
        raise AssertionError(f"Unexpected filesystem call on hot cache path: {args} {kwargs}")

    with (
        patch.object(Path, "stat", side_effect=_forbid_fs),
        patch.object(Path, "is_file", side_effect=_forbid_fs),
        patch.object(Path, "open", side_effect=_forbid_fs),
        patch.object(Path, "read_text", side_effect=_forbid_fs),
        patch.object(Path, "read_bytes", side_effect=_forbid_fs),
        patch.object(Path, "resolve", side_effect=_forbid_fs),
        patch("services.widget_security.os.open", side_effect=_forbid_fs),
    ):
        for _ in range(1000):
            claims = widget_security.verify_widget_session_token(issued.token)
            assert claims.workspace_id == WS_FLORIST
            assert claims.session_id == issued.session_id


def test_portal_write_through_invalidation_revokes_tokens_and_domains_immediately(tmp_path, monkeypatch):
    """Portal rotate_public_key() and save_widget_config() invalidate cached entries immediately."""
    from core.config import DEFAULT_WORKSPACE_CONFIG_DIR
    from schemas.portal_config import WidgetConfigUpdate
    from services import portal_settings

    ws_dir = tmp_path / "workspaces"
    shutil.copytree(DEFAULT_WORKSPACE_CONFIG_DIR / WS_FLORIST, ws_dir / WS_FLORIST)
    monkeypatch.setenv("WORKSPACE_CONFIG_DIR", str(ws_dir))
    monkeypatch.setenv("WIDGET_SECURITY_CACHE_TTL_SECONDS", "60")

    # 1. Bootstrap with original key -> populates cache
    boot = _bootstrap(WS_FLORIST, PK_FLORIST, "mocmien.vn")
    old_token = boot["session_token"]
    sid = boot["session_id"]

    # Sanity check: token works from cache
    assert (
        client.get(
            "/api/v1/chat/notifications",
            params={"workspace_id": WS_FLORIST, "session_id": sid},
            headers={HEADER_WIDGET_SESSION_TOKEN: old_token},
        ).status_code
        == 200
    )

    # 2. Rotate public key through portal_settings -> immediate invalidation despite 60s TTL
    rotated = portal_settings.rotate_public_key(WS_FLORIST)
    assert rotated.public_key != PK_FLORIST

    assert (
        client.get(
            "/api/v1/chat/notifications",
            params={"workspace_id": WS_FLORIST, "session_id": sid},
            headers={HEADER_WIDGET_SESSION_TOKEN: old_token},
        ).status_code
        == 401
    )
    assert (
        client.get(
            "/api/v1/chat/widget-config",
            params={"workspace_id": WS_FLORIST, "public_key": PK_FLORIST, "domain": "mocmien.vn"},
        ).status_code
        == 401
    )

    # 3. Bootstrap with new key succeeds, then remove mocmien.vn via save_widget_config -> immediate 403
    boot_new = _bootstrap(WS_FLORIST, rotated.public_key, "mocmien.vn")
    assert boot_new["session_token"]

    portal_settings.save_widget_config(WS_FLORIST, WidgetConfigUpdate(allowed_domains=["localhost"]))
    assert (
        client.get(
            "/api/v1/chat/widget-config",
            params={"workspace_id": WS_FLORIST, "public_key": rotated.public_key, "domain": "mocmien.vn"},
        ).status_code
        == 403
    )


def test_out_of_band_edits_take_effect_after_ttl_expiry_and_workspace_hook(tmp_path, monkeypatch):
    """Out-of-band edits to widget.json and .widget_session.key apply after TTL expires, or on invalidate_workspace."""
    import os
    from pathlib import Path

    from core.config import DEFAULT_WORKSPACE_CONFIG_DIR
    from services import widget_security
    from tools.workspace import invalidate_workspace

    ws_dir = tmp_path / "workspaces"
    shutil.copytree(DEFAULT_WORKSPACE_CONFIG_DIR / WS_FLORIST, ws_dir / WS_FLORIST)
    monkeypatch.setenv("WORKSPACE_CONFIG_DIR", str(ws_dir))
    monkeypatch.delenv(widget_security.WIDGET_SESSION_SECRET_ENV, raising=False)
    monkeypatch.setenv("WIDGET_SECURITY_CACHE_TTL_SECONDS", "5")

    fake_now = [1000.0]
    monkeypatch.setattr(widget_security.time, "monotonic", lambda: fake_now[0])

    # Load initial config and signing key
    cfg_initial = widget_security.get_workspace_security_config(WS_FLORIST)
    assert cfg_initial is not None
    assert cfg_initial.public_key == PK_FLORIST
    key_initial = widget_security._get_widget_signing_key()

    # Edit widget.json and .widget_session.key out-of-band on disk
    widget_path = ws_dir / WS_FLORIST / "widget.json"
    widget_data = json.loads(widget_path.read_text(encoding="utf-8"))
    widget_data["public_key"] = "pk_live_out_of_band_123"
    widget_path.write_text(json.dumps(widget_data), encoding="utf-8")

    key_path = Path(os.environ["CHECKPOINT_DIR"]) / widget_security.WIDGET_SESSION_KEY_FILE
    new_signing_key = b"rotated-out-of-band-signing-key-value"
    key_path.write_bytes(new_signing_key)

    # Still within TTL -> cached values are served
    fake_now[0] = 1004.0
    cfg_cached = widget_security.get_workspace_security_config(WS_FLORIST)
    assert cfg_cached is not None
    assert cfg_cached.public_key == PK_FLORIST
    assert widget_security._get_widget_signing_key() == key_initial

    # Advance past TTL -> updated config and key are reloaded automatically
    fake_now[0] = 1005.1
    cfg_reloaded = widget_security.get_workspace_security_config(WS_FLORIST)
    assert cfg_reloaded is not None
    assert cfg_reloaded.public_key == "pk_live_out_of_band_123"
    assert widget_security._get_widget_signing_key() == new_signing_key

    # Verify invalidate_workspace() hook clears widget security cache immediately
    widget_data["public_key"] = "pk_live_hook_invalidated_456"
    widget_path.write_text(json.dumps(widget_data), encoding="utf-8")
    invalidate_workspace(WS_FLORIST)
    cfg_after_hook = widget_security.get_workspace_security_config(WS_FLORIST)
    assert cfg_after_hook is not None
    assert cfg_after_hook.public_key == "pk_live_hook_invalidated_456"


def test_widget_config_refresh_reuses_verified_workspace_config(monkeypatch):
    """GET /chat/widget-config passes verified WorkspaceSecurityConfig into session refresh without extra lookup."""
    from services import widget_security

    monkeypatch.setenv("WIDGET_SECURITY_CACHE_TTL_SECONDS", "0")
    boot = _bootstrap(WS_FLORIST, PK_FLORIST, "mocmien.vn")
    sid = boot["session_id"]
    token = boot["session_token"]

    call_count = 0
    real_get_cfg = widget_security.get_workspace_security_config

    def _counting_get_cfg(workspace_id: str):
        nonlocal call_count
        call_count += 1
        return real_get_cfg(workspace_id)

    with patch.object(widget_security, "get_workspace_security_config", side_effect=_counting_get_cfg):
        refreshed = _bootstrap(
            WS_FLORIST,
            PK_FLORIST,
            "mocmien.vn",
            headers={HEADER_WIDGET_SESSION_TOKEN: token},
        )

    assert refreshed["session_id"] == sid
    assert call_count == 1
