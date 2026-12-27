"""Regression tests for zero-syscall TTL widget security config cache and memoized signing key lookup.

Covers:
1. `get_workspace_security_config()` performs zero `widget.json` reads after warm-up when unchanged.
2. Direct `widget.json` edits (public_key rotation, domain removal) or deletion take effect after TTL expiry.
3. `invalidate_workspace()` clears the widget security config cache immediately via the registered hook.
4. `_get_widget_signing_key()` with `WIDGET_SESSION_SECRET` unset creates `0o600` `.widget_session.key`,
   emits 1 warning over 1,000 calls, and performs zero redundant `os.open` or `read_bytes` calls.
5. Changing `WIDGET_SESSION_SECRET` takes effect immediately; replacing `.widget_session.key` takes effect after TTL
   expiry.
6. `GET /api/v1/chat/widget-config` refresh reuses the verified `WorkspaceSecurityConfig`.

STRICT CONSTRAINT: No regular expressions are used in this test file.
"""

from __future__ import annotations

import json
import logging
import os
import stat
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from api.deps import HEADER_WIDGET_SESSION_TOKEN
from core.exceptions import UnauthorizedError
from main import app
from services import widget_security
from tools.workspace import invalidate_workspace

WS_ID = "cache-test-shop"
PK_INITIAL = "pk_live_cache_test_initial"  # pragma: allowlist secret
PK_ROTATED = "pk_live_cache_test_rotated"  # pragma: allowlist secret

client = TestClient(app)


def _write_widget_json(
    ws_dir: Path,
    *,
    workspace_id: str = WS_ID,
    public_key: str = PK_INITIAL,
    allowed_domains: list[str] | None = None,
) -> Path:
    target_dir = ws_dir / workspace_id
    target_dir.mkdir(parents=True, exist_ok=True)
    path = target_dir / "widget.json"
    payload = {
        "workspace_id": workspace_id,
        "public_key": public_key,
        "allowed_domains": ["shop.example.com"] if allowed_domains is None else allowed_domains,
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _bump_mtime(path: Path, delta_ns: int = 10_000_000) -> None:
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + delta_ns))


def test_workspace_security_config_cached_zero_reads_and_immediate_invalidation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws_dir = tmp_path / "workspaces"
    widget_path = _write_widget_json(ws_dir)
    monkeypatch.setenv("WORKSPACE_CONFIG_DIR", str(ws_dir))
    monkeypatch.setenv(widget_security.WIDGET_SESSION_SECRET_ENV, "test-secret-config-cache")
    monkeypatch.setenv(widget_security.WIDGET_SECURITY_CACHE_TTL_ENV, "5")
    widget_security.clear_widget_security_caches()

    fake_now = [1000.0]
    monkeypatch.setattr(widget_security.time, "monotonic", lambda: fake_now[0])

    read_calls = 0
    original_read_text = Path.read_text

    def _counting_read_text(self: Path, *args, **kwargs) -> str:
        nonlocal read_calls
        if self.name == "widget.json":
            read_calls += 1
        return original_read_text(self, *args, **kwargs)

    with patch.object(Path, "read_text", _counting_read_text):
        first = widget_security.get_workspace_security_config(WS_ID)
        assert first is not None
        assert first.public_key == PK_INITIAL
        assert read_calls == 1

        for _ in range(1000):
            cached = widget_security.get_workspace_security_config(WS_ID)
            assert cached == first
        assert read_calls == 1

        # Issue a token under the initial key, then rotate public_key on disk
        issued = widget_security.issue_widget_session_token(WS_ID, PK_INITIAL)
        assert widget_security.verify_widget_session_token(issued.token).workspace_id == WS_ID

        _write_widget_json(ws_dir, public_key=PK_ROTATED, allowed_domains=["shop.example.com"])
        _bump_mtime(widget_path)
        fake_now[0] += 6.0

        # Next request after TTL expiry reloads and rejects old token with 401
        res_old_token = client.get(
            "/api/v1/chat/notifications",
            params={"workspace_id": WS_ID, "session_id": issued.session_id},
            headers={HEADER_WIDGET_SESSION_TOKEN: issued.token},
        )
        assert res_old_token.status_code == 401
        assert read_calls == 2

        # Removing domain rejects bootstrap with 403 once TTL expires
        _write_widget_json(ws_dir, public_key=PK_ROTATED, allowed_domains=["other.example.com"])
        _bump_mtime(widget_path, delta_ns=20_000_000)
        fake_now[0] += 6.0

        res_removed_domain = client.get(
            "/api/v1/chat/widget-config",
            params={"workspace_id": WS_ID, "public_key": PK_ROTATED, "domain": "shop.example.com"},
        )
        assert res_removed_domain.status_code == 403
        assert read_calls == 3

        # Deleting widget.json evicts cached entry once TTL expires
        widget_path.unlink()
        fake_now[0] += 6.0
        assert widget_security.get_workspace_security_config(WS_ID) is None


def test_invalidate_workspace_hook_clears_widget_security_config_cache(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws_dir = tmp_path / "workspaces"
    _write_widget_json(ws_dir)
    monkeypatch.setenv("WORKSPACE_CONFIG_DIR", str(ws_dir))
    widget_security.clear_widget_security_caches()

    read_calls = 0
    original_read_text = Path.read_text

    def _counting_read_text(self: Path, *args, **kwargs) -> str:
        nonlocal read_calls
        if self.name == "widget.json":
            read_calls += 1
        return original_read_text(self, *args, **kwargs)

    with patch.object(Path, "read_text", _counting_read_text):
        assert widget_security.get_workspace_security_config(WS_ID) is not None
        assert read_calls == 1

        # Cached hit without invalidation
        assert widget_security.get_workspace_security_config(WS_ID) is not None
        assert read_calls == 1

        # Invalidating workspace forces a fresh read even though file stat is unchanged
        invalidate_workspace(WS_ID)
        assert widget_security.get_workspace_security_config(WS_ID) is not None
        assert read_calls == 2


def test_signing_key_memoized_zero_reads_and_single_warning_over_1000_calls(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.delenv(widget_security.WIDGET_SESSION_SECRET_ENV, raising=False)
    monkeypatch.setattr(widget_security, "get_checkpoint_base_dir", lambda: tmp_path)
    widget_security.clear_widget_security_caches()

    key_path = tmp_path / widget_security.WIDGET_SESSION_KEY_FILE
    open_calls = 0
    read_calls = 0
    original_os_open = os.open
    original_read_bytes = Path.read_bytes

    def _counting_os_open(path, *args, **kwargs):
        nonlocal open_calls
        if Path(path).name == widget_security.WIDGET_SESSION_KEY_FILE:
            open_calls += 1
        return original_os_open(path, *args, **kwargs)

    def _counting_read_bytes(self: Path) -> bytes:
        nonlocal read_calls
        if self.name == widget_security.WIDGET_SESSION_KEY_FILE:
            read_calls += 1
        return original_read_bytes(self)

    with (
        patch.object(os, "open", _counting_os_open),
        patch.object(Path, "read_bytes", _counting_read_bytes),
        caplog.at_level(logging.WARNING, logger="services.widget_security"),
    ):
        caplog.clear()
        first_key = widget_security._get_widget_signing_key()
        assert first_key
        assert key_path.is_file()
        assert stat.S_IMODE(key_path.stat().st_mode) == 0o600

        for _ in range(999):
            assert widget_security._get_widget_signing_key() == first_key

    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert "generated local widget signing key file" in warnings[0]
    assert open_calls == 1
    assert read_calls == 0

    # Simulate cold start with an already-existing key file: 1 read, 0 os.open, 1 warning over 1,000 calls
    widget_security.clear_widget_security_caches()
    open_calls = 0
    read_calls = 0
    with (
        patch.object(os, "open", _counting_os_open),
        patch.object(Path, "read_bytes", _counting_read_bytes),
        caplog.at_level(logging.WARNING, logger="services.widget_security"),
    ):
        caplog.clear()
        for _ in range(1000):
            assert widget_security._get_widget_signing_key() == first_key

    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert "using existing local widget signing key file" in warnings[0]
    assert open_calls == 0
    assert read_calls == 1


def test_signing_key_changes_via_env_or_disk_replacement_apply_immediately(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws_dir = tmp_path / "workspaces"
    _write_widget_json(ws_dir)
    monkeypatch.setenv("WORKSPACE_CONFIG_DIR", str(ws_dir))
    monkeypatch.delenv(widget_security.WIDGET_SESSION_SECRET_ENV, raising=False)
    monkeypatch.setenv(widget_security.WIDGET_SECURITY_CACHE_TTL_ENV, "5")
    monkeypatch.setattr(widget_security, "get_checkpoint_base_dir", lambda: tmp_path)
    widget_security.clear_widget_security_caches()

    fake_now = [2000.0]
    monkeypatch.setattr(widget_security.time, "monotonic", lambda: fake_now[0])

    # 1. Sign with generated local key file
    token_file_1 = widget_security.issue_widget_session_token(WS_ID, PK_INITIAL).token
    assert widget_security.verify_widget_session_token(token_file_1).workspace_id == WS_ID

    # 2. Replace .widget_session.key on disk -> old token rejected once TTL expires
    key_path = tmp_path / widget_security.WIDGET_SESSION_KEY_FILE
    key_path.write_bytes(b"replaced-local-signing-key-value-for-test")
    _bump_mtime(key_path)
    fake_now[0] += 6.0
    with pytest.raises(UnauthorizedError):
        widget_security.verify_widget_session_token(token_file_1)

    token_file_2 = widget_security.issue_widget_session_token(WS_ID, PK_INITIAL).token
    assert widget_security.verify_widget_session_token(token_file_2).workspace_id == WS_ID

    # 3. Set WIDGET_SESSION_SECRET -> overrides key file immediately
    monkeypatch.setenv(widget_security.WIDGET_SESSION_SECRET_ENV, "env-secret-v1")
    with pytest.raises(UnauthorizedError):
        widget_security.verify_widget_session_token(token_file_2)

    token_env_1 = widget_security.issue_widget_session_token(WS_ID, PK_INITIAL).token
    assert widget_security.verify_widget_session_token(token_env_1).workspace_id == WS_ID

    # 4. Change WIDGET_SESSION_SECRET -> previous env-signed token rejected immediately
    monkeypatch.setenv(widget_security.WIDGET_SESSION_SECRET_ENV, "env-secret-v2")
    with pytest.raises(UnauthorizedError):
        widget_security.verify_widget_session_token(token_env_1)

    token_env_2 = widget_security.issue_widget_session_token(WS_ID, PK_INITIAL).token
    assert widget_security.verify_widget_session_token(token_env_2).workspace_id == WS_ID


def test_widget_config_refresh_reuses_verified_workspace_security_config(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws_dir = tmp_path / "workspaces"
    _write_widget_json(ws_dir)
    monkeypatch.setenv("WORKSPACE_CONFIG_DIR", str(ws_dir))
    monkeypatch.setenv(widget_security.WIDGET_SESSION_SECRET_ENV, "test-secret-refresh-reuse")
    widget_security.clear_widget_security_caches()

    boot = client.get(
        "/api/v1/chat/widget-config",
        params={"workspace_id": WS_ID, "public_key": PK_INITIAL, "domain": "shop.example.com"},
    )
    assert boot.status_code == 200, boot.text
    prior_sid = boot.json()["session_id"]
    prior_token = boot.json()["session_token"]

    config_lookups = 0
    original_get_config = widget_security.get_workspace_security_config

    def _counting_get_config(workspace_id: str):
        nonlocal config_lookups
        config_lookups += 1
        return original_get_config(workspace_id)

    with patch.object(widget_security, "get_workspace_security_config", side_effect=_counting_get_config):
        refreshed = client.get(
            "/api/v1/chat/widget-config",
            params={"workspace_id": WS_ID, "public_key": PK_INITIAL, "domain": "shop.example.com"},
            headers={HEADER_WIDGET_SESSION_TOKEN: prior_token},
        )

    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.json()["session_id"] == prior_sid
    assert config_lookups == 1
