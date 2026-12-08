// Stats list page: matches, heroes and items, players. Each match and player opens its own page.

import {
  average, averageDims, bindRange, comebackTag, el, estimateTag, formatDate, formatDuration, hero, heroIcon, heroLabel, isListed, item, itemLabel, kda,
  loadData, matchHref, minutes, percent, playerHref, playerName, playerSummary, rangeParams, rate, record, section, methodLink, smoothed,
  sortableTable, state, statCard, teamPanel, visibleMatches, won,
} from "./stats-core.js?v=32";

// League-wide numbers for the chosen range: side win rate, game length, and how often the side that got first
// blood, the first tower and the first Roshan won (match_details.py _firsts).
const DURATION_BINS = [25, 30, 35, 40, 45, Infinity];
// Without the event: no Roshan kill in the game, or (any of them) a replay OpenDota has not parsed yet.
const FIRSTS = [["blood", "一血", "无记录"], ["tower", "一塔", "无记录"], ["roshan", "首个肉山", "没人杀肉山或未解析"]];

function leagueOverview(matches) {
  if (!matches.length) return null;
  const radiantWins = matches.filter((match) => match.radiant_win).length;
  const lengths = matches.map((match) => match.duration / 60).sort((a, b) => a - b);
  const median = (values) => (values.length % 2 ? values[(values.length - 1) / 2] : (values[values.length / 2 - 1] + values[values.length / 2]) / 2);
  const firstCard = ([key, label, missing]) => {
    const known = matches.filter((match) => match.firsts?.[key]);
    const wins = known.filter((match) => (match.firsts[key][0] === "radiant") === match.radiant_win).length;
    const times = known.map((match) => match.firsts[key][1]).filter(Number.isFinite).sort((a, b) => a - b);
    return statCard(`拿${label}的一方胜率`, rate(wins, known.length),
      known.length ? `${record(wins, known.length)}${times.length ? ` · 中位 ${minutes(median(times))}` : ""}${known.length < matches.length ? ` · ${matches.length - known.length} 场${missing}` : ""}` : "暂无记录");
  };
  const bins = DURATION_BINS.map((edge, index) => {
    const low = index ? DURATION_BINS[index - 1] : 0;
    const games = matches.filter((match) => match.duration / 60 >= low && match.duration / 60 < edge);
    return { label: index === 0 ? `${edge} 分钟以内` : edge === Infinity ? `${low} 分钟以上` : `${low}–${edge} 分钟`, games, radiant: games.filter((match) => match.radiant_win).length };
  });
  const most = Math.max(...bins.map((bin) => bin.games.length));
  return section("联赛概况", ["所选时间内全部比赛；样本小，胜率不足 5 场不显示。", methodLink("league-overview")],
    el("div", { class: "stat-cards" },
      statCard("天辉胜率", rate(radiantWins, matches.length), `${record(radiantWins, matches.length)}（天辉）`),
      statCard("比赛时长", `中位 ${minutes(median(lengths) * 60)}`, `平均 ${minutes(average(lengths) * 60)} · 最短 ${minutes(lengths[0] * 60)} · 最长 ${minutes(lengths.at(-1) * 60)}`),
      ...FIRSTS.map(firstCard)),
    el("table", { class: "data-table duration-table" },
      el("thead", {}, el("tr", {}, ["时长", "场次", "", "天辉胜"].map((text) => el("th", { scope: "col" }, text)))),
      el("tbody", {}, bins.map((bin) => el("tr", {},
        el("td", {}, bin.label), el("td", { class: "num" }, String(bin.games.length)),
        el("td", { class: "bar-cell" }, el("span", { class: "duration-bar", style: `width: ${most ? (bin.games.length / most) * 100 : 0}%` })),
        el("td", { class: "num" }, bin.games.length ? `${bin.radiant}/${bin.games.length}` : "—"))))));
}

function renderMatches(panel, matches) {
  const overview = leagueOverview(matches);
  if (overview) panel.append(overview);
  panel.append(section("比赛", [`共 ${matches.length} 场。`, methodLink("rating", "评分与称号说明")]));
  for (const match of [...matches].reverse()) {
    panel.append(el("article", { class: "match-card", id: `match-${match.match_id}` },
      el("div", { class: "match-head" },
        el("span", { class: "match-when" }, formatDate(match.start_time), el("small", {}, `时长 ${formatDuration(match.duration)}`), estimateTag(match), comebackTag(match)),
        el("span", { class: "match-score" },
          el("b", { class: match.radiant_win ? "radiant won" : "radiant" }, "天辉"),
          `${match.radiant_score} : ${match.dire_score}`,
          el("b", { class: match.radiant_win ? "dire" : "dire won" }, "夜魇")),
        el("a", { class: "match-toggle", href: matchHref(match.match_id) }, "详情 →")),
      el("div", { class: "match-teams" }, teamPanel(match, true), teamPanel(match, false))));
  }
}

// ---------- 英雄与装备 ----------

function heroRows(matches) {
  const rows = new Map();
  const entry = (id) => {
    if (!rows.has(id)) rows.set(id, { id, picks: 0, bans: 0, wins: 0, players: [] });
    return rows.get(id);
  };
  for (const match of matches) {
    for (const player of match.players) {
      const row = entry(player.hero);
      row.picks += 1;
      row.wins += won(match, player) ? 1 : 0;
      row.players.push(player);
    }
    for (const [, isPick, , heroId] of match.picks_bans) {
      if (!isPick) entry(heroId).bans += 1;
    }
  }
  return [...rows.values()];
}

function itemRows(matches, filter = () => true) {
  const rows = new Map();
  let games = 0;
  for (const match of matches) {
    for (const player of match.players) {
      if (!filter(player)) continue;
      games += 1;
      for (const [key, time] of Object.entries(player.built)) {
        if (!rows.has(key)) rows.set(key, { key, count: 0, wins: 0, times: [], heroes: new Map() });
        const row = rows.get(key);
        row.count += 1;
        row.wins += won(match, player) ? 1 : 0;
        if (time !== null) row.times.push(time);
        row.heroes.set(player.hero, (row.heroes.get(player.hero) || 0) + 1);
      }
    }
  }
  return { rows: [...rows.values()], games };
}

function renderHeroes(panel, matches) {
  const games = matches.length;
  const radiantWins = matches.filter((match) => match.radiant_win).length;
  panel.append(
    el("div", { class: "stat-cards" },
      statCard("场次", String(games)),
      statCard("天辉战绩", record(radiantWins, games), `夜魇 ${record(games - radiantWins, games)}`),
      statCard("平均时长", games ? formatDuration(Math.round(average(matches.map((match) => match.duration)))) : "—")),
  );

  const heroes = heroRows(matches);
  panel.append(section("英雄", methodLink("winrate-heroes"),
    sortableTable("heroes", [
      { key: "name", label: "英雄", value: (row) => hero(row.id).name, render: (row) => heroLabel(row.id) },
      { key: "picks", label: "选用", value: (row) => row.picks, align: "num" },
      { key: "pickRate", label: "选用率", value: (row) => row.picks / games, render: (row) => percent(row.picks, games), align: "num" },
      { key: "bans", label: "禁用", value: (row) => row.bans, align: "num" },
      { key: "banRate", label: "禁用率", value: (row) => row.bans / games, render: (row) => percent(row.bans, games), align: "num" },
      { key: "contest", label: "争夺率", value: (row) => (row.picks + row.bans) / games, render: (row) => percent(row.picks + row.bans, games), align: "num" },
      { key: "record", label: "胜负", value: (row) => row.wins - (row.picks - row.wins), render: (row) => (row.picks ? record(row.wins, row.picks) : "—"), align: "num" },
      { key: "rate", label: "胜率", value: (row) => (row.picks ? smoothed(row.wins, row.picks) : -1), render: (row) => rate(row.wins, row.picks), align: "num" },
      { key: "kda", label: "平均 K/D/A", value: (row) => kda(row.players).ratio, render: (row) => (row.picks ? kda(row.players).text : "—"), align: "num" },
    ], heroes, "contest")));

  const { rows, games: playerGames } = itemRows(matches);
  panel.append(section("装备", methodLink("winrate-heroes"),
    sortableTable("items", [
      { key: "name", label: "装备", value: (row) => item(row.key).name, render: (row) => itemLabel(row.key) },
      { key: "count", label: "出装人次", value: (row) => row.count, align: "num" },
      { key: "share", label: "出装率", value: (row) => row.count, render: (row) => percent(row.count, playerGames), align: "num" },
      { key: "record", label: "胜负", value: (row) => row.wins - (row.count - row.wins), render: (row) => record(row.wins, row.count), align: "num" },
      { key: "rate", label: "胜率", value: (row) => smoothed(row.wins, row.count), render: (row) => rate(row.wins, row.count), align: "num" },
      { key: "time", label: "平均首购", value: (row) => (row.times.length ? average(row.times) : Infinity), render: (row) => (row.times.length ? minutes(average(row.times)) : "—"), align: "num" },
      { key: "heroes", label: "常用英雄", sortable: false, value: () => 0, render: (row) =>
        el("span", { class: "hero-row" }, [...row.heroes.entries()].sort((a, b) => b[1] - a[1]).slice(0, 3).map(([id]) => heroIcon(id))) },
    ], rows, "count")));
}
// ---------- 纪录墙 ----------

const RECORDS = [
  { label: "最高评分", value: (player) => player.score, format: (value) => `${Math.round(value)} 分` },
  { label: "最多击杀", value: (player) => player.k },
  { label: "最多助攻", value: (player) => player.a },
  { label: "最高 GPM", value: (player) => player.gpm },
  { label: "最高 XPM", value: (player) => player.xpm },
  { label: "最多正补", value: (player) => player.lh },
  { label: "最高英雄伤害", value: (player) => player.hd },
  { label: "最高建筑伤害", value: (player) => player.td },
  { label: "最高治疗", value: (player) => player.hh },
  { label: "最多插眼", value: (player) => (Number.isFinite(player.obs) ? player.obs + (player.sen ?? 0) : null) },
  { label: "最多堆野", value: (player) => player.stacks },
  { label: "最长控制", value: (player) => player.stuns, format: (value) => `${value} 秒` },
];

function recordWall(matches) {
  const cards = RECORDS.map((record) => {
    let best = null;
    for (const match of matches) {
      for (const player of match.players) {
        if (player.account_id && !isListed(player.account_id)) continue;
        const value = record.value(player);
        if (Number.isFinite(value) && value > 0 && (!best || value > best.value)) best = { value, match, player };
      }
    }
    if (!best) return null;
    return el("a", { class: "record-card", href: `${matchHref(best.match.match_id)}#p=${best.player.slot}`, title: "查看这一局的表现" },
      el("span", { class: "record-label" }, record.label),
      el("strong", {}, record.format ? record.format(best.value) : best.value.toLocaleString()),
      el("span", { class: "record-who" }, heroIcon(best.player.hero), best.player.account_id ? playerName(best.player.account_id) : "匿名"),
      el("small", {}, `${hero(best.player.hero).name} · ${formatDate(best.match.start_time)}`));
  });
  return section("纪录墙", "所选时间内的单场最佳，点击查看那场比赛。", el("div", { class: "record-grid" }, cards));
}

// ---------- 选手 ----------

function renderPlayers(panel, matches) {
  // Every league player is listed; the time range only filters their league games.
  const byPlayer = new Map(state.roster.map((accountId) => [accountId, []]));
  for (const match of matches) {
    for (const player of match.players) {
      if (!isListed(player.account_id)) continue;
      if (!byPlayer.has(player.account_id)) byPlayer.set(player.account_id, []);
      byPlayer.get(player.account_id).push({ match, player, won: won(match, player) });
    }
  }
  const roster = [...byPlayer.entries()].sort((a, b) =>
    b[1].length - a[1].length || playerName(a[0]).localeCompare(playerName(b[0]), "zh-CN"));
  panel.append(recordWall(matches));
  panel.append(section("选手", [`全部 ${roster.length} 名选手，含还没打过联赛的；只统计所选时间内的联赛比赛，各号位的 MMR 除外。`,
    methodLink("rating", "评分"), methodLink("titles", "能力与称号"), methodLink("mmr-position", "各号位的 MMR")]));
  const leagueDims = averageDims(matches.flatMap((match) => match.players));
  const range = rangeParams();
  const grid = el("div", { class: "player-grid" });
  for (const [accountId, games] of roster) {
    grid.append(el("article", { class: "player-card", id: `player-${accountId}` },
      el("a", { class: "player-card-head", href: playerHref(accountId, range) }, playerSummary(accountId, games, leagueDims))));
  }
  panel.append(grid);
}

// ---------- 页面 ----------

const TABS = ["matches", "heroes", "players"];
let tab = "matches";

function render() {
  const matches = visibleMatches();
  for (const button of document.querySelectorAll("[role=tab]")) {
    button.setAttribute("aria-selected", String(button.dataset.tab === tab));
  }
  for (const name of TABS) {
    const panel = document.querySelector(`#panel-${name}`);
    panel.hidden = name !== tab;
    if (name !== tab) continue;
    panel.replaceChildren();
    if (name === "matches") renderMatches(panel, matches);
    if (name === "heroes") renderHeroes(panel, matches);
    if (name === "players") renderPlayers(panel, matches);
  }
  document.querySelector("#statsStatus").textContent =
    `所选时间内 ${matches.length} 场 · 全部 ${state.matches.length} 场 · 时间为日本时间`;
}

// Old links opened a match or player card in place; they now go to its own page.
function redirectOldLink() {
  const params = new URLSearchParams(location.hash.slice(1));
  const match = Number(params.get("match"));
  const player = Number(params.get("player"));
  if (match) location.replace(matchHref(match));
  else if (player) location.replace(playerHref(player));
  else return false;
  return true;
}

function readTab() {
  const name = new URLSearchParams(location.hash.slice(1)).get("tab");
  tab = TABS.includes(name) ? name : "matches";
}

async function load() {
  if (redirectOldLink()) return;
  try {
    await loadData();
  } catch (error) {
    document.querySelector("#statsStatus").textContent = "数据读取失败，请稍后刷新。";
    console.error(error);
    return;
  }
  if (!state.matches.length) {
    document.querySelector("#statsStatus").textContent = "还没有可统计的比赛。";
    return;
  }
  readTab();
  state.rerender = render;
  for (const button of document.querySelectorAll("[role=tab]")) {
    button.addEventListener("click", () => {
      tab = button.dataset.tab;
      history.replaceState(null, "", `#${new URLSearchParams({ tab })}`);
      render();
    });
  }
  window.addEventListener("hashchange", () => {
    if (redirectOldLink()) return;
    readTab();
    render();
  });
  bindRange(render);
}

load();
