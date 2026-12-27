import { useEffect, useState } from 'react';
import { Trash2 } from 'lucide-react';
import {
  ApiError,
  clearServerHistory,
  getServerOrigin,
  setServerOrigin,
  updateSettings,
} from '../services/api';
import type {
  ApplicationSettings,
  RerankerMode,
  SafeSearchMode,
  SearchMode,
} from '../types/search';
import { ModalShell } from './ModalShell';

interface SettingsModalProps {
  open: boolean;
  onClose: () => void;
  settings: ApplicationSettings | null;
  onSettingsUpdated: (next: ApplicationSettings) => void;
  adminToken: string;
  onAdminTokenChange: (token: string) => void;
  onClearLocalHistory: () => void;
  onLocalPreferencesReset: () => void;
}

export function SettingsModal({
  open,
  onClose,
  settings,
  onSettingsUpdated,
  adminToken,
  onAdminTokenChange,
  onClearLocalHistory,
  onLocalPreferencesReset,
}: SettingsModalProps) {
  const [defaultMode, setDefaultMode] = useState<SearchMode>(
    settings?.default_search_mode ?? 'keyword',
  );
  const [pageSize, setPageSize] = useState(settings?.default_page_size ?? 10);
  const [maxPageSize, setMaxPageSize] = useState(settings?.max_page_size ?? 50);
  const [bm25K1, setBm25K1] = useState(settings?.bm25_k1 ?? 1.2);
  const [bm25B, setBm25B] = useState(settings?.bm25_b ?? 0.75);
  const [rrfK, setRrfK] = useState(settings?.rrf_k ?? 60);
  const [keywordWeight, setKeywordWeight] = useState(settings?.keyword_weight ?? 0.65);
  const [semanticWeight, setSemanticWeight] = useState(settings?.semantic_weight ?? 0.35);
  const [freshnessWeight, setFreshnessWeight] = useState(settings?.freshness_weight ?? 0.1);
  const [pagerankWeight, setPagerankWeight] = useState(settings?.pagerank_weight ?? 0.15);
  const [anchorWeight, setAnchorWeight] = useState(settings?.anchor_weight ?? 0.25);
  const [rerankerMode, setRerankerMode] = useState<RerankerMode>(settings?.reranker_mode ?? 'none');
  const [rerankerTopK, setRerankerTopK] = useState(settings?.reranker_top_k ?? 20);
  const [embeddingsEnabled, setEmbeddingsEnabled] = useState(settings?.embeddings_enabled ?? false);
  const [embeddingModelName, setEmbeddingModelName] = useState(
    settings?.embedding_model_name ?? 'BAAI/bge-small-en-v1.5',
  );
  const [safeSearch, setSafeSearch] = useState<SafeSearchMode>(
    settings?.safe_search_mode ?? 'moderate',
  );
  const [retentionDays, setRetentionDays] = useState(settings?.history_retention_days ?? 30);
  const [storeSearchHistory, setStoreSearchHistory] = useState(
    settings?.store_search_history ?? false,
  );
  const [offlineCacheEnabled, setOfflineCacheEnabled] = useState(
    settings?.offline_cache_enabled ?? false,
  );
  const [clusteringEnabled, setClusteringEnabled] = useState(settings?.clustering_enabled ?? true);
  const [prfEnabled, setPrfEnabled] = useState(settings?.prf_enabled ?? false);
  const [federationEnabled, setFederationEnabled] = useState(settings?.federation_enabled ?? false);
  const [allowExtImages, setAllowExtImages] = useState(
    settings?.allow_external_image_previews ?? false,
  );
  const [otelEnabled, setOtelEnabled] = useState(settings?.otel_enabled ?? false);
  const [serverUrl, setServerUrl] = useState(() => getServerOrigin());

  const [statusMessage, setStatusMessage] = useState<string | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [offlineCacheCount, setOfflineCacheCount] = useState<number | null>(null);

  useEffect(() => {
    if (!open) return;
    if (typeof window !== 'undefined' && 'caches' in window) {
      void window.caches
        .open('pse-search-v8')
        .then((cache) => cache.keys())
        .then((keys) => setOfflineCacheCount(keys.length))
        .catch(() => setOfflineCacheCount(null));
    }
  }, [open]);

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setStatusMessage(null);
    setErrorMessage(null);
    if (pageSize > maxPageSize) {
      setErrorMessage('Results Per Page cannot exceed Max Page Size.');
      return;
    }
    try {
      setServerOrigin(serverUrl);
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : 'Invalid server URL.');
      return;
    }
    setSaving(true);
    try {
      const updated = await updateSettings(
        {
          default_search_mode: defaultMode,
          default_page_size: pageSize,
          max_page_size: maxPageSize,
          bm25_k1: bm25K1,
          bm25_b: bm25B,
          rrf_k: rrfK,
          keyword_weight: keywordWeight,
          semantic_weight: semanticWeight,
          freshness_weight: freshnessWeight,
          pagerank_weight: pagerankWeight,
          anchor_weight: anchorWeight,
          reranker_mode: rerankerMode,
          reranker_top_k: rerankerTopK,
          embeddings_enabled: embeddingsEnabled,
          embedding_model_name: embeddingModelName.trim() || 'BAAI/bge-small-en-v1.5',
          safe_search_mode: safeSearch,
          history_retention_days: retentionDays,
          store_search_history: storeSearchHistory,
          offline_cache_enabled: offlineCacheEnabled,
          clustering_enabled: clusteringEnabled,
          prf_enabled: prfEnabled,
          federation_enabled: federationEnabled,
          allow_external_image_previews: allowExtImages,
          otel_enabled: otelEnabled,
        },
        adminToken,
      );
      onSettingsUpdated(updated);
      if (typeof navigator !== 'undefined' && navigator.serviceWorker?.controller) {
        navigator.serviceWorker.controller.postMessage({
          type: 'SET_OFFLINE_CACHE',
          enabled: Boolean(updated.offline_cache_enabled),
        });
      }
      setStatusMessage('Settings saved to backend configuration.');
    } catch (err) {
      const msg =
        err instanceof ApiError ? err.message : 'Unable to save settings. Check admin token.';
      setErrorMessage(msg);
    } finally {
      setSaving(false);
    }
  };

  const handleClearOfflineCache = async () => {
    setStatusMessage(null);
    setErrorMessage(null);
    if (typeof window === 'undefined' || !('caches' in window)) {
      setStatusMessage('Offline cache API is unavailable in this environment.');
      return;
    }
    try {
      await window.caches.delete('pse-search-v8');
      await window.caches.delete('pse-search-v7');
      await window.caches.delete('pse-search-v6');
      if (navigator.serviceWorker?.controller) {
        navigator.serviceWorker.controller.postMessage({ type: 'CLEAR_SEARCH_CACHE' });
      }
      setOfflineCacheCount(0);
      setStatusMessage('Cleared offline cached search results.');
    } catch {
      setErrorMessage('Failed to clear offline cache.');
    }
  };

  const handleClearServer = async () => {
    setStatusMessage(null);
    setErrorMessage(null);
    try {
      const res = await clearServerHistory(adminToken);
      setStatusMessage(`Cleared ${res.deleted_count} server search history record(s).`);
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : 'Failed to clear server history.');
    }
  };

  return (
    <ModalShell
      open={open}
      onClose={onClose}
      titleId="settings-modal-title"
      title="Search & Privacy Settings"
      closeLabel="Close settings"
      maxWidthClass="max-w-xl"
    >
      <form onSubmit={handleSave} className="mt-4 space-y-4 text-sm">
        <fieldset className="space-y-2 rounded-xl border border-[var(--border)] p-3.5 text-xs">
          <legend className="px-1 font-semibold">Privacy &amp; Caching Defaults</legend>
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={storeSearchHistory}
              onChange={(e) => setStoreSearchHistory(e.target.checked)}
            />
            Opt in to storing search history on the server (disabled by default)
          </label>
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={offlineCacheEnabled}
              onChange={(e) => setOfflineCacheEnabled(e.target.checked)}
            />
            Allow PWA service worker to cache non-private search responses offline
          </label>
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={allowExtImages}
              onChange={(e) => setAllowExtImages(e.target.checked)}
            />
            Auto-load external image previews (off by default to prevent IP leakage)
          </label>
        </fieldset>

        <fieldset className="space-y-2 rounded-xl border border-[var(--border)] p-3.5 text-xs">
          <legend className="px-1 font-semibold">IR &amp; Platform Features</legend>
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={clusteringEnabled}
              onChange={(e) => setClusteringEnabled(e.target.checked)}
            />
            Cluster near-duplicate / syndicated results
          </label>
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={prfEnabled}
              onChange={(e) => setPrfEnabled(e.target.checked)}
            />
            Enable local Rocchio pseudo-relevance feedback chips (PRF)
          </label>
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={federationEnabled}
              onChange={(e) => setFederationEnabled(e.target.checked)}
            />
            Allow opt-in signed federation peer queries
          </label>
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={otelEnabled}
              onChange={(e) => setOtelEnabled(e.target.checked)}
            />
            Emit zero-PII OpenTelemetry spans (requires SDK extra)
          </label>
        </fieldset>

        <label className="flex flex-col gap-1">
          <span className="text-xs font-medium text-[var(--fg-muted)]">
            Self-Hosted Server URL (optional override for APK/Desktop)
          </span>
          <input
            type="url"
            value={serverUrl}
            onChange={(e) => setServerUrl(e.target.value)}
            placeholder="Leave empty for same-origin, or https://search.example.org"
            className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-3 py-2 font-mono text-xs"
          />
        </label>

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <label className="flex flex-col gap-1">
            <span className="text-xs font-medium text-[var(--fg-muted)]">Default Mode</span>
            <select
              value={defaultMode}
              onChange={(e) => setDefaultMode(e.target.value as SearchMode)}
              className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-3 py-2 text-sm"
            >
              <option value="keyword">Keyword (BM25)</option>
              <option value="hybrid">Hybrid (RRF)</option>
              <option value="semantic">Semantic</option>
            </select>
          </label>

          <label className="flex flex-col gap-1">
            <span className="text-xs font-medium text-[var(--fg-muted)]">Results Per Page</span>
            <input
              type="number"
              min={1}
              max={50}
              value={pageSize}
              onChange={(e) => setPageSize(Number(e.target.value))}
              className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-3 py-2 text-sm"
            />
          </label>

          <label className="flex flex-col gap-1">
            <span className="text-xs font-medium text-[var(--fg-muted)]">BM25 k1</span>
            <input
              type="number"
              step="0.05"
              min={0}
              max={5}
              value={bm25K1}
              onChange={(e) => setBm25K1(Number(e.target.value))}
              className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-3 py-2 text-sm"
            />
          </label>

          <label className="flex flex-col gap-1">
            <span className="text-xs font-medium text-[var(--fg-muted)]">BM25 b</span>
            <input
              type="number"
              step="0.05"
              min={0}
              max={1}
              value={bm25B}
              onChange={(e) => setBm25B(Number(e.target.value))}
              className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-3 py-2 text-sm"
            />
          </label>

          <label className="flex flex-col gap-1">
            <span className="text-xs font-medium text-[var(--fg-muted)]">RRF Constant (k)</span>
            <input
              type="number"
              min={1}
              max={500}
              value={rrfK}
              onChange={(e) => setRrfK(Number(e.target.value))}
              className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-3 py-2 text-sm"
            />
          </label>

          <label className="flex flex-col gap-1">
            <span className="text-xs font-medium text-[var(--fg-muted)]">Safe Search</span>
            <select
              value={safeSearch}
              onChange={(e) => setSafeSearch(e.target.value as SafeSearchMode)}
              className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-3 py-2 text-sm"
            >
              <option value="off">Off</option>
              <option value="moderate">Moderate</option>
              <option value="strict">Strict</option>
            </select>
          </label>

          <label className="flex flex-col gap-1">
            <span className="text-xs font-medium text-[var(--fg-muted)]">Max Page Size</span>
            <input
              type="number"
              min={5}
              max={100}
              value={maxPageSize}
              onChange={(e) => setMaxPageSize(Number(e.target.value))}
              className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-3 py-2 text-sm"
            />
          </label>

          <label className="flex flex-col gap-1">
            <span className="text-xs font-medium text-[var(--fg-muted)]">Keyword Weight</span>
            <input
              type="number"
              step="0.05"
              min={0}
              max={1}
              value={keywordWeight}
              onChange={(e) => setKeywordWeight(Number(e.target.value))}
              className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-3 py-2 text-sm"
            />
          </label>

          <label className="flex flex-col gap-1">
            <span className="text-xs font-medium text-[var(--fg-muted)]">Semantic Weight</span>
            <input
              type="number"
              step="0.05"
              min={0}
              max={1}
              value={semanticWeight}
              onChange={(e) => setSemanticWeight(Number(e.target.value))}
              className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-3 py-2 text-sm"
            />
          </label>

          <label className="flex flex-col gap-1">
            <span className="text-xs font-medium text-[var(--fg-muted)]">Freshness Weight</span>
            <input
              type="number"
              step="0.05"
              min={0}
              max={1}
              value={freshnessWeight}
              onChange={(e) => setFreshnessWeight(Number(e.target.value))}
              className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-3 py-2 text-sm"
            />
          </label>

          <label className="flex flex-col gap-1">
            <span className="text-xs font-medium text-[var(--fg-muted)]">PageRank Weight</span>
            <input
              type="number"
              step="0.05"
              min={0}
              max={2}
              value={pagerankWeight}
              onChange={(e) => setPagerankWeight(Number(e.target.value))}
              className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-3 py-2 text-sm"
            />
          </label>

          <label className="flex flex-col gap-1">
            <span className="text-xs font-medium text-[var(--fg-muted)]">Anchor Weight</span>
            <input
              type="number"
              step="0.05"
              min={0}
              max={2}
              value={anchorWeight}
              onChange={(e) => setAnchorWeight(Number(e.target.value))}
              className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-3 py-2 text-sm"
            />
          </label>

          <label className="flex flex-col gap-1">
            <span className="text-xs font-medium text-[var(--fg-muted)]">Reranker Mode</span>
            <select
              value={rerankerMode}
              onChange={(e) => setRerankerMode(e.target.value as RerankerMode)}
              className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-3 py-2 text-sm"
            >
              <option value="none">None</option>
              <option value="proximity">Term Proximity</option>
              <option value="onnx_cross_encoder">ONNX Cross-Encoder</option>
            </select>
          </label>

          <label className="flex flex-col gap-1">
            <span className="text-xs font-medium text-[var(--fg-muted)]">Reranker Top-K</span>
            <input
              type="number"
              min={2}
              max={100}
              value={rerankerTopK}
              onChange={(e) => setRerankerTopK(Number(e.target.value))}
              className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-3 py-2 text-sm"
            />
          </label>
        </div>

        <fieldset className="space-y-3 rounded-xl border border-[var(--border)] p-3.5">
          <legend className="px-1 text-xs font-semibold">Local Semantic Embeddings</legend>
          <label className="flex items-center gap-2 text-xs font-medium">
            <input
              type="checkbox"
              checked={embeddingsEnabled}
              onChange={(e) => setEmbeddingsEnabled(e.target.checked)}
            />
            Enable optional local semantic embeddings
          </label>
          <label className="flex flex-col gap-1">
            <span className="text-xs font-medium text-[var(--fg-muted)]">Embedding Model Name</span>
            <input
              type="text"
              value={embeddingModelName}
              onChange={(e) => setEmbeddingModelName(e.target.value)}
              placeholder="BAAI/bge-small-en-v1.5"
              className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-3 py-2 font-mono text-xs"
            />
          </label>
        </fieldset>

        <label className="flex flex-col gap-1">
          <span className="text-xs font-medium text-[var(--fg-muted)]">
            History Retention (Days, 0 clears on read)
          </span>
          <input
            type="number"
            min={0}
            max={3650}
            value={retentionDays}
            onChange={(e) => setRetentionDays(Number(e.target.value))}
            className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-3 py-2 text-sm"
          />
        </label>

        <label className="flex flex-col gap-1">
          <span className="text-xs font-medium text-[var(--fg-muted)]">
            Admin Token (required to persist backend settings)
          </span>
          <input
            type="password"
            value={adminToken}
            onChange={(e) => onAdminTokenChange(e.target.value)}
            placeholder="Enter PSE_ADMIN_API_KEY"
            autoComplete="off"
            className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-3 py-2 font-mono text-xs"
          />
        </label>

        {statusMessage && (
          <p
            role="status"
            className="rounded-lg bg-emerald-500/15 px-3 py-2 text-xs text-emerald-700 dark:text-emerald-300"
          >
            {statusMessage}
          </p>
        )}
        {errorMessage && (
          <p
            role="alert"
            className="rounded-lg bg-red-500/15 px-3 py-2 text-xs text-red-700 dark:text-red-300"
          >
            {errorMessage}
          </p>
        )}

        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border)] pt-3">
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              onClick={() => {
                onClearLocalHistory();
                setStatusMessage('Cleared browser local search history.');
              }}
              className="inline-flex items-center gap-1 rounded-lg border border-[var(--border)] px-3 py-1.5 text-xs hover:bg-[var(--surface-muted)]"
            >
              <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
              Clear Browser History
            </button>
            <button
              type="button"
              onClick={() => void handleClearServer()}
              className="rounded-lg border border-[var(--border)] px-3 py-1.5 text-xs hover:bg-[var(--surface-muted)]"
            >
              Clear Server History
            </button>
            <button
              type="button"
              onClick={() => void handleClearOfflineCache()}
              className="rounded-lg border border-[var(--border)] px-3 py-1.5 text-xs hover:bg-[var(--surface-muted)]"
            >
              Clear Offline Cache
              {offlineCacheCount !== null ? ` (${offlineCacheCount})` : ''}
            </button>
            <button
              type="button"
              onClick={() => {
                onLocalPreferencesReset();
                setStatusMessage('Reset active filters.');
              }}
              className="rounded-lg border border-[var(--border)] px-3 py-1.5 text-xs hover:bg-[var(--surface-muted)]"
            >
              Reset Filters
            </button>
          </div>
          <button
            type="submit"
            disabled={saving}
            className="rounded-xl bg-[var(--accent)] px-4 py-2 text-xs font-medium text-[var(--accent-fg)] disabled:opacity-50"
          >
            {saving ? 'Saving…' : 'Save Settings'}
          </button>
        </div>
      </form>
    </ModalShell>
  );
}
