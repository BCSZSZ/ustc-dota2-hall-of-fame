// Keeps the site's files in Cache Storage and asks the server one question per page load: has version.json
// changed? build_manifest.py writes it at deploy with a short content hash of every file. Each navigation
// (F5 or following a link) checks it again, which costs a 304 when nothing changed; files whose hash changed
// are dropped and fetched again, everything else is served locally. A file is only cached when its content
// matches the manifest, so a stale copy from the HTTP cache or the CDN never sticks.
const CACHE = "hof-3";
const scope = new URL(self.registration.scope);
const MANIFEST = new URL("version.json", scope).href;
let checked = null; // the latest check, resolving to the manifest in force (null when there is none)

self.addEventListener("install", () => self.skipWaiting());

self.addEventListener("activate", (event) => event.waitUntil((async () => {
  for (const name of await caches.keys()) if (name !== CACHE) await caches.delete(name);
  await self.clients.claim();
})()));

// A query (?id=, ?v=) never changes which file is served, and a folder serves its index.html.
function pathOf(url) {
  const path = url.pathname.slice(scope.pathname.length);
  return path === "" || path.endsWith("/") ? `${path}index.html` : path;
}

async function check() {
  const cache = await caches.open(CACHE);
  const stored = await cache.match(MANIFEST);
  const old = stored ? await stored.json() : null;
  let fresh;
  try {
    const response = await fetch(MANIFEST, { cache: "no-cache" });
    if (!response.ok) return old;
    fresh = await response.json();
  } catch {
    return old; // offline: keep serving what is cached
  }
  if (JSON.stringify(old) === JSON.stringify(fresh)) return fresh;
  for (const request of await cache.keys()) {
    const path = pathOf(new URL(request.url));
    if (request.url !== MANIFEST && (!old || old[path] !== fresh[path])) await cache.delete(request);
  }
  await cache.put(MANIFEST, new Response(JSON.stringify(fresh)));
  return fresh;
}

async function hashOf(response) {
  const digest = await crypto.subtle.digest("SHA-256", await response.arrayBuffer());
  return [...new Uint8Array(digest).slice(0, 4)].map((byte) => byte.toString(16).padStart(2, "0")).join("");
}

async function serve(event, path) {
  const manifest = await checked;
  const cache = await caches.open(CACHE);
  const key = new URL(path, scope).href;
  const cached = await cache.match(key);
  if (cached) return cached;
  // "no-cache" skips the browser's HTTP cache, where GitHub Pages lets an old copy live for 10 minutes.
  const response = await fetch(event.request, { cache: "no-cache" });
  if (response.ok && manifest?.[path]) {
    event.waitUntil((async () => {
      const copy = response.clone();
      if (await hashOf(copy.clone()) === manifest[path]) await cache.put(key, copy);
    })());
  }
  return response;
}

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (event.request.method !== "GET" || !url.href.startsWith(scope.href) || url.href === MANIFEST) return;
  if (event.request.mode === "navigate" || !checked) checked = check().catch(() => null);
  event.respondWith(serve(event, pathOf(url)));
});
