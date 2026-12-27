"""Top-level v1 API router aggregating all feature routers."""

from __future__ import annotations

from fastapi import APIRouter

from app.api.routes import (
    auth_keys,
    crawl,
    documents,
    federation,
    health,
    history,
    index,
    search,
    settings_routes,
    workspace,
)

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(search.router)
api_router.include_router(documents.router)
api_router.include_router(history.router)
api_router.include_router(settings_routes.router)
api_router.include_router(crawl.router)
api_router.include_router(crawl.ops_router)
api_router.include_router(index.router)
api_router.include_router(auth_keys.router)
api_router.include_router(workspace.router)
api_router.include_router(federation.router)
