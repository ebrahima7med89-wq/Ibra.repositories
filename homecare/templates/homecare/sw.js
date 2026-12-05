// Network first; if there is no signal, show the last copy of a page this phone opened.
const CACHE = "care-v1";
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));
self.addEventListener("fetch", (e) => {
  const r = e.request;
  if (r.method !== "GET") return;
  e.respondWith(fetch(r).then((res) => {
    if (res.ok && !res.redirected) { const copy = res.clone(); caches.open(CACHE).then((c) => c.put(r, copy)); }
    return res;
  }).catch(() => caches.match(r).then((hit) => hit || new Response(
    "No signal, and this page wasn't opened on this phone before.", {status: 503, headers: {"Content-Type": "text/plain"}}))));
});
