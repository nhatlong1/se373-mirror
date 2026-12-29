"""FastAPI application entrypoint, lifecycle configuration, and runner."""

import asyncio
import logging
import os
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager, suppress

import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from core.config import get_settings, validate_config_on_startup
from core.logging import setup_logging


def _bootstrap_logging() -> None:
    """Configure structured logging at module import time before router imports or app creation."""
    try:
        settings = get_settings()
    except Exception:  # noqa: BLE001 - fall back to env vars if settings validation fails at import time
        # logging-guardrail: ignore[broad-except]: logging is not yet initialized; fall back to env vars
        app_env = (os.getenv("APP_ENV") or "development").strip().lower()
        raw_debug = (os.getenv("APP_DEBUG") or os.getenv("DEBUG") or "").strip().lower()
        debug = raw_debug in ("1", "true", "yes", "on")
        raw_level = (os.getenv("LOG_LEVEL") or "").strip()
        level: str | None = raw_level or None
        raw_format = (os.getenv("LOG_FORMAT") or "").strip().lower()
        log_format = raw_format or ("json" if app_env in ("staging", "production") else "text")
        setup_logging(debug=debug, level=level, log_format=log_format)
        return

    setup_logging(
        debug=settings.debug,
        level=settings.log_level,
        log_format=settings.log_format,
    )


_bootstrap_logging()

from api.deps import HEADER_WORKSPACE_ID  # noqa: E402
from api.v1.endpoints.health import router as health_router  # noqa: E402
from api.v1.router import api_v1_router  # noqa: E402
from core.exceptions import register_exception_handlers  # noqa: E402
from core.middleware import (  # noqa: E402
    HEADER_REQUEST_ID,
    AccessLogMiddleware,
    RequestIDMiddleware,
)
from core.rate_limit import (  # noqa: E402
    HEADER_RATELIMIT_LIMIT,
    HEADER_RATELIMIT_REMAINING,
    HEADER_RATELIMIT_RESET,
    HEADER_RETRY_AFTER,
    RateLimitMiddleware,
    SlidingWindowRateLimiter,
)
from observability.langfuse_client import (  # noqa: E402
    begin_langfuse_auth_check,
    complete_langfuse_auth_check,
    record_langfuse_startup_auth_failure,
    run_langfuse_recovery_loop,
    verify_langfuse_auth,
)
from observability.langfuse_client import (  # noqa: E402
    flush_and_shutdown as flush_and_shutdown_langfuse,
)
from observability.langfuse_client import (  # noqa: E402
    verify_langfuse_auth as _default_verify_langfuse_auth,
)
from observability.readiness import build_default_readiness_registry  # noqa: E402
from observability.trace_writer import shutdown_trace_writer  # noqa: E402

logger = logging.getLogger(__name__)
STARTUP_AUTH_TIMEOUT_SECONDS: float = 3.0


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Manage application startup and shutdown lifecycle events."""
    settings = get_settings()
    setup_logging(
        debug=settings.debug,
        level=settings.log_level,
        log_format=settings.log_format,
    )
    logger.info(
        "Starting %s v%s in %s environment (debug=%s)",
        settings.app_name,
        settings.app_version,
        settings.app_env,
        settings.debug,
    )
    # Fail fast on a bad .env value or a bad agent.yaml / policy.yaml of any workspace.
    configs = validate_config_on_startup()
    logger.info("Agent config valid for %d workspace scope(s)", len(configs))
    from services.knowledge.service import KnowledgeService

    knowledge_service = getattr(app.state, "knowledge_service", None)
    if knowledge_service is None:
        knowledge_service = KnowledgeService()
        app.state.knowledge_service = knowledge_service

    await knowledge_service.startup()
    from services.messenger_queue import start_messenger_queue, stop_messenger_queue
    from services.sse_delivery_worker import get_sse_delivery_worker

    app.state.messenger_queue = await start_messenger_queue()
    sse_delivery_worker = get_sse_delivery_worker()
    sse_delivery_worker.start()
    app.state.shutting_down = False
    app.state.workers_started = True
    from memory.config import get_checkpoint_base_dir

    checkpoint_dir = get_checkpoint_base_dir()
    try:
        checkpoint_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        logger.warning(
            "Unable to create SQLite checkpoints directory %s: %s",
            checkpoint_dir,
            exc,
        )
    if getattr(app.state, "readiness_registry", None) is None:
        app.state.readiness_registry = build_default_readiness_registry(
            settings,
            knowledge_service=knowledge_service,
        )
    auth_generation = begin_langfuse_auth_check()
    try:
        if verify_langfuse_auth is _default_verify_langfuse_auth:
            auth_coro = asyncio.to_thread(verify_langfuse_auth, auth_generation=auth_generation)
        else:
            auth_coro = asyncio.to_thread(verify_langfuse_auth)
        auth_verified = bool(await asyncio.wait_for(auth_coro, timeout=STARTUP_AUTH_TIMEOUT_SECONDS))
    except Exception as exc:  # noqa: BLE001 - telemetry startup check must never block app boot
        # logging-guardrail: ignore[broad-except]: delegated to record_langfuse_startup_auth_failure
        record_langfuse_startup_auth_failure(exc, generation=auth_generation)
    else:
        complete_langfuse_auth_check(auth_verified, generation=auth_generation)
    langfuse_recovery_stop = asyncio.Event()
    langfuse_recovery_task = asyncio.create_task(
        run_langfuse_recovery_loop(
            stop_event=langfuse_recovery_stop,
            initial_backoff_seconds=settings.langfuse_recovery_initial_backoff_seconds,
            max_backoff_seconds=settings.langfuse_recovery_max_backoff_seconds,
            auth_timeout_seconds=STARTUP_AUTH_TIMEOUT_SECONDS,
            verify_fn=verify_langfuse_auth,
        ),
        name="langfuse-auth-recovery",
    )
    try:
        yield
    finally:
        logger.info("Shutting down %s gracefully", settings.app_name)
        app.state.shutting_down = True
        app.state.workers_started = False
        langfuse_recovery_stop.set()
        langfuse_recovery_task.cancel()
        with suppress(asyncio.CancelledError):
            await langfuse_recovery_task
        try:
            await stop_messenger_queue()
        except Exception as exc:  # continue shutdown even if queue drain fails
            logger.warning("Error stopping Messenger job queue: %s", exc, exc_info=True)
        try:
            await knowledge_service.close()
        except Exception as exc:  # continue flushing telemetry even if knowledge service close fails
            logger.warning("Error closing knowledge service: %s", exc, exc_info=True)
        try:
            await asyncio.to_thread(shutdown_trace_writer)
        except Exception as exc:
            logger.warning("Error shutting down trace writer: %s", exc, exc_info=True)
        try:
            await asyncio.to_thread(flush_and_shutdown_langfuse)
        except Exception as exc:
            logger.warning("Error shutting down Langfuse client: %s", exc, exc_info=True)
        try:
            await asyncio.to_thread(sse_delivery_worker.stop)
        except Exception as exc:
            logger.warning("Error draining SSE delivery worker: %s", exc, exc_info=True)
        try:
            from api.v1.endpoints.chat import close_all_orchestrators
            from memory.customer_profile import close_default_profile_store
            from services import fanpage
            from services.auth import close_auth_service

            await asyncio.to_thread(close_all_orchestrators)
            await asyncio.to_thread(close_default_profile_store)
            await asyncio.to_thread(close_auth_service)
            await asyncio.to_thread(fanpage.close_graph_client)
            await asyncio.to_thread(fanpage.close_all_stores)
        except Exception as exc:
            logger.warning("Error closing SQLite profile/orchestrator/auth stores: %s", exc, exc_info=True)


def create_app() -> FastAPI:
    """Build and configure the FastAPI application instance."""
    settings = get_settings()
    app_instance = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        docs_url=settings.docs_url,
        redoc_url=settings.redoc_url,
        openapi_url=settings.openapi_url,
        lifespan=lifespan,
    )

    # Tiered sliding-window rate limiting middleware (inner to CORS so 429s still carry CORS headers)
    rate_limiter = SlidingWindowRateLimiter(
        window_seconds=settings.rate_limit_window_seconds,
        chat_limit=settings.rate_limit_chat_rpm,
        auth_limit=settings.rate_limit_auth_rpm,
        default_limit=settings.rate_limit_default_rpm,
        enabled=settings.rate_limit_enabled,
    )
    app_instance.state.rate_limiter = rate_limiter
    app_instance.add_middleware(
        RateLimitMiddleware,
        limiter=rate_limiter,
        trusted_proxies=settings.rate_limit_trusted_proxies,
    )

    # Logging and correlation middleware
    app_instance.add_middleware(AccessLogMiddleware)
    app_instance.add_middleware(RequestIDMiddleware)

    # Cross-Origin Resource Sharing middleware (outermost so error/429 responses include CORS headers)
    app_instance.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "If-None-Match",
            HEADER_WORKSPACE_ID,
            HEADER_REQUEST_ID,
        ],
        expose_headers=[
            "ETag",
            HEADER_REQUEST_ID,
            HEADER_RATELIMIT_LIMIT,
            HEADER_RATELIMIT_REMAINING,
            HEADER_RATELIMIT_RESET,
            HEADER_RETRY_AFTER,
        ],
    )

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
    settings = get_settings()
    uvicorn.run(
        "main:app",
        host=settings.host,
        port=settings.port,
        reload=settings.debug,
        proxy_headers=False,
        access_log=False,
    )


if __name__ == "__main__":
    main()
