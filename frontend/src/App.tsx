import { useCallback, useEffect, useRef, useState } from 'react';
import {
  BarChart3,
  ChevronLeft,
  ChevronRight,
  Clock,
  Download,
  Moon,
  Server,
  Settings,
  ShieldCheck,
  SlidersHorizontal,
  Sun,
} from 'lucide-react';
import { AdminDrawer } from './components/AdminDrawer';
import { CorpusModal } from './components/CorpusModal';
import { DocumentModal } from './components/DocumentModal';
import { FiltersBar } from './components/FiltersBar';
import { InstantAnswerCard } from './components/InstantAnswerCard';
import { ResultCard } from './components/ResultCard';
import { SearchBar } from './components/SearchBar';
import { SettingsModal } from './components/SettingsModal';
import { useLocalHistory } from './hooks/useLocalHistory';
import { useTheme } from './hooks/useTheme';
import {
  ApiError,
  buildExportUrl,
  deleteDocument,
  fetchDocumentDetail,
  fetchHealth,
  fetchSettings,
  searchDocuments,
} from './services/api';
import type {
  ApplicationSettings,
  DocumentDetail,
  HealthResponse,
  SafeSearchMode,
  SearchMode,
  SearchResponse,
  SortOrder,
} from './types/search';

const PAGE_SIZE_OPTIONS = [5, 10, 20, 50];

function buildPageWindow(current: number, total: number): number[] {
  const start = Math.max(1, current - 2);
  const end = Math.min(total, current + 2);
  const pages: number[] = [];
  for (let i = start; i <= end; i += 1) {
    pages.push(i);
  }
  return pages;
}

function readInitialUrlState() {
  if (typeof window === 'undefined') {
    return {
      q: '',
      mode: 'keyword' as SearchMode,
      hasModeOverride: false,
      page: 1,
      pageSize: 10,
      hasSizeOverride: false,
      domain: '',
      language: '',
      sort: 'relevance' as SortOrder,
      maxPerDomain: 0,
    };
  }
  const params = new URLSearchParams(window.location.search);
  const q = params.get('q')?.trim() || '';
  const modeRaw = params.get('mode');
  const hasModeOverride = modeRaw === 'keyword' || modeRaw === 'semantic' || modeRaw === 'hybrid';
  const mode: SearchMode = hasModeOverride ? modeRaw : 'keyword';
  const page = Math.max(1, Number(params.get('page')) || 1);
  const rawSize = Number(params.get('size'));
  const hasSizeOverride = Number.isInteger(rawSize) && rawSize >= 1 && rawSize <= 50;
  const pageSize = hasSizeOverride ? rawSize : 10;
  const domain = params.get('domain') || '';
  const language = params.get('lang') || '';
  const sort: SortOrder = params.get('sort') === 'date' ? 'date' : 'relevance';
  const rawMpd = Number(params.get('mpd'));
  const maxPerDomain = Number.isInteger(rawMpd) && rawMpd >= 1 && rawMpd <= 10 ? rawMpd : 0;
  return {
    q,
    mode,
    hasModeOverride,
    page,
    pageSize,
    hasSizeOverride,
    domain,
    language,
    sort,
    maxPerDomain,
  };
}

export function App() {
  const { theme, toggleTheme } = useTheme();
  const { items: localHistory, addEntry, clearLocalHistory } = useLocalHistory();

  const [initialUrl] = useState(readInitialUrlState);
  const [query, setQuery] = useState(initialUrl.q);
  const [submittedQuery, setSubmittedQuery] = useState(initialUrl.q);
  const [mode, setMode] = useState<SearchMode>(initialUrl.mode);
  const [pageSize, setPageSize] = useState<number>(initialUrl.pageSize);
  const [domain, setDomain] = useState(initialUrl.domain);
  const [language, setLanguage] = useState(initialUrl.language);
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');
  const [sort, setSort] = useState<SortOrder>(initialUrl.sort);
  const [safeSearch, setSafeSearch] = useState<SafeSearchMode>('moderate');
  const [maxPerDomain, setMaxPerDomain] = useState<number>(initialUrl.maxPerDomain);
  const [page, setPage] = useState(initialUrl.page);
  const [isOnline, setIsOnline] = useState(() =>
    typeof navigator !== 'undefined' ? navigator.onLine : true,
  );
  const [swUpdateAvailable, setSwUpdateAvailable] = useState(false);

  const [filtersOpen, setFiltersOpen] = useState(false);
  const [corpusOpen, setCorpusOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [adminOpen, setAdminOpen] = useState(false);
  const [adminToken, setAdminToken] = useState('');

  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [healthError, setHealthError] = useState<string | null>(null);
  const [appSettings, setAppSettings] = useState<ApplicationSettings | null>(null);
  const [searchResponse, setSearchResponse] = useState<SearchResponse | null>(null);
  const [loading, setLoading] = useState(Boolean(initialUrl.q));
  const [error, setError] = useState<string | null>(null);
  const [focusedResultIdx, setFocusedResultIdx] = useState(-1);

  const [inspectedDoc, setInspectedDoc] = useState<DocumentDetail | null>(null);
  const [docLoading, setDocLoading] = useState(false);
  const [docError, setDocError] = useState<string | null>(null);

  const searchAbortRef = useRef<AbortController | null>(null);
  const docRequestIdRef = useRef(0);
  const urlModeOverrideRef = useRef(initialUrl.hasModeOverride);
  const urlSizeOverrideRef = useRef(initialUrl.hasSizeOverride);

  const syncUrlParams = useCallback(
    (params: {
      q: string;
      mode: SearchMode;
      page: number;
      domain: string;
      language: string;
      sort: SortOrder;
      pageSize: number;
      maxPerDomain?: number;
    }) => {
      if (typeof window === 'undefined') return;
      const url = new URL(window.location.href);
      if (params.q) {
        url.searchParams.set('q', params.q);
        url.searchParams.set('mode', params.mode);
        url.searchParams.set('page', String(params.page));
        url.searchParams.set('size', String(params.pageSize));
        if (params.domain) url.searchParams.set('domain', params.domain);
        else url.searchParams.delete('domain');
        if (params.language) url.searchParams.set('lang', params.language);
        else url.searchParams.delete('lang');
        if (params.sort !== 'relevance') url.searchParams.set('sort', params.sort);
        else url.searchParams.delete('sort');
        if (params.maxPerDomain && params.maxPerDomain > 0) {
          url.searchParams.set('mpd', String(params.maxPerDomain));
        } else {
          url.searchParams.delete('mpd');
        }
      } else {
        url.search = '';
      }
      window.history.replaceState({}, '', url.toString());
    },
    [],
  );

  const loadSystemMetadata = useCallback(async () => {
    try {
      const [h, s] = await Promise.all([fetchHealth(), fetchSettings()]);
      setHealth(h);
      setHealthError(null);
      setAppSettings(s);
      if (!urlModeOverrideRef.current) setMode(s.default_search_mode);
      setSafeSearch(s.safe_search_mode);
      if (!urlSizeOverrideRef.current) setPageSize(s.default_page_size);
    } catch (err) {
      setHealthError(
        err instanceof ApiError
          ? `Backend status check failed (${err.message}).`
          : 'Unable to reach search backend.',
      );
    }
  }, []);

  useEffect(() => {
    let active = true;
    Promise.all([fetchHealth(), fetchSettings()])
      .then(([h, s]) => {
        if (!active) return;
        setHealth(h);
        setHealthError(null);
        setAppSettings(s);
        if (!urlModeOverrideRef.current) setMode(s.default_search_mode);
        setSafeSearch(s.safe_search_mode);
        if (!urlSizeOverrideRef.current) setPageSize(s.default_page_size);
      })
      .catch((err) => {
        if (!active) return;
        setHealthError(
          err instanceof ApiError
            ? `Backend status check failed (${err.message}).`
            : 'Unable to reach search backend.',
        );
      });
    const onOnline = () => setIsOnline(true);
    const onOffline = () => setIsOnline(false);
    const onSwUpdate = () => setSwUpdateAvailable(true);
    window.addEventListener('online', onOnline);
    window.addEventListener('offline', onOffline);
    window.addEventListener('pse-sw-update', onSwUpdate);
    return () => {
      active = false;
      window.removeEventListener('online', onOnline);
      window.removeEventListener('offline', onOffline);
      window.removeEventListener('pse-sw-update', onSwUpdate);
    };
  }, []);

  const executeSearch = useCallback(
    async (
      targetQuery: string,
      targetPage = 1,
      overrideFilters?: {
        mode?: SearchMode;
        domain?: string;
        language?: string;
        dateFrom?: string;
        dateTo?: string;
        sort?: SortOrder;
        safeSearch?: SafeSearchMode;
        pageSize?: number;
        maxPerDomain?: number;
      },
      options?: { scrollToTop?: boolean },
    ) => {
      const trimmed = targetQuery.trim();
      if (!trimmed) return;

      searchAbortRef.current?.abort();
      const controller = new AbortController();
      searchAbortRef.current = controller;

      const activeMode = overrideFilters?.mode ?? mode;
      const activeDomain = (overrideFilters?.domain ?? domain).trim();
      const activeLang = (overrideFilters?.language ?? language).trim();
      const activeDateFrom = overrideFilters?.dateFrom ?? dateFrom;
      const activeDateTo = overrideFilters?.dateTo ?? dateTo;
      const activeSort = overrideFilters?.sort ?? sort;
      const activeSafe = overrideFilters?.safeSearch ?? safeSearch;
      const activePageSize = overrideFilters?.pageSize ?? pageSize;
      const activeMpd = overrideFilters?.maxPerDomain ?? maxPerDomain;

      setSubmittedQuery(trimmed);
      setPage(targetPage);
      setFocusedResultIdx(-1);
      setLoading(true);
      setError(null);
      syncUrlParams({
        q: trimmed,
        mode: activeMode,
        page: targetPage,
        domain: activeDomain,
        language: activeLang,
        sort: activeSort,
        pageSize: activePageSize,
        maxPerDomain: activeMpd,
      });

      try {
        const res = await searchDocuments(
          {
            q: trimmed,
            mode: activeMode,
            page: targetPage,
            page_size: activePageSize,
            domain: activeDomain || undefined,
            language: activeLang || undefined,
            date_from: activeDateFrom || undefined,
            date_to: activeDateTo || undefined,
            sort: activeSort,
            safe_search: activeSafe,
            max_per_domain: activeMpd > 0 ? activeMpd : undefined,
            explain: true,
          },
          controller.signal,
        );
        if (!controller.signal.aborted) {
          setSearchResponse(res);
          addEntry(trimmed, res.effective_mode);
          if (options?.scrollToTop && typeof window !== 'undefined' && window.scrollTo) {
            window.scrollTo({ top: 0, behavior: 'smooth' });
          }
        }
      } catch (err) {
        if (err instanceof DOMException && err.name === 'AbortError') return;
        if (!controller.signal.aborted) {
          setSearchResponse(null);
          setError(
            err instanceof ApiError
              ? err.message
              : 'Unable to execute search request. Verify backend connectivity.',
          );
        }
      } finally {
        if (!controller.signal.aborted) {
          setLoading(false);
        }
      }
    },
    [
      mode,
      domain,
      language,
      dateFrom,
      dateTo,
      sort,
      safeSearch,
      pageSize,
      maxPerDomain,
      addEntry,
      syncUrlParams,
    ],
  );

  useEffect(() => {
    if (!initialUrl.q) {
      return () => {
        searchAbortRef.current?.abort();
      };
    }
    searchAbortRef.current?.abort();
    const controller = new AbortController();
    searchAbortRef.current = controller;
    searchDocuments(
      {
        q: initialUrl.q,
        mode: initialUrl.mode,
        page: initialUrl.page,
        page_size: initialUrl.pageSize,
        domain: initialUrl.domain || undefined,
        language: initialUrl.language || undefined,
        sort: initialUrl.sort,
        safe_search: 'moderate',
        max_per_domain: initialUrl.maxPerDomain > 0 ? initialUrl.maxPerDomain : undefined,
        explain: true,
      },
      controller.signal,
    )
      .then((res) => {
        if (!controller.signal.aborted) {
          setSearchResponse(res);
          addEntry(initialUrl.q, res.effective_mode);
        }
      })
      .catch((err) => {
        if (err instanceof DOMException && err.name === 'AbortError') return;
        if (!controller.signal.aborted) {
          setSearchResponse(null);
          setError(
            err instanceof ApiError
              ? err.message
              : 'Unable to execute search request. Verify backend connectivity.',
          );
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          setLoading(false);
        }
      });
    return () => {
      controller.abort();
    };
  }, [initialUrl, addEntry]);

  const handleResetFilters = () => {
    const nextMode = appSettings?.default_search_mode ?? 'keyword';
    const nextSafe = appSettings?.safe_search_mode ?? 'moderate';
    const nextSize = appSettings?.default_page_size ?? 10;
    setDomain('');
    setLanguage('');
    setDateFrom('');
    setDateTo('');
    setSort('relevance');
    setSafeSearch(nextSafe);
    setMode(nextMode);
    setPageSize(nextSize);
    setMaxPerDomain(0);
    if (submittedQuery) {
      void executeSearch(submittedQuery, 1, {
        domain: '',
        language: '',
        dateFrom: '',
        dateTo: '',
        sort: 'relevance',
        safeSearch: nextSafe,
        mode: nextMode,
        pageSize: nextSize,
        maxPerDomain: 0,
      });
    }
  };

  const handleInspectDocument = async (documentId: number) => {
    const reqId = docRequestIdRef.current + 1;
    docRequestIdRef.current = reqId;
    setInspectedDoc(null);
    setDocError(null);
    setDocLoading(true);
    try {
      const detail = await fetchDocumentDetail(documentId);
      if (docRequestIdRef.current === reqId) {
        setInspectedDoc(detail);
      }
    } catch (err) {
      if (docRequestIdRef.current === reqId) {
        setDocError(err instanceof ApiError ? err.message : 'Unable to load document.');
      }
    } finally {
      if (docRequestIdRef.current === reqId) {
        setDocLoading(false);
      }
    }
  };

  const handleDeleteDocument = async (documentId: number) => {
    if (!adminToken.trim()) return;
    setError(null);
    try {
      await deleteDocument(documentId, adminToken);
      if (inspectedDoc?.id === documentId) {
        setInspectedDoc(null);
      }
      await loadSystemMetadata();
      if (submittedQuery) {
        await executeSearch(submittedQuery, page);
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to delete document.');
    }
  };

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (settingsOpen || adminOpen || corpusOpen || inspectedDoc !== null) return;
      const target = e.target as HTMLElement | null;
      const tag = target?.tagName?.toLowerCase() ?? '';
      if (tag === 'input' || tag === 'textarea' || tag === 'select' || target?.isContentEditable) {
        return;
      }
      const list = searchResponse?.results ?? [];
      if (list.length === 0) return;
      if (e.key === 'j') {
        e.preventDefault();
        setFocusedResultIdx((prev) => Math.min(list.length - 1, prev + 1));
      } else if (e.key === 'k') {
        e.preventDefault();
        setFocusedResultIdx((prev) => Math.max(0, prev - 1));
      } else if (e.key === 'Enter' && focusedResultIdx >= 0 && focusedResultIdx < list.length) {
        const chosen = list[focusedResultIdx];
        if (chosen?.url && /^https?:\/\//i.test(chosen.url)) {
          e.preventDefault();
          window.open(chosen.url, '_blank', 'noopener,noreferrer');
        }
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => {
      window.removeEventListener('keydown', onKeyDown);
    };
  }, [settingsOpen, adminOpen, corpusOpen, inspectedDoc, searchResponse, focusedResultIdx]);

  const hasSearched = submittedQuery.length > 0;
  const canDelete = adminToken.trim().length > 0;
  const embeddingsAvailable = Boolean(
    health?.embeddings_available ?? appSettings?.embeddings_available,
  );

  return (
    <div className="min-h-screen bg-[var(--bg)] text-[var(--fg)]">
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:rounded-lg focus:bg-[var(--accent)] focus:px-3 focus:py-2 focus:text-xs focus:text-[var(--accent-fg)]"
      >
        Skip to main content
      </a>

      <header className="border-b border-[var(--border)] bg-[var(--surface)]/85 backdrop-blur">
        <div className="mx-auto flex max-w-5xl items-center justify-between gap-4 px-4 py-3">
          <div className="flex min-w-0 items-center gap-3">
            <button
              type="button"
              onClick={() => {
                searchAbortRef.current?.abort();
                setSubmittedQuery('');
                setSearchResponse(null);
                setError(null);
                syncUrlParams({
                  q: '',
                  mode,
                  page: 1,
                  domain: '',
                  language: '',
                  sort: 'relevance',
                  pageSize,
                });
              }}
              className="flex min-w-0 items-center gap-2 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
            >
              <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-[var(--accent)] text-[var(--accent-fg)]">
                <ShieldCheck className="h-4 w-4" aria-hidden="true" />
              </span>
              <span className="truncate text-sm font-semibold tracking-tight">
                Private Search Engine
              </span>
            </button>

            {health && (
              <span
                className="hidden shrink-0 items-center gap-1.5 rounded-full border border-[var(--border)] bg-[var(--surface-muted)] px-2.5 py-0.5 font-mono text-[11px] text-[var(--fg-muted)] sm:inline-flex"
                title="Live local index status"
              >
                <span
                  className={`h-2 w-2 rounded-full ${
                    health.database_ok ? 'bg-emerald-500' : 'bg-amber-500'
                  }`}
                />
                {health.indexed_documents} indexed
              </span>
            )}
          </div>

          <nav aria-label="Application utilities" className="flex shrink-0 items-center gap-1.5">
            <button
              type="button"
              onClick={() => setFiltersOpen((prev) => !prev)}
              aria-expanded={filtersOpen}
              className="inline-flex items-center gap-1.5 rounded-xl border border-[var(--border)] px-3 py-1.5 text-xs font-medium hover:bg-[var(--surface-muted)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
            >
              <SlidersHorizontal className="h-3.5 w-3.5" aria-hidden="true" />
              <span className="sr-only sm:not-sr-only">Filters</span>
            </button>

            <button
              type="button"
              onClick={() => setCorpusOpen(true)}
              className="inline-flex items-center gap-1.5 rounded-xl border border-[var(--border)] px-3 py-1.5 text-xs font-medium hover:bg-[var(--surface-muted)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
            >
              <BarChart3 className="h-3.5 w-3.5" aria-hidden="true" />
              <span className="sr-only sm:not-sr-only">Insights</span>
            </button>

            <button
              type="button"
              onClick={() => setAdminOpen(true)}
              className="inline-flex items-center gap-1.5 rounded-xl border border-[var(--border)] px-3 py-1.5 text-xs font-medium hover:bg-[var(--surface-muted)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
            >
              <Server className="h-3.5 w-3.5" aria-hidden="true" />
              <span className="sr-only sm:not-sr-only">Crawl &amp; Index</span>
            </button>

            <button
              type="button"
              onClick={() => setSettingsOpen(true)}
              aria-label="Open search settings"
              className="rounded-xl border border-[var(--border)] p-2 hover:bg-[var(--surface-muted)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
            >
              <Settings className="h-4 w-4" aria-hidden="true" />
            </button>

            <button
              type="button"
              onClick={toggleTheme}
              aria-label={`Switch to ${theme === 'dark' ? 'light' : 'dark'} theme`}
              className="rounded-xl border border-[var(--border)] p-2 hover:bg-[var(--surface-muted)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
            >
              {theme === 'dark' ? (
                <Sun className="h-4 w-4" aria-hidden="true" />
              ) : (
                <Moon className="h-4 w-4" aria-hidden="true" />
              )}
            </button>
          </nav>
        </div>

        {hasSearched && (
          <div className="mx-auto max-w-5xl px-4 pb-3">
            <SearchBar
              query={query}
              onQueryChange={setQuery}
              onSubmit={(qOverride) => void executeSearch(qOverride ?? query, 1)}
              recentHistory={localHistory}
              compact
            />
          </div>
        )}
      </header>

      <main id="main-content" className="mx-auto max-w-5xl px-4 py-8">
        {swUpdateAvailable && (
          <div
            role="status"
            className="mb-4 flex items-center justify-between gap-3 rounded-xl border border-[var(--accent)]/40 bg-[var(--accent)]/10 px-4 py-2 text-xs text-[var(--fg)]"
          >
            <span>A new app version is ready offline.</span>
            <button
              type="button"
              onClick={() => window.location.reload()}
              className="rounded-lg bg-[var(--accent)] px-3 py-1 font-medium text-[var(--accent-fg)]"
            >
              Reload
            </button>
          </div>
        )}

        {!isOnline && (
          <div
            role="status"
            className="mb-4 rounded-xl border border-amber-400/50 bg-amber-500/10 px-4 py-2 text-xs text-amber-800 dark:text-amber-300"
          >
            Offline mode — displaying cached PWA shell and previously searched results.
          </div>
        )}

        {healthError && (
          <div
            role="alert"
            className="mb-4 rounded-xl border border-amber-400/50 bg-amber-500/10 px-4 py-2.5 text-xs text-amber-800 dark:text-amber-300"
          >
            {healthError}
          </div>
        )}

        {!hasSearched ? (
          <div className="mx-auto flex max-w-2xl flex-col items-center pt-10 text-center">
            <div className="mb-4 inline-flex items-center gap-2 rounded-full border border-[var(--border)] bg-[var(--surface)] px-3.5 py-1 text-xs font-medium text-[var(--fg-muted)]">
              <ShieldCheck className="h-3.5 w-3.5 text-[var(--accent)]" aria-hidden="true" />
              Independent Crawling · Exact BM25 · Zero Third-Party Tracking
            </div>

            <h1 className="text-3xl font-bold tracking-tight sm:text-4xl">Private Search Engine</h1>
            <p className="mt-2 max-w-xl text-sm text-[var(--fg-muted)]">
              Search your independently crawled and indexed web corpus with transparent relevance
              scoring and optional local semantic retrieval.
            </p>

            <div className="mt-8 w-full text-left">
              <SearchBar
                query={query}
                onQueryChange={setQuery}
                onSubmit={(qOverride) => void executeSearch(qOverride ?? query, 1)}
                recentHistory={localHistory}
                autoFocus
              />
            </div>

            <div className="mt-4 flex flex-wrap items-center justify-center gap-2 text-xs text-[var(--fg-muted)]">
              <span>Operators:</span>
              {[
                { label: '"exact phrase"', insert: '""' },
                { label: 'site:', insert: 'site:' },
                { label: '-site:', insert: '-site:' },
                { label: 'intitle:', insert: 'intitle:' },
                { label: 'inurl:', insert: 'inurl:' },
                { label: 'lang:', insert: 'lang:en' },
                { label: '-exclude', insert: '-' },
                { label: '!kw', insert: '!kw' },
                { label: '!hyb', insert: '!hyb' },
                { label: '!date', insert: '!date' },
              ].map((op) => (
                <button
                  key={op.label}
                  type="button"
                  onClick={() =>
                    setQuery(
                      (prev) => `${prev}${prev && !prev.endsWith(' ') ? ' ' : ''}${op.insert}`,
                    )
                  }
                  className="rounded bg-[var(--surface-muted)] px-1.5 py-0.5 font-mono transition-colors hover:bg-[var(--accent)] hover:text-[var(--accent-fg)]"
                >
                  {op.label}
                </button>
              ))}
            </div>

            {filtersOpen && (
              <div className="mt-6 w-full text-left">
                <FiltersBar
                  mode={mode}
                  onModeChange={setMode}
                  embeddingsAvailable={embeddingsAvailable}
                  domain={domain}
                  onDomainChange={setDomain}
                  language={language}
                  onLanguageChange={setLanguage}
                  dateFrom={dateFrom}
                  onDateFromChange={setDateFrom}
                  dateTo={dateTo}
                  onDateToChange={setDateTo}
                  sort={sort}
                  onSortChange={setSort}
                  safeSearch={safeSearch}
                  onSafeSearchChange={setSafeSearch}
                  maxPerDomain={maxPerDomain}
                  onMaxPerDomainChange={setMaxPerDomain}
                  onReset={handleResetFilters}
                />
              </div>
            )}

            {localHistory.length > 0 && (
              <section aria-label="Recent searches" className="mt-8 w-full text-left">
                <div className="mb-2 flex items-center justify-between text-xs text-[var(--fg-muted)]">
                  <span className="inline-flex items-center gap-1.5 font-medium">
                    <Clock className="h-3.5 w-3.5" aria-hidden="true" />
                    Recent Local Searches
                  </span>
                  <button
                    type="button"
                    onClick={clearLocalHistory}
                    className="hover:text-[var(--fg)] hover:underline"
                  >
                    Clear
                  </button>
                </div>
                <div className="flex flex-wrap gap-2">
                  {localHistory.slice(0, 8).map((item) => (
                    <button
                      key={item.query}
                      type="button"
                      onClick={() => {
                        setQuery(item.query);
                        void executeSearch(item.query, 1);
                      }}
                      className="rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-1.5 text-xs hover:border-[var(--accent)]"
                    >
                      {item.query}
                    </button>
                  ))}
                </div>
              </section>
            )}
          </div>
        ) : (
          <div className="space-y-5">
            <h1 className="sr-only">Search Results for {submittedQuery}</h1>

            {filtersOpen && (
              <FiltersBar
                mode={mode}
                onModeChange={(nextMode) => {
                  setMode(nextMode);
                  void executeSearch(submittedQuery, 1, { mode: nextMode });
                }}
                embeddingsAvailable={embeddingsAvailable}
                domain={domain}
                onDomainChange={setDomain}
                language={language}
                onLanguageChange={setLanguage}
                dateFrom={dateFrom}
                onDateFromChange={setDateFrom}
                dateTo={dateTo}
                onDateToChange={setDateTo}
                sort={sort}
                onSortChange={(nextSort) => {
                  setSort(nextSort);
                  void executeSearch(submittedQuery, 1, { sort: nextSort });
                }}
                safeSearch={safeSearch}
                onSafeSearchChange={(nextSafe) => {
                  setSafeSearch(nextSafe);
                  void executeSearch(submittedQuery, 1, { safeSearch: nextSafe });
                }}
                maxPerDomain={maxPerDomain}
                onMaxPerDomainChange={(nextMpd) => {
                  setMaxPerDomain(nextMpd);
                  void executeSearch(submittedQuery, 1, { maxPerDomain: nextMpd });
                }}
                onApply={() => void executeSearch(submittedQuery, 1)}
                onReset={handleResetFilters}
              />
            )}

            <div
              aria-live="polite"
              className="flex flex-wrap items-center justify-between gap-2 text-xs text-[var(--fg-muted)]"
            >
              {loading ? (
                <span>Searching local index…</span>
              ) : searchResponse ? (
                <span className="font-mono">
                  {searchResponse.total_results} result(s) in{' '}
                  {searchResponse.duration_ms.toFixed(2)} ms · Mode: {searchResponse.effective_mode}
                  {searchResponse.requested_mode !== searchResponse.effective_mode &&
                    ` (requested ${searchResponse.requested_mode})`}
                  {(searchResponse.collapsed_count ?? 0) > 0 &&
                    ` · ${searchResponse.collapsed_count} collapsed by domain cap`}
                </span>
              ) : null}

              <div className="flex flex-wrap items-center gap-2">
                {searchResponse && searchResponse.results.length > 0 && (
                  <>
                    <a
                      href={buildExportUrl({
                        q: submittedQuery,
                        format: 'json',
                        mode,
                        domain: domain.trim() || undefined,
                        language: language.trim() || undefined,
                        date_from: dateFrom || undefined,
                        date_to: dateTo || undefined,
                        sort,
                        safe_search: safeSearch,
                        max_per_domain: maxPerDomain > 0 ? maxPerDomain : undefined,
                      })}
                      download="search-results.json"
                      className="inline-flex items-center gap-1 rounded-lg border border-[var(--border)] bg-[var(--surface)] px-2.5 py-1 text-[11px] hover:bg-[var(--surface-muted)]"
                    >
                      <Download className="h-3 w-3" aria-hidden="true" />
                      JSON
                    </a>
                    <a
                      href={buildExportUrl({
                        q: submittedQuery,
                        format: 'csv',
                        mode,
                        domain: domain.trim() || undefined,
                        language: language.trim() || undefined,
                        date_from: dateFrom || undefined,
                        date_to: dateTo || undefined,
                        sort,
                        safe_search: safeSearch,
                        max_per_domain: maxPerDomain > 0 ? maxPerDomain : undefined,
                      })}
                      download="search-results.csv"
                      className="inline-flex items-center gap-1 rounded-lg border border-[var(--border)] bg-[var(--surface)] px-2.5 py-1 text-[11px] hover:bg-[var(--surface-muted)]"
                    >
                      <Download className="h-3 w-3" aria-hidden="true" />
                      CSV
                    </a>
                  </>
                )}
                <label className="flex items-center gap-1.5">
                  <span>Per page</span>
                  <select
                    aria-label="Results per page"
                    value={pageSize}
                    onChange={(e) => {
                      const nextSize = Number(e.target.value);
                      setPageSize(nextSize);
                      void executeSearch(submittedQuery, 1, { pageSize: nextSize });
                    }}
                    className="rounded-lg border border-[var(--border)] bg-[var(--surface)] px-2 py-1 text-xs"
                  >
                    {Array.from(new Set([...PAGE_SIZE_OPTIONS, pageSize]))
                      .sort((a, b) => a - b)
                      .map((opt) => (
                        <option key={opt} value={opt}>
                          {opt}
                        </option>
                      ))}
                  </select>
                </label>

                {filtersOpen && (
                  <button
                    type="button"
                    onClick={() => void executeSearch(submittedQuery, 1)}
                    className="rounded-lg bg-[var(--accent)] px-3 py-1 text-xs font-medium text-[var(--accent-fg)]"
                  >
                    Apply Filters
                  </button>
                )}
              </div>
            </div>

            {!loading &&
              searchResponse?.facets &&
              (searchResponse.facets.domains.length > 1 ||
                searchResponse.facets.languages.length > 1 ||
                domain.trim().length > 0 ||
                language.trim().length > 0) && (
                <div
                  aria-label="Result facets"
                  className="flex flex-wrap items-center gap-1.5 text-[11px]"
                >
                  {searchResponse.facets.domains.slice(0, 6).map((bucket) => {
                    const active = domain.trim().toLowerCase() === bucket.value.toLowerCase();
                    return (
                      <button
                        key={`dom-${bucket.value}`}
                        type="button"
                        aria-pressed={active}
                        onClick={() => {
                          const nextDomain = active ? '' : bucket.value;
                          setDomain(nextDomain);
                          setFiltersOpen(true);
                          void executeSearch(submittedQuery, 1, { domain: nextDomain });
                        }}
                        className={`rounded-full border px-2.5 py-0.5 font-mono transition-colors ${
                          active
                            ? 'border-[var(--accent)] bg-[var(--accent)] text-[var(--accent-fg)]'
                            : 'border-[var(--border)] bg-[var(--surface)] hover:border-[var(--accent)]'
                        }`}
                      >
                        {bucket.value} ({bucket.count})
                      </button>
                    );
                  })}
                  {searchResponse.facets.languages.slice(0, 4).map((bucket) => {
                    const active = language.trim().toLowerCase() === bucket.value.toLowerCase();
                    return (
                      <button
                        key={`lang-${bucket.value}`}
                        type="button"
                        aria-pressed={active}
                        onClick={() => {
                          const nextLang = active ? '' : bucket.value;
                          setLanguage(nextLang);
                          setFiltersOpen(true);
                          void executeSearch(submittedQuery, 1, { language: nextLang });
                        }}
                        className={`rounded-full border px-2.5 py-0.5 font-mono uppercase transition-colors ${
                          active
                            ? 'border-[var(--accent)] bg-[var(--accent)] text-[var(--accent-fg)]'
                            : 'border-[var(--border)] bg-[var(--surface-muted)] hover:border-[var(--accent)]'
                        }`}
                      >
                        {bucket.value} ({bucket.count})
                      </button>
                    );
                  })}
                </div>
              )}

            {!loading && searchResponse?.instant_answer && !error && (
              <InstantAnswerCard answer={searchResponse.instant_answer} />
            )}

            {error && (
              <div
                role="alert"
                className="rounded-xl border border-red-400/50 bg-red-500/10 p-4 text-sm text-red-700 dark:text-red-300"
              >
                {error}
              </div>
            )}

            {!loading &&
              searchResponse &&
              searchResponse.results.length === 0 &&
              (!searchResponse.instant_answer || Boolean(searchResponse.did_you_mean)) &&
              !error && (
                <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-8 text-center">
                  <p className="text-base font-medium">No matching indexed documents found.</p>
                  {searchResponse.did_you_mean && (
                    <p className="mt-2 text-sm text-[var(--fg-muted)]">
                      Did you mean{' '}
                      <button
                        type="button"
                        onClick={() => {
                          const correction = searchResponse.did_you_mean!;
                          setQuery(correction);
                          void executeSearch(correction, 1);
                        }}
                        className="font-semibold text-[var(--accent)] hover:underline"
                      >
                        {searchResponse.did_you_mean}
                      </button>
                      ?
                    </p>
                  )}
                  <p className="mt-1 text-xs text-[var(--fg-muted)]">
                    Try broader terms, remove strict filters, or crawl permitted seed URLs from
                    Crawl &amp; Index.
                  </p>
                </div>
              )}

            <div className="space-y-4">
              {searchResponse?.results.map((item, idx) => (
                <ResultCard
                  key={item.document_id}
                  result={item}
                  focused={idx === focusedResultIdx}
                  canDelete={canDelete}
                  onDeleteDocument={(docId) => void handleDeleteDocument(docId)}
                  onInspectDocument={(docId) => void handleInspectDocument(docId)}
                />
              ))}
            </div>

            {!loading &&
              searchResponse?.related_queries &&
              searchResponse.related_queries.length > 0 && (
                <section
                  aria-label="Related searches"
                  className="flex flex-wrap items-center gap-2 pt-2 text-xs text-[var(--fg-muted)]"
                >
                  <span className="font-medium">Related:</span>
                  {searchResponse.related_queries.map((term) => (
                    <button
                      key={term}
                      type="button"
                      onClick={() => {
                        const nextQ = `${submittedQuery} ${term}`.trim();
                        setQuery(nextQ);
                        void executeSearch(nextQ, 1);
                      }}
                      className="rounded-full border border-[var(--border)] bg-[var(--surface)] px-3 py-1 text-[var(--fg)] hover:border-[var(--accent)]"
                    >
                      + {term}
                    </button>
                  ))}
                </section>
              )}

            {searchResponse && searchResponse.total_pages > 1 && (
              <nav
                aria-label="Search results pagination"
                className="flex flex-wrap items-center justify-center gap-2 pt-4"
              >
                <button
                  type="button"
                  disabled={page <= 1 || loading}
                  onClick={() =>
                    void executeSearch(submittedQuery, page - 1, undefined, { scrollToTop: true })
                  }
                  className="inline-flex items-center gap-1 rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-1.5 text-xs font-medium disabled:opacity-40"
                >
                  <ChevronLeft className="h-4 w-4" aria-hidden="true" />
                  Previous
                </button>
                {buildPageWindow(searchResponse.page, searchResponse.total_pages).map((num) => (
                  <button
                    key={num}
                    type="button"
                    disabled={loading}
                    aria-current={num === searchResponse.page ? 'page' : undefined}
                    onClick={() =>
                      void executeSearch(submittedQuery, num, undefined, { scrollToTop: true })
                    }
                    className={`rounded-xl border px-3 py-1.5 font-mono text-xs font-medium ${
                      num === searchResponse.page
                        ? 'border-[var(--accent)] bg-[var(--accent)] text-[var(--accent-fg)]'
                        : 'border-[var(--border)] bg-[var(--surface)] hover:bg-[var(--surface-muted)]'
                    }`}
                  >
                    {num}
                  </button>
                ))}
                <button
                  type="button"
                  disabled={page >= searchResponse.total_pages || loading}
                  onClick={() =>
                    void executeSearch(submittedQuery, page + 1, undefined, { scrollToTop: true })
                  }
                  className="inline-flex items-center gap-1 rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-1.5 text-xs font-medium disabled:opacity-40"
                >
                  Next
                  <ChevronRight className="h-4 w-4" aria-hidden="true" />
                </button>
              </nav>
            )}
          </div>
        )}
      </main>

      {settingsOpen && (
        <SettingsModal
          open={settingsOpen}
          onClose={() => setSettingsOpen(false)}
          settings={appSettings}
          onSettingsUpdated={(next) => {
            setAppSettings(next);
            setMode(next.default_search_mode);
            setSafeSearch(next.safe_search_mode);
            setPageSize(next.default_page_size);
          }}
          adminToken={adminToken}
          onAdminTokenChange={setAdminToken}
          onClearLocalHistory={clearLocalHistory}
          onLocalPreferencesReset={handleResetFilters}
        />
      )}

      <AdminDrawer
        open={adminOpen}
        onClose={() => setAdminOpen(false)}
        adminToken={adminToken}
        onAdminTokenChange={setAdminToken}
        onIndexChanged={() => void loadSystemMetadata()}
      />

      <DocumentModal
        document={inspectedDoc}
        loading={docLoading}
        error={docError}
        canDelete={canDelete}
        onDelete={(docId) => void handleDeleteDocument(docId)}
        onClose={() => {
          docRequestIdRef.current += 1;
          setInspectedDoc(null);
          setDocError(null);
          setDocLoading(false);
        }}
      />

      {corpusOpen && (
        <CorpusModal
          open={corpusOpen}
          onClose={() => setCorpusOpen(false)}
          onRunQuery={(qToRun) => {
            setQuery(qToRun);
            void executeSearch(qToRun, 1);
          }}
          onFilterDomain={(selectedDomain) => {
            setDomain(selectedDomain);
            setFiltersOpen(true);
            if (submittedQuery) {
              void executeSearch(submittedQuery, 1, { domain: selectedDomain });
            }
          }}
        />
      )}
    </div>
  );
}

export default App;
