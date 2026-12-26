import type { SafeSearchMode, SearchMode, SortOrder } from '../types/search';

interface FiltersBarProps {
  mode: SearchMode;
  onModeChange: (mode: SearchMode) => void;
  embeddingsAvailable: boolean;
  domain: string;
  onDomainChange: (value: string) => void;
  language: string;
  onLanguageChange: (value: string) => void;
  dateFrom: string;
  onDateFromChange: (value: string) => void;
  dateTo: string;
  onDateToChange: (value: string) => void;
  sort: SortOrder;
  onSortChange: (value: SortOrder) => void;
  safeSearch: SafeSearchMode;
  onSafeSearchChange: (value: SafeSearchMode) => void;
  maxPerDomain?: number;
  onMaxPerDomainChange?: (value: number) => void;
  onApply?: () => void;
  onReset: () => void;
}

export function FiltersBar({
  mode,
  onModeChange,
  embeddingsAvailable,
  domain,
  onDomainChange,
  language,
  onLanguageChange,
  dateFrom,
  onDateFromChange,
  dateTo,
  onDateToChange,
  sort,
  onSortChange,
  safeSearch,
  onSafeSearchChange,
  maxPerDomain = 0,
  onMaxPerDomainChange,
  onApply,
  onReset,
}: FiltersBarProps) {
  const handleEnterApply = (event: React.KeyboardEvent<HTMLInputElement>) => {
    if (event.key === 'Enter' && onApply) {
      event.preventDefault();
      onApply();
    }
  };
  return (
    <section
      aria-label="Search filters and retrieval mode"
      className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-4"
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-1.5" role="group" aria-label="Search mode">
          {(['keyword', 'hybrid', 'semantic'] as const).map((option) => {
            const active = mode === option;
            const needsEmb = option !== 'keyword' && !embeddingsAvailable;
            return (
              <button
                key={option}
                type="button"
                onClick={() => onModeChange(option)}
                title={
                  needsEmb
                    ? 'Optional embeddings unavailable; backend gracefully falls back to keyword search.'
                    : undefined
                }
                className={`rounded-lg px-3 py-1.5 text-xs font-medium capitalize transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)] ${
                  active
                    ? 'bg-[var(--accent)] text-[var(--accent-fg)]'
                    : 'bg-[var(--surface-muted)] text-[var(--fg)] hover:opacity-85'
                }`}
              >
                {option}
                {needsEmb ? ' (fallback)' : ''}
              </button>
            );
          })}
        </div>

        <button
          type="button"
          onClick={onReset}
          className="text-xs font-medium text-[var(--fg-muted)] hover:text-[var(--fg)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
        >
          Reset filters
        </button>
      </div>

      <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-5">
        <label className="flex flex-col gap-1 text-xs">
          <span className="font-medium text-[var(--fg-muted)]">Domain</span>
          <input
            type="text"
            value={domain}
            onChange={(e) => onDomainChange(e.target.value)}
            onKeyDown={handleEnterApply}
            placeholder="example.com"
            className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5 text-xs text-[var(--fg)] focus:border-[var(--accent)] focus:outline-none"
          />
        </label>

        <label className="flex flex-col gap-1 text-xs">
          <span className="font-medium text-[var(--fg-muted)]">Language</span>
          <input
            type="text"
            value={language}
            onChange={(e) => onLanguageChange(e.target.value)}
            onKeyDown={handleEnterApply}
            placeholder="en"
            className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5 text-xs text-[var(--fg)] focus:border-[var(--accent)] focus:outline-none"
          />
        </label>

        <label className="flex flex-col gap-1 text-xs">
          <span className="font-medium text-[var(--fg-muted)]">From Date</span>
          <input
            type="date"
            value={dateFrom}
            onChange={(e) => onDateFromChange(e.target.value)}
            onKeyDown={handleEnterApply}
            className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5 text-xs text-[var(--fg)] focus:border-[var(--accent)] focus:outline-none"
          />
        </label>

        <label className="flex flex-col gap-1 text-xs">
          <span className="font-medium text-[var(--fg-muted)]">To Date</span>
          <input
            type="date"
            value={dateTo}
            onChange={(e) => onDateToChange(e.target.value)}
            onKeyDown={handleEnterApply}
            className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5 text-xs text-[var(--fg)] focus:border-[var(--accent)] focus:outline-none"
          />
        </label>

        <div className="grid grid-cols-3 gap-2">
          <label className="flex flex-col gap-1 text-xs">
            <span className="font-medium text-[var(--fg-muted)]">Sort</span>
            <select
              value={sort}
              onChange={(e) => onSortChange(e.target.value as SortOrder)}
              className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-2 py-1.5 text-xs text-[var(--fg)] focus:border-[var(--accent)] focus:outline-none"
            >
              <option value="relevance">Relevance</option>
              <option value="date">Newest</option>
            </select>
          </label>

          <label className="flex flex-col gap-1 text-xs">
            <span className="font-medium text-[var(--fg-muted)]">Safe Search</span>
            <select
              value={safeSearch}
              onChange={(e) => onSafeSearchChange(e.target.value as SafeSearchMode)}
              className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-2 py-1.5 text-xs text-[var(--fg)] focus:border-[var(--accent)] focus:outline-none"
            >
              <option value="off">Off</option>
              <option value="moderate">Moderate</option>
              <option value="strict">Strict</option>
            </select>
          </label>

          <label className="flex flex-col gap-1 text-xs">
            <span className="font-medium text-[var(--fg-muted)]">Per domain</span>
            <select
              aria-label="Max results per domain"
              value={maxPerDomain}
              onChange={(e) => onMaxPerDomainChange?.(Number(e.target.value))}
              className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-2 py-1.5 text-xs text-[var(--fg)] focus:border-[var(--accent)] focus:outline-none"
            >
              <option value={0}>All</option>
              {[1, 2, 3, 4, 5, 6, 7, 8, 9, 10].map((n) => (
                <option key={n} value={n}>
                  {n}
                </option>
              ))}
            </select>
          </label>
        </div>
      </div>
    </section>
  );
}
