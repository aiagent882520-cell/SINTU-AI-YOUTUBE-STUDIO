const CACHE_NAME = "sintu-studio-shell-v27";
const APP_SHELL = [
  "/login",
  "/static/manifest.json",
  "/static/sintu_home.css?v=20261226-14",
  "/static/sintu_home.js?v=20261226-14",
  "/static/white_label.js?v=20261226-14",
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
  "/static/icons/favicon.ico",
  "/static/icons/favicon-64.png",
  "/static/icons/apple-touch-icon.png",
  "/static/icons/icon-192.png",
  "/static/icons/icon-512.png",
  "/static/brand/sintu_logo_official.png",
  "/static/brand-logo.svg",
  "/static/login.js"
];

self.addEventListener("install", event => {
  event.waitUntil(caches.open(CACHE_NAME).then(cache => cache.addAll(APP_SHELL)));
  self.skipWaiting();
});

self.addEventListener("activate", event => {
  event.waitUntil((async () => {
    const keys = await caches.keys();
    await Promise.all(keys.filter(key => key !== CACHE_NAME).map(key => caches.delete(key)));
    await self.clients.claim();
  })());
});

self.addEventListener("fetch", event => {
  const request = event.request;
  const url = new URL(request.url);
  if (request.method !== "GET" || url.origin !== self.location.origin) return;
  if (url.pathname.startsWith("/api/")) return;

  const isHtmlDocument = request.mode === "navigate" ||
    url.pathname === "/" || url.pathname === "/index.html" || url.pathname === "/dashboard";
  if (isHtmlDocument) {
    event.respondWith(
      fetch(new Request(request, { cache: "no-store" })).catch(() => caches.match("/static/offline.html"))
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
