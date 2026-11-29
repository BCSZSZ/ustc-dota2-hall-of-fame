// Player page: player.html?id=<account_id>[&from=YYYY-MM-DD&to=YYYY-MM-DD].

import { leagueEntries, positionMaps, publicMaps } from "./heatmaps.js?v=6";
import { positionProfile } from "./matchmaker-model.js?v=12";
import { laneSection } from "./positions.js?v=5";
import {
  LANE_TEXT, averageDims, averageOf, bindRange, el, formatDate, gamesOf, gradeBadge, hero, heroIcon, heroLabel, item, kda,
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

// Filled in once the S3 aggregate is read.
function publicHeatmaps(accountId) {
  const note = el("p", { class: "draft-meta" }, "正在读取热力图……");
  const body = el("div", {});
  publicMaps(accountId).then((result) => {
    if (!result) {
      note.textContent = "热力图还在生成中：每小时处理一批比赛，稍后再来看。";
      return;
    }
    const { data, entries } = result;
    const { positions: heat, wards } = data.sources;
    const rare = Object.entries(data.positions_played).filter(([, games]) => games > 0 && games < data.min_games)
      .map(([position, games]) => `${position} 号位 ${games} 场`);
    note.textContent = `数据来自最近 ${data.games} 场常规比赛（${data.since} 起）。` +
      `位置：${heat.replay} 场来自本站解析的录像，${heat.stratz} 场来自 STRATZ，其余 ${heat.none} 场暂无。` +
      `眼位：${wards.opendota} 场来自 OpenDota，${wards.replay} 场来自本站解析，${wards.stratz} 场来自 STRATZ，其余 ${wards.none} 场暂无。` +
      "暂无的比赛还在排队处理，或者录像已被删除：Valve 约三个月后删除录像，之后整局位置谁都拿不到，眼位还能从 STRATZ 取。" +
      `不足 ${data.min_games} 场的号位不画图${rare.length ? `（${rare.join("、")}）` : ""}。每小时更新，${data.generated_at_utc.slice(0, 16).replace("T", " ")} UTC 生成。`;
    body.replaceChildren(entries.length ? positionMaps(el, entries) : el("p", { class: "draft-meta" }, `没有达到 ${data.min_games} 场的号位。`));
  });
  return section("位置与眼位", null, el("div", {}, note, body));
}

function publicPanel(accountId) {
  const parts = [publicOverview(accountId), publicHeatmaps(accountId), publicHeroPool(accountId)].filter(Boolean);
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
