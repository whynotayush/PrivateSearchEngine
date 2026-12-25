# Private Search Engine

[![CI](https://github.com/whynotayush/PrivateSearchEngine/actions/workflows/ci.yml/badge.svg)](https://github.com/whynotayush/PrivateSearchEngine/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/whynotayush/PrivateSearchEngine)](https://github.com/whynotayush/PrivateSearchEngine/releases)
[![License: MIT OR Apache-2.0](https://img.shields.io/badge/license-MIT%20OR%20Apache--2.0-blue.svg)](LICENSE-MIT)

**Private Search Engine** is an independent, privacy-first web search and information retrieval system written from scratch with Python (FastAPI, SQLAlchemy, SQLite FTS5 + custom inverted index) and React + TypeScript.

It does **not** depend on Google, Bing, SerpAPI, Tavily, or any external search API.

---

## Core Capabilities

- **Responsible Async Crawler (`app/crawler/`)**: URL normalization, deduplication, bounded concurrent domain-aware crawl frontier, RFC 9309 `robots.txt` (`Allow`/`Disallow`/`Crawl-delay`/`Sitemap`) caching (transient errors uncached), XXE-safe XML sitemap discovery (`app/crawler/sitemap.py`), HTTP `429`/`503` (`Retry-After` seconds + HTTP-date) backoff, charset detection, and graceful cancellation.
- **SSRF & DNS-Rebinding Hardening (`app/security/`)**: Rejects non-HTTP(S) schemes, embedded credentials, internal/loopback/private/link-local/CGNAT/reserved IPs, validates every manual redirect hop, and pins resolved IPs (`Host` + TLS `sni_hostname`).
- **Resilient HTML Extraction & Dedup (`app/parser/`)**: `lxml` primary + `BeautifulSoup4` fallback parser stripping scripts/styles/nav/ads/footers, extracting metadata & JSON-LD fields, computing SHA-256 exact hashes and 64-bit SimHash near-duplicate fingerprints.
- **Dual-Layer Indexing (`app/indexing/`)**: Custom positional inverted index (`vocabulary_terms` + `postings`) with configurable Porter stemming and stop-word filtering, paired with transactionally synchronized SQLite `FTS5` (`documents_fts`).
- **Information Retrieval & Transparent Ranking (`app/ranking/`, `app/retrieval/`)**: Recursive-descent boolean AST (`AND`/`OR`/`-exclude`/`"exact phrase"`/`prefix*`/`site:`/`domain:`/`lang:`) query parser, exact Okapi BM25 ($k_1, b$) scoring with deferred body loading, optional local semantic retrieval (`app/embeddings/`, including pure-Python `WordPieceTokenizer` + `onnx_local` ONNX Runtime provider) with cosine similarity and dynamic reload, Reciprocal Rank Fusion (RRF), XSS-safe structured snippet highlighting, and per-result `RankingExplanation` telemetry.
- **Accessible Search Interface (`frontend/`)**: Responsive React + TypeScript + Vite + Tailwind UI with autocomplete suggestions (`combobox`), URL query-param sync, `AbortController` cancellation, Corpus Insights (`CorpusModal`), document inspector/deletion, local search history controls, settings, and token-protected Crawl & Index drawer (with `forceReindex` toggle).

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

Run the reproducible synthetic benchmark (`200` documents, `22,203` tokens, `1,061` vocabulary terms, `60` queries):
```bash
cd backend && .venv/bin/python ../benchmarks/run_benchmarks.py
```

Latest measured results (`Python 3.14.10`, SQLite WAL + `deterministic-ngram-128` embeddings):
- **Parse throughput**: `43.27 docs/sec` (`4.6227 s` total)
- **Indexing throughput**: `16.32 docs/sec` (`12.2545 s` total)
- **Embedding throughput**: `37.43 docs/sec` (`5.3435 s` total)
- **Keyword search latency**: `p50 = 50.015 ms`, `p95 = 71.600 ms`, `p99 = 76.821 ms`
- **Hybrid RRF search latency**: `p50 = 94.273 ms`, `p95 = 114.413 ms`, `p99 = 116.073 ms`
- **Index footprint**: `1,523,712 bytes` (`1.453 MB`), peak Python heap `3.930 MB`

---

## License

Licensed under either of:

- Apache License, Version 2.0 ([LICENSE-APACHE](LICENSE-APACHE))
- MIT License ([LICENSE-MIT](LICENSE-MIT))

at your option.
