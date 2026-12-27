"""Autonomous recurring ContentSource sync scheduler with lease locking and backoff."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from sqlalchemy import CursorResult, or_, select, update

from app.crawler.feed_parser import parse_feed_xml
from app.crawler.fetcher import SafeHttpFetcher
from app.crawler.policies import CrawlPolicy
from app.crawler.queue_backend import compute_backoff_seconds
from app.crawler.sitemap import parse_sitemap_xml
from app.database.models import ContentSource
from app.database.repositories import CrawlJobRepository
from app.ingestion.local_sync import ingest_local_dir_sync
from app.security.network_safety import validate_url_syntax, validate_url_target
from app.services.container import AppContainer

logger = logging.getLogger(__name__)

_LEASE_SECONDS = 300
_LAST_TICK_AT: datetime | None = None
_NEXT_TICK_AT: datetime | None = None


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


def claim_due_source(
    container: AppContainer, *, worker_id: str, now: datetime | None = None
) -> ContentSource | None:
    """Atomically claim one enabled ContentSource due for scheduled sync (PG & SQLite safe)."""
    ts = now or datetime.now(UTC)
    lease_end = ts + timedelta(seconds=_LEASE_SECONDS)
    due_cond = or_(ContentSource.next_run_at.is_(None), ContentSource.next_run_at <= ts)
    backoff_ok = or_(ContentSource.backoff_until.is_(None), ContentSource.backoff_until <= ts)
    lease_ok = or_(ContentSource.lease_expires_at.is_(None), ContentSource.lease_expires_at < ts)

    with container.db.session() as session:
        bind = session.get_bind()
        dialect = str(bind.dialect.name).lower() if bind is not None else "sqlite"
        if dialect == "postgresql":
            stmt = (
                select(ContentSource)
                .where(
                    ContentSource.enabled.is_(True),
                    ContentSource.schedule_minutes > 0,
                    due_cond,
                    backoff_ok,
                    lease_ok,
                )
                .order_by(ContentSource.next_run_at.asc().nullsfirst(), ContentSource.id.asc())
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            row = session.scalar(stmt)
            if row is None:
                return None
            row.lease_owner = worker_id[:64]
            row.lease_expires_at = lease_end
            row.status = "syncing"
            session.flush()
            session.expunge(row)
            return row

        for _ in range(5):
            cand_id = session.scalar(
                select(ContentSource.id)
                .where(
                    ContentSource.enabled.is_(True),
                    ContentSource.schedule_minutes > 0,
                    due_cond,
                    backoff_ok,
                    lease_ok,
                )
                .order_by(ContentSource.next_run_at.asc(), ContentSource.id.asc())
                .limit(1)
            )
            if cand_id is None:
                return None
            res = cast(
                CursorResult[Any],
                session.execute(
                    update(ContentSource)
                    .where(ContentSource.id == cand_id, lease_ok)
                    .values(
                        lease_owner=worker_id[:64],
                        lease_expires_at=lease_end,
                        status="syncing",
                    )
                ),
            )
            if res.rowcount == 1:
                row = session.get(ContentSource, int(cand_id))
                if row is not None:
                    session.expunge(row)
                    return row
    return None


async def dispatch_source_sync(
    container: AppContainer,
    source: ContentSource,
    *,
    max_pages: int = 25,
) -> tuple[str, int | None, str | None]:
    """Dispatch sync for one ContentSource across local_dir, rss, atom, sitemap, web, or url.

    Returns ``(status, crawl_job_id, error_message)``.
    """
    if source.source_type == "local_dir":
        ingested, _skipped, failed, errors = await asyncio.to_thread(
            ingest_local_dir_sync,
            container,
            directory_path=source.locator,
            recursive=True,
            max_files=100,
            collection_id=source.collection_id,
            source_id=source.id,
            owner_id=source.owner_id,
        )
        status = "idle" if failed == 0 else "completed_with_errors"
        err = errors[0][:500] if errors else None
        logger.info(
            "Scheduled local_dir sync source=%d ingested=%d failed=%d",
            source.id,
            ingested,
            failed,
        )
        return status, None, err

    # Re-validate SSRF safety at sync time!
    try:
        validate_url_syntax(source.locator)
        await asyncio.to_thread(
            validate_url_target,
            source.locator,
            allow_loopback=container.settings.crawler_allow_loopback_in_tests,
            resolver=container.crawler_resolver,
        )
    except Exception as exc:
        return "error", None, f"SSRF/URL check rejected source locator: {exc}"[:500]

    seed_urls = [source.locator]
    max_depth = 0 if source.source_type == "url" else 1
    if source.source_type in {"rss", "atom", "sitemap"}:
        policy = CrawlPolicy(
            max_depth=0,
            max_pages=max_pages,
            respect_robots=container.settings.crawler_respect_robots,
            allow_loopback_in_tests=container.settings.crawler_allow_loopback_in_tests,
            timeout_seconds=container.settings.crawler_timeout_seconds,
            max_response_bytes=container.settings.crawler_max_response_bytes,
            max_redirects=container.settings.crawler_max_redirects,
        )
        async with SafeHttpFetcher(
            user_agent=container.settings.crawler_user_agent,
            policy=policy,
            resolver=container.crawler_resolver,
            transport=container.crawler_transport,
        ) as fetcher:
            if source.source_type in {"rss", "atom"}:
                xml_text = await fetcher.fetch_feed_xml(source.locator)
                if not xml_text:
                    return "error", None, "Feed fetch returned empty or unsupported XML."
                parsed_feed = parse_feed_xml(xml_text, max_urls=max_pages, base_url=source.locator)
                seed_urls = list(parsed_feed.entry_urls)[:max_pages]
            else:
                xml_text = await fetcher.fetch_sitemap_xml(source.locator)
                if not xml_text:
                    return "error", None, "Sitemap fetch returned empty or unsupported XML."
                parsed_sm = parse_sitemap_xml(xml_text, max_urls=max_pages, base_url=source.locator)
                seed_urls = list(parsed_sm.page_urls)[:max_pages]
        if not seed_urls:
            return "idle", None, None
        max_depth = 0

    try:
        allowed_domains = json.loads(source.allowed_domains_json or "[]")
        if not isinstance(allowed_domains, list):
            allowed_domains = []
    except (TypeError, json.JSONDecodeError):
        allowed_domains = []

    with container.db.session() as session:
        job = CrawlJobRepository(session).create_job(
            seed_urls=seed_urls,
            max_depth=max_depth,
            max_pages=max_pages,
            allowed_domains=[str(d) for d in allowed_domains if isinstance(d, str)],
            blocked_domains=[],
            collection_id=source.collection_id,
            source_id=source.id,
            owner_id=source.owner_id,
            status="queued",
        )
        job_id = job.id

    from app.worker import enqueue_crawl_job_task

    enqueue_crawl_job_task(container, job_id=job_id, seed_urls=seed_urls)
    return "queued", job_id, None


def finalize_source_schedule(
    container: AppContainer,
    *,
    source_id: int,
    status: str,
    job_id: int | None,
    error: str | None,
) -> None:
    """Release lease, set next_run_at, and apply exponential backoff on failures."""
    now = datetime.now(UTC)
    with container.db.session() as session:
        src = session.get(ContentSource, source_id)
        if src is None:
            return
        src.lease_owner = None
        src.lease_expires_at = None
        src.status = status
        src.last_error = error[:500] if error else None
        if job_id is not None:
            src.last_job_id = job_id
        if status == "error":
            src.consecutive_failures = int(src.consecutive_failures or 0) + 1
            delay = compute_backoff_seconds(src.consecutive_failures, base=60.0, cap=3600.0)
            src.backoff_until = now + timedelta(seconds=delay)
            src.next_run_at = src.backoff_until
        else:
            src.consecutive_failures = 0
            src.backoff_until = None
            if status != "queued":
                src.last_synced_at = now
            if src.schedule_minutes > 0:
                src.next_run_at = now + timedelta(minutes=int(src.schedule_minutes))
            else:
                src.next_run_at = None


async def run_scheduler_tick(
    container: AppContainer, *, worker_id: str, max_sources: int = 5
) -> int:
    """Claim and dispatch up to ``max_sources`` due ContentSource entries."""
    global _LAST_TICK_AT, _NEXT_TICK_AT
    dispatched = 0
    for _ in range(max_sources):
        source = await asyncio.to_thread(claim_due_source, container, worker_id=worker_id)
        if source is None:
            break
        try:
            status, job_id, err = await dispatch_source_sync(container, source)
        except Exception as exc:
            status, job_id, err = "error", None, str(exc)[:500]
        await asyncio.to_thread(
            finalize_source_schedule,
            container,
            source_id=source.id,
            status=status,
            job_id=job_id,
            error=err,
        )
        dispatched += 1
    now = datetime.now(UTC)
    _LAST_TICK_AT = now
    _NEXT_TICK_AT = now + timedelta(
        seconds=float(container.settings.scheduler_poll_interval_seconds)
    )
    return dispatched


def build_scheduler_snapshot(container: AppContainer) -> dict[str, Any]:
    """Return operational scheduler status for GET /api/v1/crawl/scheduler."""
    now = datetime.now(UTC)
    with container.db.session() as session:
        rows = list(
            session.scalars(
                select(ContentSource)
                .where(ContentSource.schedule_minutes > 0)
                .order_by(ContentSource.id.asc())
                .limit(200)
            )
        )
    sources_out: list[dict[str, Any]] = []
    due_count = 0
    for row in rows:
        next_dt = _as_utc(row.next_run_at)
        backoff_dt = _as_utc(row.backoff_until)
        is_due = bool(
            row.enabled
            and (next_dt is None or next_dt <= now)
            and (backoff_dt is None or backoff_dt <= now)
        )
        if is_due:
            due_count += 1
        sources_out.append(
            {
                "source_id": row.id,
                "name": row.name,
                "source_type": row.source_type,
                "enabled": bool(row.enabled),
                "schedule_minutes": int(row.schedule_minutes),
                "last_synced_at": row.last_synced_at,
                "next_run_at": row.next_run_at,
                "last_status": row.status,
                "last_error": row.last_error,
                "due": is_due,
            }
        )
    return {
        "enabled": bool(container.settings.scheduler_enabled),
        "running": bool(container.worker_task is not None and not container.worker_task.done()),
        "poll_interval_seconds": float(container.settings.scheduler_poll_interval_seconds),
        "last_tick_at": _LAST_TICK_AT,
        "next_tick_at": _NEXT_TICK_AT,
        "due_count": due_count,
        "sources": sources_out,
    }
