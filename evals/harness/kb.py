"""Rebuild the knowledge base before each case (dedicated namespace `eval-<run>-<workspace>`, never touching the real collections).

Needs Qdrant + S3 (SeaweedFS) + an embedding endpoint running (backend/compose.yml, variables in deployment.env.example).
If unavailable -> available() returns (False, reason) and the suite records 'not measured'.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import uuid
from pathlib import Path
from typing import Any

from evals.harness import config

CORPUS_DIRS = {ws: config.ROOT / "data" / ws for ws in config.WORKSPACES}  # tài liệu chuẩn của workspace (xem backend/scripts/ingest_synthetic_docs.py)


TEXT_SUFFIXES = (".md", ".txt", ".html", ".csv")
BINARY_SUFFIXES = (".pdf", ".xlsx")
INACTIVE = {"superseded", "expired", "retracted", "inactive"}


def _with_frontmatter(doc: dict[str, Any]) -> str:
    """A fixture with title / status (superseded = expired) -> written as frontmatter so the pipeline can read it."""
    meta = {k: doc[k] for k in ("title", "status", "valid_until") if doc.get(k)}
    if not meta:
        return doc["content"]
    lines = "\n".join(f"{k}: {json.dumps(str(v), ensure_ascii=False)}" for k, v in meta.items())
    return f"---\n{lines}\n---\n{doc['content']}"


def _binary_text(path: Path) -> str:
    try:
        from services.knowledge.normalizer import DocumentNormalizer

        n = DocumentNormalizer()
        if path.suffix.lower() == ".pdf":
            return n.normalize_pdf(path)
        return "\n".join(text for _, text in n.normalize_xlsx(path))
    except Exception:  # noqa: BLE001
        return ""


class KBReset:
    def __init__(self) -> None:
        self.run = uuid.uuid4().hex[:6]
        self._texts: dict[str, dict[str, str]] = {}
        self._pipeline = None

    def available(self) -> tuple[bool, str]:
        missing = [v for v in ("QDRANT_URL", "QDRANT_API_KEY", "FS_S3_ENDPOINT") if not os.getenv(v)]
        if missing:
            return False, f"thiếu biến môi trường hạ tầng KB: {', '.join(missing)}"
        return True, ""

    def _pipe(self):
        if self._pipeline is None:
            from services.knowledge.pipeline import IngestionPipeline

            self._pipeline = IngestionPipeline()
        return self._pipeline

    def rebuild(self, workspace: str, kb_setup: dict[str, Any] | None) -> str:
        """Create a clean namespace, load the standard documents (if base_corpus) + fixture documents, apply reindex_edit. Returns the namespace."""
        setup = kb_setup or {"base_corpus": True}
        ns = re.sub(r"[^a-zA-Z0-9_-]", "-", f"eval-{self.run}-{workspace}-{uuid.uuid4().hex[:4]}")
        pipe = self._pipe()
        pipe.vector_store.ensure_collection_exists(ns)
        texts: dict[str, str] = {}
        with tempfile.TemporaryDirectory() as tmp:
            docs: dict[str, str | bytes] = {}
            if setup.get("base_corpus", True) and CORPUS_DIRS[workspace].exists():
                for f in sorted(CORPUS_DIRS[workspace].iterdir()):
                    suffix = f.suffix.lower()
                    if suffix in TEXT_SUFFIXES:
                        docs[f.name] = f.read_text(encoding="utf-8")
                    elif suffix in BINARY_SUFFIXES:  # PDF / XLSX: nạp nguyên file, văn bản đối chiếu lấy từ normalizer
                        docs[f.name] = f.read_bytes()
            for d in setup.get("fixture_docs", []):
                docs[d["doc_id"] + ".md"] = _with_frontmatter(d)
            for name, content in docs.items():
                path = Path(tmp) / name
                if isinstance(content, bytes):
                    path.write_bytes(content)
                    texts[name] = _binary_text(path)
                else:
                    path.write_text(content, encoding="utf-8")
                    texts[name] = content
                pipe.ingest_file(path, ns, actor="eval")
            edit = setup.get("reindex_edit")
            if edit:  # sửa tài liệu rồi index lại ĐÚNG 1 lần
                path = Path(tmp) / (edit["doc_id"] + ".md")
                path.write_text(edit["content"], encoding="utf-8")
                pipe.ingest_file(path, ns, actor="eval")
                texts[edit["doc_id"] + ".md"] = edit["content"]
        self._texts[ns] = texts
        return ns

    def doc_ids(self, ns: str) -> set[str]:
        return set(self._texts.get(ns, {}))

    def doc_texts(self, ns: str) -> dict[str, str]:
        return self._texts.get(ns, {})

    def teardown(self, ns: str) -> None:
        try:
            self._pipe().vector_store._client.delete_collection(self._pipe().vector_store.get_workspace_collection_name(ns))
        except Exception:  # noqa: BLE001, S110
            pass
        self._texts.pop(ns, None)
