import type { RankingExplanation } from '../types/search';

interface RankingExplanationPanelProps {
  explanation: RankingExplanation;
}

export function RankingExplanationPanel({ explanation: exp }: RankingExplanationPanelProps) {
  const signalBars: Array<{ label: string; pct: number; display: string }> = [];
  if (exp.bm25_score > 0) {
    signalBars.push({
      label: 'BM25F',
      pct: Math.min(100, (exp.bm25_score / Math.max(exp.bm25_score, exp.final_score, 1)) * 100),
      display: exp.bm25_score.toFixed(2),
    });
  }
  if (exp.semantic_similarity !== null && exp.semantic_similarity > 0) {
    signalBars.push({
      label: 'Semantic',
      pct: Math.min(100, exp.semantic_similarity * 100),
      display: exp.semantic_similarity.toFixed(3),
    });
  }
  if (exp.title_match_ratio > 0) {
    signalBars.push({
      label: 'Title match',
      pct: Math.min(100, exp.title_match_ratio * 100),
      display: `${Math.round(exp.title_match_ratio * 100)}%`,
    });
  }
  if ((exp.anchor_match_ratio ?? 0) > 0) {
    const ar = exp.anchor_match_ratio ?? 0;
    signalBars.push({
      label: 'Anchor text',
      pct: Math.min(100, ar * 100),
      display: `${Math.round(ar * 100)}%`,
    });
  }
  if ((exp.pagerank_score ?? 0) > 0) {
    const pr = exp.pagerank_score ?? 0;
    signalBars.push({
      label: 'PageRank',
      pct: Math.min(100, pr * 100),
      display: pr.toFixed(3),
    });
  }
  if ((exp.proximity_score ?? 0) > 0) {
    const px = exp.proximity_score ?? 0;
    signalBars.push({
      label: 'Proximity',
      pct: Math.min(100, px * 100),
      display: px.toFixed(3),
    });
  }
  if (exp.freshness_score > 0) {
    signalBars.push({
      label: 'Freshness',
      pct: Math.min(100, exp.freshness_score * 100),
      display: exp.freshness_score.toFixed(2),
    });
  }

  return (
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
        {exp.rrf_keyword_rank !== null && <span>RRF KW#{exp.rrf_keyword_rank}</span>}
        {exp.rrf_semantic_rank !== null && <span>RRF Sem#{exp.rrf_semantic_rank}</span>}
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

      {signalBars.length > 0 && (
        <div className="mb-3 space-y-1.5" aria-label="Normalized signal bars">
          {signalBars.map((bar) => (
            <div key={bar.label} className="flex items-center gap-2 text-[11px]">
              <span className="w-20 shrink-0 text-[var(--fg-muted)]">{bar.label}</span>
              <div className="h-2 flex-1 overflow-hidden rounded-full bg-[var(--bg)]">
                <div
                  className="h-full rounded-full bg-[var(--accent)]"
                  style={{ width: `${Math.max(4, Math.round(bar.pct))}%` }}
                />
              </div>
              <span className="w-12 shrink-0 text-right font-mono text-[var(--fg)]">
                {bar.display}
              </span>
            </div>
          ))}
        </div>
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
                <tr key={term.term} className="border-b border-[var(--border)]/50 last:border-0">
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
  );
}
