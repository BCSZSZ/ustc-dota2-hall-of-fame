// 迷乱奇境英雄榜: records, boards and build rates computed from data/stats.json (see rpg_stats.py).
import {
  FINAL_BOSS, clock, data, dateTime, day, el, fmt, heroIcon, heroName, heroSrc, icon, isEldritchCost, levelClass, levelName,
  loadData, name, pct, playerName, runHref,
} from "./rpg-core.js?v=1";

const { stats } = await loadData(() => render());
const TOP = 20; // rows a rate list shows before 展开全部
const runsById = new Map(stats.runs.map((run) => [run.m, run]));
const levels = [...new Set(stats.runs.map((run) => run.lvl))].sort((a, b) => a - b);
const TABS = ["records", "matches", "clears", "players", "heroes", "builds", "rooms", "bonus"];
const state = { tab: "records", level: null, wonOnly: false, buildHero: "", player: "", shown: 50 };
const kills = (row) => row.ck + row.cap + row.eli;
const resultText = (run) => (run.won ? "通关" : `止步第 ${run.rounds} 关`);

// ---------- helpers ----------

function heading(eyebrow, title, caption) {
  return el("div", { class: "panel-heading" },
    el("div", {}, el("p", { class: "eyebrow" }, eyebrow), el("h2", {}, title)),
    caption ? el("p", { class: "caption" }, caption) : null);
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
  ["单局最高伤害", (row) => row.dmg, "结算第一行的伤害"],
  ["单局最高首领伤害", (row) => row.boss],
  ["单局最高终局首领伤害", (row) => row.final, `对${name("boss", FINAL_BOSS)}`],
  ["单局最多承受伤害", (row) => row.taken],
  ["单局最多治疗", (row) => row.heal],
  ["单局最多击杀", kills, "小兵 + 队长 + 精英"],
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
  view.append(heading("HALL OF RECORDS", "奇境纪录", "单局纪录取所有光荣榜选手的单局最高值；英雄巅峰取每个英雄最夯分最高的一局，英雄谷底取每个英雄通关局里最夯分最低的一局。点卡片看那一局的完整结算。"));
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
    el("p", { class: "caption" },
      `最夯分 = 队内表现 × 难度 × 结果。队内表现按首领伤害 35%、伤害 30%、存活 15%、击杀 10%、治疗 10% 的队内占比加权，四人平分为 100；难度每级 +${stats.score.level_step * 100}%；未通关按走到的关卡折算（最低 50%）。`),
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
      el("p", { class: "caption" }, "只看通关的局：每个英雄最夯分最低的一局。两栏都按英雄名排序，每张卡片只和这个英雄自己比。"),
      el("div", { class: "record-grid" }, heroLow.map(({ hero, low, count }) => recordCard({
        label: `最区${heroName(hero)}`, value: low.score.toFixed(1), row: low.item, kind: "hero-low",
        portrait: heroPortrait(hero), note: `通关 ${count} 局`,
      }))));
  }

  const titled = rows.flatMap((row) => row.titles.map((title) => ({ title, row })));
  if (titled.length) {
    view.append(el("h3", {}, "称号收藏家"),
      el("p", { class: "caption" }, "游戏结算时颁发的官方称号，列出获得次数最多的选手；卡片打开他最近一次获得的那局。"),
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
  view.append(heading("CLEARS", "难度通关榜", "按最高通关难度排名，其次按通关次数。点选手展开他的每一局。"));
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
  view.append(heading("PLAYERS", "选手", "场均数值；点表头排序，点选手展开他的每一局。"));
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
  view.append(heading("HEROES", "英雄", "光荣榜选手使用每个英雄的表现；点英雄展开所有对局。"));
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

// entries: key -> {count, label, badge?}; line(key, entry) draws the second line.
function rateList(kind, counts, total, line) {
  const entries = [...counts].sort((a, b) => b[1].count - a[1].count);
  const list = el("ol", { class: "rate-list" });
  const button = el("button", { type: "button", class: "more" });
  let shown = TOP;

  function draw() {
    list.replaceChildren(...entries.slice(0, shown).map(([key, entry]) => el("li", { style: `--rate:${(entry.count / total) * 100}%` },
      entry.badge ?? icon(kind, key, { class: "item-icon" }) ?? el("span", { class: "item-icon blank" }),
      el("span", { class: "rate-main" },
        el("span", { class: "name" }, entry.label),
        line ? el("span", { class: "rate-line" }, line(key, entry)) : null),
      el("span", { class: "rate" }, pct(entry.count / total), el("small", {}, `${entry.count} 次`)))));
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
    icon(kind, key, { class: "mini-icon", title: `${name(kind, key)} ×${count}` }) ?? el("span", { class: "mini-text" }, name(kind, key)));
}

const bump = (map, key) => map.set(key, (map.get(key) ?? 0) + 1);
const affixLabel = (key) => name("affix", key).replace(/^邪异 · /, "");

function renderBuilds(view) {
  view.append(heading("BUILDS", "装备·强化·纪念品", "按局计算的出现率：一名选手一局里出现就算一次。录像只记录最后的选择，看不到当时给了哪些选项，所以这里是出现率而不是被选概率。"));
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
  for (const [key, value] of [...enchants, ...costs]) {
    const eldritch = isEldritchCost(key);
    const top = Math.max(1, ...value.levels);
    value.badge = el("span", { class: `badge ${levelClass(top, eldritch)}`, title: eldritch ? "邪异代价" : `出现过的最高等级 ${top}` }, eldritch ? "邪" : `${top}`);
  }
  const carriersLine = (key, value) => [el("span", { class: "dim" }, "装在"), topIcons("item", value.carriers.item), topIcons("souvenir", value.carriers.souvenir)];
  const enchantLine = (key, value) => (value.enchants.size
    ? [el("span", { class: "dim" }, "常见强化"), [...value.enchants].sort((a, b) => b[1] - a[1]).slice(0, 2).map(([affix]) => el("span", { class: "mini-text" }, affixLabel(affix)))]
    : el("span", { class: "dim" }, "通常不带强化"));

  // A souvenir's enchantments (affix_relic_<souvenir>_...) are put on other items.
  const souvenirLine = (key, value) => {
    const prefix = key.replace("item_dark_carnival_relic_", "item_dark_carnival_affix_relic_") + "_";
    const own = [...enchants].filter(([affix]) => affix.startsWith(prefix)).sort((a, b) => b[1].count - a[1].count).slice(0, 2);
    return own.length
      ? [el("span", { class: "dim" }, "它的强化"), own.map(([affix, entry]) => el("span", { class: "mini-text" }, `${entry.label.replace(/^.+? · /, "")} ×${entry.count}`))]
      : el("span", { class: "dim" }, "还没人强化过它");
  };
  view.append(el("div", { class: "build-grid" },
    el("section", {}, el("h3", {}, `装备 · ${items.size}`), ...rateList("item", items, rows.length, enchantLine)),
    el("section", {}, el("h3", {}, `纪念品 · ${souvenirs.size}`), ...rateList("souvenir", souvenirs, rows.length, souvenirLine)),
    el("section", {}, el("h3", {}, `强化 · ${enchants.size}`),
      el("p", { class: "caption" }, "徽记是出现过的最高强化等级，下面是它最常装在哪些装备上。"),
      ...rateList("affix", enchants, rows.length, carriersLine),
      el("h3", {}, `邪异代价 · ${costs.size}`),
      el("p", { class: "caption" }, "邪异强化附带的负面效果。"),
      ...rateList("affix", costs, rows.length, carriersLine))));
}

// ---------- 关卡 ----------

function roomBoss(room) {
  const short = room.replace(/^combat_\d+_/, "");
  return Object.keys(data.names.names?.boss ?? {}).find((boss) => boss.replace(/^npc_dota_(boss_)?/, "") === short);
}

function renderRooms(view) {
  view.append(heading("ROOMS", "关卡", "每个关卡被遇到的次数、在此止步的次数和平均星级，按通常出现的顺序排列。"));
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

const MIN_PLAYS = 5; // plays needed for the rate and average records

function renderBonus(view) {
  view.append(heading("MINI GAMES", "小游戏",
    "金钱、属性书和命是每人自己在小游戏里捡到的，从录像里的每一次拾取读出，四人加起来就是全队的数（平衡表演还有一部分奖励不是捡的，不算在个人里；英雄炮弹的金钱不是捡来的，所以只有属性书和命）。结算时四人分到的金钱一样多，只有独轮车大赛、平衡表演、神秘洗牌和马戏团大乱斗的第一名另多 200 或 400 金（并列时平分），冠军据此认定；英雄炮弹和环球旅行没有冠军。较早读过的对局要等重新解析录像后才有个人数据。"));
  const rows = visibleRows();
  // game -> { plays: [{row, share, champion, gold, tomes, lives}], contest }
  const games = new Map();
  for (const row of rows) {
    for (const [game, share, champion, gold, tomes, lives] of row.bonus ?? []) {
      if (!games.has(game)) games.set(game, { plays: [], contest: false });
      games.get(game).plays.push({ row, share, champion, gold, tomes, lives });
      if (champion) games.get(game).contest = true;
    }
  }
  if (!games.size) return view.append(empty());
  const order = [...games].sort((a, b) => b[1].plays.length - a[1].plays.length);
  // Averages over the plays whose replay was read for them.
  const average = (plays, key) => {
    const known = plays.filter((play) => play[key] != null);
    return known.length ? mean(known, (play) => play[key]) : null;
  };
  const one = (value) => (value == null ? "—" : value.toFixed(1));
  const summarize = (plays) => ({
    n: plays.length, wins: plays.filter((play) => play.champion).length,
    gold: average(plays, "gold"), tomes: average(plays, "tomes"), lives: average(plays, "lives"),
    tomeSum: plays.reduce((sum, play) => sum + (play.tomes ?? 0), 0),
    lifeSum: plays.reduce((sum, play) => sum + (play.lives ?? 0), 0),
    read: plays.filter((play) => play.tomes != null).length,
  });

  // One row per player, a column per game.
  const players = [...groupBy(rows, (row) => row.a).keys()].map((account) => {
    const byGame = Object.fromEntries(order.map(([game, entry]) => {
      const own = entry.plays.filter((play) => play.row.a === account);
      return [game, own.length ? summarize(own) : null];
    }));
    return { account, byGame };
  }).filter((player) => Object.values(player.byGame).some(Boolean));
  view.append(el("h3", {}, "选手 × 小游戏"),
    el("p", { class: "caption" }, "每格是平均每局捡到的金钱（英雄炮弹是属性书），下面是冠军次数和参加次数，再下面是平均每局的属性书和命；只有部分对局有个人数据时，平均只算这些局。点表头排序。"),
    sortableTable([
      { label: "选手", value: (player) => playerName(player.account) },
      ...order.map(([game, entry]) => ({
        label: name("room", game),
        value: (player) => player.byGame[game]?.gold ?? player.byGame[game]?.tomes ?? null,
        render: (player) => {
          const cell = player.byGame[game];
          if (!cell) return el("span", { class: "dim" }, "—");
          const main = cell.gold != null ? fmt(cell.gold) : cell.tomes != null ? `书 ${one(cell.tomes)}` : "—";
          return el("span", { class: "bonus-cell" }, el("strong", {}, main),
            el("small", {}, entry.contest ? `🏆 ${cell.wins} / ${cell.n}` : `${cell.n} 次`),
            cell.read ? el("small", {}, `${cell.read < cell.n ? `据 ${cell.read} 局：` : ""}书 ${one(cell.tomes)} · 命 ${one(cell.lives)}`) : null);
        },
      })),
    ], players, 1));

  for (const [game, entry] of order) {
    const plays = entry.plays;
    const runs = new Set(plays.map((play) => play.row.m)).size;
    const read = new Set(plays.filter((play) => play.tomes != null).map((play) => play.row.m)).size;
    const all = summarize(plays);
    view.append(el("h3", {}, name("room", game)),
      el("p", { class: "caption" }, [
        `出现在 ${runs} 局`, `每人平均分到 ${fmt(mean(plays, (play) => play.share))} 金`,
        read ? `${read} 局有个人数据：平均每人捡到 ${all.gold != null ? `${fmt(all.gold)} 金、` : ""}${one(all.tomes)} 本属性书、${one(all.lives)} 条命` : "还没有个人数据",
        entry.contest ? "" : "没有第一名奖励，所以没有冠军",
      ].filter(Boolean).join(" · ")));
    const cards = [];
    const richest = best(plays, (play) => play.gold);
    if (richest) cards.push(recordCard({ label: "单局捡钱最多", value: fmt(richest.score), row: richest.item.row, portrait: heroPortrait(richest.item.row.h) }));
    const bookish = best(plays, (play) => play.tomes);
    if (bookish) cards.push(recordCard({ label: "单局属性书最多", value: `${bookish.score} 本`, row: bookish.item.row, portrait: heroPortrait(bookish.item.row.h), kind: "boss" }));
    const perPlayer = [...groupBy(plays, (play) => play.row.a)].map(([account, own]) => ({ account, ...summarize(own) }));
    const playerCard = (label, value, player, note, kind = "") => el("div", { class: `record-card ${kind}` },
      el("span", { class: "portrait player-mark" }, playerName(player.account).slice(0, 1)),
      el("span", { class: "record-label" }, label), el("strong", {}, value),
      el("span", { class: "record-who" }, playerName(player.account)), el("small", {}, note));
    if (entry.contest) {
      const most = best(perPlayer, (player) => player.wins);
      if (most) cards.push(playerCard("冠军最多", `${most.score} 次`, most.item, `参加 ${most.item.n} 次 · 冠军率 ${pct(most.score / most.item.n)}`, "hero-best"));
      const rate = best(perPlayer.filter((player) => player.n >= MIN_PLAYS), (player) => player.wins / player.n);
      if (rate) cards.push(playerCard("冠军率最高", pct(rate.score), rate.item, `${rate.item.wins} / ${rate.item.n} 次 · 至少 ${MIN_PLAYS} 次`, "hero-best"));
    }
    const enough = perPlayer.filter((player) => player.read >= MIN_PLAYS);
    const rich = best(enough, (player) => player.gold);
    if (rich) cards.push(playerCard("平均捡钱最高", fmt(rich.score), rich.item, `${rich.item.read} 局有数据 · 至少 ${MIN_PLAYS} 局`));
    const tomes = best(perPlayer, (player) => player.tomeSum);
    if (tomes) cards.push(playerCard("属性书最多", `${tomes.score} 本`, tomes.item, `${tomes.item.read} 局 · 平均 ${one(tomes.item.tomes)} 本`, "boss"));
    const lives = best(perPlayer, (player) => player.lifeSum);
    if (lives) cards.push(playerCard("命最多", `${lives.score} 条`, lives.item, `${lives.item.read} 局 · 平均 ${one(lives.item.lives)} 条`, "boss"));
    view.append(el("div", { class: "record-grid" }, cards));
  }
}

// ---------- 对局一览 ----------

const PAGE = 50;
// Games whose replay is not read yet: in matches.json without a summary. Loaded only for this tab.
let waiting = null;

function renderMatches(view) {
  view.append(heading("ALL RUNS", "对局一览", "所有已读出结算的对局，新的在前；点一行看那一局的完整结算。"));
  if (waiting == null) {
    waiting = 0;
    fetch("./data/matches.json").then((response) => response.json()).then((index) => {
      waiting = index.matches.filter((row) => !row.summary).length;
      if (state.tab === "matches" && waiting) render();
    }).catch(() => {});
  }
  if (waiting) view.append(el("p", { class: "caption waiting-note" }, `另有 ${waiting} 局还在等录像，读出结算后会出现在这里。`));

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

// ---------- page ----------

const VIEWS = { bonus: renderBonus, records: renderRecords, matches: renderMatches, clears: renderClears, players: renderPlayers, heroes: renderHeroes, builds: renderBuilds, rooms: renderRooms };
const view = document.getElementById("view");

function render() {
  document.querySelectorAll("[role=tab]").forEach((tab) => tab.setAttribute("aria-selected", String(tab.dataset.tab === state.tab)));
  document.querySelectorAll("#levelChips button").forEach((chip) => chip.classList.toggle("active", String(state.level) === chip.dataset.level));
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
