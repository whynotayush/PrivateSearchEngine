"""Protected crawl job submission, pause/resume, queue, worker, and cancellation endpoints."""

from __future__ import annotations

import asyncio
import json
import logging

from fastapi import APIRouter, HTTPException, Query, Request, status
from sqlalchemy import func, select

from app.api.dependencies import AdminAuthDep, ContainerDep, CrawlAuthDep, CrawlServiceDep
from app.crawler.queue_backend import PersistentSQLQueue
from app.database.models import Collection, CrawlAttempt, CrawlJob, CrawlQueueItem, WorkerHeartbeat
from app.database.repositories import CrawlJobRepository
from app.schemas.api import (
    CrawlAttemptSchema,
    CrawlJobCreateSchema,
    CrawlJobResponseSchema,
    QueueItemSchema,
    QueueSnapshotSchema,
    WorkerHeartbeatSchema,
)
from app.security.auth import AuthPrincipal
from app.security.network_safety import UnsafeTargetError, validate_url_target
from app.security.validation import validate_domain_filter
from app.services.audit import extract_actor_token, record_audit_event
from app.services.source_scheduler import build_scheduler_snapshot, run_scheduler_tick
from app.worker import build_queue_backend, enqueue_crawl_job_task

router = APIRouter(prefix="/crawl/jobs", tags=["crawler"])
ops_router = APIRouter(prefix="/crawl", tags=["crawler"])
logger = logging.getLogger(__name__)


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
        paused=bool(job.paused),
        worker_id=job.worker_id,
        heartbeat_at=job.heartbeat_at,
        collection_id=job.collection_id,
        source_id=job.source_id,
        owner_id=job.owner_id,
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
    principal: CrawlAuthDep,
) -> CrawlJobResponseSchema:
    """Validate seed URLs for SSRF safety and enqueue/run a durable crawl job."""
    if payload.run_immediately and payload.max_pages > 50:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "run_immediately is limited to max_pages <= 50; "
                "use queued background mode for larger crawls."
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

    initial_status = "pending" if payload.run_immediately else "queued"
    with container.db.session() as session:
        if payload.collection_id is not None:
            col = session.get(Collection, payload.collection_id)
            if col is None:
                raise HTTPException(status_code=404, detail="Collection not found.")
            if (
                container.settings.deployment_mode == "multi_user"
                and "admin" not in principal.scopes
                and col.owner_id != principal.owner_id
            ):
                raise HTTPException(status_code=403, detail="Access denied to collection.")
        job = CrawlJobRepository(session).create_job(
            seed_urls=payload.seed_urls,
            max_depth=payload.max_depth,
            max_pages=payload.max_pages,
            allowed_domains=validated_allowed,
            blocked_domains=validated_blocked,
            collection_id=payload.collection_id,
            owner_id=principal.owner_id,
            status=initial_status,
        )
        job_id = job.id
        record_audit_event(
            session,
            action="crawl_start",
            target=f"crawl_job:{job_id}",
            actor_token=extract_actor_token(request.headers),
            detail=(
                f"seeds={len(payload.seed_urls)},max_pages={payload.max_pages},"
                f"mode={'sync' if payload.run_immediately else 'queued'}"
            ),
        )

    if payload.run_immediately:
        async with container.crawl_semaphore:
            await crawl_service.execute_job(job_id)
    else:
        await asyncio.to_thread(
            enqueue_crawl_job_task,
            container,
            job_id=job_id,
            seed_urls=payload.seed_urls,
        )

    with container.db.session() as session:
        repo = CrawlJobRepository(session)
        refreshed = repo.get_job(job_id)
        if refreshed is None:
            raise HTTPException(status_code=404, detail="Crawl job disappeared.")
        attempts = repo.list_attempts(job_id) if payload.run_immediately else []
        return _serialize_job(refreshed, attempts)


def _ensure_job_access(job: CrawlJob, principal: AuthPrincipal, deployment_mode: str) -> None:
    if (
        deployment_mode == "multi_user"
        and "admin" not in principal.scopes
        and job.owner_id is not None
        and job.owner_id != principal.owner_id
    ):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"Crawl job {job.id} not found."
        )


@router.get("", response_model=list[CrawlJobResponseSchema])
def list_crawl_jobs(
    container: ContainerDep,
    principal: CrawlAuthDep,
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> list[CrawlJobResponseSchema]:
    """List crawl jobs ordered newest-first."""
    owner_filter = (
        principal.owner_id
        if (container.settings.deployment_mode == "multi_user" and "admin" not in principal.scopes)
        else None
    )
    with container.db.session() as session:
        jobs = CrawlJobRepository(session).list_jobs(
            limit=limit, offset=offset, owner_id=owner_filter
        )
        return [_serialize_job(job) for job in jobs]


@router.get("/{job_id}", response_model=CrawlJobResponseSchema)
def get_crawl_job(
    job_id: int,
    container: ContainerDep,
    principal: CrawlAuthDep,
) -> CrawlJobResponseSchema:
    """Get crawl job status and URL attempt log."""
    with container.db.session() as session:
        repo = CrawlJobRepository(session)
        job = repo.get_job(job_id)
        if job is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Crawl job {job_id} not found.",
            )
        _ensure_job_access(job, principal, container.settings.deployment_mode)
        attempts = repo.list_attempts(job_id)
        return _serialize_job(job, attempts)


@router.post("/{job_id}/pause", response_model=CrawlJobResponseSchema)
def pause_crawl_job(
    job_id: int,
    request: Request,
    container: ContainerDep,
    principal: CrawlAuthDep,
) -> CrawlJobResponseSchema:
    """Pause a queued or running crawl job cleanly."""
    with container.db.session() as session:
        repo = CrawlJobRepository(session)
        existing = repo.get_job(job_id)
        if existing is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Crawl job {job_id} not found.",
            )
        _ensure_job_access(existing, principal, container.settings.deployment_mode)
        job = repo.pause_job(job_id)
        assert job is not None
        record_audit_event(
            session,
            action="crawl_pause",
            target=f"crawl_job:{job_id}",
            actor_token=extract_actor_token(request.headers),
            detail=f"status={job.status}",
        )
        return _serialize_job(job)


@router.post("/{job_id}/resume", response_model=CrawlJobResponseSchema)
async def resume_crawl_job(
    job_id: int,
    request: Request,
    container: ContainerDep,
    principal: CrawlAuthDep,
) -> CrawlJobResponseSchema:
    """Resume a paused crawl job and re-enqueue it for worker execution."""
    seed_urls: list[str] = []
    should_enqueue = False
    with container.db.session() as session:
        repo = CrawlJobRepository(session)
        existing = repo.get_job(job_id)
        if existing is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Crawl job {job_id} not found.",
            )
        _ensure_job_access(existing, principal, container.settings.deployment_mode)
        was_paused = existing.status == "paused"
        job = repo.resume_job(job_id)
        assert job is not None
        if was_paused:
            has_pending = (
                container.settings.queue_backend != "redis"
                and session.scalar(
                    select(CrawlQueueItem.id)
                    .where(
                        CrawlQueueItem.crawl_job_id == job_id,
                        CrawlQueueItem.status == "queued",
                    )
                    .limit(1)
                )
                is not None
            )
            if not has_pending:
                seed_urls = json.loads(job.seed_urls_json)
                should_enqueue = True
        record_audit_event(
            session,
            action="crawl_resume",
            target=f"crawl_job:{job_id}",
            actor_token=extract_actor_token(request.headers),
            detail=f"status={job.status}",
        )
        serialized = _serialize_job(job)
    if should_enqueue:
        await asyncio.to_thread(
            enqueue_crawl_job_task,
            container,
            job_id=job_id,
            seed_urls=seed_urls,
        )
    return serialized


@router.post("/{job_id}/stop", response_model=CrawlJobResponseSchema)
def stop_crawl_job(
    job_id: int,
    request: Request,
    container: ContainerDep,
    principal: CrawlAuthDep,
) -> CrawlJobResponseSchema:
    """Request graceful stop/cancellation of a pending, queued, paused, or running crawl job."""
    with container.db.session() as session:
        repo = CrawlJobRepository(session)
        existing = repo.get_job(job_id)
        if existing is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Crawl job {job_id} not found.",
            )
        _ensure_job_access(existing, principal, container.settings.deployment_mode)
        job = repo.request_stop(job_id)
        assert job is not None
        record_audit_event(
            session,
            action="crawl_stop",
            target=f"crawl_job:{job_id}",
            actor_token=extract_actor_token(request.headers),
            detail=f"status={job.status}",
        )
        return _serialize_job(job)


@ops_router.get("/queue", response_model=QueueSnapshotSchema)
def inspect_crawl_queue(
    container: ContainerDep,
    _: CrawlAuthDep,
    status_filter: str | None = Query(default=None, alias="status", max_length=32),
    limit: int = Query(default=50, ge=1, le=200),
) -> QueueSnapshotSchema:
    """Inspect durable crawl queue depths and recent items."""
    backend = container.settings.queue_backend
    redis_q = build_queue_backend(container)
    with container.db.session() as session:
        counts: dict[str, int] = {}
        for st, cnt in session.execute(
            select(CrawlQueueItem.status, func.count()).group_by(CrawlQueueItem.status)
        ).all():
            counts[str(st)] = int(cnt)
        stmt = select(CrawlQueueItem).order_by(CrawlQueueItem.id.desc()).limit(limit)
        if status_filter:
            stmt = stmt.where(CrawlQueueItem.status == status_filter.strip().lower())
        rows = list(session.scalars(stmt))

    pending = counts.get("queued", 0)
    dead_letter = counts.get("dead_letter", 0)
    if redis_q is not None:
        try:
            pending = redis_q.pending_count()
            dead_letter = redis_q.dead_letter_count()
        except Exception as exc:
            logger.warning("Redis queue depth check failed: %s", type(exc).__name__)
        finally:
            redis_q.close()

    return QueueSnapshotSchema(
        backend=backend,
        pending=pending,
        claimed=counts.get("claimed", 0),
        done=counts.get("done", 0),
        dead_letter=dead_letter,
        items=[
            QueueItemSchema(
                id=r.id,
                crawl_job_id=r.crawl_job_id,
                url=r.url,
                domain_host=r.domain_host,
                status=r.status,
                attempts=r.attempts,
                max_attempts=r.max_attempts,
                worker_id=r.worker_id,
                last_error=r.error_message,
                available_at=r.available_at,
                claimed_at=r.updated_at if r.status == "claimed" else None,
                heartbeat_at=r.heartbeat_at,
                finished_at=r.updated_at if r.status in {"done", "dead_letter"} else None,
                created_at=r.created_at,
            )
            for r in rows
        ],
    )


@ops_router.post("/queue/retry-dlq")
def retry_dead_letter_queue(
    request: Request,
    container: ContainerDep,
    _: CrawlAuthDep,
    limit: int = Query(default=50, ge=1, le=500),
) -> dict[str, int]:
    """Requeue dead-lettered crawl items for retry."""
    redis_q = build_queue_backend(container)
    if redis_q is not None:
        try:
            retried = redis_q.retry_dead_letters(limit=limit)
        finally:
            redis_q.close()
    else:
        with container.db.session() as session:
            retried = PersistentSQLQueue(session).retry_dead_letters(limit=limit)
    with container.db.session() as session:
        record_audit_event(
            session,
            action="queue_retry_dlq",
            target="crawl_queue",
            actor_token=extract_actor_token(request.headers),
            detail=f"retried={retried}",
        )
    return {"retried": retried}


@ops_router.get("/workers", response_model=list[WorkerHeartbeatSchema])
def list_workers(
    container: ContainerDep,
    _: CrawlAuthDep,
) -> list[WorkerHeartbeatSchema]:
    """Return recorded crawl worker heartbeats ordered newest-first."""
    with container.db.session() as session:
        rows = list(
            session.scalars(
                select(WorkerHeartbeat).order_by(WorkerHeartbeat.last_heartbeat_at.desc()).limit(50)
            )
        )
    return [
        WorkerHeartbeatSchema(
            worker_id=r.worker_id,
            hostname=r.hostname,
            queue_backend=r.queue_backend,
            active_jobs=r.active_jobs,
            status=r.status,
            last_heartbeat_at=r.last_heartbeat_at,
        )
        for r in rows
    ]


@ops_router.get("/scheduler")
def get_scheduler_status(container: ContainerDep, _: CrawlAuthDep) -> dict[str, object]:
    """Return autonomous recurring ContentSource scheduler status."""
    return build_scheduler_snapshot(container)


@ops_router.post("/scheduler/run")
async def trigger_scheduler_tick(
    request: Request,
    container: ContainerDep,
    _: AdminAuthDep,
) -> dict[str, int]:
    """Manually execute one lease-safe source-sync scheduler tick (admin only)."""
    dispatched = await run_scheduler_tick(container, worker_id="admin-manual-trigger")
    with container.db.session() as session:
        record_audit_event(
            session,
            action="scheduler_run",
            target="content_sources",
            actor_token=extract_actor_token(request.headers),
            detail=f"dispatched={dispatched}",
        )
    return {"dispatched": dispatched}
