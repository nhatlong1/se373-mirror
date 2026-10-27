"""Unit tests for base Pydantic schemas and shared models."""

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from schemas.base import BaseSchema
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
