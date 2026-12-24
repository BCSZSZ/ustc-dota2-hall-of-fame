import assert from "node:assert/strict";
import test from "node:test";

import { awardTitles, buildReport, GUEST_TITLES, seasonOf, sessionOf, YEAR_TITLES } from "../site/report-model.js";

const JST = (text) => Date.parse(`${text}+09:00`) / 1000;
let nextId = 1;
// Accounts 1-5 on Radiant, 6-10 on Dire unless given; `stats` overrides players by account.
function match(start, radiantWin, stats = {}, accounts = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]) {
  return {
    match_id: nextId++, start_time: JST(start), duration: 2400, radiant_win: radiantWin,
    players: accounts.map((account, index) => ({
      account_id: account, slot: index < 5 ? index : 123 + index, hero: account, pos: (index % 5) + 1, k: 5, d: 5, a: 5,
      score: 50, titles: [], ...stats[account],
    })),
  };
}
const ITEMS = { hurricane_pike: { parts: ["dragon_lance", "force_staff"] } };
const build = (matches, deaths = [], hidden = []) =>
  buildReport({ matches, deaths, items: ITEMS, year: 2026, listed: (id) => Boolean(id) && !hidden.includes(id) });

test("only the year's matches count, by Tokyo date", () => {
  const report = build([match("2025-12-31T23:59:00", true), match("2026-01-01T00:01:00", true), match("2027-01-01T00:00:00", true)]);
  assert.equal(report.matches.length, 1);
  assert.equal(report.players.get(1).games, 1);
});

test("a session runs until 06:00, so games after midnight belong to the evening before", () => {
  assert.equal(sessionOf(JST("2026-11-21T01:18:00")), "2026-11-20");
  assert.equal(sessionOf(JST("2026-11-21T06:00:00")), "2026-11-21");
  assert.equal(build([match("2026-11-20T22:00:00", true), match("2026-11-21T00:30:00", true)]).sessions.size, 1);
});

test("first, best and worst game, whatever order the matches come in", () => {
  const early = match("2026-10-25T21:00:00", false, { 1: { score: 40 } });
  const late = match("2026-11-20T21:00:00", false, { 1: { score: 89 }, 2: { score: 95 } });
  const row = build([late, early]).players.get(1);
  assert.equal(row.first.match, early);
  assert.equal(row.best.match, late);
  assert.equal(row.bestPlace, 2);
  assert.equal(row.worst.match, early);
});

test("a game without a score is never the best or worst one", () => {
  const row = build([match("2026-11-20T21:00:00", true, { 1: { score: null } })]).players.get(1);
  assert.equal(row.best, null);
  assert.equal(row.worst, null);
});

test("meatless games: 0 or 1 kill with at least 5 deaths; no kill beats one, then more deaths", () => {
  const row = build([
    match("2026-11-20T20:00:00", true, { 1: { k: 0, d: 5 } }),
    match("2026-11-20T21:00:00", true, { 1: { k: 1, d: 9 } }),
    match("2026-11-20T22:00:00", true, { 1: { k: 0, d: 4 } }),
    match("2026-11-20T23:00:00", true, { 1: { k: 2, d: 15 } }),
  ]).players.get(1);
  assert.deepEqual([row.meatless, row.noKill, row.mostDevout.player.d], [2, 1, 5]);
});

test("teammates need 3 games together, and the only one is not also the worst", () => {
  const together = [1, 2, 3].map((day) => match(`2026-11-0${day}T21:00:00`, true, {}, [1, 2, 10 + day, 20 + day, 30 + day, 6, 7, 8, 9, 10]));
  const { best, worst } = build(together).players.get(1).mates;
  assert.deepEqual(best, { accountId: 2, games: 3, wins: 3 });
  assert.equal(worst, null);
  assert.equal(build(together.slice(0, 2)).players.get(1).mates.best, null);
});

test("kills count between opponents only, and hidden players are left out", () => {
  const game = match("2026-11-20T21:00:00", true);
  const death = (slot, killer, allies = 1) => ({ match_id: game.match_id, slot, killer, allies });
  const deaths = [death(0, 128), death(0, 128), death(0, 129), death(0, 129), death(0, 129), death(0, 1), death(0, "npc_dota_creep"), death(128, 0)];
  assert.deepEqual(build([game], deaths).players.get(1).nemesis, { accountId: 7, count: 3 });
  assert.deepEqual(build([game], deaths, [7]).players.get(1).nemesis, { accountId: 6, count: 2 });
  assert.deepEqual(build([game], deaths).players.get(1).victim, { accountId: 6, count: 1 });
  assert.equal(build([game], deaths, [7]).players.has(7), false);
});

test("everyone with 5 games gets a different title; guests get theirs without a place", () => {
  const games = [1, 2, 3, 4, 5].map((day) => match(`2026-11-0${day}T21:00:00`, day % 2 === 0,
    Object.fromEntries([1, 2, 3, 4, 5, 6, 7, 8, 9, 10].map((id) => [id, { k: id, d: 11 - id, a: id * day % 7, score: 30 + id * 3 + day, gpm: 300 + id * 10 }]))));
  games.push(match("2026-11-06T21:00:00", true, {}, [1, 2, 3, 4, 11, 6, 7, 8, 9, 12]), match("2026-11-07T21:00:00", true, {}, [1, 2, 3, 4, 11, 6, 7, 8, 9, 10]));
  const { players } = build(games);
  const full = [...players.values()].filter((row) => !row.short).map((row) => row.title);
  assert.equal(full.length, 10);
  assert.equal(new Set(full.map((title) => title.name)).size, 10);
  assert.ok(full.every((title) => title.place >= 1 && title.of === 10));
  assert.equal(players.get(11).title.name, GUEST_TITLES.few.name);
  assert.equal(players.get(12).title.name, GUEST_TITLES.once.name);
});

test("attendance: games played out of games held, per session", () => {
  const others = [11, 12, 13, 14, 15, 16, 17, 18, 19, 20];
  const { players, sessions } = build([
    match("2026-11-20T21:00:00", true), match("2026-11-21T00:30:00", false), match("2026-11-21T01:30:00", true, {}, others), match("2026-11-22T21:00:00", true, {}, others),
  ]);
  assert.deepEqual([...sessions], [["2026-11-20", 3], ["2026-11-22", 1]]);
  assert.deepEqual(players.get(1).nights.map(({ date, held, games }) => [date, held, games.map((game) => game.won)]), [["2026-11-20", 3, [true, false]]]);
  assert.equal(players.get(1).hours.toFixed(2), "1.33");
});

test("the longest runs of wins and losses, the earliest when equal", () => {
  const row = build([true, true, false, false, true, true, false].map((win, index) => match(`2026-11-0${index + 1}T21:00:00`, win))).players.get(1);
  assert.deepEqual(row.winRun.map((game) => sessionOf(game.match.start_time)), ["2026-11-01", "2026-11-02"]);
  assert.equal(row.lossRun.length, 2);
  assert.equal(build([match("2026-11-01T21:00:00", false)]).players.get(1).winRun.length, 0);
});

test("heroes by games then wins, and games per position", () => {
  const row = build([[8, 1, false], [9, 1, true], [8, 5, true], [7, 5, true], [7, 5, true]].map(([hero, pos, win], index) =>
    match(`2026-11-0${index + 1}T21:00:00`, win, { 1: { hero, pos } }))).players.get(1);
  assert.deepEqual(row.pool.map(({ hero, games, wins }) => [hero, games, wins]), [[7, 2, 2], [8, 2, 1], [9, 1, 1]]);
  assert.deepEqual(row.posts, [2, 0, 0, 0, 3]);
  assert.equal(row.support, true);
});

test("a loss is excused by leading the team, ties included, in at least two things; wins need no excuse", () => {
  const strong = { k: 9, a: 9, score: 80 };
  const row = build([
    match("2026-11-01T21:00:00", true, { 1: strong }),
    match("2026-11-02T21:00:00", false, { 1: strong }),
    match("2026-11-03T21:00:00", false, { 1: { k: 1, a: 1, d: 9, score: 70 }, 2: { score: 90 } }),
    match("2026-11-04T21:00:00", false, { 1: { k: 1, a: 9, d: 9, score: 10 } }),
  ]).players.get(1);
  assert.deepEqual(row.excused.map((game) => game.alibis), [["评分", "击杀", "助攻", "死得最少"]]);
  assert.equal(row.bestLoss.player.score, 80);
});

test("one game gets one verdict: the worst is never excused, and a D grade can't be, whatever the totals", () => {
  const core = { k: 13, d: 1, nw: 20000, hd: 30000 };
  const row = build([
    match("2026-11-01T21:00:00", true, { 1: { score: 90 } }),
    match("2026-11-02T21:00:00", false, { 1: { ...core, score: 39.6 } }), // shown as 40, a C
    match("2026-11-03T21:00:00", false, { 1: { ...core, score: 39.4 } }),
    match("2026-11-04T21:00:00", false, { 1: { ...core, score: 16 } }),
  ]).players.get(1);
  assert.deepEqual(row.excused.map((game) => game.player.score), [39.6]);
  assert.equal(row.worst.player.score, 16);
  // Even a good worst game is only confessed to.
  const good = build([match("2026-11-01T21:00:00", true, { 1: { score: 90 } }), match("2026-11-02T21:00:00", false, { 1: { ...core, score: 60 } })]).players.get(1);
  assert.deepEqual([good.worst.player.score, good.excused, good.bestLoss], [60, [], null]);
});

test("the best game is not let off as a loss, and the only game is not also the worst", () => {
  const weak = { k: 0, d: 9, a: 0 };
  const only = build([match("2026-11-01T21:00:00", false, { 1: { ...weak, score: 30 } })]).players.get(1);
  assert.deepEqual([only.best.player.score, only.worst, only.excused, only.bestLoss], [30, null, [], null]);
  const three = build([95, 45, 20].map((score, day) => match(`2026-11-0${day + 1}T21:00:00`, score === 95, { 1: { ...weak, score } }))).players.get(1);
  assert.deepEqual([three.best.player.score, three.bestLoss.player.score, three.worst.player.score], [95, 45, 20]);
});

test("the league's year: busiest and latest night, longest game, comeback and records of listed players", () => {
  const short = { ...match("2026-11-01T21:00:00", true, { 1: { k: 9 }, 2: { k: 30, d: 12 } }), duration: 1200, comeback: null };
  const late = { ...match("2026-11-02T00:50:00", true), comeback: 13 };
  const long = { ...match("2026-11-08T14:00:00", false), duration: 3600, comeback: 18 };
  const listed = (id) => id !== 2;
  const season = seasonOf(build([long, short, late], [], [2]), listed);
  assert.deepEqual(season.nights.map((night) => [night.date, night.games]), [["2026-11-01", 2], ["2026-11-08", 1]]);
  assert.equal(season.busiest.date, "2026-11-01");
  assert.equal(season.busiest.to, late.start_time + late.duration);
  assert.equal(season.latest, late);
  assert.deepEqual([season.longest.match, season.shortest.match, season.comeback.match], [long, short, late]);
  // Player 2 is hidden: counted in the totals, never named in a record.
  assert.equal(season.records.k.player.account_id, 1);
  assert.equal(season.kills, 9 + 30 + 28 * 5);
  assert.equal(Math.round(season.hours * 60), 20 + 40 + 60);
});

test("the league's heroes, pairs and hardest feud", () => {
  const bans = [[0, 0, 0, 50], [1, 0, 1, 50], [2, 1, 0, 1]];
  const matches = [1, 2, 3].map((day) => ({ ...match(`2026-11-0${day}T21:00:00`, true), picks_bans: bans }));
  const kill = (id, killer, slot) => ({ match_id: id, slot, killer, allies: 1 });
  const deaths = [...matches.map((game) => kill(game.match_id, 0, 128)), kill(matches[0].match_id, 128, 0), kill(matches[0].match_id, 1, 129)];
  const season = seasonOf(build(matches, deaths), Boolean);
  assert.deepEqual(season.wanted, [{ hero: 50, games: 0, wins: 0, bans: 6 }]);
  assert.deepEqual([season.heroesSeen, season.popular[0].games, season.popular[0].wins], [10, 3, 3]);
  assert.deepEqual([season.pairs.best.wins, season.pairs.best.games, season.pairs.worst.wins, season.pairs.worst.games], [3, 3, 0, 3]);
  assert.deepEqual(season.feud, { killer: 1, victim: 6, count: 3, back: 1 });
});

test("a year without matches has no boards to fill", () => {
  const season = seasonOf(build([]), Boolean);
  assert.deepEqual([season.busiest, season.latest, season.longest, season.records.k, season.pairs.best, season.feud], [null, null, null, null, null, null]);
});

test("the expense claim prices smokes, dusts and gems, and ranks the year's total", () => {
  const report = build([
    match("2026-11-01T21:00:00", true, { 1: { smoke: 3, dust: 2, gem: 1 }, 2: { smoke: 40 }, 3: { smoke: 0 } }),
    match("2026-11-02T21:00:00", true, { 1: { smoke: 1 } }),
  ]);
  const row = report.players.get(1);
  assert.deepEqual(row.bills, { smoke: 200, dust: 160, gem: 900 });
  assert.deepEqual([row.spent, row.spentPlace, row.gems], [1260, 2, 1]);
  assert.equal(report.players.get(3).spent, 0);
});

test("the confession lists what went wrong in the worst game, and only that", () => {
  const bad = { score: 10, d: 9, lane: "L", lane_diff: -800, tf: 0.3, dead: 400, gold_lost: 1500, k: 0 };
  const row = build([match("2026-11-01T21:00:00", false, { 1: bad, 6: { score: 5 } }), match("2026-11-02T21:00:00", true)]).players.get(1);
  assert.equal(row.worstPlace, 2);
  assert.deepEqual(row.faults, { lane: 800, mostDeaths: 9, deaths: null, fights: 0.3, dead: 400, goldLost: 1500, noKill: 0 });
  const fine = build([match("2026-11-01T21:00:00", false, { 1: { d: 8, k: 2 }, 2: { d: 8 } }), match("2026-11-02T21:00:00", true, { 1: { k: 1, score: 60 } })]).players.get(1);
  assert.deepEqual(fine.faults, { lane: null, mostDeaths: null, deaths: 8, fights: null, dead: null, goldLost: null, noKill: null });
  assert.equal(fine.mostKills.player.k, 2);
});

test("smithy: boots, shards and parts of a finished item are left out", () => {
  const row = build([
    match("2026-11-01T21:00:00", true, { 1: { built: { phase_boots: 500, dragon_lance: 700, hurricane_pike: 1500, black_king_bar: 1800, blink: 0 } } }),
    match("2026-11-02T21:00:00", true, { 1: { built: { dragon_lance: 800, black_king_bar: 1200 } } }),
  ]).players.get(1);
  assert.deepEqual(row.forged, [
    { key: "black_king_bar", count: 2, mean: 1500, fastest: 1200 },
    { key: "hurricane_pike", count: 1, mean: 1500, fastest: 1500 },
    { key: "dragon_lance", count: 1, mean: 800, fastest: 800 },
  ]);
});

test("the title assignment prefers a better worst place, then more first places", () => {
  // Player 1 leads in kills and assists, player 2 is second in both: 2 must get one of them, and 1 stays first.
  const row = (accountId, numbers) => ({
    accountId, games: 5, wins: 0, losses: 5, carried: 0, heroes: 5, positions: 1, lanes: { rated: 0, win: 0, loss: 0 }, alone: 0, placed: 0, meatless: 0,
    score: null, k: null, d: null, a: null, hh: null, stuns: null, taken: null, td: null, gpm: null, dead: null, lost: null, wards: null, high: null, low: null, ...numbers,
  });
  const awards = awardTitles([row(1, { k: 9, a: 9, games: 6 }), row(2, { k: 8, a: 8 }), row(3, { k: 1, a: 1, gpm: 900 })]);
  const places = [1, 2, 3].map((id) => awards.get(id).place);
  assert.deepEqual(places.filter((place) => place === 1).length, 3); // 2 is first for heroes per game (5 of 5 ties with 3)
  assert.equal(new Set([1, 2, 3].map((id) => awards.get(id).name)).size, 3);
});

test("more full players than titles: the rest get the spare title", () => {
  const rows = Array.from({ length: YEAR_TITLES.length + 2 }, (_, index) => ({
    accountId: index + 1, games: 12, wins: 6, losses: 6, carried: 1, heroes: 5, positions: 3, lanes: { rated: 10, win: 5, loss: 5 }, alone: 1, placed: 2, meatless: 1,
    score: 50, k: 5, d: 5, a: 5, hh: 5, stuns: 5, taken: 5, td: 5, gpm: 5, dead: 5, lost: 5, wards: 5, high: 60, low: 40,
    smoke: 1, dust: 1, pings: 1, couriers: 1, dewards: 1, buybacks: 1, runes: 1,
  }));
  const names = [...awardTitles(rows).values()].map((title) => title.name);
  assert.equal(names.filter((name) => name === GUEST_TITLES.spare.name).length, 2);
  assert.equal(new Set(names).size, YEAR_TITLES.length + 1);
});
