"""Tests for unified trace PII masking, error redaction, managed trace writer, and lifespan shutdown."""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient

from main import create_app
from observability.langfuse_client import get_langfuse_client, reset_langfuse_client
from observability.pii_masker import mask_sensitive_data, mask_string
from observability.storage import export_workspace_traces_jsonl, get_workspace_traces, save_run_trace
from observability.trace_writer import (
    ExternalTraceClientRegistry,
    ManagedTraceWriter,
    flush_trace_writer,
    register_external_trace_client,
    submit_trace_task,
    sync_trace_writes,
    unregister_external_trace_client,
)
from observability.tracer import (
    HelpdeskTraceCallbackHandler,
    make_external_trace_masker,
    sanitize_trace_payload,
)
from security.constants import REDACTED_ADDRESS, REDACTED_CCCD, REDACTED_PERSON, REDACTED_SECRET
from security.hook import get_security_hook, mask_for_trace
from security.pii_mask import scan_for_unmasked_sensitive_data
from utils.pii_mask import clear_pii_caches, mask_text


@dataclass
class _FakeSpan:
    start: int
    end: int
    label: str
    score: float = 0.99


# ---------------------------------------------------------------------------
# 1. Langfuse sk-lf- / pk-lf- key redaction across all masking layers
# ---------------------------------------------------------------------------


def test_langfuse_keys_redacted_across_maskers_and_audit():
    sk_key = "sk-lf-12345678-abcd-efgh-ijkl-1234567890ab"  # pragma: allowlist secret
    pk_key = "pk-lf-87654321-dcba-hgfe-lkji-0987654321ba"  # pragma: allowlist secret
    raw = f"Langfuse config uses {sk_key} and {pk_key}"

    # observability.pii_masker
    masked_str = mask_string(raw)
    assert sk_key not in masked_str
    assert pk_key not in masked_str
    assert masked_str.count("[REDACTED_SECRET]") == 2

    masked_dict = mask_sensitive_data({"public": pk_key, "nested": [sk_key]})
    assert masked_dict["public"] == "[REDACTED_SECRET]"
    assert masked_dict["nested"] == ["[REDACTED_SECRET]"]

    # utils.pii_mask regex fallback & security.hook.mask_for_trace
    clear_pii_caches()
    with patch("utils.pii_mask._predict_spans_cached", side_effect=ConnectionError("offline")):
        masked_util = mask_text(raw)
        assert sk_key not in masked_util
        assert pk_key not in masked_util
        assert REDACTED_SECRET in masked_util

        masked_trace = mask_for_trace({"message": raw, "key": pk_key})
        assert sk_key not in masked_trace["message"]
        assert pk_key not in masked_trace["message"]
        assert masked_trace["key"] == REDACTED_SECRET

    # Strict audit scanner catches raw Langfuse keys
    violations = scan_for_unmasked_sensitive_data(raw)
    assert len(violations) >= 2


# ---------------------------------------------------------------------------
# 2. External trace callbacks route through security.hook.mask_for_trace
# ---------------------------------------------------------------------------


def test_external_langfuse_and_local_traces_redact_pii(monkeypatch, tmp_path):
    clear_pii_caches()
    reset_langfuse_client()
    hook = get_security_hook()
    hook.reset_stats()

    person_name = "Nguyễn Minh Quân"
    street_addr = "số 42 đường Lý Tự Trọng, quận 1"
    sk_key = "sk-lf-9988776655443322"  # pragma: allowlist secret
    pk_key = "pk-lf-1122334455667788"  # pragma: allowlist secret
    sample = f"Khách {person_name} ở {street_addr} gửi {sk_key} và {pk_key}"

    def _fake_predict(text: str):
        spans: list[_FakeSpan] = []
        if person_name in text:
            idx = text.index(person_name)
            spans.append(_FakeSpan(idx, idx + len(person_name), "private_person"))
        if street_addr in text:
            idx = text.index(street_addr)
            spans.append(_FakeSpan(idx, idx + len(street_addr), "private_address"))
        return spans, None

    fake_client = MagicMock()
    fake_client.predict.side_effect = _fake_predict
    monkeypatch.setattr("utils.pii_mask._get_client", lambda: fake_client)
    monkeypatch.setenv("LANGFUSE_ENABLED", "true")
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", pk_key)
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", sk_key)

    captured_kwargs: dict[str, Any] = {}

    class _FakeLangfuseClient:
        def __init__(self, **kwargs: Any) -> None:
            captured_kwargs.update(kwargs)

        def flush(self) -> None:
            pass

        def shutdown(self) -> None:
            pass

    try:
        with patch("langfuse.Langfuse", _FakeLangfuseClient):
            lf_client = get_langfuse_client()

        assert lf_client is not None
        assert callable(captured_kwargs["mask"])
        assert captured_kwargs["mask"] is not mask_sensitive_data

        # Langfuse client-side mask routes through security.hook.mask_for_trace
        intercepts_before_lf = hook.total_intercepts
        lf_masked = captured_kwargs["mask"](data={"message": sample})
        assert hook.total_intercepts >= intercepts_before_lf + 1
        assert person_name not in lf_masked["message"]
        assert street_addr not in lf_masked["message"]
        assert sk_key not in lf_masked["message"]
        assert pk_key not in lf_masked["message"]
        assert REDACTED_PERSON in lf_masked["message"]
        assert REDACTED_ADDRESS in lf_masked["message"]
        assert REDACTED_SECRET in lf_masked["message"]

        # Shared external trace masker routes through security.hook.mask_for_trace
        masker = make_external_trace_masker(workspace_id="test-ws")
        intercepts_before = hook.total_intercepts
        masked_in = masker({"message": sample})
        masked_out = masker({"reply": sample})
        assert hook.total_intercepts >= intercepts_before + 2

        for out_val in (masked_in["message"], masked_out["reply"]):
            assert person_name not in out_val
            assert street_addr not in out_val
            assert sk_key not in out_val
            assert pk_key not in out_val
            assert REDACTED_PERSON in out_val
            assert REDACTED_ADDRESS in out_val
            assert REDACTED_SECRET in out_val

        # Compare against local SQLite trace persistence & on-demand JSONL export
        trace_db = save_run_trace(
            workspace_id="test-ws",
            trace_data={"run_id": "r-1", "message": sample},
            base_dir=str(tmp_path),
        )
        assert Path(trace_db).name == "trace_index.db"
        assert not (tmp_path / "test-ws" / "trace.jsonl").exists()
        local_content = export_workspace_traces_jsonl("test-ws", "test-ws", base_dir=str(tmp_path))
        assert person_name not in local_content
        assert street_addr not in local_content
        assert sk_key not in local_content
        assert pk_key not in local_content
        assert REDACTED_PERSON in local_content
        assert REDACTED_ADDRESS in local_content
        assert REDACTED_SECRET in local_content
    finally:
        reset_langfuse_client()
        clear_pii_caches()


def test_external_trace_masker_falls_back_safely_if_hook_errors(monkeypatch):
    monkeypatch.setattr("observability.tracer.mask_for_trace", MagicMock(side_effect=RuntimeError("hook down")))
    pk_key = "pk-lf-abcdef1234567890"  # pragma: allowlist secret
    masker = make_external_trace_masker(workspace_id="ws-fallback")

    result = masker({"msg": f"CCCD 079206001234 và key {pk_key}"})
    assert "079206001234" not in result["msg"]
    assert pk_key not in result["msg"]
    assert "[REDACTED_CCCD]" in result["msg"]
    assert "[REDACTED_SECRET]" in result["msg"]


# ---------------------------------------------------------------------------
# 3. Error callbacks and _finalize_and_save never store raw PII or secrets
# ---------------------------------------------------------------------------


def test_error_callbacks_and_finalize_sanitize_exception_strings(monkeypatch, tmp_path):
    clear_pii_caches()
    person_name = "Trần Hoàng Nam"
    sk_key = "sk-lf-secretkey9876543210"  # pragma: allowlist secret
    pk_key = "pk-lf-publickey1234567890"  # pragma: allowlist secret
    cccd = "079206009999"
    phone = "0909123456"

    def _fake_predict(text: str):
        spans: list[_FakeSpan] = []
        if person_name in text:
            idx = text.index(person_name)
            spans.append(_FakeSpan(idx, idx + len(person_name), "private_person"))
        if cccd in text:
            idx = text.index(cccd)
            spans.append(_FakeSpan(idx, idx + len(cccd), "cccd"))
        if phone in text:
            idx = text.index(phone)
            spans.append(_FakeSpan(idx, idx + len(phone), "private_phone"))
        return spans, None

    fake_client = MagicMock()
    fake_client.predict.side_effect = _fake_predict
    monkeypatch.setattr("utils.pii_mask._get_client", lambda: fake_client)

    with sync_trace_writes():
        handler = HelpdeskTraceCallbackHandler(
            workspace_id="ws-err",
            conversation_id="conv-err",
            run_id="run-err-1",
            base_dir=str(tmp_path),
        )

        # Tool error
        tool_run_id = uuid.uuid4()
        handler.on_tool_start({"name": "lookup_order"}, "{}", run_id=tool_run_id)
        handler.on_tool_error(
            RuntimeError(f"Tool failed for {person_name} CCCD {cccd} with {sk_key}"),
            run_id=tool_run_id,
        )

        # Retriever error
        ret_run_id = uuid.uuid4()
        handler.on_retriever_start({}, "query", run_id=ret_run_id)
        handler.on_retriever_error(
            RuntimeError(f"Retriever auth failed: {pk_key} for phone {phone}"),
            run_id=ret_run_id,
        )

        # Chain error (triggers _finalize_and_save)
        chain_run_id = uuid.uuid4()
        handler.on_chain_start({"name": "root_node"}, {"message": "hello"}, run_id=chain_run_id)
        handler.on_chain_error(
            ValueError(f"Chain crash for {person_name} key {sk_key} CCCD {cccd}"),
            run_id=chain_run_id,
        )

    assert handler.final_trace is not None
    assert handler.rag_retrieval is not None
    tool_err = handler.tool_calls[0]["error"]
    ret_err = handler.rag_retrieval["error"]
    node_err = handler.nodes_executed[0]["error"]
    root_err = handler.final_trace["error"]

    for err_str in (tool_err, node_err, root_err):
        assert person_name not in err_str
        assert cccd not in err_str
        assert sk_key not in err_str
        assert REDACTED_PERSON in err_str
        assert REDACTED_CCCD in err_str
        assert REDACTED_SECRET in err_str

    assert pk_key not in ret_err
    assert phone not in ret_err
    assert REDACTED_SECRET in ret_err

    # Persisted SQLite store and JSONL export also contain zero raw PII/secrets
    trace_db = tmp_path / "ws-err" / "trace_index.db"
    assert trace_db.is_file()
    raw_disk_bytes = trace_db.read_bytes()
    exported = export_workspace_traces_jsonl("ws-err", "ws-err", base_dir=str(tmp_path))
    for secret_val in (person_name, sk_key, pk_key, cccd, phone):
        assert secret_val not in exported
        assert secret_val.encode("utf-8") not in raw_disk_bytes
    clear_pii_caches()


def test_finalize_sanitizes_storage_error(monkeypatch, tmp_path):
    sk_key = "sk-lf-storageerr1234567890"  # pragma: allowlist secret
    monkeypatch.setattr(
        "observability.tracer.save_run_trace",
        MagicMock(side_effect=OSError(f"Disk write failed with key {sk_key}")),
    )

    handler = HelpdeskTraceCallbackHandler(
        workspace_id="ws-storage-err",
        conversation_id="conv-1",
        base_dir=str(tmp_path),
        async_save=False,
    )
    record = handler._finalize_and_save(status="success")
    assert "storage_error" in record
    assert sk_key not in record["storage_error"]
    assert REDACTED_SECRET in record["storage_error"]


# ---------------------------------------------------------------------------
# 4. Non-blocking _finalize_and_save & UC03Agent.run on managed trace writer
# ---------------------------------------------------------------------------


def test_finalize_and_save_does_not_block_caller_thread(monkeypatch, tmp_path):
    started = threading.Event()
    release = threading.Event()
    worker_threads: list[str] = []

    def _slow_save(workspace_id: str, trace_data: dict[str, Any], base_dir: str | None = None) -> str:
        worker_threads.append(threading.current_thread().name)
        started.set()
        release.wait(5.0)
        return save_run_trace(workspace_id=workspace_id, trace_data=trace_data, base_dir=base_dir)

    monkeypatch.setattr("observability.tracer.save_run_trace", _slow_save)

    handler = HelpdeskTraceCallbackHandler(
        workspace_id="ws-async",
        conversation_id="conv-async",
        run_id="run-async-1",
        base_dir=str(tmp_path),
    )

    t0 = time.monotonic()
    record = handler._finalize_and_save(status="success")
    elapsed = time.monotonic() - t0

    try:
        assert record["run_id"] == "run-async-1"
        assert elapsed < 1.0, "_finalize_and_save must return immediately without waiting on save_run_trace"
        assert started.wait(2.0), "managed background writer must start executing save_run_trace"
        assert worker_threads and worker_threads[0] != threading.current_thread().name
    finally:
        release.set()

    assert flush_trace_writer(timeout=5.0) is True
    traces = get_workspace_traces("ws-async", "ws-async", base_dir=str(tmp_path))
    assert len(traces) == 1
    assert traces[0]["run_id"] == "run-async-1"


def test_uc03_agent_run_returns_without_blocking_on_trace_save(monkeypatch):
    from agents.uc03_agent.agent import UC03Agent

    started = threading.Event()
    release = threading.Event()

    def _blocking_save(workspace_id: str, trace_data: dict[str, Any], base_dir: str | None = None) -> str:
        started.set()
        release.wait(5.0)
        return "mock.jsonl"

    monkeypatch.setattr("observability.tracer.save_run_trace", _blocking_save)

    agent = UC03Agent(workspace_id="moc-mien-florist")
    t0 = time.monotonic()
    # Erasure fast path exercises tracer._finalize_and_save inline without requiring external LLM calls
    result = agent.run("Xóa dữ liệu cá nhân của tôi ngay", session_id="sess-nonblock-uc03")
    elapsed = time.monotonic() - t0

    try:
        assert result["reply"]
        assert result["trace"] is not None
        assert elapsed < 1.5, "UC03Agent.run must not block on synchronous trace persistence"
        assert started.wait(2.0), "background trace writer must receive UC03Agent trace"
    finally:
        release.set()
        flush_trace_writer(timeout=5.0)


# ---------------------------------------------------------------------------
# 5. Bounded shutdown timeout for stalled workers and external clients
# ---------------------------------------------------------------------------


def test_managed_trace_writer_shutdown_is_bounded_for_stalled_worker():
    release = threading.Event()
    started = threading.Event()
    writer = ManagedTraceWriter(max_workers=1, thread_name_prefix="test-stalled")

    def _stalled_job() -> None:
        started.set()
        release.wait(10.0)

    assert writer.submit(_stalled_job) is True
    assert started.wait(2.0)

    t0 = time.monotonic()
    drained = writer.shutdown(timeout=0.15)
    elapsed = time.monotonic() - t0
    release.set()

    assert drained is False
    assert elapsed < 1.0, "shutdown must return within bounded timeout even when a worker is stalled"


def test_external_client_flush_is_bounded_for_stalled_exporter():
    release = threading.Event()
    registry = ExternalTraceClientRegistry()

    class _StalledLangfuseClient:
        def flush(self) -> None:
            release.wait(10.0)

    client = _StalledLangfuseClient()
    registry.register(client)

    t0 = time.monotonic()
    ok = registry.flush_all(timeout=0.15)
    elapsed = time.monotonic() - t0
    release.set()

    assert ok is False
    assert elapsed < 1.0, "external client flush must not hang shutdown indefinitely"


# ---------------------------------------------------------------------------
# 6. FastAPI lifespan teardown drains local writer and flushes external clients
# ---------------------------------------------------------------------------


def test_fastapi_lifespan_drains_trace_writer_and_flushes_external_clients(monkeypatch):
    drained_items: list[str] = []
    langsmith_flushed: list[float | None] = []
    langfuse_flushed: list[bool] = []

    class _FakeLangSmithClient:
        def flush(self, timeout: float | None = None) -> None:
            langsmith_flushed.append(timeout)

    class _FakeLangfuseClient:
        def flush(self) -> None:
            langfuse_flushed.append(True)

    ls_client = _FakeLangSmithClient()
    lf_client = _FakeLangfuseClient()
    register_external_trace_client(ls_client)
    register_external_trace_client(lf_client)

    fake_kb = MagicMock()
    fake_kb.startup = AsyncMock()
    fake_kb.close = AsyncMock()

    app = create_app()
    app.state.knowledge_service = fake_kb

    def _delayed_local_write() -> None:
        time.sleep(0.05)
        drained_items.append("persisted")

    try:
        with TestClient(app) as client:
            resp = client.get("/health")
            assert resp.status_code == 200
            assert submit_trace_task(_delayed_local_write) is True
        # Exiting TestClient runs FastAPI lifespan teardown
        assert drained_items == ["persisted"], "lifespan shutdown must drain queued local trace writes"
        assert len(langsmith_flushed) == 1, "lifespan shutdown must flush registered LangSmith client"
        assert langsmith_flushed[0] is not None and langsmith_flushed[0] > 0
        assert langfuse_flushed == [True], "lifespan shutdown must flush registered Langfuse client"
        fake_kb.close.assert_awaited_once()
    finally:
        unregister_external_trace_client(ls_client)
        unregister_external_trace_client(lf_client)


def test_sanitize_trace_payload_accepts_workspace_id():
    clear_pii_caches()
    with patch("utils.pii_mask._predict_spans_cached", side_effect=ConnectionError("offline")):
        out = sanitize_trace_payload("CCCD 079206001234", workspace_id="ws-1")
    assert "079206001234" not in out
    assert REDACTED_CCCD in out


def test_on_chain_start_skips_dead_input_masking_and_still_masks_user_input(monkeypatch, tmp_path):
    mask_calls: list[Any] = []
    orig_mask = mask_sensitive_data

    def _spy_mask(data: Any) -> Any:
        mask_calls.append(data)
        return orig_mask(data)

    monkeypatch.setattr("observability.tracer.mask_sensitive_data", _spy_mask)

    with sync_trace_writes():
        handler = HelpdeskTraceCallbackHandler(
            workspace_id="ws-no-dead-mask",
            conversation_id="conv-no-dead-mask",
            run_id="run-no-dead-mask",
            base_dir=str(tmp_path),
        )
        root_run_id = uuid.uuid4()
        child_run_id = uuid.uuid4()

        sensitive_inputs = {
            "message": "Kiểm tra đơn cho SĐT 0901234567, CCCD 079201012345",
            "history": [{"role": "user", "content": f"Tin nhắn {i}: 0901234567"} for i in range(15)],
        }
        handler.on_chain_start({"name": "LangGraph"}, sensitive_inputs, run_id=root_run_id)
        handler.on_chain_start(
            {"name": "classify_intent"},
            sensitive_inputs,
            run_id=child_run_id,
            parent_run_id=root_run_id,
        )

        # on_chain_start must not call mask_sensitive_data on inputs or store inputs in node_timers
        assert mask_calls == []
        assert set(handler.node_timers[str(root_run_id)].keys()) == {"node", "start"}
        assert set(handler.node_timers[str(child_run_id)].keys()) == {"node", "start"}

        handler.on_chain_end({}, run_id=child_run_id, parent_run_id=root_run_id)
        handler.on_chain_end({}, run_id=root_run_id)

    assert handler.final_trace is not None
    input_msg = handler.final_trace["input_message"]
    assert "0901234567" not in input_msg
    assert "079201012345" not in input_msg
    assert "[REDACTED_PHONE]" in input_msg
    assert "[REDACTED_CCCD]" in input_msg
