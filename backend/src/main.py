"""FastAPI application entrypoint, lifecycle configuration, and runner."""

import logging
from contextlib import asynccontextmanager
from typing import AsyncGenerator

import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from api.v1.endpoints.health import router as health_router
from api.v1.router import api_v1_router
from core.config import SETTINGS, validate_config_on_startup
from core.exceptions import register_exception_handlers
from core.logging import setup_logging
from core.middleware import (
    HEADER_REQUEST_ID,
    AccessLogMiddleware,
    RequestIDMiddleware,
)

logger = logging.getLogger("bizcare.main")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Manage application startup and shutdown lifecycle events."""
    setup_logging(debug=SETTINGS.debug)
    logger.info(
        "Starting %s v%s in %s environment (debug=%s)",
        SETTINGS.app_name,
        SETTINGS.app_version,
        SETTINGS.app_env,
        SETTINGS.debug,
    )
    # Fail fast on a bad .env value or a bad agent.yaml / policy.yaml of any workspace.
    configs = validate_config_on_startup()
    logger.info("Agent config valid for %d scope(s): %s", len(configs), configs[0])
    from services.knowledge.service import KnowledgeService

    knowledge_service = getattr(app.state, "knowledge_service", None)
    if knowledge_service is None:
        knowledge_service = KnowledgeService()
        app.state.knowledge_service = knowledge_service

    await knowledge_service.startup()
    try:
        yield
    finally:
        logger.info("Shutting down %s gracefully", SETTINGS.app_name)
        await knowledge_service.close()


def create_app() -> FastAPI:
    """Build and configure the FastAPI application instance."""
    app_instance = FastAPI(
        title=SETTINGS.app_name,
        version=SETTINGS.app_version,
        docs_url=SETTINGS.docs_url,
        redoc_url=SETTINGS.redoc_url,
        openapi_url=SETTINGS.openapi_url,
        lifespan=lifespan,
    )

    # Cross-Origin Resource Sharing middleware
    app_instance.add_middleware(
        CORSMiddleware,
        allow_origins=SETTINGS.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=[HEADER_REQUEST_ID],
    )

    # Logging and correlation middleware
    app_instance.add_middleware(AccessLogMiddleware)
    app_instance.add_middleware(RequestIDMiddleware)

    # Centralized RFC 9457 exception handlers
    register_exception_handlers(app_instance)

    # Route registrations
    app_instance.include_router(health_router)
    app_instance.include_router(api_v1_router, prefix="/api/v1")
    app_instance.include_router(api_v1_router, prefix="/api")

    return app_instance


# Exported ASGI application instance
app: FastAPI = create_app()


def main() -> None:
    """Run local development server via Uvicorn."""
    uvicorn.run(
        "main:app",
        host=SETTINGS.host,
        port=SETTINGS.port,
        reload=SETTINGS.debug,
    )


if __name__ == "__main__":
    main()
