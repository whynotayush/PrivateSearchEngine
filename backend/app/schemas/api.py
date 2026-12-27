"""Pydantic schemas for health, search, suggestions, documents, stats, settings, and crawl jobs."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    app_name: str
    version: str
    author: str = "Ayush Anshuman Rout (@whynotayush)"
    repository: str = "https://github.com/whynotayush/PrivateSearchEngine"
    deployment_mode: str = "local"
    queue_backend: str = "sqlite"
    database_dialect: str = "sqlite"
    database_ok: bool
    indexed_documents: int
    embeddings_enabled: bool
    embeddings_available: bool
    embedding_model: str | None = None
    scheduler_enabled: bool = True
    federation_enabled: bool = False
    otel_enabled: bool = False
    peer_count: int = 0


class SnippetSegmentSchema(BaseModel):
    text: str
    highlighted: bool


class TermExplanationSchema(BaseModel):
    term: str
    term_frequency: int
    title_frequency: int
    headings_frequency: int
    document_frequency: int
    idf: float
    bm25_component: float


class RankingExplanationSchema(BaseModel):
    mode: str
    final_score: float
    bm25_score: float
    bm25_k1: float
    bm25_b: float
    term_breakdown: list[TermExplanationSchema]
    semantic_similarity: float | None = None
    rrf_keyword_rank: int | None = None
    rrf_semantic_rank: int | None = None
    rrf_score: float | None = None
    title_match_ratio: float
    headings_match_ratio: float
    anchor_match_ratio: float = 0.0
    exact_phrase_match: bool
    freshness_score: float
    pagerank_score: float = 0.0
    proximity_score: float = 0.0
    rerank_score: float | None = None
    domain_boost: float
    query_coverage_ratio: float
    signals_summary: list[str]


class KnowledgeFactSchema(BaseModel):
    label: str
    value: str


class KnowledgeEntitySchema(BaseModel):
    entity_type: str
    name: str
    description: str
    source_url: str
    source_domain: str
    source_format: str = "json-ld"
    facts: list[KnowledgeFactSchema] = Field(default_factory=list)
    same_as: list[str] = Field(default_factory=list)
    image_url: str | None = None
    document_id: int | None = None


class ImageMetadataSchema(BaseModel):
    image_url: str
    proxy_url: str | None = None
    alt_text: str = ""
    mime_type: str | None = None
    width: int | None = None
    height: int | None = None
    license: str | None = None
    source_page_url: str = ""
    source_domain: str = ""


class CodeSnippetSchema(BaseModel):
    programming_lang: str | None = None
    symbols: list[str] = Field(default_factory=list)
    snippet: str = ""
    line_count: int = 0


class PrfSuggestionSchema(BaseModel):
    term: str
    weight: float
    source: str = "prf"


class SearchResultItemSchema(BaseModel):
    document_id: int
    url: str
    normalized_url: str
    canonical_url: str | None = None
    domain: str
    title: str
    title_segments: list[SnippetSegmentSchema]
    snippet_segments: list[SnippetSegmentSchema]
    meta_description: str
    language: str | None = None
    author: str | None = None
    publisher: str | None = None
    doc_type: str = "web"
    file_type: str | None = None
    programming_lang: str | None = None
    source_id: int | None = None
    collection_id: int | None = None
    published_at: datetime | None = None
    crawled_at: datetime
    word_count: int
    score: float
    explanation: RankingExplanationSchema | None = None
    image_meta: ImageMetadataSchema | None = None
    code_meta: CodeSnippetSchema | None = None
    cluster_id: str | None = None
    cluster_members: list[SearchResultItemSchema] = Field(default_factory=list)
    federated_peer: str | None = None


class ResultClusterSchema(BaseModel):
    cluster_id: str
    topic_label: str
    primary_document_id: int
    member_count: int
    members: list[SearchResultItemSchema] = Field(default_factory=list)


class FacetBucketSchema(BaseModel):
    value: str
    count: int


class SearchFacetsSchema(BaseModel):
    domains: list[FacetBucketSchema] = Field(default_factory=list)
    languages: list[FacetBucketSchema] = Field(default_factory=list)
    programming_langs: list[FacetBucketSchema] = Field(default_factory=list)


class InstantAnswerSchema(BaseModel):
    kind: str
    expression: str
    value: str
    detail: str


class SearchResponseSchema(BaseModel):
    query: str
    normalized_query: str
    requested_mode: str
    effective_mode: str
    vertical: str = "all"
    private_mode: bool = False
    cached: bool = False
    total_results: int
    collapsed_count: int = 0
    page: int
    page_size: int
    total_pages: int
    duration_ms: float
    did_you_mean: str | None = None
    instant_answer: InstantAnswerSchema | None = None
    knowledge_card: KnowledgeEntitySchema | None = None
    related_queries: list[str] = Field(default_factory=list)
    prf_terms: list[PrfSuggestionSchema] = Field(default_factory=list)
    clusters: list[ResultClusterSchema] = Field(default_factory=list)
    clustered_count: int = 0
    federated_used: bool = False
    federated_peers_queried: int = 0
    federated_peers_failed: int = 0
    facets: SearchFacetsSchema = Field(default_factory=SearchFacetsSchema)
    results: list[SearchResultItemSchema]


VerticalName = Literal["all", "web", "news", "documents", "bookmarks", "docs", "images", "code"]


class SearchPostRequestSchema(BaseModel):
    q: str = Field(..., min_length=1, max_length=512)
    mode: Literal["keyword", "semantic", "hybrid"] | None = None
    vertical: VerticalName = "all"
    collection_id: int | None = Field(default=None, ge=1)
    source_id: int | None = Field(default=None, ge=1)
    file_type: str | None = Field(default=None, max_length=32)
    programming_lang: str | None = Field(default=None, max_length=32)
    symbol: str | None = Field(default=None, max_length=64)
    page: int = Field(default=1, ge=1, le=500)
    page_size: int | None = Field(default=None, ge=1, le=100)
    domain: str | None = Field(default=None, max_length=255)
    language: str | None = Field(default=None, max_length=32)
    date_from: date | None = None
    date_to: date | None = None
    sort: Literal["relevance", "date"] | None = None
    safe_search: Literal["off", "moderate", "strict"] | None = None
    max_per_domain: int = Field(default=0, ge=0, le=10)
    cluster_duplicates: bool = True
    enable_prf: bool = False
    federated: bool = False
    explain: bool = True
    private_mode: bool = True


class ExportPostRequestSchema(BaseModel):
    q: str = Field(..., min_length=1, max_length=512)
    format: Literal["json", "csv"] = "json"
    mode: Literal["keyword", "semantic", "hybrid"] | None = None
    vertical: VerticalName = "all"
    collection_id: int | None = Field(default=None, ge=1)
    source_id: int | None = Field(default=None, ge=1)
    file_type: str | None = Field(default=None, max_length=32)
    programming_lang: str | None = Field(default=None, max_length=32)
    limit: int = Field(default=50, ge=1, le=100)
    domain: str | None = Field(default=None, max_length=255)
    language: str | None = Field(default=None, max_length=32)
    date_from: date | None = None
    date_to: date | None = None
    sort: Literal["relevance", "date"] | None = None
    safe_search: Literal["off", "moderate", "strict"] | None = None
    max_per_domain: int = Field(default=0, ge=0, le=10)


class SuggestItemSchema(BaseModel):
    text: str
    source: Literal["history", "vocabulary"]


class SuggestResponseSchema(BaseModel):
    query: str
    suggestions: list[SuggestItemSchema]


class DocumentHeadingSchema(BaseModel):
    level: int
    text: str


class DocumentDetailSchema(BaseModel):
    id: int
    url: str
    normalized_url: str
    canonical_url: str | None = None
    domain: str
    title: str
    meta_description: str
    main_text: str
    headings: list[DocumentHeadingSchema]
    language: str | None = None
    author: str | None = None
    publisher: str | None = None
    doc_type: str = "web"
    file_type: str | None = None
    programming_lang: str | None = None
    source_id: int | None = None
    collection_id: int | None = None
    content_hash: str = ""
    published_at: datetime | None = None
    http_status: int
    word_count: int
    token_count: int
    is_duplicate_of_id: int | None = None
    is_cached_extract: bool = True
    entities: list[KnowledgeEntitySchema] = Field(default_factory=list)
    images: list[ImageMetadataSchema] = Field(default_factory=list)
    code_symbols: list[str] = Field(default_factory=list)
    crawled_at: datetime
    indexed_at: datetime | None = None


class DomainSummarySchema(BaseModel):
    host: str
    doc_count: int
    crawl_delay_seconds: float | None = None
    last_crawled_at: datetime | None = None


class StatsResponseSchema(BaseModel):
    total_documents: int
    total_tokens: int
    avg_doc_length: float
    vocabulary_size: int
    fts5_documents: int
    embeddings_enabled: bool
    embeddings_available: bool
    embedding_model_name: str | None = None
    top_domains: list[DomainSummarySchema]


class HistoryEntrySchema(BaseModel):
    id: int
    query_text: str
    mode: str
    result_count: int
    created_at: datetime


class HistoryListResponseSchema(BaseModel):
    items: list[HistoryEntrySchema]


class ClearHistoryResponseSchema(BaseModel):
    deleted_count: int


class SettingsResponseSchema(BaseModel):
    default_search_mode: Literal["keyword", "semantic", "hybrid"]
    default_page_size: int
    max_page_size: int
    bm25_k1: float
    bm25_b: float
    rrf_k: int
    keyword_weight: float
    semantic_weight: float
    freshness_weight: float
    pagerank_weight: float = 0.15
    anchor_weight: float = 0.25
    reranker_mode: Literal["none", "proximity", "onnx_cross_encoder"] = "none"
    reranker_top_k: int = 20
    safe_search_mode: Literal["off", "moderate", "strict"]
    history_retention_days: int
    store_search_history: bool = False
    offline_cache_enabled: bool = False
    federation_enabled: bool = False
    clustering_enabled: bool = True
    prf_enabled: bool = False
    allow_external_image_previews: bool = False
    otel_enabled: bool = False
    backup_backend: str = "sqlite"
    embeddings_enabled: bool
    embeddings_available: bool
    embedding_model_name: str


class SettingsUpdateSchema(BaseModel):
    default_search_mode: Literal["keyword", "semantic", "hybrid"] | None = None
    default_page_size: int | None = Field(default=None, ge=1, le=50)
    max_page_size: int | None = Field(default=None, ge=5, le=100)
    bm25_k1: float | None = Field(default=None, ge=0.0, le=5.0)
    bm25_b: float | None = Field(default=None, ge=0.0, le=1.0)
    rrf_k: int | None = Field(default=None, ge=1, le=500)
    keyword_weight: float | None = Field(default=None, ge=0.0, le=1.0)
    semantic_weight: float | None = Field(default=None, ge=0.0, le=1.0)
    freshness_weight: float | None = Field(default=None, ge=0.0, le=1.0)
    pagerank_weight: float | None = Field(default=None, ge=0.0, le=2.0)
    anchor_weight: float | None = Field(default=None, ge=0.0, le=2.0)
    reranker_mode: Literal["none", "proximity", "onnx_cross_encoder"] | None = None
    reranker_top_k: int | None = Field(default=None, ge=2, le=100)
    safe_search_mode: Literal["off", "moderate", "strict"] | None = None
    history_retention_days: int | None = Field(default=None, ge=0, le=3650)
    store_search_history: bool | None = None
    offline_cache_enabled: bool | None = None
    federation_enabled: bool | None = None
    clustering_enabled: bool | None = None
    prf_enabled: bool | None = None
    allow_external_image_previews: bool | None = None
    otel_enabled: bool | None = None
    embeddings_enabled: bool | None = None
    embedding_model_name: str | None = Field(default=None, min_length=1, max_length=255)

    @field_validator("embedding_model_name")
    @classmethod
    def _validate_model_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("embedding_model_name must not be empty or whitespace")
        return trimmed


class CrawlJobCreateSchema(BaseModel):
    seed_urls: list[str] = Field(..., min_length=1, max_length=25)
    max_depth: int = Field(default=1, ge=0, le=5)
    max_pages: int = Field(default=15, ge=1, le=500)
    allowed_domains: list[str] = Field(default_factory=list, max_length=50)
    blocked_domains: list[str] = Field(default_factory=list, max_length=50)
    collection_id: int | None = Field(default=None, ge=1)
    run_immediately: bool = False


class CrawlAttemptSchema(BaseModel):
    id: int
    url: str
    normalized_url: str
    depth: int
    status: str
    http_status: int | None = None
    content_type: str | None = None
    content_length: int | None = None
    redirect_url: str | None = None
    error_message: str | None = None
    duration_ms: float | None = None
    attempted_at: datetime


class CrawlJobResponseSchema(BaseModel):
    id: int
    seed_urls: list[str]
    status: str
    max_depth: int
    max_pages: int
    allowed_domains: list[str]
    blocked_domains: list[str]
    pages_discovered: int
    pages_crawled: int
    pages_indexed: int
    pages_failed: int
    error_summary: str | None = None
    stop_requested: bool
    paused: bool = False
    worker_id: str | None = None
    heartbeat_at: datetime | None = None
    collection_id: int | None = None
    source_id: int | None = None
    owner_id: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    created_at: datetime
    attempts: list[CrawlAttemptSchema] = Field(default_factory=list)


class IndexRebuildResponseSchema(BaseModel):
    total_documents: int
    total_tokens: int
    avg_doc_length: float
    vocabulary_size: int
    fts5_documents: int


class IndexVerifyResponseSchema(BaseModel):
    ok: bool
    total_documents: int
    metadata_documents: int
    avg_doc_length: float
    metadata_avg_doc_length: float
    vocabulary_terms: int
    postings_count: int
    fts5_documents: int
    issues: list[str]


class ReindexEmbeddingsResponseSchema(BaseModel):
    processed: int
    skipped_cached: int
    total_vectors: int
    model_name: str
    model_version: str


class PageRankResponseSchema(BaseModel):
    documents: int
    edges: int
    iterations: int
    converged: bool
    max_raw_score: float


class BackupResponseSchema(BaseModel):
    filename: str
    size_bytes: int
    sha256: str
    verified: bool = False
    backend: str = "sqlite"
    target_type: str = "local"
    target_uri: str = ""
    integrity_note: str = ""
    created_at: datetime


class BackupVerifyRequestSchema(BaseModel):
    filename: str = Field(..., min_length=1, max_length=255)


class BackupRestoreRequestSchema(BaseModel):
    filename: str = Field(..., min_length=1, max_length=255)
    confirmation_token: str = Field(..., min_length=1, max_length=128)


class BackupRestoreResponseSchema(BaseModel):
    staged_path: str
    source_filename: str
    sha256: str
    integrity_ok: bool
    message: str


class AuditLogEntrySchema(BaseModel):
    id: int
    action: str
    target: str
    actor_fingerprint: str
    status: str
    detail: str
    created_at: datetime


class QueueItemSchema(BaseModel):
    id: int
    crawl_job_id: int | None = None
    url: str
    domain_host: str
    status: str
    attempts: int
    max_attempts: int
    worker_id: str | None = None
    last_error: str | None = None
    available_at: datetime | None = None
    claimed_at: datetime | None = None
    heartbeat_at: datetime | None = None
    finished_at: datetime | None = None
    created_at: datetime


class QueueSnapshotSchema(BaseModel):
    backend: str
    pending: int
    claimed: int
    done: int
    dead_letter: int
    items: list[QueueItemSchema] = Field(default_factory=list)


class WorkerHeartbeatSchema(BaseModel):
    worker_id: str
    hostname: str
    queue_backend: str
    active_jobs: int
    status: str
    last_heartbeat_at: datetime
