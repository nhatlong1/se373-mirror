"""Reuse the pre-indexed workspace collections; clone only when a case needs isolation.

Read-only cases run directly against ``ws-<workspace>``, so nothing is copied.
Cases with ``setup.kb`` get an isolated namespace: cloned from the real workspace
when ``base_corpus`` is true, empty otherwise. Only namespaces created here are
deleted at teardown; the real workspace is never written to.

Needs Qdrant + S3 (SeaweedFS) with ``ws-moc-mien-florist`` and
``ws-iron-viet-fitness`` already indexed. If unavailable -> available() returns
(False, reason) and the suite records 'not measured'.
"""

from __future__ import annotations

import logging
import os
import tempfile
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from evals.harness import config
from evals.schemas import KBSetup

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
SUPPORTED_FIXTURE_SUFFIXES = (".md", ".markdown", ".html", ".pdf", ".csv", ".xlsx", ".txt")
CLONE_WORKERS = 8


class KBSetupBlockedError(RuntimeError):
    """Raised when a KB lifecycle step returns a non-ready DocumentIngestionStatus."""

    def __init__(
        self,
        *,
        namespace: str,
        step: str,
        status: Any,
        statuses: list[Any],
    ) -> None:
        self.namespace = namespace
        self.step = step
        self.status = status
        self.statuses = list(statuses)
        super().__init__(
            f"KB setup blocked at {step} for '{status.doc_id}' in '{namespace}': "
            f"{status.status} ({status.error})"
        )


def _fixture_relpath(doc_id: str) -> str:
    """Return a relative POSIX path with a pipeline-supported suffix."""
    clean = doc_id.strip().lstrip("/")
    if Path(clean).suffix.lower() in SUPPORTED_FIXTURE_SUFFIXES:
        return clean
    return f"{clean}.md"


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
        self._all_namespaces: list[str] = []  # namespaces created by this run
        self._texts: dict[str, dict[str, str]] = {}
        self._statuses: dict[str, list[Any]] = {}
        self._pipeline = None

    def available(self) -> tuple[bool, str]:
        missing = [v for v in ("QDRANT_URL", "QDRANT_API_KEY", "FS_S3_ENDPOINT") if not os.getenv(v)]
        if missing:
            return False, f"thiếu biến môi trường hạ tầng KB: {', '.join(missing)}"
        try:
            pipe = self._pipe()
            for ws in config.WORKSPACES:
                collection = pipe.vector_store.get_workspace_collection_name(ws)
                if not pipe.document_store.is_bucket_exists(ws):
                    return False, f"thiếu bucket ws-{ws} (chưa nạp kho)"
                if not pipe.vector_store.client.collection_exists(collection):
                    return False, f"thiếu collection {collection} (chưa index)"
        except Exception as exc:  # noqa: BLE001
            return False, f"không kết nối được kho tri thức: {type(exc).__name__}: {exc}"
        return True, ""

    def _pipe(self):
        if self._pipeline is None:
            from services.knowledge.pipeline import IngestionPipeline

            self._pipeline = IngestionPipeline()
        return self._pipeline

    def _register_namespace(self, ns: str) -> None:
        if ns not in self._all_namespaces:
            self._all_namespaces.append(ns)

    def _corpus_texts(self, workspace: str) -> dict[str, str]:
        """Text of the standard corpus, keyed by doc_id (file name)."""
        corpus = CORPUS_DIRS[workspace]
        if not corpus.is_dir():
            raise RuntimeError(f"UC-02 corpus directory not found: {corpus}")
        texts: dict[str, str] = {}
        for path in sorted(corpus.iterdir()):
            suffix = path.suffix.lower()
            if suffix in TEXT_SUFFIXES:
                texts[path.name] = path.read_text(encoding="utf-8")
            elif suffix in BINARY_SUFFIXES:
                texts[path.name] = _binary_text(path)
        return texts

    def _clone(self, workspace: str, ns: str) -> None:
        """Clone the real bucket + collection of `workspace` into `ns`."""
        pipe = self._pipe()
        src_bucket = pipe.document_store.get_workspace_bucket(workspace)
        dst_bucket = pipe.document_store.ensure_bucket_exists(ns)
        self._copy_bucket(src_bucket, dst_bucket)
        pipe.vector_store.ensure_collection_exists(ns)
        self._copy_points(workspace, ns)

    def _copy_bucket(self, src: str, dst: str) -> None:
        s3 = self._pipe().document_store._s3
        keys: list[str] = []
        token = None
        while True:
            kwargs: dict[str, Any] = {"Bucket": src, "MaxKeys": 1000}
            if token:
                kwargs["ContinuationToken"] = token
            page = s3.list_objects_v2(**kwargs)
            keys += [o["Key"] for o in page.get("Contents", [])]
            if not page.get("IsTruncated"):
                break
            token = page.get("NextContinuationToken")

        def copy(key: str) -> None:
            s3.copy_object(Bucket=dst, Key=key, CopySource={"Bucket": src, "Key": key})

        with ThreadPoolExecutor(max_workers=CLONE_WORKERS) as pool:
            list(pool.map(copy, keys))

    def _copy_points(self, workspace: str, ns: str) -> None:
        from qdrant_client.http import models

        pipe = self._pipe()
        client = pipe.vector_store.client
        src = pipe.vector_store.get_workspace_collection_name(workspace)
        dst = pipe.vector_store.get_workspace_collection_name(ns)
        active = models.Filter(
            must_not=[models.FieldCondition(key="is_staging", match=models.MatchValue(value=True))]
        )
        offset = None
        while True:
            points, offset = client.scroll(
                collection_name=src,
                scroll_filter=active,
                limit=256,
                offset=offset,
                with_payload=True,
                with_vectors=True,
            )
            if points:
                client.upsert(
                    collection_name=dst,
                    points=[models.PointStruct(id=p.id, vector=p.vector, payload=p.payload) for p in points],
                    wait=True,
                )
            if offset is None:
                break

    def rebuild(
        self,
        workspace: str,
        kb_setup: dict[str, Any] | KBSetup | None = None,
        *,
        verify_reindex: bool = False,
    ) -> str:
        """Return a ready namespace for the workspace.

        No setup -> the real pre-indexed workspace (read-only). Setup -> an
        isolated namespace, cloned from the workspace when base_corpus is true.
        """
        if kb_setup is None:
            if workspace not in self._namespaces:
                self._texts[workspace] = self._corpus_texts(workspace)
                self._namespaces[workspace] = workspace
            return self._namespaces[workspace]

        setup = KBSetup.model_validate(kb_setup)
        ns = f"eval-{self.run}-{workspace}-{uuid.uuid4().hex[:6]}"
        self._register_namespace(ns)
        pipe = self._pipe()
        if setup.base_corpus:
            self._clone(workspace, ns)
            texts = self._corpus_texts(workspace)
        else:
            pipe.vector_store.ensure_collection_exists(ns)
            pipe.document_store.ensure_bucket_exists(ns)
            texts = {}
        self._apply_fixtures(ns, setup, texts, verify_reindex=verify_reindex)
        self._texts[ns] = texts
        return ns

    def _apply_fixtures(
        self,
        ns: str,
        setup: KBSetup,
        texts: dict[str, str],
        *,
        verify_reindex: bool = False,
    ) -> None:
        """Ingest fixture documents, retract superseded ones, and apply the reindex edit."""
        from services.knowledge.schemas import IngestionStatus

        pipe = self._pipe()
        statuses: list[Any] = []

        with tempfile.TemporaryDirectory(prefix=f"kb-{self.run}-") as tmp_dir:
            fixture_root = Path(tmp_dir)
            relpaths = [_fixture_relpath(doc.doc_id) for doc in setup.fixture_docs]
            edit_relpath = (
                _fixture_relpath(setup.reindex_edit.doc_id)
                if setup.reindex_edit is not None
                else None
            )
            ingested_relpaths: set[str] = set()

            for idx, (doc, relpath) in enumerate(zip(setup.fixture_docs, relpaths, strict=True)):
                file_path = fixture_root / relpath
                file_path.parent.mkdir(parents=True, exist_ok=True)
                file_path.write_text(doc.content, encoding="utf-8")

                replacing = relpath in ingested_relpaths
                status = pipe.ingest(file_path, ns, actor="eval", ingestion_root=fixture_root)
                statuses.append(status)
                allowed = (
                    (IngestionStatus.ACTIVE,)
                    if replacing
                    else (IngestionStatus.ACTIVE, IngestionStatus.UNCHANGED)
                )
                if status.status not in allowed:
                    raise KBSetupBlockedError(
                        namespace=ns,
                        step="fixture_ingest",
                        status=status,
                        statuses=statuses,
                    )
                ingested_relpaths.add(relpath)
                texts[status.doc_id] = doc.content

                if doc.status == "superseded":
                    has_later_active = any(
                        later_rel == relpath and later_doc.status == "active"
                        for later_doc, later_rel in zip(
                            setup.fixture_docs[idx + 1 :],
                            relpaths[idx + 1 :],
                            strict=True,
                        )
                    ) or (edit_relpath == relpath)
                    if not has_later_active:
                        retract_status = pipe.retract(
                            ns,
                            status.doc_id,
                            actor="eval",
                            reason="eval fixture superseded",
                        )
                        statuses.append(retract_status)
                        if retract_status.status != IngestionStatus.RETRACTED:
                            raise KBSetupBlockedError(
                                namespace=ns,
                                step="fixture_retract",
                                status=retract_status,
                                statuses=statuses,
                            )
                        texts.pop(status.doc_id, None)

            if setup.reindex_edit is not None:
                assert edit_relpath is not None
                edit_path = fixture_root / edit_relpath
                edit_path.parent.mkdir(parents=True, exist_ok=True)
                edit_path.write_text(setup.reindex_edit.content, encoding="utf-8")
                edit_status = pipe.ingest(edit_path, ns, actor="eval", ingestion_root=fixture_root)
                statuses.append(edit_status)
                if edit_status.status != IngestionStatus.ACTIVE:
                    raise KBSetupBlockedError(
                        namespace=ns,
                        step="reindex_edit_ingest",
                        status=edit_status,
                        statuses=statuses,
                    )
                if verify_reindex:
                    reindex_status = pipe.reindex(ns, edit_status.doc_id, actor="eval")
                    statuses.append(reindex_status)
                    if reindex_status.status != IngestionStatus.ACTIVE:
                        raise KBSetupBlockedError(
                            namespace=ns,
                            step="reindex_verify",
                            status=reindex_status,
                            statuses=statuses,
                        )
                texts[edit_status.doc_id] = setup.reindex_edit.content

        self._statuses[ns] = statuses

    def reindex_document(self, ns: str, doc_id: str) -> Any:
        """Explicitly invoke IngestionPipeline.reindex() and require ACTIVE status."""
        from services.knowledge.schemas import IngestionStatus

        pipe = self._pipe()
        status = pipe.reindex(ns, doc_id, actor="eval")
        statuses = self._statuses.setdefault(ns, [])
        statuses.append(status)
        if status.status != IngestionStatus.ACTIVE:
            raise KBSetupBlockedError(
                namespace=ns,
                step="reindex_verify",
                status=status,
                statuses=statuses,
            )
        return status

    def doc_ids(self, ns: str) -> set[str]:
        return set(self._texts.get(ns, {}))

    def doc_texts(self, ns: str) -> dict[str, str]:
        return self._texts.get(ns, {})

    def setup_statuses(self, ns: str) -> list[Any]:
        return list(self._statuses.get(ns, []))

    def teardown(self, ns: str) -> None:
        """Delete one eval namespace created by this run; never touch a real workspace."""
        if ns not in self._all_namespaces:
            return
        self._delete_storage(ns)
        self._all_namespaces.remove(ns)
        self._texts.pop(ns, None)
        self._statuses.pop(ns, None)

    def close(self) -> None:
        """Delete the Qdrant collection and every S3 object for each created namespace."""
        if self._pipeline is not None:
            for ns in list(self._all_namespaces):
                self._delete_storage(ns)
                self._texts.pop(ns, None)
                self._statuses.pop(ns, None)
        self._all_namespaces.clear()
        self._namespaces.clear()
        self._texts.clear()
        self._statuses.clear()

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