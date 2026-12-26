# v0.6.0 Operations, Platform Features & Verified Benchmarks

This document covers the architecture additions, operational workflows, verified measurements, and known limitations introduced in **Private Search Engine `v0.6.0`**. It complements [07-comprehensive-repository-audit.md](07-comprehensive-repository-audit.md) and [08-upgraded-system-architecture.md](08-upgraded-system-architecture.md).

## 1. Deployment Modes & Tenant Isolation

Configure `PSE_DEPLOYMENT_MODE` explicitly:

| Mode | Anonymous Reads | Scope Check | Tenant Ownership (`owner_id`) |
| --- | --- | --- | --- |
| `local` (default) | Permitted for localhost convenience | Mutations still require `PSE_ADMIN_API_KEY` / scoped key | Single `"default"` owner |
| `protected` | Rejected (`401`/`403`) | All reads require `read` (or `admin`) scope | Single `"default"` owner |
| `multi_user` | Rejected (`401`/`403`) | All reads require `read` scope; mutations require `crawl`/`index`/`admin` | Enforced across history, bookmarks, saved searches, sessions, collections, sources, private documents, and `QueryResultCache` keys |

API keys (`POST /api/v1/admin/keys`) support multiple scopes (`read`, `crawl`, `index`, `admin`), optional `owner_id`, optional `expires_at`, atomic rotation (`POST /api/v1/admin/keys/{id}/rotate`), and instant revocation (`DELETE /api/v1/admin/keys/{id}`). Only SHA-256 digests are persisted; verification uses `hmac.compare_digest`.

## 2. Durable Crawl Worker & Queue Architecture

- **Queue Backends (`PSE_QUEUE_BACKEND`)**:
  - `sql` (default): `PersistentSQLQueue` stored in `crawl_queue_items` (PostgreSQL `FOR UPDATE SKIP LOCKED`, SQLite conditional `UPDATE` retry loop), with exponential backoff + jitter (`compute_backoff_seconds`), `heartbeat_at` leases, stale-task recovery (`recover_stale_jobs_and_queue`), and dead-letter status (`dead_letter`).
  - `redis`: `RedisListQueue` using atomic `LMOVE` queue → processing list, UUID task IDs, `LREM` ack, full metadata DLQ, and `retry_dead_letters()`.
- **Standalone Worker CLI**:
  ```bash
  cd backend && .venv/bin/python -m app.worker
  ```
- **Embedded Worker (Optional)**:
  - Disabled by default (`PSE_EMBEDDED_WORKER_ENABLED=false`) to separate API traffic from crawl execution.
  - Enabled explicitly in single-host `docker-compose.yml`; disabled in `docker-compose.postgres.yml` (which runs a dedicated `worker` service).
- **Safe Cancellation / Thread Drain**:
  - `worker.py` wraps blocking DB calls in `_run_thread_safe()` (`asyncio.shield` + await on cancel) so graceful shutdown never disposes a database connection while a worker thread is mid-query.
- **Job Control & Ops Endpoints**:
  - `POST /api/v1/crawl/jobs/{id}/pause`, `POST /api/v1/crawl/jobs/{id}/resume`, `POST /api/v1/crawl/jobs/{id}/stop`
  - `GET /api/v1/crawl/queue`, `POST /api/v1/crawl/queue/retry-dlq`, `GET /api/v1/crawl/workers`
  - `resume` deduplicates pending queue rows so pausing/resuming never schedules duplicate job entries.

## 3. PostgreSQL / pgvector & Redis Stack

- `docker-compose.postgres.yml` requires `${PSE_POSTGRES_PASSWORD:?...}` (no hardcoded weak default password), enables Redis AOF (`--appendonly yes --appendfsync everysec` with persistent volume), runs an explicit `migrate` init container (`alembic upgrade head && python -m app.database.init_postgres`), disables embedded workers on `backend`, and runs a standalone `worker` service.
- `backend/app/database/backends.py` provides `FullTextBackend` (`SQLiteFullTextBackend` and `PostgresFullTextBackend`) wired into `DocumentIndexer`, `IndexManager`, `SearchService`, `health`, and `index` routes.
- `RedisRateLimitStore` executes a single atomic Redis Lua sliding-window script using Redis server `TIME`, enforces socket timeouts (`2.0s`), hashes client keys before storage, and applies configurable outage fallback (`PSE_REDIS_RATE_LIMIT_FALLBACK=memory|deny`).

## 4. Content Sources, Local Documents, Verticals & Workspace

- **Unified Sources & Collections**: `collections`, `content_sources`, `saved_searches`, `bookmarks`, and `search_sessions` tables (migration `0005_v06_platform_upgrade`).
- **Safe Local Document Ingestion (`app/ingestion/doc_parsers.py`)**:
  - Formats: `.txt`, `.md`/`.markdown` (extracts headings and fenced code language), `.html`/`.htm` (scripts stripped), `.pdf` (`pypdf`, capped at 200 pages), `.docx` (`python-docx`, ZIP entry count ≤ 1,000, uncompressed bytes ≤ 25 MB, `..`/absolute entry rejection).
  - Endpoints: `POST /api/v1/ingest/upload` (10 MB cap) and `POST /api/v1/ingest/local-dir` (strictly confined inside allowlisted `PSE_LOCAL_INGEST_DIRS`).
- **Search Verticals**: `all`, `web`, `news`, `documents`, `bookmarks`, `docs`.

## 5. Extended Query Grammar & Multilingual Profiles

- **Extended Operators**: `NOT`, `-intitle:`, `-inurl:`, `title:`, `intext:`, `exact:`, `before:YYYY-MM-DD`, `after:YYYY-MM-DD`, `filetype:`, `author:`, `collection:`, `source:`, `type:`, `NEAR/n` (positional proximity), plus fixed parenthesized `(a OR b) AND c` scanning.
- **Multilingual Language Profiles (`app/indexing/language_profiles.py`, `stemmer.py`, `tokenizer.py`)**:
  - Stopwords & script-aware detection for `en`, `es`, `fr`, `de`, `pt`, `it`, `hi`, `bn`, `or`, `ja`, `ko`, `zh`.
  - Light stemmers for `es`, `fr`, `de`, `pt`, `it` and Porter for `en`. Indic (`hi`/`bn`/`or`) and CJK (`ja`/`ko`/`zh`) scripts are never English-stemmed; Indic vowel matras remain attached; CJK emits overlapping bigrams with character spans for highlighting.

## 6. Privacy-First Defaults, PWA v6 & Extension v0.6.0

- `PSE_STORE_SEARCH_HISTORY=false` and `PSE_OFFLINE_CACHE_ENABLED=false` by default (explicit opt-in in `SettingsModal`).
- `POST /api/v1/search` keeps private queries out of URLs and returns `Cache-Control: no-store, private`.
- `frontend/public/sw.js` (`v6`): respects `no-store`/`private`, skips requests carrying auth headers, ignores private/tenant/admin API prefixes, caps offline search cache at 50 entries / 24h TTL, and only runs `skipWaiting()` after explicit `SKIP_WAITING` reload message.
- `extension/` (`v0.6.0`): `optional_host_permissions` for remote self-hosted origins, subpath-safe URL normalization, **Test Connection** + **Clear Key**, plain-HTTP remote warning, `!strict` bang, `runtime.onStartup` menu registration, response status badge feedback, and strict DOM `textContent` enforcement.

## 7. Verified Backup & Staged Restore (SQLite)

- `POST /api/v1/index/backup`: online `sqlite3.backup()`, `0600` permissions, `PRAGMA integrity_check`, SHA-256 digest stored in `backup_records`, retention pruning (`PSE_MAX_BACKUP_KEEP`).
- `GET /api/v1/index/backups` & `POST /api/v1/index/backups/verify`: checksum and integrity verification.
- `POST /api/v1/index/restore`: requires exact `confirmation_token="RESTORE:<filename>"`, verifies integrity, and writes a staged `.staged` copy with `0600` permissions without ever overwriting the live database.

## 8. Verified v0.6.0 Benchmarks (Android Termux, Python 3.14.10, SQLite 3.54.1)

### IR Quality Lab (`benchmarks/quality_lab.py --check-regression`)
Corpus: `48` documents across web/news/docs/local-doc/multilingual scripts; `12` train queries; `16` held-out queries; indexing throughput `43.81 docs/sec`. Semantic pipeline uses deterministic hash n-grams (zero external model download).

| Pipeline (Held-Out, 16 queries) | MRR | MAP | P@3 | R@5 | NDCG@10 | p50 ms | p95 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `bm25_baseline` | 0.9688 | 0.9344 | 0.3958 | 1.0000 | 0.9733 | 5.617 | 7.251 |
| `bm25f` | 0.9688 | 0.9344 | 0.3958 | 1.0000 | 0.9733 | 5.517 | 6.663 |
| `bm25f_pagerank` | 0.9688 | 0.9344 | 0.3958 | 1.0000 | 0.9733 | 5.512 | 6.775 |
| `bm25f_anchor` | 0.9688 | 0.9396 | 0.4167 | 1.0000 | 0.9739 | 5.436 | 8.350 |
| `bm25f_proximity` | 0.9688 | 0.9396 | 0.4167 | 1.0000 | 0.9739 | 7.286 | 8.466 |
| `semantic_only` (hash n-gram) | 0.7500 | 0.6771 | 0.3125 | 0.6875 | 0.7355 | 5.040 | 11.390 |
| `hybrid_rrf` | 0.9688 | 0.9271 | 0.3958 | 1.0000 | 0.9700 | 10.867 | 13.578 |
| `hybrid_rrf_reranked` | 0.9062 | 0.8927 | 0.3958 | 1.0000 | 0.9092 | 12.395 | 15.472 |
| `hybrid_diverse` (`mpd=2`) | 0.9062 | 0.8802 | 0.3958 | 0.9688 | 0.9060 | 12.395 | 15.472 |
| `multilingual_profiles` | 0.9688 | 0.9396 | 0.4167 | 1.0000 | 0.9739 | 5.502 | 6.650 |

> **Honest Assessment**: The synthetic hash n-gram semantic provider provides weak lexical-shape similarity and cannot bridge cross-script/Indic/CJK tokens, which lowers `semantic_only` and `hybrid_rrf_reranked` relative to `bm25f_anchor` on held-out queries. Real semantic gains require configuring an actual local neural embedding model (`fastembed` / `onnx_local` multilingual model).

### Throughput Benchmark (`benchmarks/run_benchmarks.py`)
Dataset: `200` documents, `22,203` tokens (`avgdl=111.02`), `1,061` vocabulary terms, `60` queries.
- Parse: `54.0 docs/sec` · Index: `18.68 docs/sec` · Embed (`deterministic-ngram-128`): `33.14 docs/sec`
- Keyword latency: `p50=84.104 ms`, `p95=127.270 ms`, `p99=127.985 ms`
- Hybrid latency: `p50=142.471 ms`, `p95=177.713 ms`, `p99=179.574 ms`
- Footprint: SQLite DB `1,720,320 bytes` (`1.641 MB`), peak Python heap `4.833 MB`.

## 9. Known Limitations & Remaining Roadmap

- Live `pgvector/pgvector:pg16` + `redis:7-alpine` + Docker smoke checks execute in GitHub Actions CI (Docker is unavailable locally on Android Termux).
- Playwright browser E2E suite is not yet wired in CI (frontend tests run under Vitest + jsdom; backend E2E runs against a live local HTTP server).
- The `100,000+` document benchmark and `onnx_local` multilingual neural model weights are not bundled in the repository.
- PostgreSQL automated online backup/restore execution (`pg_dump`/`pg_restore`) is documented externally; the in-app backup API currently targets file-backed SQLite.
- `StarletteDeprecationWarning` (`httpx`/`httpx2`) appears upstream in `fastapi/testclient.py` (non-blocking).
- `backend/requirements.lock` pins direct dependencies (transitive lock with hashes requires `pip-compile`/`uv` on target deployment OS).
