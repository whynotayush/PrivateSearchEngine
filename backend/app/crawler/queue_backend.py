"""Pluggable durable crawl queue backends (SQLAlchemy SQLite/PostgreSQL and optional Redis)."""

from __future__ import annotations

import importlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.models import CrawlQueueItem


@dataclass(frozen=True, slots=True)
class QueuedCrawlTask:
    """Single claimed crawl task from a durable queue backend."""

    task_id: str
    url: str
    normalized_url: str
    depth: int
    crawl_job_id: int | None = None


class CrawlQueueBackend(Protocol):
    """Abstract queue interface for single-node SQL or distributed Redis deployments."""

    backend_name: str

    def enqueue(
        self,
        *,
        url: str,
        normalized_url: str,
        depth: int = 0,
        crawl_job_id: int | None = None,
    ) -> str: ...

    def claim_next(self, *, worker_id: str) -> QueuedCrawlTask | None: ...

    def mark_done(self, task_id: str) -> None: ...

    def mark_failed(self, task_id: str, error_message: str) -> None: ...

    def pending_count(self) -> int: ...


class PersistentSQLQueue:
    """Zero-dependency durable queue persisted in crawl_queue_items (SQLite & PostgreSQL)."""

    backend_name = "sql"

    def __init__(self, session: Session) -> None:
        self.session = session

    def enqueue(
        self,
        *,
        url: str,
        normalized_url: str,
        depth: int = 0,
        crawl_job_id: int | None = None,
    ) -> str:
        now = datetime.now(UTC)
        item = CrawlQueueItem(
            crawl_job_id=crawl_job_id,
            url=url[:2048],
            normalized_url=normalized_url[:2048],
            depth=max(0, depth),
            status="queued",
            created_at=now,
            updated_at=now,
        )
        self.session.add(item)
        self.session.flush()
        return str(item.id)

    def claim_next(self, *, worker_id: str) -> QueuedCrawlTask | None:
        stmt = (
            select(CrawlQueueItem)
            .where(CrawlQueueItem.status == "queued")
            .order_by(CrawlQueueItem.id.asc())
            .limit(1)
        )
        row = self.session.scalar(stmt)
        if row is None:
            return None
        row.status = "claimed"
        row.worker_id = worker_id[:64]
        row.updated_at = datetime.now(UTC)
        self.session.flush()
        return QueuedCrawlTask(
            task_id=str(row.id),
            url=row.url,
            normalized_url=row.normalized_url,
            depth=row.depth,
            crawl_job_id=row.crawl_job_id,
        )

    def mark_done(self, task_id: str) -> None:
        row = self.session.get(CrawlQueueItem, int(task_id))
        if row is not None:
            row.status = "done"
            row.updated_at = datetime.now(UTC)
            self.session.flush()

    def mark_failed(self, task_id: str, error_message: str) -> None:
        row = self.session.get(CrawlQueueItem, int(task_id))
        if row is not None:
            row.status = "failed"
            row.error_message = error_message[:500]
            row.updated_at = datetime.now(UTC)
            self.session.flush()

    def pending_count(self) -> int:
        rows = self.session.scalars(
            select(CrawlQueueItem.id).where(CrawlQueueItem.status == "queued")
        )
        return len(list(rows))


class RedisListQueue:
    """Optional Redis FIFO queue backend (lazy-imports redis; accepts client injection)."""

    backend_name = "redis"

    def __init__(
        self,
        *,
        redis_url: str = "",
        queue_key: str = "pse:crawl:queue",
        client: Any | None = None,
    ) -> None:
        self.queue_key = queue_key
        if client is not None:
            self._client: Any = client
        else:
            if not redis_url:
                raise ValueError("PSE_REDIS_URL must be set when using RedisListQueue")
            try:
                redis_mod: Any = importlib.import_module("redis")
                self._client = redis_mod.Redis.from_url(redis_url, decode_responses=True)
            except ImportError as exc:
                raise RuntimeError(
                    "Optional dependency 'redis' is not installed; use SQL queue instead."
                ) from exc
        self._seq = 0

    def enqueue(
        self,
        *,
        url: str,
        normalized_url: str,
        depth: int = 0,
        crawl_job_id: int | None = None,
    ) -> str:
        self._seq += 1
        task_id = f"redis-{self._seq}"
        payload = json.dumps(
            {
                "task_id": task_id,
                "url": url,
                "normalized_url": normalized_url,
                "depth": depth,
                "crawl_job_id": crawl_job_id,
            }
        )
        self._client.rpush(self.queue_key, payload)
        return task_id

    def claim_next(self, *, worker_id: str) -> QueuedCrawlTask | None:  # noqa: ARG002
        raw = self._client.lpop(self.queue_key)
        if raw is None:
            return None
        data = json.loads(raw if isinstance(raw, str) else raw.decode("utf-8"))
        return QueuedCrawlTask(
            task_id=str(data["task_id"]),
            url=str(data["url"]),
            normalized_url=str(data["normalized_url"]),
            depth=int(data.get("depth", 0)),
            crawl_job_id=data.get("crawl_job_id"),
        )

    def mark_done(self, task_id: str) -> None:  # noqa: ARG002
        return None

    def mark_failed(self, task_id: str, error_message: str) -> None:
        self._client.rpush(
            f"{self.queue_key}:dlq",
            json.dumps({"task_id": task_id, "error": error_message[:500]}),
        )

    def pending_count(self) -> int:
        return int(self._client.llen(self.queue_key))
