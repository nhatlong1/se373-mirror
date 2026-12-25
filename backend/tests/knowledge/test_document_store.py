"""Unit tests for S3 Document Store architecture, lifecycle state transitions, and concurrency locking."""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING
from unittest.mock import MagicMock, patch

import pytest
from botocore.exceptions import ClientError

from services.knowledge.document_store import (
    DocumentStore,
    InvalidDocIdError,
    normalize_doc_id,
    validate_workspace_id,
)
from services.knowledge.schemas import (
    DocType,
    DocumentState,
    IndexDocumentEntry,
)

if TYPE_CHECKING:
    from tests.conftest import FakeS3Client


@pytest.fixture
def doc_store(fake_s3: FakeS3Client) -> DocumentStore:
    store = DocumentStore(
        endpoint_url="http://fake-s3:8333",
        access_key="fake-key",
        secret_key="fake-secret",
        region_name="us-east-1",
    )
    store._s3 = fake_s3  # type: ignore[assignment]
    return store


def test_validate_workspace_id_rules():
    """Verify tenant workspace ID conforms strictly to injective regex rules."""
    assert validate_workspace_id("moc-mien-florist") == "moc-mien-florist"
    assert validate_workspace_id("tenant123") == "tenant123"

    invalid_ids = [
        "MocMien",  # Uppercase rejected
        "tenant_1",  # Underscore rejected
        "-badstart",  # Leading hyphen rejected
        "badend-",  # Trailing hyphen rejected
        "ab",  # Shorter than 3 chars
        "a" * 61,  # Longer than 60 chars
        "ws!special",  # Special characters rejected
    ]
    for bad in invalid_ids:
        with pytest.raises(ValueError, match="Invalid workspace_id"):
            validate_workspace_id(bad)


def test_store_document_write_order_and_artifacts(doc_store: DocumentStore, fake_s3: FakeS3Client):
    """Verify store_document writes content, meta, manifest, index entry, and audit event in order."""
    ws = "test-ws"
    doc_id = "policies/leave.md"
    content = b"# Leave Policy\nStandard annual leave."

    content_key = doc_store.store_document(
        workspace_id=ws,
        doc_id=doc_id,
        version=1,
        filename="leave.md",
        content_bytes=content,
        actor="author-1",
        doc_type=DocType.MARKDOWN,
        title="Leave Policy",
    )

    doc_key = doc_store.get_doc_key(doc_id)
    bucket = doc_store.get_workspace_bucket(ws)
    assert content_key == f"documents/{doc_key}/versions/000001/content"

    # 1. Content exists
    assert fake_s3.buckets[bucket][content_key] == content

    # 2. Meta exists with schema fields
    meta_key = f"documents/{doc_key}/versions/000001/meta.json"
    assert meta_key in fake_s3.buckets[bucket]
    meta_raw = fake_s3.buckets[bucket][meta_key].decode("utf-8")
    assert '"version": 1' in meta_raw
    assert '"sha256":' in meta_raw
    assert '"content_deleted_at": null' in meta_raw

    # 3. Manifest exists with state STORED
    manifest = doc_store.get_manifest(ws, doc_key)
    assert manifest is not None
    assert manifest.state == DocumentState.STORED
    assert manifest.latest_version == 1
    assert manifest.active_version == 1
    assert manifest.indexed_version is None

    # 4. Index.json contains entry with state STORED
    index = doc_store.get_index(ws)
    assert len(index.documents) == 1
    entry = index.documents[0]
    assert entry.doc_id == doc_id
    assert entry.doc_key == doc_key
    assert entry.state == DocumentState.STORED
    assert entry.active_version == 1

    # 5. Audit event exists
    audit_keys = [k for k in fake_s3.buckets[bucket] if k.startswith(f"audit/{doc_key}/")]
    assert len(audit_keys) == 1
    audit_raw = fake_s3.buckets[bucket][audit_keys[0]].decode("utf-8")
    assert '"event": "ingest"' in audit_raw
    assert '"from_state": "NONE"' in audit_raw
    assert '"to_state": "STORED"' in audit_raw


def test_mutex_elimination_and_boto3_pool_tuning(fake_s3: FakeS3Client):
    """Verify DocumentStore has zero threading locks and tunes boto3 max_pool_connections."""
    import concurrent.futures
    import threading

    store = DocumentStore(
        endpoint_url="http://fake-s3:8333",
        access_key="fake-key",
        secret_key="fake-secret",
        region_name="us-east-1",
        max_pool_connections=20,
    )
    # 1. Zero threading mutexes exist on the instance
    assert not hasattr(store, "_doc_locks")
    assert not hasattr(store, "_ws_locks")
    assert not hasattr(store, "get_doc_lock")
    assert not hasattr(store, "get_ws_lock")
    lock_type = type(threading.Lock())
    for attr, val in store.__dict__.items():
        assert not isinstance(val, lock_type), f"Found threading.Lock at store.{attr}"

    # 2. boto3 client has max_pool_connections >= 20 and 30s default timeouts
    assert store._s3._client_config.max_pool_connections >= 20
    assert store._s3._client_config.connect_timeout == 30.0
    assert store._s3._client_config.read_timeout == 30.0

    # 3. Concurrent operations execute without acquiring threading locks
    store._s3 = fake_s3  # type: ignore[assignment]
    ws = "tenant-concurrent"
    store.ensure_bucket_exists(ws)

    def do_write(idx: int):
        doc_id = f"doc_{idx}.txt"
        return store.store_document(ws, doc_id, 1, doc_id, f"content {idx}".encode(), "user")

    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
        futures = [pool.submit(do_write, i) for i in range(10)]
        results = [f.result() for f in concurrent.futures.as_completed(futures)]
    assert len(results) == 10


def test_version_allocation_and_unchanged_fast_track(doc_store: DocumentStore):
    """Verify version allocation allocates contiguous integers and reports UNCHANGED for matching hash."""
    ws = "test-ws"
    doc_id = "policies/leave.md"
    content_v1 = b"# Leave Policy v1"

    # 1. First ingest allocates v1
    ver, is_unchanged, state = doc_store.check_ingest_candidate(ws, doc_id, content_v1)
    assert ver == 1
    assert not is_unchanged
    assert state == DocumentState.NONE

    doc_store.store_document(
        workspace_id=ws,
        doc_id=doc_id,
        version=ver,
        filename="leave.md",
        content_bytes=content_v1,
        actor="author-1",
    )

    # 2. Ingesting identical content reports UNCHANGED fast-track
    ver_same, is_unchanged_same, state_same = doc_store.check_ingest_candidate(ws, doc_id, content_v1)
    assert ver_same == 1
    assert is_unchanged_same
    assert state_same == DocumentState.STORED

    # 3. Ingesting modified content allocates contiguous v2
    content_v2 = b"# Leave Policy v2 Updated"
    ver_v2, is_unchanged_v2, state_v2 = doc_store.check_ingest_candidate(ws, doc_id, content_v2)
    assert ver_v2 == 2
    assert not is_unchanged_v2
    assert state_v2 == DocumentState.STORED


def test_record_indexed_and_index_failed(doc_store: DocumentStore):
    """Verify record_indexed transitions STORED -> ACTIVE, and record_index_failed logs last_error."""
    ws = "test-ws"
    doc_id = "catalog.csv"
    content = b"sku,name\n1,Rose"

    doc_store.store_document(
        workspace_id=ws,
        doc_id=doc_id,
        version=1,
        filename="catalog.csv",
        content_bytes=content,
        actor="author-1",
        doc_type=DocType.CSV,
    )

    # Index failed records error and keeps STORED
    doc_store.record_index_failed(ws, doc_id, version=1, error_message="Qdrant timeout", actor="indexer")
    doc_key = doc_store.get_doc_key(doc_id)
    manifest = doc_store.get_manifest(ws, doc_key)
    assert manifest is not None
    assert manifest.state == DocumentState.STORED
    assert manifest.last_error is not None
    assert manifest.last_error.stage == "index"
    assert manifest.last_error.message == "Qdrant timeout"

    # Index success transitions STORED -> ACTIVE
    doc_store.record_indexed(ws, doc_id, version=1, chunk_count=5, actor="indexer")
    manifest = doc_store.get_manifest(ws, doc_key)
    assert manifest is not None
    assert manifest.state == DocumentState.ACTIVE
    assert manifest.indexed_version == 1

    # Meta updated
    meta = doc_store.get_version_metadata(ws, doc_key, version=1)
    assert meta is not None
    assert meta.chunk_count == 5
    assert meta.indexed_at is not None

    # Index entry updated
    index = doc_store.get_index(ws)
    assert index.documents[0].state == DocumentState.ACTIVE


def test_rollback_lifecycle(doc_store: DocumentStore):
    """Verify rollback sets active_version to target version without allocating new version."""
    ws = "test-ws"
    doc_id = "rules.md"

    # Ingest v1 and v2
    doc_store.store_document(ws, doc_id, 1, "rules.md", b"v1 content", "author-1")
    doc_store.record_indexed(ws, doc_id, 1, 1, "system")

    doc_store.store_document(ws, doc_id, 2, "rules.md", b"v2 content", "author-1")
    doc_store.record_indexed(ws, doc_id, 2, 1, "system")

    doc_key = doc_store.get_doc_key(doc_id)
    manifest = doc_store.get_manifest(ws, doc_key)
    assert manifest is not None
    assert manifest.active_version == 2
    assert manifest.latest_version == 2

    # Rollback to v1
    manifest = doc_store.rollback(ws, doc_id, target_version=1, actor="manager", reason="Mistake in v2")
    assert manifest.active_version == 1
    assert manifest.latest_version == 2  # Contiguous version counter never decreases
    assert manifest.state == DocumentState.STORED

    # Verify invalid rollback
    with pytest.raises(ValueError, match="out of range"):
        doc_store.rollback(ws, doc_id, target_version=99, actor="manager")


def test_retract_and_delete_lifecycle_and_resurrection(doc_store: DocumentStore):
    """Verify retract, delete (content wiped, trackers kept), and resurrection."""
    ws = "test-ws"
    doc_id = "obsolete.md"
    doc_store.store_document(ws, doc_id, 1, "obsolete.md", b"obsolete content", "author-1")
    doc_store.record_indexed(ws, doc_id, 1, 1, "system")

    # Cannot delete while ACTIVE
    with pytest.raises(ValueError, match="must be in RETRACTED state"):
        doc_store.delete_document(ws, doc_id, actor="admin", reason="Cleanup")

    # Retract document
    manifest = doc_store.retract(ws, doc_id, actor="admin", reason="Temporary removal")
    assert manifest.state == DocumentState.RETRACTED
    assert manifest.indexed_version is None
    assert manifest.retracted_by == "admin"
    assert manifest.retracted_at is not None

    index = doc_store.get_index(ws)
    assert index.documents[0].state == DocumentState.RETRACTED

    # Delete document from RETRACTED
    manifest = doc_store.delete_document(ws, doc_id, actor="admin", reason="GDPR purge")
    assert manifest.state == DocumentState.DELETED
    assert manifest.deleted_by == "admin"
    assert manifest.deleted_at is not None

    # Index entry removed
    index = doc_store.get_index(ws)
    assert len(index.documents) == 0

    # Content removed from S3
    doc_key = doc_store.get_doc_key(doc_id)
    with pytest.raises(FileNotFoundError, match="deleted"):
        doc_store.read_active_content(ws, doc_id)

    meta = doc_store.get_version_metadata(ws, doc_key, version=1)
    assert meta is not None
    assert meta.content_deleted_at is not None

    # Resurrection: ingesting DELETED document allocates latest_version + 1 (v2) and restores index entry
    ver, is_unchanged, state = doc_store.check_ingest_candidate(ws, doc_id, b"resurrected content")
    assert ver == 2
    assert not is_unchanged
    assert state == DocumentState.DELETED

    doc_store.store_document(ws, doc_id, ver, "obsolete.md", b"resurrected content", "author-2")
    manifest = doc_store.get_manifest(ws, doc_key)
    assert manifest is not None
    assert manifest.state == DocumentState.STORED
    assert manifest.latest_version == 2
    assert manifest.active_version == 2

    index = doc_store.get_index(ws)
    assert len(index.documents) == 1
    assert index.documents[0].state == DocumentState.STORED

    # Rollback to deleted v1 must fail because v1's content was deleted
    with pytest.raises(ValueError, match="deleted"):
        doc_store.rollback(ws, doc_id, target_version=1, actor="admin")


def test_rollback_unretract_and_retry_guards(doc_store: DocumentStore):
    """Verify rollback from RETRACTED re-publishes (STORED) and k == active_version guard rules."""
    ws = "test-ws"
    doc_id = "faq.md"
    doc_store.store_document(ws, doc_id, 1, "faq.md", b"faq v1", "author-1")

    # From STORED, rollback to active_version (1) is allowed (retry path)
    manifest = doc_store.rollback(ws, doc_id, target_version=1, actor="ops", reason="retry index")
    assert manifest.state == DocumentState.STORED
    assert manifest.active_version == 1

    # Transition to ACTIVE
    doc_store.record_indexed(ws, doc_id, version=1, chunk_count=2, actor="system")

    # From ACTIVE, rollback to active_version (1) is rejected
    with pytest.raises(ValueError, match="already active"):
        doc_store.rollback(ws, doc_id, target_version=1, actor="ops")

    # Retract, then rollback to 1 (un-retract path)
    doc_store.retract(ws, doc_id, actor="ops", reason="hide")
    manifest = doc_store.rollback(ws, doc_id, target_version=1, actor="ops", reason="un-retract")
    assert manifest.state == DocumentState.STORED
    assert manifest.active_version == 1
    assert manifest.retracted_at is None
    assert manifest.retracted_by is None


def test_crash_before_manifest_reuses_version_on_retry(doc_store: DocumentStore, fake_s3: FakeS3Client):
    """Verify a crash after writing content (before meta/manifest) allows retry to reuse version n."""
    ws = "test-ws"
    doc_id = "policy.md"
    doc_key = doc_store.get_doc_key(doc_id)
    bucket = doc_store.ensure_bucket_exists(ws)

    # Simulate orphan content from a crash before meta.json was written for v1
    fake_s3.put_object(
        Bucket=bucket,
        Key=doc_store.get_content_key(doc_key, 1),
        Body=b"partial crash content",
    )

    # Retry should allocate v1 and succeed
    ver, is_unchanged, state = doc_store.check_ingest_candidate(ws, doc_id, b"clean v1 content")
    assert ver == 1
    assert not is_unchanged
    assert state == DocumentState.NONE

    doc_store.store_document(ws, doc_id, ver, "policy.md", b"clean v1 content", "author-1")
    manifest = doc_store.get_manifest(ws, doc_key)
    assert manifest is not None
    assert manifest.latest_version == 1
    assert doc_store.read_active_content(ws, doc_id) == b"clean v1 content"


def test_rebuild_index_from_manifests(doc_store: DocumentStore, fake_s3: FakeS3Client):
    """Verify rebuild_index reconstructs index.json from manifests and excludes DELETED documents."""
    ws = "test-ws"
    doc_store.store_document(ws, "doc1.md", 1, "doc1.md", b"content 1", "author-1")
    doc_store.record_indexed(ws, "doc1.md", 1, 3, "system")

    doc_store.store_document(ws, "doc2.md", 1, "doc2.md", b"content 2", "author-1")
    doc_store.retract(ws, "doc2.md", actor="admin")
    doc_store.delete_document(ws, "doc2.md", actor="admin")

    # Corrupt/delete index.json in S3
    bucket = doc_store.get_workspace_bucket(ws)
    fake_s3.delete_object(Bucket=bucket, Key=doc_store.get_index_key())
    assert len(doc_store.get_index(ws).documents) == 0

    rebuilt = doc_store.rebuild_index(ws)
    assert len(rebuilt.documents) == 1
    assert rebuilt.documents[0].doc_id == "doc1.md"
    assert rebuilt.documents[0].state == DocumentState.ACTIVE


def test_store_document_enforces_contiguous_version_allocation(
    doc_store: DocumentStore,
):
    """Issue 6: store_document must reject version != latest_version + 1 (or != 1 when new)."""
    ws = "test-ws"
    doc_id = "rules.md"

    # New document: must be version 1
    with pytest.raises(ValueError, match="expected version 1"):
        doc_store.store_document(
            ws,
            doc_id,
            version=2,
            filename="rules.md",
            content_bytes=b"content",
            actor="user",
        )

    # Ingest version 1 succeeds
    doc_store.store_document(
        ws,
        doc_id,
        version=1,
        filename="rules.md",
        content_bytes=b"content v1",
        actor="user",
    )

    # Next version must be 2; version 3 must be rejected
    with pytest.raises(ValueError, match="expected version 2"):
        doc_store.store_document(
            ws,
            doc_id,
            version=3,
            filename="rules.md",
            content_bytes=b"content v3",
            actor="user",
        )


def test_record_indexed_guards_active_version_and_disallows_retracted(
    doc_store: DocumentStore,
):
    """Issues 7 & 8: record_indexed must reject version != active_version and reject RETRACTED state."""
    ws = "test-ws"
    doc_id = "rules.md"

    # Store v1 and index v1
    doc_store.store_document(ws, doc_id, 1, "rules.md", b"v1", "user")
    doc_store.record_indexed(ws, doc_id, 1, 1, "system")

    # Store v2 (active_version is 2, indexed_version is 1)
    doc_store.store_document(ws, doc_id, 2, "rules.md", b"v2", "user")

    # In-flight indexing job for old version 1 completes while active is 2 -> must be rejected
    with pytest.raises(ValueError, match="active_version"):
        doc_store.record_indexed(ws, doc_id, version=1, chunk_count=1, actor="old-worker")

    # Retract document
    doc_store.record_indexed(ws, doc_id, version=2, chunk_count=1, actor="worker")
    doc_store.retract(ws, doc_id, actor="admin")

    # RETRACTED -> record_indexed is not an allowed transition
    with pytest.raises(ValueError, match="RETRACTED"):
        doc_store.record_indexed(ws, doc_id, version=2, chunk_count=1, actor="worker")


def test_record_index_failed_guards_deleted_and_retracted(doc_store: DocumentStore):
    """Issue 9: record_index_failed must reject DELETED and RETRACTED states."""
    ws = "test-ws"
    doc_id = "obsolete.md"
    doc_store.store_document(ws, doc_id, 1, "obsolete.md", b"v1", "user")
    doc_store.record_indexed(ws, doc_id, 1, 1, "system")
    doc_store.retract(ws, doc_id, actor="admin")

    # RETRACTED -> record_index_failed must be rejected
    with pytest.raises(ValueError, match="RETRACTED"):
        doc_store.record_index_failed(ws, doc_id, version=1, error_message="Qdrant down")

    # Delete document
    doc_store.delete_document(ws, doc_id, actor="admin")

    # DELETED -> record_index_failed must be rejected
    with pytest.raises(ValueError, match="DELETED"):
        doc_store.record_index_failed(ws, doc_id, version=1, error_message="Qdrant down")


def test_retract_and_delete_rerun_idempotency_preserves_audit_and_timestamps(
    doc_store: DocumentStore, fake_s3: FakeS3Client
):
    """Issue 10: Idempotent re-runs of retract and delete must not mutate timestamps or emit duplicate audit events."""
    ws = "test-ws"
    doc_id = "doc.md"
    doc_key = doc_store.get_doc_key(doc_id)
    bucket = doc_store.get_workspace_bucket(ws)

    doc_store.store_document(ws, doc_id, 1, "doc.md", b"content", "user")
    doc_store.record_indexed(ws, doc_id, 1, 1, "system")

    # First retract
    m1 = doc_store.retract(ws, doc_id, actor="admin", reason="first retract")
    retracted_at_1 = m1.retracted_at
    audits_1 = [
        json.loads(fake_s3.buckets[bucket][k].decode("utf-8"))
        for k in fake_s3.buckets[bucket]
        if k.startswith(f"audit/{doc_key}/")
    ]
    retract_events_1 = [e for e in audits_1 if e.get("event") == "retract"]
    assert len(retract_events_1) == 1

    # Second retract (re-run)
    m2 = doc_store.retract(ws, doc_id, actor="admin", reason="second retract")
    assert m2.retracted_at == retracted_at_1
    audits_2 = [
        json.loads(fake_s3.buckets[bucket][k].decode("utf-8"))
        for k in fake_s3.buckets[bucket]
        if k.startswith(f"audit/{doc_key}/")
    ]
    retract_events_2 = [e for e in audits_2 if e.get("event") == "retract"]
    assert len(retract_events_2) == 1  # No duplicate audit event

    # First delete
    m_del1 = doc_store.delete_document(ws, doc_id, actor="admin", reason="first delete")
    deleted_at_1 = m_del1.deleted_at
    audits_del_1 = [
        json.loads(fake_s3.buckets[bucket][k].decode("utf-8"))
        for k in fake_s3.buckets[bucket]
        if k.startswith(f"audit/{doc_key}/")
    ]
    del_events_1 = [e for e in audits_del_1 if e.get("event") == "delete"]
    assert len(del_events_1) == 1

    # Second delete (re-run)
    m_del2 = doc_store.delete_document(ws, doc_id, actor="admin", reason="second delete")
    assert m_del2.deleted_at == deleted_at_1
    audits_del_2 = [
        json.loads(fake_s3.buckets[bucket][k].decode("utf-8"))
        for k in fake_s3.buckets[bucket]
        if k.startswith(f"audit/{doc_key}/")
    ]
    del_events_2 = [e for e in audits_del_2 if e.get("event") == "delete"]
    assert len(del_events_2) == 1  # No duplicate audit event


def test_rollback_preserves_stored_invariant_when_target_equals_indexed_version(
    doc_store: DocumentStore,
):
    """Issue 11: Rollback must preserve the STORED invariant:
    indexed_version must be null or differ from active_version.
    """
    ws = "test-ws"
    doc_id = "doc.md"

    # v1 indexed (active=1, indexed=1)
    doc_store.store_document(ws, doc_id, 1, "doc.md", b"v1", "user")
    doc_store.record_indexed(ws, doc_id, 1, 1, "system")

    # v2 stored (active=2, indexed=1)
    doc_store.store_document(ws, doc_id, 2, "doc.md", b"v2", "user")

    # Rollback to v1: active becomes 1. If indexed_version stayed 1, active_version == indexed_version while STORED!
    manifest = doc_store.rollback(ws, doc_id, target_version=1, actor="user", reason="revert")
    assert manifest.state == DocumentState.STORED
    assert manifest.active_version == 1
    # Invariant: indexed_version must be None or differ from active_version
    assert manifest.indexed_version is None or manifest.indexed_version != manifest.active_version


def test_store_document_uses_conditional_write_on_meta(doc_store: DocumentStore, fake_s3: FakeS3Client):
    """Issue 12: store_document must use If-None-Match: * on meta.json as cross-process guard."""
    ws = "test-ws"
    doc_id = "doc.md"
    doc_key = doc_store.get_doc_key(doc_id)
    bucket = doc_store.ensure_bucket_exists(ws)

    # Pre-populate meta.json in fake_s3 (as if another concurrent worker wrote it)
    meta_key = doc_store.get_meta_key(doc_key, 1)
    fake_s3.put_object(Bucket=bucket, Key=meta_key, Body=b'{"version": 1}')

    # Racing writer of same version 1 must fail with PreconditionFailed
    with pytest.raises(ClientError) as exc_info:
        doc_store.store_document(ws, doc_id, 1, "doc.md", b"racing content", "worker-2")
    assert exc_info.value.response["Error"]["Code"] == "PreconditionFailed"


def test_retry_after_manifest_crash_heals_missing_index_entry(doc_store: DocumentStore, fake_s3: FakeS3Client):
    """Issue 1: Retry after crash between manifest and index write must restore missing index.json entry."""
    ws = "test-ws"
    doc_id = "policies/leave.md"
    content = b"# Leave Policy"
    doc_key = doc_store.get_doc_key(doc_id)

    # Ingest document version 1
    doc_store.store_document(ws, doc_id, 1, "leave.md", content, "tester")

    # Simulate crash right after manifest write by deleting the index entry from index.json
    bucket = doc_store.get_workspace_bucket(ws)
    index = doc_store.get_index(ws)
    index.documents = [e for e in index.documents if e.doc_key != doc_key]
    fake_s3.put_object(
        Bucket=bucket,
        Key=doc_store.get_index_key(),
        Body=index.model_dump_json().encode("utf-8"),
        ContentType="application/json",
    )
    assert not any(e.doc_key == doc_key for e in doc_store.get_index(ws).documents)

    # 1. Test check_ingest_candidate restores index entry on identical content
    cand = doc_store.check_ingest_candidate(ws, doc_id, content)
    assert cand[1] is True  # is_unchanged
    assert any(e.doc_key == doc_key for e in doc_store.get_index(ws).documents)

    # Remove again to test store_document retry path
    index = doc_store.get_index(ws)
    index.documents = [e for e in index.documents if e.doc_key != doc_key]
    fake_s3.put_object(
        Bucket=bucket,
        Key=doc_store.get_index_key(),
        Body=index.model_dump_json().encode("utf-8"),
        ContentType="application/json",
    )

    # 2. Test store_document retry path restores index entry
    content_key = doc_store.store_document(ws, doc_id, 1, "leave.md", content, "tester")
    assert content_key == doc_store.get_content_key(doc_key, 1)
    assert any(e.doc_key == doc_key for e in doc_store.get_index(ws).documents)


def test_ensure_bucket_exists_handles_bucket_already_owned_and_external_deletion(
    doc_store: DocumentStore, fake_s3: FakeS3Client
):
    """ensure_bucket_exists handles BucketAlreadyOwnedByYou and recovers from external bucket deletion."""
    ws = "test-ws"
    bucket = doc_store.get_workspace_bucket(ws)

    # 1. Bucket created then deleted externally in fake S3
    doc_store.ensure_bucket_exists(ws)
    assert bucket in fake_s3.buckets
    del fake_s3.buckets[bucket]

    # Calling ensure_bucket_exists must detect missing bucket via head_bucket and recreate
    doc_store.ensure_bucket_exists(ws)
    assert bucket in fake_s3.buckets

    # 2. Test create_bucket raising BucketAlreadyOwnedByYou is tolerated
    fake_s3_error = MagicMock()
    fake_s3_error.head_bucket.side_effect = ClientError({"Error": {"Code": "404"}}, "HeadBucket")
    fake_s3_error.create_bucket.side_effect = ClientError(
        {"Error": {"Code": "BucketAlreadyOwnedByYou"}}, "CreateBucket"
    )
    doc_store._s3 = fake_s3_error

    # Must succeed without throwing
    res_bucket = doc_store.ensure_bucket_exists(ws)
    assert res_bucket == bucket


def test_retract_clears_last_error_and_reads_do_not_create_bucket(doc_store: DocumentStore, fake_s3: FakeS3Client):
    """Issue 7: retract must clear last_error, and read queries must not create buckets."""
    ws = "brand-new-ws"
    bucket = doc_store.get_workspace_bucket(ws)

    # Read queries on non-existent workspace must not create bucket
    assert not doc_store.is_bucket_exists(ws)
    manifest = doc_store.get_manifest(ws, "any-key")
    assert manifest is None
    index = doc_store.get_index(ws)
    assert len(index.documents) == 0
    assert bucket not in fake_s3.buckets

    # Test retract clears last_error
    doc_id = "doc.md"
    doc_store.store_document(ws, doc_id, 1, "doc.md", b"Content", "tester")
    doc_store.record_index_failed(ws, doc_id, 1, "Qdrant connection error", "tester")
    m_failed = doc_store.get_manifest(ws, doc_store.get_doc_key(doc_id))
    assert m_failed is not None
    assert m_failed.last_error is not None

    m_retracted = doc_store.retract(ws, doc_id, "tester", reason="Retracted")
    assert m_retracted.last_error is None


def test_store_document_leaves_chunk_count_null_until_record_indexed(
    doc_store: DocumentStore,
):
    """Verify store_document always sets chunk_count=None in meta.json, even if extra_metadata contains chunks_count."""
    ws = "ws-chunk-count-test"
    doc_id = "guide.md"
    content = b"# Guide\nSome text"

    doc_store.store_document(
        workspace_id=ws,
        doc_id=doc_id,
        version=1,
        filename="guide.md",
        content_bytes=content,
        actor="author-1",
        extra_metadata={"chunks_count": 42, "custom_tag": "test"},
    )

    doc_key = doc_store.get_doc_key(doc_id)
    meta = doc_store.get_version_metadata(ws, doc_key, version=1)
    assert meta is not None
    assert meta.indexed_at is None
    # chunk_count must be None at ingest time; only record_indexed may populate it
    assert meta.chunk_count is None

    # Now record indexing
    doc_store.record_indexed(ws, doc_id, version=1, chunk_count=3, actor="system")
    meta_after = doc_store.get_version_metadata(ws, doc_key, version=1)
    assert meta_after is not None
    assert meta_after.indexed_at is not None
    assert meta_after.chunk_count == 3


def test_upsert_index_entry_prevents_active_to_stored_downgrade(
    doc_store: DocumentStore,
):
    """Verify _upsert_index_entry rejects overwriting an ACTIVE entry with a stale STORED entry."""
    ws = "test-ws"
    bucket = doc_store.ensure_bucket_exists(ws)
    doc_key = doc_store.get_doc_key("policy.md")

    # 1. Simulate active entry in index.json
    active_entry = IndexDocumentEntry(
        doc_id="policy.md",
        doc_key=doc_key,
        state=DocumentState.ACTIVE,
        active_version=1,
        latest_version=1,
        updated_at="2026-11-03T16:53:20.000000+00:00",
    )
    doc_store._upsert_index_entry(bucket, ws, active_entry, active_entry.updated_at)

    # 2. Simulate out-of-order write attempting to set STORED for same version with earlier timestamp
    stale_stored_entry = IndexDocumentEntry(
        doc_id="policy.md",
        doc_key=doc_key,
        state=DocumentState.STORED,
        active_version=1,
        latest_version=1,
        updated_at="2026-11-03T16:53:15.000000+00:00",
    )
    doc_store._upsert_index_entry(bucket, ws, stale_stored_entry, stale_stored_entry.updated_at)

    # 3. Assert index.json retains ACTIVE state
    idx = doc_store.get_index(ws)
    entry = next(d for d in idx.documents if d.doc_key == doc_key)
    assert entry.state == DocumentState.ACTIVE
    assert entry.updated_at == "2026-11-03T16:53:20.000000+00:00"


def test_concurrent_upsert_index_entry_no_lost_updates(doc_store: DocumentStore):
    """Verify concurrent _upsert_index_entry calls do not lose entries or cause race conditions."""
    import concurrent.futures
    import time

    ws = "test-concurrent-index"
    bucket = doc_store.ensure_bucket_exists(ws)
    count = 10

    orig_get_index = doc_store.get_index

    def delayed_get_index(workspace_id: str):
        idx = orig_get_index(workspace_id)
        time.sleep(0.01)  # Simulate network latency between GET and PUT
        return idx

    doc_store.get_index = delayed_get_index  # ty: ignore[invalid-assignment]

    def upsert_doc(i: int):
        doc_id = f"doc_{i:02d}.md"
        doc_key = doc_store.get_doc_key(doc_id)
        entry = IndexDocumentEntry(
            doc_id=doc_id,
            doc_key=doc_key,
            state=DocumentState.ACTIVE,
            active_version=1,
            latest_version=1,
            updated_at=f"2026-11-04T00:00:{i:02d}.000000+00:00",
        )
        doc_store._upsert_index_entry(bucket, ws, entry, entry.updated_at)

    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as executor:
        futures = [executor.submit(upsert_doc, i) for i in range(count)]
        for f in concurrent.futures.as_completed(futures):
            f.result()

    doc_store.get_index = orig_get_index  # ty: ignore[invalid-assignment]
    idx = doc_store.get_index(ws)
    assert len(idx.documents) == count, f"Expected {count} entries, got {len(idx.documents)}"
    assert sorted([d.doc_id for d in idx.documents]) == sorted([f"doc_{i:02d}.md" for i in range(count)])


def test_list_workspaces_discovers_workspace_buckets(doc_store: DocumentStore, fake_s3: FakeS3Client):
    """list_workspaces returns sorted valid workspace IDs from ws- prefixed buckets."""
    fake_s3.create_bucket(Bucket=f"{DocumentStore.WORKSPACE_BUCKET_PREFIX}tenant-alpha")
    fake_s3.create_bucket(Bucket=f"{DocumentStore.WORKSPACE_BUCKET_PREFIX}tenant-beta")
    fake_s3.create_bucket(Bucket="unrelated-bucket")
    fake_s3.create_bucket(Bucket=f"{DocumentStore.WORKSPACE_BUCKET_PREFIX}invalid__bucket")

    workspaces = doc_store.list_workspaces()
    assert workspaces == ["tenant-alpha", "tenant-beta"]


def test_rebuild_index_acquires_workspace_index_lock(doc_store: DocumentStore):
    """rebuild_index must acquire get_workspace_index_lock(workspace_id) around index mutation."""
    ws = "test-lock-ws"
    with patch("services.knowledge.document_store.get_workspace_index_lock") as mock_lock_fn:
        mock_lock = MagicMock()
        mock_lock_fn.return_value = mock_lock

        doc_store.rebuild_index(ws)

        mock_lock_fn.assert_called_with(ws)
        mock_lock.__enter__.assert_called_once()
        mock_lock.__exit__.assert_called_once()


def test_document_store_configures_standard_bounded_retries():
    """DocumentStore configures botocore standard retry mode with bounded max_attempts."""
    store = DocumentStore(
        endpoint_url="http://fake-s3:8333",
        access_key="fake-key",
        secret_key="fake-secret",
        region_name="us-east-1",
    )
    assert store._s3.meta.config.retries["mode"] == "standard"
    assert store._s3.meta.config.retries["total_max_attempts"] == DocumentStore.DEFAULT_MAX_ATTEMPTS + 1
    assert DocumentStore.DEFAULT_MAX_ATTEMPTS == 3


def test_document_store_s3_retry_event_logs_warning(caplog: pytest.LogCaptureFixture):
    """Botocore needs-retry.s3.* event emits WARNING with op, bucket, attempt, and error."""
    store = DocumentStore(
        endpoint_url="http://fake-s3:8333",
        access_key="fake-key",
        secret_key="fake-secret",
        region_name="us-east-1",
    )
    op_model = MagicMock()
    op_model.name = "PutObject"
    with caplog.at_level(logging.WARNING, logger="services.knowledge.document_store"):
        caplog.clear()
        store._s3.meta.events.emit(
            "needs-retry.s3.PutObject",
            response=(MagicMock(status_code=503), {"Error": {"Code": "SlowDown"}}),
            endpoint=MagicMock(),
            operation=op_model,
            attempts=1,
            caught_exception=None,
            request_dict={
                "url": "http://fake-s3:8333/ws-tenant-a/key",
                "body": b"",
                "headers": {},
                "context": {"retries": {"max_attempts": 3, "retry_quota": MagicMock(available_capacity=100)}},
            },
        )
        warn_msgs = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
        assert len(warn_msgs) == 1
        assert "PutObject" in warn_msgs[0]
        assert "ws-tenant-a" in warn_msgs[0]
        assert "attempt=1" in warn_msgs[0]
        assert "503" in warn_msgs[0]


def test_document_store_s3_retry_exhaustion_logs_error(caplog: pytest.LogCaptureFixture):
    """Botocore needs-retry.s3.* event at attempts >= max_attempts emits ERROR on retryable status or exception."""
    store = DocumentStore(
        endpoint_url="http://fake-s3:8333",
        access_key="fake-key",
        secret_key="fake-secret",
        region_name="us-east-1",
    )
    op_model = MagicMock()
    op_model.name = "PutObject"
    with caplog.at_level(logging.WARNING, logger="services.knowledge.document_store"):
        caplog.clear()
        store._s3.meta.events.emit(
            "needs-retry.s3.PutObject",
            response=(MagicMock(status_code=503), {"Error": {"Code": "SlowDown"}}),
            endpoint=MagicMock(),
            operation=op_model,
            attempts=store.max_attempts,
            caught_exception=None,
            request_dict={
                "url": "http://fake-s3:8333/ws-tenant-a/key",
                "body": b"",
                "headers": {},
                "context": {"retries": {"max_attempts": 3, "retry_quota": MagicMock(available_capacity=100)}},
            },
        )
        warn_msgs = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
        err_msgs = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
        assert warn_msgs == []
        assert len(err_msgs) == 1
        assert "PutObject" in err_msgs[0]
        assert "ws-tenant-a" in err_msgs[0]
        assert f"attempt={store.max_attempts}" in err_msgs[0]
        assert "503" in err_msgs[0]

        # Non-retryable 404 at max_attempts must NOT emit ERROR
        caplog.clear()
        store._s3.meta.events.emit(
            "needs-retry.s3.HeadObject",
            response=(MagicMock(status_code=404), {"Error": {"Code": "404"}}),
            endpoint=MagicMock(),
            operation=op_model,
            attempts=store.max_attempts,
            caught_exception=None,
            request_dict={
                "url": "http://fake-s3:8333/ws-tenant-a/missing",
                "body": b"",
                "headers": {},
                "context": {"retries": {"max_attempts": 3, "retry_quota": MagicMock(available_capacity=100)}},
            },
        )
        assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []


def test_document_store_lifecycle_audit_logs_and_client_error(
    doc_store: DocumentStore, caplog: pytest.LogCaptureFixture
):
    """Successful lifecycle transitions emit INFO; failure transitions emit WARNING;
    unexpected ClientError emits ERROR.
    """
    ws = "ws-audit-log"
    with caplog.at_level(logging.INFO, logger="services.knowledge.document_store"):
        caplog.clear()
        doc_store.store_document(ws, "policy.md", 1, "policy.md", b"v1", "actor", doc_type=DocType.MARKDOWN)
        doc_store.record_indexed(ws, "policy.md", 1, 2, "actor")
        doc_store.record_index_failed(ws, "policy.md", 1, "boom", "actor")
        doc_store.retract(ws, "policy.md", "actor", reason="obsolete")
        doc_store.delete_document(ws, "policy.md", "actor", reason="cleanup")

        doc_store.store_document(ws, "rb.md", 1, "rb.md", b"v1", "actor", doc_type=DocType.MARKDOWN)
        doc_store.store_document(ws, "rb.md", 2, "rb.md", b"v2", "actor", doc_type=DocType.MARKDOWN)
        doc_store.record_indexed(ws, "rb.md", 2, 1, "actor")
        doc_store.rollback(ws, "rb.md", 1, "actor")

        info_msgs = [r.getMessage() for r in caplog.records if r.levelno == logging.INFO]
        warn_msgs = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
        assert any("ACTIVE" in m and "policy.md" in m for m in info_msgs)
        assert any("INDEX_FAILED" in m and "policy.md" in m for m in warn_msgs)
        assert any("RETRACTED" in m and "policy.md" in m for m in info_msgs)
        assert any("DELETED" in m and "policy.md" in m for m in info_msgs)
        assert any("rollback" in m.lower() and "rb.md" in m for m in info_msgs)

    # Unexpected 500 ClientError logs ERROR
    doc_store._s3 = MagicMock()
    doc_store._s3.head_bucket.side_effect = ClientError(
        {"Error": {"Code": "500", "Message": "Internal Error"}, "ResponseMetadata": {"HTTPStatusCode": 500}},
        "HeadBucket",
    )
    with caplog.at_level(logging.ERROR, logger="services.knowledge.document_store"):
        caplog.clear()
        with pytest.raises(ClientError):
            doc_store.is_bucket_exists(ws)
        err_records = [r for r in caplog.records if r.levelno == logging.ERROR]
        assert len(err_records) == 1
        assert err_records[0].exc_info is not None


def test_normalize_doc_id_valid_and_rejected_paths():
    """normalize_doc_id standardizes relative paths and rejects leading slashes, backslashes, drives, and traversal."""
    assert normalize_doc_id("policy.md") == "policy.md"
    assert normalize_doc_id("policies/refund.md") == "policies/refund.md"
    assert normalize_doc_id("policies\\refund.md") == "policies/refund.md"
    assert normalize_doc_id("policies/refund.md/") == "policies/refund.md"
    assert normalize_doc_id("e\u0301.md") == "\u00e9.md"

    invalid_doc_ids = [
        "",
        "   ",
        "a\x00b.md",
        "/etc/passwd",
        "  /root/secret.md  ",
        "\\etc\\passwd",
        "\\\\server\\share\\a.md",
        "/",
        "\\",
        "C:/secret.md",
        "C:\\secret.md",
        "C:\\a\\..\\b",
        "C:secret.md",
        "1:b",
        "-:b",
        "../../etc/evil.md",
        "a\\..\\b.md",
        "a/./b.md",
        "a//b.md",
        "a" * 256 + ".md",
    ]
    for bad in invalid_doc_ids:
        with pytest.raises(InvalidDocIdError):
            normalize_doc_id(bad)


def test_index_entry_has_error_tracks_manifest_last_error(doc_store: DocumentStore):
    """IndexDocumentEntry.has_error is True iff manifest.last_error is present across transitions."""
    ws = "ws-has-error"

    # Initial store: last_error is None -> has_error is False
    doc_store.store_document(ws, "a.md", 1, "a.md", b"# A", "actor", doc_type=DocType.MARKDOWN)
    doc_store.store_document(ws, "b.md", 1, "b.md", b"# B", "actor", doc_type=DocType.MARKDOWN)
    idx = doc_store.get_index(ws)
    by_id = {e.doc_id: e for e in idx.documents}
    assert by_id["a.md"].has_error is False
    assert by_id["b.md"].has_error is False

    # Index failure on a.md -> has_error becomes True while b.md stays False
    doc_store.record_index_failed(ws, "a.md", 1, "embedding timeout", "actor")
    idx = doc_store.get_index(ws)
    by_id = {e.doc_id: e for e in idx.documents}
    assert by_id["a.md"].has_error is True
    assert by_id["b.md"].has_error is False

    # Metadata update preserves has_error=True on a.md
    doc_store.update_document_metadata(ws, "a.md", source_url="https://example.invalid/a", actor="actor")
    idx = doc_store.get_index(ws)
    by_id = {e.doc_id: e for e in idx.documents}
    assert by_id["a.md"].has_error is True

    # rebuild_index preserves has_error accurately from manifests
    rebuilt = doc_store.rebuild_index(ws)
    rebuilt_by_id = {e.doc_id: e for e in rebuilt.documents}
    assert rebuilt_by_id["a.md"].has_error is True
    assert rebuilt_by_id["b.md"].has_error is False

    # Successful indexing clears last_error -> has_error becomes False
    doc_store.record_indexed(ws, "a.md", 1, 3, "actor")
    idx = doc_store.get_index(ws)
    by_id = {e.doc_id: e for e in idx.documents}
    assert by_id["a.md"].has_error is False

    # Rollback and retract clear last_error -> has_error is False
    doc_store.record_index_failed(ws, "b.md", 1, "parse failed", "actor")
    assert {e.doc_id: e for e in doc_store.get_index(ws).documents}["b.md"].has_error is True
    doc_store.retract(ws, "b.md", "actor")
    assert {e.doc_id: e for e in doc_store.get_index(ws).documents}["b.md"].has_error is False


def test_get_document_error_skips_head_bucket_when_check_bucket_false(doc_store: DocumentStore):
    """get_document_error(check_bucket=False) fetches only last_error without calling head_bucket."""
    ws = "ws-err-proj"
    doc_store.store_document(ws, "fail.md", 1, "fail.md", b"# Fail", "actor", doc_type=DocType.MARKDOWN)
    doc_store.store_document(ws, "ok.md", 1, "ok.md", b"# OK", "actor", doc_type=DocType.MARKDOWN)
    doc_store.record_index_failed(ws, "fail.md", 1, "vector error", "actor")

    head_bucket_calls = 0
    orig_head_bucket = doc_store._s3.head_bucket

    def _counting_head_bucket(*args, **kwargs):
        nonlocal head_bucket_calls
        head_bucket_calls += 1
        return orig_head_bucket(*args, **kwargs)

    doc_store._s3.head_bucket = _counting_head_bucket

    err_fail = doc_store.get_document_error(ws, doc_store.get_doc_key("fail.md"), check_bucket=False)
    err_ok = doc_store.get_document_error(ws, doc_store.get_doc_key("ok.md"), check_bucket=False)
    err_missing = doc_store.get_document_error(ws, doc_store.get_doc_key("missing.md"), check_bucket=False)

    assert head_bucket_calls == 0
    assert err_fail is not None
    assert err_fail.stage == "index"
    assert err_fail.message == "vector error"
    assert err_ok is None
    assert err_missing is None


def test_list_version_metadata_single_bucket_check_parallel_and_ordered(
    doc_store: DocumentStore,
    fake_s3: FakeS3Client,
):
    """list_version_metadata checks bucket once, fetches concurrently with bounded workers, and preserves order."""
    import threading
    import time

    ws = "ws-parallel-ver"
    doc_id = "handbook.md"
    for v in range(1, 13):
        doc_store.store_document(ws, doc_id, v, "handbook.md", f"# v{v}".encode(), "actor", doc_type=DocType.MARKDOWN)

    doc_key = doc_store.get_doc_key(doc_id)
    bucket = doc_store.get_workspace_bucket(ws)
    # Remove version 5 metadata to verify missing versions are gracefully skipped without breaking order
    del fake_s3.buckets[bucket][doc_store.get_meta_key(doc_key, 5)]

    lock = threading.Lock()
    head_bucket_calls = 0
    active = 0
    peak = 0
    orig_head = doc_store._s3.head_bucket
    orig_get = doc_store._s3.get_object

    def _counting_head(*args, **kwargs):
        nonlocal head_bucket_calls
        with lock:
            head_bucket_calls += 1
        return orig_head(*args, **kwargs)

    def _tracking_get(*args, **kwargs):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        try:
            time.sleep(0.01)
            return orig_get(*args, **kwargs)
        finally:
            with lock:
                active -= 1

    doc_store._s3.head_bucket = _counting_head
    doc_store._s3.get_object = _tracking_get

    versions = doc_store.list_version_metadata(ws, doc_key, 12, check_bucket=True, max_workers=4)

    assert head_bucket_calls == 1
    assert [m.version for m in versions] == [1, 2, 3, 4, 6, 7, 8, 9, 10, 11, 12]
    assert 2 <= peak <= 4


def test_list_audit_events_parallel_preserves_chronological_sort_order(
    doc_store: DocumentStore,
    fake_s3: FakeS3Client,
):
    """list_audit_events fetches selected keys concurrently with bounded workers and sorts by (at, event_id)."""
    import threading
    import time
    from datetime import UTC, datetime, timedelta

    from services.knowledge.schemas import AuditEvent, AuditEventType

    ws = "ws-parallel-audit"
    doc_id = "audit-doc.md"
    doc_store.store_document(ws, doc_id, 1, "audit-doc.md", b"# Audit", "actor", doc_type=DocType.MARKDOWN)
    doc_key = doc_store.get_doc_key(doc_id)
    bucket = doc_store.get_workspace_bucket(ws)

    # Clear initial event and write 20 events including tie-breaker timestamps
    for k in list(fake_s3.buckets[bucket].keys()):
        if k.startswith(f"audit/{doc_key}/"):
            del fake_s3.buckets[bucket][k]

    base = datetime(2026, 1, 1, 0, 0, 0, tzinfo=UTC)
    for i in range(20):
        # Intentionally share timestamp on pairs to verify (e.at, e.event_id) tie-breaking
        ts = (base + timedelta(seconds=i // 2)).isoformat()
        evt = AuditEvent(
            event_id=f"evt-{19 - i:03d}",
            at=ts,
            actor="actor",
            doc_id=doc_id,
            event=AuditEventType.UPDATE_METADATA,
            from_state=DocumentState.ACTIVE,
            to_state=DocumentState.ACTIVE,
            version=1,
            sha256="abc",
            detail={"i": i},
        )
        doc_store._write_audit_event(bucket, doc_key, evt)

    lock = threading.Lock()
    active = 0
    peak = 0
    orig_get = doc_store._s3.get_object

    def _tracking_get(*args, **kwargs):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        try:
            time.sleep(0.01)
            return orig_get(*args, **kwargs)
        finally:
            with lock:
                active -= 1

    doc_store._s3.get_object = _tracking_get

    events = doc_store.list_audit_events(ws, doc_id, limit=20, max_workers=4)

    assert len(events) == 20
    assert [(e.at, e.event_id) for e in events] == sorted((e.at, e.event_id) for e in events)
    assert 2 <= peak <= 4


def test_batch_upsert_index_entries_single_s3_cycle_and_sorted_order(
    doc_store: DocumentStore,
    fake_s3: FakeS3Client,
):
    """batch_upsert_index_entries performs one S3 GET/PUT cycle, sorts by doc_id, and deduplicates by doc_key."""
    ws = "ws-batch-sort"
    index_gets = 0
    index_puts = 0
    orig_get = fake_s3.get_object
    orig_put = fake_s3.put_object

    def _counting_get(*args, **kwargs):
        nonlocal index_gets
        if kwargs.get("Key") == "index.json":
            index_gets += 1
        return orig_get(*args, **kwargs)

    def _counting_put(*args, **kwargs):
        nonlocal index_puts
        if kwargs.get("Key") == "index.json":
            index_puts += 1
        return orig_put(*args, **kwargs)

    fake_s3.get_object = _counting_get  # type: ignore[method-assign]
    fake_s3.put_object = _counting_put  # type: ignore[method-assign]

    # Empty batch must be a complete no-op
    doc_store.batch_upsert_index_entries(ws, [])
    assert index_gets == 0
    assert index_puts == 0

    key_a = doc_store.get_doc_key("a.md")
    key_b = doc_store.get_doc_key("b.md")
    key_c = doc_store.get_doc_key("c.md")

    entries = [
        # Reverse order + duplicate doc_key (ACTIVE then STORED for b.md, STORED then ACTIVE for a.md)
        IndexDocumentEntry(
            doc_id="c.md",
            doc_key=key_c,
            state=DocumentState.ACTIVE,
            active_version=1,
            latest_version=1,
            updated_at="2026-01-01T00:00:03+00:00",
        ),
        IndexDocumentEntry(
            doc_id="b.md",
            doc_key=key_b,
            state=DocumentState.ACTIVE,
            active_version=1,
            latest_version=1,
            updated_at="2026-01-01T00:00:02+00:00",
        ),
        IndexDocumentEntry(
            doc_id="b.md",
            doc_key=key_b,
            state=DocumentState.STORED,
            active_version=1,
            latest_version=1,
            updated_at="2026-01-01T00:00:04+00:00",  # Newer ts, but same version ACTIVE->STORED must be blocked
        ),
        IndexDocumentEntry(
            doc_id="a.md",
            doc_key=key_a,
            state=DocumentState.STORED,
            active_version=1,
            latest_version=1,
            updated_at="2026-01-01T00:00:01+00:00",
        ),
        IndexDocumentEntry(
            doc_id="a.md",
            doc_key=key_a,
            state=DocumentState.ACTIVE,
            active_version=1,
            latest_version=1,
            updated_at="2026-01-01T00:00:02+00:00",
        ),
    ]

    with patch.object(doc_store, "_upsert_index_entry") as mock_single_upsert:
        doc_store.batch_upsert_index_entries(ws, entries, now_iso="2026-01-01T00:00:10+00:00")
        mock_single_upsert.assert_not_called()

    assert index_gets == 1
    assert index_puts == 1

    idx = doc_store.get_index(ws)
    assert idx.updated_at == "2026-01-01T00:00:10+00:00"
    assert [d.doc_id for d in idx.documents] == ["a.md", "b.md", "c.md"]
    assert all(d.state == DocumentState.ACTIVE for d in idx.documents)


def test_batch_upsert_index_entries_preserves_conflict_guards(
    doc_store: DocumentStore,
    fake_s3: FakeS3Client,
):
    """batch_upsert_index_entries enforces both ACTIVE->STORED and stale updated_at conflict guards."""
    ws = "ws-batch-guards"
    key_a = doc_store.get_doc_key("a.md")
    key_b = doc_store.get_doc_key("b.md")

    # Seed initial ACTIVE entries
    doc_store.batch_upsert_index_entries(
        ws,
        [
            IndexDocumentEntry(
                doc_id="a.md",
                doc_key=key_a,
                state=DocumentState.ACTIVE,
                active_version=1,
                latest_version=1,
                updated_at="2026-01-01T00:05:00+00:00",
            ),
            IndexDocumentEntry(
                doc_id="b.md",
                doc_key=key_b,
                state=DocumentState.ACTIVE,
                active_version=2,
                latest_version=2,
                updated_at="2026-01-01T00:05:00+00:00",
            ),
        ],
    )

    index_puts = 0
    orig_put = fake_s3.put_object

    def _counting_put(*args, **kwargs):
        nonlocal index_puts
        if kwargs.get("Key") == "index.json":
            index_puts += 1
        return orig_put(*args, **kwargs)

    fake_s3.put_object = _counting_put  # type: ignore[method-assign]

    # Attempt two invalid updates: downgrade ACTIVE->STORED same version, and older updated_at
    doc_store.batch_upsert_index_entries(
        ws,
        [
            IndexDocumentEntry(
                doc_id="a.md",
                doc_key=key_a,
                state=DocumentState.STORED,
                active_version=1,
                latest_version=1,
                updated_at="2026-01-01T00:06:00+00:00",
            ),
            IndexDocumentEntry(
                doc_id="b.md",
                doc_key=key_b,
                state=DocumentState.RETRACTED,
                active_version=2,
                latest_version=2,
                updated_at="2026-01-01T00:04:00+00:00",
            ),
        ],
    )

    # All entries rejected -> no unnecessary S3 PUT
    assert index_puts == 0
    by_id = {d.doc_id: d for d in doc_store.get_index(ws).documents}
    assert by_id["a.md"].state == DocumentState.ACTIVE
    assert by_id["b.md"].state == DocumentState.ACTIVE
    assert by_id["b.md"].updated_at == "2026-01-01T00:05:00+00:00"


def test_deferred_index_update_and_collector_on_store_and_record_indexed(
    doc_store: DocumentStore,
):
    """update_index=False defers S3 index writes while forwarding entries to index_entry_collector."""
    ws = "ws-deferred"
    collected: list[IndexDocumentEntry] = []

    with patch.object(doc_store, "_upsert_index_entry") as mock_upsert:
        doc_store.store_document(
            workspace_id=ws,
            doc_id="guide.md",
            version=1,
            filename="guide.md",
            content_bytes=b"# Guide",
            actor="tester",
            update_index=False,
            index_entry_collector=collected.append,
        )
        doc_store.record_indexed(
            workspace_id=ws,
            doc_id="guide.md",
            version=1,
            chunk_count=3,
            actor="tester",
            update_index=False,
            index_entry_collector=collected.append,
        )
        mock_upsert.assert_not_called()

    # index.json not yet written
    assert doc_store.get_index(ws).documents == []
    assert [e.state for e in collected] == [DocumentState.STORED, DocumentState.ACTIVE]

    # Flushing collected entries populates index.json with ACTIVE state
    doc_store.batch_upsert_index_entries(ws, collected)
    idx = doc_store.get_index(ws)
    assert len(idx.documents) == 1
    assert idx.documents[0].doc_id == "guide.md"
    assert idx.documents[0].state == DocumentState.ACTIVE
    assert idx.documents[0].active_version == 1


def test_get_index_skips_head_bucket_and_handles_missing_errors(
    doc_store: DocumentStore,
    fake_s3: FakeS3Client,
):
    """Regression: get_index must call get_object directly without head_bucket and return empty on 404/missing."""
    ws = "ws-no-head-bucket"

    with patch.object(fake_s3, "head_bucket", side_effect=AssertionError("head_bucket must not be called")):
        # Missing bucket returns empty DirectoryIndex without head_bucket
        empty_idx = doc_store.get_index(ws)
        assert empty_idx.workspace_id == ws
        assert empty_idx.documents == []

        # Missing object in existing bucket returns empty DirectoryIndex without head_bucket
        bucket = doc_store.get_workspace_bucket(ws)
        fake_s3.create_bucket(Bucket=bucket)
        empty_idx_2 = doc_store.get_index(ws)
        assert empty_idx_2.documents == []

    # Existing index.json is read in a single get_object call without head_bucket
    doc_store.store_document(ws, "policy.md", 1, "policy.md", b"# Policy", "tester")
    with patch.object(fake_s3, "head_bucket", side_effect=AssertionError("head_bucket must not be called")):
        loaded = doc_store.get_index(ws)
        assert [d.doc_id for d in loaded.documents] == ["policy.md"]

    # Explicit ClientError codes: 404, NoSuchBucket, NoSuchKey, NotFound
    for code, status in (
        ("NoSuchBucket", 404),
        ("NoSuchKey", 404),
        ("NotFound", 404),
        ("404", 404),
        ("UnknownCode", 404),
    ):
        err = ClientError(
            {"Error": {"Code": code, "Message": "missing"}, "ResponseMetadata": {"HTTPStatusCode": status}},
            "GetObject",
        )
        with patch.object(fake_s3, "get_object", side_effect=err):
            idx = doc_store.get_index(ws)
            assert idx.workspace_id == ws
            assert idx.documents == []


class _FakeValkeyClient:
    """Minimal in-memory Valkey double for testing L2 index cache roundtrips and invalidations."""

    def __init__(self) -> None:
        self.data: dict[str, str] = {}
        self.get_calls = 0
        self.setex_calls = 0
        self.delete_calls = 0

    def get(self, key: str) -> str | None:
        self.get_calls += 1
        return self.data.get(key)

    def setex(self, key: str, _ttl: int, value: str) -> bool:
        self.setex_calls += 1
        self.data[key] = value
        return True

    def delete(self, key: str) -> int:
        self.delete_calls += 1
        return 1 if self.data.pop(key, None) is not None else 0


def test_index_cache_l1_valkey_l2_and_write_invalidations(
    doc_store: DocumentStore,
    fake_s3: FakeS3Client,
):
    """Verify L1 hit, Valkey L2 hit after L1 clear (0 S3 RPCs), and invalidation across all 4 index write paths."""
    from services.knowledge.index_cache import DocumentIndexCache, index_cache_key

    ws = "ws-valkey-l2"
    doc_store.store_document(ws, "faq.md", 1, "faq.md", b"# FAQ", "tester")

    fake_valkey = _FakeValkeyClient()
    cache = DocumentIndexCache(client=fake_valkey, ttl_seconds=60.0)
    doc_store._index_cache = cache
    valkey_key = index_cache_key(ws)

    get_obj_calls = 0
    orig_get_object = fake_s3.get_object

    def counting_get_object(*args, **kwargs):
        nonlocal get_obj_calls
        if kwargs.get("Key") == "index.json":
            get_obj_calls += 1
        return orig_get_object(*args, **kwargs)

    fake_s3.get_object = counting_get_object  # type: ignore[method-assign]

    # 1. Cold read hits S3 once and populates L1 + Valkey L2
    idx1 = doc_store.get_index(ws)
    assert [d.doc_id for d in idx1.documents] == ["faq.md"]
    assert get_obj_calls == 1
    assert valkey_key in fake_valkey.data

    # 2. Warm L1 hit issues 0 S3 RPCs and 0 additional Valkey reads
    valkey_gets_before = fake_valkey.get_calls
    idx2 = doc_store.get_index(ws)
    assert [d.doc_id for d in idx2.documents] == ["faq.md"]
    assert get_obj_calls == 1
    assert fake_valkey.get_calls == valkey_gets_before

    # 3. Clearing L1 (simulating a second worker process) reads from Valkey L2 with 0 S3 RPCs
    cache.clear_l1()
    idx3 = doc_store.get_index(ws)
    assert [d.doc_id for d in idx3.documents] == ["faq.md"]
    assert get_obj_calls == 1
    assert fake_valkey.get_calls == valkey_gets_before + 1

    # 4. _upsert_index_entry deletes Valkey key and evicts L1
    bucket = doc_store.get_workspace_bucket(ws)
    entry2 = IndexDocumentEntry(
        doc_id="shipping.md",
        doc_key=doc_store.get_doc_key("shipping.md"),
        state=DocumentState.ACTIVE,
        active_version=1,
        latest_version=1,
        updated_at="2026-12-24T00:00:01Z",
    )
    doc_store._upsert_index_entry(bucket, ws, entry2, "2026-12-24T00:00:01Z")
    assert valkey_key not in fake_valkey.data

    # Re-populate cache, then verify batch_upsert_index_entries invalidates Valkey
    assert len(doc_store.get_index(ws).documents) == 2
    assert valkey_key in fake_valkey.data
    entry3 = IndexDocumentEntry(
        doc_id="returns.md",
        doc_key=doc_store.get_doc_key("returns.md"),
        state=DocumentState.ACTIVE,
        active_version=1,
        latest_version=1,
        updated_at="2026-12-24T00:00:02Z",
    )
    doc_store.batch_upsert_index_entries(ws, [entry3], now_iso="2026-12-24T00:00:02Z")
    assert valkey_key not in fake_valkey.data

    # Re-populate cache, then verify _remove_index_entry invalidates Valkey
    assert len(doc_store.get_index(ws).documents) == 3
    assert valkey_key in fake_valkey.data
    doc_store._remove_index_entry(bucket, ws, entry3.doc_key, "2026-12-24T00:00:03Z")
    assert valkey_key not in fake_valkey.data

    # Re-populate cache, then verify rebuild_index invalidates Valkey
    assert len(doc_store.get_index(ws).documents) == 2
    assert valkey_key in fake_valkey.data
    doc_store.rebuild_index(ws)
    assert valkey_key not in fake_valkey.data


def test_index_cache_valkey_errors_fail_open(
    doc_store: DocumentStore,
    caplog: pytest.LogCaptureFixture,
):
    """Regression: Valkey connection errors, invalid URLs, and corrupt payloads must never break get_index."""
    from services.knowledge.index_cache import DocumentIndexCache, index_cache_key

    ws = "ws-valkey-failopen"
    doc_store.store_document(ws, "guide.md", 1, "guide.md", b"# Guide", "tester")

    # 1. Invalid URL falls back cleanly to L1-only cache
    with caplog.at_level(logging.WARNING, logger="services.knowledge.index_cache"):
        caplog.clear()
        fallback_cache = DocumentIndexCache.from_url("not-a-valid-scheme://bad")
        assert fallback_cache.enabled is False
        assert any(r.levelno == logging.WARNING and r.exc_info for r in caplog.records)

    # 2. Broken Valkey client (get/setex/delete all raise) never breaks get_index or writes
    broken_valkey = MagicMock()
    broken_valkey.get.side_effect = ConnectionError("valkey down")
    broken_valkey.setex.side_effect = ConnectionError("valkey down")
    broken_valkey.delete.side_effect = ConnectionError("valkey down")
    doc_store._index_cache = DocumentIndexCache(client=broken_valkey, ttl_seconds=60.0)

    with caplog.at_level(logging.WARNING, logger="services.knowledge.index_cache"):
        caplog.clear()
        idx = doc_store.get_index(ws)
        assert [d.doc_id for d in idx.documents] == ["guide.md"]
        doc_store.rebuild_index(ws)
        assert any("Valkey index cache read failed" in r.getMessage() and r.exc_info for r in caplog.records)
        assert any("Valkey index cache write failed" in r.getMessage() and r.exc_info for r in caplog.records)
        assert any("Valkey index cache invalidation failed" in r.getMessage() and r.exc_info for r in caplog.records)

    # 3. Corrupt JSON in Valkey is evicted and falls back to S3
    corrupt_valkey = _FakeValkeyClient()
    corrupt_valkey.data[index_cache_key(ws)] = "{not-valid-json"
    doc_store._index_cache = DocumentIndexCache(client=corrupt_valkey, ttl_seconds=60.0)
    idx2 = doc_store.get_index(ws)
    assert [d.doc_id for d in idx2.documents] == ["guide.md"]
    assert corrupt_valkey.delete_calls == 1


def test_index_entry_from_manifest_maps_all_fields(doc_store: DocumentStore):
    """_index_entry_from_manifest projects all nine manifest fields accurately."""
    from services.knowledge.schemas import DocumentError, DocumentManifest

    doc_key = doc_store.get_doc_key("policies/refund.md")
    manifest = DocumentManifest(
        schema_version=1,
        workspace_id="ws-proj",
        doc_id="policies/refund.md",
        doc_key=doc_key,
        doc_type=DocType.MARKDOWN,
        state=DocumentState.STORED,
        latest_version=3,
        latest_sha256="latest-hash",
        active_version=2,
        active_sha256="active-hash",
        created_at="2026-12-01T00:00:00+00:00",
        updated_at="2026-12-02T00:00:00+00:00",
        source_url="https://example.com/refund",
        show_quote=False,
        last_error=DocumentError(stage="index", message="timeout", at="2026-12-02T00:00:00+00:00"),
    )

    entry = DocumentStore._index_entry_from_manifest(manifest)
    assert entry == IndexDocumentEntry(
        doc_id="policies/refund.md",
        doc_key=doc_key,
        state=DocumentState.STORED,
        active_version=2,
        latest_version=3,
        updated_at="2026-12-02T00:00:00+00:00",
        source_url="https://example.com/refund",
        show_quote=False,
        has_error=True,
    )

    manifest.last_error = None
    assert DocumentStore._index_entry_from_manifest(manifest).has_error is False


def test_commit_manifest_change_preserves_write_order_and_modes(
    doc_store: DocumentStore,
    fake_s3: FakeS3Client,
):
    """_commit_manifest_change writes manifest, updates/removes index, then writes audit event."""
    from services.knowledge.schemas import AuditEventType, DocumentManifest

    ws = "ws-commit-helper"
    bucket = doc_store.ensure_bucket_exists(ws)
    doc_key = doc_store.get_doc_key("guide.md")
    manifest = DocumentManifest(
        schema_version=1,
        workspace_id=ws,
        doc_id="guide.md",
        doc_key=doc_key,
        doc_type=DocType.MARKDOWN,
        state=DocumentState.ACTIVE,
        latest_version=2,
        latest_sha256="sha-v2",
        active_version=2,
        active_sha256="sha-v2",
        created_at="2026-12-01T00:00:00+00:00",
        updated_at="2026-12-02T00:00:00+00:00",
        source_url="https://example.com/guide",
        show_quote=True,
    )

    put_keys: list[str] = []
    orig_put = fake_s3.put_object

    def _recording_put(*args, **kwargs):
        put_keys.append(kwargs["Key"])
        return orig_put(*args, **kwargs)

    fake_s3.put_object = _recording_put  # type: ignore[method-assign]

    audit_key = doc_store._commit_manifest_change(
        bucket,
        ws,
        manifest,
        "tester",
        AuditEventType.INDEX,
        DocumentState.STORED,
        sha256="override-sha",
        detail={"chunk_count": 5},
    )

    assert put_keys == [
        doc_store.get_manifest_key(doc_key),
        doc_store.get_index_key(),
        audit_key,
    ]
    assert [d.doc_id for d in doc_store.get_index(ws).documents] == ["guide.md"]
    events = doc_store.list_audit_events(ws, "guide.md")
    assert len(events) == 1
    assert events[0].sha256 == "override-sha"
    assert events[0].detail == {"chunk_count": 5}

    # Verify remove_from_index=True preserves write order and removes index entry
    put_keys.clear()
    manifest.state = DocumentState.DELETED
    manifest.updated_at = "2026-12-03T00:00:00+00:00"
    delete_audit_key = doc_store._commit_manifest_change(
        bucket,
        ws,
        manifest,
        "tester",
        AuditEventType.DELETE,
        DocumentState.RETRACTED,
        detail={"reason": "cleanup"},
        remove_from_index=True,
    )

    assert put_keys == [
        doc_store.get_manifest_key(doc_key),
        doc_store.get_index_key(),
        delete_audit_key,
    ]
    assert doc_store.get_index(ws).documents == []
