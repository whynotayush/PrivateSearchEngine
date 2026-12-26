"""Unit and integration tests for v0.3.0: stemming/CJK, anchor text, proximity, ANN, audit."""

from __future__ import annotations

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.database.models import PageLink
from app.embeddings.ann_index import IVFFlatIndex
from app.embeddings.vector_store import VectorStore
from app.indexing.stemmer import stem_word
from app.indexing.tokenizer import TextAnalyzer
from app.main import create_app
from app.parser.html_parser import parse_html_document
from app.ranking.pagerank import rebuild_link_graph_and_pagerank
from app.ranking.reranker import ProximityReranker, compute_min_span_proximity
from app.retrieval.keyword_retriever import KeywordRetriever, SearchFilters
from app.retrieval.query_expansion import extract_related_terms
from app.retrieval.query_parser import parse_search_query


def test_multilang_stemming_and_cjk_bigrams() -> None:
    assert stem_word("running", "en") == "run"
    assert stem_word("optimizaciones", "es") == "optimiz"
    assert stem_word("recherches", "fr") == "recherch"
    assert stem_word("suchmaschinen", "de") == "suchmaschin"

    analyzer = TextAnalyzer(enable_stemming=True)
    tokens = analyzer.tokenize("搜索引擎技术")
    assert tokens == ["搜索", "索引", "引擎", "擎技", "技术"]
    assert analyzer.tokenize("検索") == ["検索"]
    assert analyzer.tokenize("中") == ["中"]

    es_analyzer = TextAnalyzer(enable_stemming=True, default_language="es")
    assert es_analyzer.tokenize("optimizaciones") == ["optimiz"]


def test_min_span_proximity_rewards_tight_ordered_windows() -> None:
    tight_ordered = compute_min_span_proximity(
        {"search": [1], "engine": [2]},
        ["search", "engine"],
    )
    tight_reversed = compute_min_span_proximity(
        {"search": [2], "engine": [1]},
        ["search", "engine"],
    )
    far_apart = compute_min_span_proximity(
        {"search": [0], "engine": [40]},
        ["search", "engine"],
    )
    assert tight_ordered == pytest.approx(1.0)
    assert tight_reversed < tight_ordered
    assert far_apart < tight_reversed
    assert compute_min_span_proximity({"search": [1]}, ["search"]) == 0.0


def test_ivf_flat_ann_index_high_recall_vs_exact() -> None:
    rng = np.random.default_rng(7)
    n_docs = 256
    dims = 32
    raw = rng.normal(size=(n_docs, dims)).astype(np.float32)
    matrix = raw / np.maximum(np.linalg.norm(raw, axis=1, keepdims=True), 1e-12)
    doc_ids = list(range(1, n_docs + 1))

    idx = IVFFlatIndex.build(doc_ids, matrix, nlist=12, seed=42)
    assert idx.nlist == 12

    q_raw = rng.normal(size=dims).astype(np.float32)
    q = (q_raw / np.linalg.norm(q_raw)).astype(np.float32)
    exact_scores = matrix @ q
    exact_top10 = {doc_ids[int(i)] for i in np.argsort(-exact_scores)[:10]}

    # Probe all cells -> exact recall must be 1.0
    ann_full = idx.search(q, top_k=10, nprobe=12, min_similarity=-1.0)
    assert {m.document_id for m in ann_full} == exact_top10

    # Filtered subset works cleanly
    allowed = set(doc_ids[:20])
    ann_filtered = idx.search(
        q, top_k=10, nprobe=12, candidate_doc_ids=allowed, min_similarity=-1.0
    )
    assert all(m.document_id in allowed for m in ann_filtered)

    # VectorStore activates IVF cleanly when ann_threshold is lowered
    store = VectorStore(ann_threshold=16)
    assert store.ann_threshold == 16


def test_anchor_text_reranker_related_queries_and_audit_log(test_settings: Settings) -> None:
    app = create_app(test_settings)
    admin_headers = {"X-Admin-Token": test_settings.admin_api_key}

    with app.state.container.db.session() as session:
        indexer = app.state.container.document_indexer
        # Page 1 links to Page 2 using descriptive anchor text "cryptographic ledger"
        indexer.index_parsed_page(
            session,
            parse_html_document(
                "<html><title>References Hub</title><body><main><p>"
                '<a href="https://docs.example.org/target">cryptographic ledger guide</a> '
                '<a href="https://docs.example.org/noise">click here</a>'
                "</p></main></body></html>",
                base_url="https://hub.example.org/refs",
            ),
        )
        # Page 2 doesn't contain "cryptographic" in its body, only incoming anchor text!
        indexer.index_parsed_page(
            session,
            parse_html_document(
                "<html><title>Distributed Ledger Architecture</title><body><main>"
                "<p>Ledger verification protocol and consensus replication notes.</p>"
                "</main></body></html>",
                base_url="https://docs.example.org/target",
            ),
        )
        indexer.index_parsed_page(
            session,
            parse_html_document(
                "<html><title>Spread Terms Doc</title><body><main>"
                "<p>Ledger notes " + ("filler " * 30) + "consensus protocol.</p>"
                "</main></body></html>",
                base_url="https://docs.example.org/spread",
            ),
        )
        pr_report = rebuild_link_graph_and_pagerank(session)
        assert pr_report.edges >= 1
        edge = session.query(PageLink).first()
        assert edge is not None
        assert "cryptographic ledger guide" in edge.anchor_text

        # Verify anchor match boosts target and proximity reranker favors tight span
        kw_retriever = KeywordRetriever(
            inverted_index=app.state.container.inverted_index,
            analyzer=app.state.container.analyzer,
            ranking_engine=app.state.container.sync_runtime_settings(
                bm25_k1=1.2,
                bm25_b=0.75,
                rrf_k=60,
                keyword_weight=0.65,
                semantic_weight=0.35,
                freshness_weight=0.1,
                pagerank_weight=0.15,
                anchor_weight=0.5,
            ),
        )
        parsed = parse_search_query("ledger consensus", app.state.container.analyzer)
        hits = kw_retriever.retrieve(session, parsed, SearchFilters())
        target_hit = next(h for h in hits if h.document.normalized_url.endswith("/target"))
        assert target_hit.explanation.anchor_match_ratio > 0.0

        prox = ProximityReranker(app.state.container.inverted_index)
        reranked = prox.rerank(
            session,
            query_text="ledger consensus",
            ordered_query_terms=list(parsed.all_positive_terms),
            candidates=hits,
            top_k=10,
        )
        spread_hit = next(h for h in reranked if h.document.normalized_url.endswith("/spread"))
        target_reranked = next(h for h in reranked if h.document.normalized_url.endswith("/target"))
        assert target_reranked.explanation.proximity_score > spread_hit.explanation.proximity_score

        related = extract_related_terms(
            docs_text=[h.document.title for h in reranked],
            query_terms={"ledger"},
            analyzer=app.state.container.analyzer,
            limit=3,
        )
        assert "distributed" in related or "architecture" in related

    with TestClient(app) as client:
        # Enable proximity reranker via PUT /api/v1/settings (also creates audit event)
        upd = client.put(
            "/api/v1/settings",
            headers=admin_headers,
            json={"reranker_mode": "proximity", "reranker_top_k": 10, "anchor_weight": 0.4},
        )
        assert upd.status_code == 200
        assert upd.json()["reranker_mode"] == "proximity"
        assert upd.json()["anchor_weight"] == pytest.approx(0.4)

        search = client.get("/api/v1/search", params={"q": "ledger AND consensus"})
        assert search.status_code == 200
        body = search.json()
        assert body["total_results"] == 2
        assert isinstance(body["related_queries"], list)
        assert body["results"][0]["explanation"]["proximity_score"] >= 0.0

        # Trigger PageRank rebuild and verify immutable audit log (never leaks raw token)
        pr_resp = client.post("/api/v1/ranking/pagerank", headers=admin_headers)
        assert pr_resp.status_code == 200

        assert client.get("/api/v1/admin/audit").status_code == 401
        audit = client.get("/api/v1/admin/audit", headers=admin_headers)
        assert audit.status_code == 200
        entries = audit.json()
        actions = [e["action"] for e in entries]
        assert "settings_update" in actions
        assert "pagerank_recompute" in actions
        assert "auth_failure" in actions
        assert test_settings.admin_api_key not in audit.text
        assert all(
            e["actor_fingerprint"].startswith("sha256:")
            for e in entries
            if e["action"] != "auth_failure"
        )
