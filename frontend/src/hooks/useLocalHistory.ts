import { useCallback, useState } from 'react';

const STORAGE_KEY = 'pse_local_search_history_v1';
const MAX_LOCAL_HISTORY = 15;

export interface LocalHistoryItem {
  query: string;
  mode: string;
  timestamp: string;
}

function loadInitialHistory(): LocalHistoryItem[] {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw) as unknown;
    if (!Array.isArray(parsed)) return [];
    return parsed.filter(
      (item): item is LocalHistoryItem =>
        typeof item === 'object' &&
        item !== null &&
        typeof (item as LocalHistoryItem).query === 'string' &&
        typeof (item as LocalHistoryItem).mode === 'string' &&
        typeof (item as LocalHistoryItem).timestamp === 'string',
    );
  } catch {
    return [];
  }
}

export function useLocalHistory() {
  const [items, setItems] = useState<LocalHistoryItem[]>(loadInitialHistory);

  const addEntry = useCallback((query: string, mode: string) => {
    const cleaned = query.trim();
    if (!cleaned) return;
    setItems((prev) => {
      const filtered = prev.filter((item) => item.query.toLowerCase() !== cleaned.toLowerCase());
      const next = [
        { query: cleaned, mode, timestamp: new Date().toISOString() },
        ...filtered,
      ].slice(0, MAX_LOCAL_HISTORY);
      try {
        window.localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
      } catch {
        // Ignore storage quota errors cleanly
      }
      return next;
    });
  }, []);

  const clearLocalHistory = useCallback(() => {
    setItems([]);
    try {
      window.localStorage.removeItem(STORAGE_KEY);
    } catch {
      // Ignore storage access errors
    }
  }, []);

  return { items, addEntry, clearLocalHistory };
}
