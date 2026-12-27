import { Code2, Keyboard, ShieldCheck } from 'lucide-react';

interface FooterProps {
  version?: string;
  onOpenShortcuts: () => void;
}

export function Footer({ version = '1.1.0', onOpenShortcuts }: FooterProps) {
  return (
    <footer className="mt-12 border-t border-[var(--border)] bg-[var(--surface)]/60">
      <div className="mx-auto flex max-w-5xl flex-wrap items-center justify-between gap-3 px-4 py-4 text-xs text-[var(--fg-muted)]">
        <div className="flex flex-wrap items-center gap-2">
          <span className="inline-flex items-center gap-1 font-medium text-[var(--fg)]">
            <ShieldCheck className="h-3.5 w-3.5 text-[var(--accent)]" aria-hidden="true" />
            Private Search Engine
          </span>
          <span className="font-mono text-[11px]">v{version}</span>
          <span aria-hidden="true">·</span>
          <span>
            Created by{' '}
            <a
              href="https://github.com/whynotayush"
              target="_blank"
              rel="noopener noreferrer"
              className="font-medium text-[var(--fg)] underline-offset-2 hover:text-[var(--accent)] hover:underline"
            >
              Ayush Anshuman Rout (@whynotayush)
            </a>
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <button
            type="button"
            onClick={onOpenShortcuts}
            className="inline-flex items-center gap-1 rounded-lg border border-[var(--border)] px-2.5 py-1 text-[11px] font-medium hover:bg-[var(--surface-muted)] hover:text-[var(--fg)]"
          >
            <Keyboard className="h-3.5 w-3.5" aria-hidden="true" />
            Shortcuts
          </button>
          <a
            href="https://github.com/whynotayush/PrivateSearchEngine"
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1 text-[11px] font-medium hover:text-[var(--accent)] hover:underline"
          >
            <Code2 className="h-3.5 w-3.5" aria-hidden="true" />
            Source
          </a>
          <span className="font-mono text-[10px]">MIT OR Apache-2.0</span>
        </div>
      </div>
    </footer>
  );
}
