import { useEffect, useId, useRef, useState } from 'react';
import { Clock, Search, Sparkles, X } from 'lucide-react';
import { fetchSuggestions } from '../services/api';
import type { LocalHistoryItem } from '../hooks/useLocalHistory';
import type { SuggestItem } from '../types/search';

interface SearchBarProps {
  query: string;
  onQueryChange: (next: string) => void;
  onSubmit: (queryToRun?: string) => void;
  recentHistory: LocalHistoryItem[];
  autoFocus?: boolean;
  compact?: boolean;
  privateMode?: boolean;
  adminToken?: string;
}

export function SearchBar({
  query,
  onQueryChange,
  onSubmit,
  recentHistory,
  autoFocus = false,
  compact = false,
  privateMode = false,
  adminToken,
}: SearchBarProps) {
  const inputRef = useRef<HTMLInputElement>(null);
  const blurTimerRef = useRef<number | null>(null);
  const listboxId = useId();
  const [open, setOpen] = useState(false);
  const [activeIndex, setActiveIndex] = useState(-1);
  const [remoteSuggestions, setRemoteSuggestions] = useState<SuggestItem[]>([]);

  const trimmedQuery = query.trim();
  const localSuggestions: SuggestItem[] = privateMode
    ? []
    : recentHistory.slice(0, 6).map((h) => ({
        text: h.query,
        source: 'history',
      }));
  const suggestions = trimmedQuery ? remoteSuggestions : localSuggestions;

  useEffect(() => {
    const handleGlobalKey = (event: KeyboardEvent) => {
      const active = document.activeElement as HTMLElement | null;
      if (
        event.key === '/' &&
        !event.ctrlKey &&
        !event.metaKey &&
        !event.altKey &&
        !document.querySelector('[role="dialog"]') &&
        active?.tagName !== 'INPUT' &&
        active?.tagName !== 'TEXTAREA' &&
        active?.tagName !== 'SELECT' &&
        !active?.isContentEditable
      ) {
        event.preventDefault();
        inputRef.current?.focus();
      }
    };
    window.addEventListener('keydown', handleGlobalKey);
    return () => {
      window.removeEventListener('keydown', handleGlobalKey);
      if (blurTimerRef.current !== null) {
        window.clearTimeout(blurTimerRef.current);
      }
    };
  }, []);

  useEffect(() => {
    if (!trimmedQuery) {
      return;
    }

    const controller = new AbortController();
    const timer = window.setTimeout(async () => {
      try {
        const res = await fetchSuggestions(trimmedQuery, 7, controller.signal, {
          privateMode,
          adminToken,
        });
        if (!controller.signal.aborted) {
          setRemoteSuggestions(
            privateMode ? res.suggestions.filter((s) => s.source !== 'history') : res.suggestions,
          );
          setActiveIndex(-1);
        }
      } catch (err) {
        if (err instanceof DOMException && err.name === 'AbortError') return;
        if (!controller.signal.aborted) {
          const matchingLocal = privateMode
            ? []
            : recentHistory
                .filter((h) => h.query.toLowerCase().includes(trimmedQuery.toLowerCase()))
                .slice(0, 5)
                .map((h) => ({ text: h.query, source: 'history' as const }));
          setRemoteSuggestions(matchingLocal);
        }
      }
    }, 140);

    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [trimmedQuery, recentHistory, privateMode, adminToken]);

  const handleKeyDown = (event: React.KeyboardEvent<HTMLInputElement>) => {
    if (event.key === 'ArrowDown') {
      if (suggestions.length > 0) {
        event.preventDefault();
        setOpen(true);
        setActiveIndex((prev) => (prev + 1) % suggestions.length);
      }
    } else if (event.key === 'ArrowUp') {
      if (suggestions.length > 0) {
        event.preventDefault();
        setOpen(true);
        setActiveIndex((prev) => (prev <= 0 ? suggestions.length - 1 : prev - 1));
      }
    } else if (event.key === 'Escape') {
      setOpen(false);
      setActiveIndex(-1);
    } else if (event.key === 'Enter') {
      if (open && activeIndex >= 0 && suggestions[activeIndex]) {
        event.preventDefault();
        const chosen = suggestions[activeIndex].text;
        onQueryChange(chosen);
        setOpen(false);
        onSubmit(chosen);
      } else {
        setOpen(false);
      }
    }
  };

  return (
    <div className="relative w-full">
      <form
        role="search"
        aria-label="Private web search"
        onSubmit={(e) => {
          e.preventDefault();
          setOpen(false);
          onSubmit();
        }}
        className="flex w-full items-center gap-2 rounded-2xl border border-[var(--border)] bg-[var(--surface)] px-3.5 shadow-sm transition-shadow focus-within:border-[var(--accent)] focus-within:ring-2 focus-within:ring-[var(--accent)]/25"
      >
        <Search className="h-5 w-5 shrink-0 text-[var(--fg-muted)]" aria-hidden="true" />
        <input
          ref={inputRef}
          type="search"
          role="combobox"
          aria-haspopup="listbox"
          autoFocus={autoFocus}
          value={query}
          onChange={(e) => {
            onQueryChange(e.target.value);
            setActiveIndex(-1);
            setOpen(true);
          }}
          onFocus={() => {
            if (blurTimerRef.current !== null) {
              window.clearTimeout(blurTimerRef.current);
              blurTimerRef.current = null;
            }
            setOpen(true);
          }}
          onBlur={() => {
            blurTimerRef.current = window.setTimeout(() => setOpen(false), 150);
          }}
          onKeyDown={handleKeyDown}
          placeholder='Search indexed web… e.g. "neural ranking" prog:python -ads site:example.com'
          aria-label="Search query"
          aria-autocomplete="list"
          aria-expanded={open && suggestions.length > 0}
          aria-controls={listboxId}
          aria-activedescendant={activeIndex >= 0 ? `${listboxId}-opt-${activeIndex}` : undefined}
          className={`w-full min-w-0 bg-transparent text-[var(--fg)] placeholder:text-[var(--fg-muted)] focus:outline-none ${
            compact ? 'py-2.5 text-sm' : 'py-3.5 text-base'
          }`}
        />
        {query && (
          <button
            type="button"
            onClick={() => {
              onQueryChange('');
              inputRef.current?.focus();
            }}
            aria-label="Clear search query"
            className="shrink-0 rounded-lg p-1.5 text-[var(--fg-muted)] hover:bg-[var(--surface-muted)] hover:text-[var(--fg)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        )}
        <button
          type="submit"
          className={`shrink-0 rounded-xl bg-[var(--accent)] font-medium text-[var(--accent-fg)] transition-opacity hover:opacity-90 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)] focus-visible:ring-offset-2 ${
            compact ? 'px-3.5 py-1.5 text-xs' : 'px-5 py-2 text-sm'
          }`}
        >
          Search
        </button>
      </form>

      {open && suggestions.length > 0 && (
        <ul
          id={listboxId}
          role="listbox"
          aria-label="Search suggestions"
          className="absolute z-30 mt-1.5 w-full overflow-hidden rounded-xl border border-[var(--border)] bg-[var(--surface)] py-1 shadow-lg"
        >
          {suggestions.map((item, idx) => {
            const isActive = idx === activeIndex;
            return (
              <li
                key={`${item.source}-${item.text}`}
                id={`${listboxId}-opt-${idx}`}
                role="option"
                aria-selected={isActive}
                onMouseDown={(e) => {
                  e.preventDefault();
                  onQueryChange(item.text);
                  setOpen(false);
                  onSubmit(item.text);
                }}
                className={`flex cursor-pointer items-center justify-between gap-2 px-3.5 py-2 text-sm ${
                  isActive
                    ? 'bg-[var(--surface-muted)] text-[var(--fg)]'
                    : 'text-[var(--fg)] hover:bg-[var(--surface-muted)]'
                }`}
              >
                <span className="flex min-w-0 items-center gap-2.5">
                  {item.source === 'history' ? (
                    <Clock
                      className="h-3.5 w-3.5 shrink-0 text-[var(--fg-muted)]"
                      aria-hidden="true"
                    />
                  ) : (
                    <Sparkles
                      className="h-3.5 w-3.5 shrink-0 text-[var(--accent)]"
                      aria-hidden="true"
                    />
                  )}
                  <span className="truncate">{item.text}</span>
                </span>
                <span className="ml-2 shrink-0 text-xs text-[var(--fg-muted)]">{item.source}</span>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
