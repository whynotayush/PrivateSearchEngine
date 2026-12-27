import { useEffect, useRef } from 'react';
import type { ReactNode } from 'react';
import { X } from 'lucide-react';
import { useFocusTrap } from '../hooks/useFocusTrap';

interface ModalShellProps {
  open: boolean;
  onClose: () => void;
  titleId: string;
  title: string;
  closeLabel: string;
  icon?: ReactNode;
  maxWidthClass?: string;
  variant?: 'modal' | 'drawer';
  children: ReactNode;
}

export function ModalShell({
  open,
  onClose,
  titleId,
  title,
  closeLabel,
  icon,
  maxWidthClass = 'max-w-2xl',
  variant = 'modal',
  children,
}: ModalShellProps) {
  const closeBtnRef = useRef<HTMLButtonElement>(null);
  const dialogRef = useRef<HTMLDivElement>(null);
  const prevFocusRef = useRef<HTMLElement | null>(null);
  const onCloseRef = useRef(onClose);

  useFocusTrap(dialogRef, open);

  useEffect(() => {
    onCloseRef.current = onClose;
  }, [onClose]);

  useEffect(() => {
    if (!open) return;
    prevFocusRef.current =
      document.activeElement instanceof HTMLElement ? document.activeElement : null;
    closeBtnRef.current?.focus();

    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onCloseRef.current();
    };
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('keydown', onKey);
      prevFocusRef.current?.focus();
    };
  }, [open]);

  if (!open) return null;

  return (
    <div
      className={
        variant === 'drawer'
          ? 'fixed inset-0 z-50 flex justify-end bg-black/50'
          : 'fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4'
      }
      role="dialog"
      aria-modal="true"
      aria-labelledby={titleId}
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        ref={dialogRef}
        className={
          variant === 'drawer'
            ? `h-full w-full ${maxWidthClass} overflow-y-auto border-l border-[var(--border)] bg-[var(--surface)] p-6 shadow-2xl`
            : `max-h-[90vh] w-full ${maxWidthClass} overflow-y-auto rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-6 shadow-2xl`
        }
      >
        <div className="flex items-center justify-between gap-4 border-b border-[var(--border)] pb-3">
          <div className="flex min-w-0 items-center gap-2">
            {icon}
            <h2 id={titleId} className="break-words text-lg font-semibold">
              {title}
            </h2>
          </div>
          <button
            ref={closeBtnRef}
            type="button"
            onClick={onClose}
            aria-label={closeLabel}
            className="shrink-0 rounded-lg p-1.5 text-[var(--fg-muted)] hover:bg-[var(--surface-muted)] hover:text-[var(--fg)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
          >
            <X className="h-5 w-5" aria-hidden="true" />
          </button>
        </div>
        {children}
      </div>
    </div>
  );
}
