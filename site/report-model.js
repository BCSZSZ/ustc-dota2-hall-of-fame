// The annual report's numbers (内战年报, report.html): counted league matches of one year only, no page code.
// Matches come from stats-core.js with scores, lanes and titles filled in; deaths are data/deaths.json rows.

import { averageOf, dateInput, gamesOf, gradeOf, isMvp, isRadiant, laneSummary, smoothed, won } from "./stats-core.js?v=32";

// Fewer games than this get the short report and take no part in the title ranking.
export const FULL_REPORT_GAMES = 5;
// Best and worst teammate need this many games together, like the player page.
export const MATE_GAMES = 3;
// A meatless game (持斋): no kill (全素) or a single one (锅边素), with at least this many deaths.
const MEATLESS_DEATHS = 5;
// A session runs until 06:00 (Tokyo), so games after midnight belong to the evening before.
const SESSION_END = 6 * 3600;

export const sessionOf = (seconds) => dateInput(seconds - SESSION_END);

const whole = (value) => Math.round(value).toLocaleString("en-US");
const share = (part, total) => `${Math.round((part / total) * 100)}%`;

// Yearly titles, one per player and never twice. `value` ranks players (highest first, lowest first with `low`);
// null leaves a player out of that ranking. `text` is the number behind the title.
export const YEAR_TITLES = [
  { group: "守夜", name: "内战钉子户", value: (r) => r.games, text: (r) => `出场 ${r.games} 场`, line: "榜是流水的，你是铁打的。" },
  { group: "魁首", name: "榜上头名", value: (r) => r.score, text: (r) => `场均评分 ${r.score.toFixed(1)}`, line: "别人打内战，你来做示范。" },
  { group: "福将", name: "谁带谁赢", value: (r) => (r.games >= 10 ? r.wins / r.games : null), text: (r) => `${r.games} 场赢了 ${r.wins} 场`, line: "队长选人先看你，信数据也好，信玄学也好。" },
  { group: "扛旗", name: "虽败犹荣", value: (r) => (r.carried ? r.carried / r.losses : null), text: (r) => `${r.losses} 场败局，${r.carried} 场评分本队第一`, line: "队伍倒了，旗还在你手里。" },
  { group: "批发", name: "人头批发商", value: (r) => r.k, text: (r) => `场均 ${r.k.toFixed(1)} 杀`, line: "量大从优，概不赊账。" },
  { group: "绿叶", name: "有架必到", value: (r) => r.a, text: (r) => `场均 ${r.a.toFixed(1)} 次助攻`, line: "人头不一定是你的，现场一定有你。" },
  { group: "惜命", name: "属乌龟的", low: true, value: (r) => r.d, text: (r) => `场均只死 ${r.d.toFixed(1)} 次`, line: "命只有一条，你是当真的。" },
  { group: "业主", name: "泉水业主", value: (r) => r.d, text: (r) => `场均阵亡 ${r.d.toFixed(1)} 次`, line: "别人回泉水是补给，你是回家。" },
  { group: "掌灯", name: "路灯管理员", value: (r) => r.wards, text: (r) => `场均插眼 ${r.wards.toFixed(1)} 个`, line: "河道的电费，今年是你交的。" },
  { group: "熄灯", name: "宿管阿姨", value: (r) => r.dewards || null, text: (r) => `场均排眼 ${r.dewards.toFixed(1)} 个`, line: "到点熄灯，对面谁也别想亮着。" },
  { group: "行军", name: "雾都常客", value: (r) => r.smoke || null, text: (r) => `场均买雾 ${r.smoke.toFixed(1)} 包`, line: "能见度越低，你越有精神。" },
  { group: "照妖", name: "撒粉匠人", value: (r) => r.dust || null, text: (r) => `场均买粉 ${r.dust.toFixed(1)} 包`, line: "隐身的见了你，都得绕路走。" },
  { group: "鸣锣", name: "信号塔", value: (r) => r.pings || null, text: (r) => `场均发信号 ${r.pings.toFixed(1)} 次`, line: "话可以不说，地图一定要点。" },
  { group: "劫镖", name: "快递杀手", value: (r) => r.couriers || null, text: (r) => `场均击杀信使 ${r.couriers.toFixed(1)} 只`, line: "对面的快递，到你这里就算签收。" },
  { group: "还魂", name: "再来一条命", value: (r) => r.buybacks || null, text: (r) => `场均买活 ${r.buybacks.toFixed(1)} 次`, line: "钱是身外之物，你是真的信。" },
  { group: "拾遗", name: "河道清洁工", value: (r) => r.runes || null, text: (r) => `场均捡符 ${r.runes.toFixed(1)} 个`, line: "地上有东西不捡，你心里不踏实。" },
  { group: "回春", name: "随队医生", value: (r) => r.hh, text: (r) => `场均治疗 ${whole(r.hh)}`, line: "挂号不用排队，残血直接找你。" },
  { group: "点穴", name: "定身师傅", value: (r) => r.stuns, text: (r) => `场均控制 ${r.stuns.toFixed(1)} 秒`, line: "对面按了技能，是你没让放。" },
  { group: "铁壁", name: "人肉城墙", value: (r) => r.taken, text: (r) => `场均承受 ${whole(r.taken)} 伤害`, line: "挨打，也是一门手艺。" },
  { group: "拆迁", name: "拆迁办主任", value: (r) => r.td, text: (r) => `场均建筑伤害 ${whole(r.td)}`, line: "不谈补偿，今晚就拆。" },
  { group: "聚宝", name: "科大首富", value: (r) => r.gpm, text: (r) => `场均 GPM ${whole(r.gpm)}`, line: "线上是你的，野区也是你的。" },
  { group: "散财", name: "年度慈善家", value: (r) => r.lost, text: (r) => `场均死掉 ${whole(r.lost)} 金`, line: "钱没了可以再刷，对面的感谢是真的。" },
  { group: "百变", name: "英雄海", value: (r) => r.heroes, text: (r) => `用过 ${r.heroes} 个英雄`, line: "对面 ban 人之前，先叹了口气。" },
  { group: "痴情", name: "从一而终", low: true, value: (r) => r.heroes / r.games, text: (r) => `${r.games} 场只用了 ${r.heroes} 个英雄`, line: "弱水三千，你只点那几个头像。" },
  { group: "百搭", name: "缺哪补哪", value: (r) => (r.positions >= 3 ? r.positions : null), text: (r) => `打过 ${r.positions} 个号位`, line: "问你打几号位，你说都行，是真的都行。" },
  { group: "开路", name: "对线教导主任", value: (r) => (r.lanes.win ? r.lanes.win / r.lanes.rated : null), text: (r) => `${share(r.lanes.win, r.lanes.rated)} 的对线占优`, line: "十分钟一到，对面交作业。" },
  { group: "让路", name: "十分钟慈善", value: (r) => (r.lanes.loss ? r.lanes.loss / r.lanes.rated : null), text: (r) => `${share(r.lanes.loss, r.lanes.rated)} 的对线劣势`, line: "前十分钟让一让，后面的事后面说。" },
  { group: "独行", name: "一个人的远征", value: (r) => (r.alone ? r.alone / r.placed : null), text: (r) => `${share(r.alone, r.placed)} 的阵亡身边没有队友`, line: "队友在哪不重要，你在前面。" },
  { group: "持斋", name: "出家人", value: (r) => (r.meatless ? r.meatless / r.games : null), text: (r) => `${r.games} 场里持斋 ${r.meatless} 场`, line: "出家人不杀生，可惜对面没出家。" },
  { group: "阴晴", name: "薛定谔的队友", value: (r) => r.high - r.low, text: (r) => `评分最高 ${whole(r.high)}，最低 ${whole(r.low)}`, line: "开局之前，谁也不知道来的是哪个你。" },
  { group: "定海", name: "稳如老狗", low: true, value: (r) => r.high - r.low, text: (r) => `评分最高 ${whole(r.high)}，最低 ${whole(r.low)}`, line: "上一局什么样，下一局还什么样。" },
  { group: "黑白", name: "黑白电视会员", value: (r) => r.dead, text: (r) => `场均阵亡 ${(r.dead / 60).toFixed(1)} 分钟`, line: "彩色的游戏，你看了不少黑白的。" },
];
// Handed out without a ranking: one game, a few games, or more full players than titles.
export const GUEST_TITLES = {
  once: { group: "限定", name: "限量一场", line: "物以稀为贵，明年请加印。" },
  few: { group: "特邀", name: "友情客串", line: "戏份不多，名字还是要上榜的。" },
  spare: { group: "在册", name: "榜上有名", line: "没有哪项最突出，也没有哪场不在。" },
};

// Everything the titles rank, over one player's games.
function yearRow(accountId, games, aloneDeaths) {
  const mine = games.map((game) => game.player);
  const scores = mine.map((player) => player.score).filter(Number.isFinite);
  const losses = games.filter((game) => !game.won);
  const teamBest = ({ match, player }) => Number.isFinite(player.score) &&
    match.players.every((other) => isRadiant(other) !== isRadiant(player) || !(other.score > player.score));
  return {
    accountId,
    games: games.length,
    wins: games.length - losses.length,
    losses: losses.length,
    carried: losses.filter(teamBest).length,
    ...Object.fromEntries([
      "score", "k", "d", "a", "hh", "stuns", "taken", "td", "gpm", "dead", "smoke", "dust", "pings", "couriers", "dewards", "buybacks", "runes",
    ].map((key) => [key, averageOf(mine, key)])),
    lost: averageOf(mine, "gold_lost"),
    wards: averageOf(mine.map((player) => ({ wards: Number.isFinite(player.obs) ? player.obs + (player.sen ?? 0) : null })), "wards"),
    heroes: new Set(mine.map((player) => player.hero)).size,
    positions: new Set(mine.map((player) => player.pos).filter(Boolean)).size,
    lanes: laneSummary(games),
    ...aloneDeaths,
    meatless: mine.filter(isMeatless).length,
    high: scores.length ? Math.max(...scores) : null,
    low: scores.length ? Math.min(...scores) : null,
  };
}

const isMeatless = (player) => player.k <= 1 && player.d >= MEATLESS_DEATHS;

// Ranks per title: accountId → place; equal values share a place.
function placesOf(title, rows) {
  const ranked = rows.map((row) => [row.accountId, title.value(row)]).filter(([, value]) => Number.isFinite(value));
  return new Map(ranked.map(([id, value]) =>
    [id, 1 + ranked.filter(([, other]) => (title.low ? other < value : other > value)).length]));
}

// Minimum-cost assignment (Hungarian algorithm) of every row to its own column; needs at least as many columns.
function assign(cost) {
  const n = cost.length;
  const m = cost[0]?.length ?? 0;
  const u = new Array(n + 1).fill(0);
  const v = new Array(m + 1).fill(0);
  const rowOf = new Array(m + 1).fill(0);
  const way = new Array(m + 1).fill(0);
  for (let i = 1; i <= n; i += 1) {
    const least = new Array(m + 1).fill(Infinity);
    const used = new Array(m + 1).fill(false);
    let column = 0;
    rowOf[0] = i;
    do {
      used[column] = true;
      const row = rowOf[column];
      let delta = Infinity;
      let next = 0;
      for (let j = 1; j <= m; j += 1) {
        if (used[j]) continue;
        const reduced = cost[row - 1][j - 1] - u[row] - v[j];
        if (reduced < least[j]) [least[j], way[j]] = [reduced, column];
        if (least[j] < delta) [delta, next] = [least[j], j];
      }
      for (let j = 0; j <= m; j += 1) {
        if (used[j]) [u[rowOf[j]], v[j]] = [u[rowOf[j]] + delta, v[j] - delta];
        else least[j] -= delta;
      }
      column = next;
    } while (rowOf[column]);
    while (column) [rowOf[column], column] = [rowOf[way[column]], way[column]];
  }
  const columns = new Array(n);
  for (let j = 1; j <= m; j += 1) if (rowOf[j]) columns[rowOf[j] - 1] = j - 1;
  return columns;
}

// One title each for the players with a full report. A place costs more than everyone together one place higher,
// so the worst place handed out is as good as possible, then held by as few as possible, and so on up to first.
const LAST_PLACE = 9;
export function awardTitles(rows) {
  const full = rows.filter((row) => row.games >= FULL_REPORT_GAMES).sort((a, b) => a.accountId - b.accountId);
  const places = YEAR_TITLES.map((title) => placesOf(title, full));
  const base = full.length + 1;
  const spare = full.map(() => base ** LAST_PLACE);
  const columns = assign(full.map((row) => [
    ...places.map((place) => (place.has(row.accountId) ? base ** (Math.min(place.get(row.accountId), LAST_PLACE) - 1) : Infinity)), ...spare,
  ]));
  const awards = new Map();
  for (const row of rows) {
    if (row.games < FULL_REPORT_GAMES) awards.set(row.accountId, { ...(row.games === 1 ? GUEST_TITLES.once : GUEST_TITLES.few), text: `出场 ${row.games} 场`, place: null });
  }
  full.forEach((row, index) => {
    const title = YEAR_TITLES[columns[index]];
    awards.set(row.accountId, title
      ? { group: title.group, name: title.name, line: title.line, text: title.text(row), place: places[columns[index]].get(row.accountId), of: full.length }
      : { ...GUEST_TITLES.spare, text: `出场 ${row.games} 场`, place: null });
  });
  return awards;
}

const top = (list, ...values) => [...list].sort((a, b) => values.reduce((order, value) => order || value(b) - value(a), 0))[0] ?? null;

function matesOf(games, listed) {
  const rows = new Map();
  for (const { match, player, won: win } of games) {
    for (const other of match.players) {
      if (other === player || !listed(other.account_id) || isRadiant(other) !== isRadiant(player)) continue;
      const row = rows.get(other.account_id) ?? { accountId: other.account_id, games: 0, wins: 0 };
      row.games += 1;
      row.wins += win ? 1 : 0;
      rows.set(other.account_id, row);
    }
  }
  const known = [...rows.values()].filter((row) => row.games >= MATE_GAMES);
  const best = top(known, (row) => smoothed(row.wins, row.games), (row) => row.games, (row) => -row.accountId);
  const worst = top(known.filter((row) => row !== best), (row) => -smoothed(row.wins, row.games), (row) => row.games, (row) => -row.accountId);
  return { best, worst };
}

// One entry per session the player came to: how many games were on, and the results of those they played.
function nightsOf(games, sessions) {
  const nights = new Map();
  for (const game of games) {
    const date = sessionOf(game.match.start_time);
    if (!nights.has(date)) nights.set(date, { date, held: sessions.get(date), games: [] });
    nights.get(date).games.push(game);
  }
  return [...nights.values()];
}

// The longest run of wins (or losses) in a row, the earliest one if several are as long.
function longestRun(games, win) {
  let best = [];
  let run = [];
  for (const game of games) {
    run = game.won === win ? [...run, game] : [];
    if (run.length > best.length) best = run;
  }
  return best;
}

function poolOf(games) {
  const pool = new Map();
  for (const { player, won: win } of games) {
    const row = pool.get(player.hero) ?? { hero: player.hero, games: 0, wins: 0 };
    row.games += 1;
    row.wins += win ? 1 : 0;
    pool.set(player.hero, row);
  }
  return [...pool.values()].sort((a, b) => b.games - a.games || b.wins - a.wins || a.hero - b.hero);
}

// What excuses a loss: nobody on the team did better in at least this many of these, and the game's grade is not a D.
// The totals alone would excuse cores for being cores: most kills and damage with the lowest score on the team.
const ALIBI_COUNT = 2;
const ALIBIS = [
  ["评分", (player) => player.score], ["击杀", (player) => player.k], ["助攻", (player) => player.a],
  ["伤害", (player) => player.hd], ["净值", (player) => player.nw], ["死得最少", (player) => -player.d],
];
function alibisOf({ match, player }) {
  const mates = match.players.filter((other) => other !== player && isRadiant(other) === isRadiant(player));
  return ALIBIS.filter(([, value]) => Number.isFinite(value(player)) && mates.every((other) => !(value(other) > value(player)))).map(([name]) => name);
}

// What the smokes, dusts and gems a player bought cost, in gold (data/constants.json, 2026-12).
const PRICES = { smoke: 50, dust: 80, gem: 900 };
const spentOn = (games) => games.reduce((sum, { player }) => sum + Object.entries(PRICES).reduce((gold, [key, price]) => gold + price * (player[key] ?? 0), 0), 0);

// What went wrong in a game, for the confession: the numbers that apply, null for the others.
const OFTEN_DEAD = 8;
function faultsOf({ match, player }) {
  const mates = match.players.filter((other) => other !== player && isRadiant(other) === isRadiant(player));
  const most = mates.every((other) => !(other.d >= player.d));
  return {
    lane: player.lane === "L" && player.lane_diff < 0 ? -player.lane_diff : null,
    mostDeaths: most ? player.d : null,
    deaths: !most && player.d >= OFTEN_DEAD ? player.d : null,
    fights: Number.isFinite(player.tf) && player.tf < 0.45 ? player.tf : null,
    dead: player.dead >= 300 ? player.dead : null,
    goldLost: player.gold_lost >= 1000 ? player.gold_lost : null,
    noKill: player.k === 0 ? 0 : null,
  };
}

// Items worth naming on the smithy page: not boots or a shard, and not a part of something finished later.
const PLAIN_ITEMS = new Set(["aghanims_shard", "phase_boots", "power_treads", "arcane_boots", "tranquil_boots", "travel_boots", "travel_boots_2"]);
function partsOf(items, key, seen = new Set()) {
  for (const part of items[key]?.parts ?? []) if (!seen.has(part)) partsOf(items, part, seen.add(part));
  return seen;
}
function forgedBy(games, items) {
  const forged = new Map();
  for (const { player } of games) {
    const built = Object.entries(player.built ?? {}).filter(([, time]) => time > 0);
    const used = new Set(built.flatMap(([key]) => [...partsOf(items, key)]));
    for (const [key, time] of built) if (!used.has(key) && !PLAIN_ITEMS.has(key)) forged.set(key, [...forged.get(key) ?? [], time]);
  }
  return [...forged].map(([key, times]) => ({ key, count: times.length, mean: times.reduce((sum, time) => sum + time, 0) / times.length, fastest: Math.min(...times) }))
    .sort((a, b) => b.count - a.count || b.mean - a.mean);
}

export function buildReport({ matches, deaths, listed, year, items = {} }) {
  const counted = matches.filter((match) => dateInput(match.start_time).startsWith(`${year}-`)).sort((a, b) => a.start_time - b.start_time);
  const byId = new Map(counted.map((match) => [match.match_id, match]));
  const ids = [...new Set(counted.flatMap((match) => match.players.map((player) => player.account_id)))].filter(listed);
  const kills = new Map(ids.map((id) => [id, new Map()]));
  const alone = new Map(ids.map((id) => [id, { alone: 0, placed: 0 }]));
  for (const death of deaths) {
    const match = byId.get(death.match_id);
    const victim = match?.players.find((player) => player.slot === death.slot);
    if (!victim) continue;
    if (Number.isFinite(death.allies) && alone.has(victim.account_id)) {
      alone.get(victim.account_id).placed += 1;
      alone.get(victim.account_id).alone += death.allies === 0 ? 1 : 0;
    }
    const killer = typeof death.killer === "number" ? match.players.find((player) => player.slot === death.killer) : null;
    if (killer && isRadiant(killer) !== isRadiant(victim) && kills.has(killer.account_id) && listed(victim.account_id)) {
      const row = kills.get(killer.account_id);
      row.set(victim.account_id, (row.get(victim.account_id) ?? 0) + 1);
    }
  }
  const scores = counted.flatMap((match) => match.players.map((player) => player.score)).filter(Number.isFinite);
  const gamesBy = new Map(ids.map((id) => [id, gamesOf(id, counted)]));
  const rows = ids.map((id) => yearRow(id, gamesBy.get(id), alone.get(id)));
  const awards = awardTitles(rows);
  const sessions = new Map();
  for (const match of counted) sessions.set(sessionOf(match.start_time), (sessions.get(sessionOf(match.start_time)) ?? 0) + 1);

  const players = new Map(rows.map((row) => {
    const id = row.accountId;
    const games = gamesBy.get(id);
    const scored = games.filter((game) => Number.isFinite(game.player.score));
    const best = top(scored, (game) => game.player.score);
    // One game gets one verdict: the only game is not also the worst, the worst is never excused, and what stands in
    // for an excused loss is neither the worst nor the best.
    const lowest = top(scored, (game) => -game.player.score);
    const worst = lowest?.match === best?.match ? null : lowest;
    const lost = games.filter((game) => !game.won && game.match !== worst?.match).map((game) => ({ ...game, alibis: alibisOf(game) }));
    const bestLoss = top(lost.filter((game) => Number.isFinite(game.player.score)), (game) => game.player.score);
    const posts = [1, 2, 3, 4, 5].map((position) => games.filter((game) => game.player.pos === position).length);
    const sumOf = (key) => games.reduce((sum, game) => sum + (game.player[key] ?? 0), 0);
    const meatless = games.filter((game) => isMeatless(game.player));
    const titles = new Map();
    for (const { player } of games) for (const name of player.titles ?? []) titles.set(name, (titles.get(name) ?? 0) + 1);
    const killedBy = ids.filter((other) => kills.get(other).get(id)).map((other) => ({ accountId: other, count: kills.get(other).get(id) }));
    const killed = [...kills.get(id)].map(([other, count]) => ({ accountId: other, count }));
    return [id, {
      ...row,
      short: row.games < FULL_REPORT_GAMES,
      attendance: 1 + rows.filter((other) => other.games > row.games).length,
      first: games[0],
      hours: games.reduce((sum, game) => sum + game.match.duration, 0) / 3600,
      nights: nightsOf(games, sessions),
      winRun: longestRun(games, true),
      lossRun: longestRun(games, false),
      pool: poolOf(games),
      posts,
      // Losses with an excuse, the best excused first; without any, the best-scored loss stands in.
      excused: lost.filter((game) => game.alibis.length >= ALIBI_COUNT && !["D", null].includes(gradeOf(game.player.score)))
        .sort((a, b) => b.alibis.length - a.alibis.length || b.player.score - a.player.score),
      bestLoss: bestLoss?.match === best?.match ? null : bestLoss,
      support: (posts[3] + posts[4]) * 2 >= games.length,
      observers: sumOf("obs"),
      sentries: sumOf("sen"),
      smokes: sumOf("smoke"),
      dusts: sumOf("dust"),
      gems: sumOf("gem"),
      bills: Object.fromEntries(Object.entries(PRICES).map(([key, price]) => [key, price * sumOf(key)])),
      spent: spentOn(games),
      spentPlace: 1 + ids.filter((other) => spentOn(gamesBy.get(other)) > spentOn(games)).length,
      dewarded: sumOf("dewards"),
      forged: forgedBy(games, items),
      best,
      bestPlace: best ? 1 + scores.filter((score) => score > best.player.score).length : null,
      worst,
      worstPlace: worst ? 1 + scores.filter((score) => score < worst.player.score).length : null,
      faults: worst ? faultsOf(worst) : null,
      mostKills: top(games, (game) => game.player.k, (game) => game.player.score ?? 0),
      noKill: meatless.filter((game) => game.player.k === 0).length,
      mostDevout: top(meatless, (game) => -game.player.k, (game) => game.player.d),
      mates: matesOf(games, listed),
      nemesis: top(killedBy, (row) => row.count, (row) => -row.accountId),
      victim: top(killed, (row) => row.count, (row) => -row.accountId),
      title: awards.get(id),
      titles,
    }];
  }));
  return { year, matches: counted, sessions, appearances: scores.length, players, killsOf: (killer, victim) => kills.get(killer)?.get(victim) ?? 0 };
}

// The whole league's year for the boards everyone shares. Only listed players are named.
export function seasonOf(report, listed) {
  const { matches, players, killsOf } = report;
  const all = matches.flatMap((match) => match.players.map((player) => ({ match, player, won: won(match, player) })));
  const named = all.filter(({ player }) => listed(player.account_id));
  const total = (key) => all.reduce((sum, { player }) => sum + (player[key] ?? 0), 0);
  const endOf = (match) => match.start_time + match.duration;
  // Seconds since the session opened at 06:00 Tokyo time.
  const intoSession = (match) => endOf(match) - Date.parse(`${sessionOf(match.start_time)}T06:00:00+09:00`) / 1000;
  const nights = [...report.sessions].map(([date, games]) => {
    const held = matches.filter((match) => sessionOf(match.start_time) === date);
    return { date, games, from: held[0].start_time, to: Math.max(...held.map(endOf)) };
  });

  const heroes = new Map();
  const heroRow = (id) => heroes.get(id) ?? heroes.set(id, { hero: id, games: 0, wins: 0, bans: 0 }).get(id);
  for (const { player, won: win } of all) {
    heroRow(player.hero).games += 1;
    heroRow(player.hero).wins += win ? 1 : 0;
  }
  for (const match of matches) for (const [, pick, , id] of match.picks_bans ?? []) if (!pick) heroRow(id).bans += 1;
  const pool = [...heroes.values()];

  const pairs = new Map();
  for (const { match, player, won: win } of named) {
    for (const mate of match.players) {
      if (!listed(mate.account_id) || mate.account_id <= player.account_id || isRadiant(mate) !== isRadiant(player)) continue;
      const key = `${player.account_id}-${mate.account_id}`;
      const pair = pairs.get(key) ?? { accountIds: [player.account_id, mate.account_id], games: 0, wins: 0 };
      pair.games += 1;
      pair.wins += win ? 1 : 0;
      pairs.set(key, pair);
    }
  }
  const known = [...pairs.values()].filter((pair) => pair.games >= MATE_GAMES);
  const best = top(known, (pair) => smoothed(pair.wins, pair.games), (pair) => pair.games);
  const feud = top([...players.values()].filter((row) => row.nemesis), (row) => row.nemesis.count);
  const mvpOf = (match) => match && { match, player: match.players.find((player) => isMvp(match, player)) ?? match.players[0] };
  return {
    hours: matches.reduce((sum, match) => sum + match.duration, 0) / 3600,
    kills: total("k"),
    deaths: total("d"),
    nights,
    busiest: top(nights, (night) => night.games),
    latest: top(matches, intoSession),
    endOf,
    longest: mvpOf(top(matches, (match) => match.duration)),
    shortest: mvpOf(top(matches, (match) => -match.duration)),
    comeback: mvpOf(top(matches.filter((match) => Number.isFinite(match.comeback)), (match) => -match.comeback)),
    records: Object.fromEntries(["k", "a", "d"].map((key) => [key, top(named, ({ player }) => player[key], ({ player }) => player.score ?? 0)])),
    heroesSeen: pool.filter((row) => row.games).length,
    popular: pool.filter((row) => row.games).sort((a, b) => b.games - a.games || b.wins - a.wins || a.hero - b.hero),
    wanted: pool.filter((row) => row.bans).sort((a, b) => b.bans - a.bans || a.hero - b.hero),
    pairs: { best, worst: top(known.filter((pair) => pair !== best), (pair) => -smoothed(pair.wins, pair.games), (pair) => pair.games) },
    feud: feud && { killer: feud.nemesis.accountId, victim: feud.accountId, count: feud.nemesis.count, back: killsOf(feud.accountId, feud.nemesis.accountId) },
  };
}
