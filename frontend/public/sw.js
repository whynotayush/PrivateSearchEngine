/* Private Search Engine Offline-Capable PWA Service Worker (v4) */
const STATIC_CACHE = 'pse-static-v4';
const SEARCH_CACHE = 'pse-search-v4';
const APP_SHELL = ['/', '/index.html', '/icon.svg', '/manifest.webmanifest'];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches
      .open(STATIC_CACHE)
      .then((cache) => cache.addAll(APP_SHELL))
      .then(() => self.skipWaiting()),
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys
            .filter((k) => k !== STATIC_CACHE && k !== SEARCH_CACHE)
            .map((k) => caches.delete(k)),
        ),
      )
      .then(() => self.clients.claim()),
  );
});

self.addEventListener('fetch', (event) => {
  const req = event.request;
  if (req.method !== 'GET') return;

  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;

  // Never cache administrative, metrics, audit, or auth-sensitive routes.
  if (
    url.pathname.startsWith('/api/v1/admin') ||
    url.pathname.startsWith('/api/v1/crawl') ||
    url.pathname.startsWith('/api/v1/index') ||
    url.pathname.startsWith('/api/v1/ranking') ||
    url.pathname.startsWith('/api/v1/metrics') ||
    url.pathname.startsWith('/api/v1/embeddings')
  ) {
    return;
  }

  // Network-first for public search queries with offline cache fallback.
  if (url.pathname === '/api/v1/search') {
    event.respondWith(
      fetch(req)
        .then((response) => {
          if (response.ok) {
            const copy = response.clone();
            caches.open(SEARCH_CACHE).then((cache) => cache.put(req, copy));
          }
          return response;
        })
        .catch(async () => {
          const cached = await caches.match(req);
          if (cached) {
            const headers = new Headers(cached.headers);
            headers.set('X-PSE-Cache', 'offline');
            return new Response(cached.body, {
              status: cached.status,
              statusText: cached.statusText,
              headers,
            });
          }
          return new Response(
            JSON.stringify({ detail: 'Offline and no cached results found for this query.' }),
            { status: 503, headers: { 'Content-Type': 'application/json' } },
          );
        }),
    );
    return;
  }

  if (url.pathname.startsWith('/api/')) return;

  // Navigation fallback to cached app shell when offline.
  if (req.mode === 'navigate') {
    event.respondWith(
      fetch(req).catch(async () => (await caches.match('/index.html')) || Response.error()),
    );
    return;
  }

  // Stale-while-revalidate for static assets.
  event.respondWith(
    caches.match(req).then((cached) => {
      const network = fetch(req)
        .then((response) => {
          if (response.ok) {
            const copy = response.clone();
            caches.open(STATIC_CACHE).then((cache) => cache.put(req, copy));
          }
          return response;
        })
        .catch(() => cached || Response.error());
      return cached || network;
    }),
  );
});
