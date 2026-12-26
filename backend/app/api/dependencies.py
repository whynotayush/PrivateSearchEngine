"""FastAPI route dependencies."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Request

from app.security.auth import (
    AuthPrincipal,
    require_admin_token,
    require_read_access,
    require_scope,
)
from app.services.container import AppContainer
from app.services.search_service import CrawlService, SearchService


def get_container(request: Request) -> AppContainer:
    """Resolve the AppContainer attached to the running FastAPI application."""
    container = getattr(request.app.state, "container", None)
    if not isinstance(container, AppContainer):
        raise RuntimeError("Application container is not initialized.")
    return container


def get_search_service(
    container: Annotated[AppContainer, Depends(get_container)],
) -> SearchService:
    """Provide SearchService bound to active AppContainer."""
    return SearchService(container)


def get_crawl_service(
    container: Annotated[AppContainer, Depends(get_container)],
) -> CrawlService:
    """Provide CrawlService bound to active AppContainer."""
    return CrawlService(container)


ContainerDep = Annotated[AppContainer, Depends(get_container)]
SearchServiceDep = Annotated[SearchService, Depends(get_search_service)]
CrawlServiceDep = Annotated[CrawlService, Depends(get_crawl_service)]
ReadAuthDep = Annotated[AuthPrincipal, Depends(require_read_access)]
AdminAuthDep = Annotated[AuthPrincipal, Depends(require_admin_token)]
CrawlAuthDep = Annotated[AuthPrincipal, Depends(require_scope("crawl"))]
IndexAuthDep = Annotated[AuthPrincipal, Depends(require_scope("index"))]
