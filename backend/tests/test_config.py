"""Unit tests for application configuration and environment settings."""

import os
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from core.config import get_settings, load_settings


def test_settings_defaults():
    """Verify default values when no environment variables are set."""
    with patch.dict(os.environ, {}, clear=True):
        settings = load_settings()
        assert settings.app_name == "BizCare API"
        assert settings.app_version == "0.1.0"
        assert settings.app_env == "development"
        assert settings.host == "0.0.0.0"
        assert settings.port == 8000
        assert settings.debug is False
        assert settings.cors_origins == ["*"]
        assert settings.qdrant_url == "http://127.0.0.1:6333"
        assert settings.fs_s3_endpoint == "http://127.0.0.1:8333"


def test_settings_custom_env():
    """Verify parsing custom environment variables."""
    env_vars = {
        "APP_NAME": "Custom Helpdesk",
        "APP_PORT": "9000",
        "APP_DEBUG": "true",
        "APP_CORS_ORIGINS": "https://example.com, https://admin.example.com",
        "QDRANT_URL": "http://qdrant.internal:6333",
        "SEAWEEDFS_ACCESS_KEY": "master_admin_access",
        "SEAWEEDFS_SECRET_KEY": "master_admin_secret",
        "MODEL_PROVIDER": "openai-compatible",
        "OPENAI_BASE_URL": "http://localhost:11434/v1",
        "GOOGLE_PROJECT_ID": "my-vertex-project",
    }
    with patch.dict(os.environ, env_vars, clear=True):
        settings = load_settings()
        assert settings.app_name == "Custom Helpdesk"
        assert settings.port == 9000
        assert settings.debug is True
        assert settings.cors_origins == [
            "https://example.com",
            "https://admin.example.com",
        ]
        assert settings.qdrant_url == "http://qdrant.internal:6333"
        assert settings.seaweedfs_access_key == "master_admin_access"
        assert settings.seaweedfs_secret_key == "master_admin_secret"
        assert settings.model_provider == "openai-compatible"
        assert settings.openai_base_url == "http://localhost:11434/v1"
        assert settings.google_project_id == "my-vertex-project"


def test_settings_invalid_port():
    """Verify validation error when port is out of range."""
    with (
        patch.dict(os.environ, {"APP_PORT": "999999"}, clear=True),
        pytest.raises(ValidationError),
    ):
        load_settings()


def test_get_settings_cached():
    """Verify get_settings returns the singleton SETTINGS constant."""
    s1 = get_settings()
    s2 = get_settings()
    assert s1 is s2
