(() => {
  const { DEFAULT_BASE_URL, api, isSafeHttpUrl, readConfig } = globalThis.pseShared;

  const form = document.getElementById('search-form');
  const queryInput = document.getElementById('query-input');
  const bangSelect = document.getElementById('bang-select');
  const verticalSelect = document.getElementById('vertical-select');
  const privateToggle = document.getElementById('private-toggle');
  const statusEl = document.getElementById('status');
  const dymBox = document.getElementById('dym-box');
  const resultsEl = document.getElementById('results');
  const instantBox = document.getElementById('instant-box');
  const instantExpr = document.getElementById('instant-expr');
  const instantVal = document.getElementById('instant-val');
  const openFullBtn = document.getElementById('open-full');
  const openOptionsBtn = document.getElementById('open-options');

  let currentBaseUrl = DEFAULT_BASE_URL;
  let activeAbort = null;

  async function init() {
    const cfg = await readConfig();
    currentBaseUrl = cfg.baseUrl;
    privateToggle.checked = Boolean(cfg.defaultPrivate);
  }

  function clearChildren(node) {
    while (node.firstChild) {
      node.removeChild(node.firstChild);
    }
  }

  function renderResults(data, runCorrection) {
    clearChildren(resultsEl);
    clearChildren(dymBox);
    dymBox.hidden = true;

    if (data.did_you_mean) {
      const label = document.createTextNode('Did you mean ');
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'link-btn';
      btn.textContent = String(data.did_you_mean);
      btn.addEventListener('click', () => runCorrection(String(data.did_you_mean)));
      dymBox.appendChild(label);
      dymBox.appendChild(btn);
      dymBox.appendChild(document.createTextNode('?'));
      dymBox.hidden = false;
    }

    if (data.instant_answer && data.instant_answer.value) {
      instantExpr.textContent = String(data.instant_answer.expression || '');
      instantVal.textContent = String(data.instant_answer.value);
      instantBox.hidden = false;
    } else {
      instantBox.hidden = true;
    }

    const items = Array.isArray(data.results) ? data.results.slice(0, 6) : [];
    if (items.length === 0 && !data.instant_answer) {
      const empty = document.createElement('li');
      empty.className = 'empty-note';
      empty.textContent = 'No matching indexed documents found.';
      resultsEl.appendChild(empty);
      return;
    }

    for (const item of items) {
      const li = document.createElement('li');
      li.className = 'result-item';

      if (isSafeHttpUrl(item.url)) {
        const link = document.createElement('a');
        link.className = 'result-title';
        link.textContent = String(item.title || item.url || 'Untitled');
        link.href = item.url;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        li.appendChild(link);
      } else {
        const title = document.createElement('div');
        title.className = 'result-title';
        title.textContent = String(item.title || 'Untitled');
        li.appendChild(title);
      }

      const domain = document.createElement('div');
      domain.className = 'result-domain';
      domain.textContent = String(item.domain || '');
      li.appendChild(domain);

      const snippetText = String(item.meta_description || '');
      if (snippetText) {
        const snippet = document.createElement('p');
        snippet.className = 'result-snippet';
        snippet.textContent = snippetText;
        li.appendChild(snippet);
      }
      resultsEl.appendChild(li);
    }
  }

  async function runSearch(rawInput) {
    const raw = String(rawInput || '').trim();
    if (!raw) return;
    const bang = bangSelect.value.trim();
    const q = bang ? `${bang} ${raw}` : raw;
    const vertical = verticalSelect.value || 'all';
    const isPrivate = privateToggle.checked;

    if (activeAbort) activeAbort.abort();
    const controller = new AbortController();
    activeAbort = controller;

    statusEl.textContent = isPrivate ? 'Searching (private POST)…' : 'Searching…';
    instantBox.hidden = true;
    dymBox.hidden = true;
    clearChildren(resultsEl);

    try {
      let resp;
      if (isPrivate) {
        resp = await fetch(`${currentBaseUrl}/api/v1/search`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            q,
            vertical,
            page_size: 6,
            explain: false,
            private_mode: true,
          }),
          signal: controller.signal,
        });
      } else {
        const qs = new URLSearchParams({ q, vertical, page_size: '6', explain: 'false' });
        resp = await fetch(`${currentBaseUrl}/api/v1/search?${qs.toString()}`, {
          signal: controller.signal,
        });
      }
      if (!resp.ok) {
        statusEl.textContent = `Search failed (HTTP ${resp.status})`;
        return;
      }
      const data = await resp.json();
      statusEl.textContent = `${data.total_results} result(s) · ${Number(data.duration_ms || 0).toFixed(1)} ms (${data.effective_mode})`;
      renderResults(data, (corrected) => {
        queryInput.value = corrected;
        void runSearch(corrected);
      });
    } catch (err) {
      if (err && err.name === 'AbortError') return;
      statusEl.textContent = `Unable to reach ${currentBaseUrl}. Check Settings.`;
    }
  }

  form.addEventListener('submit', (event) => {
    event.preventDefault();
    void runSearch(queryInput.value);
  });

  openFullBtn.addEventListener('click', () => {
    const raw = queryInput.value.trim();
    const bang = bangSelect.value.trim();
    const q = bang ? `${bang} ${raw}` : raw;
    const vertical = verticalSelect.value;
    const params = new URLSearchParams();
    if (q) params.set('q', q);
    if (vertical && vertical !== 'all') params.set('vertical', vertical);
    const qs = params.toString();
    const target = qs ? `${currentBaseUrl}/?${qs}` : `${currentBaseUrl}/`;
    api.tabs.create({ url: target });
  });

  openOptionsBtn.addEventListener('click', () => {
    if (api.runtime.openOptionsPage) {
      api.runtime.openOptionsPage();
    }
  });

  void init();
})();
