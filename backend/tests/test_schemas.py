"""Unit tests for base Pydantic schemas and shared models."""

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from core.base_schema import BaseSchema
from schemas.common import (
    ErrorEnvelope,
    HealthResponse,
    RFC9457Error,
    TenantContext,
)


class DummySchema(BaseSchema):
    """Test schema subclassing BaseSchema."""

    name: str


def test_base_schema_strips_whitespace():
    """Verify that string fields automatically strip leading and trailing whitespace."""
    instance = DummySchema(name="  hello world  ")
    assert instance.name == "hello world"


def test_base_schema_forbids_extra_fields():
    """Verify that extra fields raise a validation error."""
    with pytest.raises(ValidationError):
        DummySchema.model_validate({"name": "test", "extra_field": "forbidden"})


def test_health_response_defaults():
    """Verify HealthResponse model serialization and fields."""
    now = datetime.now(UTC)
    health = HealthResponse(version="0.1.0", timestamp=now)
    assert health.status == "ok"
    assert health.version == "0.1.0"
    assert health.timestamp == now


def test_rfc9457_error_schema():
    """Verify RFC 9457 problem detail error model structure."""
    error = RFC9457Error(
        type="https://example.com/probs/bad-request",
        title="Bad Request",
        status=400,
        detail="Workspace header missing",
        instance="/api/v1/chat",
    )
    envelope = ErrorEnvelope(error=error)
    assert envelope.error.status == 400
    assert envelope.error.title == "Bad Request"
    assert envelope.error.detail == "Workspace header missing"
    assert envelope.error.type == "https://example.com/probs/bad-request"
    assert envelope.error.instance == "/api/v1/chat"


def test_tenant_context_validation():
    """Verify TenantContext validation rules for workspace_id."""
    ctx = TenantContext(workspace_id="  ws_123  ")
    assert ctx.workspace_id == "ws_123"

    with pytest.raises(ValidationError):
        TenantContext(workspace_id="")


def test_operation_schemas_and_validation():
    """Verify OperationEvent, OperationHandle, and ErrorInfo schemas."""
    from services.knowledge.schemas import (
        STAGE_SEQUENCES,
        ErrorInfo,
        OperationErrorCode,
        OperationEvent,
        OperationHandle,
        OperationKind,
        OperationStage,
        OperationStatus,
    )

    err = ErrorInfo(
        code=OperationErrorCode.PARSE_FAILED,
        message="  Failed to parse Markdown  ",
    )
    assert err.code == OperationErrorCode.PARSE_FAILED
    assert err.message == "Failed to parse Markdown"

    now = datetime.now(UTC)
    handle = OperationHandle(
        op_id="op-1",
        workspace_id="ws-1",
        doc_id="doc-1",
        kind=OperationKind.INGEST,
        submitted_at=now,
    )
    assert handle.status == OperationStatus.QUEUED
    assert handle.submitted_at == now

    ev = OperationEvent(
        op_id="op-1",
        kind=OperationKind.INGEST,
        workspace_id="ws-1",
        doc_id="doc-1",
        seq=1,
        at=now,
        status=OperationStatus.RUNNING,
        stage=OperationStage.PARSED,
        stage_index=1,
        stage_count=len(STAGE_SEQUENCES[OperationKind.INGEST]),
    )
    assert ev.seq == 1
    assert ev.stage == OperationStage.PARSED
    assert ev.error is None

    # Verify forbidding extra fields
    with pytest.raises(ValidationError):
        OperationEvent.model_validate(
            {
                "op_id": "op-1",
                "kind": "ingest",
                "workspace_id": "ws-1",
                "doc_id": "doc-1",
                "seq": 1,
                "at": now.isoformat(),
                "status": "RUNNING",
                "stage": "PARSED",
                "stage_index": 1,
                "stage_count": 5,
                "extra": "forbidden",
            }
        )
