"""Unit and integration tests for v0.2.0 features: BM25F, PageRank, 304, spellcheck, export."""

from __future__ import annotations

import ipaddress

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.crawler.fetcher import SafeHttpFetcher
from app.crawler.policies import CrawlPolicy
from app.crawler.scheduler import CrawlerEngine
from app.database.models import CrawlAttempt, Document
from app.database.repositories import CrawlJobRepository
from app.database.session import DatabaseManager
from app.indexing.document_indexer import DocumentIndexer
from app.indexing.fts_index import SQLiteFTS5Index
from app.indexing.inverted_index import CustomInvertedIndex
from app.indexing.tokenizer import TextAnalyzer
from app.main import create_app
from app.parser.html_parser import parse_html_document
from app.ranking.bm25 import BM25Scorer
from app.ranking.pagerank import compute_pagerank_scores, rebuild_link_graph_and_pagerank
from app.retrieval.spellcheck import damerau_levenshtein_distance, suggest_did_you_mean

_PUBLIC_RESOLVER = lambda _h, _p: [ipaddress.ip_address("93.184.216.34")]  # noqa: E731


def test_bm25f_boosts_title_and_headings_over_body_only() -> None:
    scorer = BM25Scorer(k1=1.2, b=0.75)
    body_only = scorer.score_term_bm25f(
        term="rank",
        tf=1,
        df=2,
        doc_length=100,
        avg_doc_length=100.0,
        total_documents=10,
    )
    title_match = scorer.score_term_bm25f(
        term="rank",
        tf=1,
        df=2,
        doc_length=100,
        avg_doc_length=100.0,
        total_documents=10,
        title_tf=1,
        title_length=3,
        avg_title_length=4.0,
    )
    assert title_match.bm25_component > body_only.bm25_component


def test_pagerank_convergence_and_dangling_nodes() -> None:
    # Hub 1 and 2 both link to Authority 3 (dangling node); 3 must score highest.
    scores, iters, converged, max_raw = compute_pagerank_scores(
        [1, 2, 3], [(1, 3), (2, 3)], damping=0.85, tolerance=1e-7
    )
    assert converged is True
    assert iters >= 1
    assert max_raw > 0.0
    assert scores[3] == pytest.approx(1.0, abs=1e-6)
    assert scores[1] < scores[3]
    assert scores[2] == pytest.approx(scores[1], abs=1e-6)


async def test_conditional_recrawl_304_and_proactive_sitemap(test_settings: Settings) -> None:
    db = DatabaseManager(test_settings)
    db.create_schema()
    seen_if_none_match: list[str | None] = []
    hits = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal hits
        url = str(request.url)
        if url == "https://inc.example.org/robots.txt":
            return httpx.Response(
                200, headers={"Content-Type": "text/plain"}, text="User-agent: *\n"
            )
        if url == "https://inc.example.org/sitemap.xml":
            return httpx.Response(
                200,
                headers={"Content-Type": "application/xml"},
                text=(
                    '<?xml version="1.0"?><urlset>'
                    "<url><loc>https://inc.example.org/from-sitemap</loc></url></urlset>"
                ),
            )
        if url == "https://inc.example.org/page":
            hits += 1
            inm = request.headers.get("if-none-match")
            seen_if_none_match.append(inm)
            if inm == '"v1-etag"':
                return httpx.Response(304, headers={"ETag": '"v1-etag"'})
            return httpx.Response(
                200,
                headers={"Content-Type": "text/html", "ETag": '"v1-etag"'},
                text=(
                    "<html><title>Page</title><body><p>Conditional crawl content.</p></body></html>"
                ),
            )
        if url == "https://inc.example.org/from-sitemap":
            return httpx.Response(
                200,
                headers={"Content-Type": "text/html"},
                text=(
                    "<html><title>SM</title><body><p>Proactive sitemap discovery.</p></body></html>"
                ),
            )
        return httpx.Response(404)

    policy = CrawlPolicy(max_depth=1, max_pages=5, default_delay_seconds=0.0, max_retries=0)
    indexer = DocumentIndexer(
        inverted_index=CustomInvertedIndex(TextAnalyzer()), fts_index=SQLiteFTS5Index()
    )

    async def ingest(result: object, domain_id: int) -> list[str]:
        from app.crawler.fetcher import FetchResult

        assert isinstance(result, FetchResult)
        parsed = parse_html_document(result.html, base_url=result.final_url)
        with db.session() as session:
            indexer.index_parsed_page(
                session,
                parsed,
                http_status=result.status_code,
                domain_id=domain_id,
                etag=result.etag,
                last_modified=result.last_modified,
            )
        return list(parsed.links)

    engine = CrawlerEngine(
        db=db,
        user_agent="PrivateSearchEngineBot/0.1",
        policy=policy,
        resolver=_PUBLIC_RESOLVER,
        transport=httpx.MockTransport(handler),
    )

    with db.session() as session:
        j1 = (
            CrawlJobRepository(session)
            .create_job(["https://inc.example.org/page"], 1, 5, [], [])
            .id
        )
    await engine.run_job(j1, ingest)

    # Second crawl sends If-None-Match and receives HTTP 304 not_modified
    with db.session() as session:
        j2 = (
            CrawlJobRepository(session)
            .create_job(["https://inc.example.org/page"], 0, 5, [], [])
            .id
        )
    await engine.run_job(j2, ingest)

    assert seen_if_none_match == [None, '"v1-etag"']
    with db.session() as session:
        doc = session.query(Document).filter_by(normalized_url="https://inc.example.org/page").one()
        assert doc.etag == '"v1-etag"'
        sm_doc = (
            session.query(Document)
            .filter_by(normalized_url="https://inc.example.org/from-sitemap")
            .one()
        )
        assert sm_doc.title == "SM"
        attempt = (
            session.query(CrawlAttempt)
            .filter_by(crawl_job_id=j2, normalized_url="https://inc.example.org/page")
            .one()
        )
        assert attempt.status == "not_modified"
        assert attempt.http_status == 304

    # Verify standalone fetcher 304 handling
    async with SafeHttpFetcher(
        user_agent="PrivateSearchEngineBot/0.1",
        policy=policy,
        resolver=_PUBLIC_RESOLVER,
        transport=httpx.MockTransport(handler),
    ) as fetcher:
        res_304 = await fetcher.fetch_html(
            "https://inc.example.org/page", if_none_match='"v1-etag"'
        )
        assert res_304.not_modified is True
        assert res_304.status_code == 304
    db.dispose()


def test_spellcheck_facets_pagerank_endpoint_export_and_opensearch(test_settings: Settings) -> None:
    assert damerau_levenshtein_distance("databse", "database") == 1
    assert damerau_levenshtein_distance("algrithm", "algorithm") == 1
    assert damerau_levenshtein_distance("bm25", "completelydifferent") > 2

    app = create_app(test_settings)
    admin_headers = {"X-Admin-Token": "test-admin-secret-token"}
    with app.state.container.db.session() as session:
        indexer = app.state.container.document_indexer
        indexer.index_parsed_page(
            session,
            parse_html_document(
                '<html lang="en"><head><title>Database Ranking</title>'
                '<meta name="description" content="=SUM(1,2) formula test" /></head>'
                "<body><main><p>Database indexing guide.</p>"
                '<a href="https://auth.example.org/target">target</a></main></body></html>',
                base_url="https://hub.example.org/hub",
            ),
        )
        indexer.index_parsed_page(
            session,
            parse_html_document(
                '<html lang="fr"><title>Algorithm Target</title>'
                "<body><main><p>Algorithm optimization guide.</p></main></body></html>",
                base_url="https://auth.example.org/target",
            ),
        )
        pr_report = rebuild_link_graph_and_pagerank(session)
        assert pr_report.edges == 1
        assert suggest_did_you_mean(session, "databse") == "database"

    with TestClient(app) as client:
        # Did you mean on zero-hit typo query
        typo = client.get("/api/v1/search", params={"q": "databse"})
        assert typo.status_code == 200
        assert typo.json()["total_results"] == 0
        assert typo.json()["did_you_mean"] == "database"

        # Facets aggregated across candidates
        fac = client.get("/api/v1/search", params={"q": "database OR algorithm"})
        assert fac.status_code == 200
        dom_facets = {b["value"] for b in fac.json()["facets"]["domains"]}
        lang_facets = {b["value"] for b in fac.json()["facets"]["languages"]}
        assert dom_facets == {"hub.example.org", "auth.example.org"}
        assert lang_facets == {"en", "fr"}

        # Admin PageRank endpoint
        pr = client.post("/api/v1/ranking/pagerank", headers=admin_headers)
        assert pr.status_code == 200
        assert pr.json()["edges"] == 1
        assert pr.json()["converged"] is True

        # JSON & CSV export with formula neutralization
        exp_json = client.get("/api/v1/export", params={"q": "database", "format": "json"})
        assert exp_json.status_code == 200
        assert exp_json.json()["total_results"] == 1

        exp_csv = client.get("/api/v1/export", params={"q": "database", "format": "csv"})
        assert exp_csv.status_code == 200
        assert "text/csv" in exp_csv.headers["content-type"]
        assert "'=SUM(1,2)" in exp_csv.text

        # OpenSearch XML descriptor
        os_xml = client.get("/opensearch.xml")
        assert os_xml.status_code == 200
        assert "application/opensearchdescription+xml" in os_xml.headers["content-type"]
        assert "/?q={searchTerms}" in os_xml.text

        # Instant answer on math query (computed locally, zero external calls)
        math_q = "2 + 3 * 10"
        ia = client.get("/api/v1/search", params={"q": math_q})
        assert ia.status_code == 200
        assert ia.json()["instant_answer"]["kind"] == "calculator"
        assert ia.json()["instant_answer"]["value"] == "32"

        # Prometheus metrics require admin auth and never leak raw queries
        assert client.get("/api/v1/metrics").status_code == 401
        metrics = client.get("/api/v1/metrics", headers=admin_headers)
        assert metrics.status_code == 200
        assert "text/plain" in metrics.headers["content-type"]
        assert "pse_indexed_documents 2" in metrics.text
        assert "pse_search_requests_total" in metrics.text
        assert math_q not in metrics.text
        assert "databse" not in metrics.text

        # Online SQLite backup requires admin auth and returns filename + SHA-256 (no abs path)
        assert client.post("/api/v1/index/backup").status_code == 401
        backup = client.post("/api/v1/index/backup", headers=admin_headers)
        assert backup.status_code == 200
        bdata = backup.json()
        assert bdata["filename"].startswith("pse-backup-")
        assert "/" not in bdata["filename"]
        assert bdata["size_bytes"] > 0
        assert len(bdata["sha256"]) == 64

        # Export supports sort/date/safe_search filter parity
        exp_sorted = client.get(
            "/api/v1/export",
            params={"q": "database", "format": "json", "sort": "date", "safe_search": "strict"},
        )
        assert exp_sorted.status_code == 200
        assert exp_sorted.json()["total_results"] == 1


def test_instant_answers_safety_and_conversions() -> None:
    from app.retrieval.instant_answers import compute_instant_answer

    assert compute_instant_answer("(10 + 5) * 2") is not None
    assert compute_instant_answer("(10 + 5) * 2").value == "30"  # type: ignore[union-attr]
    assert compute_instant_answer("sqrt(144)").value == "12"  # type: ignore[union-attr]
    assert compute_instant_answer("sin(pi/2)").value == "1"  # type: ignore[union-attr]
    assert compute_instant_answer("2^8").value == "256"  # type: ignore[union-attr]
    assert compute_instant_answer("100 C to F").value == "212 F"  # type: ignore[union-attr]
    assert compute_instant_answer("2 GiB in MiB").value == "2048 mib"  # type: ignore[union-attr]
    assert compute_instant_answer("0xff to dec").value == "255"  # type: ignore[union-attr]
    assert compute_instant_answer("42 to bin").value == "0b101010"  # type: ignore[union-attr]

    # Safety & false-positive guards
    assert compute_instant_answer("__import__('os').system('id')") is None
    assert compute_instant_answer("2**1000") is None
    assert compute_instant_answer("10 / 0") is None
    assert compute_instant_answer("2026-12-25") is None
    assert compute_instant_answer("bm25-ranking-guide") is None
    assert compute_instant_answer("private search engine") is None


async def test_x_robots_tag_and_meta_robots_noindex_nofollow(test_settings: Settings) -> None:
    from app.crawler.robots import extract_meta_robots_directives, parse_robots_directives

    assert parse_robots_directives(["noindex, nofollow"], "PrivateSearchEngineBot/0.2") == (
        True,
        True,
    )
    assert parse_robots_directives(["googlebot: noindex"], "PrivateSearchEngineBot/0.2") == (
        False,
        False,
    )
    assert parse_robots_directives(["none"], "PrivateSearchEngineBot/0.2") == (True, True)
    assert extract_meta_robots_directives(
        '<html><head><meta name="robots" content="noindex, follow"></head></html>',
        "PrivateSearchEngineBot/0.2",
    ) == (True, False)

    db = DatabaseManager(test_settings)
    db.create_schema()
    indexed_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == "https://rob.example.org/robots.txt":
            return httpx.Response(
                200, headers={"Content-Type": "text/plain"}, text="User-agent: *\n"
            )
        if url == "https://rob.example.org/meta-noindex":
            return httpx.Response(
                200,
                headers={"Content-Type": "text/html"},
                text=(
                    '<html><head><meta name="robots" content="noindex, follow">'
                    "<title>NoIndex</title></head>"
                    '<body><a href="https://rob.example.org/allowed">ok</a></body></html>'
                ),
            )
        if url == "https://rob.example.org/x-noindex":
            return httpx.Response(
                200,
                headers={"Content-Type": "text/html", "X-Robots-Tag": "noindex, nofollow"},
                text=(
                    "<html><title>XNoIndex</title><body>"
                    '<a href="https://rob.example.org/never-follow">nope</a></body></html>'
                ),
            )
        if url == "https://rob.example.org/allowed":
            return httpx.Response(
                200,
                headers={"Content-Type": "text/html"},
                text="<html><title>Allowed</title><body><p>Indexed safely.</p></body></html>",
            )
        return httpx.Response(404)

    async def ingest(result: object, domain_id: int) -> list[str]:
        from app.crawler.fetcher import FetchResult

        assert isinstance(result, FetchResult)
        parsed = parse_html_document(result.html, base_url=result.final_url)
        indexed_urls.append(result.normalized_final_url)
        return list(parsed.links)

    policy = CrawlPolicy(max_depth=1, max_pages=10, default_delay_seconds=0.0, max_retries=0)
    engine = CrawlerEngine(
        db=db,
        user_agent="PrivateSearchEngineBot/0.2",
        policy=policy,
        resolver=_PUBLIC_RESOLVER,
        transport=httpx.MockTransport(handler),
    )
    with db.session() as session:
        job_id = (
            CrawlJobRepository(session)
            .create_job(
                ["https://rob.example.org/meta-noindex", "https://rob.example.org/x-noindex"],
                1,
                10,
                [],
                [],
            )
            .id
        )
    await engine.run_job(job_id, ingest)

    assert indexed_urls == ["https://rob.example.org/allowed"]
    with db.session() as session:
        statuses = {
            a.normalized_url: a.status
            for a in session.query(CrawlAttempt).filter_by(crawl_job_id=job_id).all()
        }
        assert statuses["https://rob.example.org/meta-noindex"] == "skipped_noindex"
        assert statuses["https://rob.example.org/x-noindex"] == "skipped_noindex"
        assert "https://rob.example.org/never-follow" not in statuses
        assert statuses["https://rob.example.org/allowed"] == "fetched"
    db.dispose()


def test_backup_rejects_in_memory_db_and_csv_neutralizes_whitespace_formula() -> None:
    from app.api.routes.search import _neutralize_csv_cell

    assert _neutralize_csv_cell("  =SUM(1,2)") == "'  =SUM(1,2)"
    assert _neutralize_csv_cell("\n@cmd") == "'\n@cmd"
    assert _neutralize_csv_cell("normal text") == "normal text"

    mem_settings = Settings(
        database_url="sqlite:///:memory:",
        admin_api_key="test-admin-secret-token",
    )
    app = create_app(mem_settings)
    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/index/backup", headers={"X-Admin-Token": "test-admin-secret-token"}
        )
        assert resp.status_code == 400


def test_build_retriever_preserves_pagerank_weight_when_settings_omitted(
    test_settings: Settings,
) -> None:
    app = create_app(test_settings)
    with app.state.container.db.session() as session:
        from app.database.repositories import SettingsRepository

        s = SettingsRepository(session).get_or_create(test_settings)
        s.pagerank_weight = 0.77
    retriever = app.state.container.build_retriever()
    assert retriever.ranking_engine.weights.pagerank_weight == pytest.approx(0.77)
