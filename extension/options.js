(() => {
  const DEFAULT_BASE_URL = 'http://127.0.0.1:4173';
  const api = typeof browser !== 'undefined' ? browser : chrome;

  const form = document.getElementById('options-form');
  const input = document.getElementById('base-url');
  const crawlKeyInput = document.getElementById('crawl-key');
  const testBtn = document.getElementById('test-conn');
  const clearKeyBtn = document.getElementById('clear-key');
  const warningEl = document.getElementById('options-warning');
  const statusEl = document.getElementById('options-status');

  function normalizeBaseUrl(raw) {
    const parsed = new URL(String(raw).trim());
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
      throw new Error('Only http:// or https:// URLs are permitted.');
    }
    const cleanPath = parsed.pathname.replace(/\/+$/, '');
    return {
      parsed,
      normalized: `${parsed.origin}${cleanPath}`,
    };
  }

  function isLocalHost(hostname) {
    return hostname === '127.0.0.1' || hostname === 'localhost' || hostname === '[::1]';
  }

  function updateSecurityWarning(parsed) {
    if (parsed.protocol === 'http:' && !isLocalHost(parsed.hostname)) {
      warningEl.textContent =
        'Warning: plain HTTP over a remote network exposes queries and crawl keys.';
    } else {
      warningEl.textContent = '';
    }
  }

  async function init() {
    try {
      const stored = await api.storage.local.get(['pseBaseUrl', 'pseCrawlKey']);
      const value = String((stored && stored.pseBaseUrl) || DEFAULT_BASE_URL);
      input.value = value;
      crawlKeyInput.value = stored && stored.pseCrawlKey ? String(stored.pseCrawlKey) : '';
      try {
        updateSecurityWarning(normalizeBaseUrl(value).parsed);
      } catch {
        warningEl.textContent = '';
      }
    } catch {
      input.value = DEFAULT_BASE_URL;
      crawlKeyInput.value = '';
    }
  }

  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    try {
      const { parsed, normalized } = normalizeBaseUrl(input.value);
      updateSecurityWarning(parsed);
      if (!isLocalHost(parsed.hostname) && api.permissions && api.permissions.request) {
        const granted = await api.permissions.request({ origins: [`${parsed.origin}/*`] });
        if (!granted) {
          statusEl.textContent = `Host permission denied for ${parsed.origin}.`;
          return;
        }
      }
      const crawlKey = crawlKeyInput.value.trim();
      await api.storage.local.set({ pseBaseUrl: normalized, pseCrawlKey: crawlKey });
      input.value = normalized;
      statusEl.textContent = crawlKey
        ? `Saved ${normalized} with scoped crawl key (never use an admin key).`
        : `Saved ${normalized} (read-only search mode).`;
    } catch {
      statusEl.textContent = 'Enter a valid http(s) URL (e.g. http://127.0.0.1:4173).';
    }
  });

  testBtn.addEventListener('click', async () => {
    statusEl.textContent = 'Testing connection…';
    try {
      const { parsed, normalized } = normalizeBaseUrl(input.value);
      updateSecurityWarning(parsed);
      const resp = await fetch(`${normalized}/api/v1/health`);
      if (!resp.ok) {
        statusEl.textContent = `Instance replied HTTP ${resp.status}.`;
        return;
      }
      const data = await resp.json();
      statusEl.textContent = data.database_ok
        ? `Connected: v${data.version} · ${data.indexed_documents} indexed docs (${data.deployment_mode || 'local'}).`
        : 'Connected, but database reported degraded status.';
    } catch {
      statusEl.textContent = 'Connection failed. Check URL, CORS, and host permission.';
    }
  });

  clearKeyBtn.addEventListener('click', async () => {
    crawlKeyInput.value = '';
    await api.storage.local.set({ pseCrawlKey: '' });
    statusEl.textContent = 'Cleared stored crawl key (read-only search mode active).';
  });

  void init();
})();
