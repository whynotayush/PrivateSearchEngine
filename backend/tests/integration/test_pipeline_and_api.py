"""Integration tests covering Crawl -> Parse -> DB -> Index -> Search -> API."""

from __future__ import annotations

import ipaddress

import httpx
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def _build_mock_site_transport() -> httpx.MockTransport:
    pages = {
        "https://docs.example.org/robots.txt": (
            200,
            "text/plain",
            "User-agent: *\nDisallow: /secret\nCrawl-delay: 0\n",
        ),
        "https://docs.example.org/": (
            200,
            "text/html; charset=utf-8",
            """
            <html lang="en">
              <head>
                <title>Search Architecture Overview</title>
                <meta name="description" content="Modular search engine design." />
                <meta name="author" content="System Architect" />
                <meta property="article:published_time" content="2026-11-01T00:00:00Z" />
              </head>
              <body>
                <main>
                  <h1>Search Architecture Overview</h1>
                  <p>
                    Our independent crawler discovers HTML documents and builds an inverted index.
                  </p>
                  <a href="/bm25">BM25 Guide</a>
                  <a href="/secret">Secret Page</a>
                </main>
              </body>
            </html>
            """,
        ),
        "https://docs.example.org/bm25": (
            200,
            "text/html; charset=utf-8",
            """
            <html lang="en">
              <head>
                <title>BM25 Relevance Tuning</title>
                <meta name="description" content="BM25 term frequency and IDF tuning." />
                <meta property="article:published_time" content="2026-12-01T00:00:00Z" />
              </head>
              <body>
                <main>
                  <h1>BM25 Relevance Tuning</h1>
                  <p>BM25 scoring ranks documents accurately using k1=1.2 and b=0.75.</p>
                </main>
              </body>
            </html>
            """,
        ),
        "https://docs.example.org/secret": (
            200,
            "text/html; charset=utf-8",
            "<html><title>Secret</title><body>"
            "<p>Should not be crawled due to robots.txt</p></body></html>",
        ),
    }

    def handler(request: httpx.Request) -> httpx.Response:
        entry = pages.get(str(request.url))
        if entry is None:
            return httpx.Response(404, text="Not found")
        status_code, ctype, body = entry
        return httpx.Response(status_code, headers={"Content-Type": ctype}, text=body)

    return httpx.MockTransport(handler)


def test_full_crawl_index_search_and_admin_api_flow(test_settings: Settings) -> None:
    public_resolver = lambda _h, _p: [ipaddress.ip_address("93.184.216.34")]  # noqa: E731
    app = create_app(
        test_settings.model_copy(update={"store_search_history": True}),
        crawler_transport=_build_mock_site_transport(),
        crawler_resolver=public_resolver,
    )
    admin_headers = {"X-Admin-Token": "test-admin-secret-token"}

    with TestClient(app) as client:
        # 1. Health check initially has 0 documents
        health = client.get("/api/v1/health")
        assert health.status_code == 200
        assert health.json()["database_ok"] is True
        assert health.json()["indexed_documents"] == 0

        # 2. Submit crawl job synchronously for test determinism
        crawl_res = client.post(
            "/api/v1/crawl/jobs",
            headers=admin_headers,
            json={
                "seed_urls": ["https://docs.example.org/"],
                "max_depth": 1,
                "max_pages": 10,
                "allowed_domains": ["docs.example.org"],
                "blocked_domains": [],
                "run_immediately": True,
            },
        )
        assert crawl_res.status_code == 201
        job_data = crawl_res.json()
        assert job_data["status"] == "completed"
        assert job_data["pages_indexed"] == 2
        statuses = {a["normalized_url"]: a["status"] for a in job_data["attempts"]}
        assert statuses["https://docs.example.org/"] == "fetched"
        assert statuses["https://docs.example.org/bm25"] == "fetched"
        assert statuses["https://docs.example.org/secret"] == "skipped_robots"

        # 3. Search retrieves BM25 document with explanation & highlighted snippet
        search_res = client.get("/api/v1/search", params={"q": "BM25 ranking", "mode": "keyword"})
        assert search_res.status_code == 200
        s_body = search_res.json()
        assert s_body["total_results"] == 1
        assert s_body["results"][0]["url"] == "https://docs.example.org/bm25"
        assert s_body["results"][0]["explanation"]["bm25_score"] > 0
        assert any(seg["highlighted"] for seg in s_body["results"][0]["snippet_segments"])

        # 4. Suggest endpoint returns matching query history & vocabulary terms
        suggest_res = client.get("/api/v1/suggest", params={"q": "bm25"})
        assert suggest_res.status_code == 200
        assert any("bm25" in item["text"].lower() for item in suggest_res.json()["suggestions"])

        # 5. Document inspection & stats
        doc_id = s_body["results"][0]["document_id"]
        doc_res = client.get(f"/api/v1/documents/{doc_id}")
        assert doc_res.status_code == 200
        assert doc_res.json()["domain"] == "docs.example.org"

        stats_res = client.get("/api/v1/stats")
        assert stats_res.status_code == 200
        assert stats_res.json()["total_documents"] == 2
        assert stats_res.json()["fts5_documents"] == 2

        # 6. Index verify & rebuild
        verify_res = client.post("/api/v1/index/verify", headers=admin_headers)
        assert verify_res.status_code == 200
        assert verify_res.json()["ok"] is True

        rebuild_res = client.post("/api/v1/index/rebuild", headers=admin_headers)
        assert rebuild_res.status_code == 200
        assert rebuild_res.json()["total_documents"] == 2

        # 7. Settings update + history clear
        put_settings = client.put(
            "/api/v1/settings",
            headers=admin_headers,
            json={"bm25_k1": 1.5, "default_page_size": 5},
        )
        assert put_settings.status_code == 200
        assert put_settings.json()["bm25_k1"] == 1.5

        history_res = client.get("/api/v1/history")
        assert history_res.status_code == 200
        assert len(history_res.json()["items"]) == 1

        del_history = client.delete("/api/v1/history")
        assert del_history.status_code == 200
        assert del_history.json()["deleted_count"] == 1

        # 8. Stop crawl job flags stop_requested cleanly
        pending_job = client.post(
            "/api/v1/crawl/jobs",
            headers=admin_headers,
            json={
                "seed_urls": ["https://docs.example.org/"],
                "max_depth": 0,
                "max_pages": 1,
                "run_immediately": False,
            },
        )
        assert pending_job.status_code == 201
        stop_res = client.post(
            f"/api/v1/crawl/jobs/{pending_job.json()['id']}/stop",
            headers=admin_headers,
        )
        assert stop_res.status_code == 200
        assert stop_res.json()["stop_requested"] is True
