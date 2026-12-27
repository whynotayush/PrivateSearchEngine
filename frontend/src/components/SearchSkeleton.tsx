export function SearchSkeleton() {
  return (
    <div aria-busy="true" aria-label="Loading search results" className="space-y-4">
      {[0, 1, 2].map((idx) => (
        <div
          key={idx}
          className="animate-pulse rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-5"
        >
          <div className="mb-2.5 flex items-center gap-2">
            <div className="h-5 w-5 rounded-md bg-[var(--surface-muted)]" />
            <div className="h-3.5 w-32 rounded bg-[var(--surface-muted)]" />
            <div className="h-3.5 w-48 rounded bg-[var(--surface-muted)]" />
          </div>
          <div className="h-5 w-3/4 rounded bg-[var(--surface-muted)]" />
          <div className="mt-3 space-y-2">
            <div className="h-3.5 w-full rounded bg-[var(--surface-muted)]" />
            <div className="h-3.5 w-5/6 rounded bg-[var(--surface-muted)]" />
          </div>
          <div className="mt-4 flex items-center gap-2 border-t border-[var(--border)] pt-3">
            <div className="h-5 w-16 rounded bg-[var(--surface-muted)]" />
            <div className="h-5 w-20 rounded bg-[var(--surface-muted)]" />
            <div className="ml-auto h-7 w-20 rounded-lg bg-[var(--surface-muted)]" />
          </div>
        </div>
      ))}
    </div>
  );
}
