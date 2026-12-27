# v0.7.0 Comprehensive Audit & Master Implementation Plan

> **Baseline:** `v0.6.0` (commit `5b7813e`, CI run `51895546874` 5/5 green, Alembic head `0005_v06_platform_upgrade`)
> **Target:** `v0.7.0` — Security hardening, real PostgreSQL/Redis parity, autonomous scheduling, rich local search verticals, structured entities, clustering, multilingual neural/PRF retrieval, signed federation, OpenTelemetry/Grafana/Helm, modular frontend, MV3 extension `v0.7.0`, hash-pinned supply chain, and Playwright E2E CI.

## 1. Consolidated `v0.6.0` Audit Findings

Three independent read-only audits (`backend core/IR`, `DB/security/ops`, `frontend/extension`) inspected the actual source code and identified concrete issues that must be resolved before/during `v0.7.0`:

### Critical & High Security / Isolation Bugs
1. **Rate-limit IP spoofing (`rate_limiting.py`)**: Trusts leftmost `X-Forwarded-For` entry while Nginx appends via `$proxy_add_x_forwarded_for`. Fix: walk proxy hops from the right (`trusted_proxy_hops`), classify `/api/v1/sources`, `/api/v1/ingest`, `/api/v1/federation`, `/api/v1/admin/federation`, exact `/api/v1/health` exemption, honor `settings.max_upload_bytes`, avoid evicting arbitrary active buckets.
2. **Cross-tenant leaks in `multi_user` mode**:
   - `keyword_retriever.py`: `collection:`/`source:` operator lookup loads all tenants' names.
   - `search.py`/`keyword_retriever.py`: `collection_id`/`source_id` filters do not enforce `ensure_collection_access`.
   - `document_indexer.py`/`repositories.py`: exact SHA-256 and SimHash dedup ignore `owner_id`, hiding Tenant B's uploads when identical to Tenant A's.
   - `crawl.py`/`workspace.py`: `collection_id` and `source_id` lack ownership verification on crawl jobs, uploads, local-dir ingests, and bookmarks; `list_collections` counts cross-tenant docs.
3. **Unauthenticated read endpoints**: `GET /api/v1/stats` and `GET /api/v1/settings` lack `ReadAuthDep`.
4. **Restore & Auth hardening**: `stage_database_restore` never compares `actual_sha` against `BackupRecord.sha256` and silently strips path traversal via `.name`; `rotate_api_key` lacks row locking (`FOR UPDATE`) and expired-key rejection; `auth.py` hits DB on bootstrap admin match and skips `last_used_at` throttling on the `expires_at` branch; `GET /opensearch.xml` reflects untrusted `request.base_url`.
5. **Private Mode & PWA leaks**: `SearchBar` sends `GET /api/v1/suggest?q=` without `private=true`; export links use GET query strings in Private Mode; `sw.js` does not exclude `vertical=bookmarks` or `federated=true`; `sw.js` cache writes aren't awaited in `event.waitUntil`; `WorkspaceModal` omits `isSafeHttpUrl` on bookmarks; `nginx.conf` `/sw.js` & `/assets/` drop server-level security headers.
6. **Upload/Local-dir DoS & ZIP bomb hardening**: `ingest_local_directory` calls `read_bytes()` before checking `st_size`; `_validate_docx_zip_safety` trusts declared central-directory `file_size`; PDF extraction lacks text-size cap.

### Critical Functional, DB, Worker & IR Bugs
1. **PostgreSQL parity gaps**: `PostgresFullTextBackend.delete_document` calls `session.rollback()` mid-transaction instead of a savepoint; `PostgresFtsRetriever` and `PgVectorStore.search_similar` are never wired into runtime search; `indexed_doc_ids` queries `documents` tautologically; `BackupRecord.size_bytes` is 32-bit `Integer` (overflows >2.14 GiB); `container.py` unconditionally runs `Base.metadata.create_all()` on startup.
2. **RSS/Atom/Sitemap `ContentSource` sync broken**: `sync_source` queues an HTML crawl job (`fetch_html`), failing with `unsupported_content_type`; `CrawlJob` lacks `source_id`/`owner_id`, so source status/errors/doc counts never update on completion.
3. **Worker & Redis queue bugs**: `worker.py` holds a DB session open across `await _run_thread_safe(...)`; `RedisListQueue.requeue_processing()` is never called, `attempts` is not persisted in Redis, `retry_dead_letters` doesn't reset `attempts`, Redis client connections leak per call, and long jobs lack periodic heartbeat refresh.
4. **Multilingual & Tokenizer bugs**: `normalize_term` & `tokenize_with_spans` strip Indic vowel matras and skip CJK segmentation; overlapping CJK `TokenSpan`s duplicate characters in `build_highlighted_segments`; `ja` vs `zh` misclassifies kanji-heavy Japanese; `WordPieceTokenizer` strips Indic `Mn` marks and doesn't split CJK; `deduplication.py` SimHash treats spaceless CJK as 1 word.
5. **Query parser / retriever / parser / reranker bugs**: `intext:` ignores body-only constraint; `-title:` splits quotes; `NOT` leaks across `(` and mangles `author:`/`lang:`; `NEAR/n` ignores `+required`; invalid calendar dates raise `ValueError`; multi-`filetype:` drops OR semantics; `exact:` stripped from semantic query; `collection:`/`source:` dropped in semantic/hybrid mode; Markdown `# comment` in fenced code pollutes headings/title; `clean_text` destroys code indentation; `OnnxCrossEncoderReranker` mixes `[0,1]` sigmoid with BM25 tail and reads logit 0 on 2-logit binary classifiers; `VectorStore` IVF fails small filtered sets.
6. **Frontend bugs & monoliths**: `App.tsx` (1,457 LOC), `AdminDrawer.tsx` (913 LOC), `WorkspaceModal.tsx` (699 LOC); `AdminDrawer` `Promise.all` hides jobs on `crawl`-scoped keys and polls 36 req/min vs 30/min limit; `queueSnap.items` never rendered; `DocumentModal` keeps stale `confirmingDelete`; `useFocusTrap` uses `offsetParent !== null`; `extension/options.js` Test Connection omits optional host permission check.

## 2. `v0.7.0` Architecture & Implementation Sequence

| Track | Key Modules | Verification Gate |
| --- | --- | --- |
| **1. Security, Tenant & DB/Worker Fixes** | `rate_limiting.py`, `auth.py`, `auth_keys.py`, `health.py`, `settings_routes.py`, `main.py`, `backends.py`, `postgres_fts_retriever.py`, `repositories.py`, `models.py`, `0006_v07_platform_max.py`, `queue_backend.py`, `worker.py`, `container.py` | Unit + Security + PG/Redis live CI tests |
| **2. Crawler, Scheduler & Parsing** | `fetcher.py`, `feed_parser.py`, `sitemap.py`, `scheduler.py`, `source_scheduler.py`, `doc_parsers.py`, `text_cleaner.py`, `content_extractor.py`, `metadata_extractor.py` | RSS/Atom/sitemap sync, conditional 304, MD/PDF/DOCX/code/image/JSON-LD tests |
| **3. Multilingual, IR, Entities, Clustering & PRF** | `tokenizer.py`, `snippets.py`, `language_profiles.py`, `deduplication.py`, `query_parser.py`, `keyword_retriever.py`, `hybrid_retriever.py`, `semantic_retriever.py`, `knowledge_cards.py`, `clustering.py`, `prf.py`, `model_registry.py`, `onnx_provider.py`, `reranker.py`, `vector_store.py`, `quality_lab.py` | IR Quality Lab (`70+` docs, multilingual + verticals + clustering + PRF + BEIR JSONL loader) |
| **4. Ops: Backups, Telemetry & Federation** | `services/backups.py`, `services/telemetry.py`, `services/metrics.py`, `federation/*`, `api/routes/federation.py`, `deploy/observability/*`, `deploy/helm/private-search-engine/*` | Backup/restore SHA-256 + mock PG dumper, OTel zero-PII spans, HMAC/Ed25519 SSRF/circuit-breaker tests, Helm structural check |
| **5. Frontend Refactor, Privacy UI & Verticals** | `hooks/*`, `ModalShell.tsx`, `AdminTokenField.tsx`, `components/admin/*`, `components/workspace/*`, `KnowledgeCard.tsx`, `ImageResultGrid.tsx`, `CodeResultCard.tsx`, `ClusterGroup.tsx`, `QueryRefinementBar.tsx`, `sw.js` v7, `nginx.conf` | ESLint, Prettier, `tsc -b`, Vitest, Vite build |
| **6. Extension `v0.7.0`, Tauri Scaffold & E2E/Supply Chain** | `extension/*` (`shared.js`, CSP, commands, popup verticals/private/federation, options fix), `src-tauri/*`, `frontend/e2e/app.spec.ts`, hash-pinned `requirements*.lock`, `generate_sbom.py`, `backend/Dockerfile`, `frontend/Dockerfile`, `.github/workflows/ci.yml` | Extension/Tauri/Helm validators, Playwright `e2e-browser` CI, `pip-audit`, `pnpm audit`, `gitleaks`, `docker`, `postgres-redis-integration` |

## 3. Non-Negotiable Constraints
- Keep `LICENSE-MIT`, `LICENSE-APACHE`, copyright notices, repo visibility, and `v0.5.0`/`v0.6.0` releases untouched.
- Strict clean-room original code; zero external search APIs; zero plaintext secrets in DB/code/logs; zero auto-hotlinked external images (`allow_external_image_previews=False` default); federation & OTel disabled by default.
- Never fake metrics, benchmarks, neural weights, or passing checks.
