// Ward and position heatmaps by position on the player page, summed over many games, Radiant and Dire apart.
// Cells are keyed column * 1000 + row on a grid of `bin` OpenDota map cells (64-192 on both axes).

import { FOCUS, heatCanvas } from "./map.js?v=8";

const POSITION_NAMES = { 1: "核心", 2: "中单", 3: "劣势路", 4: "辅助", 5: "硬辅助" };
const SIDES = [["radiant", "天辉"], ["dire", "夜魇"]];
export const WARD_BIN = 2;
// Ward blobs spread wider than position blobs: a few hundred points instead of thousands of seconds.
const WARD_SPREAD = 3;
const WARD_NAMES = ["假眼", "真眼"];

export const cellKey = (x, y, bin) => Math.floor((x - 64) / bin) * 1000 + Math.floor((y - 64) / bin);

export function addCell(cells, key, value) {
  cells.set(key, (cells.get(key) || 0) + value);
}

// Position cells are kept per time phase: laning (0-6 min), midgame (6-20 min) and late game (20 min on).
export const PHASE_ENDS = [360, 1200];
export const phaseOf = (seconds) => (seconds < PHASE_ENDS[0] ? 0 : seconds < PHASE_ENDS[1] ? 1 : 2);
const PHASE_VIEWS = [
  ["skip", "去掉前 6 分钟", [1, 2]], ["all", "整局", [0, 1, 2]], ["lane", "对线期（前 6 分钟）", [0]],
  ["mid", "6–20 分钟", [1]], ["late", "20 分钟后", [2]],
];

export const emptySide = () => ({
  games: 0, heatGames: 0, phases: [new Map(), new Map(), new Map()], wardGames: 0, wards: [new Map(), new Map()], wardCounts: [0, 0],
  deathGames: 0, deaths: null,
});

// Recent-normal-game maps, built hourly on AWS (aws-replays/) and served from S3.
const PUBLIC_MAPS_URL = "https://ustc-dota2-heatmaps-bucket-efiazu3jltgn.s3.ap-northeast-1.amazonaws.com/maps/";

const perGame = (count, games) => (games ? (count / games).toFixed(1) : "—");

function figure(el, side, canvas, caption) {
  return el("figure", { class: `pos-map pos-map-${side[0]}` },
    el("figcaption", {}, side[1]),
    el("div", { class: "map-stage" }, canvas),
    el("p", { class: "draft-meta" }, caption));
}

function wardRow(el, entry) {
  const view = { kind: 0 };
  const pair = el("div", { class: "pos-map-pair" });
  const buttons = WARD_NAMES.map((name, kind) => el("button", {
    type: "button", onclick: () => { view.kind = kind; draw(); },
  }, name));
  function draw() {
    buttons.forEach((button, kind) => {
      button.classList.toggle("active", kind === view.kind);
      button.setAttribute("aria-pressed", String(kind === view.kind));
    });
    const name = WARD_NAMES[view.kind];
    pair.replaceChildren(...SIDES.map((side) => {
      const data = entry.sides[side[0]];
      const count = data.wardCounts[view.kind];
      return figure(el, side, heatCanvas(data.wards[view.kind], WARD_BIN, { spread: WARD_SPREAD, label: `${entry.position} 号位${side[1]}${name}分布` }),
        !data.games ? `没有${side[1]}方的数据。`
          : data.wardGames ? `${data.wardGames} 场共插${name} ${count} 个，场均 ${perGame(count, data.wardGames)} 个。`
            : "这些比赛没有眼位数据。");
    }));
  }
  draw();
  return el("div", { class: "pos-map-row" }, el("div", { class: "pos-map-row-head" }, el("strong", {}, "眼位热力图"), el("span", { class: "map-row" }, buttons)), pair);
}

function merged(maps, parts) {
  const cells = new Map();
  for (const part of parts) for (const [key, value] of maps[part]) addCell(cells, key, value);
  return cells;
}

function positionRow(el, entry) {
  const view = { phase: "skip" };
  const pair = el("div", { class: "pos-map-pair" });
  const buttons = PHASE_VIEWS.map(([key, label]) => el("button", { type: "button", onclick: () => { view.phase = key; draw(); } }, label));
  function draw() {
    const [, label, parts] = PHASE_VIEWS.find(([key]) => key === view.phase);
    buttons.forEach((button, index) => {
      const active = PHASE_VIEWS[index][0] === view.phase;
      button.classList.toggle("active", active);
      button.setAttribute("aria-pressed", String(active));
    });
    pair.replaceChildren(...SIDES.map((side) => {
      const data = entry.sides[side[0]];
      return figure(el, side, heatCanvas(merged(data.phases, parts), entry.bin, { label: `${entry.position} 号位${side[1]}位置热力图（${label}）`, focus: FOCUS }),
        !data.games ? `没有${side[1]}方的数据。`
          : data.heatGames ? `${data.heatGames} 场${label === "整局" ? "整局" : `「${label}」`}的停留时间，只画合计占 80% 停留时间的常去区域，越暖越久。` : "这些比赛没有位置数据。");
    }));
  }
  draw();
  return el("div", { class: "pos-map-row" }, el("div", { class: "pos-map-row-head" }, el("strong", {}, "位置热力图"), el("span", { class: "map-row" }, buttons)), pair);
}

function deathRow(el, entry) {
  return el("div", { class: "pos-map-row" }, el("div", { class: "pos-map-row-head" }, el("strong", {}, "死亡位置")),
    el("div", { class: "pos-map-pair" }, SIDES.map((side) => {
      const data = entry.sides[side[0]];
      const total = [...data.deaths.values()].reduce((sum, count) => sum + count, 0);
      return figure(el, side, heatCanvas(data.deaths, entry.bin, { spread: WARD_SPREAD, label: `${entry.position} 号位${side[1]}死亡位置` }),
        !data.games ? `没有${side[1]}方的数据。`
          : data.deathGames ? `${data.deathGames} 场共死亡 ${total} 次，场均 ${perGame(total, data.deathGames)} 次。` : "这些比赛没有死亡数据。");
    })));
}

// entries: [{ position, games, bin, sides: { radiant, dire } }], each side as emptySide() fills it.
export function positionMaps(el, entries) {
  return el("div", { class: "pos-maps" }, entries.map((entry) => el("article", { class: "pos-map-block" },
    el("h4", {}, `${entry.position} 号位 ${POSITION_NAMES[entry.position]}`,
      el("small", {}, ` · ${entry.games} 场（天辉 ${entry.sides.radiant.games} · 夜魇 ${entry.sides.dire.games}）`)),
    wardRow(el, entry),
    positionRow(el, entry),
    entry.sides.radiant.deaths ? deathRow(el, entry) : null)));
}

// ---------- 常规比赛 ----------

function cellsOf(flat) {
  const cells = new Map();
  for (let index = 0; index < flat.length; index += 3) addCell(cells, flat[index] * 1000 + flat[index + 1], flat[index + 2]);
  return cells;
}

const readJson = (url) => fetch(url).then((response) => (response.ok ? response.json() : null)).catch(() => null);

// The player's aggregate from S3 and its positions as positionMaps entries (with the position's numbers), plus the
// item timings pooled over every league player; null when there is no aggregate in the current format yet.
export async function publicMaps(accountId) {
  const [data, benchmarks] = await Promise.all([readJson(`${PUBLIC_MAPS_URL}${accountId}.json`), readJson(`${PUBLIC_MAPS_URL}_benchmarks.json`)]);
  if (!data?.phase_ends) return null;
  const entries = Object.entries(data.positions).sort(([left], [right]) => left - right).map(([position, bucket]) => ({
    position: Number(position), games: bucket.games, bin: data.bin,
    numbers: { lane: bucket.lane, vision: bucket.vision, deaths: bucket.deaths, fight: bucket.fight },
    sides: Object.fromEntries(SIDES.map(([side]) => {
      const raw = bucket[side];
      return [side, {
        games: Math.max(raw.heat_games, raw.ward_games, raw.death_games), heatGames: raw.heat_games, phases: raw.phases.map(cellsOf),
        wardGames: raw.ward_games, wards: raw.wards.map(cellsOf), wardCounts: raw.ward_counts,
        deathGames: raw.death_games, deaths: cellsOf(raw.deaths),
      }];
    })),
  }));
  return { data, entries, benchmarks: benchmarks?.heroes ?? {} };
}

// ---------- 联赛 ----------

const files = new Map();

function readOnce(path) {
  if (!files.has(path)) files.set(path, fetch(path).then((response) => (response.ok ? response.json() : null)).catch(() => null));
  return files.get(path);
}

// League games grouped by the position played: whole-game positions from the parsed replays and wards from
// the match details. A game without a replay heatmap or ward log only counts toward what it has.
export async function leagueEntries(games) {
  const byPosition = new Map();
  for (const game of games) {
    if (!game.player.pos) continue;
    if (!byPosition.has(game.player.pos)) byPosition.set(game.player.pos, []);
    byPosition.get(game.player.pos).push(game);
  }
  const entries = [];
  for (const position of [1, 2, 3, 4, 5]) {
    const list = byPosition.get(position);
    if (!list) continue;
    const entry = { position, games: list.length, bin: 2, sides: { radiant: emptySide(), dire: emptySide() } };
    const loaded = await Promise.all(list.map((game) => Promise.all([
      readOnce(`./data/heat/${game.match.match_id}.json`), readOnce(`./data/matches/${game.match.match_id}.json`),
    ])));
    loaded.forEach(([heat, detail], index) => {
      const slot = list[index].player.slot;
      const side = entry.sides[slot < 128 ? "radiant" : "dire"];
      side.games += 1;
      const flat = heat?.players?.[slot];
      if (flat?.length) {
        side.heatGames += 1;
        entry.bin = heat.bin;
        // Each replay cell comes with its time slice (phase_seconds long), which places it in a phase.
        for (let cursor = 0; cursor < flat.length; cursor += 4) {
          addCell(side.phases[phaseOf(flat[cursor] * heat.phase_seconds)], flat[cursor + 1] * 1000 + flat[cursor + 2], flat[cursor + 3]);
        }
      }
      if (detail?.wards?.length) {
        side.wardGames += 1;
        for (const [kind, owner, , x, y] of detail.wards) {
          if (owner !== slot) continue;
          side.wardCounts[kind] += 1;
          addCell(side.wards[kind], cellKey(x, y, WARD_BIN), 1);
        }
      }
    });
    entries.push(entry);
  }
  return entries;
}
