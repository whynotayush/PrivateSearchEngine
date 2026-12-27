import { useState } from 'react';
import {
  Bookmark,
  Check,
  ChevronDown,
  ChevronUp,
  Copy,
  ExternalLink,
  FileText,
  Info,
  Trash2,
} from 'lucide-react';
import type { SearchResultItem } from '../types/search';
import { formatDisplayDate, isSafeHttpUrl } from '../utils/format';
import { ClusterGroup } from './ClusterGroup';
import { HighlightedText } from './HighlightedText';
import { RankingExplanationPanel } from './RankingExplanationPanel';

interface ResultCardProps {
  result: SearchResultItem;
  onInspectDocument: (documentId: number) => void;
  onBookmark?: (result: SearchResultItem) => void;
  canDelete?: boolean;
  onDeleteDocument?: (documentId: number) => void;
  focused?: boolean;
}

const MONOGRAM_PALETTE = [
  'bg-blue-600/15 text-blue-700 dark:text-blue-300',
  'bg-emerald-600/15 text-emerald-700 dark:text-emerald-300',
  'bg-amber-600/15 text-amber-700 dark:text-amber-300',
  'bg-violet-600/15 text-violet-700 dark:text-violet-300',
  'bg-cyan-600/15 text-cyan-700 dark:text-cyan-300',
  'bg-rose-600/15 text-rose-700 dark:text-rose-300',
];

function domainMonogram(domain: string): { letter: string; cls: string } {
  const clean = domain.replace(/^www\./i, '').trim() || '?';
  let hash = 0;
  for (let i = 0; i < clean.length; i += 1) {
    hash = (hash * 31 + clean.charCodeAt(i)) >>> 0;
  }
  return {
    letter: clean[0]?.toUpperCase() || '?',
    cls: MONOGRAM_PALETTE[hash % MONOGRAM_PALETTE.length]!,
  };
}

function formatBreadcrumb(rawUrl: string, domain: string): string {
  try {
    const parsed = new URL(rawUrl);
    const segments = parsed.pathname
      .split('/')
      .filter(Boolean)
      .slice(0, 3)
      .map((s) => decodeURIComponent(s));
    if (segments.length === 0) return domain;
    return `${domain} › ${segments.join(' › ')}`;
  } catch {
    return rawUrl;
  }
}

export function ResultCard({
  result,
  onInspectDocument,
  onBookmark,
  canDelete = false,
  onDeleteDocument,
  focused = false,
}: ResultCardProps) {
  const [explainOpen, setExplainOpen] = useState(false);
  const [copiedUrl, setCopiedUrl] = useState(false);
  const safeLink = isSafeHttpUrl(result.url);
  const exp = result.explanation;
  const monogram = domainMonogram(result.domain);
  const breadcrumb = formatBreadcrumb(result.url, result.domain);

  const handleCopyUrl = async () => {
    if (!navigator.clipboard?.writeText) return;
    try {
      await navigator.clipboard.writeText(result.url);
      setCopiedUrl(true);
      window.setTimeout(() => setCopiedUrl(false), 1600);
    } catch {
      // Clipboard API may be unavailable in restricted contexts
    }
  };

  return (
    <article
      data-focused={focused ? 'true' : undefined}
      className={`min-w-0 rounded-2xl border bg-[var(--surface)] p-5 transition-colors ${
        focused
          ? 'border-[var(--accent)] ring-2 ring-[var(--accent)]/40'
          : 'border-[var(--border)] hover:border-[var(--accent)]/40'
      }`}
    >
      <div className="mb-1.5 flex min-w-0 flex-wrap items-center gap-2 text-xs text-[var(--fg-muted)]">
        <span
          aria-hidden="true"
          className={`inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-md font-mono text-[11px] font-bold ${monogram.cls}`}
        >
          {monogram.letter}
        </span>
        <span className="shrink-0 font-mono text-[11px] font-medium text-[var(--fg)]">
          {result.domain}
        </span>
        {result.federated_peer && (
          <span className="rounded bg-[var(--accent)]/15 px-1.5 py-0.5 font-mono text-[10px] text-[var(--accent)]">
            peer:{result.federated_peer}
          </span>
        )}
        <span className="min-w-0 flex-1 truncate font-mono text-[11px]" title={result.url}>
          {breadcrumb}
        </span>
      </div>

      <h2 className="text-lg font-semibold leading-snug">
        {safeLink ? (
          <a
            href={result.url}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex max-w-full items-center gap-1.5 text-[var(--accent)] hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
          >
            <span className="break-words">
              <HighlightedText segments={result.title_segments} fallback={result.title} />
            </span>
            <ExternalLink className="h-3.5 w-3.5 shrink-0 opacity-70" aria-hidden="true" />
          </a>
        ) : (
          <span className="break-words">
            <HighlightedText segments={result.title_segments} fallback={result.title} />
          </span>
        )}
      </h2>

      <p className="mt-2 break-words text-sm leading-relaxed text-[var(--fg-muted)]">
        <HighlightedText
          segments={result.snippet_segments}
          fallback={result.meta_description || 'No text preview available.'}
        />
      </p>

      <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border)] pt-3 text-xs text-[var(--fg-muted)]">
        <div className="flex flex-wrap items-center gap-3">
          <span>{formatDisplayDate(result.published_at || result.crawled_at)}</span>
          {result.doc_type && result.doc_type !== 'web' && (
            <span className="rounded bg-[var(--accent)]/15 px-1.5 py-0.5 font-mono uppercase text-[var(--accent)]">
              {result.file_type || result.doc_type}
            </span>
          )}
          {result.programming_lang && (
            <span className="rounded bg-[var(--surface-muted)] px-1.5 py-0.5 font-mono uppercase text-[var(--fg)]">
              {result.programming_lang}
            </span>
          )}
          {result.publisher && <span>{result.publisher}</span>}
          {result.language && (
            <span className="rounded bg-[var(--surface-muted)] px-1.5 py-0.5 font-mono uppercase">
              {result.language}
            </span>
          )}
          {result.author && <span>By {result.author}</span>}
          <span className="font-mono">{result.word_count} words</span>
          <span className="font-mono">Score {result.score.toFixed(4)}</span>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => void handleCopyUrl()}
            aria-label={`Copy link to ${result.title}`}
            className="inline-flex items-center gap-1 rounded-lg border border-[var(--border)] px-2.5 py-1 text-xs font-medium text-[var(--fg)] hover:bg-[var(--surface-muted)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
          >
            {copiedUrl ? (
              <>
                <Check className="h-3.5 w-3.5 text-emerald-500" aria-hidden="true" />
                Copied
              </>
            ) : (
              <>
                <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                Copy link
              </>
            )}
          </button>

          <button
            type="button"
            onClick={() => onInspectDocument(result.document_id)}
            aria-label={`Inspect ${result.title}`}
            className="inline-flex items-center gap-1 rounded-lg border border-[var(--border)] px-2.5 py-1 text-xs font-medium text-[var(--fg)] hover:bg-[var(--surface-muted)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
          >
            <FileText className="h-3.5 w-3.5" aria-hidden="true" />
            Inspect
          </button>

          {onBookmark && (
            <button
              type="button"
              onClick={() => onBookmark(result)}
              aria-label={`Bookmark ${result.title}`}
              className="inline-flex items-center gap-1 rounded-lg border border-[var(--border)] px-2.5 py-1 text-xs font-medium text-[var(--fg)] hover:bg-[var(--surface-muted)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
            >
              <Bookmark className="h-3.5 w-3.5" aria-hidden="true" />
              Save
            </button>
          )}

          {exp && (
            <button
              type="button"
              aria-expanded={explainOpen}
              aria-label={`Why ranked: ${result.title}`}
              onClick={() => setExplainOpen((prev) => !prev)}
              className="inline-flex items-center gap-1 rounded-lg border border-[var(--border)] px-2.5 py-1 text-xs font-medium text-[var(--fg)] hover:bg-[var(--surface-muted)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
            >
              <Info className="h-3.5 w-3.5 text-[var(--accent)]" aria-hidden="true" />
              Why ranked
              {explainOpen ? (
                <ChevronUp className="h-3.5 w-3.5" aria-hidden="true" />
              ) : (
                <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
              )}
            </button>
          )}

          {canDelete && onDeleteDocument && (
            <button
              type="button"
              onClick={() => onDeleteDocument(result.document_id)}
              aria-label={`Delete ${result.title}`}
              className="inline-flex items-center gap-1 rounded-lg border border-red-400/50 px-2.5 py-1 text-xs font-medium text-red-600 hover:bg-red-500/10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-red-400 dark:text-red-400"
            >
              <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
              Delete
            </button>
          )}
        </div>
      </div>

      {explainOpen && exp && <RankingExplanationPanel explanation={exp} />}
      {result.cluster_members && result.cluster_members.length > 0 && (
        <ClusterGroup members={result.cluster_members} onInspectDocument={onInspectDocument} />
      )}
    </article>
  );
}
