import { useState } from 'react';
import { Calculator, Check, Copy } from 'lucide-react';
import type { InstantAnswer } from '../types/search';

interface InstantAnswerCardProps {
  answer: InstantAnswer;
}

const KIND_LABELS: Record<string, string> = {
  calculator: 'Local Calculator',
  unit_conversion: 'Unit Conversion',
  base_conversion: 'Base Conversion',
};

export function InstantAnswerCard({ answer }: InstantAnswerCardProps) {
  const [copied, setCopied] = useState(false);

  const handleCopy = async () => {
    if (!navigator.clipboard?.writeText) return;
    try {
      await navigator.clipboard.writeText(answer.value);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      // Clipboard API may be blocked in non-HTTPS contexts
    }
  };

  return (
    <section
      aria-label="Local instant answer"
      className="rounded-2xl border border-[var(--accent)]/35 bg-[var(--surface)] p-5 shadow-sm"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="inline-flex items-center gap-1.5 rounded-full bg-[var(--accent)]/10 px-2.5 py-0.5 text-[11px] font-medium text-[var(--accent)]">
            <Calculator className="h-3 w-3" aria-hidden="true" />
            {KIND_LABELS[answer.kind] ?? 'Instant Answer'} · Zero External Calls
          </div>
          <p className="mt-2 font-mono text-xs text-[var(--fg-muted)]">{answer.expression}</p>
          <p className="mt-1 break-all font-mono text-2xl font-bold tracking-tight sm:text-3xl">
            {answer.value}
          </p>
          <p className="mt-1 text-[11px] text-[var(--fg-muted)]">{answer.detail}</p>
        </div>

        <button
          type="button"
          onClick={() => void handleCopy()}
          aria-label="Copy instant answer value"
          className="inline-flex shrink-0 items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--surface-muted)] px-3 py-1.5 text-xs font-medium hover:border-[var(--accent)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
        >
          {copied ? (
            <>
              <Check className="h-3.5 w-3.5 text-emerald-500" aria-hidden="true" />
              Copied
            </>
          ) : (
            <>
              <Copy className="h-3.5 w-3.5" aria-hidden="true" />
              Copy
            </>
          )}
        </button>
      </div>
    </section>
  );
}
