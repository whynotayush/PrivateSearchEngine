import { useEffect, useRef, useState } from 'react';
import { HelpCircle, X } from 'lucide-react';
import { useFocusTrap } from '../hooks/useFocusTrap';

interface AdvancedSearchModalProps {
  open: boolean;
  onClose: () => void;
  onApplyQuery: (query: string) => void;
}

export function AdvancedSearchModal({ open, onClose, onApplyQuery }: AdvancedSearchModalProps) {
  const [allWords, setAllWords] = useState('');
  const [exactPhrase, setExactPhrase] = useState('');
  const [excludeWords, setExcludeWords] = useState('');
  const [site, setSite] = useState('');
  const [titleText, setTitleText] = useState('');
  const [urlText, setUrlText] = useState('');
  const [fileType, setFileType] = useState('');
  const [author, setAuthor] = useState('');
  const [afterDate, setAfterDate] = useState('');
  const [beforeDate, setBeforeDate] = useState('');
  const [collection, setCollection] = useState('');
  const [progLang, setProgLang] = useState('');
  const [symbol, setSymbol] = useState('');

  const closeRef = useRef<HTMLButtonElement>(null);
  const dialogRef = useRef<HTMLDivElement>(null);
  const onCloseRef = useRef(onClose);
  useFocusTrap(dialogRef, open);

  useEffect(() => {
    onCloseRef.current = onClose;
  }, [onClose]);

  useEffect(() => {
    if (!open) return;
    closeRef.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onCloseRef.current();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open]);

  if (!open) return null;

  const buildQuery = () => {
    const parts: string[] = [];
    if (allWords.trim()) parts.push(allWords.trim());
    if (exactPhrase.trim()) parts.push(`"${exactPhrase.trim()}"`);
    if (excludeWords.trim()) {
      for (const word of excludeWords.trim().split(/\s+/)) {
        parts.push(`-${word.replace(/^-+/, '')}`);
      }
    }
    if (site.trim()) parts.push(`site:${site.trim()}`);
    if (titleText.trim()) {
      parts.push(
        titleText.includes(' ') ? `intitle:"${titleText.trim()}"` : `intitle:${titleText.trim()}`,
      );
    }
    if (urlText.trim()) parts.push(`inurl:${urlText.trim()}`);
    if (fileType.trim()) parts.push(`filetype:${fileType.trim().replace(/^\./, '')}`);
    if (author.trim()) {
      parts.push(author.includes(' ') ? `author:"${author.trim()}"` : `author:${author.trim()}`);
    }
    if (afterDate.trim()) parts.push(`after:${afterDate.trim()}`);
    if (beforeDate.trim()) parts.push(`before:${beforeDate.trim()}`);
    if (collection.trim()) {
      parts.push(
        collection.includes(' ')
          ? `collection:"${collection.trim()}"`
          : `collection:${collection.trim()}`,
      );
    }
    if (progLang.trim()) parts.push(`prog:${progLang.trim()}`);
    if (symbol.trim()) parts.push(`symbol:${symbol.trim()}`);
    return parts.join(' ');
  };

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const built = buildQuery();
    if (!built) return;
    onApplyQuery(built);
    onClose();
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4"
      role="dialog"
      aria-modal="true"
      aria-labelledby="advanced-search-title"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        ref={dialogRef}
        className="max-h-[90vh] w-full max-w-xl overflow-y-auto rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-6 shadow-2xl"
      >
        <div className="flex items-center justify-between border-b border-[var(--border)] pb-3">
          <div className="flex items-center gap-2">
            <HelpCircle className="h-5 w-5 text-[var(--accent)]" aria-hidden="true" />
            <h2 id="advanced-search-title" className="text-lg font-semibold">
              Advanced Search &amp; Query Grammar
            </h2>
          </div>
          <button
            ref={closeRef}
            type="button"
            onClick={onClose}
            aria-label="Close advanced search"
            className="rounded-lg p-1.5 text-[var(--fg-muted)] hover:bg-[var(--surface-muted)]"
          >
            <X className="h-5 w-5" aria-hidden="true" />
          </button>
        </div>

        <form onSubmit={handleSubmit} className="mt-4 space-y-3 text-xs">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <label className="flex flex-col gap-1">
              <span className="font-medium text-[var(--fg-muted)]">All of these words</span>
              <input
                type="text"
                value={allWords}
                onChange={(e) => setAllWords(e.target.value)}
                placeholder="bm25 ranking"
                className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5"
              />
            </label>
            <label className="flex flex-col gap-1">
              <span className="font-medium text-[var(--fg-muted)]">Exact phrase</span>
              <input
                type="text"
                value={exactPhrase}
                onChange={(e) => setExactPhrase(e.target.value)}
                placeholder="reciprocal rank fusion"
                className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5"
              />
            </label>
            <label className="flex flex-col gap-1">
              <span className="font-medium text-[var(--fg-muted)]">Exclude words</span>
              <input
                type="text"
                value={excludeWords}
                onChange={(e) => setExcludeWords(e.target.value)}
                placeholder="casino spam"
                className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5"
              />
            </label>
            <label className="flex flex-col gap-1">
              <span className="font-medium text-[var(--fg-muted)]">Site / domain</span>
              <input
                type="text"
                value={site}
                onChange={(e) => setSite(e.target.value)}
                placeholder="docs.example.org"
                className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5"
              />
            </label>
            <label className="flex flex-col gap-1">
              <span className="font-medium text-[var(--fg-muted)]">In title</span>
              <input
                type="text"
                value={titleText}
                onChange={(e) => setTitleText(e.target.value)}
                placeholder="architecture"
                className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5"
              />
            </label>
            <label className="flex flex-col gap-1">
              <span className="font-medium text-[var(--fg-muted)]">In URL</span>
              <input
                type="text"
                value={urlText}
                onChange={(e) => setUrlText(e.target.value)}
                placeholder="/docs/"
                className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5"
              />
            </label>
            <label className="flex flex-col gap-1">
              <span className="font-medium text-[var(--fg-muted)]">File type</span>
              <select
                value={fileType}
                onChange={(e) => setFileType(e.target.value)}
                className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5"
              >
                <option value="">Any</option>
                <option value="pdf">PDF</option>
                <option value="docx">DOCX</option>
                <option value="md">Markdown</option>
                <option value="txt">TXT</option>
                <option value="html">HTML</option>
              </select>
            </label>
            <label className="flex flex-col gap-1">
              <span className="font-medium text-[var(--fg-muted)]">Author</span>
              <input
                type="text"
                value={author}
                onChange={(e) => setAuthor(e.target.value)}
                placeholder="Ada Lovelace"
                className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5"
              />
            </label>
            <label className="flex flex-col gap-1">
              <span className="font-medium text-[var(--fg-muted)]">Published after</span>
              <input
                type="date"
                value={afterDate}
                onChange={(e) => setAfterDate(e.target.value)}
                className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5"
              />
            </label>
            <label className="flex flex-col gap-1">
              <span className="font-medium text-[var(--fg-muted)]">Published before</span>
              <input
                type="date"
                value={beforeDate}
                onChange={(e) => setBeforeDate(e.target.value)}
                className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5"
              />
            </label>
            <label className="flex flex-col gap-1">
              <span className="font-medium text-[var(--fg-muted)]">Programming language</span>
              <input
                type="text"
                value={progLang}
                onChange={(e) => setProgLang(e.target.value)}
                placeholder="python"
                className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5"
              />
            </label>
            <label className="flex flex-col gap-1">
              <span className="font-medium text-[var(--fg-muted)]">Code symbol</span>
              <input
                type="text"
                value={symbol}
                onChange={(e) => setSymbol(e.target.value)}
                placeholder="compute_bm25"
                className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5 font-mono"
              />
            </label>
            <label className="flex flex-col gap-1 sm:col-span-2">
              <span className="font-medium text-[var(--fg-muted)]">Collection name</span>
              <input
                type="text"
                value={collection}
                onChange={(e) => setCollection(e.target.value)}
                placeholder="Research"
                className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5"
              />
            </label>
          </div>

          <div className="rounded-xl bg-[var(--surface-muted)] p-3 font-mono text-[11px] leading-relaxed text-[var(--fg-muted)]">
            <div className="mb-1 font-semibold text-[var(--fg)]">Supported Grammar</div>
            <div>AND / OR / NOT · &quot;exact phrase&quot; · term* · (a OR b) · a NEAR/3 b</div>
            <div>
              site: · -site: · lang: · intitle: · -intitle: · inurl: · -inurl: · intext: · exact:
            </div>
            <div>
              filetype: · prog: · symbol: · author: · before:YYYY-MM-DD · after:YYYY-MM-DD ·
              collection: · source: · type:
            </div>
            <div>
              Bangs: !kw · !hyb · !sem · !date · !strict · !code · !img · !docs · !news ·
              !en/!fr/!hi/!bn/!or/!ja/!ko/!zh
            </div>
          </div>

          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={onClose}
              className="rounded-xl border border-[var(--border)] px-3.5 py-2 font-medium"
            >
              Cancel
            </button>
            <button
              type="submit"
              className="rounded-xl bg-[var(--accent)] px-4 py-2 font-medium text-[var(--accent-fg)]"
            >
              Run Query
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
