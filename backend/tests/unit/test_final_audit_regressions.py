"""Regression tests covering every verified finding from the adversarial final audit."""

from __future__ import annotations

import asyncio
import ipaddress
import sys
import time
import types
from pathlib import Path

import httpx
import pytest
from bs4 import BeautifulSoup
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from app.config import Settings
from app.crawler.fetcher import FetchError, SafeHttpFetcher
from app.crawler.policies import CrawlPolicy
from app.crawler.robots import parse_robots_txt
from app.crawler.scheduler import CrawlerEngine
from app.database.models import CrawlAttempt, Document, SearchHistory, SearchQuery
from app.database.repositories import CrawlJobRepository, HistoryRepository
from app.database.session import DatabaseManager
from app.embeddings.embedding_generator import EmbeddingGenerator
from app.embeddings.model_manager import DeterministicNgramEmbeddingProvider, ModelManager
from app.embeddings.onnx_provider import ONNXTransformerEmbeddingProvider
from app.embeddings.vector_store import VectorStore
from app.indexing.document_indexer import DocumentIndexer
from app.indexing.fts_index import SQLiteFTS5Index
from app.indexing.index_manager import IndexManager
from app.indexing.inverted_index import CustomInvertedIndex
from app.indexing.tokenizer import TextAnalyzer
from app.main import create_app
from app.parser.content_extractor import extract_content
from app.parser.html_parser import parse_html_document
from app.ranking.ranking_engine import RankingEngine, RankingWeights
from app.retrieval.hybrid_retriever import HybridRetriever
from app.retrieval.keyword_retriever import (
    KeywordRetriever,
    SearchFilters,
    passes_safe_search,
)
from app.retrieval.query_parser import parse_search_query
from app.retrieval.semantic_retriever import SemanticRetriever

_PUBLIC_RESOLVER = lambda _h, _p: [ipaddress.ip_address("93.184.216.34")]  # noqa: E731


async def test_redirect_respects_domain_policy() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == "https://allowed.example.org/go":
            return httpx.Response(302, headers={"Location": "https://blocked.example.org/secret"})
        return httpx.Response(200, headers={"Content-Type": "text/html"}, text="<p>Blocked</p>")

    policy = CrawlPolicy(
        allowed_domains=frozenset({"allowed.example.org"}),
        blocked_domains=frozenset({"blocked.example.org"}),
        max_retries=0,
    )
    async with SafeHttpFetcher(
        user_agent="PrivateSearchEngineBot/0.1",
        policy=policy,
        resolver=_PUBLIC_RESOLVER,
        transport=httpx.MockTransport(handler),
    ) as fetcher:
        with pytest.raises(FetchError) as exc_info:
            await fetcher.fetch_html("https://allowed.example.org/go")
    assert exc_info.value.error_code == "blocked_policy"


async def test_scheduler_waits_for_final_ingest_and_checks_redirect_robots_and_sitemaps(
    tmp_path: Path,
) -> None:
    db = DatabaseManager(Settings(database_url=f"sqlite:///{tmp_path / 'sched.db'}"))
    db.create_schema()
    fetched_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        fetched_urls.append(url)
        if url == "https://ok.example.org/robots.txt":
            return httpx.Response(
                200,
                headers={"Content-Type": "text/plain"},
                text=(
                    "User-agent: *\nDisallow: /secret\n"
                    "Sitemap: https://thirdparty.example.net/sitemap.xml\n"
                ),
            )
        if url == "https://ok.example.org/start":
            return httpx.Response(
                200,
                headers={"Content-Type": "text/html"},
                text="<html><title>Start</title><body><p>Hello world page.</p></body></html>",
            )
        if url == "https://ok.example.org/redir":
            return httpx.Response(302, headers={"Location": "https://ok.example.org/secret"})
        return httpx.Response(404, text="not found")

    policy = CrawlPolicy(max_depth=1, max_pages=1, default_delay_seconds=0.0, max_retries=0)
    engine = CrawlerEngine(
        db=db,
        user_agent="PrivateSearchEngineBot/0.1",
        policy=policy,
        resolver=_PUBLIC_RESOLVER,
        transport=httpx.MockTransport(handler),
    )
    with db.session() as session:
        job_id = (
            CrawlJobRepository(session)
            .create_job(
                seed_urls=["https://ok.example.org/start"],
                max_depth=1,
                max_pages=1,
                allowed_domains=[],
                blocked_domains=[],
            )
            .id
        )

    cancelled: list[bool] = []

    async def slow_ingest(_result: object, _domain_id: int) -> list[str]:
        try:
            await asyncio.sleep(0.05)
            return []
        except asyncio.CancelledError:
            cancelled.append(True)
            raise

    await engine.run_job(job_id, slow_ingest)
    with db.session() as session:
        job = CrawlJobRepository(session).get_job(job_id)
        assert job is not None
        assert job.status == "completed"
        assert job.pages_crawled == 1
        assert job.pages_indexed == 1
    assert cancelled == []
    assert not any("thirdparty.example.net" in u for u in fetched_urls)

    # Disallowed seed must NOT fetch robots-declared third-party sitemap;
    # redirect to disallowed path must be recorded as skipped_robots.
    fetched_urls.clear()
    with db.session() as session:
        job2_id = (
            CrawlJobRepository(session)
            .create_job(
                seed_urls=["https://ok.example.org/secret", "https://ok.example.org/redir"],
                max_depth=1,
                max_pages=5,
                allowed_domains=[],
                blocked_domains=[],
            )
            .id
        )
    await engine.run_job(job2_id, slow_ingest)
    assert not any("thirdparty.example.net" in u for u in fetched_urls)
    with db.session() as session:
        attempts = list(
            session.scalars(select(CrawlAttempt).where(CrawlAttempt.crawl_job_id == job2_id))
        )
    assert any(
        a.normalized_url == "https://ok.example.org/secret" and a.status == "skipped_robots"
        for a in attempts
    )
    db.dispose()


def test_robots_linear_time_glob_is_redos_safe() -> None:
    pattern = "/" + ("a*" * 20) + "b"
    policy = parse_robots_txt(f"User-agent: *\nDisallow: {pattern}\n", "PrivateSearchEngineBot/0.1")
    t0 = time.perf_counter()
    assert policy.can_fetch("https://example.org/" + ("a" * 24) + "c") is True
    elapsed = time.perf_counter() - t0
    assert elapsed < 0.05
    assert policy.can_fetch("https://example.org/" + ("a" * 24) + "b/sub") is False


def test_hybrid_rrf_respects_exclusions_and_vector_cache_invalidates_on_upsert(
    test_settings: Settings,
) -> None:
    db = DatabaseManager(test_settings)
    db.create_schema()
    analyzer = TextAnalyzer(enable_stemming=True)
    inv = CustomInvertedIndex(analyzer)
    fts = SQLiteFTS5Index()
    store = VectorStore()
    indexer = DocumentIndexer(inverted_index=inv, fts_index=fts, vector_store=store)
    provider = DeterministicNgramEmbeddingProvider()
    mm = ModelManager(
        test_settings.model_copy(
            update={"embeddings_enabled": True, "embedding_provider": "hash_test"}
        ),
        custom_provider=provider,
    )
    emb_gen = EmbeddingGenerator(mm)
    ranking = RankingEngine(RankingWeights())
    kw = KeywordRetriever(inverted_index=inv, analyzer=analyzer, ranking_engine=ranking)
    sem = SemanticRetriever(model_manager=mm, vector_store=store, ranking_engine=ranking)
    hybrid = HybridRetriever(
        keyword_retriever=kw, semantic_retriever=sem, model_manager=mm, ranking_engine=ranking
    )

    with db.session() as session:
        d1 = indexer.index_parsed_page(
            session,
            parse_html_document(
                "<html><title>Python</title><body><p>Python Java systems guide.</p></body></html>",
                base_url="https://h.example.org/pj",
            ),
        )
        d2 = indexer.index_parsed_page(
            session,
            parse_html_document(
                "<html><title>Python Only</title>"
                "<body><p>Pure Python search engine.</p></body></html>",
                base_url="https://h.example.org/py",
            ),
        )
        emb_gen.reindex_all(session)

        # Hybrid negative exclusion must not resurrect d1 via semantic recall
        hits, eff_mode = hybrid.retrieve(
            session,
            parsed_query=parse_search_query("python -java", analyzer),
            filters=SearchFilters(),
            mode="hybrid",
        )
        assert eff_mode in {"hybrid", "keyword"}
        assert {h.document.url for h in hits} == {"https://h.example.org/py"}

        # Warm cache, update d1 embedding without calling store.invalidate_cache()
        q_vec = provider.embed_texts(["python java"])[0]
        before = store.search_similar(
            session,
            query_vector=q_vec,
            model_name=provider.model_name,
            model_version=provider.model_version,
        )
        before_d1 = next(m.similarity for m in before if m.document_id == d1.id)

        d1.main_text = "Bananas apples citrus orchard harvest."
        d1.title = "Fruit"
        d1.content_hash = "new-hash-fruit"
        session.flush()
        assert emb_gen.ensure_document_embedding(session, d1, force=True) is True
        after = store.search_similar(
            session,
            query_vector=q_vec,
            model_name=provider.model_name,
            model_version=provider.model_version,
        )
        after_d1 = next((m.similarity for m in after if m.document_id == d1.id), 0.0)
        assert after_d1 < before_d1
        assert d2.id > 0
    db.dispose()


def test_onnx_provider_resets_state_when_probe_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "model.onnx").write_bytes(b"fake")
    (tmp_path / "vocab.txt").write_text("[PAD]\n[UNK]\n[CLS]\n[SEP]\nhello\n", encoding="utf-8")

    class _FakeOutput:
        shape = ("batch", "seq", "dynamic")

    class _FakeSession:
        def __init__(self, *_a: object, **_k: object) -> None:
            pass

        def get_outputs(self) -> list[_FakeOutput]:
            return [_FakeOutput()]

        def get_inputs(self) -> list[object]:
            return []

        def run(self, *_a: object, **_k: object) -> list[object]:
            raise RuntimeError("boom during probe")

    fake_ort = types.ModuleType("onnxruntime")
    fake_ort.InferenceSession = _FakeSession  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "onnxruntime", fake_ort)

    provider = ONNXTransformerEmbeddingProvider(
        model_name="bge-test", model_version="1", model_dir=tmp_path
    )
    assert provider.is_available() is False
    assert provider.is_available() is False
    assert provider.dimensions == 0
    assert provider._session is None


def test_privacy_history_safe_search_reparenting_inline_html_and_fts_verify(
    tmp_path: Path,
) -> None:
    db = DatabaseManager(Settings(database_url=f"sqlite:///{tmp_path / 'misc.db'}"))
    db.create_schema()
    analyzer = TextAnalyzer(enable_stemming=True)
    inv = CustomInvertedIndex(analyzer)
    fts = SQLiteFTS5Index()
    indexer = DocumentIndexer(inverted_index=inv, fts_index=fts)
    manager = IndexManager(inverted_index=inv, fts_index=fts)

    with db.session() as session:
        hrepo = HistoryRepository(session)
        hrepo.record_search("secret query", "secret queri", "keyword", 0, 1.0, {}, False)
        assert list(session.scalars(select(SearchQuery))) == []

        hrepo.record_search("saved query", "saved queri", "keyword", 1, 1.0, {}, True)
        assert hrepo.clear_all() == 1
        assert list(session.scalars(select(SearchHistory))) == []
        assert list(session.scalars(select(SearchQuery))) == []

        # Canonical doc re-indexed into duplicate reparents children to new canonical
        a = indexer.index_parsed_page(
            session,
            parse_html_document(
                "<html><title>Alpha</title>"
                "<body><p>Alpha unique document text here.</p></body></html>",
                base_url="https://d.example.org/a",
            ),
        )
        b = indexer.index_parsed_page(
            session,
            parse_html_document(
                "<html><title>Beta</title>"
                "<body><p>Beta completely different body text.</p></body></html>",
                base_url="https://d.example.org/b",
            ),
        )
        c = indexer.index_parsed_page(
            session,
            parse_html_document(
                "<html><title>Beta</title>"
                "<body><p>Beta completely different body text.</p></body></html>",
                base_url="https://d.example.org/c",
            ),
        )
        assert c.is_duplicate_of_id == b.id

        # Now b changes content to match a -> c must reparent to a
        indexer.index_parsed_page(
            session,
            parse_html_document(
                "<html><title>Alpha</title>"
                "<body><p>Alpha unique document text here.</p></body></html>",
                base_url="https://d.example.org/b",
            ),
        )
        session.refresh(b)
        session.refresh(c)
        assert b.is_duplicate_of_id == a.id
        assert c.is_duplicate_of_id == a.id

        # FTS5 ID set mismatch (same row count) must fail verify_integrity
        session.execute(
            text("UPDATE documents_fts SET doc_id = 99999 WHERE doc_id = :id"),
            {"id": a.id},
        )
        report, _ = manager.verify_integrity(session)
        assert report.ok is False
        assert any("ID set mismatch" in issue for issue in report.issues)

    # Safe search catches punctuation/underscore/query delimiters
    for url, title in [
        ("https://ok.org/page", "Casino!"),
        ("https://ok.org/page", "(NSFW) pic"),
        ("https://ok.org/?tag=porn&id=1", "Normal"),
        ("https://ok.org/my_nsfw_post", "Normal"),
    ]:
        doc = Document(url=url, title=title)
        assert passes_safe_search(doc, "ok.org", "strict") is False

    # Inline anchor + formatting stays joined in one prose block
    soup = BeautifulSoup(
        "<body><div><a href='/x'>Intro</a> text <b>bold</b> words</div></body>", "lxml"
    )
    extracted = extract_content(soup, "https://example.org/")
    assert extracted.main_text == "Intro text bold words"
    db.dispose()


def test_security_headers_and_rate_limit_before_body(test_settings: Settings) -> None:
    app = create_app(
        test_settings.model_copy(
            update={"rate_limit_admin_per_minute": 1, "max_request_body_bytes": 64}
        )
    )
    with TestClient(app) as client:
        h = client.get("/api/v1/health")
        assert h.headers.get("permissions-policy") == "camera=(), microphone=(), geolocation=()"

        r1 = client.post("/api/v1/crawl/jobs", content=b"x" * 16)
        assert r1.status_code in {401, 403, 422}
        # Second admin request exceeds rate limit BEFORE body size check (returns 429, not 413)
        r2 = client.post("/api/v1/crawl/jobs", content=b"x" * 512)
        assert r2.status_code == 429


def test_fts5vocab_suggest_prefix_stem_fallback_and_validation(
    test_settings: Settings,
) -> None:
    from app.parser.metadata_extractor import extract_metadata
    from app.security.validation import validate_domain_filter

    # IPv4 & IDN punycode TLDs are accepted
    assert validate_domain_filter("127.0.0.1") == "127.0.0.1"
    assert validate_domain_filter("example.xn--p1ai") == "example.xn--p1ai"

    # Metadata <h1> fallback skips <nav>/<footer> headings
    soup = BeautifulSoup(
        "<body><nav><h1>Site Nav</h1></nav><main><h1>Real Article Title</h1></main></body>",
        "lxml",
    )
    assert extract_metadata(soup, "https://example.org/").title == "Real Article Title"

    app = create_app(test_settings)
    admin_headers = {"X-Admin-Token": "test-admin-secret-token"}
    with app.state.container.db.session() as session:
        app.state.container.document_indexer.index_parsed_page(
            session,
            parse_html_document(
                "<html><title>Database Internals</title>"
                "<body><p>Modern database engines optimize storage and queries.</p></body></html>",
                base_url="https://127.0.0.1/db",
            ),
        )

    with TestClient(app) as client:
        # Unstemmed FTS5 vocab suggests "database" (not stemmed "databas")
        sug = client.get("/api/v1/suggest", params={"q": "datab"})
        assert sug.status_code == 200
        items = [s["text"] for s in sug.json()["suggestions"]]
        assert "database" in items

        # Prefix search "database*" matches stemmed index via fallback
        res = client.get("/api/v1/search", params={"q": "database*"})
        assert res.status_code == 200
        assert res.json()["total_results"] == 1

        # site:127.0.0.1 works cleanly
        site_res = client.get("/api/v1/search", params={"q": "site:127.0.0.1 database"})
        assert site_res.status_code == 200
        assert site_res.json()["total_results"] == 1

        # Crawl route guards run_immediately > 50 and invalid allowed_domains
        bad_sync = client.post(
            "/api/v1/crawl/jobs",
            headers=admin_headers,
            json={
                "seed_urls": ["https://example.org/"],
                "max_pages": 60,
                "run_immediately": True,
            },
        )
        assert bad_sync.status_code == 400

        bad_dom = client.post(
            "/api/v1/crawl/jobs",
            headers=admin_headers,
            json={
                "seed_urls": ["https://example.org/"],
                "allowed_domains": ["bad!domain"],
            },
        )
        assert bad_dom.status_code == 400

        # Whitespace-only embedding model name is rejected (422)
        bad_model = client.put(
            "/api/v1/settings",
            headers=admin_headers,
            json={"embedding_model_name": "   "},
        )
        assert bad_model.status_code == 422
