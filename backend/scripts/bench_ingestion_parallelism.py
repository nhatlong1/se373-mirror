"""Before-and-after benchmark harness for parallel dense embedding, overlapped sparse encoding, and pipelined Qdrant.

Measures sequential baseline vs optimized wall-clock latency, peak EmbeddingSlotGate
utilization, and Qdrant wait=True counts across 32, 100, 200, 500, and 1,000 chunks.

Usage:
    cd backend && uv run python scripts/bench_ingestion_parallelism.py
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable
from types import SimpleNamespace
from unittest.mock import MagicMock

from services.knowledge.embedder import EmbeddingSlotGate, KnowledgeEmbedder
from services.knowledge.pipeline import IngestionPipeline
from services.knowledge.schemas import ChunkMetadata, DocType, ProcessedChunk, SparseVector
from services.knowledge.vector_store import VectorStore

CHUNK_COUNTS = (32, 100, 200, 500, 1000)
DENSE_BATCH_SIZE = 32
QDRANT_BATCH_SIZE = 50
EMBEDDING_LIMIT = 2

# Synthetic RPC/CPU latencies matching the 10ms RPC reference model:
# At 500 chunks: 16 dense batches (10ms each) + 10 Qdrant batches (10ms wait=True vs 2ms wait=False)
# + sparse BM25 (~60ms at 500 chunks).
DENSE_RPC_SECONDS = 0.010
QDRANT_WAIT_TRUE_SECONDS = 0.010
QDRANT_WAIT_FALSE_SECONDS = 0.002
SPARSE_PER_CHUNK_SECONDS = 0.00012  # 60ms at 500 chunks


def _ensure_offline_settings_env() -> None:
    """Populate safe offline defaults so Settings validation succeeds when run standalone."""
    for env_key, env_val in (
        ("OPENAI_API_KEY", "bench-key"),  # pragma: allowlist secret
        ("OPENAI_BASE_URL", "http://127.0.0.1:8000/v1"),
        ("QDRANT_URL", "http://127.0.0.1:6333"),
        ("QDRANT_API_KEY", "bench-qdrant-key"),  # pragma: allowlist secret
        ("FS_S3_ENDPOINT", "http://127.0.0.1:8333"),
        ("SEAWEEDFS_ACCESS_KEY", "bench-access"),
        ("SEAWEEDFS_SECRET_KEY", "bench-secret"),  # pragma: allowlist secret
        ("EMBEDDING_ENDPOINT", "http://127.0.0.1:8001/v1"),
        ("EMBEDDING_MODEL", "text-embedding-3-small"),
        ("MODEL_ID", "bench-llm-model"),
    ):
        os.environ.setdefault(env_key, env_val)


def _make_chunks(count: int) -> list[ProcessedChunk]:
    return [
        ProcessedChunk(
            chunk_id=f"bench-doc::chunk-{i}",
            text=f"Section {i}\n\nBenchmark chunk content number {i}.",
            metadata=ChunkMetadata(
                doc_id="bench.md",
                content_sha256="bench-sha",
                version=1,
                title="Benchmark Doc",
                doc_type=DocType.MARKDOWN,
                location=f"Section {i}",
                heading_path=[f"Section {i}"],
                chunk_index=i,
                chunk_count=count,
                embedding_model="",
                indexed_at="",
                page_content=f"Benchmark chunk content number {i}.",
                index_generation="bench-gen",
            ),
        )
        for i in range(count)
    ]


def _make_embeddings_response(count: int) -> SimpleNamespace:
    return SimpleNamespace(
        data=[SimpleNamespace(index=i, embedding=[0.1] * 768) for i in range(count)],
        usage=SimpleNamespace(prompt_tokens=count * 10, total_tokens=count * 10),
    )


def _build_bench_embedder(capacity: int) -> tuple[KnowledgeEmbedder, EmbeddingSlotGate, Callable[[], int]]:
    """Construct a KnowledgeEmbedder backed by synthetic RPC timing and peak-slot tracking."""
    gate = EmbeddingSlotGate(capacity=capacity)
    peak_slots = 0
    slot_lock = threading.Lock()

    fake_sparse = MagicMock()
    fake_sparse.model_name = "bench-bm25"

    embedder = KnowledgeEmbedder(
        endpoint_url="http://fake-embed:8000/v1",
        model_name="text-embedding-3-small",
        api_key="fake-key",  # pragma: allowlist secret
        batch_size=DENSE_BATCH_SIZE,
        sparse_model=fake_sparse,
        slot_gate=gate,
        use_task_prompting=False,
        max_retries=0,
    )

    def _fake_dense_create(*, model: str, input: list[str]) -> SimpleNamespace:  # noqa: A002
        nonlocal peak_slots
        with slot_lock:
            peak_slots = max(peak_slots, gate.active)
        time.sleep(DENSE_RPC_SECONDS)
        return _make_embeddings_response(len(input))

    embedder._client = MagicMock()
    embedder._client.embeddings.create.side_effect = _fake_dense_create
    embedder.embed_sparse_texts = MagicMock(
        side_effect=lambda texts, **kwargs: (
            time.sleep(len(texts) * SPARSE_PER_CHUNK_SECONDS),
            [SparseVector(indices=[1], values=[1.0]) for _ in texts],
        )[1]
    )
    return embedder, gate, lambda: peak_slots


def _run_sequential_baseline(chunk_count: int) -> dict[str, float | int]:
    """Run apples-to-apples pre-optimization sequential path (capacity=1, sequential sparse, wait=True per batch)."""
    embedder, _, get_peak_slots = _build_bench_embedder(capacity=1)
    wait_true_count = 0

    def _fake_qdrant_upsert(*, collection_name: str, points: list[object], wait: bool, timeout: int) -> None:
        nonlocal wait_true_count
        wait_true_count += 1
        time.sleep(QDRANT_WAIT_TRUE_SECONDS)

    mock_qdrant = MagicMock()
    mock_qdrant.collection_exists.return_value = True
    mock_qdrant.upsert.side_effect = _fake_qdrant_upsert
    vector_store = VectorStore(client=mock_qdrant)
    chunks = _make_chunks(chunk_count)
    texts = [c.text for c in chunks]

    try:
        t0 = time.perf_counter()
        dense = embedder.embed_texts(texts, workspace_id="ws-bench")
        sparse = embedder.embed_sparse_texts(texts)
        for chunk, emb, sp in zip(chunks, dense, sparse, strict=True):
            chunk.embedding = emb
            chunk.sparse_embedding = sp
        upserted = vector_store.upsert_chunks("ws-bench", chunks, batch_size=QDRANT_BATCH_SIZE, staging=True)
        assert upserted == chunk_count
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
    finally:
        embedder.close()

    return {
        "latency_ms": elapsed_ms,
        "peak_slots": get_peak_slots(),
        "wait_true_count": wait_true_count,
    }


def _run_optimized(chunk_count: int) -> dict[str, float | int]:
    """Run the real KnowledgeEmbedder, IngestionPipeline._embed_chunks, and VectorStore.upsert_chunks."""
    embedder, _, get_peak_slots = _build_bench_embedder(capacity=EMBEDDING_LIMIT)
    wait_true_count = 0

    def _fake_qdrant_upsert(*, collection_name: str, points: list[object], wait: bool, timeout: int) -> None:
        nonlocal wait_true_count
        if wait:
            wait_true_count += 1
            time.sleep(QDRANT_WAIT_TRUE_SECONDS)
        else:
            time.sleep(QDRANT_WAIT_FALSE_SECONDS)

    mock_qdrant = MagicMock()
    mock_qdrant.collection_exists.return_value = True
    mock_qdrant.upsert.side_effect = _fake_qdrant_upsert
    vector_store = VectorStore(client=mock_qdrant)

    pipeline = IngestionPipeline(
        embedder=embedder,
        document_store=MagicMock(),
        vector_store=vector_store,
    )
    chunks = _make_chunks(chunk_count)

    try:
        t0 = time.perf_counter()
        err = pipeline._embed_chunks("bench.md", chunks, reporter=None, workspace_id="ws-bench")
        assert err is None, f"Embedding failed: {err}"
        upserted = vector_store.upsert_chunks("ws-bench", chunks, batch_size=QDRANT_BATCH_SIZE, staging=True)
        assert upserted == chunk_count
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
    finally:
        embedder.close()

    return {
        "latency_ms": elapsed_ms,
        "peak_slots": get_peak_slots(),
        "wait_true_count": wait_true_count,
    }


def main() -> None:
    """Run before-and-after benchmark across chunk sizes and print summary table."""
    _ensure_offline_settings_env()
    print(
        f"{'Chunks':>8} | {'Baseline (ms)':>13} | {'Optimized (ms)':>14} | {'Speedup':>8} | "
        f"{'Peak Slots':>10} | {'wait=True (Base->Opt)':>21}"
    )
    print("-" * 88)
    for count in CHUNK_COUNTS:
        base = _run_sequential_baseline(count)
        opt = _run_optimized(count)
        speedup = float(base["latency_ms"]) / float(opt["latency_ms"])
        print(
            f"{count:>8} | {base['latency_ms']:>13.1f} | {opt['latency_ms']:>14.1f} | {speedup:>7.2f}x | "
            f"{int(opt['peak_slots']):>10} | {int(base['wait_true_count']):>8} -> {int(opt['wait_true_count']):<9}"
        )


if __name__ == "__main__":
    main()
