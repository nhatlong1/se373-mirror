"""Application configuration: platform settings and per-workspace agent configuration.

Three layers:

1. Pydantic model defaults (`Settings`, `AgentConfig`, `WorkspaceAgentFile`) are the only place a
   default is declared.
2. `.env` supplies platform secrets, endpoints, model names, and limits; see `.env.example`.
3. `<WORKSPACE_CONFIG_DIR>/<workspace_id>/agent.yaml` lets a business override workspace policy
   (relevance threshold, compaction thresholds, retention, staff hours, sealed API token). Next to
   it live the workspace's `policy.yaml` and `brand_voice.md`.

`load_settings()` maps the environment to `Settings`;
`load_agent_config(workspace_id)` maps the environment plus the workspace file to
`AgentConfig`. Unset or blank optional variables fall back to model defaults;
non-empty values pass through unmodified so Pydantic rejects invalid input.
"""

import ipaddress
import json
import logging
import os
import re
from datetime import date, datetime, time
from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import dotenv
import yaml
from pydantic import (
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from core.base_schema import BaseSchema
from core.url_validation import validate_outbound_url

try:
    dotenv.load_dotenv()
except PermissionError:  # logging-guardrail: ignore[silent-except]: sandboxed environments may disallow reading .env
    pass

REPO_ROOT = Path(__file__).resolve().parents[3]

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------------------------------------
# Structural constants only. Policy defaults live in the Pydantic models below (`Settings`, `AgentConfig`,
# `WorkspaceAgentFile`), so each default has one declaration and the loaders only map inputs to fields.
# ---------------------------------------------------------------------------------------------------------
DEFAULT_WORKSPACE_CONFIG_DIR = REPO_ROOT / "mock_apis" / "data"
DEFAULT_WIDGET_HOST_DOMAIN = "localhost"
DEFAULT_WIDGET_SESSION_TTL_SECONDS = 3600
DEFAULT_WIDGET_SESSION_REFRESH_GRACE_SECONDS = 7 * 24 * 3600
DEFAULT_WIDGET_SECURITY_CACHE_TTL_SECONDS = 5.0
WIDGET_SESSION_SECRET_ENV = "WIDGET_SESSION_SECRET"  # pragma: allowlist secret
WIDGET_SESSION_KEY_FILE = ".widget_session.key"
# Portal (P3-T11): channel connections, Meta Graph API.
DEFAULT_CHANNELS_DB = REPO_ROOT / "data" / "channels.db"
DEFAULT_KB_INGEST_ROOT_DIR = REPO_ROOT / "data" / "kb_ingest"
DEFAULT_GRAPH_API_BASE = "https://graph.facebook.com"
DEFAULT_GRAPH_API_VERSION = "v24.0"
DEFAULT_GRAPH_TIMEOUT_SECONDS = 10.0
MAX_BRAND_VOICE_CHARS = 4000
MAX_GREETING_CHARS = 300
MAX_ALLOWED_DOMAINS = 20

# Used only when a workspace has no brand_voice.md yet.
DEFAULT_BRAND_VOICE = (
    "- Xưng 'em', gọi khách là 'anh/chị', mở đầu câu trả lời bằng 'Dạ' và kết thúc lịch sự ('ạ').\n"
    "- Câu trả lời rõ ràng, ngắn gọn, không hứa ngoài chính sách."
)

AGENT_FILE = "agent.yaml"
POLICY_FILE = "policy.yaml"
BRAND_VOICE_FILE = "brand_voice.md"
WIDGET_FILE = "widget.json"
META_FILE_NAME = "meta.json"
SEALED_PREFIX = "sealed:"
# Storage invariant shared by Qdrant collections and SeaweedFS buckets.
WORKSPACE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,58}[a-z0-9]$")
UC02_TOOL_NAMES: tuple[str, ...] = ("search_kb", "list_documents", "read_chunks", "query_table")


def _validate_uc02_tool_names(values: list[str] | set[str] | frozenset[str]) -> list[str]:
    valid = set(UC02_TOOL_NAMES)
    normalized: list[str] = []
    for item in values:
        name = str(item).strip().lower()
        if not name:
            continue
        if name not in valid:
            raise ValueError(f"Unknown UC-02 tool name {item!r}; expected one of {sorted(valid)}")
        if name not in normalized:
            normalized.append(name)
    return normalized


def _parse_bool_env(name: str) -> bool | None:
    raw = _env(name, allow_empty=True)
    if raw is None:
        return None
    low = raw.strip().lower()
    if low in ("1", "true", "yes", "on"):
        return True
    if low in ("0", "false", "no", "off"):
        return False
    raise ConfigError(f"{name} must be a boolean (true/false), got {raw!r}")


class ModelProvider(StrEnum):
    """Supported model provider enum values.

    Attributes:
        OPENAI: OpenAI or OpenAI-compatible model endpoint (e.g. LiteRT, vLLM, Ollama).
            Requires OPENAI_API_KEY and OPENAI_BASE_URL.
        GEMINI: Google Gemini API via langchain-google-genai.
            Requires GOOGLE_API_KEY.
        VERTEXAI: Google Cloud Vertex AI via Google Cloud project SDK.
            Requires GOOGLE_PROJECT_ID.
    """

    OPENAI = "openai"
    GEMINI = "gemini"
    VERTEXAI = "vertexai"


class LogFormat(StrEnum):
    """Supported application log output formats."""

    JSON = "json"
    TEXT = "text"


VALID_LOG_LEVELS = frozenset({"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"})


class Settings(BaseSchema):
    """Pydantic-validated application runtime settings."""

    # Application metadata
    app_name: str = Field(
        default="BizCare API",
        min_length=1,
        description="Application display name.",
    )
    app_version: str = Field(
        default="0.1.0",
        min_length=1,
        description="Semantic version of the backend API.",
    )
    app_env: str = Field(
        default="development",
        min_length=1,
        description="Runtime environment: development, staging, or production.",
    )
    debug: bool = Field(
        default=False,
        description="Debug flag controlling verbose logs and exception traces.",
    )
    log_level: str = Field(
        default="INFO",
        description=(
            "Root logging level (DEBUG, INFO, WARNING, ERROR, CRITICAL). "
            "Defaults to DEBUG when debug=True and LOG_LEVEL is unset."
        ),
    )
    log_format: LogFormat = Field(
        default=LogFormat.TEXT,
        description=(
            "Log output format ('json' or 'text'). Defaults to 'json' in staging/production and 'text' in development."
        ),
    )

    # Server binding
    host: str = Field(
        default="0.0.0.0",
        min_length=1,
        description="Network interface for Uvicorn server.",
    )
    port: int = Field(
        default=8000,
        ge=1,
        le=65535,
        description="Port number for Uvicorn server.",
    )

    # Cross-Origin Resource Sharing
    cors_origins: list[str] = Field(
        default=["http://localhost:3000"],
        description="Allowed CORS origin domains.",
    )

    # Rate Limiting (sliding window per client IP)
    rate_limit_enabled: bool = Field(
        default=True,
        description="Enable in-memory sliding-window rate limiting middleware.",
    )
    rate_limit_window_seconds: int = Field(
        default=60,
        ge=1,
        le=3600,
        description="Sliding-window duration in seconds for rate limits.",
    )
    rate_limit_chat_rpm: int = Field(
        default=20,
        ge=1,
        description="Maximum LLM chat requests per window per client IP.",
    )
    rate_limit_auth_rpm: int = Field(
        default=15,
        ge=1,
        description="Maximum auth login/register requests per window per client IP.",
    )
    rate_limit_default_rpm: int = Field(
        default=120,
        ge=1,
        description="Maximum general API requests per window per client IP.",
    )
    rate_limit_trusted_proxies: list[str] = Field(
        default_factory=list,
        description=(
            "Trusted reverse-proxy IP addresses or CIDR ranges allowed to supply X-Forwarded-For / X-Real-IP headers."
        ),
    )

    # SSE push stream settings (staff reviews & chat session events)
    sse_keepalive_seconds: float = Field(
        default=15.0,
        gt=0.0,
        description="Interval in seconds between SSE keepalive heartbeat comments.",
    )
    sse_max_staff_streams_per_workspace: int = Field(
        default=50,
        ge=1,
        description="Maximum concurrent staff review SSE streams allowed per workspace.",
    )
    sse_max_chat_streams_per_workspace: int = Field(
        default=200,
        ge=1,
        description="Maximum concurrent chat session SSE streams allowed per workspace.",
    )
    sse_max_chat_streams_per_session: int = Field(
        default=5,
        ge=1,
        description="Maximum concurrent chat session SSE streams allowed per widget session.",
    )

    # OpenAPI and Swagger documentation endpoints
    docs_url: str | None = Field(
        default="/docs",
        description="Path for Swagger UI or None to disable.",
    )
    redoc_url: str | None = Field(
        default="/redoc",
        description="Path for ReDoc UI or None to disable.",
    )
    openapi_url: str | None = Field(
        default="/openapi.json",
        description="Path for OpenAPI JSON schema or None to disable.",
    )

    # External services (Required: fail-fast on startup if missing or empty)
    qdrant_url: str = Field(
        description="Qdrant vector store REST endpoint.",
    )
    qdrant_grpc_url: str | None = Field(
        default=None,
        description="Qdrant vector store gRPC endpoint.",
    )
    qdrant_api_key: str = Field(
        repr=False,
        description="API key for Qdrant authentication.",
    )
    fs_s3_endpoint: str = Field(
        description="S3-compatible document store endpoint.",
    )
    fs_s3_region: str = Field(
        default="us-east-1",
        description="Region name for S3-compatible document store.",
    )
    seaweedfs_access_key: str = Field(
        repr=False,
        description="Access key for S3-compatible document store.",
    )
    seaweedfs_secret_key: str = Field(
        repr=False,
        description="Secret key for S3-compatible document store.",
    )

    # Embedding Service (OpenAI-compatible)
    embedding_endpoint: str = Field(
        description="Base URL for OpenAI-compatible embedding service.",
    )
    embedding_model: str = Field(
        description="Designated text-only embedding model identifier.",
    )

    # Embedding Task Prompting Configuration (defaults aligned with embeddinggemma-2-text-270m)
    embedding_use_task_prompting: bool = Field(
        default=True,
        description="Whether to prepend task instruction prompt templates to embedding texts.",
    )
    embedding_task_indexing_prompt: str = Field(
        default="title: {title} | text: {content}",
        description="Template for indexing document chunks (placeholders: {content}, optional {title}).",
    )
    embedding_task_search_prompt: str = Field(
        default="task: search result | query: {query}",
        description="Template for search queries (placeholder: {query}).",
    )
    embedding_task_qa_prompt: str = Field(
        default="task: question answering | query: {query}",
        description="Template for question answering queries (placeholder: {query}).",
    )
    embedding_task_factchecking_prompt: str = Field(
        default="task: fact checking | query: {query}",
        description="Template for fact checking queries (placeholder: {query}).",
    )
    embedding_task_classification_prompt: str = Field(
        default="task: classification | query: {query}",
        description="Template for classification queries (placeholder: {query}).",
    )
    embedding_task_clustering_prompt: str = Field(
        default="task: clustering | query: {query}",
        description="Template for clustering queries (placeholder: {query}).",
    )
    embedding_task_similarity_prompt: str = Field(
        default="task: sentence similarity | query: {query}",
        description="Template for sentence similarity queries (placeholder: {query}).",
    )

    # Knowledge Base Startup Reconciliation & Ingestion Root
    knowledge_reconcile_on_startup: bool = Field(
        default=True,
        description=(
            "Whether to run crash recovery and state reconciliation pass across knowledge collections on startup."
        ),
    )
    kb_ingest_root_dir: str = Field(
        default=str(DEFAULT_KB_INGEST_ROOT_DIR),
        min_length=1,
        description=(
            "Base directory confining per-workspace knowledge base batch ingestion "
            "(<kb_ingest_root_dir>/<workspace_id>)."
        ),
    )

    # Model providers (Dual-provider architecture: Google/Vertex AI & OpenAI-compatible)
    model_provider: ModelProvider = Field(
        default=ModelProvider.OPENAI,
        description="Primary model provider identifier ('openai', 'gemini', 'vertexai').",
    )
    model_id: str = Field(
        description="Primary model identifier for the active provider.",
    )
    openai_api_key: str | None = Field(
        default=None,
        repr=False,
        description="API key for OpenAI or OpenAI-compatible provider.",
    )
    openai_base_url: str | None = Field(
        default=None,
        description="Base URL for OpenAI-compatible endpoint.",
    )
    google_api_key: str | None = Field(
        default=None,
        repr=False,
        description="API key for Google Gemini / Vertex AI API.",
    )
    google_project_id: str | None = Field(
        default=None,
        description="Google Cloud project ID when using Vertex AI.",
    )
    google_location: str | None = Field(
        default="global",
        min_length=1,
        description="Google Cloud region/location when using Vertex AI.",
    )

    # Messenger Webhook (optional, fail-closed when secret is unset)
    messenger_app_secret: str | None = Field(
        default=None,
        repr=False,
        description="Meta/Facebook App Secret for verifying X-Hub-Signature-256 webhook headers.",
    )
    messenger_verify_token: str | None = Field(
        default=None,
        repr=False,
        description="Meta/Facebook Webhook verification challenge token.",
    )

    # Auth Session Cache (optional Valkey backend; unset/unreachable falls back cleanly to SQLite)
    valkey_url: str | None = Field(
        default=None,
        repr=False,
        description="Optional Valkey connection URL for shared auth session caching (e.g. valkey://127.0.0.1:6379/0).",
    )
    auth_session_cache_ttl_seconds: int = Field(
        default=300,
        ge=1,
        le=86400,
        description="Maximum TTL in seconds for active auth sessions cached in Valkey.",
    )
    valkey_socket_timeout_seconds: float = Field(
        default=0.5,
        gt=0.0,
        le=10.0,
        description="Socket connect and read timeout in seconds for Valkey session cache operations.",
    )

    # Messenger Async Queue (Valkey Streams with bounded in-process worker pool fallback)
    messenger_queue_stream_key: str = Field(
        default="messenger:jobs",
        min_length=1,
        description="Valkey Stream key for durable Messenger webhook and review delivery jobs.",
    )
    messenger_queue_dlq_stream_key: str = Field(
        default="messenger:jobs:dlq",
        min_length=1,
        description="Valkey Stream key for dead-lettered Messenger jobs that exceeded max retries.",
    )
    messenger_queue_group_name: str = Field(
        default="messenger-workers",
        min_length=1,
        description="Valkey Stream consumer group name for Messenger job workers.",
    )
    messenger_queue_worker_concurrency: int = Field(
        default=8,
        ge=1,
        le=64,
        description="Maximum concurrent Messenger conversation worker threads per backend process.",
    )
    messenger_queue_max_in_process_jobs: int = Field(
        default=256,
        ge=1,
        le=4096,
        description="Maximum queued jobs in the fallback in-process worker pool when Valkey is unavailable.",
    )
    messenger_queue_max_retries: int = Field(
        default=3,
        ge=1,
        le=20,
        description="Maximum delivery attempts for a Messenger queue job before dead-lettering.",
    )
    messenger_queue_claim_idle_ms: int = Field(
        default=60_000,
        ge=100,
        le=3_600_000,
        description="Minimum idle time in milliseconds before reclaiming pending Valkey entries after a restart.",
    )
    messenger_queue_block_ms: int = Field(
        default=500,
        ge=50,
        le=10_000,
        description="Blocking timeout in milliseconds for Valkey XREADGROUP consumer polls.",
    )
    messenger_queue_drain_timeout_seconds: float = Field(
        default=10.0,
        gt=0.0,
        le=120.0,
        description="Maximum seconds to wait for in-flight Messenger jobs to drain during graceful shutdown.",
    )

    # Readiness probes and Langfuse telemetry recovery
    readiness_probe_timeout_seconds: float = Field(
        default=1.5,
        gt=0.0,
        le=10.0,
        description="Per-dependency network/IO timeout in seconds for /health/ready datastore probes.",
    )
    readiness_cache_ttl_seconds: float = Field(
        default=5.0,
        ge=0.0,
        le=300.0,
        description="TTL in seconds for caching /health/ready datastore probe results.",
    )
    langfuse_recovery_initial_backoff_seconds: float = Field(
        default=5.0,
        gt=0.0,
        le=300.0,
        description="Initial backoff interval in seconds for background Langfuse auth recovery retries.",
    )
    langfuse_recovery_max_backoff_seconds: float = Field(
        default=60.0,
        gt=0.0,
        le=3600.0,
        description="Maximum backoff interval in seconds for background Langfuse auth recovery retries.",
    )

    @field_validator("log_level", mode="before")
    @classmethod
    def _validate_log_level(cls, value: object) -> object:
        """Normalize and validate LOG_LEVEL against standard Python logging levels."""
        if isinstance(value, str):
            normalized = value.strip().upper()
            if normalized == "WARN":
                normalized = "WARNING"
            if normalized not in VALID_LOG_LEVELS:
                allowed = ", ".join(sorted(VALID_LOG_LEVELS))
                raise ValueError(f"LOG_LEVEL must be one of {allowed}, got {value!r}")
            return normalized
        return value

    @field_validator("log_format", mode="before")
    @classmethod
    def _normalize_log_format(cls, value: object) -> object:
        """Normalize LOG_FORMAT strings to lowercase before enum validation."""
        if isinstance(value, str):
            return value.strip().lower()
        return value

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_cors_origins(cls, value: object) -> object:
        """Accept a comma-separated APP_CORS_ORIGINS value; reject an empty one."""
        if isinstance(value, str):
            origins = [item.strip() for item in value.split(",") if item.strip()]
            if not origins:
                raise ValueError("APP_CORS_ORIGINS must contain at least one origin")
            return origins
        return value

    @field_validator("rate_limit_trusted_proxies", mode="before")
    @classmethod
    def _validate_rate_limit_trusted_proxies(cls, value: object) -> object:
        """Parse and validate RATE_LIMIT_TRUSTED_PROXIES entries as IP addresses or CIDR ranges."""
        if isinstance(value, str):
            entries = [item.strip() for item in value.split(",") if item.strip()]
            if not entries:
                raise ValueError("RATE_LIMIT_TRUSTED_PROXIES must contain at least one valid IP or CIDR")
        elif isinstance(value, list | tuple | set):
            entries = []
            for item in value:
                if not isinstance(item, str) or not item.strip():
                    raise ValueError("RATE_LIMIT_TRUSTED_PROXIES entries must be non-empty IP or CIDR strings")
                entries.append(item.strip())
        else:
            return value

        validated: list[str] = []
        for entry in entries:
            try:
                ipaddress.ip_network(entry, strict=False)
            except ValueError as exc:
                raise ValueError(f"RATE_LIMIT_TRUSTED_PROXIES contains invalid IP or CIDR {entry!r}: {exc}") from exc
            validated.append(entry)
        return validated

    @model_validator(mode="after")
    def validate_infrastructure_and_provider_keys(self) -> "Settings":
        """Strict fail-fast validation for infrastructure endpoints, credentials, and model provider settings."""
        if "log_level" not in self.model_fields_set:
            self.log_level = "DEBUG" if self.debug else "INFO"
        if "log_format" not in self.model_fields_set:
            self.log_format = (
                LogFormat.JSON if self.app_env.strip().lower() in ("staging", "production") else LogFormat.TEXT
            )

        if not self.cors_origins:
            raise ValueError("APP_CORS_ORIGINS must contain at least one origin.")
        for origin in self.cors_origins:
            if not origin or any(ch.isspace() for ch in origin):
                raise ValueError(f"APP_CORS_ORIGINS entry {origin!r} must be a non-empty origin without whitespace.")
            if "*" in origin:
                raise ValueError(
                    "APP_CORS_ORIGINS must not contain wildcard '*'; configure explicit http:// or https:// origins."
                )
            if origin.endswith("/"):
                raise ValueError(f"APP_CORS_ORIGINS entry {origin!r} must not have a trailing slash.")
            parsed = urlparse(origin)
            if parsed.scheme not in ("http", "https") or not parsed.netloc:
                raise ValueError(
                    f"APP_CORS_ORIGINS entry {origin!r} must be a valid http:// or https:// origin with a host."
                )
            if parsed.username is not None or parsed.password is not None:
                raise ValueError(f"APP_CORS_ORIGINS entry {origin!r} must not embed credentials.")
            if parsed.path or parsed.params or parsed.query or parsed.fragment:
                raise ValueError(
                    f"APP_CORS_ORIGINS entry {origin!r} must be an origin only "
                    "(scheme://host[:port]) without path or query."
                )

        if not self.qdrant_url or not self.qdrant_url.strip():
            raise ValueError("QDRANT_URL is required and cannot be empty.")
        if not self.qdrant_api_key or not self.qdrant_api_key.strip():
            raise ValueError("QDRANT_API_KEY is required and cannot be empty.")

        if not self.fs_s3_endpoint or not self.fs_s3_endpoint.strip():
            raise ValueError("FS_S3_ENDPOINT is required and cannot be empty.")
        if not self.seaweedfs_access_key or not self.seaweedfs_access_key.strip():
            raise ValueError("SEAWEEDFS_ACCESS_KEY is required and cannot be empty.")
        if not self.seaweedfs_secret_key or not self.seaweedfs_secret_key.strip():
            raise ValueError("SEAWEEDFS_SECRET_KEY is required and cannot be empty.")

        if not self.embedding_endpoint or not self.embedding_endpoint.strip():
            raise ValueError("EMBEDDING_ENDPOINT is required and cannot be empty.")
        if not self.embedding_model or not self.embedding_model.strip():
            raise ValueError("EMBEDDING_MODEL is required and cannot be empty.")

        if self.embedding_use_task_prompting:
            if self.embedding_task_indexing_prompt:
                tmpl = self.embedding_task_indexing_prompt
                if "{content}" not in tmpl:
                    raise ValueError("EMBEDDING_TASK_INDEXING_PROMPT must contain '{content}' placeholder.")
                # Note: Python's str.format ignores extra unused keyword arguments.
                # Passing both title="test" and content="test" allows {title} to remain optional
                # while strictly verifying that no unknown placeholders exist (which would raise KeyError),
                # and the presence of {content} was explicitly verified above.
                try:
                    tmpl.format(title="test", content="test")
                except KeyError as exc:
                    raise ValueError(f"EMBEDDING_TASK_INDEXING_PROMPT contains unexpected placeholder: {exc}") from exc
                except Exception as exc:
                    raise ValueError(f"EMBEDDING_TASK_INDEXING_PROMPT formatting validation failed: {exc}") from exc

            query_prompts = [
                ("EMBEDDING_TASK_SEARCH_PROMPT", self.embedding_task_search_prompt),
                ("EMBEDDING_TASK_QA_PROMPT", self.embedding_task_qa_prompt),
                (
                    "EMBEDDING_TASK_FACTCHECKING_PROMPT",
                    self.embedding_task_factchecking_prompt,
                ),
                (
                    "EMBEDDING_TASK_CLASSIFICATION_PROMPT",
                    self.embedding_task_classification_prompt,
                ),
                (
                    "EMBEDDING_TASK_CLUSTERING_PROMPT",
                    self.embedding_task_clustering_prompt,
                ),
                (
                    "EMBEDDING_TASK_SIMILARITY_PROMPT",
                    self.embedding_task_similarity_prompt,
                ),
            ]
            for name, tmpl in query_prompts:
                if tmpl:
                    if "{query}" not in tmpl:
                        raise ValueError(f"{name} must contain '{{query}}' placeholder.")
                    try:
                        tmpl.format(query="test")
                    except KeyError as exc:
                        raise ValueError(f"{name} contains unexpected placeholder: {exc}") from exc
                    except Exception as exc:
                        raise ValueError(f"{name} formatting validation failed: {exc}") from exc

        if not self.model_id or not self.model_id.strip():
            raise ValueError("MODEL_ID is required and cannot be empty.")

        if self.model_provider == ModelProvider.OPENAI:
            if not self.openai_api_key or not self.openai_api_key.strip():
                raise ValueError("OPENAI_API_KEY is required when MODEL_PROVIDER is 'openai'.")
            if not self.openai_base_url or not self.openai_base_url.strip():
                raise ValueError("OPENAI_BASE_URL is required when MODEL_PROVIDER is 'openai'.")
        elif self.model_provider == ModelProvider.GEMINI:
            if not self.google_api_key or not self.google_api_key.strip():
                raise ValueError("GOOGLE_API_KEY is required when MODEL_PROVIDER is 'gemini'.")
        elif self.model_provider == ModelProvider.VERTEXAI:
            if not self.google_project_id or not self.google_project_id.strip():
                raise ValueError("GOOGLE_PROJECT_ID is required when MODEL_PROVIDER is 'vertexai'.")

        return self


def _env(
    primary: str,
    alias: str | None = None,
    *,
    allow_empty: bool = False,
) -> str | None:
    """Read an env var with an optional legacy alias.

    Returns the first non-empty value among primary and alias.
    When neither has a non-empty value:
    - allow_empty=True returns None so Pydantic applies the field default.
    - allow_empty=False returns "" if either key is set empty (so Pydantic
      rejects it), or None if both are unset.
    """
    first = os.getenv(primary)
    if first is not None and first.strip():
        return first
    second = os.getenv(alias) if alias is not None else None
    if second is not None and second.strip():
        return second
    if allow_empty:
        return None
    return first if first is not None else second


def load_settings() -> Settings:
    """Build Settings from the environment; unset or blank optionals use defaults.

    Required infrastructure keys, active-provider credentials, and malformed
    non-empty values still fail fast at startup.
    """
    values: dict[str, Any] = {
        "app_name": _env("APP_NAME", allow_empty=True),
        "app_version": _env("APP_VERSION", allow_empty=True),
        "app_env": _env("APP_ENV", allow_empty=True),
        "debug": _env("APP_DEBUG", "DEBUG", allow_empty=True),
        "log_level": _env("LOG_LEVEL", allow_empty=True),
        "log_format": _env("LOG_FORMAT", allow_empty=True),
        "host": _env("APP_HOST", allow_empty=True),
        "port": _env("APP_PORT", "PORT", allow_empty=True),
        "cors_origins": _env("APP_CORS_ORIGINS", "CORS_ORIGINS", allow_empty=True),
        "rate_limit_enabled": _env("RATE_LIMIT_ENABLED", allow_empty=True),
        "rate_limit_window_seconds": _env("RATE_LIMIT_WINDOW_SECONDS", allow_empty=True),
        "rate_limit_chat_rpm": _env("RATE_LIMIT_CHAT_RPM", allow_empty=True),
        "rate_limit_auth_rpm": _env("RATE_LIMIT_AUTH_RPM", allow_empty=True),
        "rate_limit_default_rpm": _env("RATE_LIMIT_DEFAULT_RPM", allow_empty=True),
        "rate_limit_trusted_proxies": _env("RATE_LIMIT_TRUSTED_PROXIES", allow_empty=True),
        "sse_keepalive_seconds": _env("SSE_KEEPALIVE_SECONDS", allow_empty=True),
        "sse_max_staff_streams_per_workspace": _env("SSE_MAX_STAFF_STREAMS_PER_WORKSPACE", allow_empty=True),
        "sse_max_chat_streams_per_workspace": _env("SSE_MAX_CHAT_STREAMS_PER_WORKSPACE", allow_empty=True),
        "sse_max_chat_streams_per_session": _env("SSE_MAX_CHAT_STREAMS_PER_SESSION", allow_empty=True),
        "docs_url": os.getenv("DOCS_URL"),
        "redoc_url": os.getenv("REDOC_URL"),
        "openapi_url": os.getenv("OPENAPI_URL"),
        # Required infrastructure: "" when absent so the model validator names the variable.
        "qdrant_url": os.getenv("QDRANT_URL", ""),
        "qdrant_grpc_url": _env("QDRANT_GRPC_URL", allow_empty=True),
        "qdrant_api_key": os.getenv("QDRANT_API_KEY", ""),
        "fs_s3_endpoint": os.getenv("FS_S3_ENDPOINT", ""),
        "fs_s3_region": _env("FS_S3_REGION", allow_empty=True),
        "seaweedfs_access_key": os.getenv("SEAWEEDFS_ACCESS_KEY", ""),
        "seaweedfs_secret_key": os.getenv("SEAWEEDFS_SECRET_KEY", ""),
        "embedding_endpoint": os.getenv("EMBEDDING_ENDPOINT", ""),
        "embedding_model": os.getenv("EMBEDDING_MODEL", ""),
        "embedding_use_task_prompting": _env("EMBEDDING_USE_TASK_PROMPTING", allow_empty=True),
        "embedding_task_indexing_prompt": _env("EMBEDDING_TASK_INDEXING_PROMPT", allow_empty=True),
        "embedding_task_search_prompt": _env("EMBEDDING_TASK_SEARCH_PROMPT", allow_empty=True),
        "embedding_task_qa_prompt": _env("EMBEDDING_TASK_QA_PROMPT", allow_empty=True),
        "embedding_task_factchecking_prompt": _env("EMBEDDING_TASK_FACTCHECKING_PROMPT", allow_empty=True),
        "embedding_task_classification_prompt": _env("EMBEDDING_TASK_CLASSIFICATION_PROMPT", allow_empty=True),
        "embedding_task_clustering_prompt": _env("EMBEDDING_TASK_CLUSTERING_PROMPT", allow_empty=True),
        "embedding_task_similarity_prompt": _env("EMBEDDING_TASK_SIMILARITY_PROMPT", allow_empty=True),
        "knowledge_reconcile_on_startup": _env("KNOWLEDGE_RECONCILE_ON_STARTUP", allow_empty=True),
        "kb_ingest_root_dir": _env("KB_INGEST_ROOT_DIR", allow_empty=True),
        "model_provider": _env("MODEL_PROVIDER", allow_empty=True),
        "model_id": os.getenv("MODEL_ID", ""),
        "openai_api_key": os.getenv("OPENAI_API_KEY"),
        "openai_base_url": _env("OPENAI_BASE_URL", "OPENAI_API_BASE"),
        "google_api_key": os.getenv("GOOGLE_API_KEY"),
        "google_project_id": _env("GOOGLE_PROJECT_ID", "GOOGLE_CLOUD_PROJECT"),
        "google_location": _env("GOOGLE_LOCATION", "GOOGLE_CLOUD_LOCATION", allow_empty=True),
        "messenger_app_secret": _env("MESSENGER_APP_SECRET", "APP_SECRET"),
        "messenger_verify_token": os.getenv("MESSENGER_VERIFY_TOKEN"),
        "valkey_url": _env("VALKEY_URL", allow_empty=True),
        "auth_session_cache_ttl_seconds": _env("AUTH_SESSION_CACHE_TTL_SECONDS", allow_empty=True),
        "valkey_socket_timeout_seconds": _env("VALKEY_SOCKET_TIMEOUT_SECONDS", allow_empty=True),
        "messenger_queue_stream_key": _env("MESSENGER_QUEUE_STREAM_KEY", allow_empty=True),
        "messenger_queue_dlq_stream_key": _env("MESSENGER_QUEUE_DLQ_STREAM_KEY", allow_empty=True),
        "messenger_queue_group_name": _env("MESSENGER_QUEUE_GROUP_NAME", allow_empty=True),
        "messenger_queue_worker_concurrency": _env("MESSENGER_QUEUE_WORKER_CONCURRENCY", allow_empty=True),
        "messenger_queue_max_in_process_jobs": _env("MESSENGER_QUEUE_MAX_IN_PROCESS_JOBS", allow_empty=True),
        "messenger_queue_max_retries": _env("MESSENGER_QUEUE_MAX_RETRIES", allow_empty=True),
        "messenger_queue_claim_idle_ms": _env("MESSENGER_QUEUE_CLAIM_IDLE_MS", allow_empty=True),
        "messenger_queue_block_ms": _env("MESSENGER_QUEUE_BLOCK_MS", allow_empty=True),
        "messenger_queue_drain_timeout_seconds": _env("MESSENGER_QUEUE_DRAIN_TIMEOUT_SECONDS", allow_empty=True),
        "readiness_probe_timeout_seconds": _env("READINESS_PROBE_TIMEOUT_SECONDS", allow_empty=True),
        "readiness_cache_ttl_seconds": _env("READINESS_CACHE_TTL_SECONDS", allow_empty=True),
        "langfuse_recovery_initial_backoff_seconds": _env(
            "LANGFUSE_RECOVERY_INITIAL_BACKOFF_SECONDS", allow_empty=True
        ),
        "langfuse_recovery_max_backoff_seconds": _env("LANGFUSE_RECOVERY_MAX_BACKOFF_SECONDS", allow_empty=True),
    }
    return Settings(**{key: value for key, value in values.items() if value is not None})


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the validated platform settings, built once per process."""
    return load_settings()


# ---------------------------------------------------------------------------------------------------------
# Agent configuration (platform .env + per-workspace agent.yaml)
# ---------------------------------------------------------------------------------------------------------
class ConfigError(ValueError):
    """A configuration value is missing or invalid. Raised at startup so the backend does not run half-configured."""


def validate_business_api_url(value: str | None) -> str | None:
    """Normalise a business's Business API base address (contract v1); None when unset or blank.

    Only an absolute http(s) address with a public host and no embedded credentials is accepted
    (unless ALLOW_PRIVATE_BUSINESS_API_URLS=true outside production); a trailing "/" is dropped
    so `f"{url}/{endpoint}"` never ends up with a double slash. Parsed with urllib (no regex).
    """
    return validate_outbound_url(value, resolve_dns=True, require_dns=False)


def seal_secret(value: str) -> str:
    """Seal a secret for agent.yaml (`sealed:...`): readable only by backend code with the same key."""
    from security.sealed import seal

    return f"{SEALED_PREFIX}{seal(value)}"


class StaffHours(BaseSchema):
    """Hours when staff answer tickets / handoffs, e.g. "08:00-21:00" (local time of the workspace)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    opens: time
    closes: time

    @classmethod
    def parse(cls, value: str) -> "StaffHours":
        try:
            start, end = (part.strip() for part in value.split("-", 1))
            hours = cls(opens=time.fromisoformat(start), closes=time.fromisoformat(end))
        except (ValueError, ValidationError) as exc:
            raise ValueError(f"staff_hours must look like 08:00-21:00, got {value!r}") from exc
        if hours.opens >= hours.closes:
            raise ValueError(f"staff_hours must open before it closes, got {value!r}")
        return hours

    def is_open(self, at: datetime) -> bool:
        return self.opens <= at.time() < self.closes

    def __str__(self) -> str:
        return f"{self.opens:%H:%M}-{self.closes:%H:%M}"


class ReviewTrigger(StrEnum):
    """What sends a reply to staff review before the customer sees it (agents/orchestrator/policy.py).

    The owner picks them per workspace on the portal (agent.yaml `review_triggers`); all on when unset.
    """

    COMPLAINT = "complaint"
    REFUND_RETURN = "refund_return"
    HUMAN_REQUEST = "human_request"
    ANGRY = "angry"  # sentiment of the customer's message
    UNGROUNDED_FACTS = "ungrounded_facts"  # the reply has figures that do not match the tool results


class WorkspaceAgentFile(BaseSchema):
    """Schema of `<workspace>/agent.yaml`: only what a business owner may set. Unknown keys are rejected."""

    kb_relevance_threshold: float | None = Field(default=None, ge=0.0, le=1.0)
    compaction_turn_threshold: int | None = Field(default=None, ge=1)
    compaction_message_threshold: int | None = Field(default=None, ge=2)
    profile_retention_days: int | None = Field(default=None, ge=1, le=90)
    trace_retention_days: int | None = Field(default=None, ge=1, le=3650)
    trace_max_runs: int | None = Field(default=None, ge=1, le=1_000_000)
    staff_hours: str | None = None
    # Which ReviewTrigger values send a reply to staff review; [] = none, unset = all.
    review_triggers: list[ReviewTrigger] | None = None
    # Base address of the business's own Business API (contract v1), set on the portal (P3-T11 S7/business API).
    business_api_url: str | None = None
    # A secret is never stored in plain text: run `python backend/scripts/seal_secret.py <value>` and paste
    # the "sealed:..." output here (de_tai_03 §1.5, BizCare §6).
    business_api_token: str | None = Field(default=None, repr=False)
    # Backend-only UC-02 tool kill switches (global disable always overrides workspace enable).
    uc02_agentic_tools_enabled: bool | None = None
    uc02_disabled_tools: list[str] | None = None
    uc02_tool_search_kb_enabled: bool | None = None
    uc02_tool_list_documents_enabled: bool | None = None
    uc02_tool_read_chunks_enabled: bool | None = None
    uc02_tool_query_table_enabled: bool | None = None
    uc02_single_call_submit_enabled: bool | None = None

    @field_validator("staff_hours")
    @classmethod
    def _check_hours(cls, value: str | None) -> str | None:
        if value is not None:
            StaffHours.parse(value)
        return value

    @field_validator("business_api_url")
    @classmethod
    def _check_url(cls, value: str | None) -> str | None:
        return validate_business_api_url(value)

    @field_validator("business_api_token")
    @classmethod
    def _must_be_sealed(cls, value: str | None) -> str | None:
        if value is not None and not value.startswith(SEALED_PREFIX):
            raise ValueError("business_api_token must be sealed (run backend/scripts/seal_secret.py), never plain text")
        return value

    @field_validator("uc02_disabled_tools")
    @classmethod
    def _check_uc02_disabled_tools(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        return _validate_uc02_tool_names(value)


class AgentConfig(BaseSchema):
    """Everything the agent code reads instead of writing a literal. Build it with load_agent_config()."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    workspace_id: str | None = None
    # LLM
    llm_model: str = Field(default="gpt-4o-mini", min_length=1)
    uc02_model: str | None = None
    llm_base_url: str | None = None
    llm_api_key: str | None = Field(default=None, repr=False)
    llm_timeout_seconds: float = Field(default=120.0, gt=0, allow_inf_nan=False)
    llm_max_retries: int = Field(default=2, ge=1, le=3)
    # Tools (BizCare §3.5.a, §4.3)
    tool_timeout_seconds: float = Field(default=5.0, gt=0, le=60)
    tool_max_retries: int = Field(default=2, ge=0, le=5)
    max_tool_calls: int = Field(default=6, ge=1, le=20)
    # Self-repair (BizCare §3.3.a)
    max_repair_rounds: int = Field(default=2, ge=0, le=5)
    # Per workspace (BizCare §2.2.b, §3.7.a)
    kb_relevance_threshold: float = Field(default=0.65, ge=0.0, le=1.0)
    compaction_turn_threshold: int = Field(default=30, ge=1)
    compaction_message_threshold: int = Field(default=40, ge=2)
    profile_retention_days: int = Field(default=30, ge=1, le=90)
    trace_retention_days: int = Field(default=30, ge=1, le=3650)
    trace_max_runs: int = Field(default=10_000, ge=1, le=1_000_000)
    staff_hours: StaffHours | None = None
    review_triggers: frozenset[ReviewTrigger] = frozenset(ReviewTrigger)
    business_api_url: str | None = None
    business_api_token: str | None = Field(default=None, repr=False)
    uc02_agentic_tools_enabled: bool = True
    uc02_disabled_tools: frozenset[str] = frozenset()
    uc02_single_call_submit_enabled: bool = False
    # Platform services
    pii_tracer_url: str = Field(default="http://oracle-vps-arm-1:8980", min_length=1)
    pii_tracer_timeout_seconds: float = Field(default=3.0, gt=0)
    langfuse_enabled: bool = False
    langfuse_public_key: str | None = Field(default=None, repr=False)
    langfuse_secret_key: str | None = Field(default=None, repr=False)
    langfuse_host: str = Field(default="https://cloud.langfuse.com", min_length=1)
    langfuse_project_id: str | None = None

    @field_validator("staff_hours", mode="before")
    @classmethod
    def _parse_hours(cls, value: Any) -> Any:
        return StaffHours.parse(value) if isinstance(value, str) else value

    @property
    def enabled_uc02_tools(self) -> tuple[str, ...]:
        if not self.uc02_agentic_tools_enabled:
            return ()
        return tuple(name for name in UC02_TOOL_NAMES if name not in self.uc02_disabled_tools)


def workspace_config_dir() -> Path:
    """Folder holding one sub-folder per workspace (agent.yaml, policy.yaml, brand_voice.md)."""
    raw = _env("WORKSPACE_CONFIG_DIR", allow_empty=True)
    if raw is None:
        return DEFAULT_WORKSPACE_CONFIG_DIR.resolve()
    return Path(raw).resolve()


def channels_db_path() -> Path:
    """SQLite file of channel connections (fanpage id + sealed page token). Under data/, never committed."""
    raw = _env("CHANNELS_DB_PATH", allow_empty=True)
    return Path(raw.strip() if raw else DEFAULT_CHANNELS_DB).resolve()


def kb_ingest_root_dir() -> Path:
    """Base directory confining per-workspace knowledge base ingestion (<root>/<workspace_id>)."""
    raw = _env("KB_INGEST_ROOT_DIR", allow_empty=True)
    return Path(raw.strip() if raw else DEFAULT_KB_INGEST_ROOT_DIR).resolve()


class GraphApiSettings(BaseSchema):
    """Where and how the backend calls the Meta Graph API (fanpage connection check, Send API)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    base_url: str = Field(min_length=1)
    version: str = Field(min_length=2)
    timeout_seconds: float = Field(gt=0, le=60)


def graph_api_settings() -> GraphApiSettings:
    # Unset or blank -> BizCare default; a non-empty value goes to Pydantic as is (invalid input is rejected).
    return GraphApiSettings(
        base_url=_env("MESSENGER_GRAPH_API_BASE", allow_empty=True) or DEFAULT_GRAPH_API_BASE,
        version=_env("MESSENGER_GRAPH_API_VERSION", allow_empty=True) or DEFAULT_GRAPH_API_VERSION,
        timeout_seconds=_env("MESSENGER_GRAPH_TIMEOUT", allow_empty=True) or DEFAULT_GRAPH_TIMEOUT_SECONDS,
    )


def public_base_url() -> str | None:
    """Public https address of this backend (e.g. a cloudflared / ngrok tunnel) that Meta calls for the webhook."""
    value = _env("PUBLIC_BASE_URL", allow_empty=True)
    return value.strip().rstrip("/") if value else None


def demo_anchor_date() -> date | None:
    """Configured Demo Anchor Date (DEMO_ANCHOR_DATE), or None when unset or blank."""
    raw = _env("DEMO_ANCHOR_DATE", allow_empty=True)
    if raw is None:
        return None
    try:
        return date.fromisoformat(raw.strip())
    except ValueError as exc:
        raise ConfigError(f"DEMO_ANCHOR_DATE must be an ISO date (YYYY-MM-DD), got {raw!r}") from exc


def current_date() -> date:
    """Runtime date for time-sensitive prompts: the Demo Anchor Date when set, otherwise the system date."""
    anchor = demo_anchor_date()
    return anchor if anchor is not None else date.today()


def workspace_file(workspace_id: str, name: str) -> Path:
    """Path of one workspace file; refuses ids that could escape the config folder."""
    if not WORKSPACE_ID_RE.match(workspace_id or ""):
        raise ConfigError(f"Invalid workspace_id {workspace_id!r}: must match {WORKSPACE_ID_RE.pattern}")
    return workspace_config_dir() / workspace_id / name


def _read_agent_file(workspace_id: str) -> WorkspaceAgentFile:
    path = workspace_file(workspace_id, AGENT_FILE)
    if not path.is_file():
        return WorkspaceAgentFile()
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        return WorkspaceAgentFile.model_validate(data)
    except (yaml.YAMLError, ValidationError) as exc:
        raise ConfigError(f"{path}: {exc}") from exc


def _unseal(value: str) -> str:
    # Imported here: security.sealed imports memory.config, which must stay importable without this module.
    from security.sealed import SealBroken, unseal

    try:
        return str(unseal(value.removeprefix(SEALED_PREFIX)))
    except SealBroken as exc:
        raise ConfigError(
            "business_api_token cannot be unsealed (was it sealed with another PENDING_ACTION_KEY?)"
        ) from exc


def load_agent_config(workspace_id: str | None = None) -> AgentConfig:
    """Model defaults, then .env, then the workspace's agent.yaml.

    Read on every call (a few env lookups and one small file), so a changed workspace value applies to
    the next conversation without a code change, and tests can override it with monkeypatch.setenv.
    """
    values: dict[str, Any] = {
        "workspace_id": workspace_id,
        "llm_model": _env("OPENAI_MODEL", "MODEL_ID"),
        "uc02_model": _env("UC02_MODEL", allow_empty=True),
        "llm_base_url": _env("OPENAI_BASE_URL", "OPENAI_API_BASE"),
        "llm_api_key": os.getenv("OPENAI_API_KEY"),
        "llm_timeout_seconds": _env("LLM_TIMEOUT_SECONDS", allow_empty=True),
        "llm_max_retries": _env("LLM_MAX_RETRIES", allow_empty=True),
        "tool_timeout_seconds": _env("TOOL_TIMEOUT_SECONDS", allow_empty=True),
        "tool_max_retries": _env("TOOL_MAX_RETRIES", allow_empty=True),
        "max_tool_calls": _env("MAX_TOOL_CALLS", allow_empty=True),
        "max_repair_rounds": _env("MAX_REPAIR_ROUNDS", allow_empty=True),
        "kb_relevance_threshold": _env("KB_RELEVANCE_THRESHOLD", allow_empty=True),
        "compaction_turn_threshold": _env("COMPACTION_TURN_THRESHOLD", allow_empty=True),
        "compaction_message_threshold": _env("COMPACTION_MESSAGE_THRESHOLD", allow_empty=True),
        "profile_retention_days": _env("CUSTOMER_PROFILE_RETENTION_DAYS", allow_empty=True),
        "trace_retention_days": _env("TRACE_RETENTION_DAYS", allow_empty=True),
        "trace_max_runs": _env("TRACE_MAX_RUNS", allow_empty=True),
        "staff_hours": _env("STAFF_HOURS", allow_empty=True),
        "pii_tracer_url": _env("PII_TRACER_URL", allow_empty=True),
        "pii_tracer_timeout_seconds": _env("PII_TRACER_TIMEOUT", allow_empty=True),
        "langfuse_enabled": _env("LANGFUSE_ENABLED", allow_empty=True),
        "langfuse_public_key": _env("LANGFUSE_PUBLIC_KEY", allow_empty=True),
        "langfuse_secret_key": _env("LANGFUSE_SECRET_KEY", allow_empty=True),
        "langfuse_host": _env("LANGFUSE_HOST", "LANGFUSE_BASE_URL", allow_empty=True),
        "langfuse_project_id": _env("LANGFUSE_PROJECT_ID", allow_empty=True),
    }
    values = {key: value for key, value in values.items() if value is not None}

    global_agentic_enabled = _parse_bool_env("UC02_AGENTIC_TOOLS_ENABLED")
    effective_agentic = True if global_agentic_enabled is None else global_agentic_enabled
    global_disabled_raw = _env("UC02_DISABLED_TOOLS", allow_empty=True)
    global_disabled_list = (
        [x.strip() for x in global_disabled_raw.split(",") if x.strip()] if global_disabled_raw else []
    )
    try:
        effective_disabled: set[str] = set(_validate_uc02_tool_names(global_disabled_list))
    except ValueError as exc:
        raise ConfigError(f"Invalid UC02_DISABLED_TOOLS: {exc}") from exc
    for tool_name in UC02_TOOL_NAMES:
        tool_flag = _parse_bool_env(f"UC02_TOOL_{tool_name.upper()}_ENABLED")
        if tool_flag is False:
            effective_disabled.add(tool_name)
    global_single_call = _parse_bool_env("UC02_SINGLE_CALL_SUBMIT_ENABLED")
    effective_single_call = False if global_single_call is None else global_single_call

    if workspace_id is not None:
        overrides = _read_agent_file(workspace_id).model_dump(exclude_none=True)
        if "business_api_token" in overrides:
            overrides["business_api_token"] = _unseal(overrides["business_api_token"])
        ws_agentic = overrides.pop("uc02_agentic_tools_enabled", None)
        if ws_agentic is False:
            effective_agentic = False
        ws_disabled = overrides.pop("uc02_disabled_tools", None)
        if ws_disabled:
            effective_disabled.update(ws_disabled)
        for tool_name in UC02_TOOL_NAMES:
            ws_tool_flag = overrides.pop(f"uc02_tool_{tool_name}_enabled", None)
            if ws_tool_flag is False:
                effective_disabled.add(tool_name)
        ws_single_call = overrides.pop("uc02_single_call_submit_enabled", None)
        if ws_single_call is not None and global_single_call is not False:
            effective_single_call = ws_single_call
        values.update(overrides)

    values["uc02_agentic_tools_enabled"] = effective_agentic
    values["uc02_disabled_tools"] = frozenset(effective_disabled)
    values["uc02_single_call_submit_enabled"] = effective_single_call
    try:
        return AgentConfig.model_validate(values)
    except ValidationError as exc:
        where = f"workspace {workspace_id!r}" if workspace_id else ".env"
        raise ConfigError(f"Invalid agent config ({where}): {exc}") from exc


def require_configured_workspace(workspace_id: str) -> None:
    """Reject an id that has no workspace directory or WORKSPACE_API_URLS entry.

    Stopgap until a workspace registry exists: directory presence or an explicit
    WORKSPACE_API_URLS mapping is the only registration signal today, so an unknown
    id must not be served with platform defaults.
    """
    if workspace_id and WORKSPACE_ID_RE.match(workspace_id):
        if (workspace_config_dir() / workspace_id).is_dir():
            return
        for item in (os.getenv("WORKSPACE_API_URLS") or "").split(","):
            if item.split("=", 1)[0].strip() == workspace_id:
                return
    logger.warning("Rejected unknown workspace_id %r", workspace_id)
    raise ConfigError(f"Unknown workspace_id {workspace_id!r}: no workspace directory is configured")


def load_policy(workspace_id: str) -> dict[str, Any]:
    """The workspace's machine-readable policy (policy.yaml); {} when the business has not written one."""
    path = workspace_file(workspace_id, POLICY_FILE)
    if not path.is_file():
        return {}
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"{path}: must be a YAML mapping")
    return data


def load_brand_voice(workspace_id: str) -> str:
    """The workspace's brand voice (brand_voice.md), or the platform default voice.

    The assistant name the owner sets on the portal (widget.json `assistant_name`) is added as one more line,
    so the agent introduces itself with that name. Read on every call: a portal change applies to the next reply.
    """
    path = workspace_file(workspace_id, BRAND_VOICE_FILE)
    voice = DEFAULT_BRAND_VOICE
    if path.is_file():
        text = path.read_text(encoding="utf-8").strip()
        if text:
            voice = text
    name = assistant_name(workspace_id)
    if name:
        voice += f"\n- Tên trợ lý: {name} (dùng khi tự giới thiệu với khách)."
    return voice


def _widget_data(workspace_id: str) -> dict[str, Any]:
    """The workspace's widget.json as a dict, or {} when absent/unreadable."""
    path = workspace_file(workspace_id, WIDGET_FILE)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def assistant_name(workspace_id: str) -> str:
    """Assistant display name from the workspace's widget.json, or "" when unset/unreadable."""
    return str(_widget_data(workspace_id).get("assistant_name") or "").strip()


def workspace_contacts(workspace_id: str) -> dict[str, str]:
    """The hotline / Zalo the owner published on the portal (widget.json), only the ones that are set."""
    try:
        data = _widget_data(workspace_id)
    except ConfigError:
        return {}
    contacts = {key: str(data.get(key) or "").strip() for key in ("hotline", "zalo")}
    return {key: value for key, value in contacts.items() if value}


def contact_phrase(workspace_id: str) -> str:
    """Customer-facing contacts, e.g. "hotline 0292 3 868 186 / Zalo 0939 868 186", or "" when none is set."""
    contacts = workspace_contacts(workspace_id)
    parts = [f"hotline {contacts['hotline']}"] if "hotline" in contacts else []
    if "zalo" in contacts:
        parts.append(f"Zalo {contacts['zalo']}")
    return " / ".join(parts)


def configured_workspaces() -> list[str]:
    """Workspaces that have a config folder or an API address in WORKSPACE_API_URLS."""
    found: set[str] = set()
    root = workspace_config_dir()
    if root.is_dir():
        found.update(p.name for p in root.iterdir() if p.is_dir() and WORKSPACE_ID_RE.match(p.name))
    for item in (os.getenv("WORKSPACE_API_URLS") or "").split(","):
        workspace_id = item.split("=", 1)[0].strip()
        if workspace_id:
            found.add(workspace_id)
    return sorted(found)


def validate_config_on_startup() -> list[AgentConfig]:
    """Fail fast: check .env and every workspace's agent.yaml / policy.yaml before serving any chat."""
    demo_anchor_date()
    configs = [load_agent_config()]
    for workspace_id in configured_workspaces():
        configs.append(load_agent_config(workspace_id))
        load_policy(workspace_id)
    return configs
