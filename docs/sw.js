// Service worker Sport Analiza: działanie offline z ostatnimi pobranymi danymi.
// Strona (index.html) – najpierw sieć, a bez internetu wersja z pamięci.
// Herby klubów – z pamięci, odświeżane w tle.
const VERSION = "v2";
const APP = `sa-app-${VERSION}`;
const IMG = `sa-img-${VERSION}`;
const SHELL = ["./", "manifest.webmanifest", "icons/icon-192.png", "icons/icon-512.png",
               "icons/apple-touch-icon.png", "icons/apple-touch-icon-152.png",
               "icons/apple-touch-icon-167.png", "icons/favicon-32.png"];

self.addEventListener("install", e => {
  e.waitUntil(caches.open(APP).then(c => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", e => {
  e.waitUntil(caches.keys()
    .then(keys => Promise.all(keys.filter(k => k !== APP && k !== IMG).map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});

async function networkFirst(req) {
  const cache = await caches.open(APP);
  try {
    const res = await fetch(req, { cache: "no-store" });
    if (res.ok) await cache.put(req.mode === "navigate" ? "./" : req, res.clone());
    return res;
  } catch (err) {
    return (await cache.match(req.mode === "navigate" ? "./" : req, { ignoreSearch: true }))
        || (await cache.match("./"))
        || new Response("Brak internetu i brak zapisanych danych.", {
             status: 503, headers: { "Content-Type": "text/plain; charset=utf-8" } });
  }
}

async function staleWhileRevalidate(req) {
  const cache = await caches.open(IMG);
  const hit = await cache.match(req);
  const fresh = fetch(req).then(res => {
    if (res.ok || res.type === "opaque") cache.put(req, res.clone());
    return res;
  }).catch(() => hit);
  return hit || fresh;
}

self.addEventListener("fetch", e => {
  const req = e.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (req.mode === "navigate" || (url.origin === location.origin && url.pathname.endsWith("/index.html"))) {
    e.respondWith(networkFirst(req));
  } else if (url.origin === location.origin) {
    e.respondWith(caches.match(req).then(hit => hit || networkFirst(req)));
  } else if (req.destination === "image") {
    e.respondWith(staleWhileRevalidate(req));
  }
});
