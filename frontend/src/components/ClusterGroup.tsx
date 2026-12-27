import { useState } from 'react';
import { ChevronDown, ChevronUp, Layers } from 'lucide-react';
import type { SearchResultItem } from '../types/search';
import { isSafeHttpUrl } from '../utils/format';

interface ClusterGroupProps {
  members: SearchResultItem[];
  onInspectDocument: (documentId: number) => void;
}

export function ClusterGroup({ members, onInspectDocument }: ClusterGroupProps) {
  const [open, setOpen] = useState(false);
  if (members.length === 0) return null;

  return (
    <div className="mt-3 border-t border-[var(--border)] pt-2.5 text-xs">
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((prev) => !prev)}
        className="inline-flex items-center gap-1.5 font-medium text-[var(--fg-muted)] hover:text-[var(--fg)]"
      >
        <Layers className="h-3.5 w-3.5 text-[var(--accent)]" aria-hidden="true" />
        Similar / syndicated results ({members.length})
        {open ? (
          <ChevronUp className="h-3.5 w-3.5" aria-hidden="true" />
        ) : (
          <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
        )}
      </button>
      {open && (
        <ul className="mt-2 space-y-1.5 pl-4">
          {members.map((m) => (
            <li key={m.document_id} className="flex flex-wrap items-center justify-between gap-2">
              <div className="min-w-0">
                {isSafeHttpUrl(m.url) ? (
                  <a
                    href={m.url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="font-medium text-[var(--accent)] hover:underline"
                  >
                    {m.title}
                  </a>
                ) : (
                  <span className="font-medium">{m.title}</span>
                )}
                <span className="ml-2 font-mono text-[11px] text-[var(--fg-muted)]">
                  {m.domain}
                </span>
              </div>
              <button
                type="button"
                onClick={() => onInspectDocument(m.document_id)}
                className="shrink-0 rounded border border-[var(--border)] px-2 py-0.5 text-[11px]"
              >
                Inspect
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
