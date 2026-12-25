"""Protected crawl job submission, monitoring, and cancellation endpoints."""

from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, HTTPException, Query, Request, status

from app.api.dependencies import AdminAuthDep, ContainerDep, CrawlServiceDep
from app.database.models import CrawlAttempt, CrawlJob
from app.database.repositories import CrawlJobRepository
from app.schemas.api import CrawlAttemptSchema, CrawlJobCreateSchema, CrawlJobResponseSchema
from app.security.network_safety import UnsafeTargetError, validate_url_target
from app.security.validation import validate_domain_filter
from app.services.audit import extract_actor_token, record_audit_event

router = APIRouter(prefix="/crawl/jobs", tags=["crawler"])


def _serialize_job(
    job: CrawlJob, attempts: list[CrawlAttempt] | None = None
) -> CrawlJobResponseSchema:
    return CrawlJobResponseSchema(
        id=job.id,
        seed_urls=json.loads(job.seed_urls_json),
        status=job.status,
        max_depth=job.max_depth,
        max_pages=job.max_pages,
        allowed_domains=json.loads(job.allowed_domains_json),
        blocked_domains=json.loads(job.blocked_domains_json),
        pages_discovered=job.pages_discovered,
        pages_crawled=job.pages_crawled,
        pages_indexed=job.pages_indexed,
        pages_failed=job.pages_failed,
        error_summary=job.error_summary,
        stop_requested=job.stop_requested,
        started_at=job.started_at,
        finished_at=job.finished_at,
        created_at=job.created_at,
        attempts=[
            CrawlAttemptSchema(
                id=a.id,
                url=a.url,
                normalized_url=a.normalized_url,
                depth=a.depth,
                status=a.status,
                http_status=a.http_status,
                content_type=a.content_type,
                content_length=a.content_length,
                redirect_url=a.redirect_url,
                error_message=a.error_message,
                duration_ms=a.duration_ms,
                attempted_at=a.attempted_at,
            )
            for a in (attempts or [])
        ],
    )


@router.post("", response_model=CrawlJobResponseSchema, status_code=status.HTTP_201_CREATED)
async def create_crawl_job(
    payload: CrawlJobCreateSchema,
    request: Request,
    container: ContainerDep,
    crawl_service: CrawlServiceDep,
    _: AdminAuthDep,
) -> CrawlJobResponseSchema:
    """Validate seed URLs for SSRF safety and launch or execute a crawl job (admin only)."""
    if payload.run_immediately and payload.max_pages > 50:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "run_immediately is limited to max_pages <= 50; "
                "use background mode for larger crawls."
            ),
        )

    validated_allowed: list[str] = []
    validated_blocked: list[str] = []
    try:
        for d in payload.allowed_domains:
            norm_d = validate_domain_filter(d)
            if norm_d:
                validated_allowed.append(norm_d)
        for d in payload.blocked_domains:
            norm_d = validate_domain_filter(d)
            if norm_d:
                validated_blocked.append(norm_d)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    for idx, seed_url in enumerate(payload.seed_urls, start=1):
        try:
            await asyncio.to_thread(
                validate_url_target,
                seed_url,
                allow_loopback=container.settings.crawler_allow_loopback_in_tests,
                resolver=container.crawler_resolver,
            )
        except UnsafeTargetError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Seed URL #{idx} rejected by safety policy: {exc}",
            ) from exc

    with container.db.session() as session:
        job = CrawlJobRepository(session).create_job(
            seed_urls=payload.seed_urls,
            max_depth=payload.max_depth,
            max_pages=payload.max_pages,
            allowed_domains=validated_allowed,
            blocked_domains=validated_blocked,
        )
        job_id = job.id
        record_audit_event(
            session,
            action="crawl_start",
            target=f"crawl_job:{job_id}",
            actor_token=extract_actor_token(request.headers),
            detail=f"seeds={len(payload.seed_urls)},max_pages={payload.max_pages}",
        )

    if payload.run_immediately:
        async with container.crawl_semaphore:
            await crawl_service.execute_job(job_id)
    else:

        async def _run_bounded() -> None:
            async with container.crawl_semaphore:
                await crawl_service.execute_job(job_id)

        task = asyncio.create_task(_run_bounded())
        container.active_crawl_tasks.add(task)
        task.add_done_callback(container.active_crawl_tasks.discard)

    with container.db.session() as session:
        repo = CrawlJobRepository(session)
        refreshed = repo.get_job(job_id)
        if refreshed is None:
            raise HTTPException(status_code=404, detail="Crawl job disappeared.")
        attempts = repo.list_attempts(job_id) if payload.run_immediately else []
        return _serialize_job(refreshed, attempts)


@router.get("", response_model=list[CrawlJobResponseSchema])
def list_crawl_jobs(
    container: ContainerDep,
    _: AdminAuthDep,
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> list[CrawlJobResponseSchema]:
    """List crawl jobs ordered newest-first (admin only)."""
    with container.db.session() as session:
        jobs = CrawlJobRepository(session).list_jobs(limit=limit, offset=offset)
        return [_serialize_job(job) for job in jobs]


@router.get("/{job_id}", response_model=CrawlJobResponseSchema)
def get_crawl_job(
    job_id: int,
    container: ContainerDep,
    _: AdminAuthDep,
) -> CrawlJobResponseSchema:
    """Get crawl job status and URL attempt log (admin only)."""
    with container.db.session() as session:
        repo = CrawlJobRepository(session)
        job = repo.get_job(job_id)
        if job is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Crawl job {job_id} not found.",
            )
        attempts = repo.list_attempts(job_id)
        return _serialize_job(job, attempts)


@router.post("/{job_id}/stop", response_model=CrawlJobResponseSchema)
def stop_crawl_job(
    job_id: int,
    request: Request,
    container: ContainerDep,
    _: AdminAuthDep,
) -> CrawlJobResponseSchema:
    """Request graceful stop of a pending or running crawl job (admin only)."""
    with container.db.session() as session:
        repo = CrawlJobRepository(session)
        job = repo.request_stop(job_id)
        if job is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Crawl job {job_id} not found.",
            )
        record_audit_event(
            session,
            action="crawl_stop",
            target=f"crawl_job:{job_id}",
            actor_token=extract_actor_token(request.headers),
            detail=f"status={job.status}",
        )
        return _serialize_job(job)
