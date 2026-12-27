import { BarChart3, Layers, Server, Settings, SlidersHorizontal, X } from 'lucide-react';

interface MobileMenuSheetProps {
  open: boolean;
  onClose: () => void;
  indexedDocuments?: number;
  filtersOpen: boolean;
  onOpenWorkspace: () => void;
  onToggleFilters: () => void;
  onOpenInsights: () => void;
  onOpenAdmin: () => void;
  onOpenSettings: () => void;
}

export function MobileMenuSheet({
  open,
  onClose,
  indexedDocuments,
  filtersOpen,
  onOpenWorkspace,
  onToggleFilters,
  onOpenInsights,
  onOpenAdmin,
  onOpenSettings,
}: MobileMenuSheetProps) {
  if (!open) return null;

  const actions = [
    { label: 'Workspace', icon: Layers, onClick: onOpenWorkspace, active: false },
    {
      label: filtersOpen ? 'Hide Filters' : 'Filters',
      icon: SlidersHorizontal,
      onClick: onToggleFilters,
      active: filtersOpen,
    },
    { label: 'Insights', icon: BarChart3, onClick: onOpenInsights, active: false },
    { label: 'Crawl & Index', icon: Server, onClick: onOpenAdmin, active: false },
    { label: 'Search Settings', icon: Settings, onClick: onOpenSettings, active: false },
  ];

  return (
    <div
      className="fixed inset-0 z-50 sm:hidden"
      role="dialog"
      aria-modal="true"
      aria-label="Navigation menu"
    >
      <div
        className="absolute inset-0 bg-black/50 backdrop-blur-[1px]"
        onClick={onClose}
        aria-hidden="true"
      />
      <div className="absolute right-0 top-0 flex h-full w-72 max-w-[85vw] flex-col border-l border-[var(--border)] bg-[var(--surface)] p-4 shadow-xl">
        <div className="flex items-center justify-between border-b border-[var(--border)] pb-3">
          <div>
            <p className="text-sm font-semibold">Menu</p>
            {typeof indexedDocuments === 'number' && (
              <p className="font-mono text-[11px] text-[var(--fg-muted)]">
                {indexedDocuments} indexed document(s)
              </p>
            )}
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close navigation menu"
            className="flex min-h-[44px] min-w-[44px] items-center justify-center rounded-xl border border-[var(--border)] hover:bg-[var(--surface-muted)]"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>
        <div className="mt-3 flex flex-col gap-1.5">
          {actions.map((item) => {
            const Icon = item.icon;
            return (
              <button
                key={item.label}
                type="button"
                onClick={() => {
                  onClose();
                  item.onClick();
                }}
                className={`flex min-h-[44px] items-center gap-3 rounded-xl px-3.5 text-left text-sm font-medium transition-colors ${
                  item.active
                    ? 'bg-[var(--accent)]/15 text-[var(--accent)]'
                    : 'text-[var(--fg)] hover:bg-[var(--surface-muted)]'
                }`}
              >
                <Icon className="h-4 w-4 shrink-0" aria-hidden="true" />
                {item.label}
              </button>
            );
          })}
        </div>
      </div>
    </div>
  );
}
