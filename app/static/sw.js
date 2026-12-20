const CACHE_NAME = "sintu-studio-shell-v20";
const APP_SHELL = [
  "/login",
  "/static/manifest.json",
  "/static/style.css",
  "/static/app.js",
  "/static/agent_catalog.js",
  "/static/agent_catalog.css?v=2",
  "/static/premium_dashboard.css?v=4",
  "/static/category-news.svg",
  "/static/category-transport.svg",
  "/static/category-wildlife.svg",
  "/static/category-government.svg",
  "/static/production_studio.js",
  "/static/offline_media.js",
  "/static/production_studio.css",
  "/static/offline.html",
  "/static/icon.svg",
  "/static/brand-logo.svg",
  "/static/login.js"
];

self.addEventListener("install", event => {
  event.waitUntil(caches.open(CACHE_NAME).then(cache => cache.addAll(APP_SHELL)));
  self.skipWaiting();
});

self.addEventListener("activate", event => {
  event.waitUntil(
    caches.keys().then(keys => Promise.all(
      keys.filter(key => key !== CACHE_NAME).map(key => caches.delete(key))
    ))
  );
  self.clients.claim();
});

self.addEventListener("fetch", event => {
  const request = event.request;
  const url = new URL(request.url);
  if (request.method !== "GET" || url.origin !== self.location.origin) return;
  if (url.pathname.startsWith("/api/")) return;

  if (request.mode === "navigate") {
    event.respondWith(
      fetch(request).then(response => {
        if (response.ok) {
          // Never cache the authenticated dashboard HTML.
        }
        return response;
      }).catch(() => caches.match("/static/offline.html"))
    );
    return;
  }

  event.respondWith(
    caches.match(request).then(cached => cached || fetch(request).then(response => {
      if (response.ok) {
        const copy = response.clone();
        caches.open(CACHE_NAME).then(cache => cache.put(request, copy));
      }
      return response;
    }))
  );
});
