# Comprehensive Repository Audit (`v0.5.0` Baseline)

**Audit Date:** 2026-12-26  
**Baseline Commit:** `1bfb65a` (tag `v0.5.0`)  
**Methodology:** Complete static end-to-end inspection of all modules in `backend/app/`, `backend/tests/`, `frontend/`, `extension/`, `scripts/`, `benchmarks/`, `docs/`, Dockerfiles, Compose files, lockfiles, and `.github/workflows/ci.yml`. No README claim was accepted without tracing its live execution path.

---

## 1. End-to-End Execution Path Traces (Baseline `v0.5.0`)

### A. Crawl Path (Observed)
```text
POST /api/v1/crawl/jobs (crawl.py:61)
 -> SecurityMiddleware (rate limit, max_body_bytes, headers)
 -> CrawlAuthDep = require_scope("crawl") (fail-closed 503 if no bootstrap/DB key)
 -> SSRF check on seeds (blocking DNS via to_thread; domain allow/block NOT checked here)
 -> CrawlJobRepository.create_job(status="pending") + AdminAuditLog
 -> In-process dispatch ONLY: asyncio.create_task(_run_bounded) or inline under Semaphore(2)
 -> CrawlService.execute_job() -> fresh CrawlerEngine + in-memory UrlFrontier
    [BYPASSED: PersistentSQLQueue, RedisListQueue, crawl_queue_items, Domain.is_allowed/is_blocked]
 -> robots.txt (fail-open on 5xx/429/network errors)
 -> sitemap.xml (unconditional fallback probe)
 -> SafeHttpFetcher.fetch_html() (DNS/IP pinning, SNI, redirects, conditional ETag/304)
 -> X-Robots-Tag / regex meta noindex (BEFORE optional JS renderer!)
 -> Optional IsolatedJsRendererClient (no auth header, no pinned IP, drops internal redirects)
 -> RSS/Atom <link rel="alternate"> feed discovery (after HTML fetch)
 -> DocumentIndexer.index_parsed_page() (SHA-256 + O(N) SimHash; canonical_url unused)
 -> CustomInvertedIndex (EN Porter only; language never passed; meta_description omitted)
 -> SQLiteFTS5Index (unconditional SQLite SQL; crashes on PostgreSQL)
 -> Optional EmbeddingGenerator -> DocumentEmbedding BLOB (PgVectorStore bypassed)
 -> rebuild_link_graph_and_pagerank() (runs even if stopped/failed)
```

### B. Search / Retrieval / Frontend / PWA / Extension Traces (Observed)
- **Search**: `GET /api/v1/search?q=...` -> unauthenticated (`read` scope dead) -> `parse_local_bangs` (`!date` wrongly overrides explicit `sort=`) -> `parse_search_query` (`\S+` swallows `)`) -> `HybridRetriever` (skips `strict_boolean` in `semantic`, omits `must_terms` in both) -> `KeywordRetriever` (`operator_only` ignores exclusions) -> `OnnxCrossEncoderReranker` (`AttributeError: encode_pair`) -> `ProximityReranker` (wrong boost scale in `semantic` mode) -> `HistoryRepository.record_search()` (`store_search_history=True` default, ignores `retention_days=0`).
- **PostgreSQL**: Only `detect_db_dialect()` is wired in `session.py`. `PgVectorStore`, `PostgresFtsRetriever`, and `generate_postgres_search_ddl()` are unused in `backend/app/`. Migrations `0001` & `0004` fail on PostgreSQL (`Boolean` `server_default=1/0`, unconditional `CREATE VIRTUAL TABLE documents_fts`, index name drift). `backend/Dockerfile` omits `psycopg[binary]` and `redis`.
- **Redis**: `RedisRateLimitStore` uses two non-atomic pipelines (TOCTOU race), lacks timeouts/error handling, blocks the event loop, and bypasses FastAPI's exception handler. `RedisListQueue` is unwired, uses colliding per-instance `self._seq` IDs, drops payload in DLQ, and globally requeues active items.
- **Frontend / PWA**: `AdminDrawer` polls 3 endpoints every 2s (90 req/min > 30/min admin limit), keeps `mintedKey` in state across close/reopen, comma-splits seed URLs. `App.tsx` `Enter` handler opens results even on focused buttons/links. `sw.js` always caches `GET /api/v1/search`, ignores `Cache-Control`, has no cap/TTL, and calls `skipWaiting()` while emitting an update-available banner.
- **Browser Extension**: Clean-room, zero `innerHTML`. Lacks `optional_host_permissions`, strips subpaths (`parsed.origin`), omits `!strict` despite docs, lacks connection test/clear-key, and `background.js` silently discards crawl-queue HTTP/network errors.

---

## 2. Capability Classification Matrix

| Capability | Status | Key Baseline Citation |
|---|---|---|
| Constant-time admin bootstrap key & SHA-256 DB API keys | **Implemented and verified** | `backend/app/security/auth.py:52-127` |
| RBAC scopes `crawl`, `index`, `admin` | **Implemented and verified** | `backend/app/api/dependencies.py:39-41` |
| RBAC scope `read` enforcement | **Implemented but not fully integrated** | `security/auth.py:18`, never wired |
| Multi-user tenant isolation | **Missing** | No `tenant_id`/`owner_id` columns in `models.py` |
| API key rotation & expiration | **Missing** | No `expires_at` or rotate route in `auth_keys.py` |
| History opt-in privacy & auth protection | **Broken or incomplete** | `config.py:85` (`True` default); `history.py:18-49` unauthenticated |
| Private search mode (`POST /search`, `no-store`) | **Missing** | Only `GET /search` exists |
| SSRF / DNS-rebinding IP pinning (direct HTTP) | **Implemented and verified** (NAT64 gap) | `network_safety.py:62-212`, `fetcher.py:147-305` |
| Durable crawl queues (`PersistentSQLQueue`, `RedisListQueue`) | **Implemented but not fully integrated** | `queue_backend.py` never called by `CrawlService`/`CrawlerEngine` |
| Standalone worker (`python -m app.worker`), pause/resume, heartbeat, stale recovery, DLQ | **Missing** | In-process `asyncio.create_task` only |
| `docker-compose.postgres.yml` & `backend/Dockerfile` distributed stack | **Broken or incomplete** | Missing `psycopg`/`redis` install; Redis persistence off; default password; concurrent migrations |
| Alembic migrations `0001`–`0004` on PostgreSQL | **Broken or incomplete** | `0001:29,30,54,238-250`, `0004:29,57` |
| PostgreSQL search/vector runtime (`PgVectorStore`, `PostgresFtsRetriever`) | **Implemented but not fully integrated** | Hardcoded SQLite FTS5 across `app/`; `OperationalError` only |
| `RedisRateLimitStore` atomic sliding window | **Broken or incomplete** | Two separate non-atomic pipelines (`rate_limiting.py:107-124`) |
| Safe React snippet highlighting & XSS controls | **Implemented and verified** | `HighlightedText.tsx`, `ResultCard.tsx:23,46-56` |
| Instant Answers (safe AST math, units, base conv) | **Implemented and verified** | `instant_answers.py:1-328` |
| BM25F, PageRank, anchor scoring, RRF, explanations | **Implemented and verified** (minor tuning/semantic bugs) | `bm25.py`, `ranking_engine.py`, `pagerank.py` |
| `OnnxCrossEncoderReranker` | **Broken or incomplete** | Calls missing `WordPieceTokenizer.encode_pair` (`reranker.py:269`) |
| `ProximityReranker` | **Partially implemented** | Wrong boost scale in `semantic` mode (`reranker.py:197`) |
| Query parser boolean/parens/exclusions | **Broken or incomplete** | `\S+` swallows `)` (`query_parser.py:17`); missing `before:`/`after:`/`filetype:`/`author:`/`collection:`/`source:`/`type:`/`NEAR/n` |
| Hybrid/semantic operator fidelity | **Broken or incomplete** | `hybrid_retriever.py:71-82,169`; `operator_only` ignores exclusions |
| Multilingual stemming & CJK highlighting | **Implemented but not fully integrated** / **Broken** | `stemmer.py` `es`/`fr`/`de` unused; `tokenize_with_spans` omits CJK & NFKC |
| Local document ingestion (PDF/DOCX/TXT/MD/HTML) & Collections | **Missing** | HTML/XHTML only in `policies.py:7` |
| Search verticals (Web, News, Documents, Bookmarks, Tech Docs) | **Missing** | No vertical/source/collection schema |
| Saved searches, bookmarks & research sessions | **Missing** | No models/routes/UI |
| Backup verification & safe staged restore | **Partially implemented** / **Missing** | Backup lacks retention/`0600`/integrity check; restore missing |
| `AdminDrawer` operations & polling | **Broken or incomplete** | 90 req/min polling > 30/min limit; `mintedKey` leak; comma-split URLs |
| PWA `sw.js` privacy & update lifecycle | **Needs security review** | Always-on cache, ignores `Cache-Control`, `skipWaiting()` conflict |
| Browser extension (`extension/`) | **Partially implemented** / **Broken** | Zero `innerHTML`, but silent queue errors & missing `optional_host_permissions` |
| CI Action pinning & live PG/Redis full-stack tests | **Needs security review** / **Partially implemented** | Tag-pinned Actions (`@v7`), no full-stack PG app test, no Playwright E2E |
| Documentation (`docs/01`–`06`, `SECURITY.md`, `CONTRIBUTING.md`, `.env.example`) | **Partially implemented** | Stale env vars, overstated test coverage, `!strict` & shortcut mismatches |

---

## 3. Remediation Plan Mapped to Phases 1–16

1. **Phase 1**: Wire `PersistentSQLQueue` and `RedisListQueue` into real crawl execution (`app/worker.py`, job lifecycle states, pause/resume/cancel/heartbeat/stale recovery/retry+backoff+jitter/DLQ, cross-job domain locks, fetcher 4xx/robots/redirect fixes).
2. **Phase 2**: Introduce `SearchBackendAdapter` (`SQLiteSearchBackend` / `PostgresSearchBackend`), fix `0001` & `0004` portability, add `0005_v06_platform_upgrade.py`, wire `PgVectorStore` + `PostgresFtsRetriever`, fix `domain.doc_count` and stale embeddings.
3. **Phase 3**: Repair `backend/Dockerfile` (`distributed` deps, remove concurrent startup migration) and `docker-compose.postgres.yml` (Redis AOF persistence, required password, explicit `migrate` & `worker` services).
4. **Phase 4**: Complete `AuthPrincipal`, `deployment_mode` (`local` | `protected` | `multi_user`), `read` scope, tenant ownership boundaries, API key rotation & `expires_at`, privacy-first `store_search_history=False` default, protected history, failed-auth audit.
5. **Phase 5**: Atomic Redis Lua sliding-window rate limiter with `TIME`/timeouts/fallback, security headers on early-return `400`/`413`/`429`, NAT64 SSRF unwrapping, log redaction, `POST /api/v1/search` with `Cache-Control: no-store`.
6. **Phase 6**: Backup `0600` perms, integrity verification, retention, safe staged restore, enhanced CycloneDX SBOM & SHA-pinned GitHub Actions.
7. **Phase 7–10**: Unified Source Registry + Local Document Ingestion (PDF/DOCX/TXT/MD/HTML with `pypdf` & `python-docx` + ZIP-bomb/traversal limits), Collections, Verticals (`all`, `web`, `news`, `documents`, `bookmarks`, `docs`), advanced query grammar (`before:`, `after:`, `filetype:`, `author:`, `collection:`, `source:`, `type:`, `title:`, `exact:`, `intext:`, `NEAR/n`, `NOT`, paren fix), multilingual profiles (`en`, `es`, `fr`, `de`, `pt`, `it`, `hi`, `bn`, `or`, `ja`, `ko`, `zh`), Saved Searches, Bookmarks & Research Sessions.
8. **Phase 11–12**: Fix `OnnxCrossEncoderReranker.encode_pair` & `ProximityReranker` scale; build `benchmarks/quality_lab.py` with held-out evaluation split; add revision/tenant-aware `QueryResultCache` & operational dashboard endpoints.
9. **Phase 13–14**: Modularize frontend & fix `AdminDrawer`/`App.tsx`/`SettingsModal`/`FiltersBar`/`DocumentModal`, add Private Search Mode, Verticals, Collections/Bookmarks/Saved Searches/Upload UI; upgrade `sw.js` (opt-in cache, `Cache-Control`, TTL/cap, safe updates) & MV3 extension (`optional_host_permissions`, connection test, clear key, `!strict`, error reporting, subpath-safe URL).
10. **Phase 15–16**: Concurrency, security, full-stack PG/Redis & Playwright E2E CI tests; complete `docs/07`–`20` & final empirical verification report.
