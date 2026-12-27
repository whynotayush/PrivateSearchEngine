import { ModalShell } from './ModalShell';

interface ShortcutsModalProps {
  open: boolean;
  onClose: () => void;
}

const SHORTCUTS: Array<{ keys: string; description: string }> = [
  { keys: '/', description: 'Focus search input from anywhere' },
  { keys: 'j / k', description: 'Move focus down / up through search results' },
  { keys: 'Enter', description: 'Open the focused search result in a new tab' },
  { keys: '← / →', description: 'Switch search verticals when tab bar is focused' },
  { keys: '?', description: 'Open this keyboard shortcuts & credits dialog' },
  { keys: 'Esc', description: 'Close active dialog or suggestion dropdown' },
];

export function ShortcutsModal({ open, onClose }: ShortcutsModalProps) {
  return (
    <ModalShell
      open={open}
      onClose={onClose}
      titleId="shortcuts-modal-title"
      title="Keyboard Shortcuts & About"
      closeLabel="Close shortcuts"
      maxWidthClass="max-w-md"
    >
      <ul className="mt-4 divide-y divide-[var(--border)] text-xs">
        {SHORTCUTS.map((item) => (
          <li key={item.keys} className="flex items-center justify-between gap-4 py-2.5">
            <span className="text-[var(--fg-muted)]">{item.description}</span>
            <kbd className="shrink-0 rounded-md border border-[var(--border)] bg-[var(--surface-muted)] px-2 py-0.5 font-mono text-[11px] font-semibold text-[var(--fg)]">
              {item.keys}
            </kbd>
          </li>
        ))}
      </ul>

      <div className="mt-4 rounded-xl border border-[var(--border)] bg-[var(--surface-muted)]/60 p-3 text-xs text-[var(--fg-muted)]">
        <p className="font-semibold text-[var(--fg)]">Private Search Engine</p>
        <p className="mt-1">
          Independent, zero-tracker search platform created by{' '}
          <a
            href="https://github.com/whynotayush"
            target="_blank"
            rel="noopener noreferrer"
            className="font-medium text-[var(--accent)] hover:underline"
          >
            Ayush Anshuman Rout (@whynotayush)
          </a>
          . Dual-licensed under MIT OR Apache-2.0.
        </p>
      </div>
    </ModalShell>
  );
}
