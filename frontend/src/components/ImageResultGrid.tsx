import { useState } from 'react';
import { AlertTriangle, ExternalLink, Eye, Image as ImageIcon } from 'lucide-react';
import { getServerOrigin } from '../services/api';
import type { SearchResultItem } from '../types/search';
import { isSafeHttpUrl, resolveImageSrc } from '../utils/format';

interface ImageResultGridProps {
  results: SearchResultItem[];
  allowExternalPreviews?: boolean;
  onInspectDocument: (documentId: number) => void;
}

export function ImageResultGrid({
  results,
  allowExternalPreviews = false,
  onInspectDocument,
}: ImageResultGridProps) {
  const [loadedIds, setLoadedIds] = useState<Set<number>>(() => new Set());
  const [failedIds, setFailedIds] = useState<Set<number>>(() => new Set());

  const toggleLoad = (docId: number) => {
    setFailedIds((prev) => {
      if (!prev.has(docId)) return prev;
      const next = new Set(prev);
      next.delete(docId);
      return next;
    });
    setLoadedIds((prev) => {
      const next = new Set(prev);
      next.add(docId);
      return next;
    });
  };

  const markFailed = (docId: number) => {
    setFailedIds((prev) => {
      const next = new Set(prev);
      next.add(docId);
      return next;
    });
  };

  return (
    <div
      aria-label="Image search results"
      className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3"
    >
      {results.map((item) => {
        const meta = item.image_meta;
        const rawImgUrl = meta?.proxy_url || meta?.image_url || '';
        const isProxyPath = rawImgUrl.startsWith('/api/v1/images/proxy');
        const resolvedImgUrl = resolveImageSrc(rawImgUrl, getServerOrigin());
        const safeImg = isSafeHttpUrl(rawImgUrl) || isProxyPath;
        const safePage = isSafeHttpUrl(item.url);
        const failed = failedIds.has(item.document_id);
        const showImg =
          safeImg && !failed && (allowExternalPreviews || loadedIds.has(item.document_id));

        return (
          <article
            key={item.document_id}
            className="flex flex-col overflow-hidden rounded-2xl border border-[var(--border)] bg-[var(--surface)]"
          >
            <div className="flex h-40 items-center justify-center bg-[var(--surface-muted)] p-3 text-center">
              {showImg ? (
                <img
                  src={resolvedImgUrl}
                  alt={meta?.alt_text || item.title}
                  loading="lazy"
                  referrerPolicy="no-referrer"
                  onError={() => markFailed(item.document_id)}
                  className="max-h-full max-w-full rounded object-contain"
                />
              ) : failed ? (
                <div className="space-y-1.5">
                  <AlertTriangle className="mx-auto h-6 w-6 text-amber-500" aria-hidden="true" />
                  <p className="text-[11px] font-medium text-[var(--fg)]">Preview unavailable</p>
                  <p className="line-clamp-2 text-[10px] text-[var(--fg-muted)]">
                    Blocked by image proxy, CSP, or remote host policy.
                  </p>
                </div>
              ) : (
                <div className="space-y-2">
                  <ImageIcon
                    className="mx-auto h-7 w-7 text-[var(--fg-muted)]"
                    aria-hidden="true"
                  />
                  <p className="line-clamp-2 text-[11px] text-[var(--fg-muted)]">
                    {meta?.alt_text || 'External image blocked by privacy default'}
                  </p>
                  {safeImg && (
                    <button
                      type="button"
                      onClick={() => toggleLoad(item.document_id)}
                      className="inline-flex min-h-[32px] items-center gap-1 rounded-lg border border-[var(--border)] bg-[var(--surface)] px-2.5 py-1 text-[11px] font-medium hover:border-[var(--accent)]"
                    >
                      <Eye className="h-3 w-3" aria-hidden="true" />
                      Load preview
                    </button>
                  )}
                </div>
              )}
            </div>
            <div className="flex flex-1 flex-col gap-1 p-3 text-xs">
              <div className="truncate font-semibold">{item.title}</div>
              <div className="flex items-center justify-between gap-2 font-mono text-[11px] text-[var(--fg-muted)]">
                <span className="truncate">{item.domain}</span>
                {meta?.width && meta?.height && (
                  <span className="shrink-0">
                    {meta.width}×{meta.height}
                  </span>
                )}
              </div>
              <div className="mt-auto flex items-center gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => onInspectDocument(item.document_id)}
                  className="rounded border border-[var(--border)] px-2 py-0.5 text-[11px] hover:bg-[var(--surface-muted)]"
                >
                  Inspect
                </button>
                {safePage && (
                  <a
                    href={item.url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex items-center gap-1 text-[11px] text-[var(--accent)] hover:underline"
                  >
                    Page
                    <ExternalLink className="h-3 w-3" aria-hidden="true" />
                  </a>
                )}
              </div>
            </div>
          </article>
        );
      })}
    </div>
  );
}
