import type { PrfSuggestion } from '../types/search';

interface QueryRefinementBarProps {
  relatedQueries: string[];
  prfTerms: PrfSuggestion[];
  onAppendTerm: (term: string) => void;
}

export function QueryRefinementBar({
  relatedQueries,
  prfTerms,
  onAppendTerm,
}: QueryRefinementBarProps) {
  if (relatedQueries.length === 0 && prfTerms.length === 0) return null;

  return (
    <section
      aria-label="Related searches"
      className="flex flex-wrap items-center gap-2 pt-2 text-xs text-[var(--fg-muted)]"
    >
      {relatedQueries.length > 0 && (
        <>
          <span className="font-medium">Related:</span>
          {relatedQueries.map((term) => (
            <button
              key={`rel-${term}`}
              type="button"
              onClick={() => onAppendTerm(term)}
              className="rounded-full border border-[var(--border)] bg-[var(--surface)] px-3 py-1 text-[var(--fg)] hover:border-[var(--accent)]"
            >
              + {term}
            </button>
          ))}
        </>
      )}
      {prfTerms.length > 0 && (
        <>
          <span className="ml-1 font-medium">Refine (PRF):</span>
          {prfTerms.map((item) => (
            <button
              key={`prf-${item.term}`}
              type="button"
              title={`Local Rocchio expansion weight ${item.weight.toFixed(3)}`}
              onClick={() => onAppendTerm(item.term)}
              className="rounded-full border border-[var(--accent)]/40 bg-[var(--accent)]/10 px-3 py-1 text-[var(--fg)] hover:bg-[var(--accent)] hover:text-[var(--accent-fg)]"
            >
              + {item.term}
            </button>
          ))}
        </>
      )}
    </section>
  );
}
