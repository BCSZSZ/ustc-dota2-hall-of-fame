// 迷乱奇境英雄榜: records, boards and build rates computed from data/stats.json (see rpg_stats.py).
import { loadPlayerAliases } from "../shared-mmr.js?v=4";

const load = (url) => fetch(url).then((response) => {
  if (!response.ok) throw new Error(`${url}: ${response.status}`);
  return response.json();
});

// Registered aliases replace Steam names, as on the main site; a later answer from the service redraws the page.
const [stats, names, constants, aliases] = await Promise.all([
  load("./data/stats.json"),
  load("./data/names.json"),
  load("../data/constants.json"),
  loadPlayerAliases((fresh) => {
    Object.assign(stats.players, fresh);
    render();
  }),
]);
Object.assign(stats.players, aliases);

const FINAL_BOSS = "npc_dota_boss_cogliacci";
const TOP = 24; // rows a rate list shows before 展开全部
const runsById = new Map(stats.runs.map((run) => [run.m, run]));
const levels = [...new Set(stats.runs.map((run) => run.lvl))].sort((a, b) => a - b);
const state = { tab: "records", level: null, wonOnly: false, buildHero: "" };

// ---------- helpers ----------

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value == null || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "style") node.style.cssText = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? "" : value);
  }
  node.append(...children.flat().filter((child) => child != null && child !== false));
  return node;
}

const fmt = (value) => Math.round(value ?? 0).toLocaleString("zh-CN");
const pct = (value) => `${(value * 100).toFixed(value >= 0.1 ? 0 : 1)}%`;
const clock = (seconds) => `${Math.floor(seconds / 60)}:${String(Math.round(seconds % 60)).padStart(2, "0")}`;
const date = (unix) => new Date(unix * 1000).toLocaleDateString("zh-CN", { month: "numeric", day: "numeric" });
const name = (kind, key) => names.names?.[kind]?.[key] ?? key;
const levelName = (level) => name("level", String(level));
const heroName = (id) => constants.heroes?.[id]?.name ?? `英雄 ${id}`;
const heroSrc = (id) => `../img/heroes/${id}.webp`;
const playerName = (account) => stats.players[account] ?? String(account);
const kills = (row) => row.ck + row.cap + row.eli;

function icon(kind, key, attrs = {}) {
  const src = names.icons?.[kind]?.[key];
  return src ? el("img", { src, alt: "", loading: "lazy", title: name(kind, key), ...attrs }) : null;
}

function heroIcon(id, attrs = {}) {
  return el("img", { class: "hero-icon", src: heroSrc(id), alt: heroName(id), title: heroName(id), loading: "lazy", ...attrs });
}

function affixClass(level, eldritch) {
  return eldritch ? "lvl-eldritch" : `lvl-${Math.min(Math.max(level ?? 1, 1), 5)}`;
}

function heading(eyebrow, title, caption) {
  return el("div", { class: "panel-heading" },
    el("div", {}, el("p", { class: "eyebrow" }, eyebrow), el("h2", {}, title)),
    caption ? el("p", { class: "caption" }, caption) : null);
}

// A table whose headers sort it. columns: [label, value(row), render(row)?, {numeric}]
function sortableTable(columns, rows, sortIndex) {
  let index = sortIndex;
  let descending = true;
  const body = el("tbody");
  const heads = columns.map((column, i) => el("th", {
    "data-sort": column.sort === false ? null : "",
    onclick: column.sort === false ? null : () => {
      descending = index === i ? !descending : true;
      index = i;
      draw();
    },
  }, column.label));

  function draw() {
    const value = columns[index].value;
    const sorted = [...rows].sort((a, b) => {
      const x = value(a), y = value(b);
      const order = typeof x === "string" ? x.localeCompare(y, "zh-CN") : (x ?? -Infinity) - (y ?? -Infinity);
      return descending ? -order : order;
    });
    heads.forEach((head, i) => head.setAttribute("aria-sort", i === index ? (descending ? "descending" : "ascending") : "none"));
    body.replaceChildren(...sorted.map((row) => el("tr", {},
      columns.map((column) => el("td", {}, column.render ? column.render(row) : column.value(row))))));
  }

  draw();
  return el("div", { class: "table-wrap" }, el("table", {}, el("thead", {}, el("tr", {}, heads)), body));
}

function who(account, hero) {
  return el("span", { class: "who" }, heroIcon(hero), playerName(account));
}

// ---------- filtering ----------

function visibleRuns() {
  return stats.runs.filter((run) => (state.level == null || run.lvl === state.level) && (!state.wonOnly || run.won));
}

function visibleRows() {
  const runs = new Set(visibleRuns().map((run) => run.m));
  return stats.rows.filter((row) => runs.has(row.m));
}

function groupBy(items, key) {
  const groups = new Map();
  for (const item of items) {
    const value = key(item);
    if (!groups.has(value)) groups.set(value, []);
    groups.get(value).push(item);
  }
  return groups;
}

const mean = (items, value) => (items.length ? items.reduce((sum, item) => sum + value(item), 0) / items.length : 0);

function best(items, value, lowest = false) {
  let top = null;
  for (const item of items) {
    const score = value(item);
    if (score == null || (!lowest && score <= 0)) continue;
    if (!top || (lowest ? score < top.score : score > top.score)) top = { item, score };
  }
  return top;
}

// ---------- 之最 ----------

const DATA_RECORDS = [
  ["最多伤害", (row) => row.dmg, "结算第一行的伤害"],
  ["最多首领伤害", (row) => row.boss],
  ["最多最终首领伤害", (row) => row.final, `对${name("boss", FINAL_BOSS)}`],
  ["最多承受伤害", (row) => row.taken],
  ["最多治疗", (row) => row.heal],
  ["最多击杀", kills, "小兵 + 队长 + 精英"],
  ["最多召唤物伤害", (row) => row.unit],
  ["最高最夯分", (row) => row.score],
];

function recordCard({ label, value, row, portrait, kind = "", note }) {
  const run = runsById.get(row.m);
  return el("button", { type: "button", class: `record-card ${kind}`, onclick: () => openRun(row.m) },
    portrait,
    el("span", { class: "record-label" }, label),
    el("strong", {}, value),
    el("span", { class: "record-who" }, `${playerName(row.a)} · ${heroName(row.h)}`),
    el("small", {}, [levelName(run.lvl), run.won ? "通关" : `止步第 ${run.rounds} 关`, date(run.t), note].filter(Boolean).join(" · ")));
}

function heroPortrait(id) {
  return el("img", { class: "portrait hero", src: heroSrc(id), alt: "", loading: "lazy" });
}

function renderRecords(view) {
  const rows = visibleRows();
  const runs = visibleRuns();
  view.append(heading("RECORDS", "之最", "数据之最按单局数值取最高；英雄之最取每个英雄最夯分最高的一局。只统计光荣榜名单里的选手。"));
  if (!rows.length) return view.append(el("p", { class: "empty" }, "这个筛选下还没有对局。"));

  view.append(el("h3", {}, "数据之最"));
  view.append(el("div", { class: "record-grid" }, DATA_RECORDS.map(([label, value, note]) => {
    const top = best(rows, value);
    return top && recordCard({ label, value: fmt(top.score), row: top.item, portrait: heroPortrait(top.item.h), note });
  })));

  const bosses = Object.keys(names.names?.boss ?? {}).sort((a, b) => (a === FINAL_BOSS) - (b === FINAL_BOSS) || a.localeCompare(b));
  view.append(el("h3", {}, "首领之最"));
  view.append(el("div", { class: "record-grid" }, bosses.map((boss) => {
    const top = best(rows, (row) => row.bosses?.[boss]);
    return top && recordCard({
      label: `对${name("boss", boss)}伤害`, value: fmt(top.score), row: top.item, kind: "boss",
      portrait: icon("boss", boss, { class: "portrait" }) ?? heroPortrait(top.item.h),
    });
  })));

  const clears = groupBy(runs.filter((run) => run.won), (run) => run.lvl);
  if (clears.size) {
    view.append(el("h3", {}, "最快通关"));
    view.append(el("div", { class: "record-grid" }, [...clears].sort(([a], [b]) => b - a).map(([level, won]) => {
      const fastest = best(won, (run) => run.time, true);
      const members = stats.rows.filter((row) => row.m === fastest.item.m);
      const lead = members.reduce((a, b) => (b.score > a.score ? b : a));
      return recordCard({
        label: `${levelName(level)} 最快通关`, value: clock(fastest.score), row: lead,
        portrait: heroPortrait(lead.h), note: members.length > 1 ? `${members.length} 名榜单选手` : null,
      });
    })));
  }

  const byHero = groupBy(rows, (row) => row.h);
  view.append(el("h3", {}, "英雄之最 · 最夯"));
  view.append(el("p", { class: "caption" },
    `最夯分 = 队内表现 × 难度 × 结果。队内表现按首领伤害 35%、伤害 30%、存活 15%、击杀 10%、治疗 10% 的队内占比加权，四人平分为 100；难度每级 +${stats.score.level_step * 100}%；未通关按走到的关卡折算（最低 50%）。`));
  const heroBest = [...byHero].map(([hero, items]) => ({ hero, top: best(items, (row) => row.score), count: items.length }))
    .filter((entry) => entry.top).sort((a, b) => b.top.score - a.top.score);
  view.append(el("div", { class: "record-grid" }, heroBest.map(({ hero, top, count }) => recordCard({
    label: `最夯${heroName(hero)}`, value: top.score.toFixed(1), row: top.item, kind: "hero-best",
    portrait: heroPortrait(hero), note: `共 ${count} 局`,
  }))));

  const titled = rows.flatMap((row) => row.titles.map((title) => ({ title, row })));
  if (titled.length) {
    view.append(el("h3", {}, "官方称号"));
    const byTitle = [...groupBy(titled, (entry) => entry.title)].sort((a, b) => b[1].length - a[1].length);
    view.append(el("div", { class: "record-grid" }, byTitle.map(([title, entries]) => {
      const byPlayer = [...groupBy(entries, (entry) => entry.row.a)].sort((a, b) => b[1].length - a[1].length);
      const [account, mine] = byPlayer[0];
      const last = mine[mine.length - 1].row;
      return el("div", { class: "record-card" },
        heroPortrait(last.h),
        el("span", { class: "record-label" }, name("accolade", title)),
        el("strong", {}, `${mine.length} 次`),
        el("span", { class: "record-who" }, playerName(account)),
        el("small", {}, `全员共获得 ${entries.length} 次`));
    })));
  }
}

// ---------- 难度通关榜 ----------

function playerSummaries(rows) {
  return [...groupBy(rows, (row) => row.a)].map(([account, items]) => {
    const runs = items.map((row) => runsById.get(row.m));
    const cleared = runs.filter((run) => run.won);
    const heroes = [...groupBy(items, (row) => row.h)].sort((a, b) => b[1].length - a[1].length).map(([hero]) => hero);
    return {
      account, items, runs, heroes,
      games: items.length,
      clears: cleared.length,
      top: cleared.length ? Math.max(...cleared.map((run) => run.lvl)) : null,
      perLevel: Object.fromEntries(levels.map((level) => [level, cleared.filter((run) => run.lvl === level).length])),
      bestScore: Math.max(...items.map((row) => row.score)),
    };
  });
}

function renderClears(view) {
  view.append(heading("CLEARS", "难度通关榜", "按最高通关难度排名，其次按通关次数。"));
  const players = playerSummaries(visibleRows());
  if (!players.length) return view.append(el("p", { class: "empty" }, "这个筛选下还没有对局。"));
  const rank = (player) => (player.top ?? -1) * 10000 + player.clears;
  view.append(sortableTable([
    { label: "选手", value: (p) => playerName(p.account), render: (p) => who(p.account, p.heroes[0]) },
    { label: "最高通关", value: rank, render: (p) => (p.top == null ? el("span", { class: "dim" }, "—") : el("span", { class: "level-tag" }, levelName(p.top))) },
    ...[...levels].reverse().map((level) => ({ label: levelName(level), value: (p) => p.perLevel[level] })),
    { label: "通关", value: (p) => p.clears },
    { label: "局数", value: (p) => p.games },
    { label: "通关率", value: (p) => p.clears / p.games, render: (p) => pct(p.clears / p.games) },
    { label: "最佳最夯分", value: (p) => p.bestScore, render: (p) => p.bestScore.toFixed(1) },
  ], players, 1));
}

// ---------- 选手 ----------

function renderPlayers(view) {
  view.append(heading("PLAYERS", "选手", "场均数值；点表头排序。"));
  const players = playerSummaries(visibleRows());
  if (!players.length) return view.append(el("p", { class: "empty" }, "这个筛选下还没有对局。"));
  view.append(sortableTable([
    { label: "选手", value: (p) => playerName(p.account), render: (p) => playerName(p.account) },
    { label: "常用英雄", value: (p) => p.heroes.length, render: (p) => el("span", { class: "hero-icons" }, p.heroes.slice(0, 4).map((hero) => heroIcon(hero))), sort: false },
    { label: "局数", value: (p) => p.games },
    { label: "通关率", value: (p) => p.clears / p.games, render: (p) => pct(p.clears / p.games) },
    { label: "场均伤害", value: (p) => mean(p.items, (row) => row.dmg), render: (p) => fmt(mean(p.items, (row) => row.dmg)) },
    { label: "场均首领伤害", value: (p) => mean(p.items, (row) => row.boss), render: (p) => fmt(mean(p.items, (row) => row.boss)) },
    { label: "场均承受伤害", value: (p) => mean(p.items, (row) => row.taken), render: (p) => fmt(mean(p.items, (row) => row.taken)) },
    { label: "场均治疗", value: (p) => mean(p.items, (row) => row.heal), render: (p) => fmt(mean(p.items, (row) => row.heal)) },
    { label: "场均死亡", value: (p) => mean(p.items, (row) => row.d), render: (p) => mean(p.items, (row) => row.d).toFixed(1) },
    { label: "场均最夯分", value: (p) => mean(p.items, (row) => row.score), render: (p) => mean(p.items, (row) => row.score).toFixed(1) },
    { label: "称号", value: (p) => p.items.reduce((sum, row) => sum + row.titles.length, 0) },
  ], players, 2));
}

// ---------- 英雄 ----------

function renderHeroes(view) {
  view.append(heading("HEROES", "英雄", "光荣榜选手使用每个英雄的表现。"));
  const rows = visibleRows();
  if (!rows.length) return view.append(el("p", { class: "empty" }, "这个筛选下还没有对局。"));
  const heroes = [...groupBy(rows, (row) => row.h)].map(([hero, items]) => {
    const top = best(items, (row) => row.score);
    return { hero, items, top: top.item, won: items.filter((row) => runsById.get(row.m).won).length };
  });
  view.append(sortableTable([
    { label: "英雄", value: (h) => heroName(h.hero), render: (h) => el("span", { class: "who" }, heroIcon(h.hero), heroName(h.hero)) },
    { label: "局数", value: (h) => h.items.length },
    { label: "选手数", value: (h) => new Set(h.items.map((row) => row.a)).size },
    { label: "通关率", value: (h) => h.won / h.items.length, render: (h) => pct(h.won / h.items.length) },
    { label: "场均伤害", value: (h) => mean(h.items, (row) => row.dmg), render: (h) => fmt(mean(h.items, (row) => row.dmg)) },
    { label: "场均首领伤害", value: (h) => mean(h.items, (row) => row.boss), render: (h) => fmt(mean(h.items, (row) => row.boss)) },
    { label: "场均承受伤害", value: (h) => mean(h.items, (row) => row.taken), render: (h) => fmt(mean(h.items, (row) => row.taken)) },
    { label: "场均最夯分", value: (h) => mean(h.items, (row) => row.score), render: (h) => mean(h.items, (row) => row.score).toFixed(1) },
    { label: "最夯", value: (h) => h.top.score, render: (h) => el("a", { href: `#run=${h.top.m}` }, `${playerName(h.top.a)} ${h.top.score.toFixed(1)}`) },
  ], heroes, 1));
}

// ---------- 装备·强化·纪念品 ----------

function rateList(kind, counts, total, extra) {
  const entries = [...counts].sort((a, b) => b[1].count - a[1].count);
  const list = el("ol", { class: `rate-list ${kind}` });
  let shown = TOP;
  const button = el("button", { type: "button", class: "more" });

  function draw() {
    list.replaceChildren(...entries.slice(0, shown).map(([key, entry]) => el("li", { style: `--rate:${(entry.count / total) * 100}%` },
      kind === "affix" ? el("span", { class: `badge ${entry.cls}` }, entry.badge) : icon(kind === "souv" ? "souvenir" : "item", key, { class: "item-icon" }) ?? el("span"),
      el("span", { class: "name", title: key }, entry.label),
      el("span", { class: "rate" }, pct(entry.count / total), el("small", {}, `${entry.count}`), extra?.(entry)))));
    button.textContent = shown < entries.length ? `展开全部 ${entries.length} 项` : "收起";
    button.hidden = entries.length <= TOP;
  }

  button.addEventListener("click", () => {
    shown = shown < entries.length ? entries.length : TOP;
    draw();
  });
  draw();
  return [list, button];
}

function renderBuilds(view) {
  view.append(heading("BUILDS", "装备·强化·纪念品", "最终出装中出现的比例（每名选手每局算一次）。录像只记录最后的选择，看不到当时给了哪些选项，所以这里是出现率而不是被选概率。"));
  const all = visibleRows();
  const heroes = [...groupBy(all, (row) => row.h)].sort((a, b) => b[1].length - a[1].length);
  const select = el("select", {
    onchange: (event) => {
      state.buildHero = event.target.value;
      render();
    },
  }, el("option", { value: "" }, "全部英雄"), heroes.map(([hero, items]) => el("option", { value: hero, selected: String(hero) === state.buildHero }, `${heroName(hero)}（${items.length}）`)));
  view.append(el("div", { class: "filters" }, el("label", {}, "英雄 ", select)));
  const rows = state.buildHero ? all.filter((row) => String(row.h) === state.buildHero) : all;
  if (!rows.length) return view.append(el("p", { class: "empty" }, "这个筛选下还没有对局。"));

  const count = (lists, label) => {
    const counts = new Map();
    rows.forEach((row) => new Set(lists(row)).forEach((key) => {
      if (!counts.has(key)) counts.set(key, { count: 0, label: label(key) });
      counts.get(key).count += 1;
    }));
    return counts;
  };
  const items = count((row) => row.items, (key) => name("item", key));
  const souvenirs = count((row) => row.souv, (key) => name("souvenir", key));
  const affixes = new Map();
  for (const row of rows) {
    const seen = new Map();
    for (const [key, level, eldritch] of row.aff) {
      const previous = seen.get(key);
      seen.set(key, { level: Math.max(level ?? 1, previous?.level ?? 0), eldritch: Boolean(eldritch) || previous?.eldritch });
    }
    for (const [key, { level, eldritch }] of seen) {
      if (!affixes.has(key)) affixes.set(key, { count: 0, label: name("affix", key), levels: [], eldritch: 0 });
      const entry = affixes.get(key);
      entry.count += 1;
      entry.levels.push(level);
      entry.eldritch += eldritch ? 1 : 0;
    }
  }
  for (const [key, entry] of affixes) {
    const top = Math.max(...entry.levels);
    entry.cls = affixClass(top, key.includes("_affix_eldritch_"));
    entry.badge = `${top}`;
  }

  view.append(el("div", { class: "build-grid" },
    el("section", {}, el("h3", {}, `装备（${items.size}）`), ...rateList("item", items, rows.length)),
    el("section", {}, el("h3", {}, `纪念品（${souvenirs.size}）`), ...rateList("souv", souvenirs, rows.length)),
    el("section", {}, el("h3", {}, `强化（${affixes.size}）`),
      el("p", { class: "caption" }, "徽记数字是出现过的最高强化等级；带邪异词条的次数另计。"),
      ...rateList("affix", affixes, rows.length, (entry) => (entry.eldritch ? el("small", { class: "won" }, `邪异 ${entry.eldritch}`) : null)))));
}

// ---------- 关卡 ----------

function roomBoss(room) {
  const short = room.replace(/^combat_\d+_/, "");
  return Object.keys(names.names?.boss ?? {}).find((boss) => boss.replace(/^npc_dota_(boss_)?/, "") === short);
}

function renderRooms(view) {
  view.append(heading("ROOMS", "关卡", "每个关卡被遇到的次数、在此止步的次数和平均星级。"));
  const runs = visibleRuns();
  if (!runs.length) return view.append(el("p", { class: "empty" }, "这个筛选下还没有对局。"));
  const rooms = new Map();
  for (const run of runs) {
    run.rooms.forEach(([room, stars], index) => {
      if (!rooms.has(room)) rooms.set(room, { seen: 0, ended: 0, stars: [], order: [] });
      const entry = rooms.get(room);
      entry.seen += 1;
      entry.order.push(index + 1);
      if (stars > 0) entry.stars.push(stars);
      if (!run.won && index === run.rooms.length - 1) entry.ended += 1;
    });
  }
  const sorted = [...rooms].sort((a, b) => mean(a[1].order, (x) => x) - mean(b[1].order, (x) => x));
  const card = ([room, entry]) => {
    const number = room.match(/^combat_(\d+)/)?.[1];
    const boss = roomBoss(room);
    const stars = mean(entry.stars, (x) => x);
    return el("div", { class: `room-card ${boss ? "boss-room" : ""}` },
      el("span", { class: "room-no" }, (boss && icon("boss", boss)) || (number ?? "★")),
      el("strong", {}, name("room", room)),
      el("small", {},
        `遇到 ${entry.seen} 次`,
        entry.ended ? el("span", { class: "lost" }, ` · 止步 ${entry.ended}`) : null,
        entry.stars.length ? el("span", { class: "stars" }, ` · ${"★".repeat(Math.round(stars))} ${stars.toFixed(1)}`) : null));
  };
  view.append(el("h3", {}, "战斗关卡"),
    el("div", { class: "room-grid" }, sorted.filter(([room]) => !room.startsWith("bonus_")).map(card)),
    el("h3", {}, "奖励关卡"),
    el("div", { class: "room-grid" }, sorted.filter(([room]) => room.startsWith("bonus_")).map(card)));
}

// ---------- run dialog ----------

const dialog = document.getElementById("runDialog");

function openRun(matchId) {
  const run = runsById.get(Number(matchId));
  if (!run) return;
  if (location.hash !== `#run=${run.m}`) history.replaceState(null, "", `#run=${run.m}`);
  const members = new Map(stats.rows.filter((row) => row.m === run.m).map((row) => [row.p, row]));
  dialog.replaceChildren(
    el("header", { class: "run-head" },
      el("h2", {}, levelName(run.lvl)),
      el("span", { class: run.won ? "won" : "lost" }, run.won ? "通关" : `止步第 ${run.rounds} 关 · ${name("room", run.end)}`),
      el("span", { class: "dim" }, `${clock(run.time)} · ${new Date(run.t * 1000).toLocaleString("zh-CN", { dateStyle: "short", timeStyle: "short" })}`),
      el("a", { href: `https://www.opendota.com/matches/${run.m}`, target: "_blank", rel: "noopener" }, `#${run.m}`),
      el("button", { type: "button", class: "close", "aria-label": "关闭", onclick: () => dialog.close() }, "✕")),
    el("div", { class: "run-body" },
      el("div", { class: "rooms-strip" }, run.rooms.map(([room, stars], index) => el("span", {
        class: [room.startsWith("bonus_") && "bonus", !run.won && index === run.rooms.length - 1 && "final-room"].filter(Boolean).join(" "),
        title: room,
      }, `${index + 1}. ${name("room", room)}${stars > 0 ? ` ${"★".repeat(stars)}` : ""}`))),
      el("div", { class: "player-cards" }, run.team.map(([account, hero], slot) => {
        const row = members.get(slot);
        if (!row) {
          return el("article", { class: "player-card stranger" },
            el("header", {}, el("img", { src: heroSrc(hero), alt: "" }), el("strong", {}, heroName(hero)), el("span", { class: "dim" }, "非榜单选手")));
        }
        return el("article", { class: "player-card" },
          el("header", {}, el("img", { src: heroSrc(hero), alt: "" }),
            el("div", {}, el("strong", {}, playerName(account)), el("div", { class: "dim" }, heroName(hero))),
            el("span", { class: "score", title: "最夯分" }, row.score.toFixed(1))),
          el("div", { class: "num-grid" }, [
            ["伤害", fmt(row.dmg)], ["首领伤害", fmt(row.boss)], ["承受伤害", fmt(row.taken)], ["治疗", fmt(row.heal)],
            ["击杀", fmt(kills(row))], ["召唤物伤害", fmt(row.unit)], ["最终首领", fmt(row.final)], ["死亡", row.d],
          ].map(([label, value]) => el("div", {}, el("span", {}, label), el("b", {}, value)))),
          el("div", { class: "loadout" },
            row.items.map((key) => icon("item", key) ?? el("span", { class: "affix" }, name("item", key))),
            row.souv.map((key) => icon("souvenir", key, { class: "souv" }) ?? el("span", { class: "affix" }, name("souvenir", key)))),
          el("div", { class: "affixes" }, row.aff.map(([key, level, eldritch]) => el("span", {
            class: `affix ${affixClass(level, key.includes("_affix_eldritch_"))}`, title: eldritch ? `${key}\n${name("affix", eldritch)}` : key,
          }, `${name("affix", key)} ${level ?? ""}`, eldritch ? el("span", { class: "won" }, " ✦邪异") : null))),
          row.titles.length ? el("div", { class: "titles" }, row.titles.map((title) => el("span", {}, name("accolade", title)))) : null);
      }))));
  if (!dialog.open) dialog.showModal();
}

dialog.addEventListener("close", () => {
  if (location.hash.startsWith("#run=")) history.replaceState(null, "", location.pathname + location.search);
});
dialog.addEventListener("click", (event) => {
  if (event.target === dialog) dialog.close();
});
window.addEventListener("hashchange", () => {
  const match = location.hash.match(/^#run=(\d+)/);
  if (match) openRun(match[1]);
});

// ---------- page ----------

const VIEWS = { records: renderRecords, clears: renderClears, players: renderPlayers, heroes: renderHeroes, builds: renderBuilds, rooms: renderRooms };
const view = document.getElementById("view");

function render() {
  document.querySelectorAll("[role=tab]").forEach((tab) => tab.setAttribute("aria-selected", String(tab.dataset.tab === state.tab)));
  document.querySelectorAll("#levelChips button").forEach((chip) => chip.classList.toggle("active", String(state.level) === chip.dataset.level));
  view.replaceChildren();
  VIEWS[state.tab](view);
}

document.querySelectorAll("[role=tab]").forEach((tab) => tab.addEventListener("click", () => {
  state.tab = tab.dataset.tab;
  render();
}));
document.getElementById("levelChips").append(...[null, ...levels].map((level) => el("button", {
  type: "button", "data-level": String(level),
  onclick: () => {
    state.level = level;
    render();
  },
}, level == null ? "全部" : levelName(level))));
document.getElementById("wonOnly").addEventListener("change", (event) => {
  state.wonOnly = event.target.checked;
  render();
});

const cleared = stats.runs.filter((run) => run.won);
document.getElementById("heroStats").append(...[
  [stats.runs.length, "局迷乱奇境"],
  [cleared.length, "次通关"],
  [new Set(stats.rows.map((row) => row.a)).size, "名光荣榜选手"],
  [cleared.length ? levelName(Math.max(...cleared.map((run) => run.lvl))) : "—", "最高通关难度"],
].map(([value, label]) => el("li", {}, el("strong", {}, String(value)), el("span", {}, label))));
document.getElementById("generated").textContent = `更新于 ${new Date(stats.generated_at_utc).toLocaleString("zh-CN")}`;

render();
const initial = location.hash.match(/^#run=(\d+)/);
if (initial) openRun(initial[1]);
