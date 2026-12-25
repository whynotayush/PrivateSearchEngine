"""Reproducible IR quality evaluation harness (MRR, Precision@3, Recall@3, NDCG@5)."""

from __future__ import annotations

import json
import math
import sys
import tempfile
from pathlib import Path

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
from app.parser.html_parser import parse_html_document  # noqa: E402
from app.ranking.pagerank import rebuild_link_graph_and_pagerank  # noqa: E402
from app.ranking.ranking_engine import RankingEngine, RankingWeights  # noqa: E402
from app.ranking.reranker import ProximityReranker  # noqa: E402
from app.retrieval.hybrid_retriever import HybridRetriever  # noqa: E402
from app.retrieval.keyword_retriever import KeywordRetriever, SearchFilters  # noqa: E402
from app.retrieval.query_parser import parse_search_query  # noqa: E402
from app.retrieval.semantic_retriever import SemanticRetriever  # noqa: E402

CORPUS: list[tuple[str, str, str, list[str]]] = [
    (
        "https://ir.example.org/bm25-guide",
        "Okapi BM25 Ranking Formula",
        "Saturation parameter k1 and document length normalization b govern BM25 ranking.",
        ["https://ir.example.org/bm25f"],
    ),
    (
        "https://ir.example.org/bm25f",
        "BM25F Field Weighted Scoring",
        "BM25F combines weighted title, headings, and body term frequencies before saturation.",
        ["https://ir.example.org/bm25-guide"],
    ),
    (
        "https://ir.example.org/notes-misc",
        "Weekly Meeting Notes",
        "We briefly mentioned bm25 once while discussing office snacks and sprint scheduling.",
        [],
    ),
    (
        "https://ir.example.org/pagerank",
        "PageRank Authority Algorithm",
        "Iterative power method over hyperlink graphs with damping factor and dangling nodes.",
        ["https://ir.example.org/bm25-guide", "https://ir.example.org/hybrid-rrf"],
    ),
    (
        "https://ir.example.org/crawler",
        "Responsible Web Crawler Design",
        "Respects robots directives, crawl delay, conditional ETag requests, and SSRF pinning.",
        ["https://ir.example.org/bm25-guide"],
    ),
    (
        "https://ir.example.org/hybrid-rrf",
        "Reciprocal Rank Fusion Guide",
        "RRF fuses lexical BM25F rankings with cosine similarity semantic vector retrieval.",
        ["https://ir.example.org/bm25f", "https://ir.example.org/pagerank"],
    ),
    (
        "https://ir.example.org/fts5",
        "SQLite FTS5 Virtual Tables",
        "FTS5 provides inverted full-text search and fts5vocab unstemmed prefix suggestions.",
        ["https://ir.example.org/bm25-guide"],
    ),
    (
        "https://ir.example.org/ssrf",
        "SSRF and DNS Rebinding Defense",
        "Validate resolved IPs and pin TCP connections across manual HTTP redirect hops.",
        ["https://ir.example.org/crawler"],
    ),
]

QRELS: list[tuple[str, dict[str, int]]] = [
    (
        "bm25 ranking",
        {
            "https://ir.example.org/bm25-guide": 2,
            "https://ir.example.org/bm25f": 2,
            "https://ir.example.org/hybrid-rrf": 1,
        },
    ),
    (
        "field weighted scoring",
        {"https://ir.example.org/bm25f": 2, "https://ir.example.org/bm25-guide": 1},
    ),
    (
        "hyperlink graph authority",
        {"https://ir.example.org/pagerank": 2, "https://ir.example.org/hybrid-rrf": 1},
    ),
    (
        "conditional etag crawler",
        {"https://ir.example.org/crawler": 2, "https://ir.example.org/ssrf": 1},
    ),
    (
        "ssrf dns rebinding",
        {"https://ir.example.org/ssrf": 2, "https://ir.example.org/crawler": 1},
    ),
    (
        "sqlite unstemmed vocab",
        {"https://ir.example.org/fts5": 2},
    ),
    (
        "reciprocal rank fusion",
        {"https://ir.example.org/hybrid-rrf": 2, "https://ir.example.org/bm25f": 1},
    ),
]


def _dcg(relevances: list[int], k: int) -> float:
    return sum((2**rel - 1) / math.log2(idx + 2) for idx, rel in enumerate(relevances[:k]))


def _evaluate_rankings(
    results_per_query: list[tuple[list[str], dict[str, int]]],
) -> dict[str, float]:
    mrr_sum = 0.0
    p3_sum = 0.0
    r3_sum = 0.0
    ndcg5_sum = 0.0
    total = len(results_per_query)

    for urls, grades in results_per_query:
        rr = 0.0
        for rank, url in enumerate(urls, start=1):
            if grades.get(url, 0) > 0:
                rr = 1.0 / rank
                break
        mrr_sum += rr

        top3_rel = sum(1 for url in urls[:3] if grades.get(url, 0) > 0)
        total_rel = sum(1 for g in grades.values() if g > 0)
        p3_sum += top3_rel / 3.0
        r3_sum += top3_rel / max(1, total_rel)

        actual_rels = [grades.get(url, 0) for url in urls]
        ideal_rels = sorted(grades.values(), reverse=True)
        idcg = _dcg(ideal_rels, 5)
        ndcg5_sum += (_dcg(actual_rels, 5) / idcg) if idcg > 0 else 0.0

    return {
        "mrr": round(mrr_sum / total, 4),
        "p@3": round(p3_sum / total, 4),
        "r@3": round(r3_sum / total, 4),
        "ndcg@5": round(ndcg5_sum / total, 4),
    }


def run_ir_eval() -> dict[str, dict[str, float]]:
    with tempfile.TemporaryDirectory() as tmpdir:
        settings = Settings(
            database_url=f"sqlite:///{tmpdir}/eval.db",
            embeddings_enabled=True,
            embedding_provider="hash_test",
        )
        db = DatabaseManager(settings)
        db.create_schema()
        analyzer = TextAnalyzer(enable_stemming=True)
        inv = CustomInvertedIndex(analyzer)
        fts = SQLiteFTS5Index()
        indexer = DocumentIndexer(inverted_index=inv, fts_index=fts)
        mm = ModelManager(settings, custom_provider=DeterministicNgramEmbeddingProvider())
        store = VectorStore()
        emb_gen = EmbeddingGenerator(mm)

        with db.session() as session:
            for url, title, body, links in CORPUS:
                anchors = " ".join(f'<a href="{lnk}">{title} reference</a>' for lnk in links)
                html = (
                    f'<html lang="en"><head><title>{title}</title></head>'
                    f"<body><main><h1>{title}</h1><p>{body}</p>{anchors}</main></body></html>"
                )
                indexer.index_parsed_page(session, parse_html_document(html, base_url=url))
            rebuild_link_graph_and_pagerank(session)
            emb_gen.reindex_all(session)

            kw_no_pr = KeywordRetriever(
                inverted_index=inv,
                analyzer=analyzer,
                ranking_engine=RankingEngine(
                    RankingWeights(pagerank_weight=0.0, anchor_weight=0.0)
                ),
            )
            kw_with_pr = KeywordRetriever(
                inverted_index=inv,
                analyzer=analyzer,
                ranking_engine=RankingEngine(
                    RankingWeights(pagerank_weight=0.25, anchor_weight=0.0)
                ),
            )
            kw_with_anchor = KeywordRetriever(
                inverted_index=inv,
                analyzer=analyzer,
                ranking_engine=RankingEngine(
                    RankingWeights(pagerank_weight=0.25, anchor_weight=0.35)
                ),
            )
            prox_reranker = ProximityReranker(inv)
            hybrid = HybridRetriever(
                keyword_retriever=kw_with_anchor,
                semantic_retriever=SemanticRetriever(
                    model_manager=mm,
                    vector_store=store,
                    ranking_engine=RankingEngine(
                        RankingWeights(pagerank_weight=0.25, anchor_weight=0.35)
                    ),
                ),
                model_manager=mm,
                ranking_engine=RankingEngine(
                    RankingWeights(pagerank_weight=0.25, anchor_weight=0.35)
                ),
            )

            eval_bm25f: list[tuple[list[str], dict[str, int]]] = []
            eval_bm25f_pr: list[tuple[list[str], dict[str, int]]] = []
            eval_bm25f_anchor: list[tuple[list[str], dict[str, int]]] = []
            eval_prox: list[tuple[list[str], dict[str, int]]] = []
            eval_hybrid: list[tuple[list[str], dict[str, int]]] = []

            for query_text, grades in QRELS:
                parsed = parse_search_query(query_text, analyzer)
                h1 = kw_no_pr.retrieve(session, parsed, SearchFilters())
                h2 = kw_with_pr.retrieve(session, parsed, SearchFilters())
                h3 = kw_with_anchor.retrieve(session, parsed, SearchFilters())
                h4 = prox_reranker.rerank(
                    session,
                    query_text=query_text,
                    ordered_query_terms=list(parsed.all_positive_terms),
                    candidates=h3,
                    top_k=10,
                )
                h5, _ = hybrid.retrieve(
                    session, parsed_query=parsed, filters=SearchFilters(), mode="hybrid"
                )
                h5 = prox_reranker.rerank(
                    session,
                    query_text=query_text,
                    ordered_query_terms=list(parsed.all_positive_terms),
                    candidates=h5,
                    top_k=10,
                )
                eval_bm25f.append(([c.document.url for c in h1], grades))
                eval_bm25f_pr.append(([c.document.url for c in h2], grades))
                eval_bm25f_anchor.append(([c.document.url for c in h3], grades))
                eval_prox.append(([c.document.url for c in h4], grades))
                eval_hybrid.append(([c.document.url for c in h5], grades))

        db.dispose()
        return {
            "bm25f": _evaluate_rankings(eval_bm25f),
            "bm25f_plus_pagerank": _evaluate_rankings(eval_bm25f_pr),
            "bm25f_pagerank_anchor": _evaluate_rankings(eval_bm25f_anchor),
            "proximity_reranked": _evaluate_rankings(eval_prox),
            "hybrid_rrf_reranked": _evaluate_rankings(eval_hybrid),
        }


if __name__ == "__main__":
    print(json.dumps(run_ir_eval(), indent=2))
