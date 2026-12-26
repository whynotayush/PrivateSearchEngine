# Upgraded System Architecture (`v0.6.0`)

This architecture supersedes the `v0.5.0` SQLite-only wiring while retaining every working component (`BM25F`, `PageRank`, anchor scoring, `RRF`, `ProximityReranker`, `IVFFlatIndex`, `WordPieceTokenizer`, SSRF IP pinning, `InstantAnswers`, `bangs`, PWA, and clean-room MV3 extension).

```mermaid
flowchart TD
    Clients["Web UI / Private Mode / PWA / MV3 Extension"] -->|"GET or POST /api/v1"| Proxy["Nginx (TLS / Cache-Control / Forwarded Headers)"]
    Proxy --> MW["SecurityMiddleware (Atomic Lua Redis / In-Memory Rate Limit, 413 Cap, Headers)"]
    MW --> Auth["AuthPrincipal (local | protected | multi_user; read/crawl/index/admin)"]
    Auth --> API["FastAPI REST API"]

    API --> SearchSvc["SearchService + Verticals + QueryCache (rev+tenant scoped)"]
    API --> Workspace["Collections / Sources / Local Docs / Bookmarks / Saved Searches / Sessions"]
    API --> CrawlAPI["Crawl API (enqueue, pause, resume, stop, retry DLQ, inspect queue)"]

    CrawlAPI --> Queue["Durable CrawlQueueBackend (PersistentSQLQueue / RedisListQueue)"]
    Queue --> Worker["Standalone Worker (python -m app.worker) or Opt-In Embedded Worker"]
    Worker --> Politeness["RobotsPolicy (fail-closed transient) + Domain Leases + Fetcher (SSRF/NAT64 pinned)"]
    Politeness --> Sources["HTML / Optional JS Sidecar / Sitemaps / RSS+Atom Feeds / PDF+DOCX+MD+TXT"]
    Sources --> Indexer["DocumentIndexer (Thread-Safe, Canonical URL + SHA-256 + SimHash)"]

    Indexer --> DBBackend["SearchBackendAdapter"]
    DBBackend --> SQLite["SQLiteBackend (WAL + FTS5 + CustomInvertedIndex + NumPy VectorStore)"]
    DBBackend --> Postgres["PostgresBackend (tsvector GIN + CustomInvertedIndex + pgvector HNSW)"]
```

## Core Design Principles
1. **Zero Unwired Abstractions**: `PersistentSQLQueue`, `RedisListQueue`, `PgVectorStore`, `PostgresFtsRetriever`, and `RedisRateLimitStore` are wired through `AppContainer` and `python -m app.worker`.
2. **Backend-Agnostic Search Layer**: `SearchBackendAdapter` handles schema health, FTS indexing/deletion/rebuild/verification/count, surface suggestions, spellcheck fallback, and vector storage identically across SQLite and PostgreSQL.
3. **Privacy by Default**: `store_search_history=False` by default, `POST /api/v1/search` keeps sensitive queries out of URLs/access logs with `Cache-Control: no-store`, offline search caching is opt-in, and `multi_user` mode enforces `owner_id`/`tenant_id` on every private table and cache key.
4. **Explicit Operations**: Schema migrations run once via an explicit `migrate` container/command rather than racing across API replicas. Backups enforce `0600` permissions, retention limits, SHA-256 integrity checks, and staged non-destructive restore.
5. **Backward Compatibility**: `deployment_mode=local` preserves seamless single-user local usage; `GET /api/v1/search` stays available for shareable queries and OpenSearch.
