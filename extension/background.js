/* Clean-room cross-browser MV3 background worker (Firefox 121+ & Chromium 121+) */
(() => {
  const DEFAULT_BASE_URL = 'http://127.0.0.1:4173';
  const api = typeof browser !== 'undefined' ? browser : chrome;
  const MENU_SEARCH_ID = 'pse-search-selection';
  const MENU_QUEUE_ID = 'pse-queue-crawl';

  function sanitizeBaseUrl(raw) {
    try {
      const parsed = new URL(String(raw || DEFAULT_BASE_URL).trim());
      if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
        return DEFAULT_BASE_URL;
      }
      const cleanPath = parsed.pathname.replace(/\/+$/, '');
      return `${parsed.origin}${cleanPath}`;
    } catch {
      return DEFAULT_BASE_URL;
    }
  }

  function setStatusBadge(text, color) {
    if (!api.action || !api.action.setBadgeText) return;
    try {
      api.action.setBadgeText({ text });
      if (api.action.setBadgeBackgroundColor) {
        api.action.setBadgeBackgroundColor({ color });
      }
      setTimeout(() => {
        try {
          api.action.setBadgeText({ text: '' });
        } catch {
          // ignore
        }
      }, 4000);
    } catch {
      // Badge updates optional in restricted contexts
    }
  }

  async function readConfig() {
    try {
      const stored = await api.storage.local.get(['pseBaseUrl', 'pseCrawlKey']);
      return {
        baseUrl: sanitizeBaseUrl(stored && stored.pseBaseUrl),
        crawlKey: stored && stored.pseCrawlKey ? String(stored.pseCrawlKey).trim() : '',
      };
    } catch {
      return { baseUrl: DEFAULT_BASE_URL, crawlKey: '' };
    }
  }

  function registerMenus() {
    if (!api.contextMenus) return;
    try {
      api.contextMenus.removeAll(() => {
        api.contextMenus.create({
          id: MENU_SEARCH_ID,
          title: 'Search "%s" with Private Search Engine',
          contexts: ['selection'],
        });
        api.contextMenus.create({
          id: MENU_QUEUE_ID,
          title: 'Queue this page for Private Search crawl',
          contexts: ['page', 'link'],
        });
      });
    } catch {
      // Context menu setup optional if restricted
    }
  }

  if (api.runtime && api.runtime.onInstalled) {
    api.runtime.onInstalled.addListener(() => {
      registerMenus();
    });
  }
  if (api.runtime && api.runtime.onStartup) {
    api.runtime.onStartup.addListener(() => {
      registerMenus();
    });
  }

  if (api.omnibox && api.omnibox.onInputEntered) {
    api.omnibox.onInputEntered.addListener(async (text, disposition) => {
      const { baseUrl } = await readConfig();
      const cleaned = String(text || '').trim();
      const target = cleaned ? `${baseUrl}/?q=${encodeURIComponent(cleaned)}` : `${baseUrl}/`;
      if (disposition === 'currentTab' && api.tabs && api.tabs.update) {
        api.tabs.update({ url: target });
      } else if (api.tabs && api.tabs.create) {
        api.tabs.create({ url: target });
      }
    });
  }

  if (api.contextMenus && api.contextMenus.onClicked) {
    api.contextMenus.onClicked.addListener(async (info) => {
      const { baseUrl, crawlKey } = await readConfig();
      if (info.menuItemId === MENU_SEARCH_ID && info.selectionText) {
        const q = String(info.selectionText).trim().slice(0, 512);
        if (q && api.tabs && api.tabs.create) {
          api.tabs.create({ url: `${baseUrl}/?q=${encodeURIComponent(q)}` });
        }
        return;
      }
      if (info.menuItemId === MENU_QUEUE_ID) {
        const candidateUrl = String(info.linkUrl || info.pageUrl || '').trim();
        if (!candidateUrl.startsWith('http://') && !candidateUrl.startsWith('https://')) {
          return;
        }
        if (!crawlKey) {
          setStatusBadge('KEY', '#d97706');
          if (api.runtime && api.runtime.openOptionsPage) {
            api.runtime.openOptionsPage();
          }
          return;
        }
        try {
          const parsedTarget = new URL(candidateUrl);
          const resp = await fetch(`${baseUrl}/api/v1/crawl/jobs`, {
            method: 'POST',
            headers: {
              'Content-Type': 'application/json',
              'X-Admin-Token': crawlKey,
            },
            body: JSON.stringify({
              seed_urls: [candidateUrl],
              max_depth: 0,
              max_pages: 1,
              allowed_domains: [parsedTarget.hostname],
              blocked_domains: [],
              run_immediately: false,
            }),
          });
          if (resp.ok) {
            setStatusBadge('OK', '#16a34a');
          } else {
            setStatusBadge(String(resp.status), '#dc2626');
          }
        } catch {
          setStatusBadge('ERR', '#dc2626');
        }
      }
    });
  }
})();
