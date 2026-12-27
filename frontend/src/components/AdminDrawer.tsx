import { useCallback, useEffect, useRef, useState } from 'react';
import {
  Activity,
  Database,
  HardDriveDownload,
  Pause,
  Play,
  RefreshCw,
  RotateCw,
  ShieldAlert,
  Square,
} from 'lucide-react';
import {
  ApiError,
  createApiKey,
  createCrawlJob,
  createDatabaseBackup,
  createFederationPeer,
  deleteFederationPeer,
  fetchApiKeys,
  fetchAuditLogs,
  fetchBackups,
  fetchFederationPeers,
  fetchPrometheusMetrics,
  fetchQueueSnapshot,
  fetchSchedulerSnapshot,
  fetchStats,
  fetchTelemetry,
  fetchWorkers,
  getCrawlJob,
  listCrawlJobs,
  pauseCrawlJob,
  pingFederationPeer,
  rebuildIndex,
  recomputePageRank,
  reindexEmbeddings,
  resumeCrawlJob,
  retryDeadLetters,
  revokeApiKey,
  rotateApiKey,
  runSchedulerTick,
  stopCrawlJob,
  verifyBackup,
  verifyIndex,
} from '../services/api';
import type {
  ApiKeyInfo,
  AuditLogEntry,
  BackupResponse,
  CrawlJob,
  FederationPeer,
  IndexVerifyResponse,
  QueueSnapshot,
  SchedulerSnapshot,
  StatsResponse,
  TelemetrySnapshot,
  WorkerHeartbeat,
} from '../types/search';
import {
  FederationPanel,
  QueueItemsPanel,
  SchedulerPanel,
  TelemetryMetricsPanel,
} from './admin/OpsPanels';
import { ModalShell } from './ModalShell';

type ScopeName = 'read' | 'crawl' | 'index' | 'admin';
const ALL_SCOPES: ScopeName[] = ['read', 'crawl', 'index', 'admin'];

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
  const [runImmediately, setRunImmediately] = useState(false);
  const [forceReindex, setForceReindex] = useState(false);

  const [stats, setStats] = useState<StatsResponse | null>(null);
  const [jobs, setJobs] = useState<CrawlJob[]>([]);
  const [queueSnap, setQueueSnap] = useState<QueueSnapshot | null>(null);
  const [workers, setWorkers] = useState<WorkerHeartbeat[]>([]);
  const [backups, setBackups] = useState<BackupResponse[]>([]);
  const [auditLogs, setAuditLogs] = useState<AuditLogEntry[]>([]);
  const [apiKeys, setApiKeys] = useState<ApiKeyInfo[]>([]);
  const [scheduler, setScheduler] = useState<SchedulerSnapshot | null>(null);
  const [peers, setPeers] = useState<FederationPeer[]>([]);
  const [telemetry, setTelemetry] = useState<TelemetrySnapshot | null>(null);
  const [metricsText, setMetricsText] = useState<string | null>(null);

  const [newKeyName, setNewKeyName] = useState('');
  const [newKeyScopes, setNewKeyScopes] = useState<ScopeName[]>(['crawl']);
  const [mintedKey, setMintedKey] = useState<string | null>(null);
  const [selectedJob, setSelectedJob] = useState<CrawlJob | null>(null);
  const [verifyReport, setVerifyReport] = useState<IndexVerifyResponse | null>(null);
  const [feedback, setFeedback] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const handleClose = useCallback(() => {
    setMintedKey(null);
    onClose();
  }, [onClose]);

  const handleTokenChange = useCallback(
    (next: string) => {
      setMintedKey(null);
      if (!next.trim()) {
        setJobs([]);
        setAuditLogs([]);
        setApiKeys([]);
        setQueueSnap(null);
        setWorkers([]);
        setBackups([]);
        setScheduler(null);
        setPeers([]);
        setTelemetry(null);
        setMetricsText(null);
        setSelectedJob(null);
      }
      onAdminTokenChange(next);
    },
    [onAdminTokenChange],
  );

  // Promise.allSettled ensures a partial 403 (e.g. crawl-only key) never breaks the entire drawer
  const refreshStatsAndJobs = useCallback(async () => {
    try {
      const publicStats = await fetchStats(adminToken);
      setStats(publicStats);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to fetch corpus stats.');
    }
    if (!adminToken.trim()) return;
    const settled = await Promise.allSettled([
      listCrawlJobs(adminToken),
      fetchAuditLogs(adminToken, 25),
      fetchApiKeys(adminToken),
      fetchQueueSnapshot(adminToken),
      fetchWorkers(adminToken),
      fetchBackups(adminToken),
      fetchSchedulerSnapshot(adminToken),
      fetchFederationPeers(adminToken),
      fetchTelemetry(adminToken),
    ]);
    if (settled[0].status === 'fulfilled') setJobs(settled[0].value);
    if (settled[1].status === 'fulfilled') setAuditLogs(settled[1].value);
    if (settled[2].status === 'fulfilled') setApiKeys(settled[2].value);
    if (settled[3].status === 'fulfilled') setQueueSnap(settled[3].value);
    if (settled[4].status === 'fulfilled') setWorkers(settled[4].value);
    if (settled[5].status === 'fulfilled') setBackups(settled[5].value);
    if (settled[6].status === 'fulfilled') setScheduler(settled[6].value);
    if (settled[7].status === 'fulfilled') setPeers(settled[7].value);
    if (settled[8].status === 'fulfilled') setTelemetry(settled[8].value);
  }, [adminToken]);

  const refreshRef = useRef(refreshStatsAndJobs);
  useEffect(() => {
    refreshRef.current = refreshStatsAndJobs;
  }, [refreshStatsAndJobs]);

  useEffect(() => {
    if (!open) return;
    void refreshRef.current();
  }, [open]);

  // 15s polling interval stays comfortably inside admin rate limits when jobs are active
  useEffect(() => {
    if (!open || !adminToken.trim()) return;
    const hasActiveJob = jobs.some(
      (j) =>
        j.status === 'pending' ||
        j.status === 'queued' ||
        j.status === 'running' ||
        j.status === 'cancellation_requested',
    );
    if (!hasActiveJob) return;
    const timer = window.setInterval(() => {
      void refreshRef.current();
    }, 15_000);
    return () => {
      window.clearInterval(timer);
    };
  }, [open, jobs, adminToken]);

  const parseSeedLines = (raw: string) =>
    raw
      .split(/\n+/)
      .map((item) => item.trim())
      .filter(Boolean);

  const parseDomains = (raw: string) =>
    raw
      .split(/[\n,]+/)
      .map((item) => item.trim())
      .filter(Boolean);

  const toggleScope = (scope: ScopeName) => {
    setNewKeyScopes((prev) =>
      prev.includes(scope)
        ? prev.length > 1
          ? prev.filter((s) => s !== scope)
          : prev
        : [...prev, scope],
    );
  };

  const handleLaunchCrawl = async (e: React.FormEvent) => {
    e.preventDefault();
    const seeds = parseSeedLines(seedUrlsText);
    if (seeds.length === 0) {
      setError('Enter at least one http(s) seed URL (one per line).');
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
          allowed_domains: parseDomains(allowedDomainsText),
          blocked_domains: parseDomains(blockedDomainsText),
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

  const handleJobControl = async (jobId: number, action: 'pause' | 'resume' | 'stop') => {
    setError(null);
    try {
      const updated =
        action === 'pause'
          ? await pauseCrawlJob(jobId, adminToken)
          : action === 'resume'
            ? await resumeCrawlJob(jobId, adminToken)
            : await stopCrawlJob(jobId, adminToken);
      setSelectedJob(updated);
      setFeedback(`Job #${jobId} -> ${updated.status}.`);
      await refreshStatsAndJobs();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : `Unable to ${action} job.`);
    }
  };

  const runBusy = async (fn: () => Promise<string>, notifyIndex = false) => {
    setBusy(true);
    setError(null);
    setFeedback(null);
    try {
      setFeedback(await fn());
      await refreshStatsAndJobs();
      if (notifyIndex) onIndexChanged();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Operation failed.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <ModalShell
      open={open}
      onClose={handleClose}
      titleId="admin-drawer-title"
      title="Crawler & Index Operations"
      closeLabel="Close operations drawer"
      variant="drawer"
      icon={<Activity className="h-5 w-5 text-[var(--accent)]" aria-hidden="true" />}
    >
      <div className="mt-4 space-y-5 text-sm">
        <label className="flex flex-col gap-1">
          <span className="text-xs font-medium text-[var(--fg-muted)]">
            Administrative API Token (X-Admin-Token)
          </span>
          <input
            type="password"
            value={adminToken}
            onChange={(e) => handleTokenChange(e.target.value)}
            placeholder="Enter PSE_ADMIN_API_KEY"
            autoComplete="off"
            className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-3 py-2 font-mono text-xs"
          />
        </label>

        {stats && (
          <div className="grid grid-cols-2 gap-2 rounded-xl border border-[var(--border)] bg-[var(--surface-muted)] p-3 font-mono text-xs sm:grid-cols-4">
            <div>Docs: {stats.total_documents}</div>
            <div>FTS: {stats.fts5_documents}</div>
            <div>Vocab: {stats.vocabulary_size}</div>
            <div>AvgDL: {stats.avg_doc_length}</div>
          </div>
        )}

        {queueSnap && (
          <div className="rounded-xl border border-[var(--border)] p-3 text-xs">
            <div className="flex items-center justify-between">
              <span className="font-semibold">
                Durable Queue ({queueSnap.backend}) &amp; Workers ({workers.length})
              </span>
              {queueSnap.dead_letter > 0 && (
                <button
                  type="button"
                  onClick={() =>
                    void runBusy(async () => {
                      const res = await retryDeadLetters(adminToken);
                      return `Requeued ${res.retried} dead-letter task(s).`;
                    })
                  }
                  className="rounded border border-amber-500 px-2 py-0.5 text-[11px] font-medium"
                >
                  Retry DLQ ({queueSnap.dead_letter})
                </button>
              )}
            </div>
            <div className="mt-2 grid grid-cols-4 gap-2 font-mono text-[11px]">
              <div>Queued: {queueSnap.pending}</div>
              <div>Claimed: {queueSnap.claimed}</div>
              <div>Done: {queueSnap.done}</div>
              <div>DLQ: {queueSnap.dead_letter}</div>
            </div>
            {workers.length > 0 && (
              <div className="mt-2 space-y-1 font-mono text-[11px] text-[var(--fg-muted)]">
                {workers.map((w) => (
                  <div key={w.worker_id} className="truncate">
                    {w.worker_id} · {w.status} · active={w.active_jobs} · {w.hostname}
                  </div>
                ))}
              </div>
            )}
            <QueueItemsPanel queueSnap={queueSnap} />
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
              <span className="font-medium text-[var(--fg-muted)]">Allowed Domains (CSV)</span>
              <input
                type="text"
                value={allowedDomainsText}
                onChange={(e) => setAllowedDomainsText(e.target.value)}
                placeholder="example.org"
                className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5 font-mono"
              />
            </label>
            <label className="flex flex-col gap-1">
              <span className="font-medium text-[var(--fg-muted)]">Blocked Domains (CSV)</span>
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
            Run synchronously (for small seed runs &lt;= 50 pages; unchecked uses durable queue)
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
          <h3 className="text-sm font-semibold">Index Maintenance &amp; Backups</h3>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              disabled={busy}
              onClick={() =>
                void runBusy(async () => {
                  const res = await rebuildIndex(adminToken);
                  return `Index rebuilt: ${res.total_documents} docs, ${res.vocabulary_size} terms, FTS=${res.fts5_documents}.`;
                }, true)
              }
              className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--border)] px-3 py-1.5 text-xs font-medium hover:bg-[var(--surface-muted)]"
            >
              <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
              Rebuild Index
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() =>
                void runBusy(async () => {
                  const report = await verifyIndex(adminToken);
                  setVerifyReport(report);
                  return report.ok
                    ? `Index integrity verified (${report.postings_count} postings, ${report.fts5_documents} FTS rows).`
                    : `Integrity check found ${report.issues.length} issue(s).`;
                })
              }
              className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--border)] px-3 py-1.5 text-xs font-medium hover:bg-[var(--surface-muted)]"
            >
              <Database className="h-3.5 w-3.5" aria-hidden="true" />
              Verify Integrity
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() =>
                void runBusy(async () => {
                  const res = await reindexEmbeddings(adminToken, forceReindex);
                  return `Embeddings updated: ${res.processed} computed, ${res.skipped_cached} cached (${res.model_name}).`;
                }, true)
              }
              className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--border)] px-3 py-1.5 text-xs font-medium hover:bg-[var(--surface-muted)]"
            >
              <ShieldAlert className="h-3.5 w-3.5" aria-hidden="true" />
              Reindex Embeddings
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() =>
                void runBusy(async () => {
                  const res = await recomputePageRank(adminToken);
                  return `PageRank updated: ${res.documents} docs, ${res.edges} link(s), converged=${String(res.converged)} in ${res.iterations} iter(s).`;
                }, true)
              }
              className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--border)] px-3 py-1.5 text-xs font-medium hover:bg-[var(--surface-muted)]"
            >
              <Activity className="h-3.5 w-3.5" aria-hidden="true" />
              Compute PageRank
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() =>
                void runBusy(async () => {
                  const res = await createDatabaseBackup(adminToken);
                  return `Backup saved: ${res.filename} (${res.size_bytes} bytes, verified=${String(res.verified)}).`;
                })
              }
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
                Docs={verifyReport.total_documents} · Postings={verifyReport.postings_count} · FTS=
                {verifyReport.fts5_documents}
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
          {backups.length > 0 && (
            <ul className="space-y-1 font-mono text-[11px]">
              {backups.slice(0, 5).map((b) => (
                <li
                  key={b.filename}
                  className="flex items-center justify-between gap-2 rounded border border-[var(--border)] px-2.5 py-1"
                >
                  <span className="truncate">
                    {b.filename} ({b.size_bytes}B) · {b.verified ? 'verified' : 'unverified'}
                  </span>
                  <button
                    type="button"
                    onClick={() =>
                      void runBusy(async () => {
                        const res = await verifyBackup(b.filename, adminToken);
                        return `Backup ${res.filename}: verified=${String(res.verified)} (${res.integrity_note}).`;
                      })
                    }
                    className="shrink-0 rounded border border-[var(--border)] px-2 py-0.5 hover:bg-[var(--surface-muted)]"
                  >
                    Verify
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>

        <SchedulerPanel
          scheduler={scheduler}
          busy={busy}
          onRunTick={() =>
            void runBusy(async () => {
              const res = await runSchedulerTick(adminToken);
              return `Scheduler tick dispatched ${res.dispatched} source(s).`;
            })
          }
        />

        <FederationPanel
          peers={peers}
          busy={busy}
          onCreatePeer={(payload) =>
            void runBusy(async () => {
              const created = await createFederationPeer(payload, adminToken);
              return `Registered peer '${created.name}'.`;
            })
          }
          onPingPeer={(id) =>
            void runBusy(async () => {
              const res = await pingFederationPeer(id, adminToken);
              return `Peer #${id} ping ok=${String(res.ok)} (${res.latency_ms ?? '-'} ms).`;
            })
          }
          onDeletePeer={(id) =>
            void runBusy(async () => {
              await deleteFederationPeer(id, adminToken);
              return `Deleted federation peer #${id}.`;
            })
          }
        />

        <TelemetryMetricsPanel
          telemetry={telemetry}
          metricsText={metricsText}
          onLoadMetrics={() =>
            void fetchPrometheusMetrics(adminToken)
              .then(setMetricsText)
              .catch((err) => setError(err instanceof Error ? err.message : 'Metrics unavailable.'))
          }
        />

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
                  className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[var(--border)] px-3 py-2 text-xs"
                >
                  <div className="min-w-0">
                    <div className="font-mono font-medium">
                      #{job.id} · {job.status} · {job.pages_indexed}/{job.pages_crawled} indexed
                    </div>
                    <div className="truncate font-mono text-[11px] text-[var(--fg-muted)]">
                      {job.seed_urls.join(', ')}
                    </div>
                  </div>
                  <div className="flex shrink-0 items-center gap-1.5">
                    <button
                      type="button"
                      onClick={() =>
                        void getCrawlJob(job.id, adminToken)
                          .then(setSelectedJob)
                          .catch((err) =>
                            setError(err instanceof Error ? err.message : 'Unable to fetch job.'),
                          )
                      }
                      className="rounded border border-[var(--border)] px-2 py-1 hover:bg-[var(--surface-muted)]"
                    >
                      Details
                    </button>
                    {(job.status === 'running' ||
                      job.status === 'queued' ||
                      job.status === 'pending') && (
                      <button
                        type="button"
                        onClick={() => void handleJobControl(job.id, 'pause')}
                        className="inline-flex items-center gap-1 rounded border border-amber-500 px-2 py-1 text-amber-700 dark:text-amber-300"
                      >
                        <Pause className="h-3 w-3" aria-hidden="true" />
                        Pause
                      </button>
                    )}
                    {job.status === 'paused' && (
                      <button
                        type="button"
                        onClick={() => void handleJobControl(job.id, 'resume')}
                        className="inline-flex items-center gap-1 rounded border border-emerald-500 px-2 py-1 text-emerald-700 dark:text-emerald-300"
                      >
                        <Play className="h-3 w-3" aria-hidden="true" />
                        Resume
                      </button>
                    )}
                    {(job.status === 'running' ||
                      job.status === 'queued' ||
                      job.status === 'pending' ||
                      job.status === 'paused') && (
                      <button
                        type="button"
                        onClick={() => void handleJobControl(job.id, 'stop')}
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
          <h3 className="text-sm font-semibold">API Keys (RBAC &amp; Rotation)</h3>
          <div className="flex flex-wrap gap-2 text-xs">
            <input
              type="text"
              value={newKeyName}
              onChange={(e) => setNewKeyName(e.target.value)}
              placeholder="Key label (e.g. ci-crawler)"
              className="min-w-0 flex-1 rounded-lg border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5"
            />
            <button
              type="button"
              disabled={busy}
              onClick={() => {
                const clean = newKeyName.trim();
                if (!clean) {
                  setError('Enter a name for the scoped API key.');
                  return;
                }
                setMintedKey(null);
                void runBusy(async () => {
                  const created = await createApiKey(
                    { name: clean, scopes: newKeyScopes },
                    adminToken,
                  );
                  setNewKeyName('');
                  setMintedKey(created.plaintext_key);
                  return `Created scoped key '${created.name}' (${created.scopes.join(', ')}).`;
                });
              }}
              className="rounded-lg border border-[var(--border)] px-3 py-1.5 font-medium hover:bg-[var(--surface-muted)]"
            >
              Create Key
            </button>
          </div>
          <div className="flex flex-wrap gap-3 text-xs">
            {ALL_SCOPES.map((sc) => (
              <label key={sc} className="flex items-center gap-1">
                <input
                  type="checkbox"
                  checked={newKeyScopes.includes(sc)}
                  onChange={() => toggleScope(sc)}
                />
                {sc}
              </label>
            ))}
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
                  className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[var(--border)] px-2.5 py-1.5"
                >
                  <span className="truncate">
                    {k.name} ({k.key_prefix}…) [{k.scopes.join(',')}] ·{' '}
                    {k.is_active ? 'active' : 'revoked'}
                  </span>
                  {k.is_active && (
                    <div className="flex shrink-0 gap-1">
                      <button
                        type="button"
                        onClick={() =>
                          void runBusy(async () => {
                            const rotated = await rotateApiKey(k.id, adminToken);
                            setMintedKey(rotated.plaintext_key);
                            return `Rotated key #${k.id} -> #${rotated.id}. Store the new key safely.`;
                          })
                        }
                        className="inline-flex items-center gap-1 rounded border border-[var(--border)] px-2 py-0.5"
                      >
                        <RotateCw className="h-3 w-3" aria-hidden="true" />
                        Rotate
                      </button>
                      <button
                        type="button"
                        onClick={() =>
                          void runBusy(async () => {
                            await revokeApiKey(k.id, adminToken);
                            return `Revoked API key #${k.id}.`;
                          })
                        }
                        className="rounded border border-red-400 px-2 py-0.5 text-red-600 dark:text-red-400"
                      >
                        Revoke
                      </button>
                    </div>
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
    </ModalShell>
  );
}
