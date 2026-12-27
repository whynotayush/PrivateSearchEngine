"""SQLAlchemy ORM models for Private Search Engine."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utc_now() -> datetime:
    """Return timezone-aware UTC timestamp."""
    return datetime.now(UTC)


class Base(DeclarativeBase):
    """Declarative base for all ORM entities."""


class Domain(Base):
    """Tracked web domain with robots.txt cache and crawl policy metadata."""

    __tablename__ = "domains"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    host: Mapped[str] = mapped_column(String(255), nullable=False, unique=True, index=True)
    robots_txt: Mapped[str | None] = mapped_column(Text, nullable=True)
    robots_fetched_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    crawl_delay_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    is_allowed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_blocked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    last_crawled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    doc_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    documents: Mapped[list[Document]] = relationship(back_populates="domain")


class CrawlJob(Base):
    """Batch crawl execution job with progress counters and cancellation flag."""

    __tablename__ = "crawl_jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    seed_urls_json: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending", index=True)
    max_depth: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    max_pages: Mapped[int] = mapped_column(Integer, nullable=False, default=20)
    allowed_domains_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    blocked_domains_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    pages_discovered: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    pages_crawled: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    pages_indexed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    pages_failed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    stop_requested: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    paused: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    worker_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    collection_id: Mapped[int | None] = mapped_column(
        ForeignKey("collections.id", ondelete="SET NULL"), nullable=True, index=True
    )
    source_id: Mapped[int | None] = mapped_column(
        ForeignKey("content_sources.id", ondelete="SET NULL"), nullable=True, index=True
    )
    owner_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, index=True
    )

    attempts: Mapped[list[CrawlAttempt]] = relationship(
        back_populates="crawl_job", cascade="all, delete-orphan"
    )


class CrawlAttempt(Base):
    """Audit record for an individual URL fetch attempt within a crawl job."""

    __tablename__ = "crawl_attempts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    crawl_job_id: Mapped[int] = mapped_column(
        ForeignKey("crawl_jobs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    domain_id: Mapped[int | None] = mapped_column(
        ForeignKey("domains.id", ondelete="SET NULL"), nullable=True, index=True
    )
    url: Mapped[str] = mapped_column(String(2048), nullable=False)
    normalized_url: Mapped[str] = mapped_column(String(2048), nullable=False, index=True)
    depth: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    content_type: Mapped[str | None] = mapped_column(String(255), nullable=True)
    content_length: Mapped[int | None] = mapped_column(Integer, nullable=True)
    redirect_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    duration_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    attempted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    crawl_job: Mapped[CrawlJob] = relationship(back_populates="attempts")


class Document(Base):
    """Indexed web document with extracted metadata, deduplication hashes, and token stats."""

    __tablename__ = "documents"
    __table_args__ = (
        UniqueConstraint("normalized_url", name="uq_documents_normalized_url"),
        Index("ix_documents_domain_published", "domain_id", "published_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    url: Mapped[str] = mapped_column(String(2048), nullable=False)
    normalized_url: Mapped[str] = mapped_column(String(2048), nullable=False, index=True)
    canonical_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    domain_id: Mapped[int] = mapped_column(
        ForeignKey("domains.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(1024), nullable=False, default="")
    meta_description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    main_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    headings_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    headings_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    language: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    author: Mapped[str | None] = mapped_column(String(255), nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    http_status: Mapped[int] = mapped_column(Integer, nullable=False, default=200)
    etag: Mapped[str | None] = mapped_column(String(255), nullable=True)
    last_modified: Mapped[str | None] = mapped_column(String(255), nullable=True)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    simhash: Mapped[str] = mapped_column(String(16), nullable=False, default="0000000000000000")
    is_duplicate_of_id: Mapped[int | None] = mapped_column(
        ForeignKey("documents.id", ondelete="SET NULL"), nullable=True, index=True
    )
    word_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    token_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    title_token_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    headings_token_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    pagerank_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    outgoing_links_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    outgoing_link_anchors_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    doc_type: Mapped[str] = mapped_column(String(32), nullable=False, default="web", index=True)
    source_id: Mapped[int | None] = mapped_column(
        ForeignKey("content_sources.id", ondelete="SET NULL"), nullable=True, index=True
    )
    collection_id: Mapped[int | None] = mapped_column(
        ForeignKey("collections.id", ondelete="SET NULL"), nullable=True, index=True
    )
    file_type: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    programming_lang: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    publisher: Mapped[str | None] = mapped_column(String(255), nullable=True)
    owner_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    entities_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    images_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    code_symbols_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    crawled_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    indexed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    domain: Mapped[Domain] = relationship(back_populates="documents")
    postings: Mapped[list[Posting]] = relationship(
        back_populates="document", cascade="all, delete-orphan"
    )
    embedding: Mapped[DocumentEmbedding | None] = relationship(
        back_populates="document", cascade="all, delete-orphan", uselist=False
    )


class PageLink(Base):
    """Directed hyperlink graph edge used to compute damped PageRank authority."""

    __tablename__ = "page_links"
    __table_args__ = (Index("ix_page_links_target_doc_id", "target_doc_id"),)

    source_doc_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True
    )
    target_doc_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True
    )
    anchor_text: Mapped[str] = mapped_column(Text, nullable=False, default="")


class VocabularyTerm(Base):
    """Normalized vocabulary term in the custom inverted index."""

    __tablename__ = "vocabulary_terms"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    term: Mapped[str] = mapped_column(String(255), nullable=False, unique=True, index=True)
    document_frequency: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_term_frequency: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    postings: Mapped[list[Posting]] = relationship(
        back_populates="vocabulary_term", cascade="all, delete-orphan"
    )


class Posting(Base):
    """Positional inverted index posting linking a vocabulary term to a document."""

    __tablename__ = "postings"
    __table_args__ = (Index("ix_postings_document_id", "document_id"),)

    term_id: Mapped[int] = mapped_column(
        ForeignKey("vocabulary_terms.id", ondelete="CASCADE"), primary_key=True
    )
    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True
    )
    term_frequency: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    title_frequency: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    headings_frequency: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    positions_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")

    vocabulary_term: Mapped[VocabularyTerm] = relationship(back_populates="postings")
    document: Mapped[Document] = relationship(back_populates="postings")


class DocumentEmbedding(Base):
    """Stored L2-normalized embedding vector per document with model version tracking."""

    __tablename__ = "document_embeddings"

    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True
    )
    model_name: Mapped[str] = mapped_column(String(255), nullable=False)
    model_version: Mapped[str] = mapped_column(String(64), nullable=False)
    dimensions: Mapped[int] = mapped_column(Integer, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    embedding_blob: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    norm: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    document: Mapped[Document] = relationship(back_populates="embedding")


class IndexMetadata(Base):
    """Persistent corpus and index statistics."""

    __tablename__ = "index_metadata"

    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    value_json: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )


class SearchQuery(Base):
    """Recorded query execution telemetry (privacy-safe, no IP or PII)."""

    __tablename__ = "search_queries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    query_text: Mapped[str] = mapped_column(String(512), nullable=False)
    normalized_query: Mapped[str] = mapped_column(String(512), nullable=False, index=True)
    mode: Mapped[str] = mapped_column(String(32), nullable=False)
    result_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    duration_ms: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    filters_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    owner_id: Mapped[str] = mapped_column(String(64), nullable=False, default="default", index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, index=True
    )


class SearchHistory(Base):
    """Local searchable query history with configurable retention and deletion."""

    __tablename__ = "search_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    query_id: Mapped[int | None] = mapped_column(
        ForeignKey("search_queries.id", ondelete="SET NULL"), nullable=True
    )
    query_text: Mapped[str] = mapped_column(String(512), nullable=False)
    normalized_query: Mapped[str] = mapped_column(String(512), nullable=False, index=True)
    mode: Mapped[str] = mapped_column(String(32), nullable=False)
    result_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    owner_id: Mapped[str] = mapped_column(String(64), nullable=False, default="default", index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, index=True
    )


class Collection(Base):
    """User-managed search collection with ownership and optional public sharing."""

    __tablename__ = "collections"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    owner_id: Mapped[str] = mapped_column(String(64), nullable=False, default="default", index=True)
    is_public: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    retention_days: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )


class ContentSource(Base):
    """Unified source registry entry (web, sitemap, rss, atom, bookmarks, local_dir, upload)."""

    __tablename__ = "content_sources"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    source_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    locator: Mapped[str] = mapped_column(String(2048), nullable=False)
    collection_id: Mapped[int | None] = mapped_column(
        ForeignKey("collections.id", ondelete="SET NULL"), nullable=True, index=True
    )
    allowed_domains_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    schedule_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    doc_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="idle")
    next_run_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    lease_owner: Mapped[str | None] = mapped_column(String(64), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    consecutive_failures: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    backoff_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    etag: Mapped[str | None] = mapped_column(String(255), nullable=True)
    last_modified: Mapped[str | None] = mapped_column(String(255), nullable=True)
    last_job_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    owner_id: Mapped[str] = mapped_column(String(64), nullable=False, default="default", index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )


class SavedSearch(Base):
    """Saved search query with persisted filters scoped to an owner."""

    __tablename__ = "saved_searches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    query_text: Mapped[str] = mapped_column(String(512), nullable=False)
    mode: Mapped[str] = mapped_column(String(32), nullable=False, default="keyword")
    filters_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    collection_id: Mapped[int | None] = mapped_column(
        ForeignKey("collections.id", ondelete="SET NULL"), nullable=True, index=True
    )
    owner_id: Mapped[str] = mapped_column(String(64), nullable=False, default="default", index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )


class Bookmark(Base):
    """User-owned bookmark with notes and optional collection association."""

    __tablename__ = "bookmarks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    document_id: Mapped[int | None] = mapped_column(
        ForeignKey("documents.id", ondelete="SET NULL"), nullable=True, index=True
    )
    url: Mapped[str] = mapped_column(String(2048), nullable=False)
    title: Mapped[str] = mapped_column(String(1024), nullable=False, default="")
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    collection_id: Mapped[int | None] = mapped_column(
        ForeignKey("collections.id", ondelete="SET NULL"), nullable=True, index=True
    )
    owner_id: Mapped[str] = mapped_column(String(64), nullable=False, default="default", index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )


class SearchSession(Base):
    """User-controlled research session grouping related queries."""

    __tablename__ = "search_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    queries_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    owner_id: Mapped[str] = mapped_column(String(64), nullable=False, default="default", index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )


class WorkerHeartbeat(Base):
    """Live worker presence record for operational health & stale-worker recovery."""

    __tablename__ = "worker_heartbeats"

    worker_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    hostname: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    queue_backend: Mapped[str] = mapped_column(String(24), nullable=False, default="sql")
    active_jobs: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="idle")
    last_heartbeat_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class BackupRecord(Base):
    """Recorded metadata for consistent verified backups."""

    __tablename__ = "backup_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    filename: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    backend: Mapped[str] = mapped_column(String(32), nullable=False, default="sqlite")
    target_type: Mapped[str] = mapped_column(String(32), nullable=False, default="local")
    target_uri: Mapped[str] = mapped_column(String(1024), nullable=False, default="")
    pg_format: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, index=True
    )


class ApplicationSettings(Base):
    """Singleton database-backed runtime settings configurable via Settings API."""

    __tablename__ = "application_settings"
    __table_args__ = (CheckConstraint("id = 1", name="ck_application_settings_singleton"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    default_search_mode: Mapped[str] = mapped_column(String(32), nullable=False, default="hybrid")
    default_page_size: Mapped[int] = mapped_column(Integer, nullable=False, default=10)
    max_page_size: Mapped[int] = mapped_column(Integer, nullable=False, default=50)
    bm25_k1: Mapped[float] = mapped_column(Float, nullable=False, default=1.2)
    bm25_b: Mapped[float] = mapped_column(Float, nullable=False, default=0.75)
    rrf_k: Mapped[int] = mapped_column(Integer, nullable=False, default=60)
    keyword_weight: Mapped[float] = mapped_column(Float, nullable=False, default=0.65)
    semantic_weight: Mapped[float] = mapped_column(Float, nullable=False, default=0.35)
    freshness_weight: Mapped[float] = mapped_column(Float, nullable=False, default=0.10)
    pagerank_weight: Mapped[float] = mapped_column(Float, nullable=False, default=0.15)
    anchor_weight: Mapped[float] = mapped_column(Float, nullable=False, default=0.25)
    reranker_mode: Mapped[str] = mapped_column(String(32), nullable=False, default="none")
    reranker_top_k: Mapped[int] = mapped_column(Integer, nullable=False, default=20)
    safe_search_mode: Mapped[str] = mapped_column(String(16), nullable=False, default="moderate")
    history_retention_days: Mapped[int] = mapped_column(Integer, nullable=False, default=30)
    store_search_history: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    offline_cache_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    federation_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    clustering_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    prf_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    allow_external_image_previews: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    otel_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    embeddings_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    embedding_model_name: Mapped[str] = mapped_column(
        String(255), nullable=False, default="BAAI/bge-small-en-v1.5"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )


class AdminAuditLog(Base):
    """Append-only audit record for mutating administrative actions (never logs raw secrets)."""

    __tablename__ = "admin_audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    action: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    target: Mapped[str] = mapped_column(String(255), nullable=False)
    actor_fingerprint: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="ok")
    detail: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, index=True
    )


class ApiKey(Base):
    """Scoped API credential stored solely as a SHA-256 hash (never plaintext)."""

    __tablename__ = "api_keys"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    key_prefix: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    key_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    scopes_json: Mapped[str] = mapped_column(Text, nullable=False, default='["read"]')
    owner_id: Mapped[str] = mapped_column(String(64), nullable=False, default="default", index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class CrawlQueueItem(Base):
    """Durable SQL-backed crawl queue row compatible with SQLite and PostgreSQL."""

    __tablename__ = "crawl_queue_items"
    __table_args__ = (
        Index("ix_crawl_queue_items_job_id", "crawl_job_id"),
        Index("ix_crawl_queue_items_status_avail_id", "status", "available_at", "id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    crawl_job_id: Mapped[int | None] = mapped_column(
        ForeignKey("crawl_jobs.id", ondelete="CASCADE"), nullable=True
    )
    url: Mapped[str] = mapped_column(String(2048), nullable=False)
    normalized_url: Mapped[str] = mapped_column(String(2048), nullable=False)
    domain_host: Mapped[str] = mapped_column(String(255), nullable=False, default="", index=True)
    depth: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="queued", index=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    available_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    worker_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )


class FederatedPeer(Base):
    """Trusted peer self-hosted instance for opt-in signed federated search (no secrets stored)."""

    __tablename__ = "federated_peers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    base_url: Mapped[str] = mapped_column(String(1024), nullable=False, unique=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    signing_alg: Mapped[str] = mapped_column(String(24), nullable=False, default="hmac-sha256")
    secret_env_var: Mapped[str | None] = mapped_column(String(128), nullable=True)
    public_key_pem: Mapped[str | None] = mapped_column(Text, nullable=True)
    public_key_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    timeout_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=2500)
    trust_tier: Mapped[str] = mapped_column(String(24), nullable=False, default="peer")
    last_ping_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_ping_ok: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    last_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )
