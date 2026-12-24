"""Unit and integration tests for native Langfuse SDK v3 callback handler and lifecycle flush."""

from __future__ import annotations

import uuid
import warnings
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
from observability.tracer import HelpdeskTraceCallbackHandler, create_langsmith_tracer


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
# 2. Singleton client lifecycle, mask=mask_sensitive_data, and fail-open
# ---------------------------------------------------------------------------


def test_langfuse_singleton_passes_mask_and_reuses_single_instance(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LANGFUSE_ENABLED", "true")
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-singleton-12345678")  # pragma: allowlist secret
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-lf-singleton-87654321")  # pragma: allowlist secret
    monkeypatch.setenv("LANGFUSE_HOST", "https://langfuse.example.com")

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

    with patch("langfuse.Langfuse", _FakeLangfuse):
        c1 = get_langfuse_client()
        c2 = get_langfuse_client()

    assert c1 is not None
    assert c1 is c2, "get_langfuse_client must reuse a single process-wide Langfuse instance"
    assert len(created_instances) == 1
    assert created_instances[0]["public_key"] == "pk-lf-singleton-12345678"  # pragma: allowlist secret
    assert created_instances[0]["secret_key"] == "sk-lf-singleton-87654321"  # pragma: allowlist secret
    assert created_instances[0]["host"] == "https://langfuse.example.com"
    assert created_instances[0]["mask"] is mask_sensitive_data

    # Mask function called with Langfuse v3 keyword protocol `mask(data=...)` redacts PII/secrets
    mask_fn = created_instances[0]["mask"]
    masked = mask_fn(
        data={
            "phone": "0901234567",
            "email": "khach@example.com",
            "text": "CCCD 079206001234, OTP: 123456, key sk-lf-secretkey12345678",  # pragma: allowlist secret
        }
    )
    assert masked["phone"] == "[REDACTED_PHONE]"
    assert masked["email"] == "[REDACTED_EMAIL]"
    assert "079206001234" not in masked["text"]
    assert "123456" not in masked["text"]
    assert "sk-lf-secretkey12345678" not in masked["text"]  # pragma: allowlist secret
    assert "[REDACTED_CCCD]" in masked["text"]
    assert "[REDACTED_OTP]" in masked["text"]
    assert "[REDACTED_SECRET]" in masked["text"]

    # flush_and_shutdown flushes, shuts down, and clears the singleton
    flush_and_shutdown()
    assert c1.flushed is True
    assert c1.shut_down is True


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
# 6. Deprecated create_langsmith_tracer emits DeprecationWarning when active
# ---------------------------------------------------------------------------


def test_create_langsmith_tracer_emits_deprecation_warning_when_enabled(monkeypatch: pytest.MonkeyPatch):
    # Disabled -> silent, no warning
    with warnings.catch_warnings(record=True) as caught_off:
        warnings.simplefilter("always")
        assert create_langsmith_tracer(workspace_id="ws-1") is None
    assert len(caught_off) == 0

    # Enabled -> emits DeprecationWarning
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "true")
    monkeypatch.setenv("LANGCHAIN_API_KEY", "lsv2_pt_deprecated_test_key_123")  # pragma: allowlist secret
    with (
        patch("langsmith.Client", MagicMock()),
        patch("langchain_core.tracers.LangChainTracer", MagicMock()),
        pytest.warns(DeprecationWarning, match="create_langsmith_tracer is deprecated"),
    ):
        tracer = create_langsmith_tracer(workspace_id="ws-1")
    assert tracer is not None
