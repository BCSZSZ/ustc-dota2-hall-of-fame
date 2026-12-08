// One 迷乱奇境 run: its rooms, the team's numbers side by side, and each player's items with their enchantments.
import {
  FINAL_BOSS, clock, data, dateTime, el, fmt, heroName, heroSrc, icon, itemTile, levelName, loadData, loadRun, name,
  pct, playerName,
} from "./rpg-core.js?v=1";

const matchId = Number(new URLSearchParams(location.search).get("id"));
const hero = document.getElementById("runHero");
const main = document.getElementById("runMain");

function fail(message) {
  hero.replaceChildren(el("p", { class: "eyebrow" }, "DARK CARNIVAL · 对局详情"), el("h1", {}, "找不到这局"),
    el("p", { class: "lede" }, message, " ", el("a", { href: "./" }, "回到英雄榜")));
}

const SOURCE_NAMES = { attack: "普通攻击", regen: "生命恢复" };

function sourceName(key) {
  if (SOURCE_NAMES[key]) return SOURCE_NAMES[key];
  for (const kind of ["ability", "item", "souvenir"]) {
    if (data.names.names?.[kind]?.[key]) return name(kind, key);
  }
  return key;
}

function sourceIcon(key) {
  return icon("ability", key) ?? icon("item", key) ?? icon("souvenir", key) ?? el("span", { class: "source-blank" });
}

// ---------- rooms ----------

function roomBoss(room) {
  const short = room.replace(/^combat_\d+_/, "");
  return Object.keys(data.names.names?.boss ?? {}).find((boss) => boss.replace(/^npc_dota_(boss_)?/, "") === short);
}

function roomTrack(summary) {
  const rooms = summary.round_list ?? [];
  const lostAt = summary.won_game ? -1 : rooms.length - 1;
  return el("ol", { class: "room-track" }, rooms.map((room, index) => {
    const bonus = room.encounter_name.startsWith("bonus_");
    const boss = roomBoss(room.encounter_name);
    const stars = room.stars_earned > 0 ? room.stars_earned : 0;
    return el("li", { class: ["room-node", bonus && "bonus", boss && "boss", index === lostAt && "lost-here"].filter(Boolean).join(" ") },
      el("span", { class: "node" }, (boss && icon("boss", boss)) || String(room.round ?? index + 1)),
      el("span", { class: "room-name" }, name("room", room.encounter_name)),
      bonus ? el("span", { class: "room-note" }, "奖励关")
        : el("span", { class: "stars", "aria-label": `${stars} 星` }, "★".repeat(stars), el("span", { class: "dim" }, "★".repeat(Math.max((room.max_stars ?? 3) - stars, 0)))),
      room.gold_earned ? el("span", { class: "room-note" }, `${fmt(room.gold_earned)} 金`) : null);
  }));
}

// ---------- team numbers ----------

const kills = (player) => (player.creep_kills ?? 0) + (player.captain_kills ?? 0) + (player.elite_kills ?? 0);

function teamTable(slots, summary) {
  const bosses = [...new Set(slots.flatMap((slot) => (slot.player.boss_damage_list ?? []).map((boss) => boss.unit)))]
    .sort((a, b) => (a === FINAL_BOSS) - (b === FINAL_BOSS));
  const bossDamage = (slot, unit) => (slot.player.boss_damage_list ?? []).find((boss) => boss.unit === unit)?.damage ?? 0;
  const rows = [
    ["最夯分", (slot) => slot.score, (value) => value.toFixed(1), { title: "队内表现 × 难度 × 结果，四人平分为 100" }],
    ["伤害", (slot) => slot.player.hero_damage ?? 0],
    ["召唤物伤害", (slot) => slot.player.unit_damage ?? 0],
    ["首领伤害", (slot) => slot.player.boss_damage ?? 0],
    ["承受伤害", (slot) => slot.player.damage_taken ?? 0],
    ["治疗", (slot) => slot.player.healing ?? 0],
    ["击杀", (slot) => kills(slot.player), null, { detail: (slot) => `小兵 ${fmt(slot.player.creep_kills)} · 队长 ${fmt(slot.player.captain_kills)} · 精英 ${fmt(slot.player.elite_kills)}` }],
    ["死亡", (slot) => slot.player.deaths ?? 0, null, { lowBest: true }],
    ...bosses.map((unit) => [name("boss", unit), (slot) => bossDamage(slot, unit), null, { boss: unit }]),
  ];
  return el("div", { class: "table-wrap team-table" }, el("table", {},
    el("thead", {}, el("tr", {}, el("th", {}, ""), slots.map((slot) => el("th", { class: slot.account ? "" : "stranger" },
      el("img", { class: "team-portrait", src: heroSrc(slot.hero), alt: "" }),
      el("span", { class: "team-name" }, slot.account ? playerName(slot.account) : "路人"),
      el("span", { class: "dim" }, heroName(slot.hero)))))),
    el("tbody", {}, rows.map(([label, value, show, options = {}], index) => {
      const values = slots.map(value);
      const total = values.reduce((sum, item) => sum + item, 0);
      const top = options.lowBest ? Math.min(...values) : Math.max(...values);
      const first = index === 0 || (options.boss && options.boss === bosses[0]);
      return el("tr", { class: [options.boss && "boss-row", first && options.boss && "group-start"].filter(Boolean).join(" ") },
        el("th", { scope: "row", title: options.title ?? null },
          options.boss ? icon("boss", options.boss, { class: "row-icon" }) : null, label),
        slots.map((slot, slotIndex) => {
          const own = values[slotIndex];
          return el("td", { class: own === top && total > 0 ? "best" : "", title: options.detail?.(slot) ?? null },
            el("span", { class: "cell-value" }, show ? show(own) : fmt(own)),
            !options.lowBest && total > 0 ? el("span", { class: "share" }, pct(own / total)) : null,
            el("span", { class: "bar", style: `--w:${top > 0 && !options.lowBest ? (own / Math.max(...values)) * 100 : 0}%` }));
        }));
    }))));
}

// ---------- loadouts ----------

function breakdown(list, field) {
  const total = list.reduce((sum, entry) => sum + (entry[field] ?? 0), 0);
  const rows = [...list].filter((entry) => entry[field] > 0).sort((a, b) => b[field] - a[field]).slice(0, 6);
  return el("ol", { class: "sources" }, rows.map((entry) => el("li", { style: `--w:${(entry[field] / rows[0][field]) * 100}%` },
    sourceIcon(entry.ability),
    el("span", { class: "source-name" }, sourceName(entry.ability), entry.is_hero === 0 ? el("small", {}, " 召唤物") : null),
    el("span", { class: "source-value" }, fmt(entry[field]), el("small", {}, pct(entry[field] / total))))));
}

function loadout(slot, titles) {
  const items = [...(slot.player.item_list ?? [])].sort((a, b) => (a.souvenir - b.souvenir) || (a.slot ?? 99) - (b.slot ?? 99));
  const affixes = (item) => (item.affix_list ?? []).map((affix) => [affix.name, affix.level, affix.eldritch_affix]);
  return el("article", { class: `loadout-card ${slot.account ? "" : "stranger"}` },
    el("header", {},
      el("img", { class: "loadout-portrait", src: heroSrc(slot.hero), alt: "" }),
      el("div", {}, el("h3", {}, slot.account ? playerName(slot.account) : "路人"), el("span", { class: "dim" }, heroName(slot.hero))),
      el("span", { class: "score-badge", title: "最夯分" }, slot.score.toFixed(1))),
    titles.length ? el("div", { class: "titles" }, titles.map((title) => el("span", {}, name("accolade", title)))) : null,
    el("h4", {}, "装备与强化"),
    el("div", { class: "item-grid" }, items.map((item) => itemTile(item.name, affixes(item), Boolean(item.souvenir)))),
    el("div", { class: "loadout-columns" },
      el("section", {}, el("h4", {}, "技能"),
        el("ul", { class: "abilities" }, (slot.player.ability_list ?? []).map((ability) => el("li", {},
          icon("ability", ability.name) ?? el("span", { class: "source-blank" }),
          el("span", {}, name("ability", ability.name)),
          el("span", { class: "pips", "aria-label": `等级 ${ability.level}` }, Array.from({ length: Math.max(ability.level ?? 0, 0) }, () => el("i")))))),
        slot.player.has_scepter || slot.player.has_shard ? el("p", { class: "dim" }, [slot.player.has_scepter && "阿哈利姆神杖", slot.player.has_shard && "阿哈利姆魔晶"].filter(Boolean).join(" · ")) : null),
      el("section", {}, el("h4", {}, "伤害来源"), breakdown(slot.player.damage_list ?? [], "damage")),
      (slot.player.healing_list ?? []).length ? el("section", {}, el("h4", {}, "治疗来源"), breakdown(slot.player.healing_list, "healing")) : null));
}

// ---------- page ----------

async function start() {
  if (!matchId) return fail("链接里没有对局编号。");
  let run;
  try {
    // Nicknames that arrive late redraw the page.
    [, run] = await Promise.all([loadData(() => draw(run)), loadRun(matchId)]);
  } catch (error) {
    console.error(error);
    return fail("这局的结算还没有读取，或者编号不对。");
  }
  draw(run);
}

function draw(run) {
  const summary = run.summary;
  const meta = data.stats.runs.find((entry) => entry.m === matchId);
  const startTime = meta?.t;
  const roster = (account) => (account != null && String(account) in data.stats.players ? account : null);
  const slots = Object.entries(summary.player_list).sort(([a], [b]) => a - b).map(([playerId, player]) => ({
    id: Number(playerId), player,
    account: roster(run.players?.[playerId]?.account_id),
    hero: run.players?.[playerId]?.hero_id,
    score: meta?.team?.[Number(playerId)]?.[2] ?? 0,
  })).sort((a, b) => (b.account != null) - (a.account != null)); // league players first
  const titles = {};
  for (const entry of summary.accolade_list ?? []) (titles[entry.player_id] ??= []).push(entry.accolade);
  const rooms = summary.round_list ?? [];
  const stars = rooms.reduce((sum, room) => sum + Math.max(room.stars_earned ?? 0, 0), 0);
  const maxStars = rooms.filter((room) => !room.encounter_name.startsWith("bonus_")).reduce((sum, room) => sum + (room.max_stars ?? 3), 0);

  document.title = `${levelName(summary.ascension_level)} ${summary.won_game ? "通关" : "止步"} · 迷乱奇境英雄榜`;
  hero.replaceChildren(
    el("a", { class: "back-link", href: "./" }, "← 迷乱奇境英雄榜"),
    el("p", { class: "eyebrow" }, `DARK CARNIVAL · ${startTime ? dateTime(startTime) : `#${matchId}`}`),
    el("h1", {}, levelName(summary.ascension_level)),
    el("p", { class: `result-pill ${summary.won_game ? "won" : "lost"}` },
      summary.won_game ? "通关" : `止步第 ${summary.rounds_played} 关 · ${name("room", rooms.at(-1)?.encounter_name)}`),
    el("ul", { class: "hero-stats" }, [
      [clock(summary.game_time ?? 0), "用时"],
      [`${summary.rounds_played}`, "关卡"],
      [`${stars} / ${maxStars}`, "星星"],
      [fmt(slots.reduce((sum, slot) => sum + (slot.player.boss_damage ?? 0), 0)), "队伍首领伤害"],
    ].map(([value, label]) => el("li", {}, el("strong", {}, value), el("span", {}, label)))),
    el("p", { class: "lede" }, el("a", { href: `https://www.opendota.com/matches/${matchId}`, target: "_blank", rel: "noopener" }, `OpenDota #${matchId}`)));

  main.replaceChildren(
    el("section", { class: "panel" }, el("div", { class: "panel-heading" }, el("div", {}, el("p", { class: "eyebrow" }, "ROUTE"), el("h2", {}, "关卡进程"))),
      roomTrack(summary)),
    el("section", { class: "panel" },
      el("div", { class: "panel-heading" }, el("div", {}, el("p", { class: "eyebrow" }, "SCOREBOARD"), el("h2", {}, "队伍数据")),
        el("p", { class: "caption" }, "金色是该项全队第一；百分比是占全队的比例。路人只在这里出现，不进入榜单。")),
      teamTable(slots, summary)),
    el("section", { class: "panel" },
      el("div", { class: "panel-heading" }, el("div", {}, el("p", { class: "eyebrow" }, "LOADOUT"), el("h2", {}, "出装与强化")),
        el("p", { class: "caption" }, "每件装备下方是它身上的强化，数字为强化等级；邪异强化附带的代价单独标出。")),
      el("div", { class: "loadouts" }, slots.map((slot) => loadout(slot, titles[slot.id] ?? [])))));
}

start();
