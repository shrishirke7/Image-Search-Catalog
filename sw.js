/* Swarnshilp Jewellery Visual Catalog — Progressive Web App Service Worker */
const CACHE_NAME = 'swarnshilp-catalog-pwa-v3';
const THUMB_CACHE = 'swarnshilp-thumbs-v1';
const STATIC_ASSETS = [
  '/',
  '/manifest.json',
  '/static/icons/icon-192.png',
  '/static/icons/icon-512.png',
  '/static/icons/icon-maskable-192.png',
  '/static/icons/icon-maskable-512.png',
  '/static/icons/apple-touch-icon-180.png',
  '/static/icons/apple-touch-icon-167.png',
  '/static/icons/apple-touch-icon-152.png',
  '/static/icons/icon.svg',
  '/apple-touch-icon.png',
  '/favicon.ico'
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) =>
      cache.addAll(STATIC_ASSETS).catch((err) => {
        console.warn('[PWA SW] Partial precache:', err);
      })
    ).then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(
        keys.map((key) => {
          if (key !== CACHE_NAME && key !== THUMB_CACHE) {
            return caches.delete(key);
          }
        })
      )
    ).then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (event) => {
  const req = event.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);

  // Never intercept cross-origin or API mutations/data
  if (url.origin !== self.location.origin) return;
  if (url.pathname.startsWith('/api/') && !url.pathname.startsWith('/api/media/thumb/')) {
    return;
  }

  // Catalog thumbnails: Cache-First with background refresh (blazing fast scrolling for 1000+ designs)
  if (url.pathname.startsWith('/api/media/thumb/')) {
    event.respondWith(
      caches.open(THUMB_CACHE).then((cache) =>
        cache.match(req).then((cached) => {
          const networkFetch = fetch(req)
            .then((res) => {
              if (res && res.status === 200) {
                cache.put(req, res.clone());
              }
              return res;
            })
            .catch(() => cached || Response.error());
          return cached || networkFetch;
        })
      )
    );
    return;
  }

  // Navigation requests: Network-first with offline app shell fallback
  if (req.mode === 'navigate') {
    event.respondWith(
      fetch(req).catch(() =>
        caches.match(req).then((cached) => cached || caches.match('/'))
      )
    );
    return;
  }

  // JS & CSS: Network-first so app updates always take effect immediately
  if (url.pathname.startsWith('/static/js/') || url.pathname.startsWith('/static/css/')) {
    event.respondWith(
      fetch(req)
        .then((res) => {
          if (res && res.status === 200) {
            const clone = res.clone();
            caches.open(CACHE_NAME).then((c) => c.put(req, clone));
          }
          return res;
        })
        .catch(() => caches.match(req))
    );
    return;
  }

  // Icons & static assets: Stale-While-Revalidate
  if (
    url.pathname.startsWith('/static/') ||
    url.pathname === '/manifest.json' ||
    url.pathname === '/apple-touch-icon.png' ||
    url.pathname === '/favicon.ico'
  ) {
    event.respondWith(
      caches.match(req).then((cached) => {
        const net = fetch(req)
          .then((res) => {
            if (res && res.status === 200) {
              const clone = res.clone();
              caches.open(CACHE_NAME).then((c) => c.put(req, clone));
            }
            return res;
          })
          .catch(() => cached || Response.error());
        return cached || net;
      })
    );
  }
});

self.addEventListener('message', (event) => {
  if (event.data && event.data.type === 'SKIP_WAITING') {
    self.skipWaiting();
  }
});
