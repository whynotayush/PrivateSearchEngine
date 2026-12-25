# Security Policy

## Security Model Overview

Private Search Engine is designed as a local-first, privacy-respecting search platform with defense-in-depth protections across crawling, indexing, API access, and rendering:

1. **SSRF & DNS-Rebinding Mitigation**:
   - Only `http://` and `https://` URLs without embedded credentials are permitted.
   - Hostnames are resolved and validated before every request and across every manual HTTP redirect hop (`follow_redirects=False`).
   - Loopback, private RFC1918, link-local, multicast, unspecified, CGNAT, and IPv4-mapped IPv6 addresses are rejected unless explicitly enabled solely in isolated automated tests (`PSE_CRAWLER_ALLOW_LOOPBACK_IN_TESTS=true`).
   - `httpx` proxy auto-discovery is disabled (`trust_env=False`).
2. **Responsible Crawling**:
   - Honors `robots.txt` (`Allow`, `Disallow`, `Crawl-delay`), honest `User-Agent`, strict timeouts, streaming byte limits, and HTTP `429`/`503` backoff.
   - Never bypasses CAPTCHAs, paywalls, or login gates.
3. **Administrative Access Control**:
   - Crawl job management, settings mutations, document deletion, index rebuilds, and integrity checks require `X-Admin-Token` or `Authorization: Bearer <token>` matched against `PSE_ADMIN_API_KEY` using `hmac.compare_digest`.
   - Administrative endpoints fail closed when `PSE_ADMIN_API_KEY` is empty.
4. **Injection & XSS Prevention**:
   - All SQLite queries are parameterized via SQLAlchemy; FTS5 query clauses are strictly escaped/quoted.
   - Snippets are emitted as structured `{text, highlighted}` tokens rather than HTML strings and rendered safely in React without `dangerouslySetInnerHTML`.
5. **Rate Limiting, Body Limits & Headers**:
   - Per-client sliding-window rate limits, maximum request payload size enforcement (`413`), strict CORS allowlist, and security response headers (`CSP`, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`).

## Reporting Vulnerabilities

If you discover a security issue in this repository:
1. Do not disclose exploit details publicly before a fix is available.
2. Document reproduction steps, affected component, and impact in a private security report to the repository maintainers.
3. Include only sanitized proof-of-concept payloads without sensitive data or credentials.
