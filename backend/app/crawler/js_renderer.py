"""Optional isolated headless JS-rendering sidecar client (SSRF-validated target URL)."""

from __future__ import annotations

import asyncio

import httpx

from app.security.network_safety import DNSResolver, UnsafeTargetError, validate_url_target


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
                    headers={"Accept": "text/html,application/xhtml+xml"},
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
