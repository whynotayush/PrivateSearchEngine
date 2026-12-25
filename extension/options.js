(() => {
  const DEFAULT_BASE_URL = 'http://127.0.0.1:4173';
  const api = typeof browser !== 'undefined' ? browser : chrome;

  const form = document.getElementById('options-form');
  const input = document.getElementById('base-url');
  const statusEl = document.getElementById('options-status');

  async function init() {
    try {
      const stored = await api.storage.local.get(['pseBaseUrl']);
      input.value = String((stored && stored.pseBaseUrl) || DEFAULT_BASE_URL);
    } catch {
      input.value = DEFAULT_BASE_URL;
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
      await api.storage.local.set({ pseBaseUrl: parsed.origin });
      input.value = parsed.origin;
      statusEl.textContent = `Saved ${parsed.origin}`;
    } catch {
      statusEl.textContent = 'Enter a valid URL (e.g. http://127.0.0.1:4173).';
    }
  });

  void init();
})();
