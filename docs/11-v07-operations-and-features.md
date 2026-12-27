# Private Search Engine v0.7.0 — Operations, Architecture & Client Apps

This document describes the production capabilities, security defaults, observability manifests, deployment overlays, and multi-platform clients introduced in **v0.7.0**.

## 1. Summary of v0.7.0 Additions

- **Structured Extraction & New Verticals (`app/parser/structured_extractor.py`)**: Extracts JSON-LD entities, OpenGraph metadata, safe image metadata, and fenced/HTML code blocks (`programming_lang`, extracted symbols) powering the `code` and `images` verticals plus privacy-first `KnowledgeCard`, `CodeResultCard`, and click-to-load `ImageResultGrid`.
- **Privacy-First Image Proxy (`/api/v1/images/proxy`)**: Disabled by default (`PSE_ALLOW_EXTERNAL_IMAGE_PREVIEWS=false`, `PSE_ALLOW_IMAGE_PROXY=false`). When explicitly enabled, validates every destination and redirect against SSRF/DNS-rebinding rules, blocks SVG/active formats, enforces byte caps, and serves raster bytes with strict sandbox CSP headers and `X-Content-Type-Options: nosniff`.
- **Pseudo-Relevance Feedback, Clustering & Unicode Spellcheck (`app/retrieval/prf.py`, `clustering.py`, `spellcheck.py`)**: Adds optional PRF query expansion chips, domain/title result clustering with purity and pair-F1 evaluation in `benchmarks/quality_lab.py`, non-overlapping highlight segment merging, and Indic/CJK-aware spellcheck.
- **Persistent Source Sync Scheduler (`app/services/source_scheduler.py`)**: Worker-embedded lease-locked scheduler synchronizing recurring RSS/Atom/sitemap/local-dir sources with visibility inside `AdminDrawer`.
- **Opt-In Privacy-Preserving Federation (`app/federation/`, `app/api/routes/federation.py`)**: Disabled by default (`PSE_FEDERATION_ENABLED=false`). Supports HMAC-SHA256 and optional Ed25519 signed peer queries with ±60s timestamp replay rejection, nonce deduplication, SSRF checks, per-peer rate limits, circuit breakers, and explicit user-controlled `federated=true` query toggle.
- **OpenTelemetry & Non-PII Metrics (`app/services/telemetry.py`, `app/services/metrics.py`)**: Optional OTel tracing (`PSE_OTEL_ENABLED=false`) that strictly scrubs raw queries, tokens, and URLs from spans. Prometheus metrics (`/api/v1/metrics`, auth-protected) export aggregate counters and histograms only.
- **Verified Backups & Optional S3 Target (`app/services/backups.py`)**: SQLite online `.backup()` and PostgreSQL `pg_dump` snapshots with SHA-256 verification, retention pruning, confirmation-gated staged restore (`RESTORE:<filename>`), and optional S3-compatible upload (`[s3]` extra).
- **Android APK & Tauri v2 Desktop Clients (`android/`, `src-tauri/`)**: Clean-room, zero-tracker clients wrapping the compiled React UI with strict CSP, offline app shell, and self-hosted server URL configuration.

## 2. Quality Lab Measured Results (v0.7.0)

Run: `cd backend && .venv/bin/python ../benchmarks/quality_lab.py --check-regression`

- Corpus: `48` documents, `12` train queries, `18` held-out queries (including `ko` and `zh` multilingual queries).
- Indexing throughput: `54.02 docs/s`
- Held-out `bm25f`: `MRR = 0.9722`, `NDCG@10 = 0.9763`
- Held-out `bm25f_anchor` & `multilingual_profiles`: `NDCG@10 = 0.9768`
- Held-out `hybrid_rrf`: `MAP = 0.9491`, `NDCG@10 = 0.9756`
- Held-out `hybrid_prf_expanded`: `MRR = 0.9722`
- Clustering evaluation: `purity = 1.0`, `pair_f1 = 0.0`, `collapsed_count = 0.0`

## 3. PostgreSQL + pgvector + Authenticated Redis Compose Stack

```bash
export PSE_POSTGRES_PASSWORD="$(python3 -c 'import secrets; print(secrets.token_urlsafe(24))')"
export PSE_REDIS_PASSWORD="$(python3 -c 'import secrets; print(secrets.token_urlsafe(24))')"
export PSE_ADMIN_API_KEY="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
docker compose -f docker-compose.yml -f docker-compose.postgres.yml up --build
```

Key operational guarantees:
- Redis runs with `--appendonly yes --appendfsync everysec --requirepass`.
- Schema migrations run once via the `migrate` job (`alembic upgrade head && python -m app.database.init_postgres`); API and worker replicas run with `PSE_AUTO_CREATE_SCHEMA=false`.
- `worker` writes `PSE_WORKER_HEARTBEAT_FILE=/tmp/worker.heartbeat` for container/Kubernetes liveness probes.

## 4. Kubernetes Helm Deployment & Observability

Chart path: `deploy/helm/private-search-engine/`

1. Create Secret `pse-runtime-secrets` containing `PSE_DATABASE_URL`, `PSE_REDIS_URL`, and `PSE_ADMIN_API_KEY`.
2. Deploy:
   ```bash
   helm upgrade --install pse deploy/helm/private-search-engine \
     --namespace search --create-namespace
   ```
3. All pods run non-root (`10001:10001`), `readOnlyRootFilesystem: true`, `allowPrivilegeEscalation: false`, `capabilities.drop: ["ALL"]`, `seccompProfile: RuntimeDefault`, with `/api/v1/health?strict=1` readiness probes and pre-install/pre-upgrade migration hooks.
4. Import `deploy/observability/grafana-dashboard.json`, apply `deploy/observability/prometheus-alerts.yml`, and configure `deploy/observability/servicemonitor.yaml` with a scoped Bearer token Secret (`pse-metrics-token`).

## 5. Android APK & Tauri v2 Desktop Setup

- **Android (`android/`)**: Minimal zero-dependency Kotlin `Activity` + `WebView` bundling `frontend/dist` offline at `https://appassets.androidplatform.net/` with only `android.permission.INTERNET`, `allowBackup="false"`, and strict `network_security_config.xml` (cleartext HTTP blocked except `localhost`, `127.0.0.1`, and `10.0.2.2`).
  - Tap **Server** in the top bar to point at your self-hosted instance (HTTPS recommended).
  - Leave **Open server directly** enabled for zero-CORS same-origin mode, or disable it to use the bundled offline shell against a CORS-enabled backend (add `https://appassets.androidplatform.net` to `PSE_ALLOWED_ORIGINS`).
  - Tap **Clear Data** to wipe WebView cache and local storage immediately.
- **Desktop (`src-tauri/`)**: Minimal Tauri v2 scaffold with least-privilege `core:default` capabilities and strict CSP, validated by `node scripts/validate_tauri_config.mjs`.

## 6. Privacy Defaults Matrix

| Setting | Default | Purpose |
| --- | --- | --- |
| `PSE_STORE_SEARCH_HISTORY` | `false` | Server-side search history disabled by default |
| `PSE_OFFLINE_CACHE_ENABLED` | `false` | Service worker search-result caching disabled by default |
| `PSE_ALLOW_EXTERNAL_IMAGE_PREVIEWS` | `false` | Click-to-load image previews prevent IP leaks |
| `PSE_ALLOW_IMAGE_PROXY` | `false` | Server raster image proxy opt-in only |
| `PSE_FEDERATION_ENABLED` | `false` | Zero outbound peer calls unless explicitly configured |
| `PSE_OTEL_ENABLED` | `false` | Telemetry opt-in only; zero raw queries or secrets in spans |
