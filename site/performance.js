// One player's game on the match page (本局表现): score and titles, OpenDota benchmarks, gold/XP/last-hit curves
// against the same position, key numbers against the league's same position, item timings, talents and kills.
// match.html#p=<slot> opens a player.

import { loadDeaths } from "./deaths.js?v=9";
import {
  LANE_TEXT, averageDims, el, gradeBadge, hero, heroIcon, heroLabel, impText, isMvp, isRadiant, item, itemIcon, methodLink,
  minutes, mvpBadge, picture, playerLink, radar, scoreText, scoreTip, state, titleChips, won,
} from "./stats-core.js?v=32";

// OpenDota's percentile of this game among recent games on the same hero (match_details.py BENCHMARKS).
const BENCHMARKS = [
  ["gpm", "GPM"], ["xpm", "XPM"], ["lhm", "每分钟正补"], ["hdm", "每分钟英雄伤害"], ["td", "建筑伤害"],
  ["heal", "每分钟治疗"], ["kpm", "每分钟击杀"], ["apm", "每分钟助攻"], ["death", "生存（少死）"],
];
// [label, key, unit, whether a smaller number is better, whether the number grows with game length]
const NUMBERS = [
  ["击杀", "k", "", false, true], ["死亡", "d", "", true, true], ["助攻", "a", "", false, true],
  ["正补", "lh", "", false, true], ["反补", "dn", "", false, true],
  ["10′ 正补", "lh10", "", false, false], ["10′ 经济", "gold10", "", false, false], ["10′ 经验", "xp10", "", false, false],
  ["GPM", "gpm", "", false, false], ["XPM", "xpm", "", false, false], ["净值", "nw", "", false, true],
  ["英雄伤害", "hd", "", false, true], ["承受英雄伤害", "taken", "", true, true], ["建筑伤害", "td", "", false, true],
  ["治疗", "hh", "", false, true], ["控制时长", "stuns", " 秒", false, true], ["参战率", "tf", "%", false, false],
  ["插假眼", "obs", "", false, true], ["插真眼", "sen", "", false, true], ["堆野", "stacks", "", false, true],
  ["阵亡时长", "dead", " 秒", true, true], ["死亡掉钱", "gold_lost", "", true, true], ["复活后 15 秒内又死", "quick", "", true, true],
];
// A difference is coloured from 5%, as on the player page's position sections.
const EDGE = 0.05;
const TIERS = { 1: 10, 2: 15, 3: 20, 4: 25 };

// OpenDota /scenarios/itemTimings bucket upper edges in seconds (hero_builds.py).
let builds = null;
function loadBuilds() {
  builds ??= fetch("./data/hero-builds.json").then((response) => (response.ok ? response.json() : {})).catch(() => ({}));
  return builds;
}

// Median minute of OpenDota's purchases up to 30 minutes, interpolated within its time buckets.
function openDotaMedian(rows) {
  const total = rows.reduce((sum, [, games]) => sum + games, 0);
  if (!total) return null;
  let below = 0;
  let start = 0;
  for (const [edge, games] of rows) {
    if (below + games >= total / 2) return { minute: (start + ((total / 2 - below) / games) * (edge - start)) / 60, count: total };
    below += games;
    start = edge;
  }
  return null;
}

let constants = null;
function loadConstants() {
  constants ??= fetch("./data/constants.json").then((response) => (response.ok ? response.json() : {})).catch(() => ({}));
  return constants;
}

const selectedSlot = (match) => {
  const slot = Number(new URLSearchParams(location.hash.slice(1)).get("p"));
  if (match.players.some((player) => player.slot === slot)) return slot;
  return match.players.find((player) => isMvp(match, player))?.slot ?? match.players[0].slot;
};

const mean = (values) => (values.length ? values.reduce((sum, value) => sum + value, 0) / values.length : null);
const shown = (value, unit = "") => (value === null || value === undefined ? "—"
  : unit === "%" ? `${Math.round(value * 100)}%` : `${Math.round(value).toLocaleString()}${unit}`);
// Same-position appearances in every counted league match, except this one.
const peersOf = (match, player) => state.matches.filter((entry) => entry.match_id !== match.match_id)
  .flatMap((entry) => entry.players.filter((other) => other.pos && other.pos === player.pos).map((other) => ({ match: entry, player: other })));

function versus(value, reference, lowerBetter) {
  if (!Number.isFinite(value) || !Number.isFinite(reference) || reference === 0) return "";
  const change = (value - reference) / Math.abs(reference);
  if (Math.abs(change) < EDGE) return "";
  return (change > 0) !== lowerBetter ? "better" : "worse";
}

// Every block: a head with the title and a one-line note, then the body. Side-by-side blocks share rows
// (CSS subgrid), so their tables start at the same height whatever the note says.
function block(title, note, body, { anchor = null, wide = false } = {}) {
  return el("div", { class: `perf-block${wide ? " wide" : ""}` },
    el("div", { class: "perf-block-head" }, el("h4", {}, title, anchor ? methodLink(anchor) : null), note ? el("p", { class: "perf-note" }, note) : null),
    el("div", { class: "perf-block-body" }, body));
}

// A body filled in once its data arrives.
function later(promise, render, waiting = "正在读取……") {
  const body = el("div", {}, el("p", { class: "perf-note" }, waiting));
  promise.then((value) => body.replaceChildren(...[render(value)].flat().filter(Boolean)));
  return body;
}

const empty = (text) => el("p", { class: "perf-note" }, text);

function header(match, player) {
  const result = won(match, player);
  return el("div", { class: "perf-head" },
    heroIcon(player.hero),
    el("div", {},
      el("strong", {}, hero(player.hero).name), " · ", playerLink(player.account_id),
      el("p", { class: "draft-meta" },
        el("span", { class: result ? "result win" : "result" }, result ? "胜" : "负"),
        ` ${isRadiant(player) ? "天辉" : "夜魇"}`, player.pos ? ` · ${player.pos} 号位` : "",
        player.lane ? [" · 对线", el("span", { class: `lane lane-${player.lane}` }, LANE_TEXT[player.lane])] : "")),
    el("div", { class: "perf-score", title: scoreTip(player) },
      gradeBadge(player), el("b", {}, scoreText(player.score)),
      Number.isFinite(player.imp) ? el("small", {}, `${player.impEstimated ? "估算 " : ""}IMP ${impText(player.imp)}`) : null,
      isMvp(match, player) ? mvpBadge(match) : null),
    el("div", { class: "perf-titles" }, titleChips(player)));
}

function benchmarks(match, player) {
  const own = state.matches.flatMap((entry) => entry.players.filter((other) => other.account_id === player.account_id && other.dims));
  return block("同英雄百分位", "OpenDota 近期同英雄比赛里的百分位；雷达实线本局，虚线本人联赛平均。", el("div", { class: "perf-bench" },
    player.bm ? el("div", { class: "pc-dims" }, BENCHMARKS.map(([key, label]) => el("div", { class: "pc-dim" },
      el("span", { class: "pc-dim-label" }, label),
      el("span", { class: "dim-bar" }, el("i", { style: `width:${player.bm[key] ?? 0}%` })),
      el("span", { class: "num" }, player.bm[key] ?? "—"))))
      : empty("OpenDota 没有这场的同英雄基准。"),
    player.dims ? el("div", { class: "perf-radar" }, radar(player.dims, { size: 170, compare: own.length > 1 ? averageDims(own) : null })) : null),
  { anchor: "titles-abilities" });
}

function lineChart(title, lines) {
  const width = 360;
  const height = 150;
  const pad = { left: 44, right: 8, top: 10, bottom: 22 };
  const length = Math.max(...lines.map((line) => line.values.length));
  if (length < 2) return null;
  const peak = Math.max(1, ...lines.flatMap((line) => line.values));
  const x = (index) => pad.left + (index / (length - 1)) * (width - pad.left - pad.right);
  const y = (value) => pad.top + (1 - value / peak) * (height - pad.top - pad.bottom);
  const ticks = [];
  for (let minute = 0; minute < length; minute += 10) {
    ticks.push(`<line x1="${x(minute)}" x2="${x(minute)}" y1="${pad.top}" y2="${height - pad.bottom}" class="grid"/>`,
      `<text x="${x(minute)}" y="${height - 6}" text-anchor="middle">${minute}′</text>`);
  }
  const label = peak >= 10000 ? `${Math.round(peak / 1000)}k` : String(Math.round(peak));
  const figure = el("figure", { class: "adv-chart perf-chart" });
  figure.innerHTML = `<svg viewBox="0 0 ${width} ${height}" role="img" aria-label="${title}">${ticks.join("")}
    <text x="${pad.left - 6}" y="${y(peak) + 4}" text-anchor="end">${label}</text><text x="${pad.left - 6}" y="${y(0) + 4}" text-anchor="end">0</text>
    ${lines.map((line) => `<polyline points="${line.values.map((value, index) => `${x(index).toFixed(1)},${y(value).toFixed(1)}`).join(" ")}" class="${line.cls}"/>`).join("")}</svg>`;
  figure.append(el("figcaption", {}, el("b", {}, title), lines.map((line) => el("span", { class: `key ${line.cls}` }, line.label))));
  return figure;
}

function curves(match, player, detail) {
  const opponent = player.pos ? match.players.find((other) => isRadiant(other) !== isRadiant(player) && other.pos === player.pos) : null;
  const series = (slot, key) => detail.series?.[String(slot)]?.[key] || [];
  const charts = [["经济", "gold"], ["经验", "xp"], ["正补", "lh"]].map(([title, key]) => lineChart(title, [
    { label: "本人", values: series(player.slot, key), cls: "own" },
    ...(opponent ? [{ label: `对位 ${hero(opponent.hero).name}`, values: series(opponent.slot, key), cls: "rival" }] : []),
  ])).filter(Boolean);
  return charts.length ? el("div", { class: "perf-charts" }, charts) : empty("这场没有逐分钟数据（需要 OpenDota 解析完成）。");
}

function numbers(match, player) {
  const peers = peersOf(match, player);
  const minutesOf = (entry) => entry.duration / 60;
  const rows = NUMBERS.map(([label, key, unit, lowerBetter, timed]) => {
    const value = player[key];
    const list = peers.filter((peer) => Number.isFinite(peer.player[key]));
    const reference = list.length ? (timed
      ? mean(list.map((peer) => peer.player[key] / minutesOf(peer.match))) * minutesOf(match)
      : mean(list.map((peer) => peer.player[key]))) : null;
    return el("tr", {},
      el("td", { class: "perf-label" }, label),
      el("td", { class: `num ${versus(value, reference, lowerBetter)}` }, shown(value, unit)),
      el("td", { class: "num" }, shown(reference, unit)));
  });
  return block("本局数据", player.pos
    ? `对照联赛其他场次 ${player.pos} 号位平均（${peers.length} 人次，累计量按本局时长折算），相差 5% 以上着色。`
    : "这场判断不了号位，没有同号位对照。",
  el("div", { class: "table-scroll" }, el("table", { class: "data-table perf-table" },
    el("thead", {}, el("tr", {}, ["数据", "本局", "同号位平均"].map((text) => el("th", { scope: "col" }, text)))),
    el("tbody", {}, rows))), { anchor: "titles-performance" });
}

function items(match, player) {
  const entries = Object.entries(player.built || {}).sort((a, b) => (a[1] ?? Infinity) - (b[1] ?? Infinity));
  return block("出装时间", "主要装备首次购买的分钟。联赛列括号里是人次；高分段是神话、冠绝一世同英雄同号位的首件平均，小字为购买率；OpenDota 是全分段 30 分钟内的中位。",
    entries.length ? later(loadBuilds(), (data) => itemTable(match, player, entries, data)) : empty("这场没有购买记录。"),
    { anchor: "titles-builds", wide: true });
}

function itemTable(match, player, entries, data) {
  const high = data.stratz?.[String(player.hero)]?.[String(player.pos)];
  const wide = data.opendota?.[String(player.hero)] || {};
  const highCell = (key) => {
    const entry = high?.items?.[key];
    if (!entry) return el("td", { class: "num" }, "—");
    const [count, minute, wins] = entry;
    return el("td", { class: "num", title: `${data.stratz_label}：${count} 场买过（${Math.round((count / high.matches) * 100)}%），首件平均 ${minute} 分钟，这些场胜率 ${Math.round((wins / count) * 100)}%` },
      `${Math.round(minute)}′`, el("small", { class: "perf-sub" }, `${Math.round((count / high.matches) * 100)}% 买`));
  };
  const wideCell = (key) => {
    const median = wide[key] ? openDotaMedian(wide[key]) : null;
    return el("td", { class: "num", title: median ? `${data.opendota_label}：中位 ${median.minute.toFixed(1)} 分钟（${median.count} 次）` : "" },
      median ? `${Math.round(median.minute)}′` : "—");
  };
  const others = state.matches.filter((entry) => entry.match_id !== match.match_id).flatMap((entry) => entry.players);
  const timing = (list, key) => {
    const times = list.map((other) => other.built?.[key]).filter(Number.isFinite);
    return times.length ? { time: mean(times), count: times.length } : null;
  };
  const cell = (stat) => el("td", { class: "num" }, stat ? `${minutes(stat.time)}（${stat.count}）` : "—");
  return el("div", { class: "table-scroll" }, el("table", { class: "data-table perf-table perf-items" },
    el("thead", {}, el("tr", {}, ["装备", "本局", "本人此英雄", "联赛同号位", "高分段", "OpenDota"].map((text) => el("th", { scope: "col" }, text)))),
      el("tbody", {}, entries.map(([key, time]) => el("tr", {},
        el("td", { class: "perf-label" }, el("span", { class: "chip", title: item(key).name }, itemIcon(key), item(key).name)),
        el("td", { class: "num" }, time === null ? "终局" : minutes(time)),
        cell(timing(others.filter((other) => other.account_id === player.account_id && other.hero === player.hero), key)),
        cell(player.pos ? timing(others.filter((other) => other.pos === player.pos), key) : null),
        highCell(key), wideCell(key))))));
}

function talentTable(player) {
  return later(Promise.all([loadConstants(), loadBuilds()]), ([{ talents: all = {} }, data]) => {
    const high = data.stratz?.[String(player.hero)]?.[String(player.pos)]?.talents || {};
    // Every league game on this hero, by the side picked first in each tier.
    const league = state.matches.flatMap((entry) => entry.players.filter((other) => other.hero === player.hero && other.talents?.length));
    const list = all[String(player.hero)] || [];
    const picks = new Map((player.talents || []).map((pick) => [pick.tier, pick]));
    // OpenDota lists each tier's right-hand talent first (match_details.py _talent_picks).
    const side = (tier, which) => list.filter((talent) => talent.tier === tier)[which === "R" ? 0 : 1];
    const share = (tier, which) => {
      const mine = high[String(side(tier, which)?.id)]?.[0];
      const other = high[String(side(tier, which === "L" ? "R" : "L")?.id)]?.[0];
      return Number.isFinite(mine) && Number.isFinite(other) && mine + other ? `高分段 ${Math.round((mine / (mine + other)) * 100)}%` : "高分段 —";
    };
    const leagueCount = (tier, which) => {
      const games = league.filter((other) => other.talents.some((pick) => pick.tier === tier));
      const count = games.filter((other) => other.talents.find((pick) => pick.tier === tier).side === which).length;
      return games.length ? `联赛 ${count}/${games.length}` : "联赛 —";
    };
    const option = (tier, which) => {
      const pick = picks.get(tier);
      const chosen = pick && (pick.side === which || pick.both);
      return el("td", { class: `talent-option${chosen ? " chosen" : ""}` }, side(tier, which)?.text ?? "—",
        el("small", { class: "perf-sub" }, `${share(tier, which)} · ${leagueCount(tier, which)}`));
    };
    return [
      list.length ? el("table", { class: "data-table perf-talents" }, el("tbody", {}, [4, 3, 2, 1].map((tier) =>
        el("tr", {}, option(tier, "L"), el("td", { class: "perf-level" }, `${TIERS[tier]} 级`), option(tier, "R")))))
        : empty("没有这个英雄的天赋数据。"),
      picks.size ? null : empty("这场没有天赋记录。"),
    ];
  });
}

// Each ability's skill points in order (OpenDota's ability_upgrades_arr), with the point it was first learned
// here, the median in this hero's other league games, and STRATZ high-bracket's most common first-learn level.
function skills(match, player) {
  return block("技能加点", "格子里是第几个技能点加给了哪个技能、加到几级（天赋格写天赋层的等级）。首学：本局第几点第一次学；联赛：这个英雄其他联赛场次的中位；高分段：最常见的首学等级和占比。",
    player.skills?.length ? later(Promise.all([loadConstants(), loadBuilds()]), (loaded) => skillTable(match, player, ...loaded))
      : empty("这场没有加点记录（2026-12-02 起采集）。"), { anchor: "titles-builds", wide: true });
}

function skillTable(match, player, { abilities = {}, talents: all = {} }, data) {
  {
    const talentTier = new Map((all[String(player.hero)] || []).map((talent) => [talent.id, talent.tier]));
    const rowKey = (id) => (abilities[String(id)] ? String(id) : talentTier.has(id) ? "talent" : "other");
    const keys = [...new Set(player.skills.map(rowKey))].sort((a, b) => (a === "other") - (b === "other") || (a === "talent") - (b === "talent"));
    const firstPoint = (list, key) => {
      const index = list.findIndex((id) => String(id) === key);
      return index < 0 ? null : index + 1;
    };
    const league = state.matches.filter((entry) => entry.match_id !== match.match_id)
      .flatMap((entry) => entry.players.filter((other) => other.hero === player.hero && other.skills?.length));
    const median = (values) => {
      const sorted = values.filter((value) => value !== null).sort((a, b) => a - b);
      return sorted.length ? sorted[Math.floor((sorted.length - 1) / 2)] : null;
    };
    const high = data.stratz?.[String(player.hero)]?.[String(player.pos)];
    const highFirst = (key) => {
      const rows = high?.skills?.[key];
      if (!rows?.length) return el("td", { class: "num" }, "—");
      const total = rows.reduce((sum, [, count]) => sum + count, 0);
      const [level, count] = rows.reduce((best, row) => (row[1] > best[1] ? row : best));
      return el("td", { class: "num", title: `${data.stratz_label}：${total} 场学过，${count} 场在 ${level} 级首学` },
        `${level} 级`, el("small", { class: "perf-sub" }, `${Math.round((count / total) * 100)}%`));
    };
    const counts = new Map();
    const label = (key) => (key === "talent" ? "天赋" : key === "other" ? "其他" : el("span", { class: "icon-label" },
      picture(`./img/abilities/${key}.webp`, abilities[key].name, "ability-img"), abilities[key].name));
    return el("div", { class: "table-scroll" }, el("table", { class: "data-table perf-table perf-skills" },
        el("thead", {}, el("tr", {}, el("th", { scope: "col" }, "技能"), player.skills.map((_, index) => el("th", { scope: "col", class: "num" }, String(index + 1))),
          ["首学", "联赛", "高分段"].map((text) => el("th", { scope: "col", class: "num" }, text)))),
        el("tbody", {}, keys.map((key) => el("tr", {},
          el("td", { class: "perf-label" }, label(key)),
          player.skills.map((id) => {
            if (rowKey(id) !== key) return el("td", {});
            counts.set(id, (counts.get(id) || 0) + 1);
            const text = key === "talent" ? String(TIERS[talentTier.get(id)]) : key === "other" ? "+" : String(counts.get(id));
            return el("td", { class: "skill-point", title: key === "talent" ? (all[String(player.hero)].find((talent) => talent.id === id)?.text ?? "") : "" }, text);
          }),
          el("td", { class: "num" }, shown(key.match(/^\d+$/) ? firstPoint(player.skills, key) : null)),
          el("td", { class: "num" }, key.match(/^\d+$/) ? shown(median(league.map((other) => firstPoint(other.skills, key)))) : "—"),
          key.match(/^\d+$/) ? highFirst(key) : el("td", { class: "num" }, "—"))))));
  }
}

function kills(match, player) {
  return later(loadDeaths(), (rows) => {
    const deaths = rows.filter((row) => row.match_id === match.match_id);
    if (!deaths.length) return empty("这场还没有死亡记录（需要 OpenDota 解析完成）。");
    const tally = (list, keyOf) => [...list.reduce((map, row) => map.set(keyOf(row), (map.get(keyOf(row)) ?? 0) + 1), new Map())]
      .sort((a, b) => b[1] - a[1]);
    const heroChip = (slot, count) => {
      const other = match.players.find((entry) => entry.slot === slot);
      return el("span", { class: "chip" }, other ? heroIcon(other.hero) : null, other ? hero(other.hero).name : "其他", ` ×${count}`);
    };
    const killed = tally(deaths.filter((row) => row.killer === player.slot), (row) => row.slot);
    const by = tally(deaths.filter((row) => row.slot === player.slot), (row) => (typeof row.killer === "number" ? row.killer : "unit"));
    const line = (label, list) => el("p", { class: "perf-kill-line" }, el("b", {}, label), list.length
      ? el("span", { class: "chips" }, list.map(([slot, count]) => (slot === "unit"
        ? el("span", { class: "chip" }, `塔、小兵、野怪等 ×${count}`) : heroChip(slot, count))))
      : el("span", { class: "perf-note" }, "无"));
    return [line("击杀了", killed), line("被击杀", by)];
  });
}

function panel(match, slot, loadDetail) {
  const player = match.players.find((entry) => entry.slot === slot);
  const opponent = player.pos ? match.players.find((other) => isRadiant(other) !== isRadiant(player) && other.pos === player.pos) : null;
  return el("div", { class: "perf-panel" },
    header(match, player),
    el("div", { class: "perf-grid" },
      benchmarks(match, player),
      block("逐分钟曲线", opponent ? `整局每分钟；实线本人，虚线敌方 ${player.pos} 号位${hero(opponent.hero).name}。` : "整局每分钟。",
        later(loadDetail(match), (detail) => curves(match, player, detail), "正在读取曲线……"))),
    el("div", { class: "perf-grid" },
      numbers(match, player),
      block("天赋", "亮色为本局先点的一边；小字为高分段这一层的选择比例和联赛里这个英雄先点它的次数。",
        [talentTable(player), el("div", { class: "perf-sub-block" }, el("h4", {}, "击杀与阵亡"),
          el("p", { class: "perf-note" }, "按死亡记录的最后一击计，和记分板可能差几个。"), kills(match, player))],
        { anchor: "titles-performance" })),
    items(match, player),
    skills(match, player));
}

export function performanceSection(match, loadDetail) {
  const body = el("div", {});
  const pick = (slot) => {
    history.replaceState(null, "", `#p=${slot}`);
    draw(slot);
  };
  const tabs = (slot) => el("div", { class: "perf-tabs", role: "tablist", "aria-label": "选择选手" }, [true, false].map((radiant) =>
    el("div", { class: `perf-tab-row ${radiant ? "radiant" : "dire"}` }, match.players.filter((player) => isRadiant(player) === radiant).map((player) =>
      el("button", { type: "button", role: "tab", "aria-selected": String(player.slot === slot), onclick: () => pick(player.slot) },
        heroLabel(player.hero))))));
  const draw = (slot) => body.replaceChildren(tabs(slot), panel(match, slot, loadDetail));
  draw(selectedSlot(match));
  if (location.hash.includes("p=")) requestAnimationFrame(() => body.scrollIntoView({ block: "start" }));
  return body;
}
