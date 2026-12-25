"""Search and suggestion endpoints."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, status

from app.api.dependencies import SearchServiceDep
from app.schemas.api import SearchResponseSchema, SuggestResponseSchema

router = APIRouter(tags=["search"])


@router.get("/search", response_model=SearchResponseSchema)
def search_documents(
    service: SearchServiceDep,
    q: str = Query(..., min_length=1, max_length=512, description="Search query string"),
    mode: Literal["keyword", "semantic", "hybrid"] | None = Query(default=None),
    page: int = Query(default=1, ge=1, le=500),
    page_size: int | None = Query(default=None, ge=1, le=100),
    domain: str | None = Query(default=None, max_length=255),
    language: str | None = Query(default=None, max_length=32),
    date_from: Annotated[date | None, Query()] = None,
    date_to: Annotated[date | None, Query()] = None,
    sort: Literal["relevance", "date"] = Query(default="relevance"),
    safe_search: Literal["off", "moderate", "strict"] | None = Query(default=None),
    explain: bool = Query(default=True),
) -> SearchResponseSchema:
    """Execute keyword, semantic, or hybrid search with transparent explanations."""
    try:
        return service.search(
            q=q,
            mode=mode,
            page=page,
            page_size=page_size,
            domain=domain,
            language=language,
            date_from=date_from,
            date_to=date_to,
            sort=sort,
            safe_search=safe_search,
            explain=explain,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("/suggest", response_model=SuggestResponseSchema)
def suggest_queries(
    service: SearchServiceDep,
    q: str = Query(default="", max_length=128),
    limit: int = Query(default=8, ge=1, le=20),
) -> SuggestResponseSchema:
    """Return autocomplete suggestions from local query history and indexed terms."""
    return service.suggest(q=q, limit=limit)
