import { useState } from 'react';
import { ChevronDown, ChevronUp, ExternalLink, FileText, Globe, Info, Trash2 } from 'lucide-react';
import type { SearchResultItem } from '../types/search';
import { formatDisplayDate, isSafeHttpUrl } from '../utils/format';
import { HighlightedText } from './HighlightedText';

interface ResultCardProps {
  result: SearchResultItem;
  onInspectDocument: (documentId: number) => void;
  canDelete?: boolean;
  onDeleteDocument?: (documentId: number) => void;
  focused?: boolean;
}

export function ResultCard({
  result,
  onInspectDocument,
  canDelete = false,
  onDeleteDocument,
  focused = false,
}: ResultCardProps) {
  const [explainOpen, setExplainOpen] = useState(false);
  const safeHref = isSafeHttpUrl(result.url) ? result.url : '#';
  const exp = result.explanation;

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
        <span className="inline-flex shrink-0 items-center gap-1 rounded-md bg-[var(--surface-muted)] px-2 py-0.5 font-mono text-[var(--fg)]">
          <Globe className="h-3 w-3 text-[var(--accent)]" aria-hidden="true" />
          {result.domain}
        </span>
        <span className="min-w-0 flex-1 truncate font-mono" title={result.url}>
          {result.url}
        </span>
      </div>

      <h2 className="text-lg font-semibold leading-snug">
        <a
          href={safeHref}
          target="_blank"
          rel="noopener noreferrer"
          className="inline-flex max-w-full items-center gap-1.5 text-[var(--accent)] hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
        >
          <span className="break-words">
            <HighlightedText segments={result.title_segments} fallback={result.title} />
          </span>
          <ExternalLink className="h-3.5 w-3.5 shrink-0 opacity-70" aria-hidden="true" />
        </a>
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
            onClick={() => onInspectDocument(result.document_id)}
            aria-label={`Inspect ${result.title}`}
            className="inline-flex items-center gap-1 rounded-lg border border-[var(--border)] px-2.5 py-1 text-xs font-medium text-[var(--fg)] hover:bg-[var(--surface-muted)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
          >
            <FileText className="h-3.5 w-3.5" aria-hidden="true" />
            Inspect
          </button>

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

      {explainOpen && exp && (
        <section
          aria-label="Ranking explanation"
          className="mt-3 rounded-xl border border-[var(--border)] bg-[var(--surface-muted)] p-3.5 text-xs"
        >
          <div className="mb-2 flex flex-wrap items-center gap-3 font-mono text-[var(--fg)]">
            <span>Mode: {exp.mode}</span>
            <span>Final: {exp.final_score.toFixed(4)}</span>
            <span>
              BM25: {exp.bm25_score.toFixed(4)} (k1={exp.bm25_k1}, b={exp.bm25_b})
            </span>
            {exp.semantic_similarity !== null && (
              <span>Cosine: {exp.semantic_similarity.toFixed(4)}</span>
            )}
            {exp.rrf_score !== null && <span>RRF: {exp.rrf_score.toFixed(6)}</span>}
            <span>Freshness: {exp.freshness_score.toFixed(2)}</span>
            {(exp.pagerank_score ?? 0) > 0 && (
              <span>PageRank: {(exp.pagerank_score ?? 0).toFixed(3)}</span>
            )}
            {(exp.anchor_match_ratio ?? 0) > 0 && (
              <span>Anchor: {Math.round((exp.anchor_match_ratio ?? 0) * 100)}%</span>
            )}
            {(exp.proximity_score ?? 0) > 0 && (
              <span>Proximity: {(exp.proximity_score ?? 0).toFixed(3)}</span>
            )}
            {exp.rerank_score !== null && exp.rerank_score !== undefined && (
              <span>Rerank: {exp.rerank_score.toFixed(3)}</span>
            )}
          </div>

          {exp.signals_summary.length > 0 && (
            <ul className="mb-3 list-disc space-y-0.5 pl-4 text-[var(--fg-muted)]">
              {exp.signals_summary.map((note) => (
                <li key={note}>{note}</li>
              ))}
            </ul>
          )}

          {exp.term_breakdown.length > 0 && (
            <div className="overflow-x-auto">
              <table className="w-full text-left font-mono text-[11px]">
                <thead>
                  <tr className="border-b border-[var(--border)] text-[var(--fg-muted)]">
                    <th className="py-1 pr-3">Term</th>
                    <th className="py-1 pr-3">Body TF</th>
                    <th className="py-1 pr-3">Title TF</th>
                    <th className="py-1 pr-3">Headings TF</th>
                    <th className="py-1 pr-3">DF</th>
                    <th className="py-1 pr-3">IDF</th>
                    <th className="py-1">BM25</th>
                  </tr>
                </thead>
                <tbody>
                  {exp.term_breakdown.map((term) => (
                    <tr
                      key={term.term}
                      className="border-b border-[var(--border)]/50 last:border-0"
                    >
                      <td className="py-1 pr-3 font-semibold text-[var(--fg)]">{term.term}</td>
                      <td className="py-1 pr-3">{term.term_frequency}</td>
                      <td className="py-1 pr-3">{term.title_frequency}</td>
                      <td className="py-1 pr-3">{term.headings_frequency}</td>
                      <td className="py-1 pr-3">{term.document_frequency}</td>
                      <td className="py-1 pr-3">{term.idf.toFixed(4)}</td>
                      <td className="py-1">{term.bm25_component.toFixed(4)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}
    </article>
  );
}
