export type SearchMode = 'keyword' | 'semantic' | 'hybrid';
export type SearchVertical =
  'all' | 'web' | 'news' | 'documents' | 'bookmarks' | 'docs' | 'images' | 'code';
export type SortOrder = 'relevance' | 'date';
export type SafeSearchMode = 'off' | 'moderate' | 'strict';
export type RerankerMode = 'none' | 'proximity' | 'onnx_cross_encoder';

export interface SnippetSegment {
  text: string;
  highlighted: boolean;
}

export interface TermExplanation {
  term: string;
  term_frequency: number;
  title_frequency: number;
  headings_frequency: number;
  document_frequency: number;
  idf: number;
  bm25_component: number;
}

export interface RankingExplanation {
  mode: string;
  final_score: number;
  bm25_score: number;
  bm25_k1: number;
  bm25_b: number;
  term_breakdown: TermExplanation[];
  semantic_similarity: number | null;
  rrf_keyword_rank: number | null;
  rrf_semantic_rank: number | null;
  rrf_score: number | null;
  title_match_ratio: number;
  headings_match_ratio: number;
  anchor_match_ratio?: number;
  exact_phrase_match: boolean;
  freshness_score: number;
  pagerank_score?: number;
  proximity_score?: number;
  rerank_score?: number | null;
  domain_boost: number;
  query_coverage_ratio: number;
  signals_summary: string[];
}

export interface KnowledgeFact {
  label: string;
  value: string;
}

export interface KnowledgeEntity {
  entity_type: string;
  name: string;
  description: string;
  source_url: string;
  source_domain: string;
  source_format: string;
  facts: KnowledgeFact[];
  same_as: string[];
  image_url: string | null;
  document_id: number | null;
}

export interface ImageMetadata {
  image_url: string;
  proxy_url: string | null;
  alt_text: string;
  mime_type: string | null;
  width: number | null;
  height: number | null;
  license: string | null;
  source_page_url: string;
  source_domain: string;
}

export interface CodeSnippet {
  programming_lang: string | null;
  symbols: string[];
  snippet: string;
  line_count: number;
}

export interface PrfSuggestion {
  term: string;
  weight: number;
  source: string;
}

export interface SearchResultItem {
  document_id: number;
  url: string;
  normalized_url: string;
  canonical_url: string | null;
  domain: string;
  title: string;
  title_segments: SnippetSegment[];
  snippet_segments: SnippetSegment[];
  meta_description: string;
  language: string | null;
  author: string | null;
  publisher?: string | null;
  doc_type?: string;
  file_type?: string | null;
  programming_lang?: string | null;
  source_id?: number | null;
  collection_id?: number | null;
  published_at: string | null;
  crawled_at: string;
  word_count: number;
  score: number;
  explanation: RankingExplanation | null;
  image_meta?: ImageMetadata | null;
  code_meta?: CodeSnippet | null;
  cluster_id?: string | null;
  cluster_members?: SearchResultItem[];
  federated_peer?: string | null;
}

export interface ResultCluster {
  cluster_id: string;
  topic_label: string;
  primary_document_id: number;
  member_count: number;
  members: SearchResultItem[];
}

export interface FacetBucket {
  value: string;
  count: number;
}

export interface SearchFacets {
  domains: FacetBucket[];
  languages: FacetBucket[];
  programming_langs?: FacetBucket[];
}

export interface InstantAnswer {
  kind: string;
  expression: string;
  value: string;
  detail: string;
}

export interface SearchResponse {
  query: string;
  normalized_query: string;
  requested_mode: string;
  effective_mode: string;
  vertical?: SearchVertical;
  private_mode?: boolean;
  cached?: boolean;
  total_results: number;
  collapsed_count?: number;
  page: number;
  page_size: number;
  total_pages: number;
  duration_ms: number;
  did_you_mean?: string | null;
  instant_answer?: InstantAnswer | null;
  knowledge_card?: KnowledgeEntity | null;
  related_queries?: string[];
  prf_terms?: PrfSuggestion[];
  clusters?: ResultCluster[];
  clustered_count?: number;
  federated_used?: boolean;
  federated_peers_queried?: number;
  federated_peers_failed?: number;
  facets?: SearchFacets;
  results: SearchResultItem[];
}

export interface SuggestItem {
  text: string;
  source: 'history' | 'vocabulary';
}

export interface SuggestResponse {
  query: string;
  suggestions: SuggestItem[];
}

export interface DocumentDetail {
  id: number;
  url: string;
  normalized_url: string;
  canonical_url: string | null;
  domain: string;
  title: string;
  meta_description: string;
  main_text: string;
  headings: Array<{ level: number; text: string }>;
  language: string | null;
  author: string | null;
  publisher?: string | null;
  doc_type?: string;
  file_type?: string | null;
  programming_lang?: string | null;
  source_id?: number | null;
  collection_id?: number | null;
  content_hash?: string;
  published_at: string | null;
  http_status: number;
  word_count: number;
  token_count: number;
  is_duplicate_of_id: number | null;
  is_cached_extract?: boolean;
  entities?: KnowledgeEntity[];
  images?: ImageMetadata[];
  code_symbols?: string[];
  crawled_at: string;
  indexed_at: string | null;
}

export interface HealthResponse {
  status: 'ok' | 'degraded';
  app_name: string;
  version: string;
  deployment_mode?: string;
  queue_backend?: string;
  database_dialect?: string;
  database_ok: boolean;
  indexed_documents: number;
  embeddings_enabled: boolean;
  embeddings_available: boolean;
  embedding_model: string | null;
  scheduler_enabled?: boolean;
  federation_enabled?: boolean;
  otel_enabled?: boolean;
  peer_count?: number;
}

export interface StatsResponse {
  total_documents: number;
  total_tokens: number;
  avg_doc_length: number;
  vocabulary_size: number;
  fts5_documents: number;
  embeddings_enabled: boolean;
  embeddings_available: boolean;
  embedding_model_name: string | null;
  top_domains: Array<{
    host: string;
    doc_count: number;
    crawl_delay_seconds: number | null;
    last_crawled_at: string | null;
  }>;
}

export interface ApplicationSettings {
  default_search_mode: SearchMode;
  default_page_size: number;
  max_page_size: number;
  bm25_k1: number;
  bm25_b: number;
  rrf_k: number;
  keyword_weight: number;
  semantic_weight: number;
  freshness_weight: number;
  pagerank_weight?: number;
  anchor_weight?: number;
  reranker_mode?: RerankerMode;
  reranker_top_k?: number;
  safe_search_mode: SafeSearchMode;
  history_retention_days: number;
  store_search_history?: boolean;
  offline_cache_enabled?: boolean;
  federation_enabled?: boolean;
  clustering_enabled?: boolean;
  prf_enabled?: boolean;
  allow_external_image_previews?: boolean;
  otel_enabled?: boolean;
  backup_backend?: string;
  embeddings_enabled: boolean;
  embeddings_available: boolean;
  embedding_model_name: string;
}

export interface HistoryEntry {
  id: number;
  query_text: string;
  mode: string;
  result_count: number;
  created_at: string;
}

export interface CrawlAttempt {
  id: number;
  url: string;
  normalized_url: string;
  depth: number;
  status: string;
  http_status: number | null;
  content_type: string | null;
  content_length: number | null;
  redirect_url: string | null;
  error_message: string | null;
  duration_ms: number | null;
  attempted_at: string;
}

export interface CrawlJob {
  id: number;
  seed_urls: string[];
  status: string;
  max_depth: number;
  max_pages: number;
  allowed_domains: string[];
  blocked_domains: string[];
  pages_discovered: number;
  pages_crawled: number;
  pages_indexed: number;
  pages_failed: number;
  error_summary: string | null;
  stop_requested: boolean;
  paused?: boolean;
  worker_id?: string | null;
  heartbeat_at?: string | null;
  collection_id?: number | null;
  source_id?: number | null;
  owner_id?: string | null;
  started_at: string | null;
  finished_at: string | null;
  created_at: string;
  attempts: CrawlAttempt[];
}

export interface IndexVerifyResponse {
  ok: boolean;
  total_documents: number;
  metadata_documents: number;
  avg_doc_length: number;
  metadata_avg_doc_length: number;
  vocabulary_terms: number;
  postings_count: number;
  fts5_documents: number;
  issues: string[];
}

export interface PageRankResponse {
  documents: number;
  edges: number;
  iterations: number;
  converged: boolean;
  max_raw_score: number;
}

export interface BackupResponse {
  filename: string;
  size_bytes: number;
  sha256: string;
  verified?: boolean;
  backend?: string;
  target_type?: string;
  target_uri?: string;
  integrity_note?: string;
  created_at: string;
}

export interface BackupRestoreResponse {
  staged_path: string;
  source_filename: string;
  sha256: string;
  integrity_ok: boolean;
  message: string;
}

export interface QueueItem {
  id: number;
  crawl_job_id: number | null;
  url: string;
  domain_host: string;
  status: string;
  attempts: number;
  max_attempts: number;
  worker_id: string | null;
  last_error: string | null;
  available_at?: string | null;
  claimed_at?: string | null;
  heartbeat_at?: string | null;
  finished_at?: string | null;
  created_at: string;
}

export interface QueueSnapshot {
  backend: string;
  pending: number;
  claimed: number;
  done: number;
  dead_letter: number;
  items: QueueItem[];
}

export interface WorkerHeartbeat {
  worker_id: string;
  hostname: string;
  queue_backend: string;
  active_jobs: number;
  status: string;
  last_heartbeat_at: string;
}

export interface SchedulerSourceRow {
  source_id: number;
  name: string;
  source_type: string;
  enabled: boolean;
  schedule_minutes: number;
  last_synced_at: string | null;
  next_run_at: string | null;
  last_status: string;
  last_error: string | null;
  due: boolean;
}

export interface SchedulerSnapshot {
  enabled: boolean;
  running: boolean;
  poll_interval_seconds: number;
  last_tick_at: string | null;
  next_tick_at: string | null;
  due_count: number;
  sources: SchedulerSourceRow[];
}

export interface FederationPeer {
  id: number;
  name: string;
  base_url: string;
  enabled: boolean;
  signing_alg: 'hmac-sha256' | 'ed25519';
  secret_env_var: string | null;
  public_key_fingerprint: string | null;
  timeout_ms: number;
  trust_tier: string;
  last_ping_at: string | null;
  last_ping_ok: boolean | null;
  last_latency_ms: number | null;
  last_error: string | null;
}

export interface FederationPingResponse {
  peer_id: number;
  ok: boolean;
  status_code: number | null;
  latency_ms: number | null;
  remote_version: string | null;
  signature_valid: boolean | null;
  error: string | null;
}

export interface TelemetrySnapshot {
  otel_enabled: boolean;
  service_name: string;
  exporter_configured: boolean;
  active_trace_id?: string | null;
  corpus_revision?: string;
}

export interface CollectionItem {
  id: number;
  name: string;
  description: string;
  owner_id: string;
  is_public: boolean;
  retention_days: number;
  document_count: number;
  source_count: number;
  created_at: string;
}

export interface ContentSourceItem {
  id: number;
  name: string;
  source_type: string;
  locator: string;
  collection_id: number | null;
  allowed_domains: string[];
  enabled: boolean;
  schedule_minutes: number;
  last_synced_at: string | null;
  last_error: string | null;
  doc_count: number;
  status: string;
  owner_id: string;
  created_at: string;
}

export interface SavedSearchItem {
  id: number;
  name: string;
  query_text: string;
  mode: string;
  filters: Record<string, unknown>;
  collection_id: number | null;
  owner_id: string;
  created_at: string;
}

export interface BookmarkItem {
  id: number;
  document_id: number | null;
  url: string;
  title: string;
  notes: string;
  collection_id: number | null;
  owner_id: string;
  created_at: string;
}

export interface ResearchSessionItem {
  id: number;
  name: string;
  description: string;
  queries: string[];
  owner_id: string;
  created_at: string;
}

export interface AuditLogEntry {
  id: number;
  action: string;
  target: string;
  actor_fingerprint: string;
  status: string;
  detail: string;
  created_at: string;
}

export interface ApiKeyInfo {
  id: number;
  name: string;
  key_prefix: string;
  scopes: string[];
  owner_id?: string;
  is_active: boolean;
  expires_at?: string | null;
  created_at: string;
  last_used_at: string | null;
  revoked_at: string | null;
}

export interface ApiKeyCreated extends ApiKeyInfo {
  plaintext_key: string;
}

export interface SearchQueryParams {
  q: string;
  mode?: SearchMode;
  vertical?: SearchVertical;
  collection_id?: number;
  source_id?: number;
  file_type?: string;
  programming_lang?: string;
  symbol?: string;
  page?: number;
  page_size?: number;
  domain?: string;
  language?: string;
  date_from?: string;
  date_to?: string;
  sort?: SortOrder;
  safe_search?: SafeSearchMode;
  max_per_domain?: number;
  cluster_duplicates?: boolean;
  enable_prf?: boolean;
  federated?: boolean;
  explain?: boolean;
  private_mode?: boolean;
}
