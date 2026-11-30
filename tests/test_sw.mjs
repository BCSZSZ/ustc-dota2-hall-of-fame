import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

const SCOPE = "https://example.test/hof/";
const hash = (text) => createHash("sha256").update(text).digest("hex").slice(0, 8);

// Runs site/sw.js against an in-memory server (files by path, plus the version.json build_manifest.py writes)
// and an in-memory Cache Storage. visit() plays a page load: its navigation, then the page's own requests.
function setup(files) {
  const server = { files: { ...files }, manifest: null, requests: [], offline: false };
  server.deploy = (changes, { staleFiles = false } = {}) => {
    const next = { ...server.files, ...changes };
    server.manifest = Object.fromEntries(Object.entries(next).map(([path, text]) => [path, hash(text)]));
    if (!staleFiles) server.files = next;
  };
  server.deploy({});
  const fetch = async (input) => {
    const path = new URL(typeof input === "string" ? input : input.url).pathname.slice("/hof/".length) || "index.html";
    server.requests.push(path);
    if (server.offline) throw new TypeError("Failed to fetch");
    if (path === "version.json") return new Response(JSON.stringify(server.manifest));
    return path in server.files ? new Response(server.files[path]) : new Response("", { status: 404 });
  };
  const stores = new Map();
  const keyOf = (key) => (typeof key === "string" ? key : key.url);
  const caches = {
    async open(name) {
      if (!stores.has(name)) stores.set(name, new Map());
      const store = stores.get(name);
      return {
        match: async (key) => store.get(keyOf(key))?.clone(),
        put: async (key, response) => void store.set(keyOf(key), response),
        delete: async (key) => store.delete(keyOf(key)),
        keys: async () => [...store.keys()].map((url) => ({ url })),
      };
    },
    keys: async () => [...stores.keys()],
    delete: async (name) => stores.delete(name),
  };
  const listeners = {};
  const self = {
    registration: { scope: SCOPE },
    addEventListener: (type, listener) => { listeners[type] = listener; },
    skipWaiting() {},
    clients: { claim: async () => {} },
  };
  vm.runInNewContext(readFileSync(new URL("../site/sw.js", import.meta.url), "utf8"),
    { self, caches, fetch, crypto, URL, Response });

  async function request(path, mode) {
    const pending = [];
    let reply;
    listeners.fetch({
      request: { url: SCOPE + path, method: "GET", mode },
      respondWith: (promise) => { reply = promise; },
      waitUntil: (promise) => pending.push(promise),
    });
    const response = await reply;
    await Promise.all(pending);
    return response.ok ? response.text() : response.status;
  }
  async function visit(page, ...paths) {
    server.requests = [];
    const texts = [await request(page, "navigate")];
    for (const path of paths) texts.push(await request(path, "cors"));
    return { texts, requests: server.requests };
  }
  return { server, visit };
}

const FILES = {
  "index.html": "<h1>榜</h1>", "stats.html": "<h1>数据</h1>",
  "app.js": "app", "data/league.json": '{"n":1}', "data/matches.json": '{"m":1}',
};

test("a repeat page load asks only for version.json when nothing changed", async () => {
  const { visit } = setup(FILES);
  assert.deepEqual((await visit("", "app.js", "data/league.json")).requests,
    ["version.json", "index.html", "app.js", "data/league.json"]);
  const again = await visit("?ref=f5", "app.js", "data/league.json");
  assert.deepEqual(again.requests, ["version.json"]);
  assert.deepEqual(again.texts, ["<h1>榜</h1>", "app", '{"n":1}']);
});

test("after a deploy, F5 and every other page fetch only the files that changed", async () => {
  const { server, visit } = setup(FILES);
  await visit("index.html", "data/league.json");
  await visit("stats.html?tab=heroes", "data/league.json", "data/matches.json");
  server.deploy({ "data/league.json": '{"n":2}' });

  const reload = await visit("index.html", "data/league.json");
  assert.deepEqual(reload.requests, ["version.json", "data/league.json"]);
  assert.equal(reload.texts[1], '{"n":2}');
  // The stats page, cached before the deploy, gets the new league data on its next load too.
  const stats = await visit("stats.html", "data/league.json", "data/matches.json");
  assert.deepEqual(stats.requests, ["version.json"]);
  assert.deepEqual(stats.texts, ["<h1>数据</h1>", '{"n":2}', '{"m":1}']);
});

test("a copy that does not match the manifest is served but not kept", async () => {
  const { server, visit } = setup(FILES);
  await visit("index.html", "data/league.json");
  server.deploy({ "data/league.json": '{"n":2}' }, { staleFiles: true }); // the CDN still has the old file
  assert.deepEqual((await visit("index.html", "data/league.json")).requests, ["version.json", "data/league.json"]);
  server.deploy({ "data/league.json": '{"n":2}' });
  const caught = await visit("index.html", "data/league.json");
  assert.deepEqual(caught.requests, ["version.json", "data/league.json"]);
  assert.equal(caught.texts[1], '{"n":2}');
});

test("offline, cached files are still served", async () => {
  const { server, visit } = setup(FILES);
  await visit("index.html", "data/league.json");
  server.offline = true;
  assert.deepEqual((await visit("index.html", "data/league.json")).texts, ["<h1>榜</h1>", '{"n":1}']);
});
