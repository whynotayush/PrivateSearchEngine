"""Pluggable durable crawl queue backends (atomic SQLite/PostgreSQL and reliable Redis)."""

from __future__ import annotations

import importlib
import json
import random
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol, cast

from sqlalchemy import CursorResult, func, or_, select, update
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
    domain_host: str = ""
    attempts: int = 1
    max_attempts: int = 3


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
        domain_host: str = "",
        max_attempts: int = 3,
    ) -> str: ...

    def claim_next(self, *, worker_id: str) -> QueuedCrawlTask | None: ...

    def mark_done(self, task_id: str) -> None: ...

    def mark_failed(self, task_id: str, error_message: str, *, retryable: bool = False) -> None: ...

    def pending_count(self) -> int: ...


def compute_backoff_seconds(attempt: int, *, base: float = 2.0, cap: float = 120.0) -> float:
    """Compute bounded exponential backoff with deterministic-safe jitter."""
    exp = min(cap, base * (2 ** max(0, attempt - 1)))
    jitter = random.uniform(0.0, min(1.0, exp * 0.25))  # noqa: S311
    return float(min(cap, exp + jitter))


class PersistentSQLQueue:
    """Zero-dependency durable queue persisted in crawl_queue_items (SQLite & PostgreSQL).

    Supports atomic multi-worker claims (``FOR UPDATE SKIP LOCKED`` on PostgreSQL, conditional
    ``UPDATE`` retry loop on SQLite), retry backoff, heartbeat leases, stale recovery, and DLQ
    (``status='dead_letter'``).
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
        domain_host: str = "",
        max_attempts: int = 3,
    ) -> str:
        now = datetime.now(UTC)
        item = CrawlQueueItem(
            crawl_job_id=crawl_job_id,
            url=url[:2048],
            normalized_url=normalized_url[:2048],
            domain_host=domain_host[:255],
            depth=max(0, depth),
            status="queued",
            attempts=0,
            max_attempts=max(1, max_attempts),
            available_at=now,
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
        eligible = or_(CrawlQueueItem.available_at.is_(None), CrawlQueueItem.available_at <= now)
        if self._dialect_name() == "postgresql":
            stmt = (
                select(CrawlQueueItem)
                .where(CrawlQueueItem.status == "queued", eligible)
                .order_by(CrawlQueueItem.id.asc())
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            row = self.session.scalar(stmt)
            if row is None:
                return None
            row.status = "claimed"
            row.worker_id = worker_id[:64]
            row.attempts = int(row.attempts or 0) + 1
            row.heartbeat_at = now
            row.updated_at = now
            self.session.flush()
            return QueuedCrawlTask(
                task_id=str(row.id),
                url=row.url,
                normalized_url=row.normalized_url,
                depth=row.depth,
                crawl_job_id=row.crawl_job_id,
                domain_host=row.domain_host or "",
                attempts=row.attempts,
                max_attempts=row.max_attempts,
            )

        for _ in range(8):
            candidate = self.session.execute(
                select(CrawlQueueItem.id, CrawlQueueItem.attempts)
                .where(CrawlQueueItem.status == "queued", eligible)
                .order_by(CrawlQueueItem.id.asc())
                .limit(1)
            ).first()
            if candidate is None:
                return None
            candidate_id, cur_attempts = int(candidate[0]), int(candidate[1] or 0)
            res = cast(
                CursorResult[Any],
                self.session.execute(
                    update(CrawlQueueItem)
                    .where(
                        CrawlQueueItem.id == candidate_id,
                        CrawlQueueItem.status == "queued",
                    )
                    .values(
                        status="claimed",
                        worker_id=worker_id[:64],
                        attempts=cur_attempts + 1,
                        heartbeat_at=now,
                        updated_at=now,
                    )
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
                        domain_host=row.domain_host or "",
                        attempts=row.attempts,
                        max_attempts=row.max_attempts,
                    )
        return None

    def heartbeat(self, task_id: str) -> None:
        now = datetime.now(UTC)
        row = self.session.get(CrawlQueueItem, int(task_id))
        if row is not None and row.status == "claimed":
            row.heartbeat_at = now
            row.updated_at = now
            self.session.flush()

    def mark_done(self, task_id: str) -> None:
        row = self.session.get(CrawlQueueItem, int(task_id))
        if row is not None:
            row.status = "done"
            row.updated_at = datetime.now(UTC)
            self.session.flush()

    def mark_failed(self, task_id: str, error_message: str, *, retryable: bool = False) -> None:
        row = self.session.get(CrawlQueueItem, int(task_id))
        if row is None:
            return
        now = datetime.now(UTC)
        row.error_message = error_message[:500]
        row.updated_at = now
        if retryable and int(row.attempts or 0) < int(row.max_attempts or 1):
            delay = compute_backoff_seconds(int(row.attempts or 1))
            row.status = "queued"
            row.worker_id = None
            row.heartbeat_at = None
            row.available_at = now + timedelta(seconds=delay)
        else:
            row.status = "dead_letter" if retryable else "failed"
        self.session.flush()

    def retry_dead_letters(self, *, crawl_job_id: int | None = None, limit: int = 100) -> int:
        now = datetime.now(UTC)
        id_stmt = (
            select(CrawlQueueItem.id)
            .where(CrawlQueueItem.status.in_(("failed", "dead_letter")))
            .order_by(CrawlQueueItem.id.asc())
            .limit(max(1, limit))
        )
        if crawl_job_id is not None:
            id_stmt = id_stmt.where(CrawlQueueItem.crawl_job_id == crawl_job_id)
        target_ids = list(self.session.scalars(id_stmt))
        if not target_ids:
            return 0
        res = cast(
            CursorResult[Any],
            self.session.execute(
                update(CrawlQueueItem)
                .where(CrawlQueueItem.id.in_(target_ids))
                .values(
                    status="queued",
                    attempts=0,
                    worker_id=None,
                    heartbeat_at=None,
                    available_at=now,
                    updated_at=now,
                )
                .execution_options(synchronize_session="fetch")
            ),
        )
        self.session.flush()
        return int(res.rowcount or 0)

    def requeue_stale(self, *, max_age_seconds: int = 300) -> int:
        """Return expired claimed rows back to queued status or DLQ poison-pill tasks."""
        now = datetime.now(UTC)
        cutoff = now - timedelta(seconds=max(1, max_age_seconds))
        stale_rows = list(
            self.session.scalars(
                select(CrawlQueueItem).where(
                    CrawlQueueItem.status == "claimed",
                    or_(
                        CrawlQueueItem.heartbeat_at < cutoff,
                        (CrawlQueueItem.heartbeat_at.is_(None))
                        & (CrawlQueueItem.updated_at < cutoff),
                    ),
                )
            )
        )
        recovered = 0
        for row in stale_rows:
            attempts = int(row.attempts or 0)
            max_attempts = max(1, int(row.max_attempts or 1))
            if attempts >= max_attempts:
                row.status = "dead_letter"
                row.worker_id = None
                row.heartbeat_at = None
                row.error_message = (row.error_message or "Worker lease expired (max attempts)")[
                    :500
                ]
                row.updated_at = now
            else:
                delay = compute_backoff_seconds(max(1, attempts))
                row.status = "queued"
                row.worker_id = None
                row.heartbeat_at = None
                row.available_at = now + timedelta(seconds=delay)
                row.updated_at = now
            recovered += 1
        if recovered:
            self.session.flush()
        return recovered

    def list_items(self, *, status: str | None = None, limit: int = 100) -> list[CrawlQueueItem]:
        stmt = select(CrawlQueueItem).order_by(CrawlQueueItem.id.desc()).limit(min(limit, 500))
        if status:
            stmt = stmt.where(CrawlQueueItem.status == status)
        return list(self.session.scalars(stmt))

    def pending_count(self) -> int:
        return int(
            self.session.scalar(
                select(func.count(CrawlQueueItem.id)).where(CrawlQueueItem.status == "queued")
            )
            or 0
        )

    def claimed_count(self) -> int:
        return int(
            self.session.scalar(
                select(func.count(CrawlQueueItem.id)).where(CrawlQueueItem.status == "claimed")
            )
            or 0
        )

    def dead_letter_count(self) -> int:
        return int(
            self.session.scalar(
                select(func.count(CrawlQueueItem.id)).where(
                    CrawlQueueItem.status.in_(("failed", "dead_letter"))
                )
            )
            or 0
        )


class RedisListQueue:
    """Reliable at-least-once Redis FIFO queue with UUID task IDs, per-worker ack, and full DLQ."""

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
        self.delayed_key = f"{queue_key}:delayed"
        self.dlq_key = f"{queue_key}:dlq"
        if client is not None:
            self._client: Any = client
        else:
            if not redis_url:
                raise ValueError("PSE_REDIS_URL must be set when using RedisListQueue")
            try:
                redis_mod: Any = importlib.import_module("redis")
                self._client = redis_mod.Redis.from_url(
                    redis_url,
                    decode_responses=True,
                    socket_timeout=3.0,
                    socket_connect_timeout=3.0,
                )
            except ImportError as exc:
                raise RuntimeError(
                    "Optional dependency 'redis' is not installed; use SQL queue instead."
                ) from exc
        self._inflight_payloads: dict[str, str] = {}
        self._inflight_data: dict[str, dict[str, Any]] = {}

    def enqueue(
        self,
        *,
        url: str,
        normalized_url: str,
        depth: int = 0,
        crawl_job_id: int | None = None,
        domain_host: str = "",
        max_attempts: int = 3,
    ) -> str:
        task_id = f"r-{uuid.uuid4().hex}"
        payload = json.dumps(
            {
                "task_id": task_id,
                "url": url,
                "normalized_url": normalized_url,
                "domain_host": domain_host,
                "depth": depth,
                "crawl_job_id": crawl_job_id,
                "attempts": 0,
                "max_attempts": max(1, max_attempts),
            }
        )
        self._client.rpush(self.queue_key, payload)
        return task_id

    def close(self) -> None:
        """Close underlying Redis connection pool if supported."""
        if hasattr(self._client, "close"):
            try:
                self._client.close()
            except Exception:
                return None

    def _promote_delayed(self) -> None:
        """Promote backoff-delayed tasks whose scheduled time has elapsed."""
        if not hasattr(self._client, "zrangebyscore") or not hasattr(self._client, "zrem"):
            return
        now_ts = datetime.now(UTC).timestamp()
        try:
            ready = self._client.zrangebyscore(self.delayed_key, "-inf", now_ts)
        except Exception:
            return
        for raw in ready or []:
            if self._client.zrem(self.delayed_key, raw):
                self._client.rpush(self.queue_key, raw)

    def claim_next(self, *, worker_id: str) -> QueuedCrawlTask | None:
        if not hasattr(self._client, "lmove"):
            raise RuntimeError("Redis client lacks LMOVE required for at-least-once delivery")
        self._promote_delayed()
        raw = self._client.lmove(self.queue_key, self.processing_key, "LEFT", "RIGHT")
        if raw is None:
            return None
        decoded = raw if isinstance(raw, str) else raw.decode("utf-8")
        data = json.loads(decoded)
        task_id = str(data["task_id"])
        data["attempts"] = int(data.get("attempts", 0)) + 1
        data["worker_id"] = worker_id[:64]
        data["claimed_at"] = datetime.now(UTC).isoformat()
        updated_payload = json.dumps(data)
        # Persist updated attempt count and lease timestamp in processing list
        if hasattr(self._client, "lrem"):
            self._client.lrem(self.processing_key, 1, decoded)
            self._client.rpush(self.processing_key, updated_payload)
        else:
            updated_payload = decoded
        self._inflight_payloads[task_id] = updated_payload
        self._inflight_data[task_id] = data
        return QueuedCrawlTask(
            task_id=task_id,
            url=str(data["url"]),
            normalized_url=str(data["normalized_url"]),
            depth=int(data.get("depth", 0)),
            crawl_job_id=data.get("crawl_job_id"),
            domain_host=str(data.get("domain_host", "")),
            attempts=int(data["attempts"]),
            max_attempts=int(data.get("max_attempts", 3)),
        )

    def _ack_from_processing(self, task_id: str) -> dict[str, Any] | None:
        payload = self._inflight_payloads.pop(task_id, None)
        meta = self._inflight_data.pop(task_id, None)
        if not hasattr(self._client, "lrem"):
            return meta
        if payload is not None:
            self._client.lrem(self.processing_key, 1, payload)
            return meta
        if hasattr(self._client, "lrange"):
            for raw in self._client.lrange(self.processing_key, 0, -1):
                decoded = raw if isinstance(raw, str) else raw.decode("utf-8")
                try:
                    parsed = json.loads(decoded)
                    if str(parsed.get("task_id")) == task_id:
                        self._client.lrem(self.processing_key, 1, decoded)
                        return parsed if isinstance(parsed, dict) else meta
                except (TypeError, ValueError):
                    continue
        return meta

    def mark_done(self, task_id: str) -> None:
        self._ack_from_processing(task_id)

    def mark_failed(self, task_id: str, error_message: str, *, retryable: bool = False) -> None:
        meta = self._ack_from_processing(task_id) or {"task_id": task_id}
        attempts = int(meta.get("attempts", 1))
        max_attempts = int(meta.get("max_attempts", 3))
        if retryable and attempts < max_attempts and "url" in meta:
            meta["last_error"] = error_message[:500]
            meta.pop("claimed_at", None)
            meta.pop("worker_id", None)
            payload = json.dumps(meta)
            if hasattr(self._client, "zadd"):
                delay = compute_backoff_seconds(attempts)
                self._client.zadd(
                    self.delayed_key, {payload: datetime.now(UTC).timestamp() + delay}
                )
            else:
                self._client.rpush(self.queue_key, payload)
            return
        meta["error"] = error_message[:500]
        self._client.rpush(self.dlq_key, json.dumps(meta))

    def retry_dead_letters(self, *, limit: int = 100) -> int:
        moved = 0
        if not hasattr(self._client, "lmove"):
            return 0
        while moved < max(1, limit):
            raw = self._client.lpop(self.dlq_key) if hasattr(self._client, "lpop") else None
            if raw is None:
                if hasattr(self._client, "lpop"):
                    break
                raw = self._client.lmove(self.dlq_key, self.queue_key, "LEFT", "RIGHT")
                if raw is None:
                    break
                moved += 1
                continue
            decoded = raw if isinstance(raw, str) else raw.decode("utf-8")
            try:
                meta = json.loads(decoded)
                if isinstance(meta, dict):
                    meta["attempts"] = 0
                    meta.pop("claimed_at", None)
                    meta.pop("worker_id", None)
                    decoded = json.dumps(meta)
            except (TypeError, ValueError):
                pass
            self._client.rpush(self.queue_key, decoded)
            moved += 1
        return moved

    def requeue_processing(self, *, max_age_seconds: int | None = None) -> int:
        """Move expired (or all when max_age_seconds is None) processing items back to queue."""
        moved = 0
        if not hasattr(self._client, "lmove"):
            return 0
        if max_age_seconds is not None and hasattr(self._client, "lrange"):
            now = datetime.now(UTC)
            cutoff = now - timedelta(seconds=max(1, max_age_seconds))
            for raw in list(self._client.lrange(self.processing_key, 0, -1)):
                decoded = raw if isinstance(raw, str) else raw.decode("utf-8")
                try:
                    data = json.loads(decoded)
                except (TypeError, ValueError):
                    continue
                claimed_raw = data.get("claimed_at")
                if claimed_raw:
                    try:
                        claimed_dt = datetime.fromisoformat(str(claimed_raw))
                        if claimed_dt.tzinfo is None:
                            claimed_dt = claimed_dt.replace(tzinfo=UTC)
                        if claimed_dt >= cutoff:
                            continue
                    except ValueError:
                        pass
                attempts = int(data.get("attempts", 0))
                max_attempts = max(1, int(data.get("max_attempts", 3)))
                if hasattr(self._client, "lrem"):
                    self._client.lrem(self.processing_key, 1, decoded)
                task_id = str(data.get("task_id", ""))
                self._inflight_payloads.pop(task_id, None)
                self._inflight_data.pop(task_id, None)
                if attempts >= max_attempts:
                    data["error"] = "Worker lease expired (max attempts)"
                    self._client.rpush(self.dlq_key, json.dumps(data))
                else:
                    data.pop("claimed_at", None)
                    data.pop("worker_id", None)
                    self._client.rpush(self.queue_key, json.dumps(data))
                moved += 1
            return moved
        while True:
            raw = self._client.lmove(self.processing_key, self.queue_key, "RIGHT", "LEFT")
            if raw is None:
                break
            moved += 1
        self._inflight_payloads.clear()
        self._inflight_data.clear()
        return moved

    def pending_count(self) -> int:
        delayed = 0
        if hasattr(self._client, "zcard"):
            try:
                delayed = int(self._client.zcard(self.delayed_key))
            except Exception:
                delayed = 0
        return int(self._client.llen(self.queue_key)) + delayed

    def processing_count(self) -> int:
        return int(self._client.llen(self.processing_key))

    def dead_letter_count(self) -> int:
        return int(self._client.llen(self.dlq_key))
