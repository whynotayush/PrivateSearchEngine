"""Domain-aware bounded crawl frontier with URL deduplication and politeness scheduling."""

from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass

from app.crawler.url_normalizer import extract_host


@dataclass(frozen=True, slots=True)
class FrontierItem:
    """Single URL queued for crawling."""

    url: str
    normalized_url: str
    host: str
    depth: int


class UrlFrontier:
    """Breadth-first, domain-politeness-aware URL frontier."""

    def __init__(self, *, max_depth: int = 1, max_per_domain_concurrency: int = 1) -> None:
        self.max_depth = max_depth
        self.max_per_domain_concurrency = max_per_domain_concurrency
        self._queue: deque[FrontierItem] = deque()
        self._seen: set[str] = set()
        self._next_eligible: dict[str, float] = {}
        self._active_per_domain: dict[str, int] = {}

    def __len__(self) -> int:
        return len(self._queue)

    @property
    def seen_count(self) -> int:
        return len(self._seen)

    def is_seen(self, normalized_url: str) -> bool:
        """Return True when normalized URL has already been seen or fetched."""
        return normalized_url in self._seen

    def mark_seen(self, normalized_url: str) -> None:
        self._seen.add(normalized_url)

    def enqueue(self, url: str, normalized_url: str, depth: int) -> bool:
        """Add URL to frontier if unseen and within depth bounds."""
        if depth > self.max_depth:
            return False
        if normalized_url in self._seen:
            return False
        host = extract_host(normalized_url)
        self._seen.add(normalized_url)
        self._queue.append(
            FrontierItem(url=url, normalized_url=normalized_url, host=host, depth=depth)
        )
        return True

    def pop_ready(self, now: float | None = None) -> tuple[FrontierItem | None, float]:
        """Return next eligible item or (None, wait_seconds) when queued hosts are cooling down."""
        if not self._queue:
            return None, 0.0

        current = time.monotonic() if now is None else now
        min_wait = float("inf")
        checked = 0
        total = len(self._queue)

        while checked < total:
            item = self._queue[0]
            active = self._active_per_domain.get(item.host, 0)
            eligible_at = self._next_eligible.get(item.host, 0.0)
            if active < self.max_per_domain_concurrency and current >= eligible_at:
                self._queue.popleft()
                self._active_per_domain[item.host] = active + 1
                return item, 0.0

            if active < self.max_per_domain_concurrency:
                min_wait = min(min_wait, max(0.01, eligible_at - current))
            self._queue.rotate(-1)
            checked += 1

        if min_wait == float("inf"):
            return None, 0.05
        return None, min_wait

    def delay_host(self, host: str, delay_seconds: float, now: float | None = None) -> None:
        """Push back a host's next eligible fetch timestamp without altering active slots."""
        current = time.monotonic() if now is None else now
        self._next_eligible[host] = max(
            self._next_eligible.get(host, 0.0), current + max(0.0, delay_seconds)
        )

    def release_host(self, host: str, delay_seconds: float, now: float | None = None) -> None:
        """Release active domain slot and record next allowed fetch timestamp."""
        current = time.monotonic() if now is None else now
        active = self._active_per_domain.get(host, 0)
        if active <= 1:
            self._active_per_domain.pop(host, None)
        else:
            self._active_per_domain[host] = active - 1
        self._next_eligible[host] = max(
            self._next_eligible.get(host, 0.0), current + max(0.0, delay_seconds)
        )
