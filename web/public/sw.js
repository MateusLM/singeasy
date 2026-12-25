// Keeps the app, the fonts and the sounds on the device, so that saved pieces play without a connection.
const CACHE = 'singeasy-2'
self.addEventListener('install', (e) => {
  self.skipWaiting()
  // The first visit has to be enough: the page itself was loaded before this could keep it.
  e.waitUntil(
    caches.open(CACHE).then(async (cache) => {
      const page = await fetch('./', { cache: 'no-cache' })
      const parts = [...(await page.clone().text()).matchAll(/(?:src|href)="(\.\/assets\/[^"]+)"/g)].map((m) => m[1])
      await cache.put('./', page)
      await Promise.all(parts.map((p) => cache.add(p)))
    }),
  )
})
self.addEventListener('activate', (e) =>
  e.waitUntil(
    caches.keys().then((all) => Promise.all(all.filter((k) => k.startsWith('singeasy-') && k !== CACHE).map((k) => caches.delete(k)))).then(() => self.clients.claim()),
  ),
)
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
