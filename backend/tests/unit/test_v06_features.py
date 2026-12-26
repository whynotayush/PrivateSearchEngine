"""Comprehensive unit, security, and integration tests for v0.6.0 platform features."""

from __future__ import annotations

import asyncio
import io
import ipaddress
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.crawler.queue_backend import (
    PersistentSQLQueue,
    RedisListQueue,
    compute_backoff_seconds,
)
from app.database.models import CrawlJob, CrawlQueueItem
from app.database.repositories import CrawlJobRepository
from app.embeddings.onnx_provider import WordPieceTokenizer
from app.indexing.tokenizer import TextAnalyzer
from app.ingestion.doc_parsers import (
    DocumentIngestionError,
    parse_local_document,
    safe_resolve_within_roots,
)
from app.main import create_app
from app.parser.html_parser import parse_html_document
from app.ranking.explanations import RankingExplanation
from app.ranking.reranker import ProximityReranker
from app.retrieval.keyword_retriever import RetrievedCandidate
from app.retrieval.query_cache import QueryResultCache
from app.retrieval.query_parser import parse_search_query
from app.security.network_safety import is_forbidden_ip
from app.security.rate_limiting import RedisRateLimitStore, SlidingWindowRateLimiter
from app.worker import enqueue_crawl_job_task, recover_stale_jobs_and_queue, run_worker_loop

_PUBLIC_RESOLVER = lambda _h, _p: [ipaddress.ip_address("93.184.216.34")]  # noqa: E731


def test_nat64_ssrf_blocking() -> None:
    assert is_forbidden_ip(ipaddress.ip_address("64:ff9b::127.0.0.1")) is True
    assert is_forbidden_ip(ipaddress.ip_address("64:ff9b::169.254.169.254")) is True
    assert is_forbidden_ip(ipaddress.ip_address("64:ff9b:1::10.0.0.1")) is True
    # NAT64 synthesis prefix is non-global and blocked unconditionally for SSRF safety
    assert is_forbidden_ip(ipaddress.ip_address("64:ff9b::93.184.216.34")) is True


def test_wordpiece_encode_pair_2d_and_proximity_semantic_scale(tmp_path: Path) -> None:
    vocab = tmp_path / "vocab.txt"
    vocab.write_text("[PAD]\n[UNK]\n[CLS]\n[SEP]\nbm25\nranking\nsearch\n", encoding="utf-8")
    tok = WordPieceTokenizer.from_vocab_file(vocab)
    input_ids, mask, token_types = tok.encode_pair("bm25 ranking", "search ranking", max_length=12)
    assert input_ids.shape == (1, 7)
    assert mask.shape == (1, 7)
    assert token_types.shape == (1, 7)
    assert int(token_types[0, 0]) == 0
    assert 1 in token_types[0].tolist()

    settings = Settings(database_url="sqlite:///:memory:")
    app = create_app(settings)
    container = app.state.container
    with container.db.session() as session:
        d1 = container.document_indexer.index_parsed_page(
            session,
            parse_html_document(
                "<html><title>A</title><body><p>alpha beta close together</p></body></html>",
                base_url="https://ex.org/1",
            ),
        )
        d2 = container.document_indexer.index_parsed_page(
            session,
            parse_html_document(
                "<html><title>B</title><body><p>alpha "
                + ("spacer " * 30)
                + "beta</p></body></html>",
                base_url="https://ex.org/2",
            ),
        )
        c1 = RetrievedCandidate(
            document=d1,
            domain_host="ex.org",
            score=0.5,
            explanation=RankingExplanation(
                mode="semantic",
                final_score=0.5,
                bm25_score=0.0,
                bm25_k1=1.2,
                bm25_b=0.75,
                term_breakdown=[],
                semantic_similarity=0.5,
                rrf_keyword_rank=None,
                rrf_semantic_rank=None,
                rrf_score=None,
                title_match_ratio=0.0,
                headings_match_ratio=0.0,
                exact_phrase_match=False,
                freshness_score=0.0,
                domain_boost=0.0,
                query_coverage_ratio=0.0,
                signals_summary=[],
            ),
        )
        c2 = RetrievedCandidate(
            document=d2,
            domain_host="ex.org",
            score=0.5,
            explanation=c1.explanation,
        )
        reranked = ProximityReranker(container.inverted_index).rerank(
            session,
            query_text="alpha beta",
            ordered_query_terms=["alpha", "beta"],
            candidates=[c2, c1],
            top_k=5,
        )
        assert reranked[0].document.id == d1.id
        # Semantic boost uses bounded cosine scale (0.08 max), not raw 0.45 BM25 scale
        assert reranked[0].score < 0.60


def test_atomic_redis_lua_rate_limiter_and_outage_fallback() -> None:
    seen_scripts: list[str] = []

    class _LuaFakeRedis:
        def __init__(self) -> None:
            self.calls = 0

        def eval(self, script: str, numkeys: int, key: str, *_args: object) -> list[int]:
            assert numkeys == 1
            assert "TIME" in script and "ZREMRANGEBYSCORE" in script and "ZADD" in script
            assert "pse:rl:" in key
            seen_scripts.append(script)
            self.calls += 1
            return [1, 0] if self.calls <= 2 else [0, 42]

    rl = RedisRateLimitStore(client=_LuaFakeRedis(), window_seconds=60, fallback_mode="memory")
    assert rl.check("1.2.3.4", "public", 2) == (True, 0)
    assert rl.check("1.2.3.4", "public", 2) == (True, 0)
    assert rl.check("1.2.3.4", "public", 2) == (False, 42)
    assert len(seen_scripts) == 3

    class _DownRedis:
        def eval(self, *_args: object) -> list[int]:
            raise ConnectionError("redis down")

    rl_mem = RedisRateLimitStore(client=_DownRedis(), window_seconds=60, fallback_mode="memory")
    assert rl_mem.check("c1", "public", 1)[0] is True
    assert rl_mem.check("c1", "public", 1)[0] is False

    rl_deny = RedisRateLimitStore(client=_DownRedis(), window_seconds=60, fallback_mode="deny")
    assert rl_deny.check("c1", "public", 10)[0] is False

    mem_lim = SlidingWindowRateLimiter(window_seconds=60)
    with ThreadPoolExecutor(max_workers=8) as pool:
        outcomes = list(pool.map(lambda _: mem_lim.check("same", "b", 5)[0], range(20)))
    assert sum(outcomes) == 5


def test_durable_worker_queue_pause_resume_dlq_and_stale_recovery(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /")
        return httpx.Response(
            200,
            headers={"Content-Type": "text/html"},
            text=(
                "<html><title>Worker Indexed</title><body><p>Durable queue works.</p></body></html>"
            ),
        )

    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'worker.db'}",
        admin_api_key="w-secret",
        embedded_worker_enabled=False,
        crawler_default_delay_seconds=0.0,
        crawl_queue_max_attempts=2,
    )
    app = create_app(
        settings,
        crawler_transport=httpx.MockTransport(handler),
        crawler_resolver=_PUBLIC_RESOLVER,
    )
    headers = {"X-Admin-Token": "w-secret"}

    with TestClient(app) as client:
        # Enqueue durably without inline execution
        created = client.post(
            "/api/v1/crawl/jobs",
            headers=headers,
            json={
                "seed_urls": ["https://worker.example.org/"],
                "max_depth": 0,
                "max_pages": 2,
                "run_immediately": False,
            },
        )
        assert created.status_code == 201
        job_id = created.json()["id"]
        assert created.json()["status"] == "queued"

        # Pause -> Resume cycle
        paused = client.post(f"/api/v1/crawl/jobs/{job_id}/pause", headers=headers)
        assert paused.status_code == 200 and paused.json()["status"] == "paused"
        resumed = client.post(f"/api/v1/crawl/jobs/{job_id}/resume", headers=headers)
        assert resumed.status_code == 200 and resumed.json()["status"] == "queued"

        # Worker executes the durable queued task
        processed = asyncio.run(run_worker_loop(app.state.container, max_tasks=1))
        assert processed == 1

        done = client.get(f"/api/v1/crawl/jobs/{job_id}", headers=headers).json()
        assert done["status"] == "completed"
        assert done["pages_indexed"] == 1

        q_snap = client.get("/api/v1/crawl/queue", headers=headers)
        assert q_snap.status_code == 200 and q_snap.json()["done"] >= 1
        workers = client.get("/api/v1/crawl/workers", headers=headers)
        assert workers.status_code == 200 and len(workers.json()) >= 1

    # Backoff + retry/DLQ + stale job recovery
    assert compute_backoff_seconds(1) >= 2.0
    assert compute_backoff_seconds(10) <= 120.0
    with app.state.container.db.session() as session:
        sql_q = PersistentSQLQueue(session)
        tid = sql_q.enqueue(
            url="https://retry.example/", normalized_url="https://retry.example/", max_attempts=2
        )
        sql_q.claim_next(worker_id="w1")
        sql_q.mark_failed(tid, "temp 503", retryable=True)
        row = session.get(CrawlQueueItem, int(tid))
        assert row is not None and row.status == "queued"
        row.available_at = datetime.now(UTC) - timedelta(seconds=5)
        session.flush()
        sql_q.claim_next(worker_id="w1")
        sql_q.mark_failed(tid, "still failing", retryable=True)
        assert sql_q.dead_letter_count() == 1
        assert sql_q.retry_dead_letters(limit=10) == 1
        assert sql_q.dead_letter_count() == 0

        orphan = CrawlJobRepository(session).create_job(
            seed_urls=["https://orphan.example/"],
            max_depth=0,
            max_pages=1,
            allowed_domains=[],
            blocked_domains=[],
            status="running",
        )
        orphan.heartbeat_at = datetime.now(UTC) - timedelta(seconds=600)
        session.flush()
        orphan_id = orphan.id
    assert recover_stale_jobs_and_queue(app.state.container) >= 1
    with app.state.container.db.session() as session:
        rec = session.get(CrawlJob, orphan_id)
        assert rec is not None and rec.status == "queued"
    enqueue_crawl_job_task(app.state.container, job_id=orphan_id, seed_urls=["https://x.example/"])

    # Verify RedisListQueue DLQ retry preserves full metadata
    class _FullFakeRedis:
        def __init__(self) -> None:
            self.lists: dict[str, list[str]] = {}

        def rpush(self, k: str, v: str) -> None:
            self.lists.setdefault(k, []).append(v)

        def lmove(self, src: str, dst: str, s: str, d: str) -> str | None:
            arr = self.lists.get(src, [])
            if not arr:
                return None
            val = arr.pop(0) if s == "LEFT" else arr.pop()
            t = self.lists.setdefault(dst, [])
            t.insert(0, val) if d == "LEFT" else t.append(val)
            return val

        def lrem(self, k: str, count: int, v: str) -> int:
            arr = self.lists.get(k, [])
            if v in arr:
                arr.remove(v)
                return 1
            return 0

        def llen(self, k: str) -> int:
            return len(self.lists.get(k, []))

    rfake = _FullFakeRedis()
    rq = RedisListQueue(client=rfake)
    rtid = rq.enqueue(
        url="https://dlq.example/", normalized_url="https://dlq.example/", max_attempts=1
    )
    rq.claim_next(worker_id="rw1")
    rq.mark_failed(rtid, "boom", retryable=True)
    assert rq.dead_letter_count() == 1
    assert rq.retry_dead_letters(limit=5) == 1
    assert rq.pending_count() == 1


def test_private_post_search_protected_read_scope_and_tenant_isolation() -> None:
    settings = Settings(
        database_url="sqlite:///:memory:",
        admin_api_key="root-secret",
        deployment_mode="multi_user",
        store_search_history=True,
    )
    app = create_app(settings)
    admin_hdr = {"X-Admin-Token": "root-secret"}

    with TestClient(app) as client:
        # Unauthenticated reads blocked in multi_user mode
        assert client.get("/api/v1/search", params={"q": "alpha"}).status_code == 401
        assert client.get("/api/v1/history").status_code == 401

        # Mint two tenant read-only keys + one index key
        k_alice = client.post(
            "/api/v1/admin/keys",
            headers=admin_hdr,
            json={"name": "alice", "scopes": ["read"], "owner_id": "alice"},
        ).json()
        k_bob = client.post(
            "/api/v1/admin/keys",
            headers=admin_hdr,
            json={"name": "bob", "scopes": ["read"], "owner_id": "bob"},
        ).json()
        alice_hdr = {"Authorization": f"Bearer {k_alice['plaintext_key']}"}
        bob_hdr = {"Authorization": f"Bearer {k_bob['plaintext_key']}"}

        # Read-only key cannot mutate crawl/index/settings
        assert client.post("/api/v1/index/rebuild", headers=alice_hdr).status_code == 403
        assert (
            client.put("/api/v1/settings", headers=alice_hdr, json={"bm25_k1": 2.0}).status_code
            == 403
        )

        # Index private doc for alice + public doc
        with app.state.container.db.session() as session:
            app.state.container.document_indexer.index_parsed_page(
                session,
                parse_html_document(
                    "<html><title>Alice Secret Note</title>"
                    "<body><p>classified alpha</p></body></html>",
                    base_url="https://priv.example.org/alice",
                ),
                owner_id="alice",
            )
            app.state.container.document_indexer.index_parsed_page(
                session,
                parse_html_document(
                    "<html><title>Public Guide</title><body><p>public alpha</p></body></html>",
                    base_url="https://pub.example.org/doc",
                ),
                owner_id=None,
            )

        # POST private search returns no-store and does NOT write history
        priv = client.post(
            "/api/v1/search",
            headers=alice_hdr,
            json={"q": "alpha", "private_mode": True},
        )
        assert priv.status_code == 200
        assert "no-store" in priv.headers.get("cache-control", "")
        assert priv.json()["total_results"] == 2
        assert client.get("/api/v1/history", headers=alice_hdr).json()["items"] == []

        # Non-private search stores history strictly for Alice; Bob sees neither history nor doc
        pub_alice = client.get("/api/v1/search", headers=alice_hdr, params={"q": "alpha"})
        assert pub_alice.json()["total_results"] == 2
        alice_doc_id = next(
            r["document_id"] for r in pub_alice.json()["results"] if "alice" in r["url"]
        )
        pub_bob = client.get("/api/v1/search", headers=bob_hdr, params={"q": "alpha"})
        assert pub_bob.json()["total_results"] == 1
        assert client.get(f"/api/v1/documents/{alice_doc_id}", headers=bob_hdr).status_code == 404
        alice_hist = client.get("/api/v1/history", headers=alice_hdr).json()["items"]
        bob_hist = client.get("/api/v1/history", headers=bob_hdr).json()["items"]
        assert len(alice_hist) == 1 and alice_hist[0]["result_count"] == 2
        assert len(bob_hist) == 1 and bob_hist[0]["result_count"] == 1

        # Bookmarks & Saved searches tenant isolation
        bm = client.post(
            "/api/v1/bookmarks",
            headers=alice_hdr,
            json={"url": "https://pub.example.org/doc", "title": "Alice BM"},
        )
        assert bm.status_code == 201
        assert len(client.get("/api/v1/bookmarks", headers=alice_hdr).json()) == 1
        assert client.get("/api/v1/bookmarks", headers=bob_hdr).json() == []

        # Rotate key atomically invalidates old key
        rot = client.post(f"/api/v1/admin/keys/{k_alice['id']}/rotate", headers=admin_hdr)
        assert rot.status_code == 200
        assert client.get("/api/v1/history", headers=alice_hdr).status_code == 403
        new_hdr = {"Authorization": f"Bearer {rot.json()['plaintext_key']}"}
        assert client.get("/api/v1/history", headers=new_hdr).status_code == 200

        # Expired key rejected
        expired_check = client.post(
            "/api/v1/admin/keys",
            headers=admin_hdr,
            json={
                "name": "bad-exp",
                "scopes": ["read"],
                "expires_at": (datetime.now(UTC) - timedelta(hours=1)).isoformat(),
            },
        )
        assert expired_check.status_code == 400

    # Cache key isolates tenants
    k1 = QueryResultCache.build_key(
        corpus_revision="1",
        owner_id="alice",
        query="alpha",
        mode="keyword",
        vertical="all",
        filters={},
        ranking_signature="sig",
        model_version="none",
        page=1,
        page_size=10,
        max_per_domain=0,
        explain=True,
    )
    k2 = QueryResultCache.build_key(
        corpus_revision="1",
        owner_id="bob",
        query="alpha",
        mode="keyword",
        vertical="all",
        filters={},
        ranking_signature="sig",
        model_version="none",
        page=1,
        page_size=10,
        max_per_domain=0,
        explain=True,
    )
    assert k1 != k2


def test_local_document_ingestion_and_security_guards(tmp_path: Path) -> None:
    # Markdown with code fence
    md = parse_local_document(
        filename="notes.md",
        data=b"# Vector Guide\n\n```python\ndef score(): pass\n```\n",
        source_url="https://local.invalid/notes.md",
    )
    assert md.file_type == "md"
    assert md.programming_lang == "python"
    assert md.parsed_page.title == "Vector Guide"

    # Malicious path entry inside DOCX zip blocked
    bad_zip = io.BytesIO()
    with zipfile.ZipFile(bad_zip, "w") as zf:
        zf.writestr("../evil.xml", "<x/>")
    with pytest.raises(DocumentIngestionError, match="unsafe entry path"):
        parse_local_document(
            filename="bad.docx",
            data=bad_zip.getvalue(),
            source_url="https://local.invalid/bad.docx",
        )

    # Path traversal outside allowlisted roots rejected
    root = tmp_path / "allowed"
    root.mkdir()
    outside = tmp_path / "secret.txt"
    outside.write_text("do not read", encoding="utf-8")
    with pytest.raises(DocumentIngestionError, match="escapes"):
        safe_resolve_within_roots(outside, [str(root)])

    # Full HTTP upload + backup verify + staged restore flow
    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'ingest.db'}",
        admin_api_key="adm",
        local_ingest_dirs=[str(root)],
    )
    (root / "hello.txt").write_text("Local directory indexed payload.", encoding="utf-8")
    app = create_app(settings)
    hdr = {"X-Admin-Token": "adm"}
    with TestClient(app) as client:
        up = client.post(
            "/api/v1/ingest/upload",
            headers=hdr,
            files={
                "file": ("report.md", b"# Quarterly Report\n\nPrivate PDF alt.", "text/markdown")
            },
        )
        assert up.status_code == 201 and up.json()["indexed_count"] == 1

        ld = client.post(
            "/api/v1/ingest/local-dir",
            headers=hdr,
            json={"directory_path": str(root)},
        )
        assert ld.status_code == 200 and ld.json()["indexed_count"] == 1

        # Documents vertical returns both uploaded/local files
        res = client.get("/api/v1/search", params={"q": "report", "vertical": "documents"})
        assert res.status_code == 200 and res.json()["total_results"] == 1

        # Backup + verify + safe staged restore
        bk = client.post("/api/v1/index/backup", headers=hdr)
        assert bk.status_code == 200 and bk.json()["verified"] is True
        fname = bk.json()["filename"]
        assert len(client.get("/api/v1/index/backups", headers=hdr).json()) == 1
        ver = client.post("/api/v1/index/backups/verify", headers=hdr, json={"filename": fname})
        assert ver.status_code == 200 and ver.json()["verified"] is True
        bad_rest = client.post(
            "/api/v1/index/restore",
            headers=hdr,
            json={"filename": fname, "confirmation_token": "WRONG"},
        )
        assert bad_rest.status_code == 400
        ok_rest = client.post(
            "/api/v1/index/restore",
            headers=hdr,
            json={"filename": fname, "confirmation_token": f"RESTORE:{fname}"},
        )
        assert ok_rest.status_code == 200 and ok_rest.json()["integrity_ok"] is True


def test_extended_query_grammar_and_multilingual_profiles() -> None:
    analyzer = TextAnalyzer(enable_stemming=True)

    # Parenthesis bug fix: (alpha OR beta) must preserve grouping
    p_paren = parse_search_query("(alpha OR beta) AND gamma", analyzer)
    assert p_paren.has_explicit_or is True and p_paren.has_explicit_and is True

    p_ops = parse_search_query(
        'NOT spam -intitle:draft filetype:pdf author:"Ada Lovelace" '
        "after:2025-01-01 before:2026-12-31 collection:Research alpha NEAR/3 beta",
        analyzer,
    )
    assert "spam" in p_ops.must_not_terms
    assert "draft" in p_ops.excluded_title_terms
    assert "pdf" in p_ops.file_types
    assert p_ops.author_query == "ada lovelace"
    assert p_ops.after_date == "2025-01-01"
    assert p_ops.before_date == "2026-12-31"
    assert p_ops.collection_name == "Research"
    assert p_ops.near_clauses == (("alpha", "beta", 3),)

    # Indic vowel matras preserved & never English-stemmed
    hi_tokens = analyzer.tokenize("निजी खोज इंजन की गोपनीयता", language="hi")
    assert "निजी" in hi_tokens and "खोज" in hi_tokens and "गोपनीयता" in hi_tokens
    bn_tokens = analyzer.tokenize("ব্যক্তিগত অনুসন্ধান ইঞ্জিন", language="bn")
    assert "অনুসন্ধান" in bn_tokens
    or_tokens = analyzer.tokenize("ବ୍ୟକ୍ତିଗତ ସନ୍ଧାନ ଇଞ୍ଜିନ", language="or")
    assert "ସନ୍ଧାନ" in or_tokens
    # CJK bigrams with character spans
    ja_spans = analyzer.tokenize_with_spans("検索エンジン", language="ja")
    assert any(s.normalized == "検索" for s in ja_spans)
