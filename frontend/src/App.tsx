import { useCallback, useEffect, useRef, useState } from 'react';
import {
  BarChart3,
  ChevronLeft,
  ChevronRight,
  Clock,
  Download,
  EyeOff,
  Layers,
  Menu,
  Moon,
  Server,
  Settings,
  ShieldCheck,
  SlidersHorizontal,
  Sun,
} from 'lucide-react';
import { AdminDrawer } from './components/AdminDrawer';
import { AdvancedSearchModal } from './components/AdvancedSearchModal';
import { CodeResultCard } from './components/CodeResultCard';
import { CorpusModal } from './components/CorpusModal';
import { DocumentModal } from './components/DocumentModal';
import { FiltersBar } from './components/FiltersBar';
import { Footer } from './components/Footer';
import { ImageResultGrid } from './components/ImageResultGrid';
import { InstantAnswerCard } from './components/InstantAnswerCard';
import { KnowledgeCard } from './components/KnowledgeCard';
import { MobileMenuSheet } from './components/MobileMenuSheet';
import { OnboardingCard } from './components/OnboardingCard';
import { QueryRefinementBar } from './components/QueryRefinementBar';
import { ResultCard } from './components/ResultCard';
import { SearchBar } from './components/SearchBar';
import { SearchSkeleton } from './components/SearchSkeleton';
import { SettingsModal } from './components/SettingsModal';
import { ShortcutsModal } from './components/ShortcutsModal';
import { WorkspaceModal } from './components/WorkspaceModal';
import { useLocalHistory } from './hooks/useLocalHistory';
import { useTheme } from './hooks/useTheme';
import {
  ApiError,
  buildExportUrl,
  createBookmark,
  deleteDocument,
  downloadSearchExportPost,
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
  SearchResultItem,
  SearchVertical,
  SortOrder,
} from './types/search';

const VERTICAL_TABS: Array<{ id: SearchVertical; label: string }> = [
  { id: 'all', label: 'All' },
  { id: 'web', label: 'Web' },
  { id: 'news', label: 'News' },
  { id: 'documents', label: 'Documents' },
  { id: 'bookmarks', label: 'Bookmarks' },
  { id: 'docs', label: 'Tech Docs' },
  { id: 'code', label: 'Code' },
  { id: 'images', label: 'Images' },
];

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
      vertical: 'all' as SearchVertical,
      collectionId: undefined as number | undefined,
      page: 1,
      pageSize: 10,
      hasSizeOverride: false,
      domain: '',
      language: '',
      dateFrom: '',
      dateTo: '',
      sort: 'relevance' as SortOrder,
      safeSearch: 'moderate' as SafeSearchMode,
      hasSafeOverride: false,
      maxPerDomain: 0,
    };
  }
  const params = new URLSearchParams(window.location.search);
  const q = params.get('q')?.trim() || '';
  const modeRaw = params.get('mode');
  const hasModeOverride = modeRaw === 'keyword' || modeRaw === 'semantic' || modeRaw === 'hybrid';
  const mode: SearchMode = hasModeOverride ? modeRaw : 'keyword';
  const vertRaw = params.get('vertical');
  const vertical: SearchVertical =
    vertRaw === 'web' ||
    vertRaw === 'news' ||
    vertRaw === 'documents' ||
    vertRaw === 'bookmarks' ||
    vertRaw === 'docs' ||
    vertRaw === 'code' ||
    vertRaw === 'images'
      ? vertRaw
      : 'all';
  const rawCol = Number(params.get('collection'));
  const collectionId = Number.isInteger(rawCol) && rawCol >= 1 ? rawCol : undefined;
  const page = Math.max(1, Number(params.get('page')) || 1);
  const rawSize = Number(params.get('size'));
  const hasSizeOverride = Number.isInteger(rawSize) && rawSize >= 1 && rawSize <= 50;
  const pageSize = hasSizeOverride ? rawSize : 10;
  const domain = params.get('domain') || '';
  const language = params.get('lang') || '';
  const dateFrom = params.get('date_from') || '';
  const dateTo = params.get('date_to') || '';
  const sort: SortOrder = params.get('sort') === 'date' ? 'date' : 'relevance';
  const safeRaw = params.get('safe_search');
  const hasSafeOverride = safeRaw === 'off' || safeRaw === 'moderate' || safeRaw === 'strict';
  const safeSearch: SafeSearchMode = hasSafeOverride ? safeRaw : 'moderate';
  const rawMpd = Number(params.get('mpd'));
  const maxPerDomain = Number.isInteger(rawMpd) && rawMpd >= 1 && rawMpd <= 10 ? rawMpd : 0;
  return {
    q,
    mode,
    hasModeOverride,
    vertical,
    collectionId,
    page,
    pageSize,
    hasSizeOverride,
    domain,
    language,
    dateFrom,
    dateTo,
    sort,
    safeSearch,
    hasSafeOverride,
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
  const [vertical, setVertical] = useState<SearchVertical>(initialUrl.vertical);
  const [collectionId, setCollectionId] = useState<number | undefined>(initialUrl.collectionId);
  const [privateMode, setPrivateMode] = useState(false);
  const [federated, setFederated] = useState(false);
  const [pageSize, setPageSize] = useState<number>(initialUrl.pageSize);
  const [domain, setDomain] = useState(initialUrl.domain);
  const [language, setLanguage] = useState(initialUrl.language);
  const [dateFrom, setDateFrom] = useState(initialUrl.dateFrom);
  const [dateTo, setDateTo] = useState(initialUrl.dateTo);
  const [sort, setSort] = useState<SortOrder>(initialUrl.sort);
  const [safeSearch, setSafeSearch] = useState<SafeSearchMode>(initialUrl.safeSearch);
  const [maxPerDomain, setMaxPerDomain] = useState<number>(initialUrl.maxPerDomain);
  const [page, setPage] = useState(initialUrl.page);
  const [isOnline, setIsOnline] = useState(() =>
    typeof navigator !== 'undefined' ? navigator.onLine : true,
  );
  const [swUpdateAvailable, setSwUpdateAvailable] = useState(false);
  const [toast, setToast] = useState<string | null>(null);

  const [filtersOpen, setFiltersOpen] = useState(false);
  const [operatorsOpen, setOperatorsOpen] = useState(false);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [shortcutsOpen, setShortcutsOpen] = useState(false);
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const [workspaceOpen, setWorkspaceOpen] = useState(false);
  const [corpusOpen, setCorpusOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [adminOpen, setAdminOpen] = useState(false);
  const [adminToken, setAdminToken] = useState(() => {
    if (typeof window === 'undefined') return '';
    return (window as Window & { __PSE_DESKTOP_TOKEN__?: string }).__PSE_DESKTOP_TOKEN__ ?? '';
  });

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
  const waitingWorkerRef = useRef<ServiceWorker | null>(null);
  const toastTimerRef = useRef<number | null>(null);
  const urlModeOverrideRef = useRef(initialUrl.hasModeOverride);
  const urlSizeOverrideRef = useRef(initialUrl.hasSizeOverride);
  const urlSafeOverrideRef = useRef(initialUrl.hasSafeOverride);

  const showToast = useCallback((msg: string) => {
    setToast(msg);
    if (toastTimerRef.current !== null) window.clearTimeout(toastTimerRef.current);
    toastTimerRef.current = window.setTimeout(() => setToast(null), 3000);
  }, []);

  const syncUrlParams = useCallback(
    (params: {
      q: string;
      mode: SearchMode;
      vertical?: SearchVertical;
      collectionId?: number;
      page: number;
      domain: string;
      language: string;
      dateFrom?: string;
      dateTo?: string;
      sort: SortOrder;
      safeSearch?: SafeSearchMode;
      pageSize: number;
      maxPerDomain?: number;
      privateMode?: boolean;
    }) => {
      if (typeof window === 'undefined' || params.privateMode) return;
      const url = new URL(window.location.href);
      if (params.q) {
        url.searchParams.set('q', params.q);
        url.searchParams.set('mode', params.mode);
        if (params.vertical && params.vertical !== 'all') {
          url.searchParams.set('vertical', params.vertical);
        } else {
          url.searchParams.delete('vertical');
        }
        if (params.collectionId) {
          url.searchParams.set('collection', String(params.collectionId));
        } else {
          url.searchParams.delete('collection');
        }
        url.searchParams.set('page', String(params.page));
        url.searchParams.set('size', String(params.pageSize));
        if (params.domain) url.searchParams.set('domain', params.domain);
        else url.searchParams.delete('domain');
        if (params.language) url.searchParams.set('lang', params.language);
        else url.searchParams.delete('lang');
        if (params.dateFrom) url.searchParams.set('date_from', params.dateFrom);
        else url.searchParams.delete('date_from');
        if (params.dateTo) url.searchParams.set('date_to', params.dateTo);
        else url.searchParams.delete('date_to');
        if (params.sort !== 'relevance') url.searchParams.set('sort', params.sort);
        else url.searchParams.delete('sort');
        if (params.safeSearch && params.safeSearch !== 'moderate') {
          url.searchParams.set('safe_search', params.safeSearch);
        } else {
          url.searchParams.delete('safe_search');
        }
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
      const [h, s] = await Promise.all([fetchHealth(adminToken), fetchSettings(adminToken)]);
      setHealth(h);
      setHealthError(null);
      setAppSettings(s);
      if (!urlModeOverrideRef.current) setMode(s.default_search_mode);
      if (!urlSafeOverrideRef.current) setSafeSearch(s.safe_search_mode);
      if (!urlSizeOverrideRef.current) setPageSize(s.default_page_size);
      if (typeof navigator !== 'undefined' && navigator.serviceWorker?.controller) {
        navigator.serviceWorker.controller.postMessage({
          type: 'SET_OFFLINE_CACHE',
          enabled: Boolean(s.offline_cache_enabled),
        });
      }
    } catch (err) {
      setHealthError(
        err instanceof ApiError
          ? `Backend status check failed (${err.message}).`
          : 'Unable to reach search backend.',
      );
    }
  }, [adminToken]);

  useEffect(() => {
    let active = true;
    Promise.all([fetchHealth(), fetchSettings()])
      .then(([h, s]) => {
        if (!active) return;
        setHealth(h);
        setHealthError(null);
        setAppSettings(s);
        if (!urlModeOverrideRef.current) setMode(s.default_search_mode);
        if (!urlSafeOverrideRef.current) setSafeSearch(s.safe_search_mode);
        if (!urlSizeOverrideRef.current) setPageSize(s.default_page_size);
        if (typeof navigator !== 'undefined' && navigator.serviceWorker?.controller) {
          navigator.serviceWorker.controller.postMessage({
            type: 'SET_OFFLINE_CACHE',
            enabled: Boolean(s.offline_cache_enabled),
          });
        }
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
    const onSwUpdate = (ev: Event) => {
      const detail = (ev as CustomEvent<{ worker?: ServiceWorker }>).detail;
      waitingWorkerRef.current = detail?.worker ?? null;
      setSwUpdateAvailable(true);
    };
    window.addEventListener('online', onOnline);
    window.addEventListener('offline', onOffline);
    window.addEventListener('pse-sw-update', onSwUpdate);
    return () => {
      active = false;
      window.removeEventListener('online', onOnline);
      window.removeEventListener('offline', onOffline);
      window.removeEventListener('pse-sw-update', onSwUpdate);
      if (toastTimerRef.current !== null) window.clearTimeout(toastTimerRef.current);
    };
  }, []);

  const executeSearch = useCallback(
    async (
      targetQuery: string,
      targetPage = 1,
      overrideFilters?: {
        mode?: SearchMode;
        vertical?: SearchVertical;
        collectionId?: number | null;
        domain?: string;
        language?: string;
        dateFrom?: string;
        dateTo?: string;
        sort?: SortOrder;
        safeSearch?: SafeSearchMode;
        pageSize?: number;
        maxPerDomain?: number;
        federated?: boolean;
      },
      options?: { scrollToTop?: boolean },
    ) => {
      const trimmed = targetQuery.trim();
      if (!trimmed) return;

      searchAbortRef.current?.abort();
      const controller = new AbortController();
      searchAbortRef.current = controller;

      const activeMode = overrideFilters?.mode ?? mode;
      const activeVertical = overrideFilters?.vertical ?? vertical;
      const activeCollectionId =
        overrideFilters && 'collectionId' in overrideFilters
          ? (overrideFilters.collectionId ?? undefined)
          : collectionId;
      const activeDomain = (overrideFilters?.domain ?? domain).trim();
      const activeLang = (overrideFilters?.language ?? language).trim();
      const activeDateFrom = overrideFilters?.dateFrom ?? dateFrom;
      const activeDateTo = overrideFilters?.dateTo ?? dateTo;
      const activeSort = overrideFilters?.sort ?? sort;
      const activeSafe = overrideFilters?.safeSearch ?? safeSearch;
      const activePageSize = overrideFilters?.pageSize ?? pageSize;
      const activeMpd = overrideFilters?.maxPerDomain ?? maxPerDomain;
      const activeFed = overrideFilters?.federated ?? federated;

      setSubmittedQuery(trimmed);
      setPage(targetPage);
      setFocusedResultIdx(-1);
      setLoading(true);
      setError(null);
      syncUrlParams({
        q: trimmed,
        mode: activeMode,
        vertical: activeVertical,
        collectionId: activeCollectionId,
        page: targetPage,
        domain: activeDomain,
        language: activeLang,
        dateFrom: activeDateFrom,
        dateTo: activeDateTo,
        sort: activeSort,
        safeSearch: activeSafe,
        pageSize: activePageSize,
        maxPerDomain: activeMpd,
        privateMode,
      });

      try {
        const res = await searchDocuments(
          {
            q: trimmed,
            mode: activeMode,
            vertical: activeVertical,
            collection_id: activeCollectionId,
            page: targetPage,
            page_size: activePageSize,
            domain: activeDomain || undefined,
            language: activeLang || undefined,
            date_from: activeDateFrom || undefined,
            date_to: activeDateTo || undefined,
            sort: activeSort,
            safe_search: activeSafe,
            max_per_domain: activeMpd > 0 ? activeMpd : undefined,
            cluster_duplicates: appSettings?.clustering_enabled ?? true,
            enable_prf: appSettings?.prf_enabled ?? false,
            federated: !privateMode && activeFed,
            explain: true,
            private_mode: privateMode,
          },
          controller.signal,
          adminToken,
        );
        if (!controller.signal.aborted) {
          setSearchResponse(res);
          if (!privateMode) addEntry(trimmed, res.effective_mode);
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
      vertical,
      collectionId,
      privateMode,
      federated,
      adminToken,
      domain,
      language,
      dateFrom,
      dateTo,
      sort,
      safeSearch,
      pageSize,
      maxPerDomain,
      appSettings,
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
        vertical: initialUrl.vertical,
        collection_id: initialUrl.collectionId,
        page: initialUrl.page,
        page_size: initialUrl.pageSize,
        domain: initialUrl.domain || undefined,
        language: initialUrl.language || undefined,
        date_from: initialUrl.dateFrom || undefined,
        date_to: initialUrl.dateTo || undefined,
        sort: initialUrl.sort,
        safe_search: initialUrl.safeSearch,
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
        if (!controller.signal.aborted) setLoading(false);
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
      const detail = await fetchDocumentDetail(documentId, undefined, adminToken);
      if (docRequestIdRef.current === reqId) setInspectedDoc(detail);
    } catch (err) {
      if (docRequestIdRef.current === reqId) {
        setDocError(err instanceof ApiError ? err.message : 'Unable to load document.');
      }
    } finally {
      if (docRequestIdRef.current === reqId) setDocLoading(false);
    }
  };

  const handleDeleteDocument = async (documentId: number) => {
    if (!adminToken.trim()) return;
    setError(null);
    try {
      await deleteDocument(documentId, adminToken);
      if (inspectedDoc?.id === documentId) setInspectedDoc(null);
      await loadSystemMetadata();
      if (submittedQuery) await executeSearch(submittedQuery, page);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to delete document.');
    }
  };

  const handleBookmarkResult = async (item: SearchResultItem) => {
    try {
      await createBookmark(
        { document_id: item.document_id, url: item.url, title: item.title },
        adminToken,
      );
      showToast(`Saved bookmark: ${item.title}`);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to save bookmark.');
    }
  };

  const handleExport = (format: 'json' | 'csv') => {
    const payload = {
      q: submittedQuery,
      format,
      mode,
      vertical,
      collection_id: collectionId,
      domain: domain.trim() || undefined,
      language: language.trim() || undefined,
      date_from: dateFrom || undefined,
      date_to: dateTo || undefined,
      sort,
      safe_search: safeSearch,
      max_per_domain: maxPerDomain > 0 ? maxPerDomain : undefined,
    };
    if (privateMode || adminToken.trim()) {
      void downloadSearchExportPost(payload, adminToken).catch((err) =>
        setError(err instanceof Error ? err.message : 'Export failed.'),
      );
    } else {
      window.location.assign(buildExportUrl(payload));
    }
  };

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (
        settingsOpen ||
        adminOpen ||
        corpusOpen ||
        advancedOpen ||
        workspaceOpen ||
        inspectedDoc !== null ||
        docLoading ||
        docError !== null
      ) {
        return;
      }
      const target = e.target as HTMLElement | null;
      const tag = target?.tagName?.toLowerCase() ?? '';
      if (
        tag === 'input' ||
        tag === 'textarea' ||
        tag === 'select' ||
        tag === 'button' ||
        tag === 'a' ||
        tag === 'summary' ||
        target?.isContentEditable
      ) {
        return;
      }
      if (e.key === '?') {
        e.preventDefault();
        setShortcutsOpen(true);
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
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [
    settingsOpen,
    adminOpen,
    corpusOpen,
    advancedOpen,
    workspaceOpen,
    inspectedDoc,
    docLoading,
    docError,
    searchResponse,
    focusedResultIdx,
  ]);

  const handleVerticalKeyDown = (e: React.KeyboardEvent, idx: number) => {
    if (e.key !== 'ArrowRight' && e.key !== 'ArrowLeft') return;
    e.preventDefault();
    const delta = e.key === 'ArrowRight' ? 1 : -1;
    const next = VERTICAL_TABS[(idx + delta + VERTICAL_TABS.length) % VERTICAL_TABS.length]!;
    setVertical(next.id);
    void executeSearch(submittedQuery, 1, { vertical: next.id });
  };

  const hasSearched = submittedQuery.length > 0;
  const canDelete = adminToken.trim().length > 0;
  const embeddingsAvailable = Boolean(
    health?.embeddings_available ?? appSettings?.embeddings_available,
  );

  return (
    <div className="flex min-h-screen flex-col bg-[var(--bg)] text-[var(--fg)]">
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
                setQuery('');
                setSubmittedQuery('');
                setDomain('');
                setLanguage('');
                setDateFrom('');
                setDateTo('');
                setSort('relevance');
                setMaxPerDomain(0);
                setVertical('all');
                setCollectionId(undefined);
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
              aria-pressed={privateMode}
              onClick={() => {
                searchAbortRef.current?.abort();
                const next = !privateMode;
                setPrivateMode(next);
                setFederated(false);
                if (typeof window !== 'undefined') {
                  window.history.replaceState({}, '', window.location.pathname);
                }
                if (!next) {
                  setQuery('');
                  setSubmittedQuery('');
                  setSearchResponse(null);
                  if (typeof navigator !== 'undefined' && navigator.serviceWorker?.controller) {
                    navigator.serviceWorker.controller.postMessage({ type: 'CLEAR_SEARCH_CACHE' });
                  }
                  showToast('Exited private mode — session state cleared.');
                } else {
                  showToast('Private mode active — POST search, no history, no cache.');
                }
              }}
              className={`inline-flex min-h-[44px] items-center gap-1.5 rounded-xl border px-3 py-1.5 text-xs font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)] sm:min-h-0 ${
                privateMode
                  ? 'border-[var(--accent)] bg-[var(--accent)] text-[var(--accent-fg)]'
                  : 'border-[var(--border)] hover:bg-[var(--surface-muted)]'
              }`}
            >
              <EyeOff className="h-3.5 w-3.5" aria-hidden="true" />
              <span className="sr-only sm:not-sr-only">Private</span>
            </button>

            <div className="hidden items-center gap-1.5 sm:flex">
              <button
                type="button"
                onClick={() => setWorkspaceOpen(true)}
                className="inline-flex items-center gap-1.5 rounded-xl border border-[var(--border)] px-3 py-1.5 text-xs font-medium hover:bg-[var(--surface-muted)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
              >
                <Layers className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Workspace</span>
              </button>

              <button
                type="button"
                onClick={() => setFiltersOpen((prev) => !prev)}
                aria-expanded={filtersOpen}
                className="inline-flex items-center gap-1.5 rounded-xl border border-[var(--border)] px-3 py-1.5 text-xs font-medium hover:bg-[var(--surface-muted)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
              >
                <SlidersHorizontal className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Filters</span>
              </button>

              <button
                type="button"
                onClick={() => setCorpusOpen(true)}
                className="inline-flex items-center gap-1.5 rounded-xl border border-[var(--border)] px-3 py-1.5 text-xs font-medium hover:bg-[var(--surface-muted)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
              >
                <BarChart3 className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Insights</span>
              </button>

              <button
                type="button"
                onClick={() => setAdminOpen(true)}
                className="inline-flex items-center gap-1.5 rounded-xl border border-[var(--border)] px-3 py-1.5 text-xs font-medium hover:bg-[var(--surface-muted)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
              >
                <Server className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Crawl &amp; Index</span>
              </button>

              <button
                type="button"
                onClick={() => setSettingsOpen(true)}
                aria-label="Open search settings"
                className="rounded-xl border border-[var(--border)] p-2 hover:bg-[var(--surface-muted)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
              >
                <Settings className="h-4 w-4" aria-hidden="true" />
              </button>
            </div>

            <button
              type="button"
              onClick={() => setMobileMenuOpen(true)}
              aria-label="Open menu"
              className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-xl border border-[var(--border)] hover:bg-[var(--surface-muted)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)] sm:hidden"
            >
              <Menu className="h-4 w-4" aria-hidden="true" />
            </button>

            <button
              type="button"
              onClick={toggleTheme}
              aria-label={`Switch to ${theme === 'dark' ? 'light' : 'dark'} theme`}
              className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-xl border border-[var(--border)] p-2 hover:bg-[var(--surface-muted)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)] sm:min-h-0 sm:min-w-0"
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
              privateMode={privateMode}
              adminToken={adminToken}
              compact
            />
          </div>
        )}
      </header>

      <main id="main-content" className="mx-auto w-full max-w-5xl flex-1 px-4 py-8">
        {swUpdateAvailable && (
          <div
            role="status"
            className="mb-4 flex items-center justify-between gap-3 rounded-xl border border-[var(--accent)]/40 bg-[var(--accent)]/10 px-4 py-2 text-xs text-[var(--fg)]"
          >
            <span>A new app version is ready offline.</span>
            <button
              type="button"
              onClick={() => {
                if (waitingWorkerRef.current) {
                  waitingWorkerRef.current.postMessage({ type: 'SKIP_WAITING' });
                }
                window.location.reload();
              }}
              className="rounded-lg bg-[var(--accent)] px-3 py-1 font-medium text-[var(--accent-fg)]"
            >
              Reload
            </button>
          </div>
        )}

        {privateMode && (
          <div
            role="status"
            className="mb-4 flex items-center gap-2 rounded-xl border border-[var(--accent)]/40 bg-[var(--accent)]/10 px-4 py-2 text-xs"
          >
            <EyeOff className="h-3.5 w-3.5 shrink-0 text-[var(--accent)]" aria-hidden="true" />
            <span>
              Private Search Mode enabled — queries use POST body, bypass server/local history, skip
              URL parameters, and send <code>Cache-Control: no-store</code>.
            </span>
          </div>
        )}

        {toast && (
          <div
            role="status"
            className="mb-4 rounded-xl border border-emerald-400/50 bg-emerald-500/10 px-4 py-2 text-xs text-emerald-800 dark:text-emerald-300"
          >
            {toast}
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
                privateMode={privateMode}
                adminToken={adminToken}
                autoFocus
              />
            </div>

            <div className="mt-4 flex flex-wrap items-center justify-center gap-2 text-xs text-[var(--fg-muted)]">
              <button
                type="button"
                aria-expanded={operatorsOpen}
                onClick={() => setOperatorsOpen((prev) => !prev)}
                className="rounded-lg border border-[var(--border)] bg-[var(--surface)] px-2.5 py-1 font-medium text-[var(--fg)] hover:border-[var(--accent)]"
              >
                {operatorsOpen ? 'Hide Operators' : 'Operators'}
              </button>
              <button
                type="button"
                onClick={() => setAdvancedOpen(true)}
                className="rounded-lg border border-[var(--border)] px-2.5 py-1 font-medium text-[var(--accent)] hover:bg-[var(--surface-muted)]"
              >
                Advanced Builder
              </button>
              <button
                type="button"
                onClick={() => setFiltersOpen((prev) => !prev)}
                aria-expanded={filtersOpen}
                className="rounded-lg border border-[var(--border)] px-2.5 py-1 font-medium text-[var(--fg-muted)] hover:bg-[var(--surface-muted)] hover:text-[var(--fg)] sm:hidden"
              >
                Filters
              </button>
            </div>

            {operatorsOpen && (
              <div className="mt-3 flex flex-wrap items-center justify-center gap-2 text-xs text-[var(--fg-muted)]">
                {[
                  { label: '"exact phrase"', insert: '""' },
                  { label: 'site:', insert: 'site:' },
                  { label: '-site:', insert: '-site:' },
                  { label: 'intitle:', insert: 'intitle:' },
                  { label: 'inurl:', insert: 'inurl:' },
                  { label: 'prog:', insert: 'prog:python' },
                  { label: 'symbol:', insert: 'symbol:' },
                  { label: 'lang:', insert: 'lang:en' },
                  { label: '!kw', insert: '!kw' },
                  { label: '!hyb', insert: '!hyb' },
                  { label: '!code', insert: '!code' },
                  { label: '!img', insert: '!img' },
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
            )}

            {health && health.indexed_documents === 0 && (
              <OnboardingCard
                adminToken={adminToken}
                onIndexChanged={() => void loadSystemMetadata()}
                onOpenAdmin={() => setAdminOpen(true)}
                onRunStarterQuery={(sq) => {
                  setQuery(sq);
                  void executeSearch(sq, 1);
                }}
              />
            )}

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

            {!privateMode && localHistory.length > 0 && (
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

            <div
              role="tablist"
              aria-label="Search verticals"
              className="flex flex-wrap items-center gap-1.5 border-b border-[var(--border)] pb-2.5"
            >
              {VERTICAL_TABS.map((vt, idx) => {
                const active = vertical === vt.id;
                return (
                  <button
                    key={vt.id}
                    type="button"
                    role="tab"
                    aria-selected={active}
                    onClick={() => {
                      setVertical(vt.id);
                      void executeSearch(submittedQuery, 1, { vertical: vt.id });
                    }}
                    onKeyDown={(e) => handleVerticalKeyDown(e, idx)}
                    className={`rounded-lg px-3 py-1.5 text-xs font-medium transition-colors ${
                      active
                        ? 'bg-[var(--accent)] text-[var(--accent-fg)]'
                        : 'text-[var(--fg-muted)] hover:bg-[var(--surface-muted)] hover:text-[var(--fg)]'
                    }`}
                  >
                    {vt.label}
                  </button>
                );
              })}
              {health?.federation_enabled && !privateMode && (
                <button
                  type="button"
                  aria-pressed={federated}
                  onClick={() => {
                    const nextFed = !federated;
                    setFederated(nextFed);
                    void executeSearch(submittedQuery, 1, { federated: nextFed });
                  }}
                  className={`rounded-lg border px-2.5 py-1 text-xs font-medium ${
                    federated
                      ? 'border-[var(--accent)] bg-[var(--accent)]/15 text-[var(--accent)]'
                      : 'border-[var(--border)] text-[var(--fg-muted)]'
                  }`}
                >
                  Federated
                </button>
              )}
              <button
                type="button"
                onClick={() => setAdvancedOpen(true)}
                className="ml-auto rounded-lg border border-[var(--border)] px-2.5 py-1 text-xs font-medium hover:bg-[var(--surface-muted)]"
              >
                Advanced
              </button>
            </div>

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
                  {(searchResponse.clustered_count ?? 0) > 0 &&
                    ` · ${searchResponse.clustered_count} clustered`}
                  {searchResponse.federated_used &&
                    ` · federated ${searchResponse.federated_peers_queried ?? 0} peer(s)`}
                </span>
              ) : null}

              <div className="flex flex-wrap items-center gap-2">
                {searchResponse && searchResponse.results.length > 0 && (
                  <>
                    <button
                      type="button"
                      onClick={() => handleExport('json')}
                      className="inline-flex items-center gap-1 rounded-lg border border-[var(--border)] bg-[var(--surface)] px-2.5 py-1 text-[11px] hover:bg-[var(--surface-muted)]"
                    >
                      <Download className="h-3 w-3" aria-hidden="true" />
                      JSON
                    </button>
                    <button
                      type="button"
                      onClick={() => handleExport('csv')}
                      className="inline-flex items-center gap-1 rounded-lg border border-[var(--border)] bg-[var(--surface)] px-2.5 py-1 text-[11px] hover:bg-[var(--surface-muted)]"
                    >
                      <Download className="h-3 w-3" aria-hidden="true" />
                      CSV
                    </button>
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

            {!loading && searchResponse?.knowledge_card && !error && (
              <KnowledgeCard
                entity={searchResponse.knowledge_card}
                onInspectDocument={(docId) => void handleInspectDocument(docId)}
              />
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

            {loading ? (
              <SearchSkeleton />
            ) : vertical === 'images' && searchResponse && searchResponse.results.length > 0 ? (
              <ImageResultGrid
                results={searchResponse.results}
                allowExternalPreviews={Boolean(appSettings?.allow_external_image_previews)}
                onInspectDocument={(docId) => void handleInspectDocument(docId)}
              />
            ) : vertical === 'code' && searchResponse && searchResponse.results.length > 0 ? (
              <div className="space-y-4">
                {searchResponse.results.map((item) => (
                  <CodeResultCard
                    key={item.document_id}
                    result={item}
                    onInspectDocument={(docId) => void handleInspectDocument(docId)}
                    onSelectSymbol={(sym) => {
                      const nextQ = `${submittedQuery} symbol:${sym}`.trim();
                      setQuery(nextQ);
                      void executeSearch(nextQ, 1);
                    }}
                  />
                ))}
              </div>
            ) : (
              <div className="space-y-4">
                {searchResponse?.results.map((item, idx) => (
                  <ResultCard
                    key={item.document_id}
                    result={item}
                    focused={idx === focusedResultIdx}
                    canDelete={canDelete}
                    onBookmark={(r) => void handleBookmarkResult(r)}
                    onDeleteDocument={(docId) => void handleDeleteDocument(docId)}
                    onInspectDocument={(docId) => void handleInspectDocument(docId)}
                  />
                ))}
              </div>
            )}

            {!loading && searchResponse && (
              <QueryRefinementBar
                relatedQueries={searchResponse.related_queries ?? []}
                prfTerms={searchResponse.prf_terms ?? []}
                onAppendTerm={(term) => {
                  const nextQ = `${submittedQuery} ${term}`.trim();
                  setQuery(nextQ);
                  void executeSearch(nextQ, 1);
                }}
              />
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
          key={
            appSettings
              ? `${appSettings.default_search_mode}-${appSettings.default_page_size}-${appSettings.max_page_size}-${String(appSettings.store_search_history)}-${String(appSettings.offline_cache_enabled)}-${appSettings.bm25_k1}`
              : 'default'
          }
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
          adminToken={adminToken}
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

      <AdvancedSearchModal
        open={advancedOpen}
        onClose={() => setAdvancedOpen(false)}
        onApplyQuery={(built) => {
          setQuery(built);
          void executeSearch(built, 1);
        }}
      />

      <MobileMenuSheet
        open={mobileMenuOpen}
        onClose={() => setMobileMenuOpen(false)}
        indexedDocuments={health?.indexed_documents}
        filtersOpen={filtersOpen}
        onOpenWorkspace={() => setWorkspaceOpen(true)}
        onToggleFilters={() => setFiltersOpen((prev) => !prev)}
        onOpenInsights={() => setCorpusOpen(true)}
        onOpenAdmin={() => setAdminOpen(true)}
        onOpenSettings={() => setSettingsOpen(true)}
      />

      <Footer version={health?.version ?? '1.1.0'} onOpenShortcuts={() => setShortcutsOpen(true)} />

      <ShortcutsModal open={shortcutsOpen} onClose={() => setShortcutsOpen(false)} />

      <WorkspaceModal
        open={workspaceOpen}
        onClose={() => setWorkspaceOpen(false)}
        adminToken={adminToken}
        currentQuery={submittedQuery || query}
        onRunQuery={(qToRun, colId) => {
          setQuery(qToRun);
          setCollectionId(colId);
          void executeSearch(qToRun, 1, { collectionId: colId ?? null });
        }}
        onIndexChanged={() => void loadSystemMetadata()}
      />
    </div>
  );
}

export default App;
