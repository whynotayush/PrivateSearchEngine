"""Standalone durable crawl worker entrypoint (``python -m app.worker``)."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import signal
import socket
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.config import Settings, get_settings
from app.crawler.queue_backend import PersistentSQLQueue, QueuedCrawlTask, RedisListQueue
from app.database.models import CrawlJob, WorkerHeartbeat
from app.database.repositories import CrawlJobRepository
from app.logging_config import configure_logging
from app.services.container import AppContainer
from app.services.search_service import CrawlService

logger = logging.getLogger(__name__)


async def _run_thread_safe(fn: object, *args: object, **kwargs: object) -> object:
    """Run blocking DB work in a thread and await completion before propagating cancel."""
    assert callable(fn)
    task = asyncio.create_task(asyncio.to_thread(fn, *args, **kwargs))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        await task
        raise


def _upsert_heartbeat(
    container: AppContainer,
    *,
    worker_id: str,
    status: str,
    active_jobs: int,
) -> None:
    now = datetime.now(UTC)
    with container.db.session() as session:
        hb = session.get(WorkerHeartbeat, worker_id)
        if hb is None:
            hb = WorkerHeartbeat(
                worker_id=worker_id,
                hostname=socket.gethostname()[:255],
                queue_backend=container.settings.queue_backend,
                active_jobs=active_jobs,
                status=status,
                last_heartbeat_at=now,
            )
            session.add(hb)
        else:
            hb.active_jobs = active_jobs
            hb.status = status
            hb.last_heartbeat_at = now


def recover_stale_jobs_and_queue(container: AppContainer) -> int:
    """Requeue expired claimed items and reset orphaned running jobs for safe crash recovery."""
    stale_cutoff = datetime.now(UTC) - timedelta(seconds=container.settings.worker_stale_seconds)
    recovered = 0
    with container.db.session() as session:
        sql_q = PersistentSQLQueue(session)
        recovered += sql_q.requeue_stale(max_age_seconds=container.settings.worker_stale_seconds)
        orphaned_jobs = list(
            session.scalars(
                select(CrawlJob).where(
                    CrawlJob.status == "running",
                    CrawlJob.heartbeat_at.is_not(None),
                    CrawlJob.heartbeat_at < stale_cutoff,
                )
            )
        )
        for job in orphaned_jobs:
            if job.stop_requested:
                job.status = "cancelled"
                job.finished_at = datetime.now(UTC)
            elif job.paused:
                job.status = "paused"
            else:
                job.status = "queued"
                job.worker_id = None
                recovered += 1
    return recovered


def build_queue_backend(container: AppContainer) -> RedisListQueue | None:
    """Return RedisListQueue when configured for Redis, else None (SQL session queue used)."""
    if container.settings.queue_backend.lower() == "redis" and container.settings.redis_url.strip():
        return RedisListQueue(redis_url=container.settings.redis_url)
    return None


def enqueue_crawl_job_task(container: AppContainer, *, job_id: int, seed_urls: list[str]) -> str:
    """Persist crawl job dispatch into the configured durable queue backend."""
    redis_q = build_queue_backend(container)
    primary_url = seed_urls[0] if seed_urls else ""
    if redis_q is not None:
        return redis_q.enqueue(
            url=primary_url,
            normalized_url=primary_url,
            depth=0,
            crawl_job_id=job_id,
            max_attempts=container.settings.crawl_queue_max_attempts,
        )
    with container.db.session() as session:
        return PersistentSQLQueue(session).enqueue(
            url=primary_url,
            normalized_url=primary_url,
            depth=0,
            crawl_job_id=job_id,
            max_attempts=container.settings.crawl_queue_max_attempts,
        )


def _claim_job_task(
    container: AppContainer, *, worker_id: str, redis_q: RedisListQueue | None
) -> QueuedCrawlTask | None:
    if redis_q is not None:
        return redis_q.claim_next(worker_id=worker_id)
    with container.db.session() as session:
        return PersistentSQLQueue(session).claim_next(worker_id=worker_id)


def _finish_job_task(
    container: AppContainer,
    task: QueuedCrawlTask,
    *,
    redis_q: RedisListQueue | None,
    error: str | None = None,
    retryable: bool = False,
) -> None:
    if redis_q is not None:
        if error is None:
            redis_q.mark_done(task.task_id)
        else:
            redis_q.mark_failed(task.task_id, error, retryable=retryable)
        return
    with container.db.session() as session:
        sql_q = PersistentSQLQueue(session)
        if error is None:
            sql_q.mark_done(task.task_id)
        else:
            sql_q.mark_failed(task.task_id, error, retryable=retryable)


async def run_worker_loop(
    container: AppContainer,
    *,
    stop_event: asyncio.Event | None = None,
    max_tasks: int | None = None,
    worker_id: str | None = None,
) -> int:
    """Drain queued CrawlJobs durably with heartbeats, pause awareness, and crash recovery."""
    wid = worker_id or f"worker-{os.getpid()}-{uuid.uuid4().hex[:6]}"
    event = stop_event or asyncio.Event()
    redis_q = build_queue_backend(container)
    crawl_service = CrawlService(container)
    processed = 0

    await _run_thread_safe(recover_stale_jobs_and_queue, container)
    await _run_thread_safe(
        _upsert_heartbeat, container, worker_id=wid, status="idle", active_jobs=0
    )
    logger.info("Worker %s started (queue_backend=%s)", wid, container.settings.queue_backend)

    while not event.is_set():
        task = await _run_thread_safe(_claim_job_task, container, worker_id=wid, redis_q=redis_q)
        assert task is None or isinstance(task, QueuedCrawlTask)
        if task is None:
            await _run_thread_safe(
                _upsert_heartbeat, container, worker_id=wid, status="idle", active_jobs=0
            )
            if max_tasks is not None and processed >= max_tasks:
                break
            try:
                await asyncio.wait_for(
                    event.wait(), timeout=container.settings.worker_poll_interval_seconds
                )
            except TimeoutError:
                continue
            break

        job_id = task.crawl_job_id
        if job_id is None:
            await _run_thread_safe(_finish_job_task, container, task, redis_q=redis_q)
            continue

        with container.db.session() as session:
            job = CrawlJobRepository(session).get_job(job_id)
            if job is None or job.stop_requested or job.paused:
                await _run_thread_safe(_finish_job_task, container, task, redis_q=redis_q)
                continue
            job.worker_id = wid
            job.heartbeat_at = datetime.now(UTC)

        await _run_thread_safe(
            _upsert_heartbeat, container, worker_id=wid, status="running", active_jobs=1
        )
        try:
            await crawl_service.execute_job(job_id)
            await _run_thread_safe(_finish_job_task, container, task, redis_q=redis_q)
        except asyncio.CancelledError:
            await _run_thread_safe(
                _finish_job_task,
                container,
                task,
                redis_q=redis_q,
                error="Worker cancelled",
                retryable=True,
            )
            raise
        except Exception as exc:
            logger.exception("Worker %s failed CrawlJob %s: %s", wid, job_id, exc)
            await _run_thread_safe(
                _finish_job_task,
                container,
                task,
                redis_q=redis_q,
                error=str(exc),
                retryable=True,
            )
        finally:
            processed += 1
            await _run_thread_safe(
                _upsert_heartbeat, container, worker_id=wid, status="idle", active_jobs=0
            )

        if max_tasks is not None and processed >= max_tasks:
            break

    await _run_thread_safe(
        _upsert_heartbeat, container, worker_id=wid, status="stopped", active_jobs=0
    )
    logger.info("Worker %s stopped after %d task(s)", wid, processed)
    return processed


def main(settings: Settings | None = None) -> None:
    resolved = settings or get_settings()
    configure_logging(resolved.log_level)
    container = AppContainer(settings=resolved)
    stop_event = asyncio.Event()

    async def _runner() -> None:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            with contextlib.suppress(NotImplementedError):
                loop.add_signal_handler(sig, stop_event.set)
        try:
            await run_worker_loop(container, stop_event=stop_event)
        finally:
            container.db.dispose()

    asyncio.run(_runner())


if __name__ == "__main__":
    main()
