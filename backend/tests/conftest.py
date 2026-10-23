"""Shared pytest fixtures for API testing."""

import os
from typing import Dict

import dotenv
import pytest

from api.deps import HEADER_WORKSPACE_ID
from core.middleware import HEADER_REQUEST_ID

TEST_MOCK_ENV = {
    "QDRANT_URL": "http://127.0.0.1:6333",
    "QDRANT_API_KEY": "test-mock-qdrant-key",
    "FS_S3_ENDPOINT": "http://127.0.0.1:8333",
    "FS_S3_REGION": "us-east-1",
    "SEAWEEDFS_ACCESS_KEY": "test-mock-access-key",
    "SEAWEEDFS_SECRET_KEY": "test-mock-secret-key",
    "EMBEDDING_ENDPOINT": "http://127.0.0.1:9379/v1",
    "EMBEDDING_MODEL": "test-mock-embed-model",
    "MODEL_PROVIDER": "openai",
    "MODEL_ID": "test-mock-model",
    "OPENAI_API_KEY": "test-mock-openai-key",
    "OPENAI_BASE_URL": "http://127.0.0.1:11434/v1",
}

# Apply default mock environment at test collection time so module-level SETTINGS initialization succeeds
for _key, _val in TEST_MOCK_ENV.items():
    if _key not in os.environ or not os.environ[_key]:
        os.environ[_key] = _val


@pytest.fixture(autouse=True)
def setup_test_env(monkeypatch):
    """Ensure pytest tests are isolated from the local .env file and have default test vars."""
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *args, **kwargs: None)
    for key, val in TEST_MOCK_ENV.items():
        if key not in os.environ or not os.environ[key]:
            monkeypatch.setenv(key, val)


@pytest.fixture
def tenant_headers() -> Dict[str, str]:
    """Provide standard tenant workspace headers."""
    return {HEADER_WORKSPACE_ID: "ws_default_test"}


@pytest.fixture
def request_id_headers() -> Dict[str, str]:
    """Provide client request correlation headers."""
    return {HEADER_REQUEST_ID: "req_test_fixed_12345"}
