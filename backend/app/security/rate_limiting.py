"""Atomic rate limiting (in-memory & Redis Lua), request caps, and security headers."""

from __future__ import annotations

import asyncio
import hashlib
import importlib
import logging
import time
import uuid
from collections import defaultdict, deque
from threading import Lock
from typing import Any, Protocol

from fastapi import Request, Response, status
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.types import ASGIApp

logger = logging.getLogger(__name__)

_MAX_RATE_LIMIT_BUCKETS = 10_000

# Atomic sliding-window check-and-record using Redis server TIME to eliminate TOCTOU & clock skew.
_SLIDING_WINDOW_LUA = """
local key = KEYS[1]
local window_ms = tonumber(ARGV[1])
local limit = tonumber(ARGV[2])
local member = ARGV[3]

local t = redis.call('TIME')
local now_ms = (tonumber(t[1]) * 1000) + math.floor(tonumber(t[2]) / 1000)
local cutoff = now_ms - window_ms

redis.call('ZREMRANGEBYSCORE', key, '-inf', cutoff)
local count = redis.call('ZCARD', key)

if count >= limit then
  local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
  local retry_ms = window_ms
  if #oldest >= 2 then
    retry_ms = math.max(1000, window_ms - (now_ms - tonumber(oldest[2])))
  end
  return {0, math.ceil(retry_ms / 1000)}
end

redis.call('ZADD', key, now_ms, member)
redis.call('PEXPIRE', key, window_ms + 5000)
return {1, 0}
"""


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

    def check(self, client_key: str, bucket: str, limit: int) -> tuple[bool, int]:
        """Record request if within quota; return (allowed, retry_after_seconds)."""
        now = time.monotonic()
        cutoff = now - self.window_seconds
        key = (client_key, bucket)
        with self._lock:
            if len(self._events) >= _MAX_RATE_LIMIT_BUCKETS and key not in self._events:
                self._evict_stale(cutoff)
                if len(self._events) >= _MAX_RATE_LIMIT_BUCKETS:
                    # Refuse to evict active attacker buckets; fail closed under bucket flood.
                    return False, max(1, min(self.window_seconds, 5))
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
    """Atomic distributed sliding-window limiter using Redis Lua script & safe fallback."""

    def __init__(
        self,
        *,
        redis_url: str = "",
        window_seconds: int = 60,
        key_prefix: str = "pse:rl",
        fallback_mode: str = "memory",
        client: Any | None = None,
    ) -> None:
        self.window_seconds = window_seconds
        self.key_prefix = key_prefix
        self.fallback_mode = fallback_mode if fallback_mode in {"memory", "deny"} else "memory"
        self._fallback = SlidingWindowRateLimiter(window_seconds=window_seconds)
        if client is not None:
            self._client: Any = client
        else:
            if not redis_url:
                raise ValueError("PSE_REDIS_URL must be set when using RedisRateLimitStore")
            try:
                redis_mod: Any = importlib.import_module("redis")
                self._client = redis_mod.Redis.from_url(
                    redis_url,
                    decode_responses=True,
                    socket_timeout=2.0,
                    socket_connect_timeout=2.0,
                )
            except ImportError as exc:
                raise RuntimeError(
                    "Optional dependency 'redis' is not installed; use in-memory limiter."
                ) from exc

    def _bucket_key(self, client_key: str, bucket: str) -> str:
        safe_bucket = hashlib.sha256(bucket.encode("utf-8")).hexdigest()[:12]
        safe_client = hashlib.sha256(client_key.encode("utf-8")).hexdigest()[:24]
        return f"{self.key_prefix}:{safe_bucket}:{safe_client}"

    def _handle_outage(
        self, client_key: str, bucket: str, limit: int, exc: Exception
    ) -> tuple[bool, int]:
        logger.warning(
            "Redis rate limiter unavailable (%s); fallback=%s",
            type(exc).__name__,
            self.fallback_mode,
        )
        if self.fallback_mode == "deny":
            return False, 5
        return self._fallback.check(client_key, bucket, limit)

    def check(self, client_key: str, bucket: str, limit: int) -> tuple[bool, int]:
        redis_key = self._bucket_key(client_key, bucket)
        member = f"{uuid.uuid4().hex}"
        window_ms = self.window_seconds * 1000
        try:
            if hasattr(self._client, "eval"):
                res = self._client.eval(_SLIDING_WINDOW_LUA, 1, redis_key, window_ms, limit, member)
                allowed = int(res[0]) == 1
                retry_after = int(res[1])
                return allowed, retry_after

            # Compatibility path for minimal in-memory fake clients lacking Lua eval()
            now = time.time()
            cutoff = now - self.window_seconds
            pipe = self._client.pipeline()
            pipe.zremrangebyscore(redis_key, 0, cutoff)
            pipe.zcard(redis_key)
            results = pipe.execute()
            current_count = int(results[1] or 0)
            if current_count >= limit:
                oldest = self._client.zrange(redis_key, 0, 0, withscores=True)
                if oldest:
                    retry_after = max(1, int(self.window_seconds - (now - float(oldest[0][1]))) + 1)
                else:
                    retry_after = max(1, self.window_seconds)
                return False, retry_after

            add_pipe = self._client.pipeline()
            add_pipe.zadd(redis_key, {f"{now:.6f}:{member}": now})
            add_pipe.expire(redis_key, self.window_seconds + 5)
            add_pipe.execute()
            return True, 0
        except Exception as exc:
            return self._handle_outage(client_key, bucket, limit, exc)

    def reset(self) -> None:
        self._fallback.reset()
        try:
            if hasattr(self._client, "scan_iter"):
                keys = list(self._client.scan_iter(match=f"{self.key_prefix}:*"))
                if keys:
                    self._client.delete(*keys)
        except Exception as exc:
            logger.warning("Redis rate limiter reset skipped (%s)", type(exc).__name__)


def _apply_security_headers(response: Response, path: str) -> Response:
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if path not in {"/docs", "/redoc"}:
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
            "script-src 'self'; object-src 'none'; frame-ancestors 'none'; "
            "base-uri 'self'; form-action 'self'",
        )
    return response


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
        trust_proxy_headers: bool = False,
        trusted_proxy_hops: int = 1,
        max_upload_bytes: int = 10_485_760,
    ) -> None:
        super().__init__(app)
        self.max_body_bytes = max_body_bytes
        self.max_upload_bytes = max_upload_bytes
        self.rate_limiter = rate_limiter
        self.search_limit_per_min = search_limit_per_min
        self.admin_limit_per_min = admin_limit_per_min
        self.api_prefix = api_prefix
        self.trust_proxy_headers = trust_proxy_headers
        self.trusted_proxy_hops = max(1, trusted_proxy_hops)

    def _client_identity(self, request: Request) -> str:
        if self.trust_proxy_headers:
            forwarded = request.headers.get("x-forwarded-for", "").strip()
            if forwarded:
                parts = [p.strip() for p in forwarded.split(",") if p.strip()]
                if parts:
                    # Walk from the right across configured trusted proxies to resist XFF spoofing.
                    idx = max(0, len(parts) - self.trusted_proxy_hops)
                    return parts[idx][:64]
        return request.client.host if request.client else "unknown"

    def _is_admin_path(self, path: str, method: str) -> bool:
        if (
            path.startswith(f"{self.api_prefix}/crawl")
            or path.startswith(f"{self.api_prefix}/index")
            or path.startswith(f"{self.api_prefix}/embeddings")
            or path.startswith(f"{self.api_prefix}/ranking")
            or path.startswith(f"{self.api_prefix}/metrics")
            or path.startswith(f"{self.api_prefix}/admin")
            or path.startswith(f"{self.api_prefix}/ingest")
            or path.startswith(f"{self.api_prefix}/federation/peers")
        ):
            return True
        if path.startswith(f"{self.api_prefix}/sources") and method in {
            "POST",
            "PUT",
            "PATCH",
            "DELETE",
        }:
            return True
        if path == f"{self.api_prefix}/settings" and method in {"PUT", "PATCH"}:
            return True
        return bool(path.startswith(f"{self.api_prefix}/documents/") and method == "DELETE")

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        path = request.url.path
        is_health_probe = path in {f"{self.api_prefix}/health", "/readyz"}
        if (
            request.method != "OPTIONS"
            and not is_health_probe
            and (path.startswith(self.api_prefix) or path == "/opensearch.xml")
        ):
            client_ip = self._client_identity(request)
            is_admin = self._is_admin_path(path, request.method)
            bucket = "admin" if is_admin else "public"
            limit = self.admin_limit_per_min if is_admin else self.search_limit_per_min
            allowed, retry_after = await asyncio.to_thread(
                self.rate_limiter.check, client_ip, bucket, limit
            )
            if not allowed:
                return _apply_security_headers(
                    JSONResponse(
                        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                        content={"detail": "Rate limit exceeded. Please retry later."},
                        headers={"Retry-After": str(retry_after)},
                    ),
                    path,
                )

        # Allow larger multipart uploads exclusively on /api/v1/ingest/upload
        body_cap = (
            max(self.max_body_bytes, self.max_upload_bytes)
            if path.startswith(f"{self.api_prefix}/ingest/upload")
            else self.max_body_bytes
        )
        content_length = request.headers.get("content-length")
        if content_length is not None:
            try:
                declared = int(content_length)
            except ValueError:
                return _apply_security_headers(
                    JSONResponse(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        content={"detail": "Invalid Content-Length header."},
                    ),
                    path,
                )
            if declared < 0 or declared > body_cap:
                return _apply_security_headers(
                    JSONResponse(
                        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                        content={"detail": "Request payload exceeds maximum allowed size."},
                    ),
                    path,
                )

        if request.method in {"POST", "PUT", "PATCH"}:
            received = 0
            chunks: list[bytes] = []
            async for chunk in request.stream():
                received += len(chunk)
                if received > body_cap:
                    return _apply_security_headers(
                        JSONResponse(
                            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                            content={"detail": "Request payload exceeds maximum allowed size."},
                        ),
                        path,
                    )
                chunks.append(chunk)
            request._body = b"".join(chunks)  # noqa: SLF001

        try:
            response = await call_next(request)
        except Exception as exc:
            logger.exception("Unhandled middleware exception: %s", type(exc).__name__)
            return _apply_security_headers(
                JSONResponse(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    content={"detail": "Internal server error."},
                ),
                path,
            )
        return _apply_security_headers(response, path)
