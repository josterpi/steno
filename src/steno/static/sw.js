"use strict";

// Lets the installed app open without a connection. Only the page itself is
// stored, never journal text: /api requests are not touched. The network is
// always tried first, so a new version shows up on the next open.

const CACHE = "steno-shell";
const SHELL = ["/", "/static/app.css", "/static/share.js", "/static/links.js", "/static/app.js",
               "/manifest.webmanifest", "/static/icon-192.png"];
const TIMEOUT = 4000; // ms before a slow connection falls back to the stored page

self.addEventListener("install", (event) => {
  self.skipWaiting();
  event.waitUntil(caches.open(CACHE).then((cache) => cache.addAll(SHELL)));
});

self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (event.request.method !== "GET" || url.origin !== location.origin || !SHELL.includes(url.pathname)) return;
  const fresh = fetch(event.request).then(async (response) => {
    if (response.ok) await (await caches.open(CACHE)).put(url.pathname, response.clone());
    return response;
  });
  event.waitUntil(fresh.catch(() => {}));
  event.respondWith(answer(url.pathname, fresh));
});

async function answer(path, fresh) {
  const slow = new Promise((resolve) => setTimeout(resolve, TIMEOUT, null));
  const response = await Promise.race([fresh.catch(() => null), slow]);
  // A refusal (403) is passed on. No answer, or a proxy error, is not.
  if (response && response.status < 500) return response;
  return (await caches.match(path)) || fresh;
}
