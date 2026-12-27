/* Clean-room shared utilities for Private Search Engine MV3 Companion (v1.1.0) — Ayush Anshuman Rout (@whynotayush) */
(() => {
  const DEFAULT_BASE_URL = 'http://127.0.0.1:4173';
  const api = typeof browser !== 'undefined' ? browser : chrome;

  function sanitizeBaseUrl(raw) {
    try {
      const parsed = new URL(String(raw || DEFAULT_BASE_URL).trim());
      if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
        return DEFAULT_BASE_URL;
      }
      if (parsed.username || parsed.password) {
        return DEFAULT_BASE_URL;
      }
      const cleanPath = parsed.pathname.replace(/\/+$/, '');
      return `${parsed.origin}${cleanPath}`;
    } catch {
      return DEFAULT_BASE_URL;
    }
  }

  function normalizeBaseUrlStrict(raw) {
    const parsed = new URL(String(raw).trim());
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
      throw new Error('Only http:// or https:// URLs are permitted.');
    }
    if (parsed.username || parsed.password) {
      throw new Error('Embedded credentials are not permitted in instance URLs.');
    }
    const cleanPath = parsed.pathname.replace(/\/+$/, '');
    return { parsed, normalized: `${parsed.origin}${cleanPath}` };
  }

  function isSafeHttpUrl(raw) {
    try {
      const parsed = new URL(String(raw));
      return parsed.protocol === 'http:' || parsed.protocol === 'https:';
    } catch {
      return false;
    }
  }

  function isLocalHost(hostname) {
    return hostname === '127.0.0.1' || hostname === 'localhost' || hostname === '[::1]';
  }

  async function readConfig() {
    try {
      const stored = await api.storage.local.get([
        'pseBaseUrl',
        'pseCrawlKey',
        'pseDefaultPrivate',
      ]);
      return {
        baseUrl: sanitizeBaseUrl(stored && stored.pseBaseUrl),
        crawlKey: stored && stored.pseCrawlKey ? String(stored.pseCrawlKey).trim() : '',
        defaultPrivate: Boolean(stored && stored.pseDefaultPrivate),
      };
    } catch {
      return { baseUrl: DEFAULT_BASE_URL, crawlKey: '', defaultPrivate: false };
    }
  }

  globalThis.pseShared = {
    DEFAULT_BASE_URL,
    api,
    sanitizeBaseUrl,
    normalizeBaseUrlStrict,
    isSafeHttpUrl,
    isLocalHost,
    readConfig,
  };
})();
