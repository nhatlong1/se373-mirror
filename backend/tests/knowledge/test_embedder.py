"""Tests for KnowledgeEmbedder and sparse text preparation."""

import inspect
import logging
import threading
import time
import unicodedata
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
    mock_client.embed_documents.return_value = [[0.1] * 768]
    mock_client.embed_query.return_value = [0.2] * 768
    embedder._client = mock_client

    embedder.embed_texts(["Chính sách miễn phí"])
    embedder.embed_query("Chính sách miễn phí")

    mock_client.embed_documents.assert_called_once_with(["Chính sách miễn phí"])
    mock_client.embed_query.assert_called_once_with("Chính sách miễn phí")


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

    def fake_embed_documents(batch):
        nonlocal current_concurrent, max_concurrent
        with lock:
            current_concurrent += 1
            max_concurrent = max(max_concurrent, current_concurrent)
        time.sleep(0.03)
        with lock:
            current_concurrent -= 1
        return [[0.1] * 768 for _ in batch]

    def fake_embed_query(query):
        nonlocal current_concurrent, max_concurrent
        with lock:
            current_concurrent += 1
            max_concurrent = max(max_concurrent, current_concurrent)
        time.sleep(0.03)
        with lock:
            current_concurrent -= 1
        return [0.1] * 768

    mock_client = MagicMock()
    mock_client.embed_documents.side_effect = fake_embed_documents
    mock_client.embed_query.side_effect = fake_embed_query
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

    def fake_embed_documents(batch):
        active_counts.append(gate.active)
        return [[0.1] * 768 for _ in batch]

    mock_client = MagicMock()
    mock_client.embed_documents.side_effect = fake_embed_documents
    embedder._client = mock_client

    # 4 texts with batch_size 2 means 2 separate batches
    embedder.embed_texts(["a", "b", "c", "d"])

    assert len(active_counts) == 2
    # During batch execution active was 1
    assert active_counts == [1, 1]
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

    def fake_embed_documents(batch):
        name = batch[0]
        if "batch1" in name:
            batch1_started.set()
            release_batch1.wait(timeout=2.0)
        execution_order.append(name)
        return [[0.1] * 768]

    def fake_embed_query(query):
        execution_order.append(query)
        return [0.1] * 768

    mock_client = MagicMock()
    mock_client.embed_documents.side_effect = fake_embed_documents
    mock_client.embed_query.side_effect = fake_embed_query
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
