# Testing Guide, Benchmark Methodology, Troubleshooting & Roadmap

## 1. Testing Strategy (`backend/tests/`, `frontend/src/`)

| Layer | Location | Scope |
|---|---|---|
| **Backend Unit** | `tests/unit/` | URL normalization, `robots.txt` RFC 9309 specificity, `X-Robots-Tag`/`<meta name="robots">` (`noindex`/`nofollow`/`none`), conditional `304` re-crawl, proactive `/sitemap.xml` probing, XXE-safe XML sitemap & RSS/Atom feed parsing, SPA shell JS-render sidecar integration, crawl frontier politeness, atomic `PersistentSQLQueue` (`requeue_stale`) & reliable `RedisListQueue` (`LMOVE`/`LREM`/DLQ), `RedisRateLimitStore`, HTML boilerplate stripping, malformed HTML recovery, SimHash deduplication, multi-language stemmers (`en`/`es`/`fr`/`de`) & CJK bigrams, inverted index invariants, exact BM25/BM25F math, damped PageRank convergence, anchor-text scoring, `ProximityReranker`, NumPy `IVFFlatIndex`, Damerau-Levenshtein spellcheck, safe AST Instant Answers, local `!bangs`, field operators (`intitle:`, `inurl:`, `-site:`), domain diversity (`max_per_domain`), scoped RBAC API keys, audit logs, Prometheus metrics, online SQLite backup, `WordPieceTokenizer` & `onnx_local`, and regression suites (`test_hardening_regressions.py`, `test_final_audit_regressions.py`, `test_v02_features.py`–`test_v05_features.py`) |
| **Backend Integration** | `tests/integration/` | Full pipeline (`MockTransport` -> Crawl -> Parse -> DB -> Inverted Index + FTS5 -> Search -> REST API), history retention & deletion, settings updates, index rebuild & verify, job cancellation, plus live `pgvector/pgvector:pg16` + `redis:7-alpine` CI job (`test_postgres_redis_live.py`) |
| **Security** | `tests/security/` | Private/loopback/link-local/CGNAT/IPv4-mapped SSRF blocking, DNS rebinding detection, redirect-to-private-IP blocking, oversized response cutoff, unsupported MIME rejection, fail-closed admin auth (`503`/`401`/`403`), SQL/FTS5 injection, XSS payload sanitization, `413` body size limit, `429` sliding-window rate limiting |
| **Performance** | `tests/performance/` | Automated synthetic corpus regression test verifying latency percentiles and index footprint |
| **End-to-End** | `tests/e2e/` | Real local `ThreadingHTTPServer` crawled over TCP by `SafeHttpFetcher`, indexed into SQLite WAL + FTS5, and queried end-to-end via FastAPI `TestClient` |
| **Frontend Unit** | `frontend/src/App.test.tsx` | Safe React segment highlighting (XSS resilience), search workflow, `InstantAnswerCard`, toggleable facet chips (`aria-pressed`), ranking explanation expansion with normalized signal bars, clickable operator chips, `Max per domain` cap + collapsed count notice, filter bar, settings modal privacy & `Clear Offline Cache` controls, `CorpusModal` Insights, `AdminDrawer` (`forceReindex`, `Compute PageRank`, `Backup Database`, `Admin Audit Log`, `API Keys`), `DocumentModal` inspector, pagination URL sync, StrictMode deep-links, `j`/`k`/`Enter` navigation, `combobox` role, and offline health banner |

---

## 2. Benchmark Methodology (`benchmarks/run_benchmarks.py`)

`benchmarks/run_benchmarks.py` creates an isolated temporary SQLite WAL database, generates 200 distinct synthetic HTML documents across 6 IR/systems topics (~111 indexed tokens/document), and measures:
- **Parse Throughput**: `parse_html_document` across all HTML payloads (`docs/sec`).
- **Indexing Throughput**: `DocumentIndexer.index_parsed_page` writing relational metadata, `vocabulary_terms`, positional `postings`, and `documents_fts` (`docs/sec`).
- **Embedding Throughput**: `EmbeddingGenerator.reindex_all` with `deterministic-ngram-128` (`docs/sec`).
- **Retrieval Latency**: `p50`, `p95`, and `p99` across 60 mixed keyword and hybrid (RRF) queries including phrase and exclusion operators.
- **Resource Footprint**: Total on-disk SQLite + WAL byte footprint and Python peak heap tracked via `tracemalloc`.

*(Measured results from the latest throughput run and `benchmarks/ir_eval.py` MRR/P@3/R@3/NDCG@5 evaluation are recorded in the root [README.md](../README.md).)*

---

## 3. Troubleshooting

- **Admin endpoints return `503 Service Unavailable`**:
  `PSE_ADMIN_API_KEY` is unset or empty. Set a strong token in `.env` (never commit `.env`) and restart the backend.
- **Semantic or Hybrid mode shows `(fallback)` or routes to `keyword`**:
  `PSE_EMBEDDINGS_ENABLED` is `false` or the optional embedding backend (`fastembed`) is not installed/downloaded. Keyword BM25 search continues working normally without an embedding model.
- **SQLAlchemy `Union.__getitem__` error on Python 3.14**:
  Ensure `SQLAlchemy>=2.0.44` is installed (SQLAlchemy `2.0.36` predates Python 3.14 typing changes; `backend/.venv` uses `2.1.10`).
- **Database locked errors under heavy writes**:
  Verify SQLite WAL mode is enabled (`DatabaseManager` automatically sets `PRAGMA journal_mode = WAL` and `busy_timeout = 5000` for file-backed SQLite).

---

## 4. Known Limitations

1. **Default Single-Node SQLite Scale**: SQLite + FTS5 + NumPy `VectorStore` targets tens of thousands of local documents on a single node; multi-node scale uses the optional PostgreSQL/`pgvector` + Redis adapters (`docker-compose.postgres.yml`, `PgVectorStore`, `PostgresFtsRetriever`, `RedisListQueue`, `RedisRateLimitStore`).
2. **Optional JS Rendering**: Static HTML is fetched by default; client-side SPAs only render when an external sandboxed sidecar is configured via `PSE_JS_RENDERER_URL`.
3. **Optional Neural Embeddings on ARM/Android**: Installing `sentence-transformers` requires PyTorch; `fastembed` or `onnx_local` (`onnxruntime` + pure-Python `WordPieceTokenizer`) is lighter, and the default core system stays completely operational with embeddings disabled.
4. **Unsigned Extension Packages**: `scripts/package_extension.py` outputs sideloadable `.zip`/`.xpi` archives; store distribution requires developer signing credentials (Mozilla AMO / Chrome Web Store).
5. **Hash-Pinned Lockfiles**: Current `requirements.lock` pins exact versions without `--generate-hashes` because ARM Android/Termux lacks prebuilt manylinux hashes.

---

## 5. Future Roadmap

- Full transitive hash-pinned Python lockfiles generated on a manylinux build host (`pip-compile --generate-hashes`).
- Automated Playwright browser E2E CI job running against built Docker containers.
- Native desktop wrapper builds (e.g., Tauri via GitHub Actions matrix for Windows/macOS/Linux) if native OS installers are requested beyond the installable PWA and Firefox/Chromium MV3 WebExtension.
- Optional signed Chrome Web Store / Mozilla AMO release automation.
