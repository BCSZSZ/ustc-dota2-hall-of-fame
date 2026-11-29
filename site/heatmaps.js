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

export const emptySide = () => ({ games: 0, heatGames: 0, heat: new Map(), wardGames: 0, wards: [new Map(), new Map()], wardCounts: [0, 0] });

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

function positionRow(el, entry) {
  return el("div", { class: "pos-map-row" }, el("div", { class: "pos-map-row-head" }, el("strong", {}, "位置热力图")),
    el("div", { class: "pos-map-pair" }, SIDES.map((side) => {
      const data = entry.sides[side[0]];
      return figure(el, side, heatCanvas(data.heat, entry.bin, { label: `${entry.position} 号位${side[1]}位置热力图`, focus: FOCUS }),
        !data.games ? `没有${side[1]}方的数据。`
          : data.heatGames ? `${data.heatGames} 场整局的停留时间，只画合计占 80% 停留时间的常去区域，越暖越久。` : "这些比赛没有位置数据。");
    })));
}

// entries: [{ position, games, bin, sides: { radiant, dire } }], each side as emptySide() fills it.
export function positionMaps(el, entries) {
  return el("div", { class: "pos-maps" }, entries.map((entry) => el("article", { class: "pos-map-block" },
    el("h4", {}, `${entry.position} 号位 ${POSITION_NAMES[entry.position]}`,
      el("small", {}, ` · ${entry.games} 场（天辉 ${entry.sides.radiant.games} · 夜魇 ${entry.sides.dire.games}）`)),
    wardRow(el, entry),
    positionRow(el, entry))));
}

// ---------- 常规比赛 ----------

function cellsOf(flat) {
  const cells = new Map();
  for (let index = 0; index < flat.length; index += 3) addCell(cells, flat[index] * 1000 + flat[index + 1], flat[index + 2]);
  return cells;
}

// The player's aggregate from S3 and its positions as positionMaps entries; null when there is none yet.
export async function publicMaps(accountId) {
  const data = await fetch(`${PUBLIC_MAPS_URL}${accountId}.json`).then((response) => (response.ok ? response.json() : null)).catch(() => null);
  if (!data?.sources?.positions) return null;
  const entries = Object.entries(data.positions).sort(([left], [right]) => left - right).map(([position, bucket]) => ({
    position: Number(position), games: bucket.games, bin: data.bin,
    sides: Object.fromEntries(SIDES.map(([side]) => {
      const raw = bucket[side];
      return [side, {
        games: Math.max(raw.heat_games, raw.ward_games), heatGames: raw.heat_games, heat: cellsOf(raw.heat),
        wardGames: raw.ward_games, wards: raw.wards.map(cellsOf), wardCounts: raw.ward_counts,
      }];
    })),
  }));
  return { data, entries };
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
        for (let cursor = 0; cursor < flat.length; cursor += 4) addCell(side.heat, flat[cursor + 1] * 1000 + flat[cursor + 2], flat[cursor + 3]);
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
