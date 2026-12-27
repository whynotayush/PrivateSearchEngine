"""Unit and integration tests for v0.5.0 features."""

from __future__ import annotations

import ipaddress
import math
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.crawler.feed_parser import discover_feed_urls, parse_feed_xml
from app.crawler.js_renderer import IsolatedJsRendererClient, looks_like_js_shell
from app.crawler.policies import CrawlPolicy
from app.crawler.queue_backend import PersistentSQLQueue, RedisListQueue
from app.crawler.scheduler import CrawlerEngine
from app.database.models import CrawlQueueItem
from app.database.repositories import CrawlJobRepository
from app.database.session import DatabaseManager
from app.embeddings.pgvector_store import format_pgvector_literal
from app.indexing.document_indexer import DocumentIndexer
from app.indexing.fts_index import SQLiteFTS5Index
from app.indexing.inverted_index import CustomInvertedIndex
from app.indexing.tokenizer import TextAnalyzer
from app.main import create_app
from app.parser.html_parser import parse_html_document
from app.security.rate_limiting import RedisRateLimitStore


class _FakeRedis:
    """Minimal in-memory Redis subset supporting LMOVE, LREM, ZSET pipeline."""

    def __init__(self) -> None:
        self.lists: dict[str, list[str]] = {}
        self.zsets: dict[str, dict[str, float]] = {}

    def rpush(self, key: str, value: str) -> int:
        self.lists.setdefault(key, []).append(value)
        return len(self.lists[key])

    def lmove(self, src: str, dst: str, where_from: str, where_to: str) -> str | None:
        items = self.lists.get(src, [])
        if not items:
            return None
        val = items.pop(0) if where_from == "LEFT" else items.pop()
        target = self.lists.setdefault(dst, [])
        if where_to == "LEFT":
            target.insert(0, val)
        else:
            target.append(val)
        return val

    def lrem(self, key: str, count: int, value: str) -> int:
        items = self.lists.get(key, [])
        removed = 0
        new_items: list[str] = []
        for item in items:
            if item == value and (count == 0 or removed < count):
                removed += 1
            else:
                new_items.append(item)
        self.lists[key] = new_items
        return removed

    def lrange(self, key: str, start: int, end: int) -> list[str]:
        items = self.lists.get(key, [])
        return items[start:] if end == -1 else items[start : end + 1]

    def llen(self, key: str) -> int:
        return len(self.lists.get(key, []))

    def zrange(
        self, key: str, start: int, end: int, withscores: bool = False
    ) -> list[tuple[str, float]] | list[str]:
        entries = sorted(self.zsets.get(key, {}).items(), key=lambda kv: kv[1])
        sliced = entries[start:] if end == -1 else entries[start : end + 1]
        return sliced if withscores else [k for k, _ in sliced]

    def scan_iter(self, match: str) -> list[str]:
        prefix = match.rstrip("*")
        return [k for k in self.zsets if k.startswith(prefix)]

    def delete(self, *keys: str) -> int:
        deleted = 0
        for key in keys:
            if key in self.zsets:
                del self.zsets[key]
                deleted += 1
        return deleted

    def pipeline(self) -> _FakePipeline:
        return _FakePipeline(self)


class _FakePipeline:
    def __init__(self, redis_store: _FakeRedis) -> None:
        self._r = redis_store
        self._ops: list[Any] = []

    def zremrangebyscore(self, key: str, min_score: float, max_score: float) -> _FakePipeline:
        def _op() -> int:
            z = self._r.zsets.get(key, {})
            drop = [k for k, v in z.items() if min_score <= v <= max_score]
            for k in drop:
                del z[k]
            return len(drop)

        self._ops.append(_op)
        return self

    def zcard(self, key: str) -> _FakePipeline:
        self._ops.append(lambda: len(self._r.zsets.get(key, {})))
        return self

    def zadd(self, key: str, mapping: dict[str, float]) -> _FakePipeline:
        def _op() -> int:
            z = self._r.zsets.setdefault(key, {})
            z.update(mapping)
            return len(mapping)

        self._ops.append(_op)
        return self

    def expire(self, key: str, ttl: int) -> _FakePipeline:  # noqa: ARG002
        self._ops.append(lambda: True)
        return self

    def execute(self) -> list[Any]:
        return [op() for op in self._ops]


def test_persistent_sql_queue_atomic_claim_and_stale_requeue() -> None:
    settings = Settings(database_url="sqlite:///:memory:")
    db = DatabaseManager(settings)
    db.create_schema()
    with db.session() as session:
        q = PersistentSQLQueue(session)
        t1 = q.enqueue(url="https://a.example/1", normalized_url="https://a.example/1", depth=0)
        t2 = q.enqueue(url="https://a.example/2", normalized_url="https://a.example/2", depth=1)
        assert q.pending_count() == 2

        c1 = q.claim_next(worker_id="w1")
        assert c1 is not None and c1.task_id == t1
        assert q.pending_count() == 1
        assert q.claimed_count() == 1

        # Simulate stale worker crash
        row = session.get(CrawlQueueItem, int(t1))
        assert row is not None
        stale_ts = datetime.now(UTC) - timedelta(seconds=600)
        row.heartbeat_at = stale_ts
        row.updated_at = stale_ts
        session.flush()

        assert q.requeue_stale(max_age_seconds=300) == 1
        assert q.pending_count() == 2
        assert q.claimed_count() == 0
        # v0.7.0 applies exponential backoff on stale worker recovery to prevent crash loops
        session.refresh(row)
        assert row.available_at is not None
        assert row.available_at.replace(tzinfo=UTC) > datetime.now(UTC) - timedelta(seconds=1)
        row.available_at = datetime.now(UTC) - timedelta(seconds=1)
        session.flush()

        c_again = q.claim_next(worker_id="w2")
        assert c_again is not None and c_again.task_id == t1
        q.mark_done(t1)
        c2 = q.claim_next(worker_id="w2")
        assert c2 is not None and c2.task_id == t2
        q.mark_failed(t2, "timeout")
        assert q.pending_count() == 0
        assert q.claimed_count() == 0
    db.dispose()


def test_redis_list_queue_reliable_lmove_and_recovery() -> None:
    fake = _FakeRedis()
    q = RedisListQueue(client=fake, queue_key="pse:testq")
    t1 = q.enqueue(url="https://a.example/1", normalized_url="https://a.example/1")
    t2 = q.enqueue(url="https://a.example/2", normalized_url="https://a.example/2")
    assert q.pending_count() == 2

    c1 = q.claim_next(worker_id="w1")
    assert c1 is not None and c1.task_id == t1
    assert q.pending_count() == 1
    assert q.processing_count() == 1

    # Requeue simulates crash recovery
    assert q.requeue_processing() == 1
    assert q.pending_count() == 2
    assert q.processing_count() == 0

    c1b = q.claim_next(worker_id="w2")
    assert c1b is not None and c1b.task_id == t1
    q.mark_done(t1)
    assert q.processing_count() == 0

    c2 = q.claim_next(worker_id="w2")
    assert c2 is not None and c2.task_id == t2
    q.mark_failed(t2, "503")
    assert q.processing_count() == 0
    assert fake.llen(q.dlq_key) == 1


def test_redis_rate_limit_store_enforces_quota_and_resets() -> None:
    fake = _FakeRedis()
    rl = RedisRateLimitStore(client=fake, window_seconds=60, key_prefix="pse:testrl")
    assert rl.check("127.0.0.1", "public", 2)[0] is True
    assert rl.check("127.0.0.1", "public", 2)[0] is True
    allowed, retry_after = rl.check("127.0.0.1", "public", 2)
    assert allowed is False
    assert retry_after >= 1
    rl.reset()
    assert rl.check("127.0.0.1", "public", 2)[0] is True


def test_feed_discovery_rss_atom_and_xxe_safety() -> None:
    html = """
    <html><head>
      <link rel="alternate" type="application/rss+xml" href="/feed.xml" />
      <link rel="alternate" type="application/atom+xml" href="https://example.org/atom.xml" />
      <link rel="alternate" type="text/html" href="/ignored" />
    </head><body>ok</body></html>
    """
    assert discover_feed_urls(html, base_url="https://example.org/blog/") == [
        "https://example.org/feed.xml",
        "https://example.org/atom.xml",
    ]

    rss = """<?xml version="1.0"?>
    <!DOCTYPE foo [ <!ENTITY xxe SYSTEM "file:///etc/passwd"> ]>
    <rss version="2.0"><channel>
      <item><title>&xxe;</title><link>https://example.org/post-1</link></item>
      <item><title>bad</title><link>javascript:alert(1)</link></item>
    </channel></rss>"""
    parsed_rss = parse_feed_xml(rss)
    assert parsed_rss.feed_type == "rss"
    assert parsed_rss.entry_urls == ("https://example.org/post-1",)

    atom = """<?xml version="1.0"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <entry><link rel="alternate" href="https://example.org/atom-1" /></entry>
    </feed>"""
    parsed_atom = parse_feed_xml(atom)
    assert parsed_atom.feed_type == "atom"
    assert parsed_atom.entry_urls == ("https://example.org/atom-1",)


def test_pgvector_literal_formatting_and_validation() -> None:
    assert format_pgvector_literal([0.5, -1.25]) == "[0.50000000,-1.25000000]"
    with pytest.raises(ValueError):
        format_pgvector_literal([])
    with pytest.raises(ValueError):
        format_pgvector_literal([math.nan, 0.1])


async def test_crawler_js_renderer_and_feed_discovery_integration() -> None:
    spa_shell = '<html><head><link rel="alternate" type="application/rss+xml" href="/feed.xml" /></head><body><div id="root"></div><script src="/app.js"></script></body></html>'  # noqa: E501
    assert looks_like_js_shell(spa_shell) is True
    assert looks_like_js_shell("<html><body><p>" + "hello " * 40 + "</p></body></html>") is False

    rendered_html = (
        "<html><head><title>Rendered SPA</title>"
        '<link rel="alternate" type="application/rss+xml" href="/feed.xml" /></head>'
        "<body><h1>Rendered Heading</h1><p>Hydrated article body content.</p></body></html>"
    )
    rss_body = (
        '<rss version="2.0"><channel>'
        "<item><link>http://spa.test/from-feed</link></item>"
        "</channel></rss>"
    )

    def site_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /\n")
        if request.url.path == "/sitemap.xml":
            return httpx.Response(404)
        if request.url.path == "/feed.xml":
            return httpx.Response(
                200, text=rss_body, headers={"content-type": "application/rss+xml"}
            )
        if request.url.path == "/from-feed":
            return httpx.Response(
                200,
                text="<html><head><title>Feed Post</title></head><body><p>From RSS.</p></body></html>",  # noqa: E501
                headers={"content-type": "text/html"},
            )
        return httpx.Response(200, text=spa_shell, headers={"content-type": "text/html"})

    def renderer_handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/render"
        return httpx.Response(200, text=rendered_html, headers={"content-type": "text/html"})

    settings = Settings(database_url="sqlite:///:memory:")
    db = DatabaseManager(settings)
    db.create_schema()
    with db.session() as session:
        job = CrawlJobRepository(session).create_job(
            seed_urls=["http://spa.test/"],
            max_depth=1,
            max_pages=5,
            allowed_domains=["spa.test"],
            blocked_domains=[],
        )
        job_id = job.id

    renderer = IsolatedJsRendererClient(
        "http://renderer.local",
        allow_loopback_in_tests=True,
        resolver=lambda _h, _p: [ipaddress.ip_address("127.0.0.1")],
        transport=httpx.MockTransport(renderer_handler),
    )
    engine = CrawlerEngine(
        db=db,
        user_agent="TestBot/1.0",
        policy=CrawlPolicy(
            max_depth=1,
            max_pages=5,
            default_delay_seconds=0.0,
            allow_loopback_in_tests=True,
            allowed_domains=frozenset({"spa.test"}),
        ),
        resolver=lambda _h, _p: [ipaddress.ip_address("127.0.0.1")],
        transport=httpx.MockTransport(site_handler),
        js_renderer=renderer,
    )

    seen_titles: list[str] = []

    async def ingest(fetch_res: Any, _domain_id: int) -> list[str]:
        parsed = parse_html_document(fetch_res.html, base_url=fetch_res.final_url)
        seen_titles.append(parsed.title)
        return list(parsed.links)

    await engine.run_job(job_id, ingest)
    assert "Rendered SPA" in seen_titles
    assert "Feed Post" in seen_titles
    db.dispose()


def test_field_operators_and_domain_diversity_search_api() -> None:
    settings = Settings(database_url="sqlite:///:memory:", store_search_history=False)
    app = create_app(settings=settings)
    container = app.state.container
    analyzer = TextAnalyzer(enable_stemming=True)
    indexer = DocumentIndexer(
        inverted_index=CustomInvertedIndex(analyzer),
        fts_index=SQLiteFTS5Index(),
    )
    pages = [
        (
            "https://alpha.example.org/docs/bm25-intro",
            "BM25 Intro Guide",
            "Search ranking uses term frequency and inverse document frequency.",
        ),
        (
            "https://alpha.example.org/blog/bm25-deep",
            "Deep Dive Ranking",
            "Search ranking notes about bm25 normalization and saturation.",
        ),
        (
            "https://beta.example.net/reference/search",
            "Search Reference Manual",
            "Search ranking reference covering vector similarity and bm25.",
        ),
    ]
    with container.db.session() as session:
        for url, title, body in pages:
            html = f"<html><head><title>{title}</title></head><body><h1>{title}</h1><p>{body}</p></body></html>"  # noqa: E501
            indexer.index_parsed_page(session, parse_html_document(html, base_url=url))

    client = TestClient(app)

    r_title = client.get("/api/v1/search", params={"q": 'intitle:"bm25 intro"'})
    assert r_title.status_code == 200
    assert [r["url"] for r in r_title.json()["results"]] == [
        "https://alpha.example.org/docs/bm25-intro"
    ]

    r_url = client.get("/api/v1/search", params={"q": "inurl:reference search"})
    assert r_url.status_code == 200
    assert [r["domain"] for r in r_url.json()["results"]] == ["beta.example.net"]

    r_ex = client.get("/api/v1/search", params={"q": "search -site:alpha.example.org"})
    assert r_ex.status_code == 200
    assert [r["domain"] for r in r_ex.json()["results"]] == ["beta.example.net"]

    r_div = client.get("/api/v1/search", params={"q": "search", "max_per_domain": 1})
    assert r_div.status_code == 200
    payload = r_div.json()
    assert payload["total_results"] == 2
    assert payload["collapsed_count"] == 1
    assert len({r["domain"] for r in payload["results"]}) == 2
