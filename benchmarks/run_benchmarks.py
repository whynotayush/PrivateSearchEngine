"""Reproducible benchmark suite for parsing, indexing, embeddings, and search latency."""

from __future__ import annotations

import json
import os
import statistics
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path

# Allow running directly from repo root or benchmarks/
BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import Settings  # noqa: E402
from app.database.session import DatabaseManager  # noqa: E402
from app.embeddings.embedding_generator import EmbeddingGenerator  # noqa: E402
from app.embeddings.model_manager import (  # noqa: E402
    DeterministicNgramEmbeddingProvider,
    ModelManager,
)
from app.embeddings.vector_store import VectorStore  # noqa: E402
from app.indexing.document_indexer import DocumentIndexer  # noqa: E402
from app.indexing.fts_index import SQLiteFTS5Index  # noqa: E402
from app.indexing.inverted_index import CustomInvertedIndex  # noqa: E402
from app.indexing.tokenizer import TextAnalyzer  # noqa: E402
from app.parser.html_parser import ParsedPage, parse_html_document  # noqa: E402
from app.ranking.ranking_engine import RankingEngine, RankingWeights  # noqa: E402
from app.retrieval.hybrid_retriever import HybridRetriever  # noqa: E402
from app.retrieval.keyword_retriever import KeywordRetriever, SearchFilters  # noqa: E402
from app.retrieval.query_parser import parse_search_query  # noqa: E402
from app.retrieval.semantic_retriever import SemanticRetriever  # noqa: E402

TOPICS = [
    ("bm25", "Okapi BM25 ranking term saturation inverse document frequency retrieval"),
    (
        "crawler",
        "Asynchronous web crawler frontier politeness robots delay normalization",
    ),
    ("sqlite", "SQLite FTS5 write ahead logging transactional postings inverted index"),
    (
        "security",
        "SSRF private IP blocking DNS rebinding redirect validation sanitization",
    ),
    (
        "hybrid",
        "Reciprocal Rank Fusion cosine similarity vector embeddings normalization",
    ),
    (
        "parser",
        "HTML boilerplate removal metadata canonical headings SimHash deduplication",
    ),
]


def build_synthetic_html(doc_num: int) -> tuple[str, str]:
    topic, body_seed = TOPICS[doc_num % len(TOPICS)]
    extra = TOPICS[(doc_num + 2) % len(TOPICS)][1]
    subtopic = TOPICS[(doc_num + 4) % len(TOPICS)][0]
    url = f"https://bench-{doc_num % 10}.example.org/docs/{topic}/{doc_num}"
    # Include deterministic unique vocabulary markers per document so synthetic docs are distinct
    id_a = f"module{doc_num} cohort{doc_num * 7}"
    id_b = f"section{doc_num * 13} metric{doc_num * 17}"
    unique_tokens = f"{id_a} {id_b}"
    paragraphs = " ".join(
        [
            f"Document {doc_num} ({unique_tokens}) covers {body_seed} in production search.",
            f"Secondary {subtopic} concepts include {extra} and reproducible "
            f"{unique_tokens} benchmarks.",
        ]
        * 3
    )
    html = (
        f'<html lang="en"><head><title>Benchmark {topic.upper()} {unique_tokens}</title>'
        f'<meta name="description" content="Synthetic {topic} article {doc_num}." /></head>'
        f"<body><main><h1>{topic.title()} Guide {doc_num}</h1>"
        f"<p>{paragraphs}</p></main></body></html>"
    )
    return url, html


def percentile(sorted_values: list[float], pct: float) -> float:
    if not sorted_values:
        return 0.0
    idx = min(
        len(sorted_values) - 1,
        max(0, int(round((pct / 100.0) * (len(sorted_values) - 1)))),
    )
    return sorted_values[idx]


def run_benchmark(doc_count: int = 200, query_iterations: int = 60) -> dict[str, object]:
    """Execute parse, index, embedding, and search latency benchmarks on a synthetic corpus."""
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "bench.db"
        settings = Settings(
            database_url=f"sqlite:///{db_path}",
            embeddings_enabled=True,
            embedding_provider="hash_test",
        )
        db = DatabaseManager(settings)
        db.create_schema()

        analyzer = TextAnalyzer(enable_stemming=True, remove_stopwords=True)
        inv = CustomInvertedIndex(analyzer)
        fts = SQLiteFTS5Index()
        indexer = DocumentIndexer(inverted_index=inv, fts_index=fts)
        ranking = RankingEngine(RankingWeights())
        provider = DeterministicNgramEmbeddingProvider()
        mm = ModelManager(settings, custom_provider=provider)
        emb_gen = EmbeddingGenerator(mm)
        vstore = VectorStore()

        raw_pages = [build_synthetic_html(i) for i in range(doc_count)]

        tracemalloc.start()
        t_parse_start = time.perf_counter()
        parsed_pages: list[ParsedPage] = [
            parse_html_document(html, base_url=url) for url, html in raw_pages
        ]
        parse_seconds = time.perf_counter() - t_parse_start

        t_index_start = time.perf_counter()
        with db.session() as session:
            for page in parsed_pages:
                indexer.index_parsed_page(session, page)
        index_seconds = time.perf_counter() - t_index_start

        t_emb_start = time.perf_counter()
        with db.session() as session:
            emb_report = emb_gen.reindex_all(session)
        emb_seconds = time.perf_counter() - t_emb_start

        hybrid = HybridRetriever(
            keyword_retriever=KeywordRetriever(
                inverted_index=inv, analyzer=analyzer, ranking_engine=ranking
            ),
            semantic_retriever=SemanticRetriever(
                model_manager=mm, vector_store=vstore, ranking_engine=ranking
            ),
            model_manager=mm,
            ranking_engine=ranking,
        )

        queries = [
            "bm25 ranking",
            '"inverted index" sqlite',
            "crawler politeness -ads",
            "SSRF DNS rebinding",
            "Reciprocal Rank Fusion cosine",
            "SimHash deduplication",
        ]

        kw_latencies: list[float] = []
        hyb_latencies: list[float] = []
        with db.session() as session:
            for i in range(query_iterations):
                raw_q = queries[i % len(queries)]
                parsed_q = parse_search_query(raw_q, analyzer)

                t0 = time.perf_counter()
                kw_hits, _ = hybrid.retrieve(
                    session,
                    parsed_query=parsed_q,
                    filters=SearchFilters(),
                    mode="keyword",
                )
                kw_latencies.append((time.perf_counter() - t0) * 1000.0)
                assert len(kw_hits) > 0

                t1 = time.perf_counter()
                hyb_hits, _ = hybrid.retrieve(
                    session,
                    parsed_query=parsed_q,
                    filters=SearchFilters(),
                    mode="hybrid",
                )
                hyb_latencies.append((time.perf_counter() - t1) * 1000.0)
                assert len(hyb_hits) > 0

            stats = inv.get_corpus_stats(session)

        _, peak_mem_bytes = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        db.dispose()

        db_size_bytes = sum(
            os.path.getsize(p) for p in Path(tmpdir).glob("bench.db*") if p.is_file()
        )
        kw_sorted = sorted(kw_latencies)
        hyb_sorted = sorted(hyb_latencies)

        return {
            "dataset": {
                "documents": stats.total_documents,
                "total_tokens": stats.total_tokens,
                "avg_doc_length": round(stats.avg_doc_length, 2),
                "vocabulary_size": stats.vocabulary_size,
                "query_iterations": query_iterations,
            },
            "throughput": {
                "parse_seconds": round(parse_seconds, 4),
                "parse_docs_per_sec": round(doc_count / max(1e-6, parse_seconds), 2),
                "index_seconds": round(index_seconds, 4),
                "index_docs_per_sec": round(doc_count / max(1e-6, index_seconds), 2),
                "embedding_provider": emb_report.model_name,
                "embedding_seconds": round(emb_seconds, 4),
                "embedding_docs_per_sec": round(doc_count / max(1e-6, emb_seconds), 2),
            },
            "latency_ms": {
                "keyword_p50": round(statistics.median(kw_sorted), 3),
                "keyword_p95": round(percentile(kw_sorted, 95), 3),
                "keyword_p99": round(percentile(kw_sorted, 99), 3),
                "hybrid_p50": round(statistics.median(hyb_sorted), 3),
                "hybrid_p95": round(percentile(hyb_sorted, 95), 3),
                "hybrid_p99": round(percentile(hyb_sorted, 99), 3),
            },
            "footprint": {
                "sqlite_index_bytes": db_size_bytes,
                "sqlite_index_mb": round(db_size_bytes / (1024 * 1024), 3),
                "peak_python_heap_mb": round(peak_mem_bytes / (1024 * 1024), 3),
            },
        }


if __name__ == "__main__":
    results = run_benchmark()
    print(json.dumps(results, indent=2))
