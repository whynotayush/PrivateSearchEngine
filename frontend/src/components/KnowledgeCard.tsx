import { BookOpen, ExternalLink } from 'lucide-react';
import type { KnowledgeEntity } from '../types/search';
import { isSafeHttpUrl } from '../utils/format';

interface KnowledgeCardProps {
  entity: KnowledgeEntity;
  onInspectDocument?: (documentId: number) => void;
}

export function KnowledgeCard({ entity, onInspectDocument }: KnowledgeCardProps) {
  const safeHref = isSafeHttpUrl(entity.source_url) ? entity.source_url : null;

  return (
    <aside
      aria-label="Local knowledge card"
      className="rounded-2xl border border-[var(--accent)]/30 bg-[var(--surface)] p-5 shadow-sm"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <div className="inline-flex items-center gap-1.5 rounded-full bg-[var(--accent)]/10 px-2.5 py-0.5 text-[11px] font-medium text-[var(--accent)]">
            <BookOpen className="h-3 w-3" aria-hidden="true" />
            {entity.entity_type} · Local {entity.source_format}
          </div>
          <h2 className="mt-2 text-lg font-bold tracking-tight">{entity.name}</h2>
          {entity.description && (
            <p className="mt-1 text-sm leading-relaxed text-[var(--fg-muted)]">
              {entity.description}
            </p>
          )}
        </div>
      </div>

      {entity.facts.length > 0 && (
        <dl className="mt-3 grid grid-cols-1 gap-x-6 gap-y-1.5 border-t border-[var(--border)] pt-3 text-xs sm:grid-cols-2">
          {entity.facts.map((fact) => (
            <div key={`${fact.label}-${fact.value}`} className="flex gap-2">
              <dt className="shrink-0 font-semibold text-[var(--fg-muted)]">{fact.label}:</dt>
              <dd className="min-w-0 break-words text-[var(--fg)]">{fact.value}</dd>
            </div>
          ))}
        </dl>
      )}

      <div className="mt-3 flex flex-wrap items-center gap-3 border-t border-[var(--border)] pt-2.5 text-xs text-[var(--fg-muted)]">
        <span className="font-mono">{entity.source_domain}</span>
        {safeHref && (
          <a
            href={safeHref}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1 text-[var(--accent)] hover:underline"
          >
            Source
            <ExternalLink className="h-3 w-3" aria-hidden="true" />
          </a>
        )}
        {entity.document_id && onInspectDocument && (
          <button
            type="button"
            onClick={() => onInspectDocument(entity.document_id!)}
            className="text-[var(--accent)] hover:underline"
          >
            Inspect extract
          </button>
        )}
      </div>
    </aside>
  );
}
