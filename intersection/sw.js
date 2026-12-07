/* sw.js -- keeps the intersection app working offline (copied from road/sw.js).
   Only deletes its own old caches (intersection-*), so it never clears the other apps'.
   App files and the GitHub library: try the network first (so GitHub updates show up), fall back to
   the cached copy when offline. Python (Pyodide, from jsDelivr): cached the
   first time it's downloaded, then always served from the cache.
   Bump VERSION when you want to force every file to re-download. */

const VERSION = "intersection-v1";
const APP_FILES = [
  "./", "index.html", "config.js", "app.js", "worker.js", "manifest.json", "icon.png", "apple-touch-icon.png",
  "py/intersection_generator.py", "py/web_api.py", "../road/py/road_generator.py",
  "../bridge/py/bridge_generator.py", "../bridge/py/schem_writer.py", "../bridge/py/mcschematic.py",
];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(VERSION).then((c) => c.addAll(APP_FILES)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k.startsWith("intersection-") && k !== VERSION).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()));
});

function timeout(ms) {
  return new Promise((_, reject) => setTimeout(() => reject(new Error("timeout")), ms));
}

async function networkFirst(request, cacheName = VERSION) {
  const cache = await caches.open(cacheName);
  try {
    const response = await Promise.race([fetch(request), timeout(5000)]);
    if (response.ok) cache.put(request, response.clone());
    return response;
  } catch {
    const cached = await cache.match(request, { ignoreSearch: true });
    if (cached) return cached;
    throw new Error("offline and not cached");
  }
}

async function cacheFirst(request) {
  const cache = await caches.open("pyodide");
  const cached = await cache.match(request);
  if (cached) return cached;
  const response = await fetch(request);
  if (response.ok) cache.put(request, response.clone());
  return response;
}

self.addEventListener("fetch", (event) => {
  const { request } = event;
  if (request.method !== "GET") return;
  const url = new URL(request.url);
  if (url.hostname === "cdn.jsdelivr.net") event.respondWith(cacheFirst(request));
  // Backgrounds/frames list + files: always the latest from GitHub, with the
  // last copy kept for offline use.
  else if (url.hostname === "api.github.com" || url.hostname === "raw.githubusercontent.com") {
    event.respondWith(networkFirst(request, "github"));
  }
  else if (url.origin === self.location.origin) event.respondWith(networkFirst(request));
});
