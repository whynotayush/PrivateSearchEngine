(() => {
  const { DEFAULT_BASE_URL, api, normalizeBaseUrlStrict, isLocalHost } = globalThis.pseShared;

  const form = document.getElementById('options-form');
  const input = document.getElementById('base-url');
  const crawlKeyInput = document.getElementById('crawl-key');
  const defaultPrivateInput = document.getElementById('default-private');
  const testBtn = document.getElementById('test-conn');
  const clearKeyBtn = document.getElementById('clear-key');
  const warningEl = document.getElementById('options-warning');
  const statusEl = document.getElementById('options-status');

  function updateSecurityWarning(parsed) {
    if (parsed.protocol === 'http:' && !isLocalHost(parsed.hostname)) {
      warningEl.textContent =
        'Warning: plain HTTP over a remote network exposes queries and crawl keys.';
    } else {
      warningEl.textContent = '';
    }
  }

  async function ensureHostPermission(parsed) {
    if (isLocalHost(parsed.hostname) || !api.permissions || !api.permissions.request) {
      return true;
    }
    return Boolean(await api.permissions.request({ origins: [`${parsed.origin}/*`] }));
  }

  async function init() {
    try {
      const stored = await api.storage.local.get([
        'pseBaseUrl',
        'pseCrawlKey',
        'pseDefaultPrivate',
      ]);
      const value = String((stored && stored.pseBaseUrl) || DEFAULT_BASE_URL);
      input.value = value;
      crawlKeyInput.value = stored && stored.pseCrawlKey ? String(stored.pseCrawlKey) : '';
      defaultPrivateInput.checked = Boolean(stored && stored.pseDefaultPrivate);
      try {
        updateSecurityWarning(normalizeBaseUrlStrict(value).parsed);
      } catch {
        warningEl.textContent = '';
      }
    } catch {
      input.value = DEFAULT_BASE_URL;
      crawlKeyInput.value = '';
      defaultPrivateInput.checked = false;
    }
  }

  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    try {
      const { parsed, normalized } = normalizeBaseUrlStrict(input.value);
      updateSecurityWarning(parsed);
      const granted = await ensureHostPermission(parsed);
      if (!granted) {
        statusEl.textContent = `Host permission denied for ${parsed.origin}.`;
        return;
      }
      const crawlKey = crawlKeyInput.value.trim();
      const defaultPrivate = Boolean(defaultPrivateInput.checked);
      await api.storage.local.set({
        pseBaseUrl: normalized,
        pseCrawlKey: crawlKey,
        pseDefaultPrivate: defaultPrivate,
      });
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
      const { parsed, normalized } = normalizeBaseUrlStrict(input.value);
      updateSecurityWarning(parsed);
      const granted = await ensureHostPermission(parsed);
      if (!granted) {
        statusEl.textContent = `Host permission denied for ${parsed.origin}.`;
        return;
      }
      const resp = await fetch(`${normalized}/api/v1/health`);
      if (!resp.ok) {
        statusEl.textContent = `Instance replied HTTP ${resp.status}.`;
        return;
      }
      const data = await resp.json();
      statusEl.textContent = data.database_ok
        ? `Connected: v${data.version} · ${data.indexed_documents} docs · db=${data.database_dialect || 'sqlite'} · queue=${data.queue_backend || 'sqlite'} · mode=${data.deployment_mode || 'local'} · fed=${Boolean(data.federation_enabled)}.`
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
