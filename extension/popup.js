(() => {
  const DEFAULT_BASE_URL = 'http://127.0.0.1:4173';
  const api = typeof browser !== 'undefined' ? browser : chrome;

  const form = document.getElementById('search-form');
  const queryInput = document.getElementById('query-input');
  const bangSelect = document.getElementById('bang-select');
  const statusEl = document.getElementById('status');
  const resultsEl = document.getElementById('results');
  const instantBox = document.getElementById('instant-box');
  const instantExpr = document.getElementById('instant-expr');
  const instantVal = document.getElementById('instant-val');
  const openFullBtn = document.getElementById('open-full');
  const openOptionsBtn = document.getElementById('open-options');

  let currentBaseUrl = DEFAULT_BASE_URL;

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

  function isSafeHttpUrl(raw) {
    try {
      const parsed = new URL(String(raw));
      return parsed.protocol === 'http:' || parsed.protocol === 'https:';
    } catch {
      return false;
    }
  }

  async function loadBaseUrl() {
    try {
      const stored = await api.storage.local.get(['pseBaseUrl']);
      currentBaseUrl = sanitizeBaseUrl(stored && stored.pseBaseUrl);
    } catch {
      currentBaseUrl = DEFAULT_BASE_URL;
    }
  }

  function clearChildren(node) {
    while (node.firstChild) {
      node.removeChild(node.firstChild);
    }
  }

  function renderResults(data) {
    clearChildren(resultsEl);
    if (data.instant_answer && data.instant_answer.value) {
      instantExpr.textContent = String(data.instant_answer.expression || '');
      instantVal.textContent = String(data.instant_answer.value);
      instantBox.hidden = false;
    } else {
      instantBox.hidden = true;
    }

    const items = Array.isArray(data.results) ? data.results.slice(0, 6) : [];
    for (const item of items) {
      const li = document.createElement('li');
      li.className = 'result-item';

      const link = document.createElement('a');
      link.className = 'result-title';
      link.textContent = String(item.title || item.url || 'Untitled');
      link.href = isSafeHttpUrl(item.url) ? item.url : '#';
      link.target = '_blank';
      link.rel = 'noopener noreferrer';

      const domain = document.createElement('div');
      domain.className = 'result-domain';
      domain.textContent = String(item.domain || '');

      const snippet = document.createElement('p');
      snippet.className = 'result-snippet';
      snippet.textContent = String(item.meta_description || '');

      li.appendChild(link);
      li.appendChild(domain);
      if (snippet.textContent) {
        li.appendChild(snippet);
      }
      resultsEl.appendChild(li);
    }
  }

  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    const raw = queryInput.value.trim();
    if (!raw) return;
    const bang = bangSelect.value.trim();
    const q = bang ? `${bang} ${raw}` : raw;

    statusEl.textContent = 'Searching…';
    instantBox.hidden = true;
    clearChildren(resultsEl);

    try {
      const endpoint = `${currentBaseUrl}/api/v1/search?q=${encodeURIComponent(q)}&page_size=6&explain=false`;
      const resp = await fetch(endpoint);
      if (!resp.ok) {
        statusEl.textContent = `Search failed (HTTP ${resp.status})`;
        return;
      }
      const data = await resp.json();
      statusEl.textContent = `${data.total_results} result(s) · ${Number(data.duration_ms || 0).toFixed(1)} ms (${data.effective_mode})`;
      renderResults(data);
    } catch {
      statusEl.textContent = `Unable to reach ${currentBaseUrl}. Check Options.`;
    }
  });

  openFullBtn.addEventListener('click', () => {
    const raw = queryInput.value.trim();
    const bang = bangSelect.value.trim();
    const q = bang ? `${bang} ${raw}` : raw;
    const target = q
      ? `${currentBaseUrl}/?q=${encodeURIComponent(q)}`
      : `${currentBaseUrl}/`;
    api.tabs.create({ url: target });
  });

  openOptionsBtn.addEventListener('click', () => {
    if (api.runtime.openOptionsPage) {
      api.runtime.openOptionsPage();
    }
  });

  void loadBaseUrl();
})();
