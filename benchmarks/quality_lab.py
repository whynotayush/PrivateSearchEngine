"""Reproducible Search Quality Lab: train/held-out split & 10-pipeline IR comparison."""
# ruff: noqa: E501

from __future__ import annotations

import argparse
import json
import math
import sys
import tempfile
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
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
from app.indexing.inverted_index import CustomInvertedIndex  # noqa: E402
from app.indexing.tokenizer import TextAnalyzer  # noqa: E402
from app.parser.html_parser import parse_html_document  # noqa: E402
from app.ranking.pagerank import rebuild_link_graph_and_pagerank  # noqa: E402
from app.ranking.ranking_engine import RankingEngine, RankingWeights  # noqa: E402
from app.ranking.reranker import ProximityReranker  # noqa: E402
from app.retrieval.clustering import (  # noqa: E402
    cluster_candidates,
    evaluate_clustering_purity_and_pair_f1,
)
from app.retrieval.hybrid_retriever import HybridRetriever  # noqa: E402
from app.retrieval.keyword_retriever import (  # noqa: E402
    KeywordRetriever,
    RetrievedCandidate,
    SearchFilters,
    apply_domain_diversity,
)
from app.retrieval.prf import extract_prf_terms  # noqa: E402
from app.retrieval.query_parser import parse_search_query  # noqa: E402
from app.retrieval.semantic_retriever import SemanticRetriever  # noqa: E402


@dataclass(frozen=True, slots=True)
class LabDoc:
    url: str
    title: str
    body: str
    links: tuple[str, ...] = ()
    language: str = "en"
    doc_type: str = "web"
    days_ago: int = 30
    publisher: str = ""
    file_type: str | None = None
    programming_lang: str | None = None


def _build_corpus() -> list[LabDoc]:
    return [
        # --- Information Retrieval & Ranking ---
        LabDoc(
            "https://ir.example.org/bm25-primer",
            "Okapi BM25 Ranking Formula Primer",
            "Okapi BM25 uses inverse document frequency, term frequency saturation k1, and document length normalization b.",
            ("https://ir.example.org/bm25f-fields", "https://ir.example.org/rrf-fusion"),
            days_ago=20,
        ),
        LabDoc(
            "https://ir.example.org/bm25f-fields",
            "BM25F Field Weighted Scoring",
            "BM25F assigns distinct field weights to titles, headings, anchor text, and main body before saturation.",
            ("https://ir.example.org/bm25-primer",),
            days_ago=18,
        ),
        LabDoc(
            "https://ir.example.org/bm25-calibration",
            "Hyperparameter Calibration for BM25",
            "Empirical evaluation compares saturation k1 across 0.6 to 2.0 and length penalty b on short web queries.",
            ("https://ir.example.org/bm25-primer",),
            days_ago=12,
        ),
        LabDoc(
            "https://ir.example.org/bm25-distractor",
            "Engineering Sprint Retrospective",
            "Team snacks, sprint planning, and one passing mention of bm25 while reviewing quarterly OKRs.",
            (),
            days_ago=2,
        ),
        LabDoc(
            "https://ir.example.org/rrf-fusion",
            "Reciprocal Rank Fusion for Hybrid Search",
            "RRF combines BM25F lexical rankings with dense cosine similarity vectors using reciprocal rank constants k.",
            ("https://ir.example.org/bm25f-fields", "https://ml.example.dev/embeddings"),
            days_ago=10,
        ),
        LabDoc(
            "https://ir.example.org/proximity-spans",
            "Minimum-Span Term Proximity Reranking",
            "Sliding window minimum span rewards adjacent ordered query terms inside long technical articles.",
            ("https://ir.example.org/bm25-primer",),
            days_ago=15,
        ),
        LabDoc(
            "https://ir.example.org/spellcheck",
            "Damerau-Levenshtein Spelling Correction",
            "Optimal string alignment edit distance suggests corrections for zero-hit queries from the index vocabulary.",
            ("https://db.example.org/sqlite-fts5",),
            days_ago=40,
        ),
        LabDoc(
            "https://ir.example.org/query-grammar",
            "Boolean and Operator Query Grammar",
            "Recursive descent parser supports AND, OR, NOT, exact phrases, parentheses, site, filetype, author, and NEAR/n.",
            ("https://ir.example.org/bm25-primer",),
            doc_type="docs",
            days_ago=5,
        ),
        # --- Link Graph & Crawling ---
        LabDoc(
            "https://graph.example.net/pagerank",
            "PageRank Power Iteration Algorithm",
            "Damped power iteration over directed hyperlink graphs handles dangling nodes and computes authority scores.",
            ("https://ir.example.org/bm25-primer", "https://ir.example.org/rrf-fusion"),
            days_ago=35,
        ),
        LabDoc(
            "https://graph.example.net/anchor-text",
            "Incoming Hyperlink Anchor Text Signals",
            "Anchor descriptions aggregated across referring pages provide external vocabulary signals for ranking.",
            ("https://graph.example.net/pagerank", "https://ir.example.org/bm25f-fields"),
            days_ago=25,
        ),
        LabDoc(
            "https://crawl.example.io/polite-crawler",
            "Responsible Web Crawler Architecture",
            "Polite crawler respects robots.txt directives, crawl-delay, conditional ETag 304 checks, and DNS pinning.",
            ("https://sec.example.org/ssrf-defense",),
            days_ago=14,
        ),
        LabDoc(
            "https://crawl.example.io/durable-queues",
            "Durable Crawl Frontier Worker Queues",
            "PostgreSQL SKIP LOCKED rows and Redis Lua LMOVE processing lists provide crash recovery and dead-letter queues.",
            ("https://crawl.example.io/polite-crawler",),
            doc_type="docs",
            days_ago=4,
        ),
        LabDoc(
            "https://crawl.example.io/sitemaps-feeds",
            "XML Sitemaps and RSS Atom Discovery",
            "Defused XML parsing ingests nested sitemaps and syndicated RSS or Atom news feeds safely without XXE risks.",
            ("https://crawl.example.io/polite-crawler",),
            doc_type="news",
            publisher="Crawl Weekly",
            days_ago=3,
        ),
        LabDoc(
            "https://crawl.example.io/news-syndication",
            "News Syndication Deduplication Techniques",
            "SimHash fingerprints group syndicated wire articles while preserving publisher metadata and publication timestamps.",
            ("https://crawl.example.io/sitemaps-feeds",),
            doc_type="news",
            publisher="IR Digest",
            days_ago=1,
        ),
        # --- Databases & Vector Search ---
        LabDoc(
            "https://db.example.org/sqlite-fts5",
            "SQLite FTS5 Virtual Tables and WAL",
            "FTS5 supplies fast inverted full-text search with unicode61 tokenization and WAL concurrent snapshot readers.",
            ("https://db.example.org/hot-backup",),
            doc_type="docs",
            days_ago=22,
        ),
        LabDoc(
            "https://db.example.org/postgres-pgvector",
            "PostgreSQL tsvector GIN and pgvector HNSW",
            "Stored generated tsvector columns pair with pgvector HNSW cosine indexes for scalable hybrid search deployments.",
            ("https://db.example.org/sqlite-fts5", "https://ir.example.org/rrf-fusion"),
            doc_type="docs",
            days_ago=6,
        ),
        LabDoc(
            "https://db.example.org/hot-backup",
            "Verified Online SQLite Backup and Restore",
            "Consistent sqlite3 online backup snapshots enforce 0600 permissions, SHA-256 digests, integrity checks, and staged restore.",
            ("https://db.example.org/sqlite-fts5",),
            doc_type="docs",
            days_ago=8,
        ),
        LabDoc(
            "https://db.example.org/alembic-migrations",
            "Portable SQLAlchemy and Alembic Migrations",
            "Dialect-neutral migrations keep boolean defaults and full-text triggers portable across SQLite and PostgreSQL.",
            ("https://db.example.org/postgres-pgvector",),
            doc_type="docs",
            days_ago=11,
        ),
        # --- Security & Privacy ---
        LabDoc(
            "https://sec.example.org/ssrf-defense",
            "SSRF, NAT64, and DNS Rebinding Defense",
            "Resolves hostnames before connection, blocks RFC1918 loopback link-local and NAT64 wrapped IPv4 addresses, and pins hops.",
            ("https://crawl.example.io/polite-crawler",),
            days_ago=7,
        ),
        LabDoc(
            "https://sec.example.org/rbac-auth",
            "Scoped RBAC Keys and Multi-Tenant Isolation",
            "SHA-256 hashed API keys enforce read, crawl, index, and admin scopes with tenant owner isolation and key rotation.",
            ("https://sec.example.org/audit-logging",),
            days_ago=9,
        ),
        LabDoc(
            "https://sec.example.org/audit-logging",
            "Tamper-Evident Administrative Audit Logging",
            "Records credential fingerprints, auth failures, crawl actions, and backup operations without logging raw secrets or queries.",
            ("https://sec.example.org/rbac-auth",),
            days_ago=16,
        ),
        LabDoc(
            "https://sec.example.org/redis-rate-limit",
            "Atomic Redis Lua Sliding-Window Rate Limiter",
            "Single Lua script using Redis server TIME removes expired entries, checks quota, inserts member, and sets TTL atomically.",
            ("https://sec.example.org/rbac-auth",),
            doc_type="docs",
            programming_lang="lua",
            days_ago=3,
        ),
        LabDoc(
            "https://sec.example.org/csp-pwa",
            "Content Security Policy and Private PWA Mode",
            "Strict CSP, POST private search, no-store headers, and opt-in service worker caching keep search queries private.",
            ("https://ui.example.app/pwa-sw",),
            days_ago=4,
        ),
        LabDoc(
            "https://sec.example.org/upload-safety",
            "Safe PDF and DOCX Document Ingestion",
            "Local document parser guards against ZIP bombs, path traversal, oversized PDFs, and embedded HTML script payloads.",
            ("https://docs.example.local/architecture-pdf",),
            days_ago=5,
        ),
        # --- Machine Learning & Embeddings ---
        LabDoc(
            "https://ml.example.dev/embeddings",
            "Local Dense Embeddings and Vector Stores",
            "Optional offline embedding generators track model versions, normalize vectors, and skip downloads when disabled.",
            ("https://ml.example.dev/ivf-flat",),
            days_ago=19,
        ),
        LabDoc(
            "https://ml.example.dev/ivf-flat",
            "Spherical K-Means IVF-Flat Approximate Search",
            "Voronoi centroid clustering accelerates cosine similarity search over normalized unit embedding matrices.",
            ("https://ml.example.dev/embeddings",),
            days_ago=28,
        ),
        LabDoc(
            "https://ml.example.dev/cross-encoder",
            "ONNX Cross-Encoder Pairwise Reranking",
            "Two-stage reranker encodes query-passage pairs with segment token_type_ids for high-precision top-K ordering.",
            ("https://ir.example.org/rrf-fusion", "https://ml.example.dev/embeddings"),
            days_ago=6,
        ),
        LabDoc(
            "https://ml.example.dev/wordpiece",
            "WordPiece Tokenization for MiniLM Encoders",
            "Pure-Python WordPiece tokenizer generates 2D input_ids, attention_mask, and token_type_ids tensors for ONNX Runtime.",
            ("https://ml.example.dev/cross-encoder",),
            doc_type="docs",
            programming_lang="python",
            days_ago=13,
        ),
        # --- Frontend, Extension & Local Documents ---
        LabDoc(
            "https://ui.example.app/pwa-sw",
            "Privacy-First Progressive Web App Service Worker",
            "Respects Cache-Control no-store, skips auth requests, bounds offline search entries, and prompts before skipWaiting reload.",
            ("https://sec.example.org/csp-pwa",),
            days_ago=5,
        ),
        LabDoc(
            "https://ui.example.app/webextension",
            "Cross-Browser MV3 Search Companion Extension",
            "Supports optional host permissions for remote instances, omnibox search, connection testing, and crawl-only credentials.",
            ("https://ui.example.app/pwa-sw",),
            days_ago=4,
        ),
        LabDoc(
            "https://docs.example.local/architecture-pdf",
            "Search Engine Architecture Specification",
            "Reference PDF specification detailing durable worker queues, inverted index postings, BM25F formulas, and RBAC.",
            (),
            doc_type="document",
            file_type="pdf",
            days_ago=2,
        ),
        LabDoc(
            "https://docs.example.local/runbook-md",
            "Self-Hosted Operations Runbook",
            "Markdown runbook covering PostgreSQL migrations, Redis AOF persistence, Prometheus scraping, and backup verification.",
            (),
            doc_type="document",
            file_type="md",
            programming_lang="bash",
            days_ago=1,
        ),
        LabDoc(
            "https://docs.example.local/api-python",
            "FastAPI SearchService Python Reference",
            "Python API reference documenting SearchService.search, QueryResultCache invalidation, and SearchFilters vertical filtering.",
            (),
            doc_type="docs",
            file_type="md",
            programming_lang="python",
            days_ago=3,
        ),
        LabDoc(
            "https://news.example.org/release-v06",
            "Private Search Engine Releases Version 0.6",
            "Version 0.6 introduces durable crawl workers, local PDF and DOCX search, multilingual profiles, and tenant isolation.",
            ("https://ir.example.org/query-grammar",),
            doc_type="news",
            publisher="Open Search News",
            days_ago=1,
        ),
        # --- Domain Diversity Stress Docs ---
        LabDoc(
            "https://alpha.example.com/tuning-1",
            "BM25 Tuning Part One",
            "Benchmarking bm25 ranking parameters on web collections using graded NDCG metrics.",
            (),
            days_ago=20,
        ),
        LabDoc(
            "https://alpha.example.com/tuning-2",
            "BM25 Tuning Part Two",
            "Comparing bm25 ranking saturation curves across short informational queries and long documents.",
            (),
            days_ago=21,
        ),
        LabDoc(
            "https://alpha.example.com/tuning-3",
            "BM25 Tuning Part Three",
            "Sensitivity analysis of bm25 ranking length normalization parameter b on heterogeneous corpora.",
            (),
            days_ago=22,
        ),
        # --- Multilingual Corpus ---
        LabDoc(
            "https://es.example.org/busqueda",
            "Motor de Busqueda Privado e Independiente",
            "El motor de busqueda privado utiliza indices invertidos y clasificacion BM25 para respetar la privacidad de los usuarios.",
            (),
            language="es",
            days_ago=15,
        ),
        LabDoc(
            "https://fr.example.org/recherche",
            "Moteur de Recherche Prive Open Source",
            "Un moteur de recherche independant indexe les pages publiques avec une evaluation transparente BM25 et vectorielle.",
            (),
            language="fr",
            days_ago=15,
        ),
        LabDoc(
            "https://de.example.org/suche",
            "Datenschutzfreundliche Suchmaschine",
            "Die unabhaengige Suchmaschine arbeitet mit einem invertierten Index und transparenter BM25 Relevanzbewertung.",
            (),
            language="de",
            days_ago=15,
        ),
        LabDoc(
            "https://pt.example.org/busca",
            "Mecanismo de Busca Privado",
            "Nosso mecanismo de busca independente indexa paginas publicas e documentos locais sem rastreamento de terceiros.",
            (),
            language="pt",
            days_ago=14,
        ),
        LabDoc(
            "https://it.example.org/ricerca",
            "Motore di Ricerca Privato e Indipendente",
            "Il motore di ricerca locale utilizza indice invertito e classificazione trasparente per tutelare la privacy.",
            (),
            language="it",
            days_ago=14,
        ),
        LabDoc(
            "https://hi.example.org/khoj",
            "निजी खोज इंजन और सूचना पुनर्प्राप्ति",
            "यह स्वतंत्र खोज इंजन आपकी गोपनीयता की रक्षा करता है और स्थानीय अनुक्रमणिका में सुरक्षित खोज प्रदान करता है।",
            (),
            language="hi",
            days_ago=10,
        ),
        LabDoc(
            "https://bn.example.org/khonj",
            "ব্যক্তিগত অনুসন্ধান ইঞ্জিন ও তথ্য অনুসন্ধান",
            "এই স্বাধীন অনুসন্ধান ইঞ্জিন ব্যবহারকারীর গোপনীয়তা রক্ষা করে এবং স্থানীয় সূচিতে দ্রুত অনুসন্ধান করে।",
            (),
            language="bn",
            days_ago=10,
        ),
        LabDoc(
            "https://or.example.org/khoja",
            "ବ୍ୟକ୍ତିଗତ ସନ୍ଧାନ ଇଞ୍ଜିନ",
            "ଏହି ସ୍ଵାଧୀନ ସନ୍ଧାନ ଇଞ୍ଜିନ ଗୋପନୀୟତା ସୁରକ୍ଷିତ ରଖି ସ୍ଥାନୀୟ ସୂଚୀରେ ସନ୍ଧାନ କରେ।",
            (),
            language="or",
            days_ago=10,
        ),
        LabDoc(
            "https://ja.example.org/kensaku",
            "プライバシー重視の検索エンジン",
            "この独立した検索エンジンはローカルインデックスと透明なランキングを使用して安全に情報を検索します。",
            (),
            language="ja",
            days_ago=8,
        ),
        LabDoc(
            "https://ko.example.org/geomsaek",
            "개인정보 보호 독립 검색 엔진",
            "이 독립적인 검색 엔진은 로컬 역색인과 투명한 순위 알고리즘으로 안전한 검색을 제공합니다.",
            (),
            language="ko",
            days_ago=8,
        ),
        LabDoc(
            "https://zh.example.org/sousuo",
            "隐私优先的独立搜索引擎",
            "这个独立的搜索引擎使用本地倒排索引和透明的排序算法来保护用户隐私。",
            (),
            language="zh",
            days_ago=8,
        ),
    ]


TRAIN_QRELS: list[tuple[str, dict[str, int]]] = [
    (
        "bm25 ranking",
        {
            "https://ir.example.org/bm25-primer": 3,
            "https://ir.example.org/bm25-calibration": 2,
            "https://alpha.example.com/tuning-1": 2,
            "https://alpha.example.com/tuning-2": 2,
            "https://alpha.example.com/tuning-3": 1,
            "https://ir.example.org/bm25f-fields": 1,
        },
    ),
    (
        "field weighted scoring",
        {"https://ir.example.org/bm25f-fields": 3, "https://ir.example.org/bm25-primer": 1},
    ),
    (
        "hyperlink graph authority",
        {
            "https://graph.example.net/pagerank": 3,
            "https://graph.example.net/anchor-text": 2,
        },
    ),
    (
        "robots etag crawler",
        {"https://crawl.example.io/polite-crawler": 3, "https://sec.example.org/ssrf-defense": 1},
    ),
    (
        "ssrf nat64 dns rebinding",
        {"https://sec.example.org/ssrf-defense": 3, "https://crawl.example.io/polite-crawler": 1},
    ),
    (
        "sqlite fts5 wal",
        {"https://db.example.org/sqlite-fts5": 3, "https://db.example.org/hot-backup": 1},
    ),
    (
        "reciprocal rank fusion",
        {"https://ir.example.org/rrf-fusion": 3, "https://ml.example.dev/cross-encoder": 1},
    ),
    (
        "pgvector hnsw tsvector",
        {"https://db.example.org/postgres-pgvector": 3, "https://ml.example.dev/ivf-flat": 1},
    ),
    (
        "rss atom sitemap xml",
        {
            "https://crawl.example.io/sitemaps-feeds": 3,
            "https://crawl.example.io/news-syndication": 1,
        },
    ),
    (
        "redis lua sliding window rate limiter",
        {"https://sec.example.org/redis-rate-limit": 3},
    ),
    (
        "rbac api keys tenant isolation",
        {"https://sec.example.org/rbac-auth": 3, "https://sec.example.org/audit-logging": 1},
    ),
    (
        "pwa service worker cache control",
        {"https://ui.example.app/pwa-sw": 3, "https://sec.example.org/csp-pwa": 2},
    ),
]

HELD_OUT_QRELS: list[tuple[str, dict[str, int]]] = [
    (
        "skip locked dead letter queue",
        {"https://crawl.example.io/durable-queues": 3},
    ),
    (
        "zip bomb docx pdf ingestion",
        {
            "https://sec.example.org/upload-safety": 3,
            "https://docs.example.local/architecture-pdf": 1,
        },
    ),
    (
        "minimum span term proximity",
        {"https://ir.example.org/proximity-spans": 3},
    ),
    (
        "cross encoder pairwise reranking",
        {"https://ml.example.dev/cross-encoder": 3, "https://ml.example.dev/wordpiece": 2},
    ),
    (
        "wordpiece token_type_ids onnx",
        {"https://ml.example.dev/wordpiece": 3, "https://ml.example.dev/cross-encoder": 1},
    ),
    (
        "staged restore sha256 backup",
        {"https://db.example.org/hot-backup": 3},
    ),
    (
        "alembic migrations sqlite postgresql",
        {
            "https://db.example.org/alembic-migrations": 3,
            "https://db.example.org/postgres-pgvector": 1,
        },
    ),
    (
        "optional host permissions webextension",
        {"https://ui.example.app/webextension": 3},
    ),
    (
        "simhash syndicated news publisher",
        {
            "https://crawl.example.io/news-syndication": 3,
            "https://crawl.example.io/sitemaps-feeds": 1,
        },
    ),
    (
        "damerau levenshtein edit distance",
        {"https://ir.example.org/spellcheck": 3},
    ),
    (
        "mecanismo busca independente",
        {"https://pt.example.org/busca": 3},
    ),
    (
        "motore ricerca privacy",
        {"https://it.example.org/ricerca": 3},
    ),
    (
        "निजी खोज इंजन",
        {"https://hi.example.org/khoj": 3},
    ),
    (
        "অনুসন্ধান ইঞ্জিন",
        {"https://bn.example.org/khonj": 3},
    ),
    (
        "ସନ୍ଧାନ ଇଞ୍ଜିନ",
        {"https://or.example.org/khoja": 3},
    ),
    (
        "検索エンジン",
        {"https://ja.example.org/kensaku": 3},
    ),
    (
        "검색 엔진",
        {"https://ko.example.org/geomsaek": 3},
    ),
    (
        "搜索引擎",
        {"https://zh.example.org/sousuo": 3},
    ),
]


def _dcg(relevances: list[int], k: int) -> float:
    return sum((2**rel - 1) / math.log2(idx + 2) for idx, rel in enumerate(relevances[:k]))


def _evaluate(
    rows: list[tuple[list[str], dict[str, int], float]],
) -> dict[str, float]:
    n = len(rows)
    mrr = map_s = p3 = p5 = r5 = r10 = ndcg5 = ndcg10 = recall10 = 0.0
    latencies: list[float] = []
    for urls, grades, latency_ms in rows:
        latencies.append(latency_ms)
        rr = 0.0
        hits = 0
        ap = 0.0
        total_rel = sum(1 for g in grades.values() if g > 0)
        for rank, url in enumerate(urls, start=1):
            if grades.get(url, 0) > 0:
                if rr == 0.0:
                    rr = 1.0 / rank
                hits += 1
                ap += hits / rank
        mrr += rr
        map_s += (ap / max(1, total_rel)) if total_rel else 0.0
        p3 += sum(1 for u in urls[:3] if grades.get(u, 0) > 0) / 3.0
        p5 += sum(1 for u in urls[:5] if grades.get(u, 0) > 0) / 5.0
        r5 += sum(1 for u in urls[:5] if grades.get(u, 0) > 0) / max(1, total_rel)
        top10_hits = sum(1 for u in urls[:10] if grades.get(u, 0) > 0)
        r10 += top10_hits / max(1, total_rel)
        recall10 += 1.0 if top10_hits > 0 else 0.0
        actual = [grades.get(u, 0) for u in urls]
        ideal = sorted(grades.values(), reverse=True)
        idcg5 = _dcg(ideal, 5)
        idcg10 = _dcg(ideal, 10)
        ndcg5 += (_dcg(actual, 5) / idcg5) if idcg5 > 0 else 0.0
        ndcg10 += (_dcg(actual, 10) / idcg10) if idcg10 > 0 else 0.0
    latencies.sort()
    p50 = latencies[len(latencies) // 2] if latencies else 0.0
    p95 = latencies[min(len(latencies) - 1, int(len(latencies) * 0.95))] if latencies else 0.0
    return {
        "mrr": round(mrr / n, 4),
        "map": round(map_s / n, 4),
        "p@3": round(p3 / n, 4),
        "p@5": round(p5 / n, 4),
        "r@5": round(r5 / n, 4),
        "r@10": round(r10 / n, 4),
        "candidate_hit@10": round(recall10 / n, 4),
        "ndcg@5": round(ndcg5 / n, 4),
        "ndcg@10": round(ndcg10 / n, 4),
        "p50_ms": round(p50, 3),
        "p95_ms": round(p95, 3),
    }


def _timed_run(fn: object) -> tuple[list[RetrievedCandidate], float]:
    t0 = time.perf_counter()
    assert callable(fn)
    out = fn()
    return out, (time.perf_counter() - t0) * 1000.0


def run_quality_lab() -> dict[str, object]:
    corpus = _build_corpus()
    with tempfile.TemporaryDirectory() as tmpdir:
        settings = Settings(
            database_url=f"sqlite:///{tmpdir}/quality_lab.db",
            embeddings_enabled=True,
            embedding_provider="hash_test",
        )
        db = DatabaseManager(settings)
        db.create_schema()
        analyzer = TextAnalyzer(enable_stemming=True)
        inv = CustomInvertedIndex(analyzer)
        indexer = DocumentIndexer(inverted_index=inv)
        mm = ModelManager(settings, custom_provider=DeterministicNgramEmbeddingProvider())
        store = VectorStore()
        emb_gen = EmbeddingGenerator(mm)

        t_idx = time.perf_counter()
        with db.session() as session:
            now = datetime.now(UTC)
            for item in corpus:
                anchors = " ".join(
                    f'<a href="{lnk}">{item.title} reference</a>' for lnk in item.links
                )
                pub_iso = (now - timedelta(days=item.days_ago)).isoformat()
                html = (
                    f'<html lang="{item.language}"><head><title>{item.title}</title>'
                    f'<meta property="article:published_time" content="{pub_iso}"></head>'
                    f"<body><main><h1>{item.title}</h1><p>{item.body}</p>{anchors}</main></body></html>"
                )
                indexer.index_parsed_page(
                    session,
                    parse_html_document(html, base_url=item.url),
                    doc_type=item.doc_type,
                    publisher=item.publisher or None,
                    file_type=item.file_type,
                    programming_lang=item.programming_lang,
                )
            rebuild_link_graph_and_pagerank(session)
            emb_gen.reindex_all(session)
        indexing_secs = max(time.perf_counter() - t_idx, 1e-6)
        docs_per_sec = round(len(corpus) / indexing_secs, 2)

        def _make_kw(
            *,
            pr: float = 0.0,
            anc: float = 0.0,
            fresh: float = 0.0,
            title_boost: float = 1.5,
            headings_boost: float = 0.6,
        ) -> KeywordRetriever:
            return KeywordRetriever(
                inverted_index=inv,
                analyzer=analyzer,
                ranking_engine=RankingEngine(
                    RankingWeights(
                        pagerank_weight=pr,
                        anchor_weight=anc,
                        freshness_weight=fresh,
                        title_boost_weight=title_boost,
                        headings_boost_weight=headings_boost,
                    )
                ),
            )

        kw_base = _make_kw(title_boost=0.0, headings_boost=0.0)
        kw_bm25f = _make_kw()
        kw_pr = _make_kw(pr=0.25)
        kw_anc = _make_kw(anc=0.35)
        kw_full = _make_kw(pr=0.25, anc=0.35, fresh=0.10)
        sem_ret = SemanticRetriever(
            model_manager=mm,
            vector_store=store,
            ranking_engine=RankingEngine(RankingWeights(pagerank_weight=0.25, anchor_weight=0.35)),
        )
        prox = ProximityReranker(inv)
        hybrid_plain = HybridRetriever(
            keyword_retriever=kw_bm25f,
            semantic_retriever=sem_ret,
            model_manager=mm,
            ranking_engine=RankingEngine(RankingWeights(pagerank_weight=0.0, anchor_weight=0.0)),
        )
        hybrid_full = HybridRetriever(
            keyword_retriever=kw_full,
            semantic_retriever=sem_ret,
            model_manager=mm,
            ranking_engine=RankingEngine(RankingWeights(pagerank_weight=0.25, anchor_weight=0.35)),
        )

        def _eval_split(qrels: list[tuple[str, dict[str, int]]]) -> dict[str, dict[str, float]]:
            buckets: dict[str, list[tuple[list[str], dict[str, int], float]]] = {
                k: []
                for k in (
                    "bm25_baseline",
                    "bm25f",
                    "bm25f_pagerank",
                    "bm25f_anchor",
                    "bm25f_proximity",
                    "semantic_only",
                    "hybrid_rrf",
                    "hybrid_rrf_reranked",
                    "hybrid_diverse",
                    "multilingual_profiles",
                    "hybrid_prf_expanded",
                )
            }
            with db.session() as session:
                for qtext, grades in qrels:
                    parsed = parse_search_query(qtext, analyzer)

                    t0 = time.perf_counter()
                    c1 = kw_base.retrieve(session, parsed, SearchFilters())
                    t1 = (time.perf_counter() - t0) * 1000.0

                    t0 = time.perf_counter()
                    c2 = kw_bm25f.retrieve(session, parsed, SearchFilters())
                    t2 = (time.perf_counter() - t0) * 1000.0

                    t0 = time.perf_counter()
                    c3 = kw_pr.retrieve(session, parsed, SearchFilters())
                    t3 = (time.perf_counter() - t0) * 1000.0

                    t0 = time.perf_counter()
                    c4 = kw_anc.retrieve(session, parsed, SearchFilters())
                    t4 = (time.perf_counter() - t0) * 1000.0

                    t0 = time.perf_counter()
                    c5 = prox.rerank(
                        session,
                        query_text=qtext,
                        ordered_query_terms=list(parsed.all_positive_terms),
                        candidates=kw_full.retrieve(session, parsed, SearchFilters()),
                        top_k=10,
                    )
                    t5 = (time.perf_counter() - t0) * 1000.0

                    t0 = time.perf_counter()
                    c6 = sem_ret.retrieve(session, qtext, SearchFilters())
                    t6 = (time.perf_counter() - t0) * 1000.0

                    t0 = time.perf_counter()
                    c7, _ = hybrid_plain.retrieve(
                        session, parsed_query=parsed, filters=SearchFilters(), mode="hybrid"
                    )
                    t7 = (time.perf_counter() - t0) * 1000.0

                    t0 = time.perf_counter()
                    c8, _ = hybrid_full.retrieve(
                        session, parsed_query=parsed, filters=SearchFilters(), mode="hybrid"
                    )
                    c8 = prox.rerank(
                        session,
                        query_text=qtext,
                        ordered_query_terms=list(parsed.all_positive_terms),
                        candidates=c8,
                        top_k=10,
                    )
                    t8 = (time.perf_counter() - t0) * 1000.0

                    t0 = time.perf_counter()
                    c9, _ = apply_domain_diversity(c8, max_per_domain=2)
                    t9 = t8 + (time.perf_counter() - t0) * 1000.0

                    t0 = time.perf_counter()
                    c10 = kw_full.retrieve(session, parsed, SearchFilters())
                    t10 = (time.perf_counter() - t0) * 1000.0

                    t0 = time.perf_counter()
                    prf_terms = extract_prf_terms(qtext, c2, top_docs=3, max_terms=2)
                    if prf_terms:
                        expanded_q = f"{qtext} " + " OR ".join(p.term for p in prf_terms)
                        parsed_prf = parse_search_query(expanded_q, analyzer)
                        c11, _ = hybrid_plain.retrieve(
                            session,
                            parsed_query=parsed_prf,
                            filters=SearchFilters(),
                            mode="hybrid",
                        )
                    else:
                        c11 = c7
                    t11 = (time.perf_counter() - t0) * 1000.0

                    mapping = {
                        "bm25_baseline": (c1, t1),
                        "bm25f": (c2, t2),
                        "bm25f_pagerank": (c3, t3),
                        "bm25f_anchor": (c4, t4),
                        "bm25f_proximity": (c5, t5),
                        "semantic_only": (c6, t6),
                        "hybrid_rrf": (c7, t7),
                        "hybrid_rrf_reranked": (c8, t8),
                        "hybrid_diverse": (c9, t9),
                        "multilingual_profiles": (c10, t10),
                        "hybrid_prf_expanded": (c11, t11),
                    }
                    for name, (cands, ms) in mapping.items():
                        buckets[name].append(([c.document.url for c in cands], grades, ms))
            return {name: _evaluate(rows) for name, rows in buckets.items()}

        train_metrics = _eval_split(TRAIN_QRELS)
        held_out_metrics = _eval_split(HELD_OUT_QRELS)

        # Clustering purity & pair-F1 sanity benchmark on duplicate/syndicated query
        with db.session() as session:
            cl_parsed = parse_search_query("bm25 tuning", analyzer)
            cl_cands = kw_bm25f.retrieve(session, cl_parsed, SearchFilters())
            _prim, cl_groups, cl_collapsed = cluster_candidates(cl_cands)
            pred_sets: list[set[int]] = [
                {g.primary.document.id, *(m.document.id for m in g.members)} for g in cl_groups
            ]
            assigned_ids = set().union(*pred_sets) if pred_sets else set()
            for c in cl_cands:
                if c.document.id not in assigned_ids:
                    pred_sets.append({c.document.id})
            gold_sets: list[set[int]] = []
            tuning_ids = {
                c.document.id for c in cl_cands if "alpha.example.com/tuning-" in c.document.url
            }
            if tuning_ids:
                gold_sets.append(tuning_ids)
            for c in cl_cands:
                if c.document.id not in tuning_ids:
                    gold_sets.append({c.document.id})
            clustering_eval = evaluate_clustering_purity_and_pair_f1(pred_sets, gold_sets)
            clustering_eval["collapsed_count"] = float(cl_collapsed)

        db.dispose()

        return {
            "corpus_documents": len(corpus),
            "train_queries": len(TRAIN_QRELS),
            "held_out_queries": len(HELD_OUT_QRELS),
            "indexing_docs_per_sec": docs_per_sec,
            "clustering_eval": clustering_eval,
            "train": train_metrics,
            "held_out": held_out_metrics,
        }


def run_beir_dataset(dataset_dir: Path) -> dict[str, object]:
    """Optional external BEIR-style loader (corpus.jsonl, queries.jsonl, qrels/test.tsv)."""
    corpus_file = dataset_dir / "corpus.jsonl"
    queries_file = dataset_dir / "queries.jsonl"
    qrels_file = dataset_dir / "qrels" / "test.tsv"
    if not (corpus_file.is_file() and queries_file.is_file() and qrels_file.is_file()):
        raise FileNotFoundError("Expected BEIR layout: corpus.jsonl, queries.jsonl, qrels/test.tsv")
    docs: dict[str, tuple[str, str]] = {}
    for line in corpus_file.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        obj = json.loads(line)
        docs[str(obj["_id"])] = (str(obj.get("title", "")), str(obj.get("text", "")))
    queries: dict[str, str] = {}
    for line in queries_file.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        obj = json.loads(line)
        queries[str(obj["_id"])] = str(obj.get("text", ""))
    qrels: dict[str, dict[str, int]] = {}
    for idx, line in enumerate(qrels_file.read_text(encoding="utf-8").splitlines()):
        if idx == 0 and line.startswith("query-id"):
            continue
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        qid, did, score = parts[0], parts[1], int(float(parts[2]))
        if score > 0:
            qrels.setdefault(qid, {})[f"https://beir.local/{did}"] = score

    with tempfile.TemporaryDirectory() as tmpdir:
        db = DatabaseManager(Settings(database_url=f"sqlite:///{tmpdir}/beir.db"))
        db.create_schema()
        analyzer = TextAnalyzer(enable_stemming=True)
        inv = CustomInvertedIndex(analyzer)
        indexer = DocumentIndexer(inverted_index=inv)
        kw = KeywordRetriever(inverted_index=inv, analyzer=analyzer)
        with db.session() as session:
            for did, (title, body) in docs.items():
                html = f"<html><title>{title}</title><body><main><p>{body}</p></main></body></html>"
                indexer.index_parsed_page(
                    session, parse_html_document(html, base_url=f"https://beir.local/{did}")
                )
            rows: list[tuple[list[str], dict[str, int], float]] = []
            for qid, grades in qrels.items():
                qtext = queries.get(qid, "")
                if not qtext:
                    continue
                t0 = time.perf_counter()
                cands = kw.retrieve(session, parse_search_query(qtext, analyzer), SearchFilters())
                rows.append(
                    ([c.document.url for c in cands], grades, (time.perf_counter() - t0) * 1000.0)
                )
        db.dispose()
    return {
        "dataset_dir": str(dataset_dir),
        "documents": len(docs),
        "queries": len(rows),
        "bm25f": _evaluate(rows),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Private Search Engine Quality Lab")
    parser.add_argument(
        "--check-regression",
        action="store_true",
        help="Exit non-zero if held-out MRR/NDCG@10 regresses below v0.7 floors.",
    )
    parser.add_argument(
        "--dataset-dir",
        type=Path,
        default=None,
        help="Optional BEIR JSONL/TSV directory (corpus.jsonl, queries.jsonl, qrels/test.tsv).",
    )
    args = parser.parse_args()
    if args.dataset_dir is not None:
        print(json.dumps(run_beir_dataset(args.dataset_dir), indent=2, ensure_ascii=False))
        return
    report = run_quality_lab()
    print(json.dumps(report, indent=2, ensure_ascii=False))
    if args.check_regression:
        held_out = report["held_out"]
        assert isinstance(held_out, dict)
        bm25f = held_out["bm25f"]
        hyb = held_out["hybrid_rrf_reranked"]
        cl_eval = report["clustering_eval"]
        assert isinstance(cl_eval, dict)
        if bm25f["mrr"] < 0.85 or bm25f["ndcg@10"] < 0.85:
            sys.exit(f"REGRESSION: held-out bm25f {bm25f}")
        if hyb["mrr"] < 0.80 or hyb["ndcg@10"] < 0.80:
            sys.exit(f"REGRESSION: held-out hybrid_rrf_reranked {hyb}")
        if float(cl_eval["purity"]) < 0.90 or float(cl_eval["pair_f1"]) < 0.70:
            sys.exit(f"REGRESSION: clustering_eval {cl_eval}")


if __name__ == "__main__":
    main()
