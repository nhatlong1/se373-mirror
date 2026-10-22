"""Application configuration and immutable module-level settings."""

import os
from typing import List, Optional

import dotenv
from pydantic import Field

from schemas.base import BaseSchema

dotenv.load_dotenv()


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
    cors_origins: List[str] = Field(
        default=["*"],
        description="Allowed CORS origin domains.",
    )

    # OpenAPI and Swagger documentation endpoints
    docs_url: Optional[str] = Field(
        default="/docs",
        description="Path for Swagger UI or None to disable.",
    )
    redoc_url: Optional[str] = Field(
        default="/redoc",
        description="Path for ReDoc UI or None to disable.",
    )
    openapi_url: Optional[str] = Field(
        default="/openapi.json",
        description="Path for OpenAPI JSON schema or None to disable.",
    )

    # External services
    qdrant_url: str = Field(
        default="http://127.0.0.1:6333",
        description="Qdrant vector store REST endpoint.",
    )
    qdrant_grpc_url: str = Field(
        default="http://127.0.0.1:6334",
        description="Qdrant vector store gRPC endpoint.",
    )
    qdrant_api_key: Optional[str] = Field(
        default=None,
        description="Optional API key for Qdrant authentication.",
    )
    fs_s3_endpoint: str = Field(
        default="http://127.0.0.1:8333",
        description="SeaweedFS S3 document store endpoint.",
    )
    seaweedfs_access_key: Optional[str] = Field(
        default=None,
        description=(
            "Master/admin access key for SeaweedFS S3. Tenants are isolated by"
            " bucket, requiring elevated permissions to manage per-tenant"
            " storage."
        ),
    )
    seaweedfs_secret_key: Optional[str] = Field(
        default=None,
        description=(
            "Master/admin secret key for SeaweedFS S3. Tenants are isolated by"
            " bucket, requiring elevated permissions to manage per-tenant"
            " storage."
        ),
    )

    # Model providers (Dual-provider architecture: Google/Vertex AI & OpenAI-compatible)
    model_provider: str = Field(
        default="gemini",
        description=(
            "Primary model provider identifier (e.g., 'gemini', 'vertexai', "
            "'openai', or OpenAI-compatible endpoint)."
        ),
    )
    openai_api_key: Optional[str] = Field(
        default=None,
        description="API key for OpenAI or OpenAI-compatible provider.",
    )
    openai_base_url: Optional[str] = Field(
        default=None,
        description="Base URL for OpenAI-compatible endpoint.",
    )
    google_api_key: Optional[str] = Field(
        default=None,
        description="API key for Google Gemini / Vertex AI API.",
    )
    google_project_id: Optional[str] = Field(
        default=None,
        description="Google Cloud project ID when using Vertex AI.",
    )
    google_location: Optional[str] = Field(
        default="us-central1",
        description="Google Cloud region/location when using Vertex AI.",
    )


def _parse_bool(val: Optional[str], default: bool = False) -> bool:
    """Helper to parse a boolean string from environment variables."""
    if val is None:
        return default
    return val.strip().lower() in ("true", "1", "yes", "t", "y")


def _parse_list(val: Optional[str], default: List[str]) -> List[str]:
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
        qdrant_url=os.getenv("QDRANT_URL", "http://127.0.0.1:6333"),
        qdrant_grpc_url=os.getenv("QDRANT_GRPC_URL", "http://127.0.0.1:6334"),
        qdrant_api_key=os.getenv("QDRANT_API_KEY"),
        fs_s3_endpoint=os.getenv("FS_S3_ENDPOINT", "http://127.0.0.1:8333"),
        seaweedfs_access_key=(
            os.getenv("SEAWEEDFS_ACCESS_KEY") or os.getenv("FS_S3_BOOTSTRAP_ACCESS_KEY")
        ),
        seaweedfs_secret_key=(
            os.getenv("SEAWEEDFS_SECRET_KEY") or os.getenv("FS_S3_BOOTSTRAP_SECRET_KEY")
        ),
        model_provider=os.getenv("MODEL_PROVIDER", "gemini"),
        openai_api_key=os.getenv("OPENAI_API_KEY"),
        openai_base_url=(os.getenv("OPENAI_BASE_URL") or os.getenv("OPENAI_API_BASE")),
        google_api_key=os.getenv("GOOGLE_API_KEY"),
        google_project_id=(
            os.getenv("GOOGLE_PROJECT_ID") or os.getenv("GOOGLE_CLOUD_PROJECT")
        ),
        google_location=(
            os.getenv("GOOGLE_LOCATION")
            or os.getenv("GOOGLE_CLOUD_LOCATION")
            or "us-central1"
        ),
    )


# Immutable module-level singleton instance
SETTINGS: Settings = load_settings()


def get_settings() -> Settings:
    """Dependency provider returning the module-level SETTINGS singleton."""
    return SETTINGS
