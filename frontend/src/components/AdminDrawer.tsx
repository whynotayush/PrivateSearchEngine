import { useCallback, useEffect, useRef, useState } from 'react';
import {
  Activity,
  Database,
  HardDriveDownload,
  Play,
  RefreshCw,
  ShieldAlert,
  Square,
  X,
} from 'lucide-react';
import {
  ApiError,
  createApiKey,
  createCrawlJob,
  createDatabaseBackup,
  fetchApiKeys,
  fetchAuditLogs,
  fetchStats,
  getCrawlJob,
  listCrawlJobs,
  rebuildIndex,
  recomputePageRank,
  reindexEmbeddings,
  revokeApiKey,
  stopCrawlJob,
  verifyIndex,
} from '../services/api';
import type {
  ApiKeyInfo,
  AuditLogEntry,
  CrawlJob,
  IndexVerifyResponse,
  StatsResponse,
} from '../types/search';
import { useFocusTrap } from '../hooks/useFocusTrap';

interface AdminDrawerProps {
  open: boolean;
  onClose: () => void;
  adminToken: string;
  onAdminTokenChange: (token: string) => void;
  onIndexChanged: () => void;
}

export function AdminDrawer({
  open,
  onClose,
  adminToken,
  onAdminTokenChange,
  onIndexChanged,
}: AdminDrawerProps) {
  const [seedUrlsText, setSeedUrlsText] = useState('');
  const [maxDepth, setMaxDepth] = useState(1);
  const [maxPages, setMaxPages] = useState(15);
  const [allowedDomainsText, setAllowedDomainsText] = useState('');
  const [blockedDomainsText, setBlockedDomainsText] = useState('');
  const [runImmediately, setRunImmediately] = useState(true);
  const [forceReindex, setForceReindex] = useState(false);

  const [stats, setStats] = useState<StatsResponse | null>(null);
  const [jobs, setJobs] = useState<CrawlJob[]>([]);
  const [auditLogs, setAuditLogs] = useState<AuditLogEntry[]>([]);
  const [apiKeys, setApiKeys] = useState<ApiKeyInfo[]>([]);
  const [newKeyName, setNewKeyName] = useState('');
  const [newKeyScope, setNewKeyScope] = useState<'read' | 'crawl' | 'index' | 'admin'>('crawl');
  const [mintedKey, setMintedKey] = useState<string | null>(null);
  const [selectedJob, setSelectedJob] = useState<CrawlJob | null>(null);
  const [verifyReport, setVerifyReport] = useState<IndexVerifyResponse | null>(null);
  const [feedback, setFeedback] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const closeBtnRef = useRef<HTMLButtonElement>(null);
  const dialogRef = useRef<HTMLDivElement>(null);
  const previousFocusRef = useRef<HTMLElement | null>(null);
  const onCloseRef = useRef(onClose);

  useFocusTrap(dialogRef, open);

  useEffect(() => {
    onCloseRef.current = onClose;
  }, [onClose]);

  const refreshStatsAndJobs = useCallback(async () => {
    try {
      const publicStats = await fetchStats();
      setStats(publicStats);
      if (adminToken.trim()) {
        const [jobList, logs, keys] = await Promise.all([
          listCrawlJobs(adminToken),
          fetchAuditLogs(adminToken, 25),
          fetchApiKeys(adminToken),
        ]);
        setJobs(jobList);
        setAuditLogs(logs);
        setApiKeys(keys);
      }
    } catch (err) {
      setError(
        err instanceof ApiError ? err.message : 'Unable to refresh crawler stats and job logs.',
      );
    }
  }, [adminToken]);

  const refreshRef = useRef(refreshStatsAndJobs);
  useEffect(() => {
    refreshRef.current = refreshStatsAndJobs;
  }, [refreshStatsAndJobs]);

  useEffect(() => {
    if (!open) return;
    previousFocusRef.current =
      document.activeElement instanceof HTMLElement ? document.activeElement : null;
    closeBtnRef.current?.focus();

    void refreshRef.current();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onCloseRef.current();
    };
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('keydown', onKey);
      previousFocusRef.current?.focus();
    };
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const hasActiveJob = jobs.some((j) => j.status === 'pending' || j.status === 'running');
    if (!hasActiveJob || !adminToken.trim()) return;
    const timer = window.setInterval(() => {
      void refreshRef.current();
    }, 2000);
    return () => {
      window.clearInterval(timer);
    };
  }, [open, jobs, adminToken]);

  if (!open) return null;

  const parseCsvOrLines = (raw: string) =>
    raw
      .split(/[\n,]+/)
      .map((item) => item.trim())
      .filter(Boolean);

  const handleLaunchCrawl = async (e: React.FormEvent) => {
    e.preventDefault();
    const seeds = parseCsvOrLines(seedUrlsText);
    if (seeds.length === 0) {
      setError('Enter at least one http(s) seed URL.');
      return;
    }
    setBusy(true);
    setError(null);
    setFeedback(null);
    try {
      const created = await createCrawlJob(
        {
          seed_urls: seeds,
          max_depth: maxDepth,
          max_pages: maxPages,
          allowed_domains: parseCsvOrLines(allowedDomainsText),
          blocked_domains: parseCsvOrLines(blockedDomainsText),
          run_immediately: runImmediately,
        },
        adminToken,
      );
      setSelectedJob(created);
      setFeedback(
        `Crawl job #${created.id} (${created.status}) — ${created.pages_indexed} page(s) indexed.`,
      );
      await refreshStatsAndJobs();
      onIndexChanged();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Failed to start crawl job.');
    } finally {
      setBusy(false);
    }
  };

  const handleStopJob = async (jobId: number) => {
    setError(null);
    try {
      const stopped = await stopCrawlJob(jobId, adminToken);
      setSelectedJob(stopped);
      setFeedback(`Stop requested for job #${jobId}.`);
      await refreshStatsAndJobs();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to stop job.');
    }
  };

  const handleRebuild = async () => {
    setBusy(true);
    setError(null);
    setFeedback(null);
    try {
      const res = await rebuildIndex(adminToken);
      setFeedback(
        `Index rebuilt: ${res.total_documents} docs, ${res.vocabulary_size} terms, FTS5=${res.fts5_documents}.`,
      );
      await refreshStatsAndJobs();
      onIndexChanged();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Index rebuild failed.');
    } finally {
      setBusy(false);
    }
  };

  const handleVerify = async () => {
    setBusy(true);
    setError(null);
    setFeedback(null);
    try {
      const report = await verifyIndex(adminToken);
      setVerifyReport(report);
      setFeedback(
        report.ok
          ? `Index integrity verified (${report.postings_count} postings, ${report.fts5_documents} FTS5 rows).`
          : `Integrity check found ${report.issues.length} issue(s).`,
      );
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Integrity verification failed.');
    } finally {
      setBusy(false);
    }
  };

  const handleRecomputePageRank = async () => {
    setBusy(true);
    setError(null);
    setFeedback(null);
    try {
      const res = await recomputePageRank(adminToken);
      setFeedback(
        `PageRank updated: ${res.documents} docs, ${res.edges} link(s), converged=${String(res.converged)} in ${res.iterations} iter(s).`,
      );
      onIndexChanged();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'PageRank computation failed.');
    } finally {
      setBusy(false);
    }
  };

  const handleCreateKey = async () => {
    const clean = newKeyName.trim();
    if (!clean) {
      setError('Enter a name for the scoped API key.');
      return;
    }
    setBusy(true);
    setError(null);
    setMintedKey(null);
    try {
      const created = await createApiKey({ name: clean, scopes: [newKeyScope] }, adminToken);
      setNewKeyName('');
      setMintedKey(created.plaintext_key);
      setFeedback(`Created scoped key '${created.name}' (${created.scopes.join(', ')}).`);
      await refreshStatsAndJobs();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to create API key.');
    } finally {
      setBusy(false);
    }
  };

  const handleRevokeKey = async (keyId: number) => {
    setError(null);
    try {
      await revokeApiKey(keyId, adminToken);
      setFeedback(`Revoked API key #${keyId}.`);
      await refreshStatsAndJobs();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to revoke API key.');
    }
  };

  const handleBackupDatabase = async () => {
    setBusy(true);
    setError(null);
    setFeedback(null);
    try {
      const res = await createDatabaseBackup(adminToken);
      setFeedback(
        `Backup saved: ${res.filename} (${res.size_bytes} bytes, sha256=${res.sha256.slice(0, 12)}…).`,
      );
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Database backup failed.');
    } finally {
      setBusy(false);
    }
  };

  const handleReindexEmbeddings = async () => {
    setBusy(true);
    setError(null);
    setFeedback(null);
    try {
      const res = await reindexEmbeddings(adminToken, forceReindex);
      setFeedback(
        `Embeddings updated: ${res.processed} computed, ${res.skipped_cached} cached (${res.model_name}).`,
      );
      await refreshStatsAndJobs();
      onIndexChanged();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Embedding reindex unavailable.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end bg-black/50"
      role="dialog"
      aria-modal="true"
      aria-labelledby="admin-drawer-title"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        ref={dialogRef}
        className="h-full w-full max-w-2xl overflow-y-auto border-l border-[var(--border)] bg-[var(--surface)] p-6 shadow-2xl"
      >
        <div className="flex items-center justify-between border-b border-[var(--border)] pb-3">
          <div className="flex items-center gap-2">
            <Activity className="h-5 w-5 text-[var(--accent)]" aria-hidden="true" />
            <h2 id="admin-drawer-title" className="text-lg font-semibold">
              Crawler &amp; Index Operations
            </h2>
          </div>
          <button
            ref={closeBtnRef}
            type="button"
            onClick={onClose}
            aria-label="Close operations drawer"
            className="rounded-lg p-1.5 text-[var(--fg-muted)] hover:bg-[var(--surface-muted)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
          >
            <X className="h-5 w-5" aria-hidden="true" />
          </button>
        </div>

        <div className="mt-4 space-y-5 text-sm">
          <label className="flex flex-col gap-1">
            <span className="text-xs font-medium text-[var(--fg-muted)]">
              Administrative API Token (X-Admin-Token)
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

          {stats && (
            <div className="grid grid-cols-2 gap-2 rounded-xl border border-[var(--border)] bg-[var(--surface-muted)] p-3 font-mono text-xs sm:grid-cols-4">
              <div>Docs: {stats.total_documents}</div>
              <div>FTS5: {stats.fts5_documents}</div>
              <div>Vocab: {stats.vocabulary_size}</div>
              <div>AvgDL: {stats.avg_doc_length}</div>
            </div>
          )}

          {feedback && (
            <p
              role="status"
              className="rounded-lg bg-emerald-500/15 px-3 py-2 text-xs text-emerald-700 dark:text-emerald-300"
            >
              {feedback}
            </p>
          )}
          {error && (
            <p
              role="alert"
              className="rounded-lg bg-red-500/15 px-3 py-2 text-xs text-red-700 dark:text-red-300"
            >
              {error}
            </p>
          )}

          <form
            onSubmit={handleLaunchCrawl}
            className="space-y-3 rounded-xl border border-[var(--border)] p-4"
          >
            <h3 className="text-sm font-semibold">Launch Responsible Crawl Job</h3>
            <label className="flex flex-col gap-1 text-xs">
              <span className="font-medium text-[var(--fg-muted)]">
                Permitted Public Seed URLs (one per line)
              </span>
              <textarea
                rows={3}
                value={seedUrlsText}
                onChange={(e) => setSeedUrlsText(e.target.value)}
                placeholder="https://example.org/"
                className="rounded-lg border border-[var(--border)] bg-[var(--bg)] p-2.5 font-mono text-xs"
              />
            </label>

            <div className="grid grid-cols-2 gap-3 text-xs">
              <label className="flex flex-col gap-1">
                <span className="font-medium text-[var(--fg-muted)]">Max Depth</span>
                <input
                  type="number"
                  min={0}
                  max={5}
                  value={maxDepth}
                  onChange={(e) => setMaxDepth(Number(e.target.value))}
                  className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5"
                />
              </label>
              <label className="flex flex-col gap-1">
                <span className="font-medium text-[var(--fg-muted)]">Max Pages</span>
                <input
                  type="number"
                  min={1}
                  max={500}
                  value={maxPages}
                  onChange={(e) => setMaxPages(Number(e.target.value))}
                  className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5"
                />
              </label>
              <label className="flex flex-col gap-1">
                <span className="font-medium text-[var(--fg-muted)]">
                  Allowed Domains (optional CSV)
                </span>
                <input
                  type="text"
                  value={allowedDomainsText}
                  onChange={(e) => setAllowedDomainsText(e.target.value)}
                  placeholder="example.org"
                  className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5 font-mono"
                />
              </label>
              <label className="flex flex-col gap-1">
                <span className="font-medium text-[var(--fg-muted)]">
                  Blocked Domains (optional CSV)
                </span>
                <input
                  type="text"
                  value={blockedDomainsText}
                  onChange={(e) => setBlockedDomainsText(e.target.value)}
                  placeholder="ads.example.org"
                  className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5 font-mono"
                />
              </label>
            </div>

            <label className="flex items-center gap-2 text-xs text-[var(--fg-muted)]">
              <input
                type="checkbox"
                checked={runImmediately}
                onChange={(e) => setRunImmediately(e.target.checked)}
              />
              Wait for crawl completion before returning (for small seed runs)
            </label>

            <button
              type="submit"
              disabled={busy}
              className="inline-flex items-center gap-1.5 rounded-xl bg-[var(--accent)] px-4 py-2 text-xs font-medium text-[var(--accent-fg)] disabled:opacity-50"
            >
              <Play className="h-3.5 w-3.5" aria-hidden="true" />
              {busy ? 'Running…' : 'Start Crawl Job'}
            </button>
          </form>

          <div className="space-y-3 rounded-xl border border-[var(--border)] p-4">
            <h3 className="text-sm font-semibold">Index Maintenance</h3>
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                disabled={busy}
                onClick={() => void handleRebuild()}
                className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--border)] px-3 py-1.5 text-xs font-medium hover:bg-[var(--surface-muted)]"
              >
                <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                Rebuild Index
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => void handleVerify()}
                className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--border)] px-3 py-1.5 text-xs font-medium hover:bg-[var(--surface-muted)]"
              >
                <Database className="h-3.5 w-3.5" aria-hidden="true" />
                Verify Integrity
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => void handleReindexEmbeddings()}
                className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--border)] px-3 py-1.5 text-xs font-medium hover:bg-[var(--surface-muted)]"
              >
                <ShieldAlert className="h-3.5 w-3.5" aria-hidden="true" />
                Reindex Embeddings
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => void handleRecomputePageRank()}
                className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--border)] px-3 py-1.5 text-xs font-medium hover:bg-[var(--surface-muted)]"
              >
                <Activity className="h-3.5 w-3.5" aria-hidden="true" />
                Compute PageRank
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => void handleBackupDatabase()}
                className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--border)] px-3 py-1.5 text-xs font-medium hover:bg-[var(--surface-muted)]"
              >
                <HardDriveDownload className="h-3.5 w-3.5" aria-hidden="true" />
                Backup Database
              </button>
            </div>

            <label className="flex items-center gap-2 text-xs text-[var(--fg-muted)]">
              <input
                type="checkbox"
                checked={forceReindex}
                onChange={(e) => setForceReindex(e.target.checked)}
              />
              Force recompute all cached embedding vectors
            </label>

            {verifyReport && (
              <div className="rounded-lg bg-[var(--surface-muted)] p-3 font-mono text-xs">
                <div>Status: {verifyReport.ok ? 'HEALTHY' : 'ISSUES DETECTED'}</div>
                <div>
                  Docs={verifyReport.total_documents} · Postings={verifyReport.postings_count} ·
                  FTS5={verifyReport.fts5_documents}
                </div>
                {verifyReport.issues.length > 0 && (
                  <ul className="mt-1 list-disc pl-4 text-red-600 dark:text-red-400">
                    {verifyReport.issues.map((issue) => (
                      <li key={issue}>{issue}</li>
                    ))}
                  </ul>
                )}
              </div>
            )}
          </div>

          <div className="space-y-2 rounded-xl border border-[var(--border)] p-4">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-semibold">Recent Crawl Jobs</h3>
              <button
                type="button"
                onClick={() => void refreshStatsAndJobs()}
                className="text-xs text-[var(--accent)] hover:underline"
              >
                Refresh
              </button>
            </div>
            {jobs.length === 0 ? (
              <p className="text-xs text-[var(--fg-muted)]">
                Provide admin token and run a crawl job to inspect job logs.
              </p>
            ) : (
              <ul className="space-y-2">
                {jobs.map((job) => (
                  <li
                    key={job.id}
                    className="flex items-center justify-between gap-2 rounded-lg border border-[var(--border)] px-3 py-2 text-xs"
                  >
                    <div className="min-w-0">
                      <div className="font-mono font-medium">
                        #{job.id} · {job.status} · {job.pages_indexed}/{job.pages_crawled} indexed
                      </div>
                      <div className="truncate font-mono text-[11px] text-[var(--fg-muted)]">
                        {job.seed_urls.join(', ')}
                      </div>
                    </div>
                    <div className="flex shrink-0 items-center gap-2">
                      <button
                        type="button"
                        onClick={async () => {
                          try {
                            setSelectedJob(await getCrawlJob(job.id, adminToken));
                          } catch (err) {
                            setError(err instanceof Error ? err.message : 'Unable to fetch job.');
                          }
                        }}
                        className="rounded border border-[var(--border)] px-2 py-1 hover:bg-[var(--surface-muted)]"
                      >
                        Details
                      </button>
                      {(job.status === 'running' || job.status === 'pending') && (
                        <button
                          type="button"
                          onClick={() => void handleStopJob(job.id)}
                          className="inline-flex items-center gap-1 rounded border border-red-400 px-2 py-1 text-red-600 hover:bg-red-500/10 dark:text-red-400"
                        >
                          <Square className="h-3 w-3" aria-hidden="true" />
                          Stop
                        </button>
                      )}
                    </div>
                  </li>
                ))}
              </ul>
            )}

            {selectedJob && selectedJob.attempts.length > 0 && (
              <div className="mt-3 max-h-48 overflow-y-auto rounded-lg bg-[var(--surface-muted)] p-2.5 font-mono text-[11px]">
                <div className="mb-1 font-semibold">
                  Job #{selectedJob.id} Attempts ({selectedJob.attempts.length})
                </div>
                {selectedJob.attempts.map((a) => (
                  <div key={a.id} className="truncate py-0.5">
                    [{a.status}] {a.http_status ?? '-'} {a.normalized_url}{' '}
                    {a.error_message ? `— ${a.error_message}` : ''}
                  </div>
                ))}
              </div>
            )}
          </div>

          <div className="space-y-2 rounded-xl border border-[var(--border)] p-4">
            <h3 className="text-sm font-semibold">API Keys (RBAC)</h3>
            <div className="flex flex-wrap gap-2 text-xs">
              <input
                type="text"
                value={newKeyName}
                onChange={(e) => setNewKeyName(e.target.value)}
                placeholder="Key label (e.g. ci-crawler)"
                className="min-w-0 flex-1 rounded-lg border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5"
              />
              <select
                aria-label="API key scope"
                value={newKeyScope}
                onChange={(e) =>
                  setNewKeyScope(e.target.value as 'read' | 'crawl' | 'index' | 'admin')
                }
                className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-2 py-1.5"
              >
                <option value="read">read</option>
                <option value="crawl">crawl</option>
                <option value="index">index</option>
                <option value="admin">admin</option>
              </select>
              <button
                type="button"
                disabled={busy}
                onClick={() => void handleCreateKey()}
                className="rounded-lg border border-[var(--border)] px-3 py-1.5 font-medium hover:bg-[var(--surface-muted)]"
              >
                Create Key
              </button>
            </div>
            {mintedKey && (
              <div className="break-all rounded-lg bg-amber-500/15 px-3 py-2 font-mono text-[11px] text-amber-900 dark:text-amber-200">
                Shown once — store safely: {mintedKey}
              </div>
            )}
            {apiKeys.length > 0 && (
              <ul className="space-y-1.5 font-mono text-[11px]">
                {apiKeys.map((k) => (
                  <li
                    key={k.id}
                    className="flex items-center justify-between gap-2 rounded-lg border border-[var(--border)] px-2.5 py-1.5"
                  >
                    <span className="truncate">
                      {k.name} ({k.key_prefix}…) [{k.scopes.join(',')}] ·{' '}
                      {k.is_active ? 'active' : 'revoked'}
                    </span>
                    {k.is_active && (
                      <button
                        type="button"
                        onClick={() => void handleRevokeKey(k.id)}
                        className="shrink-0 rounded border border-red-400 px-2 py-0.5 text-red-600 dark:text-red-400"
                      >
                        Revoke
                      </button>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </div>

          <div className="space-y-2 rounded-xl border border-[var(--border)] p-4">
            <h3 className="text-sm font-semibold">Admin Audit Log</h3>
            {auditLogs.length === 0 ? (
              <p className="text-xs text-[var(--fg-muted)]">
                Provide admin token and click Refresh to inspect immutable mutation events.
              </p>
            ) : (
              <div className="max-h-48 overflow-y-auto rounded-lg bg-[var(--surface-muted)] p-2.5 font-mono text-[11px]">
                {auditLogs.map((entry) => (
                  <div key={entry.id} className="truncate py-0.5">
                    [{entry.action}] {entry.target} · {entry.actor_fingerprint} · {entry.detail}
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
