"""Optional isolated headless JS-rendering sidecar client (SSRF-validated target URL)."""

from __future__ import annotations

import asyncio
import re

import httpx

from app.security.network_safety import DNSResolver, UnsafeTargetError, validate_url_target

_SCRIPT_TAG_RE = re.compile(r"<script\b", re.IGNORECASE)
_STRIP_BLOCKS_RE = re.compile(
    r"<(script|style|noscript|svg)\b[^>]*>.*?</\1>|<[^>]+>",
    re.IGNORECASE | re.DOTALL,
)
_SPA_ROOT_RE = re.compile(
    r'id\s*=\s*["\'](?:root|app|__next|__nuxt|svelte)["\']',
    re.IGNORECASE,
)


def looks_like_js_shell(html: str, *, min_text_chars: int = 120) -> bool:
    """Heuristically detect thin client-side SPA shells needing headless rendering."""
    if not html or not _SCRIPT_TAG_RE.search(html):
        return False
    if not _SPA_ROOT_RE.search(html):
        return False
    visible = " ".join(_STRIP_BLOCKS_RE.sub(" ", html).split())
    return len(visible) < min_text_chars


class JsRendererError(RuntimeError):
    """Raised when optional JS rendering sidecar fails or rejects an unsafe target."""


class IsolatedJsRendererClient:
    """Calls an external sandboxed render worker (disabled by default; never embeds Chromium).

    Always validates the target webpage URL against SSRF/private-IP rules before
    forwarding it to the configured sidecar endpoint, enforces response byte caps,
    and disables ambient proxy env vars (``trust_env=False``).
    """

    def __init__(
        self,
        endpoint_url: str,
        *,
        timeout_seconds: float = 15.0,
        max_response_bytes: int = 2_097_152,
        allow_loopback_in_tests: bool = False,
        auth_token: str = "",
        resolver: DNSResolver | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        cleaned = endpoint_url.strip().rstrip("/")
        if not cleaned.startswith(("http://", "https://")):
            raise ValueError("js_renderer_url must use http:// or https://")
        self.endpoint_url = cleaned
        self.timeout_seconds = timeout_seconds
        self.max_response_bytes = max_response_bytes
        self.allow_loopback_in_tests = allow_loopback_in_tests
        self.auth_token = auth_token.strip()
        self.resolver = resolver
        self.transport = transport

    async def render_html(self, target_url: str) -> str:
        """Validate target URL safety, request rendered HTML from sidecar, and cap bytes."""
        try:
            validated = await asyncio.to_thread(
                validate_url_target,
                target_url,
                allow_loopback=self.allow_loopback_in_tests,
                resolver=self.resolver,
            )
        except UnsafeTargetError as exc:
            raise JsRendererError(f"Blocked unsafe render target: {exc}") from exc

        headers = {"Accept": "text/html,application/xhtml+xml"}
        if self.auth_token:
            headers["Authorization"] = f"Bearer {self.auth_token}"
        async with httpx.AsyncClient(
            trust_env=False,
            follow_redirects=False,
            timeout=httpx.Timeout(self.timeout_seconds),
            transport=self.transport,
        ) as client:
            try:
                async with client.stream(
                    "POST",
                    f"{self.endpoint_url}/render",
                    json={"url": validated.url},
                    headers=headers,
                ) as response:
                    if response.status_code < 200 or response.status_code >= 300:
                        raise JsRendererError(
                            f"JS renderer sidecar returned HTTP {response.status_code}"
                        )
                    buf = bytearray()
                    async for chunk in response.aiter_bytes():
                        buf.extend(chunk)
                        if len(buf) > self.max_response_bytes:
                            raise JsRendererError("Rendered HTML exceeded max_response_bytes")
                    return buf.decode("utf-8", errors="replace")
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                raise JsRendererError(
                    f"JS renderer transport failure: {type(exc).__name__}"
                ) from exc
