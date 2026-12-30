"""Unit and integration tests for structured stdlib logging, contextvars, and PII redaction."""

from __future__ import annotations

import io
import json
import logging
import os
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from core.config import LogFormat, load_settings
from core.exceptions import AppException, NotFoundError, register_exception_handlers
from core.logging import (
    _MANAGED_HANDLER_ATTR,
    CorrelationFilter,
    JsonFormatter,
    PiiRedactionFilter,
    TextFormatter,
    langfuse_trace_id_var,
    request_id_var,
    setup_logging,
    trace_id_var,
    workspace_id_var,
)
from core.middleware import (
    HEADER_REQUEST_ID,
    HEADER_WORKSPACE_ID,
    AccessLogMiddleware,
    RequestIDMiddleware,
)
from security.constants import (
    REDACTED_CARD,
    REDACTED_CCCD,
    REDACTED_EMAIL,
    REDACTED_PHONE,
    REDACTED_SECRET,
)
from services.auth import AuthService

BASE_VALID_OPENAI_ENV = {
    "APP_NAME": "BizCare API",
    "APP_VERSION": "0.1.0",
    "APP_PORT": "8000",
    "QDRANT_URL": "http://127.0.0.1:6333",
    "QDRANT_API_KEY": "test-qdrant-key",  # pragma: allowlist secret
    "FS_S3_ENDPOINT": "http://127.0.0.1:8333",
    "FS_S3_REGION": "us-east-1",
    "SEAWEEDFS_ACCESS_KEY": "test-seaweedfs-access",
    "SEAWEEDFS_SECRET_KEY": "test-seaweedfs-secret",  # pragma: allowlist secret
    "EMBEDDING_ENDPOINT": "http://127.0.0.1:9379/v1",
    "EMBEDDING_MODEL": "test-embed-model",
    "MODEL_PROVIDER": "openai",
    "MODEL_ID": "test-model-id",
    "OPENAI_API_KEY": "test-openai-key",  # pragma: allowlist secret
    "OPENAI_BASE_URL": "http://127.0.0.1:11434/v1",
}


@pytest.fixture
def restore_logging():
    """Snapshot and restore root and configured logger state around logging tests."""
    root = logging.getLogger()
    orig_level = root.level
    orig_handlers = list(root.handlers)
    tracked_names = ("uvicorn", "uvicorn.error", "uvicorn.access", "httpx", "httpcore", "urllib3", "qdrant_client")
    orig_levels = {name: logging.getLogger(name).level for name in tracked_names}
    uvicorn_names = ("uvicorn", "uvicorn.error", "uvicorn.access")
    orig_uvicorn_propagate = {name: logging.getLogger(name).propagate for name in uvicorn_names}
    orig_uvicorn_handlers = {name: list(logging.getLogger(name).handlers) for name in uvicorn_names}
    try:
        yield
    finally:
        root.setLevel(orig_level)
        root.handlers.clear()
        for h in orig_handlers:
            root.addHandler(h)
        for name, lvl in orig_levels.items():
            logging.getLogger(name).setLevel(lvl)
        for name in uvicorn_names:
            uv_logger = logging.getLogger(name)
            uv_logger.propagate = orig_uvicorn_propagate[name]
            uv_logger.handlers.clear()
            for h in orig_uvicorn_handlers[name]:
                uv_logger.addHandler(h)


# ---------------------------------------------------------------------------
# Requirement 1: Settings log_level & log_format defaults and validation
# ---------------------------------------------------------------------------


def test_settings_log_defaults_by_environment_and_debug():
    """Verify log_level and log_format defaults across development, staging, production, and debug."""
    # Development default: INFO + text
    with patch.dict(os.environ, BASE_VALID_OPENAI_ENV, clear=True):
        s = load_settings()
        assert s.log_level == "INFO"
        assert s.log_format == LogFormat.TEXT

    # Development with APP_DEBUG=true and LOG_LEVEL unset -> DEBUG
    env_debug = {**BASE_VALID_OPENAI_ENV, "APP_DEBUG": "true"}
    with patch.dict(os.environ, env_debug, clear=True):
        s = load_settings()
        assert s.debug is True
        assert s.log_level == "DEBUG"
        assert s.log_format == LogFormat.TEXT

    # Explicit LOG_LEVEL overrides APP_DEBUG=true
    env_override = {**BASE_VALID_OPENAI_ENV, "APP_DEBUG": "true", "LOG_LEVEL": "WARNING"}
    with patch.dict(os.environ, env_override, clear=True):
        s = load_settings()
        assert s.debug is True
        assert s.log_level == "WARNING"

    # Staging & production default to JSON
    for app_env in ("staging", "production"):
        env_prod = {**BASE_VALID_OPENAI_ENV, "APP_ENV": app_env}
        with patch.dict(os.environ, env_prod, clear=True):
            s = load_settings()
            assert s.log_format == LogFormat.JSON
            assert s.log_level == "INFO"

    # Explicit LOG_FORMAT=text overrides production default
    env_prod_text = {**BASE_VALID_OPENAI_ENV, "APP_ENV": "production", "LOG_FORMAT": "TEXT", "LOG_LEVEL": "debug"}
    with patch.dict(os.environ, env_prod_text, clear=True):
        s = load_settings()
        assert s.log_format == LogFormat.TEXT
        assert s.log_level == "DEBUG"

    # Blank LOG_FORMAT and LOG_LEVEL (e.g. from Compose ${LOG_FORMAT:-}) fall back to defaults
    env_prod_blank = {**BASE_VALID_OPENAI_ENV, "APP_ENV": "production", "LOG_FORMAT": "", "LOG_LEVEL": "   "}
    with patch.dict(os.environ, env_prod_blank, clear=True):
        s = load_settings()
        assert s.log_format == LogFormat.JSON
        assert s.log_level == "INFO"


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("LOG_LEVEL", "VERBOSE"),
        ("LOG_FORMAT", "xml"),
    ],
)
def test_settings_rejects_invalid_log_level_or_format(key: str, value: str):
    """Invalid non-empty LOG_LEVEL or LOG_FORMAT fails fast at startup."""
    env = {**BASE_VALID_OPENAI_ENV, key: value}
    with patch.dict(os.environ, env, clear=True), pytest.raises(ValidationError):
        load_settings()


# ---------------------------------------------------------------------------
# Requirement 2 & 3: JSON/Text formatting, contextvars, and idempotency
# ---------------------------------------------------------------------------


def test_json_formatter_emits_single_line_json_with_correlation_fields(restore_logging):
    """LOG_FORMAT=json emits valid single-line JSON with all required correlation fields."""
    buf = io.StringIO()
    with patch("sys.stdout", buf):
        setup_logging(level="INFO", log_format="json")
        req_tok = request_id_var.set("req-json-01")
        ws_tok = workspace_id_var.set("ws-alpha")
        tr_tok = trace_id_var.set("trace-xyz")
        try:
            logging.getLogger("bizcare.test.json").info("hello\nworld", extra={"custom_field": "ok"})
        finally:
            trace_id_var.reset(tr_tok)
            workspace_id_var.reset(ws_tok)
            request_id_var.reset(req_tok)

    lines = [line for line in buf.getvalue().splitlines() if line.strip()]
    assert len(lines) == 1
    payload = json.loads(lines[0])
    assert payload["level"] == "INFO"
    assert payload["logger"] == "bizcare.test.json"
    assert payload["message"] == "hello\nworld"
    assert payload["request_id"] == "req-json-01"
    assert payload["workspace_id"] == "ws-alpha"
    assert payload["trace_id"] == "trace-xyz"
    assert payload["langfuse_trace_id"] is None
    assert payload["custom_field"] == "ok"
    assert payload["timestamp"].endswith("Z")


def test_json_and_text_formatters_emit_langfuse_trace_id_when_set_and_handle_unset(restore_logging):
    """JsonFormatter and TextFormatter emit langfuse_trace_id when bound and omit/null it when unset."""
    lf_id = "0123456789abcdef0123456789abcdef"

    # JSON formatter: set and unset
    buf_json = io.StringIO()
    with patch("sys.stdout", buf_json):
        setup_logging(level="INFO", log_format="json")
        test_logger = logging.getLogger("bizcare.test.langfuse.json")
        tr_tok = trace_id_var.set("run-raw-123")
        lf_tok = langfuse_trace_id_var.set(lf_id)
        try:
            test_logger.info("with langfuse id")
        finally:
            langfuse_trace_id_var.reset(lf_tok)
            trace_id_var.reset(tr_tok)
        test_logger.info("without langfuse id")

    json_lines = [json.loads(line) for line in buf_json.getvalue().splitlines() if line.strip()]
    assert len(json_lines) == 2
    assert json_lines[0]["trace_id"] == "run-raw-123"
    assert json_lines[0]["langfuse_trace_id"] == lf_id
    assert json_lines[1]["trace_id"] is None
    assert json_lines[1]["langfuse_trace_id"] is None

    # Text formatter: set and unset
    buf_text = io.StringIO()
    with patch("sys.stdout", buf_text):
        setup_logging(level="INFO", log_format="text")
        test_logger = logging.getLogger("bizcare.test.langfuse.text")
        tr_tok = trace_id_var.set("run-raw-456")
        lf_tok = langfuse_trace_id_var.set(lf_id)
        try:
            test_logger.info("text with langfuse id")
        finally:
            langfuse_trace_id_var.reset(lf_tok)
            trace_id_var.reset(tr_tok)
        test_logger.info("text without langfuse id")

    text_lines = [line for line in buf_text.getvalue().splitlines() if line.strip()]
    assert len(text_lines) == 2
    assert "trace_id=run-raw-456" in text_lines[0]
    assert f"langfuse_trace_id={lf_id}" in text_lines[0]
    assert "langfuse_trace_id=" not in text_lines[1]


def test_text_formatter_respects_log_level_independent_of_debug(restore_logging):
    """LOG_FORMAT=text emits readable text and respects explicit LOG_LEVEL even when debug=True."""
    buf = io.StringIO()
    with patch("sys.stdout", buf):
        setup_logging(debug=True, level="WARNING", log_format="text")
        test_logger = logging.getLogger("bizcare.test.text")
        test_logger.debug("should not appear debug")
        test_logger.info("should not appear info")
        req_tok = request_id_var.set("req-text-99")
        try:
            test_logger.warning("disk almost full")
        finally:
            request_id_var.reset(req_tok)

    output = buf.getvalue()
    assert "should not appear" not in output
    assert "[WARNING]" in output
    assert "bizcare.test.text" in output
    assert "request_id=req-text-99" in output
    assert "disk almost full" in output


def test_setup_logging_is_idempotent_and_configures_third_party_loggers(restore_logging):
    """Repeated setup_logging calls leave exactly one managed StreamHandler and clamp noisy loggers."""
    setup_logging(level="INFO", log_format="json")
    setup_logging(level="INFO", log_format="text")
    setup_logging(level="INFO", log_format="json")

    root = logging.getLogger()
    managed = [h for h in root.handlers if getattr(h, _MANAGED_HANDLER_ATTR, False)]
    assert len(managed) == 1
    assert isinstance(managed[0].formatter, JsonFormatter)

    # uvicorn.access propagation disabled
    uvicorn_access = logging.getLogger("uvicorn.access")
    assert uvicorn_access.propagate is False
    assert uvicorn_access.handlers == []

    # Noisy third-party loggers clamped to WARNING at INFO
    for name in ("httpx", "httpcore", "urllib3", "qdrant_client"):
        assert logging.getLogger(name).level == logging.WARNING

    # Unclamped (NOTSET) when LOG_LEVEL=DEBUG
    setup_logging(level="DEBUG", log_format="text")
    managed = [h for h in root.handlers if getattr(h, _MANAGED_HANDLER_ATTR, False)]
    assert len(managed) == 1
    assert isinstance(managed[0].formatter, TextFormatter)
    for name in ("httpx", "httpcore", "urllib3", "qdrant_client"):
        assert logging.getLogger(name).level == logging.NOTSET


# ---------------------------------------------------------------------------
# Requirement 4: Contextvars propagation and isolation in RequestIDMiddleware
# ---------------------------------------------------------------------------


def test_request_id_and_workspace_contextvars_propagate_and_reset(restore_logging):
    """Downstream service logs automatically receive request_id/workspace_id and reset after request."""
    app = FastAPI()
    app.add_middleware(AccessLogMiddleware)
    app.add_middleware(RequestIDMiddleware)
    service_logger = logging.getLogger("bizcare.downstream.service")

    @app.get("/work")
    def do_work():
        service_logger.info("processing order in downstream service")
        return {"ok": True}

    @app.get("/boom")
    def do_boom():
        service_logger.warning("about to fail")
        raise RuntimeError("boom")

    buf = io.StringIO()
    with patch("sys.stdout", buf):
        setup_logging(level="INFO", log_format="json")
        client = TestClient(app, raise_server_exceptions=False)
        res = client.get(
            "/work",
            headers={HEADER_REQUEST_ID: "req-corr-777", HEADER_WORKSPACE_ID: "ws-shop-1"},
        )
        assert res.status_code == 200
        # Contextvars must be cleanly reset after request finishes
        assert request_id_var.get() is None
        assert workspace_id_var.get() is None

        res_err = client.get(
            "/boom",
            headers={HEADER_REQUEST_ID: "req-err-888", HEADER_WORKSPACE_ID: "ws-shop-2"},
        )
        assert res_err.status_code == 500
        # Contextvars must also reset cleanly after unhandled exception
        assert request_id_var.get() is None
        assert workspace_id_var.get() is None

    records = [json.loads(line) for line in buf.getvalue().splitlines() if line.strip()]
    service_records = [r for r in records if r["logger"] == "bizcare.downstream.service"]
    assert len(service_records) == 2
    assert service_records[0]["request_id"] == "req-corr-777"
    assert service_records[0]["workspace_id"] == "ws-shop-1"
    assert service_records[1]["request_id"] == "req-err-888"
    assert service_records[1]["workspace_id"] == "ws-shop-2"

    # Both /work (200) and /boom (500) emit structured access logs from core.middleware; zero uvicorn.access entries
    access_records = [r for r in records if r["logger"] == "core.middleware"]
    uvicorn_records = [r for r in records if r["logger"] == "uvicorn.access"]
    assert len(access_records) == 2
    assert access_records[0]["request_id"] == "req-corr-777"
    assert "GET /work -> 200" in access_records[0]["message"]
    assert access_records[1]["request_id"] == "req-err-888"
    assert "GET /boom -> 500" in access_records[1]["message"]
    assert uvicorn_records == []


def test_setup_logging_routes_uvicorn_and_uvicorn_error_to_json_stdout_with_pii_redaction(restore_logging):
    """setup_logging clears uvicorn and uvicorn.error handlers, enables propagation, and redacts PII on stdout."""
    stderr_buf = io.StringIO()
    uvicorn_logger = logging.getLogger("uvicorn")
    uvicorn_error_logger = logging.getLogger("uvicorn.error")
    uvicorn_access_logger = logging.getLogger("uvicorn.access")

    # Simulate Uvicorn's default log_config before lifespan calls setup_logging()
    uvicorn_logger.handlers = [logging.StreamHandler(stderr_buf)]
    uvicorn_logger.setLevel(logging.INFO)
    uvicorn_logger.propagate = False
    uvicorn_error_logger.handlers = [logging.StreamHandler(stderr_buf)]
    uvicorn_error_logger.setLevel(logging.INFO)
    uvicorn_error_logger.propagate = False
    uvicorn_access_logger.handlers = [logging.StreamHandler(stderr_buf)]
    uvicorn_access_logger.propagate = True

    stdout_buf = io.StringIO()
    with patch("sys.stdout", stdout_buf):
        setup_logging(level="INFO", log_format="json")

        assert uvicorn_logger.handlers == []
        assert uvicorn_logger.level == logging.NOTSET
        assert uvicorn_logger.propagate is True

        assert uvicorn_error_logger.handlers == []
        assert uvicorn_error_logger.level == logging.NOTSET
        assert uvicorn_error_logger.propagate is True

        assert uvicorn_access_logger.handlers == []
        assert uvicorn_access_logger.propagate is False

        req_tok = request_id_var.set("req-uv-42")
        try:
            uvicorn_logger.info("Uvicorn startup for alice@example.com")
            uvicorn_error_logger.error("ASGI error for phone 0912345678")
            uvicorn_access_logger.info("should be suppressed")
        finally:
            request_id_var.reset(req_tok)

    # Nothing leaked to Uvicorn's old stderr handler
    assert stderr_buf.getvalue() == ""

    raw_stdout = stdout_buf.getvalue()
    assert "alice@example.com" not in raw_stdout
    assert "0912345678" not in raw_stdout
    assert "should be suppressed" not in raw_stdout

    records = [json.loads(line) for line in raw_stdout.splitlines() if line.strip()]
    assert len(records) == 2

    assert records[0]["logger"] == "uvicorn"
    assert records[0]["level"] == "INFO"
    assert records[0]["request_id"] == "req-uv-42"
    assert REDACTED_EMAIL in records[0]["message"]

    assert records[1]["logger"] == "uvicorn.error"
    assert records[1]["level"] == "ERROR"
    assert records[1]["request_id"] == "req-uv-42"
    assert REDACTED_PHONE in records[1]["message"]


def test_access_log_middleware_logs_500_on_unhandled_exception_and_reraises(restore_logging):
    """AccessLogMiddleware logs status 500, elapsed ms, and request_id when a route raises an unhandled exception."""
    app = FastAPI()
    app.add_middleware(AccessLogMiddleware)
    app.add_middleware(RequestIDMiddleware)

    @app.get("/explode/{email}")
    def explode(email: str):
        raise RuntimeError(f"unexpected crash for {email}")

    buf = io.StringIO()
    with patch("sys.stdout", buf):
        setup_logging(level="INFO", log_format="json")
        client = TestClient(app, raise_server_exceptions=False)
        res = client.get(
            "/explode/alice@example.com",
            headers={HEADER_REQUEST_ID: "req-crash-500"},
        )

    assert res.status_code == 500
    assert request_id_var.get() is None

    records = [json.loads(line) for line in buf.getvalue().splitlines() if line.strip()]
    access_records = [r for r in records if r["logger"] == "core.middleware"]
    assert len(access_records) == 1
    entry = access_records[0]
    assert entry["level"] == "INFO"
    assert entry["request_id"] == "req-crash-500"
    assert f"GET /explode/{REDACTED_EMAIL} -> 500 (" in entry["message"]
    assert "ms) [request_id=req-crash-500]" in entry["message"]
    assert "alice@example.com" not in entry["message"]


# ---------------------------------------------------------------------------
# Requirement 5: PiiRedactionFilter local deterministic masking & re-entrancy
# ---------------------------------------------------------------------------


def test_pii_redaction_filter_masks_all_sensitive_types_without_network(restore_logging):
    """PiiRedactionFilter redacts email, VN phone, CCCD, card, bearer token, exc_info, and extra without HTTP calls."""
    buf = io.StringIO()
    with (
        patch("sys.stdout", buf),
        patch("utils.pii_mask._get_client", side_effect=AssertionError("remote PII-Tracer must never be called")),
        patch("utils.pii_mask.mask_text", side_effect=AssertionError("remote mask_text must never be called")),
    ):
        setup_logging(level="INFO", log_format="json")
        test_logger = logging.getLogger("bizcare.test.pii")

        # 1. Raw PII in message & %s arguments (including split "Bearer %s")
        test_logger.info(
            "User alice@example.com phone 0912345678 CCCD 079201012345 card 9704151234567890 auth Bearer %s",
            "eyJhbGciOiJIUzI1NiJ9.supersecrettokenvalue",  # pragma: allowlist secret
            extra={
                "email": "bob@company.vn",
                "phone_number": "+84987654321",
                "note": "Call +84911223344 or mail carol@example.org",
            },
        )

        # 2. PII inside exception traceback
        try:
            raise ValueError("Failed for dave@example.com with CCCD 012345678901")
        except ValueError:
            test_logger.exception("Unhandled error for phone 0909123456")

    raw_stdout = buf.getvalue()
    # Zero unmasked PII anywhere in stdout
    for forbidden in (
        "alice@example.com",
        "bob@company.vn",
        "carol@example.org",
        "dave@example.com",
        "0912345678",
        "+84987654321",
        "+84911223344",
        "0909123456",
        "079201012345",
        "012345678901",
        "9704151234567890",
        "eyJhbGciOiJIUzI1NiJ9.supersecrettokenvalue",
    ):
        assert forbidden not in raw_stdout

    lines = [json.loads(line) for line in raw_stdout.splitlines() if line.strip()]
    assert len(lines) == 2

    msg1 = lines[0]["message"]
    assert REDACTED_EMAIL in msg1
    assert REDACTED_PHONE in msg1
    assert REDACTED_CCCD in msg1
    assert REDACTED_CARD in msg1
    assert REDACTED_SECRET in msg1
    assert lines[0]["email"] == REDACTED_EMAIL
    assert lines[0]["phone_number"] == REDACTED_PHONE
    assert REDACTED_PHONE in lines[0]["note"]
    assert REDACTED_EMAIL in lines[0]["note"]

    assert REDACTED_PHONE in lines[1]["message"]
    assert REDACTED_EMAIL in lines[1]["exception"]
    assert REDACTED_CCCD in lines[1]["exception"]


def test_pii_redaction_filter_reentrancy_guard():
    """If mask_for_log triggers another log call, the re-entrancy guard prevents infinite recursion."""
    pii_filter = PiiRedactionFilter()
    corr_filter = CorrelationFilter()
    nested_calls = 0

    def logging_mask(payload):
        nonlocal nested_calls
        nested_calls += 1
        nested_record = logging.LogRecord("nested", logging.INFO, __file__, 1, "nested msg", (), None)
        assert pii_filter.filter(nested_record) is True
        return payload

    record = logging.LogRecord("outer", logging.INFO, __file__, 1, "outer msg", (), None)
    assert corr_filter.filter(record) is True
    with patch("security.hook.mask_for_log", side_effect=logging_mask):
        assert pii_filter.filter(record) is True

    # Only the outer record invoked mask_for_log; nested call bypassed via re-entrancy guard
    assert nested_calls == 1


# ---------------------------------------------------------------------------
# Requirement 7: Path sanitization, AppException logging, AuthService email
# ---------------------------------------------------------------------------


def test_access_log_sanitize_path_masks_pii_and_strips_crlf():
    """AccessLogMiddleware._sanitize_path redacts emails, phones, CCCD, and strips CR/LF."""
    assert AccessLogMiddleware._sanitize_path("/health") == "/health"
    assert AccessLogMiddleware._sanitize_path("/api/v1/users/alice%40example.com") == f"/api/v1/users/{REDACTED_EMAIL}"
    assert AccessLogMiddleware._sanitize_path("/api/v1/customers/0912345678") == f"/api/v1/customers/{REDACTED_PHONE}"
    assert AccessLogMiddleware._sanitize_path("/api/v1/verify/079201012345") == f"/api/v1/verify/{REDACTED_CCCD}"
    assert "\r" not in AccessLogMiddleware._sanitize_path("/api/v1/test\r\ninjected")
    assert "\n" not in AccessLogMiddleware._sanitize_path("/api/v1/test\r\ninjected")


def test_app_exception_handler_logs_warning_for_4xx_and_error_for_5xx(caplog: pytest.LogCaptureFixture):
    """Handled AppException logs WARNING for 4xx and ERROR for 5xx."""
    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/missing")
    def trigger_404():
        raise NotFoundError(detail="Item not found")

    @app.get("/server-err")
    def trigger_503():
        raise AppException(status_code=503, detail="Upstream unavailable")

    client = TestClient(app)
    with caplog.at_level(logging.WARNING, logger="core.exceptions"):
        caplog.clear()
        r1 = client.get("/missing")
        r2 = client.get("/server-err")

    assert r1.status_code == 404
    assert r2.status_code == 503
    warn_records = [r for r in caplog.records if r.levelno == logging.WARNING]
    err_records = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert len(warn_records) == 1
    assert "404" in warn_records[0].getMessage()
    assert len(err_records) == 1
    assert "503" in err_records[0].getMessage()


def test_auth_register_does_not_log_raw_email(tmp_path, caplog: pytest.LogCaptureFixture):
    """AuthService registration must never emit raw user email to logs."""
    auth_svc = AuthService(db_path=tmp_path / "auth.db")
    raw_email_1 = "private.owner@example.com"
    raw_email_2 = "second.owner@example.com"
    with caplog.at_level(logging.INFO, logger="services.auth"):
        caplog.clear()
        auth_svc.register_user_with_workspace(
            username="newowner",
            email=raw_email_1,
            password="Str0ngPassword!123",  # pragma: allowlist secret
        )
        auth_svc.register_user_with_workspace(
            username="secondowner",
            email=raw_email_2,
            password="Str0ngPassword!123",  # pragma: allowlist secret
            initial_workspace_id="second-shop",
            initial_workspace_name="Second Shop",
        )

    assert len(caplog.records) >= 2
    for rec in caplog.records:
        assert raw_email_1 not in rec.getMessage()
        assert raw_email_2 not in rec.getMessage()


# ---------------------------------------------------------------------------
# Requirement 8: Early Uvicorn JSON logging bootstrap & quiet /health probes
# ---------------------------------------------------------------------------


def test_bootstrap_logging_emits_redacted_json_on_settings_failure(restore_logging):
    """When get_settings() fails at import time, _bootstrap_logging() falls back to env vars with JSON & PII masking."""
    import main as main_module

    buf = io.StringIO()
    env = {"APP_ENV": "production"}
    with (
        patch.dict(os.environ, env, clear=True),
        patch.object(main_module, "get_settings", side_effect=RuntimeError("missing QDRANT_URL")),
        patch("sys.stdout", buf),
    ):
        main_module._bootstrap_logging()
        logging.getLogger("uvicorn").info("Early boot for alice@example.com phone 0912345678")
        logging.getLogger("uvicorn.access").info("suppressed uvicorn access")

    raw_stdout = buf.getvalue()
    assert "alice@example.com" not in raw_stdout
    assert "0912345678" not in raw_stdout
    assert "suppressed uvicorn access" not in raw_stdout

    lines = [json.loads(line) for line in raw_stdout.splitlines() if line.strip()]
    assert len(lines) == 1
    assert lines[0]["logger"] == "uvicorn"
    assert lines[0]["level"] == "INFO"
    assert REDACTED_EMAIL in lines[0]["message"]
    assert REDACTED_PHONE in lines[0]["message"]


def test_bootstrap_logging_fallback_respects_debug_level_and_format_env_vars(restore_logging):
    """Fallback bootstrap honors APP_DEBUG, LOG_LEVEL, and LOG_FORMAT when get_settings() raises."""
    import main as main_module

    # APP_DEBUG=true with LOG_FORMAT=text in production enables DEBUG text output
    buf = io.StringIO()
    env = {"APP_ENV": "production", "APP_DEBUG": "true", "LOG_FORMAT": "text"}
    with (
        patch.dict(os.environ, env, clear=True),
        patch.object(main_module, "get_settings", side_effect=ValueError("invalid config")),
        patch("sys.stdout", buf),
    ):
        main_module._bootstrap_logging()
        logging.getLogger("bizcare.bootstrap.debug").debug("boot debug details")

    output = buf.getvalue()
    assert "[DEBUG]" in output
    assert "boot debug details" in output

    # Explicit LOG_LEVEL overrides APP_DEBUG=true
    buf_warn = io.StringIO()
    env_warn = {"APP_ENV": "staging", "APP_DEBUG": "true", "LOG_LEVEL": "WARNING"}
    with (
        patch.dict(os.environ, env_warn, clear=True),
        patch.object(main_module, "get_settings", side_effect=ValueError("invalid config")),
        patch("sys.stdout", buf_warn),
    ):
        main_module._bootstrap_logging()
        test_logger = logging.getLogger("bizcare.bootstrap.warn")
        test_logger.info("suppressed info")
        test_logger.warning("emitted warning")

    lines = [json.loads(line) for line in buf_warn.getvalue().splitlines() if line.strip()]
    assert len(lines) == 1
    assert lines[0]["level"] == "WARNING"
    assert lines[0]["message"] == "emitted warning"


def test_access_log_middleware_logs_healthy_health_probe_at_debug_and_errors_at_info(restore_logging):
    """AccessLogMiddleware logs GET /health and /health/ready <400 at DEBUG, >=400 at INFO, and other paths at INFO."""
    from fastapi.responses import JSONResponse

    app = FastAPI()
    app.add_middleware(AccessLogMiddleware)
    app.add_middleware(RequestIDMiddleware)

    health_status = {"code": 200}
    ready_status = {"code": 200}

    @app.get("/health")
    def health():
        return JSONResponse(
            {"status": "ok" if health_status["code"] == 200 else "error"},
            status_code=health_status["code"],
        )

    @app.get("/health/ready")
    def health_ready():
        return JSONResponse(
            {"status": "ready" if ready_status["code"] == 200 else "unhealthy"},
            status_code=ready_status["code"],
        )

    @app.get("/api/items")
    def list_items():
        return {"items": []}

    # At INFO level: healthy GET /health and GET /health/ready are quiet; >=400 probes and other paths log at INFO
    info_buf = io.StringIO()
    with patch("sys.stdout", info_buf):
        setup_logging(level="INFO", log_format="json")
        client = TestClient(app, raise_server_exceptions=False)

        assert client.get("/health", headers={HEADER_REQUEST_ID: "req-health-ok"}).status_code == 200

        health_status["code"] = 500
        assert client.get("/health", headers={HEADER_REQUEST_ID: "req-health-500"}).status_code == 500

        health_status["code"] = 400
        assert client.get("/health", headers={HEADER_REQUEST_ID: "req-health-400"}).status_code == 400

        assert client.get("/health/ready", headers={HEADER_REQUEST_ID: "req-ready-200"}).status_code == 200

        ready_status["code"] = 503
        assert client.get("/health/ready", headers={HEADER_REQUEST_ID: "req-ready-503"}).status_code == 503

        assert client.get("/api/items", headers={HEADER_REQUEST_ID: "req-items-200"}).status_code == 200

    info_records = [
        json.loads(line)
        for line in info_buf.getvalue().splitlines()
        if line.strip() and json.loads(line)["logger"] == "core.middleware"
    ]
    assert [r["request_id"] for r in info_records] == [
        "req-health-500",
        "req-health-400",
        "req-ready-503",
        "req-items-200",
    ]
    assert all(r["level"] == "INFO" for r in info_records)
    assert "GET /health -> 500" in info_records[0]["message"]
    assert "GET /health -> 400" in info_records[1]["message"]
    assert "GET /health/ready -> 503" in info_records[2]["message"]

    # At DEBUG level: healthy GET /health and GET /health/ready are emitted at DEBUG
    health_status["code"] = 200
    ready_status["code"] = 200
    debug_buf = io.StringIO()
    with patch("sys.stdout", debug_buf):
        setup_logging(level="DEBUG", log_format="json")
        client = TestClient(app, raise_server_exceptions=False)
        assert client.get("/health", headers={HEADER_REQUEST_ID: "req-health-debug"}).status_code == 200
        assert client.get("/health/ready", headers={HEADER_REQUEST_ID: "req-ready-debug"}).status_code == 200

    debug_records = [
        json.loads(line)
        for line in debug_buf.getvalue().splitlines()
        if line.strip() and json.loads(line)["logger"] == "core.middleware"
    ]
    assert [r["request_id"] for r in debug_records] == ["req-health-debug", "req-ready-debug"]
    assert all(r["level"] == "DEBUG" for r in debug_records)
    assert "GET /health -> 200" in debug_records[0]["message"]
    assert "GET /health/ready -> 200" in debug_records[1]["message"]


# ---------------------------------------------------------------------------
# Requirement 9: TextFormatter extra field rendering & PII fail-closed safety
# ---------------------------------------------------------------------------


def test_text_formatter_renders_extra_fields_deterministically_on_one_line(restore_logging):
    """TextFormatter renders every non-standard extra key emitted by JsonFormatter in sorted single-line form."""
    extra_payload = {
        "zebra": "ok",
        "alpha": {"b": 2, "a": "line1\nline2"},
        "items": [1, "two\nthree"],
        "multiline": "first\nsecond\r\nthird",
        "count": 0,
        "enabled": False,
        "empty": "",
        "nothing": None,
    }

    # Capture JSON output to verify key parity
    json_buf = io.StringIO()
    with patch("sys.stdout", json_buf):
        setup_logging(level="INFO", log_format="json")
        req_tok = request_id_var.set("req-extra-1")
        ws_tok = workspace_id_var.set("ws-extra")
        try:
            logging.getLogger("bizcare.test.extra").info("structured event", extra=extra_payload)
        finally:
            workspace_id_var.reset(ws_tok)
            request_id_var.reset(req_tok)
    json_record = json.loads(json_buf.getvalue().strip())

    # Capture Text output for the same event
    text_buf = io.StringIO()
    with patch("sys.stdout", text_buf):
        setup_logging(level="INFO", log_format="text")
        req_tok = request_id_var.set("req-extra-1")
        ws_tok = workspace_id_var.set("ws-extra")
        try:
            logging.getLogger("bizcare.test.extra").info("structured event", extra=extra_payload)
        finally:
            workspace_id_var.reset(ws_tok)
            request_id_var.reset(req_tok)

    text_lines = [line for line in text_buf.getvalue().splitlines() if line.strip()]
    assert len(text_lines) == 1
    line = text_lines[0]

    # Correlation IDs appear before extra fields
    assert "[request_id=req-extra-1 workspace_id=ws-extra]" in line
    assert " - structured event | " in line
    _, extra_part = line.split(" - structured event | ", 1)

    # Every non-standard key emitted by JsonFormatter is rendered in deterministic sorted order
    for key in extra_payload:
        assert key in json_record
        assert f"{key}=" in extra_part

    expected_order = sorted(extra_payload.keys())
    positions = [extra_part.index(f"{k}=") for k in expected_order]
    assert positions == sorted(positions)

    # Nested mappings, lists, and multi-line strings are safely serialized on one line
    assert 'alpha={"a":"line1\\nline2","b":2}' in extra_part
    assert 'items=[1,"two\\nthree"]' in extra_part
    assert 'multiline="first\\nsecond\\r\\nthird"' in extra_part
    assert "count=0" in extra_part
    assert "enabled=False" in extra_part
    assert 'empty=""' in extra_part
    assert "nothing=None" in extra_part
    assert "zebra=ok" in extra_part


def test_text_formatter_redacts_pii_in_extra_fields_and_omits_on_fail_closed(restore_logging):
    """PiiRedactionFilter redacts PII in extra fields before TextFormatter formats them, and strips them on failure."""
    # 1. Normal redaction path
    buf = io.StringIO()
    with (
        patch("sys.stdout", buf),
        patch("utils.pii_mask._get_client", side_effect=AssertionError("remote PII-Tracer must never be called")),
        patch("utils.pii_mask.mask_text", side_effect=AssertionError("remote mask_text must never be called")),
    ):
        setup_logging(level="INFO", log_format="text")
        logging.getLogger("bizcare.test.text.pii").info(
            "processing customer",
            extra={
                "email": "bob@company.vn",
                "phone": "0912345678",
                "details": {"cccd": "079201012345", "note": "Contact alice@example.com"},
            },
        )

    raw_output = buf.getvalue()
    for forbidden in ("bob@company.vn", "0912345678", "079201012345", "alice@example.com"):
        assert forbidden not in raw_output
    assert f"email={REDACTED_EMAIL}" in raw_output
    assert f"phone={REDACTED_PHONE}" in raw_output
    assert REDACTED_CCCD in raw_output

    # 2. Fail-closed path: PiiRedactionFilter raises -> extra fields must be stripped and omitted
    fail_buf = io.StringIO()
    err_buf = io.StringIO()
    with (
        patch("sys.stdout", fail_buf),
        patch("sys.stderr", err_buf),
        patch("security.hook.mask_for_log", side_effect=RuntimeError("masker failure")),
    ):
        setup_logging(level="INFO", log_format="text")
        logging.getLogger("bizcare.test.text.failclosed").error(
            "raw secret message alice@example.com",
            extra={"customer_email": "bob@company.vn", "customer_phone": "0912345678"},
        )

    fail_output = fail_buf.getvalue()
    assert "[REDACTED: pii redaction error (RuntimeError)]" in fail_output
    for forbidden in (
        "alice@example.com",
        "bob@company.vn",
        "0912345678",
        "customer_email=",
        "customer_phone=",
    ):
        assert forbidden not in fail_output


# ---------------------------------------------------------------------------
# Outbound correlation header helper
# ---------------------------------------------------------------------------


def test_build_correlation_headers_maps_bound_contextvars_and_omits_blank():
    from core.logging import (
        HEADER_LANGFUSE_TRACE_ID,
        HEADER_REQUEST_ID,
        HEADER_TRACE_ID,
        HEADER_WORKSPACE_ID,
        CorrelationEnvelope,
        build_correlation_headers,
    )

    # Unset ContextVars produce no headers
    assert build_correlation_headers() == {}

    # Blank / whitespace-only ContextVars produce no headers
    with CorrelationEnvelope(
        request_id="   ",
        workspace_id="",
        trace_id="\t",
        langfuse_trace_id="  ",
    ).bind():
        assert build_correlation_headers() == {}

    # All four bound ContextVars map to their canonical outbound header names
    with CorrelationEnvelope(
        request_id="req-hdr-01",
        workspace_id="ws-hdr-01",
        trace_id="run-hdr-01",
        langfuse_trace_id="lf-hdr-01",
    ).bind():
        assert build_correlation_headers() == {
            HEADER_REQUEST_ID: "req-hdr-01",
            HEADER_WORKSPACE_ID: "ws-hdr-01",
            HEADER_TRACE_ID: "run-hdr-01",
            HEADER_LANGFUSE_TRACE_ID: "lf-hdr-01",
        }
        # Explicit workspace_id override replaces ambient workspace_id_var
        assert build_correlation_headers(workspace_id="ws-override") == {
            HEADER_REQUEST_ID: "req-hdr-01",
            HEADER_WORKSPACE_ID: "ws-override",
            HEADER_TRACE_ID: "run-hdr-01",
            HEADER_LANGFUSE_TRACE_ID: "lf-hdr-01",
        }
        # Blank explicit workspace_id falls back to ambient workspace_id_var
        assert build_correlation_headers(workspace_id="   ") == {
            HEADER_REQUEST_ID: "req-hdr-01",
            HEADER_WORKSPACE_ID: "ws-hdr-01",
            HEADER_TRACE_ID: "run-hdr-01",
            HEADER_LANGFUSE_TRACE_ID: "lf-hdr-01",
        }
        # include_trace_headers=False emits only request and workspace headers
        assert build_correlation_headers(include_trace_headers=False) == {
            HEADER_REQUEST_ID: "req-hdr-01",
            HEADER_WORKSPACE_ID: "ws-hdr-01",
        }
