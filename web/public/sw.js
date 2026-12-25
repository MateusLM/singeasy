// Keeps the app, the fonts and the sounds on the device, so that saved pieces play without a connection.
const CACHE = 'singeasy-1'
self.addEventListener('install', () => self.skipWaiting())
self.addEventListener('activate', (e) => e.waitUntil(self.clients.claim()))
self.addEventListener('fetch', (e) => {
  const url = new URL(e.request.url)
  if (e.request.method !== 'GET' || url.origin !== location.origin || url.pathname.includes('/api/')) return
  const fixed = /\/(assets|sounds)\//.test(url.pathname)
  e.respondWith(
    caches.open(CACHE).then(async (cache) => {
      const saved = await cache.match(e.request)
      if (fixed && saved) return saved
      try {
        // GitHub lets browsers reuse a page for ten minutes; ask every time, so that a new version shows at once.
        const fresh = await fetch(e.request.url, { cache: fixed ? 'default' : 'no-cache' })
        if (fresh.ok) cache.put(e.request, fresh.clone())
        return fresh
      } catch (err) {
        if (saved) return saved
        throw err
      }
    }),
  )
})
