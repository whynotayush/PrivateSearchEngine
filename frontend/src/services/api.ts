import type {
  ApiKeyCreated,
  ApiKeyInfo,
  ApplicationSettings,
  AuditLogEntry,
  BackupResponse,
  BackupRestoreResponse,
  BookmarkItem,
  CollectionItem,
  ContentSourceItem,
  CrawlJob,
  DocumentDetail,
  FederationPeer,
  FederationPingResponse,
  HealthResponse,
  HistoryEntry,
  IndexVerifyResponse,
  PageRankResponse,
  QueueSnapshot,
  ResearchSessionItem,
  SavedSearchItem,
  SchedulerSnapshot,
  SearchQueryParams,
  SearchResponse,
  StatsResponse,
  SuggestResponse,
  TelemetrySnapshot,
  WorkerHeartbeat,
} from '../types/search';

const SERVER_URL_KEY = 'pse_server_url_v1';

export function validateServerOrigin(raw: string): string {
  const trimmed = raw.trim();
  if (!trimmed) return '';
  const parsed = new URL(trimmed);
  if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
    throw new Error('Server URL must start with http:// or https://');
  }
  if (parsed.username || parsed.password) {
    throw new Error('Embedded credentials are not allowed in server URLs');
  }
  return `${parsed.origin}${parsed.pathname.replace(/\/+$/, '')}`;
}

export function getServerOrigin(): string {
  try {
    const saved = window.localStorage.getItem(SERVER_URL_KEY);
    if (saved) return validateServerOrigin(saved);
  } catch {
    // Fall through to build env / same-origin
  }
  const envBase = (import.meta.env.VITE_API_BASE_URL as string | undefined) || '';
  if (envBase.trim()) {
    try {
      return validateServerOrigin(envBase);
    } catch {
      return '';
    }
  }
  return '';
}

export function setServerOrigin(rawUrl: string): string {
  const normalized = validateServerOrigin(rawUrl);
  try {
    if (normalized) {
      window.localStorage.setItem(SERVER_URL_KEY, normalized);
    } else {
      window.localStorage.removeItem(SERVER_URL_KEY);
    }
  } catch {
    // ignore storage quota errors
  }
  return normalized;
}

export function getApiBase(): string {
  return `${getServerOrigin()}/api/v1`;
}

export class ApiError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function requestJson<T>(
  path: string,
  options: RequestInit & { adminToken?: string } = {},
): Promise<T> {
  const { adminToken, headers: customHeaders, ...rest } = options;
  const headers = new Headers(customHeaders);
  if (rest.body && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json');
  }
  if (adminToken && adminToken.trim()) {
    headers.set('X-Admin-Token', adminToken.trim());
  }

  const response = await fetch(`${getApiBase()}${path}`, {
    ...rest,
    headers,
  });

  if (!response.ok) {
    let detail = `HTTP ${response.status}`;
    try {
      const errBody = (await response.json()) as { detail?: unknown };
      if (typeof errBody.detail === 'string') {
        detail = errBody.detail;
      } else if (Array.isArray(errBody.detail) && errBody.detail.length > 0) {
        const formatted = errBody.detail
          .map((item) => {
            if (typeof item !== 'object' || item === null) return String(item);
            const rec = item as { loc?: unknown[]; msg?: unknown };
            const field = Array.isArray(rec.loc)
              ? rec.loc.filter((seg) => seg !== 'body').join('.')
              : '';
            const msg = typeof rec.msg === 'string' ? rec.msg : 'Invalid value';
            return field ? `${field}: ${msg}` : msg;
          })
          .join('; ');
        if (formatted) detail = formatted;
      }
    } catch {
      // keep HTTP status text
    }
    throw new ApiError(response.status, detail);
  }

  if (response.status === 204) {
    return undefined as T;
  }
  return (await response.json()) as T;
}

export async function fetchHealth(adminToken?: string): Promise<HealthResponse> {
  return requestJson<HealthResponse>('/health', { adminToken });
}

export async function fetchStats(adminToken?: string): Promise<StatsResponse> {
  return requestJson<StatsResponse>('/stats', { adminToken });
}

export async function searchDocuments(
  params: SearchQueryParams,
  signal?: AbortSignal,
  adminToken?: string,
): Promise<SearchResponse> {
  if (params.private_mode) {
    return requestJson<SearchResponse>('/search', {
      method: 'POST',
      body: JSON.stringify({
        q: params.q,
        mode: params.mode,
        vertical: params.vertical ?? 'all',
        collection_id: params.collection_id,
        source_id: params.source_id,
        file_type: params.file_type,
        programming_lang: params.programming_lang,
        symbol: params.symbol,
        page: params.page ?? 1,
        page_size: params.page_size,
        domain: params.domain,
        language: params.language,
        date_from: params.date_from,
        date_to: params.date_to,
        sort: params.sort,
        safe_search: params.safe_search,
        max_per_domain: params.max_per_domain ?? 0,
        cluster_duplicates: params.cluster_duplicates ?? true,
        enable_prf: params.enable_prf ?? false,
        federated: params.federated ?? false,
        explain: params.explain ?? true,
        private_mode: true,
      }),
      signal,
      adminToken,
    });
  }
  const qs = new URLSearchParams();
  qs.set('q', params.q);
  if (params.mode) qs.set('mode', params.mode);
  if (params.vertical && params.vertical !== 'all') qs.set('vertical', params.vertical);
  if (params.collection_id) qs.set('collection_id', String(params.collection_id));
  if (params.source_id) qs.set('source_id', String(params.source_id));
  if (params.file_type) qs.set('file_type', params.file_type);
  if (params.programming_lang) qs.set('programming_lang', params.programming_lang);
  if (params.symbol) qs.set('symbol', params.symbol);
  if (params.page) qs.set('page', String(params.page));
  if (params.page_size) qs.set('page_size', String(params.page_size));
  if (params.domain) qs.set('domain', params.domain);
  if (params.language) qs.set('language', params.language);
  if (params.date_from) qs.set('date_from', params.date_from);
  if (params.date_to) qs.set('date_to', params.date_to);
  if (params.sort) qs.set('sort', params.sort);
  if (params.safe_search) qs.set('safe_search', params.safe_search);
  if (params.max_per_domain && params.max_per_domain > 0) {
    qs.set('max_per_domain', String(params.max_per_domain));
  }
  if (params.cluster_duplicates === false) qs.set('cluster_duplicates', 'false');
  if (params.enable_prf) qs.set('enable_prf', 'true');
  if (params.federated) qs.set('federated', 'true');
  if (params.explain !== undefined) qs.set('explain', String(params.explain));
  return requestJson<SearchResponse>(`/search?${qs.toString()}`, { signal, adminToken });
}

export async function fetchSuggestions(
  q: string,
  limit = 8,
  signal?: AbortSignal,
  options?: { privateMode?: boolean; adminToken?: string },
): Promise<SuggestResponse> {
  const qs = new URLSearchParams({ q, limit: String(limit) });
  if (options?.privateMode) qs.set('private', 'true');
  return requestJson<SuggestResponse>(`/suggest?${qs.toString()}`, {
    signal,
    adminToken: options?.adminToken,
  });
}

export async function fetchDocumentDetail(
  documentId: number,
  signal?: AbortSignal,
  adminToken?: string,
): Promise<DocumentDetail> {
  return requestJson<DocumentDetail>(`/documents/${documentId}`, { signal, adminToken });
}

export async function deleteDocument(documentId: number, adminToken: string): Promise<void> {
  return requestJson<void>(`/documents/${documentId}`, { method: 'DELETE', adminToken });
}

export async function fetchSettings(adminToken?: string): Promise<ApplicationSettings> {
  return requestJson<ApplicationSettings>('/settings', { adminToken });
}

export async function updateSettings(
  payload: Partial<ApplicationSettings>,
  adminToken: string,
): Promise<ApplicationSettings> {
  return requestJson<ApplicationSettings>('/settings', {
    method: 'PUT',
    body: JSON.stringify(payload),
    adminToken,
  });
}

export async function fetchHistory(
  limit = 20,
  adminToken?: string,
): Promise<{ items: HistoryEntry[] }> {
  return requestJson<{ items: HistoryEntry[] }>(`/history?limit=${limit}`, { adminToken });
}

export async function clearServerHistory(adminToken?: string): Promise<{ deleted_count: number }> {
  return requestJson<{ deleted_count: number }>('/history', { method: 'DELETE', adminToken });
}

export async function createCrawlJob(
  payload: {
    seed_urls: string[];
    max_depth: number;
    max_pages: number;
    allowed_domains: string[];
    blocked_domains: string[];
    run_immediately: boolean;
  },
  adminToken: string,
): Promise<CrawlJob> {
  return requestJson<CrawlJob>('/crawl/jobs', {
    method: 'POST',
    body: JSON.stringify(payload),
    adminToken,
  });
}

export async function listCrawlJobs(adminToken: string): Promise<CrawlJob[]> {
  return requestJson<CrawlJob[]>('/crawl/jobs', { adminToken });
}

export async function getCrawlJob(jobId: number, adminToken: string): Promise<CrawlJob> {
  return requestJson<CrawlJob>(`/crawl/jobs/${jobId}`, { adminToken });
}

export async function stopCrawlJob(jobId: number, adminToken: string): Promise<CrawlJob> {
  return requestJson<CrawlJob>(`/crawl/jobs/${jobId}/stop`, { method: 'POST', adminToken });
}

export async function pauseCrawlJob(jobId: number, adminToken: string): Promise<CrawlJob> {
  return requestJson<CrawlJob>(`/crawl/jobs/${jobId}/pause`, { method: 'POST', adminToken });
}

export async function resumeCrawlJob(jobId: number, adminToken: string): Promise<CrawlJob> {
  return requestJson<CrawlJob>(`/crawl/jobs/${jobId}/resume`, { method: 'POST', adminToken });
}

export async function fetchQueueSnapshot(adminToken: string): Promise<QueueSnapshot> {
  return requestJson<QueueSnapshot>('/crawl/queue', { adminToken });
}

export async function retryDeadLetters(adminToken: string): Promise<{ retried: number }> {
  return requestJson<{ retried: number }>('/crawl/queue/retry-dlq', {
    method: 'POST',
    adminToken,
  });
}

export async function fetchWorkers(adminToken: string): Promise<WorkerHeartbeat[]> {
  return requestJson<WorkerHeartbeat[]>('/crawl/workers', { adminToken });
}

export async function fetchSchedulerSnapshot(adminToken: string): Promise<SchedulerSnapshot> {
  return requestJson<SchedulerSnapshot>('/crawl/scheduler', { adminToken });
}

export async function runSchedulerTick(adminToken: string): Promise<{ dispatched: number }> {
  return requestJson<{ dispatched: number }>('/crawl/scheduler/run', {
    method: 'POST',
    adminToken,
  });
}

export async function fetchBackups(adminToken: string): Promise<BackupResponse[]> {
  return requestJson<BackupResponse[]>('/index/backups', { adminToken });
}

export async function verifyBackup(filename: string, adminToken: string): Promise<BackupResponse> {
  return requestJson<BackupResponse>('/index/backups/verify', {
    method: 'POST',
    body: JSON.stringify({ filename }),
    adminToken,
  });
}

export async function restoreDatabaseBackup(
  filename: string,
  confirmationToken: string,
  adminToken: string,
): Promise<BackupRestoreResponse> {
  return requestJson<BackupRestoreResponse>('/index/restore', {
    method: 'POST',
    body: JSON.stringify({ filename, confirmation_token: confirmationToken }),
    adminToken,
  });
}

export async function fetchTelemetry(adminToken: string): Promise<TelemetrySnapshot> {
  return requestJson<TelemetrySnapshot>('/admin/telemetry', { adminToken });
}

export async function fetchPrometheusMetrics(adminToken: string): Promise<string> {
  const headers = new Headers();
  if (adminToken.trim()) headers.set('X-Admin-Token', adminToken.trim());
  const resp = await fetch(`${getApiBase()}/metrics`, { headers });
  if (!resp.ok) throw new ApiError(resp.status, `HTTP ${resp.status}`);
  return await resp.text();
}

export async function fetchFederationPeers(adminToken: string): Promise<FederationPeer[]> {
  return requestJson<FederationPeer[]>('/federation/peers', { adminToken });
}

export async function createFederationPeer(
  payload: {
    name: string;
    base_url: string;
    signing_alg: 'hmac-sha256' | 'ed25519';
    secret_env_var?: string;
    public_key_pem?: string;
    timeout_ms?: number;
  },
  adminToken: string,
): Promise<FederationPeer> {
  return requestJson<FederationPeer>('/federation/peers', {
    method: 'POST',
    body: JSON.stringify(payload),
    adminToken,
  });
}

export async function deleteFederationPeer(peerId: number, adminToken: string): Promise<void> {
  return requestJson<void>(`/federation/peers/${peerId}`, { method: 'DELETE', adminToken });
}

export async function pingFederationPeer(
  peerId: number,
  adminToken: string,
): Promise<FederationPingResponse> {
  return requestJson<FederationPingResponse>(`/federation/peers/${peerId}/ping`, {
    method: 'POST',
    adminToken,
  });
}

export async function rotateApiKey(keyId: number, adminToken: string): Promise<ApiKeyCreated> {
  return requestJson<ApiKeyCreated>(`/admin/keys/${keyId}/rotate`, {
    method: 'POST',
    adminToken,
  });
}

export async function fetchCollections(adminToken?: string): Promise<CollectionItem[]> {
  return requestJson<CollectionItem[]>('/collections', { adminToken });
}

export async function createCollection(
  payload: { name: string; description?: string; is_public?: boolean },
  adminToken: string,
): Promise<CollectionItem> {
  return requestJson<CollectionItem>('/collections', {
    method: 'POST',
    body: JSON.stringify(payload),
    adminToken,
  });
}

export async function deleteCollection(id: number, adminToken: string): Promise<void> {
  return requestJson<void>(`/collections/${id}`, { method: 'DELETE', adminToken });
}

export async function fetchSources(adminToken?: string): Promise<ContentSourceItem[]> {
  return requestJson<ContentSourceItem[]>('/sources', { adminToken });
}

export async function createSource(
  payload: {
    name: string;
    source_type: string;
    locator: string;
    collection_id?: number | null;
    schedule_minutes?: number;
  },
  adminToken: string,
): Promise<ContentSourceItem> {
  return requestJson<ContentSourceItem>('/sources', {
    method: 'POST',
    body: JSON.stringify(payload),
    adminToken,
  });
}

export async function syncSource(
  sourceId: number,
  adminToken: string,
): Promise<{ source_id: number; crawl_job_id: number | null; status: string }> {
  return requestJson(`/sources/${sourceId}/sync`, { method: 'POST', adminToken });
}

export async function deleteSource(id: number, adminToken: string): Promise<void> {
  return requestJson<void>(`/sources/${id}`, { method: 'DELETE', adminToken });
}

export async function uploadDocumentFile(
  file: File,
  collectionId: number | null,
  adminToken: string,
): Promise<{ indexed_count: number; document_ids: number[]; skipped: string[] }> {
  const form = new FormData();
  form.append('file', file);
  if (collectionId) form.append('collection_id', String(collectionId));
  const headers = new Headers();
  if (adminToken.trim()) headers.set('X-Admin-Token', adminToken.trim());
  const resp = await fetch(`${getApiBase()}/ingest/upload`, {
    method: 'POST',
    body: form,
    headers,
  });
  if (!resp.ok) {
    let detail = `HTTP ${resp.status}`;
    try {
      const err = (await resp.json()) as { detail?: string };
      if (typeof err.detail === 'string') detail = err.detail;
    } catch {
      // keep HTTP status
    }
    throw new ApiError(resp.status, detail);
  }
  return (await resp.json()) as {
    indexed_count: number;
    document_ids: number[];
    skipped: string[];
  };
}

export async function fetchSavedSearches(adminToken?: string): Promise<SavedSearchItem[]> {
  return requestJson<SavedSearchItem[]>('/saved-searches', { adminToken });
}

export async function createSavedSearch(
  payload: { name: string; query_text: string; mode: string; filters?: Record<string, unknown> },
  adminToken?: string,
): Promise<SavedSearchItem> {
  return requestJson<SavedSearchItem>('/saved-searches', {
    method: 'POST',
    body: JSON.stringify(payload),
    adminToken,
  });
}

export async function deleteSavedSearch(id: number, adminToken?: string): Promise<void> {
  return requestJson<void>(`/saved-searches/${id}`, { method: 'DELETE', adminToken });
}

export async function fetchBookmarks(adminToken?: string, q?: string): Promise<BookmarkItem[]> {
  const qs = q ? `?q=${encodeURIComponent(q)}` : '';
  return requestJson<BookmarkItem[]>(`/bookmarks${qs}`, { adminToken });
}

export async function createBookmark(
  payload: { url: string; title?: string; notes?: string; document_id?: number | null },
  adminToken?: string,
): Promise<BookmarkItem> {
  return requestJson<BookmarkItem>('/bookmarks', {
    method: 'POST',
    body: JSON.stringify(payload),
    adminToken,
  });
}

export async function deleteBookmark(id: number, adminToken?: string): Promise<void> {
  return requestJson<void>(`/bookmarks/${id}`, { method: 'DELETE', adminToken });
}

export async function downloadBookmarksExport(adminToken?: string): Promise<void> {
  const headers = new Headers();
  if (adminToken?.trim()) headers.set('X-Admin-Token', adminToken.trim());
  const resp = await fetch(`${getApiBase()}/bookmarks/export`, { headers });
  if (!resp.ok) throw new ApiError(resp.status, `HTTP ${resp.status}`);
  triggerBlobDownload(await resp.blob(), 'bookmarks.json');
}

export async function fetchSessions(adminToken?: string): Promise<ResearchSessionItem[]> {
  return requestJson<ResearchSessionItem[]>('/sessions', { adminToken });
}

export async function createSession(
  payload: { name: string; description?: string; queries?: string[] },
  adminToken?: string,
): Promise<ResearchSessionItem> {
  return requestJson<ResearchSessionItem>('/sessions', {
    method: 'POST',
    body: JSON.stringify(payload),
    adminToken,
  });
}

export async function deleteSession(id: number, adminToken?: string): Promise<void> {
  return requestJson<void>(`/sessions/${id}`, { method: 'DELETE', adminToken });
}

export async function ingestStarterPack(adminToken?: string): Promise<{
  indexed_count: number;
  document_ids: number[];
  skipped: string[];
}> {
  return requestJson('/ingest/starter-pack', { method: 'POST', adminToken });
}

export async function rebuildIndex(adminToken: string): Promise<{
  total_documents: number;
  total_tokens: number;
  avg_doc_length: number;
  vocabulary_size: number;
  fts5_documents: number;
}> {
  return requestJson('/index/rebuild', { method: 'POST', adminToken });
}

export async function verifyIndex(adminToken: string): Promise<IndexVerifyResponse> {
  return requestJson<IndexVerifyResponse>('/index/verify', { method: 'POST', adminToken });
}

export async function reindexEmbeddings(
  adminToken: string,
  force = false,
): Promise<{
  processed: number;
  skipped_cached: number;
  total_vectors: number;
  model_name: string;
  model_version: string;
}> {
  return requestJson(`/embeddings/reindex?force=${String(force)}`, {
    method: 'POST',
    adminToken,
  });
}

export async function recomputePageRank(adminToken: string): Promise<PageRankResponse> {
  return requestJson<PageRankResponse>('/ranking/pagerank', {
    method: 'POST',
    adminToken,
  });
}

export async function createDatabaseBackup(adminToken: string): Promise<BackupResponse> {
  return requestJson<BackupResponse>('/index/backup', {
    method: 'POST',
    adminToken,
  });
}

export async function fetchAuditLogs(adminToken: string, limit = 30): Promise<AuditLogEntry[]> {
  return requestJson<AuditLogEntry[]>(`/admin/audit?limit=${limit}`, { adminToken });
}

export async function fetchApiKeys(adminToken: string): Promise<ApiKeyInfo[]> {
  return requestJson<ApiKeyInfo[]>('/admin/keys', { adminToken });
}

export async function createApiKey(
  payload: {
    name: string;
    scopes: Array<'read' | 'crawl' | 'index' | 'admin'>;
    owner_id?: string;
  },
  adminToken: string,
): Promise<ApiKeyCreated> {
  return requestJson<ApiKeyCreated>('/admin/keys', {
    method: 'POST',
    body: JSON.stringify(payload),
    adminToken,
  });
}

export async function revokeApiKey(keyId: number, adminToken: string): Promise<void> {
  return requestJson<void>(`/admin/keys/${keyId}`, { method: 'DELETE', adminToken });
}

export function triggerBlobDownload(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export async function downloadSearchExportPost(
  payload: {
    q: string;
    format: 'json' | 'csv';
    mode?: string;
    vertical?: string;
    collection_id?: number;
    domain?: string;
    language?: string;
    date_from?: string;
    date_to?: string;
    sort?: string;
    safe_search?: string;
    max_per_domain?: number;
  },
  adminToken?: string,
): Promise<void> {
  const headers = new Headers({ 'Content-Type': 'application/json' });
  if (adminToken?.trim()) headers.set('X-Admin-Token', adminToken.trim());
  const resp = await fetch(`${getApiBase()}/export`, {
    method: 'POST',
    headers,
    body: JSON.stringify(payload),
  });
  if (!resp.ok) throw new ApiError(resp.status, `HTTP ${resp.status}`);
  triggerBlobDownload(await resp.blob(), `search-results.${payload.format}`);
}

export function buildExportUrl(params: {
  q: string;
  format: 'json' | 'csv';
  mode?: string;
  vertical?: string;
  collection_id?: number;
  domain?: string;
  language?: string;
  date_from?: string;
  date_to?: string;
  sort?: string;
  safe_search?: string;
  max_per_domain?: number;
}): string {
  const qs = new URLSearchParams();
  qs.set('q', params.q);
  qs.set('format', params.format);
  if (params.mode) qs.set('mode', params.mode);
  if (params.vertical && params.vertical !== 'all') qs.set('vertical', params.vertical);
  if (params.collection_id) qs.set('collection_id', String(params.collection_id));
  if (params.domain) qs.set('domain', params.domain);
  if (params.language) qs.set('language', params.language);
  if (params.date_from) qs.set('date_from', params.date_from);
  if (params.date_to) qs.set('date_to', params.date_to);
  if (params.sort) qs.set('sort', params.sort);
  if (params.safe_search) qs.set('safe_search', params.safe_search);
  if (params.max_per_domain && params.max_per_domain > 0) {
    qs.set('max_per_domain', String(params.max_per_domain));
  }
  return `${getApiBase()}/export?${qs.toString()}`;
}
