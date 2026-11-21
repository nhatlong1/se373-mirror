"""Cache one eval namespace per workspace and ingest the real corpus once.

Needs Qdrant + S3 (SeaweedFS) + an embedding endpoint running (backend/compose.yml, variables in deployment.env.example).
If unavailable -> available() returns (False, reason) and the suite records 'not measured'.
"""

from __future__ import annotations

import logging
import os
import tempfile
import uuid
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
        self._all_namespaces: list[str] = []
        self._texts: dict[str, dict[str, str]] = {}
        self._statuses: dict[str, list[Any]] = {}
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

    def _register_namespace(self, ns: str) -> None:
        if ns not in self._all_namespaces:
            self._all_namespaces.append(ns)

    def rebuild(
        self,
        workspace: str,
        kb_setup: dict[str, Any] | KBSetup | None = None,
        *,
        verify_reindex: bool = False,
    ) -> str:
        """Return a ready namespace for the workspace, executing KBSetup in an isolated namespace when provided."""
        if kb_setup is None:
            if workspace not in self._namespaces:
                corpus = CORPUS_DIRS[workspace]
                if not corpus.is_dir():
                    raise RuntimeError(f"UC-02 corpus directory not found: {corpus}")
                ns = f"eval-{self.run}-{workspace}"
                self._register_namespace(ns)
                self._ingest(workspace, ns, corpus)
                self._namespaces[workspace] = ns
            return self._namespaces[workspace]

        setup = KBSetup.model_validate(kb_setup)
        ns = f"eval-{self.run}-{workspace}-{uuid.uuid4().hex[:6]}"
        self._register_namespace(ns)
        self._apply_setup(workspace, ns, setup, verify_reindex=verify_reindex)
        return ns

    def _ingest_directory(
        self,
        ns: str,
        corpus: Path,
        texts: dict[str, str],
        statuses: list[Any],
    ) -> None:
        from services.knowledge.schemas import IngestionStatus

        pipe = self._pipe()
        for path in sorted(corpus.iterdir()):
            suffix = path.suffix.lower()
            if suffix in TEXT_SUFFIXES:
                text = path.read_text(encoding="utf-8")
            elif suffix in BINARY_SUFFIXES:
                text = _binary_text(path)
            else:
                continue
            status = pipe.ingest(path, ns, actor="eval", ingestion_root=corpus)
            statuses.append(status)
            if status.status not in (IngestionStatus.ACTIVE, IngestionStatus.UNCHANGED):
                raise KBSetupBlockedError(
                    namespace=ns,
                    step="base_corpus_ingest",
                    status=status,
                    statuses=statuses,
                )
            texts[status.doc_id] = text

    def _ingest(self, workspace: str, ns: str, corpus: Path) -> None:
        pipe = self._pipe()
        pipe.vector_store.ensure_collection_exists(ns)
        texts: dict[str, str] = {}
        statuses: list[Any] = []
        self._ingest_directory(ns, corpus, texts, statuses)
        self._texts[ns] = texts
        self._statuses[ns] = statuses

    def _apply_setup(
        self,
        workspace: str,
        ns: str,
        setup: KBSetup,
        *,
        verify_reindex: bool = False,
    ) -> None:
        from services.knowledge.schemas import IngestionStatus

        pipe = self._pipe()
        pipe.vector_store.ensure_collection_exists(ns)
        texts: dict[str, str] = {}
        statuses: list[Any] = []

        if setup.base_corpus:
            corpus = CORPUS_DIRS[workspace]
            if not corpus.is_dir():
                raise RuntimeError(f"UC-02 corpus directory not found: {corpus}")
            self._ingest_directory(ns, corpus, texts, statuses)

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

        self._texts[ns] = texts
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
        """Delete Qdrant and S3 storage for one eval namespace and unregister it."""
        if self._pipeline is not None:
            self._delete_storage(ns)
        self._texts.pop(ns, None)
        self._statuses.pop(ns, None)
        if ns in self._all_namespaces:
            self._all_namespaces.remove(ns)
        for ws, cached_ns in list(self._namespaces.items()):
            if cached_ns == ns:
                del self._namespaces[ws]

    def close(self) -> None:
        """Delete the Qdrant collection and every S3 object for each eval namespace."""
        if self._pipeline is None:
            self._all_namespaces.clear()
            self._namespaces.clear()
            self._texts.clear()
            self._statuses.clear()
            return
        targets: list[str] = list(self._all_namespaces)
        for ns in self._namespaces.values():
            if ns not in targets:
                targets.append(ns)
        for ns in targets:
            self._delete_storage(ns)
            self._texts.pop(ns, None)
            self._statuses.pop(ns, None)
        self._all_namespaces.clear()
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