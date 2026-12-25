"""Security tests: SSRF, DNS rebinding, redirects, injection, XSS, auth, and rate limits."""

from __future__ import annotations

import ipaddress

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.crawler.fetcher import FetchError, SafeHttpFetcher
from app.crawler.policies import CrawlPolicy
from app.main import create_app
from app.parser.html_parser import parse_html_document
from app.security.network_safety import UnsafeTargetError, validate_url_target


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://127.0.0.1/admin",
        "http://10.0.0.5/secret",
        "http://172.16.0.10/internal",
        "http://192.168.1.1/router",
        "http://169.254.169.254/latest/meta-data/",
        "http://100.64.0.1/cgnat",
        "http://[::1]/loopback",
        "http://[::ffff:127.0.0.1]/mapped",
        "http://localhost:8000/api/v1/health",
        "http://db.internal/status",
        "file:///etc/passwd",
        "ftp://example.org/archive.zip",
        "http://user:secret@example.org/auth",
    ],
)
def test_ssrf_and_private_ip_targets_blocked(bad_url: str) -> None:
    with pytest.raises(UnsafeTargetError):
        validate_url_target(bad_url, allow_loopback=False)


def test_dns_rebinding_resolution_to_private_ip_blocked() -> None:
    rebind_resolver = lambda _h, _p: [  # noqa: E731
        ipaddress.ip_address("93.184.216.34"),
        ipaddress.ip_address("10.0.0.1"),
    ]
    with pytest.raises(UnsafeTargetError):
        validate_url_target("https://rebind.example.org/", resolver=rebind_resolver)


@pytest.mark.asyncio
async def test_redirect_to_private_ip_and_oversized_response_blocked() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == "https://public.example.org/redir":
            return httpx.Response(302, headers={"Location": "http://169.254.169.254/latest"})
        if str(request.url) == "https://public.example.org/huge":
            return httpx.Response(
                200,
                headers={"Content-Type": "text/html"},
                content=b"<html><body>" + b"A" * 5000 + b"</body></html>",
            )
        return httpx.Response(
            200, headers={"Content-Type": "application/octet-stream"}, content=b"bin"
        )

    public_resolver = lambda _h, _p: [ipaddress.ip_address("93.184.216.34")]  # noqa: E731
    policy = CrawlPolicy(max_response_bytes=1024, max_retries=0)
    async with SafeHttpFetcher(
        user_agent="PrivateSearchEngineBot/0.1",
        policy=policy,
        resolver=public_resolver,
        transport=httpx.MockTransport(handler),
    ) as fetcher:
        with pytest.raises(FetchError) as redir_err:
            await fetcher.fetch_html("https://public.example.org/redir")
        assert redir_err.value.error_code == "unsafe_target"

        with pytest.raises(FetchError) as size_err:
            await fetcher.fetch_html("https://public.example.org/huge")
        assert size_err.value.error_code == "oversized_response"

        with pytest.raises(FetchError) as mime_err:
            await fetcher.fetch_html("https://public.example.org/binary")
        assert mime_err.value.error_code == "unsupported_content_type"


def test_admin_auth_fail_closed_and_token_enforcement(test_settings: Settings) -> None:
    # 1. Fail-closed when PSE_ADMIN_API_KEY is unset
    unconfigured = test_settings.model_copy(update={"admin_api_key": ""})
    app_closed = create_app(unconfigured)
    with TestClient(app_closed) as client:
        res = client.post(
            "/api/v1/index/rebuild",
            headers={"X-Admin-Token": "anything"},
        )
        assert res.status_code == 503

    # 2. Enforce 401/403 on missing or wrong tokens
    app = create_app(test_settings)
    with TestClient(app) as client:
        assert client.post("/api/v1/index/rebuild").status_code == 401
        assert (
            client.post("/api/v1/index/rebuild", headers={"X-Admin-Token": "wrong"}).status_code
            == 403
        )
        assert client.put("/api/v1/settings", json={"bm25_k1": 1.3}).status_code == 401
        assert client.get("/api/v1/crawl/jobs").status_code == 401
        assert client.delete("/api/v1/documents/1").status_code == 401


def test_sql_injection_xss_oversized_body_and_rate_limiting(test_settings: Settings) -> None:
    strict_settings = test_settings.model_copy(
        update={
            "max_request_body_bytes": 1024,
            "rate_limit_search_per_minute": 5,
        }
    )
    app = create_app(strict_settings)

    # Index XSS-laden HTML document directly via app container
    xss_page = parse_html_document(
        '<html><title><script>alert("xss")</script> Safe Title</title>'
        "<body><p><img src=x onerror=alert(1)> search payload here</p></body></html>",
        base_url="https://xss.example.org/test",
    )
    with app.state.container.db.session() as session:
        app.state.container.document_indexer.index_parsed_page(session, xss_page)

    with TestClient(app) as client:
        # SQL injection attempt in query & filter returns safe empty/error response, never 500
        sqli_res = client.get(
            "/api/v1/search",
            params={"q": "search' OR 1=1; DROP TABLE documents;--"},
        )
        assert sqli_res.status_code == 200
        assert "X-Content-Type-Options" in sqli_res.headers
        assert sqli_res.headers["X-Frame-Options"] == "DENY"

        bad_domain = client.get(
            "/api/v1/search",
            params={"q": "search", "domain": "example.com'; DROP TABLE documents;--"},
        )
        assert bad_domain.status_code == 400

        # XSS payload in title is stripped of <script> and returned as plain text segments
        xss_res = client.get("/api/v1/search", params={"q": "payload"})
        assert xss_res.status_code == 200
        title = xss_res.json()["results"][0]["title"]
        assert "<script>" not in title

        # Oversized body rejected with 413
        huge_payload = '{"seed_urls":["https://example.org/' + ("a" * 2048) + '"]}'
        big_res = client.post(
            "/api/v1/crawl/jobs",
            headers={
                "X-Admin-Token": "test-admin-secret-token",
                "Content-Type": "application/json",
            },
            content=huge_payload,
        )
        assert big_res.status_code == 413

        # Exceed rate limit (5 requests/min; we already hit /search 3 times above)
        statuses = [
            client.get("/api/v1/search", params={"q": "payload"}).status_code for _ in range(4)
        ]
        assert 429 in statuses
