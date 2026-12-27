import { useState } from 'react';
import { Activity, Clock, Globe, Play, Trash2 } from 'lucide-react';
import type {
  FederationPeer,
  QueueSnapshot,
  SchedulerSnapshot,
  TelemetrySnapshot,
} from '../../types/search';

interface QueueItemsPanelProps {
  queueSnap: QueueSnapshot;
}

export function QueueItemsPanel({ queueSnap }: QueueItemsPanelProps) {
  if (!queueSnap.items || queueSnap.items.length === 0) return null;
  return (
    <div className="mt-2 max-h-40 overflow-x-auto overflow-y-auto rounded-lg bg-[var(--surface-muted)] p-2 font-mono text-[10px]">
      <table className="w-full text-left">
        <thead>
          <tr className="border-b border-[var(--border)] text-[var(--fg-muted)]">
            <th className="py-0.5 pr-2">Status</th>
            <th className="py-0.5 pr-2">Attempts</th>
            <th className="py-0.5 pr-2">Worker</th>
            <th className="py-0.5">URL / Error</th>
          </tr>
        </thead>
        <tbody>
          {queueSnap.items.slice(0, 20).map((it) => (
            <tr key={it.id} className="border-b border-[var(--border)]/40 last:border-0">
              <td className="py-0.5 pr-2">{it.status}</td>
              <td className="py-0.5 pr-2">
                {it.attempts}/{it.max_attempts}
              </td>
              <td className="py-0.5 pr-2">{it.worker_id || '-'}</td>
              <td className="max-w-xs truncate py-0.5">
                {it.url}
                {it.last_error ? ` — ${it.last_error}` : ''}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

interface SchedulerPanelProps {
  scheduler: SchedulerSnapshot | null;
  busy: boolean;
  onRunTick: () => void;
}

export function SchedulerPanel({ scheduler, busy, onRunTick }: SchedulerPanelProps) {
  if (!scheduler) return null;
  return (
    <div className="space-y-2 rounded-xl border border-[var(--border)] p-4 text-xs">
      <div className="flex items-center justify-between gap-2">
        <h3 className="inline-flex items-center gap-1.5 text-sm font-semibold">
          <Clock className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />
          Autonomous Source Scheduler
        </h3>
        <button
          type="button"
          disabled={busy}
          onClick={onRunTick}
          className="inline-flex items-center gap-1 rounded border border-[var(--border)] px-2.5 py-1 hover:bg-[var(--surface-muted)]"
        >
          <Play className="h-3 w-3" aria-hidden="true" />
          Run Tick
        </button>
      </div>
      <div className="font-mono text-[11px] text-[var(--fg-muted)]">
        enabled={String(scheduler.enabled)} · due={scheduler.due_count} · poll=
        {scheduler.poll_interval_seconds}s
      </div>
      {scheduler.sources.length > 0 && (
        <ul className="space-y-1 font-mono text-[11px]">
          {scheduler.sources.slice(0, 8).map((s) => (
            <li key={s.source_id} className="truncate">
              {s.name} [{s.source_type}] · {s.schedule_minutes}m · {s.last_status}
              {s.due ? ' (due)' : ''}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

interface FederationPanelProps {
  peers: FederationPeer[];
  busy: boolean;
  onCreatePeer: (payload: {
    name: string;
    base_url: string;
    signing_alg: 'hmac-sha256' | 'ed25519';
    secret_env_var?: string;
  }) => void;
  onPingPeer: (id: number) => void;
  onDeletePeer: (id: number) => void;
}

export function FederationPanel({
  peers,
  busy,
  onCreatePeer,
  onPingPeer,
  onDeletePeer,
}: FederationPanelProps) {
  const [name, setName] = useState('');
  const [url, setUrl] = useState('');
  const [envVar, setEnvVar] = useState('PSE_FEDERATION_SECRET');

  return (
    <div className="space-y-2 rounded-xl border border-[var(--border)] p-4 text-xs">
      <h3 className="inline-flex items-center gap-1.5 text-sm font-semibold">
        <Globe className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />
        Federation Peers (Opt-In, Zero Plaintext Secrets)
      </h3>
      <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
        <input
          type="text"
          value={name}
          onChange={(e) => setName(e.target.value)}
          placeholder="Peer name"
          className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5"
        />
        <input
          type="url"
          value={url}
          onChange={(e) => setUrl(e.target.value)}
          placeholder="https://peer.example.org"
          className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5 font-mono"
        />
        <input
          type="text"
          value={envVar}
          onChange={(e) => setEnvVar(e.target.value)}
          placeholder="SECRET_ENV_VAR"
          className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5 font-mono"
        />
      </div>
      <button
        type="button"
        disabled={busy || !name.trim() || !url.trim()}
        onClick={() => {
          onCreatePeer({
            name: name.trim(),
            base_url: url.trim(),
            signing_alg: 'hmac-sha256',
            secret_env_var: envVar.trim() || undefined,
          });
          setName('');
          setUrl('');
        }}
        className="rounded-lg border border-[var(--border)] px-3 py-1 font-medium hover:bg-[var(--surface-muted)] disabled:opacity-50"
      >
        Add Peer
      </button>
      {peers.length > 0 && (
        <ul className="space-y-1.5 font-mono text-[11px]">
          {peers.map((p) => (
            <li
              key={p.id}
              className="flex flex-wrap items-center justify-between gap-2 rounded border border-[var(--border)] px-2.5 py-1.5"
            >
              <span className="truncate">
                {p.name} · {p.base_url} · {p.signing_alg}
              </span>
              <div className="flex shrink-0 gap-1">
                <button
                  type="button"
                  onClick={() => onPingPeer(p.id)}
                  className="rounded border border-[var(--border)] px-2 py-0.5"
                >
                  Ping
                </button>
                <button
                  type="button"
                  aria-label={`Delete peer ${p.name}`}
                  onClick={() => onDeletePeer(p.id)}
                  className="rounded border border-red-400 px-1.5 py-0.5 text-red-600 dark:text-red-400"
                >
                  <Trash2 className="h-3 w-3" aria-hidden="true" />
                </button>
              </div>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

interface TelemetryMetricsPanelProps {
  telemetry: TelemetrySnapshot | null;
  metricsText: string | null;
  onLoadMetrics: () => void;
}

export function TelemetryMetricsPanel({
  telemetry,
  metricsText,
  onLoadMetrics,
}: TelemetryMetricsPanelProps) {
  return (
    <div className="space-y-2 rounded-xl border border-[var(--border)] p-4 text-xs">
      <div className="flex items-center justify-between">
        <h3 className="inline-flex items-center gap-1.5 text-sm font-semibold">
          <Activity className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />
          Telemetry &amp; Prometheus Metrics
        </h3>
        <button
          type="button"
          onClick={onLoadMetrics}
          className="rounded border border-[var(--border)] px-2.5 py-1 hover:bg-[var(--surface-muted)]"
        >
          Load /metrics
        </button>
      </div>
      {telemetry && (
        <div className="font-mono text-[11px] text-[var(--fg-muted)]">
          OTel={String(telemetry.otel_enabled)} · exporter={String(telemetry.exporter_configured)} ·
          rev={telemetry.corpus_revision ?? '0'}
        </div>
      )}
      {metricsText && (
        <pre className="max-h-40 overflow-auto rounded-lg bg-[var(--surface-muted)] p-2.5 font-mono text-[10px]">
          {metricsText}
        </pre>
      )}
    </div>
  );
}
