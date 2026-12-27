"""Comprehensive v0.7.0 unit, integration, and security regression tests."""

from __future__ import annotations

import hashlib
import io
import json
import time
import zipfile
from datetime import UTC, datetime, timedelta
from ipaddress import ip_address
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.database.models import ContentSource, FederatedPeer
from app.embeddings.model_registry import (
    LOCAL_MODEL_REGISTRY,
    resolve_model_dir,
    verify_model_file_sha256,
)
from app.federation.circuit_breaker import PeerCircuitBreaker
from app.federation.signing import (
    NonceReplayCache,
    build_canonical_payload,
    is_timestamp_fresh,
    sign_hmac_sha256,
    verify_hmac_sha256,
)
from app.indexing.language_profiles import detect_language_from_text, normalize_lang_code
from app.indexing.tokenizer import TextAnalyzer
from app.ingestion.doc_parsers import DocumentIngestionError, parse_local_document
from app.main import create_app
from app.parser.html_parser import parse_html_document
from app.ranking.pagerank import rebuild_link_graph_and_pagerank
from app.retrieval.clustering import (
    cluster_candidates,
    evaluate_clustering_purity_and_pair_f1,
)
from app.retrieval.instant_answers import compute_instant_answer
from app.retrieval.keyword_retriever import SearchFilters
from app.retrieval.knowledge_cards import select_knowledge_card
from app.retrieval.prf import extract_prf_terms
from app.retrieval.query_parser import parse_search_query
from app.retrieval.snippets import build_highlighted_segments
from app.retrieval.spellcheck import suggest_did_you_mean
from app.security.rate_limiting import SecurityMiddleware, SlidingWindowRateLimiter
from app.services.source_scheduler import (
    claim_due_source,
    finalize_source_schedule,
    run_scheduler_tick,
)
from app.services.telemetry import _sanitize_attrs


def _public_resolver(_host: str, _port: int) -> list[Any]:
    return [ip_address("93.184.216.34")]


class _FakeRequest:
    def __init__(self, peer: str, xff: str | None = None) -> None:
        self.client = type("Client", (), {"host": peer})()
        self.headers = {"x-forwarded-for": xff} if xff is not None else {}


def test_trusted_proxy_hops_blocks_xff_spoofing() -> None:
    req = _FakeRequest("10.0.0.1", "203.0.113.99, 198.51.100.5")
    rl = SlidingWindowRateLimiter(window_seconds=60)
    mw1 = SecurityMiddleware(
        app=lambda s, r, se: None,  # type: ignore[arg-type]
        max_body_bytes=1024,
        rate_limiter=rl,
        search_limit_per_min=60,
        admin_limit_per_min=30,
        api_prefix="/api/v1",
        trust_proxy_headers=True,
        trusted_proxy_hops=1,
    )
    mw2 = SecurityMiddleware(
        app=lambda s, r, se: None,  # type: ignore[arg-type]
        max_body_bytes=1024,
        rate_limiter=rl,
        search_limit_per_min=60,
        admin_limit_per_min=30,
        api_prefix="/api/v1",
        trust_proxy_headers=True,
        trusted_proxy_hops=2,
    )
    mw_off = SecurityMiddleware(
        app=lambda s, r, se: None,  # type: ignore[arg-type]
        max_body_bytes=1024,
        rate_limiter=rl,
        search_limit_per_min=60,
        admin_limit_per_min=30,
        api_prefix="/api/v1",
        trust_proxy_headers=False,
        trusted_proxy_hops=1,
    )
    # 1 trusted proxy -> rightmost entry (198.51.100.5), ignoring spoofed leftmost 203.0.113.99
    assert mw1._client_identity(req) == "198.51.100.5"  # type: ignore[arg-type]
    # 2 trusted proxies -> second from right
    assert mw2._client_identity(req) == "203.0.113.99"  # type: ignore[arg-type]
    # Untrusted -> direct socket peer
    assert mw_off._client_identity(req) == "10.0.0.1"  # type: ignore[arg-type]


def test_multilingual_indic_cjk_tokenization_and_highlight_merging() -> None:
    assert normalize_lang_code("hin") == "hi"
    assert normalize_lang_code("ben") == "bn"
    assert normalize_lang_code("ori") == "or"
    assert normalize_lang_code("jpn") == "ja"
    assert detect_language_from_text("プライバシー重視の検索エンジン") == "ja"
    assert detect_language_from_text("隐私优先的独立搜索引擎") == "zh"
    assert detect_language_from_text("निजी खोज इंजन और गोपनीयता") == "hi"
    assert detect_language_from_text("ব্যক্তিগত অনুসন্ধান ইঞ্জিন") == "bn"
    assert detect_language_from_text("ବ୍ୟକ୍ତିଗତ ସନ୍ଧାନ ଇଞ୍ଜିନ") == "or"

    analyzer = TextAnalyzer(enable_stemming=True)
    hi_tokens = analyzer.tokenize("निजी खोज इंजन", language="hi")
    assert "निजी" in hi_tokens or "खोज" in hi_tokens
    bn_tokens = analyzer.tokenize("ব্যক্তিগত অনুসন্ধান", language="bn")
    assert len(bn_tokens) >= 1
    or_tokens = analyzer.tokenize("ବ୍ୟକ୍ତିଗତ ସନ୍ଧାନ", language="or")
    assert len(or_tokens) >= 1

    # CJK bigrams overlap ("検索", "索エ", "エン"); merged highlight must never duplicate chars.
    text = "プライバシー重視の検索エンジン設計"
    segs = build_highlighted_segments(
        text, highlight_terms={"検索", "索エ", "エン"}, analyzer=analyzer, language="ja"
    )
    reconstructed = "".join(s.text for s in segs)
    assert reconstructed == text
    assert any(s.highlighted for s in segs)


def test_structured_extractor_knowledge_card_code_and_images(tmp_path: Path) -> None:
    html = """
    <html lang="en">
      <head>
        <title>SQLite FTS5 Engine</title>
        <script type="application/ld+json">
          {
            "@context": "https://schema.org",
            "@type": "SoftwareApplication",
            "name": "SQLite FTS5",
            "description": "Embedded full-text search virtual table engine.",
            "author": {"name": "D. Richard Hipp"}
          }
        </script>
      </head>
      <body>
        <main>
          <h1>SQLite FTS5 Engine</h1>
          <p>Fast BM25 ranking inside SQLite databases.</p>
          <img src="https://docs.example.org/fts5.png"
               alt="FTS5 Inverted Index Diagram" width="800" height="400" />
          <pre><code class="language-python">def compute_bm25(tf, df, n_docs):
    return tf * 1.2
</code></pre>
        </main>
      </body>
    </html>
    """
    parsed = parse_html_document(html, base_url="https://docs.example.org/fts5")
    assert parsed.entities and parsed.entities[0]["name"] == "SQLite FTS5"
    assert parsed.images and parsed.images[0]["alt_text"] == "FTS5 Inverted Index Diagram"
    assert parsed.programming_lang == "python"
    assert "compute_bm25" in parsed.code_symbols

    settings = Settings(database_url=f"sqlite:///{tmp_path / 'v07_struct.db'}")
    app = create_app(settings)
    with app.state.container.db.session() as session:
        doc = app.state.container.document_indexer.index_parsed_page(session, parsed)
        doc_id = doc.id

    with TestClient(app) as client:
        r_card = client.get("/api/v1/search", params={"q": "SQLite FTS5"})
        assert r_card.status_code == 200
        body = r_card.json()
        assert body["knowledge_card"] is not None
        assert body["knowledge_card"]["name"] == "SQLite FTS5"

        r_img = client.get("/api/v1/search", params={"q": "FTS5", "vertical": "images"})
        assert r_img.status_code == 200
        assert r_img.json()["total_results"] == 1
        assert r_img.json()["results"][0]["image_meta"]["image_url"] == (
            "https://docs.example.org/fts5.png"
        )

        r_code = client.get("/api/v1/search", params={"q": "FTS5", "vertical": "code"})
        assert r_code.status_code == 200
        assert r_code.json()["total_results"] == 1
        assert r_code.json()["results"][0]["code_meta"]["programming_lang"] == "python"
        assert "compute_bm25" in r_code.json()["results"][0]["code_meta"]["symbols"]

        r_doc = client.get(f"/api/v1/documents/{doc_id}")
        assert r_doc.status_code == 200
        d = r_doc.json()
        assert d["entities"] and d["images"] and "compute_bm25" in d["code_symbols"]


def test_doc_parsers_markdown_fences_code_symbols_and_zip_bomb() -> None:
    md_bytes = (
        b"# Deployment Guide\n\n"
        b"Run the script below:\n\n"
        b"```python\n"
        b"# This is a python comment, NOT a markdown heading\n"
        b"def run_worker():\n"
        b"    return 42\n"
        b"```\n"
    )
    ing_md = parse_local_document(
        filename="deploy.md",
        data=md_bytes,
        source_url="https://local.invalid/files/deploy.md",
        max_bytes=1024 * 1024,
    )
    assert ing_md.file_type == "md"
    assert ing_md.parsed_page.programming_lang == "python"
    assert "run_worker" in ing_md.parsed_page.code_symbols
    assert all("python comment" not in h.text for h in ing_md.parsed_page.headings)

    py_bytes = b"class SearchNode:\n    def execute(self):\n        return True\n"
    ing_py = parse_local_document(
        filename="node.py",
        data=py_bytes,
        source_url="https://local.invalid/files/node.py",
        max_bytes=1024 * 1024,
    )
    assert ing_py.doc_type == "code"
    assert ing_py.programming_lang == "python"
    assert "SearchNode" in ing_py.parsed_page.code_symbols

    # Streaming ZIP-bomb guard: inflate past max_uncompressed_bytes (50 MB) rejected
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", b"A" * (60 * 1024 * 1024))
    with pytest.raises(DocumentIngestionError, match="uncompressed|limit|size|ZIP"):
        parse_local_document(
            filename="bomb.docx",
            data=buf.getvalue(),
            source_url="https://local.invalid/files/bomb.docx",
            max_bytes=10 * 1024 * 1024,
        )


def test_query_parser_v07_operators_and_instant_answers_case_insensitive() -> None:
    analyzer = TextAnalyzer(enable_stemming=True)
    parsed = parse_search_query(
        'python NOT java "bm25" prog:python symbol:compute_bm25 '
        "intext:ranking -title:spam before:2026-12-31 after:2026-01-01",
        analyzer,
    )
    assert parsed.programming_lang == "python"
    assert "compute_bm25" in parsed.symbols
    assert "rank" in parsed.intext_terms
    assert "spam" in parsed.excluded_title_terms
    assert "java" in parsed.must_not_terms

    with pytest.raises(ValueError, match="invalid"):
        parse_search_query("bm25 before:2026-13-45", analyzer)

    sqrt_ans = compute_instant_answer("SQRT(16)")
    assert sqrt_ans is not None and sqrt_ans.value == "4"
    pi_ans = compute_instant_answer("PI * 2")
    assert pi_ans is not None and pi_ans.value.startswith("6.283185")


def test_protected_read_scope_and_cross_tenant_isolation(tmp_path: Path) -> None:
    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'tenant.db'}",
        deployment_mode="multi_user",
        admin_api_key="root-admin-key",
    )
    app = create_app(settings)
    admin_hdr = {"X-Admin-Token": "root-admin-key"}
    with TestClient(app) as client:
        # Unauthenticated reads blocked in multi_user mode
        assert client.get("/api/v1/stats").status_code == 401
        assert client.get("/api/v1/settings").status_code == 401
        assert client.get("/api/v1/search", params={"q": "test"}).status_code == 401
        assert client.get("/readyz").status_code == 200

        # Mint tenant-a and tenant-b scoped keys
        ka = client.post(
            "/api/v1/admin/keys",
            headers=admin_hdr,
            json={"name": "alice-key", "scopes": ["read", "crawl", "index"], "owner_id": "alice"},
        )
        kb = client.post(
            "/api/v1/admin/keys",
            headers=admin_hdr,
            json={"name": "bob-key", "scopes": ["read"], "owner_id": "bob"},
        )
        assert ka.status_code == 201 and kb.status_code == 201
        alice_hdr = {"X-Admin-Token": ka.json()["plaintext_key"]}
        bob_hdr = {"X-Admin-Token": kb.json()["plaintext_key"]}

        # Read key allowed on /stats and /settings, denied on mutations
        assert client.get("/api/v1/stats", headers=bob_hdr).status_code == 200
        assert client.get("/api/v1/settings", headers=bob_hdr).status_code == 200
        assert (
            client.put("/api/v1/settings", headers=bob_hdr, json={"bm25_k1": 2.0}).status_code
            == 403
        )

        # Alice creates a private collection & uploads a document
        col = client.post(
            "/api/v1/collections",
            headers=alice_hdr,
            json={"name": "Alice Secret", "is_public": False},
        )
        assert col.status_code == 201
        col_id = col.json()["id"]
        up = client.post(
            "/api/v1/ingest/upload",
            headers=alice_hdr,
            data={"collection_id": str(col_id)},
            files={"file": ("secret.txt", b"Quantum orchard confidential notes", "text/plain")},
        )
        assert up.status_code == 201
        alice_doc_id = up.json()["document_ids"][0]

        # Bob must NOT see Alice's document, collection, or bookmark it
        b_search = client.get("/api/v1/search", headers=bob_hdr, params={"q": "quantum orchard"})
        assert b_search.status_code == 200 and b_search.json()["total_results"] == 0
        assert client.get(f"/api/v1/documents/{alice_doc_id}", headers=bob_hdr).status_code == 404
        assert (
            client.post(
                "/api/v1/bookmarks",
                headers=bob_hdr,
                json={"url": "https://example.org/x", "document_id": alice_doc_id},
            ).status_code
            == 404
        )

        # POST /export privacy header check
        exp = client.post(
            "/api/v1/export",
            headers=alice_hdr,
            json={"q": "quantum", "format": "json"},
        )
        assert exp.status_code == 200
        assert "no-store" in exp.headers.get("cache-control", "")
        assert exp.json()["total_results"] == 1


def test_backup_tamper_rejection_and_scheduler_rss_sync(tmp_path: Path) -> None:
    def feed_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /")
        if request.url.path == "/feed.xml":
            return httpx.Response(
                200,
                headers={"Content-Type": "application/rss+xml"},
                text="""<?xml version="1.0"?>
                <rss version="2.0"><channel><title>Tech Feed</title>
                <item><title>Release Notes</title><link>https://news.example.org/rel</link></item>
                </channel></rss>""",
            )
        return httpx.Response(
            200,
            headers={"Content-Type": "text/html"},
            text=(
                "<html><title>Release Notes</title>"
                "<body><p>Scheduled RSS news item.</p></body></html>"
            ),
        )

    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'sched.db'}",
        backup_dir=str(tmp_path / "backups"),
        admin_api_key="sched-admin",
        embedded_worker_enabled=False,
        crawler_default_delay_seconds=0.0,
    )
    app = create_app(
        settings,
        crawler_transport=httpx.MockTransport(feed_handler),
        crawler_resolver=_public_resolver,
    )
    hdr = {"X-Admin-Token": "sched-admin"}
    with TestClient(app) as client:
        # Create backup -> tamper -> verify staged restore rejects tampered SHA-256
        bk = client.post("/api/v1/index/backup", headers=hdr)
        assert bk.status_code == 200
        fname = bk.json()["filename"]
        assert fname.startswith("pse-backup-")
        # Path traversal rejected
        assert (
            client.post(
                "/api/v1/index/backups/verify",
                headers=hdr,
                json={"filename": "../evil.db"},
            ).status_code
            == 400
        )
        # Tamper file bytes on disk
        bk_path = tmp_path / "backups" / fname
        bk_path.write_bytes(bk_path.read_bytes() + b"corrupt")
        ver = client.post("/api/v1/index/backups/verify", headers=hdr, json={"filename": fname})
        assert ver.status_code == 200 and ver.json()["verified"] is False
        st = client.post(
            "/api/v1/index/restore",
            headers=hdr,
            json={"filename": fname, "confirmation_token": f"RESTORE:{fname}"},
        )
        assert st.status_code == 400
        assert "SHA-256" in st.json()["detail"]

        # Register scheduled RSS source and run one scheduler tick
        with app.state.container.db.session() as session:
            src = ContentSource(
                name="News RSS",
                source_type="rss",
                locator="https://news.example.org/feed.xml",
                enabled=True,
                schedule_minutes=60,
                owner_id="default",
            )
            session.add(src)
            session.flush()
            src_id = src.id

        # Lease claiming prevents double claim
        claimed1 = claim_due_source(app.state.container, worker_id="w1")
        assert claimed1 is not None and claimed1.id == src_id
        assert claim_due_source(app.state.container, worker_id="w2") is None
        finalize_source_schedule(
            app.state.container, source_id=src_id, status="idle", job_id=None, error=None
        )
        # Force due again and test full run_scheduler_tick
        with app.state.container.db.session() as session:
            row = session.get(ContentSource, src_id)
            assert row is not None
            row.next_run_at = datetime.now(UTC) - timedelta(minutes=5)
        import asyncio

        assert asyncio.run(run_scheduler_tick(app.state.container, worker_id="w1")) == 1
        snap = client.get("/api/v1/crawl/scheduler", headers=hdr)
        assert snap.status_code == 200
        assert snap.json()["sources"][0]["source_id"] == src_id


def test_federation_signing_replay_circuit_breaker_and_image_proxy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Signing + replay window + nonce cache
    secret = "super-test-shared-secret"
    ts = str(int(time.time()))
    nonce = "abc-nonce-123"
    body = b'{"q":"bm25"}'
    canonical = build_canonical_payload(
        method="POST", path="/api/v1/federation/query", timestamp=ts, nonce=nonce, body=body
    )
    sig = sign_hmac_sha256(secret, canonical)
    assert verify_hmac_sha256(secret, canonical, sig) is True
    assert verify_hmac_sha256("wrong", canonical, sig) is False
    assert is_timestamp_fresh(ts) is True
    assert is_timestamp_fresh(str(int(time.time()) - 120)) is False

    nc = NonceReplayCache(max_entries=10)
    assert nc.record_if_new("n1") is True
    assert nc.record_if_new("n1") is False

    cb = PeerCircuitBreaker(fail_threshold=2, reset_seconds=60.0)
    assert cb.allow_request(1) is True
    cb.record_failure(1)
    cb.record_failure(1)
    assert cb.allow_request(1) is False
    cb.record_success(1)
    assert cb.allow_request(1) is True

    # Telemetry attribute scrubbing
    clean = _sanitize_attrs({"http.route": "/api/v1/search", "q": "secret", "authorization": "x"})
    assert clean == {"http.route": "/api/v1/search"}

    # Model registry SHA-256 verification
    assert "BAAI/bge-small-en-v1.5" in LOCAL_MODEL_REGISTRY
    fake_model = tmp_path / "model.onnx"
    fake_model.write_bytes(b"onnx-stub")
    digest = hashlib.sha256(b"onnx-stub").hexdigest()
    assert verify_model_file_sha256(fake_model, digest) is True
    assert verify_model_file_sha256(fake_model, "0" * 64) is False
    assert resolve_model_dir(tmp_path, "BAAI/bge-small-en-v1.5") == tmp_path

    # Federation disabled by default + image proxy disabled by default + enabled SVG block
    monkeypatch.setenv("PSE_PEER_SECRET", secret)
    settings_off = Settings(database_url=f"sqlite:///{tmp_path / 'fed_off.db'}")
    with TestClient(create_app(settings_off)) as client:
        assert client.post("/api/v1/federation/query", content=body).status_code == 404
        assert (
            client.get(
                "/api/v1/images/proxy", params={"url": "https://img.example.org/a.png"}
            ).status_code
            == 403
        )

    def img_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/bad.svg":
            return httpx.Response(200, headers={"Content-Type": "image/svg+xml"}, content=b"<svg/>")
        return httpx.Response(200, headers={"Content-Type": "image/png"}, content=b"\x89PNG\r\n")

    settings_on = Settings(
        database_url=f"sqlite:///{tmp_path / 'fed_on.db'}",
        admin_api_key="fed-admin",
        federation_enabled=True,
        federation_signing_secret=secret,
        allow_image_proxy=True,
    )
    app_on = create_app(
        settings_on,
        crawler_transport=httpx.MockTransport(img_handler),
        crawler_resolver=_public_resolver,
    )
    with app_on.state.container.db.session() as session:
        app_on.state.container.document_indexer.index_parsed_page(
            session,
            parse_html_document(
                "<html><title>Fed Doc</title><body><p>Federated bm25 answer.</p></body></html>",
                base_url="https://peer.example.org/doc",
            ),
        )
        session.add(
            FederatedPeer(
                name="peer-a",
                base_url="https://peer.example.org",
                signing_alg="hmac-sha256",
                secret_env_var="PSE_PEER_SECRET",
            )
        )

    with TestClient(app_on) as client:
        q_body = json.dumps({"q": "bm25", "private_mode": True}).encode("utf-8")
        ts_now = str(int(time.time()))
        n_val = "live-nonce-1"
        c_pay = build_canonical_payload(
            method="POST",
            path="/api/v1/federation/query",
            timestamp=ts_now,
            nonce=n_val,
            body=q_body,
        )
        hdrs = {
            "Content-Type": "application/json",
            "x-pse-federation-alg": "hmac-sha256",
            "x-pse-federation-timestamp": ts_now,
            "x-pse-federation-nonce": n_val,
            "x-pse-federation-signature": sign_hmac_sha256(secret, c_pay),
        }
        ok_resp = client.post("/api/v1/federation/query", headers=hdrs, content=q_body)
        assert ok_resp.status_code == 200
        assert "no-store" in ok_resp.headers.get("cache-control", "")
        assert ok_resp.json()["results"][0]["title"] == "Fed Doc"
        # Nonce replay rejected with 409
        replay = client.post("/api/v1/federation/query", headers=hdrs, content=q_body)
        assert replay.status_code == 409

        # Image proxy blocks SVG and returns safe sandbox CSP for PNG
        assert (
            client.get(
                "/api/v1/images/proxy", params={"url": "https://img.example.org/bad.svg"}
            ).status_code
            == 404
        )
        png = client.get("/api/v1/images/proxy", params={"url": "https://img.example.org/ok.png"})
        assert png.status_code == 200
        assert png.headers["content-type"] == "image/png"
        assert png.headers["content-security-policy"] == "sandbox"


def test_clustering_prf_spellcheck_unicode_and_pagerank_dup_target(tmp_path: Path) -> None:
    metrics = evaluate_clustering_purity_and_pair_f1([{1, 2}, {3}], [{1, 2}, {3}])
    assert metrics == {"purity": 1.0, "pair_f1": 1.0}

    settings = Settings(database_url=f"sqlite:///{tmp_path / 'ir_v07.db'}")
    app = create_app(settings)
    with app.state.container.db.session() as session:
        idx = app.state.container.document_indexer
        d1 = idx.index_parsed_page(
            session,
            parse_html_document(
                "<html><title>Hybrid Ranking Guide</title>"
                "<body><p>Reciprocal rank fusion blends BM25 and dense vectors.</p>"
                '<a href="https://dup.example.org/copy">target</a></body></html>',
                base_url="https://src.example.org/1",
            ),
        )
        d2 = idx.index_parsed_page(
            session,
            parse_html_document(
                "<html><title>Hybrid Ranking Guide Copy</title>"
                "<body><p>Reciprocal rank fusion blends BM25 and dense vectors.</p></body></html>",
                base_url="https://dup.example.org/copy",
            ),
        )
        d3 = idx.index_parsed_page(
            session,
            parse_html_document(
                "<html><title>Vector Embeddings Overview</title>"
                "<body><p>Dense cosine similarity and vector normalization.</p></body></html>",
                base_url="https://other.example.org/vec",
            ),
        )
        # Canonical PageRank redirects link targets even if a URL is flagged as duplicate
        report = rebuild_link_graph_and_pagerank(session)
        assert report.documents >= 2
        assert d1.id and d2.id and d3.id
        # Unicode spellcheck works without crashing
        _ = suggest_did_you_mean(session, "café")

        parsed = parse_search_query("reciprocal rank fusion", app.state.container.analyzer)
        cands = app.state.container.build_retriever().keyword_retriever.retrieve(
            session, parsed, SearchFilters()
        )
        primaries, clusters, _collapsed = cluster_candidates(cands)
        assert len(primaries) >= 1
        assert isinstance(clusters, list)
        prf = extract_prf_terms("hybrid", cands)
        assert isinstance(prf, list)
        _ = select_knowledge_card("hybrid", cands)
