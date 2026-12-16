// 迷乱奇境英雄榜: records, boards and build rates computed from data/stats.json (see rpg_stats.py).
import {
  FINAL_BOSS, clock, data, dateTime, day, el, fmt, heroIcon, heroName, heroSrc, icon, isEldritchCost, itemTile, levelClass, levelName, tip,
  loadData, methodLink, name, pct, playerName, runHref,
} from "./rpg-core.js?v=3";

const { stats } = await loadData(() => render());
const TOP = 20; // rows a rate list shows before 展开全部
const runsById = new Map(stats.runs.map((run) => [run.m, run]));
const levels = [...new Set(stats.runs.map((run) => run.lvl))].sort((a, b) => a - b);
const TABS = ["records", "matches", "clears", "players", "heroes", "builds", "public", "rooms", "bonus", "roshan"];
const state = {
  tab: "records", level: null, wonOnly: false, buildHero: "", player: "", bonusGame: "", shown: 50,
  // 全服出装: the hero shown, the score above which builds are shown in full and counted (set from the difficulty
  // once the index is read), and the latest draw.
  publicHero: null, detailMin: null, statsMin: null, publicDraw: 0,
};
const kills = (row) => row.ck + row.cap + row.eli;
const resultText = (run) => (run.won ? "通关" : `止步第 ${run.rounds} 关`);

// ---------- helpers ----------

function heading(eyebrow, title, anchor) {
  return el("div", { class: "panel-heading" },
    el("div", {}, el("p", { class: "eyebrow" }, eyebrow), el("h2", {}, title, methodLink(anchor))));
}

const empty = () => el("p", { class: "empty" }, "这个筛选下还没有对局。");

// A table whose headers sort it. columns: {label, value(row), render?(row), sort?}. detail {key, render} adds a row
// under a row that a click (or Enter) opens and closes.
function sortableTable(columns, rows, sortIndex, detail) {
  let index = sortIndex;
  let descending = true;
  const open = new Set();
  const body = el("tbody");
  const heads = columns.map((column, i) => el("th", {
    scope: "col",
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
    body.replaceChildren(...sorted.flatMap((row, position) => {
      const key = detail ? detail.key(row) : position;
      const line = el("tr", {
        class: detail ? `expandable ${open.has(key) ? "open" : ""}` : "",
        tabindex: detail ? "0" : null,
        "aria-expanded": detail ? String(open.has(key)) : null,
        onclick: detail ? () => toggle(key) : null,
        onkeydown: detail ? (event) => {
          if (event.key !== "Enter" && event.key !== " ") return;
          event.preventDefault();
          toggle(key);
        } : null,
      }, columns.map((column) => el("td", {}, column.render ? column.render(row) : column.value(row))));
      return detail && open.has(key) ? [line, el("tr", { class: "detail-row" }, el("td", { colspan: columns.length }, detail.render(row)))] : [line];
    }));
  }

  function toggle(key) {
    if (open.has(key)) open.delete(key);
    else open.add(key);
    draw();
  }

  draw();
  return el("div", { class: "table-wrap" }, el("table", {}, el("thead", {}, el("tr", {}, heads)), body));
}

// Runs, newest first, each linking to its detail page.
function runList(rows, showPlayer = true) {
  return el("table", { class: "run-list" },
    el("thead", {}, el("tr", {}, ["日期", showPlayer && "选手", "难度", "英雄", "结果", "伤害", "首领伤害", "承受伤害", "最夯分", ""].filter((label) => label !== false).map((label) => el("th", {}, label)))),
    el("tbody", {}, [...rows].sort((a, b) => runsById.get(b.m).t - runsById.get(a.m).t).map((row) => {
      const run = runsById.get(row.m);
      return el("tr", {},
        el("td", {}, day(run.t)),
        showPlayer ? el("td", {}, playerName(row.a)) : null,
        el("td", {}, el("span", { class: "level-tag" }, levelName(run.lvl))),
        el("td", {}, el("span", { class: "who" }, heroIcon(row.h), heroName(row.h))),
        el("td", { class: run.won ? "won" : "lost" }, resultText(run)),
        el("td", {}, fmt(row.dmg)), el("td", {}, fmt(row.boss)), el("td", {}, fmt(row.taken)),
        el("td", {}, row.score.toFixed(1)),
        el("td", {}, el("a", { class: "detail-link", href: runHref(row.m) }, "对局详情 →")));
    })));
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

// ---------- 奇境纪录 ----------

const DATA_RECORDS = [
  ["单局最高伤害", (row) => row.dmg],
  ["单局最高首领伤害", (row) => row.boss],
  ["单局最高终局首领伤害", (row) => row.final, `对${name("boss", FINAL_BOSS)}`],
  ["单局最多承受伤害", (row) => row.taken],
  ["单局最多治疗", (row) => row.heal],
  ["单局最多击杀", kills],
  ["单局最高召唤物伤害", (row) => row.unit],
  ["单局最高最夯分", (row) => row.score],
];

function recordCard({ label, value, row, portrait, kind = "", note }) {
  const run = runsById.get(row.m);
  return el("a", { class: `record-card ${kind}`, href: runHref(row.m) },
    portrait,
    el("span", { class: "record-label" }, label),
    el("strong", {}, value),
    el("span", { class: "record-who" }, `${playerName(row.a)} · ${heroName(row.h)}`),
    el("small", {}, [levelName(run.lvl), resultText(run), day(run.t), note].filter(Boolean).join(" · ")));
}

const heroPortrait = (id) => el("img", { class: "portrait hero", src: heroSrc(id), alt: "", loading: "lazy" });

function renderRecords(view) {
  const rows = visibleRows();
  const runs = visibleRuns();
  view.append(heading("HALL OF RECORDS", "奇境纪录", "records"));
  if (!rows.length) return view.append(empty());

  view.append(el("h3", {}, "单局纪录"),
    el("div", { class: "record-grid" }, DATA_RECORDS.map(([label, value, note]) => {
      const top = best(rows, value);
      return top && recordCard({ label, value: fmt(top.score), row: top.item, portrait: heroPortrait(top.item.h), note });
    })));

  const bosses = Object.keys(data.names.names?.boss ?? {}).sort((a, b) => (a === FINAL_BOSS) - (b === FINAL_BOSS) || a.localeCompare(b));
  view.append(el("h3", {}, "首领克星"),
    el("div", { class: "record-grid" }, bosses.map((boss) => {
      const top = best(rows, (row) => row.bosses?.[boss]);
      return top && recordCard({
        label: `对${name("boss", boss)}伤害`, value: fmt(top.score), row: top.item, kind: "boss",
        portrait: icon("boss", boss, { class: "portrait" }) ?? heroPortrait(top.item.h),
      });
    })));

  const clears = groupBy(runs.filter((run) => run.won), (run) => run.lvl);
  if (clears.size) {
    view.append(el("h3", {}, "最快通关"),
      el("div", { class: "record-grid" }, [...clears].sort(([a], [b]) => b - a).map(([level, won]) => {
        const fastest = best(won, (run) => run.time, true);
        const members = stats.rows.filter((row) => row.m === fastest.item.m);
        const lead = members.reduce((a, b) => (b.score > a.score ? b : a));
        return recordCard({
          label: `${levelName(level)} 最快通关`, value: clock(fastest.score), row: lead,
          portrait: heroPortrait(lead.h), note: members.length > 1 ? `${members.length} 名榜单选手` : null,
        });
      })));
  }

  // 英雄巅峰 and 英雄谷底 list heroes in one fixed order (Chinese name), so a hero sits in the same place in both;
  // each card only compares the hero with itself.
  const byHero = (a, b) => heroName(a.hero).localeCompare(heroName(b.hero), "zh-Hans-CN");
  const heroBest = [...groupBy(rows, (row) => row.h)].map(([hero, items]) => ({ hero, top: best(items, (row) => row.score), count: items.length }))
    .filter((entry) => entry.top).sort(byHero);
  view.append(el("h3", {}, "英雄巅峰"),
    el("div", { class: "record-grid" }, heroBest.map(({ hero, top, count }) => recordCard({
      label: `最夯${heroName(hero)}`, value: top.score.toFixed(1), row: top.item, kind: "hero-best",
      portrait: heroPortrait(hero), note: `${count} 局`,
    }))));

  // The mirror of 英雄巅峰: each hero's cleared run with the lowest 最夯分.
  const heroLow = [...groupBy(rows.filter((row) => runsById.get(row.m).won), (row) => row.h)]
    .map(([hero, items]) => ({ hero, low: best(items, (row) => row.score, true), count: items.length }))
    .sort(byHero);
  if (heroLow.length) {
    view.append(el("h3", {}, "英雄谷底"),
      el("div", { class: "record-grid" }, heroLow.map(({ hero, low, count }) => recordCard({
        label: `最区${heroName(hero)}`, value: low.score.toFixed(1), row: low.item, kind: "hero-low",
        portrait: heroPortrait(hero), note: `通关 ${count} 局`,
      }))));
  }

  const titled = rows.flatMap((row) => row.titles.map((title) => ({ title, row })));
  if (titled.length) {
    view.append(el("h3", {}, "称号收藏家"),
      el("div", { class: "record-grid" }, [...groupBy(titled, (entry) => entry.title)].sort((a, b) => b[1].length - a[1].length).map(([title, entries]) => {
        const [, mine] = [...groupBy(entries, (entry) => entry.row.a)].sort((a, b) => b[1].length - a[1].length)[0];
        const latest = mine.reduce((a, b) => (runsById.get(b.row.m).t > runsById.get(a.row.m).t ? b : a)).row;
        return recordCard({ label: name("accolade", title), value: `${mine.length} 次`, row: latest,
          portrait: heroPortrait(latest.h), kind: "title", note: `全员共 ${entries.length} 次` });
      })));
  }
}

// ---------- 难度通关榜 / 选手 ----------

function playerSummaries(rows) {
  return [...groupBy(rows, (row) => row.a)].map(([account, items]) => {
    const cleared = items.map((row) => runsById.get(row.m)).filter((run) => run.won);
    return {
      account, items,
      heroes: [...groupBy(items, (row) => row.h)].sort((a, b) => b[1].length - a[1].length).map(([hero]) => hero),
      games: items.length,
      clears: cleared.length,
      top: cleared.length ? Math.max(...cleared.map((run) => run.lvl)) : null,
      perLevel: Object.fromEntries(levels.map((level) => [level, cleared.filter((run) => run.lvl === level).length])),
      bestScore: Math.max(...items.map((row) => row.score)),
    };
  });
}

const chevron = () => el("span", { class: "chevron", "aria-hidden": "true" }, "▸");
const playerDetail = { key: (player) => player.account, render: (player) => runList(player.items, false) };
const playerCell = (player) => el("span", { class: "who" }, chevron(), heroIcon(player.heroes[0]), playerName(player.account));

function renderClears(view) {
  view.append(heading("CLEARS", "难度通关榜", "clears"));
  const players = playerSummaries(visibleRows());
  if (!players.length) return view.append(empty());
  const rank = (player) => (player.top ?? -1) * 10000 + player.clears;
  view.append(sortableTable([
    { label: "选手", value: (p) => playerName(p.account), render: playerCell },
    { label: "最高通关", value: rank, render: (p) => (p.top == null ? el("span", { class: "dim" }, "—") : el("span", { class: "level-tag" }, levelName(p.top))) },
    ...[...levels].reverse().map((level) => ({ label: levelName(level), value: (p) => p.perLevel[level], render: (p) => p.perLevel[level] || el("span", { class: "dim" }, "·") })),
    { label: "通关", value: (p) => p.clears },
    { label: "局数", value: (p) => p.games },
    { label: "通关率", value: (p) => p.clears / p.games, render: (p) => pct(p.clears / p.games) },
    { label: "最佳最夯分", value: (p) => p.bestScore, render: (p) => p.bestScore.toFixed(1) },
  ], players, 1, playerDetail));
}

function renderPlayers(view) {
  view.append(heading("PLAYERS", "选手", "players"));
  const players = playerSummaries(visibleRows());
  if (!players.length) return view.append(empty());
  const avg = (key, digits = 0) => ({
    value: (p) => mean(p.items, key),
    render: (p) => (digits ? mean(p.items, key).toFixed(digits) : fmt(mean(p.items, key))),
  });
  view.append(sortableTable([
    { label: "选手", value: (p) => playerName(p.account), render: playerCell },
    { label: "常用英雄", value: (p) => p.heroes.length, render: (p) => el("span", { class: "hero-icons" }, p.heroes.slice(0, 4).map((hero) => heroIcon(hero))), sort: false },
    { label: "局数", value: (p) => p.games },
    { label: "通关率", value: (p) => p.clears / p.games, render: (p) => pct(p.clears / p.games) },
    { label: "场均伤害", ...avg((row) => row.dmg) },
    { label: "场均首领伤害", ...avg((row) => row.boss) },
    { label: "场均承受伤害", ...avg((row) => row.taken) },
    { label: "场均治疗", ...avg((row) => row.heal) },
    { label: "场均死亡", ...avg((row) => row.d, 1) },
    { label: "场均最夯分", ...avg((row) => row.score, 1) },
    { label: "称号", value: (p) => p.items.reduce((sum, row) => sum + row.titles.length, 0) },
  ], players, 2, playerDetail));
}

// ---------- 英雄 ----------

function renderHeroes(view) {
  view.append(heading("HEROES", "英雄", "players"));
  const rows = visibleRows();
  if (!rows.length) return view.append(empty());
  const heroes = [...groupBy(rows, (row) => row.h)].map(([hero, items]) => ({
    hero, items, top: best(items, (row) => row.score).item, won: items.filter((row) => runsById.get(row.m).won).length,
  }));
  view.append(sortableTable([
    { label: "英雄", value: (h) => heroName(h.hero), render: (h) => el("span", { class: "who" }, chevron(), heroIcon(h.hero), heroName(h.hero)) },
    { label: "局数", value: (h) => h.items.length },
    { label: "选手数", value: (h) => new Set(h.items.map((row) => row.a)).size },
    { label: "通关率", value: (h) => h.won / h.items.length, render: (h) => pct(h.won / h.items.length) },
    { label: "场均伤害", value: (h) => mean(h.items, (row) => row.dmg), render: (h) => fmt(mean(h.items, (row) => row.dmg)) },
    { label: "场均首领伤害", value: (h) => mean(h.items, (row) => row.boss), render: (h) => fmt(mean(h.items, (row) => row.boss)) },
    { label: "场均承受伤害", value: (h) => mean(h.items, (row) => row.taken), render: (h) => fmt(mean(h.items, (row) => row.taken)) },
    { label: "场均最夯分", value: (h) => mean(h.items, (row) => row.score), render: (h) => mean(h.items, (row) => row.score).toFixed(1) },
    { label: "最夯", value: (h) => h.top.score, render: (h) => `${playerName(h.top.a)} ${h.top.score.toFixed(1)}` },
  ], heroes, 1, { key: (h) => h.hero, render: (h) => runList(h.items) }));
}

// ---------- 装备·强化·纪念品 ----------

// entries: key -> {count, label, badge?}; line(key, entry) draws the second line; compare(key), when given, a note
// under the rate (the rate among all builds, on 全服出装).
function rateList(kind, counts, total, line, compare = null) {
  const entries = [...counts].sort((a, b) => b[1].count - a[1].count);
  const list = el("ol", { class: "rate-list" });
  const button = el("button", { type: "button", class: "more" });
  let shown = TOP;

  function draw() {
    list.replaceChildren(...entries.slice(0, shown).map(([key, entry]) => el("li", { style: `--rate:${(entry.count / total) * 100}%`, ...tip(kind, key) },
      entry.badge ?? icon(kind, key, { class: "item-icon" }) ?? el("span", { class: "item-icon blank" }),
      el("span", { class: "rate-main" },
        el("span", { class: "name" }, entry.label),
        line ? el("span", { class: "rate-line" }, line(key, entry)) : null),
      el("span", { class: "rate" }, pct(entry.count / total), el("small", {}, `${entry.count} 次`),
        compare ? el("small", { class: "compare" }, compare(key)) : null))));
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

// The most common keys of a counter, as icons with the name on hover.
function topIcons(kind, counter, limit = 4) {
  return [...counter].sort((a, b) => b[1] - a[1]).slice(0, limit).map(([key, count]) =>
    icon(kind, key, { class: "mini-icon", ...tip(kind, key, null, `×${count}`) }) ?? el("span", { class: "mini-text", ...tip(kind, key, null, `×${count}`) }, name(kind, key)));
}

const bump = (map, key) => map.set(key, (map.get(key) ?? 0) + 1);
const affixLabel = (key) => name("affix", key).replace(/^邪异 · /, "");

function renderBuilds(view) {
  view.append(heading("BUILDS", "装备·强化·纪念品", "builds"));
  const all = visibleRows();
  const heroes = [...groupBy(all, (row) => row.h)].sort((a, b) => b[1].length - a[1].length);
  view.append(el("div", { class: "filters build-filter" }, el("label", {}, "英雄 ", el("select", {
    onchange: (event) => {
      state.buildHero = event.target.value;
      render();
    },
  }, el("option", { value: "" }, "全部英雄"),
  heroes.map(([hero, items]) => el("option", { value: hero, selected: String(hero) === state.buildHero }, `${heroName(hero)}（${items.length} 局）`))))));
  const rows = state.buildHero ? all.filter((row) => String(row.h) === state.buildHero) : all;
  if (!rows.length) return view.append(empty());
  view.append(buildGrid(rows));
}

// How often each item, souvenir, enchantment and eldritch cost appears in rows (each once per player per run).
function tally(rows) {
  const items = new Map(), souvenirs = new Map(), enchants = new Map(), costs = new Map();
  const entry = (map, key, label) => {
    if (!map.has(key)) map.set(key, { count: 0, label, carriers: { item: new Map(), souvenir: new Map() }, enchants: new Map(), levels: [] });
    return map.get(key);
  };
  for (const row of rows) {
    const seen = new Set(); // each key counts once per player per run
    const once = (map, key, label) => {
      const target = entry(map, key, label);
      if (!seen.has(key)) target.count += 1;
      seen.add(key);
      return target;
    };
    for (const [list, kind, counter] of [[row.items, "item", items], [row.souv, "souvenir", souvenirs]]) {
      for (const [key, affixes] of list) {
        const carrier = once(counter, key, name(kind, key));
        for (const [affix, level, cost] of affixes) {
          const isCost = isEldritchCost(affix);
          const target = once(isCost ? costs : enchants, affix, affixLabel(affix));
          if (!isCost) bump(carrier.enchants, affix);
          bump(target.carriers[kind], key);
          target.levels.push(level ?? 1);
          if (cost) bump(once(costs, cost, affixLabel(cost)).carriers[kind], key);
        }
      }
    }
  }
  return { items, souvenirs, enchants, costs };
}

// The four rate lists of rows. baseline (more rows of the same hero) adds each key's rate among them.
function buildGrid(rows, baseline = null) {
  const { items, souvenirs, enchants, costs } = tally(rows);
  const base = baseline ? tally(baseline) : null;
  const compare = (group) => (base ? (key) => `全部 ${pct((base[group].get(key)?.count ?? 0) / baseline.length)}` : null);
  for (const [key, value] of [...enchants, ...costs]) {
    const eldritch = isEldritchCost(key);
    const top = Math.max(1, ...value.levels);
    value.badge = el("span", { class: `badge ${levelClass(top, eldritch)}`, title: eldritch ? "邪异代价" : `出现过的最高等级 ${top}` }, eldritch ? "邪" : `${top}`);
  }
  const carriersLine = (key, value) => [el("span", { class: "dim" }, "装在"), topIcons("item", value.carriers.item), topIcons("souvenir", value.carriers.souvenir)];
  const enchantLine = (key, value) => (value.enchants.size
    ? [el("span", { class: "dim" }, "常见强化"), [...value.enchants].sort((a, b) => b[1] - a[1]).slice(0, 2).map(([affix]) => el("span", { class: "mini-text", ...tip("affix", affix) }, affixLabel(affix)))]
    : el("span", { class: "dim" }, "通常不带强化"));

  // A souvenir's enchantments (affix_relic_<souvenir>_...) are put on other items.
  const souvenirLine = (key, value) => {
    const prefix = key.replace("item_dark_carnival_relic_", "item_dark_carnival_affix_relic_") + "_";
    const own = [...enchants].filter(([affix]) => affix.startsWith(prefix)).sort((a, b) => b[1].count - a[1].count).slice(0, 2);
    return own.length
      ? [el("span", { class: "dim" }, "它的强化"), own.map(([affix, entry]) => el("span", { class: "mini-text", ...tip("affix", affix) }, `${entry.label.replace(/^.+? · /, "")} ×${entry.count}`))]
      : el("span", { class: "dim" }, "还没人强化过它");
  };
  return el("div", { class: "build-grid" },
    el("section", {}, el("h3", {}, `装备 · ${items.size}`), ...rateList("item", items, rows.length, enchantLine, compare("items"))),
    el("section", {}, el("h3", {}, `纪念品 · ${souvenirs.size}`), ...rateList("souvenir", souvenirs, rows.length, souvenirLine, compare("souvenirs"))),
    el("section", {}, el("h3", {}, `强化 · ${enchants.size}`),
      ...rateList("affix", enchants, rows.length, carriersLine, compare("enchants")),
      el("h3", {}, `邪异代价 · ${costs.size}`),
      ...rateList("affix", costs, rows.length, carriersLine, compare("costs"))));
}

// ---------- 全服出装 ----------

// Public runs won on the top difficulty (rpg_public.py): the newest builds above one score, and the rates of the
// builds above another, next to the rates of all the hero's builds in the window.
const PUBLIC = "./data/public";
const publicCache = new Map();
const loadPublic = (path) => {
  if (!publicCache.has(path)) {
    publicCache.set(path, fetch(`${PUBLIC}/${path}`).then((response) => {
      // Before the first collection there is no index: nothing collected yet.
      if (response.status === 404 && path === "index.json") return { heroes: {} };
      if (!response.ok) throw new Error(`${path}: ${response.status}`);
      return response.json();
    }).catch((error) => {
      publicCache.delete(path);
      throw error;
    }));
  }
  return publicCache.get(path);
};
const DETAIL_CARDS = 5;

function publicCard(row, hero) {
  return el("article", { class: "loadout-card stranger" },
    el("header", {},
      el("img", { class: "loadout-portrait", src: heroSrc(hero), alt: "" }),
      el("div", {}, el("h3", {}, "路人"), el("span", { class: "dim" }, `${heroName(hero)} · ${dateTime(row.t)}`)),
      el("span", { class: "score-badge", title: "最夯分" }, row.score.toFixed(1))),
    row.titles.length ? el("div", { class: "titles" }, row.titles.map((title) => el("span", {}, name("accolade", title)))) : null,
    el("h4", {}, "装备与强化"),
    el("div", { class: "item-grid" },
      row.items.map(([key, affixes]) => itemTile(key, affixes)),
      row.souv.map(([key, affixes]) => itemTile(key, affixes, true))));
}

function scoreInput(label, key) {
  return el("label", {}, label, el("input", {
    type: "number", min: "0", max: "400", step: "10", value: String(state[key]), class: "score-input",
    onchange: (event) => {
      const value = Number(event.target.value);
      if (Number.isFinite(value) && value >= 0) state[key] = value;
      render();
    },
  }));
}

function renderPublic(view) {
  view.append(heading("PUBLIC BUILDS", "全服出装", "public"));
  const body = el("div", {}, el("p", { class: "empty" }, "正在读取全服对局……"));
  view.append(body);
  const drawn = ++state.publicDraw; // a later render replaces this one
  loadPublic("index.json").then(async (index) => {
    const heroes = Object.entries(index.heroes).map(([hero, count]) => [Number(hero), count]).sort((a, b) => b[1] - a[1]);
    if (!heroes.length) {
      if (drawn === state.publicDraw) body.replaceChildren(el("p", { class: "empty" },
        `还没有收集到${index.level == null ? "最高难度" : levelName(index.level)}通关的全服对局：新难度刚推出，打通的人还不多，每 2 小时会再找一次。`));
      return;
    }
    if (!heroes.some(([hero]) => hero === state.publicHero)) state.publicHero = heroes[0][0];
    // An even split of a won run scores 100 × (1 + 0.25 × level) (rpg_stats.scores): counted from there, shown in
    // full from a third above it.
    const even = 100 * (1 + 0.25 * index.level);
    state.statsMin ??= even;
    state.detailMin ??= Math.round((even * 4) / 3 / 10) * 10;
    const hero = state.publicHero;
    const { rows } = await loadPublic(`heroes/${hero}.json`);
    if (drawn !== state.publicDraw) return;
    const details = rows.filter((row) => row.score >= state.detailMin).slice(0, DETAIL_CARDS);
    const counted = rows.filter((row) => row.score >= state.statsMin);
    body.replaceChildren(
      el("p", { class: "dim" }, `全服公开对局里${levelName(index.level)}难度通关的最近 ${index.runs} 局`,
        index.first ? `（${day(index.first)}–${day(index.last)}）` : "", `，每局 4 名路人；每 2 小时更新，最多保留 ${index.window} 局。`),
      el("div", { class: "public-heroes", role: "list" }, heroes.map(([id, count]) => el("button", {
        type: "button", role: "listitem", class: id === hero ? "active" : "", title: `${heroName(id)} · ${count} 条出装`,
        onclick: () => {
          state.publicHero = id;
          render();
        },
      }, el("img", { src: heroSrc(id), alt: heroName(id), loading: "lazy" }), el("small", {}, String(count))))),
      el("div", { class: "filters public-filters" },
        el("strong", {}, heroName(hero)), el("span", { class: "dim" }, `${rows.length} 条出装`),
        scoreInput("详情最夯分 ≥ ", "detailMin"), scoreInput("统计最夯分 ≥ ", "statsMin")),
      el("h3", {}, `最近的高分出装 · ${details.length}`),
      details.length ? el("div", { class: "public-cards" }, details.map((row) => publicCard(row, hero)))
        : el("p", { class: "empty" }, `还没有最夯分 ${state.detailMin} 以上的${heroName(hero)}。`),
      el("h3", {}, `出装统计 · 最夯分 ${state.statsMin} 以上 ${counted.length} 条（全部 ${rows.length} 条）`),
      counted.length ? buildGrid(counted, rows) : el("p", { class: "empty" }, "这个分数以上还没有出装。"));
  }).catch((error) => {
    console.error(error);
    if (drawn === state.publicDraw) body.replaceChildren(el("p", { class: "empty" }, "全服出装数据读取失败，请稍后刷新。"));
  });
}

// ---------- 关卡 ----------

function roomBoss(room) {
  const short = room.replace(/^combat_\d+_/, "");
  return Object.keys(data.names.names?.boss ?? {}).find((boss) => boss.replace(/^npc_dota_(boss_)?/, "") === short);
}

function renderRooms(view) {
  view.append(heading("ROOMS", "关卡", "rooms"));
  const runs = visibleRuns();
  if (!runs.length) return view.append(empty());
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
        entry.stars.length ? el("span", { class: "stars" }, ` · ★ ${stars.toFixed(1)}`) : null));
  };
  view.append(el("h3", {}, "战斗关卡"),
    el("div", { class: "room-grid" }, sorted.filter(([room]) => !room.startsWith("bonus_")).map(card)),
    el("h3", {}, "奖励关卡"),
    el("div", { class: "room-grid" }, sorted.filter(([room]) => room.startsWith("bonus_")).map(card)));
}

// ---------- 小游戏 ----------

const MIN_PLAYS = 5; // plays a player needs to be ranked on a board
// The three things a player picks up in a mini-game, weighted alike: [key, label, class, format].
const PICKUPS = [
  ["gold", "金钱", "gold", (value) => fmt(value)],
  ["tomes", "属性书", "tome", (value) => value.toFixed(2)],
  ["lives", "心心", "heart", (value) => value.toFixed(2)],
];

// One pickup's board: every player's average per play, the ranked ones (MIN_PLAYS or more) first.
function pickupBoard([key, label, kind, show], plays) {
  const known = plays.filter((play) => play[key] != null);
  const head = el("header", {}, el("h3", {}, label),
    known.length ? el("span", { class: "board-total" }, `全员每次 ${show(mean(known, (play) => play[key]))}`) : null);
  if (!known.length) return el("section", { class: `pickup-board ${kind}` }, head, el("p", { class: "empty" }, "—"));
  const players = [...groupBy(known, (play) => play.row.a)].map(([account, own]) => {
    const sum = own.reduce((total, play) => total + play[key], 0);
    return { account, n: own.length, sum, avg: sum / own.length, ranked: own.length >= MIN_PLAYS };
  }).sort((a, b) => b.ranked - a.ranked || b.avg - a.avg);
  const ranked = players.filter((player) => player.ranked);
  const top = Math.max(...(ranked.length ? ranked : players).map((player) => player.avg), 0);
  let rank = 0;
  return el("section", { class: `pickup-board ${kind}` }, head,
    el("ol", {}, players.map((player) => el("li", { class: player.ranked ? "" : "few", style: `--w:${top ? Math.min(player.avg / top, 1) * 100 : 0}%` },
      el("span", { class: "rank" }, player.ranked ? String(++rank) : "·"),
      el("span", { class: "pickup-name" }, playerName(player.account)),
      el("span", { class: "pickup-value" }, show(player.avg), el("small", {}, `共 ${fmt(player.sum)} · ${player.n} 次`))))));
}

// One mini-game: the three pickups as equal tiles, and its champions.
function gameCard(game, plays) {
  const tiles = PICKUPS.map(([key, label, kind, show]) => {
    const known = plays.filter((play) => play[key] != null);
    if (!known.length) return el("div", { class: `pickup-tile ${kind} none` }, el("span", {}, label), el("strong", {}, "—"));
    const most = Math.max(...known.map((play) => play[key]));
    const holders = new Set(known.filter((play) => play[key] === most).map((play) => play.row.a));
    return el("div", { class: `pickup-tile ${kind}` }, el("span", {}, label), el("strong", {}, show(mean(known, (play) => play[key]))),
      ...(most > 0 ? [el("small", {}, `最多 ${fmt(most)}`), el("small", {}, holders.size === 1 ? playerName([...holders][0]) : `${holders.size} 人`)]
        : [el("small", {}, "没人捡到")]));
  });
  const wins = [...groupBy(plays.filter((play) => play.champion), (play) => play.row.a)].sort((a, b) => b[1].length - a[1].length);
  return el("article", { class: `bonus-game ${state.bonusGame === game ? "active" : ""}` },
    el("header", {}, el("strong", {}, name("room", game)),
      el("small", {}, `${new Set(plays.map((play) => play.row.m)).size} 局 · 每人分到 ${fmt(mean(plays, (play) => play.share))} 金`)),
    el("div", { class: "pickup-tiles" }, tiles),
    wins.length ? el("p", { class: "bonus-champ" }, `🏆 冠军最多 ${playerName(wins[0][0])} ${wins[0][1].length} 次 · 共 ${wins.reduce((sum, [, own]) => sum + own.length, 0)} 次`) : null);
}

function renderBonus(view) {
  view.append(heading("MINI GAMES", "小游戏", "bonus"));
  const plays = visibleRows().flatMap((row) => (row.bonus ?? []).map(([game, share, champion, gold, tomes, lives]) =>
    ({ row, game, share, champion, gold, tomes, lives })));
  if (!plays.length) return view.append(empty());
  const games = [...groupBy(plays, (play) => play.game)].sort((a, b) => b[1].length - a[1].length);
  if (!games.some(([game]) => game === state.bonusGame)) state.bonusGame = "";
  const chosen = state.bonusGame ? plays.filter((play) => play.game === state.bonusGame) : plays;
  view.append(
    el("div", { class: "chips bonus-chips" }, [["", "全部小游戏"], ...games.map(([game]) => [game, name("room", game)])].map(([game, label]) =>
      el("button", { type: "button", class: game === state.bonusGame ? "active" : "", onclick: () => {
        state.bonusGame = game;
        render();
      } }, label))),
    el("div", { class: "pickup-boards" }, PICKUPS.map((pickup) => pickupBoard(pickup, chosen))),
    el("h3", {}, "各个小游戏"),
    el("div", { class: "bonus-games" }, games.map(([game, own]) => gameCard(game, own))));
}

// ---------- 对局一览 ----------

const PAGE = 50;
// Games whose replay is not read yet: in matches.json without a summary. Loaded only for this tab.
let waiting = null;

function renderMatches(view) {
  view.append(heading("ALL RUNS", "对局一览", "runs"));
  if (waiting == null) {
    waiting = 0;
    fetch("./data/matches.json").then((response) => response.json()).then((index) => {
      waiting = index.matches.filter((row) => !row.summary).length;
      if (state.tab === "matches" && waiting) render();
    }).catch(() => {});
  }
  if (waiting) view.append(el("p", { class: "caption waiting-note" }, `另有 ${waiting} 局等待录像`));

  const roster = [...groupBy(stats.rows, (row) => row.a)].sort((a, b) => b[1].length - a[1].length);
  view.append(el("div", { class: "filters build-filter" }, el("label", {}, "选手 ", el("select", {
    onchange: (event) => {
      state.player = event.target.value;
      state.shown = PAGE;
      render();
    },
  }, el("option", { value: "" }, "全部选手"),
  roster.map(([account, rows]) => el("option", { value: account, selected: String(account) === state.player }, `${playerName(account)}（${rows.length} 局）`))))));

  const runs = visibleRuns()
    .filter((run) => !state.player || run.team.some(([account]) => String(account) === state.player))
    .sort((a, b) => b.t - a.t);
  if (!runs.length) return view.append(empty());

  const stars = (run) => run.rooms.reduce((sum, [, count]) => sum + Math.max(count, 0), 0);
  const member = ([account, hero, score]) => el("span", {
    class: `member ${account == null ? "" : "roster"}`,
    title: `${account == null ? "路人" : playerName(account)} · ${heroName(hero)} · 最夯分 ${score.toFixed(1)}`,
  }, heroIcon(hero), account == null ? "路人" : playerName(account));
  view.append(el("div", { class: "table-wrap" }, el("table", { class: "match-list" },
    el("thead", {}, el("tr", {}, ["时间", "难度", "结果", "星星", "用时", "队伍", "最夯分", ""].map((label) => el("th", { class: label === "队伍" ? "team-td" : null }, label)))),
    el("tbody", {}, runs.slice(0, state.shown).map((run) => {
      const top = Math.max(...run.team.filter(([account]) => account != null).map(([, , score]) => score));
      return el("tr", { class: "match-row", onclick: (event) => {
        if (!event.target.closest("a")) location.href = runHref(run.m);
      } },
      el("td", {}, dateTime(run.t)),
      el("td", {}, el("span", { class: "level-tag" }, levelName(run.lvl))),
      el("td", { class: run.won ? "won" : "lost" }, resultText(run)),
      el("td", {}, `★ ${stars(run)}`),
      el("td", {}, clock(run.time)),
      el("td", { class: "team-td" }, el("div", { class: "team-cell" }, [...run.team].sort((a, b) => (a[0] == null) - (b[0] == null)).map(member))),
      el("td", {}, top.toFixed(1)),
      el("td", {}, el("a", { class: "detail-link", href: runHref(run.m) }, "对局详情 →")));
    })))));
  if (runs.length > state.shown) {
    view.append(el("button", { class: "more", type: "button", onclick: () => {
      state.shown += PAGE;
      render();
    } }, `再显示 ${Math.min(PAGE, runs.length - state.shown)} 局（共 ${runs.length} 局）`));
  }
}

// ---------- 肉山宝宝 ----------

// Each roster player's progress toward winning 木偶王 (ascension_level 4, the in-game 5th level) or harder with every
// hero of the mode. The pool is every hero seen in the league runs or the server-wide 木偶王 clears.
const PUPPET_KING = 4;

function petHero(hero, run) {
  const image = el("img", { src: heroSrc(hero), alt: heroName(hero), loading: "lazy" });
  if (!run) return el("span", { class: "pet-hero", title: `${heroName(hero)} · 未通关` }, image);
  const title = `${heroName(hero)} · 首次通关 ${dateTime(run.t)} · ${levelName(run.lvl)}`;
  // A run without Valve's end-of-game summary has no page: only its difficulty, result and team are known.
  return run.bare
    ? el("span", { class: "pet-hero done", title: `${title} · 录像缺结算，难度读自录像` }, image)
    : el("a", { class: "pet-hero done", href: runHref(run.m), title }, image);
}

function renderRoshan(view) {
  view.append(heading("ROSHAN PET", "肉山宝宝进度一览", "roshan"));
  const body = el("div", {}, el("p", { class: "empty" }, "正在清点木偶王的战利品……"));
  view.append(body);
  loadPublic("index.json").then((index) => {
    const pool = new Set([...stats.runs, ...(stats.bare || [])].flatMap((run) => run.team.map(([, hero]) => hero))
      .concat(Object.keys(index.heroes).map(Number))
      .filter((hero) => hero > 0));
    // account -> hero -> the player's first qualifying clear with it.
    const clears = new Map(Object.keys(stats.players).map((account) => [Number(account), new Map()]));
    const bare = (stats.bare || []).map((run) => ({ ...run, bare: true }));
    for (const run of [...stats.runs, ...bare].filter((r) => r.won && r.lvl >= PUPPET_KING).sort((a, b) => a.t - b.t)) {
      for (const [account, hero] of run.team) {
        const done = clears.get(account);
        if (done && hero > 0 && !done.has(hero)) done.set(hero, run);
      }
    }
    // Heroes cleared by more players come first, so every row fills from the left and columns line up.
    const clearedBy = (hero) => [...clears.values()].filter((done) => done.has(hero)).length;
    const heroes = [...pool].sort((a, b) => clearedBy(b) - clearedBy(a) || heroName(a).localeCompare(heroName(b), "zh-CN"));
    const players = [...clears].sort(([a, x], [b, y]) => y.size - x.size || playerName(a).localeCompare(playerName(b), "zh-CN"));
    body.replaceChildren(el("ol", { class: "pet-board" }, players.map(([account, done]) => {
      const complete = done.size >= pool.size;
      return el("li", { class: `pet-row ${complete ? "complete" : ""}` },
        el("div", { class: "pet-who" },
          el("strong", {}, playerName(account)),
          complete ? el("span", { class: "pet-badge" }, "肉山宝宝") : null),
        el("div", { class: "pet-progress" },
          el("span", { class: "pet-count" }, el("b", {}, String(done.size)), ` / ${pool.size}`),
          el("span", { class: "pet-bar", role: "progressbar", "aria-valuemin": "0", "aria-valuemax": String(pool.size), "aria-valuenow": String(done.size) },
            el("i", { style: `width: ${(done.size / pool.size) * 100}%` }))),
        el("div", { class: "pet-heroes" }, heroes.map((hero) => petHero(hero, done.get(hero)))));
    })));
  }).catch((error) => {
    console.error(error);
    body.replaceChildren(el("p", { class: "empty" }, "全服英雄池读取失败，请稍后刷新。"));
  });
}

// ---------- page ----------

const VIEWS = { bonus: renderBonus, records: renderRecords, matches: renderMatches, clears: renderClears, players: renderPlayers, heroes: renderHeroes, builds: renderBuilds, public: renderPublic, rooms: renderRooms, roshan: renderRoshan };
const view = document.getElementById("view");

function render() {
  document.querySelectorAll("[role=tab]").forEach((tab) => tab.setAttribute("aria-selected", String(tab.dataset.tab === state.tab)));
  document.querySelectorAll("#levelChips button").forEach((chip) => chip.classList.toggle("active", String(state.level) === chip.dataset.level));
  // The difficulty and result filters are the roster's; 全服出装 has its own and 肉山宝宝 fixes them.
  document.getElementById("rosterFilters").hidden = state.tab === "public" || state.tab === "roshan";
  view.replaceChildren();
  VIEWS[state.tab](view);
}

// The open tab is kept in the address, so going back from a run page returns to it.
function readHash() {
  const tab = location.hash.slice(1);
  state.tab = TABS.includes(tab) ? tab : "records";
}

document.querySelectorAll("[role=tab]").forEach((tab) => tab.addEventListener("click", () => {
  history.replaceState(null, "", `#${tab.dataset.tab}`);
  state.tab = tab.dataset.tab;
  render();
}));
window.addEventListener("hashchange", () => {
  readHash();
  render();
});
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

readHash();
render();
