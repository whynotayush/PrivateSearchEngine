"""Rate limiting, request size capping, and HTTP security header middleware."""

from __future__ import annotations

import time
from collections import defaultdict, deque
from threading import Lock

from fastapi import Request, Response, status
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.types import ASGIApp

_MAX_RATE_LIMIT_BUCKETS = 10_000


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


class SecurityMiddleware(BaseHTTPMiddleware):
    """Enforce request size limits, sliding-window rate limits, and security response headers."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        max_body_bytes: int,
        rate_limiter: SlidingWindowRateLimiter,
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
