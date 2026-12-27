import { useEffect, useState } from 'react';
import { BarChart3, Clock, Globe, Trash2 } from 'lucide-react';
import { clearServerHistory, fetchHistory, fetchStats } from '../services/api';
import type { HistoryEntry, StatsResponse } from '../types/search';
import { formatDisplayDate } from '../utils/format';
import { ModalShell } from './ModalShell';

interface CorpusModalProps {
  open: boolean;
  onClose: () => void;
  adminToken?: string;
  onRunQuery: (query: string) => void;
  onFilterDomain: (domain: string) => void;
}

export function CorpusModal({
  open,
  onClose,
  adminToken,
  onRunQuery,
  onFilterDomain,
}: CorpusModalProps) {
  const [stats, setStats] = useState<StatsResponse | null>(null);
  const [history, setHistory] = useState<HistoryEntry[]>([]);
  const [error, setError] = useState<string | null>(null);
  const loading = open && stats === null && error === null;

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    Promise.all([fetchStats(adminToken), fetchHistory(20, adminToken)])
      .then(([s, h]) => {
        if (!cancelled) {
          setStats(s);
          setHistory(h.items);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : 'Unable to load corpus insights.');
        }
      });
    return () => {
      cancelled = true;
    };
  }, [open, adminToken]);

  const handleClearServerHistory = async () => {
    try {
      await clearServerHistory(adminToken);
      setHistory([]);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to clear server history.');
    }
  };

  return (
    <ModalShell
      open={open}
      onClose={onClose}
      titleId="corpus-modal-title"
      title="Corpus Insights & Search History"
      closeLabel="Close corpus insights"
      icon={<BarChart3 className="h-5 w-5 text-[var(--accent)]" aria-hidden="true" />}
    >
      <div className="mt-4 space-y-5 text-sm">
        {loading && <p className="text-xs text-[var(--fg-muted)]">Loading index telemetry…</p>}
        {error && (
          <p
            role="alert"
            className="rounded-lg bg-red-500/15 px-3 py-2 text-xs text-red-700 dark:text-red-300"
          >
            {error}
          </p>
        )}

        {stats && (
          <>
            <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3">
              <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-muted)] p-3">
                <div className="text-[11px] text-[var(--fg-muted)]">Canonical Docs</div>
                <div className="font-mono text-lg font-semibold">{stats.total_documents}</div>
              </div>
              <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-muted)] p-3">
                <div className="text-[11px] text-[var(--fg-muted)]">FTS Synced</div>
                <div className="font-mono text-lg font-semibold">{stats.fts5_documents}</div>
              </div>
              <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-muted)] p-3">
                <div className="text-[11px] text-[var(--fg-muted)]">Vocabulary Terms</div>
                <div className="font-mono text-lg font-semibold">{stats.vocabulary_size}</div>
              </div>
              <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-muted)] p-3">
                <div className="text-[11px] text-[var(--fg-muted)]">Indexed Tokens</div>
                <div className="font-mono text-lg font-semibold">{stats.total_tokens}</div>
              </div>
              <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-muted)] p-3">
                <div className="text-[11px] text-[var(--fg-muted)]">Avg Doc Length</div>
                <div className="font-mono text-lg font-semibold">{stats.avg_doc_length}</div>
              </div>
              <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-muted)] p-3">
                <div className="text-[11px] text-[var(--fg-muted)]">Semantic Vectors</div>
                <div className="truncate font-mono text-xs font-semibold">
                  {stats.embeddings_available
                    ? stats.embedding_model_name || 'Enabled'
                    : 'Disabled'}
                </div>
              </div>
            </div>

            <div>
              <h3 className="mb-2 flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-[var(--fg-muted)]">
                <Globe className="h-3.5 w-3.5" aria-hidden="true" />
                Indexed Domains
              </h3>
              {stats.top_domains.length === 0 ? (
                <p className="text-xs text-[var(--fg-muted)]">No domains crawled yet.</p>
              ) : (
                <div className="space-y-1.5">
                  {stats.top_domains.map((dom) => (
                    <div
                      key={dom.host}
                      className="flex items-center justify-between gap-2 rounded-xl border border-[var(--border)] px-3 py-2 text-xs"
                    >
                      <div className="flex min-w-0 items-center gap-2 font-mono">
                        <span className="truncate font-medium text-[var(--fg)]">{dom.host}</span>
                        <span className="shrink-0 text-[var(--fg-muted)]">
                          {dom.doc_count} doc(s)
                        </span>
                      </div>
                      <button
                        type="button"
                        onClick={() => {
                          onFilterDomain(dom.host);
                          onClose();
                        }}
                        className="shrink-0 rounded-lg border border-[var(--border)] px-2.5 py-1 text-[11px] hover:bg-[var(--surface-muted)]"
                      >
                        Filter
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </>
        )}

        <div>
          <div className="mb-2 flex items-center justify-between">
            <h3 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-[var(--fg-muted)]">
              <Clock className="h-3.5 w-3.5" aria-hidden="true" />
              Server Search History
            </h3>
            {history.length > 0 && (
              <button
                type="button"
                onClick={() => void handleClearServerHistory()}
                className="inline-flex items-center gap-1 text-xs text-[var(--fg-muted)] hover:text-[var(--fg)]"
              >
                <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                Clear
              </button>
            )}
          </div>

          {history.length === 0 ? (
            <p className="text-xs text-[var(--fg-muted)]">No recorded server searches.</p>
          ) : (
            <ul className="max-h-48 space-y-1.5 overflow-y-auto">
              {history.map((item) => (
                <li
                  key={item.id}
                  className="flex items-center justify-between gap-2 rounded-xl border border-[var(--border)] px-3 py-2 text-xs"
                >
                  <button
                    type="button"
                    onClick={() => {
                      onRunQuery(item.query_text);
                      onClose();
                    }}
                    className="min-w-0 truncate text-left font-medium text-[var(--accent)] hover:underline"
                  >
                    {item.query_text}
                  </button>
                  <span className="ml-3 shrink-0 font-mono text-[11px] text-[var(--fg-muted)]">
                    {item.mode} · {item.result_count} hit(s) · {formatDisplayDate(item.created_at)}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </ModalShell>
  );
}
