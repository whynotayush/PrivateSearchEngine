# Changelog

All notable changes to Private Search Engine are documented in this file.

## [1.1.0] - 2026-12-27

### Added
- **Universal Attribution & Citation Metadata**: Added creator credit (**Ayush Anshuman Rout**, [@whynotayush](https://github.com/whynotayush)) across [CITATION.cff](CITATION.cff), `backend/pyproject.toml`, FastAPI OpenAPI metadata & `/api/v1/health`, `frontend/package.json`, `Footer.tsx`, `ShortcutsModal.tsx`, `extension/manifest.json` + popup/options UI, `src-tauri/Cargo.toml` + `tauri.conf.json`, `android/` Mode dialog, `deploy/helm/Chart.yaml`, `README.md`, `CONTRIBUTING.md`, and `SECURITY.md`. (`LICENSE-MIT` and `LICENSE-APACHE` left unchanged.)
- **Keyboard Shortcuts & Copy Link (`frontend/`)**: Added `ShortcutsModal.tsx` (`?` shortcut), `Footer.tsx`, and 1-click `Copy link` button on `ResultCard.tsx`, plus E2E checks in `frontend/e2e/run_e2e.mjs`.
- **Desktop Diagnostics & macOS Intel CI (`src-tauri/`, `.github/workflows/desktop.yml`)**: Appended sidecar stderr to `<app_data_dir>/sidecar.log` instead of discarding it, added bundle publisher/copyright/homepage/longDescription metadata, and switched macOS CI target from capacity-constrained `macos-latest` (arm64) to active `macos-15-intel` (with optional `macos-15` arm64 dispatch input).

### Fixed
- **Android Real FTS5/FTS4 Retrieval & Responsible Crawling (`LocalSearchEngine.kt`)**: Wired sanitized quoted `documents_fts MATCH ?` queries (with safe fallback) into `loadCandidateRows()`, reported real `SELECT COUNT(*) FROM documents_fts` in `statsJson()`, added `robots.txt` checking and SSRF-validated redirect-hop following (max 3 hops) in `fetchAndIndexPublicUrl()`, and updated `android/README.md` to document dual-mode architecture.
- **Documentation Sync (`README.md`)**: Updated `quality_lab.py` metrics (`clustering purity = 1.0`, `pair_f1 = 1.0`, `collapsed_count = 2.0`, `41.77 docs/s`) and replaced stale Android/Desktop notes with the `v1.1.0` multi-platform download table.

## [1.0.0] - 2026-12-27

### Added
- **Dual-Mode Standalone Android APK (`android/`)**: Built-in on-device SQLite search engine (`LocalSearchEngine.kt`, FTS5 with FTS4/LIKE fallback) + loopback-only `127.0.0.1:0` server (`LocalLoopbackServer.kt`, strict `Host`/`Origin` enforcement) serving the compiled React UI with zero remote server required. Includes 1-click starter pack, public URL crawler (SSRF-guarded), local document upload (`ACTION_OPEN_DOCUMENT`), instant answers, bookmarks, adaptive launcher icon (`mipmap-anydpi-v26`), app shortcuts (`shortcuts.xml`), `ACTION_PROCESS_TEXT`/`ACTION_SEND` intents, and one-tap switcher to self-hosted server mode.
- **Self-Contained Desktop Installers with Bundled Sidecar (`backend/launcher.py`, `src-tauri/`, `.github/workflows/desktop.yml`)**: PyInstaller-bundled FastAPI sidecar (`pse-backend`) with embedded worker, OS app-data SQLite store, `0600` admin key injected strictly inside the native Tauri v2 WebView, loopback `Host`/`Origin` middleware, multi-size `.ico`/`.icns`/PNG icons, and GitHub Actions matrix shipping Windows (`.exe` NSIS + `.msi`), macOS (`.dmg`), and Linux (`.AppImage` + `.deb`).
- **First-Run Onboarding & Starter Reference Pack (`POST /api/v1/ingest/starter-pack`, `OnboardingCard.tsx`)**: One-click indexing of 6 local Markdown/Python reference docs, drag-and-drop file upload zone, and quick crawl CTA when the index is empty.
- **Expanded Zero-Network Instant Answers (`app/retrieval/instant_answers.py`, `InstantAnswerCard.tsx`)**: Added percentage calculations, hex↔RGB↔HSL color conversion with live swatch preview, Unix timestamps, date calculations, UUID/SHA-256/HTTP status developer utilities, and IPv4 CIDR subnet calculations.
- **Responsive Mobile & Result Polish (`MobileMenuSheet.tsx`, `SearchSkeleton.tsx`, `ResultCard.tsx`, `manifest.webmanifest`)**: Mobile overflow menu (`<640px`, `44px` touch targets), collapsed operator chips toggle, animated loading skeletons, deterministic local domain monograms + breadcrumb URLs (zero external favicon leaks), and real PNG PWA icons (`icon-192.png`, `icon-512.png`, `icon-maskable-512.png`).

### Fixed & Hardened
- **Private Mode Leak Fixes**: Blocked remote `merge_federated_results` on `POST /api/v1/search` when `private_mode=true` (`search.py`), and blocked `GET /api/v1/suggest` calls in `SearchBar.tsx` when `privateMode=true`.
- **Auth & Federation Scalability/Hardening**: Replaced O(N) `limit(500)` API key scan with O(1) indexed `key_hash` lookup + `hmac.compare_digest` (`auth.py`). Enforced per-peer federation rate limiting (`429 Retry-After`) before crypto verification and narrowed Ed25519 lookup by `x-pse-federation-peer` (`federation.py`).
- **Image Proxy & Clustering Fixes**: URL-encoded `img_url` with `quote(..., safe="")`, prefixed relative proxy paths with `getServerOrigin()`, added graceful `onError` preview fallback (`ImageResultGrid.tsx`), stripped query operators for `select_knowledge_card`, skipped clustering on `code`/`images`, and improved clustering quality (`purity = 1.0`, `pair_f1 = 1.0`, `collapsed_count = 2.0` in `quality_lab.py` regression gate).
- **Persistent Service Worker Preferences (`sw.js` `v8`)**: Persisted `offlineSearchCachingEnabled` in IndexedDB (`pse-sw-prefs`) across SW restarts and removed async `event.waitUntil` calls.
- **Tauri v2 Build Fix**: Resolved the `v0.7.0` `beforeBuildCommand` double-`frontend/` path error, added `src-tauri/icons/`, switched to SHA-pinned `tauri-apps/tauri-action`, and bumped extension (`1.0.0`) and Helm chart (`1.0.0`).

## [0.7.0] - 2026-12-27

### Added
- **Structured Extraction, Knowledge Cards, Code & Image Verticals (`app/parser/structured_extractor.py`, `app/retrieval/knowledge_cards.py`)**: Extracted JSON-LD entities, OpenGraph metadata, safe image metadata, and Markdown/HTML code blocks (`programming_lang`, Python/code symbols) powering `code` and `images` verticals, `KnowledgeCard`, `CodeResultCard`, and privacy-first click-to-load `ImageResultGrid`.
- **Opt-In SSRF-Safe Image Proxy (`/api/v1/images/proxy`)**: Disabled by default (`PSE_ALLOW_EXTERNAL_IMAGE_PREVIEWS=false`, `PSE_ALLOW_IMAGE_PROXY=false`); enforces SSRF/redirect checks, blocks SVG/active types, caps bytes, and returns sandbox CSP + `nosniff`.
- **PRF Query Expansion, Result Clustering & Indic/CJK Spellcheck (`app/retrieval/prf.py`, `clustering.py`, `spellcheck.py`)**: Added optional Pseudo-Relevance Feedback refinement chips, domain/title result clustering (`ClusterGroup`), non-overlapping highlight merging, and Unicode spellcheck.
- **Persistent Lease-Locked Source Scheduler (`app/services/source_scheduler.py`)**: Recurring RSS/Atom/sitemap/local-dir sync scheduler visible inside `AdminDrawer` (`SchedulerPanel`).
- **Opt-In Privacy-Preserving Federation (`app/federation/`, `app/api/routes/federation.py`)**: Disabled by default (`PSE_FEDERATION_ENABLED=false`). Implements HMAC-SHA256 / optional Ed25519 signed peer queries, ±60s replay protection, nonce cache, circuit breaker, SSRF guards, per-peer rate limits, and explicit UI toggle.
- **OpenTelemetry, Metrics & Verified Backups (`app/services/telemetry.py`, `backups.py`, `metrics.py`)**: Optional PII-scrubbing OTel tracing (`PSE_OTEL_ENABLED=false`), worker/backup/federation Prometheus metrics, SHA-256 tamper-checked backup restore, PostgreSQL `pg_dump` support, and optional `[s3]` backup target.
- **Android APK & Tauri v2 Desktop Clients (`android/`, `src-tauri/`)**: Clean-room zero-tracker Kotlin Android shell (`io.github.whynotayush.privatesearch`, offline bundled UI + self-hosted server switcher + `allowBackup="false"` + strict `network_security_config.xml`) built in CI (`android-apk` job), plus least-privilege Tauri v2 desktop scaffold (`src-tauri/`, `desktop.yml`) and validators.
- **Frontend, Extension `v0.7.0`, Playwright E2E, Observability & Helm**: Modular `ModalShell`/`OpsPanels`/`RankingExplanationPanel`, runtime server URL override (`pse_server_url_v1`), `Promise.allSettled` admin/workspace resilience, POST Blob search export, WAI-ARIA arrow-key vertical tabs, `sw.js` `v7`, `extension/shared.js` + `Alt+Shift+P` shortcut + zero inline styles, Playwright Chromium E2E CI job (`frontend/e2e/run_e2e.mjs`), Grafana/Prometheus/ServiceMonitor manifests (`deploy/observability/`), and non-root read-only Helm chart (`deploy/helm/private-search-engine/`).
- **Upgraded Quality Lab (`benchmarks/quality_lab.py`)**: Expanded to 48 docs / 12 train / 18 held-out queries (`ko` & `zh`), `hybrid_prf_expanded`, clustering purity/pair-F1 eval, and optional `--dataset-dir` BEIR loader.

### Fixed & Hardened
- Fixed runtime `allow_loopback_in_tests=` `TypeError` bugs in `source_scheduler.py`, `federation/client.py`, and `api/routes/federation.py` (renamed to `allow_loopback=`).
- Fixed circular import (`backends.py` ↔ `pgvector_store.py` ↔ `keyword_retriever.py`), `pagerank.py` SQLAlchemy bulk update crash, `fetcher.py` `bytearray` response attribute error, `code` vertical filtering for HTML pages with code blocks, `DocumentModal` `confirmingDocId` reset, `WorkspaceModal` ESLint `react-hooks/set-state-in-effect`, and `useFocusTrap` visibility check.
- Hardened `docker-compose.postgres.yml` with Redis `requirepass` + AOF + worker heartbeat healthcheck + `PSE_AUTO_CREATE_SCHEMA=false`, and aligned `backend/Dockerfile` (`UID 10001`, `postgresql-client`) and `frontend/Dockerfile` (`node:22-alpine`).

## [0.6.0] - 2026-12-26

### Added
- **Durable Crawl Worker & Queue Execution (`app/worker.py`, `app/crawler/queue_backend.py`, `app/api/routes/crawl.py`)**: Wired `PersistentSQLQueue` and `RedisListQueue` into real crawl execution with standalone `python -m app.worker` entrypoint, opt-in embedded worker (`PSE_EMBEDDED_WORKER_ENABLED=false` by default), thread-safe drain-on-cancel (`_run_thread_safe`), `pause`/`resume`/`stop` transitions, heartbeat leases, exponential backoff + jitter, dead-letter queue retry (`POST /api/v1/crawl/queue/retry-dlq`), worker telemetry (`GET /api/v1/crawl/workers`), queue snapshot (`GET /api/v1/crawl/queue`), and crash recovery (`recover_stale_jobs_and_queue`).
- **Database Search-Backend Adapter & Portable Migrations (`app/database/backends.py`, `app/database/init_postgres.py`, `0005_v06_platform_upgrade.py`)**: Unified `FullTextBackend` (`SQLiteFullTextBackend` + `PostgresFullTextBackend`), fixed PG boolean/FTS portability in `0001`/`0004`, added explicit `migrate` and standalone `worker` services to `docker-compose.postgres.yml` with Redis AOF persistence and required `${PSE_POSTGRES_PASSWORD:?...}`.
- **Deployment Modes, Scoped RBAC & Tenant Isolation (`app/security/auth.py`, `app/api/routes/auth_keys.py`, `app/api/routes/history.py`)**: Added `PSE_DEPLOYMENT_MODE` (`local` | `protected` | `multi_user`), enforced `read` scope on protected reads, `owner_id` tenant isolation across history/bookmarks/saved searches/sessions/collections/private docs/`QueryResultCache`, API key `expires_at` + atomic rotation (`POST /api/v1/admin/keys/{id}/rotate`), and `auth_failure` audit logging.
- **Atomic Redis Lua Rate Limiter & Hardening (`app/security/rate_limiting.py`, `app/security/network_safety.py`, `app/logging_config.py`)**: Single Lua sliding-window script using Redis server `TIME`, explicit outage fallback (`memory`/`deny`), NAT64 (`64:ff9b::/96`, `64:ff9b:1::/48`) SSRF blocking, log redaction for Bearer/query params, and security headers on early `400`/`413`/`429`/`500` responses.
- **Unified Content Sources, Local Documents & Workspace (`app/ingestion/doc_parsers.py`, `app/api/routes/workspace.py`)**: Added Collections, Content Sources (RSS/Atom/sitemap/web/url/local_dir) + sync, safe local `.pdf`/`.docx`/`.md`/`.txt`/`.html` ingestion with ZIP-bomb and `PSE_LOCAL_INGEST_DIRS` path-traversal guards, Saved Searches, Bookmarks + export, Research Sessions, and Search Verticals (`all`/`web`/`news`/`documents`/`bookmarks`/`docs`).
- **Extended Query Grammar & Multilingual Profiles (`app/retrieval/query_parser.py`, `app/indexing/language_profiles.py`, `stemmer.py`, `tokenizer.py`)**: Added `NOT`, `-intitle:`, `-inurl:`, `title:`, `intext:`, `exact:`, `before:`, `after:`, `filetype:`, `author:`, `collection:`, `source:`, `type:`, `NEAR/n`, fixed parenthesized query scanning, added `pt`/`it` light stemmers and `hi`/`bn`/`or` script-aware stopwords/matra preservation without English stemming, and fixed CJK bigram spans.
- **Search Quality Lab & Verified Backups (`benchmarks/quality_lab.py`, `app/api/routes/index.py`)**: Added 48-doc / 12-train / 16-held-out 10-pipeline IR Quality Lab with `--check-regression` gate; upgraded SQLite backups with `0600` perms, `PRAGMA integrity_check`, SHA-256 `backup_records`, retention pruning, verify endpoint, and confirmation-gated staged restore (`POST /api/v1/index/restore`).
- **Privacy-First Search, PWA `sw.js` v6, Frontend UI & Extension `v0.6.0`**: Opt-in `store_search_history=false` and `offline_cache_enabled=false` defaults, `POST /api/v1/search` (`Cache-Control: no-store, private`) Private Search Mode, Vertical tabs, `AdvancedSearchModal`, `WorkspaceModal`, `AdminDrawer` queue/worker/pause/resume/multi-scope/rotate/backup-verify UI (`10s` polling), `sw.js` v6 `Cache-Control`/TTL/cap/`SKIP_WAITING`, and extension `optional_host_permissions` + subpath-safe URLs + connection test + `!strict`.
- **Supply Chain & CI Hardening (`.github/workflows/ci.yml`, `scripts/`)**: Pinned all GitHub Actions to verified 40-char commit SHAs, added `concurrency:` and `timeout-minutes:`, uploaded extension/SBOM artifacts + `SHA256SUMS.txt`, added full-app live PG+Redis test and Quality Lab regression gate.

### Fixed
- Eliminated `StaticPool` `:memory:` SQLite shutdown SIGSEGV by draining in-flight worker thread ops (`_run_thread_safe`) before closing DB connections and defaulting `PSE_EMBEDDED_WORKER_ENABLED=false`.
- Prevented duplicate `CrawlQueueItem` insertion on crawl `pause` → `resume`.
- Fixed `OnnxCrossEncoderReranker` 2D input feed shape via `WordPieceTokenizer.encode_pair()` and bounded `ProximityReranker` semantic boost scale.
- Fixed `AdminDrawer` 2s polling self-DoS, `mintedKey` persistence on close, comma-splitting URLs, `App.tsx` `Enter` key guard and logo reset, `DocumentModal` delete confirmation, `extension/background.js` silent fetch errors, and React 19 `react-hooks/set-state-in-effect` violations.

## [0.5.0] - 2026-12-25

### Added
- **Reliable Atomic Crawl Queues (`app/crawler/queue_backend.py`)**: Upgraded `PersistentSQLQueue` to use SQL `func.count`, PostgreSQL `FOR UPDATE SKIP LOCKED`, SQLite atomic conditional `UPDATE ... WHERE status='queued'` claim retries, and `requeue_stale()` crash recovery. Upgraded `RedisListQueue` from lossy `LPOP` to at-least-once `LMOVE` queue → processing list + `LREM` ack + `requeue_processing()` + DLQ.
- **PostgreSQL / `pgvector` Runtime Adapters & Live CI Services (`app/embeddings/pgvector_store.py`, `app/retrieval/postgres_fts_retriever.py`, `tests/integration/test_postgres_redis_live.py`)**: Parameterized `PgVectorStore` (`format_pgvector_literal`, upsert/delete/cosine HNSW search), static parameterized `PostgresFtsRetriever` (`websearch_to_tsquery` + `ts_rank_cd`), and new GitHub Actions `postgres-redis-integration` job exercising live `pgvector/pgvector:pg16` and `redis:7-alpine`.
- **Distributed Redis Rate Limiter (`app/security/rate_limiting.py`, `app/main.py`)**: Pluggable `RateLimitBackend` protocol with optional sorted-set sliding-window `RedisRateLimitStore` automatically enabled when `queue_backend="redis"` and `redis_url` is set.
- **RSS/Atom Feed Discovery & JS-Render Sidecar Wiring (`app/crawler/feed_parser.py`, `app/crawler/js_renderer.py`, `app/crawler/scheduler.py`)**: XXE-safe RSS 2.0 / RDF / Atom parser discovering `<link rel="alternate">` feeds inside `CrawlerEngine`, plus `looks_like_js_shell()` SPA detection gating optional `IsolatedJsRendererClient` rendering with graceful fallback to static HTML.
- **Field Operators & Domain Diversity (`app/retrieval/query_parser.py`, `keyword_retriever.py`, `hybrid_retriever.py`, `search_service.py`)**: Added `intitle:` (single word & quoted phrase), `inurl:`, `-site:`/`-domain:`, and `max_per_domain` (returning `collapsed_count` and synced to `/api/v1/export` and URL `mpd=`).
- **Expanded 24-Document / 12-Query IR Evaluation (`benchmarks/ir_eval.py`)**: Now reports `MRR`, `MAP`, `P@3`, `R@5`, `NDCG@5`, and `NDCG@10` across 6 pipelines including `hybrid_rrf_reranked_diverse`.
- **Frontend Power-User UX & TypeScript `6.0.3`**: Upgraded `typescript` to `6.0.3` (Dependabot PR `#8`); added clickable home-screen operator chips, normalized signal breakdown bars inside `Why ranked`, `Max per domain` filter control + collapsed count notice, PWA `pse-sw-update` reload toast, and **Clear Offline Cache** inspector/wipe in `SettingsModal` (`sw.js` `v5`).
- **Clean-Room Cross-Browser MV3 Extension `v0.5.0`, Packaging & SBOM**: Added original PNG icons (`16`/`48`/`128`), unified `background.scripts` + `background.service_worker` worker (`background.js`), address-bar omnibox keyword `pse`, right-click selection search & scoped `crawl`-key queueing, reproducible `scripts/package_extension.py` (`.zip`/`.xpi`), zero-dependency CycloneDX 1.5 generator `scripts/generate_sbom.py`, and `docs/06-cross-device-pwa-and-extension.md`.

### Fixed
- Eliminated Ruff `S608` from `PostgresFtsRetriever` via static parameterized SQL predicates.
- Resolved `scripts/validate_extension.mjs` paths relative to repository root (`import.meta.url`).

## [0.4.0] - 2026-12-25

### Added
- **Multi-User Scoped API Keys & RBAC (`app/security/auth.py`, `app/api/routes/auth_keys.py`)**: Alembic migration `0004_v04_rbac_and_queue` adds `api_keys` (SHA-256 hashed, `hmac.compare_digest`, plaintext shown once on creation, instant revocation) supporting `read`, `crawl`, `index`, and `admin` scopes alongside bootstrap `PSE_ADMIN_API_KEY`, plus **API Keys (RBAC)** UI in `AdminDrawer`.
- **PostgreSQL / `pgvector` Readiness & Durable Crawl Queue (`app/database/postgres_schema.py`, `app/crawler/queue_backend.py`)**: Dialect-aware engine pooling, conditional FTS5 bootstrap, idempotent `tsvector` GIN + `pgvector` HNSW DDL generator, optional `docker-compose.postgres.yml` overlay, `PersistentSQLQueue` (`crawl_queue_items`), and optional lazy-imported `RedisListQueue`.
- **Isolated Headless JS-Render Sidecar Client (`app/crawler/js_renderer.py`)**: Optional `PSE_JS_RENDERER_URL` worker client validating every target URL for SSRF safety before forwarding, capping response bytes, and disabling ambient proxy env vars (`trust_env=False`).
- **Local-Only Search Bangs (`app/retrieval/bangs.py`)**: `!kw`, `!hyb`, `!sem`, `!date`, `!latest`, `!rel`, `!strict`, `!safeoff`, `!mod`, and language bangs (`!en`, `!fr`, `!es`, `!de`, `!zh`, `!ja`, `!ko`, `!pt`, `!it`) resolved strictly locally without external redirects.
- **Installable Offline-Capable Cross-Device PWA (`frontend/public/sw.js`, `manifest.webmanifest`)**: Versioned Service Worker precaching the app shell, network-first `/api/v1/search` caching with `X-PSE-Cache: offline` fallback (never caching admin/auth routes), manifest `shortcuts`, Android `share_target`, Apple PWA tags, and live offline status banner.
- **Clean-Room Cross-Browser WebExtension (`extension/`)**: Original MV3 companion extension compatible with **Firefox 121+** and **Chromium** using strict `textContent` rendering (zero `innerHTML`), validated by `scripts/validate_extension.mjs` in CI.
- **Dependency Upgrades & React 19 Compiler Lint Refactor**: Merged Dependabot PRs `#1` (`nginx:1.31-alpine`), `#3` (`jsdom@31.3.0`), `#4` (`@testing-library/jest-dom@8.0.0`), `#5` (`eslint-plugin-react-refresh@0.5.8`); upgraded `frontend/Dockerfile` to `node:26-alpine` (`npm install -g pnpm@10`), `globals@17.15.1`, and `eslint-plugin-react-hooks@7.1.1`; eliminated all 5 `react-hooks/set-state-in-effect` violations via lazy URL state init, derived suggestions, and conditional modal mounting.

### Fixed
- Configured SQLAlchemy `StaticPool` for SQLite `:memory:` URLs in `app/database/session.py` so in-memory schemas persist across sessions.
- Replaced static `# type: ignore` lazy `redis` import with `importlib.import_module("redis")` for clean MyPy checking across environments.
- Eliminated Ruff `S608` warning in `build_pgvector_query_sql()` with static parameterized SQL branches.
- Added `frontend/src/vite-env.d.ts` (`/// <reference types="vite/client" />`) for `import.meta.env.PROD` typing.

## [0.3.0] - 2026-12-25

### Added
- **Anchor-Text Extraction, Graph Storage & Scoring**: Extracts descriptive non-generic anchor text into `Document.outgoing_link_anchors_json` and `PageLink.anchor_text` (Alembic migration `0003_v03_anchor_rerank_audit`), scores incoming anchor matches (`anchor_weight`), and surfaces `anchor_match_ratio` in `RankingExplanation` and `ResultCard`.
- **Multi-Language Stemming & CJK Bigram Segmentation**: Pure-Python `stem_word()` dispatcher supporting `en` (Porter), `es`, `fr`, and `de` light stemmers plus overlapping CJK bigram tokenization (Han, Hiragana, Katakana, Hangul) in `TextAnalyzer`.
- **Pluggable Second-Stage Reranking (`app/ranking/reranker.py`)**: `ProximityReranker` (O(T log Q) k-way min-heap minimum covering window with `0.8 * tightness + 0.2` in-order bonus) and optional local `OnnxCrossEncoderReranker` (`reranker_mode` & `reranker_top_k` configurable in `SettingsModal`).
- **Pure-NumPy IVF-Flat ANN Vector Index (`app/embeddings/ann_index.py`)**: Deterministic spherical K-Means++ Voronoi partitioning integrated into `VectorStore` above `vector_ann_threshold` (default `512`).
- **Immutable Admin Audit Log (`app/services/audit.py`)**: Append-only `admin_audit_logs` table recording all mutating admin endpoints with one-way `sha256:` token fingerprints (never raw credentials), exposed at `GET /api/v1/admin/audit` (admin-only) and rendered in `AdminDrawer`.
- **Local Related-Query Expansion & Keyboard Navigation**: Privacy-safe co-occurring **Related** query chips extracted from top result titles/headings (`app/retrieval/query_expansion.py`), plus `j`/`k`/`Enter` result navigation in `App.tsx`.
- **Expanded IR Evaluation Harness (`benchmarks/ir_eval.py`)**: Compares 5 pipelines (`bm25f`, `bm25f_plus_pagerank`, `bm25f_pagerank_anchor`, `proximity_reranked`, `hybrid_rrf_reranked`), achieving `MRR = 1.0000` and `NDCG@5 = 0.9221` with Hybrid RRF + Reranked.

### Fixed
- Reserved `0.2` headroom in `compute_min_span_proximity()` so adjacent in-order term windows (`1.0`) strictly outrank adjacent reversed windows (`0.8`).

## [0.2.0] - 2026-12-25

### Added
- **Incremental Conditional Re-Crawling**: `ETag`/`If-None-Match` and `Last-Modified`/`If-Modified-Since` headers with HTTP `304 Not Modified` handling (`status="not_modified"`, reusing stored outgoing links without re-parsing/re-indexing).
- **Proactive Sitemap Discovery & Page-Level Robots Directives**: Probes `{origin}/sitemap.xml` when `robots.txt` declares no sitemap (`max_depth >= 1`, robots/delay-gated) and enforces `X-Robots-Tag` and HTML `<meta name="robots">` (`noindex`, `nofollow`, `none`, bot-scoped directives) with `status="skipped_noindex"`.
- **Directed Link Graph & Damped PageRank (`app/ranking/pagerank.py`)**: Persisted `page_links` table (Alembic migration `0002_v02_crawl_and_links`), power-iteration PageRank with damping factor `0.85` and dangling-node mass redistribution, automatic refresh after crawl jobs, `POST /api/v1/ranking/pagerank`, and configurable `pagerank_weight` setting.
- **BM25F Field-Weighted Ranking & Explanations**: `BM25Scorer.score_term_bm25f()` weighting title (`3.0`), headings (`2.0`), and body (`1.0`) with field-specific length normalization plus `pagerank_score` inside `RankingExplanation`.
- **Fuzzy Spellcheck ("Did you mean?")**: Optimal String Alignment Damerau-Levenshtein distance (`app/retrieval/spellcheck.py`) against unstemmed `documents_fts_vocab` (with `vocabulary_terms` fallback) triggered on zero-hit queries.
- **Zero-Tracking Local Instant Answers (`app/retrieval/instant_answers.py`)**: Pure-Python AST arithmetic evaluator (zero `eval()`, clamped exponents/nodes, ISO-date and hyphenated-word guards), unit conversions (length, mass, temperature, SI/IEC data), and number-base conversions (`hex`, `bin`, `oct`, `dec`), rendered in `InstantAnswerCard` with copy support.
- **Pre-Pagination Facets, Filter-Parity Export & OpenSearch/PWA**: Domain and language facet chips (toggleable with `aria-pressed`), `GET /api/v1/export` (`json`/`csv` with `date_from`/`date_to`/`sort`/`safe_search` parity and tighter CSV formula neutralization covering leading whitespace and `\n`), `GET /opensearch.xml`, `manifest.webmanifest`, and vector `icon.svg`.
- **Admin Operations & Observability**: Zero-dependency Prometheus exposition endpoint (`GET /api/v1/metrics`, admin-only, zero PII/queries) and consistent online SQLite `.backup()` snapshot endpoint (`POST /api/v1/index/backup`, admin-only, server-chosen filename + SHA-256) with **Compute PageRank** and **Backup Database** controls in `AdminDrawer`.
- **IR Quality Evaluation Harness (`benchmarks/ir_eval.py`)**: Graded relevance corpus computing `MRR`, `P@3`, `R@3`, and `NDCG@5` across BM25F, BM25F+PageRank, and Hybrid RRF+PageRank.

### Fixed
- Preserved persisted `pagerank_weight` in `AppContainer.build_retriever()` when called with `app_settings=None`.
- Hardened CSV formula neutralization for leading whitespace and newline prefixes, and used `source_path.as_uri()` for URI-safe SQLite hot backups.

## [0.1.0] - 2026-12-24

### Added
- Phase 0 architecture proposal, threat model, database schema, and phase-wise acceptance criteria.
- Modular FastAPI backend (`app/api`, `app/crawler`, `app/parser`, `app/indexing`, `app/retrieval`, `app/ranking`, `app/embeddings`, `app/database`, `app/security`, `app/services`).
- Responsible async web crawler with SSRF/DNS-rebinding protection, `robots.txt` compliance, crawl frontier, domain rate intervals, and cancellation support.
- Resilient HTML extraction pipeline (`lxml` + `BeautifulSoup4` fallback), metadata parsing, SHA-256 exact deduplication, and 64-bit SimHash near-duplicate detection.
- Custom positional inverted index + Porter stemmer paired with transactional SQLite FTS5 indexing and integrity verification.
- Boolean/phrase/prefix query parser, exact BM25 scoring, freshness & field signals, optional ONNX/pluggable semantic embeddings, Reciprocal Rank Fusion (RRF), and transparent per-result ranking explanations.
- Accessible, minimal React + TypeScript + Tailwind search interface with Insights (`CorpusModal`), filters, URL query-param sync, document inspector/deletion, `AbortController` cancellation, local/server history controls, settings, and token-protected admin console (with `forceReindex` toggle).
- Comprehensive unit (including `test_hardening_regressions.py` and `test_onnx_and_sitemap.py`), integration, security, performance benchmark, and end-to-end test suites plus split runtime/dev lockfiles (`requirements.lock` / `requirements-dev.lock`), full engineering documentation, and CI workflows.

### Fixed & Hardened
- Crawler `Retry-After` HTTP-date parsing, charset detection, IPv6 `robots.txt` redirect handling, IP-literal TLS SNI/pooling guards, concurrent worker dispatch, non-caching of transient `0`/`429`/`5xx` robots errors, and XXE-safe `robots.txt`-declared sitemap discovery.
- Parser `<base href>` resolution, multi-`<article>` selection, `<pre>` newlines, table cells, recursive JSON-LD `@graph`, math inequality preservation, and Unicode SimHash tokenization.
- Raw stopword-gap phrase positions, `LIKE` wildcard escaping, canonical duplicate promotion and stale embedding cleanup on delete, `VectorStore.invalidate_cache()` wiring, boolean AST query parser precedence, deferred `Document.main_text` loading in a single DB session, and dynamic `PUT /api/v1/settings` embedding reload.
- Stabilized modal/drawer `useEffect` dependencies via refs so parent state updates no longer wipe settings status banners, reset dirty edits, steal focus, or re-fetch job logs per keystroke.
- Fixed React StrictMode double-mount abort hang on deep-linked `/?q=...` URL loads and switched mobile header utility labels from `hidden sm:inline` to `sr-only sm:not-sr-only` for screen-reader accessibility.
- Adversarial final audit fixes: removed broken `COPY alembic ./alembic` in `backend/Dockerfile`, added `--proxy-headers` with safe `PSE_FORWARDED_ALLOW_IPS`, enforced domain policy and `robots.txt` on HTTP redirects, kept scheduler waiting for final in-flight page ingestion at `max_pages`, replaced `robots.txt` regex matching with linear-time glob matching, restricted sitemap discovery to permitted hosts after robots checks, stripped operators and enforced exclusions/boolean clauses in Hybrid RRF mode, gated `search_queries` behind `store_search_history` and cleared/purged it with history, added monotonic `embeddings_revision` cache signature for `VectorStore`, fixed `onnx_local` probe failure cleanup with locking, tokenized `passes_safe_search` via regex, reparented child duplicates on canonical re-index, preserved inline HTML tags in `content_extractor`, checked FTS5 ID-set parity in `verify_integrity`, moved rate-limit checks ahead of body streaming with `Permissions-Policy`, fixed Tailwind v4 manual `.dark` variant, added modal `useFocusTrap` and `/` shortcut guards, prevented `loadSystemMetadata` from overwriting URL overrides, added `Headings TF` column, formatted FastAPI `422` validation arrays, added `nginx.conf` CSP/`Permissions-Policy`, added Docker healthcheck, and made `scripts/run_checks.sh` portable.
- Added unstemmed `documents_fts_vocab` (`fts5vocab`) autocomplete suggestions, stemmed prefix search fallback (`database*`), IPv4 & IDN punycode domain-filter validation, `asyncio.to_thread` offloading for page parse/index/embed ingestion, bounded background crawl task registry with lifespan cancellation, `run_immediately` `max_pages <= 50` and domain allow/block validation, post-commit embedding reload in `PUT /api/v1/settings`, whitespace rejection on `embedding_model_name`, noise-skipping `<h1>` title fallback, O(N) multi-`<article>` ancestor check, full `SettingsModal` backend controls, active crawl job auto-polling in `AdminDrawer`, and `Enter`-to-apply in `FiltersBar`.
