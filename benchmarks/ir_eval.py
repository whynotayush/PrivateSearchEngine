"""Reproducible IR evaluation harness (MRR, MAP, P@3, R@5, NDCG@5, NDCG@10)."""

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
from app.retrieval.keyword_retriever import (  # noqa: E402
    KeywordRetriever,
    SearchFilters,
    apply_domain_diversity,
)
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
        "https://ir.example.org/bm25-tuning",
        "BM25 Hyperparameter Tuning Notes",
        "Empirical bm25 ranking calibration compares k1 from 0.8 to 2.0 across short queries.",
        ["https://ir.example.org/bm25-guide"],
    ),
    (
        "https://ir.example.org/notes-misc",
        "Weekly Meeting Notes",
        "We briefly mentioned bm25 once while discussing office snacks and sprint scheduling.",
        [],
    ),
    (
        "https://graph.example.net/pagerank",
        "PageRank Authority Algorithm",
        "Iterative power method over hyperlink graphs with damping factor and dangling nodes.",
        ["https://ir.example.org/bm25-guide", "https://ir.example.org/hybrid-rrf"],
    ),
    (
        "https://graph.example.net/anchors",
        "Incoming Anchor Text Signals",
        "Hyperlink anchor descriptions capture external vocabulary for authority ranking.",
        ["https://graph.example.net/pagerank", "https://ir.example.org/bm25f"],
    ),
    (
        "https://crawl.example.io/crawler",
        "Responsible Web Crawler Design",
        "Respects robots directives, crawl delay, conditional ETag requests, and SSRF pinning.",
        ["https://ir.example.org/bm25-guide"],
    ),
    (
        "https://crawl.example.io/sitemaps",
        "XML Sitemaps and RSS Feeds",
        "Discover fresh articles via XXE-safe sitemap XML and RSS Atom syndication feeds.",
        ["https://crawl.example.io/crawler"],
    ),
    (
        "https://crawl.example.io/frontier",
        "Distributed Crawl Frontier Queues",
        "Durable SQL skip-locked and Redis LMOVE processing queues prevent lost tasks.",
        ["https://crawl.example.io/crawler"],
    ),
    (
        "https://ir.example.org/hybrid-rrf",
        "Reciprocal Rank Fusion Guide",
        "RRF fuses lexical BM25F rankings with cosine similarity semantic vector retrieval.",
        ["https://ir.example.org/bm25f", "https://graph.example.net/pagerank"],
    ),
    (
        "https://db.example.org/fts5",
        "SQLite FTS5 Virtual Tables",
        "FTS5 provides inverted full-text search and fts5vocab unstemmed prefix suggestions.",
        ["https://ir.example.org/bm25-guide"],
    ),
    (
        "https://db.example.org/postgres-pgvector",
        "PostgreSQL tsvector and pgvector HNSW",
        "Stored tsvector GIN columns pair with pgvector HNSW cosine indexes for scale.",
        ["https://db.example.org/fts5", "https://ir.example.org/hybrid-rrf"],
    ),
    (
        "https://db.example.org/wal-backup",
        "SQLite WAL Hot Backups",
        "Online SQLite backup snapshots maintain read consistency without locking readers.",
        ["https://db.example.org/fts5"],
    ),
    (
        "https://sec.example.org/ssrf",
        "SSRF and DNS Rebinding Defense",
        "Validate resolved IPs and pin TCP connections across manual HTTP redirect hops.",
        ["https://crawl.example.io/crawler"],
    ),
    (
        "https://sec.example.org/rbac",
        "Scoped RBAC API Keys",
        "SHA-256 hashed bearer tokens enforce read, crawl, index, and admin privileges.",
        ["https://sec.example.org/ssrf"],
    ),
    (
        "https://sec.example.org/csp-xss",
        "Content Security Policy and XSS Prevention",
        "Strict CSP headers and textContent DOM APIs eliminate script injection vulnerabilities.",
        ["https://sec.example.org/ssrf"],
    ),
    (
        "https://ml.example.dev/ivf-flat",
        "Spherical K-Means IVF-Flat Index",
        "Approximate nearest neighbor search partitions unit vectors into Voronoi centroids.",
        ["https://ir.example.org/hybrid-rrf"],
    ),
    (
        "https://ml.example.dev/cross-encoder",
        "Two-Stage Cross-Encoder Reranking",
        "Top lexical and semantic candidates are rescored with pairwise query-document models.",
        ["https://ir.example.org/hybrid-rrf", "https://ml.example.dev/ivf-flat"],
    ),
    (
        "https://ml.example.dev/wordpiece",
        "Local WordPiece ONNX Embeddings",
        "Offline WordPiece tokenization feeds ONNX Runtime MiniLM vector encoders locally.",
        ["https://ml.example.dev/ivf-flat"],
    ),
    (
        "https://ui.example.app/pwa-offline",
        "Offline-Capable PWA Service Workers",
        "Versioned precache shells and network-first search caches keep apps usable offline.",
        [],
    ),
    (
        "https://ui.example.app/webextension",
        "Cross-Browser MV3 WebExtension",
        "Unified background scripts and service workers power Firefox and Chromium omnibox search.",
        ["https://ui.example.app/pwa-offline"],
    ),
    (
        "https://ir.example.org/proximity",
        "Minimum-Span Term Proximity",
        "Sliding min-heap windows reward compact ordered query terms in document bodies.",
        ["https://ir.example.org/bm25-guide"],
    ),
    (
        "https://ir.example.org/spellcheck",
        "Damerau-Levenshtein Spellcheck",
        "Optimal string alignment distance recovers zero-hit typos from indexed vocabulary.",
        ["https://db.example.org/fts5"],
    ),
    (
        "https://ir.example.org/stemming",
        "Multilingual Stemming and CJK Bigrams",
        "Porter and European light stemmers pair with overlapping bigrams for East Asian text.",
        ["https://db.example.org/fts5"],
    ),
]

QRELS: list[tuple[str, dict[str, int]]] = [
    (
        "bm25 ranking",
        {
            "https://ir.example.org/bm25-guide": 3,
            "https://ir.example.org/bm25-tuning": 2,
            "https://ir.example.org/bm25f": 2,
            "https://ir.example.org/hybrid-rrf": 1,
        },
    ),
    (
        "field weighted scoring",
        {"https://ir.example.org/bm25f": 3, "https://ir.example.org/bm25-guide": 1},
    ),
    (
        "hyperlink graph authority",
        {
            "https://graph.example.net/pagerank": 3,
            "https://graph.example.net/anchors": 2,
            "https://ir.example.org/hybrid-rrf": 1,
        },
    ),
    (
        "conditional etag crawler",
        {"https://crawl.example.io/crawler": 3, "https://crawl.example.io/sitemaps": 1},
    ),
    (
        "ssrf dns rebinding",
        {"https://sec.example.org/ssrf": 3, "https://crawl.example.io/crawler": 1},
    ),
    (
        "sqlite unstemmed vocab",
        {"https://db.example.org/fts5": 3},
    ),
    (
        "reciprocal rank fusion",
        {"https://ir.example.org/hybrid-rrf": 3, "https://ir.example.org/bm25f": 1},
    ),
    (
        "postgresql pgvector hnsw",
        {"https://db.example.org/postgres-pgvector": 3, "https://ml.example.dev/ivf-flat": 1},
    ),
    (
        "rss atom feeds sitemap",
        {"https://crawl.example.io/sitemaps": 3, "https://crawl.example.io/crawler": 1},
    ),
    (
        "redis lmove durable queue",
        {"https://crawl.example.io/frontier": 3},
    ),
    (
        "rbac bearer api keys",
        {"https://sec.example.org/rbac": 3},
    ),
    (
        "offline pwa service worker",
        {"https://ui.example.app/pwa-offline": 3, "https://ui.example.app/webextension": 1},
    ),
]


def _dcg(relevances: list[int], k: int) -> float:
    return sum((2**rel - 1) / math.log2(idx + 2) for idx, rel in enumerate(relevances[:k]))


def _evaluate_rankings(
    results_per_query: list[tuple[list[str], dict[str, int]]],
) -> dict[str, float]:
    mrr_sum = 0.0
    map_sum = 0.0
    p3_sum = 0.0
    r5_sum = 0.0
    ndcg5_sum = 0.0
    ndcg10_sum = 0.0
    total = len(results_per_query)

    for urls, grades in results_per_query:
        rr = 0.0
        hits = 0
        ap_accum = 0.0
        total_rel = sum(1 for g in grades.values() if g > 0)
        for rank, url in enumerate(urls, start=1):
            if grades.get(url, 0) > 0:
                if rr == 0.0:
                    rr = 1.0 / rank
                hits += 1
                ap_accum += hits / rank
        mrr_sum += rr
        map_sum += (ap_accum / max(1, total_rel)) if total_rel else 0.0

        top3_rel = sum(1 for url in urls[:3] if grades.get(url, 0) > 0)
        top5_rel = sum(1 for url in urls[:5] if grades.get(url, 0) > 0)
        p3_sum += top3_rel / 3.0
        r5_sum += top5_rel / max(1, total_rel)

        actual_rels = [grades.get(url, 0) for url in urls]
        ideal_rels = sorted(grades.values(), reverse=True)
        idcg5 = _dcg(ideal_rels, 5)
        idcg10 = _dcg(ideal_rels, 10)
        ndcg5_sum += (_dcg(actual_rels, 5) / idcg5) if idcg5 > 0 else 0.0
        ndcg10_sum += (_dcg(actual_rels, 10) / idcg10) if idcg10 > 0 else 0.0

    return {
        "mrr": round(mrr_sum / total, 4),
        "map": round(map_sum / total, 4),
        "p@3": round(p3_sum / total, 4),
        "r@5": round(r5_sum / total, 4),
        "ndcg@5": round(ndcg5_sum / total, 4),
        "ndcg@10": round(ndcg10_sum / total, 4),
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
            eval_hybrid_diverse: list[tuple[list[str], dict[str, int]]] = []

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
                h6, _ = apply_domain_diversity(h5, max_per_domain=2)
                eval_bm25f.append(([c.document.url for c in h1], grades))
                eval_bm25f_pr.append(([c.document.url for c in h2], grades))
                eval_bm25f_anchor.append(([c.document.url for c in h3], grades))
                eval_prox.append(([c.document.url for c in h4], grades))
                eval_hybrid.append(([c.document.url for c in h5], grades))
                eval_hybrid_diverse.append(([c.document.url for c in h6], grades))

        db.dispose()
        return {
            "bm25f": _evaluate_rankings(eval_bm25f),
            "bm25f_plus_pagerank": _evaluate_rankings(eval_bm25f_pr),
            "bm25f_pagerank_anchor": _evaluate_rankings(eval_bm25f_anchor),
            "proximity_reranked": _evaluate_rankings(eval_prox),
            "hybrid_rrf_reranked": _evaluate_rankings(eval_hybrid),
            "hybrid_rrf_reranked_diverse": _evaluate_rankings(eval_hybrid_diverse),
        }


if __name__ == "__main__":
    print(json.dumps(run_ir_eval(), indent=2))
