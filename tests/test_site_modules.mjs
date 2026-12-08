import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import test from "node:test";

const site = new URL("../site/", import.meta.url);
const read = (name) => readFileSync(new URL(name, site), "utf8");
const importsOf = (name) => [...read(name.split("?")[0]).matchAll(/^import [^;]*? from "\.\/([^"]+)";/gms)].map((match) => match[1]);

test("each module is imported under one version, so pages never load two copies", () => {
  const versions = new Map();
  for (const file of readdirSync(site).filter((name) => name.endsWith(".js"))) {
    for (const spec of importsOf(file)) {
      const [path] = spec.split("?");
      versions.set(path, new Set([...(versions.get(path) ?? []), spec]));
    }
  }
  for (const [path, specs] of versions) assert.equal(specs.size, 1, `${path}: ${[...specs].join(", ")}`);
});

test("every page preloads exactly its entry module's imports", () => {
  for (const page of readdirSync(site).filter((name) => name.endsWith(".html"))) {
    const html = read(page);
    // A static page (methods.html) has no entry module and preloads nothing.
    const entry = html.match(/<script src="\.\/([^"]+)" type="module">/)?.[1];
    const graph = new Set();
    const visit = (spec) => importsOf(spec).forEach((child) => graph.has(child) || (graph.add(child), visit(child)));
    if (entry) visit(entry);
    const preloaded = [...html.matchAll(/<link rel="modulepreload" href="\.\/([^"]+)"/g)].map((match) => match[1]);
    assert.deepEqual(new Set(preloaded), graph, page);
  }
});

test("data preloads match how modules fetch them, so the browser reuses the download", () => {
  for (const page of readdirSync(site).filter((name) => name.endsWith(".html"))) {
    const html = read(page);
    for (const [link] of html.matchAll(/<link rel="preload"[^>]*>/g)) {
      // fetch() requests are CORS with same-origin credentials; a preload without crossorigin never matches.
      assert.match(link, /^<link rel="preload" href="\.\/data\/[\w-]+\.json" as="fetch" crossorigin \/>$/, `${page}: ${link}`);
      read(link.match(/href="\.\/([^"]+)"/)[1]);
    }
    assert.match(html, /navigator\.serviceWorker\?\.register\("\.\/sw\.js"\)/, page);
  }
});

test("average scores shrink each mean toward the 基础 MMR prediction with 10 virtual games", async () => {
  const { averageScores } = await import("../site/stats-core.js?v=32");
  const mmr = { 1: 6000, 2: 4000 };
  const games = [{ accountId: 1, score: 80 }, { accountId: 1, score: 60 }, { accountId: 2, score: 40 }, { accountId: 2, score: 60 },
    { accountId: 3, score: null }];
  const result = averageScores(games, (id) => mmr[id] ?? null);
  // League mean 60, game-weighted 基础 MMR 5000, so the priors are 60 ± 0.0038 × 1000.
  assert.deepEqual([...result.keys()], [1, 2]);
  assert.equal(result.get(1).mean, 70);
  assert.ok(Math.abs(result.get(1).prior - 63.8) < 1e-9);
  assert.ok(Math.abs(result.get(1).adjusted - (140 + 638) / 12) < 1e-9);
  assert.ok(Math.abs(result.get(2).adjusted - (100 + 562) / 12) < 1e-9);
  assert.equal(averageScores([], () => null).size, 0);
});
