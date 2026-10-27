"""Application configuration and immutable module-level settings."""

import os
from enum import StrEnum

import dotenv
from pydantic import Field, model_validator

from schemas.base import BaseSchema

dotenv.load_dotenv()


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
        description="Access key for S3-compatible document store.",
    )
    seaweedfs_secret_key: str = Field(
        description="Secret key for S3-compatible document store.",
    )

    # Embedding Service (OpenAI-compatible)
    embedding_endpoint: str = Field(
        description="Base URL for OpenAI-compatible embedding service.",
    )
    embedding_model: str = Field(
        description="Designated text-only embedding model identifier.",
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
        description="API key for OpenAI or OpenAI-compatible provider.",
    )
    openai_base_url: str | None = Field(
        default=None,
        description="Base URL for OpenAI-compatible endpoint.",
    )
    google_api_key: str | None = Field(
        default=None,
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
    )


# Module-level singleton instance
SETTINGS: Settings = load_settings()


def get_settings() -> Settings:
    """Dependency provider returning the module-level SETTINGS singleton."""
    return SETTINGS
