import { useState } from 'react';
import { Check, Code2, Copy, ExternalLink, FileText } from 'lucide-react';
import type { SearchResultItem } from '../types/search';
import { isSafeHttpUrl } from '../utils/format';

interface CodeResultCardProps {
  result: SearchResultItem;
  onInspectDocument: (documentId: number) => void;
  onSelectSymbol?: (sym: string) => void;
}

export function CodeResultCard({ result, onInspectDocument, onSelectSymbol }: CodeResultCardProps) {
  const [copied, setCopied] = useState(false);
  const code = result.code_meta;
  const safeHref = isSafeHttpUrl(result.url);

  const handleCopy = async () => {
    if (!code?.snippet || !navigator.clipboard?.writeText) return;
    try {
      await navigator.clipboard.writeText(code.snippet);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    } catch {
      // Clipboard optional
    }
  };

  return (
    <article className="min-w-0 rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-5">
      <div className="mb-1.5 flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex min-w-0 items-center gap-2">
          <Code2 className="h-4 w-4 shrink-0 text-[var(--accent)]" aria-hidden="true" />
          {(code?.programming_lang || result.programming_lang) && (
            <span className="rounded bg-[var(--accent)]/15 px-2 py-0.5 font-mono text-[11px] font-semibold uppercase text-[var(--accent)]">
              {code?.programming_lang || result.programming_lang}
            </span>
          )}
          <span className="truncate font-mono text-[var(--fg-muted)]">{result.domain}</span>
        </div>
        <span className="font-mono text-[11px] text-[var(--fg-muted)]">
          Score {result.score.toFixed(4)}
        </span>
      </div>

      <h2 className="text-base font-semibold">
        {safeHref ? (
          <a
            href={result.url}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1.5 text-[var(--accent)] hover:underline"
          >
            {result.title}
            <ExternalLink className="h-3.5 w-3.5 shrink-0 opacity-70" aria-hidden="true" />
          </a>
        ) : (
          <span>{result.title}</span>
        )}
      </h2>

      {code?.symbols && code.symbols.length > 0 && (
        <div className="mt-2 flex flex-wrap gap-1.5">
          {code.symbols.slice(0, 12).map((sym) => (
            <button
              key={sym}
              type="button"
              onClick={() => onSelectSymbol?.(sym)}
              className="rounded bg-[var(--surface-muted)] px-1.5 py-0.5 font-mono text-[11px] hover:bg-[var(--accent)] hover:text-[var(--accent-fg)]"
            >
              {sym}
            </button>
          ))}
        </div>
      )}

      {code?.snippet && (
        <div className="relative mt-3 overflow-x-auto rounded-xl border border-[var(--border)] bg-[var(--bg)] p-3 font-mono text-xs leading-relaxed">
          <button
            type="button"
            onClick={() => void handleCopy()}
            aria-label={`Copy code from ${result.title}`}
            className="absolute right-2 top-2 inline-flex items-center gap-1 rounded border border-[var(--border)] bg-[var(--surface)] px-2 py-0.5 text-[10px]"
          >
            {copied ? (
              <>
                <Check className="h-3 w-3 text-emerald-500" aria-hidden="true" />
                Copied
              </>
            ) : (
              <>
                <Copy className="h-3 w-3" aria-hidden="true" />
                Copy
              </>
            )}
          </button>
          <pre className="pr-16">
            <code>{code.snippet}</code>
          </pre>
        </div>
      )}

      <div className="mt-3 flex items-center justify-end gap-2">
        <button
          type="button"
          onClick={() => onInspectDocument(result.document_id)}
          className="inline-flex items-center gap-1 rounded-lg border border-[var(--border)] px-2.5 py-1 text-xs font-medium hover:bg-[var(--surface-muted)]"
        >
          <FileText className="h-3.5 w-3.5" aria-hidden="true" />
          Inspect
        </button>
      </div>
    </article>
  );
}
