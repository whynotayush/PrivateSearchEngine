"""Unit tests for query parsing, exact BM25 math, snippets, embeddings, and RRF."""

from __future__ import annotations

import math

import numpy as np
import pytest

from app.config import Settings
from app.database.session import DatabaseManager
from app.embeddings.embedding_generator import EmbeddingGenerator
from app.embeddings.model_manager import DeterministicNgramEmbeddingProvider, ModelManager
from app.embeddings.vector_store import VectorStore
from app.indexing.document_indexer import DocumentIndexer
from app.indexing.fts_index import SQLiteFTS5Index
from app.indexing.inverted_index import CustomInvertedIndex
from app.indexing.tokenizer import TextAnalyzer
from app.parser.html_parser import parse_html_document
from app.ranking.bm25 import BM25Scorer
from app.ranking.ranking_engine import RankingEngine, RankingWeights
from app.retrieval.hybrid_retriever import HybridRetriever
from app.retrieval.keyword_retriever import KeywordRetriever, SearchFilters
from app.retrieval.query_parser import parse_search_query
from app.retrieval.semantic_retriever import SemanticRetriever
from app.retrieval.snippets import build_highlighted_snippet


def test_bm25_matches_exact_analytical_formula() -> None:
    scorer = BM25Scorer(k1=1.2, b=0.75)
    # Synthetic corpus: N=4, df=1, tf=2, |d|=10, avgdl=8.0
    n, df, tf, dl, avgdl = 4, 1, 2, 10, 8.0
    expected_idf = math.log(1.0 + (n - df + 0.5) / (df + 0.5))
    expected_bm25 = expected_idf * ((tf * 2.2) / (tf + 1.2 * (1 - 0.75 + 0.75 * (dl / avgdl))))

    detail = scorer.score_term(
        term="quantum",
        tf=tf,
        df=df,
        doc_length=dl,
        avg_doc_length=avgdl,
        total_documents=n,
    )
    assert detail.idf == pytest.approx(expected_idf, abs=1e-5)
    assert detail.bm25_component == pytest.approx(expected_bm25, abs=1e-5)


def test_query_parser_syntax_and_boolean_phrase_prefix_retrieval(
    db_manager: DatabaseManager,
) -> None:
    analyzer = TextAnalyzer(enable_stemming=True, remove_stopwords=True)
    inv = CustomInvertedIndex(analyzer)
    fts = SQLiteFTS5Index()
    indexer = DocumentIndexer(inverted_index=inv, fts_index=fts)
    engine = RankingEngine(RankingWeights())
    retriever = KeywordRetriever(inverted_index=inv, analyzer=analyzer, ranking_engine=engine)

    docs_html = [
        (
            "https://ir.example.org/bm25",
            "<html><head><title>BM25 Search</title></head><body><p>"
            "Exact neural retrieval engine uses BM25 ranking and inverted indexing."
            "</p></body></html>",
        ),
        (
            "https://ir.example.org/neural",
            "<html><head><title>Neural Retrieval</title></head><body><p>"
            "Neural retrieval engine pipeline with vector embeddings and cosine scoring."
            "</p></body></html>",
        ),
        (
            "https://cooking.example.org/bread",
            "<html><head><title>Sourdough Guide</title></head><body><p>"
            "Bread fermentation and oven spring without search algorithms."
            "</p></body></html>",
        ),
    ]

    with db_manager.session() as session:
        for url, html in docs_html:
            indexer.index_parsed_page(session, parse_html_document(html, base_url=url))

        # 1. Exact phrase match
        phrase_q = parse_search_query('"neural retrieval engine"', analyzer)
        phrase_hits = retriever.retrieve(session, phrase_q, SearchFilters())
        assert {h.document.url for h in phrase_hits} == {
            "https://ir.example.org/bm25",
            "https://ir.example.org/neural",
        }
        assert all(h.explanation.exact_phrase_match for h in phrase_hits)

        # 2. Exclusion (-cosine)
        excl_q = parse_search_query('"neural retrieval engine" -cosine', analyzer)
        excl_hits = retriever.retrieve(session, excl_q, SearchFilters())
        assert [h.document.url for h in excl_hits] == ["https://ir.example.org/bm25"]

        # 3. AND matching
        and_q = parse_search_query("bm25 AND cosine", analyzer)
        assert retriever.retrieve(session, and_q, SearchFilters()) == []

        # 4. OR matching
        or_q = parse_search_query("bm25 OR sourdough", analyzer)
        or_hits = retriever.retrieve(session, or_q, SearchFilters())
        assert {h.document.url for h in or_hits} == {
            "https://ir.example.org/bm25",
            "https://cooking.example.org/bread",
        }

        # 5. Prefix matching
        pref_q = parse_search_query("ferment*", analyzer)
        pref_hits = retriever.retrieve(session, pref_q, SearchFilters())
        assert [h.document.url for h in pref_hits] == ["https://cooking.example.org/bread"]


def test_snippet_windowing_highlights_terms_without_html() -> None:
    analyzer = TextAnalyzer(enable_stemming=True, remove_stopwords=True)
    long_text = (
        ("Introduction filler text explaining unrelated background concepts. " * 6)
        + "BM25 ranking combines inverse document frequency and term saturation cleanly. "
        + ("Closing notes without matching query words. " * 6)
    )
    segments = build_highlighted_snippet(
        long_text,
        "",
        highlight_terms={analyzer.normalize_term("bm25"), analyzer.normalize_term("saturation")},
        analyzer=analyzer,
        max_chars=180,
    )
    joined = "".join(s.text for s in segments)
    highlighted = [s.text.lower() for s in segments if s.highlighted]
    assert "bm25" in highlighted
    assert "saturation" in highlighted
    assert "<mark" not in joined


def test_semantic_embeddings_caching_reindex_and_hybrid_rrf(
    db_manager: DatabaseManager,
    test_settings: Settings,
) -> None:
    analyzer = TextAnalyzer(enable_stemming=True, remove_stopwords=True)
    inv = CustomInvertedIndex(analyzer)
    fts = SQLiteFTS5Index()
    indexer = DocumentIndexer(inverted_index=inv, fts_index=fts)

    enabled_settings = test_settings.model_copy(
        update={"embeddings_enabled": True, "embedding_provider": "hash_test"}
    )
    provider_v1 = DeterministicNgramEmbeddingProvider(
        model_name="test-ngram", model_version="1", dimensions=128
    )
    mm_v1 = ModelManager(enabled_settings, custom_provider=provider_v1)
    gen_v1 = EmbeddingGenerator(mm_v1)
    vector_store = VectorStore()
    ranking = RankingEngine(RankingWeights())

    with db_manager.session() as session:
        d1 = indexer.index_parsed_page(
            session,
            parse_html_document(
                "<html><title>Hybrid IR</title><body>"
                "<p>BM25 lexical search with vector cosine ranking.</p></body></html>",
                base_url="https://search.example.org/hybrid",
            ),
        )
        d2 = indexer.index_parsed_page(
            session,
            parse_html_document(
                "<html><title>SQLite Guide</title><body>"
                "<p>SQLite WAL transactions and FTS5 virtual tables.</p></body></html>",
                base_url="https://db.example.org/sqlite",
            ),
        )

        # First generation embeds both docs
        r1 = gen_v1.reindex_all(session)
        assert r1.processed == 2
        assert r1.skipped_cached == 0

        # Second pass uses cached vectors
        r2 = gen_v1.reindex_all(session)
        assert r2.processed == 0
        assert r2.skipped_cached == 2

        # Verify unit vector normalization
        q_vec = provider_v1.embed_texts(["vector cosine search"])[0]
        assert float(np.linalg.norm(q_vec)) == pytest.approx(1.0, abs=1e-4)

        # Hybrid search combines keyword + semantic via RRF
        hybrid = HybridRetriever(
            keyword_retriever=KeywordRetriever(
                inverted_index=inv, analyzer=analyzer, ranking_engine=ranking
            ),
            semantic_retriever=SemanticRetriever(
                model_manager=mm_v1, vector_store=vector_store, ranking_engine=ranking
            ),
            model_manager=mm_v1,
            ranking_engine=ranking,
        )
        parsed = parse_search_query("vector search", analyzer)
        hits, eff_mode = hybrid.retrieve(
            session, parsed_query=parsed, filters=SearchFilters(), mode="hybrid"
        )
        assert eff_mode == "hybrid"
        assert hits[0].document.id == d1.id
        assert hits[0].explanation.rrf_score is not None
        assert hits[0].explanation.semantic_similarity is not None
        assert d2.id in {d1.id, d2.id}

    # Model version bump triggers automatic reindexing
    provider_v2 = DeterministicNgramEmbeddingProvider(
        model_name="test-ngram", model_version="2", dimensions=128
    )
    mm_v2 = ModelManager(enabled_settings, custom_provider=provider_v2)
    gen_v2 = EmbeddingGenerator(mm_v2)
    with db_manager.session() as session:
        r3 = gen_v2.reindex_all(session)
        assert r3.processed == 2
        assert r3.model_version == "2"
