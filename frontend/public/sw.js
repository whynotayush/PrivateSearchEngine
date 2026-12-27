/* Private Search Engine Privacy-First PWA Service Worker (v7) */
const STATIC_CACHE = 'pse-static-v7';
const SEARCH_CACHE = 'pse-search-v7';
const APP_SHELL = ['/', '/index.html', '/icon.svg', '/manifest.webmanifest'];
const MAX_SEARCH_CACHE_ENTRIES = 50;
const SEARCH_CACHE_TTL_MS = 24 * 60 * 60 * 1000;

let offlineSearchCachingEnabled = false;

const NEVER_CACHE_PREFIXES = [
  '/api/v1/admin',
  '/api/v1/crawl',
  '/api/v1/index',
  '/api/v1/ranking',
  '/api/v1/metrics',
  '/api/v1/embeddings',
  '/api/v1/history',
  '/api/v1/bookmarks',
  '/api/v1/saved-searches',
  '/api/v1/sessions',
  '/api/v1/collections',
  '/api/v1/sources',
  '/api/v1/ingest',
  '/api/v1/federation',
  '/api/v1/images/proxy',
];

async function clearSearchCache() {
  await caches.delete(SEARCH_CACHE);
}

async function pruneSearchCache() {
  const cache = await caches.open(SEARCH_CACHE);
  const keys = await cache.keys();
  if (keys.length <= MAX_SEARCH_CACHE_ENTRIES) return;
  const excess = keys.length - MAX_SEARCH_CACHE_ENTRIES;
  for (let i = 0; i < excess; i += 1) {
    await cache.delete(keys[i]);
  }
}

async function readCacheStats() {
  const cache = await caches.open(SEARCH_CACHE);
  const keys = await cache.keys();
  return { cacheName: SEARCH_CACHE, entries: keys.length, enabled: offlineSearchCachingEnabled };
}

self.addEventListener('message', (event) => {
  const data = event.data;
  if (!data || typeof data !== 'object') return;
  if (data.type === 'SKIP_WAITING') {
    self.skipWaiting();
    return;
  }
  if (data.type === 'SET_OFFLINE_CACHE') {
    offlineSearchCachingEnabled = Boolean(data.enabled);
    if (!offlineSearchCachingEnabled) {
      event.waitUntil(clearSearchCache());
    }
    return;
  }
  if (data.type === 'CLEAR_SEARCH_CACHE') {
    event.waitUntil(clearSearchCache());
    return;
  }
  if (data.type === 'GET_CACHE_STATS') {
    event.waitUntil(
      readCacheStats().then((stats) => {
        if (event.ports && event.ports[0]) {
          event.ports[0].postMessage(stats);
        } else if (event.source && typeof event.source.postMessage === 'function') {
          event.source.postMessage({ type: 'CACHE_STATS', ...stats });
        }
      }),
    );
  }
});

self.addEventListener('install', (event) => {
  event.waitUntil(caches.open(STATIC_CACHE).then((cache) => cache.addAll(APP_SHELL)));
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

  // Never cache authenticated, tenant-scoped, mutating, federated, or admin routes.
  if (req.headers.has('authorization') || req.headers.has('x-admin-token')) return;
  if (NEVER_CACHE_PREFIXES.some((prefix) => url.pathname.startsWith(prefix))) return;

  // Network-first for public search queries only when offline caching is explicitly opted in.
  if (url.pathname === '/api/v1/search') {
    const isPrivate =
      url.searchParams.get('private') === 'true' || url.searchParams.get('private') === '1';
    const isBookmarks = (url.searchParams.get('vertical') || '').toLowerCase() === 'bookmarks';
    const isFederated =
      url.searchParams.get('federated') === 'true' || url.searchParams.get('federated') === '1';
    if (!offlineSearchCachingEnabled || isPrivate || isBookmarks || isFederated) return;

    event.respondWith(
      fetch(req)
        .then((response) => {
          const cc = (response.headers.get('cache-control') || '').toLowerCase();
          const disallowStore = cc.includes('no-store') || cc.includes('private');
          if (response.ok && !disallowStore) {
            const headers = new Headers(response.headers);
            headers.set('X-PSE-Cached-At', String(Date.now()));
            const writePromise = response
              .clone()
              .blob()
              .then((body) =>
                caches.open(SEARCH_CACHE).then((cache) =>
                  cache
                    .put(
                      req,
                      new Response(body, {
                        status: response.status,
                        statusText: response.statusText,
                        headers,
                      }),
                    )
                    .then(() => pruneSearchCache()),
                ),
              )
              .catch(() => undefined);
            event.waitUntil(writePromise);
          }
          return response;
        })
        .catch(async () => {
          const cache = await caches.open(SEARCH_CACHE);
          const cached = await cache.match(req);
          if (cached) {
            const ts = Number(cached.headers.get('X-PSE-Cached-At') || 0);
            if (!ts || Date.now() - ts <= SEARCH_CACHE_TTL_MS) {
              const headers = new Headers(cached.headers);
              headers.set('X-PSE-Cache', 'offline');
              return new Response(cached.body, {
                status: cached.status,
                statusText: cached.statusText,
                headers,
              });
            }
            await cache.delete(req);
          }
          return new Response(
            JSON.stringify({ detail: 'Offline and no valid cached results found.' }),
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
            event.waitUntil(caches.open(STATIC_CACHE).then((cache) => cache.put(req, copy)));
          }
          return response;
        })
        .catch(() => cached || Response.error());
      return cached || network;
    }),
  );
});
