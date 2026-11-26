// Smart QR Attendance — Service Worker
// Cache version: bump this whenever static assets change
const CACHE_NAME = 'smart-attendance-v1';

// Assets to pre-cache on install (static files only — Django pages are network-first)
const STATIC_ASSETS = [
  '/static/core/style.css',
  '/static/core/icons/icon-192.png',
  '/static/core/icons/icon-512.png',
  '/static/core/manifest.json',
  // Offline fallback page (served when network fails)
  '/offline/',
];

// ── Install: pre-cache static assets ──────────────────────────────────────────
self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => {
      console.log('[SW] Pre-caching static assets');
      // Use individual add calls so one failure doesn't break all
      return Promise.allSettled(
        STATIC_ASSETS.map((url) => cache.add(url).catch(() => null))
      );
    }).then(() => self.skipWaiting())
  );
});

// ── Activate: clean up old caches ─────────────────────────────────────────────
self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(
        keys
          .filter((key) => key !== CACHE_NAME)
          .map((key) => {
            console.log('[SW] Deleting old cache:', key);
            return caches.delete(key);
          })
      )
    ).then(() => self.clients.claim())
  );
});

// ── Fetch: strategy selection ─────────────────────────────────────────────────
self.addEventListener('fetch', (event) => {
  const { request } = event;
  const url = new URL(request.url);

  // Skip non-GET requests and cross-origin requests
  if (request.method !== 'GET') return;
  if (url.origin !== self.location.origin) {
    // For CDN assets (Bootstrap, etc.) — cache-first
    if (url.hostname.includes('cdn.jsdelivr.net') ||
        url.hostname.includes('cdnjs.cloudflare.com') ||
        url.hostname.includes('stackpath.bootstrapcdn.com')) {
      event.respondWith(cdnCacheFirst(request));
    }
    return;
  }

  // Static files → cache-first
  if (url.pathname.startsWith('/static/')) {
    event.respondWith(cacheFirst(request));
    return;
  }

  // Admin pages → network only (don't cache admin UI)
  if (url.pathname.startsWith('/admin/')) return;

  // All other Django pages → network-first with offline fallback
  event.respondWith(networkFirstWithFallback(request));
});

// ── Strategies ────────────────────────────────────────────────────────────────

async function cacheFirst(request) {
  const cached = await caches.match(request);
  if (cached) return cached;
  try {
    const response = await fetch(request);
    if (response.ok) {
      const cache = await caches.open(CACHE_NAME);
      cache.put(request, response.clone());
    }
    return response;
  } catch {
    return new Response('Asset not available offline.', { status: 503 });
  }
}

async function cdnCacheFirst(request) {
  const cached = await caches.match(request);
  if (cached) return cached;
  try {
    const response = await fetch(request);
    if (response.ok) {
      const cache = await caches.open(CACHE_NAME);
      cache.put(request, response.clone());
    }
    return response;
  } catch {
    return new Response('CDN asset not available offline.', { status: 503 });
  }
}

async function networkFirstWithFallback(request) {
  try {
    const response = await fetch(request);
    // Cache successful HTML responses for offline fallback
    if (response.ok && response.headers.get('content-type')?.includes('text/html')) {
      const cache = await caches.open(CACHE_NAME);
      cache.put(request, response.clone());
    }
    return response;
  } catch {
    // Try cache first
    const cached = await caches.match(request);
    if (cached) return cached;
    // Try offline page
    const offline = await caches.match('/offline/');
    if (offline) return offline;
    return new Response(
      '<h1>You are offline</h1><p>Please check your connection.</p>',
      { status: 503, headers: { 'Content-Type': 'text/html' } }
    );
  }
}
