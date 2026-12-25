(() => {
  const DEFAULT_BASE_URL = 'http://127.0.0.1:4173';
  const api = typeof browser !== 'undefined' ? browser : chrome;

  const form = document.getElementById('options-form');
  const input = document.getElementById('base-url');
  const crawlKeyInput = document.getElementById('crawl-key');
  const statusEl = document.getElementById('options-status');

  async function init() {
    try {
      const stored = await api.storage.local.get(['pseBaseUrl', 'pseCrawlKey']);
      input.value = String((stored && stored.pseBaseUrl) || DEFAULT_BASE_URL);
      crawlKeyInput.value = stored && stored.pseCrawlKey ? String(stored.pseCrawlKey) : '';
    } catch {
      input.value = DEFAULT_BASE_URL;
      crawlKeyInput.value = '';
    }
  }

  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    try {
      const parsed = new URL(input.value.trim());
      if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
        statusEl.textContent = 'Only http:// or https:// URLs are permitted.';
        return;
      }
      const crawlKey = crawlKeyInput.value.trim();
      await api.storage.local.set({ pseBaseUrl: parsed.origin, pseCrawlKey: crawlKey });
      input.value = parsed.origin;
      statusEl.textContent = crawlKey
        ? `Saved ${parsed.origin} with scoped crawl key.`
        : `Saved ${parsed.origin} (read-only search mode).`;
    } catch {
      statusEl.textContent = 'Enter a valid URL (e.g. http://127.0.0.1:4173).';
    }
  });

  void init();
})();
