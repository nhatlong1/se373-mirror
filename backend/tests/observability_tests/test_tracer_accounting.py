"""Unit tests for HelpdeskTraceCallbackHandler thread-safe accounting and model fallback."""

from __future__ import annotations

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import patch

from langchain_core.documents import Document
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, LLMResult

from observability.cost_calculator import calculate_cost_details
from observability.pii_masker import mask_sensitive_data as real_mask_sensitive_data
from observability.token_counter import TokenUsageCounter
from observability.tracer import HelpdeskTraceCallbackHandler
from observability.tracer import sanitize_trace_payload as real_sanitize_trace_payload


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


# ---------------------------------------------------------------------------
# 3. Full lock coverage, snapshot immutability, and TokenUsageCounter safety
# ---------------------------------------------------------------------------


def test_concurrent_callbacks_and_finalize_preserve_snapshot_without_race(tmp_path):
    handler = HelpdeskTraceCallbackHandler(
        workspace_id="ws-full-concurrency",
        conversation_id="conv-full-concurrency",
        base_dir=str(tmp_path),
        async_save=False,
    )

    root_run_id = uuid.uuid4()
    handler.on_chain_start(
        serialized={"name": "LangGraph"},
        inputs={"message": "check order 0912345678"},
        run_id=root_run_id,
    )

    num_workers = 8
    iterations = 25
    barrier = threading.Barrier(num_workers + 1)

    def _callback_worker(worker_idx: int) -> None:
        barrier.wait()
        for i in range(iterations):
            chain_run_id = uuid.uuid4()
            handler.on_chain_start(
                serialized={"name": f"node_{worker_idx}"},
                inputs={"step": i},
                run_id=chain_run_id,
                parent_run_id=root_run_id,
            )
            if i % 4 == 0:
                handler.on_chain_error(
                    RuntimeError(f"chain-err-{worker_idx}-{i}"),
                    run_id=chain_run_id,
                    parent_run_id=root_run_id,
                )
            else:
                handler.on_chain_end(
                    {"primary_intent": "order_status", "route": "lookup", "entities": {"seq": i}},
                    run_id=chain_run_id,
                    parent_run_id=root_run_id,
                )

            tool_run_id = uuid.uuid4()
            handler.on_tool_start(
                serialized={"name": f"tool_{worker_idx}"},
                input_str=f"arg-{i}",
                run_id=tool_run_id,
                parent_run_id=root_run_id,
            )
            if i % 5 == 0:
                handler.on_tool_error(
                    RuntimeError(f"tool-err-{worker_idx}-{i}"),
                    run_id=tool_run_id,
                    parent_run_id=root_run_id,
                )
            else:
                handler.on_tool_end(
                    f"out-{worker_idx}-{i}",
                    run_id=tool_run_id,
                    parent_run_id=root_run_id,
                )

            ret_run_id = uuid.uuid4()
            handler.on_retriever_start(
                serialized={"name": "retriever"},
                query=f"query-{worker_idx}-{i}",
                run_id=ret_run_id,
                parent_run_id=root_run_id,
            )
            if i % 6 == 0:
                handler.on_retriever_error(
                    RuntimeError(f"ret-err-{worker_idx}-{i}"),
                    run_id=ret_run_id,
                    parent_run_id=root_run_id,
                )
            else:
                handler.on_retriever_end(
                    [Document(page_content=f"doc-{worker_idx}-{i}", metadata={"doc_id": f"D-{i}"})],
                    run_id=ret_run_id,
                    parent_run_id=root_run_id,
                )

            handler.record_fast_path({"tool": f"fast_{worker_idx}", "seq": i})
            handler.record_confirmation("requested", {"worker": worker_idx, "seq": i})
            handler.record_ticket_event("looked_up", {"worker": worker_idx, "seq": i})
            handler.record_money_guard([{"rule": "discount", "seq": i}], replaced=(i % 2 == 0))

    def _finalizer_worker() -> dict[str, Any]:
        barrier.wait()
        return handler._finalize_and_save(status="success")

    with patch("observability.tracer.submit_trace_task", return_value=True):
        with ThreadPoolExecutor(max_workers=num_workers + 1) as pool:
            worker_futs = [pool.submit(_callback_worker, idx) for idx in range(num_workers)]
            finalize_fut = pool.submit(_finalizer_worker)
            for fut in worker_futs:
                fut.result()
            finalized = finalize_fut.result()

    total_events = num_workers * iterations
    assert handler.node_timers == {str(root_run_id): handler.node_timers[str(root_run_id)]}
    assert handler.tool_timers == {}
    assert handler.retriever_timers == {}
    assert len(handler.nodes_executed) == total_events
    assert len(handler.tool_calls) == total_events
    assert len(handler.rag_retrievals) == total_events
    assert len(handler.confirmations) == total_events
    assert len(handler.ticket_events) == total_events
    assert handler.final_trace is finalized

    # Snapshot isolation: late callbacks after finalization must NOT mutate final_trace
    snapshot_nodes_len = len(finalized["nodes_executed"])
    snapshot_tools_len = len(finalized["tool_calls"])
    snapshot_confirmations_len = len(finalized.get("confirmations", []))
    snapshot_tickets_len = len(finalized.get("ticket_branch", []))
    snapshot_tokens = dict(finalized["token_usage"])

    late_tool_id = uuid.uuid4()
    handler.on_tool_start(serialized={"name": "late_tool"}, input_str="late", run_id=late_tool_id)
    handler.on_tool_end("late_output", run_id=late_tool_id)
    handler.record_confirmation("confirmed", {"late": True})
    handler.record_ticket_event("created", {"late": True})
    handler.on_llm_end(_make_chat_result(input_tokens=300, output_tokens=100), run_id=uuid.uuid4())

    assert len(finalized["nodes_executed"]) == snapshot_nodes_len
    assert len(finalized["tool_calls"]) == snapshot_tools_len
    assert len(finalized.get("confirmations", [])) == snapshot_confirmations_len
    assert len(finalized.get("ticket_branch", [])) == snapshot_tickets_len
    assert finalized["token_usage"] == snapshot_tokens
    assert handler.final_trace is finalized


def test_lock_not_held_during_masking_sanitization_cost_or_persist(tmp_path):
    handler = HelpdeskTraceCallbackHandler(
        workspace_id="ws-lock-order",
        conversation_id="conv-lock-order",
        base_dir=str(tmp_path),
        async_save=False,
    )
    counter = TokenUsageCounter()

    lock_violations: list[str] = []

    def _checked_mask(data: Any) -> Any:
        if handler._lock.locked():
            lock_violations.append("mask_sensitive_data")
        return real_mask_sensitive_data(data)

    def _checked_sanitize(payload: Any, *, workspace_id: str | None = None) -> Any:
        if handler._lock.locked():
            lock_violations.append("sanitize_trace_payload")
        return real_sanitize_trace_payload(payload, workspace_id=workspace_id)

    def _checked_cost(model_name: str, prompt_tokens: int, completion_tokens: int) -> Any:
        if handler._lock.locked():
            lock_violations.append("tracer_calculate_cost_details")
        if counter._lock.locked():
            lock_violations.append("counter_calculate_cost_details")
        return calculate_cost_details(model_name, prompt_tokens, completion_tokens)

    def _checked_submit(*args: Any, **kwargs: Any) -> bool:
        if handler._lock.locked():
            lock_violations.append("submit_trace_task")
        return True

    with (
        patch("observability.tracer.mask_sensitive_data", side_effect=_checked_mask),
        patch("observability.tracer.sanitize_trace_payload", side_effect=_checked_sanitize),
        patch("observability.tracer.calculate_cost_details", side_effect=_checked_cost),
        patch("observability.token_counter.calculate_cost_details", side_effect=_checked_cost),
        patch("observability.tracer.submit_trace_task", side_effect=_checked_submit),
    ):
        root_id = uuid.uuid4()
        handler.on_chain_start(serialized={"name": "LangGraph"}, inputs={"message": "hello"}, run_id=root_id)

        node_id = uuid.uuid4()
        handler.on_chain_start(serialized={"name": "classifier"}, inputs={}, run_id=node_id, parent_run_id=root_id)
        handler.on_chain_end({"primary_intent": "faq", "entities": {"k": "v"}}, run_id=node_id, parent_run_id=root_id)

        err_node_id = uuid.uuid4()
        handler.on_chain_start(serialized={"name": "failing"}, inputs={}, run_id=err_node_id, parent_run_id=root_id)
        handler.on_chain_error(RuntimeError("boom"), run_id=err_node_id, parent_run_id=root_id)

        tool_id = uuid.uuid4()
        handler.on_tool_start(serialized={"name": "lookup"}, input_str="q", run_id=tool_id, parent_run_id=root_id)
        handler.on_tool_end("ok", run_id=tool_id, parent_run_id=root_id)

        err_tool_id = uuid.uuid4()
        handler.on_tool_start(serialized={"name": "lookup2"}, input_str="q", run_id=err_tool_id, parent_run_id=root_id)
        handler.on_tool_error(RuntimeError("tool-fail"), run_id=err_tool_id, parent_run_id=root_id)

        ret_id = uuid.uuid4()
        handler.on_retriever_start(serialized={}, query="policy", run_id=ret_id, parent_run_id=root_id)
        handler.on_retriever_error(RuntimeError("ret-fail"), run_id=ret_id, parent_run_id=root_id)

        handler.record_fast_path({"tool": "fast"})
        handler.record_confirmation("requested", {"action": "cancel"})
        handler.record_ticket_event("created", {"ticket_id": "T-1"})
        handler.record_money_guard([{"match": "refund"}], replaced=True)

        llm_id = uuid.uuid4()
        handler.on_chat_model_start(
            serialized={},
            messages=[],
            run_id=llm_id,
            metadata={"ls_model_name": "gpt-4o-mini"},
        )
        handler.on_llm_end(_make_chat_result(input_tokens=100, output_tokens=50), run_id=llm_id)

        counter.on_chat_model_start(
            serialized={},
            messages=[],
            run_id=llm_id,
            metadata={"ls_model_name": "gpt-4o-mini"},
        )
        counter.on_llm_end(_make_chat_result(input_tokens=100, output_tokens=50), run_id=llm_id)

        handler.on_chain_end({}, run_id=root_id)

    assert lock_violations == []


def test_token_usage_counter_on_llm_error_evicts_model_entry():
    counter = TokenUsageCounter()

    chat_run_id = uuid.uuid4()
    counter.on_chat_model_start(
        serialized={},
        messages=[],
        run_id=chat_run_id,
        metadata={"ls_model_name": "gemini-2.5-flash"},
    )
    assert str(chat_run_id) in counter._models

    counter.on_llm_error(RuntimeError("timeout"), run_id=chat_run_id)
    assert str(chat_run_id) not in counter._models

    llm_run_id = uuid.uuid4()
    counter.on_llm_start(
        serialized={},
        prompts=["hello"],
        run_id=llm_run_id,
        invocation_params={"model_name": "gpt-4o-mini"},
    )
    assert str(llm_run_id) in counter._models

    counter.on_llm_error(RuntimeError("network error"), run_id=llm_run_id)
    assert counter._models == {}

    # Calling on_llm_error for an unknown run_id is a safe no-op
    counter.on_llm_error(RuntimeError("unknown"), run_id=uuid.uuid4())
    assert counter.as_dict() == {
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
        "estimated_cost_usd": 0.0,
        "llm_calls": 0,
    }


def test_token_usage_counter_concurrent_end_error_and_as_dict():
    counter = TokenUsageCounter()

    num_workers = 8
    calls_per_worker = 30
    barrier = threading.Barrier(num_workers + 2)

    models = (
        ("gemini-2.5-flash", 400, 100),
        ("gpt-4o-mini", 600, 200),
        ("custom-unpriced-chat-alpha", 300, 150),
        ("custom-unpriced-chat-beta", 250, 50),
    )

    def _llm_worker(worker_idx: int) -> None:
        barrier.wait()
        for i in range(calls_per_worker):
            run_id = uuid.uuid4()
            model_name, prompt_tok, comp_tok = models[(worker_idx + i) % len(models)]
            counter.on_chat_model_start(
                serialized={},
                messages=[],
                run_id=run_id,
                metadata={"ls_model_name": model_name},
            )
            if (worker_idx + i) % 4 == 0:
                counter.on_llm_error(RuntimeError(f"err-{worker_idx}-{i}"), run_id=run_id)
            else:
                counter.on_llm_end(
                    _make_chat_result(input_tokens=prompt_tok, output_tokens=comp_tok),
                    run_id=run_id,
                )

    def _reader_worker() -> None:
        barrier.wait()
        for _ in range(calls_per_worker * 3):
            snap = counter.as_dict()
            assert snap["total_tokens"] == snap["prompt_tokens"] + snap["completion_tokens"]
            assert snap["llm_calls"] >= 0

    with ThreadPoolExecutor(max_workers=num_workers + 2) as pool:
        futs = [pool.submit(_llm_worker, idx) for idx in range(num_workers)]
        futs.extend(pool.submit(_reader_worker) for _ in range(2))
        for fut in futs:
            fut.result()

    expected_calls = 0
    expected_prompt = 0
    expected_completion = 0
    expected_cost = 0.0
    for w in range(num_workers):
        for i in range(calls_per_worker):
            if (w + i) % 4 == 0:
                continue
            model_name, prompt_tok, comp_tok = models[(w + i) % len(models)]
            expected_calls += 1
            expected_prompt += prompt_tok
            expected_completion += comp_tok
            expected_cost += calculate_cost_details(model_name, prompt_tok, comp_tok).cost_usd

    final = counter.as_dict()
    assert counter._models == {}
    assert final["llm_calls"] == expected_calls
    assert final["prompt_tokens"] == expected_prompt
    assert final["completion_tokens"] == expected_completion
    assert final["total_tokens"] == expected_prompt + expected_completion
    assert final["estimated_cost_usd"] == round(expected_cost, 6)
    assert final["has_unpriced_model"] is True
    assert sorted(final["unpriced_models"]) == [
        "custom-unpriced-chat-alpha",
        "custom-unpriced-chat-beta",
    ]


def test_token_usage_counter_logs_unpriced_model_warning_and_llm_error(caplog):
    """TokenUsageCounter logs a warning once per new unpriced model and an error on on_llm_error."""
    import logging

    counter = TokenUsageCounter()
    run_id_1 = uuid.uuid4()
    run_id_2 = uuid.uuid4()
    run_id_err = uuid.uuid4()

    with caplog.at_level(logging.WARNING, logger="observability.token_counter"):
        caplog.clear()
        for rid in (run_id_1, run_id_2):
            counter.on_chat_model_start(
                serialized={},
                messages=[],
                run_id=rid,
                metadata={"ls_model_name": "custom-unpriced-model-x"},
            )
            counter.on_llm_end(_make_chat_result(input_tokens=120, output_tokens=30), run_id=rid)

        counter.on_chat_model_start(
            serialized={},
            messages=[],
            run_id=run_id_err,
            metadata={"ls_model_name": "gpt-4o-mini"},
        )
        counter.on_llm_error(
            RuntimeError("sensitive prompt snippet sk-secret-12345"),
            run_id=run_id_err,
        )

    warnings = [r for r in caplog.records if r.name == "observability.token_counter" and r.levelno == logging.WARNING]
    errors = [r for r in caplog.records if r.name == "observability.token_counter" and r.levelno == logging.ERROR]
    assert len(warnings) == 1
    assert getattr(warnings[0], "model", None) == "custom-unpriced-model-x"
    assert getattr(warnings[0], "run_id", None) == str(run_id_1)

    assert len(errors) == 1
    assert getattr(errors[0], "model", None) == "gpt-4o-mini"
    assert getattr(errors[0], "run_id", None) == str(run_id_err)
    assert getattr(errors[0], "error_type", None) == "RuntimeError"
    assert "sk-secret-12345" not in errors[0].getMessage()
