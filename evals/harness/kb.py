"""Cache one eval namespace per workspace and ingest the real corpus once.

Needs Qdrant + S3 (SeaweedFS) + an embedding endpoint running (backend/compose.yml, variables in deployment.env.example).
If unavailable -> available() returns (False, reason) and the suite records 'not measured'.
"""

from __future__ import annotations

import logging
import os
import uuid
from pathlib import Path
from typing import Any

from evals.harness import config

logger = logging.getLogger(__name__)

_CORPUS_ROOT = Path(
    os.getenv("EVAL_CORPUS_ROOT", config.ROOT / "backend" / "brain" / "synthetic-business-documents")
)
CORPUS_DIRS = {
    "moc-mien-florist": _CORPUS_ROOT / "moc-mien-florist" / "knowledge",
    "iron-viet-fitness": _CORPUS_ROOT / "gym_center" / "knowledge_base",
}

TEXT_SUFFIXES = (".md", ".txt", ".html", ".csv")
BINARY_SUFFIXES = (".pdf", ".xlsx")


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
        self._namespaces: dict[str, str] = {}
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

    def rebuild(self, workspace: str, kb_setup: dict[str, Any] | None = None) -> str:
        """Return the cached namespace for the workspace, ingesting its corpus on first use."""
        if workspace not in self._namespaces:
            corpus = CORPUS_DIRS[workspace]
            if not corpus.is_dir():
                raise RuntimeError(f"UC-02 corpus directory not found: {corpus}")
            ns = f"eval-{self.run}-{workspace}"
            self._ingest(workspace, ns, corpus)
            self._namespaces[workspace] = ns
        return self._namespaces[workspace]

    def _ingest(self, workspace: str, ns: str, corpus: Path) -> None:
        from services.knowledge.schemas import IngestionStatus

        pipe = self._pipe()
        pipe.vector_store.ensure_collection_exists(ns)
        texts: dict[str, str] = {}
        for path in sorted(corpus.iterdir()):
            suffix = path.suffix.lower()
            if suffix in TEXT_SUFFIXES:
                text = path.read_text(encoding="utf-8")
            elif suffix in BINARY_SUFFIXES:
                text = _binary_text(path)
            else:
                continue
            status = pipe.ingest(path, ns, actor="eval", ingestion_root=corpus)
            if status.status not in (IngestionStatus.ACTIVE, IngestionStatus.UNCHANGED):
                raise RuntimeError(
                    f"UC-02 ingestion failed for {path.name}: {status.status} ({status.error})"
                )
            texts[status.doc_id] = text
        self._texts[ns] = texts

    def doc_ids(self, ns: str) -> set[str]:
        return set(self._texts.get(ns, {}))

    def doc_texts(self, ns: str) -> dict[str, str]:
        return self._texts.get(ns, {})

    def close(self) -> None:
        """Delete the Qdrant collection and every S3 object for each eval namespace."""
        if self._pipeline is None:
            return
        for ns in self._namespaces.values():
            self._delete_storage(ns)
            self._texts.pop(ns, None)
        self._namespaces.clear()

    def _delete_storage(self, ns: str) -> None:
        pipe = self._pipe()
        try:
            collection = pipe.vector_store.get_workspace_collection_name(ns)
            pipe.vector_store._client.delete_collection(collection)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "KBReset cleanup failed for Qdrant namespace '%s': %s",
                ns,
                exc,
            )
        try:
            store = pipe.document_store
            bucket = store.get_workspace_bucket(ns)
            paginator = store._s3.get_paginator("list_objects_v2")
            for page in paginator.paginate(Bucket=bucket):
                keys = [{"Key": item["Key"]} for item in page.get("Contents", [])]
                if keys:
                    store._s3.delete_objects(Bucket=bucket, Delete={"Objects": keys})
            store._s3.delete_bucket(Bucket=bucket)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "KBReset cleanup failed for S3 namespace '%s': %s",
                ns,
                exc,
            )