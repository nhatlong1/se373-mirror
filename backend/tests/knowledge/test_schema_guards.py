"""Tests for Phase 1: Schemas, Embedder Validation & Pre-flight Guards."""

from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError

from services.knowledge.document_store import validate_workspace_id
from services.knowledge.embedder import TARGET_VECTOR_DIMENSION, KnowledgeEmbedder
from services.knowledge.schemas import (
    AuditEvent,
    AuditEventType,
    ChunkMetadata,
    DocType,
    DocumentIngestionStatus,
    DocumentManifest,
    DocumentMetadata,
    DocumentState,
    IngestionStatus,
    make_chunk_id,
)


def test_ingestion_status_enum_values():
    """Verify IngestionStatus and DocumentState enums define all required states without extrapolation."""
    expected_members = {
        "STORED": "STORED",
        "ACTIVE": "ACTIVE",
        "RETRACTED": "RETRACTED",
        "DELETED": "DELETED",
        "FAILED": "FAILED",
        "UNCHANGED": "UNCHANGED",
        "SKIPPED": "SKIPPED",
    }
    for name, value in expected_members.items():
        assert hasattr(IngestionStatus, name)
        assert getattr(IngestionStatus, name).value == value

    # Verify DocumentIngestionStatus uses strictly IngestionStatus
    status_item = DocumentIngestionStatus(
        doc_id="policies/leave.md",
        uri="policies/leave.md",
        status=IngestionStatus.ACTIVE,
    )
    assert status_item.status == IngestionStatus.ACTIVE
    assert isinstance(status_item.status, IngestionStatus)

    # Prohibit value extrapolation: "indexed" is NOT equal to ACTIVE
    assert status_item.status != "indexed"


def test_document_metadata_schema_section_6():
    """Verify DocumentMetadata matches Section 6 versions/{n}/meta.json contract."""
    meta = DocumentMetadata(
        schema_version=1,
        doc_id="policies/hr/leave.md",
        doc_key="e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        version=3,
        filename="leave.md",
        doc_type=DocType.MARKDOWN,
        title="Leave Policy",
        size_bytes=1234,
        sha256="bba329b8918239019b8813f8b724f8d227ff47bc230e7040aa9d40a5a3a7f805",
        content_key="documents/e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855/versions/000003/content",
        created_at="2026-10-24T12:00:00Z",
        created_by="actor",
        indexed_at=None,
        chunk_count=None,
        content_deleted_at=None,
    )
    assert meta.schema_version == 1
    assert meta.doc_id == "policies/hr/leave.md"
    assert (
        meta.doc_key
        == "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    )
    assert meta.version == 3
    assert isinstance(meta.version, int)
    assert meta.filename == "leave.md"
    assert meta.doc_type == DocType.MARKDOWN
    assert meta.title == "Leave Policy"
    assert meta.size_bytes == 1234
    assert (
        meta.sha256
        == "bba329b8918239019b8813f8b724f8d227ff47bc230e7040aa9d40a5a3a7f805"
    )
    assert meta.created_by == "actor"

    # Verify version must be integer >= 1
    with pytest.raises(ValidationError):
        DocumentMetadata(
            schema_version=1,
            doc_id="policies/hr/leave.md",
            doc_key="hex",
            version="not_an_int",  # Prohibited string version
            filename="leave.md",
            doc_type=DocType.MARKDOWN,
            title="Leave Policy",
            size_bytes=100,
            sha256="hex",
            content_key="key",
            created_at="2026-10-24T12:00:00Z",
            created_by="actor",
        )

    # Verify extra field extrapolation is prohibited
    with pytest.raises(ValidationError):
        DocumentMetadata.model_validate(
            {
                "schema_version": 1,
                "doc_id": "policies/hr/leave.md",
                "doc_key": "hex",
                "version": 1,
                "filename": "leave.md",
                "doc_type": DocType.MARKDOWN,
                "title": "Leave Policy",
                "size_bytes": 100,
                "sha256": "hex",
                "content_key": "key",
                "created_at": "2026-10-24T12:00:00Z",
                "created_by": "actor",
                "extra_field": "prohibited",
            }
        )


def test_document_manifest_schema_section_5():
    """Verify DocumentManifest matches Section 5 manifest.json contract."""
    manifest = DocumentManifest(
        schema_version=1,
        workspace_id="test-ws",
        doc_id="policies/hr/leave.md",
        doc_key="e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        doc_type=DocType.MARKDOWN,
        state=DocumentState.ACTIVE,
        latest_version=4,
        latest_sha256="hex4",
        active_version=3,
        active_sha256="hex3",
        indexed_version=3,
        created_at="2026-10-24T10:00:00Z",
        updated_at="2026-10-24T12:00:00Z",
    )
    assert manifest.state == DocumentState.ACTIVE
    assert manifest.latest_version == 4
    assert manifest.active_version == 3
    assert manifest.indexed_version == 3


def test_chunk_metadata_payload_contract():
    """Verify ChunkMetadata contract strictly adheres to Section 9 Qdrant payload."""
    metadata = ChunkMetadata(
        doc_id="policies/leave.md",
        content_sha256="bba329b8918239019b8813f8b724f8d227ff47bc230e7040aa9d40a5a3a7f805",
        version=1,
        title="Chính sách nghỉ phép",
        doc_type=DocType.MARKDOWN,
        location="Chính sách > Nghỉ phép năm",
        heading_path=["Chính sách", "Nghỉ phép năm"],
        chunk_index=0,
        chunk_count=3,
        embedding_model="text-embedding-3-small",
        indexed_at="2026-10-24T12:00:00Z",
        page_content="Nhân viên có 12 ngày nghỉ phép hàng năm.",
    )
    assert metadata.doc_id == "policies/leave.md"
    assert (
        metadata.content_sha256
        == "bba329b8918239019b8813f8b724f8d227ff47bc230e7040aa9d40a5a3a7f805"
    )
    assert metadata.version == 1
    assert isinstance(metadata.version, int)
    assert metadata.title == "Chính sách nghỉ phép"
    assert metadata.doc_type == DocType.MARKDOWN
    assert metadata.location == "Chính sách > Nghỉ phép năm"
    assert metadata.heading_path == ["Chính sách", "Nghỉ phép năm"]
    assert metadata.chunk_index == 0
    assert metadata.chunk_count == 3
    assert metadata.embedding_model == "text-embedding-3-small"
    assert metadata.indexed_at == "2026-10-24T12:00:00Z"
    assert metadata.page_content == "Nhân viên có 12 ngày nghỉ phép hàng năm."

    # Section 9 drops: status, workspace_id, uri, doc_key from vector payload
    dumped = metadata.model_dump()
    assert "status" not in dumped
    assert "workspace_id" not in dumped
    assert "uri" not in dumped
    assert "doc_key" not in dumped
    assert "section" not in dumped

    # Verify extra fields are forbidden (prohibited extrapolation)
    with pytest.raises(ValidationError):
        ChunkMetadata.model_validate(
            {
                "doc_id": "policies/leave.md",
                "content_sha256": "hex",
                "version": 1,
                "title": "Title",
                "doc_type": DocType.MARKDOWN,
                "location": "Location",
                "heading_path": [],
                "chunk_index": 0,
                "chunk_count": 1,
                "embedding_model": "model",
                "indexed_at": "2026-10-24T12:00:00Z",
                "page_content": "Text",
                "extra_field": "prohibited",
            }
        )

    # Verify version must be an int (not a string)
    with pytest.raises(ValidationError):
        ChunkMetadata(
            doc_id="policies/leave.md",
            content_sha256="hex",
            version="version-string",
            title="Title",
            doc_type=DocType.MARKDOWN,
            location="Location",
            heading_path=[],
            chunk_index=0,
            chunk_count=1,
            embedding_model="model",
            indexed_at="2026-10-24T12:00:00Z",
            page_content="Text",
        )


def test_audit_event_schema_section_7():
    """Verify AuditEvent matches Section 7 contract with typed AuditEventType and DocumentState."""
    event = AuditEvent(
        event_id="e0000000-0000-0000-0000-000000000001",
        at="2026-10-24T12:00:00Z",
        actor="reviewer",
        doc_id="policies/hr/leave.md",
        event=AuditEventType.INGEST,
        from_state=DocumentState.NONE,
        to_state=DocumentState.STORED,
        version=1,
        sha256="bba329b8918239019b8813f8b724f8d227ff47bc230e7040aa9d40a5a3a7f805",
        detail={},
    )
    assert event.event == AuditEventType.INGEST
    assert event.from_state == DocumentState.NONE
    assert event.to_state == DocumentState.STORED
    assert event.version == 1
    key = event.format_key(
        "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    )
    assert (
        key
        == "audit/e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855/20261024T120000Z-e0000000-0000-0000-0000-000000000001.json"
    )


def test_embedder_dimension_mismatch_raises_value_error(monkeypatch):
    """Verify KnowledgeEmbedder raises ValueError when dimension != 768."""
    embedder = KnowledgeEmbedder(
        endpoint_url="http://fake-embed-endpoint/v1",
        model_name="fake-model",
        api_key="fake-key",
    )

    # Mock client.embed_documents to return 1024-dimension vector
    fake_client = MagicMock()
    fake_client.embed_documents.return_value = [[0.1] * 1024]
    monkeypatch.setattr(embedder, "_client", fake_client)

    with pytest.raises(ValueError, match=f"expected {TARGET_VECTOR_DIMENSION}"):
        embedder.embed_texts(["sample text"])


def test_workspace_id_validation_valid():
    """Verify valid workspace IDs pass regex validation."""
    valid_ids = [
        "team-a",
        "ws-1",
        "abc",
        "a1-b2-c3",
        "workspace-production-01",
        "a" * 60,
    ]
    for wid in valid_ids:
        assert validate_workspace_id(wid) == wid


def test_workspace_id_validation_invalid():
    """Verify invalid workspace IDs raise ValueError."""
    invalid_ids = [
        "",
        "a",
        "ab",
        "Team_A",
        "team_a",
        "TEAM-A",
        "-teama",
        "teama-",
        "my ws",
        "ws/1",
        "a" * 61,
        "team.a",
        "team@a",
    ]
    for wid in invalid_ids:
        with pytest.raises(ValueError, match="workspace_id"):
            validate_workspace_id(wid)


def test_make_chunk_id_deterministic():
    """Verify make_chunk_id generates deterministic chunk IDs and point UUIDs."""
    import uuid

    doc_key = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    id0 = make_chunk_id(doc_key, 0)
    id1 = make_chunk_id(doc_key, 1)

    assert id0 == f"{doc_key}_0"
    assert id1 == f"{doc_key}_1"
    assert id0 != id1

    # Determinism across multiple calls
    assert make_chunk_id(doc_key, 0) == id0

    # Deterministic UUID generation via uuid5
    u0_a = uuid.uuid5(uuid.NAMESPACE_DNS, id0)
    u0_b = uuid.uuid5(uuid.NAMESPACE_DNS, id0)
    assert u0_a == u0_b

    # Input validation
    with pytest.raises(ValueError, match="doc_key"):
        make_chunk_id("", 0)
    with pytest.raises(ValueError, match="index"):
        make_chunk_id(doc_key, -1)


def test_make_chunk_id_version_and_generation_disjoint():
    """Verify make_chunk_id scopes IDs by content_sha256 and index_generation."""
    doc_key = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    sha_v1 = "a" * 64
    sha_v2 = "b" * 64

    id_v1 = make_chunk_id(doc_key, 0, content_sha256=sha_v1)
    id_v2 = make_chunk_id(doc_key, 0, content_sha256=sha_v2)
    assert id_v1 != id_v2
    assert id_v1 == make_chunk_id(doc_key, 0, content_sha256=sha_v1)

    # Same-content reindex with distinct index_generation produces disjoint IDs
    id_gen1 = make_chunk_id(
        doc_key, 0, content_sha256=sha_v1, index_generation="gen-1"
    )
    id_gen2 = make_chunk_id(
        doc_key, 0, content_sha256=sha_v1, index_generation="gen-2"
    )
    assert id_gen1 != id_gen2
    assert id_gen1 != id_v1
    assert id_gen1 == make_chunk_id(
        doc_key, 0, content_sha256=sha_v1, index_generation="gen-1"
    )

    with pytest.raises(ValueError, match="content_sha256"):
        make_chunk_id(doc_key, 0, content_sha256="   ")
    with pytest.raises(ValueError, match="index_generation"):
        make_chunk_id(doc_key, 0, content_sha256=sha_v1, index_generation="   ")


def test_chunk_metadata_staging_and_generation_defaults():
    """ChunkMetadata defaults is_staging=False and index_generation=None for legacy payload compatibility."""
    legacy_payload = {
        "doc_id": "policies/return.md",
        "content_sha256": "a" * 64,
        "version": 1,
        "title": "Return Policy",
        "doc_type": "markdown",
        "location": "Return Policy",
        "heading_path": ["Return Policy"],
        "chunk_index": 0,
        "chunk_count": 1,
        "embedding_model": "test-model",
        "indexed_at": "2026-11-21T00:00:00Z",
        "page_content": "30-day return window.",
    }
    meta = ChunkMetadata.model_validate(legacy_payload)
    assert meta.is_staging is False
    assert meta.index_generation is None

    staged = ChunkMetadata.model_validate(
        {**legacy_payload, "is_staging": True, "index_generation": "gen-abc"}
    )
    assert staged.is_staging is True
    assert staged.index_generation == "gen-abc"
