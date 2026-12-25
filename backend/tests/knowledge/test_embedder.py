"""Tests for KnowledgeEmbedder and sparse text preparation."""

import inspect
import logging
import threading
import time
import unicodedata
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import httpx
import openai
import pytest

from services.knowledge.embedder import (
    EmbeddingSlotGate,
    KnowledgeEmbedder,
    prepare_sparse_text,
)
from services.knowledge.schemas import SparseVector


def test_prepare_sparse_text_nfc_and_lowercasing():
    # Decomposed NFD string must become lowercase NFC without accent-folded duplicates
    nfd_text = unicodedata.normalize("NFD", "HỒNG ĐỎ MIỄN PHÍ")
    prepared = prepare_sparse_text(nfd_text)
    assert unicodedata.is_normalized("NFC", prepared)
    assert prepared == prepared.lower()
    tokens = prepared.split()
    assert "hồng_đỏ" in tokens
    assert "miễn_phí" in tokens
    assert "hong" not in tokens
    assert "do" not in tokens
    assert "mien" not in tokens
    assert "phi" not in tokens


def test_prepare_sparse_text_vietnamese_compounds_joined_without_unigrams():
    # Compounds join with '_' without emitting single-syllable unigrams or folded forms
    prepared = prepare_sparse_text("chính sách bảo hành miễn phí học phí")
    assert prepared == "chính_sách bảo_hành miễn_phí học_phí"
    tokens = prepared.split()
    assert "phí" not in tokens
    assert "phi" not in tokens
    assert "chính" not in tokens
    assert "sách" not in tokens


def test_prepare_sparse_text_alphanumeric_skus_normalize_hyphen_to_underscore():
    # Letter+digit hyphenated SKUs map '-' -> '_' as single normalized atoms
    assert prepare_sparse_text("SP-001") == "sp_001"
    assert prepare_sparse_text("BH-06") == "bh_06"
    assert prepare_sparse_text("KM-04") == "km_04"
    assert prepare_sparse_text("QĐ-01") == "qđ_01"
    assert prepare_sparse_text("SP_001") == "sp_001"

    paren_tokens = prepare_sparse_text("(SP-001).").split()
    assert "sp_001" in paren_tokens
    assert "sp-001" not in paren_tokens
    assert "sp001" not in paren_tokens
    assert "sp" not in paren_tokens
    assert "001" not in paren_tokens

    qd_tokens = prepare_sparse_text("QĐ-01").split()
    assert qd_tokens == ["qđ_01"]
    assert "qd01" not in qd_tokens


def test_prepare_sparse_text_preserves_prose_and_numeric_hyphens():
    # Prose-only hyphens and pure numeric/date ranges remain un-underscored
    assert "no-show" in prepare_sparse_text("phí no-show").split()
    assert "no_show" not in prepare_sparse_text("phí no-show")

    assert "pro-rata" in prepare_sparse_text("hoàn tiền pro-rata").split()
    assert "pro_rata" not in prepare_sparse_text("hoàn tiền pro-rata")

    assert prepare_sparse_text("14-15") == "14-15"
    tokens_age = prepare_sparse_text("thanh thiếu niên 14-15 tuổi").split()
    assert "14-15_tuổi" in tokens_age
    assert "14_15" not in tokens_age

    assert "2026-10-01" in prepare_sparse_text("ngày 2026-10-01").split()
    assert "2026_10_01" not in prepare_sparse_text("ngày 2026-10-01")


def test_prepare_sparse_text_no_accent_folding_or_compaction_emitted():
    prepared = prepare_sparse_text("chính sách đổi-trả")
    tokens = prepared.split()
    assert "chính_sách" in tokens
    assert "đổi-trả" in tokens
    assert "chinh" not in tokens
    assert "sach" not in tokens
    assert "doi" not in tokens
    assert "tra" not in tokens
    assert "doitra" not in tokens


def test_prepare_sparse_text_preserves_literal_markdown_csv_and_whitespace():
    md_prepared = prepare_sparse_text("**trước 4 giờ**")
    assert md_prepared == "* * trước 4 giờ * *"

    csv_prepared = prepare_sparse_text("| Z1 |")
    assert csv_prepared == "| z1 |"

    assert prepare_sparse_text("") == ""
    assert prepare_sparse_text("   ") == "   "


class RecordingSparseModel:
    """Recording fake sparse embedding model to verify input arguments."""

    def __init__(self) -> None:
        self.embedded_texts: list[list[str]] = []
        self.query_texts: list[str] = []

    def embed(self, texts: list[str]) -> list[MagicMock]:
        self.embedded_texts.append(list(texts))
        return [MagicMock(indices=[101], values=[1.0]) for _ in texts]

    def query_embed(self, query: str) -> list[MagicMock]:
        self.query_texts.append(query)
        return [MagicMock(indices=[202], values=[1.0])]


def test_default_encoder_constructed_with_disable_stemmer():
    with patch("fastembed.SparseTextEmbedding") as mock_sparse_cls:
        KnowledgeEmbedder(
            endpoint_url="http://fake-embed:8000/v1",
            model_name="fake-model",
            api_key="fake-key",
        )
        mock_sparse_cls.assert_called_once_with("Qdrant/bm25", disable_stemmer=True)


def test_embed_sparse_texts_passes_prepared_text():
    recording_model = RecordingSparseModel()
    embedder = KnowledgeEmbedder(
        endpoint_url="http://fake-embed:8000/v1",
        model_name="fake-model",
        api_key="fake-key",
        sparse_model=recording_model,
    )

    embedder.embed_sparse_texts(["(SP-001).", "miễn phí"])

    assert len(recording_model.embedded_texts) == 1
    assert recording_model.embedded_texts[0] == [
        "( sp_001 ) .",
        "miễn_phí",
    ]


def test_embed_sparse_query_passes_prepared_text_and_returns_sparse_vector():
    recording_model = RecordingSparseModel()
    embedder = KnowledgeEmbedder(
        endpoint_url="http://fake-embed:8000/v1",
        model_name="fake-model",
        api_key="fake-key",
        sparse_model=recording_model,
    )

    vec = embedder.embed_sparse_query("SP-001")

    assert len(recording_model.query_texts) == 1
    assert recording_model.query_texts[0] == "sp_001"
    assert isinstance(vec, SparseVector)
    assert vec.indices == [202]
    assert vec.values == [1.0]


def test_sparse_encoding_sku_atomicity_and_variant_parity():
    embedder = KnowledgeEmbedder(
        endpoint_url="http://fake-embed:8000/v1",
        model_name="fake-model",
        api_key="fake-key",
    )
    sp_dash_doc = embedder.embed_sparse_texts(["SP-001"])[0]
    sp_under_query = embedder.embed_sparse_query("SP_001")
    assert sp_dash_doc.indices
    assert set(sp_dash_doc.indices) == set(sp_under_query.indices)

    bh_doc = embedder.embed_sparse_texts(["BH-06"])[0]
    bh_query = embedder.embed_sparse_query("BH-06")
    digit_only_query = embedder.embed_sparse_query("06")
    ord_query = embedder.embed_sparse_query("ORD-06")
    assert set(bh_doc.indices) == set(bh_query.indices)
    assert set(bh_doc.indices).isdisjoint(set(digit_only_query.indices))
    assert set(bh_doc.indices).isdisjoint(set(ord_query.indices))


def test_sparse_encoding_isolates_compounds_and_hyphen_dropped_skus():
    embedder = KnowledgeEmbedder(
        endpoint_url="http://fake-embed:8000/v1",
        model_name="fake-model",
        api_key="fake-key",
    )
    hoc_phi_doc = embedder.embed_sparse_texts(["học phí"])[0]
    other_phi_query = embedder.embed_sparse_query("miễn phí trả phí")
    assert hoc_phi_doc.indices
    assert set(hoc_phi_doc.indices).isdisjoint(set(other_phi_query.indices))

    sp_dash_doc = embedder.embed_sparse_texts(["SP-001"])[0]
    sp_compact_query = embedder.embed_sparse_query("SP001")
    assert set(sp_dash_doc.indices).isdisjoint(set(sp_compact_query.indices))


def test_embedder_sparse_methods_bypass_slot_gate(monkeypatch: pytest.MonkeyPatch):
    """Verify embed_sparse_texts and embed_sparse_query bypass EmbeddingSlotGate ($E$)."""
    gate_acquired: list[str] = []
    original_acquire_query = EmbeddingSlotGate.acquire_query
    original_acquire_batch = EmbeddingSlotGate.acquire_batch

    def tracking_acquire_query(self: Any) -> None:
        gate_acquired.append("query")
        original_acquire_query(self)

    def tracking_acquire_batch(self: Any) -> None:
        gate_acquired.append("batch")
        original_acquire_batch(self)

    monkeypatch.setattr(EmbeddingSlotGate, "acquire_query", tracking_acquire_query)
    monkeypatch.setattr(EmbeddingSlotGate, "acquire_batch", tracking_acquire_batch)

    embedder = KnowledgeEmbedder(
        endpoint_url="http://fake-embed:8000/v1",
        model_name="fake-model",
        api_key="fake-key",
        sparse_model=RecordingSparseModel(),
    )
    embedder.embed_sparse_texts(["Chính sách BH-06"])
    embedder.embed_sparse_query("BH-06")

    assert gate_acquired == []


def test_embedder_prewarms_vitokenizer_and_handles_concurrent_sparse_cold_start():
    """Verify eager ViTokenizer pre-warming in __init__ and thread-safe cold-start loading.

    ViTokenizer stores its CRF model and compiled regex as class-level singletons, so
    earlier tests leave them warm; resetting twice isolates __init__ pre-warming from
    the subsequent multi-threaded cold-start race.
    """
    from pyvi import ViTokenizer

    # First reset: clear any state warmed by prior tests in the same pytest process.
    ViTokenizer._estimator = None
    ViTokenizer._featurizer = None
    ViTokenizer._patterns = None

    embedder = KnowledgeEmbedder(
        endpoint_url="http://fake-embed:8000/v1",
        model_name="fake-model",
        api_key="fake-key",
    )
    assert ViTokenizer._estimator is not None
    assert ViTokenizer._featurizer is not None
    assert ViTokenizer._patterns is not None

    # Second reset: __init__ just pre-warmed ViTokenizer; wipe again so the 6-thread
    # barrier exercises concurrent cold-start model/regex initialization rather than a warm cache.
    ViTokenizer._estimator = None
    ViTokenizer._featurizer = None
    ViTokenizer._patterns = None

    barrier = threading.Barrier(6)
    doc_results: list[tuple[int, ...]] = []
    query_results: list[tuple[int, ...]] = []
    errors: list[Exception] = []
    result_lock = threading.Lock()

    def worker() -> None:
        try:
            barrier.wait(timeout=5)
            d_vec = embedder.embed_sparse_texts(["Chính sách BH-06 miễn phí."])[0]
            q_vec = embedder.embed_sparse_query("BH-06 miễn phí")
            with result_lock:
                doc_results.append(tuple(d_vec.indices))
                query_results.append(tuple(q_vec.indices))
        except Exception as exc:  # noqa: BLE001  # pragma: no cover - diagnostic capture
            with result_lock:
                errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=15)

    assert errors == []
    assert len(doc_results) == 6
    assert len(set(doc_results)) == 1
    assert len(set(query_results)) == 1


def _make_embeddings_response(
    vectors: list[list[float]],
    *,
    prompt_tokens: int | None = None,
    total_tokens: int | None = None,
) -> SimpleNamespace:
    data = [SimpleNamespace(index=idx, embedding=vec) for idx, vec in enumerate(vectors)]
    usage = (
        SimpleNamespace(prompt_tokens=prompt_tokens, total_tokens=total_tokens)
        if (prompt_tokens is not None or total_tokens is not None)
        else None
    )
    return SimpleNamespace(data=data, usage=usage)


def test_dense_methods_preserve_unsegmented_text_without_underscores():
    recording_model = RecordingSparseModel()
    embedder = KnowledgeEmbedder(
        endpoint_url="http://fake-embed:8000/v1",
        model_name="fake-model",
        api_key="fake-key",
        use_task_prompting=False,
        sparse_model=recording_model,
    )
    mock_client = MagicMock()
    mock_client.embeddings.create.side_effect = [
        _make_embeddings_response([[0.1] * 768], prompt_tokens=10, total_tokens=10),
        _make_embeddings_response([[0.2] * 768], prompt_tokens=5, total_tokens=5),
    ]
    embedder._client = mock_client

    embedder.embed_texts(["Chính sách miễn phí"])
    embedder.embed_query("Chính sách miễn phí")

    assert mock_client.embeddings.create.call_count == 2
    assert mock_client.embeddings.create.call_args_list[0].kwargs == {
        "model": "fake-model",
        "input": ["Chính sách miễn phí"],
    }
    assert mock_client.embeddings.create.call_args_list[1].kwargs == {
        "model": "fake-model",
        "input": ["Chính sách miễn phí"],
    }


def test_embedding_slot_gate_concurrency_never_exceeds_capacity():
    capacity = 2
    gate = EmbeddingSlotGate(capacity=capacity)
    embedder = KnowledgeEmbedder(
        endpoint_url="http://fake-embed:8000/v1",
        model_name="fake-model",
        api_key="fake-key",
        batch_size=2,
        slot_gate=gate,
    )

    current_concurrent = 0
    max_concurrent = 0
    lock = threading.Lock()

    def fake_create(*, model, input):
        nonlocal current_concurrent, max_concurrent
        with lock:
            current_concurrent += 1
            max_concurrent = max(max_concurrent, current_concurrent)
        time.sleep(0.03)
        with lock:
            current_concurrent -= 1
        return _make_embeddings_response([[0.1] * 768 for _ in input])

    mock_client = MagicMock()
    mock_client.embeddings.create.side_effect = fake_create
    embedder._client = mock_client

    threads: list[threading.Thread] = []
    # 3 threads calling embed_texts (each has 4 items -> 2 batches each)
    for _ in range(3):
        t = threading.Thread(
            target=embedder.embed_texts,
            args=(["chunk1", "chunk2", "chunk3", "chunk4"],),
        )
        threads.append(t)
    # 3 threads calling embed_query
    for _ in range(3):
        t = threading.Thread(target=embedder.embed_query, args=("query",))
        threads.append(t)

    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert max_concurrent <= capacity


def test_embed_texts_acquires_and_releases_per_batch():
    gate = EmbeddingSlotGate(capacity=2)
    embedder = KnowledgeEmbedder(
        endpoint_url="http://fake-embed:8000/v1",
        model_name="fake-model",
        api_key="fake-key",
        batch_size=2,
        slot_gate=gate,
    )

    active_counts: list[int] = []

    def fake_create(*, model, input):
        active_counts.append(gate.active)
        return _make_embeddings_response([[0.1] * 768 for _ in input])

    mock_client = MagicMock()
    mock_client.embeddings.create.side_effect = fake_create
    embedder._client = mock_client

    # 4 texts with batch_size 2 means 2 separate batches
    embedder.embed_texts(["a", "b", "c", "d"])

    assert len(active_counts) == 2
    # During concurrent batch execution active stays within [1, capacity]
    assert all(1 <= count <= gate.capacity for count in active_counts)
    # After completion active must be back to 0
    assert gate.active == 0


def test_waiting_embed_query_preempts_queued_embed_texts_batches():
    gate = EmbeddingSlotGate(capacity=1)
    embedder = KnowledgeEmbedder(
        endpoint_url="http://fake-embed:8000/v1",
        model_name="fake-model",
        api_key="fake-key",
        batch_size=1,
        slot_gate=gate,
    )

    execution_order: list[str] = []
    batch1_started = threading.Event()
    release_batch1 = threading.Event()

    def fake_create(*, model, input):
        name = input[0]
        if "batch1" in name:
            batch1_started.set()
            release_batch1.wait(timeout=2.0)
        execution_order.append(name)
        return _make_embeddings_response([[0.1] * 768])

    mock_client = MagicMock()
    mock_client.embeddings.create.side_effect = fake_create
    embedder._client = mock_client

    # Thread 1 starts batch 1 (occupying capacity=1)
    t1 = threading.Thread(target=embedder.embed_texts, args=(["batch1"],))
    t1.start()
    assert batch1_started.wait(timeout=2.0)

    # Thread 2 queues batch 2
    t2 = threading.Thread(target=embedder.embed_texts, args=(["batch2"],))
    t2.start()
    time.sleep(0.02)

    # Thread 3 queues query (high priority: query_waiters > 0)
    t3 = threading.Thread(target=embedder.embed_query, args=("high_priority_query",))
    t3.start()
    time.sleep(0.02)

    # Now release batch 1
    release_batch1.set()
    t1.join()
    t3.join()
    t2.join()

    # Query MUST execute before batch 2!
    assert execution_order == [
        "title: none | text: batch1",
        "task: search result | query: high_priority_query",
        "title: none | text: batch2",
    ]


def test_sparse_methods_do_not_acquire_slot_gate():
    gate = EmbeddingSlotGate(capacity=1)
    embedder = KnowledgeEmbedder(
        endpoint_url="http://fake-embed:8000/v1",
        model_name="fake-model",
        api_key="fake-key",
        slot_gate=gate,
    )

    embedder.embed_sparse_texts(["some text"])
    assert gate.active == 0
    assert gate.query_waiters == 0

    embedder.embed_sparse_query("some query")
    assert gate.active == 0
    assert gate.query_waiters == 0


def test_embedding_slot_gate_blocks_by_sleeping_not_spinlocking():
    gate = EmbeddingSlotGate(capacity=1)
    gate.acquire_batch()

    worker_started = threading.Event()
    worker_finished = threading.Event()

    def blocked_worker():
        worker_started.set()
        with gate.batch_slot():
            pass
        worker_finished.set()

    t = threading.Thread(target=blocked_worker)
    t.start()
    assert worker_started.wait(timeout=2.0)

    # Measure CPU time while the worker thread is blocked waiting
    cpu_start = time.process_time()
    time.sleep(0.1)
    cpu_elapsed = time.process_time() - cpu_start

    # Release the slot and join thread
    gate.release_batch()
    t.join(timeout=2.0)

    assert worker_finished.is_set()
    # If the thread were spinlocking, cpu_elapsed would consume ~0.1s CPU.
    # When sleeping in Condition.wait(), process CPU time remains near 0.
    assert cpu_elapsed < 0.05


def test_embedding_slot_gate_three_waves_schedule():
    capacity = 3
    gate = EmbeddingSlotGate(capacity=capacity)
    task_duration = 1.0

    task_specs = [
        # Wave 1: 3 batch slots
        {"task_id": 0, "wave": 1, "type": "batch"},
        {"task_id": 1, "wave": 1, "type": "batch"},
        {"task_id": 2, "wave": 1, "type": "batch"},
        # Wave 2: 1 batch slot, 2 query slots
        {"task_id": 3, "wave": 2, "type": "batch"},
        {"task_id": 4, "wave": 2, "type": "query"},
        {"task_id": 5, "wave": 2, "type": "query"},
        # Wave 3: 3 query slots
        {"task_id": 6, "wave": 3, "type": "query"},
        {"task_id": 7, "wave": 3, "type": "query"},
        {"task_id": 8, "wave": 3, "type": "query"},
    ]

    records: list[dict] = []
    records_lock = threading.Lock()
    current_concurrent = 0
    max_observed_concurrent = 0
    concurrency_lock = threading.Lock()

    start_wall = time.perf_counter()
    wave1_barrier = threading.Barrier(3 + 1)
    wave2_barrier = threading.Barrier(3 + 1)

    def task_worker(spec: dict) -> None:
        nonlocal current_concurrent, max_observed_concurrent
        slot_cm = gate.query_slot() if spec["type"] == "query" else gate.batch_slot()
        with slot_cm:
            acq = time.perf_counter()
            with concurrency_lock:
                current_concurrent += 1
                max_observed_concurrent = max(max_observed_concurrent, current_concurrent)

            if spec["wave"] == 1:
                wave1_barrier.wait()
            elif spec["wave"] == 2:
                wave2_barrier.wait()

            time.sleep(task_duration)

            with concurrency_lock:
                current_concurrent -= 1

            rel = time.perf_counter()
            with records_lock:
                records.append(
                    {
                        "task_id": spec["task_id"],
                        "wave": spec["wave"],
                        "type": spec["type"],
                        "acquired_at": acq - start_wall,
                        "released_at": rel - start_wall,
                    }
                )

    threads: list[threading.Thread] = []
    # Wave 1
    for spec in task_specs[0:3]:
        t = threading.Thread(target=task_worker, args=(spec,))
        threads.append(t)
        t.start()
    wave1_barrier.wait(timeout=5.0)

    # Wave 2
    for spec in task_specs[3:6]:
        t = threading.Thread(target=task_worker, args=(spec,))
        threads.append(t)
        t.start()
    wave2_barrier.wait(timeout=5.0 + task_duration)

    # Wave 3
    for spec in task_specs[6:9]:
        t = threading.Thread(target=task_worker, args=(spec,))
        threads.append(t)
        t.start()

    for t in threads:
        t.join(timeout=task_duration * 3 + 5.0)

    assert len(records) == 9
    assert max_observed_concurrent <= capacity
    assert gate.active == 0
    assert gate.query_waiters == 0

    wave1_acq = [r["acquired_at"] for r in records if r["wave"] == 1]
    wave2_acq = [r["acquired_at"] for r in records if r["wave"] == 2]
    wave3_acq = [r["acquired_at"] for r in records if r["wave"] == 3]

    assert max(wave1_acq) < min(wave2_acq)
    assert max(wave2_acq) < min(wave3_acq)


def test_embedder_uses_single_layer_retries_and_bounded_attempts(
    monkeypatch: pytest.MonkeyPatch,
):
    """KnowledgeEmbedder sets HTTPTransport(retries=0) and makes at most 1 + max_retries HTTP attempts."""
    transport_retries: list[int | None] = []
    attempts = 0

    def failing_handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        raise httpx.ConnectError("connection refused", request=request)

    def capturing_transport(*args: Any, **kwargs: Any) -> httpx.MockTransport:
        transport_retries.append(kwargs.get("retries"))
        return httpx.MockTransport(failing_handler)

    monkeypatch.setattr(httpx, "HTTPTransport", capturing_transport)
    monkeypatch.setattr("time.sleep", lambda _s: None)

    embedder = KnowledgeEmbedder(
        endpoint_url="http://fake-embed:8000/v1",
        model_name="fake-model",
        api_key="fake-key",
        sparse_model=RecordingSparseModel(),
    )
    try:
        assert transport_retries == [0]
        with pytest.raises((openai.APIConnectionError, httpx.ConnectError)):
            embedder.embed_query("test query")
        # KnowledgeEmbedder enforces single-layer retries: OpenAIEmbeddings max_retries=0,
        # HTTPTransport retries=0, and KnowledgeEmbedder max_retries=3 -> 1 initial + 3 retries = 4 attempts
        assert embedder._client.max_retries == 0
        assert attempts == 1 + embedder.max_retries
        assert attempts == 4
    finally:
        embedder.close()


def test_embedder_close_closes_underlying_http_client():
    """KnowledgeEmbedder.close() cleanly closes the underlying httpx.Client pool."""
    embedder = KnowledgeEmbedder(
        endpoint_url="http://fake-embed:8000/v1",
        model_name="fake-model",
        api_key="fake-key",
        sparse_model=RecordingSparseModel(),
    )
    assert not embedder._http_client.is_closed
    embedder.close()
    assert embedder._http_client.is_closed


def test_embedding_slot_gate_logs_warning_on_slow_wait_without_aborting(
    caplog: pytest.LogCaptureFixture,
):
    """EmbeddingSlotGate keeps queuing without aborting and emits a WARNING past slow-wait threshold."""
    gate = EmbeddingSlotGate(capacity=1, slow_wait_warning_s=0.05)
    gate.acquire_batch()

    acquired = threading.Event()

    def waiter() -> None:
        with gate.query_slot():
            acquired.set()

    with caplog.at_level(logging.WARNING, logger="services.knowledge.embedder"):
        t = threading.Thread(target=waiter)
        t.start()
        time.sleep(0.12)
        assert not acquired.is_set()
        gate.release_batch()
        t.join(timeout=2.0)

    assert acquired.is_set()
    assert gate.active == 0
    assert any(rec.levelno == logging.WARNING and "EmbeddingSlotGate" in rec.message for rec in caplog.records)


def test_embedder_drops_timeout_seconds_parameter_and_keeps_fixed_30s_timeout():
    """Verify KnowledgeEmbedder.__init__ removes timeout_seconds and retains fixed 30.0s HTTP timeout."""
    assert "timeout_seconds" not in inspect.signature(KnowledgeEmbedder.__init__).parameters

    unexpected_kwargs: dict[str, Any] = {"timeout_seconds": 10.0}
    with pytest.raises(TypeError, match="timeout_seconds"):
        KnowledgeEmbedder(
            endpoint_url="http://fake-embed:8000/v1",
            model_name="fake-model",
            api_key="fake-key",
            sparse_model=RecordingSparseModel(),
            **unexpected_kwargs,
        )

    embedder = KnowledgeEmbedder(
        endpoint_url="http://fake-embed:8000/v1",
        model_name="fake-model",
        api_key="fake-key",
        sparse_model=RecordingSparseModel(),
    )
    try:
        assert embedder._http_client.timeout == httpx.Timeout(timeout=30.0, connect=30.0)
    finally:
        embedder.close()


def test_embedder_captures_openai_usage_tokens_cost_and_fails_open(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
):
    """Direct openai.OpenAI SDK captures usage tokens/cost and fails open on telemetry errors."""
    from observability.cost_calculator import calculate_cost
    from observability.tracer import HelpdeskTraceCallbackHandler

    def mock_handler(request: httpx.Request) -> httpx.Response:
        body = request.read().decode("utf-8")
        # Return 2 vectors for embed_texts batch or 1 vector for embed_query
        if '"doc-b"' in body:
            data = [
                {"object": "embedding", "index": 1, "embedding": [0.2] * 768},
                {"object": "embedding", "index": 0, "embedding": [0.1] * 768},
            ]
            usage = {"prompt_tokens": 300, "total_tokens": 300}
        else:
            data = [{"object": "embedding", "index": 0, "embedding": [0.3] * 768}]
            usage = {"prompt_tokens": 120, "total_tokens": 120}
        return httpx.Response(
            status_code=200,
            json={"object": "list", "data": data, "model": "text-embedding-3-small", "usage": usage},
            request=request,
        )

    monkeypatch.setattr(
        httpx,
        "HTTPTransport",
        lambda *_a, **_kw: httpx.MockTransport(mock_handler),
    )

    embedder = KnowledgeEmbedder(
        endpoint_url="http://fake-embed:8000/v1",
        model_name="text-embedding-3-small",
        api_key="fake-key",
        use_task_prompting=False,
        sparse_model=RecordingSparseModel(),
    )
    handler = HelpdeskTraceCallbackHandler(
        workspace_id="ws-emb-cost",
        conversation_id="conv-emb-cost",
        run_id="run-emb-cost",
        base_dir=str(tmp_path),
    )
    try:
        vecs = embedder.embed_texts(["doc-a", "doc-b"], trace_callback=handler)
        # Verify out-of-order response indices are sorted back to [0, 1]
        assert vecs[0][0] == pytest.approx(0.1)
        assert vecs[1][0] == pytest.approx(0.2)

        qvec = embedder.embed_query("query-1", trace_callback=handler)
        assert qvec[0] == pytest.approx(0.3)

        assert len(handler.embedding_calls) == 2
        assert handler.embedding_calls[0]["prompt_tokens"] == 300
        assert handler.embedding_calls[0]["total_tokens"] == 300
        assert handler.embedding_calls[0]["estimated_cost_usd"] == calculate_cost("text-embedding-3-small", 300, 0)
        assert not handler.embedding_calls[0].get("unpriced_model")

        assert handler.embedding_calls[1]["prompt_tokens"] == 120
        assert handler.embedding_calls[1]["total_tokens"] == 120
        assert handler.embedding_calls[1]["estimated_cost_usd"] == calculate_cost("text-embedding-3-small", 120, 0)

        # Handler run totals include embedding tokens & cost
        assert handler.token_usage["prompt_tokens"] == 420
        assert handler.token_usage["total_tokens"] == 420
        assert handler.token_usage["embedding_tokens"] == 420
        expected_total_cost = round(calculate_cost("text-embedding-3-small", 420, 0), 6)
        assert handler.token_usage["estimated_cost_usd"] == expected_total_cost
        assert handler.token_usage["embedding_cost_usd"] == expected_total_cost
        assert handler.token_usage["token_usage_available"] is True

        # Telemetry failure (broken cost calculator + broken trace callback) must fail open
        monkeypatch.setattr(
            "services.knowledge.embedder.calculate_cost_details",
            MagicMock(side_effect=RuntimeError("pricing boom")),
        )

        def broken_callback(_event: dict[str, Any]) -> None:
            raise RuntimeError("callback boom")

        vec_after_telemetry_err = embedder.embed_query("query-fail-open", trace_callback=broken_callback)
        assert len(vec_after_telemetry_err) == 768
    finally:
        embedder.close()


def test_embed_texts_parallel_batches_reach_capacity_and_preserve_order_out_of_order():
    """Regression test: embed_texts runs up to slot_gate.capacity concurrently and preserves input order."""
    gate = EmbeddingSlotGate(capacity=3)
    embedder = KnowledgeEmbedder(
        endpoint_url="http://fake-embed:8000/v1",
        model_name="fake-model",
        api_key="fake-key",
        batch_size=2,
        slot_gate=gate,
        use_task_prompting=False,
    )

    lock = threading.Lock()
    in_flight = 0
    peak_in_flight = 0
    completion_order: list[str] = []
    barrier = threading.Barrier(3, timeout=3.0)

    def fake_create(*, model, input):
        nonlocal in_flight, peak_in_flight
        with lock:
            in_flight += 1
            peak_in_flight = max(peak_in_flight, in_flight)
        # First 3 batches synchronize on barrier to prove true concurrency; fails if sequential
        if input[0] in ("chunk-0", "chunk-2", "chunk-4"):
            barrier.wait()
        # Delay earlier batches longer so later batches finish first (out-of-order completion)
        idx = int(input[0].split("-")[1])
        time.sleep(max(0.0, (6 - idx) * 0.015))
        with lock:
            completion_order.append(input[0])
            in_flight -= 1
        vectors = []
        for item in input:
            chunk_num = int(item.split("-")[1])
            vectors.append([float(chunk_num)] + [0.0] * (768 - 1))
        return _make_embeddings_response(vectors)

    mock_client = MagicMock()
    mock_client.embeddings.create.side_effect = fake_create
    embedder._client = mock_client

    try:
        texts = [f"chunk-{i}" for i in range(8)]
        result = embedder.embed_texts(texts, workspace_id="ws-parallel")
    finally:
        embedder.close()

    assert peak_in_flight == 3
    assert gate.active == 0
    assert len(result) == 8
    assert [int(vec[0]) for vec in result] == list(range(8))
    # Confirm batches actually completed out of order
    assert completion_order != ["chunk-0", "chunk-2", "chunk-4", "chunk-6"]


def test_embedding_slot_gate_round_robin_fairness_across_workspaces():
    """Queued batch waiters rotate round-robin across workspaces without starvation or leaked queues."""
    gate = EmbeddingSlotGate(capacity=1)
    # Occupy the single slot so all subsequent batch waiters enqueue
    gate.acquire_batch(workspace_id="ws-holder")

    grant_order: list[str] = []
    grant_lock = threading.Lock()
    threads: list[threading.Thread] = []

    def _enqueue_and_hold(ws_id: str, label: str, queued_evt: threading.Event) -> None:
        # Signal right before blocking; caller waits until internal queue reflects arrival
        queued_evt.set()
        with gate.batch_slot(workspace_id=ws_id):
            with grant_lock:
                grant_order.append(label)
            time.sleep(0.01)

    def _start_waiter(ws_id: str, label: str, expected_count: int) -> None:
        evt = threading.Event()
        t = threading.Thread(target=_enqueue_and_hold, args=(ws_id, label, evt))
        t.start()
        threads.append(t)
        assert evt.wait(timeout=2.0)
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            with gate._lock:
                if len(gate._batch_waiters.get(ws_id, ())) >= expected_count:
                    return
            time.sleep(0.002)
        raise AssertionError(f"Waiter {label} did not enqueue in time")

    # Workspace A queues 3 batches first, then B queues 2, then C queues 1
    _start_waiter("ws-a", "a1", 1)
    _start_waiter("ws-a", "a2", 2)
    _start_waiter("ws-a", "a3", 3)
    _start_waiter("ws-b", "b1", 1)
    _start_waiter("ws-b", "b2", 2)
    _start_waiter("ws-c", "c1", 1)

    gate.release_batch()
    for t in threads:
        t.join(timeout=5.0)
        assert not t.is_alive()

    # Strict round-robin: A -> B -> C -> A -> B -> A
    assert grant_order == ["a1", "b1", "c1", "a2", "b2", "a3"]
    assert gate.active == 0
    assert not gate._batch_waiters
    assert not gate._ws_waiter_order


def test_embedding_slot_gate_query_preempts_multi_workspace_batch_waiters():
    """Query slot preempts queued batch waiters across multiple workspaces before round-robin resumes."""
    gate = EmbeddingSlotGate(capacity=1)
    gate.acquire_batch(workspace_id="ws-init")

    order: list[str] = []
    lock = threading.Lock()

    def _batch_worker(ws_id: str, tag: str) -> None:
        with gate.batch_slot(workspace_id=ws_id):
            with lock:
                order.append(tag)

    def _query_worker() -> None:
        with gate.query_slot():
            with lock:
                order.append("query")

    t_a = threading.Thread(target=_batch_worker, args=("ws-a", "batch-a"))
    t_b = threading.Thread(target=_batch_worker, args=("ws-b", "batch-b"))
    t_a.start()
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        with gate._lock:
            if "ws-a" in gate._batch_waiters:
                break
        time.sleep(0.002)

    t_b.start()
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        with gate._lock:
            if "ws-b" in gate._batch_waiters:
                break
        time.sleep(0.002)

    t_q = threading.Thread(target=_query_worker)
    t_q.start()
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        with gate._lock:
            if gate.query_waiters == 1:
                break
        time.sleep(0.002)

    gate.release_batch()
    for t in (t_q, t_a, t_b):
        t.join(timeout=5.0)
        assert not t.is_alive()

    assert order == ["query", "batch-a", "batch-b"]
    assert gate.active == 0
    assert not gate._batch_waiters
    assert not gate._ws_waiter_order


def test_embed_texts_partial_batch_failure_cancels_pending_and_releases_slots():
    """When one concurrent batch fails, pending batches are cancelled, slots are freed, and error propagates."""
    gate = EmbeddingSlotGate(capacity=2)
    embedder = KnowledgeEmbedder(
        endpoint_url="http://fake-embed:8000/v1",
        model_name="fake-model",
        api_key="fake-key",
        batch_size=1,
        slot_gate=gate,
        use_task_prompting=False,
        max_retries=0,
    )

    started_inputs: list[str] = []
    lock = threading.Lock()
    batch1_started = threading.Event()
    release_batch1 = threading.Event()

    def fake_create(*, model, input):
        text = input[0]
        with lock:
            started_inputs.append(text)
        if text == "b0":
            batch1_started.wait(timeout=2.0)
            raise RuntimeError("boom on batch 0")
        if text == "b1":
            batch1_started.set()
            release_batch1.wait(timeout=0.15)
        return _make_embeddings_response([[0.1] * 768])

    mock_client = MagicMock()
    mock_client.embeddings.create.side_effect = fake_create
    embedder._client = mock_client

    try:
        with pytest.raises(RuntimeError, match="boom on batch 0"):
            embedder.embed_texts([f"b{i}" for i in range(8)], workspace_id="ws-fail")
    finally:
        release_batch1.set()
        embedder.close()

    # Pending batches should have been cancelled so not all 8 ran
    assert len(started_inputs) < 8
    assert gate.active == 0
    assert not gate._batch_waiters
    assert not gate._ws_waiter_order


def test_embed_texts_and_embed_query_emit_slow_call_warnings(caplog: pytest.LogCaptureFixture):
    """Slow calls exceeding 5.0s emit the exact warning logs for embed_texts and embed_query."""
    embedder = KnowledgeEmbedder(
        endpoint_url="http://fake-embed:8000/v1",
        model_name="fake-model",
        api_key="fake-key",
        batch_size=2,
        use_task_prompting=False,
        max_retries=0,
    )
    mock_client = MagicMock()
    mock_client.embeddings.create.side_effect = [
        _make_embeddings_response([[0.1] * 768, [0.2] * 768]),
        _make_embeddings_response([[0.3] * 768]),
    ]
    embedder._client = mock_client

    # Each call invokes perf_counter twice (start, end): delta = 5.5s
    perf_values = iter([100.0, 105.5, 200.0, 205.5])
    try:
        with (
            patch("services.knowledge.embedder.time.perf_counter", side_effect=perf_values),
            caplog.at_level(logging.WARNING, logger="services.knowledge.embedder"),
        ):
            embedder.embed_texts(["chunk 1", "chunk 2"])
            embedder.embed_query("slow query", task="qa")
    finally:
        embedder.close()

    messages = [record.getMessage() for record in caplog.records]
    assert any(
        "Slow embedding batch (op=embed_texts, target=http://fake-embed:8000/v1, batch_size=2, elapsed_s=5.50)" in m
        for m in messages
    )
    assert any(
        "Slow embedding query (op=embed_query, target=http://fake-embed:8000/v1, task=qa, elapsed_s=5.50)" in m
        for m in messages
    )


def test_sparse_embedding_errors_emit_error_trace_and_propagate():
    """Sparse embedding failures emit error telemetry via trace_callback and re-raise."""

    class _FailingSparseClient:
        model_name = "failing-bm25"

        def embed(self, texts: list[str]):
            raise RuntimeError("sparse batch failed for 0901234567")

        def query_embed(self, query: str):
            raise RuntimeError("sparse query failed for 0901234567")

    embedder = KnowledgeEmbedder(
        endpoint_url="http://fake-embed:8000/v1",
        model_name="fake-model",
        api_key="fake-key",
        sparse_model=_FailingSparseClient(),
        use_task_prompting=False,
    )
    events: list[dict[str, Any]] = []
    try:
        with pytest.raises(RuntimeError, match="sparse batch failed"):
            embedder.embed_sparse_texts(["a", "b"], trace_callback=events.append)
        with pytest.raises(RuntimeError, match="sparse query failed"):
            embedder.embed_sparse_query("q", trace_callback=events.append)
    finally:
        embedder.close()

    assert [e["operation"] for e in events] == ["embed_sparse_texts", "embed_sparse_query"]
    assert all(e["status"] == "error" for e in events)
    assert events[0]["batch_size"] == 2
    assert events[1]["batch_size"] == 1
    assert all(e["model_name"] == "failing-bm25" for e in events)
    assert all("0901234567" not in e["error"] for e in events)
