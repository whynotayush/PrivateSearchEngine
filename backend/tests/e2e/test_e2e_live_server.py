"""End-to-end test running a real HTTP site server and full FastAPI crawl-to-search pipeline."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


class _QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        return


@pytest.fixture()
def live_http_site(tmp_path: Path) -> Iterator[str]:
    site_dir = tmp_path / "site"
    site_dir.mkdir()
    (site_dir / "robots.txt").write_text(
        "User-agent: *\nDisallow: /blocked.html\nAllow: /\n",
        encoding="utf-8",
    )
    (site_dir / "index.html").write_text(
        """
        <!doctype html>
        <html lang="en">
          <head>
            <title>E2E Private Search Home</title>
            <meta name="description" content="Seed portal for end-to-end crawl testing." />
          </head>
          <body>
            <main>
              <h1>Welcome to Independent Search</h1>
              <p>Explore articles on inverted indexing and privacy engineering.</p>
              <a href="/ranking.html">BM25 Ranking Deep Dive</a>
              <a href="/blocked.html">Blocked Page</a>
            </main>
          </body>
        </html>
        """,
        encoding="utf-8",
    )
    (site_dir / "ranking.html").write_text(
        """
        <!doctype html>
        <html lang="en">
          <head>
            <title>BM25 Ranking Deep Dive</title>
            <meta name="description" content="Exact BM25 mathematics and RRF hybrid fusion." />
            <meta name="author" content="IR Lab" />
          </head>
          <body>
            <main>
              <h1>BM25 Ranking Deep Dive</h1>
              <p>Okapi BM25 scores term saturation cleanly alongside Reciprocal Rank Fusion.</p>
            </main>
          </body>
        </html>
        """,
        encoding="utf-8",
    )
    (site_dir / "blocked.html").write_text(
        "<html><title>Blocked</title><body><p>Disallowed secret content</p></body></html>",
        encoding="utf-8",
    )

    handler = partial(_QuietHandler, directory=str(site_dir))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.shutdown()
        server.server_close()


def test_end_to_end_live_http_crawl_and_search(tmp_path: Path, live_http_site: str) -> None:
    e2e_settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'e2e.db'}",
        admin_api_key="e2e-admin-secret",
        crawler_allow_loopback_in_tests=True,
        crawler_default_delay_seconds=0.0,
        embeddings_enabled=True,
        embedding_provider="hash_test",
    )
    app = create_app(e2e_settings)
    headers = {"X-Admin-Token": "e2e-admin-secret"}

    with TestClient(app) as client:
        crawl = client.post(
            "/api/v1/crawl/jobs",
            headers=headers,
            json={
                "seed_urls": [f"{live_http_site}/index.html"],
                "max_depth": 1,
                "max_pages": 10,
                "run_immediately": True,
            },
        )
        assert crawl.status_code == 201
        job = crawl.json()
        assert job["status"] == "completed"
        assert job["pages_indexed"] == 2

        # Blocked robots page must NOT appear in search results
        blocked_search = client.get("/api/v1/search", params={"q": "Disallowed"})
        assert blocked_search.status_code == 200
        assert blocked_search.json()["total_results"] == 0

        # Hybrid search retrieves the crawled BM25 page with actual explanation
        search = client.get(
            "/api/v1/search",
            params={"q": '"term saturation" BM25', "mode": "hybrid"},
        )
        assert search.status_code == 200
        payload = search.json()
        assert payload["effective_mode"] == "hybrid"
        assert payload["total_results"] >= 1
        top = payload["results"][0]
        assert top["url"] == f"{live_http_site}/ranking.html"
        assert top["author"] == "IR Lab"
        assert top["explanation"]["exact_phrase_match"] is True
        assert top["explanation"]["bm25_score"] > 0
        assert top["explanation"]["rrf_score"] > 0
