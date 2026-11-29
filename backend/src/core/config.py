"""Application configuration: the ONE place where every default number, URL and model name lives.

Three layers, each overriding the one above it:

1. The BizCare defaults below (timeout 5s, 2 retries, 6 tool calls, 2 repair rounds, 30-day retention...).
2. `.env` (secrets, model, platform-wide limits); see `.env.example` for every variable.
3. `<WORKSPACE_CONFIG_DIR>/<workspace_id>/agent.yaml`: what a business owner sets for their own workspace
   (relevance threshold, compaction thresholds, retention, staff hours). Next to it live the workspace's
   `policy.yaml` and `brand_voice.md`.

Agent code never writes these values itself: it calls `load_agent_config(workspace_id)`.
`validate_config_on_startup()` checks every layer when the backend starts, so a typo fails fast.
"""

import json
import os
import re
from datetime import datetime, time
from enum import StrEnum
from pathlib import Path
from typing import Any

import dotenv
import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

dotenv.load_dotenv()

REPO_ROOT = Path(__file__).resolve().parents[3]

# ---------------------------------------------------------------------------------------------------------
# BizCare defaults. These literals are written only here (scripts/check_hardcoded_config.py enforces it).
#   §3.5.a  tool timeout, retries on error / timeout, tool calls per customer message
#   §3.3.a  self-repair rounds after an invalid output
#   §3.7.a  profile expires after N idle days (de_tai_03 UC-06: at most 90); compaction thresholds
#   §2.2.b  relevance threshold (the business owner may change it per workspace)
# ---------------------------------------------------------------------------------------------------------
DEFAULT_TOOL_TIMEOUT_SECONDS = 5.0
DEFAULT_TOOL_MAX_RETRIES = 2
DEFAULT_MAX_TOOL_CALLS = 6
DEFAULT_MAX_REPAIR_ROUNDS = 2
DEFAULT_RETENTION_DAYS = 30
MAX_RETENTION_DAYS = 90
DEFAULT_KB_RELEVANCE_THRESHOLD = 0.65
DEFAULT_COMPACTION_TURN_THRESHOLD = 30
DEFAULT_COMPACTION_MESSAGE_THRESHOLD = 40
DEFAULT_LLM_MODEL = "gpt-4o-mini"
DEFAULT_PII_TRACER_URL = "http://oracle-vps-arm-1:8980"  # team's self-hosted server
DEFAULT_PII_TRACER_TIMEOUT_SECONDS = 15.0
DEFAULT_LANGSMITH_ENDPOINT = "https://api.smith.langchain.com"
DEFAULT_LANGSMITH_PROJECT = "helpdesk-agent-se373"
DEFAULT_EMBEDDING_TIMEOUT_SECONDS = 30.0
DEFAULT_EMBEDDING_MAX_RETRIES = 3
DEFAULT_WORKSPACE_CONFIG_DIR = REPO_ROOT / "mock_apis" / "data"
DEFAULT_WIDGET_HOST_DOMAIN = "localhost"
# Portal (P3-T11): channel connections, Meta Graph API, eval results the dashboard reads.
DEFAULT_CHANNELS_DB = REPO_ROOT / "data" / "channels.db"
DEFAULT_EVAL_RESULTS_DIR = REPO_ROOT / "evals" / "results"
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
WORKSPACE_ID_RE = re.compile(r"^[a-z0-9-]+$")


class BaseSchema(BaseModel):
    """Same rules as schemas.base.BaseSchema. Not imported from there: schemas/ -> security/ -> utils/ import this
    module, so importing schemas here would be circular."""

    model_config = ConfigDict(
        str_strip_whitespace=True, populate_by_name=True, extra="forbid"
    )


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


class Settings(BaseSchema):
    """Pydantic-validated application runtime settings."""

    # Application metadata
    app_name: str = Field(
        default="BizCare API",
        description="Application display name.",
    )
    app_version: str = Field(
        default="0.1.0",
        description="Semantic version of the backend API.",
    )
    app_env: str = Field(
        default="development",
        description="Runtime environment: development, staging, or production.",
    )
    debug: bool = Field(
        default=False,
        description="Debug flag controlling verbose logs and exception traces.",
    )

    # Server binding
    host: str = Field(
        default="0.0.0.0",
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
        default=["*"],
        description="Allowed CORS origin domains.",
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
    embedding_timeout_seconds: float = Field(
        default=DEFAULT_EMBEDDING_TIMEOUT_SECONDS,
        gt=0,
        description="Timeout of one call to the embedding service.",
    )
    embedding_max_retries: int = Field(
        default=DEFAULT_EMBEDDING_MAX_RETRIES,
        ge=0,
        description="Retries of the OpenAI client for the embedding service.",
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

    # Knowledge Base Startup Reconciliation
    knowledge_reconcile_on_startup: bool = Field(
        default=True,
        description="Whether to run crash recovery and state reconciliation pass across knowledge collections on startup.",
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
    messenger_default_workspace_id: str | None = Field(
        default=None,
        description="Optional default workspace ID for verified Messenger webhook events.",
    )

    @model_validator(mode="after")
    def validate_infrastructure_and_provider_keys(self) -> "Settings":
        """Strict fail-fast validation for infrastructure endpoints, credentials, and model provider settings."""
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
                    raise ValueError(
                        "EMBEDDING_TASK_INDEXING_PROMPT must contain '{content}' placeholder."
                    )
                # Note: Python's str.format ignores extra unused keyword arguments.
                # Passing both title="test" and content="test" allows {title} to remain optional
                # while strictly verifying that no unknown placeholders exist (which would raise KeyError),
                # and the presence of {content} was explicitly verified above.
                try:
                    tmpl.format(title="test", content="test")
                except KeyError as exc:
                    raise ValueError(
                        f"EMBEDDING_TASK_INDEXING_PROMPT contains unexpected placeholder: {exc}"
                    ) from exc
                except Exception as exc:
                    raise ValueError(
                        f"EMBEDDING_TASK_INDEXING_PROMPT formatting validation failed: {exc}"
                    ) from exc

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
                        raise ValueError(
                            f"{name} must contain '{{query}}' placeholder."
                        )
                    try:
                        tmpl.format(query="test")
                    except KeyError as exc:
                        raise ValueError(
                            f"{name} contains unexpected placeholder: {exc}"
                        ) from exc
                    except Exception as exc:
                        raise ValueError(
                            f"{name} formatting validation failed: {exc}"
                        ) from exc

        if not self.model_id or not self.model_id.strip():
            raise ValueError("MODEL_ID is required and cannot be empty.")

        if self.model_provider == ModelProvider.OPENAI:
            if not self.openai_api_key or not self.openai_api_key.strip():
                raise ValueError(
                    "OPENAI_API_KEY is required when MODEL_PROVIDER is 'openai'."
                )
            if not self.openai_base_url or not self.openai_base_url.strip():
                raise ValueError(
                    "OPENAI_BASE_URL is required when MODEL_PROVIDER is 'openai'."
                )
        elif self.model_provider == ModelProvider.GEMINI:
            if not self.google_api_key or not self.google_api_key.strip():
                raise ValueError(
                    "GOOGLE_API_KEY is required when MODEL_PROVIDER is 'gemini'."
                )
        elif self.model_provider == ModelProvider.VERTEXAI:
            if not self.google_project_id or not self.google_project_id.strip():
                raise ValueError(
                    "GOOGLE_PROJECT_ID is required when MODEL_PROVIDER is 'vertexai'."
                )

        return self


def _parse_bool(val: str | None, default: bool = False) -> bool:
    """Helper to parse a boolean string from environment variables."""
    if val is None:
        return default
    return val.strip().lower() in ("true", "1", "yes", "t", "y")


def _parse_list(val: str | None, default: list[str]) -> list[str]:
    """Helper to parse a comma-separated string into a list of strings."""
    if not val:
        return default
    return [item.strip() for item in val.split(",") if item.strip()]


def load_settings() -> Settings:
    """Read environment variables into a validated Settings object."""
    dotenv.load_dotenv()
    port_str = os.getenv("APP_PORT") or os.getenv("PORT")
    port = int(port_str) if port_str is not None else 8000

    cors_env = os.getenv("APP_CORS_ORIGINS") or os.getenv("CORS_ORIGINS")
    cors_origins = _parse_list(cors_env, default=["*"])

    return Settings(
        app_name=os.getenv("APP_NAME", "BizCare API"),
        app_version=os.getenv("APP_VERSION", "0.1.0"),
        app_env=os.getenv("APP_ENV", "development"),
        debug=_parse_bool(os.getenv("APP_DEBUG") or os.getenv("DEBUG"), False),
        host=os.getenv("APP_HOST", "0.0.0.0"),
        port=port,
        cors_origins=cors_origins,
        docs_url=os.getenv("DOCS_URL", "/docs"),
        redoc_url=os.getenv("REDOC_URL", "/redoc"),
        openapi_url=os.getenv("OPENAPI_URL", "/openapi.json"),
        qdrant_url=os.getenv("QDRANT_URL", ""),
        qdrant_grpc_url=os.getenv("QDRANT_GRPC_URL"),
        qdrant_api_key=os.getenv("QDRANT_API_KEY", ""),
        fs_s3_endpoint=os.getenv("FS_S3_ENDPOINT", ""),
        fs_s3_region=os.getenv("FS_S3_REGION", "us-east-1"),
        seaweedfs_access_key=os.getenv("SEAWEEDFS_ACCESS_KEY", ""),
        seaweedfs_secret_key=os.getenv("SEAWEEDFS_SECRET_KEY", ""),
        embedding_endpoint=os.getenv("EMBEDDING_ENDPOINT", ""),
        embedding_model=os.getenv("EMBEDDING_MODEL", ""),
        embedding_timeout_seconds=_env_value(
            "EMBEDDING_TIMEOUT_SECONDS", DEFAULT_EMBEDDING_TIMEOUT_SECONDS
        ),
        embedding_max_retries=_env_value(
            "EMBEDDING_MAX_RETRIES", DEFAULT_EMBEDDING_MAX_RETRIES
        ),
        embedding_use_task_prompting=_parse_bool(
            os.getenv("EMBEDDING_USE_TASK_PROMPTING"), True
        ),
        embedding_task_indexing_prompt=os.getenv(
            "EMBEDDING_TASK_INDEXING_PROMPT", "title: {title} | text: {content}"
        ),
        embedding_task_search_prompt=os.getenv(
            "EMBEDDING_TASK_SEARCH_PROMPT", "task: search result | query: {query}"
        ),
        embedding_task_qa_prompt=os.getenv(
            "EMBEDDING_TASK_QA_PROMPT", "task: question answering | query: {query}"
        ),
        embedding_task_factchecking_prompt=os.getenv(
            "EMBEDDING_TASK_FACTCHECKING_PROMPT", "task: fact checking | query: {query}"
        ),
        embedding_task_classification_prompt=os.getenv(
            "EMBEDDING_TASK_CLASSIFICATION_PROMPT",
            "task: classification | query: {query}",
        ),
        embedding_task_clustering_prompt=os.getenv(
            "EMBEDDING_TASK_CLUSTERING_PROMPT", "task: clustering | query: {query}"
        ),
        embedding_task_similarity_prompt=os.getenv(
            "EMBEDDING_TASK_SIMILARITY_PROMPT",
            "task: sentence similarity | query: {query}",
        ),
        knowledge_reconcile_on_startup=_parse_bool(
            os.getenv("KNOWLEDGE_RECONCILE_ON_STARTUP"), True
        ),
        model_provider=os.getenv("MODEL_PROVIDER", "openai"),
        openai_api_key=os.getenv("OPENAI_API_KEY"),
        openai_base_url=(os.getenv("OPENAI_BASE_URL") or os.getenv("OPENAI_API_BASE")),
        model_id=os.getenv("MODEL_ID", ""),
        google_api_key=os.getenv("GOOGLE_API_KEY"),
        google_project_id=(
            os.getenv("GOOGLE_PROJECT_ID") or os.getenv("GOOGLE_CLOUD_PROJECT")
        ),
        google_location=(
            os.getenv("GOOGLE_LOCATION")
            or os.getenv("GOOGLE_CLOUD_LOCATION")
            or "global"
        ),
        messenger_app_secret=(
            os.getenv("MESSENGER_APP_SECRET") or os.getenv("APP_SECRET") or None
        ),
        messenger_verify_token=os.getenv("MESSENGER_VERIFY_TOKEN") or None,
        messenger_default_workspace_id=(
            os.getenv("MESSENGER_DEFAULT_WORKSPACE_ID") or None
        ),
    )


_settings: Settings | None = None


def get_settings() -> Settings:
    """Dependency provider returning the Settings singleton (built on first use).

    Built lazily so agent code can import the defaults above without the knowledge-store credentials;
    `from core.config import SETTINGS` (main.py) still builds and validates it at import time.
    """
    global _settings
    if _settings is None:
        _settings = load_settings()
    return _settings


def __getattr__(name: str) -> Any:
    if name == "SETTINGS":
        return get_settings()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _env_value(name: str, default: Any) -> Any:
    """Raw environment value (pydantic converts and validates it), or the default when unset or empty."""
    raw = os.getenv(name)
    return raw.strip() if raw and raw.strip() else default


# ---------------------------------------------------------------------------------------------------------
# Agent configuration (platform .env + per-workspace agent.yaml)
# ---------------------------------------------------------------------------------------------------------
class ConfigError(ValueError):
    """A configuration value is missing or invalid. Raised at startup so the backend does not run half-configured."""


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
            raise ValueError(
                f"staff_hours must look like 08:00-21:00, got {value!r}"
            ) from exc
        if hours.opens >= hours.closes:
            raise ValueError(f"staff_hours must open before it closes, got {value!r}")
        return hours

    def is_open(self, at: datetime) -> bool:
        return self.opens <= at.time() < self.closes

    def __str__(self) -> str:
        return f"{self.opens:%H:%M}-{self.closes:%H:%M}"


class WorkspaceAgentFile(BaseSchema):
    """Schema of `<workspace>/agent.yaml`: only what a business owner may set. Unknown keys are rejected."""

    kb_relevance_threshold: float | None = Field(default=None, ge=0.0, le=1.0)
    compaction_turn_threshold: int | None = Field(default=None, ge=1)
    compaction_message_threshold: int | None = Field(default=None, ge=2)
    profile_retention_days: int | None = Field(
        default=None, ge=1, le=MAX_RETENTION_DAYS
    )
    staff_hours: str | None = None
    # A secret is never stored in plain text: run `python backend/scripts/seal_secret.py <value>` and paste
    # the "sealed:..." output here (de_tai_03 §1.5, BizCare §6).
    business_api_token: str | None = Field(default=None, repr=False)

    @field_validator("staff_hours")
    @classmethod
    def _check_hours(cls, value: str | None) -> str | None:
        if value is not None:
            StaffHours.parse(value)
        return value

    @field_validator("business_api_token")
    @classmethod
    def _must_be_sealed(cls, value: str | None) -> str | None:
        if value is not None and not value.startswith(SEALED_PREFIX):
            raise ValueError(
                "business_api_token must be sealed (run backend/scripts/seal_secret.py), never plain text"
            )
        return value


class AgentConfig(BaseSchema):
    """Everything the agent code reads instead of writing a literal. Build it with load_agent_config()."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    workspace_id: str | None = None
    # LLM
    llm_model: str = Field(min_length=1)
    uc02_model: str | None = None
    llm_base_url: str | None = None
    llm_api_key: str | None = Field(default=None, repr=False)
    # Tools (BizCare §3.5.a, §4.3)
    tool_timeout_seconds: float = Field(gt=0, le=60)
    tool_max_retries: int = Field(ge=0, le=5)
    max_tool_calls: int = Field(ge=1, le=20)
    # Self-repair (BizCare §3.3.a)
    max_repair_rounds: int = Field(ge=0, le=5)
    # Per workspace (BizCare §2.2.b, §3.7.a)
    kb_relevance_threshold: float = Field(ge=0.0, le=1.0)
    compaction_turn_threshold: int = Field(ge=1)
    compaction_message_threshold: int = Field(ge=2)
    profile_retention_days: int = Field(ge=1, le=MAX_RETENTION_DAYS)
    staff_hours: StaffHours | None = None
    business_api_token: str | None = Field(default=None, repr=False)
    # Platform services
    pii_tracer_url: str = Field(min_length=1)
    pii_tracer_timeout_seconds: float = Field(gt=0)
    langsmith_endpoint: str = Field(min_length=1)
    langsmith_project: str = Field(min_length=1)

    @field_validator("staff_hours", mode="before")
    @classmethod
    def _parse_hours(cls, value: Any) -> Any:
        return StaffHours.parse(value) if isinstance(value, str) else value


def workspace_config_dir() -> Path:
    """Folder holding one sub-folder per workspace (agent.yaml, policy.yaml, brand_voice.md)."""
    return Path(
        _env_value("WORKSPACE_CONFIG_DIR", DEFAULT_WORKSPACE_CONFIG_DIR)
    ).resolve()


def channels_db_path() -> Path:
    """SQLite file of channel connections (fanpage id + sealed page token). Under data/, never committed."""
    return Path(_env_value("CHANNELS_DB_PATH", DEFAULT_CHANNELS_DB)).resolve()


def eval_results_dir() -> Path:
    """Folder the eval runner writes to (evals/results/<tag>/<stamp>/results.json); read by the eval dashboard."""
    return Path(_env_value("EVAL_RESULTS_DIR", DEFAULT_EVAL_RESULTS_DIR)).resolve()


class GraphApiSettings(BaseSchema):
    """Where and how the backend calls the Meta Graph API (fanpage connection check)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    base_url: str = Field(min_length=1)
    version: str = Field(min_length=2)
    timeout_seconds: float = Field(gt=0, le=60)


def graph_api_settings() -> GraphApiSettings:
    return GraphApiSettings(
        base_url=str(_env_value("MESSENGER_GRAPH_API_BASE", DEFAULT_GRAPH_API_BASE)),
        version=str(
            _env_value("MESSENGER_GRAPH_API_VERSION", DEFAULT_GRAPH_API_VERSION)
        ),
        timeout_seconds=_env_value(
            "MESSENGER_GRAPH_TIMEOUT", DEFAULT_GRAPH_TIMEOUT_SECONDS
        ),
    )


def public_base_url() -> str | None:
    """Public https address of this backend (e.g. a cloudflared / ngrok tunnel) that Meta calls for the webhook."""
    value = _env_value("PUBLIC_BASE_URL", None)
    return str(value).rstrip("/") if value else None


def workspace_file(workspace_id: str, name: str) -> Path:
    """Path of one workspace file; refuses ids that could escape the config folder."""
    if not WORKSPACE_ID_RE.match(workspace_id or ""):
        raise ConfigError(
            f"Invalid workspace_id {workspace_id!r}: must match ^[a-z0-9-]+$"
        )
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
    """Defaults, then .env, then the workspace's agent.yaml.

    Read on every call (a few env lookups and one small file), so a changed value applies to the next
    conversation without a code change, and tests can override it with monkeypatch.setenv.
    """
    values: dict[str, Any] = {
        "workspace_id": workspace_id,
        "llm_model": _env_value("OPENAI_MODEL", None)
        or _env_value("MODEL_ID", DEFAULT_LLM_MODEL),
        "uc02_model": _env_value("UC02_MODEL", None),
        "llm_base_url": _env_value("OPENAI_BASE_URL", None)
        or _env_value("OPENAI_API_BASE", None),
        "llm_api_key": _env_value("OPENAI_API_KEY", None),
        "tool_timeout_seconds": _env_value(
            "TOOL_TIMEOUT_SECONDS", DEFAULT_TOOL_TIMEOUT_SECONDS
        ),
        "tool_max_retries": _env_value("TOOL_MAX_RETRIES", DEFAULT_TOOL_MAX_RETRIES),
        "max_tool_calls": _env_value("MAX_TOOL_CALLS", DEFAULT_MAX_TOOL_CALLS),
        "max_repair_rounds": _env_value("MAX_REPAIR_ROUNDS", DEFAULT_MAX_REPAIR_ROUNDS),
        "kb_relevance_threshold": _env_value(
            "KB_RELEVANCE_THRESHOLD", DEFAULT_KB_RELEVANCE_THRESHOLD
        ),
        "compaction_turn_threshold": _env_value(
            "COMPACTION_TURN_THRESHOLD", DEFAULT_COMPACTION_TURN_THRESHOLD
        ),
        "compaction_message_threshold": _env_value(
            "COMPACTION_MESSAGE_THRESHOLD", DEFAULT_COMPACTION_MESSAGE_THRESHOLD
        ),
        "profile_retention_days": _env_value(
            "CUSTOMER_PROFILE_RETENTION_DAYS", DEFAULT_RETENTION_DAYS
        ),
        "staff_hours": _env_value("STAFF_HOURS", None),
        "pii_tracer_url": _env_value("PII_TRACER_URL", DEFAULT_PII_TRACER_URL),
        "pii_tracer_timeout_seconds": _env_value(
            "PII_TRACER_TIMEOUT", DEFAULT_PII_TRACER_TIMEOUT_SECONDS
        ),
        "langsmith_endpoint": _env_value(
            "LANGCHAIN_ENDPOINT", DEFAULT_LANGSMITH_ENDPOINT
        ),
        "langsmith_project": _env_value("LANGCHAIN_PROJECT", DEFAULT_LANGSMITH_PROJECT),
    }
    if workspace_id is not None:
        overrides = _read_agent_file(workspace_id).model_dump(exclude_none=True)
        if "business_api_token" in overrides:
            overrides["business_api_token"] = _unseal(overrides["business_api_token"])
        values.update(overrides)
    try:
        return AgentConfig.model_validate(values)
    except ValidationError as exc:
        where = f"workspace {workspace_id!r}" if workspace_id else ".env"
        raise ConfigError(f"Invalid agent config ({where}): {exc}") from exc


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


def assistant_name(workspace_id: str) -> str:
    """Assistant display name from the workspace's widget.json, or "" when unset/unreadable."""
    path = workspace_file(workspace_id, WIDGET_FILE)
    if not path.is_file():
        return ""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    if not isinstance(data, dict):
        return ""
    return str(data.get("assistant_name") or "").strip()


def configured_workspaces() -> list[str]:
    """Workspaces that have a config folder or an API address in WORKSPACE_API_URLS."""
    found: set[str] = set()
    root = workspace_config_dir()
    if root.is_dir():
        found.update(
            p.name
            for p in root.iterdir()
            if p.is_dir() and WORKSPACE_ID_RE.match(p.name)
        )
    for item in (os.getenv("WORKSPACE_API_URLS") or "").split(","):
        workspace_id = item.split("=", 1)[0].strip()
        if workspace_id:
            found.add(workspace_id)
    return sorted(found)


def validate_config_on_startup() -> list[AgentConfig]:
    """Fail fast: check .env and every workspace's agent.yaml / policy.yaml before serving any chat."""
    configs = [load_agent_config()]
    for workspace_id in configured_workspaces():
        configs.append(load_agent_config(workspace_id))
        load_policy(workspace_id)
    return configs
