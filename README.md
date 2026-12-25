# Private Search Engine

[![CI](https://github.com/whynotayush/PrivateSearchEngine/actions/workflows/ci.yml/badge.svg)](https://github.com/whynotayush/PrivateSearchEngine/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/whynotayush/PrivateSearchEngine)](https://github.com/whynotayush/PrivateSearchEngine/releases)
[![License: MIT OR Apache-2.0](https://img.shields.io/badge/license-MIT%20OR%20Apache--2.0-blue.svg)](LICENSE-MIT)

**Private Search Engine** is an independent, privacy-first web search and information retrieval system written from scratch with Python (FastAPI, SQLAlchemy, SQLite FTS5 + custom inverted index) and React + TypeScript.

It does **not** depend on Google, Bing, SerpAPI, Tavily, or any external search API.

---

## Core Capabilities

- **Responsible Async Crawler (`app/crawler/`)**: URL normalization, deduplication, bounded concurrent domain-aware crawl frontier, RFC 9309 `robots.txt` (`Allow`/`Disallow`/`Crawl-delay`/`Sitemap`) caching (transient errors uncached), page-level `X-Robots-Tag` and `<meta name="robots">` (`noindex`/`nofollow`/`none`) enforcement, conditional re-crawling (`ETag`/`Last-Modified`/`304 Not Modified`), XXE-safe XML sitemap discovery (`app/crawler/sitemap.py`) with proactive `/sitemap.xml` probing, HTTP `429`/`503` (`Retry-After` seconds + HTTP-date) backoff, charset detection, and graceful cancellation.
- **SSRF & DNS-Rebinding Hardening (`app/security/`)**: Rejects non-HTTP(S) schemes, embedded credentials, internal/loopback/private/link-local/CGNAT/reserved IPs, validates every manual redirect hop, and pins resolved IPs (`Host` + TLS `sni_hostname`).
- **Resilient HTML Extraction & Dedup (`app/parser/`)**: `lxml` primary + `BeautifulSoup4` fallback parser stripping scripts/styles/nav/ads/footers, extracting metadata & JSON-LD fields, computing SHA-256 exact hashes and 64-bit SimHash near-duplicate fingerprints.
- **Dual-Layer Indexing & Link Graph (`app/indexing/`, `app/ranking/pagerank.py`)**: Custom positional inverted index (`vocabulary_terms` + `postings`) with configurable Porter stemming and stop-word filtering, paired with transactionally synchronized SQLite `FTS5` (`documents_fts` + `documents_fts_vocab`), directed `page_links` graph, online SQLite `.backup()` hot snapshots, and admin-protected Prometheus `/api/v1/metrics`.
- **Information Retrieval & Transparent Ranking (`app/ranking/`, `app/retrieval/`)**: Recursive-descent boolean AST (`AND`/`OR`/`-exclude`/`"exact phrase"`/`prefix*`/`site:`/`domain:`/`lang:`) query parser, field-weighted BM25F (`title`, `headings`, `body`) plus exact Okapi BM25 ($k_1, b$), damped iterative PageRank authority scoring, fuzzy OSA Damerau-Levenshtein "Did you mean?" spellcheck, pre-pagination domain/language facets, zero-network local Instant Answers (safe AST math, unit & base conversions), optional local semantic retrieval (`app/embeddings/`, including pure-Python `WordPieceTokenizer` + `onnx_local` ONNX Runtime provider) with cosine similarity and dynamic reload, Reciprocal Rank Fusion (RRF), XSS-safe structured snippet highlighting, CSV/JSON export with formula neutralization, and per-result `RankingExplanation` telemetry.
- **Accessible Search Interface (`frontend/`)**: Responsive React + TypeScript + Vite + Tailwind UI with autocomplete suggestions (`combobox`), Instant Answer card, clickable "Did you mean?" recovery, toggleable facet chips (`aria-pressed`), JSON/CSV filter-parity export links, OpenSearch (`/opensearch.xml`) + PWA manifest/SVG icon, URL query-param sync, `AbortController` cancellation, Corpus Insights (`CorpusModal`), document inspector/deletion, local search history controls, settings (including `PageRank Weight`), and token-protected Crawl & Index drawer (`Compute PageRank`, `Backup Database`, `forceReindex`).

---

## Documentation

- [Architecture Proposal & Database Schema](docs/01-architecture-and-schema.md)
- [Crawler Design & HTML Parsing Pipeline](docs/02-crawler-and-parsing.md)
- [Indexing Architecture, BM25 Math, Semantic & Hybrid Ranking](docs/03-indexing-and-ranking-math.md)
- [Security Model, Configuration & REST API Reference](docs/04-security-and-api.md)
- [Testing Guide, Benchmark Methodology, Troubleshooting & Roadmap](docs/05-testing-benchmarks-and-operations.md)
- [Contributing Guidelines](CONTRIBUTING.md) · [Security Policy](SECURITY.md) · [Changelog](CHANGELOG.md)

---

## Installation & Setup

### Prerequisites
- Python `3.12+` (verified on Python `3.14.10` with SQLite `3.54.1` FTS5)
- Node.js `20+` and `pnpm`

### 1. Environment Configuration
```bash
cp .env.example .env
# Generate and set a strong PSE_ADMIN_API_KEY inside .env before enabling admin routes:
python3 -c "import secrets; print(secrets.token_urlsafe(32))"
```

### 2. Backend Setup
```bash
cd backend
python3 -m venv --system-site-packages .venv
.venv/bin/pip install -r requirements.lock
# For development, linting, type checking, and tests:
# .venv/bin/pip install -r requirements-dev.lock
.venv/bin/python -m alembic upgrade head
.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

### 3. Frontend Setup
```bash
cd frontend
pnpm install --frozen-lockfile
pnpm dev
```
Open `http://127.0.0.1:5173/` (Vite proxies `/api` requests to `http://127.0.0.1:8000`).

---

## Verification & Benchmarks

Run all automated backend & frontend checks:
```bash
./scripts/run_checks.sh
```

Run the reproducible synthetic throughput benchmark (`200` documents, `22,203` tokens, `1,061` vocabulary terms, `60` queries) and IR quality evaluation harness (`8` documents, `7` graded `qrels`):
```bash
cd backend && .venv/bin/python ../benchmarks/run_benchmarks.py
cd backend && .venv/bin/python ../benchmarks/ir_eval.py
```

Latest measured throughput results (`Python 3.14.10`, SQLite WAL + `deterministic-ngram-128` embeddings):
- **Parse throughput**: `67.16 docs/sec` (`2.9781 s` total)
- **Indexing throughput**: `23.33 docs/sec` (`8.5733 s` total)
- **Embedding throughput**: `44.5 docs/sec` (`4.4941 s` total)
- **Keyword search latency**: `p50 = 51.863 ms`, `p95 = 72.320 ms`, `p99 = 73.299 ms`
- **Hybrid RRF search latency**: `p50 = 94.326 ms`, `p95 = 108.978 ms`, `p99 = 112.090 ms`
- **Index footprint**: `1,536,000 bytes` (`1.465 MB`), peak Python heap `4.065 MB`

Latest IR quality evaluation (`benchmarks/ir_eval.py`):
- **BM25F**: `MRR = 1.0000`, `P@3 = 0.4286`, `R@3 = 0.6667`, `NDCG@5 = 0.8540`
- **BM25F + PageRank**: `MRR = 1.0000`, `P@3 = 0.4286`, `R@3 = 0.6667`, `NDCG@5 = 0.8540`
- **Hybrid RRF + PageRank**: `MRR = 0.9286`, `P@3 = 0.4286`, `R@3 = 0.6667`, `NDCG@5 = 0.8786`

---

## License

Licensed under either of:

- Apache License, Version 2.0 ([LICENSE-APACHE](LICENSE-APACHE))
- MIT License ([LICENSE-MIT](LICENSE-MIT))

at your option.
