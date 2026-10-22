"""Shared pytest fixtures for API testing."""

from typing import Dict

import pytest

from api.deps import HEADER_WORKSPACE_ID
from core.middleware import HEADER_REQUEST_ID


@pytest.fixture
def tenant_headers() -> Dict[str, str]:
    """Provide standard tenant workspace headers."""
    return {HEADER_WORKSPACE_ID: "ws_default_test"}


@pytest.fixture
def request_id_headers() -> Dict[str, str]:
    """Provide client request correlation headers."""
    return {HEADER_REQUEST_ID: "req_test_fixed_12345"}
