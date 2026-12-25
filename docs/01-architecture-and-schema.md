# Architecture & Database Schema

## 1. Project Overview

**Private Search Engine** is an independent, privacy-first web search and information retrieval platform. Unlike wrapper search applications, it does **not** proxy Google, Bing, SerpAPI, Tavily, or any third-party search API. It discovers, fetches, parses, deduplicates, indexes, retrieves, ranks, and highlights documents using its own local infrastructure.

### Implemented vs. Library Components

| Component | Implementation | Rationale |
|---|---|---|
| URL normalization, frontier, robots.txt RFC 9309 parser, XXE-safe XML sitemap parser | **From scratch** (`app/crawler/`) | Fine-grained politeness, `Crawl-delay`, wildcard/anchor matching, canonical deduplication, and `sitemap.xml` discovery |
| SSRF / DNS-rebinding IP pinning | **From scratch** (`app/security/network_safety.py`) | Validates every DNS result and manual redirect hop against private/reserved IP ranges |
| HTML boilerplate removal, metadata & SimHash dedup | **Hybrid** (`lxml`/`BeautifulSoup4` + **custom** SimHash/extractor) | Resilient HTML tree construction paired with custom density selection and 64-bit SimHash |
| Unicode analyzer & Porter stemmer | **From scratch** (`app/indexing/tokenizer.py`, `stemmer.py`) | Deterministic NFKC, accent folding, stopword handling, and 5-step Porter stemming |
| Positional inverted index (`vocabulary_terms` + `postings`) | **From scratch** (`app/indexing/inverted_index.py`) | Exact TF/DF/TTF, positional phrase offsets, and transparent BM25 telemetry |
| SQLite FTS5 full-text mirror (`documents_fts` + `documents_fts_vocab`) | **Established engine** (`app/indexing/fts_index.py`) | C-level SQLite FTS5 index synchronized transactionally for integrity cross-checks and unstemmed surface-form autocomplete suggestions |
| Okapi BM25 / BM25F, PageRank, freshness decay, spellcheck, instant answers, RRF hybrid fusion, snippets | **From scratch** (`app/ranking/`, `app/retrieval/`) | Exact field-weighted scoring, power-iteration link authority, Damerau-Levenshtein typo suggestions, safe AST math/unit/base answers, RRF rank fusion, and XSS-safe passage segment highlighting |
| Vector store & optional semantic embeddings | **NumPy** + optional **FastEmbed / local ONNX Runtime** (`app/embeddings/`) | Cosine similarity over unit-normalized vectors, pure-Python `WordPieceTokenizer` + `onnx_local` provider, and graceful disabled fallback |
| Web API & UI | **FastAPI + SQLAlchemy + React/Vite/Tailwind** | Typed REST v1 API and accessible search interface |

---

## 2. System Architecture

```mermaid
flowchart TD
    UI[React + TypeScript Search UI] -->|HTTP /api/v1| API[FastAPI REST API + Security Middleware]
    API --> SearchSvc[SearchService]
    API --> CrawlSvc[CrawlService]

    CrawlSvc --> Frontier[UrlFrontier & Domain Politeness]
    Frontier --> Robots[RFC 9309 RobotsPolicy Cache]
    Robots --> SSRF[SSRF & DNS-Rebinding Guard]
    SSRF --> Fetcher[SafeHttpFetcher - httpx AsyncClient]
    Fetcher --> Parser[HTML Parser - lxml / bs4]
    Parser --> Dedup[SHA-256 + 64-bit SimHash]
    Dedup --> Indexer[DocumentIndexer]

    Indexer --> InvIdx[(Custom Inverted Index: vocabulary_terms + postings)]
    Indexer --> FTS5[(SQLite FTS5: documents_fts)]
    Indexer -. optional .-> EmbGen[EmbeddingGenerator + ModelManager]
    EmbGen -. optional .-> VecStore[(document_embeddings)]

    SearchSvc --> QParser[Boolean AST / Phrase / Prefix Query Parser]
    QParser --> KWRet[KeywordRetriever + BM25Scorer]
    KWRet --> InvIdx
    QParser -. optional .-> SemRet[SemanticRetriever + Cosine Sim]
    SemRet -. optional .-> VecStore
    KWRet --> Merger[Reciprocal Rank Fusion Merger]
    SemRet -. optional .-> Merger
    Merger --> Snippets[Safe Passage Snippet Highlighter]
```

---

## 3. Database Schema (SQLite + WAL + Alembic)

SQLite is configured with `PRAGMA foreign_keys = ON`, `PRAGMA journal_mode = WAL`, `PRAGMA synchronous = NORMAL`, and `PRAGMA busy_timeout = 5000`.

```mermaid
erDiagram
    DOMAINS ||--o{ DOCUMENTS : hosts
    DOMAINS ||--o{ CRAWL_ATTEMPTS : targets
    CRAWL_JOBS ||--o{ CRAWL_ATTEMPTS : tracks
    DOCUMENTS ||--o{ POSTINGS : contains
    VOCABULARY_TERMS ||--o{ POSTINGS : maps
    DOCUMENTS ||--o| DOCUMENT_EMBEDDINGS : embeds
    SEARCH_QUERIES ||--o{ SEARCH_HISTORY : logs

    DOMAINS {
        int id PK
        string host UK
        text robots_txt
        float crawl_delay_seconds
        int doc_count
    }
    CRAWL_JOBS {
        int id PK
        text seed_urls_json
        string status
        int max_depth
        int max_pages
        bool stop_requested
    }
    DOCUMENTS {
        int id PK
        string normalized_url UK
        int domain_id FK
        string title
        text main_text
        string content_hash
        string simhash
        int is_duplicate_of_id FK
        int token_count
    }
    VOCABULARY_TERMS {
        int id PK
        string term UK
        int document_frequency
        int total_term_frequency
    }
    POSTINGS {
        int term_id PK,FK
        int document_id PK,FK
        int term_frequency
        int title_frequency
        int headings_frequency
        text positions_json
    }
```

### Entity Summary

- `domains`: Host-level `robots.txt` cache (`robots_fetched_at`), `crawl_delay_seconds`, allow/block status, and `doc_count`.
- `crawl_jobs`: Seed URLs, crawl bounds (`max_depth`, `max_pages`), allow/block domain filters, progress counters, and `stop_requested`.
- `crawl_attempts`: Per-URL fetch audit trail (`status`, `http_status`, `content_type`, `content_length`, `redirect_url`, `error_message`, `duration_ms`).
- `documents`: Canonical extracted page record with `normalized_url` uniqueness, metadata, `etag`/`last_modified` conditional crawl validators, `outgoing_links_json`, `pagerank_score`, `content_hash`, 16-hex `simhash`, self-referential `is_duplicate_of_id` (with earliest-duplicate promotion when deleting a canonical document), and field token counts (`token_count`, `title_token_count`, `headings_token_count`).
- `page_links`: Directed canonical hyperlink graph (`source_doc_id`, `target_doc_id`, `anchor_text` with FK cascades and `ix_page_links_target_doc_id`, expanded in Alembic migration `0003_v03_anchor_rerank_audit`).
- `admin_audit_logs`: Append-only audit trail for mutating administrative actions storing one-way `sha256:` actor fingerprints (never raw tokens).
- `api_keys`: Multi-user scoped RBAC credentials (`read`/`crawl`/`index`/`admin`) stored solely as SHA-256 digests with `key_prefix`, `is_active`, `last_used_at`, and `revoked_at` (Alembic migration `0004_v04_rbac_and_queue`).
- `crawl_queue_items`: Durable SQL-backed crawl queue table compatible with both SQLite and PostgreSQL (`app/crawler/queue_backend.py`).
- `vocabulary_terms` & `postings`: Relational storage for the custom positional inverted index storing raw word positions (preserving stopword gaps for exact phrase matching).
- `documents_fts`: SQLite `FTS5` virtual table (`unicode61 remove_diacritics 2`) kept synchronized with canonical `documents` alongside `documents_fts_vocab`.
- `document_embeddings`: L2-normalized `float32` BLOB vectors keyed with `model_name`, `model_version`, `dimensions`, and `content_hash`.
- `index_metadata`: Persisted corpus metrics (`total_documents`, `avg_doc_length`, `total_tokens`, `vocabulary_size`, `embedding_model`, `last_rebuild_at`).
- `search_queries` & `search_history`: Local query metrics and user-clearable history with configurable retention (`history_retention_days`).
- `application_settings`: Singleton (`id = 1`) search/ranking hyperparameters (including `pagerank_weight`, `anchor_weight`, `reranker_mode`, `reranker_top_k`) and privacy settings.
