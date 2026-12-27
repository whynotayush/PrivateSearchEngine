import { useState } from 'react';
import { ExternalLink, Trash2 } from 'lucide-react';
import type { DocumentDetail } from '../types/search';
import { formatDisplayDate, isSafeHttpUrl } from '../utils/format';
import { ModalShell } from './ModalShell';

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
  const [confirmingDocId, setConfirmingDocId] = useState<number | null>(null);
  const confirmingDelete = doc !== null && confirmingDocId === doc.id;

  const handleClose = () => {
    setConfirmingDocId(null);
    onClose();
  };

  return (
    <ModalShell
      open={isOpen}
      onClose={handleClose}
      titleId="document-modal-title"
      title={doc ? doc.title || doc.url : 'Document Inspector'}
      closeLabel="Close document inspector"
    >
      {doc && (
        <p className="mt-1 break-all font-mono text-xs text-[var(--fg-muted)]">
          {doc.normalized_url}
        </p>
      )}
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

            {doc.code_symbols && doc.code_symbols.length > 0 && (
              <div>
                <h3 className="mb-1.5 text-xs font-semibold uppercase tracking-wide text-[var(--fg-muted)]">
                  Code Symbols ({doc.code_symbols.length})
                  {doc.programming_lang ? ` · ${doc.programming_lang}` : ''}
                </h3>
                <div className="flex flex-wrap gap-1.5">
                  {doc.code_symbols.slice(0, 24).map((sym) => (
                    <span
                      key={sym}
                      className="rounded bg-[var(--surface-muted)] px-1.5 py-0.5 font-mono text-[11px]"
                    >
                      {sym}
                    </span>
                  ))}
                </div>
              </div>
            )}

            {doc.entities && doc.entities.length > 0 && (
              <div>
                <h3 className="mb-1.5 text-xs font-semibold uppercase tracking-wide text-[var(--fg-muted)]">
                  Structured Entities ({doc.entities.length})
                </h3>
                <ul className="space-y-1 text-xs">
                  {doc.entities.slice(0, 6).map((ent, idx) => (
                    <li
                      key={`${ent.name}-${idx}`}
                      className="rounded-lg border border-[var(--border)] px-3 py-1.5"
                    >
                      <strong>{ent.name}</strong>{' '}
                      <span className="font-mono text-[11px] text-[var(--fg-muted)]">
                        ({ent.entity_type} · {ent.source_format})
                      </span>
                    </li>
                  ))}
                </ul>
              </div>
            )}

            {doc.images && doc.images.length > 0 && (
              <div>
                <h3 className="mb-1.5 text-xs font-semibold uppercase tracking-wide text-[var(--fg-muted)]">
                  Extracted Image Metadata ({doc.images.length} · not auto-loaded)
                </h3>
                <ul className="max-h-32 space-y-1 overflow-y-auto font-mono text-[11px] text-[var(--fg-muted)]">
                  {doc.images.slice(0, 8).map((img, idx) => (
                    <li key={`${img.image_url}-${idx}`} className="truncate">
                      {img.alt_text || 'image'} — {img.image_url}
                    </li>
                  ))}
                </ul>
              </div>
            )}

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
                        setConfirmingDocId(null);
                        onDelete(doc.id);
                      }}
                      className="rounded-lg bg-red-600 px-3 py-1.5 text-xs font-medium text-white"
                    >
                      Confirm Delete
                    </button>
                    <button
                      type="button"
                      onClick={() => setConfirmingDocId(null)}
                      className="rounded-lg border border-[var(--border)] px-2.5 py-1.5 text-xs"
                    >
                      Cancel
                    </button>
                  </div>
                ) : (
                  <button
                    type="button"
                    onClick={() => setConfirmingDocId(doc.id)}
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
    </ModalShell>
  );
}
