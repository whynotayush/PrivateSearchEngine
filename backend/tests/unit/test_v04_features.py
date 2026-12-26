"""Unit and integration tests for v0.4.0: RBAC keys, SQL/Redis queue, PG DDL, JS renderer, bangs."""

from __future__ import annotations

import ipaddress

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.crawler.js_renderer import IsolatedJsRendererClient, JsRendererError
from app.crawler.queue_backend import PersistentSQLQueue, RedisListQueue
from app.database.postgres_schema import (
    build_pgvector_query_sql,
    detect_db_dialect,
    generate_postgres_search_ddl,
)
from app.main import create_app
from app.parser.html_parser import parse_html_document
from app.retrieval.bangs import parse_local_bangs

_PUBLIC_RESOLVER = lambda _h, _p: [ipaddress.ip_address("93.184.216.34")]  # noqa: E731


class _FakeRedis:
    def __init__(self) -> None:
        self._lists: dict[str, list[str]] = {}

    def rpush(self, key: str, value: str) -> None:
        self._lists.setdefault(key, []).append(value)

    def lpop(self, key: str) -> str | None:
        bucket = self._lists.get(key)
        if not bucket:
            return None
        return bucket.pop(0)

    def lmove(self, source: str, dest: str, src_side: str, dst_side: str) -> str | None:
        bucket = self._lists.get(source)
        if not bucket:
            return None
        val = bucket.pop(0) if src_side == "LEFT" else bucket.pop()
        target = self._lists.setdefault(dest, [])
        if dst_side == "LEFT":
            target.insert(0, val)
        else:
            target.append(val)
        return val

    def lrem(self, key: str, count: int, value: str) -> int:
        bucket = self._lists.get(key, [])
        removed = 0
        kept: list[str] = []
        for item in bucket:
            if item == value and (count == 0 or removed < abs(count)):
                removed += 1
            else:
                kept.append(item)
        self._lists[key] = kept
        return removed

    def llen(self, key: str) -> int:
        return len(self._lists.get(key, []))


def test_local_bangs_parse_without_external_redirects() -> None:
    parsed = parse_local_bangs("!hyb !date !fr !strict neural search")
    assert parsed.cleaned_query == "neural search"
    assert parsed.mode == "hybrid"
    assert parsed.sort == "date"
    assert parsed.language == "fr"
    assert parsed.safe_search == "strict"
    assert set(parsed.applied) == {"!hyb", "!date", "!fr", "!strict"}

    # Unknown !token stays untouched in the query
    unknown = parse_local_bangs("!google something")
    assert unknown.cleaned_query == "!google something"
    assert unknown.mode is None


def test_postgres_dialect_and_pgvector_ddl_generation() -> None:
    assert detect_db_dialect("sqlite:///./data/test.db") == "sqlite"
    assert detect_db_dialect("postgresql+psycopg://u:p@localhost:5432/pse") == "postgresql"
    assert detect_db_dialect("postgres://u:p@localhost/pse") == "postgresql"

    ddl = generate_postgres_search_ddl(embedding_dimensions=384)
    assert "CREATE EXTENSION IF NOT EXISTS vector" in ddl
    assert "USING GIN (search_tsv)" in ddl
    assert "USING hnsw (embedding vector_cosine_ops)" in ddl

    sql, params = build_pgvector_query_sql(top_k=25, has_language=True)
    assert "vector_cosine_ops" not in sql
    assert "CAST(:query_vec AS vector)" in sql
    assert "language" in params

    with pytest.raises(ValueError):
        generate_postgres_search_ddl(embedding_dimensions=2)


def test_persistent_sql_queue_and_redis_queue_backends(test_settings: Settings) -> None:
    app = create_app(test_settings)
    with app.state.container.db.session() as session:
        q = PersistentSQLQueue(session)
        tid = q.enqueue(
            url="https://example.org/a", normalized_url="https://example.org/a", depth=1
        )
        assert q.pending_count() == 1
        task = q.claim_next(worker_id="worker-1")
        assert task is not None and task.task_id == tid
        assert q.pending_count() == 0
        q.mark_done(tid)

    fake = _FakeRedis()
    rq = RedisListQueue(client=fake)
    rtid = rq.enqueue(url="https://example.org/b", normalized_url="https://example.org/b", depth=0)
    assert rq.pending_count() == 1
    rtask = rq.claim_next(worker_id="w2")
    assert rtask is not None and rtask.task_id == rtid
    rq.mark_failed(rtid, "timeout")
    assert fake.llen("pse:crawl:queue:dlq") == 1


async def test_isolated_js_renderer_blocks_ssrf_and_caps_bytes() -> None:
    def ok_handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/render"
        return httpx.Response(200, text="<html><body><p>Rendered SPA</p></body></html>")

    client = IsolatedJsRendererClient(
        "http://127.0.0.1:9999",
        resolver=_PUBLIC_RESOLVER,
        transport=httpx.MockTransport(ok_handler),
    )
    html = await client.render_html("https://example.org/spa")
    assert "Rendered SPA" in html

    # Private loopback target rejected before contacting sidecar
    with pytest.raises(JsRendererError, match="Blocked unsafe render target"):
        await client.render_html("http://127.0.0.1:8080/internal")

    # Byte cap enforcement
    tiny_client = IsolatedJsRendererClient(
        "http://127.0.0.1:9999",
        max_response_bytes=16,
        resolver=_PUBLIC_RESOLVER,
        transport=httpx.MockTransport(ok_handler),
    )
    with pytest.raises(JsRendererError, match="max_response_bytes"):
        await tiny_client.render_html("https://example.org/big")


def test_scoped_rbac_api_keys_and_bang_search(test_settings: Settings) -> None:
    app = create_app(test_settings)
    admin_headers = {"X-Admin-Token": test_settings.admin_api_key}

    with app.state.container.db.session() as session:
        app.state.container.document_indexer.index_parsed_page(
            session,
            parse_html_document(
                '<html lang="fr"><title>Recherche</title>'
                "<body><main><p>Moteur de recherche prive.</p></main></body></html>",
                base_url="https://fr.example.org/r",
            ),
        )

    with TestClient(app) as client:
        # Bang filtering (!kw !fr) stays 100% local
        res = client.get("/api/v1/search", params={"q": "!kw !fr recherche"})
        assert res.status_code == 200
        assert res.json()["total_results"] == 1
        assert res.json()["effective_mode"] == "keyword"

        # Mint an index-only scoped API key
        created = client.post(
            "/api/v1/admin/keys",
            headers=admin_headers,
            json={"name": "idx-worker", "scopes": ["index"]},
        )
        assert created.status_code == 201
        idx_key = created.json()["plaintext_key"]
        key_id = created.json()["id"]
        idx_headers = {"Authorization": f"Bearer {idx_key}"}

        # Listing never reveals plaintext or hash
        listed = client.get("/api/v1/admin/keys", headers=admin_headers)
        assert listed.status_code == 200
        assert idx_key not in listed.text
        assert "key_hash" not in listed.text

        # Index scope allows /index/stats, forbids /crawl/jobs and /admin/keys
        assert client.get("/api/v1/index/stats", headers=idx_headers).status_code == 200
        assert client.get("/api/v1/crawl/jobs", headers=idx_headers).status_code == 403
        assert client.get("/api/v1/admin/keys", headers=idx_headers).status_code == 403

        # Revoke key immediately invalidates it
        del_resp = client.delete(f"/api/v1/admin/keys/{key_id}", headers=admin_headers)
        assert del_resp.status_code == 204
        assert client.get("/api/v1/index/stats", headers=idx_headers).status_code == 403
