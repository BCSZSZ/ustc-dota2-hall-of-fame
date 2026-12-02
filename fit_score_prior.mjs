// Analysis behind the home page's average score (stats-core.js averageScores, methods.html#rating-average).
//
// Reads every counted league match from site/data the same way the site does (stats-core.js loadData), and
// each player's 基础 MMR from the shared MMR service (read only), then prints:
//   * how much one game's score varies within a player versus between players, and the prior strength k
//     that implies, with a bootstrap over players;
//   * what trimming the highest and lowest game does to players with few games;
//   * the weighted regression of players' mean score on 基础 MMR (the slope β), with a bootstrap interval,
//     and the same against MMR with the in-house Elo adjustment;
//   * the mean score per STRATZ match bracket;
//   * split-half prediction: each player's games split at random, the estimate from one half against the
//     other half's mean, for the raw mean and for shrinking to the league mean or to the MMR prediction;
//   * every player's average under the site's constants.
// Random draws use a fixed seed, so a rerun on the same data prints the same numbers.
//
//     node fit_score_prior.mjs

import { readFileSync } from "node:fs";

const site = new URL("./site/", import.meta.url);
const SEED = 7;
const BOOTSTRAPS = 4000;
const SPLITS = 3000;
const K_VALUES = { league: [2, 5, 10, 20, 30], mmr: [5, 10, 20, 30] };

// Site modules fetch ./data/*.json; serve those from disk and pass the shared MMR request through.
const webFetch = globalThis.fetch;
globalThis.fetch = async (path, options) => {
  if (String(path).startsWith("http")) return webFetch(path, { signal: options?.signal });
  const file = new URL(String(path).split("?")[0], site);
  try {
    const text = readFileSync(file, "utf8");
    return { ok: true, status: 200, json: async () => JSON.parse(text) };
  } catch {
    return { ok: false, status: 404 };
  }
};
globalThis.localStorage = { getItem: () => null, setItem() {} };

const core = await import(new URL("stats-core.js?v=31", site));
const { loadSharedMmr } = await import(new URL("shared-mmr.js?v=4", site));
const { rateLeague } = await import(new URL("matchmaker-model.js?v=12", site));

await core.loadData();
const shared = await loadSharedMmr();
const league = JSON.parse(readFileSync(new URL("data/league.json", site), "utf8"));
const ladder = new Map(rateLeague(league, shared.ratings, null).map((player) => [player.accountId, player]));
const baseMmr = (accountId) => ladder.get(accountId)?.baseRating ?? null;

// The home page counts league.json's matches without incomplete rosters.
const incomplete = new Set(league.metadata?.incomplete_roster_match_ids);
const counted = new Set(league.matches.filter((match) => !incomplete.has(match.match_id)).map((match) => match.match_id));
const matches = core.state.matches.filter((match) => counted.has(match.match_id));
const appearances = matches.flatMap((match) => match.players.map((player) => ({ accountId: Number(player.account_id), score: player.score })));
const scored = appearances.filter((entry) => Number.isFinite(entry.score));

let seed = SEED;
const random = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
const pick = (list) => list[Math.floor(random() * list.length)];
const shuffle = (list) => {
  const copy = [...list];
  for (let i = copy.length - 1; i > 0; i -= 1) {
    const j = Math.floor(random() * (i + 1));
    [copy[i], copy[j]] = [copy[j], copy[i]];
  }
  return copy;
};
const mean = (values) => values.reduce((sum, value) => sum + value, 0) / values.length;
const variance = (values) => {
  const center = mean(values);
  return values.reduce((sum, value) => sum + (value - center) ** 2, 0) / (values.length - 1);
};
const quantile = (sorted, q) => sorted[Math.floor(q * sorted.length)];
const fixed = (value, digits = 1) => (Number.isFinite(value) ? value.toFixed(digits) : "∞");

// Pooled within-player variance, and the between-player variance of true means by the method of moments.
function decompose(groups) {
  let squares = 0;
  let freedom = 0;
  for (const scores of groups) {
    if (scores.length < 2) continue;
    const center = mean(scores);
    squares += scores.reduce((sum, score) => sum + (score - center) ** 2, 0);
    freedom += scores.length - 1;
  }
  const within = squares / freedom;
  const between = variance(groups.map(mean)) - within * mean(groups.map((scores) => 1 / scores.length));
  return { within, between };
}

// Slope of players' mean score on an MMR, weighted by games.
function slope(players, key, meanOf = (player) => player.mean, weightOf = (player) => player.games) {
  const weights = players.map(weightOf);
  const total = weights.reduce((sum, weight) => sum + weight, 0);
  const x = players.reduce((sum, player, i) => sum + weights[i] * player[key], 0) / total;
  const y = players.reduce((sum, player, i) => sum + weights[i] * meanOf(player), 0) / total;
  return players.reduce((sum, player, i) => sum + weights[i] * (player[key] - x) * (meanOf(player) - y), 0)
    / players.reduce((sum, player, i) => sum + weights[i] * (player[key] - x) ** 2, 0);
}

function correlation(players, key) {
  const x = mean(players.map((player) => player[key]));
  const y = mean(players.map((player) => player.mean));
  let xy = 0;
  let xx = 0;
  let yy = 0;
  for (const player of players) {
    xy += (player[key] - x) * (player.mean - y);
    xx += (player[key] - x) ** 2;
    yy += (player.mean - y) ** 2;
  }
  return xy / Math.sqrt(xx * yy);
}

const byPlayer = new Map();
for (const { accountId, score } of scored) byPlayer.set(accountId, [...(byPlayer.get(accountId) ?? []), score]);
const players = [...byPlayer].map(([accountId, scores]) => ({
  accountId, scores, games: scores.length, mean: mean(scores), base: baseMmr(accountId), mmr: ladder.get(accountId)?.rating,
}));
const leagueMean = mean(scored.map((entry) => entry.score));
const leagueMmr = mean(scored.map((entry) => baseMmr(entry.accountId)));
const games = players.map((player) => player.games).sort((a, b) => a - b);

console.log(`Data: ${matches.length} matches (${matches.filter((match) => match.impSource === "est").length} with estimated IMP), `
  + `${scored.length} scored games, ${players.length} players, ${games[0]}-${games.at(-1)} games each (median ${games[games.length >> 1]}, `
  + `${games.filter((count) => count < 5).length} under 5)`);
console.log(`League mean score ${fixed(leagueMean, 2)}, SD ${fixed(Math.sqrt(variance(scored.map((entry) => entry.score))))}; `
  + `game-weighted 基础 MMR ${Math.round(leagueMmr)}`);

console.log("\n1. Within and between players");
const groups = players.map((player) => player.scores);
const { within, between } = decompose(groups);
console.log(`Within-player SD ${fixed(Math.sqrt(within))}, between-player SD ${fixed(Math.sqrt(Math.max(0, between)))}, `
  + `k = within / between ${fixed(within / between)}`);
const ks = Array.from({ length: BOOTSTRAPS }, () => {
  const sample = decompose(groups.map(() => pick(groups)));
  return sample.between > 0 ? sample.within / sample.between : Infinity;
}).sort((a, b) => a - b);
console.log(`Bootstrap k over players: 10% ${fixed(quantile(ks, 0.1))}, median ${fixed(quantile(ks, 0.5))}, `
  + `between-player variance <= 0 in ${fixed(100 * ks.filter((k) => k === Infinity).length / ks.length, 0)}%`);

console.log("\n2. Dropping the highest and lowest game");
for (const player of players.filter((entry) => entry.games <= 3)) {
  const sorted = [...player.scores].sort((a, b) => a - b);
  console.log(`${player.games} games: mean ${fixed(player.mean)}, trimmed ${player.games >= 3 ? fixed(mean(sorted.slice(1, -1))) : "—"}`);
}

console.log("\n3. Mean score against 基础 MMR");
const beta = slope(players, "base");
const slopes = Array.from({ length: BOOTSTRAPS }, () => 1000 * slope(players.map(() => pick(players)), "base")).sort((a, b) => a - b);
const bases = players.map((player) => player.base);
console.log(`基础 MMR ${Math.round(Math.min(...bases))}-${Math.round(Math.max(...bases))}: correlation ${fixed(correlation(players, "base"), 2)}, `
  + `slope ${fixed(1000 * beta, 2)} per 1000 (bootstrap 90% ${fixed(quantile(slopes, 0.05), 2)}-${fixed(quantile(slopes, 0.95), 2)})`);
console.log(`MMR with the Elo adjustment: correlation ${fixed(correlation(players, "mmr"), 2)}, slope ${fixed(1000 * slope(players, "mmr"), 2)} per 1000`);
const residual = mean(players.map((player) => (player.mean - (leagueMean + 0.0038 * (player.base - leagueMmr))) ** 2 - within / player.games));
console.log(`Between-player variance left after the site's β = 0.0038: ${fixed(residual)}`);

console.log("\n4. Mean score per STRATZ bracket");
const brackets = new Map();
for (const match of matches) {
  const row = brackets.get(match.rank ?? "none") ?? { matches: 0, scores: [] };
  row.matches += 1;
  row.scores.push(...match.players.map((player) => player.score).filter(Number.isFinite));
  brackets.set(match.rank ?? "none", row);
}
for (const [rank, row] of [...brackets].sort(([a], [b]) => String(a).localeCompare(String(b)))) {
  console.log(`${rank}: ${row.matches} matches, mean ${row.scores.length ? fixed(mean(row.scores)) : "—"}`);
}

console.log("\n5. Split-half prediction (players with 2+ games; weights and slope refit on the first half)");
const methods = [["raw mean", () => (half) => half.mean]];
for (const k of K_VALUES.league) methods.push([`league mean k=${k}`, (fit) => (half) => (half.mean * half.games + fit.mean * k) / (half.games + k)]);
for (const k of K_VALUES.mmr) methods.push([`MMR prior k=${k}`, (fit) => (half) => (half.mean * half.games + fit.prior(half) * k) / (half.games + k)]);
methods.push(["MMR prior only", (fit) => (half) => fit.prior(half)]);
const errors = methods.map(() => 0);
let weight = 0;
const splittable = players.filter((player) => player.games >= 2);
for (let round = 0; round < SPLITS; round += 1) {
  const halves = splittable.map((player) => {
    const order = shuffle(player.scores);
    const size = Math.floor(order.length / 2);
    const first = order.slice(0, size);
    return { base: player.base, games: first.length, mean: mean(first), target: mean(order.slice(size)), weight: order.length - size };
  });
  const fitMean = mean(halves.flatMap((half) => Array(half.games).fill(half.mean)));
  const fitMmr = halves.reduce((sum, half) => sum + half.games * half.base, 0) / halves.reduce((sum, half) => sum + half.games, 0);
  const fitBeta = slope(halves, "base");
  const fit = { mean: fitMean, prior: (half) => fitMean + fitBeta * (half.base - fitMmr) };
  const estimators = methods.map(([, make]) => make(fit));
  for (const half of halves) {
    estimators.forEach((estimate, i) => { errors[i] += half.weight * (estimate(half) - half.target) ** 2; });
    weight += half.weight;
  }
}
methods.forEach(([name], i) => {
  const change = 100 * (errors[i] / errors[0] - 1);
  console.log(`${name.padEnd(18)} RMSE ${fixed(Math.sqrt(errors[i] / weight), 2)}  squared error ${i ? `${fixed(change)}%` : "—"}`);
});

console.log("\n6. Every player's average under the site's constants");
const averages = core.averageScores(appearances, baseMmr);
[...averages].map(([accountId, row]) => ({ accountId, ...row }))
  .sort((a, b) => b.adjusted - a.adjusted)
  .forEach((row, i) => console.log(`${String(i + 1).padStart(2)} ${String(core.state.names[row.accountId] ?? row.accountId).padEnd(18)} `
    + `${String(row.games).padStart(2)} games, mean ${fixed(row.mean)}, 基础 MMR ${Math.round(baseMmr(row.accountId))}, `
    + `prior ${fixed(row.prior)}, adjusted ${fixed(row.adjusted)}`));
