import { useCallback, useEffect, useRef, useState } from 'react';
import {
  Bookmark,
  FolderKanban,
  Layers,
  Play,
  RefreshCw,
  Rss,
  Search,
  Trash2,
  Upload,
  X,
} from 'lucide-react';
import {
  ApiError,
  createCollection,
  createSavedSearch,
  createSession,
  createSource,
  deleteBookmark,
  deleteCollection,
  deleteSavedSearch,
  deleteSession,
  deleteSource,
  fetchBookmarks,
  fetchCollections,
  fetchSavedSearches,
  fetchSessions,
  fetchSources,
  syncSource,
  uploadDocumentFile,
} from '../services/api';
import type {
  BookmarkItem,
  CollectionItem,
  ContentSourceItem,
  ResearchSessionItem,
  SavedSearchItem,
} from '../types/search';
import { useFocusTrap } from '../hooks/useFocusTrap';

type WorkspaceTab = 'collections' | 'sources' | 'upload' | 'bookmarks' | 'saved' | 'sessions';

interface WorkspaceModalProps {
  open: boolean;
  onClose: () => void;
  adminToken: string;
  currentQuery: string;
  onRunQuery: (query: string, collectionId?: number) => void;
  onIndexChanged: () => void;
}

export function WorkspaceModal({
  open,
  onClose,
  adminToken,
  currentQuery,
  onRunQuery,
  onIndexChanged,
}: WorkspaceModalProps) {
  const [tab, setTab] = useState<WorkspaceTab>('collections');
  const [collections, setCollections] = useState<CollectionItem[]>([]);
  const [sources, setSources] = useState<ContentSourceItem[]>([]);
  const [bookmarks, setBookmarks] = useState<BookmarkItem[]>([]);
  const [savedSearches, setSavedSearches] = useState<SavedSearchItem[]>([]);
  const [sessions, setSessions] = useState<ResearchSessionItem[]>([]);

  const [newCollectionName, setNewCollectionName] = useState('');
  const [newSourceName, setNewSourceName] = useState('');
  const [newSourceType, setNewSourceType] = useState('rss');
  const [newSourceLocator, setNewSourceLocator] = useState('');
  const [newSourceCollection, setNewSourceCollection] = useState<string>('');
  const [uploadCollection, setUploadCollection] = useState<string>('');
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [newSavedName, setNewSavedName] = useState('');
  const [newSessionName, setNewSessionName] = useState('');
  const [newSessionDesc, setNewSessionDesc] = useState('');

  const [status, setStatus] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const closeRef = useRef<HTMLButtonElement>(null);
  const dialogRef = useRef<HTMLDivElement>(null);
  const onCloseRef = useRef(onClose);
  useFocusTrap(dialogRef, open);

  useEffect(() => {
    onCloseRef.current = onClose;
  }, [onClose]);

  const loadAll = useCallback(async () => {
    try {
      const [cols, srcs, bms, sss, ses] = await Promise.all([
        fetchCollections(adminToken),
        fetchSources(adminToken),
        fetchBookmarks(adminToken),
        fetchSavedSearches(adminToken),
        fetchSessions(adminToken),
      ]);
      setCollections(cols);
      setSources(srcs);
      setBookmarks(bms);
      setSavedSearches(sss);
      setSessions(ses);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to load workspace data.');
    }
  }, [adminToken]);

  useEffect(() => {
    if (!open) return;
    let active = true;
    closeRef.current?.focus();
    Promise.all([
      fetchCollections(adminToken),
      fetchSources(adminToken),
      fetchBookmarks(adminToken),
      fetchSavedSearches(adminToken),
      fetchSessions(adminToken),
    ])
      .then(([cols, srcs, bms, sss, ses]) => {
        if (!active) return;
        setCollections(cols);
        setSources(srcs);
        setBookmarks(bms);
        setSavedSearches(sss);
        setSessions(ses);
      })
      .catch((err) => {
        if (!active) return;
        setError(err instanceof ApiError ? err.message : 'Unable to load workspace data.');
      });
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onCloseRef.current();
    };
    window.addEventListener('keydown', onKey);
    return () => {
      active = false;
      window.removeEventListener('keydown', onKey);
    };
  }, [open, adminToken]);

  if (!open) return null;

  const handleAction = async (fn: () => Promise<void>, okMsg: string) => {
    setBusy(true);
    setError(null);
    setStatus(null);
    try {
      await fn();
      setStatus(okMsg);
      await loadAll();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Operation failed.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4"
      role="dialog"
      aria-modal="true"
      aria-labelledby="workspace-modal-title"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        ref={dialogRef}
        className="max-h-[90vh] w-full max-w-3xl overflow-y-auto rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-6 shadow-2xl"
      >
        <div className="flex items-center justify-between border-b border-[var(--border)] pb-3">
          <div className="flex items-center gap-2">
            <Layers className="h-5 w-5 text-[var(--accent)]" aria-hidden="true" />
            <h2 id="workspace-modal-title" className="text-lg font-semibold">
              Research Workspace &amp; Sources
            </h2>
          </div>
          <button
            ref={closeRef}
            type="button"
            onClick={onClose}
            aria-label="Close workspace"
            className="rounded-lg p-1.5 text-[var(--fg-muted)] hover:bg-[var(--surface-muted)]"
          >
            <X className="h-5 w-5" aria-hidden="true" />
          </button>
        </div>

        <div className="mt-4 flex flex-wrap gap-1.5" role="tablist" aria-label="Workspace sections">
          {(
            [
              ['collections', 'Collections'],
              ['sources', 'Sources'],
              ['upload', 'Upload Doc'],
              ['bookmarks', 'Bookmarks'],
              ['saved', 'Saved Searches'],
              ['sessions', 'Sessions'],
            ] as const
          ).map(([id, label]) => (
            <button
              key={id}
              type="button"
              role="tab"
              aria-selected={tab === id}
              onClick={() => setTab(id)}
              className={`rounded-lg px-3 py-1.5 text-xs font-medium ${
                tab === id
                  ? 'bg-[var(--accent)] text-[var(--accent-fg)]'
                  : 'bg-[var(--surface-muted)] text-[var(--fg)]'
              }`}
            >
              {label}
            </button>
          ))}
        </div>

        {status && (
          <p
            role="status"
            className="mt-3 rounded-lg bg-emerald-500/15 px-3 py-2 text-xs text-emerald-700 dark:text-emerald-300"
          >
            {status}
          </p>
        )}
        {error && (
          <p
            role="alert"
            className="mt-3 rounded-lg bg-red-500/15 px-3 py-2 text-xs text-red-700 dark:text-red-300"
          >
            {error}
          </p>
        )}

        <div className="mt-4 space-y-4 text-xs">
          {tab === 'collections' && (
            <>
              <div className="flex flex-wrap gap-2">
                <input
                  type="text"
                  value={newCollectionName}
                  onChange={(e) => setNewCollectionName(e.target.value)}
                  placeholder="Collection name (e.g. Research)"
                  className="min-w-0 flex-1 rounded-lg border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5"
                />
                <button
                  type="button"
                  disabled={busy || !newCollectionName.trim()}
                  onClick={() =>
                    void handleAction(async () => {
                      await createCollection({ name: newCollectionName.trim() }, adminToken);
                      setNewCollectionName('');
                    }, 'Collection created (requires index/admin key in protected mode).')
                  }
                  className="inline-flex items-center gap-1 rounded-lg bg-[var(--accent)] px-3 py-1.5 font-medium text-[var(--accent-fg)] disabled:opacity-50"
                >
                  <FolderKanban className="h-3.5 w-3.5" aria-hidden="true" />
                  Create
                </button>
              </div>
              {collections.length === 0 ? (
                <p className="text-[var(--fg-muted)]">No collections created yet.</p>
              ) : (
                <ul className="space-y-2">
                  {collections.map((c) => (
                    <li
                      key={c.id}
                      className="flex items-center justify-between gap-2 rounded-lg border border-[var(--border)] px-3 py-2"
                    >
                      <div>
                        <div className="font-semibold">{c.name}</div>
                        <div className="font-mono text-[11px] text-[var(--fg-muted)]">
                          {c.document_count} doc(s) · {c.source_count} source(s)
                        </div>
                      </div>
                      <div className="flex gap-1.5">
                        <button
                          type="button"
                          onClick={() => {
                            onRunQuery(currentQuery || '*', c.id);
                            onClose();
                          }}
                          className="rounded border border-[var(--border)] px-2 py-1"
                        >
                          Search
                        </button>
                        <button
                          type="button"
                          aria-label={`Delete collection ${c.name}`}
                          onClick={() =>
                            void handleAction(
                              () => deleteCollection(c.id, adminToken),
                              `Deleted collection '${c.name}'.`,
                            )
                          }
                          className="rounded border border-red-400/50 p-1 text-red-600 dark:text-red-400"
                        >
                          <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                        </button>
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </>
          )}

          {tab === 'sources' && (
            <>
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-4">
                <input
                  type="text"
                  value={newSourceName}
                  onChange={(e) => setNewSourceName(e.target.value)}
                  placeholder="Source label"
                  className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5"
                />
                <select
                  aria-label="Source type"
                  value={newSourceType}
                  onChange={(e) => setNewSourceType(e.target.value)}
                  className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5"
                >
                  <option value="rss">RSS Feed</option>
                  <option value="atom">Atom Feed</option>
                  <option value="sitemap">XML Sitemap</option>
                  <option value="web">Website</option>
                  <option value="url">Single URL</option>
                  <option value="local_dir">Local Dir (allowlisted)</option>
                </select>
                <input
                  type="text"
                  value={newSourceLocator}
                  onChange={(e) => setNewSourceLocator(e.target.value)}
                  placeholder="https://example.org/feed.xml"
                  className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5 font-mono"
                />
                <select
                  aria-label="Source collection"
                  value={newSourceCollection}
                  onChange={(e) => setNewSourceCollection(e.target.value)}
                  className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5"
                >
                  <option value="">No collection</option>
                  {collections.map((c) => (
                    <option key={c.id} value={String(c.id)}>
                      {c.name}
                    </option>
                  ))}
                </select>
              </div>
              <button
                type="button"
                disabled={busy || !newSourceName.trim() || !newSourceLocator.trim()}
                onClick={() =>
                  void handleAction(async () => {
                    await createSource(
                      {
                        name: newSourceName.trim(),
                        source_type: newSourceType,
                        locator: newSourceLocator.trim(),
                        collection_id: newSourceCollection ? Number(newSourceCollection) : null,
                      },
                      adminToken,
                    );
                    setNewSourceName('');
                    setNewSourceLocator('');
                  }, 'Content source registered.')
                }
                className="inline-flex items-center gap-1 rounded-lg bg-[var(--accent)] px-3 py-1.5 font-medium text-[var(--accent-fg)] disabled:opacity-50"
              >
                <Rss className="h-3.5 w-3.5" aria-hidden="true" />
                Add Source
              </button>
              <ul className="space-y-2">
                {sources.map((s) => (
                  <li
                    key={s.id}
                    className="flex items-center justify-between gap-2 rounded-lg border border-[var(--border)] px-3 py-2"
                  >
                    <div className="min-w-0">
                      <div className="font-semibold">
                        {s.name}{' '}
                        <span className="rounded bg-[var(--surface-muted)] px-1.5 py-0.5 font-mono text-[10px] uppercase">
                          {s.source_type}
                        </span>
                      </div>
                      <div className="truncate font-mono text-[11px] text-[var(--fg-muted)]">
                        {s.locator}
                      </div>
                    </div>
                    <div className="flex shrink-0 gap-1.5">
                      {s.source_type !== 'local_dir' && (
                        <button
                          type="button"
                          onClick={() =>
                            void handleAction(async () => {
                              await syncSource(s.id, adminToken);
                            }, `Queued sync job for '${s.name}'.`)
                          }
                          className="inline-flex items-center gap-1 rounded border border-[var(--border)] px-2 py-1"
                        >
                          <RefreshCw className="h-3 w-3" aria-hidden="true" />
                          Sync
                        </button>
                      )}
                      <button
                        type="button"
                        aria-label={`Delete source ${s.name}`}
                        onClick={() =>
                          void handleAction(
                            () => deleteSource(s.id, adminToken),
                            `Removed source '${s.name}'.`,
                          )
                        }
                        className="rounded border border-red-400/50 p-1 text-red-600 dark:text-red-400"
                      >
                        <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                      </button>
                    </div>
                  </li>
                ))}
              </ul>
            </>
          )}

          {tab === 'upload' && (
            <div className="space-y-3 rounded-xl border border-[var(--border)] p-4">
              <p className="text-[var(--fg-muted)]">
                Safely parse and index local <strong>PDF, DOCX, Markdown, TXT, or HTML</strong>{' '}
                documents (max 10 MB, scripts stripped, ZIP-bomb checked). Requires index/admin API
                key.
              </p>
              <div className="flex flex-wrap items-center gap-3">
                <input
                  type="file"
                  accept=".pdf,.docx,.md,.markdown,.txt,.html,.htm"
                  onChange={(e) => setSelectedFile(e.target.files?.[0] ?? null)}
                  className="text-xs"
                />
                <select
                  aria-label="Target collection"
                  value={uploadCollection}
                  onChange={(e) => setUploadCollection(e.target.value)}
                  className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5"
                >
                  <option value="">No collection</option>
                  {collections.map((c) => (
                    <option key={c.id} value={String(c.id)}>
                      {c.name}
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  disabled={busy || !selectedFile}
                  onClick={() => {
                    if (!selectedFile) return;
                    void handleAction(async () => {
                      await uploadDocumentFile(
                        selectedFile,
                        uploadCollection ? Number(uploadCollection) : null,
                        adminToken,
                      );
                      setSelectedFile(null);
                      onIndexChanged();
                    }, 'Document parsed and indexed.');
                  }}
                  className="inline-flex items-center gap-1 rounded-lg bg-[var(--accent)] px-3 py-1.5 font-medium text-[var(--accent-fg)] disabled:opacity-50"
                >
                  <Upload className="h-3.5 w-3.5" aria-hidden="true" />
                  Upload &amp; Index
                </button>
              </div>
            </div>
          )}

          {tab === 'bookmarks' && (
            <>
              <div className="flex items-center justify-between">
                <span className="text-[var(--fg-muted)]">{bookmarks.length} saved bookmark(s)</span>
                <a
                  href="/api/v1/bookmarks/export"
                  download="bookmarks.json"
                  className="rounded border border-[var(--border)] px-2.5 py-1 hover:bg-[var(--surface-muted)]"
                >
                  Export JSON
                </a>
              </div>
              <ul className="space-y-2">
                {bookmarks.map((b) => (
                  <li
                    key={b.id}
                    className="flex items-center justify-between gap-2 rounded-lg border border-[var(--border)] px-3 py-2"
                  >
                    <div className="min-w-0">
                      <a
                        href={b.url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="inline-flex items-center gap-1 font-semibold text-[var(--accent)] hover:underline"
                      >
                        <Bookmark className="h-3 w-3 shrink-0" aria-hidden="true" />
                        <span className="truncate">{b.title}</span>
                      </a>
                      <div className="truncate font-mono text-[11px] text-[var(--fg-muted)]">
                        {b.url}
                      </div>
                      {b.notes && <p className="mt-0.5 text-[11px]">{b.notes}</p>}
                    </div>
                    <button
                      type="button"
                      aria-label={`Remove bookmark ${b.title}`}
                      onClick={() =>
                        void handleAction(
                          () => deleteBookmark(b.id, adminToken),
                          'Bookmark removed.',
                        )
                      }
                      className="rounded border border-red-400/50 p-1 text-red-600 dark:text-red-400"
                    >
                      <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                    </button>
                  </li>
                ))}
              </ul>
            </>
          )}

          {tab === 'saved' && (
            <>
              <div className="flex flex-wrap gap-2">
                <input
                  type="text"
                  value={newSavedName}
                  onChange={(e) => setNewSavedName(e.target.value)}
                  placeholder={`Save current query "${currentQuery || '…'}"`}
                  className="min-w-0 flex-1 rounded-lg border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5"
                />
                <button
                  type="button"
                  disabled={busy || !newSavedName.trim() || !currentQuery.trim()}
                  onClick={() =>
                    void handleAction(async () => {
                      await createSavedSearch(
                        {
                          name: newSavedName.trim(),
                          query_text: currentQuery.trim(),
                          mode: 'keyword',
                        },
                        adminToken,
                      );
                      setNewSavedName('');
                    }, 'Saved search created.')
                  }
                  className="inline-flex items-center gap-1 rounded-lg bg-[var(--accent)] px-3 py-1.5 font-medium text-[var(--accent-fg)] disabled:opacity-50"
                >
                  <Search className="h-3.5 w-3.5" aria-hidden="true" />
                  Save Search
                </button>
              </div>
              <ul className="space-y-2">
                {savedSearches.map((s) => (
                  <li
                    key={s.id}
                    className="flex items-center justify-between gap-2 rounded-lg border border-[var(--border)] px-3 py-2"
                  >
                    <div className="min-w-0">
                      <div className="font-semibold">{s.name}</div>
                      <div className="truncate font-mono text-[11px] text-[var(--fg-muted)]">
                        {s.query_text}
                      </div>
                    </div>
                    <div className="flex shrink-0 gap-1.5">
                      <button
                        type="button"
                        onClick={() => {
                          onRunQuery(s.query_text);
                          onClose();
                        }}
                        className="inline-flex items-center gap-1 rounded border border-[var(--border)] px-2 py-1"
                      >
                        <Play className="h-3 w-3" aria-hidden="true" />
                        Run
                      </button>
                      <button
                        type="button"
                        aria-label={`Delete saved search ${s.name}`}
                        onClick={() =>
                          void handleAction(
                            () => deleteSavedSearch(s.id, adminToken),
                            'Saved search removed.',
                          )
                        }
                        className="rounded border border-red-400/50 p-1 text-red-600 dark:text-red-400"
                      >
                        <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                      </button>
                    </div>
                  </li>
                ))}
              </ul>
            </>
          )}

          {tab === 'sessions' && (
            <>
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                <input
                  type="text"
                  value={newSessionName}
                  onChange={(e) => setNewSessionName(e.target.value)}
                  placeholder="Research session name"
                  className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5"
                />
                <input
                  type="text"
                  value={newSessionDesc}
                  onChange={(e) => setNewSessionDesc(e.target.value)}
                  placeholder="Optional goal / notes"
                  className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5"
                />
              </div>
              <button
                type="button"
                disabled={busy || !newSessionName.trim()}
                onClick={() =>
                  void handleAction(async () => {
                    await createSession(
                      {
                        name: newSessionName.trim(),
                        description: newSessionDesc.trim(),
                        queries: currentQuery.trim() ? [currentQuery.trim()] : [],
                      },
                      adminToken,
                    );
                    setNewSessionName('');
                    setNewSessionDesc('');
                  }, 'Research session created.')
                }
                className="rounded-lg bg-[var(--accent)] px-3 py-1.5 font-medium text-[var(--accent-fg)] disabled:opacity-50"
              >
                Create Session
              </button>
              <ul className="space-y-2">
                {sessions.map((ses) => (
                  <li
                    key={ses.id}
                    className="flex items-center justify-between gap-2 rounded-lg border border-[var(--border)] px-3 py-2"
                  >
                    <div className="min-w-0">
                      <div className="font-semibold">{ses.name}</div>
                      {ses.description && (
                        <div className="text-[11px] text-[var(--fg-muted)]">{ses.description}</div>
                      )}
                      {ses.queries.length > 0 && (
                        <div className="mt-1 flex flex-wrap gap-1">
                          {ses.queries.map((q) => (
                            <button
                              key={q}
                              type="button"
                              onClick={() => {
                                onRunQuery(q);
                                onClose();
                              }}
                              className="rounded bg-[var(--surface-muted)] px-1.5 py-0.5 font-mono text-[10px]"
                            >
                              {q}
                            </button>
                          ))}
                        </div>
                      )}
                    </div>
                    <button
                      type="button"
                      aria-label={`Delete session ${ses.name}`}
                      onClick={() =>
                        void handleAction(
                          () => deleteSession(ses.id, adminToken),
                          'Research session removed.',
                        )
                      }
                      className="rounded border border-red-400/50 p-1 text-red-600 dark:text-red-400"
                    >
                      <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                    </button>
                  </li>
                ))}
              </ul>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
