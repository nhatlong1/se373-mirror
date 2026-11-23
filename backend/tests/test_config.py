"""Unit tests for application configuration and environment settings."""

import os
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from core.config import ModelProvider, get_settings, load_settings

BASE_VALID_OPENAI_ENV = {
    "APP_NAME": "BizCare API",
    "APP_VERSION": "0.1.0",
    "APP_PORT": "8000",
    "QDRANT_URL": "http://127.0.0.1:6333",
    "QDRANT_API_KEY": "test-qdrant-key",
    "FS_S3_ENDPOINT": "http://127.0.0.1:8333",
    "FS_S3_REGION": "us-east-1",
    "SEAWEEDFS_ACCESS_KEY": "test-seaweedfs-access",
    "SEAWEEDFS_SECRET_KEY": "test-seaweedfs-secret",
    "EMBEDDING_ENDPOINT": "http://127.0.0.1:9379/v1",
    "EMBEDDING_MODEL": "test-embed-model",
    "MODEL_PROVIDER": "openai",
    "MODEL_ID": "test-model-id",
    "OPENAI_API_KEY": "test-openai-key",
    "OPENAI_BASE_URL": "http://127.0.0.1:11434/v1",
}


def test_settings_valid_openai():
    """Verify successful settings loading for openai provider."""
    with patch.dict(os.environ, BASE_VALID_OPENAI_ENV, clear=True):
        settings = load_settings()
        assert settings.model_provider == ModelProvider.OPENAI
        assert settings.model_id == "test-model-id"
        assert settings.qdrant_url == "http://127.0.0.1:6333"
        assert settings.qdrant_api_key == "test-qdrant-key"
        assert settings.fs_s3_endpoint == "http://127.0.0.1:8333"
        assert settings.fs_s3_region == "us-east-1"
        assert settings.seaweedfs_access_key == "test-seaweedfs-access"
        assert settings.seaweedfs_secret_key == "test-seaweedfs-secret"
        assert settings.embedding_endpoint == "http://127.0.0.1:9379/v1"
        assert settings.embedding_model == "test-embed-model"
        assert settings.openai_api_key == "test-openai-key"
        assert settings.openai_base_url == "http://127.0.0.1:11434/v1"


def test_settings_valid_gemini():
    """Verify successful settings loading for gemini provider."""
    env = dict(BASE_VALID_OPENAI_ENV)
    env["MODEL_PROVIDER"] = "gemini"
    env["MODEL_ID"] = "gemini-1.5-flash"
    env["GOOGLE_API_KEY"] = "test-gemini-key"
    with patch.dict(os.environ, env, clear=True):
        settings = load_settings()
        assert settings.model_provider == ModelProvider.GEMINI
        assert settings.model_id == "gemini-1.5-flash"
        assert settings.google_api_key == "test-gemini-key"


def test_settings_valid_vertexai():
    """Verify successful settings loading for vertexai provider."""
    env = dict(BASE_VALID_OPENAI_ENV)
    env["MODEL_PROVIDER"] = "vertexai"
    env["MODEL_ID"] = "gemini-1.5-pro"
    env["GOOGLE_PROJECT_ID"] = "test-vertex-project-123"
    with patch.dict(os.environ, env, clear=True):
        settings = load_settings()
        assert settings.model_provider == ModelProvider.VERTEXAI
        assert settings.model_id == "gemini-1.5-pro"
        assert settings.google_project_id == "test-vertex-project-123"


@pytest.mark.parametrize(
    "missing_key",
    [
        "QDRANT_URL",
        "QDRANT_API_KEY",
        "FS_S3_ENDPOINT",
        "SEAWEEDFS_ACCESS_KEY",
        "SEAWEEDFS_SECRET_KEY",
        "EMBEDDING_ENDPOINT",
        "EMBEDDING_MODEL",
        "MODEL_ID",
    ],
)
def test_settings_missing_infrastructure_or_model_id_throws(missing_key: str):
    """Verify failure when any required infrastructure endpoint, key, or MODEL_ID is missing."""
    env = dict(BASE_VALID_OPENAI_ENV)
    del env[missing_key]
    with (
        patch.dict(os.environ, env, clear=True),
        pytest.raises(ValidationError) as exc_info,
    ):
        load_settings()
    assert missing_key in str(exc_info.value)


def test_settings_missing_openai_keys_throws():
    """Verify failure when openai provider is missing api key or base url."""
    env = dict(BASE_VALID_OPENAI_ENV)
    del env["OPENAI_API_KEY"]
    with (
        patch.dict(os.environ, env, clear=True),
        pytest.raises(ValidationError) as exc_info,
    ):
        load_settings()
    assert "OPENAI_API_KEY" in str(exc_info.value)

    env2 = dict(BASE_VALID_OPENAI_ENV)
    del env2["OPENAI_BASE_URL"]
    with (
        patch.dict(os.environ, env2, clear=True),
        pytest.raises(ValidationError) as exc_info,
    ):
        load_settings()
    assert "OPENAI_BASE_URL" in str(exc_info.value)


def test_settings_missing_gemini_key_throws():
    """Verify failure when gemini provider is missing GOOGLE_API_KEY."""
    env = dict(BASE_VALID_OPENAI_ENV)
    env["MODEL_PROVIDER"] = "gemini"
    env.pop("GOOGLE_API_KEY", None)
    with (
        patch.dict(os.environ, env, clear=True),
        pytest.raises(ValidationError) as exc_info,
    ):
        load_settings()
    assert "GOOGLE_API_KEY" in str(exc_info.value)


def test_settings_missing_vertexai_project_throws():
    """Verify failure when vertexai provider is missing GOOGLE_PROJECT_ID."""
    env = dict(BASE_VALID_OPENAI_ENV)
    env["MODEL_PROVIDER"] = "vertexai"
    env.pop("GOOGLE_PROJECT_ID", None)
    with (
        patch.dict(os.environ, env, clear=True),
        pytest.raises(ValidationError) as exc_info,
    ):
        load_settings()
    assert "GOOGLE_PROJECT_ID" in str(exc_info.value)


def test_settings_invalid_provider_throws():
    """Verify failure when MODEL_PROVIDER is not an allowed enum."""
    env = dict(BASE_VALID_OPENAI_ENV)
    env["MODEL_PROVIDER"] = "unsupported_provider"
    with patch.dict(os.environ, env, clear=True), pytest.raises(ValidationError):
        load_settings()


def test_settings_invalid_port():
    """Verify validation error when port is out of range."""
    env = dict(BASE_VALID_OPENAI_ENV)
    env["APP_PORT"] = "999999"
    with patch.dict(os.environ, env, clear=True), pytest.raises(ValidationError):
        load_settings()


def test_get_settings_cached():
    """Verify get_settings returns the cached settings instance."""
    s1 = get_settings()
    s2 = get_settings()
    assert s1 is s2


def test_settings_fs_s3_region_default():
    """Verify that FS_S3_REGION defaults to us-east-1 when omitted."""
    env = dict(BASE_VALID_OPENAI_ENV)
    env.pop("FS_S3_REGION", None)
    with patch.dict(os.environ, env, clear=True):
        settings = load_settings()
        assert settings.fs_s3_region == "us-east-1"


def test_settings_empty_optional_runtime_env_vars_fall_back_to_defaults():
    """Verify empty values for restored runtime keys fall back to defaults without crashing."""
    env = dict(BASE_VALID_OPENAI_ENV)
    env.update(
        {
            "APP_PORT": "",
            "PORT": "",
            "APP_DEBUG": "",
            "DEBUG": "",
            "APP_CORS_ORIGINS": "",
            "CORS_ORIGINS": "",
            "GOOGLE_LOCATION": "",
            "GOOGLE_CLOUD_LOCATION": "",
            "EMBEDDING_USE_TASK_PROMPTING": "",
            "KNOWLEDGE_RECONCILE_ON_STARTUP": "",
        }
    )
    with patch.dict(os.environ, env, clear=True):
        settings = load_settings()
        assert settings.port == 8000
        assert settings.debug is False
        assert settings.cors_origins == ["*"]
        assert settings.google_location == "global"
        assert settings.embedding_use_task_prompting is True
        assert settings.knowledge_reconcile_on_startup is True
