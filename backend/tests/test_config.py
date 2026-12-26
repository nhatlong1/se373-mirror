"""Unit tests for application configuration and environment settings."""

import os
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from core.config import ModelProvider, Settings, get_settings, load_settings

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


@pytest.mark.parametrize("blank", ["", "   "])
def test_settings_empty_optional_runtime_env_vars_fall_back_to_defaults(blank: str):
    """Blank optional runtime keys fall back to Pydantic defaults without crashing."""
    env = dict(BASE_VALID_OPENAI_ENV)
    env.update(
        {
            "APP_NAME": blank,
            "APP_VERSION": blank,
            "APP_ENV": blank,
            "APP_HOST": blank,
            "APP_PORT": blank,
            "PORT": blank,
            "APP_DEBUG": blank,
            "DEBUG": blank,
            "APP_CORS_ORIGINS": blank,
            "CORS_ORIGINS": blank,
            "QDRANT_GRPC_URL": blank,
            "FS_S3_REGION": blank,
            "MODEL_PROVIDER": blank,
            "GOOGLE_LOCATION": blank,
            "GOOGLE_CLOUD_LOCATION": blank,
            "EMBEDDING_USE_TASK_PROMPTING": blank,
            "EMBEDDING_TASK_INDEXING_PROMPT": blank,
            "EMBEDDING_TASK_SEARCH_PROMPT": blank,
            "EMBEDDING_TASK_QA_PROMPT": blank,
            "EMBEDDING_TASK_FACTCHECKING_PROMPT": blank,
            "EMBEDDING_TASK_CLASSIFICATION_PROMPT": blank,
            "EMBEDDING_TASK_CLUSTERING_PROMPT": blank,
            "EMBEDDING_TASK_SIMILARITY_PROMPT": blank,
            "KNOWLEDGE_RECONCILE_ON_STARTUP": blank,
            "RATE_LIMIT_TRUSTED_PROXIES": blank,
        }
    )
    with patch.dict(os.environ, env, clear=True):
        settings = load_settings()
        assert settings.app_name == "BizCare API"
        assert settings.app_version == "0.1.0"
        assert settings.app_env == "development"
        assert settings.host == "0.0.0.0"
        assert settings.port == 8000
        assert settings.debug is False
        assert settings.cors_origins == ["http://localhost:3000"]
        assert settings.qdrant_grpc_url is None
        assert settings.fs_s3_region == "us-east-1"
        assert settings.model_provider == ModelProvider.OPENAI
        assert settings.google_location == "global"
        assert settings.embedding_use_task_prompting is True
        assert settings.embedding_task_indexing_prompt == "title: {title} | text: {content}"
        assert settings.embedding_task_search_prompt == "task: search result | query: {query}"
        assert settings.embedding_task_qa_prompt == "task: question answering | query: {query}"
        assert settings.embedding_task_factchecking_prompt == "task: fact checking | query: {query}"
        assert settings.embedding_task_classification_prompt == "task: classification | query: {query}"
        assert settings.embedding_task_clustering_prompt == "task: clustering | query: {query}"
        assert settings.embedding_task_similarity_prompt == "task: sentence similarity | query: {query}"
        assert settings.knowledge_reconcile_on_startup is True
        assert settings.rate_limit_trusted_proxies == []


@pytest.mark.parametrize("blank", ["", "   "])
def test_settings_vertexai_blank_google_location_defaults_to_global(blank: str):
    """Verify vertexai defaults google_location to global when blank."""
    env = dict(BASE_VALID_OPENAI_ENV)
    env["MODEL_PROVIDER"] = "vertexai"
    env["GOOGLE_PROJECT_ID"] = "test-proj"
    env["GOOGLE_LOCATION"] = blank
    with patch.dict(os.environ, env, clear=True):
        settings = load_settings()
        assert settings.model_provider == ModelProvider.VERTEXAI
        assert settings.google_location == "global"


@pytest.mark.parametrize(
    "key",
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
@pytest.mark.parametrize("blank", ["", "   "])
def test_settings_blank_infrastructure_or_model_id_throws(key: str, blank: str):
    """Verify blank values for required infrastructure keys or MODEL_ID fail fast."""
    env = dict(BASE_VALID_OPENAI_ENV)
    env[key] = blank
    with (
        patch.dict(os.environ, env, clear=True),
        pytest.raises(ValidationError) as exc_info,
    ):
        load_settings()
    assert key in str(exc_info.value)


@pytest.mark.parametrize(
    ("provider", "key"),
    [
        ("openai", "OPENAI_API_KEY"),
        ("openai", "OPENAI_BASE_URL"),
        ("gemini", "GOOGLE_API_KEY"),
        ("vertexai", "GOOGLE_PROJECT_ID"),
    ],
)
@pytest.mark.parametrize("blank", ["", "   "])
def test_settings_blank_active_provider_credentials_throws(provider: str, key: str, blank: str):
    """Verify blank active-provider credentials fail fast."""
    env = dict(BASE_VALID_OPENAI_ENV)
    env["MODEL_PROVIDER"] = provider
    env[key] = blank
    with (
        patch.dict(os.environ, env, clear=True),
        pytest.raises(ValidationError) as exc_info,
    ):
        load_settings()
    assert key in str(exc_info.value)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("APP_DEBUG", "maybe"),
        ("APP_PORT", "not-a-port"),
        ("APP_CORS_ORIGINS", " , "),
        ("MODEL_PROVIDER", "unsupported_provider"),
        ("EMBEDDING_USE_TASK_PROMPTING", "maybe"),
        ("KNOWLEDGE_RECONCILE_ON_STARTUP", "maybe"),
        ("RATE_LIMIT_TRUSTED_PROXIES", " , "),
        ("RATE_LIMIT_TRUSTED_PROXIES", "not-an-ip"),
        ("RATE_LIMIT_TRUSTED_PROXIES", "10.0.0.0/99"),
        ("RATE_LIMIT_TRUSTED_PROXIES", "127.0.0.1, bad-cidr"),
    ],
)
def test_settings_invalid_non_empty_optional_values_throws(key: str, value: str):
    """Verify non-empty invalid values for optional keys fail fast."""
    env = dict(BASE_VALID_OPENAI_ENV)
    env[key] = value
    with patch.dict(os.environ, env, clear=True), pytest.raises(ValidationError):
        load_settings()


def test_settings_removes_unused_embedding_timeout_and_retry_knobs():
    """Verify removed embedding timeout/retry settings are absent and ignored if blank in env."""
    assert "embedding_timeout_seconds" not in Settings.model_fields
    assert "embedding_max_retries" not in Settings.model_fields

    env = dict(BASE_VALID_OPENAI_ENV)
    env.update(
        {
            "EMBEDDING_TIMEOUT_SECONDS": "",
            "EMBEDDING_MAX_RETRIES": "",
        }
    )
    with patch.dict(os.environ, env, clear=True):
        settings = load_settings()
        assert settings.embedding_endpoint == "http://127.0.0.1:9379/v1"
        assert settings.embedding_model == "test-embed-model"


def test_settings_rate_limit_trusted_proxies_defaults_and_parses_cidrs():
    """Verify RATE_LIMIT_TRUSTED_PROXIES defaults to empty and accepts valid IPs/CIDRs."""
    with patch.dict(os.environ, BASE_VALID_OPENAI_ENV, clear=True):
        settings = load_settings()
        assert settings.rate_limit_trusted_proxies == []

    env = dict(BASE_VALID_OPENAI_ENV)
    env["RATE_LIMIT_TRUSTED_PROXIES"] = "127.0.0.1, 10.0.0.0/8, ::1, 2001:db8::/32"
    with patch.dict(os.environ, env, clear=True):
        settings = load_settings()
        assert settings.rate_limit_trusted_proxies == [
            "127.0.0.1",
            "10.0.0.0/8",
            "::1",
            "2001:db8::/32",
        ]


def test_settings_cors_origins_multiple_valid():
    """Verify comma-separated http(s) origins are parsed and stripped cleanly."""
    env = dict(BASE_VALID_OPENAI_ENV)
    env["APP_CORS_ORIGINS"] = "http://localhost:3000, https://app.example.com"
    with patch.dict(os.environ, env, clear=True):
        settings = load_settings()
        assert settings.cors_origins == [
            "http://localhost:3000",
            "https://app.example.com",
        ]


@pytest.mark.parametrize("app_env", ["development", "staging", "production"])
@pytest.mark.parametrize(
    "raw_origins",
    [
        "*",
        "http://localhost:3000,*",
        "https://*.example.com",
    ],
)
def test_settings_rejects_wildcard_cors_origins(app_env: str, raw_origins: str):
    """Verify wildcard CORS origins fail fast at startup in every environment."""
    env = dict(BASE_VALID_OPENAI_ENV)
    env["APP_ENV"] = app_env
    env["APP_CORS_ORIGINS"] = raw_origins
    with (
        patch.dict(os.environ, env, clear=True),
        pytest.raises(ValidationError) as exc_info,
    ):
        load_settings()
    assert "APP_CORS_ORIGINS" in str(exc_info.value)


@pytest.mark.parametrize(
    "invalid_origin",
    [
        "http://localhost:3000/",
        "https://app.example.com/",
        "localhost:3000",
        "ftp://app.example.com",
        "https://app.example.com/api",
        "https://app.example.com?foo=bar",
        "https://user:pass@app.example.com",  # pragma: allowlist secret
    ],
)
def test_settings_rejects_malformed_cors_origins(invalid_origin: str):
    """Verify malformed CORS origins (trailing slash, missing/bad scheme, path, credentials) fail fast."""
    env = dict(BASE_VALID_OPENAI_ENV)
    env["APP_CORS_ORIGINS"] = invalid_origin
    with (
        patch.dict(os.environ, env, clear=True),
        pytest.raises(ValidationError) as exc_info,
    ):
        load_settings()
    assert "APP_CORS_ORIGINS" in str(exc_info.value)


def test_settings_valkey_defaults_and_overrides():
    """Verify Valkey auth session cache settings default cleanly and accept valid overrides."""
    with patch.dict(os.environ, BASE_VALID_OPENAI_ENV, clear=True):
        settings = load_settings()
        assert settings.valkey_url is None
        assert settings.auth_session_cache_ttl_seconds == 300
        assert settings.valkey_socket_timeout_seconds == 0.5

    env = dict(BASE_VALID_OPENAI_ENV)
    env["VALKEY_URL"] = "valkey://127.0.0.1:6379/0"
    env["AUTH_SESSION_CACHE_TTL_SECONDS"] = "120"
    env["VALKEY_SOCKET_TIMEOUT_SECONDS"] = "1.25"
    with patch.dict(os.environ, env, clear=True):
        settings = load_settings()
        assert settings.valkey_url == "valkey://127.0.0.1:6379/0"
        assert settings.auth_session_cache_ttl_seconds == 120
        assert settings.valkey_socket_timeout_seconds == 1.25
        assert "valkey://127.0.0.1:6379/0" not in repr(settings)
