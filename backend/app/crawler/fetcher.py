"""Responsible async HTTP fetcher with SSRF pinning, redirect validation, and byte caps."""

from __future__ import annotations

import asyncio
import ipaddress
import re
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin

import httpx

from app.crawler.feed_parser import is_supported_feed_mime
from app.crawler.policies import (
    CrawlPolicy,
    is_content_type_supported,
    is_domain_permitted,
    parse_content_type_mime,
)
from app.crawler.robots import parse_robots_directives
from app.crawler.url_normalizer import extract_host, normalize_url
from app.security.network_safety import DNSResolver, UnsafeTargetError, validate_url_target

_META_CHARSET_RE = re.compile(
    rb'<meta\b[^>]*charset\s*=\s*["\']?\s*([a-zA-Z0-9._-]+)',
    re.I,
)
_XML_CONTENT_TYPES = frozenset({"application/xml", "text/xml", "application/rss+xml"})


class FetchError(Exception):
    """Typed crawler fetch failure with structured error code."""

    def __init__(
        self,
        message: str,
        *,
        error_code: str,
        http_status: int | None = None,
        redirect_url: str | None = None,
    ) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.http_status = http_status
        self.redirect_url = redirect_url


@dataclass(frozen=True, slots=True)
class FetchResult:
    """Validated HTTP HTML response payload."""

    requested_url: str
    final_url: str
    normalized_final_url: str
    status_code: int
    content_type: str
    content_length: int
    html: str
    redirect_chain: tuple[str, ...]
    duration_ms: float
    etag: str | None = None
    last_modified: str | None = None
    not_modified: bool = False
    x_robots_noindex: bool = False
    x_robots_nofollow: bool = False


def _parse_retry_after(header_value: str | None, default_delay: float = 2.0) -> float:
    if not header_value:
        return default_delay
    cleaned = header_value.strip()
    try:
        parsed = float(cleaned)
        return min(max(0.5, parsed), 30.0)
    except ValueError:
        pass
    try:
        target_dt = parsedate_to_datetime(cleaned)
    except (TypeError, ValueError):
        return default_delay
    if target_dt.tzinfo is None:
        target_dt = target_dt.replace(tzinfo=UTC)
    delta = (target_dt - datetime.now(UTC)).total_seconds()
    return min(max(0.5, delta), 30.0)


def _detect_charset(response: httpx.Response, body: bytes | bytearray) -> str:
    """Detect response encoding from Content-Type header, HTML meta charset, or UTF-8 fallback."""
    header_charset = response.charset_encoding
    if header_charset:
        return header_charset
    match = _META_CHARSET_RE.search(body[:4096])
    if match:
        candidate = match.group(1).decode("ascii", errors="ignore").strip()
        if candidate:
            return candidate
    return "utf-8"


def _is_ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip("[]"))
        return True
    except ValueError:
        return False


class SafeHttpFetcher:
    """Async HTTP client enforcing SSRF checks on every request and redirect hop."""

    def __init__(
        self,
        *,
        user_agent: str,
        policy: CrawlPolicy,
        resolver: DNSResolver | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.user_agent = user_agent
        self.policy = policy
        self.resolver = resolver
        self.transport = transport
        self._client = httpx.AsyncClient(
            trust_env=False,
            follow_redirects=False,
            timeout=httpx.Timeout(policy.timeout_seconds),
            transport=transport,
            headers={
                "User-Agent": user_agent,
                "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.1",
                "Accept-Language": "en-US,en;q=0.9",
            },
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def __aenter__(self) -> SafeHttpFetcher:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    async def _send_pinned_stream(
        self,
        url: str,
        *,
        require_html: bool = False,
        truncate_at: int | None = None,
        accept_header: str | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> tuple[httpx.Response, bytearray]:
        """Validate target DNS/IP, connect safely, and stream bounded body bytes."""
        try:
            target = await asyncio.to_thread(
                validate_url_target,
                url,
                allow_loopback=self.policy.allow_loopback_in_tests,
                resolver=self.resolver,
            )
        except UnsafeTargetError as exc:
            raise FetchError(str(exc), error_code="unsafe_target") from exc

        if self.transport is not None:
            request_url = target.url
            headers: dict[str, str] = {}
            extensions: dict[str, object] = {}
        else:
            request_url = target.pinned_connect_url
            headers = {"Host": target.host_header}
            extensions = {}
            if target.scheme == "https":
                # Prevent httpcore pooling across distinct SNI hosts resolving to the same CDN IP
                headers["Connection"] = "close"
                if not _is_ip_literal(target.host):
                    extensions["sni_hostname"] = target.host
        if accept_header:
            headers["Accept"] = accept_header
        if extra_headers:
            headers.update(extra_headers)

        request = self._client.build_request(
            "GET",
            request_url,
            headers=headers,
            extensions=extensions,
        )
        response = await self._client.send(request, stream=True)
        try:
            if require_html and 200 <= response.status_code < 300:
                content_type = response.headers.get("content-type", "")
                if not is_content_type_supported(content_type):
                    raise FetchError(
                        f"Unsupported content-type '{parse_content_type_mime(content_type)}'",
                        error_code="unsupported_content_type",
                        http_status=response.status_code,
                    )

            byte_limit = truncate_at if truncate_at is not None else self.policy.max_response_bytes
            if truncate_at is None:
                content_length_raw = response.headers.get("content-length")
                if content_length_raw is not None:
                    try:
                        declared_len = int(content_length_raw)
                    except ValueError:
                        declared_len = 0
                    if declared_len > byte_limit:
                        raise FetchError(
                            f"Content-Length {declared_len} exceeds max_response_bytes "
                            f"({byte_limit})",
                            error_code="oversized_response",
                            http_status=response.status_code,
                        )

            buffer = bytearray()
            async for chunk in response.aiter_bytes():
                if truncate_at is not None and len(buffer) + len(chunk) > byte_limit:
                    remaining = max(0, byte_limit - len(buffer))
                    buffer.extend(chunk[:remaining])
                    break
                buffer.extend(chunk)
                if truncate_at is None and len(buffer) > byte_limit:
                    raise FetchError(
                        f"Response body exceeded max_response_bytes ({byte_limit})",
                        error_code="oversized_response",
                        http_status=response.status_code,
                    )
            return response, buffer
        finally:
            await response.aclose()

    async def _fetch_following_redirects(
        self,
        initial_url: str,
        *,
        require_html: bool = False,
        truncate_at: int | None = None,
        accept_header: str | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> tuple[httpx.Response, bytearray, str, list[str]]:
        current_url = initial_url
        redirect_chain: list[str] = []
        for hop in range(self.policy.max_redirects + 1):
            try:
                response, body = await self._send_pinned_stream(
                    current_url,
                    require_html=require_html,
                    truncate_at=truncate_at,
                    accept_header=accept_header,
                    extra_headers=extra_headers if hop == 0 else None,
                )
            except FetchError as exc:
                if hop > 0 and exc.error_code == "unsafe_target" and exc.redirect_url is None:
                    raise FetchError(
                        f"Blocked unsafe redirect target: {exc}",
                        error_code="unsafe_target",
                        http_status=exc.http_status,
                        redirect_url=current_url,
                    ) from exc
                raise
            code = response.status_code
            if code in {301, 302, 303, 307, 308}:
                location = response.headers.get("location")
                if not location:
                    raise FetchError(
                        f"Redirect status {code} missing Location header",
                        error_code="non_retryable_http",
                        http_status=code,
                    )
                if hop >= self.policy.max_redirects:
                    raise FetchError(
                        f"Exceeded max redirects ({self.policy.max_redirects})",
                        error_code="too_many_redirects",
                        http_status=code,
                        redirect_url=location,
                    )
                next_url = urljoin(current_url, location.strip())
                try:
                    next_host = extract_host(normalize_url(next_url))
                except ValueError as exc:
                    raise FetchError(
                        f"Blocked invalid redirect target: {exc}",
                        error_code="unsafe_target",
                        http_status=code,
                        redirect_url=next_url,
                    ) from exc
                if not is_domain_permitted(next_host, self.policy):
                    raise FetchError(
                        f"Redirect target domain '{next_host}' excluded by crawl policy",
                        error_code="blocked_policy",
                        http_status=code,
                        redirect_url=next_url,
                    )
                redirect_chain.append(next_url)
                current_url = next_url
                continue
            return response, body, current_url, redirect_chain

        raise FetchError(
            "Exceeded redirect loop limit",
            error_code="too_many_redirects",
        )

    async def fetch_html(
        self,
        url: str,
        *,
        if_none_match: str | None = None,
        if_modified_since: str | None = None,
    ) -> FetchResult:
        """Fetch an HTML webpage responsibly with conditional headers, redirects, and retries."""
        started = time.perf_counter()
        last_error: FetchError | None = None
        cond_headers: dict[str, str] = {}
        if if_none_match:
            cond_headers["If-None-Match"] = if_none_match
        if if_modified_since:
            cond_headers["If-Modified-Since"] = if_modified_since

        for attempt in range(self.policy.max_retries + 1):
            current_url = url
            try:
                response, body, current_url, redirect_chain = await self._fetch_following_redirects(
                    current_url,
                    require_html=True,
                    extra_headers=cond_headers or None,
                )
                code = response.status_code

                if code == 304:
                    normalized_final = normalize_url(current_url)
                    duration_ms = (time.perf_counter() - started) * 1000.0
                    return FetchResult(
                        requested_url=url,
                        final_url=current_url,
                        normalized_final_url=normalized_final,
                        status_code=304,
                        content_type="",
                        content_length=0,
                        html="",
                        redirect_chain=tuple(redirect_chain),
                        duration_ms=duration_ms,
                        etag=response.headers.get("etag") or if_none_match,
                        last_modified=response.headers.get("last-modified") or if_modified_since,
                        not_modified=True,
                    )

                if code in {429, 503}:
                    wait_s = _parse_retry_after(response.headers.get("retry-after"))
                    if attempt < self.policy.max_retries:
                        await asyncio.sleep(min(wait_s, 10.0))
                        continue
                    raise FetchError(
                        f"Remote server throttled/unavailable with HTTP {code}",
                        error_code="rate_limited",
                        http_status=code,
                    )

                if code >= 500:
                    if attempt < self.policy.max_retries:
                        await asyncio.sleep(0.25 * (2**attempt))
                        continue
                    raise FetchError(
                        f"Upstream server error HTTP {code}",
                        error_code="http_error",
                        http_status=code,
                    )

                if code in {401, 403}:
                    raise FetchError(
                        f"Access restricted with HTTP {code}; refusing to bypass controls",
                        error_code="access_restricted",
                        http_status=code,
                    )

                if code < 200 or code >= 300:
                    raise FetchError(
                        f"Unexpected HTTP status {code}",
                        error_code="non_retryable_http",
                        http_status=code,
                    )

                content_type = response.headers.get("content-type", "")
                if not is_content_type_supported(content_type):
                    raise FetchError(
                        f"Unsupported content-type '{parse_content_type_mime(content_type)}'",
                        error_code="unsupported_content_type",
                        http_status=code,
                    )

                encoding = _detect_charset(response, body)
                try:
                    html_text = body.decode(encoding, errors="replace")
                except LookupError:
                    html_text = body.decode("utf-8", errors="replace")

                normalized_final = normalize_url(current_url)
                duration_ms = (time.perf_counter() - started) * 1000.0
                x_noindex, x_nofollow = parse_robots_directives(
                    response.headers.get_list("x-robots-tag"),
                    self.user_agent,
                )
                return FetchResult(
                    requested_url=url,
                    final_url=current_url,
                    normalized_final_url=normalized_final,
                    status_code=code,
                    content_type=parse_content_type_mime(content_type),
                    content_length=len(body),
                    html=html_text,
                    redirect_chain=tuple(redirect_chain),
                    duration_ms=duration_ms,
                    etag=response.headers.get("etag"),
                    last_modified=response.headers.get("last-modified"),
                    not_modified=False,
                    x_robots_noindex=x_noindex,
                    x_robots_nofollow=x_nofollow,
                )
            except FetchError as exc:
                last_error = exc
                if exc.error_code in {
                    "unsafe_target",
                    "blocked_policy",
                    "too_many_redirects",
                    "oversized_response",
                    "unsupported_content_type",
                    "access_restricted",
                    "non_retryable_http",
                }:
                    raise
                if attempt >= self.policy.max_retries:
                    raise
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_error = FetchError(
                    f"Network error fetching '{current_url}': {type(exc).__name__}",
                    error_code="network_error",
                )
                if attempt >= self.policy.max_retries:
                    raise last_error from exc
                await asyncio.sleep(0.25 * (2**attempt))

        assert last_error is not None
        raise last_error

    async def fetch_robots_txt(
        self, scheme: str, host: str, port: int | None = None
    ) -> tuple[int, str]:
        """Fetch robots.txt safely for a domain, following validated redirects up to 512 KiB."""
        is_default = (
            port is None or (scheme == "http" and port == 80) or (scheme == "https" and port == 443)
        )
        formatted_host = f"[{host}]" if ":" in host and not host.startswith("[") else host
        netloc = formatted_host if is_default else f"{formatted_host}:{port}"
        robots_url = f"{scheme}://{netloc}/robots.txt"
        try:
            response, body, _, _ = await self._fetch_following_redirects(
                robots_url,
                require_html=False,
                truncate_at=524_288,
                accept_header="text/plain,*/*;q=0.5",
            )
            if response.status_code >= 400:
                return response.status_code, ""
            return response.status_code, body.decode("utf-8", errors="replace")
        except (FetchError, httpx.HTTPError):
            return 0, ""

    async def fetch_sitemap_xml(self, url: str) -> str | None:
        """Fetch XML sitemap safely when response is 2xx XML/text within bounded limit."""
        try:
            response, body, _, _ = await self._fetch_following_redirects(
                url,
                require_html=False,
                truncate_at=None,
                accept_header="application/xml,text/xml;q=0.9,text/plain;q=0.5",
            )
            if response.status_code < 200 or response.status_code >= 300:
                return None
            mime = parse_content_type_mime(response.headers.get("content-type", ""))
            if mime and mime not in _XML_CONTENT_TYPES and not mime.startswith("text/plain"):
                return None
            decoded = body.decode("utf-8", errors="replace")
            if not mime and not decoded.lstrip().startswith("<"):
                return None
            return decoded
        except (FetchError, httpx.HTTPError):
            return None

    async def fetch_feed_xml(self, url: str) -> str | None:
        """Fetch an RSS or Atom XML feed safely within response byte limits."""
        try:
            response, body, _, _ = await self._fetch_following_redirects(
                url,
                require_html=False,
                truncate_at=None,
                accept_header=(
                    "application/rss+xml,application/atom+xml,application/xml;q=0.9,text/xml;q=0.8"
                ),
            )
            if response.status_code < 200 or response.status_code >= 300:
                return None
            mime = parse_content_type_mime(response.headers.get("content-type", ""))
            if not is_supported_feed_mime(mime):
                return None
            decoded = body.decode("utf-8", errors="replace")
            if not decoded.lstrip().startswith("<"):
                return None
            return decoded
        except (FetchError, httpx.HTTPError):
            return None

    async def fetch_image_bytes(
        self, url: str, *, max_bytes: int = 2_097_152
    ) -> tuple[bytes, str] | None:
        """Opt-in SSRF-safe image proxy fetch (strict non-SVG raster MIME allowlist)."""
        allowed_image_mimes = frozenset(
            {"image/png", "image/jpeg", "image/webp", "image/gif", "image/avif"}
        )
        try:
            response, body, _, _ = await self._fetch_following_redirects(
                url,
                require_html=False,
                truncate_at=None,
                accept_header="image/png,image/jpeg,image/webp,image/gif,image/avif",
            )
            if response.status_code < 200 or response.status_code >= 300:
                return None
            if len(body) > max_bytes:
                return None
            mime = parse_content_type_mime(response.headers.get("content-type", ""))
            if mime not in allowed_image_mimes:
                return None
            return bytes(body), mime
        except (FetchError, httpx.HTTPError):
            return None
