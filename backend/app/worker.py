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
from pathlib import Path

from sqlalchemy import select

from app.config import Settings, get_settings
from app.crawler.queue_backend import PersistentSQLQueue, QueuedCrawlTask, RedisListQueue
from app.database.models import CrawlJob, WorkerHeartbeat
from app.database.repositories import CrawlJobRepository, SettingsRepository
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


def _touch_heartbeat_file(heartbeat_file: str) -> None:
    if not heartbeat_file:
        return
    try:
        path = Path(heartbeat_file)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(datetime.now(UTC).isoformat(), encoding="utf-8")
    except OSError:
        return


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
    redis_q = build_queue_backend(container)
    if redis_q is not None:
        try:
            recovered += redis_q.requeue_processing(
                max_age_seconds=container.settings.worker_stale_seconds
            )
        finally:
            redis_q.close()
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
        try:
            return redis_q.enqueue(
                url=primary_url,
                normalized_url=primary_url,
                depth=0,
                crawl_job_id=job_id,
                max_attempts=container.settings.crawl_queue_max_attempts,
            )
        finally:
            redis_q.close()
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


def _prepare_job_for_worker(container: AppContainer, *, job_id: int, worker_id: str) -> bool:
    """Verify job is runnable and stamp worker lease in a short, non-async DB session."""
    with container.db.session() as session:
        app_settings = SettingsRepository(session).get_or_create(container.settings)
        container.refresh_embedding_settings(
            embeddings_enabled=app_settings.embeddings_enabled,
            embedding_model_name=app_settings.embedding_model_name,
        )
        job = CrawlJobRepository(session).get_job(job_id)
        if job is None or job.stop_requested or job.paused:
            return False
        job.worker_id = worker_id
        job.heartbeat_at = datetime.now(UTC)
        return True


def _refresh_job_and_worker_heartbeat(
    container: AppContainer,
    *,
    job_id: int,
    worker_id: str,
    task: QueuedCrawlTask,
    redis_q: RedisListQueue | None,
) -> None:
    now = datetime.now(UTC)
    with container.db.session() as session:
        job = CrawlJobRepository(session).get_job(job_id)
        if job is not None:
            job.heartbeat_at = now
        if redis_q is None:
            PersistentSQLQueue(session).heartbeat(task.task_id)
    _upsert_heartbeat(container, worker_id=worker_id, status="running", active_jobs=1)
    _touch_heartbeat_file(container.settings.worker_heartbeat_file)


async def run_worker_loop(
    container: AppContainer,
    *,
    stop_event: asyncio.Event | None = None,
    max_tasks: int | None = None,
    worker_id: str | None = None,
) -> int:
    """Drain queued CrawlJobs durably with heartbeats, pause awareness, scheduler, and recovery."""
    wid = worker_id or f"worker-{os.getpid()}-{uuid.uuid4().hex[:6]}"
    event = stop_event or asyncio.Event()
    redis_q = build_queue_backend(container)
    crawl_service = CrawlService(container)
    processed = 0
    last_scheduler_ts = 0.0
    hb_interval = max(10.0, min(60.0, container.settings.worker_stale_seconds / 4.0))

    try:
        await _run_thread_safe(recover_stale_jobs_and_queue, container)
        await _run_thread_safe(
            _upsert_heartbeat, container, worker_id=wid, status="idle", active_jobs=0
        )
        _touch_heartbeat_file(container.settings.worker_heartbeat_file)
        logger.info("Worker %s started (queue_backend=%s)", wid, container.settings.queue_backend)

        while not event.is_set():
            if container.settings.scheduler_enabled:
                now_mono = asyncio.get_running_loop().time()
                poll_secs = container.settings.scheduler_poll_interval_seconds
                if (now_mono - last_scheduler_ts) >= poll_secs:
                    last_scheduler_ts = now_mono
                    try:
                        from app.services.source_scheduler import run_scheduler_tick

                        await run_scheduler_tick(container, worker_id=wid)
                    except Exception as exc:
                        logger.warning("Scheduler tick error: %s", exc)

            task = await _run_thread_safe(
                _claim_job_task, container, worker_id=wid, redis_q=redis_q
            )
            assert task is None or isinstance(task, QueuedCrawlTask)
            if task is None:
                await _run_thread_safe(
                    _upsert_heartbeat, container, worker_id=wid, status="idle", active_jobs=0
                )
                _touch_heartbeat_file(container.settings.worker_heartbeat_file)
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

            should_run = await _run_thread_safe(
                _prepare_job_for_worker, container, job_id=job_id, worker_id=wid
            )
            if not should_run:
                await _run_thread_safe(_finish_job_task, container, task, redis_q=redis_q)
                continue

            await _run_thread_safe(
                _upsert_heartbeat, container, worker_id=wid, status="running", active_jobs=1
            )
            _touch_heartbeat_file(container.settings.worker_heartbeat_file)

            hb_stop = asyncio.Event()

            async def _hb_loop(
                _job_id: int,
                _task: QueuedCrawlTask,
                _hb_stop: asyncio.Event,
            ) -> None:
                while not _hb_stop.is_set():
                    try:
                        await asyncio.wait_for(_hb_stop.wait(), timeout=hb_interval)
                    except TimeoutError:
                        await _run_thread_safe(
                            _refresh_job_and_worker_heartbeat,
                            container,
                            job_id=_job_id,
                            worker_id=wid,
                            task=_task,
                            redis_q=redis_q,
                        )

            hb_task = asyncio.create_task(_hb_loop(job_id, task, hb_stop))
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
                hb_stop.set()
                hb_task.cancel()
                await asyncio.gather(hb_task, return_exceptions=True)
                processed += 1
                await _run_thread_safe(
                    _upsert_heartbeat, container, worker_id=wid, status="idle", active_jobs=0
                )
                _touch_heartbeat_file(container.settings.worker_heartbeat_file)

            if max_tasks is not None and processed >= max_tasks:
                break

        await _run_thread_safe(
            _upsert_heartbeat, container, worker_id=wid, status="stopped", active_jobs=0
        )
        _touch_heartbeat_file(container.settings.worker_heartbeat_file)
        logger.info("Worker %s stopped after %d task(s)", wid, processed)
        return processed
    finally:
        if redis_q is not None:
            redis_q.close()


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
