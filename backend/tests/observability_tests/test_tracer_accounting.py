"""Unit tests for HelpdeskTraceCallbackHandler thread-safe accounting and model fallback."""

from __future__ import annotations

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import patch

from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, LLMResult

from observability.cost_calculator import calculate_cost_details
from observability.token_counter import TokenUsageCounter
from observability.tracer import HelpdeskTraceCallbackHandler


def _make_chat_result(
    *,
    input_tokens: int = 1000,
    output_tokens: int = 500,
    llm_output: dict[str, Any] | None = None,
    response_metadata: dict[str, Any] | None = None,
) -> LLMResult:
    msg = AIMessage(
        content="ok",
        usage_metadata={
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "total_tokens": input_tokens + output_tokens,
        },
        response_metadata=response_metadata if response_metadata is not None else {},
    )
    return LLMResult(generations=[[ChatGeneration(message=msg)]], llm_output=llm_output)


# ---------------------------------------------------------------------------
# 1. Thread-safe concurrent embedding & finalization accounting
# ---------------------------------------------------------------------------


def test_concurrent_record_embedding_accounting_is_exact(tmp_path):
    handler = HelpdeskTraceCallbackHandler(
        workspace_id="ws-thread-test",
        conversation_id="conv-thread-test",
        base_dir=str(tmp_path),
        async_save=False,
    )

    num_workers = 8
    calls_per_worker = 25
    total_calls = num_workers * calls_per_worker
    barrier = threading.Barrier(num_workers)

    # Mix priced and unpriced embedding models across every worker to stress
    # token counters, cost accumulation, embedding_calls list, and unpriced_models deduplication.
    models = (
        ("text-embedding-3-small", 1000),
        ("text-embedding-3-large", 2000),
        ("custom-unpriced-embed-alpha", 500),
        ("custom-unpriced-embed-beta", 750),
    )

    def _worker(worker_idx: int) -> None:
        barrier.wait()
        for i in range(calls_per_worker):
            model_name, tokens = models[(worker_idx + i) % len(models)]
            handler.record_embedding(
                operation="embed_texts",
                batch_size=4,
                latency_ms=12.5,
                model_name=model_name,
                prompt_tokens=tokens,
                total_tokens=tokens,
                metadata={"worker": worker_idx, "seq": i},
            )

    with ThreadPoolExecutor(max_workers=num_workers) as pool:
        futures = [pool.submit(_worker, idx) for idx in range(num_workers)]
        for fut in futures:
            fut.result()

    expected_tokens = 0
    expected_cost = 0.0
    for worker_idx in range(num_workers):
        for i in range(calls_per_worker):
            model_name, tokens = models[(worker_idx + i) % len(models)]
            expected_tokens += tokens
            expected_cost += calculate_cost_details(
                model_name=model_name,
                prompt_tokens=tokens,
                completion_tokens=0,
            ).cost_usd

    assert len(handler.embedding_calls) == total_calls
    assert handler.token_usage["prompt_tokens"] == expected_tokens
    assert handler.token_usage["total_tokens"] == expected_tokens
    assert handler.token_usage["embedding_prompt_tokens"] == expected_tokens
    assert handler.token_usage["embedding_tokens"] == expected_tokens
    assert handler.token_usage["estimated_cost_usd"] == round(expected_cost, 6)
    assert handler.token_usage["embedding_cost_usd"] == round(expected_cost, 6)
    assert handler.token_usage["token_usage_available"] is True
    assert handler.token_usage["has_unpriced_model"] is True
    assert sorted(handler.token_usage["unpriced_models"]) == [
        "custom-unpriced-embed-alpha",
        "custom-unpriced-embed-beta",
    ]


def test_finalize_and_save_releases_lock_before_persist_and_deduplicates(tmp_path):
    handler = HelpdeskTraceCallbackHandler(
        workspace_id="ws-finalize-test",
        conversation_id="conv-finalize-test",
        base_dir=str(tmp_path),
        async_save=False,
    )
    handler.record_embedding(
        operation="embed_texts",
        batch_size=2,
        latency_ms=5.0,
        model_name="text-embedding-3-small",
        prompt_tokens=1000,
        total_tokens=1000,
    )

    persist_calls: list[dict[str, Any]] = []
    lock_states_during_persist: list[bool] = []

    def _fake_submit(
        fn: Any,
        workspace_id: str,
        trace_snapshot: dict[str, Any],
        base_dir: str | None,
        **_: Any,
    ) -> bool:
        lock_states_during_persist.append(handler._lock.locked())
        persist_calls.append(trace_snapshot)
        return True

    barrier = threading.Barrier(4)

    def _finalize() -> dict[str, Any]:
        barrier.wait()
        return handler._finalize_and_save(status="success")

    with patch("observability.tracer.submit_trace_task", side_effect=_fake_submit):
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = [fut.result() for fut in [pool.submit(_finalize) for _ in range(4)]]

    assert len(persist_calls) == 1
    assert lock_states_during_persist == [False]
    assert all(r["run_id"] == handler.run_id for r in results)


def test_concurrent_llm_callbacks_and_errors_are_thread_safe(tmp_path):
    handler = HelpdeskTraceCallbackHandler(
        workspace_id="ws-llm-thread-test",
        conversation_id="conv-llm-thread-test",
        base_dir=str(tmp_path),
        async_save=False,
    )

    num_workers = 6
    calls_per_worker = 15
    barrier = threading.Barrier(num_workers)

    def _worker(worker_idx: int) -> None:
        barrier.wait()
        for i in range(calls_per_worker):
            run_id = uuid.uuid4()
            handler.on_chat_model_start(
                serialized={},
                messages=[],
                run_id=run_id,
                metadata={"ls_model_name": "gemini-2.5-flash"},
            )
            if (worker_idx + i) % 5 == 0:
                handler.on_llm_error(RuntimeError(f"boom-{worker_idx}-{i}"), run_id=run_id)
            else:
                result = _make_chat_result(input_tokens=400, output_tokens=100)
                handler.on_llm_end(result, run_id=run_id)

    with ThreadPoolExecutor(max_workers=num_workers) as pool:
        for fut in [pool.submit(_worker, idx) for idx in range(num_workers)]:
            fut.result()

    total_runs = num_workers * calls_per_worker
    expected_errors = sum(1 for w in range(num_workers) for i in range(calls_per_worker) if (w + i) % 5 == 0)
    expected_success = total_runs - expected_errors

    assert len(handler.llm_calls) == expected_success
    assert len(handler.llm_errors) == expected_errors
    assert handler.llm_timers == {}
    assert handler.token_usage["prompt_tokens"] == expected_success * 400
    assert handler.token_usage["completion_tokens"] == expected_success * 100
    assert handler.token_usage["total_tokens"] == expected_success * 500


# ---------------------------------------------------------------------------
# 2. on_llm_end response_metadata model fallback and TokenUsageCounter parity
# ---------------------------------------------------------------------------


def test_on_llm_end_response_metadata_model_name_matches_token_counter(tmp_path):
    handler = HelpdeskTraceCallbackHandler(
        workspace_id="ws-gemini-test",
        conversation_id="conv-gemini-1",
        base_dir=str(tmp_path),
        async_save=False,
    )
    handler.model_name = "gpt-4o-mini"
    counter = TokenUsageCounter()

    result = _make_chat_result(
        input_tokens=10_000,
        output_tokens=2_000,
        llm_output={},
        response_metadata={"model_name": "gemini-2.5-pro"},
    )
    run_id = uuid.uuid4()

    handler.on_llm_end(result, run_id=run_id)
    counter.on_llm_end(result, run_id=run_id)

    expected_cost = calculate_cost_details("gemini-2.5-pro", 10_000, 2_000).cost_usd
    assert handler.llm_calls[0]["model_name"] == "gemini-2.5-pro"
    assert handler.token_usage["estimated_cost_usd"] == expected_cost
    assert handler.token_usage["estimated_cost_usd"] == counter.as_dict()["estimated_cost_usd"]


def test_on_llm_end_response_metadata_model_key_matches_token_counter(tmp_path):
    handler = HelpdeskTraceCallbackHandler(
        workspace_id="ws-gemini-test",
        conversation_id="conv-gemini-2",
        base_dir=str(tmp_path),
        async_save=False,
    )
    handler.model_name = "gpt-4o-mini"
    counter = TokenUsageCounter()

    result = _make_chat_result(
        input_tokens=8_000,
        output_tokens=4_000,
        llm_output=None,
        response_metadata={"model": "gemini-2.5-flash"},
    )
    run_id = uuid.uuid4()

    handler.on_llm_end(result, run_id=run_id)
    counter.on_llm_end(result, run_id=run_id)

    expected_cost = calculate_cost_details("gemini-2.5-flash", 8_000, 4_000).cost_usd
    assert handler.llm_calls[0]["model_name"] == "gemini-2.5-flash"
    assert handler.token_usage["estimated_cost_usd"] == expected_cost
    assert handler.token_usage["estimated_cost_usd"] == counter.as_dict()["estimated_cost_usd"]


def test_on_llm_end_model_resolution_precedence(tmp_path):
    handler = HelpdeskTraceCallbackHandler(
        workspace_id="ws-precedence",
        conversation_id="conv-precedence",
        base_dir=str(tmp_path),
        async_save=False,
    )
    handler.model_name = "gpt-4o-mini"

    # 1. llm_info takes highest precedence over llm_output, response_metadata, and self.model_name
    run_1 = uuid.uuid4()
    handler.on_chat_model_start(
        serialized={},
        messages=[],
        run_id=run_1,
        metadata={"ls_model_name": "gemini-2.5-pro"},
    )
    handler.on_llm_end(
        _make_chat_result(
            llm_output={"model_name": "gpt-4o"},
            response_metadata={"model_name": "gemini-2.5-flash", "model": "gemini-2.0-flash"},
        ),
        run_id=run_1,
    )
    assert handler.llm_calls[0]["model_name"] == "gemini-2.5-pro"

    # 2. response.llm_output takes precedence over response_metadata and self.model_name
    run_2 = uuid.uuid4()
    handler.on_llm_end(
        _make_chat_result(
            llm_output={"model_name": "gpt-4o"},
            response_metadata={"model_name": "gemini-2.5-flash", "model": "gemini-2.0-flash"},
        ),
        run_id=run_2,
    )
    assert handler.llm_calls[1]["model_name"] == "gpt-4o"

    # 3. response_metadata["model_name"] takes precedence over response_metadata["model"]
    run_3 = uuid.uuid4()
    handler.on_llm_end(
        _make_chat_result(
            llm_output={},
            response_metadata={"model_name": "gemini-2.5-flash", "model": "gemini-2.0-flash"},
        ),
        run_id=run_3,
    )
    assert handler.llm_calls[2]["model_name"] == "gemini-2.5-flash"

    # 4. response_metadata["model"] takes precedence over self.model_name
    run_4 = uuid.uuid4()
    handler.on_llm_end(
        _make_chat_result(
            llm_output={},
            response_metadata={"model_name": "   ", "model": "gemini-2.0-flash"},
        ),
        run_id=run_4,
    )
    assert handler.llm_calls[3]["model_name"] == "gemini-2.0-flash"


def test_on_llm_end_ignores_malformed_or_empty_response_metadata_and_falls_back(tmp_path):
    handler = HelpdeskTraceCallbackHandler(
        workspace_id="ws-fallback",
        conversation_id="conv-fallback",
        base_dir=str(tmp_path),
        async_save=False,
    )
    handler.model_name = "gpt-4o-mini"

    # Malformed non-dict response_metadata on a synthetic generation object
    bad_gen = SimpleNamespace(
        message=SimpleNamespace(
            usage_metadata={"input_tokens": 100, "output_tokens": 50, "total_tokens": 150},
            response_metadata="not-a-dict",
        )
    )
    fake_result = SimpleNamespace(generations=[[bad_gen]], llm_output=None)
    handler.on_llm_end(cast(Any, fake_result), run_id=uuid.uuid4())
    assert handler.llm_calls[0]["model_name"] == "gpt-4o-mini"

    # Empty dict response_metadata falls back to self.model_name
    handler.on_llm_end(
        _make_chat_result(llm_output={}, response_metadata={}),
        run_id=uuid.uuid4(),
    )
    assert handler.llm_calls[1]["model_name"] == "gpt-4o-mini"

    # Non-dict first generation skipped; second generation provides valid response_metadata
    good_gen = ChatGeneration(
        message=AIMessage(
            content="ok",
            usage_metadata={"input_tokens": 100, "output_tokens": 50, "total_tokens": 150},
            response_metadata={"model": "gemini-2.5-flash"},
        )
    )
    mixed_result = SimpleNamespace(generations=[[bad_gen, good_gen]], llm_output={})
    handler.on_llm_end(cast(Any, mixed_result), run_id=uuid.uuid4())
    assert handler.llm_calls[2]["model_name"] == "gemini-2.5-flash"
