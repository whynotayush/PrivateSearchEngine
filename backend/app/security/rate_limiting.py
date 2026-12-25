"""Rate limiting (in-memory & optional Redis), request size cap, and security headers."""

from __future__ import annotations

import importlib
import time
import uuid
from collections import defaultdict, deque
from threading import Lock
from typing import Any, Protocol

from fastapi import Request, Response, status
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.types import ASGIApp

_MAX_RATE_LIMIT_BUCKETS = 10_000


class RateLimitBackend(Protocol):
    """Protocol for single-node in-memory or shared Redis sliding-window rate limiters."""

    def check(self, client_key: str, bucket: str, limit: int) -> tuple[bool, int]: ...

    def reset(self) -> None: ...


class SlidingWindowRateLimiter:
    """Thread-safe bounded sliding-window rate limiter keyed by client identity & bucket."""

    def __init__(self, window_seconds: int = 60) -> None:
        self.window_seconds = window_seconds
        self._events: dict[tuple[str, str], deque[float]] = defaultdict(deque)
        self._lock = Lock()

    def _evict_stale(self, cutoff: float) -> None:
        empty_keys = []
        for key, queue in self._events.items():
            while queue and queue[0] <= cutoff:
                queue.popleft()
            if not queue:
                empty_keys.append(key)
        for key in empty_keys:
            self._events.pop(key, None)
        while len(self._events) >= _MAX_RATE_LIMIT_BUCKETS:
            oldest_key = next(iter(self._events))
            self._events.pop(oldest_key, None)

    def check(self, client_key: str, bucket: str, limit: int) -> tuple[bool, int]:
        """Record request if within quota; return (allowed, retry_after_seconds)."""
        now = time.monotonic()
        cutoff = now - self.window_seconds
        key = (client_key, bucket)
        with self._lock:
            if len(self._events) >= _MAX_RATE_LIMIT_BUCKETS and key not in self._events:
                self._evict_stale(cutoff)
            queue = self._events[key]
            while queue and queue[0] <= cutoff:
                queue.popleft()
            if len(queue) >= limit:
                retry_after = max(1, int(self.window_seconds - (now - queue[0])) + 1)
                return False, retry_after
            queue.append(now)
            return True, 0

    def reset(self) -> None:
        """Clear all rate-limiter buckets (used in test isolation)."""
        with self._lock:
            self._events.clear()


class RedisRateLimitStore:
    """Distributed sliding-window rate limiter backed by Redis sorted sets (lazy import)."""

    def __init__(
        self,
        *,
        redis_url: str = "",
        window_seconds: int = 60,
        key_prefix: str = "pse:rl",
        client: Any | None = None,
    ) -> None:
        self.window_seconds = window_seconds
        self.key_prefix = key_prefix
        if client is not None:
            self._client: Any = client
        else:
            if not redis_url:
                raise ValueError("PSE_REDIS_URL must be set when using RedisRateLimitStore")
            try:
                redis_mod: Any = importlib.import_module("redis")
                self._client = redis_mod.Redis.from_url(redis_url, decode_responses=True)
            except ImportError as exc:
                raise RuntimeError(
                    "Optional dependency 'redis' is not installed; use in-memory limiter."
                ) from exc

    def _bucket_key(self, client_key: str, bucket: str) -> str:
        return f"{self.key_prefix}:{bucket}:{client_key}"

    def check(self, client_key: str, bucket: str, limit: int) -> tuple[bool, int]:
        now = time.time()
        cutoff = now - self.window_seconds
        redis_key = self._bucket_key(client_key, bucket)
        member = f"{now:.6f}:{uuid.uuid4().hex[:8]}"

        pipe = self._client.pipeline()
        pipe.zremrangebyscore(redis_key, 0, cutoff)
        pipe.zcard(redis_key)
        results = pipe.execute()
        current_count = int(results[1] or 0)
        if current_count >= limit:
            oldest = self._client.zrange(redis_key, 0, 0, withscores=True)
            if oldest:
                oldest_ts = float(oldest[0][1])
                retry_after = max(1, int(self.window_seconds - (now - oldest_ts)) + 1)
            else:
                retry_after = max(1, self.window_seconds)
            return False, retry_after

        add_pipe = self._client.pipeline()
        add_pipe.zadd(redis_key, {member: now})
        add_pipe.expire(redis_key, self.window_seconds + 5)
        add_pipe.execute()
        return True, 0

    def reset(self) -> None:
        if hasattr(self._client, "scan_iter"):
            keys = list(self._client.scan_iter(match=f"{self.key_prefix}:*"))
            if keys:
                self._client.delete(*keys)


class SecurityMiddleware(BaseHTTPMiddleware):
    """Enforce request size limits, sliding-window rate limits, and security response headers."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        max_body_bytes: int,
        rate_limiter: RateLimitBackend,
        search_limit_per_min: int,
        admin_limit_per_min: int,
        api_prefix: str = "/api/v1",
    ) -> None:
        super().__init__(app)
        self.max_body_bytes = max_body_bytes
        self.rate_limiter = rate_limiter
        self.search_limit_per_min = search_limit_per_min
        self.admin_limit_per_min = admin_limit_per_min
        self.api_prefix = api_prefix

    def _is_admin_path(self, path: str, method: str) -> bool:
        if (
            path.startswith(f"{self.api_prefix}/crawl")
            or path.startswith(f"{self.api_prefix}/index")
            or path.startswith(f"{self.api_prefix}/embeddings")
            or path.startswith(f"{self.api_prefix}/ranking")
            or path.startswith(f"{self.api_prefix}/metrics")
            or path.startswith(f"{self.api_prefix}/admin")
        ):
            return True
        if path == f"{self.api_prefix}/settings" and method in {"PUT", "PATCH"}:
            return True
        return bool(path.startswith(f"{self.api_prefix}/documents/") and method == "DELETE")

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        path = request.url.path
        if (
            request.method != "OPTIONS"
            and path.startswith(self.api_prefix)
            and not path.endswith("/health")
        ):
            client_ip = request.client.host if request.client else "unknown"
            is_admin = self._is_admin_path(path, request.method)
            bucket = "admin" if is_admin else "public"
            limit = self.admin_limit_per_min if is_admin else self.search_limit_per_min
            allowed, retry_after = self.rate_limiter.check(client_ip, bucket, limit)
            if not allowed:
                return JSONResponse(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    content={"detail": "Rate limit exceeded. Please retry later."},
                    headers={"Retry-After": str(retry_after)},
                )

        content_length = request.headers.get("content-length")
        if content_length is not None:
            try:
                declared = int(content_length)
            except ValueError:
                return JSONResponse(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    content={"detail": "Invalid Content-Length header."},
                )
            if declared < 0 or declared > self.max_body_bytes:
                return JSONResponse(
                    status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                    content={"detail": "Request payload exceeds maximum allowed size."},
                )

        if request.method in {"POST", "PUT", "PATCH"}:
            received = 0
            chunks: list[bytes] = []
            async for chunk in request.stream():
                received += len(chunk)
                if received > self.max_body_bytes:
                    return JSONResponse(
                        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                        content={"detail": "Request payload exceeds maximum allowed size."},
                    )
                chunks.append(chunk)
            body = b"".join(chunks)
            request._body = body  # noqa: SLF001

        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault(
            "Permissions-Policy", "camera=(), microphone=(), geolocation=()"
        )
        if path not in {"/docs", "/redoc"}:
            response.headers.setdefault(
                "Content-Security-Policy",
                "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
                "script-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'self'",
            )
        return response
