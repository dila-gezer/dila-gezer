// GlowCare Pro Service Worker v3
// Strateji: Statik sayfalar için "önce ağ, çevrimdışıyken önbellek"; /api/ istekleri önbelleğe alınmaz.
const CACHE_NAME = 'glowcare-cache-v3';
const urlsToCache = [
  '/',
  '/index.html',
  '/login.html',
  '/app.html',
  '/manifest.json',
  '/icon-192.png',
  '/icon-512.png'
];

self.addEventListener('install', event => {
  self.skipWaiting();
  event.waitUntil(
    caches.open(CACHE_NAME).then(cache => cache.addAll(urlsToCache)).catch(() => {})
  );
});

self.addEventListener('activate', event => {
  event.waitUntil(
    caches.keys()
      .then(keys => Promise.all(keys.filter(k => k !== CACHE_NAME).map(k => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', event => {
  const req = event.request;
  if (req.method !== 'GET') return;

  const url = new URL(req.url);
  // Harici API'ler (Open-Meteo vb.) ve backend /api/ uç noktaları önbelleğe alınmaz
  if (url.origin !== self.location.origin || url.pathname.startsWith('/api/')) return;

  event.respondWith(
    fetch(req)
      .then(response => {
        if (response && response.ok) {
          const copy = response.clone();
          caches.open(CACHE_NAME).then(cache => cache.put(req, copy)).catch(() => {});
        }
        return response;
      })
      .catch(() => caches.match(req).then(r => r || caches.match('/login.html')))
  );
});
