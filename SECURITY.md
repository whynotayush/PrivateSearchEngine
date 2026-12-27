# Security Policy

## Security Model Overview (v1.1.0)

Maintained by **Ayush Anshuman Rout** ([@whynotayush](https://github.com/whynotayush)).

Private Search Engine is designed as a local-first, privacy-respecting search platform with defense-in-depth protections across crawling, ingestion, API access, distributed infrastructure, and browser rendering:

1. **SSRF, NAT64 & DNS-Rebinding Mitigation**:
   - Only `http://` and `https://` URLs without embedded credentials are permitted.
   - Hostnames are resolved and validated before every request and across every manual HTTP redirect hop (`follow_redirects=False`).
   - Loopback, private RFC1918, link-local, multicast, unspecified, CGNAT, 6to4, Teredo, benchmark, IPv4-mapped IPv6, and NAT64 (`64:ff9b::/96`, `64:ff9b:1::/48`) destinations are rejected unless loopback is explicitly enabled solely in isolated automated tests (`PSE_CRAWLER_ALLOW_LOOPBACK_IN_TESTS=true`, rejected when `PSE_ENV=production`).
   - `httpx` proxy auto-discovery is disabled (`trust_env=False`).
2. **Responsible Crawling**:
   - Honors `robots.txt` (`Allow`, `Disallow`, `Crawl-delay`, `Sitemap`), page-level `X-Robots-Tag` and `<meta name="robots">` (`noindex`/`nofollow`/`none`, re-checked after optional JS rendering), honest `User-Agent`, strict timeouts, streaming byte caps, and HTTP `429`/`503` backoff.
   - Transient `robots.txt` errors (`0`/`429`/`5xx`) fail closed without poisoning the 24-hour DB cache.
   - Never bypasses CAPTCHAs, paywalls, or login gates.
3. **Authentication, Scoped RBAC & Tenant Isolation**:
   - Deployment modes: `local` (default single-user localhost), `protected` (enforces `read` scope on read endpoints), and `multi_user` (enforces `owner_id` tenant isolation across private documents, history, bookmarks, saved searches, sessions, collections, and query cache keys).
   - API keys are stored solely as SHA-256 hashes, verified in constant time (`hmac.compare_digest`), support `expires_at`, atomic rotation (`POST /api/v1/admin/keys/{id}/rotate`), and instant revocation.
   - Failed auth attempts and mutating admin operations are recorded in `admin_audit_logs` with one-way `sha256:` actor fingerprints (never raw tokens or raw queries).
4. **Safe Local Document Ingestion**:
   - Uploaded and allowlisted local-directory documents (`.pdf`, `.docx`, `.md`, `.txt`, `.html`) enforce strict byte caps (`PSE_MAX_UPLOAD_BYTES`), PDF page caps (`200`), DOCX ZIP-bomb entry/uncompressed limits and `..`/absolute path rejection, and `safe_resolve_within_roots()` against `PSE_LOCAL_INGEST_DIRS`.
   - Uploaded content is never executed; scripts and active HTML are stripped.
5. **Privacy-First Defaults, PWA & Browser Extension**:
   - Server search history (`PSE_STORE_SEARCH_HISTORY=false`) and PWA offline search caching (`PSE_OFFLINE_CACHE_ENABLED=false`) are **opt-in** by default.
   - `POST /api/v1/search` keeps sensitive queries out of URLs and returns `Cache-Control: no-store, private`.
   - Service worker `sw.js` (`v8`) persists the opt-in offline caching toggle in IndexedDB (`pse-sw-prefs`), respects `Cache-Control: no-store`/`private`, skips requests carrying auth headers, bounds cached search entries (50 max, 24h TTL), and waits for explicit user reload confirmation.
   - `SearchBar` suppresses `GET /api/v1/suggest` requests in Private Mode, and `POST /api/v1/search` skips federation merges when `private_mode=true`.
   - WebExtension MV3 (`v1.0.0`) requests `optional_host_permissions` for remote origins, warns on plain HTTP, uses strict DOM `textContent` (enforced by `scripts/validate_extension.mjs`), and never requests an admin key for search/queue operations.
6. **Injection, Rate Limiting & Headers**:
   - Parameterized SQLAlchemy queries, escaped FTS5/LIKE clauses, CSV formula neutralization (incl. NBSP/tab/CR/LF prefixes), and structured `{text, highlighted}` snippet rendering.
   - Atomic Redis Lua sliding-window rate limiter using Redis server `TIME`, explicit outage fallback (`memory`/`deny`), security headers applied even on early `400`/`413`/`429`/`500` responses, and log redaction for Bearer tokens and query parameters.
7. **Verified Backups & Staged Restore**:
   - SQLite online `.backup()` and PostgreSQL `pg_dump` backups set `0600` permissions, run integrity verification, reject tampered SHA-256 checksums, prune old backups beyond `PSE_MAX_BACKUP_KEEP`, and stage restores cleanly (`confirmation_token="RESTORE:<filename>"`) without overwriting the live DB.
8. **Image Proxy, Federation, Telemetry & Mobile/Desktop Hardening (v1.0.0)**:
   - External image previews (`PSE_ALLOW_EXTERNAL_IMAGE_PREVIEWS=false`) and image proxy (`PSE_ALLOW_IMAGE_PROXY=false`) are disabled by default; proxy enforces SSRF checks, rejects SVG/active formats, URL-encodes targets, and sends sandbox CSP + `nosniff`.
   - Federation (`PSE_FEDERATION_ENABLED=false`) signs requests with HMAC-SHA256 or Ed25519, enforces per-peer rate limiting (`429 Retry-After`) before crypto verification, rejects timestamp skew > ±60s and replayed nonces, applies circuit breakers, and validates peer URLs for SSRF.
   - OpenTelemetry (`PSE_OTEL_ENABLED=false`) scrubs raw queries, tokens, and URLs before span export.
   - Android APK (`1.0.0`) runs a dual-mode on-device SQLite FTS5 engine behind a loopback-only `127.0.0.1:0` server enforcing strict `Host`/`Origin` checks (plus optional remote server mode), requests only `INTERNET`, sets `allowBackup="false"`, blocks cleartext HTTP except `localhost`/`127.0.0.1`/`10.0.2.2`, disables file/content/mixed-content access, denies WebView permission prompts, and blocks unsafe URL schemes.
   - Tauri v2 desktop app (`1.0.0`) bundles a PyInstaller sidecar bound strictly to `127.0.0.1` with a loopback `Host`/`Origin` middleware, `0600` per-user admin key injected only into the native WebView window, strict CSP, and least-privilege `core:default` capability.

## Reporting Vulnerabilities

If you discover a security issue in this repository:
1. Do not disclose exploit details publicly before a fix is available.
2. Document reproduction steps, affected component, and impact in a private security report to the repository maintainers.
3. Include only sanitized proof-of-concept payloads without sensitive data or credentials.
