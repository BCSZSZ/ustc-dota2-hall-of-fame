// Data, scoring and components shared by the stats list, match and player pages.

import { estimateImp } from "./imp-model.js?v=4";
import { inactivePlayers, POSITION_NAMES, positionProfile, rateLeague } from "./matchmaker-model.js?v=13";
import { loadPlayerAliases, loadSharedMmr } from "./shared-mmr.js?v=4";

const DAY_SECONDS = 86400;
const MIN_RATE_GAMES = 5;

const state = {
  matches: [],
  names: {},
  heroes: {},
  items: {},
  min: 0,
  max: 0,
  from: 0,
  to: 0,
  sort: {},
  // Each league player's rating per position from recent public games (site/data/position-stats.json).
  ladder: new Map(),
  // Every league player, including those added before their first league match, except inactive ones.
  roster: [],
  // Players marked inactive (site/data/inactive_players.json): their games still count, but they are not listed.
  inactive: new Set(),
  // Each player's recent public games (site/data/position-stats.json), independent of the time range.
  publicStats: {},
  // Each page sets this so sortable tables can redraw it.
  rerender: () => {},
};

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "class") node.className = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : String(child));
  }
  return node;
}

const hero = (id) => state.heroes[id] || { name: `英雄 ${id}` };
const item = (key) => state.items[key] || { name: key };
const playerName = (id) => state.names[id] || `Account ${id}`;
const isRadiant = (player) => player.slot < 128;
const won = (match, player) => isRadiant(player) === match.radiant_win;
const minutes = (seconds) => `${Math.round(seconds / 60)}′`;

function picture(src, alt, className) {
  const image = el("img", { class: className, src, alt, title: alt, loading: "lazy" });
  image.addEventListener("error", () => image.replaceWith(el("span", { class: `${className} fallback`, title: alt }, alt.slice(0, 2))));
  return image;
}

const heroIcon = (id) => picture(`./img/heroes/${id}.webp`, hero(id).name, "hero-img");
const itemIcon = (key) => picture(`./img/items/${key}.webp`, item(key).name, "item-img");
const heroLabel = (id) => el("span", { class: "icon-label" }, heroIcon(id), hero(id).name);
const itemLabel = (key) => el("span", { class: "icon-label" }, itemIcon(key), item(key).name);
const matchHref = (id) => `./match.html?id=${id}`;
const playerHref = (id, range = null) => `./player.html?${new URLSearchParams({ id, ...(range || {}) })}`;
const isListed = (id) => Boolean(id) && !state.inactive.has(id);
// An inactive player's name stays in match scoreboards, without a link to the hidden player page.
const playerLink = (id) =>
  !id ? "匿名" : isListed(id) ? el("a", { href: playerHref(id), class: "player-link" }, playerName(id))
    : el("span", { class: "player-link" }, playerName(id));

function formatDate(seconds) {
  return new Intl.DateTimeFormat("zh-CN", {
    timeZone: "Asia/Tokyo", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false,
  }).format(new Date(seconds * 1000));
}

function formatDuration(seconds) {
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

function dateInput(seconds) {
  return new Date((seconds + 9 * 3600) * 1000).toISOString().slice(0, 10);
}

function record(wins, games) {
  return `${wins}胜${games - wins}负`;
}

function rate(wins, games) {
  return games >= MIN_RATE_GAMES ? `${Math.round((wins / games) * 100)}%` : "—";
}

const smoothed = (wins, games) => (wins + 1) / (games + 2);
const percent = (part, whole) => (whole ? `${Math.round((part / whole) * 100)}%` : "—");
const average = (values) => (values.length ? values.reduce((sum, value) => sum + value, 0) / values.length : 0);
const kda = (rows) => {
  if (!rows.length) return { text: "—", ratio: 0 };
  const kills = average(rows.map((row) => row.k ?? 0));
  const deaths = average(rows.map((row) => row.d ?? 0));
  const assists = average(rows.map((row) => row.a ?? 0));
  return { text: `${kills.toFixed(1)} / ${deaths.toFixed(1)} / ${assists.toFixed(1)}`, ratio: (kills + assists) / Math.max(1, deaths) };
};

function sortableTable(id, columns, rows, defaultKey) {
  const sort = state.sort[id] || { key: defaultKey, dir: -1 };
  const column = columns.find((entry) => entry.key === sort.key) || columns[0];
  const sorted = [...rows].sort((left, right) => {
    const a = column.value(left);
    const b = column.value(right);
    return (a > b ? 1 : a < b ? -1 : 0) * sort.dir;
  });
  const head = columns.map((entry) => {
    const active = entry.key === sort.key;
    const label = entry.label + (active ? (sort.dir < 0 ? " ▾" : " ▴") : "");
    if (entry.sortable === false) return el("th", { scope: "col" }, entry.label);
    return el(
      "th",
      { scope: "col", "aria-sort": active ? (sort.dir < 0 ? "descending" : "ascending") : null },
      el("button", {
        type: "button",
        class: "sort-button",
        onclick: () => {
          state.sort[id] = { key: entry.key, dir: active ? -sort.dir : -1 };
          state.rerender();
        },
      }, label),
    );
  });
  return el(
    "div", { class: "table-scroll" },
    el(
      "table", { class: "data-table" },
      el("thead", {}, el("tr", {}, head)),
      el("tbody", {}, sorted.map((row) =>
        el("tr", {}, columns.map((entry) => el("td", { class: entry.align || "" }, entry.render ? entry.render(row) : entry.value(row))))
      )),
    ),
  );
}

// "说明" link to a section of methods.html, which holds every method explanation the pages used to repeat.
const methodLink = (anchor, text = "说明") => el("a", { class: "method-link", href: `./methods.html#${anchor}` }, text);

function section(title, note, ...content) {
  return el("div", { class: "stats-section" }, el("h2", {}, title), note ? el("p", { class: "draft-meta" }, note) : null, content);
}

function statCard(label, value, sub) {
  return el("div", { class: "stat-card" }, el("span", {}, label), el("strong", {}, value), sub ? el("small", {}, sub) : null);
}

function visibleMatches() {
  return state.matches.filter((match) => match.start_time >= state.from && match.start_time <= state.to);
}

function playerRow(match, player) {
  return el("div", { class: `player-row${isMvp(match, player) ? " is-mvp" : ""}` },
    el("span", { class: "pr-hero" }, heroIcon(player.hero),
      player.pos ? el("i", { class: "pr-pos", title: `${player.pos} 号位` }, player.pos) : null),
    el("span", { class: "pr-who" },
      el("span", { class: "pr-name" }, playerLink(player.account_id)),
      el("span", { class: "pr-sub" }, hero(player.hero).name)),
    el("span", { class: "pr-kda", title: "击杀 / 死亡 / 助攻" },
      el("b", { class: "k" }, player.k ?? 0), "/", el("b", { class: "d" }, player.d ?? 0), "/", el("b", { class: "a" }, player.a ?? 0)),
    el("span", { class: "pr-score", title: scoreTip(player) }, gradeBadge(player), el("b", {}, scoreText(player.score))),
    el("span", { class: "pr-nw", title: `净值 ${(player.nw ?? 0).toLocaleString()} · GPM ${player.gpm ?? "—"}` },
      player.nw ? `${(player.nw / 1000).toFixed(1)}k` : "—"),
    el("span", { class: "pr-bottom" },
      el("span", { class: "pr-items" },
        Array.from({ length: 6 }, (_, slot) => (player.items[slot] ? itemIcon(player.items[slot]) : el("span", { class: "item-img empty" })))),
      aghanimsMarks(player),
      talentTree(player),
      el("span", { class: "pr-neutral" }, player.neutral ? itemIcon(player.neutral) : el("span", { class: "item-img empty" })),
      fittedTitles(player)));
}

// Aghanim's Scepter (top) and Shard (bottom) as in the game's scoreboard: blue when owned, grey otherwise.
function aghanimsMarks(player) {
  const scepter = Boolean(player.scepter || player.items?.includes("ultimate_scepter"));
  const shard = Boolean(player.shard);
  const mark = el("span", { class: "pr-aghs", title: `阿哈利姆神杖：${scepter ? "有" : "没有"}\n阿哈利姆魔晶：${shard ? "有" : "没有"}` });
  mark.innerHTML = `<svg viewBox="0 0 24 36" width="22" height="33" aria-hidden="true">
    <g class="${scepter ? "owned" : ""}">
      <ellipse cx="12" cy="6.5" rx="3.6" ry="4.8"/>
      <rect x="11" y="10" width="2" height="9" rx="1"/>
      <path d="M11.4 12.5C8 12.5 5.2 14.4 4.2 18.4 6.4 16.6 8.8 16.4 11 17.6Z"/>
      <path d="M12.6 12.5C16 12.5 18.8 14.4 19.8 18.4 17.6 16.6 15.2 16.4 13 17.6Z"/>
      <path d="M7.5 21.5C9.5 19.6 14.5 19.6 16.5 21.5L12 20.6Z"/>
    </g>
    <g class="${shard ? "owned" : ""}">
      <path d="M12 24.5C14.6 27.4 15.4 29.6 15.4 31 15.4 33 13.9 34.5 12 34.5S8.6 33 8.6 31C8.6 29.6 9.4 27.4 12 24.5Z"/>
      <ellipse cx="5.6" cy="28.4" rx="1.5" ry="2.6" transform="rotate(-40 5.6 28.4)"/>
      <ellipse cx="18.4" cy="28.4" rx="1.5" ry="2.6" transform="rotate(40 18.4 28.4)"/>
    </g></svg>`;
  return mark;
}

// The talent tree icon: levels 10 to 25 from the bottom, each tier's chosen side lit, the trunk lit up to the highest
// tier taken. Sides come from the collector (OpenDota lists each tier's right-hand talent first).
const TALENT_LEVELS = { 1: 10, 2: 15, 3: 20, 4: 25 };
function talentTree(player) {
  const picks = (player.talents || []).filter((pick) => pick.side);
  const lit = (tier, side) => picks.some((pick) => pick.tier === tier && (pick.side === side || pick.both));
  const y = (tier) => 27 - tier * 4.6;
  const top = Math.max(0, ...picks.map((pick) => pick.tier));
  const branches = [1, 2, 3, 4].map((tier) => ["L", "R"].map((side) => {
    const dx = side === "L" ? -1 : 1;
    return `<path class="${lit(tier, side) ? "lit" : ""}" d="M16 ${y(tier)}Q${16 + dx * 5} ${y(tier)} ${16 + dx * 8} ${y(tier) - 4}"/>`;
  }).join("")).join("");
  const tip = picks.length
    ? `天赋\n${picks.map((pick) => `${TALENT_LEVELS[pick.tier]} 级${pick.both ? "（两边都点了）" : `（${pick.side === "L" ? "左" : "右"}）`}：${pick.text ?? pick.id}`).join("\n")}`
    : "天赋：没有数据";
  const tree = el("span", { class: "pr-talents", title: tip });
  tree.innerHTML = `<svg viewBox="0 0 32 32" width="36" height="36" aria-hidden="true">
    <circle cx="16" cy="16" r="15" class="talent-disc"/>
    <path class="talent-trunk" d="M16 28V${y(4) - 2}"/>
    ${top ? `<path class="talent-trunk lit" d="M16 28V${y(top)}"/>` : ""}
    <g class="talent-branches">${branches}</g></svg>`;
  return tree;
}

// Titles in a box two lines high: chips that do not fit whole go into a "+N" chip whose tooltip lists them.
function fittedTitles(player) {
  const box = el("span", { class: "pr-titles" }, (player.titles || []).map((name) => titleChip(name, 0, player.titleNotes?.[name])));
  if (!player.titles?.length) return box;
  const more = el("span", { class: "title-chip title-more" });
  box.append(more);
  new ResizeObserver(() => fitTitles(box, more, player)).observe(box);
  return box;
}

function fitTitles(box, more, player) {
  const chips = [...box.children].filter((chip) => chip !== more);
  for (const chip of chips) chip.style.display = "";
  more.style.display = "none";
  if (!box.clientWidth) return;
  const fits = (chip) => chip.offsetTop + chip.offsetHeight <= box.clientHeight + 1 && chip.offsetLeft + chip.offsetWidth <= box.clientWidth + 1;
  let shown = chips.length;
  if (chips.every(fits)) return;
  more.style.display = "";
  while (shown > 0) {
    chips[--shown].style.display = "none";
    const rest = (player.titles || []).slice(shown);
    more.textContent = `+${rest.length}`;
    more.title = rest.map((name) => `【${name}】${player.titleNotes?.[name] ?? TITLE_TIPS[name]}`).join("\n");
    if (fits(more) && chips.slice(0, shown).every(fits)) return;
  }
}

function teamPanel(match, radiant) {
  const players = match.players.filter((player) => isRadiant(player) === radiant);
  const teamWon = radiant === match.radiant_win;
  const worth = players.reduce((sum, player) => sum + (player.nw ?? 0), 0);
  return el("div", { class: `team-panel ${radiant ? "radiant" : "dire"}${teamWon ? " won" : ""}` },
    el("div", { class: "team-head" },
      el("b", {}, radiant ? "天辉" : "夜魇"),
      el("span", { class: teamWon ? "result win" : "result" }, teamWon ? "胜" : "负"),
      el("small", {}, `击杀 ${radiant ? match.radiant_score : match.dire_score} · 总净值 ${(worth / 1000).toFixed(1)}k`)),
    el("div", { class: "team-cols", "aria-hidden": "true" },
      el("span", { class: "pr-hero" }, "英雄"), el("span", { class: "pr-who" }, "选手"), el("span", { class: "pr-kda" }, "K/D/A"),
      el("span", { class: "pr-score" }, "评分"), el("span", { class: "pr-nw" }, "净值")),
    players.map((player) => playerRow(match, player)));
}

// ---------- 综合评分 ----------

// Six 0-100 dimensions. Cores and supports read different stats on each axis, because
// in-house supports give up farm: compared with public players on the same hero they sit
// near the 30th percentile for gold, XP and last hits but near normal for assists and damage.
const DIMENSIONS = [
  { key: "econ", label: "经济/助攻", tip: "核心：GPM；辅助：每分钟助攻（OpenDota 同英雄百分位）" },
  { key: "farm", label: "正补/视野", tip: "核心：每分钟正补（OpenDota 同英雄百分位）；辅助：插眼数在联赛辅助中的百分位" },
  { key: "dmg", label: "输出", tip: "每分钟英雄伤害（OpenDota 同英雄百分位）" },
  { key: "push", label: "推进/控制", tip: "核心：建筑伤害（OpenDota 同英雄百分位）；辅助：控制时长在联赛辅助中的百分位" },
  { key: "surv", label: "生存", tip: "每分钟死亡，死得越少越高（OpenDota 同英雄百分位）" },
  { key: "kill", label: "击杀", tip: "每分钟击杀（OpenDota 同英雄百分位）" },
];
// IMP from STRATZ compares a player with others on the same hero and position in the match's
// rank bracket; 0 is an average game. The score, grades and MVP come from it; the six dimensions
// above only describe playing style. Matches STRATZ never scores use imp-model.js's estimate.
//
// The 0-100 score starts from a split normal CDF: 100·Φ(IMP / 20) at or above 0 and 100·Φ(IMP / 30)
// below. League IMP is close to normal around STRATZ's 0 (2026-11-30, 280 players: mean −6.5, SD 21.4,
// skew 0.19; RMS about 0 is 19.0 above and 24.4 below), so the upper half roughly reads as the share of
// same-bracket games an IMP beats; the wider lower half keeps poor games out of single digits. On top of that
// every score gets +10, tapering to nothing at the top so it never passes 100: below 0 the score is
// 10 + 100·Φ(IMP / 30) (10-60), from 0 up it is 60 + 80·(Φ(IMP / 20) − 0.5) (60-100).
// Grades are fixed score bands, which are fixed IMP cut-offs: S ≥ 92 (+24.93), A ≥ 80 (+13.10),
// B ≥ 60 (−0.38), C ≥ 40 (−16.17), on the rounded score.
const IMP_SD_ABOVE = 20;
const IMP_SD_BELOW = 30;
const IMP_TIP = "评分由 STRATZ IMP 换算：IMP 比较同段位、同英雄、同号位的玩家，0 为平均，对应 60 分；高于平均按标准差 20 的正态换算并逐渐逼近 100，低于平均按标准差 30 放缓扣分，最低约 10 分";
const SMVP_IMP = 30;
const GRADES = [["S", 92], ["A", 80], ["B", 60], ["C", 40], ["D", -Infinity]];

// Standard normal CDF (Abramowitz and Stegun 7.1.26, error below 1.5e-7).
function normalCdf(z) {
  const x = Math.abs(z) / Math.SQRT2;
  const t = 1 / (1 + 0.3275911 * x);
  const erf = 1 - t * (0.254829592 + t * (-0.284496736 + t * (1.421413741 + t * (-1.453152027 + t * 1.061405429)))) * Math.exp(-x * x);
  return z >= 0 ? (1 + erf) / 2 : (1 - erf) / 2;
}
function scoreOfImp(imp) {
  if (!Number.isFinite(imp)) return null;
  return imp < 0 ? 10 + 100 * normalCdf(imp / IMP_SD_BELOW) : 60 + 80 * (normalCdf(imp / IMP_SD_ABOVE) - 0.5);
}

const isSupport = (player) => player.pos === 4 || player.pos === 5;
const wardsOf = (player) => (Number.isFinite(player.obs) ? player.obs + (player.sen ?? 0) : null);
// Graded on the score as displayed, so a shown 92 is always S.
const gradeOf = (score) => (Number.isFinite(score) ? GRADES.find(([, floor]) => Math.round(score) >= floor)[0] : null);

function meanOf(values) {
  const list = values.filter(Number.isFinite);
  return list.length ? list.reduce((sum, value) => sum + value, 0) / list.length : null;
}

function percentileRank(value, sorted) {
  if (!Number.isFinite(value) || !sorted.length) return null;
  let below = 0;
  let equal = 0;
  for (const other of sorted) {
    if (other < value) below += 1;
    else if (other === value) equal += 1;
  }
  return Math.round(((below + equal / 2) / sorted.length) * 100);
}

function computeScores() {
  const players = state.matches.flatMap((match) => match.players);
  const supports = players.filter(isSupport);
  const sorted = (rows, pick) => rows.map(pick).filter(Number.isFinite).sort((a, b) => a - b);
  const pools = { wards: sorted(supports, wardsOf), stuns: sorted(supports, (player) => player.stuns) };
  for (const player of players) {
    const bm = player.bm;
    if (!bm) {
      player.dims = null;
      continue;
    }
    const support = isSupport(player);
    player.dims = {
      econ: support ? bm.apm : bm.gpm,
      farm: support ? percentileRank(wardsOf(player), pools.wards) : bm.lhm,
      dmg: bm.hdm,
      push: support ? percentileRank(player.stuns, pools.stuns) : bm.td,
      surv: bm.death,
      kill: bm.kpm,
    };
  }
  for (const player of players) {
    player.score = scoreOfImp(player.imp);
    player.grade = gradeOf(player.score);
  }
  for (const match of state.matches) {
    const winners = match.players.filter((player) => won(match, player) && Number.isFinite(player.imp));
    const best = winners.sort((a, b) => b.imp - a.imp)[0];
    match.mvp = best ? best.slot : null;
    match.smvp = Boolean(best && best.imp >= SMVP_IMP);
    // The lowest win chance the winners had, from STRATZ's per-minute Radiant win chance.
    const chances = match.win?.length ? match.win.map((chance) => (match.radiant_win ? chance : 100 - chance)) : null;
    match.comeback = chances && Math.min(...chances) <= COMEBACK_CHANCE ? Math.min(...chances) : null;
    match.loserPeak = chances ? 100 - Math.min(...chances) : null;
    assignTitles(match);
  }
  state.titleOrder = sortTitles(state.matches);
}

// ---------- 平均评分 ----------
// One game's score has a within-player SD of about 24, so a few games' mean is mostly luck. The home page
// sorts by the mean shrunk toward what the player's 基础 MMR predicts: k virtual games at
// prior = league mean + β·(基础 MMR − game-weighted league 基础 MMR). β is the weighted regression slope of
// players' mean score on 基础 MMR (2026-12-02); k = 10 was chosen by split-half prediction. fit_score_prior.mjs
// reruns the analysis (methods.html#rating-average).
const SCORE_PRIOR_GAMES = 10;
const SCORE_PER_MMR = 0.0038;

// appearances: [{ accountId, score }] in the chosen range; baseMmr(accountId) is a number or null.
// Returns accountId → { games, mean, prior, adjusted } for players with at least one score.
function averageScores(appearances, baseMmr) {
  const scored = appearances.filter((entry) => Number.isFinite(entry.score));
  const result = new Map();
  if (!scored.length) return result;
  const leagueMean = meanOf(scored.map((entry) => entry.score));
  const mmrMean = meanOf(scored.map((entry) => baseMmr(entry.accountId)));
  for (const { accountId, score } of scored) {
    const row = result.get(accountId) || { games: 0, total: 0 };
    row.games += 1;
    row.total += score;
    result.set(accountId, row);
  }
  for (const [accountId, { games, total }] of result) {
    const mmr = baseMmr(accountId);
    const prior = leagueMean + (Number.isFinite(mmr) && Number.isFinite(mmrMean) ? SCORE_PER_MMR * (mmr - mmrMean) : 0);
    result.set(accountId, { games, mean: total / games, prior, adjusted: (total + SCORE_PRIOR_GAMES * prior) / (games + SCORE_PRIOR_GAMES) });
  }
  return result;
}

const isMvp = (match, player) => match.mvp === player.slot;
const scoreText = (value) => (Number.isFinite(value) ? String(Math.round(value)) : "—");
const impText = (value) => (Number.isFinite(value) ? `${value > 0 ? "+" : ""}${Math.round(value)}` : "—");
const scoreTip = (player) => (!Number.isFinite(player.imp) ? "这场还没有 IMP"
  : player.impEstimated ? `估算 IMP ${impText(player.imp)}（STRATZ 没给这场 IMP，按本站模型估算） · ${IMP_TIP}`
    : `IMP ${impText(player.imp)} · ${IMP_TIP}`);
const gradeBadge = (player) => (player.grade
  ? el("span", { class: `grade grade-${player.grade}`, title: `评级 ${player.grade}：S ≥ 92，A ≥ 80，B ≥ 60，C ≥ 40，其余 D（约合 IMP +25、+14、0、−16）` }, player.grade)
  : null);
// A match is a comeback when the winners' win chance dropped to this percentage or lower.
const COMEBACK_CHANCE = 20;
const comebackTag = (match) => (match.comeback === null || match.comeback === undefined ? null
  : el("span", { class: "match-tag comeback", title: `胜方胜率曾跌到 ${match.comeback}%（STRATZ 每分钟胜率预测，≤ ${COMEBACK_CHANCE}% 算翻盘）` }, "翻盘"));
// Shown beside the duration when this match's IMP comes from the local model instead of STRATZ.
const ESTIMATE_BASIS = {
  minute: "按 STRATZ 逐分钟数据与同英雄同号位平均曲线的对比估算",
  basic: "STRATZ 也没有这场的逐分钟数据，只按赛后数据估算，误差较大",
};
const estimateTag = (match) => (match.impSource === "est"
  ? el("span", { class: "match-tag estimate", title: `STRATZ 没给这场 IMP（有凯的比赛一律不评），本场 IMP、评分、评级和 MVP 由本站模型估算：${ESTIMATE_BASIS[match.impModel]}；STRATZ 补上后改用真实 IMP` }, "估算")
  : null);

// ---------- 本局称号 ----------

const teamOf = (match, player) => match.players.filter((other) => isRadiant(other) === isRadiant(player));
const rankIn = (group, player, value) => 1 + group.filter((other) => value(other) > value(player)).length;
const damageShare = (match, player) => (player.hd ?? 0) / Math.max(1, teamOf(match, player).reduce((sum, other) => sum + (other.hd ?? 0), 0));
const killShare = (match, player) => ((player.k ?? 0) + (player.a ?? 0)) / Math.max(1, isRadiant(player) ? match.radiant_score : match.dire_score);
const topOf = (match, player, value, floor = 0) => (value(player) ?? -Infinity) > floor - 1e-9 && Number.isFinite(value(player)) &&
  rankIn(match.players.filter((other) => Number.isFinite(value(other))), player, value) === 1;
// Score thresholds use the score as displayed, like the grades.
const shownScore = (player) => (Number.isFinite(player.score) ? Math.round(player.score) : null);
const scoreRank = (match, player, lowest) => {
  const scored = teamOf(match, player).filter((other) => Number.isFinite(other.score));
  return scored.length && Number.isFinite(player.score) &&
    scored.every((other) => (lowest ? other.score >= player.score : other.score <= player.score));
};
const deadText = (seconds) => `${Math.floor(seconds / 60)}分${String(seconds % 60).padStart(2, "0")}秒`;
// Items that do not count as copying a teammate's build, because nearly every core buys them; their upgrades
// (Guardian Greaves, Sabatons, upgraded Blinks) do not count either.
const COMMON_ITEMS = new Set([
  "aghanims_shard", "ultimate_scepter", "blink", "black_king_bar", "phase_boots", "power_treads", "arcane_boots", "tranquil_boots",
  "travel_boots", "travel_boots_2", "boots_of_bearing", "guardian_greaves",
]);
// Every item an item is built from, through all recipe levels (names.json `parts`).
function partsOf(key, seen = new Set()) {
  for (const part of state.items[key]?.parts || []) {
    if (!seen.has(part)) partsOf(part, seen.add(part));
  }
  return seen;
}
// A player's finished items with purchase times: a component they later built into an upgrade counts as part of
// that upgrade, so Dragon Lance then Hurricane Pike is one item, Pike. Common items and their upgrades are left out.
function buildOf(player) {
  const built = Object.entries(player.built || {}).filter(([, time]) => Number.isFinite(time));
  const used = new Set(built.flatMap(([key]) => [...partsOf(key)]));
  return new Map(built.filter(([key]) => !used.has(key) && !COMMON_ITEMS.has(key) &&
    ![...partsOf(key)].some((part) => COMMON_ITEMS.has(part))));
}
// The teammate whose items this player bought most of after them, and those items.
function copiedBuild(match, player) {
  const mine = buildOf(player);
  let best = { from: null, items: [] };
  for (const other of teamOf(match, player)) {
    if (other === player) continue;
    const theirs = buildOf(other);
    const items = [...mine].filter(([key, time]) => theirs.get(key) < time).map(([key]) => key);
    if (items.length > best.items.length) best = { from: other, items };
  }
  return best;
}
const teamTowerDamage = (match, player) => teamOf(match, player).reduce((sum, other) => sum + (other.td ?? 0), 0);

// Tiers in display and grouping order. The MVP and each "best in the match" title go to one player per match;
// position and other titles go to everyone who qualifies.
const TITLE_TIERS = [["mvp", "MVP"], ["position", "号位差评"], ["other", "其他"], ["best", "数据最值"]];
// Each position's roast: that position scored below the threshold (thresholds keep each at roughly 5–8 per 30 matches).
const POSITION_ROASTS = [
  { pos: 1, name: "钢丝C", below: 20, tip: "1 号位，评分低于 20（鲷哥的梗）" },
  { pos: 2, name: "影魔已经不适合这个版本了", below: 21, tip: "2 号位，评分低于 21（解说单车放话“影魔已经不适合这个版本了”，随后被影魔单杀）" },
  { pos: 3, name: "李斯", below: 24, tip: "3 号位，评分低于 24" },
  { pos: 4, name: "植物性神经紊乱", below: 22, tip: "4 号位，评分低于 22（Fy 的梗）" },
  { pos: 5, name: "gsja", below: 25, tip: "5 号位，评分低于 25" },
];
// kind: honor gold (a good game), stat blue (best in the match), roast red (a bad or a funny game).
// `value` is the number behind the title, kept per game so the player card can show the record.
const TITLES = [
  { name: "SMVP", tier: "mvp", kind: "honor", tip: "胜方 IMP 最高，且达到 +30（评分约 95）" },
  { name: "MVP", tier: "mvp", kind: "honor", tip: "胜方评分最高的人" },
  { name: "带队翻盘", tier: "mvp", kind: "honor", tip: "翻盘局（胜方胜率曾跌到 20% 及以下）的 MVP，替代 MVP / SMVP 显示" },
  { name: "就是干", tier: "best", kind: "stat", tip: "全场英雄伤害第一", test: (m, p) => topOf(m, p, (o) => o.hd), pick: (m, p) => p.hd },
  { name: "壕", tier: "best", kind: "stat", tip: "全场净值第一", test: (m, p) => topOf(m, p, (o) => o.nw), pick: (m, p) => p.nw },
  { name: "肉", tier: "best", kind: "stat", tip: "全场承受英雄伤害第一", test: (m, p) => topOf(m, p, (o) => o.taken, 1), pick: (m, p) => p.taken },
  { name: "捆绑王", tier: "best", kind: "stat", tip: "全场控制时长第一", test: (m, p) => topOf(m, p, (o) => o.stuns, 0.1), pick: (m, p) => p.stuns },
  { name: "眼", tier: "best", kind: "stat", tip: "全场插眼最多", test: (m, p) => topOf(m, p, wardsOf, 1), pick: (m, p) => wardsOf(p) },
  { name: "没赢过", tier: "best", kind: "stat", tip: "全场建筑伤害第一，且不少于 5000", test: (m, p) => topOf(m, p, (o) => o.td, 5000), pick: (m, p) => p.td },
  { name: "人形泉水", tier: "best", kind: "stat", tip: "全场治疗第一，且不少于 3000", test: (m, p) => topOf(m, p, (o) => o.hh, 3000), pick: (m, p) => p.hh },
  { name: "一血", tier: "best", kind: "stat", tip: "拿下一血", test: (m, p) => p.fb === 1, pick: () => 0 },
  ...POSITION_ROASTS.map(({ pos, name, below, tip }) => ({ name, tier: "position", kind: "roast", tip,
    test: (m, p) => p.pos === pos && shownScore(p) !== null && shownScore(p) < below, note: (m, p) => `评分 ${shownScore(p)}` })),
  { name: "剑心犹在", kind: "honor", tip: "输方评分最高的人，评分 ≥ 70（TI14 决赛 Ame 的剑圣空血买活冲向美杜莎）",
    test: (m, p) => !won(m, p) && shownScore(p) >= 70 && scoreRank(m, p, false), note: (m, p) => `评分 ${shownScore(p)}` },
  { name: "暴走", kind: "honor", tip: "一波收下 4 个及以上人头", test: (m, p) => p.multi >= 4, value: (m, p) => p.multi, format: (v) => `一波 ${v} 杀` },
  { name: "超神", kind: "honor", tip: "最高连杀达到 10", test: (m, p) => p.streak >= 10, value: (m, p) => p.streak, format: (v) => `连杀 ${v}` },
  { name: "抢盾", kind: "honor", tip: "从对面手里抢走了不朽之守护", test: (m, p) => p.aegis_stolen >= 1 },
  { name: "稳", kind: "honor", tip: "死亡不超过 1 次，且击杀 + 助攻至少 25", test: (m, p) => p.d <= 1 && p.k + p.a >= 25,
    value: (m, p) => p.k + p.a, format: (v) => `参与 ${v} 杀` },
  { name: "监斩官", kind: "honor", tip: "击杀 + 助攻至少 30，其中助攻占 80% 以上：人都在场，刀不是自己动的",
    test: (m, p) => p.k + p.a >= 30 && p.a / (p.k + p.a) >= 0.8, note: (m, p) => `参与 ${p.k + p.a} 杀，亲手只砍了 ${p.k} 个` },
  { name: "我没K", kind: "roast", tip: "4、5 号位，击杀至少 10", test: (m, p) => p.pos >= 4 && p.k >= 10, value: (m, p) => p.k, format: (v) => `${v} 杀` },
  { name: "旗木卡卡西", kind: "roast", tip: "和同一个队友撞了至少 3 件大件，而且都是队友先出的（A 杖、魔晶、跳刀、BKB、鞋及它们的升级不算；先出下位后合成上位，两件算一件）",
    test: (m, p) => copiedBuild(m, p).items.length >= 3,
    note: (m, p) => { const { from, items } = copiedBuild(m, p); return `照抄 ${from.pos ?? "?"} 号位：${items.map((key) => item(key).name).join("、")}`; } },
  { name: "打心底里佩服", kind: "roast", tip: "赢了的 1 号位，输出不到本队 20%，参与击杀不到 50%", test: (m, p) => won(m, p) && p.pos === 1 &&
    damageShare(m, p) < 0.2 && killShare(m, p) < 0.5 },
  { name: "刷了送", kind: "roast", tip: "输了的 2、3 号位，经济本队前二，却死了 8 次以上", test: (m, p) => !won(m, p) && (p.pos === 2 || p.pos === 3) &&
    rankIn(teamOf(m, p), p, (o) => o.nw ?? 0) <= 2 && p.d >= 8 },
  { name: "我的", kind: "roast", tip: "我的我的：本队胜率曾到 80% 以上却输了（没有胜率数据时看经济曾领先 4000 以上），本人是本队死得最多的", test: (m, p) => !won(m, p) &&
    (m.loserPeak !== null && m.loserPeak !== undefined ? m.loserPeak >= 80 : (m.max_lead?.[isRadiant(p) ? "radiant" : "dire"] ?? 0) >= 4000) &&
    rankIn(teamOf(m, p), p, (o) => o.d ?? 0) === 1 },
  { name: "浪", kind: "roast", tip: "击杀至少 10 次，死亡也至少 10 次", test: (m, p) => p.d >= 10 && p.k >= 10, note: (m, p) => `${p.k} 杀 ${p.d} 死` },
  { name: "僵", kind: "roast", tip: "团战参与率不到 40%，输出也不到本队 12%", test: (m, p) => Number.isFinite(p.tf) && p.tf < 0.4 && damageShare(m, p) < 0.12 },
  { name: "躺", kind: "roast", tip: "赢方评分最低的人，评分低于 35", test: (m, p) => won(m, p) && shownScore(p) < 35 && scoreRank(m, p, true),
    note: (m, p) => `评分 ${shownScore(p)}` },
  { name: "常回家看看", kind: "roast", tip: "全场死得最多，且至少 15 次", test: (m, p) => p.d >= 15 && topOf(m, p, (o) => o.d),
    value: (m, p) => p.d, format: (v) => `单局死亡 ${v} 次` },
  { name: "人形沙包", kind: "roast", tip: "0 击杀，死亡至少 7 次", test: (m, p) => p.k === 0 && p.d >= 7, value: (m, p) => p.d, format: (v) => `0 杀 ${v} 死` },
  { name: "爱护公物", kind: "roast", tip: "1–3 号位，自己整局建筑伤害为 0，本队建筑伤害却有 3000 以上",
    test: (m, p) => p.pos >= 1 && p.pos <= 3 && p.td === 0 && teamTowerDamage(m, p) >= 3000, note: (m, p) => `本队建筑伤害 ${teamTowerDamage(m, p).toLocaleString()}，自己 0` },
  { name: "惬意蹲坑汉", kind: "roast", tip: "阵亡总时长全场最长，且至少 8 分钟", test: (m, p) => p.dead >= 480 && topOf(m, p, (o) => o.dead),
    value: (m, p) => p.dead, format: (v) => `死亡时间累计 ${deadText(v)}` },
  { name: "散财童子", kind: "roast", tip: "因死亡掉的钱全场最多，且至少 3000", test: (m, p) => p.gold_lost >= 3000 && topOf(m, p, (o) => o.gold_lost),
    value: (m, p) => p.gold_lost, format: (v) => `死亡掉钱 ${v.toLocaleString()}` },
  { name: "落地成盒", kind: "roast", tip: "复活后 15 秒内（含买活）又死，至少 2 次", test: (m, p) => p.quick >= 2,
    value: (m, p) => p.quick, format: (v) => `复活后 15 秒内又死 ${v} 次` },
];
const TITLE_BY_NAME = new Map(TITLES.map((title) => [title.name, { tier: "other", ...title }]));
const COLOR_ORDER = { honor: 0, roast: 1, stat: 2 };

// Each player's titles, MVP first; the per-game number behind a title goes to titleNotes and titleValues.
function assignTitles(match) {
  for (const player of match.players) Object.assign(player, { titles: [], titleNotes: {}, titleValues: {} });
  const give = (player, title) => {
    player.titles.push(title.name);
    const value = title.value?.(match, player);
    if (Number.isFinite(value)) player.titleValues[title.name] = value;
    const note = title.note?.(match, player) ?? (Number.isFinite(value) ? title.format(value) : null);
    if (note) player.titleNotes[title.name] = note;
  };
  const mvp = match.players.find((player) => isMvp(match, player));
  if (mvp) {
    give(mvp, TITLE_BY_NAME.get(match.comeback !== null && match.comeback !== undefined ? "带队翻盘" : match.smvp ? "SMVP" : "MVP"));
    if (match.comeback !== null && match.comeback !== undefined) {
      mvp.titleNotes.带队翻盘 = `胜方胜率曾跌到 ${match.comeback}%${match.smvp ? "，IMP 达到 SMVP 标准" : ""}`;
    }
  }
  for (const title of TITLE_BY_NAME.values()) {
    if (!title.test) continue;
    const qualified = match.players.filter((player) => title.test(match, player));
    if (title.tier === "best") {
      const winner = qualified.sort((a, b) => title.pick(match, b) - title.pick(match, a))[0];
      if (winner) give(winner, title);
    } else {
      for (const player of qualified) give(player, title);
    }
  }
}

// Shown order: MVP, position roasts, other titles (gold, then red), then "best in the match"; rarer first within each.
function sortTitles(matches) {
  const awarded = new Map();
  for (const name of matches.flatMap((match) => match.players.flatMap((player) => player.titles))) awarded.set(name, (awarded.get(name) || 0) + 1);
  const tierOf = (name) => TITLE_TIERS.findIndex(([tier]) => tier === TITLE_BY_NAME.get(name).tier);
  const order = (a, b) => tierOf(a) - tierOf(b) || COLOR_ORDER[TITLE_BY_NAME.get(a).kind] - COLOR_ORDER[TITLE_BY_NAME.get(b).kind] ||
    awarded.get(a) - awarded.get(b);
  for (const player of matches.flatMap((match) => match.players)) player.titles.sort(order);
  return order;
}

const TITLE_TIPS = Object.fromEntries(TITLES.map(({ name, tip }) => [name, tip]));
const titleChip = (name, count = 0, note = null) => el("span", {
  class: `title-chip ${TITLE_BY_NAME.get(name)?.kind || "stat"}${TITLE_BY_NAME.get(name)?.tier === "mvp" ? " mvp" : ""}`,
  title: `【${name}】${TITLE_TIPS[name]}${note ? `\n${note}` : ""}`,
}, count ? `${name} ×${count}` : name);
// One game's titles in a table cell: the first five, then a "+N" chip whose tooltip lists the rest.
const TITLES_SHOWN = 5;
function titleChips(player) {
  const names = player.titles || [];
  const chips = names.slice(0, TITLES_SHOWN).map((name) => titleChip(name, 0, player.titleNotes?.[name]));
  const rest = names.slice(TITLES_SHOWN);
  return rest.length ? [...chips, el("span", {
    class: "title-chip title-more", title: rest.map((name) => `【${name}】${player.titleNotes?.[name] ?? TITLE_TIPS[name]}`).join("\n"),
  }, `+${rest.length}`)] : chips;
}

function averageDims(players) {
  return Object.fromEntries(DIMENSIONS.map(({ key }) => [key, meanOf(players.map((player) => player.dims?.[key]))]));
}

function radar(values, { size = 132, compare = null } = {}) {
  const center = size / 2;
  const radius = size / 2 - 20;
  const point = (index, value) => {
    const angle = -Math.PI / 2 + (index * 2 * Math.PI) / DIMENSIONS.length;
    const length = (radius * Math.max(0, Math.min(100, value ?? 0))) / 100;
    return [center + length * Math.cos(angle), center + length * Math.sin(angle)];
  };
  const shape = (data) => DIMENSIONS.map(({ key }, index) => point(index, data[key]).map((n) => n.toFixed(1)).join(",")).join(" ");
  const rings = [25, 50, 75, 100].map((level) =>
    `<polygon points="${DIMENSIONS.map((_, index) => point(index, level).join(",")).join(" ")}" class="ring"/>`).join("");
  const labels = DIMENSIONS.map(({ label }, index) => {
    const [x, y] = point(index, 128);
    return `<text x="${x.toFixed(1)}" y="${(y + 4).toFixed(1)}" text-anchor="middle">${label}</text>`;
  }).join("");
  const figure = el("span", { class: "radar" });
  figure.innerHTML = `<svg viewBox="0 0 ${size} ${size}" width="${size}" height="${size}" role="img" aria-label="六项能力百分位">
    ${rings}${compare ? `<polygon points="${shape(compare)}" class="compare"/>` : ""}<polygon points="${shape(values)}" class="value"/>${labels}</svg>`;
  return figure;
}

// The MVP label a match shows: a comeback's MVP is shown as 带队翻盘 instead.
const mvpName = (match) => (match.comeback !== null && match.comeback !== undefined ? "带队翻盘" : match.smvp ? "SMVP" : "MVP");
const mvpBadge = (match) => el("span", { class: "mvp", title: TITLE_TIPS[mvpName(match)] }, mvpName(match));

// ---------- 选手 ----------

const LANE_ROLES = { 1: "优势路", 2: "中路", 3: "劣势路" };
const LANE_TEXT = { W: "优", D: "均", L: "劣" };

function winText(wins, games) {
  return games ? `${Math.round((wins / games) * 100)}%` : "—";
}

function laneSummary(games) {
  const rated = games.filter((game) => game.player.lane);
  const count = (result) => rated.filter((game) => game.player.lane === result).length;
  return { rated: rated.length, win: count("W"), draw: count("D"), loss: count("L") };
}

function averageOf(rows, key) {
  const values = rows.map((row) => row[key]).filter((value) => Number.isFinite(value));
  return values.length ? average(values) : null;
}

const rounded = (value) => (value === null ? "—" : Math.round(value).toLocaleString());

const LADDER_NOTES = { main: "最常打", rare: "少打" };

function ladderChip(player, slot) {
  if (!slot) return el("span", {});
  const record = `近 ${player.positionGames} 场常规比赛（${player.positionSince} 起）打了 ${slot.games} 场 ${slot.position} 号位，胜 ${slot.wins} 场`;
  const basis = slot.rare ? `少于 10 场，按 MMR ${rounded(player.rating)} − 500 计`
    : `MMR ${rounded(player.rating)}，号位修正 ${slot.delta >= 0 ? "+" : "−"}${rounded(Math.abs(slot.delta))}`;
  return el("span", { class: `pos-chip ${slot.tag}`, title: `${slot.position} 号位 MMR：${record}；${basis}` },
    el("small", {}, "MMR"), el("strong", {}, rounded(slot.rating)), el("em", {}, LADDER_NOTES[slot.tag] ?? `${slot.games} 场`));
}

function positionChart(games, accountId) {
  const player = state.ladder.get(accountId);
  const profile = positionProfile(player);
  const rows = [1, 2, 3, 4, 5].map((pos) => {
    const list = games.filter((game) => game.player.pos === pos);
    const heroes = new Map();
    for (const game of list) {
      const row = heroes.get(game.player.hero) || { id: game.player.hero, games: 0, wins: 0 };
      row.games += 1;
      row.wins += game.won ? 1 : 0;
      heroes.set(row.id, row);
    }
    const top = [...heroes.values()].sort((a, b) => b.games - a.games || b.wins - a.wins).slice(0, 3);
    return { pos, games: list.length, wins: list.filter((game) => game.won).length, top };
  });
  const peak = Math.max(1, ...rows.map((row) => row.games));
  return el("div", { class: `pc-positions${profile ? " with-ladder" : ""}` }, rows.map((row) =>
    el("div", { class: `pc-position${row.games ? "" : " empty"}` },
      profile ? ladderChip(player, profile[row.pos - 1]) : null,
      el("span", { class: "pc-count" }, row.games ? `${row.games} 场` : ""),
      el("span", { class: "pc-track" },
        el("span", { class: "pc-bar", style: `height:${(row.games / peak) * 100}%` },
          el("i", { style: `height:${row.games ? (row.wins / row.games) * 100 : 0}%` }))),
      el("span", { class: "pc-label" }, `${row.pos} 号位`),
      el("span", { class: `pc-rate${row.games && row.games < MIN_RATE_GAMES ? " small-sample" : ""}`, title: row.games ? record(row.wins, row.games) : "" },
        row.games ? winText(row.wins, row.games) : "—"),
      el("span", { class: "pc-heroes" }, row.top.map((entry) =>
        el("span", { class: "pc-hero", title: `${hero(entry.id).name} ${record(entry.wins, entry.games)}` },
          heroIcon(entry.id), el("small", {}, `${entry.wins}-${entry.games - entry.wins}`)))))));
}

function dimensionBars(dims, leagueDims) {
  return el("div", { class: "pc-dims" }, DIMENSIONS.map(({ key, label }) =>
    el("div", { class: "pc-dim" },
      el("span", { class: "pc-dim-label", title: DIMENSIONS.find((dim) => dim.key === key).tip }, label),
      el("span", { class: "dim-bar" },
        el("i", { style: `width:${dims[key] ?? 0}%` }),
        Number.isFinite(leagueDims[key]) ? el("b", { style: `left:${leagueDims[key]}%`, title: `联赛平均 ${scoreText(leagueDims[key])}` }) : null),
      el("span", { class: "num" }, scoreText(dims[key])))));
}

// ---------- 选手卡片头部（列表和选手页共用） ----------

// Every title the player has earned, totalled over the selected matches, one row per group; a title with a
// number behind it also shows the player's best game for it.
const STRIP_GROUPS = [["MVP", ["mvp"]], ["数据", ["best"]], ["表现", ["position", "other"]]];
function titleStrip(counts, games, best = new Map()) {
  const total = [...counts.values()].reduce((sum, count) => sum + count, 0);
  const rows = STRIP_GROUPS.map(([label, tiers]) => {
    const entries = [...counts.entries()].filter(([name]) => tiers.includes(TITLE_BY_NAME.get(name)?.tier))
      .sort((a, b) => b[1] - a[1] || state.titleOrder(a[0], b[0]));
    return entries.length ? el("div", { class: "pc-title-group" },
      el("b", {}, label), el("span", { class: "pc-title-chips" }, entries.map(([name, count]) => titleChip(name, count,
        best.has(name) ? `最多一局：${TITLE_BY_NAME.get(name).format(best.get(name))}` : null)))) : null;
  });
  return el("div", { class: "pc-title-strip" },
    el("span", { class: "pc-title-total" }, el("strong", {}, total), `个称号 · ${games} 场`),
    total ? rows : el("span", { class: "pc-title-empty" }, "还没有称号"));
}

function gamesOf(accountId, matches) {
  return matches.flatMap((match) => match.players
    .filter((player) => player.account_id === accountId)
    .map((player) => ({ match, player, won: won(match, player) })));
}

function playerSummary(accountId, games, leagueDims) {
  const wins = games.filter((game) => game.won).length;
  const mine = games.map((game) => game.player);
  const scored = mine.filter((player) => Number.isFinite(player.score));
  const titleCounts = new Map();
  const titleBest = new Map();
  for (const player of mine) {
    for (const name of player.titles || []) titleCounts.set(name, (titleCounts.get(name) || 0) + 1);
    for (const [name, value] of Object.entries(player.titleValues || {})) titleBest.set(name, Math.max(titleBest.get(name) ?? -Infinity, value));
  }
  const mean = meanOf(scored.map((player) => player.score));
  const lanes = laneSummary(games);
  const dims = averageDims(mine);
  const main = positionProfile(state.ladder.get(accountId))?.filter((slot) => slot.tag === "main") ?? [];
  return [
    el("span", { class: "pc-identity" },
      el("strong", { class: "pc-name" }, playerName(accountId)),
      main.length ? el("span", { class: "pc-main-positions" }, main.map((slot) =>
        el("span", { class: "pos-tag", title: `近期常规比赛打得最多的号位（${slot.games} 场）` }, `主打 ${slot.position} 号位 ${POSITION_NAMES[slot.position]}`))) : null,
      el("span", { class: "pc-record" }, `${record(wins, games.length)} · ${winText(wins, games.length)}`),
      el("span", { class: "pc-score" },
        el("strong", { class: scored.length < MIN_RATE_GAMES ? "small-sample" : "", title: IMP_TIP }, scoreText(mean)),
        el("span", {}, "场均评分 ", gradeBadge({ grade: gradeOf(mean) }), el("br"),
          `IMP 均值 ${impText(meanOf(scored.map((player) => player.imp)))}`)),
      el("span", { class: "pc-meta" }, `K/D/A ${kda(mine).text}`),
      el("span", { class: "pc-meta" }, `GPM ${rounded(averageOf(mine, "gpm"))} · 线优 ${lanes.rated ? winText(lanes.win, lanes.rated) : "—"}`)),
    radar(dims, { size: 150, compare: leagueDims }),
    dimensionBars(dims, leagueDims),
    positionChart(games, accountId),
    titleStrip(titleCounts, mine.length, titleBest),
  ];
}

// Heroes from each position's pool in the past year's normal games (ranked or not); null without that data.
function publicHeroPool(accountId) {
  const stats = state.publicStats[accountId];
  if (!stats?.pool) return null;
  const heroes = new Map();
  for (const [position, rows] of Object.entries(stats.pool)) {
    for (const [id, games, wins] of rows) {
      const row = heroes.get(id) || { id, games: 0, wins: 0, positions: [] };
      row.games += games;
      row.wins += wins;
      row.positions.push([Number(position), games]);
      heroes.set(id, row);
    }
  }
  if (!heroes.size) return null;
  const [total] = stats.pool_games || [0];
  return section("常规比赛英雄池", `近一年的全部常规比赛共 ${total} 场：天梯和非天梯的全英雄选择、队长模式、随机征召、单一征召、队长征召，10 分钟以上，不含快速模式等娱乐模式。列出每个号位打得最多的 10 个英雄，不随上面的时间范围变化。号位优先取 STRATZ，没有时按 OpenDota 的分路和补刀推断。`,
    sortableTable("publicHeroes", [
      { key: "name", label: "英雄", value: (row) => hero(row.id).name, render: (row) => heroLabel(row.id) },
      { key: "games", label: "场次", value: (row) => row.games, align: "num" },
      { key: "record", label: "胜负", value: (row) => row.wins - (row.games - row.wins), render: (row) => record(row.wins, row.games), align: "num" },
      { key: "rate", label: "胜率", value: (row) => smoothed(row.wins, row.games), render: (row) => rate(row.wins, row.games), align: "num" },
      { key: "positions", label: "号位", sortable: false, value: () => 0,
        render: (row) => row.positions.sort((a, b) => b[1] - a[1]).map(([position, games]) => `${position} 号位 ${games}`).join(" · ") },
    ], [...heroes.values()], "games"));
}

// ---------- 数据与时间范围 ----------

async function loadData() {
  const read = (path) => fetch(path).then((response) => {
    if (!response.ok) throw new Error(`${path} HTTP ${response.status}`);
    return response.json();
  });
  let steamNames = null;
  let latestAliases = null;
  // Aliases the shared service changed after the page was drawn with remembered ones.
  const onAliases = (aliases) => {
    latestAliases = aliases;
    if (!steamNames) return;
    state.names = { ...steamNames, ...aliases };
    state.rerender();
  };
  const [summaries, names, league, aliases, stratz, positions, positionStats] = await Promise.all([
    read("./data/matches.json"), read("./data/names.json"), read("./data/league.json"), loadPlayerAliases(onAliases),
    read("./data/stratz.json").catch(() => ({})),
    // Positions corrected after the replay parse (junglers) or by hand replace OpenDota's estimate everywhere.
    read("./data/positions.json").catch(() => ({})),
    read("./data/position-stats.json").catch(() => null),
  ]);
  // Position ratings start from medal estimates and redraw once the shared manual MMRs arrive.
  const rateLadder = (manual) => {
    state.ladder = new Map(rateLeague(league, manual, positionStats).map((player) => [player.accountId, player]));
  };
  rateLadder({});
  loadSharedMmr().then((shared) => {
    rateLadder(shared.ratings);
    state.rerender();
  }, (error) => console.error("Could not read shared MMR", error));
  state.heroes = names.heroes || {};
  state.items = names.items || {};
  steamNames = {};
  for (const match of league.matches || []) {
    for (const player of match.players || []) {
      if (player.account_id && player.personaname) steamNames[player.account_id] = player.personaname;
    }
  }
  Object.assign(steamNames, league.player_names || {});
  state.names = { ...steamNames, ...(latestAliases ?? aliases) };
  state.matches = summaries.matches || [];
  state.publicStats = positionStats?.players || {};
  state.inactive = inactivePlayers(league);
  state.roster = [...new Set([
    ...(league.player_groups?.core || []), ...(league.roster_additions || []),
    ...state.matches.flatMap((match) => match.players.map((player) => player.account_id)),
  ])].filter((accountId) => Number.isSafeInteger(accountId) && accountId > 0 && !state.inactive.has(accountId));
  for (const match of state.matches) {
    for (const player of match.players) {
      const fixed = positions[match.match_id]?.[player.slot];
      if (fixed) Object.assign(player, { pos: fixed.pos, pos_source: fixed.source });
    }
  }
  // STRATZ never scores some matches (any with Kez); those use the local estimate from fit_imp.py, whose
  // model file is only fetched when such a match exists.
  const impModel = state.matches.some((match) => !stratz.matches?.[match.match_id]?.imp)
    ? await read("./data/imp-model.json").catch(() => null) : null;
  for (const match of state.matches) {
    const extra = stratz.matches?.[match.match_id];
    match.rank = extra?.rank ?? null;
    match.win = extra?.win || null;
    const estimate = extra?.imp ? null : estimateImp(impModel, match, stratz.minute?.[match.match_id]);
    match.impSource = extra?.imp ? "stratz" : estimate ? "est" : null;
    match.impModel = estimate?.model ?? null;
    for (const player of match.players) {
      player.imp = extra?.imp?.[player.slot] ?? estimate?.imp[player.slot] ?? null;
      player.impEstimated = match.impSource === "est";
    }
  }
  computeScores();
  if (state.matches.length) {
    state.min = Math.min(...state.matches.map((match) => match.start_time));
    state.max = Math.max(...state.matches.map((match) => match.start_time + match.duration));
  }
}

const dateToSeconds = (value, endOfDay) => Date.parse(`${value}T00:00:00+09:00`) / 1000 + (endOfDay ? DAY_SECONDS - 1 : 0);

// The current range as page parameters, or null when it covers every match.
function rangeParams() {
  if (state.from <= state.min && state.to >= state.max) return null;
  return { from: dateInput(state.from), to: dateInput(state.to) };
}

// Wires the quick-range buttons and date inputs; `initial` may carry from/to dates from the URL.
function bindRange(onChange, initial = {}) {
  const buttons = [...document.querySelectorAll("#quickRanges button")];
  const set = (from, to, active) => {
    state.from = from;
    state.to = to;
    document.querySelector("#fromDate").value = dateInput(from);
    document.querySelector("#toDate").value = dateInput(to);
    for (const button of buttons) button.classList.toggle("active", button === active);
    onChange();
  };
  for (const button of buttons) {
    button.addEventListener("click", () => {
      const days = Number(button.dataset.days);
      set(days ? Math.max(state.min, state.max - days * DAY_SECONDS) : state.min, state.max, button);
    });
  }
  for (const input of [document.querySelector("#fromDate"), document.querySelector("#toDate")]) {
    input.addEventListener("change", () => {
      const from = dateToSeconds(document.querySelector("#fromDate").value, false);
      const to = dateToSeconds(document.querySelector("#toDate").value, true);
      if (Number.isFinite(from) && Number.isFinite(to) && from <= to) set(from, to, null);
    });
  }
  const from = initial.from ? dateToSeconds(initial.from, false) : NaN;
  const to = initial.to ? dateToSeconds(initial.to, true) : NaN;
  if (Number.isFinite(from) && Number.isFinite(to) && from <= to) set(from, to, null);
  else set(state.min, state.max, buttons.find((button) => button.dataset.days === "0"));
}

export {
  DAY_SECONDS, MIN_RATE_GAMES, DIMENSIONS, LANE_ROLES, LANE_TEXT, IMP_TIP, TITLES,
  state, el, hero, item, playerName, isRadiant, won, minutes, picture, heroIcon, itemIcon, heroLabel, itemLabel,
  matchHref, playerHref, playerLink, isListed, formatDate, formatDuration, dateInput, record, rate, smoothed, percent, average,
  kda, sortableTable, section, methodLink, averageScores, statCard, visibleMatches, playerRow, teamPanel, meanOf, isMvp, scoreText, scoreTip, impText, gradeBadge, comebackTag, estimateTag,
  gradeOf, titleChip, titleChips, averageDims, radar, mvpBadge, winText, laneSummary, averageOf, rounded, positionChart,
  dimensionBars, gamesOf, playerSummary, publicHeroPool, loadData, rangeParams, bindRange,
};
