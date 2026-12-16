// The offline cache holds only the public shell and immutable, same-origin build assets.
const CACHE = "alodbe-shell-v2.0.27-market-news";
const STATIC = ["/manifest.webmanifest", "/icons/icon.svg", "/icons/icon-180.png",
  "/icons/icon-192.png", "/icons/icon-512.png"];
const ASSET = /^\/assets\/[a-zA-Z0-9_-]+\.(js|css)$/;

function publicRequest(path) {
  return new Request(new URL(path, self.location.origin), {
    credentials: "omit",
    cache: "reload",
    redirect: "error",
  });
}

function publicAsset(response) {
  const type = response.headers.get("content-type") || "";
  return response.ok && /^(text\/css|text\/javascript|application\/javascript)\b/i.test(type);
}

self.addEventListener("install", (event) => {
  event.waitUntil((async () => {
    const request = publicRequest("/");
    const index = await fetch(request);
    if (!index.ok || !index.headers.get("content-type")?.startsWith("text/html")) {
      throw new Error("shell_unavailable");
    }
    const html = await index.clone().text();
    const entry = [...new Set([...html.matchAll(/(?:src|href)="([^"]+)"/g)]
      .map(match => match[1]).filter(path => ASSET.test(path)))];
    const assets = await Promise.all(entry.map(async (path) => {
      const req = publicRequest(path);
      const res = await fetch(req);
      if (!publicAsset(res)) throw new Error("shell_asset_unavailable");
      return [req, res];
    }));
    const cache = await caches.open(CACHE);
    await cache.addAll(STATIC.map(publicRequest));
    await Promise.all([cache.put(request, index), ...assets.map(([req, res]) => cache.put(req, res))]);
  })());
});

self.addEventListener("activate", (event) => {
  event.waitUntil((async () => {
    const keys = await caches.keys();
    await Promise.all(keys.filter(key => key.startsWith("alodbe-shell-") && key !== CACHE)
      .map(key => caches.delete(key)));
    await self.clients.claim();
  })());
});

self.addEventListener("fetch", (event) => {
  const { request } = event;
  const url = new URL(request.url);
  if (request.method !== "GET" || request.headers.has("authorization") ||
      url.origin !== self.location.origin || url.pathname === "/api" || url.pathname.startsWith("/api/")) return;
  if (request.mode === "navigate") {
    event.respondWith(fetch(request).catch(async () => (await caches.open(CACHE)).match("/")));
  } else if (!url.search && (STATIC.includes(url.pathname) || ASSET.test(url.pathname))) {
    event.respondWith((async () => {
      const cache = await caches.open(CACHE);
      // The entry is fetched without credentials and is an immutable public file.
      // Module and crossorigin CSS requests can carry an Origin header while
      // the install request does not. Ignore that Vary only on this allowlist.
      const cached = await cache.match(request, { ignoreVary: true });
      if (cached) return cached;
      const response = await fetch(publicRequest(url.pathname));
      // Prefetched entry assets suffice for offline sign-in shell. Dynamic routes
      // are deliberately fetched on demand and never written by fetch handlers.
      return response;
    })());
  }
});
