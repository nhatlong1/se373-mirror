"""Unit tests for SQLite storage telemetry, widget security audit logs, BusinessApiClient, and workspace fallbacks.

STRICT CONSTRAINT: No regular expressions are used in this test file.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import httpx
import pytest
from langchain_core.messages import HumanMessage

from business_api.contract import BusinessMeta
from core.config import DEFAULT_WIDGET_SESSION_TTL_SECONDS
from core.exceptions import ForbiddenError, UnauthorizedError
from core.logging import (
    CorrelationFilter,
    JsonFormatter,
    PiiRedactionFilter,
    bind_workspace_context,
    langfuse_trace_id_var,
)
from memory.customer_profile import CustomerProfile, CustomerProfileStore, CustomerProfileStoreUnavailable
from memory.manager import ConversationMemoryManager
from memory.state import ConversationState
from observability import storage_telemetry as st_mod
from services import widget_security as ws_mod
from services.widget_security import (
    WIDGET_SECURITY_CACHE_TTL_ENV,
    WIDGET_SESSION_TOKEN_TYPE,
    WIDGET_SESSION_TOKEN_VERSION,
    WIDGET_SESSION_TTL_ENV,
    WorkspaceSecurityConfig,
    _b64url_encode,
    _get_widget_signing_key,
    _sign_payload,
    _widget_security_cache_ttl_seconds,
    _widget_session_ttl_seconds,
    clear_widget_security_caches,
    issue_widget_session_token,
    public_key_fingerprint,
    resolve_refreshable_session_id,
    verify_widget_access,
    verify_widget_session_token,
)
from tools import workspace as workspace_mod
from tools.api_client import BusinessApiClient
from tools.confirmation import PendingAction, PendingActionStore, new_action_id


class _SpanRecorder:
    """In-memory spy capturing langfuse_observation and update_langfuse_observation calls."""

    def __init__(self) -> None:
        self.spans: list[dict[str, Any]] = []

    @contextmanager
    def observe(
        self,
        name: str,
        *,
        as_type: str = "span",
        input: Any = None,
        metadata: dict[str, Any] | None = None,
        **kwargs: Any,
    ):
        record: dict[str, Any] = {
            "name": name,
            "as_type": as_type,
            "input": input,
            "metadata": dict(metadata) if metadata else {},
            "updates": [],
        }
        self.spans.append(record)
        yield record

    def update(self, observation: Any, **kwargs: Any) -> None:
        if isinstance(observation, dict):
            observation["updates"].append(dict(kwargs))


@contextmanager
def _bind_langfuse_trace_id(trace_id: str | None):
    token = langfuse_trace_id_var.set(trace_id)
    try:
        yield
    finally:
        langfuse_trace_id_var.reset(token)


def _make_signed_token(payload: Any) -> str:
    encoded = _b64url_encode(
        json.dumps(payload, separators=(",", ":"), sort_keys=True, ensure_ascii=True).encode("utf-8")
    )
    sig = _sign_payload(encoded, _get_widget_signing_key())
    return f"{encoded}.{sig}"


def _assert_no_secret_in_records(records: list[logging.LogRecord], *secrets_to_check: str) -> None:
    formatter = JsonFormatter()
    corr_filter = CorrelationFilter()
    pii_filter = PiiRedactionFilter()
    for rec in records:
        assert corr_filter.filter(rec) is True
        assert pii_filter.filter(rec) is True
        rendered = formatter.format(rec)
        for secret in secrets_to_check:
            if secret:
                assert secret not in rendered


# --------------------------------------------------------------------------- 1. Widget security audit helper


def test_verify_widget_session_token_logs_all_11_failure_paths_without_raw_token(
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("WIDGET_SESSION_SECRET", "unit-test-signing-key-value")  # pragma: allowlist secret
    clear_widget_security_caches()

    ws = "ws-audit-1"
    active_pk = "pk_live_audit_active_12345"  # pragma: allowlist secret
    old_pk = "pk_live_audit_old_99999"  # pragma: allowlist secret
    ws_cfg = WorkspaceSecurityConfig(workspace_id=ws, public_key=active_pk, allowed_domains=["example.com"])
    now = 1_700_000_000

    valid_issued = issue_widget_session_token(ws, active_pk, session_id="wsess-abc123", ttl_seconds=300, now_ts=now)
    payload_part, sig_part = valid_issued.token.split(".", 1)
    tampered_sig = ("A" if sig_part[0] != "A" else "B") + sig_part[1:]
    tampered_token = f"{payload_part}.{tampered_sig}"

    # Branch 4: valid signature over non-JSON base64 payload
    corrupt_encoded = _b64url_encode(b"not-valid-json{{{")
    corrupt_token = f"{corrupt_encoded}.{_sign_payload(corrupt_encoded, _get_widget_signing_key())}"

    # Branch 5: valid signature over non-dict JSON payload
    list_token = _make_signed_token(["not", "a", "dict"])

    # Branch 6: unsupported version/type
    bad_ver_token = _make_signed_token(
        {
            "v": 999,
            "typ": WIDGET_SESSION_TOKEN_TYPE,
            "ws": ws,
            "sid": "wsess-abc123",
            "pkh": public_key_fingerprint(active_pk),
            "iat": now,
            "exp": now + 300,
        }
    )

    # Branch 7: missing required claims
    missing_claims_token = _make_signed_token(
        {
            "v": WIDGET_SESSION_TOKEN_VERSION,
            "typ": WIDGET_SESSION_TOKEN_TYPE,
            "ws": ws,
            "sid": "",
            "pkh": public_key_fingerprint(active_pk),
            "iat": now,
            "exp": now + 300,
        }
    )

    # Branch 8: non-widget session channel (messenger-*)
    messenger_sid_token = _make_signed_token(
        {
            "v": WIDGET_SESSION_TOKEN_VERSION,
            "typ": WIDGET_SESSION_TOKEN_TYPE,
            "ws": ws,
            "sid": "messenger-page1-psid1",
            "pkh": public_key_fingerprint(active_pk),
            "iat": now,
            "exp": now + 300,
        }
    )

    # Branch 9: expired token
    expired_token = issue_widget_session_token(ws, active_pk, session_id="wsess-exp", ttl_seconds=60, now_ts=now).token

    # Branch 10: workspace inactive / not found
    inactive_ws = "ws-nonexistent-audit"
    inactive_token = issue_widget_session_token(
        inactive_ws, active_pk, session_id="wsess-inact", ttl_seconds=300, now_ts=now
    ).token

    # Branch 11: rotated / revoked public key
    revoked_token = issue_widget_session_token(ws, old_pk, session_id="wsess-rev", ttl_seconds=300, now_ts=now).token

    cases: list[tuple[str | None, dict[str, Any], str, list[str]]] = [
        ("not-a-dotted-token", {"workspace_config": ws_cfg}, "token_missing_or_malformed", ["not-a-dotted-token"]),
        ("a.b.c", {"workspace_config": ws_cfg}, "token_invalid_structure", ["a.b.c"]),
        (tampered_token, {"workspace_config": ws_cfg}, "token_invalid_signature", [tampered_token, tampered_sig]),
        (corrupt_token, {"workspace_config": ws_cfg}, "token_corrupted_payload", [corrupt_token]),
        (list_token, {"workspace_config": ws_cfg}, "token_invalid_payload_type", [list_token]),
        (bad_ver_token, {"workspace_config": ws_cfg}, "token_unsupported_version_or_type", [bad_ver_token]),
        (missing_claims_token, {"workspace_config": ws_cfg}, "token_missing_required_claims", [missing_claims_token]),
        (messenger_sid_token, {"workspace_config": ws_cfg}, "token_invalid_session_channel", [messenger_sid_token]),
        (
            expired_token,
            {"workspace_config": ws_cfg, "now_ts": now + 600},
            "token_expired",
            [expired_token],
        ),
        (
            inactive_token,
            {"now_ts": now},
            "token_workspace_inactive",
            [inactive_token],
        ),
        (
            revoked_token,
            {"workspace_config": ws_cfg, "now_ts": now},
            "token_public_key_revoked",
            [revoked_token, active_pk, old_pk],
        ),
    ]

    assert len(cases) == 11
    monkeypatch.setattr(ws_mod, "get_workspace_security_config", lambda wid: None if wid == inactive_ws else ws_cfg)

    with caplog.at_level(logging.WARNING, logger="services.widget_security"):
        for token_val, kwargs, expected_reason, forbidden_strings in cases:
            caplog.clear()
            with pytest.raises(UnauthorizedError):
                verify_widget_session_token(token_val, **kwargs)
            audit_logs = [r for r in caplog.records if getattr(r, "security_event", None) == "widget_token_rejected"]
            assert len(audit_logs) == 1, f"Expected 1 audit log for {expected_reason}, got {len(audit_logs)}"
            assert getattr(audit_logs[0], "reason_code", None) == expected_reason
            _assert_no_secret_in_records(audit_logs, *forbidden_strings)


def test_resolve_refreshable_session_id_logs_invalid_and_cross_workspace_replay(
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("WIDGET_SESSION_SECRET", "unit-test-refresh-key")  # pragma: allowlist secret
    clear_widget_security_caches()

    ws_a = "ws-refresh-a"
    ws_b = "ws-refresh-b"
    pk_a = "pk_live_refresh_a"  # pragma: allowlist secret
    cfg_a = WorkspaceSecurityConfig(workspace_id=ws_a, public_key=pk_a, allowed_domains=["a.example"])
    monkeypatch.setattr(ws_mod, "get_workspace_security_config", lambda wid: cfg_a if wid == ws_a else None)

    valid_a = issue_widget_session_token(ws_a, pk_a, session_id="wsess-replay-1")
    invalid_tok = "bad.token.value"

    with caplog.at_level(logging.WARNING, logger="services.widget_security"):
        # 1. Invalid token dropped
        caplog.clear()
        assert resolve_refreshable_session_id(invalid_tok, ws_a, workspace_config=cfg_a) is None
        dropped = [r for r in caplog.records if getattr(r, "security_event", None) == "widget_refresh_dropped"]
        assert len(dropped) == 1
        assert getattr(dropped[0], "reason_code", None) == "refresh_token_invalid"
        assert getattr(dropped[0], "workspace_id", None) == ws_a
        _assert_no_secret_in_records(caplog.records, invalid_tok)

        # 2. Cross-workspace replay dropped
        caplog.clear()
        assert resolve_refreshable_session_id(valid_a.token, ws_b) is None
        replays = [r for r in caplog.records if getattr(r, "security_event", None) == "widget_refresh_dropped"]
        assert len(replays) == 1
        assert getattr(replays[0], "reason_code", None) == "refresh_cross_workspace_replay"
        assert getattr(replays[0], "workspace_id", None) == ws_b
        assert getattr(replays[0], "token_workspace_id", None) == ws_a
        assert getattr(replays[0], "session_id", None) == "wsess-replay-1"
        _assert_no_secret_in_records(caplog.records, valid_a.token, pk_a)


def test_widget_security_cache_ttl_logs_warning_on_invalid_values(
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with caplog.at_level(logging.WARNING, logger="services.widget_security"):
        for bad_value in ("not-a-float", "-5", "nan"):
            clear_widget_security_caches()
            caplog.clear()
            monkeypatch.setenv(WIDGET_SECURITY_CACHE_TTL_ENV, bad_value)
            ttl = _widget_security_cache_ttl_seconds()
            assert ttl > 0
            cfg_warns = [r for r in caplog.records if getattr(r, "security_event", None) == "widget_config_invalid"]
            assert len(cfg_warns) == 1
            assert getattr(cfg_warns[0], "reason_code", None) == "invalid_cache_ttl_config"
            assert getattr(cfg_warns[0], "env_var", None) == WIDGET_SECURITY_CACHE_TTL_ENV


def test_verify_widget_access_logs_all_four_rejection_paths_without_secrets(
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws_active = "ws-access-audit"
    ws_inactive = "ws-access-inactive"
    active_pk = "pk_live_access_secret_98765"  # pragma: allowlist secret
    wrong_pk = "pk_wrong_access_secret_11111"  # pragma: allowlist secret
    cfg = WorkspaceSecurityConfig(
        workspace_id=ws_active,
        public_key=active_pk,
        allowed_domains=["allowed.example.com"],
    )
    monkeypatch.setattr(ws_mod, "get_workspace_security_config", lambda wid: cfg if wid == ws_active else None)

    with caplog.at_level(logging.WARNING, logger="services.widget_security"):
        # 1. Inactive / missing workspace
        caplog.clear()
        with pytest.raises(ForbiddenError):
            verify_widget_access(ws_inactive, active_pk, "allowed.example.com")
        audit_logs = [r for r in caplog.records if getattr(r, "security_event", None) == "widget_access_rejected"]
        assert len(audit_logs) == 1
        assert getattr(audit_logs[0], "reason_code", None) == "access_workspace_inactive"
        assert getattr(audit_logs[0], "workspace_id", None) == ws_inactive
        _assert_no_secret_in_records(audit_logs, active_pk)

        # 2a. Missing / blank public key
        for missing_key in (None, "", "   "):
            caplog.clear()
            with pytest.raises(UnauthorizedError):
                verify_widget_access(ws_active, missing_key, "allowed.example.com")
            audit_logs = [r for r in caplog.records if getattr(r, "security_event", None) == "widget_access_rejected"]
            assert len(audit_logs) == 1
            assert getattr(audit_logs[0], "reason_code", None) == "access_invalid_public_key"
            assert getattr(audit_logs[0], "workspace_id", None) == ws_active
            assert getattr(audit_logs[0], "public_key_present", None) is False
            _assert_no_secret_in_records(audit_logs, active_pk)

        # 2b. Wrong public key
        caplog.clear()
        with pytest.raises(UnauthorizedError):
            verify_widget_access(ws_active, wrong_pk, "allowed.example.com")
        audit_logs = [r for r in caplog.records if getattr(r, "security_event", None) == "widget_access_rejected"]
        assert len(audit_logs) == 1
        assert getattr(audit_logs[0], "reason_code", None) == "access_invalid_public_key"
        assert getattr(audit_logs[0], "workspace_id", None) == ws_active
        assert getattr(audit_logs[0], "public_key_present", None) is True
        _assert_no_secret_in_records(audit_logs, active_pk, wrong_pk)

        # 3. Missing embed domain
        caplog.clear()
        with pytest.raises(ForbiddenError):
            verify_widget_access(ws_active, active_pk, None)
        audit_logs = [r for r in caplog.records if getattr(r, "security_event", None) == "widget_access_rejected"]
        assert len(audit_logs) == 1
        assert getattr(audit_logs[0], "reason_code", None) == "access_missing_embed_domain"
        assert getattr(audit_logs[0], "workspace_id", None) == ws_active
        _assert_no_secret_in_records(audit_logs, active_pk)

        # 4. Disallowed embed domain (strip scheme, port, path, and query string from logged domain)
        raw_origin = "https://evil.example.org:8443/embed/frame?secret_qp=do_not_log_origin"  # pragma: allowlist secret
        raw_referer = "https://evil.example.org/page?ref_token=do_not_log_referer"  # pragma: allowlist secret
        caplog.clear()
        with pytest.raises(ForbiddenError):
            verify_widget_access(
                ws_active,
                active_pk,
                "allowed.example.com",
                origin_header=raw_origin,
                referer_header=raw_referer,
            )
        audit_logs = [r for r in caplog.records if getattr(r, "security_event", None) == "widget_access_rejected"]
        assert len(audit_logs) == 1
        assert getattr(audit_logs[0], "reason_code", None) == "access_disallowed_embed_domain"
        assert getattr(audit_logs[0], "workspace_id", None) == ws_active
        assert getattr(audit_logs[0], "domain", None) == "evil.example.org"
        _assert_no_secret_in_records(
            audit_logs,
            active_pk,
            raw_origin,
            raw_referer,
            "do_not_log_origin",
            "do_not_log_referer",
            "/embed/frame",
        )

        # Query string directly on host_domain without a slash must also be stripped
        raw_host = "evil-noslash.example.org?token=no_slash_secret_val"  # pragma: allowlist secret
        caplog.clear()
        with pytest.raises(ForbiddenError):
            verify_widget_access(ws_active, active_pk, raw_host)
        audit_logs = [r for r in caplog.records if getattr(r, "security_event", None) == "widget_access_rejected"]
        assert len(audit_logs) == 1
        assert getattr(audit_logs[0], "reason_code", None) == "access_disallowed_embed_domain"
        assert getattr(audit_logs[0], "domain", None) == "evil-noslash.example.org"
        _assert_no_secret_in_records(audit_logs, active_pk, raw_host, "no_slash_secret_val")


def test_widget_session_ttl_logs_warning_on_invalid_values_and_deduplicates(
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with caplog.at_level(logging.WARNING, logger="services.widget_security"):
        # Invalid non-integer and non-positive values emit structured warning once per bad value
        for bad_value in ("not-an-int", "12.5", "0", "-60"):
            clear_widget_security_caches()
            caplog.clear()
            monkeypatch.setenv(WIDGET_SESSION_TTL_ENV, bad_value)
            assert _widget_session_ttl_seconds() == DEFAULT_WIDGET_SESSION_TTL_SECONDS
            # Second call with same bad value must not re-log
            assert _widget_session_ttl_seconds() == DEFAULT_WIDGET_SESSION_TTL_SECONDS
            cfg_warns = [r for r in caplog.records if getattr(r, "security_event", None) == "widget_config_invalid"]
            assert len(cfg_warns) == 1
            assert getattr(cfg_warns[0], "reason_code", None) == "invalid_session_ttl_config"
            assert getattr(cfg_warns[0], "env_var", None) == WIDGET_SESSION_TTL_ENV
            assert getattr(cfg_warns[0], "fallback_seconds", None) == DEFAULT_WIDGET_SESSION_TTL_SECONDS

        # Clearing caches resets dedup state so the same bad value logs again
        clear_widget_security_caches()
        caplog.clear()
        monkeypatch.setenv(WIDGET_SESSION_TTL_ENV, "0")
        assert _widget_session_ttl_seconds() == DEFAULT_WIDGET_SESSION_TTL_SECONDS
        cfg_warns = [r for r in caplog.records if getattr(r, "security_event", None) == "widget_config_invalid"]
        assert len(cfg_warns) == 1

        # Empty or whitespace-only values fall back silently without warning
        for blank_value in ("", "   "):
            clear_widget_security_caches()
            caplog.clear()
            monkeypatch.setenv(WIDGET_SESSION_TTL_ENV, blank_value)
            assert _widget_session_ttl_seconds() == DEFAULT_WIDGET_SESSION_TTL_SECONDS
            assert caplog.records == []

        # Valid positive integer parses cleanly without warning
        clear_widget_security_caches()
        caplog.clear()
        monkeypatch.setenv(WIDGET_SESSION_TTL_ENV, "900")
        assert _widget_session_ttl_seconds() == 900
        assert caplog.records == []


# --------------------------------------------------------------------------- 2. Shared SQLite telemetry


def test_customer_profile_store_emits_spans_retry_warnings_and_exhaustion_error(
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorder = _SpanRecorder()
    monkeypatch.setattr(st_mod, "langfuse_observation", recorder.observe)
    monkeypatch.setattr(st_mod, "update_langfuse_observation", recorder.update)

    store = CustomerProfileStore(db_path=":memory:", max_retries=2, backoff_seconds=0.01, sleep_fn=lambda _: None)
    try:
        with _bind_langfuse_trace_id("trace-customer-profile-test"):
            # 1. Normal save & get emit spans
            recorder.spans.clear()
            profile = CustomerProfile(workspace_id="ws-prof", customer_id="cust-1", full_name="An")
            store.save_profile(profile)
            loaded = store.get_profile("ws-prof", "cust-1")
            assert loaded is not None
            span_names = [s["name"] for s in recorder.spans]
            assert "sqlite.customer_profile.save_profile" in span_names
            assert "sqlite.customer_profile.get_profile" in span_names

            # 2. Transient lock retries succeed and mark span WARNING + emit retry warning log
            recorder.spans.clear()
            calls = {"n": 0}

            def _flaky_op(_conn: sqlite3.Connection) -> str:
                calls["n"] += 1
                if calls["n"] < 2:
                    raise sqlite3.OperationalError("database is locked")
                return "ok"

            with caplog.at_level(logging.DEBUG, logger="memory.customer_profile"):
                caplog.clear()
                assert store._execute_with_retry(_flaky_op, op_name="flaky_read", workspace_id="ws-prof") == "ok"
                retry_warns = [
                    r for r in caplog.records if r.levelno == logging.WARNING and "lock contention" in r.getMessage()
                ]
                assert len(retry_warns) == 1
                assert getattr(retry_warns[0], "store", None) == "customer_profile"
                assert getattr(retry_warns[0], "operation", None) == "flaky_read"
                assert getattr(retry_warns[0], "workspace_id", None) == "ws-prof"
                assert getattr(retry_warns[0], "is_lock_error", None) is True
            assert recorder.spans[-1]["name"] == "sqlite.customer_profile.flaky_read"
            assert recorder.spans[-1]["updates"][-1]["level"] == "WARNING"
            assert recorder.spans[-1]["updates"][-1]["output"]["retries"] == 1

            # 3. Exhausted retries raise CustomerProfileStoreUnavailable + log ERROR + ERROR span
            recorder.spans.clear()

            def _always_locked(_conn: sqlite3.Connection) -> None:
                raise sqlite3.OperationalError("database table is busy")

            with caplog.at_level(logging.WARNING, logger="memory.customer_profile"):
                caplog.clear()
                with pytest.raises(CustomerProfileStoreUnavailable):
                    store._execute_with_retry(_always_locked, op_name="locked_write", workspace_id="ws-prof")
                retry_warns = [r for r in caplog.records if r.levelno == logging.WARNING]
                err_logs = [r for r in caplog.records if r.levelno == logging.ERROR]
                assert len(retry_warns) == 2
                assert len(err_logs) == 1
                assert getattr(err_logs[0], "store", None) == "customer_profile"
                assert getattr(err_logs[0], "operation", None) == "locked_write"
                assert getattr(err_logs[0], "is_lock_error", None) is True
            assert recorder.spans[-1]["updates"][-1]["level"] == "ERROR"
            assert recorder.spans[-1]["updates"][-1]["output"]["ok"] is False
    finally:
        store.close()


def test_conversation_memory_manager_emits_spans_and_logs_sqlite_errors(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorder = _SpanRecorder()
    monkeypatch.setattr(st_mod, "langfuse_observation", recorder.observe)
    monkeypatch.setattr(st_mod, "update_langfuse_observation", recorder.update)

    mgr = ConversationMemoryManager("ws-mem", db_path=tmp_path / "ckpt.db")
    mgr.save_state(
        "conv-1",
        ConversationState(workspace_id="ws-mem", conversation_id="conv-1", turn_count=1),
        messages=[HumanMessage(content="Xin chao")],
    )

    # Clear digest cache to force _get_persisted_digests SQLite read
    mgr._persisted_message_digests.clear()
    recorder.spans.clear()

    with _bind_langfuse_trace_id("trace-conversation-memory-test"):
        cfg = mgr.get_config("conv-1")
        thread_id = str((cfg.get("configurable") or {})["thread_id"])
        digests = mgr._get_persisted_digests(thread_id, cfg)
        assert isinstance(digests, set)
        snap = mgr.load_snapshot("conv-1")
        assert snap.has_state is True

        span_names = [s["name"] for s in recorder.spans]
        assert "sqlite.conversation_memory.get_persisted_digests" in span_names
        assert "sqlite.conversation_memory.load_snapshot" in span_names
        assert all(s["metadata"].get("workspace_id") == "ws-mem" for s in recorder.spans)

        # Simulate SQLite OperationalError on checkpoint read
        failing_cp = MagicMock()
        failing_cp.get_tuple.side_effect = sqlite3.OperationalError("database is locked")
        failing_mgr = ConversationMemoryManager("ws-mem-err", checkpointer=failing_cp)
        recorder.spans.clear()
        with caplog.at_level(logging.ERROR, logger="memory.manager"):
            caplog.clear()
            with pytest.raises(sqlite3.OperationalError):
                failing_mgr.load_snapshot("conv-err")
            err_logs = [r for r in caplog.records if r.levelno == logging.ERROR]
            assert len(err_logs) == 1
            assert getattr(err_logs[0], "store", None) == "conversation_memory"
            assert getattr(err_logs[0], "operation", None) == "load_snapshot"
            assert getattr(err_logs[0], "workspace_id", None) == "ws-mem-err"
            assert getattr(err_logs[0], "is_lock_error", None) is True
        assert recorder.spans[-1]["updates"][-1]["level"] == "ERROR"


def test_pending_action_store_emits_spans_and_logs_lock_errors(
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorder = _SpanRecorder()
    monkeypatch.setattr(st_mod, "langfuse_observation", recorder.observe)
    monkeypatch.setattr(st_mod, "update_langfuse_observation", recorder.update)

    store = PendingActionStore(":memory:")
    try:
        with _bind_langfuse_trace_id("trace-pending-action-test"):
            action = PendingAction(
                action_id=new_action_id(),
                workspace_id="ws-confirm",
                conversation_id="conv-1",
                tool_name="create_booking",
                args={"date": "2026-12-28"},
                summary="Dat lich",
                proposed_turn=1,
                proposed_at=datetime.now(UTC),
            )
            store.save(action)
            loaded = store.get(action.action_id)
            assert loaded is not None
            updated = action.model_copy(update={"status": "confirmed"})
            assert store.transition(updated, "pending") is True
            assert len(store.history("ws-confirm", "conv-1")) == 1
            assert store.latest("ws-confirm", "conv-1") is not None

            span_names = [s["name"] for s in recorder.spans]
            assert span_names == [
                "sqlite.pending_actions.save",
                "sqlite.pending_actions.get",
                "sqlite.pending_actions.transition",
                "sqlite.pending_actions.history",
                "sqlite.pending_actions.latest",
            ]
            get_span = recorder.spans[1]
            assert get_span["name"] == "sqlite.pending_actions.get"
            assert get_span["updates"][-1]["metadata"]["workspace_id"] == "ws-confirm"

            # Simulate SQLite lock error
            mock_db = MagicMock()
            mock_db.__enter__.return_value = mock_db
            mock_db.execute.side_effect = sqlite3.OperationalError("database is locked")
            store._db = mock_db  # type: ignore[assignment]
            recorder.spans.clear()
            with caplog.at_level(logging.ERROR, logger="tools.confirmation"):
                caplog.clear()
                with pytest.raises(sqlite3.OperationalError):
                    store.save(action)
                err_logs = [r for r in caplog.records if r.levelno == logging.ERROR]
                assert len(err_logs) == 1
                assert getattr(err_logs[0], "store", None) == "pending_actions"
                assert getattr(err_logs[0], "operation", None) == "save"
                assert getattr(err_logs[0], "workspace_id", None) == "ws-confirm"
                assert getattr(err_logs[0], "is_lock_error", None) is True
            assert recorder.spans[-1]["updates"][-1]["level"] == "ERROR"
    finally:
        if isinstance(store._db, sqlite3.Connection):
            store.close()


def test_sqlite_operation_span_skips_orphan_spans_without_trace_but_keeps_logs(
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorder = _SpanRecorder()
    monkeypatch.setattr(st_mod, "langfuse_observation", recorder.observe)
    monkeypatch.setattr(st_mod, "update_langfuse_observation", recorder.update)
    monkeypatch.setattr(st_mod, "has_active_langfuse_trace", lambda: False)

    op_logger = logging.getLogger("observability.storage_telemetry.test_orphan")
    with _bind_langfuse_trace_id(None):
        with caplog.at_level(logging.DEBUG, logger=op_logger.name):
            caplog.clear()
            with st_mod.sqlite_operation_span(
                "customer_profile", "get_profile", workspace_id="ws-orphan", op_logger=op_logger
            ):
                pass
            debug_logs = [r for r in caplog.records if r.levelno == logging.DEBUG]
            assert len(debug_logs) == 1
            assert getattr(debug_logs[0], "workspace_id", None) == "ws-orphan"
            assert recorder.spans == []

            caplog.clear()
            with pytest.raises(sqlite3.OperationalError):
                with st_mod.sqlite_operation_span(
                    "customer_profile",
                    "delete_profile",
                    workspace_id="ws-orphan",
                    op_logger=op_logger,
                ):
                    raise sqlite3.OperationalError("database is locked")
            err_logs = [r for r in caplog.records if r.levelno == logging.ERROR]
            assert len(err_logs) == 1
            assert getattr(err_logs[0], "workspace_id", None) == "ws-orphan"
            assert getattr(err_logs[0], "is_lock_error", None) is True
            assert recorder.spans == []


def test_sqlite_operation_span_treats_whitespace_trace_id_as_absent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorder = _SpanRecorder()
    active_trace_checks = {"count": 0}

    def _no_active_trace() -> bool:
        active_trace_checks["count"] += 1
        return False

    monkeypatch.setattr(st_mod, "langfuse_observation", recorder.observe)
    monkeypatch.setattr(st_mod, "update_langfuse_observation", recorder.update)
    monkeypatch.setattr(st_mod, "has_active_langfuse_trace", _no_active_trace)

    with _bind_langfuse_trace_id("   \t\n  "):
        with st_mod.sqlite_operation_span("conversation_memory", "load_snapshot", workspace_id="ws-blank"):
            pass

    assert active_trace_checks["count"] == 1
    assert recorder.spans == []


def test_sqlite_operation_span_emits_on_active_trace_and_short_circuits_ambient_trace_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorder = _SpanRecorder()
    active_trace_checks = {"count": 0}

    def _active_trace() -> bool:
        active_trace_checks["count"] += 1
        return True

    monkeypatch.setattr(st_mod, "langfuse_observation", recorder.observe)
    monkeypatch.setattr(st_mod, "update_langfuse_observation", recorder.update)
    monkeypatch.setattr(st_mod, "has_active_langfuse_trace", _active_trace)

    # 1. Active Langfuse trace without ambient langfuse_trace_id_var emits span
    with _bind_langfuse_trace_id(None):
        with st_mod.sqlite_operation_span("customer_profile", "get_profile", workspace_id="ws-active"):
            pass
    assert active_trace_checks["count"] == 1
    assert [s["name"] for s in recorder.spans] == ["sqlite.customer_profile.get_profile"]

    # 2. Non-empty ambient langfuse_trace_id_var emits span without calling has_active_langfuse_trace()
    recorder.spans.clear()
    active_trace_checks["count"] = 0
    with _bind_langfuse_trace_id("trace-ambient-123"):
        with st_mod.sqlite_operation_span("customer_profile", "save_profile", workspace_id="ws-ambient"):
            pass
    assert active_trace_checks["count"] == 0
    assert [s["name"] for s in recorder.spans] == ["sqlite.customer_profile.save_profile"]


def test_sqlite_operation_span_syncs_post_yield_workspace_id_on_success_and_error(
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorder = _SpanRecorder()
    monkeypatch.setattr(st_mod, "langfuse_observation", recorder.observe)
    monkeypatch.setattr(st_mod, "update_langfuse_observation", recorder.update)

    op_logger = logging.getLogger("observability.storage_telemetry.test_ws_sync")
    with _bind_langfuse_trace_id("trace-ws-sync"):
        # 1. Success path: workspace_id assigned inside with-block appears in final span metadata and debug log
        with caplog.at_level(logging.DEBUG, logger=op_logger.name):
            caplog.clear()
            with st_mod.sqlite_operation_span("pending_actions", "get", op_logger=op_logger) as telemetry:
                telemetry.workspace_id = "ws-post-ok"
            debug_logs = [r for r in caplog.records if r.levelno == logging.DEBUG]
            assert len(debug_logs) == 1
            assert getattr(debug_logs[0], "workspace_id", None) == "ws-post-ok"
        assert recorder.spans[-1]["metadata"].get("workspace_id") is None
        assert recorder.spans[-1]["updates"][-1]["metadata"]["workspace_id"] == "ws-post-ok"
        assert recorder.spans[-1]["updates"][-1]["output"]["ok"] is True

        # 2. Error path: workspace_id assigned before raising appears in final span metadata and error log
        recorder.spans.clear()
        with caplog.at_level(logging.ERROR, logger=op_logger.name):
            caplog.clear()
            with pytest.raises(RuntimeError) as exc_info:
                with st_mod.sqlite_operation_span("pending_actions", "get", op_logger=op_logger) as telemetry:
                    telemetry.workspace_id = "ws-post-err"
                    raise RuntimeError("boom")
            assert str(exc_info.value) == "boom"
            err_logs = [r for r in caplog.records if r.levelno == logging.ERROR]
            assert len(err_logs) == 1
            assert getattr(err_logs[0], "workspace_id", None) == "ws-post-err"
        assert recorder.spans[-1]["metadata"].get("workspace_id") is None
        assert recorder.spans[-1]["updates"][-1]["metadata"]["workspace_id"] == "ws-post-err"
        assert recorder.spans[-1]["updates"][-1]["level"] == "ERROR"
        assert recorder.spans[-1]["updates"][-1]["output"]["ok"] is False


# --------------------------------------------------------------------------- 3. BusinessApiClient logging


def test_business_api_client_sync_logs_workspace_clean_path_retry_extra_and_bad_2xx_json(
    caplog: pytest.LogCaptureFixture,
) -> None:
    secret_query = "phone=0912345678&token=super_secret_qp"  # pragma: allowlist secret
    raw_path = f"/orders/lookup?{secret_query}"
    calls = {"n": 0}

    def _handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            raise httpx.ReadTimeout("slow", request=request)
        if calls["n"] == 2:
            return httpx.Response(503, json={"detail": "busy"})
        return httpx.Response(200, text="<html>not-json</html>", headers={"content-type": "text/html"})

    client = BusinessApiClient(
        "http://mock",
        max_retries=2,
        http_client=httpx.Client(base_url="http://mock", transport=httpx.MockTransport(_handler)),
        sleep=lambda _: None,
        workspace_id="ws-api-sync",
    )
    try:
        with caplog.at_level(logging.INFO, logger="tools.api_client"):
            caplog.clear()
            resp = client.get(raw_path)
            assert resp.ok is True
            assert resp.data is None
            assert resp.status_code == 200
            assert resp.attempts == 3

            # All records must carry workspace_id and clean_path, never the raw query string
            assert len(caplog.records) >= 4
            for rec in caplog.records:
                assert secret_query not in rec.getMessage()
                assert "super_secret_qp" not in rec.getMessage()
                assert getattr(rec, "workspace_id", None) == "ws-api-sync"
                assert getattr(rec, "http_path", None) == "/orders/lookup"

            # Retry warnings have structured extra
            retry_warns = [r for r in caplog.records if r.levelno == logging.WARNING and "retrying" in r.getMessage()]
            assert len(retry_warns) == 2
            assert getattr(retry_warns[0], "attempt", None) == 1
            assert getattr(retry_warns[0], "retry_reason", None) is not None
            assert getattr(retry_warns[1], "status_code", None) == 503
            assert getattr(retry_warns[1], "retry_reason", None) == "retryable_http_status"

            # Malformed 2xx JSON warning emitted without body leak
            json_warns = [r for r in caplog.records if "non-JSON 2xx" in r.getMessage()]
            assert len(json_warns) == 1
            assert "<html>not-json</html>" not in json_warns[0].getMessage()
            assert getattr(json_warns[0], "status_code", None) == 200
            assert getattr(json_warns[0], "content_type", None) == "text/html"
    finally:
        client.close()


@pytest.mark.asyncio
async def test_business_api_client_async_logs_workspace_clean_path_retry_extra_and_bad_2xx_json(
    caplog: pytest.LogCaptureFixture,
) -> None:
    secret_query = "api_key=leak_me_not"  # pragma: allowlist secret
    raw_path = f"/bookings/check?{secret_query}"
    calls = {"n": 0}

    async def _handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            raise httpx.ConnectError("refused", request=request)
        if calls["n"] == 2:
            return httpx.Response(502, json={"detail": "bad gateway"})
        return httpx.Response(200, text="plain-text-ok", headers={"content-type": "text/plain"})

    async def _no_sleep(_seconds: float) -> None:
        return None

    client = BusinessApiClient(
        "http://mock",
        max_retries=2,
        async_http_client=httpx.AsyncClient(base_url="http://mock", transport=httpx.MockTransport(_handler)),
        async_sleep=_no_sleep,
        workspace_id="ws-api-async",
    )
    try:
        with caplog.at_level(logging.INFO, logger="tools.api_client"):
            caplog.clear()
            resp = await client.aget(raw_path)
            assert resp.ok is True
            assert resp.data is None
            assert resp.attempts == 3

            for rec in caplog.records:
                assert secret_query not in rec.getMessage()
                assert getattr(rec, "workspace_id", None) == "ws-api-async"
                assert getattr(rec, "http_path", None) == "/bookings/check"

            retry_warns = [r for r in caplog.records if r.levelno == logging.WARNING and "retrying" in r.getMessage()]
            assert len(retry_warns) == 2
            assert getattr(retry_warns[0], "retry_reason", None) is not None
            assert getattr(retry_warns[1], "status_code", None) == 502

            json_warns = [r for r in caplog.records if "non-JSON 2xx" in r.getMessage()]
            assert len(json_warns) == 1
            assert "plain-text-ok" not in json_warns[0].getMessage()
    finally:
        await client.aclose()


# ----------------------------------------------------------------------- 4. Workspace fallback & parse error logging


def test_workspace_logs_degraded_fallbacks_and_local_parse_errors_with_workspace_id(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("WORKSPACE_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("WORKSPACE_API_URLS", "")

    ws_parse = "ws-parse-err"
    ws_dir = tmp_path / ws_parse
    ws_dir.mkdir(parents=True)
    (ws_dir / "meta.json").write_text("{corrupt-json", encoding="utf-8")
    (ws_dir / "widget.json").write_text("{corrupt-widget", encoding="utf-8")
    workspace_mod.invalidate_workspace(ws_parse)

    with caplog.at_level(logging.WARNING, logger="tools.workspace"):
        # 1. _local_meta parse failure + minimal_meta parse failure + load_workspace offline minimal_meta fallback
        caplog.clear()
        ws_obj = workspace_mod.load_workspace(ws_parse, refresh=True)
        assert ws_obj.meta.workspace_id == ws_parse
        assert ws_obj.meta.name == ws_parse

        meta_parse_warns = [r for r in caplog.records if getattr(r, "fallback_file", None) == "meta.json"]
        widget_parse_warns = [r for r in caplog.records if getattr(r, "fallback_file", None) == "widget.json"]
        minimal_fallback_warns = [
            r
            for r in caplog.records
            if getattr(r, "fallback_mode", None) == "minimal_meta"
            and getattr(r, "reason", None) == "business_api_url_missing"
        ]
        assert len(meta_parse_warns) == 1
        assert getattr(meta_parse_warns[0], "workspace_id", None) == ws_parse
        assert len(widget_parse_warns) == 1
        assert getattr(widget_parse_warns[0], "workspace_id", None) == ws_parse
        assert len(minimal_fallback_warns) == 1
        assert getattr(minimal_fallback_warns[0], "workspace_id", None) == ws_parse

        # 2. Valid local meta.json with no business_api_url -> degraded offline local_meta warning
        ws_offline = "ws-offline-local"
        ws_offline_dir = tmp_path / ws_offline
        ws_offline_dir.mkdir(parents=True)
        valid_meta = BusinessMeta(
            workspace_id=ws_offline,
            name="Offline Shop",
            industry="Retail",
            order=None,
            booking=None,
            stock=None,
            request_types=[],
        )
        (ws_offline_dir / "meta.json").write_text(valid_meta.model_dump_json(), encoding="utf-8")
        workspace_mod.invalidate_workspace(ws_offline)

        caplog.clear()
        ws_off_obj = workspace_mod.load_workspace(ws_offline, refresh=True)
        assert ws_off_obj.meta.name == "Offline Shop"
        offline_local_warns = [
            r
            for r in caplog.records
            if getattr(r, "fallback_mode", None) == "local_meta"
            and getattr(r, "reason", None) == "business_api_url_missing"
        ]
        assert len(offline_local_warns) == 1
        assert getattr(offline_local_warns[0], "workspace_id", None) == ws_offline

        # 3. Configured business_api_url where /meta fails -> degraded fallback to local meta.json
        monkeypatch.setattr(workspace_mod, "resolve_workspace_url", lambda wid: "http://mock-down.invalid")
        monkeypatch.setattr(
            workspace_mod,
            "api_client_for",
            lambda wid, url: BusinessApiClient(
                url,
                max_retries=0,
                http_client=httpx.Client(
                    base_url=url,
                    transport=httpx.MockTransport(lambda req: httpx.Response(503)),
                ),
                workspace_id=wid,
            ),
        )
        workspace_mod.invalidate_workspace(ws_offline)
        caplog.clear()
        ws_degraded = workspace_mod.load_workspace(ws_offline, refresh=True)
        assert ws_degraded.meta.name == "Offline Shop"
        api_fail_warns = [
            r
            for r in caplog.records
            if getattr(r, "fallback_mode", None) == "local_meta" and getattr(r, "reason", None) == "meta_api_failed"
        ]
        assert len(api_fail_warns) == 1
        assert getattr(api_fail_warns[0], "workspace_id", None) == ws_offline

        # Verify CorrelationFilter + PiiRedactionFilter compatibility with ambient workspace context
        with bind_workspace_context(ws_offline):
            _assert_no_secret_in_records(caplog.records)
