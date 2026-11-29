// Player page: player.html?id=<account_id>[&from=YYYY-MM-DD&to=YYYY-MM-DD].

import { leagueEntries, positionMaps, publicMaps } from "./heatmaps.js?v=7";
import { positionProfile } from "./matchmaker-model.js?v=12";
import { laneSection } from "./positions.js?v=5";
import {
  LANE_TEXT, averageDims, averageOf, bindRange, el, formatDate, gamesOf, gradeBadge, hero, heroIcon, heroLabel, item, itemLabel, kda,
  loadData, matchHref, meanOf, playerName, playerSummary, publicHeroPool, rate, record, rounded, scoreText, scoreTip, section,
  smoothed, sortableTable, state, statCard, titleChip, visibleMatches,
} from "./stats-core.js?v=23";

const TABS = { league: "联赛", public: "常规比赛" };
let tab = new URLSearchParams(location.hash.slice(1)).get("tab") === "public" ? "public" : "league";

// Filled in once the heatmap files are read; the section stays in place across redraws.
function leagueMaps(games) {
  const body = el("div", {}, el("p", { class: "draft-meta" }, "正在读取录像热力图……"));
  leagueEntries(games).then((entries) => {
    body.replaceChildren(entries.length ? positionMaps(el, entries) : el("p", { class: "draft-meta" }, "这些比赛还没有号位数据。"));
  });
  return section("位置与眼位", "按这名选手在所选时间内每场打的号位分开统计，没有场数下限。位置是本站解析的录像里整局每秒的位置，只计存活时间；眼位是 OpenDota 解析的插眼位置。天辉和夜魇分开画，左边天辉、右边夜魇。", body);
}

function playerDetail(games, matches) {
  const everyone = matches.flatMap((match) => match.players);
  const mine = games.map((game) => game.player);
  const league = (key) => `联赛平均 ${rounded(averageOf(everyone, key))}`;
  const heroes = new Map();
  for (const game of games) {
    if (!heroes.has(game.player.hero)) heroes.set(game.player.hero, { id: game.player.hero, games: [], wins: 0 });
    const row = heroes.get(game.player.hero);
    row.games.push(game.player);
    row.wins += game.won ? 1 : 0;
  }

  return el("div", { class: "player-detail" },
    section("对线", null, laneSection(games, matches, { el, heroIcon, heroLabel, formatDate, matchHref, statCard, heroName: (id) => hero(id).name, itemName: (key) => item(key).name })),
    section("场均数据", null, el("div", { class: "stat-cards" },
      statCard("K/D/A", kda(mine).text, `联赛平均 ${kda(everyone).text}`),
      statCard("GPM", rounded(averageOf(mine, "gpm")), league("gpm")),
      statCard("XPM", rounded(averageOf(mine, "xpm")), league("xpm")),
      statCard("正补", rounded(averageOf(mine, "lh")), league("lh")),
      statCard("英雄伤害", rounded(averageOf(mine, "hd")), league("hd")),
      statCard("建筑伤害", rounded(averageOf(mine, "td")), league("td")))),
    section("联赛英雄池", null, sortableTable("playerHeroes", [
      { key: "name", label: "英雄", value: (row) => hero(row.id).name, render: (row) => heroLabel(row.id) },
      { key: "games", label: "场次", value: (row) => row.games.length, align: "num" },
      { key: "record", label: "胜负", value: (row) => row.wins - (row.games.length - row.wins), render: (row) => record(row.wins, row.games.length), align: "num" },
      { key: "rate", label: "胜率", value: (row) => smoothed(row.wins, row.games.length), render: (row) => rate(row.wins, row.games.length), align: "num" },
      { key: "kda", label: "平均 K/D/A", value: (row) => kda(row.games).ratio, render: (row) => kda(row.games).text, align: "num" },
      { key: "score", label: "场均评分", value: (row) => meanOf(row.games.map((player) => player.score)) ?? -Infinity, render: (row) => scoreText(meanOf(row.games.map((player) => player.score))), align: "num" },
      { key: "gold10", label: "10 分钟经济", value: (row) => averageOf(row.games, "gold10") ?? -1, render: (row) => rounded(averageOf(row.games, "gold10")), align: "num" },
      { key: "gpm", label: "GPM", value: (row) => averageOf(row.games, "gpm") ?? -1, render: (row) => rounded(averageOf(row.games, "gpm")), align: "num" },
    ], [...heroes.values()], "games")),
    leagueMaps(games),
    section("比赛记录", null, el("div", { class: "table-scroll" }, el("table", { class: "data-table" },
      el("thead", {}, el("tr", {}, ["结果", "时间", "英雄", "评分", "称号", "位置", "K/D/A", "10 分钟经济", "对线", ""].map((label) => el("th", { scope: "col" }, label)))),
      el("tbody", {}, [...games].reverse().map((game) => el("tr", {},
        el("td", {}, el("span", { class: game.won ? "result win" : "result" }, game.won ? "胜" : "负")),
        el("td", {}, formatDate(game.match.start_time)),
        el("td", {}, heroLabel(game.player.hero)),
        el("td", { class: "num", title: scoreTip(game.player) }, gradeBadge(game.player), scoreText(game.player.score)),
        el("td", {}, (game.player.titles || []).map((name) => titleChip(name))),
        el("td", { class: "num" }, game.player.pos ? `${game.player.pos} 号位` : "—"),
        el("td", { class: "num" }, `${game.player.k}/${game.player.d}/${game.player.a}`),
        el("td", { class: "num" }, rounded(game.player.gold10 ?? null)),
        el("td", { class: "num" }, game.player.lane ? el("span", { class: `lane lane-${game.player.lane}` }, LANE_TEXT[game.player.lane]) : "—"),
        el("td", {}, el("a", { href: matchHref(game.match.match_id) }, "查看比赛")))))))));
}

// ---------- 常规比赛 ----------

const STAT_KEYS = ["k", "d", "a", "gpm", "xpm", "lh", "hd", "imp"];
const RECENT = 20;
const ROLLING = 10;

// The sampled games with their numbers, newest first.
function publicGames(stats) {
  return (stats.matches ?? []).map(([, position], index) => {
    const [won, start, ...numbers] = stats.stats?.[index] ?? [];
    return { position, won: Boolean(won), start, ...Object.fromEntries(STAT_KEYS.map((key, at) => [key, numbers[at] ?? null])) };
  });
}

function averageKey(games, key) {
  const values = games.map((game) => game[key]).filter(Number.isFinite);
  return values.length ? values.reduce((sum, value) => sum + value, 0) / values.length : null;
}

const one = (value) => (value === null ? "—" : value.toFixed(1));
const kdaText = (games) => ["k", "d", "a"].map((key) => one(averageKey(games, key))).join("/");
const signed = (value) => (value === null ? "—" : `${value > 0 ? "+" : ""}${Math.round(value)}`);

// A sparkline of a rolling average over the games, oldest on the left, with a dashed reference line.
function trendChart(title, values, { min, max, reference, format }) {
  const width = 600, height = 120, pad = 6;
  const points = values.map((value, index) => [pad + (index / Math.max(1, values.length - 1)) * (width - 2 * pad),
    pad + (1 - (Math.min(max, Math.max(min, value)) - min) / (max - min)) * (height - 2 * pad)]);
  const y = pad + (1 - (reference - min) / (max - min)) * (height - 2 * pad);
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
  svg.setAttribute("class", "trend-chart");
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", `${title}：最新 ${format(values.at(-1))}`);
  svg.innerHTML = `<line x1="${pad}" x2="${width - pad}" y1="${y}" y2="${y}" class="trend-reference"/>` +
    `<polyline points="${points.map((point) => point.join(",")).join(" ")}" class="trend-line"/>`;
  return el("figure", { class: "trend" }, el("figcaption", {}, el("strong", {}, title), ` 最新 ${format(values.at(-1))}`), svg);
}

function rolling(games, pick) {
  const ordered = [...games].reverse();
  const values = [];
  for (let end = ROLLING; end <= ordered.length; end += 1) {
    const window = ordered.slice(end - ROLLING, end).map(pick).filter(Number.isFinite);
    values.push(window.length ? window.reduce((sum, value) => sum + value, 0) / window.length : null);
  }
  return values.filter((value) => value !== null);
}

function publicOverview(accountId) {
  const stats = state.publicStats[accountId];
  if (!stats?.games) return null;
  const profile = positionProfile(state.ladder.get(accountId));
  const games = publicGames(stats);
  const recent = games.slice(0, RECENT);
  const rows = [1, 2, 3, 4, 5].map((position) => {
    const [count, wins] = stats.positions?.[position] ?? [0, 0];
    return { position, count, wins, games: games.filter((game) => game.position === position), slot: profile?.[position - 1] ?? null };
  });
  const sources = Object.entries(stats.sources ?? {}).filter(([, count]) => count).map(([name, count]) => `${name === "stratz" ? "STRATZ" : "OpenDota"} ${count} 场`).join("，");
  const hasNumbers = games.some((game) => game.gpm !== null);
  const card = (label, key, format = (value) => (value === null ? "—" : rounded(value))) =>
    statCard(label, format(averageKey(games, key)), `近 ${RECENT} 场 ${format(averageKey(recent, key))}`);
  const check = stats.stats_check?.[1] ? `两个来源都有数字的 ${stats.stats_check[1]} 场里 ${stats.stats_check[0]} 场完全一致。` : "";
  const winTrend = rolling(games, (game) => (game.won ? 100 : 0));
  const impTrend = rolling(games, (game) => game.imp);
  return section(`最近 ${stats.games} 场常规比赛`, `${stats.since} 起，一年内天梯和非天梯的常规比赛（10 分钟以上，能判断号位）。号位来源：${sources || "—"}。` +
    `场均数据优先用 OpenDota 的，没有时用 STRATZ 的；IMP 只有 STRATZ 有。${check}不随上面的时间范围变化。`,
    el("div", {},
      hasNumbers ? el("div", { class: "stat-cards" },
        statCard("K/D/A", kdaText(games), `近 ${RECENT} 场 ${kdaText(recent)}`), card("GPM", "gpm"), card("XPM", "xpm"),
        card("正补", "lh"), card("英雄伤害", "hd"), card("IMP（STRATZ）", "imp", signed)) : null,
      el("div", { class: "table-scroll" }, el("table", { class: "data-table" },
        el("thead", {}, el("tr", {}, ["号位", "场次", "胜负", "胜率", "MMR", "K/D/A", "GPM", "正补", "IMP"].map((label) => el("th", { scope: "col" }, label)))),
        el("tbody", {}, rows.map((row) => el("tr", {},
          el("td", {}, `${row.position} 号位`),
          el("td", { class: "num" }, row.count),
          el("td", { class: "num" }, row.count ? record(row.wins, row.count) : "—"),
          el("td", { class: "num" }, row.count ? rate(row.wins, row.count) : "—"),
          el("td", { class: "num" }, row.slot ? `${rounded(row.slot.rating)}${row.slot.rare ? "（少打）" : ""}` : "—"),
          el("td", { class: "num" }, row.games.length ? kdaText(row.games) : "—"),
          el("td", { class: "num" }, row.games.length ? rounded(averageKey(row.games, "gpm")) : "—"),
          el("td", { class: "num" }, row.games.length ? rounded(averageKey(row.games, "lh")) : "—"),
          el("td", { class: "num" }, row.games.length ? signed(averageKey(row.games, "imp")) : "—")))))),
      winTrend.length > 1 || impTrend.length > 1 ? el("div", { class: "trends" },
        winTrend.length > 1 ? trendChart(`近 ${ROLLING} 场胜率`, winTrend, { min: 0, max: 100, reference: 50, format: (value) => `${Math.round(value)}%` }) : null,
        impTrend.length > 1 ? trendChart(`近 ${ROLLING} 场平均 IMP`, impTrend, { min: -30, max: 30, reference: 0, format: signed }) : null) : null,
      stats.heroes?.length ? el("div", { class: "public-heroes" }, el("span", { class: "draft-meta" }, "最常用："),
        stats.heroes.map(([id, count, wins]) => el("span", { class: "pc-hero", title: `${hero(id).name} ${record(wins, count)}` },
          heroIcon(id), el("small", {}, `${count} 场`)))) : null));
}

// ---------- 常规比赛：录像分析 ----------

const POSITION_LABELS = { 1: "1 号位", 2: "2 号位", 3: "3 号位", 4: "4 号位", 5: "5 号位" };
const value = (numbers, key) => numbers?.[key]?.[0] ?? null;
const counted = (numbers, key) => numbers?.[key]?.[1] ?? 0;
const fixed = (number, digits = 1) => (number === null ? "—" : number.toFixed(digits));
const share = (number) => (number === null ? "—" : `${Math.round(number * 100)}%`);
const plus = (number) => (number === null ? "—" : `${number > 0 ? "+" : ""}${Math.round(number)}`);
const clockText = (seconds) => (seconds === null ? "—" : `${Math.floor(seconds / 60)}:${String(Math.round(seconds % 60)).padStart(2, "0")}`);

// One table: a row per position with enough games, a column per [label, key, cell(numbers), note]. Every average
// counts only the games that have its value, and each cell shows that count: a game missing a figure (no replay,
// or a source without it) is left out of both the numerator and the denominator.
function numbersTable(entries, group, columns) {
  return el("div", { class: "table-scroll" }, el("table", { class: "data-table numbers-table" },
    el("thead", {}, el("tr", {}, ["号位", ...columns.map(([label]) => label)].map((label) => el("th", { scope: "col" }, label)))),
    el("tbody", {}, entries.map((entry) => {
      const numbers = entry.numbers[group];
      return el("tr", {},
        el("td", {}, POSITION_LABELS[entry.position]),
        columns.map(([, key, cell, note]) => {
          const games = counted(numbers, key);
          return el("td", { class: "num", title: games ? `${games} 场有这项数据${note ? `；${note}` : ""}` : "没有比赛有这项数据" },
            games ? cell(numbers) : "—", el("small", { class: "cell-games" }, games ? `${games} 场` : ""));
        }));
    }))));
}

function laneTable(entries) {
  return numbersTable(entries, "lane", [
    ["线优 胜/平/负", "W", (n) => `${share(value(n, "W"))} / ${share(value(n, "D"))} / ${share(value(n, "L"))}`,
      "对线期结束（10:00）时这一路双方经济差超过 10% 算胜或负"],
    ["10′ 正补", "lh", (n) => fixed(value(n, "lh"))],
    ["对位正补差", "d_lh", (n) => plus(value(n, "d_lh"))],
    ["10′ 经济", "gold", (n) => fixed(value(n, "gold"), 0)],
    ["对位经济差", "d_gold", (n) => plus(value(n, "d_gold"))],
    ["对位经验差", "d_xp", (n) => plus(value(n, "d_xp")), "只有录像有经验"],
    ["打野", "jungle", (n) => share(value(n, "jungle"))],
  ]);
}

function visionTable(entries) {
  return numbersTable(entries, "vision", [
    ["场均假眼", "obs", (n) => fixed(value(n, "obs"))],
    ["场均真眼", "sen", (n) => fixed(value(n, "sen"))],
    ["假眼平均存活", "obs_life", (n) => clockText(value(n, "obs_life")), "只有录像有存活时间；没插假眼的比赛不计"],
    ["假眼被排率", "obs_lost", (n) => share(value(n, "obs_lost")), "不到满时长（6 分钟）就消失的比例"],
    ["场均排眼", "dewards", (n) => fixed(value(n, "dewards")), "排掉对方的假眼和真眼，按游戏发赏金的规则计（给提供真实视野的人）；只有 STRATZ 有这项记录，STRATZ 没解析的比赛不计"],
  ]);
}

function deathTable(entries) {
  return numbersTable(entries, "deaths", [
    ["场均死亡", "deaths", (n) => fixed(value(n, "deaths"))],
    ["前 10 分钟死亡", "early", (n) => fixed(value(n, "early"))],
    ["单独被抓", "alone", (n) => share(value(n, "alone")), "死时 1200 码内没有队友的比例；只有录像有，没死的比赛不计"],
  ]);
}

function fightTable(entries) {
  return numbersTable(entries, "fight", [
    ["参战率", "teamfight_participation", (n) => share(value(n, "teamfight_participation")), "只有录像有"],
    ["拉野", "camps_stacked", (n) => fixed(value(n, "camps_stacked"))],
    ["神符", "rune_pickups", (n) => fixed(value(n, "rune_pickups"))],
    ["开雾", "smokes", (n) => fixed(value(n, "smokes")), "只有录像有"],
    ["晕眩（秒）", "stuns", (n) => fixed(value(n, "stuns"), 0), "只有录像有"],
    ["肉山", "roshans_killed", (n) => fixed(value(n, "roshans_killed"), 2), "只有录像有"],
  ]);
}

// Each of the player's most played heroes: average first purchase of major items against the other league players'
// games on that hero (the pooled benchmark minus this player's own games), shown when others bought it 3+ times.
const OTHERS_MIN = 3;
function itemSection(heroes, benchmarks) {
  const played = Object.entries(heroes).filter(([, entry]) => entry.games >= 3).sort((left, right) => right[1].games - left[1].games).slice(0, 5);
  if (!played.length) return el("p", { class: "draft-meta" }, "没有打过 3 场以上的英雄。");
  return el("div", { class: "item-timings" }, played.map(([id, entry]) => {
    const rows = Object.entries(entry.items).filter(([, [count]]) => count >= 2)
      .map(([key, [count, total]]) => {
        const pooled = benchmarks[id]?.[key];
        const others = pooled ? [pooled[0] - count, pooled[1] - total] : null;
        return { key, count, mean: total / count, others: others && others[0] >= OTHERS_MIN ? others : null };
      })
      .sort((left, right) => left.mean - right.mean).slice(0, 8);
    return el("article", { class: "item-hero" },
      el("h4", {}, heroLabel(Number(id)), el("small", {}, ` · ${entry.games} 场`)),
      rows.length ? el("ul", {}, rows.map((row) => {
        const league = row.others ? row.others[1] / row.others[0] : null;
        const gap = league === null ? null : row.mean - league;
        return el("li", { title: `${row.count} 场买过；其他联赛选手 ${row.others?.[0] ?? "不足 3"} 场` },
          itemLabel(row.key), el("strong", {}, clockText(row.mean)),
          el("small", { class: gap === null ? "" : gap <= 0 ? "faster" : "slower" },
            `${row.count} 场` + (league === null ? "" : ` · 其他选手 ${clockText(league)}（${gap <= 0 ? "快" : "慢"} ${clockText(Math.abs(gap))}）`)));
      })) : el("p", { class: "draft-meta" }, "没有买过两次以上的核心装备。"));
  }));
}

// Filled in once the S3 aggregate is read: the maps, then the numbers from the same games.
function publicReplaySections(accountId) {
  const note = el("p", { class: "draft-meta" }, "正在读取录像分析……");
  const body = el("div", {});
  const extra = el("div", {});
  publicMaps(accountId).then((result) => {
    if (!result) {
      note.textContent = "录像分析还在生成中：每小时处理一批比赛，稍后再来看。";
      return;
    }
    const { data, entries, benchmarks } = result;
    const { positions: heat, wards } = data.sources;
    const rare = Object.entries(data.positions_played).filter(([, games]) => games > 0 && games < data.min_games)
      .map(([position, games]) => `${position} 号位 ${games} 场`);
    note.textContent = `数据来自最近 ${data.games} 场常规比赛（${data.since} 起）。` +
      `位置：${heat.replay} 场来自本站解析的录像，${heat.stratz} 场来自 STRATZ，其余 ${heat.none} 场暂无。` +
      `眼位：${wards.opendota} 场来自 OpenDota，${wards.replay} 场来自本站解析，${wards.stratz} 场来自 STRATZ，其余 ${wards.none} 场暂无。` +
      "暂无的比赛还在排队处理，或者录像已被删除：Valve 约三个月后删除录像，之后整局位置谁都拿不到；死亡、出装、对线和眼位还能从 STRATZ 取。" +
      `不足 ${data.min_games} 场的号位不统计${rare.length ? `（${rare.join("、")}）` : ""}。每小时更新，${data.generated_at_utc.slice(0, 16).replace("T", " ")} UTC 生成。` +
      "地图用最新版本，跨版本的比赛也画在同一张图上。";
    if (!entries.length) {
      body.replaceChildren(el("p", { class: "draft-meta" }, `没有达到 ${data.min_games} 场的号位。`));
      return;
    }
    body.replaceChildren(positionMaps(el, entries));
    extra.replaceChildren(
      el("p", { class: "draft-meta" }, "下面每一格只统计有这项数据的比赛，分子分母都不计入缺数据的比赛（例如录像已删、或来源没有这一项）；数字下的“N 场”就是这一格用到的比赛数。"),
      section("对线", "对线期按 10:00 的数据统计。对位：同一路对面的核心对核心、辅助对辅助（一路里正补多的算核心；STRATZ 的比赛用它的分路和角色）。", laneTable(entries)),
      section("视野", "眼位数量来自 OpenDota、本站解析或 STRATZ；存活时间和被排只有录像里有。", visionTable(entries)),
      section("死亡", null, deathTable(entries)),
      section("团战与资源", "参战率、开雾、晕眩和肉山只有本站解析的录像有；拉野和神符 STRATZ 也有。", fightTable(entries)),
      section("出装节奏", "最常用英雄的核心装备平均第一次购买时间，和其他联赛选手常规比赛里同一英雄的平均时间比较（其他人买过 3 次以上才比）。只列自己买过两次以上的。", itemSection(data.heroes ?? {}, benchmarks)));
  });
  return [section("位置、眼位与死亡", null, el("div", {}, note, body)), extra];
}

function publicPanel(accountId) {
  const parts = [publicOverview(accountId), ...publicReplaySections(accountId), publicHeroPool(accountId)].filter(Boolean);
  return parts.length ? parts : [el("p", { class: "draft-meta" }, "还没有这名选手的常规比赛数据。")];
}

function tabBar(onChange) {
  return el("div", { class: "stats-tabs player-tabs", role: "tablist", "aria-label": "数据口径" },
    Object.entries(TABS).map(([name, label]) => el("button", {
      type: "button", role: "tab", "aria-selected": String(name === tab),
      onclick: () => {
        tab = name;
        history.replaceState(null, "", `${location.search}#${new URLSearchParams({ tab })}`);
        onChange();
      },
    }, label)));
}

async function load() {
  const status = document.querySelector("#statsStatus");
  const params = new URLSearchParams(location.search);
  const accountId = Number(params.get("id"));
  try {
    await loadData();
  } catch (error) {
    status.textContent = "数据读取失败，请稍后刷新。";
    console.error(error);
    return;
  }
  if (!accountId || !state.roster.includes(accountId)) {
    status.textContent = accountId ? "这名选手不在光荣榜名单里。" : "链接里缺少选手 ID。";
    return;
  }
  const page = document.querySelector("#playerPage");
  state.rerender = () => {
    // Redrawn here too because the alias can change after the first draw.
    const name = playerName(accountId);
    document.title = `${name} · 科大光荣榜`;
    document.querySelector("#playerTitle").textContent = name;
    const matches = visibleMatches();
    const games = gamesOf(accountId, matches);
    status.textContent = `所选时间内 ${games.length} 场 · 全部 ${gamesOf(accountId, state.matches).length} 场 · 时间为日本时间`;
    // The time range only applies to league games.
    document.querySelector("#rangeControls").hidden = tab !== "league";
    const body = tab === "league"
      ? [games.length ? playerDetail(games, matches)
        : el("p", { class: "draft-meta" }, gamesOf(accountId, state.matches).length ? "所选时间内没有这名选手的联赛比赛。" : "这名选手还没有打过联赛。")]
      : publicPanel(accountId);
    page.replaceChildren(
      el("div", { class: "player-card open player-page-head" },
        el("div", { class: "player-card-head" }, playerSummary(accountId, games, averageDims(matches.flatMap((match) => match.players))))),
      tabBar(state.rerender),
      ...body);
  };
  bindRange(state.rerender, { from: params.get("from"), to: params.get("to") });
}

load();
