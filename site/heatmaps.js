// Position and ward heatmaps by position on the player page, summed over many games.
// Cells are keyed column * 1000 + row on a grid of `bin` OpenDota map cells (64-192 on both axes).

import { heatCanvas } from "./map.js?v=6";

const POSITION_NAMES = { 1: "核心", 2: "中单", 3: "劣势路", 4: "辅助", 5: "硬辅助" };
export const WARD_BIN = 2;
// Ward blobs spread wider than position blobs: a few hundred points instead of thousands of seconds.
const WARD_SPREAD = 3;
const WARD_NAMES = ["假眼", "真眼"];

export const cellKey = (x, y, bin) => Math.floor((x - 64) / bin) * 1000 + Math.floor((y - 64) / bin);

// Dire games are turned 180° around the map centre so every game reads from the Radiant side.
export const mirror = (value) => 256 - value;
const mirrorCell = (cell, bin) => 128 / bin - 1 - cell;

export function addCell(cells, key, value) {
  cells.set(key, (cells.get(key) || 0) + value);
}

const perGame = (count, games) => (games ? (count / games).toFixed(1) : "—");

function figure(el, title, canvas, caption, controls = null) {
  return el("figure", { class: "pos-map" },
    el("figcaption", {}, el("strong", {}, title), controls),
    el("div", { class: "map-stage" }, canvas),
    el("p", { class: "draft-meta" }, caption));
}

function wardFigure(el, entry) {
  const view = { kind: 0 };
  const stage = el("div");
  const buttons = WARD_NAMES.map((name, kind) => el("button", {
    type: "button", "aria-pressed": String(kind === view.kind), class: kind === view.kind ? "active" : "",
    onclick: () => { view.kind = kind; draw(); },
  }, name));
  function draw() {
    buttons.forEach((button, kind) => {
      button.classList.toggle("active", kind === view.kind);
      button.setAttribute("aria-pressed", String(kind === view.kind));
    });
    const count = entry.wardCounts[view.kind];
    const canvas = heatCanvas(entry.wards[view.kind], WARD_BIN, { spread: WARD_SPREAD, label: `${entry.position} 号位${WARD_NAMES[view.kind]}分布` });
    stage.replaceChildren(figure(el, "眼位", canvas,
      entry.wardGames
        ? `${entry.wardGames} 场共插${WARD_NAMES[view.kind]} ${count} 个，场均 ${perGame(count, entry.wardGames)} 个。`
        : "这些比赛没有眼位数据。",
      el("span", { class: "map-row" }, buttons)));
  }
  draw();
  return stage;
}

// entries: [{ position, games, heatGames, bin, heat: Map, wardGames, wards: [Map, Map], wardCounts: [obs, sen] }]
export function positionMaps(el, entries) {
  return el("div", { class: "pos-maps" }, entries.map((entry) => el("article", { class: "pos-map-block" },
    el("h4", {}, `${entry.position} 号位 ${POSITION_NAMES[entry.position]}`, el("small", {}, ` · ${entry.games} 场`)),
    el("div", { class: "pos-map-pair" },
      figure(el, "位置", heatCanvas(entry.heat, entry.bin, { label: `${entry.position} 号位位置热力图` }),
        entry.heatGames ? `${entry.heatGames} 场整局的停留时间，越暖越久（对数刻度）。` : "这些比赛没有位置数据。"),
      wardFigure(el, entry)))));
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
    const entry = { position, games: list.length, heatGames: 0, bin: 2, heat: new Map(), wardGames: 0, wards: [new Map(), new Map()], wardCounts: [0, 0] };
    const loaded = await Promise.all(list.map((game) => Promise.all([
      readOnce(`./data/heat/${game.match.match_id}.json`), readOnce(`./data/matches/${game.match.match_id}.json`),
    ])));
    loaded.forEach(([heat, detail], index) => {
      const slot = list[index].player.slot;
      const dire = slot >= 128;
      const flat = heat?.players?.[slot];
      if (flat?.length) {
        entry.heatGames += 1;
        entry.bin = heat.bin;
        for (let cursor = 0; cursor < flat.length; cursor += 4) {
          const [column, row] = [flat[cursor + 1], flat[cursor + 2]].map((cell) => (dire ? mirrorCell(cell, heat.bin) : cell));
          addCell(entry.heat, column * 1000 + row, flat[cursor + 3]);
        }
      }
      if (detail?.wards?.length) {
        entry.wardGames += 1;
        for (const [kind, owner, , x, y] of detail.wards) {
          if (owner !== slot) continue;
          entry.wardCounts[kind] += 1;
          addCell(entry.wards[kind], dire ? cellKey(mirror(x), mirror(y), WARD_BIN) : cellKey(x, y, WARD_BIN), 1);
        }
      }
    });
    entries.push(entry);
  }
  return entries;
}
