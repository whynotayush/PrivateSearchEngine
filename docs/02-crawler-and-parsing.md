# Crawler Design & HTML Parsing Pipeline

## 1. Responsible Crawler Engine (`app/crawler/`)

The crawler is built to operate safely by default without overwhelming target websites or exposing internal networks.

### Pipeline Stages

1. **URL Normalization (`url_normalizer.py`)**:
   - Resolves relative hrefs against the base page URL.
   - Lowercases scheme (`http`/`https`) and host; applies IDNA punycode encoding for internationalized domains.
   - Strips default ports (`:80`, `:443`) and `#fragment` identifiers.
   - Normalizes dot-segments (`/a/b/../c`) and drops common tracking parameters (`utm_*`, `fbclid`, `gclid`, `mc_cid`, `mc_eid`), then sorts remaining query parameters deterministically.
2. **Domain & Network Policy (`policies.py`, `network_safety.py`)**:
   - Evaluates domain allowlists and blocklists (including subdomain matching).
   - Validates URL syntax and resolves DNS prior to connection, rejecting loopback, RFC1918 private, link-local (`169.254.0.0/16`), multicast, reserved, unspecified, CGNAT (`100.64.0.0/10`), benchmarking (`198.18.0.0/15`), and IPv4-mapped/6to4/Teredo IPv6 addresses.
   - Pins the checked IP (`pinned_connect_url` + `Host` header + TLS `sni_hostname`) to defend against DNS rebinding TOCTOU.
3. **Robots Compliance & Sitemap Discovery (`robots.py`, `sitemap.py`)**:
   - Fetches and caches `/robots.txt` per `(scheme, host, port)` (IPv6 bracketed, redirect-validated, 512 KiB capped) for 24 hours; transient `0`/`429`/`5xx` responses are not cached.
   - Matches specific bot group (`PrivateSearchEngineBot`) before `*`, evaluates longest matching `Allow`/`Disallow` prefix (with `*` wildcards and `$` end-anchors), and extracts `Crawl-delay` and `Sitemap` directives.
   - Parses `robots.txt`-declared XML sitemaps (`<urlset>` / `<sitemapindex>`) and proactively probes `{origin}/sitemap.xml` when `robots.txt` declares none (`max_depth >= 1`, gated by robots & delay) using `lxml` with `resolve_entities=False`, `no_network=True`, and `huge_tree=False` (XXE-safe).
   - Enforces page-level `X-Robots-Tag` HTTP headers and HTML `<meta name="robots">` / bot-scoped directives (`noindex`, `nofollow`, `none`), recording `status="skipped_noindex"` without indexing while optionally following links on `noindex, follow`.
   - Treats `401`/`403` on `robots.txt` strictly as disallow-all.
4. **Domain-Aware Crawl Frontier (`url_frontier.py`, `scheduler.py`)**:
   - Dispatches bounded concurrent workers (`asyncio.create_task` + `FIRST_COMPLETED`) enforcing `max_depth`, `max_pages`, `max_concurrency`, and `max_per_domain_concurrency`.
   - Sends conditional `If-None-Match` (`ETag`) and `If-Modified-Since` (`Last-Modified`) headers on re-crawls, recording HTTP `304` responses as `status="not_modified"` and reusing persisted `outgoing_links_json` without re-indexing.
   - Tracks per-domain eligibility timestamps (`max(default_delay_seconds, robots.crawl_delay)`) so domains are never hammered concurrently or faster than permitted.
   - Persists progress incrementally, updates existing `CrawlAttempt` rows cleanly on ingestion errors, wraps job execution so failures transition to `"failed"`, and checks `CrawlJob.stop_requested` for prompt cancellation.
5. **Streaming HTTP Fetcher (`fetcher.py`)**:
   - Uses `httpx.AsyncClient(trust_env=False, follow_redirects=False)` with strict request timeouts, `Connection: close` on pinned HTTPS connections, IP-literal SNI guards, and charset detection (`Content-Type` header -> `<meta charset>` -> UTF-8).
   - Validates every `3xx` redirect hop manually through `validate_url_target` before following up to `max_redirects`.
   - Streams response chunks, rejects non-HTML MIME on `2xx` before reading bodies, and aborts immediately if `Content-Length` or received bytes exceed `max_response_bytes`.
   - Restricts indexing strictly to `text/html` and `application/xhtml+xml`.
   - Respects HTTP `429` and `503` (`Retry-After` numeric seconds and RFC 7231 HTTP-dates, clamped `[0.5, 30.0]`) with bounded backoff, and immediately refuses `401`/`403` access-restricted resources.

---

## 2. HTML Parsing & Deduplication Pipeline (`app/parser/`)

1. **Resilient Parsing (`html_parser.py`)**:
   - Primary parser: `BeautifulSoup(html, "lxml")` for speed and structural fidelity.
   - Fallback parser: `BeautifulSoup(html, "html.parser")` when `lxml` is unavailable or fails.
2. **Boilerplate Removal (`content_extractor.py`)**:
   - Strips `<script>`, `<style>`, `<noscript>`, `<template>`, `<svg>`, `<iframe>`, `<nav>`, `<footer>`, `<aside>`, `<form>`, hidden elements (`aria-hidden="true"`, `[hidden]`), and targeted ad/cookie/sidebar/breadcrumb/menu boilerplate.
   - Resolves `<base href>`, supports multiple `<article>` blocks via their shared container, falls back to `<main>`, `[role="main"]`, or highest text-density container, preserves `<pre>` newlines and table cell text, skips standalone nav-only anchor blocks, and extracts normalized outgoing HTTP(S) links.
3. **Metadata Extraction (`metadata_extractor.py`)**:
   - Extracts `title` (`<title>`, `og:title`, `twitter:title`, `<h1>`), `meta_description`, normalized `canonical_url` (resolved against `<base href>`), `language` (BCP-47 normalized), `author`, and UTC-normalized `published_at` (with RFC 2822 fallback) across meta tags, `<time datetime>`, and recursive `application/ld+json` `@graph` nodes.
4. **Text Cleaning (`text_cleaner.py`)**:
   - Applies Unicode `NFKC` normalization, strips control chars, sanitizes embedded `<script>`/`<style>` and explicit HTML tag fragments in inline metadata strings (preserving math inequalities like `x<y and z>0`), and preserves clean paragraph breaks.
5. **Exact & Near-Duplicate Detection (`deduplication.py`)**:
   - **Exact**: SHA-256 over whitespace-normalized lowercase `title + main_text`.
   - **Near-Duplicate**: 64-bit **SimHash** computed over Unicode word (`[^\W_]+`) 2-gram shingles hashed via 64-bit BLAKE2b; documents within Hamming distance $\le 5$ of an existing canonical document are linked via `is_duplicate_of_id` and excluded from inverted index bloat.
