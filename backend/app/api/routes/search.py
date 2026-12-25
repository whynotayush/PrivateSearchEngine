"""Search and suggestion endpoints."""

from __future__ import annotations

import csv
import io
import json
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Response, status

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
    max_per_domain: int = Query(default=0, ge=0, le=10),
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
            max_per_domain=max_per_domain,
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


def _neutralize_csv_cell(value: str) -> str:
    if not value:
        return value
    first_non_space = value.lstrip(" ")
    if value[0] in {"=", "+", "-", "@", "\t", "\r", "\n"} or (
        first_non_space and first_non_space[0] in {"=", "+", "-", "@"}
    ):
        return "'" + value
    return value


@router.get("/export")
def export_search_results(
    service: SearchServiceDep,
    q: str = Query(..., min_length=1, max_length=512),
    format: Literal["json", "csv"] = Query(default="json"),
    mode: Literal["keyword", "semantic", "hybrid"] | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    domain: str | None = Query(default=None, max_length=255),
    language: str | None = Query(default=None, max_length=32),
    date_from: Annotated[date | None, Query()] = None,
    date_to: Annotated[date | None, Query()] = None,
    sort: Literal["relevance", "date"] = Query(default="relevance"),
    safe_search: Literal["off", "moderate", "strict"] | None = Query(default=None),
    max_per_domain: int = Query(default=0, ge=0, le=10),
) -> Response:
    """Export matching search results as JSON or CSV (with spreadsheet formula neutralization)."""
    try:
        res = service.search(
            q=q,
            mode=mode,
            page=1,
            page_size=limit,
            domain=domain,
            language=language,
            date_from=date_from,
            date_to=date_to,
            sort=sort,
            safe_search=safe_search,
            max_per_domain=max_per_domain,
            explain=False,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    if format == "json":
        payload = {
            "query": res.query,
            "effective_mode": res.effective_mode,
            "total_results": res.total_results,
            "results": [
                {
                    "title": item.title,
                    "url": item.url,
                    "domain": item.domain,
                    "language": item.language,
                    "score": item.score,
                    "description": item.meta_description,
                }
                for item in res.results
            ],
        }
        return Response(
            content=json.dumps(payload, indent=2),
            media_type="application/json",
            headers={"Content-Disposition": 'attachment; filename="search-results.json"'},
        )

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["title", "url", "domain", "language", "score", "description"])
    for item in res.results:
        writer.writerow(
            [
                _neutralize_csv_cell(item.title),
                _neutralize_csv_cell(item.url),
                _neutralize_csv_cell(item.domain),
                _neutralize_csv_cell(item.language or ""),
                f"{item.score:.6f}",
                _neutralize_csv_cell(item.meta_description),
            ]
        )
    return Response(
        content=buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="search-results.csv"'},
    )
