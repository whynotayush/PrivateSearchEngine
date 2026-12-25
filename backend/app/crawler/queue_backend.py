"""Pluggable durable crawl queue backends (atomic SQLite/PostgreSQL and reliable Redis)."""

from __future__ import annotations

import importlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol, cast

from sqlalchemy import CursorResult, func, select, update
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
    """Zero-dependency durable queue persisted in crawl_queue_items (SQLite & PostgreSQL).

    Uses ``SELECT ... FOR UPDATE SKIP LOCKED`` on PostgreSQL and an atomic conditional
    ``UPDATE ... WHERE id = :id AND status = 'queued'`` retry loop on SQLite so concurrent
    workers never claim the same row twice.
    """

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

    def _dialect_name(self) -> str:
        bind = self.session.get_bind()
        return str(bind.dialect.name).lower() if bind is not None else "sqlite"

    def claim_next(self, *, worker_id: str) -> QueuedCrawlTask | None:
        now = datetime.now(UTC)
        if self._dialect_name() == "postgresql":
            stmt = (
                select(CrawlQueueItem)
                .where(CrawlQueueItem.status == "queued")
                .order_by(CrawlQueueItem.id.asc())
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            row = self.session.scalar(stmt)
            if row is None:
                return None
            row.status = "claimed"
            row.worker_id = worker_id[:64]
            row.updated_at = now
            self.session.flush()
            return QueuedCrawlTask(
                task_id=str(row.id),
                url=row.url,
                normalized_url=row.normalized_url,
                depth=row.depth,
                crawl_job_id=row.crawl_job_id,
            )

        for _ in range(8):
            candidate_id = self.session.scalar(
                select(CrawlQueueItem.id)
                .where(CrawlQueueItem.status == "queued")
                .order_by(CrawlQueueItem.id.asc())
                .limit(1)
            )
            if candidate_id is None:
                return None
            res = cast(
                CursorResult[Any],
                self.session.execute(
                    update(CrawlQueueItem)
                    .where(
                        CrawlQueueItem.id == candidate_id,
                        CrawlQueueItem.status == "queued",
                    )
                    .values(status="claimed", worker_id=worker_id[:64], updated_at=now)
                ),
            )
            if res.rowcount == 1:
                row = self.session.get(CrawlQueueItem, candidate_id)
                if row is not None:
                    self.session.refresh(row)
                    return QueuedCrawlTask(
                        task_id=str(row.id),
                        url=row.url,
                        normalized_url=row.normalized_url,
                        depth=row.depth,
                        crawl_job_id=row.crawl_job_id,
                    )
        return None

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

    def requeue_stale(self, *, max_age_seconds: int = 300) -> int:
        """Return expired claimed rows back to queued status for crash recovery."""
        cutoff = datetime.now(UTC) - timedelta(seconds=max(1, max_age_seconds))
        res = cast(
            CursorResult[Any],
            self.session.execute(
                update(CrawlQueueItem)
                .where(
                    CrawlQueueItem.status == "claimed",
                    CrawlQueueItem.updated_at < cutoff,
                )
                .values(status="queued", worker_id=None, updated_at=datetime.now(UTC))
            ),
        )
        self.session.flush()
        return int(res.rowcount or 0)

    def pending_count(self) -> int:
        count = self.session.scalar(
            select(func.count(CrawlQueueItem.id)).where(CrawlQueueItem.status == "queued")
        )
        return int(count or 0)

    def claimed_count(self) -> int:
        count = self.session.scalar(
            select(func.count(CrawlQueueItem.id)).where(CrawlQueueItem.status == "claimed")
        )
        return int(count or 0)


class RedisListQueue:
    """Reliable at-least-once Redis FIFO queue using LMOVE + processing list + DLQ."""

    backend_name = "redis"

    def __init__(
        self,
        *,
        redis_url: str = "",
        queue_key: str = "pse:crawl:queue",
        client: Any | None = None,
    ) -> None:
        self.queue_key = queue_key
        self.processing_key = f"{queue_key}:processing"
        self.dlq_key = f"{queue_key}:dlq"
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
        self._inflight_payloads: dict[str, str] = {}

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
        if hasattr(self._client, "lmove"):
            raw = self._client.lmove(self.queue_key, self.processing_key, "LEFT", "RIGHT")
        else:
            raw = self._client.lpop(self.queue_key)
        if raw is None:
            return None
        decoded = raw if isinstance(raw, str) else raw.decode("utf-8")
        data = json.loads(decoded)
        task_id = str(data["task_id"])
        self._inflight_payloads[task_id] = decoded
        return QueuedCrawlTask(
            task_id=task_id,
            url=str(data["url"]),
            normalized_url=str(data["normalized_url"]),
            depth=int(data.get("depth", 0)),
            crawl_job_id=data.get("crawl_job_id"),
        )

    def _ack_from_processing(self, task_id: str) -> None:
        payload = self._inflight_payloads.pop(task_id, None)
        if not hasattr(self._client, "lrem"):
            return
        if payload is not None:
            self._client.lrem(self.processing_key, 1, payload)
            return
        if hasattr(self._client, "lrange"):
            for raw in self._client.lrange(self.processing_key, 0, -1):
                decoded = raw if isinstance(raw, str) else raw.decode("utf-8")
                try:
                    if str(json.loads(decoded).get("task_id")) == task_id:
                        self._client.lrem(self.processing_key, 1, decoded)
                        return
                except (TypeError, ValueError):
                    continue

    def mark_done(self, task_id: str) -> None:
        self._ack_from_processing(task_id)

    def mark_failed(self, task_id: str, error_message: str) -> None:
        self._ack_from_processing(task_id)
        self._client.rpush(
            self.dlq_key,
            json.dumps({"task_id": task_id, "error": error_message[:500]}),
        )

    def requeue_processing(self) -> int:
        """Move all in-flight processing items back to the main queue after a worker crash."""
        moved = 0
        if not hasattr(self._client, "lmove"):
            return 0
        while True:
            raw = self._client.lmove(self.processing_key, self.queue_key, "RIGHT", "LEFT")
            if raw is None:
                break
            moved += 1
        self._inflight_payloads.clear()
        return moved

    def pending_count(self) -> int:
        return int(self._client.llen(self.queue_key))

    def processing_count(self) -> int:
        return int(self._client.llen(self.processing_key))
