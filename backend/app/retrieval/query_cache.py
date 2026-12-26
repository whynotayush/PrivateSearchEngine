"""Bounded thread-safe LRU+TTL query cache scoped by corpus revision, weights, and tenant."""

from __future__ import annotations

import hashlib
import json
import time
from collections import OrderedDict
from threading import Lock
from typing import Any


class QueryResultCache:
    """In-memory query result cache that prevents cross-tenant leakage and stale reads."""

    def __init__(self, *, max_entries: int = 256, ttl_seconds: float = 60.0) -> None:
        self.max_entries = max(16, max_entries)
        self.ttl_seconds = max(1.0, ttl_seconds)
        self._entries: OrderedDict[str, tuple[float, Any]] = OrderedDict()
        self._lock = Lock()
        self.hits = 0
        self.misses = 0

    @staticmethod
    def build_key(
        *,
        corpus_revision: str,
        owner_id: str,
        query: str,
        mode: str,
        vertical: str,
        filters: dict[str, Any],
        ranking_signature: str,
        model_version: str,
        page: int,
        page_size: int,
        max_per_domain: int,
        explain: bool,
    ) -> str:
        payload = json.dumps(
            {
                "rev": corpus_revision,
                "owner": owner_id,
                "q": query,
                "mode": mode,
                "v": vertical,
                "f": filters,
                "r": ranking_signature,
                "m": model_version,
                "p": page,
                "ps": page_size,
                "mpd": max_per_domain,
                "ex": explain,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def get(self, key: str) -> Any | None:
        now = time.monotonic()
        with self._lock:
            item = self._entries.get(key)
            if item is None:
                self.misses += 1
                return None
            expires_at, value = item
            if expires_at <= now:
                self._entries.pop(key, None)
                self.misses += 1
                return None
            self._entries.move_to_end(key)
            self.hits += 1
            return value

    def set(self, key: str, value: Any) -> None:
        expires_at = time.monotonic() + self.ttl_seconds
        with self._lock:
            if key in self._entries:
                self._entries.move_to_end(key)
            self._entries[key] = (expires_at, value)
            while len(self._entries) > self.max_entries:
                self._entries.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
