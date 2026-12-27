# Private Search Engine

[![CI](https://github.com/whynotayush/PrivateSearchEngine/actions/workflows/ci.yml/badge.svg)](https://github.com/whynotayush/PrivateSearchEngine/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/whynotayush/PrivateSearchEngine)](https://github.com/whynotayush/PrivateSearchEngine/releases)
[![License: MIT OR Apache-2.0](https://img.shields.io/badge/license-MIT%20OR%20Apache--2.0-blue.svg)](LICENSE-MIT)

**Private Search Engine** is an independent, privacy-first web search and information retrieval system written from scratch with Python (FastAPI, SQLAlchemy, SQLite FTS5 + custom inverted index) and React + TypeScript.

It does **not** depend on Google, Bing, SerpAPI, Tavily, or any external search API.

---

## Core Capabilities

- **Responsible Async Crawler (`app/crawler/`)**: URL normalization, deduplication, bounded concurrent domain-aware crawl frontier, durable `PersistentSQLQueue` + optional `RedisListQueue` (`queue_backend.py`), optional SSRF-validated isolated headless JS-render sidecar client (`js_renderer.py`), RFC 9309 `robots.txt` (`Allow`/`Disallow`/`Crawl-delay`/`Sitemap`) caching (transient errors uncached), page-level `X-Robots-Tag` and `<meta name="robots">` (`noindex`/`nofollow`/`none`) enforcement, conditional re-crawling (`ETag`/`Last-Modified`/`304 Not Modified`), XXE-safe XML sitemap discovery (`app/crawler/sitemap.py`) with proactive `/sitemap.xml` probing, HTTP `429`/`503` (`Retry-After` seconds + HTTP-date) backoff, charset detection, and graceful cancellation.
- **SSRF & DNS-Rebinding Hardening (`app/security/`)**: Rejects non-HTTP(S) schemes, embedded credentials, internal/loopback/private/link-local/CGNAT/reserved IPs, validates every manual redirect hop, pins resolved IPs (`Host` + TLS `sni_hostname`), and enforces multi-user scoped RBAC API keys (`read`/`crawl`/`index`/`admin`, SHA-256 hashed + `hmac.compare_digest`, instant revocation) alongside bootstrap `PSE_ADMIN_API_KEY`.
- **Resilient HTML Extraction & Dedup (`app/parser/`)**: `lxml` primary + `BeautifulSoup4` fallback parser stripping scripts/styles/nav/ads/footers, extracting metadata & JSON-LD fields, computing SHA-256 exact hashes and 64-bit SimHash near-duplicate fingerprints.
- **Dual-Layer Indexing & PostgreSQL Readiness (`app/indexing/`, `app/database/postgres_schema.py`)**: Custom positional inverted index (`vocabulary_terms` + `postings`) with multi-language stemming (`en` Porter, `es`/`fr`/`de` light stemmers), CJK bigram segmentation, and stop-word filtering, paired with transactionally synchronized SQLite `FTS5` (`documents_fts` + `documents_fts_vocab`), PostgreSQL dialect pooling + `tsvector` GIN / `pgvector` HNSW DDL overlay (`docker-compose.postgres.yml`), directed `page_links` graph with extracted anchor text, online SQLite `.backup()` hot snapshots, immutable SHA-256-fingerprinted admin audit logs, and admin-protected Prometheus `/api/v1/metrics`.
- **Information Retrieval & Transparent Ranking (`app/ranking/`, `app/retrieval/`)**: Local-only `!bang` shortcuts (`!kw`, `!hyb`, `!sem`, `!date`, `!strict`, `!safeoff`, `!en`/`!fr`/`!es`/`!de` — never redirecting externally), recursive-descent boolean AST (`AND`/`OR`/`-exclude`/`"exact phrase"`/`prefix*`/`site:`/`domain:`/`lang:`) query parser, field-weighted BM25F (`title`, `headings`, `body`) plus exact Okapi BM25 ($k_1, b$), damped iterative PageRank authority scoring, incoming anchor-text matching, pluggable second-stage reranking (`none`, minimum-span `proximity`, optional `onnx_cross_encoder`), fuzzy OSA Damerau-Levenshtein "Did you mean?" spellcheck, local related-query expansion, pre-pagination domain/language facets, zero-network local Instant Answers (safe AST math, unit & base conversions), optional local semantic retrieval (`app/embeddings/`, including pure-Python `WordPieceTokenizer` + `onnx_local` ONNX Runtime provider + deterministic NumPy `IVFFlatIndex` ANN index), Reciprocal Rank Fusion (RRF), XSS-safe structured snippet highlighting, CSV/JSON export with formula neutralization, and per-result `RankingExplanation` telemetry.
- **Cross-Device Installable PWA & Browser Extension (`frontend/`, `extension/`)**: Offline-capable React 19 + TypeScript + Vite + Tailwind PWA (Service Worker `sw.js` with offline search cache fallback, `shortcuts`, `share_target`, Apple PWA tags, offline status banner, `eslint-plugin-react-hooks@7` clean), plus a clean-room MV3 companion extension (`extension/`) for **Firefox 121+** and **Chromium** (strict DOM `textContent`, zero `innerHTML`). Includes autocomplete (`combobox`), Instant Answer card, clickable "Did you mean?" recovery, local **Related** chips, `j`/`k`/`Enter` navigation, toggleable facet chips (`aria-pressed`), JSON/CSV filter-parity export, OpenSearch (`/opensearch.xml`), Corpus Insights, document inspector/deletion, settings (`PageRank Weight`, `Anchor Weight`, `Reranker Mode`, `Reranker Top-K`), and RBAC-protected Crawl & Index drawer (`API Keys (RBAC)`, `Compute PageRank`, `Backup Database`, `Admin Audit Log`, `forceReindex`).

---

## Documentation

- [Architecture Proposal & Database Schema](docs/01-architecture-and-schema.md)
- [Crawler Design & HTML Parsing Pipeline](docs/02-crawler-and-parsing.md)
- [Indexing Architecture, BM25 Math, Semantic & Hybrid Ranking](docs/03-indexing-and-ranking-math.md)
- [Security Model, Configuration & REST API Reference](docs/04-security-and-api.md)
- [Testing Guide, Benchmark Methodology, Troubleshooting & Roadmap](docs/05-testing-benchmarks-and-operations.md)
- [Cross-Device PWA & Browser Extension Guide](docs/06-cross-device-pwa-and-extension.md)
- [Comprehensive v0.5.0 Repository Audit](docs/07-comprehensive-repository-audit.md)
- [Upgraded v0.6.0 System Architecture](docs/08-upgraded-system-architecture.md)
- [v0.6.0 Operations, Platform Features & Benchmarks](docs/09-v06-operations-and-features.md)
- [v0.7.0 Audit & Master Plan](docs/10-v07-audit-and-master-plan.md)
- [v0.7.0 Operations, Federation, Observability, Helm & Mobile/Desktop Clients](docs/11-v07-operations-and-features.md)
- [v1.0.0 Multi-Platform Architecture & Releases](docs/12-v10-multiplatform-architecture.md)
- [v1.1.0 No-Compromise Audit, Attribution & Upgrades](docs/13-v11-audit-and-upgrades.md)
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
# Optional standalone durable crawl worker (in a second terminal):
# .venv/bin/python -m app.worker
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

Run the reproducible synthetic throughput benchmark (`200` documents, `22,203` tokens, `1,061` vocabulary terms, `60` queries) and expanded IR quality evaluation harness (`24` multi-domain documents, `12` graded `qrels`):
```bash
cd backend && .venv/bin/python ../benchmarks/run_benchmarks.py
cd backend && .venv/bin/python ../benchmarks/ir_eval.py
cd backend && .venv/bin/python ../benchmarks/quality_lab.py --check-regression
```

Latest measured throughput results (`Python 3.14.10`, SQLite WAL + `deterministic-ngram-128` embeddings):
- **Parse throughput**: `63.73 docs/sec` (`3.1381 s` total)
- **Indexing throughput**: `20.72 docs/sec` (`9.6535 s` total)
- **Embedding throughput**: `44.61 docs/sec` (`4.4833 s` total)
- **Keyword search latency**: `p50 = 62.168 ms`, `p95 = 86.427 ms`, `p99 = 88.273 ms`
- **Hybrid RRF search latency**: `p50 = 108.325 ms`, `p95 = 128.286 ms`, `p99 = 132.133 ms`
- **Index footprint**: `1,576,960 bytes` (`1.504 MB`), peak Python heap `4.422 MB`

Latest IR quality evaluation (`benchmarks/ir_eval.py`, 24 docs / 12 graded qrels):
- **BM25F / +PageRank / +Anchor / Proximity Reranked**: `MRR = 1.0000`, `MAP = 0.7431`, `P@3 = 0.4722`, `R@5 = 0.7431`, `NDCG@5 = 0.9501`, `NDCG@10 = 0.9501`
- **Hybrid RRF + Reranked**: `MRR = 1.0000`, `MAP = 0.7674`, `P@3 = 0.4722`, `R@5 = 0.7431`, `NDCG@5 = 0.9128`, `NDCG@10 = 0.9238`
- **Hybrid RRF + Reranked + Domain Cap (`max_per_domain=2`)**: `MRR = 1.0000`, `MAP = 0.7326`, `P@3 = 0.4444`, `R@5 = 0.7222`, `NDCG@5 = 0.9090`, `NDCG@10 = 0.9118`

Latest Quality Lab regression gate (`benchmarks/quality_lab.py --check-regression`, 48 docs / 12 train / 18 held-out queries incl. `ko` & `zh`):
- **Indexing throughput**: `41.77 docs/s`
- **Held-out BM25F**: `MRR = 0.9722`, `NDCG@10 = 0.9763`
- **Held-out BM25F + Anchor & Multilingual Profiles**: `NDCG@10 = 0.9768`
- **Held-out Hybrid RRF**: `MAP = 0.9491`, `NDCG@10 = 0.9756`
- **Held-out Hybrid PRF Expanded**: `MRR = 0.9722`
- **Clustering evaluation**: `purity = 1.0`, `pair_f1 = 1.0`, `collapsed_count = 2.0`

Generate reproducible extension archives (`.zip` / `.xpi`), validate Android & Tauri configs, and build CycloneDX 1.5 SBOM:
```bash
node scripts/validate_extension.mjs
node scripts/validate_android_project.mjs
node scripts/validate_tauri_config.mjs
python3 scripts/package_extension.py
python3 scripts/generate_sbom.py
```

## Multi-Platform Clients & Deployment

Download verified prebuilt binaries from [GitHub Releases](https://github.com/whynotayush/PrivateSearchEngine/releases):

| Platform | Artifact | Runtime |
|---|---|---|
| **Android** (API 26–35) | `PrivateSearchEngine-1.1.0-android.apk` | Dual-mode: built-in SQLite `FTS5` search engine (`MATCH` + SSRF-guarded redirects + `robots.txt`) behind `127.0.0.1:0` loopback server, or remote server switcher |
| **Windows** (x64) | `.exe` (NSIS) & `.msi` | Self-contained Tauri v2 + bundled PyInstaller `pse-backend.exe` sidecar (zero Python/Docker install) |
| **Linux** (x64) | `.AppImage` & `.deb` | Self-contained Tauri v2 + bundled PyInstaller `pse-backend` sidecar |
| **macOS** (Intel x86_64) | `.dmg` | Self-contained Tauri v2 + bundled PyInstaller `pse-backend` sidecar (`macos-15-intel` CI build; optional `macos-15` arm64 dispatch) |
| **Chromium / Firefox** | `.zip` / `.xpi` | Clean-room MV3 companion extension (`v1.1.0`, omnibox `pse`, `Alt+Shift+P`, private POST toggle) |

- **Kubernetes & Observability (`deploy/`)**: Non-root read-only Helm chart (`deploy/helm/private-search-engine/`) plus Grafana dashboard, Prometheus alerts, and `ServiceMonitor` (`deploy/observability/`). See [docs/11-v07-operations-and-features.md](docs/11-v07-operations-and-features.md).

---

## Author & Credits

**Private Search Engine** is designed, engineered, and maintained by **Ayush Anshuman Rout** ([@whynotayush](https://github.com/whynotayush)).

- GitHub: [https://github.com/whynotayush](https://github.com/whynotayush)
- Repository: [https://github.com/whynotayush/PrivateSearchEngine](https://github.com/whynotayush/PrivateSearchEngine)
- Citation metadata: [CITATION.cff](CITATION.cff)

---

## License

Licensed under either of:

- Apache License, Version 2.0 ([LICENSE-APACHE](LICENSE-APACHE))
- MIT License ([LICENSE-MIT](LICENSE-MIT))

at your option.
