"""Unit tests for URL normalization, robots.txt parsing, policies, and frontier."""

from __future__ import annotations

import ipaddress

import httpx
import pytest

from app.crawler.fetcher import FetchError, SafeHttpFetcher
from app.crawler.policies import CrawlPolicy, is_content_type_supported, is_domain_permitted
from app.crawler.robots import parse_robots_txt
from app.crawler.url_frontier import UrlFrontier
from app.crawler.url_normalizer import normalize_url


def test_url_normalization_canonical_rules() -> None:
    assert normalize_url("HTTPS://Example.COM:443/a/b/../c/?b=2&utm_source=x&a=1#frag") == (
        "https://example.com/a/c/?a=1&b=2"
    )
    assert normalize_url("https://example.com/a/b/../c?utm_medium=y") == ("https://example.com/a/c")
    assert normalize_url("http://example.com:80") == "http://example.com/"
    assert normalize_url("/docs/guide.html", base_url="https://example.com/base/index.html") == (
        "https://example.com/docs/guide.html"
    )
    assert normalize_url("https://münchen.de/Path") == "https://xn--mnchen-3ya.de/Path"


def test_robots_txt_parser_specificity_and_delay() -> None:
    robots_txt = """
    User-agent: *
    Disallow: /private/
    Allow: /private/public-page
    Crawl-delay: 2.5
    Sitemap: https://example.com/sitemap.xml

    User-agent: PrivateSearchEngineBot
    Disallow: /admin/
    Allow: /
    Crawl-delay: 0.5
    """
    policy = parse_robots_txt(robots_txt, "PrivateSearchEngineBot/0.1")
    assert policy.can_fetch("/index.html") is True
    assert policy.can_fetch("/private/secret") is True  # specific bot overrides wildcard
    assert policy.can_fetch("/admin/panel") is False
    assert policy.crawl_delay == 0.5
    assert policy.sitemaps == ["https://example.com/sitemap.xml"]

    wildcard_policy = parse_robots_txt(robots_txt, "OtherBot/1.0")
    assert wildcard_policy.can_fetch("/private/secret") is False
    assert wildcard_policy.can_fetch("/private/public-page") is True
    assert wildcard_policy.crawl_delay == 2.5


def test_domain_and_content_type_policies() -> None:
    policy = CrawlPolicy(
        allowed_domains=frozenset({"example.org"}),
        blocked_domains=frozenset({"ads.example.org"}),
    )
    assert is_domain_permitted("example.org", policy) is True
    assert is_domain_permitted("docs.example.org", policy) is True
    assert is_domain_permitted("ads.example.org", policy) is False
    assert is_domain_permitted("other.com", policy) is False

    assert is_content_type_supported("text/html; charset=utf-8") is True
    assert is_content_type_supported("application/xhtml+xml") is True
    assert is_content_type_supported("application/pdf") is False


def test_url_frontier_deduplication_depth_and_politeness() -> None:
    frontier = UrlFrontier(max_depth=1, max_per_domain_concurrency=1)
    assert frontier.enqueue("https://example.org/", "https://example.org/", depth=0) is True
    assert frontier.enqueue("https://example.org/", "https://example.org/", depth=0) is False
    assert frontier.enqueue("https://example.org/deep", "https://example.org/deep", depth=2) is (
        False
    )
    assert frontier.enqueue("https://example.org/p1", "https://example.org/p1", depth=1) is True

    item1, wait1 = frontier.pop_ready(now=100.0)
    assert item1 is not None
    assert wait1 == 0.0
    assert item1.normalized_url == "https://example.org/"

    # While active on example.org, second URL for same host must wait
    item2, wait2 = frontier.pop_ready(now=100.0)
    assert item2 is None
    assert wait2 > 0.0

    frontier.release_host("example.org", delay_seconds=1.5, now=100.0)
    item_blocked, wait3 = frontier.pop_ready(now=100.5)
    assert item_blocked is None
    assert pytest.approx(wait3, abs=0.05) == 1.0

    item_ready, wait4 = frontier.pop_ready(now=102.0)
    assert item_ready is not None
    assert item_ready.normalized_url == "https://example.org/p1"
    assert wait4 == 0.0


@pytest.mark.asyncio
async def test_fetcher_handles_429_retry_and_redirects() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if str(request.url) == "https://example.org/start":
            return httpx.Response(302, headers={"Location": "/target"})
        if calls == 2:
            return httpx.Response(429, headers={"Retry-After": "0.5"})
        return httpx.Response(
            200,
            headers={"Content-Type": "text/html; charset=utf-8"},
            text=(
                "<html><head><title>Fetched</title></head>"
                "<body><main><p>Hello World</p></main></body></html>"
            ),
        )

    transport = httpx.MockTransport(handler)
    policy = CrawlPolicy(max_retries=1, max_redirects=3, default_delay_seconds=0.0)
    public_resolver = lambda _h, _p: [ipaddress.ip_address("93.184.216.34")]  # noqa: E731

    async with SafeHttpFetcher(
        user_agent="PrivateSearchEngineBot/0.1",
        policy=policy,
        resolver=public_resolver,
        transport=transport,
    ) as fetcher:
        res = await fetcher.fetch_html("https://example.org/start")
        assert res.status_code == 200
        assert res.normalized_final_url == "https://example.org/target"
        assert res.redirect_chain == ("https://example.org/target",)
        assert "Hello World" in res.html


@pytest.mark.asyncio
async def test_fetcher_rejects_access_restricted_403() -> None:
    transport = httpx.MockTransport(lambda _r: httpx.Response(403, text="Forbidden"))
    policy = CrawlPolicy(max_retries=0)
    public_resolver = lambda _h, _p: [ipaddress.ip_address("93.184.216.34")]  # noqa: E731

    async with SafeHttpFetcher(
        user_agent="PrivateSearchEngineBot/0.1",
        policy=policy,
        resolver=public_resolver,
        transport=transport,
    ) as fetcher:
        with pytest.raises(FetchError) as exc_info:
            await fetcher.fetch_html("https://example.org/private")
        assert exc_info.value.error_code == "access_restricted"
