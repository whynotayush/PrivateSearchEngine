import { useRef, useState } from 'react';
import { BookOpen, Globe, Loader2, Upload } from 'lucide-react';
import { ApiError, ingestStarterPack, uploadDocumentFile } from '../services/api';

interface OnboardingCardProps {
  adminToken: string;
  onIndexChanged: () => void;
  onOpenAdmin: () => void;
  onRunStarterQuery: (query: string) => void;
}

const STARTER_QUERIES = ['bm25', 'operators', 'privacy', 'compute_bm25'];

export function OnboardingCard({
  adminToken,
  onIndexChanged,
  onOpenAdmin,
  onRunStarterQuery,
}: OnboardingCardProps) {
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [busyAction, setBusyAction] = useState<'starter' | 'upload' | null>(null);
  const [dragActive, setDragActive] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const handleLoadStarterPack = async () => {
    setBusyAction('starter');
    setError(null);
    setMessage(null);
    try {
      const res = await ingestStarterPack(adminToken);
      setMessage(
        `Indexed ${res.indexed_count} local reference document(s). Try a query below to explore BM25F, code search, and instant answers.`,
      );
      onIndexChanged();
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.message
          : 'Unable to load starter pack. Configure an index token in Crawl & Index if auth is enabled.',
      );
    } finally {
      setBusyAction(null);
    }
  };

  const handleFiles = async (files: FileList | null) => {
    if (!files || files.length === 0) return;
    setBusyAction('upload');
    setError(null);
    setMessage(null);
    let indexed = 0;
    const failures: string[] = [];
    for (const file of Array.from(files).slice(0, 10)) {
      try {
        const res = await uploadDocumentFile(file, null, adminToken);
        indexed += res.indexed_count;
      } catch (err) {
        failures.push(`${file.name}: ${err instanceof ApiError ? err.message : 'upload failed'}`);
      }
    }
    setBusyAction(null);
    if (indexed > 0) {
      setMessage(`Indexed ${indexed} uploaded document(s) locally.`);
      onIndexChanged();
    }
    if (failures.length > 0) {
      setError(failures.join(' · '));
    }
  };

  return (
    <section
      aria-label="First-run onboarding"
      className="mt-8 w-full rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-5 text-left shadow-sm"
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h2 className="text-sm font-semibold text-[var(--fg)]">
            Your index is empty — get started
          </h2>
          <p className="mt-0.5 text-xs text-[var(--fg-muted)]">
            No external search APIs are queried. Add local docs or crawl permitted websites to start
            searching privately.
          </p>
        </div>
      </div>

      <div className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-3">
        <button
          type="button"
          disabled={busyAction !== null}
          onClick={() => void handleLoadStarterPack()}
          className="flex min-h-[88px] flex-col items-start gap-1.5 rounded-xl border border-[var(--accent)]/40 bg-[var(--accent)]/5 p-3.5 text-left transition-colors hover:border-[var(--accent)] hover:bg-[var(--accent)]/10 disabled:opacity-60"
        >
          <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-[var(--accent)]">
            {busyAction === 'starter' ? (
              <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
            ) : (
              <BookOpen className="h-4 w-4" aria-hidden="true" />
            )}
            Load Starter Pack
          </span>
          <span className="text-[11px] leading-snug text-[var(--fg-muted)]">
            Index 6 built-in local Markdown &amp; Python reference docs in one click.
          </span>
        </button>

        <div
          onDragOver={(e) => {
            e.preventDefault();
            setDragActive(true);
          }}
          onDragLeave={() => setDragActive(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDragActive(false);
            void handleFiles(e.dataTransfer.files);
          }}
          className={`flex min-h-[88px] flex-col items-start justify-between gap-1.5 rounded-xl border border-dashed p-3.5 transition-colors ${
            dragActive
              ? 'border-[var(--accent)] bg-[var(--accent)]/10'
              : 'border-[var(--border)] bg-[var(--surface-muted)]/50'
          }`}
        >
          <input
            ref={fileInputRef}
            type="file"
            multiple
            accept=".md,.txt,.html,.htm,.py,.js,.ts,.json,.csv,.pdf,.docx"
            className="hidden"
            onChange={(e) => {
              void handleFiles(e.target.files);
              e.target.value = '';
            }}
          />
          <button
            type="button"
            disabled={busyAction !== null}
            onClick={() => fileInputRef.current?.click()}
            className="inline-flex items-center gap-1.5 text-xs font-semibold text-[var(--fg)] hover:text-[var(--accent)] disabled:opacity-60"
          >
            {busyAction === 'upload' ? (
              <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
            ) : (
              <Upload className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />
            )}
            Upload Local Files
          </button>
          <span className="text-[11px] leading-snug text-[var(--fg-muted)]">
            Drop or choose MD, TXT, HTML, code, JSON, CSV, or PDF files.
          </span>
        </div>

        <button
          type="button"
          onClick={onOpenAdmin}
          className="flex min-h-[88px] flex-col items-start gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--surface-muted)]/50 p-3.5 text-left transition-colors hover:border-[var(--accent)]"
        >
          <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-[var(--fg)]">
            <Globe className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />
            Crawl a Website
          </span>
          <span className="text-[11px] leading-snug text-[var(--fg-muted)]">
            Configure respectful robots.txt crawling on domains you own or permit.
          </span>
        </button>
      </div>

      {message && (
        <div
          role="status"
          className="mt-3 rounded-xl border border-emerald-400/50 bg-emerald-500/10 px-3 py-2 text-xs text-emerald-800 dark:text-emerald-300"
        >
          <p>{message}</p>
          <div className="mt-2 flex flex-wrap gap-1.5">
            {STARTER_QUERIES.map((sq) => (
              <button
                key={sq}
                type="button"
                onClick={() => onRunStarterQuery(sq)}
                className="rounded-md border border-emerald-500/30 bg-[var(--surface)] px-2 py-0.5 font-mono text-[11px] text-[var(--fg)] hover:border-[var(--accent)]"
              >
                {sq}
              </button>
            ))}
          </div>
        </div>
      )}

      {error && (
        <div
          role="alert"
          className="mt-3 rounded-xl border border-red-400/50 bg-red-500/10 px-3 py-2 text-xs text-red-700 dark:text-red-300"
        >
          {error}
        </div>
      )}
    </section>
  );
}
