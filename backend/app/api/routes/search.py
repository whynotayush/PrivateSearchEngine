"""Search, private POST search, suggestion, and safe export endpoints."""

from __future__ import annotations

import csv
import io
import json
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Response, status

from app.api.dependencies import ContainerDep, ReadAuthDep, SearchServiceDep
from app.schemas.api import SearchPostRequestSchema, SearchResponseSchema, SuggestResponseSchema

router = APIRouter(tags=["search"])


@router.get("/search", response_model=SearchResponseSchema)
def search_documents(
    response: Response,
    service: SearchServiceDep,
    container: ContainerDep,
    principal: ReadAuthDep,
    q: str = Query(..., min_length=1, max_length=512, description="Search query string"),
    mode: Literal["keyword", "semantic", "hybrid"] | None = Query(default=None),
    vertical: Literal["all", "web", "news", "documents", "bookmarks", "docs"] = Query(
        default="all"
    ),
    collection_id: int | None = Query(default=None, ge=1),
    source_id: int | None = Query(default=None, ge=1),
    file_type: str | None = Query(default=None, max_length=32),
    page: int = Query(default=1, ge=1, le=500),
    page_size: int | None = Query(default=None, ge=1, le=100),
    domain: str | None = Query(default=None, max_length=255),
    language: str | None = Query(default=None, max_length=32),
    date_from: Annotated[date | None, Query()] = None,
    date_to: Annotated[date | None, Query()] = None,
    sort: Literal["relevance", "date"] | None = Query(default=None),
    safe_search: Literal["off", "moderate", "strict"] | None = Query(default=None),
    max_per_domain: int = Query(default=0, ge=0, le=10),
    explain: bool = Query(default=True),
    private: bool = Query(default=False),
) -> SearchResponseSchema:
    """Execute keyword, semantic, or hybrid search with transparent explanations."""
    enforce_tenant = container.settings.deployment_mode == "multi_user"
    if private or enforce_tenant:
        response.headers["Cache-Control"] = "no-store, private"
        response.headers["Pragma"] = "no-cache"
    try:
        return service.search(
            q=q,
            mode=mode,
            vertical=vertical,
            collection_id=collection_id,
            source_id=source_id,
            file_type=file_type,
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
            private_mode=private,
            owner_id=principal.owner_id,
            enforce_tenant=enforce_tenant,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/search", response_model=SearchResponseSchema)
def search_documents_post(
    payload: SearchPostRequestSchema,
    response: Response,
    service: SearchServiceDep,
    container: ContainerDep,
    principal: ReadAuthDep,
) -> SearchResponseSchema:
    """Execute search via POST body so sensitive queries stay out of URL query strings."""
    enforce_tenant = container.settings.deployment_mode == "multi_user"
    response.headers["Cache-Control"] = "no-store, private"
    response.headers["Pragma"] = "no-cache"
    try:
        return service.search(
            q=payload.q,
            mode=payload.mode,
            vertical=payload.vertical,
            collection_id=payload.collection_id,
            source_id=payload.source_id,
            file_type=payload.file_type,
            page=payload.page,
            page_size=payload.page_size,
            domain=payload.domain,
            language=payload.language,
            date_from=payload.date_from,
            date_to=payload.date_to,
            sort=payload.sort,
            safe_search=payload.safe_search,
            max_per_domain=payload.max_per_domain,
            explain=payload.explain,
            private_mode=payload.private_mode,
            owner_id=principal.owner_id,
            enforce_tenant=enforce_tenant,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("/suggest", response_model=SuggestResponseSchema)
def suggest_queries(
    service: SearchServiceDep,
    principal: ReadAuthDep,
    q: str = Query(default="", max_length=128),
    limit: int = Query(default=8, ge=1, le=20),
    private: bool = Query(default=False),
) -> SuggestResponseSchema:
    """Return autocomplete suggestions from local query history and indexed terms."""
    return service.suggest(q=q, limit=limit, owner_id=principal.owner_id, private_mode=private)


def _neutralize_csv_cell(value: str) -> str:
    if not value:
        return value
    stripped = value.lstrip(" \t\r\n\u00a0")
    if value[0] in {"=", "+", "-", "@", "\t", "\r", "\n"} or (
        stripped and stripped[0] in {"=", "+", "-", "@"}
    ):
        return "'" + value
    return value


@router.get("/export")
def export_search_results(
    service: SearchServiceDep,
    container: ContainerDep,
    principal: ReadAuthDep,
    q: str = Query(..., min_length=1, max_length=512),
    format: Literal["json", "csv"] = Query(default="json"),
    mode: Literal["keyword", "semantic", "hybrid"] | None = Query(default=None),
    vertical: Literal["all", "web", "news", "documents", "bookmarks", "docs"] = Query(
        default="all"
    ),
    limit: int = Query(default=50, ge=1, le=100),
    domain: str | None = Query(default=None, max_length=255),
    language: str | None = Query(default=None, max_length=32),
    date_from: Annotated[date | None, Query()] = None,
    date_to: Annotated[date | None, Query()] = None,
    sort: Literal["relevance", "date"] | None = Query(default=None),
    safe_search: Literal["off", "moderate", "strict"] | None = Query(default=None),
    max_per_domain: int = Query(default=0, ge=0, le=10),
) -> Response:
    """Export matching search results as JSON or CSV (with spreadsheet formula neutralization)."""
    enforce_tenant = container.settings.deployment_mode == "multi_user"
    try:
        res = service.search(
            q=q,
            mode=mode,
            vertical=vertical,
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
            private_mode=True,
            owner_id=principal.owner_id,
            enforce_tenant=enforce_tenant,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    if format == "json":
        payload = {
            "query": res.query,
            "effective_mode": res.effective_mode,
            "vertical": res.vertical,
            "total_results": res.total_results,
            "exported_count": len(res.results),
            "truncated": res.total_results > len(res.results),
            "results": [
                {
                    "title": item.title,
                    "url": item.url,
                    "domain": item.domain,
                    "doc_type": item.doc_type,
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
            headers={
                "Content-Disposition": 'attachment; filename="search-results.json"',
                "Cache-Control": "no-store, private",
            },
        )

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["title", "url", "domain", "doc_type", "language", "score", "description"])
    for item in res.results:
        writer.writerow(
            [
                _neutralize_csv_cell(item.title),
                _neutralize_csv_cell(item.url),
                _neutralize_csv_cell(item.domain),
                _neutralize_csv_cell(item.doc_type),
                _neutralize_csv_cell(item.language or ""),
                f"{item.score:.6f}",
                _neutralize_csv_cell(item.meta_description),
            ]
        )
    return Response(
        content=buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="search-results.csv"',
            "Cache-Control": "no-store, private",
        },
    )
