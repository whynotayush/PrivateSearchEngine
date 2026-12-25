"""Targeted regression tests verifying security, crawler, parser, indexing, and retrieval fixes."""

from __future__ import annotations

import ipaddress
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import Settings
from app.crawler.fetcher import SafeHttpFetcher, _detect_charset, _parse_retry_after
from app.crawler.policies import CrawlPolicy
from app.crawler.robots import parse_robots_txt
from app.crawler.scheduler import CrawlerEngine
from app.crawler.url_normalizer import normalize_url
from app.database.models import CrawlAttempt, Document, DocumentEmbedding, Domain
from app.database.repositories import CrawlJobRepository, HistoryRepository
from app.database.session import DatabaseManager
from app.embeddings.embedding_generator import EmbeddingGenerator
from app.embeddings.model_manager import DeterministicNgramEmbeddingProvider, ModelManager
from app.embeddings.vector_store import VectorStore
from app.indexing.document_indexer import DocumentIndexer
from app.indexing.fts_index import SQLiteFTS5Index
from app.indexing.index_manager import IndexManager
from app.indexing.inverted_index import CustomInvertedIndex
from app.indexing.tokenizer import TextAnalyzer
from app.main import create_app
from app.parser.deduplication import compute_simhash
from app.parser.html_parser import parse_html_document
from app.parser.text_cleaner import clean_inline
from app.ranking.ranking_engine import RankingEngine, RankingWeights
from app.retrieval.keyword_retriever import (
    KeywordRetriever,
    SearchFilters,
    _domain_labels_match_query,
)
from app.retrieval.query_parser import parse_search_query
from app.security.network_safety import UnsafeTargetError, validate_url_syntax, validate_url_target


def test_network_safety_and_url_normalizer_hardening() -> None:
    for bad_url in (
        "http://example.org:0/",
        "http://0177.0.0.1/",
        "http://0x7f000001/",
        "http://2130706433/",
        "http://[fe80::1%25eth0]/",
        "http://192.88.99.1/",
        "http://user:pass@example.org/",
    ):
        with pytest.raises((UnsafeTargetError, ValueError)):
            validate_url_target(
                bad_url,
                allow_loopback=False,
                resolver=lambda _h, _p: [ipaddress.ip_address("93.184.216.34")],
            )

    # IDN host encodes cleanly to punycode ASCII
    _scheme, host, _port = validate_url_syntax("https://münchen.example/path")
    assert host.startswith("xn--")

    # Duplicate slashes collapsed and embedded creds rejected
    assert normalize_url("https://example.org//a///b/?utm_source=x&k=1") == (
        "https://example.org/a/b/?k=1"
    )
    with pytest.raises(ValueError, match="credentials"):
        normalize_url("https://alice:secret@example.org/")
    with pytest.raises(ValueError, match="Port"):
        normalize_url("https://example.org:0/")


def test_robots_bom_empty_allow_and_exact_product_token() -> None:
    raw = (
        "\ufeffUser-agent: MyBotExtra\nDisallow: /\n\nUser-agent: MyBot\nAllow:\nDisallow: /priv\n"
    )
    pol = parse_robots_txt(raw, "MyBot/1.0")
    assert pol.can_fetch("/public") is True
    assert pol.can_fetch("/priv/secret") is False


def test_fetcher_http_date_charset_and_ipv6_robots_redirect() -> None:
    future = datetime.now(UTC) + timedelta(seconds=5)
    delay = _parse_retry_after(format_datetime(future, usegmt=True))
    assert 0.5 <= delay <= 10.0

    resp_no_charset = httpx.Response(200, headers={"Content-Type": "text/html"})
    latin_html = b'<meta charset="iso-8859-1"><p>caf\xe9</p>'
    assert _detect_charset(resp_no_charset, latin_html).lower() == "iso-8859-1"

    seen_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        if request.url.path == "/robots.txt":
            return httpx.Response(302, headers={"Location": "/robots-actual.txt"})
        if request.url.path == "/robots-actual.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /x\n")
        return httpx.Response(404)

    async def _run() -> tuple[int, str]:
        async with SafeHttpFetcher(
            user_agent="TestBot/1.0",
            policy=CrawlPolicy(max_redirects=3, allow_loopback_in_tests=True),
            resolver=lambda _h, _p: [ipaddress.ip_address("93.184.216.34")],
            transport=httpx.MockTransport(handler),
        ) as fetcher:
            return await fetcher.fetch_robots_txt("http", "2001:4860:4860::8888", 8080)

    import asyncio

    status_code, text = asyncio.run(_run())
    assert status_code == 200
    assert "Disallow: /x" in text
    assert seen_urls[0] == "http://[2001:4860:4860::8888]:8080/robots.txt"


def test_scheduler_skips_5xx_robots_cache_and_discovers_sitemap(
    db_manager: DatabaseManager,
) -> None:
    calls: dict[str, int] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        calls[url] = calls.get(url, 0) + 1
        if url == "https://flaky.example.org/robots.txt":
            return httpx.Response(503, text="unavailable")
        if url == "https://flaky.example.org/":
            return httpx.Response(
                200,
                headers={"Content-Type": "text/html"},
                text="<html><title>Home</title><body><p>Welcome home content.</p></body></html>",
            )
        if url == "https://map.example.org/robots.txt":
            return httpx.Response(
                200,
                text="User-agent: *\nSitemap: https://map.example.org/sitemap.xml\n",
            )
        if url == "https://map.example.org/sitemap.xml":
            return httpx.Response(
                200,
                headers={"Content-Type": "application/xml"},
                text=(
                    '<?xml version="1.0" encoding="UTF-8"?>'
                    '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                    "<url><loc>https://map.example.org/from-sitemap</loc></url>"
                    "</urlset>"
                ),
            )
        if url in {"https://map.example.org/", "https://map.example.org/from-sitemap"}:
            return httpx.Response(
                200,
                headers={"Content-Type": "text/html"},
                text="<html><title>Page</title><body><p>Sitemap indexed article.</p></body></html>",
            )
        return httpx.Response(404)

    async def _run() -> list[str]:
        public_resolver = lambda _h, _p: [ipaddress.ip_address("93.184.216.34")]  # noqa: E731
        transport = httpx.MockTransport(handler)
        engine = CrawlerEngine(
            db=db_manager,
            user_agent="TestBot/1.0",
            policy=CrawlPolicy(max_depth=1, max_pages=10, default_delay_seconds=0.0),
            resolver=public_resolver,
            transport=transport,
        )
        with db_manager.session() as session:
            j1 = CrawlJobRepository(session).create_job(
                ["https://flaky.example.org/"], 0, 5, ["flaky.example.org"], []
            )
            j1_id = j1.id
            j2 = CrawlJobRepository(session).create_job(
                ["https://map.example.org/"], 1, 10, ["map.example.org"], []
            )
            j2_id = j2.id

        indexed_urls: list[str] = []

        async def _ingest(res: object, _dom_id: int) -> list[str]:
            url = res.normalized_final_url
            indexed_urls.append(str(url))
            return []

        await engine.run_job(j1_id, _ingest)
        await engine.run_job(j2_id, _ingest)
        return indexed_urls

    import asyncio

    urls = asyncio.run(_run())
    assert "https://map.example.org/from-sitemap" in urls

    with db_manager.session() as session:
        flaky_domain = session.scalar(select(Domain).where(Domain.host == "flaky.example.org"))
        assert flaky_domain is not None
        assert flaky_domain.robots_fetched_at is None


def test_scheduler_handles_ingest_failure_without_double_attempt_or_hang(
    db_manager: DatabaseManager,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(
            200,
            headers={"Content-Type": "text/html"},
            text="<html><title>Boom</title><body><p>Valid page body.</p></body></html>",
        )

    async def _run() -> int:
        engine = CrawlerEngine(
            db=db_manager,
            user_agent="TestBot/1.0",
            policy=CrawlPolicy(max_depth=0, max_pages=5, default_delay_seconds=0.0),
            resolver=lambda _h, _p: [ipaddress.ip_address("93.184.216.34")],
            transport=httpx.MockTransport(handler),
        )
        with db_manager.session() as session:
            job = CrawlJobRepository(session).create_job(
                ["https://err.example.org/"], 0, 5, ["err.example.org"], []
            )
            job_id = job.id

        async def _boom(_res: object, _dom_id: int) -> list[str]:
            raise RuntimeError("ingest exploded")

        await engine.run_job(job_id, _boom)
        return job_id

    import asyncio

    job_id = asyncio.run(_run())
    with db_manager.session() as session:
        attempts = list(
            session.scalars(select(CrawlAttempt).where(CrawlAttempt.crawl_job_id == job_id))
        )
        assert len(attempts) == 1
        assert attempts[0].status == "failed"
        assert "ingest exploded" in (attempts[0].error_message or "")


def test_parser_multi_article_base_href_pre_table_jsonld_and_unicode_simhash() -> None:
    html = """
    <html lang="en">
      <head>
        <base href="https://cdn.example.org/docs/" />
        <title><span>Parser</span> Guide</title>
        <link rel="canonical" href="guide?utm_source=feed" />
        <script type="application/ld+json">
          {
            "@context": "https://schema.org",
            "@graph": [
              {
                "@type": "Article",
                "author": ["Ada Lovelace"],
                "datePublished": "Tue, 01 Dec 2026 12:00:00 GMT"
              }
            ]
          }
        </script>
      </head>
      <body>
        <div class="ad-hoc article-header cookie-recipe modal-logic">
          <article>
            <h2>First Article</h2>
            <p>Alpha paragraph with substantial text about search architecture.</p>
          </article>
          <article>
            <h2>Second Article</h2>
            <p>Beta paragraph with substantial text about ranking algorithms.</p>
          </article>
          <pre>line one
line two</pre>
          <table><tr><td>Yes</td><td>Yes</td></tr></table>
        </div>
      </body>
    </html>
    """
    parsed = parse_html_document(html, base_url="https://example.org/index.html")
    assert parsed.title == "Parser Guide"
    assert parsed.canonical_url == "https://cdn.example.org/docs/guide"
    assert parsed.author == "Ada Lovelace"
    assert parsed.published_at is not None
    assert parsed.published_at.tzinfo == UTC
    assert "Alpha paragraph" in parsed.main_text
    assert "Beta paragraph" in parsed.main_text
    assert "line one\nline two" in parsed.main_text
    assert parsed.main_text.count("Yes") == 2

    assert clean_inline("check x<y and z>0 with <b>bold</b>") == "check x<y and z>0 with bold"
    assert compute_simhash("हिंदी खोज इंजन परीक्षण") != "0" * 16


def test_like_escape_raw_phrase_gap_duplicate_promotion_and_stale_embedding(
    db_manager: DatabaseManager,
    test_settings: Settings,
) -> None:
    analyzer = TextAnalyzer(enable_stemming=True, remove_stopwords=True)
    inv = CustomInvertedIndex(analyzer)
    fts = SQLiteFTS5Index()
    vector_store = VectorStore()
    indexer = DocumentIndexer(inverted_index=inv, fts_index=fts, vector_store=vector_store)
    manager = IndexManager(inverted_index=inv, fts_index=fts, vector_store=vector_store)
    engine = RankingEngine(RankingWeights())
    retriever = KeywordRetriever(inverted_index=inv, analyzer=analyzer, ranking_engine=engine)

    enabled = test_settings.model_copy(
        update={"embeddings_enabled": True, "embedding_provider": "hash_test"}
    )
    provider = DeterministicNgramEmbeddingProvider(model_name="m", model_version="1", dimensions=32)
    mm = ModelManager(enabled, custom_provider=provider)
    gen = EmbeddingGenerator(mm)

    with db_manager.session() as session:
        art_html = (
            "<html><title>Art</title><body><p>Use state of the art search engine.</p></body></html>"
        )
        d1 = indexer.index_parsed_page(
            session,
            parse_html_document(art_html, base_url="https://a.example.org/1"),
        )
        d2 = indexer.index_parsed_page(
            session,
            parse_html_document(art_html, base_url="https://a.example.org/2"),
        )
        d3 = indexer.index_parsed_page(
            session,
            parse_html_document(art_html, base_url="https://a.example.org/3"),
        )
        assert d2.is_duplicate_of_id == d1.id
        assert d3.is_duplicate_of_id == d1.id

        gen.ensure_document_embedding(session, d1)
        assert session.get(DocumentEmbedding, d1.id) is not None

        # LIKE wildcards must match literally, not all terms/history
        HistoryRepository(session).record_search(
            "bm25", "bm25", "keyword", 1, 1.0, {}, store_history=True
        )
        assert HistoryRepository(session).suggest_from_history("%") == []
        assert inv.suggest_terms(session, "%") == []
        assert inv.lookup_postings(session, set(), prefix_terms={"%"}) == {}

        # Raw stopword gap phrase verification
        assert (
            len(
                retriever.retrieve(
                    session, parse_search_query('"state of the art"', analyzer), SearchFilters()
                )
            )
            == 1
        )
        assert (
            retriever.retrieve(
                session, parse_search_query('"state art"', analyzer), SearchFilters()
            )
            == []
        )

        # Promote d2 when canonical d1 is deleted
        d1_id, d2_id, d3_id = d1.id, d2.id, d3.id
        assert manager.delete_document(session, d1_id) is True
        promoted = session.get(Document, d2_id)
        third = session.get(Document, d3_id)
        assert promoted is not None and promoted.is_duplicate_of_id is None
        assert third is not None and third.is_duplicate_of_id == d2_id
        report, fts_count = manager.verify_integrity(session)
        assert report.ok is True
        assert report.total_documents == 1
        assert fts_count == 1

        # Turning d3 content unique then back to duplicate removes stale embedding
        d3_unique = parse_html_document(
            "<html><title>Unique</title><body>"
            "<p>Completely distinct cryptography essay.</p></body></html>",
            base_url="https://a.example.org/3",
        )
        d3_updated = indexer.index_parsed_page(session, d3_unique)
        gen.ensure_document_embedding(session, d3_updated)
        assert session.get(DocumentEmbedding, d3_id) is not None

        d3_dup_again = parse_html_document(
            art_html,
            base_url="https://a.example.org/3",
        )
        indexer.index_parsed_page(session, d3_dup_again)
        assert session.get(DocumentEmbedding, d3_id) is None

        # VectorStore cache invalidation clears cached arrays cleanly
        vector_store._get_or_load_matrix(session, model_name="m", model_version="1", dimensions=32)
        vector_store.invalidate_cache()
        assert vector_store._cache_signature is None
        assert vector_store._cached_matrix is None

        # Verify numpy helper output works with mocked query vectors
        assert float(np.linalg.norm(provider.embed_texts(["test"])[0])) == pytest.approx(
            1.0, abs=1e-4
        )


def test_query_parser_boolean_precedence_strict_filters_and_domain_boost(
    db_manager: DatabaseManager,
) -> None:
    analyzer = TextAnalyzer(enable_stemming=True, remove_stopwords=True)
    natural = parse_search_query("rock and roll", analyzer)
    assert natural.has_explicit_and is False

    unbalanced = parse_search_query('"neural retrieval', analyzer)
    assert "neural" in unbalanced.all_positive_terms

    with pytest.raises(ValueError):
        parse_search_query("site:bad!host", analyzer)
    with pytest.raises(ValueError):
        parse_search_query("lang:12345", analyzer)

    assert _domain_labels_match_query("docs.python.org", "org") is False
    assert _domain_labels_match_query("docs.python.org", "python") is True

    inv = CustomInvertedIndex(analyzer)
    fts = SQLiteFTS5Index()
    indexer = DocumentIndexer(inverted_index=inv, fts_index=fts)
    retriever = KeywordRetriever(
        inverted_index=inv, analyzer=analyzer, ranking_engine=RankingEngine(RankingWeights())
    )

    with db_manager.session() as session:
        indexer.index_parsed_page(
            session,
            parse_html_document(
                "<html><title>A</title><body><h1>secret phrase</h1><p>alpha only</p></body></html>",
                base_url="https://one.example.org/a",
            ),
        )
        indexer.index_parsed_page(
            session,
            parse_html_document(
                "<html><title>BC</title><body><p>beta gamma combined</p></body></html>",
                base_url="https://two.example.org/bc",
            ),
        )
        indexer.index_parsed_page(
            session,
            parse_html_document(
                "<html><title>BOnly</title><body><p>beta alone</p></body></html>",
                base_url="https://three.example.org/b",
            ),
        )

        # Precedence: alpha OR (beta AND gamma) excludes "beta alone"
        prec_hits = retriever.retrieve(
            session, parse_search_query("alpha OR beta AND gamma", analyzer), SearchFilters()
        )
        assert {h.document.url for h in prec_hits} == {
            "https://one.example.org/a",
            "https://two.example.org/bc",
        }

        # Excluded phrase checks headings_text
        ex_hits = retriever.retrieve(
            session, parse_search_query('alpha -"secret phrase"', analyzer), SearchFilters()
        )
        assert ex_hits == []

        # Phrase OR term works cleanly
        ph_or = retriever.retrieve(
            session, parse_search_query('"beta gamma" OR alpha', analyzer), SearchFilters()
        )
        assert {h.document.url for h in ph_or} == {
            "https://one.example.org/a",
            "https://two.example.org/bc",
        }


def test_settings_toggle_and_cors_on_413_error(test_settings: Settings) -> None:
    updated_settings = test_settings.model_copy(
        update={
            "embeddings_enabled": True,
            "embedding_provider": "hash_test",
            "max_request_body_bytes": 128,
            "allowed_origins": ["http://127.0.0.1:5173"],
        }
    )
    app = create_app(updated_settings)
    admin_headers = {"X-Admin-Token": "test-admin-secret-token"}

    with TestClient(app) as client:
        # Runtime toggle disables embeddings immediately
        res_off = client.put(
            "/api/v1/settings",
            headers=admin_headers,
            json={"embeddings_enabled": False},
        )
        assert res_off.status_code == 200
        assert res_off.json()["embeddings_available"] is False

        # Oversized body triggers 413 WITH CORS headers
        big_body = "x" * 512
        res_413 = client.post(
            "/api/v1/crawl/jobs",
            headers={
                **admin_headers,
                "Origin": "http://127.0.0.1:5173",
                "Content-Type": "application/json",
            },
            content=f'{{"seed_urls":["https://example.org/{big_body}"]}}',
        )
        assert res_413.status_code == 413
        assert res_413.headers.get("access-control-allow-origin") == "http://127.0.0.1:5173"

        # Invalid inline filter returns HTTP 400
        res_400 = client.get("/api/v1/search", params={"q": "site:bad!host"})
        assert res_400.status_code == 400
