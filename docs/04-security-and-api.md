# Security Model, Configuration & REST API Reference

## 1. Security Model (`app/security/`)

| Control | Implementation |
|---|---|
| **SSRF & DNS Rebinding** | `validate_url_target` rejects non-HTTP(S) schemes, credentials in URLs, internal `.local`/`.internal`/`localhost` hosts, private/loopback/link-local/CGNAT/multicast/reserved IPs (including IPv4-mapped IPv6), and pins TCP connections to the verified IP with explicit `Host` & TLS `sni_hostname` (`trust_env=False`, manual redirect loop re-validating every hop). |
| **Administrative Auth** | All crawl, settings mutation, document deletion, index maintenance, and embedding reindex endpoints require `X-Admin-Token` or `Authorization: Bearer <token>`, verified via `hmac.compare_digest`. Endpoints **fail closed (`503`)** when `PSE_ADMIN_API_KEY` is empty. |
| **SQL & FTS5 Injection** | Parameterized SQLAlchemy queries everywhere; FTS5 expressions pass through `escape_fts5_term`; `LIKE` prefix queries escape `\`, `%`, and `_` via `escape_like`. Domain/language/date inputs (including inline `site:`/`domain:`/`lang:`) undergo strict allowlist validation. |
| **XSS Prevention** | Crawled `<script>`/`<style>` blocks and inline title HTML tags are stripped during parsing. Snippets are transmitted as structured `{text, highlighted}` segments and rendered as plain React text nodes (no `dangerouslySetInnerHTML`), backed by a restrictive `Content-Security-Policy`. |
| **Abuse & Resource Caps** | `SecurityMiddleware` enforces `PSE_MAX_REQUEST_BODY_BYTES` (`413`), sliding-window per-client IP rate limiting (`429` + `Retry-After`), strict CORS allowlist, and redacted JSON logging. |

---

## 2. Configuration Reference (`.env.example`)

All settings use the `PSE_` environment prefix:

- `PSE_DATABASE_URL`: SQLite connection string (default `sqlite:///./data/private_search.db`) or PostgreSQL (`postgresql+psycopg://...`).
- `PSE_QUEUE_BACKEND` (`sql` | `redis`), `PSE_REDIS_URL`, `PSE_JS_RENDERER_URL` (optional isolated render sidecar).
- `PSE_ADMIN_API_KEY`: Secret token protecting administrative endpoints (empty by default = fail-closed).
- `PSE_ALLOWED_ORIGINS`: JSON list of permitted CORS origins.
- `PSE_CRAWLER_USER_AGENT`, `PSE_CRAWLER_DEFAULT_DELAY_SECONDS`, `PSE_CRAWLER_TIMEOUT_SECONDS`, `PSE_CRAWLER_MAX_CONCURRENCY`, `PSE_CRAWLER_MAX_REDIRECTS`, `PSE_CRAWLER_MAX_RESPONSE_BYTES`, `PSE_CRAWLER_RESPECT_ROBOTS`.
- `PSE_ENABLE_STEMMING`, `PSE_BM25_K1`, `PSE_BM25_B`, `PSE_RRF_K`, `PSE_KEYWORD_WEIGHT`, `PSE_SEMANTIC_WEIGHT`, `PSE_FRESHNESS_WEIGHT`, `PSE_PAGERANK_WEIGHT`, `PSE_ANCHOR_WEIGHT`, `PSE_RERANKER_MODE` (`none` | `proximity` | `onnx_cross_encoder`), `PSE_RERANKER_TOP_K`, `PSE_VECTOR_ANN_THRESHOLD`.
- `PSE_EMBEDDINGS_ENABLED`, `PSE_EMBEDDING_PROVIDER` (`none` | `fastembed` | `onnx_local` | `hash_test`), `PSE_EMBEDDING_MODEL_NAME`, `PSE_EMBEDDING_MODEL_VERSION`.
- `PSE_HISTORY_RETENTION_DAYS`, `PSE_STORE_SEARCH_HISTORY`.

---

## 3. REST API Reference (`/api/v1`)

Interactive OpenAPI schemas are served at `/docs` and `/openapi.json`.

### Public Read & Search Endpoints

| Method & Path | Purpose | Key Parameters / Notes |
|---|---|---|
| `GET /api/v1/health` | Health check | DB connectivity, indexed count, embedding status |
| `GET /api/v1/search` | Search documents | `q`, `mode` (`keyword`\|`semantic`\|`hybrid`), `page`, `page_size`, `domain`, `language`, `date_from`, `date_to`, `sort` (`relevance`\|`date`), `safe_search` (`off`\|`moderate`\|`strict`), `explain` (`true`\|`false`); returns `facets`, `did_you_mean`, and local `instant_answer` |
| `GET /api/v1/export` | Export results | `q`, `format` (`json`\|`csv`), `mode`, `limit` (`<=100`), `domain`, `language`, `date_from`, `date_to`, `sort`, `safe_search`; neutralizes spreadsheet formula cells (`=`, `+`, `-`, `@`, `\t`, `\r`, `\n`, leading whitespace) |
| `GET /opensearch.xml` | Browser search descriptor | Root-level `application/opensearchdescription+xml` pointing to `/?q={searchTerms}` |
| `GET /api/v1/suggest` | Autocomplete | `q`, `limit` — combines local history and indexed vocabulary prefixes |
| `GET /api/v1/documents/{id}` | Inspect document | Returns sanitized metadata, extracted headings, and body text |
| `GET /api/v1/stats` | Corpus statistics | Total docs, tokens, `avgdl`, vocabulary size, FTS5 row count, top domains |
| `GET /api/v1/settings` | Read runtime settings | Excludes secrets (`admin_api_key` is never exposed) |
| `GET /api/v1/history` | List search history | Automatically enforces `history_retention_days` |
| `DELETE /api/v1/history` | Clear history | Deletes locally persisted `search_history` rows |

### Protected Administrative Endpoints (`X-Admin-Token` or `Authorization: Bearer`)

| Method & Path | Purpose |
|---|---|
| `PUT /api/v1/settings` | Update default mode, page caps, BM25/RRF weights, safe search, retention policy, and dynamically reload embedding provider settings (after DB commit) |
| `POST /api/v1/crawl/jobs` | Validate seeds and domain allow/block lists for SSRF safety (sanitized error details) and start bounded background crawl task (or synchronous run when `max_pages <= 50`) |
| `GET /api/v1/crawl/jobs` | List crawl jobs newest-first |
| `GET /api/v1/crawl/jobs/{job_id}` | Inspect crawl job status, counters, and per-URL `attempts` |
| `POST /api/v1/crawl/jobs/{job_id}/stop` | Gracefully cancel a pending or running crawl job |
| `POST /api/v1/index/rebuild` | Rebuild custom inverted index and SQLite FTS5 from stored documents and invalidate vector cache |
| `GET /api/v1/index/stats` | Detailed index token & vocabulary metrics |
| `POST /api/v1/index/verify` | Audit DF, TTF, `total_tokens`, `avgdl`, orphan postings, and FTS5 parity |
| `POST /api/v1/ranking/pagerank` | Rebuild directed `page_links` graph and recompute damped PageRank scores |
| `POST /api/v1/index/backup` | Create consistent online SQLite `.backup()` snapshot in `<db_dir>/backups/` (returns filename, byte size, SHA-256; rejects `:memory:`) |
| `POST /api/v1/admin/keys` | Mint scoped RBAC API key (`read`/`crawl`/`index`/`admin`, plaintext returned once) |
| `GET /api/v1/admin/keys` | List API key metadata (prefix, scopes, status, timestamps — never hash or plaintext) |
| `DELETE /api/v1/admin/keys/{key_id}` | Revoke an existing scoped API key immediately |
| `GET /api/v1/admin/audit` | List immutable administrative mutation records (`sha256:` actor fingerprints, never raw credentials) |
| `GET /api/v1/metrics` | Non-PII operational metrics in Prometheus `text/plain; version=0.0.4` format (never exposes queries, URLs, or secrets) |
| `POST /api/v1/embeddings/reindex` | Generate or rebuild vector embeddings for active model version (`force=true` recomputes cached vectors) and invalidate vector cache |
| `DELETE /api/v1/documents/{id}` | Delete document, promote earliest duplicate if canonical, purge postings/FTS5/embeddings, and invalidate vector cache |
