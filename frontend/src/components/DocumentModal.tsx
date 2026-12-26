import { useEffect, useRef, useState } from 'react';
import { ExternalLink, Trash2, X } from 'lucide-react';
import type { DocumentDetail } from '../types/search';
import { formatDisplayDate, isSafeHttpUrl } from '../utils/format';
import { useFocusTrap } from '../hooks/useFocusTrap';

interface DocumentModalProps {
  document: DocumentDetail | null;
  loading: boolean;
  error: string | null;
  onClose: () => void;
  canDelete?: boolean;
  onDelete?: (documentId: number) => void;
}

export function DocumentModal({
  document: doc,
  loading,
  error,
  onClose,
  canDelete = false,
  onDelete,
}: DocumentModalProps) {
  const isOpen = Boolean(doc || loading || error);
  const [confirmingDelete, setConfirmingDelete] = useState(false);
  const closeBtnRef = useRef<HTMLButtonElement>(null);
  const dialogRef = useRef<HTMLDivElement>(null);
  const previousFocusRef = useRef<HTMLElement | null>(null);
  const onCloseRef = useRef(onClose);

  useFocusTrap(dialogRef, isOpen);

  useEffect(() => {
    onCloseRef.current = onClose;
  }, [onClose]);

  useEffect(() => {
    if (!isOpen) return;
    previousFocusRef.current =
      document.activeElement instanceof HTMLElement ? document.activeElement : null;
    closeBtnRef.current?.focus();

    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onCloseRef.current();
    };
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('keydown', onKey);
      previousFocusRef.current?.focus();
    };
  }, [isOpen]);

  if (!isOpen) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4"
      role="dialog"
      aria-modal="true"
      aria-labelledby="document-modal-title"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        ref={dialogRef}
        className="max-h-[90vh] w-full max-w-2xl overflow-y-auto rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-6 shadow-2xl"
      >
        <div className="flex items-start justify-between gap-4 border-b border-[var(--border)] pb-3">
          <div className="min-w-0">
            <h2 id="document-modal-title" className="break-words text-lg font-semibold">
              {doc ? doc.title || doc.url : 'Document Inspector'}
            </h2>
            {doc && (
              <p className="mt-1 break-all font-mono text-xs text-[var(--fg-muted)]">
                {doc.normalized_url}
              </p>
            )}
          </div>
          <button
            ref={closeBtnRef}
            type="button"
            onClick={onClose}
            aria-label="Close document inspector"
            className="shrink-0 rounded-lg p-1.5 text-[var(--fg-muted)] hover:bg-[var(--surface-muted)] hover:text-[var(--fg)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
          >
            <X className="h-5 w-5" aria-hidden="true" />
          </button>
        </div>

        <div className="mt-4 space-y-4 text-sm">
          {loading && <p className="text-[var(--fg-muted)]">Loading indexed document…</p>}
          {error && (
            <p
              role="alert"
              className="rounded-lg bg-red-500/15 px-3 py-2 text-xs text-red-700 dark:text-red-300"
            >
              {error}
            </p>
          )}
          {doc && (
            <>
              <div className="grid grid-cols-2 gap-2 rounded-xl border border-[var(--border)] bg-[var(--surface-muted)] p-3 font-mono text-xs sm:grid-cols-4">
                <div className="truncate">Domain: {doc.domain}</div>
                <div>HTTP: {doc.http_status}</div>
                <div>Tokens: {doc.token_count}</div>
                <div>Words: {doc.word_count}</div>
                <div>Lang: {doc.language || 'n/a'}</div>
                <div>Type: {doc.file_type || doc.doc_type || 'web'}</div>
                <div className="truncate">Author: {doc.author || 'n/a'}</div>
                <div className="truncate">Pub: {doc.publisher || 'n/a'}</div>
                <div className="col-span-2">Crawled: {formatDisplayDate(doc.crawled_at)}</div>
                <div className="col-span-2 truncate">
                  Hash: {doc.content_hash ? `${doc.content_hash.slice(0, 16)}…` : 'n/a'}
                </div>
              </div>

              <p className="rounded-lg bg-[var(--surface-muted)] px-3 py-1.5 text-[11px] text-[var(--fg-muted)]">
                Safe extracted-text view — scripts and active HTML are stripped; this is not a
                byte-exact snapshot of the original page.
              </p>

              {doc.headings.length > 0 && (
                <div>
                  <h3 className="mb-1.5 text-xs font-semibold uppercase tracking-wide text-[var(--fg-muted)]">
                    Extracted Headings ({doc.headings.length})
                  </h3>
                  <ul className="max-h-40 space-y-1 overflow-y-auto text-xs">
                    {doc.headings.map((h, i) => (
                      <li key={`${i}-${h.text}`} className="font-mono text-[var(--fg-muted)]">
                        <span className="mr-2 rounded bg-[var(--surface-muted)] px-1 text-[var(--fg)]">
                          H{h.level}
                        </span>
                        {h.text}
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              <div>
                <h3 className="mb-1.5 text-xs font-semibold uppercase tracking-wide text-[var(--fg-muted)]">
                  Extracted Text
                </h3>
                <div className="max-h-72 overflow-y-auto whitespace-pre-wrap rounded-xl border border-[var(--border)] bg-[var(--bg)] p-3.5 text-xs leading-relaxed">
                  {doc.main_text || 'No body text extracted.'}
                </div>
              </div>

              <div className="flex flex-wrap items-center justify-end gap-2">
                {canDelete &&
                  onDelete &&
                  (confirmingDelete ? (
                    <div className="flex items-center gap-1.5">
                      <span className="text-xs text-red-600 dark:text-red-400">
                        Delete permanently?
                      </span>
                      <button
                        type="button"
                        onClick={() => {
                          setConfirmingDelete(false);
                          onDelete(doc.id);
                        }}
                        className="rounded-lg bg-red-600 px-3 py-1.5 text-xs font-medium text-white"
                      >
                        Confirm Delete
                      </button>
                      <button
                        type="button"
                        onClick={() => setConfirmingDelete(false)}
                        className="rounded-lg border border-[var(--border)] px-2.5 py-1.5 text-xs"
                      >
                        Cancel
                      </button>
                    </div>
                  ) : (
                    <button
                      type="button"
                      onClick={() => setConfirmingDelete(true)}
                      className="inline-flex items-center gap-1.5 rounded-xl border border-red-400/50 px-3.5 py-2 text-xs font-medium text-red-600 hover:bg-red-500/10 dark:text-red-400"
                    >
                      <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                      Delete Document
                    </button>
                  ))}
                {isSafeHttpUrl(doc.url) && (
                  <a
                    href={doc.url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex items-center gap-1.5 rounded-xl bg-[var(--accent)] px-4 py-2 text-xs font-medium text-[var(--accent-fg)]"
                  >
                    Open Original URL
                    <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
                  </a>
                )}
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
