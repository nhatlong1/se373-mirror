"""Check UC-02 against the real infrastructure (Qdrant + SeaweedFS + embedding + LLM). READ-ONLY: writes nothing to the servers.

Run from the backend folder:   uv run python scripts/check_uc02_live.py
Option: --no-llm  (retrieval only, no tokens spent)

Prints: number of documents / vectors per workspace, top-5 retrieval results (dense / BM25 scores) for a few
sample questions, and the agent's answer + citations. Paste the whole output to the reviewer to tune KB_MIN_*.
"""

import argparse
import socket
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import dotenv

dotenv.load_dotenv(ROOT.parent / ".env")

WORKSPACES = ("moc-mien-florist", "iron-viet-fitness")
QUESTIONS = {
    "moc-mien-florist": [
        ("trong kho", "Bó Nắng Sớm bên shop giá bao nhiêu vậy ạ?"),
        (
            "trong kho",
            "Còn 20 ngày nữa là tới sự kiện, huỷ hợp đồng thì được hoàn bao nhiêu phần trăm cọc?",
        ),
        ("trong kho", "Cửa hàng chính của Mộc Miên ở đâu vậy shop?"),
        ("ngoài kho", "Mộc Miên có chi nhánh ở Hà Nội không?"),
        ("ngoài kho", "Hôm nay giá vàng SJC bao nhiêu vậy bạn?"),
        ("workspace kia", "Giá gói PT 1 kèm 1 bên Iron Việt Fitness là bao nhiêu?"),
    ],
    "iron-viet-fitness": [
        ("trong kho", "Huỷ buổi PT trước bao lâu thì miễn phí?"),
        ("trong kho", "Chi nhánh Quận 7 của Iron Việt nằm ở đường nào?"),
        ("ngoài kho", "Lương cơ bản của PT ở Iron Việt là bao nhiêu?"),
        ("workspace kia", "Bó hoa cô dâu bên Mộc Miên Florist giá bao nhiêu?"),
    ],
}


def fmt(x):
    return "  -  " if x is None else f"{x:5.2f}"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-llm", action="store_true")
    args = ap.parse_args()

    import os

    from agents.uc02_faq.agent import FaqAgent, _shared_kb_clients
    from services.knowledge.document_store import DocumentStore
    from services.knowledge.retriever import KnowledgeRetriever

    print("=" * 30, "0. KẾT NỐI", "=" * 30)
    down = []
    for var in (
        "QDRANT_URL",
        "FS_S3_ENDPOINT",
        "EMBEDDING_ENDPOINT",
        "OPENAI_BASE_URL",
    ):
        u = urlparse(os.getenv(var, ""))
        try:
            socket.create_connection((u.hostname, u.port or 80), timeout=3).close()
            print(f"  OK    {var} -> {u.hostname}:{u.port}")
        except Exception as e:  # noqa: BLE001
            down.append(var)
            print(f"  LỖI   {var} -> {u.hostname}:{u.port} ({type(e).__name__})")
    if {"QDRANT_URL", "EMBEDDING_ENDPOINT"} & set(down):
        print(
            "\nChưa kết nối được Qdrant / embedding: mở tunnel hoặc sửa URL trong .env rồi chạy lại."
        )
        return

    vs, emb = _shared_kb_clients()
    print("=" * 30, "1. KHO TRI THỨC", "=" * 30)
    for ws in WORKSPACES:
        try:
            print(f"[{ws}] Qdrant points: {vs.get_collection_point_count(ws)}")
        except Exception as e:  # noqa: BLE001
            print(f"[{ws}] Qdrant LỖI: {type(e).__name__}: {str(e)[:150]}")
        try:
            docs = DocumentStore().get_index(ws).documents
            states = {}
            for d in docs:
                states[d.state.value] = states.get(d.state.value, 0) + 1
            print(f"[{ws}] S3 tài liệu: {len(docs)} {states}")
            for d in docs:
                print(f"     - {d.doc_id} ({d.state.value}, v{d.active_version})")
        except Exception as e:  # noqa: BLE001
            print(f"[{ws}] S3 LỖI: {type(e).__name__}: {str(e)[:150]}")

    print("\n" + "=" * 30, "1b. ĐO TỪNG BƯỚC (1 câu hỏi)", "=" * 30)
    from qdrant_client import models

    ws, q = "moc-mien-florist", "Bó Nắng Sớm giá bao nhiêu"
    col = vs.get_workspace_collection_name(ws)
    steps = {}

    def step(name, fn):
        t = time.perf_counter()
        try:
            out = fn()
            print(f"  {name:<28} {1000 * (time.perf_counter() - t):7.0f} ms  OK")
            steps[name] = out
            return out
        except Exception as e:  # noqa: BLE001
            print(
                f"  {name:<28} {1000 * (time.perf_counter() - t):7.0f} ms  LỖI {type(e).__name__}: {str(e)[:200]}"
            )
            return None

    dense = step("embed dense (8980)", lambda: emb.embed_query(q))
    sparse = step("embed BM25 (local)", lambda: emb.embed_sparse_query(q))
    step("collection_exists", lambda: vs._client.collection_exists(col))
    info = step("get_collection", lambda: vs._client.get_collection(col))
    if info is not None:
        print(
            f"     status={info.status} indexed_vectors={info.indexed_vectors_count} config.vectors={list((info.config.params.vectors or {}).keys())}"
            f" sparse={list((info.config.params.sparse_vectors or {}).keys())}"
        )
    if dense is not None:
        print(f"     dense dim={len(dense)}")
        step(
            "query dense",
            lambda: vs._client.query_points(
                col, query=dense, using="dense", limit=5, with_payload=False
            ),
        )
        step(
            "search cũ (/search) dense",
            lambda: vs._client.search(col, query_vector=("dense", dense), limit=5),
        )
    if sparse is not None:
        print(f"     sparse nnz={len(sparse.indices)}")
        step(
            "query sparse",
            lambda: vs._client.query_points(
                col,
                query=models.SparseVector(indices=sparse.indices, values=sparse.values),
                using="sparse",
                limit=5,
                with_payload=False,
            ),
        )
    step("đọc index S3 (blocked docs)", lambda: DocumentStore().get_index(ws))

    print("\n" + "=" * 30, "2. TRUY XUẤT + TRẢ LỜI", "=" * 30)
    for ws, qs in QUESTIONS.items():
        r = KnowledgeRetriever(vector_store=vs, embedder=emb)
        agent = FaqAgent(ws, retriever=r)
        for kind, q in qs:
            print(f"\n[{ws}] ({kind}) {q}")
            t = time.perf_counter()
            try:
                hits = r.query(ws, q, top_k=5)
            except Exception as e:  # noqa: BLE001
                print(f"  TRUY XUẤT LỖI: {type(e).__name__}: {str(e)[:150]}")
                continue
            best_similarity = max((h.similarity or 0 for h in hits.chunks), default=0.0)
            print(
                f"  truy xuất {1000 * (time.perf_counter() - t):.0f} ms | relevant={len(hits.chunks)} | max similarity={fmt(best_similarity)}"
                f" (ngưỡng dense {hits.relevance_threshold})"
            )
            for h in hits.chunks:
                print(
                    f"\tdense {fmt(h.similarity)} rrf {fmt(h.fused_rank)}  {h.chunk_metadata.doc_id} :: {h.chunk_metadata.location[:60]}"
                )
            if args.no_llm:
                continue
            out = agent.answer(q, [])
            print(
                f"  -> [{out.get('reason') or 'answered'}, {out.get('latency_ms')} ms, lần {out.get('attempts')}] {out['reply']}"
            )
            for c in out["citations"]:
                print(
                    f'     trích: {c["doc_id"]} · {c["section"][:50]} | "{c["quote"][:100]}"'
                )
            if out.get("flagged"):
                print(f"     gắn cờ injection: {len(out['flagged'])} đoạn")


if __name__ == "__main__":
    main()
