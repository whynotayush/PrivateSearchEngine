"""FastAPI application factory, lifespan, security middleware, and safe error handlers."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from xml.sax.saxutils import escape as xml_escape

import httpx
from fastapi import FastAPI, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.router import api_router
from app.config import Settings, get_settings
from app.database.session import DatabaseManager
from app.embeddings.model_manager import EmbeddingProvider
from app.logging_config import configure_logging
from app.security.network_safety import DNSResolver
from app.security.rate_limiting import (
    RateLimitBackend,
    RedisRateLimitStore,
    SecurityMiddleware,
    SlidingWindowRateLimiter,
)
from app.services.container import AppContainer

logger = logging.getLogger(__name__)


def create_app(
    settings: Settings | None = None,
    *,
    db: DatabaseManager | None = None,
    custom_embedding_provider: EmbeddingProvider | None = None,
    crawler_transport: httpx.AsyncBaseTransport | None = None,
    crawler_resolver: DNSResolver | None = None,
) -> FastAPI:
    """Create and configure a FastAPI application instance."""
    resolved_settings = settings or get_settings()
    configure_logging(resolved_settings.log_level)

    container = AppContainer(
        settings=resolved_settings,
        db=db,
        custom_embedding_provider=custom_embedding_provider,
        crawler_transport=crawler_transport,
        crawler_resolver=crawler_resolver,
    )
    rate_limiter: RateLimitBackend
    if resolved_settings.queue_backend == "redis" and resolved_settings.redis_url.strip():
        rate_limiter = RedisRateLimitStore(
            redis_url=resolved_settings.redis_url,
            window_seconds=60,
            fallback_mode=resolved_settings.redis_rate_limit_fallback,
        )
    else:
        rate_limiter = SlidingWindowRateLimiter(window_seconds=60)

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        application.state.container = container
        application.state.rate_limiter = rate_limiter
        if resolved_settings.embedded_worker_enabled:
            from app.worker import run_worker_loop

            container.worker_stop_event.clear()
            container.worker_task = asyncio.create_task(
                run_worker_loop(container, stop_event=container.worker_stop_event)
            )
        try:
            yield
        finally:
            await container.cancel_active_crawls()
            container.db.dispose()

    app = FastAPI(
        title=resolved_settings.app_name,
        version=resolved_settings.app_version,
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
        lifespan=lifespan,
    )
    # Attach eagerly as well so TestClient without context manager still resolves container
    app.state.container = container
    app.state.rate_limiter = rate_limiter

    app.add_middleware(
        SecurityMiddleware,
        max_body_bytes=resolved_settings.max_request_body_bytes,
        rate_limiter=rate_limiter,
        search_limit_per_min=resolved_settings.rate_limit_search_per_minute,
        admin_limit_per_min=resolved_settings.rate_limit_admin_per_minute,
        api_prefix=resolved_settings.api_prefix,
        trust_proxy_headers=resolved_settings.trust_proxy_headers,
    )
    # Register CORSMiddleware last so it executes outermost (including 413/429 & preflight)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=resolved_settings.allowed_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization", "X-Admin-Token"],
    )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(_request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled server exception: %s", type(exc).__name__)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": "Internal server error."},
        )

    app.include_router(api_router, prefix=resolved_settings.api_prefix)

    @app.get("/opensearch.xml", include_in_schema=True)
    def opensearch_descriptor(request: Request) -> Response:
        origin = xml_escape(str(request.base_url).rstrip("/"))
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<OpenSearchDescription xmlns="http://a9.com/-/spec/opensearch/1.1/">'
            "<ShortName>Private Search</ShortName>"
            "<Description>Independent privacy-first web search engine</Description>"
            "<InputEncoding>UTF-8</InputEncoding>"
            f'<Url type="text/html" method="get" template="{origin}/?q={{searchTerms}}"/>'
            f'<Url type="application/x-suggestions+json" method="get" '
            f'template="{origin}{resolved_settings.api_prefix}/suggest?q={{searchTerms}}"/>'
            "</OpenSearchDescription>"
        )
        return Response(content=xml, media_type="application/opensearchdescription+xml")

    return app


app = create_app()
