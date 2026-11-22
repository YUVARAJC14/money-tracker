// Service worker: lets the phone install the app, keeps the look cached, and shows a
// friendly "waking up" screen while a sleeping free server starts. It never stores
// your private pages or data; only the design files and one small waiting page.
const CACHE = "mt-shell-v2";
const SHELL = ["/static/offline.html", "/static/css/app.css", "/static/js/app.js", "/static/icon-192.png"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (e) => {
  const req = e.request;
  if (req.method !== "GET") return;                     // never touch form submissions
  const url = new URL(req.url);
  if (url.origin !== location.origin) return;

  if (req.mode === "navigate") {
    // If the server answers within 4 seconds, show the real page.
    // If it is still waking up (or you are offline), show the waiting screen instead.
    const slow = new Promise((resolve) => setTimeout(() => resolve(null), 4000));
    e.respondWith(
      Promise.race([fetch(req), slow])
        .then((res) => res || caches.match("/static/offline.html"))
        .catch(() => caches.match("/static/offline.html"))
    );
    return;
  }

  if (url.pathname.startsWith("/static/")) {
    // design files: newest from the network, cached copy when offline
    e.respondWith(
      fetch(req)
        .then((res) => {
          const copy = res.clone();
          caches.open(CACHE).then((c) => c.put(req, copy));
          return res;
        })
        .catch(() => caches.match(req))
    );
  }
});
