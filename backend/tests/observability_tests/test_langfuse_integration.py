"""Unit and integration tests for native Langfuse SDK v3 callback handler and lifecycle flush."""

from __future__ import annotations

import threading
import uuid
import warnings
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from langchain_core.callbacks import BaseCallbackHandler
from langgraph.checkpoint.memory import MemorySaver

from agents.orchestrator.graph import BizCareOrchestrator
from agents.orchestrator.review_store import ReviewStore
from agents.orchestrator.uc02 import FaqAnswerer
from agents.uc01_intent_extraction.schemas import Intent, LLMIntentOutput, Sentiment
from agents.uc01_intent_extraction.tenant import TenantProfile
from agents.uc01_intent_extraction.workflow import UC01Workflow
from core.config import load_agent_config
from core.logging import workspace_id_var
from main import create_app
from observability.langfuse_client import (
    create_langfuse_handler,
    flush_and_shutdown,
    get_langfuse_client,
    is_langfuse_configured,
    reset_langfuse_client,
    verify_langfuse_auth,
)
from observability.middleware import _to_run_uuid, create_traced_config, extract_callbacks, get_trace_handler
from observability.pii_masker import mask_sensitive_data
from observability.token_counter import TokenUsageCounter
from observability.tracer import HelpdeskTraceCallbackHandler
from security.constants import (
    REDACTED_ADDRESS,
    REDACTED_CCCD,
    REDACTED_EMAIL,
    REDACTED_OTP,
    REDACTED_PERSON,
    REDACTED_PHONE,
    REDACTED_SECRET,
)
from security.hook import get_security_hook
from utils.pii_mask import clear_pii_caches


@pytest.fixture(autouse=True)
def _clean_langfuse_singleton(monkeypatch: pytest.MonkeyPatch):
    """Ensure every test starts and ends with a clean Langfuse singleton and env."""
    reset_langfuse_client()
    for key in (
        "LANGFUSE_ENABLED",
        "LANGFUSE_PUBLIC_KEY",
        "LANGFUSE_SECRET_KEY",
        "LANGFUSE_HOST",
        "LANGFUSE_BASE_URL",
        "LANGCHAIN_TRACING_V2",
        "LANGCHAIN_API_KEY",
    ):
        monkeypatch.delenv(key, raising=False)
    yield
    reset_langfuse_client()


class _FakeLangfuseCallbackHandler(BaseCallbackHandler):
    """Minimal fake Langfuse LangChain CallbackHandler for deterministic unit tests."""

    def __init__(
        self,
        *,
        public_key: str | None = None,
        update_trace: bool = False,
        trace_context: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__()
        self.public_key = public_key
        self.update_trace = update_trace
        self.trace_context = trace_context
        self.kwargs = kwargs
        self.seen_chains: list[dict[str, Any]] = []

    def on_chain_start(self, serialized: dict[str, Any], inputs: dict[str, Any], **kwargs: Any) -> None:
        self.seen_chains.append({"serialized": serialized, "kwargs": kwargs})


# ---------------------------------------------------------------------------
# 1. Config loading (AgentConfig / load_agent_config)
# ---------------------------------------------------------------------------


def test_agent_config_langfuse_defaults_and_env_loading(monkeypatch: pytest.MonkeyPatch):
    default_cfg = load_agent_config()
    assert default_cfg.langfuse_enabled is False
    assert default_cfg.langfuse_public_key is None
    assert default_cfg.langfuse_secret_key is None
    assert default_cfg.langfuse_host == "https://cloud.langfuse.com"

    monkeypatch.setenv("LANGFUSE_ENABLED", "true")
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-test-public-123456")  # pragma: allowlist secret
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-lf-test-secret-654321")  # pragma: allowlist secret
    monkeypatch.setenv("LANGFUSE_HOST", "https://langfuse.internal.example")

    cfg = load_agent_config()
    assert cfg.langfuse_enabled is True
    assert cfg.langfuse_public_key == "pk-lf-test-public-123456"  # pragma: allowlist secret
    assert cfg.langfuse_secret_key == "sk-lf-test-secret-654321"  # pragma: allowlist secret
    assert cfg.langfuse_host == "https://langfuse.internal.example"

    # LANGFUSE_BASE_URL alias works when LANGFUSE_HOST is unset
    monkeypatch.delenv("LANGFUSE_HOST")
    monkeypatch.setenv("LANGFUSE_BASE_URL", "https://base-url.langfuse.example")
    cfg_alias = load_agent_config()
    assert cfg_alias.langfuse_host == "https://base-url.langfuse.example"


# ---------------------------------------------------------------------------
# 2. Singleton client lifecycle, central PII security hook mask, and fail-open
# ---------------------------------------------------------------------------


@dataclass
class _FakePiiSpan:
    start: int
    end: int
    label: str
    score: float = 0.99


def test_langfuse_singleton_passes_mask_and_reuses_single_instance(monkeypatch: pytest.MonkeyPatch):
    clear_pii_caches()
    hook = get_security_hook()
    hook.reset_stats()

    monkeypatch.setenv("LANGFUSE_ENABLED", "true")
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-singleton-12345678")  # pragma: allowlist secret
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-lf-singleton-87654321")  # pragma: allowlist secret
    monkeypatch.setenv("LANGFUSE_HOST", "https://langfuse.example.com")

    person_name = "Nguyễn Minh Quân"
    street_addr = "số 42 đường Lý Tự Trọng, quận 1"
    phone = "0901234567"
    email = "khach@example.com"
    cccd = "079206001234"
    secret_key = "sk-lf-secretkey12345678"  # pragma: allowlist secret

    def _fake_predict(text: str):
        spans: list[_FakePiiSpan] = []
        for token, label in (
            (person_name, "private_person"),
            (street_addr, "private_address"),
            (phone, "private_phone"),
            (email, "private_email"),
            (cccd, "cccd"),
        ):
            if token in text:
                idx = text.index(token)
                spans.append(_FakePiiSpan(idx, idx + len(token), label))
        return spans, None

    fake_pii_client = MagicMock()
    fake_pii_client.predict.side_effect = _fake_predict
    monkeypatch.setattr("utils.pii_mask._get_client", lambda: fake_pii_client)

    created_instances: list[dict[str, Any]] = []

    class _FakeLangfuse:
        def __init__(self, **kwargs: Any) -> None:
            self.kwargs = kwargs
            self.flushed = False
            self.shut_down = False
            created_instances.append(kwargs)

        def flush(self) -> None:
            self.flushed = True

        def shutdown(self) -> None:
            self.shut_down = True

    try:
        with patch("langfuse.Langfuse", _FakeLangfuse):
            c1 = get_langfuse_client()
            c2 = get_langfuse_client()

        assert c1 is not None
        assert c1 is c2, "get_langfuse_client must reuse a single process-wide Langfuse instance"
        assert len(created_instances) == 1
        assert created_instances[0]["public_key"] == "pk-lf-singleton-12345678"  # pragma: allowlist secret
        assert created_instances[0]["secret_key"] == "sk-lf-singleton-87654321"  # pragma: allowlist secret
        assert created_instances[0]["host"] == "https://langfuse.example.com"

        mask_fn = created_instances[0]["mask"]
        assert callable(mask_fn)
        assert mask_fn is not mask_sensitive_data

        # Langfuse SDK v3 keyword protocol `mask(data=..., **extra)` routes through security.hook.mask_for_trace
        intercepts_before = hook.total_intercepts
        masked = mask_fn(
            data={
                "order_id": "123456789012",
                "ticket_id": "1234567890123456",
                "run_id": "987654321098765432",
                "phone": phone,
                "email": email,
                "text": f"Khách {person_name} ở {street_addr}, CCCD {cccd}, OTP: 123456, key {secret_key}",
            },
            extra_sdk_kwarg="ignored",
        )
        assert hook.total_intercepts >= intercepts_before + 1

        # Allowlisted 12-19-digit business IDs remain verbatim
        assert masked["order_id"] == "123456789012"
        assert masked["ticket_id"] == "1234567890123456"
        assert masked["run_id"] == "987654321098765432"

        # Vietnamese NLP PII + credentials are redacted to canonical Vietnamese tags
        assert masked["phone"] == REDACTED_PHONE
        assert masked["email"] == REDACTED_EMAIL
        for raw_pii in (person_name, street_addr, cccd, "123456", secret_key):
            assert raw_pii not in masked["text"]
        assert REDACTED_PERSON in masked["text"]
        assert REDACTED_ADDRESS in masked["text"]
        assert REDACTED_CCCD in masked["text"]
        assert REDACTED_OTP in masked["text"]
        assert REDACTED_SECRET in masked["text"]

        # Positional invocation remains supported for backward compatibility
        positional_masked = mask_fn({"order_id": "123456789012", "text": f"Khách {person_name}"})
        assert positional_masked["order_id"] == "123456789012"
        assert person_name not in positional_masked["text"]
        assert REDACTED_PERSON in positional_masked["text"]

        # flush_and_shutdown flushes, shuts down, and clears the singleton
        flush_and_shutdown()
        assert c1.flushed is True
        assert c1.shut_down is True
    finally:
        clear_pii_caches()


def test_langfuse_mask_forwards_workspace_id_var_and_defaults_to_none(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LANGFUSE_ENABLED", "true")
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-wsctx-12345678")  # pragma: allowlist secret
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-lf-wsctx-87654321")  # pragma: allowlist secret

    captured_mask: dict[str, Any] = {}

    class _FakeLangfuse:
        def __init__(self, **kwargs: Any) -> None:
            captured_mask["mask"] = kwargs["mask"]

        def flush(self) -> None:
            pass

        def shutdown(self) -> None:
            pass

    with patch("langfuse.Langfuse", _FakeLangfuse):
        assert get_langfuse_client() is not None

    mask_fn = captured_mask["mask"]
    seen_workspace_ids: list[str | None] = []

    def _spy_mask_for_trace(payload: Any, *, workspace_id: str | None = None) -> Any:
        seen_workspace_ids.append(workspace_id)
        return payload

    monkeypatch.setattr("observability.tracer.mask_for_trace", _spy_mask_for_trace)

    # 1. Unset workspace_id_var defaults cleanly to None
    mask_fn(data={"message": "unset context"})

    # 2. Bound request context forwards the active workspace_id
    token = workspace_id_var.set("moc-mien-florist")
    try:
        mask_fn(data={"message": "bound context"})
    finally:
        workspace_id_var.reset(token)

    # 3. Background worker thread with no bound context defaults cleanly to None
    worker_errors: list[BaseException] = []

    def _worker() -> None:
        try:
            mask_fn(data={"message": "background worker"})
        except BaseException as exc:  # noqa: BLE001
            worker_errors.append(exc)

    thread = threading.Thread(target=_worker)
    thread.start()
    thread.join(timeout=5.0)

    assert not worker_errors
    assert seen_workspace_ids == [None, "moc-mien-florist", None]


def test_langfuse_mask_falls_back_to_regex_when_security_hook_errors(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LANGFUSE_ENABLED", "true")
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-fallback-12345678")  # pragma: allowlist secret
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-lf-fallback-87654321")  # pragma: allowlist secret

    captured_mask: dict[str, Any] = {}

    class _FakeLangfuse:
        def __init__(self, **kwargs: Any) -> None:
            captured_mask["mask"] = kwargs["mask"]

        def flush(self) -> None:
            pass

        def shutdown(self) -> None:
            pass

    with patch("langfuse.Langfuse", _FakeLangfuse):
        assert get_langfuse_client() is not None

    mask_fn = captured_mask["mask"]
    monkeypatch.setattr("observability.tracer.mask_for_trace", MagicMock(side_effect=RuntimeError("hook down")))

    secret_key = "sk-lf-fallbackkey12345678"  # pragma: allowlist secret
    masked = mask_fn(
        data={
            "phone": "0901234567",
            "text": f"CCCD 079206001234, phone 0909888777, key {secret_key}",
        }
    )

    assert masked["phone"] == "[REDACTED_PHONE]"
    assert "079206001234" not in masked["text"]
    assert "0909888777" not in masked["text"]
    assert secret_key not in masked["text"]
    assert "[REDACTED_CCCD]" in masked["text"]
    assert "[REDACTED_PHONE]" in masked["text"]
    assert "[REDACTED_SECRET]" in masked["text"]


def test_langfuse_disabled_or_missing_keys_returns_none_silently(monkeypatch: pytest.MonkeyPatch):
    assert is_langfuse_configured() is False
    assert get_langfuse_client() is None
    assert create_langfuse_handler() is None
    assert create_langfuse_handler(trace_id="0123456789abcdef0123456789abcdef") is None
    assert verify_langfuse_auth() is False

    # Enabled but missing secret key -> still disabled
    monkeypatch.setenv("LANGFUSE_ENABLED", "true")
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-only-public-123456")  # pragma: allowlist secret
    assert is_langfuse_configured() is False
    assert get_langfuse_client() is None
    assert create_langfuse_handler() is None
    assert create_langfuse_handler(trace_id="0123456789abcdef0123456789abcdef") is None


def test_langfuse_client_fails_open_on_sdk_errors(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LANGFUSE_ENABLED", "true")
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-failopen-12345678")  # pragma: allowlist secret
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-lf-failopen-87654321")  # pragma: allowlist secret

    with patch("langfuse.Langfuse", side_effect=RuntimeError("network unreachable")):
        assert get_langfuse_client() is None
        assert create_langfuse_handler() is None
        assert create_langfuse_handler(trace_id="0123456789abcdef0123456789abcdef") is None
        assert verify_langfuse_auth() is False

    # CallbackHandler construction error also fails open and returns None silently
    with (
        patch("langfuse.Langfuse", return_value=MagicMock()),
        patch("langfuse.langchain.CallbackHandler", side_effect=RuntimeError("callback init failed")),
    ):
        assert create_langfuse_handler(trace_id="0123456789abcdef0123456789abcdef") is None


# ---------------------------------------------------------------------------
# 3. create_traced_config: Langfuse handler, metadata, UUID / run-<hex>, thread_id
# ---------------------------------------------------------------------------


def test_create_traced_config_attaches_langfuse_and_preserves_ids_and_metadata(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LANGFUSE_ENABLED", "true")
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-traced-12345678")  # pragma: allowlist secret
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-lf-traced-87654321")  # pragma: allowlist secret
    monkeypatch.setenv("LANGFUSE_HOST", "https://langfuse.example.com")

    fake_client = MagicMock()
    tokens = TokenUsageCounter()

    with (
        patch("langfuse.Langfuse", return_value=fake_client),
        patch("langfuse.langchain.CallbackHandler", _FakeLangfuseCallbackHandler),
    ):
        # 1. Non-UUID run-<hex> identifier + custom checkpointer thread_id
        cfg_hex = create_traced_config(
            workspace_id="moc-mien-florist",
            conversation_id="conv-001",
            run_id="run-a1b2c3d4e5f6",
            user_id="user-42",
            thread_id="orchestrator/moc-mien-florist:conv-001/run-a1b2c3d4e5f6",
            extra_callbacks=[tokens],
        )

        # 2. Standard UUID identifier
        raw_uuid = str(uuid.uuid4())
        cfg_uuid = create_traced_config(
            workspace_id="moc-mien-florist",
            conversation_id="conv-002",
            run_id=raw_uuid,
        )

    expected_hex_trace_id = _to_run_uuid("run-a1b2c3d4e5f6").hex
    assert len(expected_hex_trace_id) == 32
    assert expected_hex_trace_id == expected_hex_trace_id.lower()

    assert isinstance(cfg_hex["run_id"], uuid.UUID)
    assert cfg_hex["configurable"]["thread_id"] == "orchestrator/moc-mien-florist:conv-001/run-a1b2c3d4e5f6"
    assert cfg_hex["metadata"]["workspace_id"] == "moc-mien-florist"
    assert cfg_hex["metadata"]["conversation_id"] == "conv-001"
    assert cfg_hex["metadata"]["run_id"] == "run-a1b2c3d4e5f6"
    assert cfg_hex["metadata"]["langfuse_trace_id"] == expected_hex_trace_id
    assert cfg_hex["metadata"]["user_id"] == "user-42"
    assert cfg_hex["metadata"]["langfuse_user_id"] == "user-42"
    assert cfg_hex["metadata"]["langfuse_session_id"] == "conv-001"
    assert "ws:moc-mien-florist" in cfg_hex["metadata"]["langfuse_tags"]
    assert "ws:moc-mien-florist" in cfg_hex["tags"]

    callbacks = extract_callbacks(cfg_hex)
    assert any(isinstance(cb, HelpdeskTraceCallbackHandler) for cb in callbacks)
    assert any(isinstance(cb, _FakeLangfuseCallbackHandler) for cb in callbacks)
    assert tokens in callbacks

    lf_cb = next(cb for cb in callbacks if isinstance(cb, _FakeLangfuseCallbackHandler))
    assert lf_cb.public_key == "pk-lf-traced-12345678"  # pragma: allowlist secret
    assert lf_cb.update_trace is True
    assert lf_cb.trace_context == {"trace_id": expected_hex_trace_id}

    # Standard UUID is preserved verbatim as UUID and its 32-char hex is used as trace_id
    assert cfg_uuid["run_id"] == uuid.UUID(raw_uuid)
    expected_uuid_trace_id = uuid.UUID(raw_uuid).hex
    assert cfg_uuid["metadata"]["langfuse_trace_id"] == expected_uuid_trace_id
    lf_uuid_cb = next(cb for cb in extract_callbacks(cfg_uuid) if isinstance(cb, _FakeLangfuseCallbackHandler))
    assert lf_uuid_cb.trace_context == {"trace_id": expected_uuid_trace_id}


def test_create_traced_config_without_langfuse_emits_no_warnings():
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        cfg = create_traced_config(
            workspace_id="moc-mien-florist",
            conversation_id="conv-offline",
            run_id="run-123456abcdef",
        )

    assert len(caught) == 0
    cbs = extract_callbacks(cfg)
    assert len(cbs) == 1
    assert isinstance(get_trace_handler(cfg), HelpdeskTraceCallbackHandler)


@pytest.mark.parametrize(
    ("raw_user_id", "raw_pii", "expected_tag"),
    [
        ("0901234567", "0901234567", REDACTED_PHONE),
        ("user-0901234567", "0901234567", REDACTED_PHONE),
        ("khach@example.com", "khach@example.com", REDACTED_EMAIL),
        ("sk-lf-secret-12345678", "sk-lf-secret-12345678", REDACTED_SECRET),  # pragma: allowlist secret
    ],
)
def test_create_traced_config_masks_pii_in_user_id(
    raw_user_id: str,
    raw_pii: str,
    expected_tag: str,
):
    with patch("utils.pii_mask._predict_spans_cached", side_effect=ConnectionError("offline")):
        cfg = create_traced_config(
            workspace_id="moc-mien-florist",
            conversation_id="conv-pii-user",
            run_id="run-pii-user",
            user_id=raw_user_id,
        )

    assert raw_pii not in cfg["metadata"]["user_id"]
    assert raw_pii not in cfg["metadata"]["langfuse_user_id"]
    assert expected_tag in cfg["metadata"]["user_id"]
    assert cfg["metadata"]["langfuse_user_id"] == cfg["metadata"]["user_id"]
    clear_pii_caches()


def test_create_traced_config_masks_extra_metadata_user_id_overrides():
    with patch("utils.pii_mask._predict_spans_cached", side_effect=ConnectionError("offline")):
        cfg = create_traced_config(
            workspace_id="moc-mien-florist",
            conversation_id="conv-pii-extra",
            run_id="run-pii-extra",
            user_id="user-42",
            extra_metadata={
                "user_id": "0901234567",
                "langfuse_user_id": "khach@example.com",
                "custom_key": "keep-me",
            },
        )
        cfg_secret = create_traced_config(
            workspace_id="moc-mien-florist",
            conversation_id="conv-pii-extra-secret",
            run_id="run-pii-extra-secret",
            extra_metadata={
                "langfuse_user_id": "sk-lf-override-87654321",  # pragma: allowlist secret
            },
        )

    assert "0901234567" not in cfg["metadata"]["user_id"]
    assert REDACTED_PHONE in cfg["metadata"]["user_id"]
    assert "khach@example.com" not in cfg["metadata"]["langfuse_user_id"]
    assert REDACTED_EMAIL in cfg["metadata"]["langfuse_user_id"]
    assert cfg["metadata"]["custom_key"] == "keep-me"

    assert "user_id" not in cfg_secret["metadata"]
    assert "sk-lf-override-87654321" not in cfg_secret["metadata"]["langfuse_user_id"]  # pragma: allowlist secret
    assert REDACTED_SECRET in cfg_secret["metadata"]["langfuse_user_id"]
    clear_pii_caches()


def test_create_traced_config_preserves_opaque_and_falsy_user_id_and_falls_back_on_hook_error():
    with patch("utils.pii_mask._predict_spans_cached", side_effect=ConnectionError("offline")):
        cfg_opaque = create_traced_config(
            workspace_id="moc-mien-florist",
            conversation_id="conv-opaque",
            user_id="user-42",
        )
        cfg_none = create_traced_config(
            workspace_id="moc-mien-florist",
            conversation_id="conv-none",
            user_id=None,
        )
        cfg_empty = create_traced_config(
            workspace_id="moc-mien-florist",
            conversation_id="conv-empty",
            user_id="",
        )

    assert cfg_opaque["metadata"]["user_id"] == "user-42"
    assert cfg_opaque["metadata"]["langfuse_user_id"] == "user-42"
    assert "user_id" not in cfg_none["metadata"]
    assert "langfuse_user_id" not in cfg_none["metadata"]
    assert "user_id" not in cfg_empty["metadata"]
    assert "langfuse_user_id" not in cfg_empty["metadata"]

    # If security.hook.mask_for_trace raises, sanitize_trace_payload falls back to regex masking.
    with patch("observability.tracer.mask_for_trace", side_effect=RuntimeError("hook failure")):
        cfg_fallback = create_traced_config(
            workspace_id="moc-mien-florist",
            conversation_id="conv-fallback",
            user_id="0901234567",
            extra_metadata={"langfuse_user_id": "khach@example.com"},
        )

    assert "0901234567" not in cfg_fallback["metadata"]["user_id"]
    assert "khach@example.com" not in cfg_fallback["metadata"]["langfuse_user_id"]
    clear_pii_caches()


# ---------------------------------------------------------------------------
# 4. BizCareOrchestrator.handle & BizCareOrchestrator.decide with Langfuse
# ---------------------------------------------------------------------------


def _build_review_orchestrator(tmp_path):
    profile = TenantProfile(workspace_id="moc-mien-florist", name="Mộc Miên Florist", industry="florist")
    complaint_intent = LLMIntentOutput.model_validate(
        {
            "intents": [Intent.COMPLAINT],
            "primary_intent": Intent.COMPLAINT,
            "entities": {"order_id": "MM10131", "phone": "0393826437"},
            "sentiment": Sentiment.NEGATIVE,
            "confidence": 0.95,
            "rationale": "customer complaint triggers staff review",
        }
    )

    class _StubClassifier:
        def classify(self, message: str, prof: TenantProfile, *, history=None, config=None, **kwargs: Any):
            return complaint_intent

    class _StubFaq:
        def __init__(self, ws, ns, llm):
            pass

        def answer(self, question: str, history=None, *, config=None):
            return {
                "reply": "Dạ shop rất xin lỗi về trải nghiệm của anh/chị ạ.",
                "citations": [],
                "retrieved": [],
                "evidence": [],
                "no_info": False,
            }

    class _StubUC03:
        def run(self, message: str, *, session_id: str, run_id: str | None = None, config: Any = None, **kwargs: Any):
            return {
                "reply": "Dạ shop đã ghi nhận khiếu nại đơn MM10131 và sẽ liên hệ hỗ trợ ngay ạ.",
                "tool_calls_count": 0,
                "agent_halted": False,
            }

    wf = UC01Workflow(classifier=cast(Any, _StubClassifier()), profile_loader=lambda _ws: profile)
    return BizCareOrchestrator(
        "moc-mien-florist",
        uc01=wf,
        uc03_factory=lambda _ws: cast(Any, _StubUC03()),
        faq=FaqAnswerer(factory=_StubFaq),
        reviews=ReviewStore(tmp_path / "reviews.db"),
        checkpointer=MemorySaver(),
        enable_reviewer=False,
        trace_writer=lambda ws, rec: None,
    )


def test_orchestrator_handle_and_decide_attach_langfuse_callback_handler(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
):
    monkeypatch.setenv("LANGFUSE_ENABLED", "true")
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-orch-12345678")  # pragma: allowlist secret
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-lf-orch-87654321")  # pragma: allowlist secret
    monkeypatch.setenv("LANGFUSE_HOST", "https://langfuse.example.com")

    orch = _build_review_orchestrator(tmp_path)
    recorded_invoke_configs: list[Any] = []
    real_invoke = orch.graph.invoke

    def _spy_invoke(payload: Any, config: Any = None, **kwargs: Any) -> Any:
        recorded_invoke_configs.append(config)
        return real_invoke(payload, config, **kwargs)

    fake_client = MagicMock()

    with (
        patch("langfuse.Langfuse", return_value=fake_client),
        patch("langfuse.langchain.CallbackHandler", _FakeLangfuseCallbackHandler),
        patch.object(orch.graph, "invoke", side_effect=_spy_invoke),
    ):
        turn = orch.handle("Hoa MM10131 giao tới bị héo, sđt 0393826437", session_id="sess-hitl-1")
        assert turn.review_status == "pending"
        assert turn.review_id is not None

        settled = orch.decide(turn.review_id, "approve")
        assert settled.status == "approved"

    assert len(recorded_invoke_configs) == 2
    handle_cfg, decide_cfg = recorded_invoke_configs

    for cfg in (handle_cfg, decide_cfg):
        cbs = extract_callbacks(cfg)
        assert any(isinstance(cb, HelpdeskTraceCallbackHandler) for cb in cbs)
        assert any(isinstance(cb, _FakeLangfuseCallbackHandler) for cb in cbs)
        assert any(isinstance(cb, TokenUsageCounter) for cb in cbs)
        assert cfg["configurable"]["thread_id"].startswith("orchestrator/")
        assert cfg["metadata"]["langfuse_session_id"] == "sess-hitl-1"
        assert cfg["metadata"]["run_id"] == turn.run_id
        assert "ws:moc-mien-florist" in cfg["metadata"]["langfuse_tags"]

    # Both handle and decide share the exact same checkpointer thread_id and deterministic 32-char hex trace_id
    expected_trace_id = _to_run_uuid(turn.run_id).hex
    assert len(expected_trace_id) == 32
    assert all(c in "0123456789abcdef" for c in expected_trace_id)

    handle_lf = next(cb for cb in extract_callbacks(handle_cfg) if isinstance(cb, _FakeLangfuseCallbackHandler))
    decide_lf = next(cb for cb in extract_callbacks(decide_cfg) if isinstance(cb, _FakeLangfuseCallbackHandler))
    assert handle_lf.trace_context == {"trace_id": expected_trace_id}
    assert decide_lf.trace_context == {"trace_id": expected_trace_id}
    assert handle_cfg["metadata"]["langfuse_trace_id"] == expected_trace_id
    assert decide_cfg["metadata"]["langfuse_trace_id"] == expected_trace_id

    assert handle_cfg["configurable"]["thread_id"] == decide_cfg["configurable"]["thread_id"]
    assert decide_cfg["metadata"]["review_id"] == turn.review_id
    assert decide_cfg["metadata"]["decision"] == "approve"


# ---------------------------------------------------------------------------
# 5. FastAPI lifespan startup auth check and shutdown flush_and_shutdown()
# ---------------------------------------------------------------------------


def test_fastapi_lifespan_invokes_langfuse_verify_and_flush_and_shutdown(monkeypatch: pytest.MonkeyPatch):
    events: list[str] = []

    def _fake_verify() -> bool:
        events.append("verify")
        return True

    def _fake_flush_and_shutdown() -> None:
        events.append("flush_and_shutdown")

    monkeypatch.setattr("main.verify_langfuse_auth", _fake_verify)
    monkeypatch.setattr("main.flush_and_shutdown_langfuse", _fake_flush_and_shutdown)

    fake_kb = MagicMock()
    fake_kb.startup = AsyncMock()
    fake_kb.close = AsyncMock()

    app = create_app()
    app.state.knowledge_service = fake_kb

    with TestClient(app) as client:
        resp = client.get("/health")
        assert resp.status_code == 200
        assert events == ["verify"]

    assert events == ["verify", "flush_and_shutdown"]
    fake_kb.close.assert_awaited_once()


# ---------------------------------------------------------------------------
# 6. Legacy LangSmith removal: no export, legacy env vars ignored cleanly
# ---------------------------------------------------------------------------


def test_legacy_langsmith_removed_and_env_vars_ignored(monkeypatch: pytest.MonkeyPatch):
    import observability
    import observability.tracer as tracer_mod

    assert not hasattr(observability, "create_langsmith_tracer")
    assert "create_langsmith_tracer" not in observability.__all__
    assert not hasattr(tracer_mod, "create_langsmith_tracer")

    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "true")
    monkeypatch.setenv("LANGCHAIN_API_KEY", "lsv2_pt_legacy_test_key_123456")  # pragma: allowlist secret
    monkeypatch.setenv("LANGCHAIN_ENDPOINT", "https://api.smith.langchain.com")
    monkeypatch.setenv("LANGCHAIN_PROJECT", "legacy-project")

    cfg = load_agent_config()
    assert cfg.langfuse_enabled is False
    assert not hasattr(cfg, "langsmith_endpoint")
    assert not hasattr(cfg, "langsmith_project")

    run_cfg = create_traced_config(workspace_id="ws-1", conversation_id="conv-1")
    cbs = extract_callbacks(run_cfg)
    assert len(cbs) == 1
    assert isinstance(cbs[0], HelpdeskTraceCallbackHandler)


# ---------------------------------------------------------------------------
# 7. Native Langfuse SDK v3 observations: embeddings, retrieval, FAQ,
#    IngestionPipeline, KnowledgeService.query, partial review gate, fail-open
# ---------------------------------------------------------------------------


class _RecordingSpan:
    """In-memory Langfuse SDK v3 observation bound to real OpenTelemetry context for nesting assertions."""

    def __init__(self, record: dict[str, Any], *, fail_on_update: bool = False, fail_on_exit: bool = False) -> None:
        self.record = record
        self._fail_on_update = fail_on_update
        self._fail_on_exit = fail_on_exit

    def update(self, **kwargs: Any) -> _RecordingSpan:
        if self._fail_on_update:
            raise RuntimeError("langfuse update outage")
        self.record["updates"].append(kwargs)
        for key, value in kwargs.items():
            self.record[key] = value
        return self

    def update_trace(self, **kwargs: Any) -> _RecordingSpan:
        if self._fail_on_update:
            raise RuntimeError("langfuse update_trace outage")
        self.record["trace_updates"].append(kwargs)
        return self


class _RecordingLangfuseClient:
    """Fake Langfuse SDK v3 client using real opentelemetry.context to verify parent-child span nesting."""

    _OTEL_KEY = "test.recording_langfuse.active_span_id"
    _OTEL_TRACE_KEY = "test.recording_langfuse.active_trace_id"

    def __init__(
        self,
        *,
        fail_on_start: bool = False,
        fail_on_update: bool = False,
        fail_on_exit: bool = False,
    ) -> None:
        self.observations: list[dict[str, Any]] = []
        self._counter = 0
        self._fail_on_start = fail_on_start
        self._fail_on_update = fail_on_update
        self._fail_on_exit = fail_on_exit

    def get_current_trace_id(self) -> str | None:
        from opentelemetry import context as otel_context

        val = otel_context.get_value(self._OTEL_TRACE_KEY)
        return val if isinstance(val, str) else None

    def start_as_current_observation(
        self,
        *,
        name: str,
        as_type: str = "span",
        input: Any = None,
        metadata: Any = None,
        model: str | None = None,
        trace_context: dict[str, Any] | None = None,
        **kwargs: Any,
    ):
        from contextlib import contextmanager

        from opentelemetry import context as otel_context

        if self._fail_on_start:
            raise RuntimeError("langfuse start outage")

        @contextmanager
        def _cm():
            self._counter += 1
            span_id = f"span-{self._counter}"
            parent_id = otel_context.get_value(self._OTEL_KEY)
            active_trace_id = otel_context.get_value(self._OTEL_TRACE_KEY)
            if isinstance(active_trace_id, str):
                trace_id = active_trace_id
            elif trace_context and isinstance(trace_context.get("trace_id"), str):
                trace_id = trace_context["trace_id"]
            else:
                trace_id = f"trace-{self._counter}"

            record: dict[str, Any] = {
                "id": span_id,
                "parent_id": parent_id,
                "trace_id": trace_id,
                "name": name,
                "as_type": as_type,
                "model": model,
                "input": input,
                "output": None,
                "metadata": metadata,
                "level": None,
                "status_message": None,
                "trace_context": trace_context,
                "updates": [],
                "trace_updates": [],
            }
            self.observations.append(record)
            ctx = otel_context.set_value(self._OTEL_KEY, span_id)
            ctx = otel_context.set_value(self._OTEL_TRACE_KEY, trace_id, context=ctx)
            token = otel_context.attach(ctx)
            span = _RecordingSpan(
                record,
                fail_on_update=self._fail_on_update,
                fail_on_exit=self._fail_on_exit,
            )
            try:
                yield span
            finally:
                otel_context.detach(token)
                if self._fail_on_exit:
                    raise RuntimeError("langfuse exit outage")

        return _cm()

    def flush(self) -> None:
        return None

    def shutdown(self) -> None:
        return None


def _enable_langfuse_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LANGFUSE_ENABLED", "true")
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-obs-12345678")  # pragma: allowlist secret
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-lf-obs-87654321")  # pragma: allowlist secret
    monkeypatch.setenv("LANGFUSE_HOST", "https://langfuse.example.com")


def test_embedder_emits_langfuse_observations_masks_errors_and_preserves_hooks(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
):
    from services.knowledge.embedder import KnowledgeEmbedder, _emit_embedding_trace

    _enable_langfuse_env(monkeypatch)
    lf_client = _RecordingLangfuseClient()

    class _FakeSparseResult:
        def __init__(self) -> None:
            self.indices = [1, 2]
            self.values = [0.5, 1.0]

    class _FakeSparseClient:
        model_name = "test-bm25"

        def embed(self, texts: list[str]):
            return [_FakeSparseResult() for _ in texts]

        def query_embed(self, query: str):
            return iter([_FakeSparseResult()])

    embedder = KnowledgeEmbedder(
        endpoint_url="http://localhost:8080/v1",
        model_name="text-embedding-3-small",
        api_key="mock-key",  # pragma: allowlist secret
        batch_size=2,
        sparse_model=_FakeSparseClient(),
        use_task_prompting=False,
    )
    embedder._client = MagicMock()
    embedder._client.embeddings.create.side_effect = [
        SimpleNamespace(
            data=[
                SimpleNamespace(index=0, embedding=[0.1] * 768),
                SimpleNamespace(index=1, embedding=[0.2] * 768),
            ],
            usage=SimpleNamespace(prompt_tokens=200, total_tokens=200),
        ),
        SimpleNamespace(
            data=[SimpleNamespace(index=0, embedding=[0.3] * 768)],
            usage=SimpleNamespace(prompt_tokens=50, total_tokens=50),
        ),
    ]

    local_handler = HelpdeskTraceCallbackHandler(
        workspace_id="moc-mien-florist",
        conversation_id="conv-emb",
        run_id="run-emb",
        base_dir=str(tmp_path),
    )
    callable_events: list[dict[str, Any]] = []

    from observability.langfuse_client import langfuse_observation

    with patch("langfuse.Langfuse", return_value=lf_client):
        with langfuse_observation("test.embedder.parent"):
            embedder.embed_texts(["Chunk body secret 0901234567", "Chunk 2"], trace_callback=local_handler)
            embedder.embed_query("Gọi 0901234567 để đặt hoa", trace_callback=callable_events.append)
            embedder.embed_sparse_texts(["Chunk A", "Chunk B"], trace_callback=local_handler)
            embedder.embed_sparse_query("hoa hồng", trace_callback=callable_events.append)

            # Error path masks PII/secrets in Langfuse observation
            embedder._client.embeddings.create.side_effect = RuntimeError(
                "Upstream failed for 0901234567 with sk-lf-secretkey12345678"  # pragma: allowlist secret
            )
            with pytest.raises(RuntimeError):
                embedder.embed_query("test error", trace_callback=callable_events.append)

            # Direct _emit_embedding_trace without trace_callback still emits Langfuse observation inside active trace
            _emit_embedding_trace(
                None,
                operation="custom_embed",
                batch_size=3,
                latency_ms=12.5,
                status="success",
                model_name="text-embedding-3-small",
            )

    embedding_observations = [obs for obs in lf_client.observations if obs["as_type"] == "embedding"]
    assert len(embedding_observations) == 6
    by_name = [obs["name"] for obs in embedding_observations]
    assert by_name == [
        "kb.embedding.embed_texts",
        "kb.embedding.embed_query",
        "kb.embedding.embed_sparse_texts",
        "kb.embedding.embed_sparse_query",
        "kb.embedding.embed_query",
        "kb.embedding.custom_embed",
    ]
    assert all(obs["as_type"] == "embedding" for obs in embedding_observations)

    # Raw chunk body must not appear in Langfuse embedding span attributes; usage_details and cost_details are recorded
    dense_batch_obs = embedding_observations[0]
    assert "Chunk body secret" not in str(dense_batch_obs)
    assert dense_batch_obs["model"] == "text-embedding-3-small"
    assert dense_batch_obs["metadata"]["batch_size"] == 2
    assert dense_batch_obs["metadata"]["status"] == "success"
    assert dense_batch_obs["usage_details"] == {"input": 200, "total": 200}
    assert dense_batch_obs["cost_details"] == {"input": pytest.approx(0.000004), "total": pytest.approx(0.000004)}
    assert dense_batch_obs["metadata"]["prompt_tokens"] == 200
    assert dense_batch_obs["metadata"]["total_tokens"] == 200
    assert dense_batch_obs["metadata"]["estimated_cost_usd"] == pytest.approx(0.000004)
    assert not dense_batch_obs["metadata"].get("unpriced_model")

    dense_query_obs = embedding_observations[1]
    assert dense_query_obs["usage_details"] == {"input": 50, "total": 50}
    assert dense_query_obs["cost_details"] == {"input": pytest.approx(0.000001), "total": pytest.approx(0.000001)}

    sparse_batch_obs = embedding_observations[2]
    assert sparse_batch_obs["model"] == "test-bm25"
    assert sparse_batch_obs["metadata"]["batch_size"] == 2
    assert "cost_details" not in sparse_batch_obs

    # Masked error in Langfuse observation
    err_obs = embedding_observations[4]
    assert err_obs["level"] == "ERROR"
    assert "cost_details" not in err_obs
    assert "0901234567" not in (err_obs["status_message"] or "")
    assert "sk-lf-secretkey12345678" not in (err_obs["status_message"] or "")  # pragma: allowlist secret
    assert REDACTED_PHONE in (err_obs["status_message"] or "")
    assert REDACTED_SECRET in (err_obs["status_message"] or "")

    direct_no_usage_obs = embedding_observations[5]
    assert "cost_details" not in direct_no_usage_obs

    # Backward-compatible callable hook & local JSONL handler both received events
    assert [ev["operation"] for ev in callable_events] == ["embed_query", "embed_sparse_query", "embed_query"]
    assert any(ev.get("operation") == "embed_texts" for ev in local_handler.embedding_calls)
    assert any(ev.get("operation") == "embed_sparse_texts" for ev in local_handler.embedding_calls)


def test_embedder_cost_details_for_overrides_unpriced_direct_and_fail_open(
    monkeypatch: pytest.MonkeyPatch,
):
    from observability.langfuse_client import get_langfuse_status, langfuse_observation, reset_langfuse_client
    from services.knowledge.embedder import KnowledgeEmbedder, _emit_embedding_trace

    _enable_langfuse_env(monkeypatch)
    monkeypatch.setenv("MODEL_PRICING_OVERRIDES", '{"custom-embed-v1": [0.5, 0.0]}')
    lf_client = _RecordingLangfuseClient()

    override_embedder = KnowledgeEmbedder(
        endpoint_url="http://localhost:8080/v1",
        model_name="custom-embed-v1",
        api_key="mock-key",  # pragma: allowlist secret
        sparse_model=MagicMock(),
        use_task_prompting=False,
    )
    override_embedder._client = MagicMock()
    override_embedder._client.embeddings.create.return_value = SimpleNamespace(
        data=[SimpleNamespace(index=0, embedding=[0.1] * 768)],
        usage=SimpleNamespace(prompt_tokens=1000, total_tokens=1000),
    )

    unpriced_embedder = KnowledgeEmbedder(
        endpoint_url="http://localhost:8080/v1",
        model_name="unknown-unpriced-embed",
        api_key="mock-key",  # pragma: allowlist secret
        sparse_model=MagicMock(),
        use_task_prompting=False,
    )
    unpriced_embedder._client = MagicMock()
    unpriced_embedder._client.embeddings.create.return_value = SimpleNamespace(
        data=[SimpleNamespace(index=0, embedding=[0.2] * 768)],
        usage=SimpleNamespace(prompt_tokens=1000, total_tokens=1000),
    )

    with patch("langfuse.Langfuse", return_value=lf_client):
        with langfuse_observation("test.embedder.cost_details.parent"):
            # 1. Custom model priced via MODEL_PRICING_OVERRIDES forwards native cost_details
            override_embedder.embed_query("pricing override query")

            # 2. Unpriced model omits cost_details to avoid writing a false $0.00 override
            unpriced_embedder.embed_query("unpriced model query")

            # 3. Direct _emit_embedding_trace: priced, unpriced, and tokenless
            _emit_embedding_trace(
                None,
                operation="direct_priced",
                batch_size=2,
                latency_ms=10.0,
                status="success",
                model_name="custom-embed-v1",
                prompt_tokens=500,
                total_tokens=500,
                estimated_cost_usd=0.00025,
                unpriced_model=False,
            )
            _emit_embedding_trace(
                None,
                operation="direct_unpriced",
                batch_size=2,
                latency_ms=10.0,
                status="success",
                model_name="unknown-unpriced-embed",
                prompt_tokens=500,
                total_tokens=500,
                estimated_cost_usd=0.0,
                unpriced_model=True,
            )
            _emit_embedding_trace(
                None,
                operation="direct_no_tokens",
                batch_size=2,
                latency_ms=10.0,
                status="success",
                model_name="custom-embed-v1",
                estimated_cost_usd=0.00025,
                unpriced_model=False,
            )

    embedding_observations = [obs for obs in lf_client.observations if obs["as_type"] == "embedding"]
    assert len(embedding_observations) == 5

    override_obs = embedding_observations[0]
    assert override_obs["model"] == "custom-embed-v1"
    assert override_obs["usage_details"] == {"input": 1000, "total": 1000}
    assert override_obs["cost_details"] == {"input": pytest.approx(0.0005), "total": pytest.approx(0.0005)}
    assert override_obs["metadata"]["estimated_cost_usd"] == pytest.approx(0.0005)
    assert not override_obs["metadata"].get("unpriced_model")

    unpriced_obs = embedding_observations[1]
    assert unpriced_obs["model"] == "unknown-unpriced-embed"
    assert unpriced_obs["usage_details"] == {"input": 1000, "total": 1000}
    assert "cost_details" not in unpriced_obs
    assert unpriced_obs["metadata"]["estimated_cost_usd"] == pytest.approx(0.0)
    assert unpriced_obs["metadata"]["unpriced_model"] is True

    direct_priced_obs = embedding_observations[2]
    assert direct_priced_obs["usage_details"] == {"input": 500, "total": 500}
    assert direct_priced_obs["cost_details"] == {"input": pytest.approx(0.00025), "total": pytest.approx(0.00025)}
    assert direct_priced_obs["metadata"]["estimated_cost_usd"] == pytest.approx(0.00025)

    direct_unpriced_obs = embedding_observations[3]
    assert direct_unpriced_obs["usage_details"] == {"input": 500, "total": 500}
    assert "cost_details" not in direct_unpriced_obs
    assert direct_unpriced_obs["metadata"]["unpriced_model"] is True

    direct_no_tokens_obs = embedding_observations[4]
    assert "usage_details" not in direct_no_tokens_obs
    assert "cost_details" not in direct_no_tokens_obs

    # 4. Fail-open when observation.update() fails with cost_details
    reset_langfuse_client()
    failing_lf_client = _RecordingLangfuseClient(fail_on_update=True)
    with patch("langfuse.Langfuse", return_value=failing_lf_client):
        with langfuse_observation("test.embedder.cost_details.fail_open_parent"):
            vec = override_embedder.embed_query("fail-open query")
    assert len(vec) == 768
    status = get_langfuse_status()
    assert status["error_count"] >= 1
    assert "observation_update" in (status["last_error"] or "")


def test_retriever_emits_nested_langfuse_spans_for_query_and_read_chunks(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
):
    from services.knowledge.embedder import KnowledgeEmbedder
    from services.knowledge.retriever import KnowledgeRetriever
    from services.knowledge.schemas import ChunkMetadata, DocType

    _enable_langfuse_env(monkeypatch)
    lf_client = _RecordingLangfuseClient()

    class _FakeSparseResult:
        indices = [1]
        values = [1.0]

    class _FakeSparseClient:
        model_name = "test-bm25"

        def embed(self, texts: list[str]):
            return [_FakeSparseResult() for _ in texts]

        def query_embed(self, query: str):
            return iter([_FakeSparseResult()])

    embedder = KnowledgeEmbedder(
        endpoint_url="http://localhost:8080/v1",
        model_name="test-dense-embed",
        api_key="mock-key",  # pragma: allowlist secret
        sparse_model=_FakeSparseClient(),
        use_task_prompting=False,
    )
    embedder._client = MagicMock()
    embedder._client.embeddings.create.return_value = SimpleNamespace(
        data=[SimpleNamespace(index=0, embedding=[1.0] + [0.0] * 767)],
        usage=SimpleNamespace(prompt_tokens=15, total_tokens=15),
    )

    meta = ChunkMetadata(
        doc_id="faq/shipping.md",
        content_sha256="a" * 64,
        version=1,
        title="Chính sách giao hàng",
        doc_type=DocType.MARKDOWN,
        location="Giao hàng",
        heading_path=["Giao hàng"],
        chunk_index=0,
        chunk_count=1,
        embedding_model="test-dense-embed",
        indexed_at="2026-01-01T00:00:00Z",
        page_content="RAW_CHUNK_BODY_SHOULD_STAY_OUT_OF_LANGFUSE",
    )
    scored_point = MagicMock()
    scored_point.id = "pt-1"
    scored_point.payload = meta.model_dump()
    scored_point.vector = {"dense": [1.0] + [0.0] * 767}

    mock_vs = MagicMock()
    mock_vs.hybrid_query.return_value = [scored_point]
    mock_vs.scroll_document_chunks.return_value = [MagicMock(id="pt-1", payload=meta.model_dump())]

    retriever = KnowledgeRetriever(vector_store=mock_vs, embedder=embedder)
    local_handler = HelpdeskTraceCallbackHandler(
        workspace_id="moc-mien-florist",
        conversation_id="conv-ret",
        run_id="run-ret",
        base_dir=str(tmp_path),
    )

    with patch("langfuse.Langfuse", return_value=lf_client):
        res = retriever.query(
            workspace_id="moc-mien-florist",
            query_text="Phí ship cho số 0901234567 là bao nhiêu?",
            top_k=3,
            relevance_threshold=0.5,
            trace_callback=local_handler,
        )
        read_res = retriever.read_chunks(
            workspace_id="moc-mien-florist",
            doc_id="faq/shipping.md",
            start_chunk=0,
            limit=2,
            trace_callback=local_handler,
        )

    assert len(res.chunks) == 1
    assert len(read_res.chunks) == 1

    obs_by_name = {obs["name"]: obs for obs in lf_client.observations}
    assert "kb.retrieve" in obs_by_name
    assert "kb.embedding.embed_query" in obs_by_name
    assert "kb.embedding.embed_sparse_query" in obs_by_name
    assert "kb.read_chunks" in obs_by_name

    ret_obs = obs_by_name["kb.retrieve"]
    assert ret_obs["as_type"] == "retriever"
    assert "0901234567" not in str(ret_obs["input"])
    assert REDACTED_PHONE in str(ret_obs["input"])
    assert ret_obs["output"]["documents_count"] == 1
    assert ret_obs["metadata"]["scores"] == [1.0]
    assert "RAW_CHUNK_BODY_SHOULD_STAY_OUT_OF_LANGFUSE" not in str(ret_obs)

    # Dense and sparse query embedding spans must nest directly under kb.retrieve
    assert obs_by_name["kb.embedding.embed_query"]["parent_id"] == ret_obs["id"]
    assert obs_by_name["kb.embedding.embed_sparse_query"]["parent_id"] == ret_obs["id"]
    assert obs_by_name["kb.embedding.embed_query"]["trace_id"] == ret_obs["trace_id"]

    # Local JSONL handler still recorded both retrieval and embedding events
    assert local_handler.rag_retrieval is not None
    assert local_handler.rag_retrieval["documents_count"] == 1
    assert any(ev.get("operation") == "embed_query" for ev in local_handler.embedding_calls)
    assert any(ev.get("operation") == "embed_sparse_query" for ev in local_handler.embedding_calls)


def test_faq_agent_propagates_child_config_and_nests_retrieval_under_turn_trace(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
):
    from langchain_core.messages import AIMessage

    from agents.uc02_faq.agent import FaqAgent
    from services.knowledge.embedder import KnowledgeEmbedder
    from services.knowledge.retriever import KnowledgeRetriever
    from services.knowledge.schemas import ChunkMetadata, DocType

    _enable_langfuse_env(monkeypatch)
    lf_client = _RecordingLangfuseClient()

    class _FakeSparseResult:
        indices = [1]
        values = [1.0]

    class _FakeSparseClient:
        model_name = "test-bm25"

        def query_embed(self, query: str):
            return iter([_FakeSparseResult()])

    embedder = KnowledgeEmbedder(
        endpoint_url="http://localhost:8080/v1",
        model_name="test-dense-embed",
        api_key="mock-key",  # pragma: allowlist secret
        sparse_model=_FakeSparseClient(),
        use_task_prompting=False,
    )
    embedder._client = MagicMock()
    embedder._client.embeddings.create.return_value = SimpleNamespace(
        data=[SimpleNamespace(index=0, embedding=[1.0] + [0.0] * 767)],
        usage=SimpleNamespace(prompt_tokens=15, total_tokens=15),
    )

    meta = ChunkMetadata(
        doc_id="faq/hours.md",
        content_sha256="b" * 64,
        version=1,
        title="Giờ mở cửa",
        doc_type=DocType.MARKDOWN,
        location="Giờ mở cửa",
        heading_path=["Giờ mở cửa"],
        chunk_index=0,
        chunk_count=1,
        embedding_model="test-dense-embed",
        indexed_at="2026-01-01T00:00:00Z",
        page_content="Shop mở cửa từ 08:00 đến 21:00 mỗi ngày.",
    )
    scored_point = MagicMock()
    scored_point.id = "pt-hours"
    scored_point.payload = meta.model_dump()
    scored_point.vector = {"dense": [1.0] + [0.0] * 767}

    mock_vs = MagicMock()
    mock_vs.hybrid_query.return_value = [scored_point]
    retriever = KnowledgeRetriever(vector_store=mock_vs, embedder=embedder)

    class _StubBound:
        def invoke(self, _messages: Any, *, config: Any = None) -> AIMessage:
            return AIMessage(content="", tool_calls=[])

    class _StubStructured:
        def invoke(self, _messages: Any, *, config: Any = None) -> dict[str, Any]:
            return {
                "answerable": True,
                "answer": "Dạ shop mở cửa từ 08:00 đến 21:00 mỗi ngày ạ.",
                "citations": [{"source": 1, "quote": "Shop mở cửa từ 08:00 đến 21:00 mỗi ngày."}],
            }

    class _StubLLM:
        def bind_tools(self, _tools: Any) -> _StubBound:
            return _StubBound()

        def with_structured_output(self, _schema: Any) -> _StubStructured:
            return _StubStructured()

    with (
        patch("langfuse.Langfuse", return_value=lf_client),
        patch("langfuse.langchain.CallbackHandler", _FakeLangfuseCallbackHandler),
    ):
        cfg = create_traced_config(
            workspace_id="moc-mien-florist",
            conversation_id="conv-faq-lf",
            run_id="run-faq-lf",
            base_dir=str(tmp_path),
        )
        agent = FaqAgent(
            workspace_id="moc-mien-florist",
            retriever=retriever,
            llm=_StubLLM(),
            business_name="Mộc Miên",
        )
        with lf_client.start_as_current_observation(name="chat.turn", as_type="span"):
            res = agent.answer("Shop mở cửa từ mấy giờ mỗi ngày?", config=cfg)

    assert res["no_info"] is False
    turn_span = next(o for o in lf_client.observations if o["name"] == "chat.turn")
    ret_span = next(o for o in lf_client.observations if o["name"] == "kb.retrieve")
    dense_span = next(o for o in lf_client.observations if o["name"] == "kb.embedding.embed_query")
    sparse_span = next(o for o in lf_client.observations if o["name"] == "kb.embedding.embed_sparse_query")

    assert ret_span["parent_id"] == turn_span["id"]
    assert dense_span["parent_id"] == ret_span["id"]
    assert sparse_span["parent_id"] == ret_span["id"]
    assert ret_span["trace_id"] == turn_span["trace_id"]

    handler = get_trace_handler(cfg)
    assert handler is not None
    assert handler.rag_retrieval is not None
    assert handler.rag_retrieval["documents_count"] == 1
    assert any(ev.get("operation") == "embed_query" for ev in handler.embedding_calls)


def test_ingestion_pipeline_ingest_reindex_rollback_emit_root_traces_and_nested_embeddings(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
):
    from services.knowledge.embedder import KnowledgeEmbedder
    from services.knowledge.pipeline import IngestionPipeline
    from services.knowledge.schemas import (
        DocType,
        DocumentManifest,
        DocumentMetadata,
        DocumentState,
        IngestionStatus,
    )

    _enable_langfuse_env(monkeypatch)
    lf_client = _RecordingLangfuseClient()

    class _FakeSparseResult:
        indices = [1, 2]
        values = [0.5, 1.0]

    class _FakeSparseClient:
        model_name = "test-bm25"

        def embed(self, texts: list[str]):
            return [_FakeSparseResult() for _ in texts]

    embedder = KnowledgeEmbedder(
        endpoint_url="http://localhost:8080/v1",
        model_name="test-dense-embed",
        api_key="mock-key",  # pragma: allowlist secret
        sparse_model=_FakeSparseClient(),
        use_task_prompting=False,
    )
    embedder._client = MagicMock()
    embedder._client.embeddings.create.side_effect = lambda *, model, input: SimpleNamespace(
        data=[SimpleNamespace(index=i, embedding=[0.1] * 768) for i, _ in enumerate(input)],
        usage=SimpleNamespace(prompt_tokens=len(input) * 10, total_tokens=len(input) * 10),
    )

    doc_root = tmp_path / "docs"
    doc_root.mkdir()
    doc_file = doc_root / "policy.md"
    raw_content = "# Policy\n\nSECRET_CHUNK_BODY_MUST_NOT_LEAK_TO_LANGFUSE\n"
    doc_file.write_text(raw_content, encoding="utf-8")

    mock_doc_store = MagicMock()
    mock_doc_store.get_doc_key.return_value = "policy-key"
    mock_doc_store.get_manifest.return_value = None
    mock_doc_store.check_ingest_candidate.return_value = (1, False, None)
    mock_doc_store.read_version_content.return_value = raw_content.encode("utf-8")
    mock_doc_store.get_version_metadata.return_value = DocumentMetadata(
        doc_id="policy.md",
        doc_key="policy-key",
        filename="policy.md",
        doc_type=DocType.MARKDOWN,
        title="Policy",
        version=1,
        sha256="c" * 64,
        size_bytes=len(raw_content),
        content_key="documents/policy-key/versions/000001/content",
        created_by="admin",
        created_at="2026-01-01T00:00:00Z",
    )

    mock_vs = MagicMock()
    pipeline = IngestionPipeline(
        document_store=mock_doc_store,
        vector_store=mock_vs,
        embedder=embedder,
    )

    with patch("langfuse.Langfuse", return_value=lf_client):
        ingest_status = pipeline.ingest(
            file_path=doc_file,
            workspace_id="moc-mien-florist",
            actor="admin-1",
            ingestion_root=doc_root,
        )
        assert ingest_status.status == IngestionStatus.ACTIVE

        mock_doc_store.get_manifest.return_value = DocumentManifest(
            workspace_id="moc-mien-florist",
            doc_id="policy.md",
            doc_key="policy-key",
            doc_type=DocType.MARKDOWN,
            state=DocumentState.ACTIVE,
            active_version=2,
            latest_version=2,
            indexed_version=2,
            active_sha256="c" * 64,
            latest_sha256="c" * 64,
            created_at="2026-01-01T00:00:00Z",
            updated_at="2026-01-01T00:00:00Z",
        )
        reindex_status = pipeline.reindex(
            workspace_id="moc-mien-florist",
            doc_id="policy.md",
            actor="admin-1",
        )
        assert reindex_status.status == IngestionStatus.ACTIVE

        rollback_status = pipeline.rollback(
            workspace_id="moc-mien-florist",
            doc_id="policy.md",
            target_version=1,
            actor="admin-1",
            reason="revert test",
        )
        assert rollback_status.status == IngestionStatus.ACTIVE

    # Verify each operation opened its own root trace with nested kb.embed_chunks -> dense & sparse embeddings
    for op in ("ingest", "reindex", "rollback"):
        root = next(o for o in lf_client.observations if o["name"] == f"kb.{op}")
        assert root["parent_id"] is None
        assert root["metadata"]["workspace_id"] == "moc-mien-florist"
        assert root["metadata"]["operation"] == op
        assert root["metadata"]["doc_id"] == "policy.md"
        assert any("ws:moc-mien-florist" in (u.get("tags") or []) for u in root["trace_updates"])
        assert any(f"op:{op}" in (u.get("tags") or []) for u in root["trace_updates"])

        embed_chunks = next(
            o for o in lf_client.observations if o["name"] == "kb.embed_chunks" and o["parent_id"] == root["id"]
        )
        dense_child = next(
            o
            for o in lf_client.observations
            if o["name"] == "kb.embedding.embed_texts" and o["parent_id"] == embed_chunks["id"]
        )
        sparse_child = next(
            o
            for o in lf_client.observations
            if o["name"] == "kb.embedding.embed_sparse_texts" and o["parent_id"] == embed_chunks["id"]
        )
        assert dense_child["trace_id"] == root["trace_id"]
        assert sparse_child["trace_id"] == root["trace_id"]

    # Bounded metadata: raw chunk body must never appear in any Langfuse observation
    assert "SECRET_CHUNK_BODY_MUST_NOT_LEAK_TO_LANGFUSE" not in str(lf_client.observations)


@pytest.mark.asyncio
async def test_knowledge_service_query_propagates_otel_context_across_executor(
    monkeypatch: pytest.MonkeyPatch,
):
    from services.knowledge.embedder import KnowledgeEmbedder
    from services.knowledge.retriever import KnowledgeRetriever
    from services.knowledge.schemas import ChunkMetadata, DocType, QueryStatus
    from services.knowledge.service import KnowledgeService

    _enable_langfuse_env(monkeypatch)
    lf_client = _RecordingLangfuseClient()

    class _FakeSparseResult:
        indices = [1]
        values = [1.0]

    class _FakeSparseClient:
        model_name = "test-bm25"

        def query_embed(self, query: str):
            return iter([_FakeSparseResult()])

    embedder = KnowledgeEmbedder(
        endpoint_url="http://localhost:8080/v1",
        model_name="test-dense-embed",
        api_key="mock-key",  # pragma: allowlist secret
        sparse_model=_FakeSparseClient(),
        use_task_prompting=False,
    )
    embedder._client = MagicMock()
    embedder._client.embeddings.create.return_value = SimpleNamespace(
        data=[SimpleNamespace(index=0, embedding=[1.0] + [0.0] * 767)],
        usage=SimpleNamespace(prompt_tokens=10, total_tokens=10),
    )

    meta = ChunkMetadata(
        doc_id="faq/warranty.md",
        content_sha256="d" * 64,
        version=1,
        title="Bảo hành",
        doc_type=DocType.MARKDOWN,
        location="Bảo hành",
        heading_path=["Bảo hành"],
        chunk_index=0,
        chunk_count=1,
        embedding_model="test-dense-embed",
        indexed_at="2026-01-01T00:00:00Z",
        page_content="Bảo hành 7 ngày.",
    )
    scored_point = MagicMock()
    scored_point.id = "pt-w"
    scored_point.payload = meta.model_dump()
    scored_point.vector = {"dense": [1.0] + [0.0] * 767}

    mock_vs = MagicMock()
    mock_vs.hybrid_query.return_value = [scored_point]
    retriever = KnowledgeRetriever(vector_store=mock_vs, embedder=embedder)

    mock_pipeline = MagicMock()
    mock_pipeline.dry_run = False
    service = KnowledgeService(
        retriever=retriever,
        pipeline=mock_pipeline,
    )
    try:
        with patch("langfuse.Langfuse", return_value=lf_client):
            # 1. Standalone query -> opens root kb.query trace and nests worker-thread spans
            result = await service.query(
                workspace_id="moc-mien-florist",
                query_text="Chính sách bảo hành cho 0901234567?",
                top_k=3,
                relevance_threshold=0.5,
            )
            assert result.status == QueryStatus.RETRIEVED

            # 2. Query inside an active parent trace -> does not open a duplicate root kb.query span
            with lf_client.start_as_current_observation(name="parent.request", as_type="span"):
                nested_result = await service.query(
                    workspace_id="moc-mien-florist",
                    query_text="Chính sách bảo hành?",
                    top_k=3,
                    relevance_threshold=0.5,
                )
                assert nested_result.status == QueryStatus.RETRIEVED
    finally:
        await service.close()

    kb_queries = [o for o in lf_client.observations if o["name"] == "kb.query"]
    assert len(kb_queries) == 1
    root = kb_queries[0]
    assert root["parent_id"] is None
    assert "0901234567" not in str(root["input"])
    assert REDACTED_PHONE in str(root["input"])
    assert root["output"]["documents_count"] == 1

    # Worker-thread retrieval and embedding spans nested inside root kb.query
    ret_first = next(o for o in lf_client.observations if o["name"] == "kb.retrieve" and o["parent_id"] == root["id"])
    emb_first = next(
        o
        for o in lf_client.observations
        if o["name"] == "kb.embedding.embed_query" and o["parent_id"] == ret_first["id"]
    )
    assert ret_first["trace_id"] == root["trace_id"]
    assert emb_first["trace_id"] == root["trace_id"]

    # Second call nested directly under parent.request without creating a duplicate kb.query root
    parent_span = next(o for o in lf_client.observations if o["name"] == "parent.request")
    ret_second = next(
        o for o in lf_client.observations if o["name"] == "kb.retrieve" and o["parent_id"] == parent_span["id"]
    )
    assert ret_second["trace_id"] == parent_span["trace_id"]


def test_partial_review_gate_propagates_child_config_to_reviewer_and_brand_voice(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
):
    from langchain_core.messages import AIMessage
    from langchain_core.outputs import ChatGeneration, LLMResult

    from agents.uc08_reviewer.agent import (
        ExtractedBrandVoiceRules,
        ExtractedPolicyRules,
        ReplyReview,
        ReviewContext,
        ReviewerAgent,
    )

    _enable_langfuse_env(monkeypatch)
    lf_client = _RecordingLangfuseClient()

    seen_review_configs: list[Any] = []
    seen_brand_voice_configs: list[Any] = []

    class _FakeReviewerLLM:
        def with_structured_output(self, schema: Any):
            class _Structured:
                def invoke(self, _messages: Any, *, config: Any = None):
                    seen_review_configs.append(config)
                    # Simulate LangChain callback dispatch for token accounting & Langfuse/local tracing
                    cbs = extract_callbacks(config)
                    llm_result = LLMResult(
                        generations=[[ChatGeneration(message=AIMessage(content="ok"))]],
                        llm_output={
                            "token_usage": {
                                "prompt_tokens": 120,
                                "completion_tokens": 35,
                                "total_tokens": 155,
                            },
                            "model_name": "test-reviewer-model",
                        },
                    )
                    run_uid = uuid.uuid4()
                    for cb in cbs:
                        if hasattr(cb, "on_llm_start"):
                            cb.on_llm_start({"name": "test-reviewer-model"}, ["prompt"], run_id=run_uid)
                        if hasattr(cb, "on_llm_end"):
                            cb.on_llm_end(llm_result, run_id=run_uid)
                    if schema is ReplyReview:
                        return ReplyReview(verdict="approve", findings=[])
                    if schema is ExtractedBrandVoiceRules:
                        seen_brand_voice_configs.append(config)
                        return ExtractedBrandVoiceRules()
                    return ExtractedPolicyRules()

            return _Structured()

    reviewer = ReviewerAgent(workspace_id="moc-mien-florist", llm=cast(Any, _FakeReviewerLLM()))

    # Build minimal orchestrator with real ReviewerAgent enabled
    orch = _build_review_orchestrator(tmp_path)
    orch.enable_reviewer = True
    orch.reviewer = reviewer

    with (
        patch("langfuse.Langfuse", return_value=lf_client),
        patch("langfuse.langchain.CallbackHandler", _FakeLangfuseCallbackHandler),
        patch(
            "agents.uc08_reviewer.agent.extract_policy_rules",
            return_value=ExtractedPolicyRules(),
        ),
        patch(
            "agents.uc08_reviewer.agent.extract_brand_voice_rules",
            side_effect=lambda ws, bv, *, llm=None, session_id=None, config=None: (
                seen_brand_voice_configs.append(config) or ExtractedBrandVoiceRules()
            ),
        ),
    ):
        tokens = TokenUsageCounter()
        cfg = create_traced_config(
            workspace_id="moc-mien-florist",
            conversation_id="conv-partial-gate",
            run_id="run-partial-gate",
            base_dir=str(tmp_path),
            extra_callbacks=[tokens],
        )
        state: dict[str, Any] = {
            "session_id": "conv-partial-gate",
            "run_id": "run-partial-gate",
            "input": {"message": "Shop mở cửa mấy giờ?", "history": []},
        }
        passed = orch._branch_passes_partial_gate(
            cast(Any, state),
            "Dạ shop mở cửa từ 08:00 đến 21:00 mỗi ngày ạ.",
            intent={"intents": ["faq"], "primary_intent": "faq", "sentiment": "neutral"},
            review_triggers=frozenset(),
            config=cfg,
        )

    assert passed is True
    assert len(seen_review_configs) >= 1
    assert all(c is not None for c in seen_review_configs)
    assert len(seen_brand_voice_configs) >= 1
    assert all(c is not None for c in seen_brand_voice_configs)

    # Verify Langfuse callback, local JSONL handler, and token counter all propagated
    review_cbs = extract_callbacks(seen_review_configs[-1])
    assert any(isinstance(cb, _FakeLangfuseCallbackHandler) for cb in review_cbs)
    assert any(isinstance(cb, HelpdeskTraceCallbackHandler) for cb in review_cbs)
    assert tokens in review_cbs
    assert tokens.prompt_tokens == 120
    assert tokens.completion_tokens == 35
    assert tokens.prompt_tokens + tokens.completion_tokens == 155

    handler = get_trace_handler(cfg)
    assert handler is not None
    assert handler.token_usage["prompt_tokens"] >= 120
    assert handler.token_usage["completion_tokens"] >= 35

    # Direct _check_brand_voice call also forwards explicit config to extract_brand_voice_rules
    direct_bv_configs: list[Any] = []
    with patch(
        "agents.uc08_reviewer.agent.extract_brand_voice_rules",
        side_effect=lambda ws, bv, *, llm=None, session_id=None, config=None: (
            direct_bv_configs.append(config) or ExtractedBrandVoiceRules()
        ),
    ):
        ctx = ReviewContext(
            workspace_id="moc-mien-florist",
            session_id="conv-bv",
            customer_message="hi",
            draft="Dạ shop hỗ trợ anh/chị ngay ạ.",
        )
        reviewer._check_brand_voice(ctx, config=cfg)
    assert direct_bv_configs == [cfg]


@pytest.mark.asyncio
async def test_langfuse_disabled_and_outage_fail_open_across_kb_and_embeddings(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
):
    from services.knowledge.embedder import KnowledgeEmbedder
    from services.knowledge.pipeline import IngestionPipeline
    from services.knowledge.retriever import KnowledgeRetriever
    from services.knowledge.schemas import ChunkMetadata, DocType, IngestionStatus, QueryStatus
    from services.knowledge.service import KnowledgeService

    class _FakeSparseResult:
        indices = [1]
        values = [1.0]

    class _FakeSparseClient:
        model_name = "test-bm25"

        def embed(self, texts: list[str]):
            return [_FakeSparseResult() for _ in texts]

        def query_embed(self, query: str):
            return iter([_FakeSparseResult()])

    embedder = KnowledgeEmbedder(
        endpoint_url="http://localhost:8080/v1",
        model_name="test-dense-embed",
        api_key="mock-key",  # pragma: allowlist secret
        sparse_model=_FakeSparseClient(),
        use_task_prompting=False,
    )
    embedder._client = MagicMock()
    embedder._client.embeddings.create.side_effect = lambda *, model, input: SimpleNamespace(
        data=[SimpleNamespace(index=i, embedding=[1.0] + [0.0] * 767) for i, _ in enumerate(input)],
        usage=SimpleNamespace(prompt_tokens=len(input) * 10, total_tokens=len(input) * 10),
    )

    meta = ChunkMetadata(
        doc_id="faq/failopen.md",
        content_sha256="e" * 64,
        version=1,
        title="Fail open",
        doc_type=DocType.MARKDOWN,
        location="Fail open",
        heading_path=["Fail open"],
        chunk_index=0,
        chunk_count=1,
        embedding_model="test-dense-embed",
        indexed_at="2026-01-01T00:00:00Z",
        page_content="Nội dung test fail-open.",
    )
    scored_point = MagicMock()
    scored_point.id = "pt-fo"
    scored_point.payload = meta.model_dump()
    scored_point.vector = {"dense": [1.0] + [0.0] * 767}

    mock_vs = MagicMock()
    mock_vs.hybrid_query.return_value = [scored_point]
    mock_vs.scroll_document_chunks.return_value = [MagicMock(id="pt-fo", payload=meta.model_dump())]
    retriever = KnowledgeRetriever(vector_store=mock_vs, embedder=embedder)

    doc_root = tmp_path / "docs_fo"
    doc_root.mkdir()
    doc_file = doc_root / "failopen.md"
    doc_file.write_text("# Title\n\nBody text.\n", encoding="utf-8")

    mock_doc_store = MagicMock()
    mock_doc_store.get_manifest.return_value = None
    mock_doc_store.check_ingest_candidate.return_value = (1, False, None)
    pipeline = IngestionPipeline(document_store=mock_doc_store, vector_store=mock_vs, embedder=embedder)
    service = KnowledgeService(
        retriever=retriever,
        pipeline=pipeline,
    )

    try:
        # Case A: LANGFUSE_ENABLED=false
        monkeypatch.setenv("LANGFUSE_ENABLED", "false")
        assert len(embedder.embed_texts(["a"])) == 1
        assert len(embedder.embed_sparse_texts(["a"])) == 1
        query_res = await service.query("moc-mien-florist", "test?", relevance_threshold=0.5)
        assert query_res.status == QueryStatus.RETRIEVED
        assert len(retriever.read_chunks("moc-mien-florist", "faq/failopen.md").chunks) == 1
        assert pipeline.ingest(doc_file, "moc-mien-florist", "admin", doc_root).status == IngestionStatus.ACTIVE

        # Case B: Langfuse enabled but start/update/exit raise RuntimeError
        _enable_langfuse_env(monkeypatch)
        for broken_client in (
            _RecordingLangfuseClient(fail_on_start=True),
            _RecordingLangfuseClient(fail_on_update=True, fail_on_exit=True),
        ):
            reset_langfuse_client()
            with patch("langfuse.Langfuse", return_value=broken_client):
                assert len(embedder.embed_texts(["a"])) == 1
                assert len(embedder.embed_sparse_texts(["a"])) == 1
                assert (
                    await service.query("moc-mien-florist", "test outage?", relevance_threshold=0.5)
                ).status == QueryStatus.RETRIEVED
                assert len(retriever.read_chunks("moc-mien-florist", "faq/failopen.md").chunks) == 1
                assert pipeline.ingest(doc_file, "moc-mien-florist", "admin", doc_root).status == IngestionStatus.ACTIVE
    finally:
        await service.close()


# ---------------------------------------------------------------------------
# 8. Rate-limited WARNING logs, telemetry status tracker, readiness, shutdown
#    ordering & guard, retract/delete spans, and _after_context propagation
# ---------------------------------------------------------------------------


def test_runtime_langfuse_failures_increment_status_and_emit_rate_limited_warnings(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
):
    import logging

    import observability.langfuse_client as lf_mod
    from observability.langfuse_client import (
        get_langfuse_status,
        has_active_langfuse_trace,
        langfuse_observation,
        run_with_otel_context,
        set_langfuse_warning_cooldown,
        update_langfuse_observation,
        update_langfuse_trace,
    )

    _enable_langfuse_env(monkeypatch)
    set_langfuse_warning_cooldown(60.0)

    clock = [1000.0]
    monkeypatch.setattr(lf_mod.time, "monotonic", lambda: clock[0])

    caplog.set_level(logging.DEBUG, logger="observability.langfuse_client")

    # 1. update_langfuse_observation failure (repeated twice within cooldown -> 1 WARNING, 2 errors)
    broken_obs = MagicMock()
    broken_obs.update.side_effect = RuntimeError("obs update failed")
    update_langfuse_observation(broken_obs, output={"ok": True})
    update_langfuse_observation(broken_obs, output={"ok": True})

    obs_warnings = [
        r for r in caplog.records if r.levelno == logging.WARNING and "category=observation_update" in r.getMessage()
    ]
    obs_debugs = [
        r for r in caplog.records if r.levelno == logging.DEBUG and "category=observation_update" in r.getMessage()
    ]
    assert len(obs_warnings) == 1
    assert len(obs_debugs) == 2
    assert obs_debugs[0].exc_info is not None

    # After cooldown expires, another WARNING is emitted
    clock[0] += 61.0
    update_langfuse_observation(broken_obs, output={"ok": True})
    obs_warnings_after = [
        r for r in caplog.records if r.levelno == logging.WARNING and "category=observation_update" in r.getMessage()
    ]
    assert len(obs_warnings_after) == 2

    # 2. update_langfuse_trace failure
    broken_obs.update_trace.side_effect = ValueError("trace update failed")
    update_langfuse_trace(broken_obs, name="test-trace")
    assert any(r.levelno == logging.WARNING and "category=trace_update" in r.getMessage() for r in caplog.records)

    # 3. has_active_langfuse_trace failure
    broken_trace_client = MagicMock()
    broken_trace_client.get_current_trace_id.side_effect = RuntimeError("otel broken")
    assert has_active_langfuse_trace(broken_trace_client) is False
    assert any(r.levelno == logging.WARNING and "category=active_trace_check" in r.getMessage() for r in caplog.records)

    # 4. langfuse_observation start & exit failures
    with patch("langfuse.Langfuse", return_value=_RecordingLangfuseClient(fail_on_start=True)):
        with langfuse_observation("test.start_fail") as obs:
            assert obs is None
    assert any(r.levelno == logging.WARNING and "category=observation_start" in r.getMessage() for r in caplog.records)

    # Reset singleton only (keep status check separate) for exit failure test
    with lf_mod._lock:
        lf_mod._client = None
    with patch("langfuse.Langfuse", return_value=_RecordingLangfuseClient(fail_on_exit=True)):
        with langfuse_observation("test.exit_fail") as obs:
            assert obs is not None
    assert any(r.levelno == logging.WARNING and "category=observation_exit" in r.getMessage() for r in caplog.records)

    # 5. run_with_otel_context detach failure
    from opentelemetry import context as otel_context

    with patch.object(otel_context, "detach", side_effect=RuntimeError("detach boom")):
        wrapped = run_with_otel_context(lambda x: x + 1, 41)
        assert wrapped() == 42
    assert any(
        r.levelno == logging.WARNING and "category=otel_context_detach" in r.getMessage() for r in caplog.records
    )

    # 6. create_traced_config handler failure (middleware.py)
    with patch("observability.middleware.create_langfuse_handler", side_effect=RuntimeError("handler boom")):
        cfg = create_traced_config(workspace_id="moc-mien-florist", conversation_id="conv-warn", run_id="run-warn")
    assert get_trace_handler(cfg) is not None
    assert any(
        r.levelno == logging.WARNING and "category=traced_config_handler" in r.getMessage() for r in caplog.records
    )

    status = get_langfuse_status()
    assert status["enabled"] is True
    assert status["error_count"] == 9
    assert status["last_error"] == "traced_config_handler: RuntimeError"


def test_fastapi_lifespan_stores_auth_status_orders_shutdown_and_blocks_post_shutdown_client(
    monkeypatch: pytest.MonkeyPatch,
):
    _enable_langfuse_env(monkeypatch)
    events: list[str] = []

    class _ShutdownFakeLangfuse:
        def __init__(self, **kwargs: Any) -> None:
            events.append("langfuse_init")

        def auth_check(self) -> bool:
            events.append("auth_check")
            return True

        def flush(self) -> None:
            events.append("langfuse_flush")

        def shutdown(self) -> None:
            events.append("langfuse_shutdown")

    def _fake_shutdown_trace_writer() -> None:
        events.append("shutdown_trace_writer")

    async def _fake_kb_close() -> None:
        events.append("knowledge_service.close")

    monkeypatch.setattr("main.shutdown_trace_writer", _fake_shutdown_trace_writer)

    fake_kb = MagicMock()
    fake_kb.startup = AsyncMock()
    fake_kb.close = AsyncMock(side_effect=_fake_kb_close)

    app = create_app()
    app.state.knowledge_service = fake_kb

    with patch("langfuse.Langfuse", _ShutdownFakeLangfuse):
        with TestClient(app) as client:
            ready_resp = client.get("/health/ready")
            assert ready_resp.status_code == 200
            ready_data = ready_resp.json()
            assert ready_data["status"] == "ok"
            assert ready_data["telemetry"] == {
                "enabled": True,
                "auth_verified": True,
                "error_count": 0,
                "last_error": None,
            }

            health_resp = client.get("/health")
            assert health_resp.status_code == 200
            assert set(health_resp.json().keys()) == {"status", "version", "timestamp"}

        # After shutdown: get_langfuse_client() must return None and NOT instantiate a new client
        assert get_langfuse_client() is None

    # Verify strict teardown order:
    # knowledge_service.close -> shutdown_trace_writer -> langfuse flush/shutdown
    assert events.index("knowledge_service.close") < events.index("shutdown_trace_writer")
    assert events.index("shutdown_trace_writer") < events.index("langfuse_flush")
    assert events.index("langfuse_flush") < events.index("langfuse_shutdown")
    assert events.count("langfuse_init") == 1

    # reset_langfuse_client() clears the shutdown guard so tests can re-init cleanly
    reset_langfuse_client()
    with patch("langfuse.Langfuse", _ShutdownFakeLangfuse):
        assert get_langfuse_client() is not None


def test_pipeline_retract_and_delete_emit_langfuse_observations_on_success_and_failure(
    monkeypatch: pytest.MonkeyPatch,
):
    from services.knowledge.pipeline import IngestionPipeline
    from services.knowledge.schemas import DocumentState, IngestionStatus

    _enable_langfuse_env(monkeypatch)
    lf_client = _RecordingLangfuseClient()

    active_manifest = MagicMock(state=DocumentState.ACTIVE, active_version=2)
    retracted_manifest = MagicMock(state=DocumentState.RETRACTED, active_version=2)
    deleted_manifest = MagicMock(state=DocumentState.DELETED, active_version=2)

    mock_doc_store = MagicMock()
    mock_doc_store.get_manifest.return_value = active_manifest
    mock_doc_store.retract.return_value = retracted_manifest
    mock_doc_store.delete_document.return_value = deleted_manifest

    mock_vs = MagicMock()
    pipeline = IngestionPipeline(document_store=mock_doc_store, vector_store=mock_vs, embedder=MagicMock())

    with patch("langfuse.Langfuse", return_value=lf_client):
        # 1. retract success
        res_retract_ok = pipeline.retract("moc-mien-florist", "policy.md", actor="admin-1", reason="outdated")
        assert res_retract_ok.status == IngestionStatus.RETRACTED

        # 2. retract failure (vector store raises)
        mock_vs.delete_document_chunks.side_effect = RuntimeError("qdrant unavailable")
        res_retract_fail = pipeline.retract("moc-mien-florist", "policy.md", actor="admin-1")
        assert res_retract_fail.status == IngestionStatus.FAILED
        mock_vs.delete_document_chunks.side_effect = None

        # 3. delete success (manifest in RETRACTED state)
        mock_doc_store.get_manifest.return_value = retracted_manifest
        res_delete_ok = pipeline.delete("moc-mien-florist", "policy.md", actor="admin-1", reason="purge")
        assert res_delete_ok.status == IngestionStatus.DELETED

        # 4. delete failure (STATE_CONFLICT when manifest is ACTIVE)
        mock_doc_store.get_manifest.return_value = active_manifest
        res_delete_fail = pipeline.delete("moc-mien-florist", "policy.md", actor="admin-1")
        assert res_delete_fail.status == IngestionStatus.FAILED

    retract_obs = [o for o in lf_client.observations if o["name"] == "kb.retract_document"]
    delete_obs = [o for o in lf_client.observations if o["name"] == "kb.delete_document"]
    assert len(retract_obs) == 2
    assert len(delete_obs) == 2

    # Retract success span
    assert retract_obs[0]["metadata"]["workspace_id"] == "moc-mien-florist"
    assert retract_obs[0]["metadata"]["doc_id"] == "policy.md"
    assert retract_obs[0]["metadata"]["status"] == IngestionStatus.RETRACTED.value
    assert retract_obs[0]["level"] is None

    # Retract failure span
    assert retract_obs[1]["metadata"]["workspace_id"] == "moc-mien-florist"
    assert retract_obs[1]["metadata"]["doc_id"] == "policy.md"
    assert retract_obs[1]["metadata"]["status"] == IngestionStatus.FAILED.value
    assert retract_obs[1]["level"] == "ERROR"
    assert retract_obs[1]["status_message"]

    # Delete success span
    assert delete_obs[0]["metadata"]["workspace_id"] == "moc-mien-florist"
    assert delete_obs[0]["metadata"]["doc_id"] == "policy.md"
    assert delete_obs[0]["metadata"]["status"] == IngestionStatus.DELETED.value
    assert delete_obs[0]["level"] is None

    # Delete failure span
    assert delete_obs[1]["metadata"]["workspace_id"] == "moc-mien-florist"
    assert delete_obs[1]["metadata"]["doc_id"] == "policy.md"
    assert delete_obs[1]["metadata"]["status"] == IngestionStatus.FAILED.value
    assert delete_obs[1]["level"] == "ERROR"
    assert "RETRACTED" in (delete_obs[1]["status_message"] or "")


def test_orchestrator_after_context_propagates_config_callbacks_to_pending_write(tmp_path):
    orch = _build_review_orchestrator(tmp_path)
    seen_configs: list[Any] = []

    def _spy_pending_write(state: Any, *, config: Any = None):
        seen_configs.append(config)
        return None

    ext_cb = _FakeLangfuseCallbackHandler(public_key="pk-lf-after-ctx")
    traced_cfg = create_traced_config(
        workspace_id="moc-mien-florist",
        conversation_id="sess-pending-1",
        run_id="run-pending-1",
        base_dir=str(tmp_path),
        extra_callbacks=[ext_cb],
    )

    state: dict[str, Any] = {
        "session_id": "sess-pending-1",
        "run_id": "run-pending-1",
        "awaiting_confirmation": True,
        "message_masked": "ok em",
    }

    with patch.object(orch, "_pending_write", side_effect=_spy_pending_write):
        route = orch._after_context(cast(Any, state), config=traced_cfg)

    assert route == "uc03"
    assert len(seen_configs) == 1
    assert seen_configs[0] is traced_cfg
    assert ext_cb in extract_callbacks(seen_configs[0])

    # Also verify LangGraph compiled StateGraph injects RunnableConfig into _after_context
    seen_configs.clear()
    orch.memory.save_state(
        conversation_id="sess-pending-graph",
        state=orch.memory.load_state("sess-pending-graph").model_copy(
            update={"next_step": "awaiting_confirmation:create_order"}
        ),
        messages=[],
        run_id="run-pending-graph",
    )
    with patch.object(orch, "_pending_write", side_effect=_spy_pending_write):
        with patch("observability.middleware.create_langfuse_handler", return_value=ext_cb):
            orch.handle("ok em", session_id="sess-pending-graph")

    assert len(seen_configs) >= 1
    assert any(ext_cb in extract_callbacks(c) for c in seen_configs if c is not None)


def test_langfuse_observation_delegates_to_sdk_mask_hook_without_double_masking(
    monkeypatch: pytest.MonkeyPatch,
):
    from contextlib import contextmanager

    import observability.tracer as tracer_mod
    from observability.langfuse_client import (
        langfuse_observation,
        update_langfuse_observation,
    )

    _enable_langfuse_env(monkeypatch)
    clear_pii_caches()

    recorded: list[dict[str, Any]] = []

    class _SdkMaskedSpan:
        def __init__(self, client: Any, rec: dict[str, Any]) -> None:
            self._langfuse_client = client
            self._rec = rec

        def update(self, **kwargs: Any) -> _SdkMaskedSpan:
            if "output" in kwargs:
                self._rec["output"] = self._langfuse_client._mask(data=kwargs["output"])
            if "metadata" in kwargs:
                self._rec["metadata"] = self._langfuse_client._mask(data=kwargs["metadata"])
            if "status_message" in kwargs:
                # Langfuse SDK does not apply _mask to status_message
                self._rec["status_message"] = kwargs["status_message"]
            return self

        def update_trace(self, **kwargs: Any) -> _SdkMaskedSpan:
            if "input" in kwargs:
                self._rec["trace_input"] = self._langfuse_client._mask(data=kwargs["input"])
            if "metadata" in kwargs:
                self._rec["trace_metadata"] = self._langfuse_client._mask(data=kwargs["metadata"])
            if "user_id" in kwargs:
                # Langfuse SDK does not apply _mask to user_id
                self._rec["trace_user_id"] = kwargs["user_id"]
            return self

    class _SdkMaskedClient:
        def __init__(self, *, mask: Any = None, **kwargs: Any) -> None:
            self._mask = mask

        def get_current_trace_id(self) -> str | None:
            return None

        def start_as_current_observation(self, *, name: str, input: Any = None, metadata: Any = None, **kwargs: Any):
            @contextmanager
            def _cm():
                rec: dict[str, Any] = {
                    "name": name,
                    "input": self._mask(data=input),
                    "metadata": self._mask(data=metadata),
                }
                recorded.append(rec)
                yield _SdkMaskedSpan(self, rec)

            return _cm()

        def flush(self) -> None:
            return None

        def shutdown(self) -> None:
            return None

    mask_calls: list[Any] = []
    orig_mask_for_trace = tracer_mod.mask_for_trace

    def _spy_mask_for_trace(payload: Any, *, workspace_id: str | None = None) -> Any:
        mask_calls.append(payload)
        return orig_mask_for_trace(payload, workspace_id=workspace_id)

    with (
        patch("langfuse.Langfuse", _SdkMaskedClient),
        patch("utils.pii_mask._predict_spans_cached", side_effect=ConnectionError("offline")),
        patch("observability.tracer.mask_for_trace", side_effect=_spy_mask_for_trace),
    ):
        with langfuse_observation(
            "kb.query",
            as_type="span",
            input={"query": "Phí ship cho 0901234567?"},
            metadata={"obs_note": "phone 0901234567"},
            trace_name="kb.query",
            trace_user_id="user-0901234567",
            trace_metadata={"trace_note": "email khach@example.com"},
            trace_input={"query": "Phí ship cho 0901234567?"},
        ) as obs:
            update_langfuse_observation(
                obs,
                output={"summary": "Giao tới 0901234567"},
                status_message="Error for 0901234567",
            )

    assert len(recorded) == 1
    rec = recorded[0]

    # Distinct exported fields: obs.input, obs.metadata, trace.user_id, trace.metadata, trace.input,
    # obs.output, obs.status_message -> 7 total calls (zero eager double-masking).
    assert len(mask_calls) == 7
    assert sum(1 for p in mask_calls if isinstance(p, dict) and "query" in p) == 2

    # All sensitive values are masked across both SDK-hooked and explicitly-masked fields
    assert "0901234567" not in str(rec["input"])
    assert "0901234567" not in str(rec["trace_input"])
    assert "0901234567" not in str(rec["metadata"])
    assert "khach@example.com" not in str(rec["trace_metadata"])
    assert "0901234567" not in str(rec["output"])
    assert "0901234567" not in str(rec["trace_user_id"])
    assert "0901234567" not in str(rec["status_message"])
    assert REDACTED_PHONE in str(rec["trace_user_id"])
    assert REDACTED_PHONE in str(rec["status_message"])
    clear_pii_caches()


def test_langfuse_observation_custom_client_without_sdk_mask_masks_input_once(
    monkeypatch: pytest.MonkeyPatch,
):
    import observability.tracer as tracer_mod
    from observability.langfuse_client import (
        langfuse_observation,
        update_langfuse_observation,
    )

    _enable_langfuse_env(monkeypatch)
    clear_pii_caches()

    lf_client = _RecordingLangfuseClient()
    mask_calls: list[Any] = []
    orig_mask_for_trace = tracer_mod.mask_for_trace

    def _spy_mask_for_trace(payload: Any, *, workspace_id: str | None = None) -> Any:
        mask_calls.append(payload)
        return orig_mask_for_trace(payload, workspace_id=workspace_id)

    shared_input = {"query": "Phí ship cho 0901234567?"}
    shared_meta = {"workspace_id": "moc-mien-florist", "note": "0901234567"}

    with (
        patch("langfuse.Langfuse", return_value=lf_client),
        patch("utils.pii_mask._predict_spans_cached", side_effect=ConnectionError("offline")),
        patch("observability.tracer.mask_for_trace", side_effect=_spy_mask_for_trace),
    ):
        with langfuse_observation(
            "kb.query",
            as_type="span",
            input=shared_input,
            metadata=shared_meta,
            trace_name="kb.query",
            trace_metadata=shared_meta,
            trace_input=shared_input,
        ) as obs:
            update_langfuse_observation(obs, output={"summary": "OK 0901234567"})

    # For custom/test clients lacking _mask, input and shared metadata must each be masked exactly once
    assert sum(1 for p in mask_calls if isinstance(p, dict) and "query" in p) == 1
    assert sum(1 for p in mask_calls if isinstance(p, dict) and "note" in p) == 1
    assert sum(1 for p in mask_calls if isinstance(p, dict) and "summary" in p) == 1

    obs_rec = lf_client.observations[0]
    assert "0901234567" not in str(obs_rec["input"])
    assert "0901234567" not in str(obs_rec["trace_updates"][0]["input"])
    assert "0901234567" not in str(obs_rec["output"])
    clear_pii_caches()


def test_langfuse_observation_does_not_copy_observation_input_to_trace_unless_trace_input_is_set(
    monkeypatch: pytest.MonkeyPatch,
):
    from observability.langfuse_client import langfuse_observation

    _enable_langfuse_env(monkeypatch)
    lf_client = _RecordingLangfuseClient()

    with patch("langfuse.Langfuse", return_value=lf_client):
        with langfuse_observation(
            "child.span",
            as_type="span",
            input={"child_key": "child_value"},
            trace_name="parent.trace",
        ):
            pass

    assert len(lf_client.observations) == 1
    obs_rec = lf_client.observations[0]
    assert obs_rec["input"] == {"child_key": "child_value"}
    assert len(obs_rec["trace_updates"]) == 1
    assert obs_rec["trace_updates"][0]["name"] == "parent.trace"
    assert "input" not in obs_rec["trace_updates"][0]


def test_create_traced_config_disables_langfuse_update_trace_on_review_resume(
    monkeypatch: pytest.MonkeyPatch,
):
    from observability.middleware import create_traced_config, extract_callbacks

    _enable_langfuse_env(monkeypatch)
    lf_client = _RecordingLangfuseClient()

    with (
        patch("langfuse.Langfuse", return_value=lf_client),
        patch("langfuse.langchain.CallbackHandler", _FakeLangfuseCallbackHandler),
    ):
        turn_cfg = create_traced_config("moc-mien-florist", "conv-1", run_id="run-1", phase="turn")
        resume_cfg = create_traced_config("moc-mien-florist", "conv-1", run_id="run-1", phase="review_resume")

    turn_lf_cb = next(cb for cb in extract_callbacks(turn_cfg) if isinstance(cb, _FakeLangfuseCallbackHandler))
    resume_lf_cb = next(cb for cb in extract_callbacks(resume_cfg) if isinstance(cb, _FakeLangfuseCallbackHandler))
    assert turn_lf_cb.update_trace is True
    assert resume_lf_cb.update_trace is False
    assert turn_lf_cb.trace_context == resume_lf_cb.trace_context


def test_langfuse_local_operations_do_not_clear_degradation_until_network_auth_or_window_expiry(
    monkeypatch: pytest.MonkeyPatch,
):
    import observability.langfuse_client as lf_mod
    from observability.langfuse_client import (
        get_langfuse_status,
        langfuse_observation,
        record_langfuse_error,
        set_langfuse_auth_verified,
        set_langfuse_health_policy,
        update_langfuse_observation,
        update_langfuse_trace,
        verify_langfuse_auth,
    )

    _enable_langfuse_env(monkeypatch)
    clock = [2000.0]
    monkeypatch.setattr(lf_mod.time, "monotonic", lambda: clock[0])
    set_langfuse_auth_verified(True)
    set_langfuse_health_policy(error_window_seconds=120.0, recovery_success_streak=2)

    lf_client = _RecordingLangfuseClient()
    monkeypatch.setattr(lf_client, "auth_check", lambda: True, raising=False)
    with (
        patch("langfuse.Langfuse", return_value=lf_client),
        patch("langfuse.langchain.CallbackHandler", _FakeLangfuseCallbackHandler),
    ):
        # 1. Transient error marks telemetry degraded
        record_langfuse_error(
            "observation_update",
            RuntimeError("transient outage"),
            message="Langfuse observation update failed",
        )
        assert get_langfuse_status()["degraded"] is True
        assert get_langfuse_status()["error_count"] == 1

        # 2. Repeated local in-memory SDK wrappers must NOT clear degradation during a real outage
        for _ in range(3):
            assert create_langfuse_handler(trace_id="0123456789abcdef0123456789abcdef") is not None
            with langfuse_observation("test.recovery") as obs:
                assert obs is not None
                update_langfuse_trace(obs, name="test.recovery")
                update_langfuse_observation(obs, output={"ok": True})

        assert get_langfuse_status()["degraded"] is True
        assert get_langfuse_status()["error_count"] == 1

        # 3. A verified network auth_check() restores telemetry to healthy while preserving lifetime error_count
        assert verify_langfuse_auth() is True
        status_recovered = get_langfuse_status()
        assert status_recovered["degraded"] is False
        assert status_recovered["auth_verified"] is True
        assert status_recovered["error_count"] == 1

        # 4. Another error expires cleanly after sliding window even with zero traffic
        record_langfuse_error(
            "trace_update",
            RuntimeError("second outage"),
            message="Langfuse trace update failed",
        )
        assert get_langfuse_status()["degraded"] is True
        assert get_langfuse_status()["error_count"] == 2

        clock[0] += 120.0
        status_expired = get_langfuse_status()
        assert status_expired["degraded"] is False
        assert status_expired["error_count"] == 2


def test_startup_auth_timeout_reconciles_late_success_and_logs_single_sanitized_warning(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
):
    import logging

    import main as main_mod

    _enable_langfuse_env(monkeypatch)
    monkeypatch.setattr(main_mod, "STARTUP_AUTH_TIMEOUT_SECONDS", 0.05)

    allow_finish = threading.Event()
    worker_finished = threading.Event()
    secret_marker = "sk-lf-obs-87654321"  # pragma: allowlist secret

    class _SlowAuthLangfuse:
        def __init__(self, **kwargs: Any) -> None:
            pass

        def auth_check(self) -> bool:
            allow_finish.wait(timeout=5.0)
            try:
                return True
            finally:
                worker_finished.set()

        def flush(self) -> None:
            return None

        def shutdown(self) -> None:
            return None

    fake_kb = MagicMock()
    fake_kb.startup = AsyncMock()
    fake_kb.close = AsyncMock()

    app = create_app()
    app.state.knowledge_service = fake_kb

    caplog.set_level(logging.WARNING)
    caplog.clear()

    with patch("langfuse.Langfuse", _SlowAuthLangfuse):
        with TestClient(app) as client:
            # Startup completed non-blockingly after timeout -> degraded and auth_verified=False
            resp_timeout = client.get("/health/ready")
            assert resp_timeout.status_code == 200
            data_timeout = resp_timeout.json()
            assert data_timeout["status"] == "degraded"
            assert data_timeout["telemetry"]["enabled"] is True
            assert data_timeout["telemetry"]["auth_verified"] is False
            assert data_timeout["telemetry"]["error_count"] == 1
            assert data_timeout["telemetry"]["last_error"] == "startup_auth_check: TimeoutError"

            # Exactly one sanitized warning emitted across all loggers, with no traceback or secrets
            startup_warnings = [
                r
                for r in caplog.records
                if r.levelno == logging.WARNING and "startup verification skipped" in r.getMessage().lower()
            ]
            assert len(startup_warnings) == 1
            assert startup_warnings[0].exc_info is None
            warning_text = startup_warnings[0].getMessage()
            assert "category=startup_auth_check" in warning_text
            assert "error=TimeoutError" in warning_text
            assert secret_marker not in warning_text
            assert "Traceback" not in warning_text

            # Let the late background auth worker finish with ok=True
            allow_finish.set()
            assert worker_finished.wait(timeout=5.0)

            # Give the worker a moment to finish complete_langfuse_auth_check after auth_check returns
            deadline = threading.Event()
            for _ in range(50):
                resp_reconciled = client.get("/health/ready")
                if resp_reconciled.json()["telemetry"]["auth_verified"] is True:
                    break
                deadline.wait(0.01)

            resp_reconciled = client.get("/health/ready")
            assert resp_reconciled.status_code == 200
            data_reconciled = resp_reconciled.json()
            assert data_reconciled["status"] == "ok"
            assert data_reconciled["telemetry"]["auth_verified"] is True
            assert data_reconciled["telemetry"]["error_count"] == 1
            assert secret_marker not in resp_reconciled.text


def test_stale_startup_auth_worker_cannot_clobber_newer_generation(
    monkeypatch: pytest.MonkeyPatch,
):
    from observability.langfuse_client import (
        begin_langfuse_auth_check,
        complete_langfuse_auth_check,
        get_langfuse_status,
        record_langfuse_startup_auth_failure,
    )

    _enable_langfuse_env(monkeypatch)

    gen1 = begin_langfuse_auth_check()
    record_langfuse_startup_auth_failure(TimeoutError("gen1 timeout"), generation=gen1)
    assert get_langfuse_status()["auth_verified"] is False
    assert get_langfuse_status()["degraded"] is True

    # Start generation 2 and fail it explicitly
    gen2 = begin_langfuse_auth_check()
    assert complete_langfuse_auth_check(False, generation=gen2) is True

    # Stale generation 1 worker finishing late with ok=True must be ignored
    assert complete_langfuse_auth_check(True, generation=gen1) is False
    status = get_langfuse_status()
    assert status["auth_verified"] is False
    assert status["degraded"] is True


# ---------------------------------------------------------------------------
# 9. Explicit Langfuse spans across UC-08, ConfirmationGate, and UC-03
# ---------------------------------------------------------------------------


def test_deterministic_uc08_review_emits_guardrail_and_round_spans_with_masked_pii(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
):
    from agents.uc08_reviewer.agent import ReviewerAgent

    _enable_langfuse_env(monkeypatch)
    monkeypatch.setenv("UC08_LLM_REVIEW", "false")
    lf_client = _RecordingLangfuseClient()

    orch = _build_review_orchestrator(tmp_path)
    orch.reviewer = ReviewerAgent(workspace_id="moc-mien-florist", llm=None)
    orch.enable_reviewer = True

    with (
        patch("langfuse.Langfuse", return_value=lf_client),
        patch("langfuse.langchain.CallbackHandler", _FakeLangfuseCallbackHandler),
        patch("utils.pii_mask._predict_spans_cached", side_effect=ConnectionError("offline")),
    ):
        # 1. Clean draft -> approve path (deterministic mode, zero LLM calls)
        run_id_ok = "run-uc08-det-ok"
        orch._inputs[run_id_ok] = {"message": "Kiểm tra đơn MM10131 cho 0901234567", "history": []}
        state_ok: dict[str, Any] = {
            "session_id": "sess-uc08-ok",
            "run_id": run_id_ok,
            "draft": "Dạ shop đã ghi nhận yêu cầu hỗ trợ của anh/chị ạ.",
            "details": {},
        }
        traced_cfg = create_traced_config(
            workspace_id="moc-mien-florist",
            conversation_id="sess-uc08-ok",
            run_id=run_id_ok,
            base_dir=str(tmp_path),
        )
        res_ok = orch._uc08_review(cast(Any, state_ok), config=traced_cfg)
        assert res_ok["review_verdict"] == "approve"
        assert res_ok["send_permitted"] is True

        # 2. Draft leaking customer phone/CCCD -> deterministic block/halt path + confirmation disarm
        run_id_halt = "run-uc08-det-halt"
        orch._inputs[run_id_halt] = {"message": "Số CCCD 079206001234 và SĐT 0901234567", "history": []}
        state_halt: dict[str, Any] = {
            "session_id": "sess-uc08-halt",
            "run_id": run_id_halt,
            "draft": "Dạ em xác nhận số CCCD 079206001234 và SĐT 0901234567 của anh/chị ạ.",
            "details": {},
        }
        traced_cfg_halt = create_traced_config(
            workspace_id="moc-mien-florist",
            conversation_id="sess-uc08-halt",
            run_id=run_id_halt,
            base_dir=str(tmp_path),
        )
        with patch.object(orch, "_disarm_pending_confirmation", return_value=True):
            res_halt = orch._uc08_review(cast(Any, state_halt), config=traced_cfg_halt)
        assert res_halt["agent_halted"] is True
        assert res_halt["review_verdict"] == "block"

    review_spans = [o for o in lf_client.observations if o["name"] == "bizcare.uc08.review"]
    round_spans = [o for o in lf_client.observations if o["name"] == "bizcare.uc08.round"]
    assert len(review_spans) == 2
    assert len(round_spans) >= 2

    # Approve guardrail span
    ok_span = review_spans[0]
    assert ok_span["as_type"] == "guardrail"
    assert ok_span["metadata"]["review_mode"] == "deterministic"
    assert ok_span["metadata"]["final_verdict"] == "approve"
    assert ok_span["metadata"]["agent_halted"] is False
    assert ok_span["metadata"]["integrity_failed"] is False
    assert ok_span["metadata"]["confirmation_disarmed"] is False
    ok_rounds = [r for r in round_spans if r["parent_id"] == ok_span["id"]]
    assert len(ok_rounds) == 1
    assert ok_rounds[0]["as_type"] == "evaluator"
    assert ok_rounds[0]["metadata"]["verdict"] == "approve"
    assert ok_rounds[0]["metadata"]["halted"] is False

    # Block/halt guardrail span with masked PII
    halt_span = review_spans[1]
    assert halt_span["as_type"] == "guardrail"
    assert halt_span["metadata"]["review_mode"] == "deterministic"
    assert halt_span["metadata"]["final_verdict"] == "block"
    assert halt_span["metadata"]["agent_halted"] is True
    assert halt_span["metadata"]["confirmation_disarmed"] is True
    assert halt_span["level"] == "WARNING"
    assert "0901234567" not in str(halt_span["input"])
    assert "079206001234" not in str(halt_span["input"])
    halt_rounds = [r for r in round_spans if r["parent_id"] == halt_span["id"]]
    assert len(halt_rounds) >= 1
    assert all(r["as_type"] == "evaluator" for r in halt_rounds)
    assert all("0901234567" not in str(r["input"]) for r in halt_rounds)
    assert all("079206001234" not in str(r["input"]) for r in halt_rounds)


def test_uc08_llm_revision_propagates_otel_context_under_round_span(
    monkeypatch: pytest.MonkeyPatch,
):
    from langchain_core.messages import AIMessage

    from agents.uc08_reviewer.agent import ReviewerAgent, run_review_loop
    from observability.langfuse_client import langfuse_observation
    from schemas.reply_review import ReplyReview, ReviewContext, ReviewFinding

    _enable_langfuse_env(monkeypatch)
    lf_client = _RecordingLangfuseClient()

    class _FakeReviserLLM:
        def __init__(self) -> None:
            self.calls = 0

        def invoke(self, messages: Any, config: Any = None) -> AIMessage:
            self.calls += 1
            # Emit a child observation inside the worker thread to prove OTel context propagated
            with langfuse_observation("test.uc08.llm_reviser_call", as_type="generation"):
                return AIMessage(content="Dạ em xin hỗ trợ kiểm tra đơn hàng cho anh/chị ạ.")

    fake_llm = _FakeReviserLLM()
    reviewer = ReviewerAgent(workspace_id="moc-mien-florist", llm=cast(Any, fake_llm))
    review_responses = iter(
        [
            ReplyReview(
                verdict="revise",
                findings=[
                    ReviewFinding(
                        rule="brand_voice",
                        severity="medium",
                        span="Đang kiểm tra đơn.",
                        message="Thiếu kính ngữ khi trả lời khách hàng",
                        suggestion="Thêm 'Dạ' và 'anh/chị' vào câu trả lời",
                    )
                ],
            ),
            ReplyReview(verdict="approve", findings=[]),
        ]
    )
    monkeypatch.setattr(reviewer, "review_context", lambda _ctx: next(review_responses))

    ctx = ReviewContext(
        workspace_id="moc-mien-florist",
        session_id="sess-uc08-llm",
        customer_message="Kiểm tra đơn giúp mình",
        draft="Đang kiểm tra đơn.",
    )

    with patch("langfuse.Langfuse", return_value=lf_client):
        trace = run_review_loop(reviewer, ctx, max_rounds=2, llm=cast(Any, fake_llm))

    assert trace.final_verdict == "approve"
    assert trace.rounds_used == 1
    assert fake_llm.calls == 1

    round_spans = [o for o in lf_client.observations if o["name"] == "bizcare.uc08.round"]
    llm_spans = [o for o in lf_client.observations if o["name"] == "test.uc08.llm_reviser_call"]
    assert len(round_spans) == 2
    assert len(llm_spans) == 1
    assert llm_spans[0]["parent_id"] == round_spans[0]["id"]
    assert llm_spans[0]["trace_id"] == round_spans[0]["trace_id"]
    assert round_spans[0]["metadata"]["review_mode"] == "llm"
    assert round_spans[0]["metadata"]["verdict"] == "revise"
    assert round_spans[1]["metadata"]["verdict"] == "approve"


def test_confirmation_gate_emits_spans_for_propose_answer_disarm_expire_and_resume(
    monkeypatch: pytest.MonkeyPatch,
):
    from datetime import UTC, datetime, timedelta

    from langgraph.checkpoint.memory import InMemorySaver

    from observability.langfuse_client import langfuse_observation
    from tools.confirmation import ConfirmationGate, PendingActionStore, TurnContext
    from tools.result import tool_result

    _enable_langfuse_env(monkeypatch)
    lf_client = _RecordingLangfuseClient()
    now = [datetime(2026, 5, 1, 10, 0, 0, tzinfo=UTC)]

    gate = ConfirmationGate(
        store=PendingActionStore(),
        checkpointer=InMemorySaver(),
        ttl=timedelta(minutes=5),
        clock=lambda: now[0],
    )
    gate.bind_executor(lambda _ctx, _tool, _args: tool_result("done", "Đã tạo lịch thành công"))

    with (
        patch("langfuse.Langfuse", return_value=lf_client),
        patch("utils.pii_mask._predict_spans_cached", side_effect=ConnectionError("offline")),
    ):
        # 1. Propose -> Unclear -> Confirm (with PII in args/message)
        with langfuse_observation("bizcare.turn", as_type="span") as turn_obs:
            assert turn_obs is not None
            ctx1 = TurnContext(
                workspace_id="iron-viet-fitness",
                conversation_id="conv-cg-1",
                turn_id=1,
                customer_message="Đặt lịch PT cho SĐT 0901234567",
                run_id="run-cg-1",
            )
            pw = gate.propose(
                ctx1,
                "create_booking",
                {"phone": "0901234567", "slot": "10:00"},
                "Đặt lịch PT lúc 10:00 cho 0901234567",
                {"ok": True},
            )
            ctx_unclear = TurnContext(
                workspace_id="iron-viet-fitness",
                conversation_id="conv-cg-1",
                turn_id=2,
                customer_message="Bên bạn có gọi lại số 0901234567 không?",
                run_id="run-cg-2",
            )
            unclear = gate.answer(ctx_unclear)
            assert unclear is not None and unclear.verdict == "unclear"

            ctx_confirm = TurnContext(
                workspace_id="iron-viet-fitness",
                conversation_id="conv-cg-1",
                turn_id=3,
                customer_message="Ok đồng ý nhé",
                run_id="run-cg-3",
            )
            confirmed = gate.answer(ctx_confirm)
            assert confirmed is not None and confirmed.verdict == "confirm"

        # 2. Propose -> Disarm
        with langfuse_observation("bizcare.turn", as_type="span"):
            ctx_d1 = TurnContext(
                workspace_id="iron-viet-fitness",
                conversation_id="conv-cg-2",
                turn_id=1,
                customer_message="Đặt lịch",
                run_id="run-cg-d1",
            )
            pw_d = gate.propose(ctx_d1, "create_booking", {"slot": "11:00"}, "Đặt lịch 11:00", {"ok": True})
            disarmed = gate.disarm(ctx_d1, reason="[system_disarmed:uc08_halt]")
            assert disarmed is not None and disarmed.status == "superseded"

        # 3. Propose -> Pending expiration
        with langfuse_observation("bizcare.turn", as_type="span"):
            ctx_e1 = TurnContext(
                workspace_id="iron-viet-fitness",
                conversation_id="conv-cg-3",
                turn_id=1,
                customer_message="Hủy lịch",
                run_id="run-cg-e1",
            )
            pw_e = gate.propose(ctx_e1, "cancel_booking", {"booking_id": "BK-1"}, "Hủy lịch BK-1", {"ok": True})
            now[0] = now[0] + timedelta(minutes=10)
            expired_check = gate.pending(ctx_e1)
            assert expired_check is None

    by_name: dict[str, list[dict[str, Any]]] = {}
    for obs in lf_client.observations:
        by_name.setdefault(obs["name"], []).append(obs)

    assert len(by_name["bizcare.confirmation.propose"]) == 3
    assert len(by_name["bizcare.confirmation.answer"]) == 2
    assert len(by_name["bizcare.confirmation.disarm"]) == 1
    assert len(by_name["bizcare.confirmation.expire"]) == 1
    assert len(by_name["bizcare.confirmation.resume"]) == 3

    # Verify propose span metadata & PII masking
    propose_0 = by_name["bizcare.confirmation.propose"][0]
    assert propose_0["metadata"]["action_id"] == pw.action.action_id
    assert propose_0["metadata"]["tool_name"] == "create_booking"
    assert propose_0["metadata"]["verdict"] == "proposed"
    assert propose_0["metadata"]["closed"] is False
    assert "0901234567" not in str(propose_0["input"])

    # Verify unclear vs confirm answer spans and resume nesting
    ans_unclear, ans_confirm = by_name["bizcare.confirmation.answer"]
    assert ans_unclear["metadata"]["verdict"] == "unclear"
    assert ans_unclear["metadata"]["closed"] is False
    assert "0901234567" not in str(ans_unclear["input"])
    assert ans_confirm["metadata"]["verdict"] == "confirm"
    assert ans_confirm["metadata"]["closed"] is True
    assert ans_confirm["metadata"]["status"] == "executed"

    resumes = by_name["bizcare.confirmation.resume"]
    confirm_resume = [r for r in resumes if r["parent_id"] == ans_confirm["id"]]
    assert len(confirm_resume) == 1
    assert confirm_resume[0]["metadata"]["action_id"] == pw.action.action_id
    assert confirm_resume[0]["metadata"]["verdict"] == "confirm"
    assert confirm_resume[0]["metadata"]["closed"] is True

    # Verify disarm + nested resume
    disarm_span = by_name["bizcare.confirmation.disarm"][0]
    assert disarm_span["metadata"]["action_id"] == pw_d.action.action_id
    assert disarm_span["metadata"]["verdict"] == "superseded"
    assert disarm_span["metadata"]["closed"] is True
    disarm_resume = [r for r in resumes if r["parent_id"] == disarm_span["id"]]
    assert len(disarm_resume) == 1
    assert disarm_resume[0]["metadata"]["verdict"] == "superseded"

    # Verify pending expiration + nested resume
    expire_span = by_name["bizcare.confirmation.expire"][0]
    assert expire_span["metadata"]["action_id"] == pw_e.action.action_id
    assert expire_span["metadata"]["verdict"] == "expired"
    assert expire_span["metadata"]["closed"] is True
    assert expire_span["level"] == "WARNING"
    expire_resume = [r for r in resumes if r["parent_id"] == expire_span["id"]]
    assert len(expire_resume) == 1
    assert expire_resume[0]["metadata"]["verdict"] == "expired"


def test_standalone_uc03_run_attaches_langfuse_callback_and_emits_root_and_child_spans(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
):
    from langchain_core.messages import AIMessage

    from agents.uc03_agent.agent import UC03Agent
    from business_api.contract import BusinessMeta, OrderCapability
    from memory.customer_profile import CustomerProfileStore
    from observability.trace_writer import flush_trace_writer
    from tools.api_client import ApiResponse
    from tools.confirmation import ConfirmationGate, PendingActionStore
    from tools.identity import IdentityGuard
    from tools.service import ToolService
    from tools.ticket_service import TicketService, TicketStore
    from tools.workspace import Workspace

    _enable_langfuse_env(monkeypatch)
    lf_client = _RecordingLangfuseClient()
    fake_cb = _FakeLangfuseCallbackHandler(public_key="pk-lf-uc03-standalone")

    class _FakeOrderToolLLM:
        def __init__(self) -> None:
            self.seen_configs: list[Any] = []
            self.step = 0

        def bind_tools(self, tools: Any) -> _FakeOrderToolLLM:
            return self

        def invoke(self, messages: Any, config: Any = None) -> AIMessage:
            self.seen_configs.append(config)
            self.step += 1
            if self.step == 1:
                # Emit a ticket creation tool call after fast-path read completes
                return AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "create_ticket",
                            "args": {
                                "category": "complaint",
                                "summary": "Khiếu nại đơn MM10131 từ 0901234567",
                                "customer_name": "Nguyễn An",
                                "customer_phone": "0901234567",
                            },
                            "id": "call_ticket_1",
                        }
                    ],
                )
            # Final reply deliberately promises a refund to trigger money_guard
            return AIMessage(content="Dạ shop sẽ hoàn tiền 100% đơn MM10131 cho anh/chị 0901234567 ạ.")

    class _StubApiClient:
        def post(self, path: str, payload: dict[str, Any], **kwargs: Any) -> ApiResponse:
            return ApiResponse(
                ok=True,
                status_code=200,
                data={
                    "order_code": payload.get("order_code", "MM10131"),
                    "status": "delivering",
                    "status_label": "Đang giao",
                    "customer": {"full_name": "Nguyễn An", "phone": "0901234567"},
                },
            )

    stub_api = _StubApiClient()
    ws = Workspace(
        workspace_id="moc-mien-florist",
        api=cast(Any, stub_api),
        meta=BusinessMeta(
            workspace_id="moc-mien-florist",
            name="Mộc Miên Florist",
            industry="Tiệm hoa",
            order=OrderCapability(label="đơn hoa", code_example="MM10131"),
        ),
    )
    gate = ConfirmationGate(store=PendingActionStore(), checkpointer=MemorySaver())
    service = ToolService(
        workspace=ws,
        gate=gate,
        guard=IdentityGuard(),
    )
    tickets = TicketService(TicketStore(tmp_path / "tickets.db"))
    profiles = CustomerProfileStore(db_path=str(tmp_path / "profiles.db"))
    fake_llm = _FakeOrderToolLLM()

    agent = UC03Agent(
        workspace_id="moc-mien-florist",
        llm=cast(Any, fake_llm),
        service=service,
        ticket_service=tickets,
        checkpointer=MemorySaver(),
        profile_store=profiles,
    )
    monkeypatch.setattr(agent, "_refresh_workspace", lambda: None)

    intent_result = {
        "primary_intent": "order_status",
        "intents": ["order_status"],
        "confidence": 0.95,
        "entities": {"order_id": "MM10131", "phone": "0901234567"},
    }

    with (
        patch("langfuse.Langfuse", return_value=lf_client),
        patch("agents.uc03_agent.agent.create_langfuse_handler", return_value=fake_cb),
        patch("utils.pii_mask._predict_spans_cached", side_effect=ConnectionError("offline")),
    ):
        result = agent.run(
            "Kiểm tra đơn MM10131 số 0901234567",
            session_id="sess-uc03-standalone",
            run_id="run-uc03-standalone",
            intent_result=intent_result,
        )
    flush_trace_writer()

    # 1. Langfuse CallbackHandler was attached to standalone LLM invocations
    assert len(fake_llm.seen_configs) >= 1
    assert fake_cb in extract_callbacks(fake_llm.seen_configs[0])

    # 2. Root bizcare.uc03.turn trace with session_id, tags, and masked input
    turn_spans = [o for o in lf_client.observations if o["name"] == "bizcare.uc03.turn"]
    assert len(turn_spans) == 1
    root = turn_spans[0]
    assert root["parent_id"] is None
    assert root["trace_updates"][0]["session_id"] == "sess-uc03-standalone"
    assert "uc03:standalone" in root["trace_updates"][0]["tags"]
    assert "0901234567" not in str(root["input"])

    # 3. Child spans: fast_path, ticket event, and money_guard nested under root
    fast_spans = [o for o in lf_client.observations if o["name"] == "bizcare.uc03.fast_path"]
    ticket_spans = [o for o in lf_client.observations if o["name"].startswith("bizcare.uc03.ticket.")]
    guard_spans = [o for o in lf_client.observations if o["name"] == "bizcare.uc03.money_guard"]

    assert len(fast_spans) == 1
    assert fast_spans[0]["parent_id"] == root["id"]
    assert fast_spans[0]["metadata"]["tool"] == "get_order"
    assert "0901234567" not in str(fast_spans[0]["input"])

    assert len(ticket_spans) == 1
    assert ticket_spans[0]["parent_id"] == root["id"]
    assert ticket_spans[0]["metadata"]["branch"] == "ticket"
    assert "0901234567" not in str(ticket_spans[0]["input"])

    assert len(guard_spans) == 1
    assert guard_spans[0]["parent_id"] == root["id"]
    assert guard_spans[0]["as_type"] == "guardrail"
    assert guard_spans[0]["metadata"]["replaced"] is True
    assert guard_spans[0]["level"] == "WARNING"
    assert "0901234567" not in str(guard_spans[0]["input"])

    # 4. Local JSONL trace schema preserved without duplication
    assert result["trace"]["run_id"] == "run-uc03-standalone"
    assert result["fast_path"]["used"] is True
    assert result["trace"]["money_guard"]["reply_replaced"] is True
    assert len(result["trace"]["ticket_branch"]) == 1


def test_uc08_confirmation_and_uc03_fail_open_when_langfuse_disabled_or_errors(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
):
    from langgraph.checkpoint.memory import InMemorySaver

    from agents.uc03_agent.ticket_branch import TurnTools, guard_reply
    from agents.uc08_reviewer.agent import ReviewerAgent, run_review_loop
    from schemas.reply_review import ReviewContext
    from tools.confirmation import ConfirmationGate, PendingActionStore, TurnContext
    from tools.result import tool_result

    # 1. Langfuse completely disabled
    monkeypatch.setenv("LANGFUSE_ENABLED", "false")
    reset_langfuse_client()

    reviewer = ReviewerAgent(workspace_id="moc-mien-florist", llm=None)
    ctx = ReviewContext(
        workspace_id="moc-mien-florist",
        session_id="sess-failopen",
        customer_message="Hỏi giờ mở cửa",
        draft="Dạ shop mở cửa từ 8h đến 21h hàng ngày ạ.",
    )
    trace = run_review_loop(reviewer, ctx, max_rounds=1)
    assert trace.final_verdict == "approve"

    gate = ConfirmationGate(store=PendingActionStore(), checkpointer=InMemorySaver())
    gate.bind_executor(lambda _ctx, _tool, _args: tool_result("done", "OK"))
    tctx = TurnContext("moc-mien-florist", "conv-fo", 1, "Đồng ý", "run-fo")
    gate.propose(tctx, "create_booking", {"slot": "10:00"}, "Đặt lịch 10:00", {"ok": True})
    ans = gate.answer(tctx)
    assert ans is not None and ans.verdict == "confirm"

    tracer = HelpdeskTraceCallbackHandler(
        workspace_id="moc-mien-florist",
        conversation_id="conv-fo",
        run_id="run-fo",
        base_dir=str(tmp_path),
    )
    turn_tools = TurnTools(tracer)
    turn_tools.add(
        "create_ticket", {"category": "complaint"}, {"status": "done", "data": {"ticket": {"ticket_id": "TK-1"}}}
    )
    guarded = guard_reply("Shop sẽ hoàn tiền 100% cho anh/chị ạ.", turn_tools)
    assert guarded

    # 2. Langfuse enabled but failing on start/update/exit
    reset_langfuse_client()
    _enable_langfuse_env(monkeypatch)
    broken_client = _RecordingLangfuseClient(fail_on_start=True, fail_on_update=True, fail_on_exit=True)
    with patch("langfuse.Langfuse", return_value=broken_client):
        trace2 = run_review_loop(reviewer, ctx, max_rounds=1)
        assert trace2.final_verdict == "approve"

        gate2 = ConfirmationGate(store=PendingActionStore(), checkpointer=InMemorySaver())
        gate2.bind_executor(lambda _ctx, _tool, _args: tool_result("done", "OK"))
        gate2.propose(tctx, "create_booking", {"slot": "11:00"}, "Đặt lịch 11:00", {"ok": True})
        ans2 = gate2.answer(tctx)
        assert ans2 is not None and ans2.verdict == "confirm"

        turn_tools2 = TurnTools(tracer)
        turn_tools2.add(
            "create_ticket",
            {"category": "complaint"},
            {"status": "done", "data": {"ticket": {"ticket_id": "TK-2"}}},
        )
        guarded2 = guard_reply("Shop sẽ tặng voucher 500k cho anh/chị ạ.", turn_tools2)
        assert guarded2


# ---------------------------------------------------------------------------
# Hardened fail-open wrapper, OTel detach, and automatic error attribution
# ---------------------------------------------------------------------------


def test_mask_payload_exceptions_fail_open_and_report_langfuse_error(
    monkeypatch: pytest.MonkeyPatch,
):
    import observability.langfuse_client as lf_mod
    from observability.langfuse_client import (
        get_langfuse_status,
        langfuse_observation,
        update_langfuse_observation,
        update_langfuse_trace,
    )

    _enable_langfuse_env(monkeypatch)
    lf_client = _RecordingLangfuseClient()

    def _boom_mask(_payload: Any) -> Any:
        raise RuntimeError("masker exploded")

    monkeypatch.setattr(lf_mod, "_mask_payload", _boom_mask)

    obs_mock = MagicMock()
    obs_mock._langfuse_client = None

    # 1. update_langfuse_observation catches _mask_payload error
    update_langfuse_observation(obs_mock, output={"msg": "hello 0901234567"})
    obs_mock.update.assert_not_called()

    # 2. update_langfuse_trace catches _mask_payload error
    update_langfuse_trace(obs_mock, user_id="0901234567")
    obs_mock.update_trace.assert_not_called()

    # 3. langfuse_observation catches _mask_payload error and yields None without aborting caller
    with patch("langfuse.Langfuse", return_value=lf_client):
        with langfuse_observation("test.mask_fail", input={"msg": "hello 0901234567"}) as obs:
            assert obs is None

    status = get_langfuse_status()
    assert status["error_count"] == 3
    assert status["last_error"] == "observation_start: RuntimeError"


def test_langfuse_observation_trace_update_error_still_exits_and_detaches_otel_token(
    monkeypatch: pytest.MonkeyPatch,
):
    from opentelemetry import context as otel_context

    import observability.langfuse_client as lf_mod
    from observability.langfuse_client import get_langfuse_status, langfuse_observation

    _enable_langfuse_env(monkeypatch)

    ctx_key = otel_context.create_key("test_langfuse_detach_guard")
    events: list[str] = []

    class _OtelObservationCM:
        def __init__(self) -> None:
            self._token: Any = None
            self.obs = MagicMock()

        def __enter__(self) -> Any:
            events.append("enter")
            self._token = otel_context.attach(otel_context.set_value(ctx_key, "attached"))
            return self.obs

        def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
            events.append("exit")
            if self._token is not None:
                otel_context.detach(self._token)
                self._token = None
            return False

    class _OtelClient:
        def start_as_current_observation(self, **_kwargs: Any) -> _OtelObservationCM:
            return _OtelObservationCM()

        def get_current_trace_id(self) -> str | None:
            return None

    def _boom_update_trace(*_args: Any, **_kwargs: Any) -> None:
        events.append("update_trace_boom")
        raise RuntimeError("trace update exploded")

    monkeypatch.setattr(lf_mod, "update_langfuse_trace", _boom_update_trace)

    assert otel_context.get_value(ctx_key) is None
    with patch("langfuse.Langfuse", return_value=_OtelClient()):
        with langfuse_observation("test.trace_update_fail", trace_name="trace.boom") as obs:
            events.append("body")
            assert obs is not None
            assert otel_context.get_value(ctx_key) == "attached"

    assert events == ["enter", "update_trace_boom", "body", "exit"]
    assert otel_context.get_value(ctx_key) is None
    status = get_langfuse_status()
    assert status["error_count"] == 1
    assert status["last_error"] == "trace_update: RuntimeError"


def test_langfuse_observation_auto_error_attribution_opt_out_and_preserves_explicit_level(
    monkeypatch: pytest.MonkeyPatch,
):
    from observability.langfuse_client import langfuse_observation, update_langfuse_observation

    _enable_langfuse_env(monkeypatch)
    lf_client = _RecordingLangfuseClient()

    with patch("langfuse.Langfuse", return_value=lf_client):
        # 1. Default record_exception_as_error=True marks unhandled exceptions as ERROR
        with pytest.raises(ValueError, match="unhandled boom"):
            with langfuse_observation("test.auto_error"):
                raise ValueError("unhandled boom")

        # 2. Opt-out record_exception_as_error=False leaves level unset for control-flow exceptions
        with pytest.raises(KeyError):
            with langfuse_observation("test.opt_out", record_exception_as_error=False):
                raise KeyError("expected_miss")

        # 3. Caller-set explicit level/status_message is preserved and not overwritten
        with pytest.raises(ValueError, match="schema warning"):
            with langfuse_observation("test.explicit_warning") as obs:
                update_langfuse_observation(obs, level="WARNING", status_message="custom_schema_warning")
                raise ValueError("schema warning")

    by_name = {o["name"]: o for o in lf_client.observations}
    assert by_name["test.auto_error"]["level"] == "ERROR"
    assert by_name["test.auto_error"]["status_message"] == "ValueError"

    assert by_name["test.opt_out"]["level"] is None
    assert by_name["test.opt_out"]["status_message"] is None

    assert by_name["test.explicit_warning"]["level"] == "WARNING"
    assert by_name["test.explicit_warning"]["status_message"] == "custom_schema_warning"


def test_confirmation_gate_and_uc08_unhandled_exceptions_mark_error_level(
    monkeypatch: pytest.MonkeyPatch,
):
    from langgraph.checkpoint.memory import InMemorySaver

    from agents.uc08_reviewer.agent import ReviewerAgent, run_review_loop
    from schemas.reply_review import ReviewContext
    from tools.confirmation import ConfirmationGate, PendingActionStore, TurnContext
    from tools.result import tool_result

    _enable_langfuse_env(monkeypatch)
    lf_client = _RecordingLangfuseClient()

    with patch("langfuse.Langfuse", return_value=lf_client):
        # 1. ConfirmationGate.pending (expired) unhandled exception
        from datetime import UTC, datetime, timedelta

        clock = [datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)]
        gate_pending = ConfirmationGate(
            store=PendingActionStore(),
            checkpointer=InMemorySaver(),
            ttl=timedelta(seconds=10),
            clock=lambda: clock[0],
        )
        gate_pending.bind_executor(lambda _ctx, _tool, _args: tool_result("done", "OK"))
        ctx_p = TurnContext("moc-mien-florist", "conv-err-pending", 1, "Đặt lịch", "run-p")
        gate_pending.propose(ctx_p, "create_booking", {"slot": "10:00"}, "Đặt 10:00", {"ok": True})
        clock[0] = clock[0] + timedelta(seconds=20)
        monkeypatch.setattr(gate_pending, "_resume", MagicMock(side_effect=RuntimeError("expire resume boom")))
        with pytest.raises(RuntimeError, match="expire resume boom"):
            gate_pending.pending(ctx_p)

        # 2. ConfirmationGate.disarm unhandled exception
        gate_disarm = ConfirmationGate(store=PendingActionStore(), checkpointer=InMemorySaver())
        gate_disarm.bind_executor(lambda _ctx, _tool, _args: tool_result("done", "OK"))
        ctx_d = TurnContext("moc-mien-florist", "conv-err-disarm", 1, "Đặt lịch", "run-d")
        gate_disarm.propose(ctx_d, "create_booking", {"slot": "11:00"}, "Đặt 11:00", {"ok": True})
        monkeypatch.setattr(gate_disarm, "_resume", MagicMock(side_effect=RuntimeError("disarm resume boom")))
        with pytest.raises(RuntimeError, match="disarm resume boom"):
            gate_disarm.disarm(ctx_d, reason="new_intent")

        # 3. ConfirmationGate.answer unhandled exception
        gate_answer = ConfirmationGate(store=PendingActionStore(), checkpointer=InMemorySaver())
        gate_answer.bind_executor(lambda _ctx, _tool, _args: tool_result("done", "OK"))
        ctx_a = TurnContext("moc-mien-florist", "conv-err-answer", 1, "Đồng ý", "run-a")
        gate_answer.propose(ctx_a, "create_booking", {"slot": "12:00"}, "Đặt 12:00", {"ok": True})
        monkeypatch.setattr(gate_answer, "_resume", MagicMock(side_effect=RuntimeError("answer resume boom")))
        with pytest.raises(RuntimeError, match="answer resume boom"):
            gate_answer.answer(ctx_a)

        # 4. ConfirmationGate._resume post-invoke store exception
        gate_resume = ConfirmationGate(store=PendingActionStore(), checkpointer=InMemorySaver())
        gate_resume.bind_executor(lambda _ctx, _tool, _args: tool_result("done", "OK"))
        ctx_r = TurnContext("moc-mien-florist", "conv-err-resume", 1, "Đồng ý", "run-r")
        pw_r = gate_resume.propose(ctx_r, "create_booking", {"slot": "13:00"}, "Đặt 13:00", {"ok": True})
        orig_store_get = gate_resume.store.get
        get_calls = {"count": 0}

        def _fail_post_invoke_get(action_id: str) -> Any:
            get_calls["count"] += 1
            if get_calls["count"] >= 3:
                raise RuntimeError("store lookup boom")
            return orig_store_get(action_id)

        monkeypatch.setattr(gate_resume.store, "get", _fail_post_invoke_get)
        with pytest.raises(RuntimeError, match="store lookup boom"):
            gate_resume._resume(ctx_r, "confirm", action_id=pw_r.action.action_id, tool_name="create_booking")

        # 5. run_review_loop unhandled exception inside reviewer.review_context
        reviewer = ReviewerAgent(workspace_id="moc-mien-florist", llm=None)
        monkeypatch.setattr(reviewer, "review_context", MagicMock(side_effect=RuntimeError("reviewer boom")))
        review_ctx = ReviewContext(
            workspace_id="moc-mien-florist",
            session_id="sess-uc08-err",
            customer_message="Hỏi giá",
            draft="Dạ giá 100k ạ.",
        )
        with pytest.raises(RuntimeError, match="reviewer boom"):
            run_review_loop(reviewer, review_ctx, max_rounds=1)

    for span_name in (
        "bizcare.confirmation.expire",
        "bizcare.confirmation.disarm",
        "bizcare.confirmation.answer",
        "bizcare.confirmation.resume",
        "bizcare.uc08.round",
    ):
        matches = [o for o in lf_client.observations if o["name"] == span_name]
        assert len(matches) >= 1, f"Missing expected span {span_name}"
        assert matches[-1]["level"] == "ERROR", f"Expected level=ERROR on {span_name}"
        assert matches[-1]["status_message"] == "RuntimeError"


def test_confirmation_gate_answer_recovery_span_order_and_failed_write_error(
    monkeypatch: pytest.MonkeyPatch,
):
    from langgraph.checkpoint.memory import InMemorySaver

    from tools.confirmation import ConfirmationGate, PendingActionStore, TurnContext
    from tools.result import tool_result

    _enable_langfuse_env(monkeypatch)
    lf_client = _RecordingLangfuseClient()

    with patch("langfuse.Langfuse", return_value=lf_client):
        # 1. No pending write and no recovery -> returns None without emitting empty answer span
        gate_empty = ConfirmationGate(store=PendingActionStore(), checkpointer=InMemorySaver())
        gate_empty.bind_executor(lambda _ctx, _tool, _args: tool_result("done", "OK"))
        ctx_empty = TurnContext("moc-mien-florist", "conv-empty", 1, "Xin chào", "run-empty")
        assert gate_empty.answer(ctx_empty) is None
        assert [o for o in lf_client.observations if o["name"] == "bizcare.confirmation.answer"] == []

        # 2. Failed write in normal confirm flow sets level="ERROR" on both resume and answer spans
        gate_fail = ConfirmationGate(store=PendingActionStore(), checkpointer=InMemorySaver())
        gate_fail.bind_executor(lambda _ctx, _tool, _args: tool_result("api_unavailable", "Backend API 500"))
        ctx_fail_1 = TurnContext("moc-mien-florist", "conv-fail", 1, "Đặt lịch", "run-fail-1")
        gate_fail.propose(ctx_fail_1, "create_booking", {"slot": "14:00"}, "Đặt 14:00", {"ok": True})
        ctx_fail_2 = TurnContext("moc-mien-florist", "conv-fail", 2, "Đồng ý", "run-fail-2")
        failed_outcome = gate_fail.answer(ctx_fail_2)
        assert failed_outcome is not None
        assert failed_outcome.action.status == "failed"

        resume_spans = [o for o in lf_client.observations if o["name"] == "bizcare.confirmation.resume"]
        answer_spans = [o for o in lf_client.observations if o["name"] == "bizcare.confirmation.answer"]
        assert resume_spans[-1]["level"] == "ERROR"
        assert resume_spans[-1]["status_message"] == "write_action_failed:create_booking"
        assert answer_spans[-1]["level"] == "ERROR"
        assert answer_spans[-1]["status_message"] == "write_action_failed:create_booking"

        # 3. Recovery runs INSIDE bizcare.confirmation.answer and marks level="ERROR" if recovered action failed
        crash_once = {"crashed": False}

        def _crash_then_fail_executor(_ctx: TurnContext, _tool: str, _args: dict[str, Any]) -> Any:
            if not crash_once["crashed"]:
                crash_once["crashed"] = True
                raise RuntimeError("simulated worker crash mid-write")
            return tool_result("api_unavailable", "Recovered write failed")

        gate_rec = ConfirmationGate(store=PendingActionStore(), checkpointer=InMemorySaver())
        gate_rec.bind_executor(_crash_then_fail_executor)
        ctx_rec_1 = TurnContext("moc-mien-florist", "conv-rec", 1, "Đặt lịch", "run-rec-1")
        gate_rec.propose(ctx_rec_1, "create_booking", {"slot": "15:00"}, "Đặt 15:00", {"ok": True})
        ctx_rec_2 = TurnContext("moc-mien-florist", "conv-rec", 2, "Đồng ý", "run-rec-2")
        with pytest.raises(RuntimeError, match="simulated worker crash"):
            gate_rec.answer(ctx_rec_2)

        # Verify graph is paused at execute_write waiting for recovery
        assert "execute_write" in gate_rec._graph.get_state(gate_rec._config(ctx_rec_2)).next

        from opentelemetry import context as otel_context

        span_open_during_recover: list[bool] = []
        orig_recover = gate_rec._recover

        def _spy_recover(*args: Any, **kwargs: Any) -> Any:
            active_id = otel_context.get_value(lf_client._OTEL_KEY)
            active_obs = next((o for o in lf_client.observations if o["id"] == active_id), None)
            span_open_during_recover.append(
                active_obs is not None and active_obs["name"] == "bizcare.confirmation.answer"
            )
            return orig_recover(*args, **kwargs)

        monkeypatch.setattr(gate_rec, "_recover", _spy_recover)
        ctx_rec_3 = TurnContext("moc-mien-florist", "conv-rec", 3, "Alo đơn sao rồi", "run-rec-3")
        recovered_outcome = gate_rec.answer(ctx_rec_3)
        assert recovered_outcome is not None
        assert recovered_outcome.verdict == "recovered"
        assert recovered_outcome.action.status == "failed"
        assert span_open_during_recover == [True]

        rec_answer = [o for o in lf_client.observations if o["name"] == "bizcare.confirmation.answer"][-1]
        assert rec_answer["level"] == "ERROR"
        assert rec_answer["status_message"] == "write_action_failed:create_booking"


def test_uc03_standalone_pre_loop_and_post_loop_exceptions_mark_root_obs_and_jsonl_error(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
):
    from langchain_core.messages import AIMessage
    from langgraph.checkpoint.memory import MemorySaver

    from agents.uc03_agent.agent import UC03Agent
    from business_api.contract import BusinessMeta, OrderCapability
    from memory.customer_profile import CustomerProfileStore
    from observability.trace_writer import flush_trace_writer
    from tools.confirmation import ConfirmationGate, PendingActionStore
    from tools.identity import IdentityGuard
    from tools.service import ToolService
    from tools.ticket_service import TicketService, TicketStore
    from tools.workspace import Workspace

    _enable_langfuse_env(monkeypatch)
    lf_client = _RecordingLangfuseClient()
    fake_cb = _FakeLangfuseCallbackHandler(public_key="pk-lf-uc03-errors")

    class _SimpleLLM:
        def bind_tools(self, _tools: Any) -> _SimpleLLM:
            return self

        def invoke(self, _messages: Any, config: Any = None) -> AIMessage:
            return AIMessage(content="Dạ em đã kiểm tra thông tin ạ.")

    def _make_agent(suffix: str) -> UC03Agent:
        ws = Workspace(
            workspace_id="moc-mien-florist",
            api=cast(Any, MagicMock()),
            meta=BusinessMeta(
                workspace_id="moc-mien-florist",
                name="Mộc Miên Florist",
                industry="Tiệm hoa",
                order=OrderCapability(label="đơn hoa", code_example="MM10131"),
            ),
        )
        gate = ConfirmationGate(store=PendingActionStore(), checkpointer=MemorySaver())
        service = ToolService(workspace=ws, gate=gate, guard=IdentityGuard())
        tickets = TicketService(TicketStore(tmp_path / f"tickets_{suffix}.db"))
        profiles = CustomerProfileStore(db_path=str(tmp_path / f"profiles_{suffix}.db"))
        agent = UC03Agent(
            workspace_id="moc-mien-florist",
            llm=cast(Any, _SimpleLLM()),
            service=service,
            ticket_service=tickets,
            checkpointer=MemorySaver(),
            profile_store=profiles,
        )
        monkeypatch.setattr(agent, "_refresh_workspace", lambda: None)
        return agent

    from observability.storage import get_workspace_traces

    def _read_local_trace_records() -> list[dict[str, Any]]:
        return get_workspace_traces(
            requester_workspace_id="moc-mien-florist",
            target_workspace_id="moc-mien-florist",
        )

    # 1. Pre-loop exception (tickets.record_inbound fails before LLM loop)
    agent_pre = _make_agent("pre")
    monkeypatch.setattr(
        agent_pre.tickets,
        "record_inbound",
        MagicMock(side_effect=RuntimeError("pre-loop inbound failure")),
    )
    with (
        patch("langfuse.Langfuse", return_value=lf_client),
        patch("agents.uc03_agent.agent.create_langfuse_handler", return_value=fake_cb),
    ):
        with pytest.raises(RuntimeError, match="pre-loop inbound failure"):
            agent_pre.run("Xin chào", session_id="sess-uc03-pre", run_id="run-uc03-pre-err")
    flush_trace_writer()

    # 2. Post-loop exception (memory.save_state fails after LLM loop)
    agent_post = _make_agent("post")
    monkeypatch.setattr(
        agent_post._memory,
        "save_state",
        MagicMock(side_effect=RuntimeError("post-loop save failure")),
    )
    with (
        patch("langfuse.Langfuse", return_value=lf_client),
        patch("agents.uc03_agent.agent.create_langfuse_handler", return_value=fake_cb),
    ):
        with pytest.raises(RuntimeError, match="post-loop save failure"):
            agent_post.run("Xin chào", session_id="sess-uc03-post", run_id="run-uc03-post-err")
    flush_trace_writer()

    turn_spans = [o for o in lf_client.observations if o["name"] == "bizcare.uc03.turn"]
    assert len(turn_spans) == 2
    for span in turn_spans:
        assert span["level"] == "ERROR"
        assert span["status_message"] == "RuntimeError"

    records = {r["run_id"]: r for r in _read_local_trace_records()}
    assert records["run-uc03-pre-err"]["status"] == "error"
    assert "pre-loop inbound failure" in str(records["run-uc03-pre-err"].get("error", ""))
    assert records["run-uc03-post-err"]["status"] == "error"
    assert "post-loop save failure" in str(records["run-uc03-post-err"].get("error", ""))


def test_langfuse_observation_require_active_trace_guard_and_conflict_short_circuit(
    monkeypatch: pytest.MonkeyPatch,
):
    from core.logging import langfuse_trace_id_var
    from observability.langfuse_client import langfuse_observation

    _enable_langfuse_env(monkeypatch)
    lf_client = _RecordingLangfuseClient()

    with patch("langfuse.Langfuse", return_value=lf_client):
        # 1. No active trace, no callback, no ambient trace_id -> yields None and skips start_as_current_observation
        with langfuse_observation("test.guard.skipped", require_active_trace=True) as obs:
            assert obs is None
        assert lf_client.observations == []

        # 2. Whitespace-only ambient trace_id is treated as absent
        ws_tok = langfuse_trace_id_var.set("   ")
        try:
            with langfuse_observation("test.guard.whitespace", require_active_trace=True) as obs:
                assert obs is None
        finally:
            langfuse_trace_id_var.reset(ws_tok)
        assert lf_client.observations == []

        # 3. Conflicting flags short-circuit both without and with an active trace
        with langfuse_observation(
            "test.guard.conflict_no_trace",
            only_if_no_active_trace=True,
            require_active_trace=True,
        ) as obs:
            assert obs is None
        assert lf_client.observations == []

        with langfuse_observation("test.guard.parent") as parent_obs:
            assert parent_obs is not None
            # 4. Inside an active trace -> child observation opens normally
            with langfuse_observation("test.guard.child_active", require_active_trace=True) as child_obs:
                assert child_obs is not None
            # Conflicting flags still short-circuit inside an active trace
            with langfuse_observation(
                "test.guard.conflict_with_trace",
                only_if_no_active_trace=True,
                require_active_trace=True,
            ) as conflict_obs:
                assert conflict_obs is None

        # 5. Fallback via trace_callback opens child observation with trace_context
        cb_cfg = {"metadata": {"langfuse_trace_id": "11111111111111111111111111111111"}}
        with langfuse_observation(
            "test.guard.child_callback",
            trace_callback=cb_cfg,
            require_active_trace=True,
        ) as cb_obs:
            assert cb_obs is not None

        # 6. Fallback via ambient langfuse_trace_id_var opens child observation with trace_context
        amb_tok = langfuse_trace_id_var.set("22222222222222222222222222222222")
        try:
            with langfuse_observation("test.guard.child_ambient", require_active_trace=True) as amb_obs:
                assert amb_obs is not None
        finally:
            langfuse_trace_id_var.reset(amb_tok)

    by_name = {o["name"]: o for o in lf_client.observations}
    assert set(by_name) == {
        "test.guard.parent",
        "test.guard.child_active",
        "test.guard.child_callback",
        "test.guard.child_ambient",
    }
    assert by_name["test.guard.child_active"]["parent_id"] == by_name["test.guard.parent"]["id"]
    assert by_name["test.guard.child_callback"]["trace_id"] == "11111111111111111111111111111111"
    assert by_name["test.guard.child_ambient"]["trace_id"] == "22222222222222222222222222222222"


def test_external_io_wrappers_skip_langfuse_observation_without_active_trace(
    monkeypatch: pytest.MonkeyPatch,
):
    import asyncio

    import httpx

    from observability.langfuse_client import langfuse_observation
    from services.knowledge.document_store import DocumentStore
    from services.knowledge.embedder import _emit_embedding_trace, _trace_embedding_call
    from services.knowledge.vector_store import _retry_transport_call
    from tools.api_client import BusinessApiClient

    _enable_langfuse_env(monkeypatch)
    lf_client = _RecordingLangfuseClient()

    fake_s3 = MagicMock()
    fake_s3.get_object.return_value = {"ResponseMetadata": {"HTTPStatusCode": 200}}
    doc_store = DocumentStore(
        endpoint_url="http://fake-s3:8333",
        access_key="fake-key",
        secret_key="fake-secret",  # pragma: allowlist secret
        region_name="us-east-1",
    )
    doc_store._s3 = fake_s3

    sync_http = httpx.Client(
        base_url="https://api.example.com",
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json={"ok": True})),
    )
    async_http = httpx.AsyncClient(
        base_url="https://api.example.com",
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json={"ok": True})),
    )
    api_client = BusinessApiClient(
        "https://api.example.com",
        http_client=sync_http,
        async_http_client=async_http,
        sleep=lambda _: None,
    )
    callable_events: list[dict[str, Any]] = []

    async def _run_arequest() -> Any:
        return await api_client.arequest("GET", "/meta")

    try:
        with patch("langfuse.Langfuse", return_value=lf_client):
            # All 6 external I/O wrapper entrypoints skip creating observations when no trace is active
            doc_store._call_s3("get_object", Bucket="kb-bucket", Key="doc.json")
            assert _retry_transport_call("scroll", lambda: ["point"], target_label="kb-col") == ["point"]
            _emit_embedding_trace(
                callable_events.append,
                operation="embed_query",
                batch_size=1,
                latency_ms=4.2,
                status="success",
                model_name="text-embedding-3-small",
            )
            with _trace_embedding_call(
                operation="embed_texts",
                model_name="text-embedding-3-small",
                batch_size=2,
                trace_callback=callable_events.append,
            ):
                pass
            assert api_client.request("GET", "/meta").ok is True
            assert asyncio.run(_run_arequest()).ok is True

            assert lf_client.observations == []
            assert [ev["operation"] for ev in callable_events] == ["embed_query", "embed_texts"]

            # Inside an active parent trace, all 6 attach child observations normally
            with langfuse_observation("test.io.parent"):
                doc_store._call_s3("get_object", Bucket="kb-bucket", Key="doc.json")
                _retry_transport_call("scroll", lambda: ["point"], target_label="kb-col")
                _emit_embedding_trace(
                    None,
                    operation="embed_query",
                    batch_size=1,
                    latency_ms=4.2,
                    status="success",
                    model_name="text-embedding-3-small",
                )
                with _trace_embedding_call(
                    operation="embed_texts",
                    model_name="text-embedding-3-small",
                    batch_size=2,
                ):
                    pass
                assert api_client.request("GET", "/meta").ok is True
                assert asyncio.run(_run_arequest()).ok is True
    finally:
        api_client.close()
        asyncio.run(async_http.aclose())

    parent = next(o for o in lf_client.observations if o["name"] == "test.io.parent")
    child_names = [o["name"] for o in lf_client.observations if o["name"] != "test.io.parent"]
    assert child_names == [
        "s3.get_object",
        "qdrant.scroll",
        "kb.embedding.embed_query",
        "kb.embedding.embed_texts",
        "business_api.GET",
        "business_api.GET",
    ]
    assert all(o["trace_id"] == parent["trace_id"] for o in lf_client.observations)


def test_load_langfuse_config_logs_fallback_and_terminal_config_errors(caplog: pytest.LogCaptureFixture):
    """_load_langfuse_config logs workspace fallback warning and terminal error with workspace_id."""
    import logging

    from core.config import ConfigError
    from services import trace_explorer

    fallback_cfg = load_agent_config()

    # 1. Workspace config fails, default fallback succeeds -> warning logged with workspace_id
    def _fail_workspace_only(workspace_id: str | None = None):
        if workspace_id is not None:
            raise ConfigError("missing workspace yaml")
        return fallback_cfg

    with (
        caplog.at_level(logging.WARNING, logger="services.trace_explorer"),
        patch.object(trace_explorer, "load_agent_config", side_effect=_fail_workspace_only),
    ):
        caplog.clear()
        result = trace_explorer._load_langfuse_config("ws-broken")

    assert result is fallback_cfg
    assert len(caplog.records) == 1
    assert caplog.records[0].levelno == logging.WARNING
    assert "ws-broken" in caplog.records[0].getMessage()
    assert getattr(caplog.records[0], "workspace_id", None) == "ws-broken"

    # 2. Both workspace and default config fail -> warning + terminal error logged with workspace_id
    with (
        caplog.at_level(logging.WARNING, logger="services.trace_explorer"),
        patch.object(trace_explorer, "load_agent_config", side_effect=ConfigError("broken config")),
    ):
        caplog.clear()
        result = trace_explorer._load_langfuse_config("ws-terminal")

    assert result is None
    warn_recs = [r for r in caplog.records if r.levelno == logging.WARNING]
    err_recs = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert len(warn_recs) == 1
    assert len(err_recs) == 1
    assert "ws-terminal" in warn_recs[0].getMessage()
    assert "ws-terminal" in err_recs[0].getMessage()
    assert getattr(err_recs[0], "workspace_id", None) == "ws-terminal"


def test_langfuse_deferred_observation_activates_otel_span_and_ends_with_custom_timestamp(
    monkeypatch: pytest.MonkeyPatch,
):
    from opentelemetry import trace as otel_trace

    from observability.langfuse_client import (
        langfuse_deferred_observation,
        update_langfuse_observation,
    )

    _enable_langfuse_env(monkeypatch)

    started_calls: list[dict[str, Any]] = []
    ended_calls: list[int | None] = []
    updates: list[dict[str, Any]] = []

    class _FakeOtelSpan(otel_trace.NonRecordingSpan):
        def __init__(self, name: str) -> None:
            super().__init__(otel_trace.INVALID_SPAN_CONTEXT)
            self.name = name

    class _DeferredObs:
        def __init__(self, name: str) -> None:
            self._otel_span = _FakeOtelSpan(name)

        def update(self, **kwargs: Any) -> None:
            updates.append(dict(kwargs))

        def end(self, *, end_time: int | None = None) -> None:
            ended_calls.append(end_time)

    class _DeferredClient:
        def get_current_trace_id(self) -> str | None:
            return None

        def start_observation(self, **kwargs: Any) -> _DeferredObs:
            started_calls.append(dict(kwargs))
            return _DeferredObs(str(kwargs["name"]))

    fake_cb = SimpleNamespace(last_trace_id="trace-deferred-123")
    custom_end_ns = 1_760_000_000_123_456_789

    with patch("langfuse.Langfuse", return_value=_DeferredClient()):
        with langfuse_deferred_observation(
            "uc02.tool.search_kb",
            as_type="tool",
            input={"phone": "0901234567"},
            metadata={"workspace_id": "moc-mien-florist"},
            trace_callback=fake_cb,
        ) as handle:
            assert handle.observation is not None
            # Span is NOT active in OTel context outside activate()
            assert getattr(otel_trace.get_current_span(), "name", None) is None
            with handle.activate() as active_obs:
                assert active_obs is handle.observation
                assert getattr(otel_trace.get_current_span(), "name", None) == "uc02.tool.search_kb"
            # Span is deactivated immediately after activate(), still not ended
            assert getattr(otel_trace.get_current_span(), "name", None) is None
            assert ended_calls == []

            update_langfuse_observation(handle.observation, output="ok", metadata={"added_count": 1})
            handle.set_end_time(custom_end_ns)

    assert len(started_calls) == 1
    assert started_calls[0]["name"] == "uc02.tool.search_kb"
    assert started_calls[0]["as_type"] == "tool"
    assert started_calls[0]["trace_context"] == {"trace_id": "trace-deferred-123"}
    assert started_calls[0]["input"]["phone"] == REDACTED_PHONE
    assert len(updates) == 1
    assert updates[0]["output"] == "ok"
    assert ended_calls == [custom_end_ns]


def test_langfuse_deferred_observation_falls_back_to_start_as_current_and_handles_errors(
    monkeypatch: pytest.MonkeyPatch,
):
    from observability.langfuse_client import get_langfuse_status, langfuse_deferred_observation

    _enable_langfuse_env(monkeypatch)

    # 1. Client stub without start_observation falls back to start_as_current_observation
    lf_client = _RecordingLangfuseClient()
    with patch("langfuse.Langfuse", return_value=lf_client):
        with pytest.raises(RuntimeError, match="deferred boom"):
            with langfuse_deferred_observation("test.deferred_fallback", as_type="tool") as handle:
                assert handle.observation is not None
                with handle.activate() as active_obs:
                    assert active_obs is handle.observation
                handle.set_end_time(123_456_789)
                raise RuntimeError("deferred boom")

    assert len(lf_client.observations) == 1
    assert lf_client.observations[0]["name"] == "test.deferred_fallback"
    assert lf_client.observations[0]["level"] == "ERROR"
    assert lf_client.observations[0]["status_message"] == "RuntimeError"

    # 2. Fail-open when start_observation or end raises
    reset_langfuse_client()

    class _FailingEndObs:
        def end(self, *, end_time: int | None = None) -> None:
            raise RuntimeError("end exploded")

    class _FailingEndClient:
        def get_current_trace_id(self) -> str | None:
            return None

        def start_observation(self, **kwargs: Any) -> _FailingEndObs:
            return _FailingEndObs()

    with patch("langfuse.Langfuse", return_value=_FailingEndClient()):
        with langfuse_deferred_observation("test.deferred_end_fail") as handle:
            handle.set_end_time(987_654_321)

    status = get_langfuse_status()
    assert status["error_count"] >= 1
    assert status["last_error"] == "observation_exit: RuntimeError"
