// Shared by the 迷乱奇境英雄榜 pages: data loading, names, icons and the small DOM helpers.
import { loadPlayerAliases } from "../shared-mmr.js?v=4";

export const FINAL_BOSS = "npc_dota_boss_cogliacci";
export const data = { stats: null, names: null, constants: null };

const load = (url) => fetch(url).then((response) => {
  if (!response.ok) throw new Error(`${url}: ${response.status}`);
  return response.json();
});

// Registered aliases replace Steam names, as on the main site; onAliases redraws when the service answers later.
export async function loadData(onAliases = () => {}) {
  const [stats, names, constants, aliases] = await Promise.all([
    load("./data/stats.json"),
    load("./data/names.json"),
    load("../data/constants.json"),
    loadPlayerAliases((fresh) => {
      Object.assign(data.stats.players, pick(fresh));
      onAliases();
    }),
  ]);
  Object.assign(data, { stats, names, constants });
  Object.assign(stats.players, pick(aliases));
  return data;
}

// Aliases for roster players only.
const pick = (aliases) => Object.fromEntries(Object.entries(aliases ?? {}).filter(([account]) => account in data.stats.players));

export const loadRun = (matchId) => load(`./data/runs/${matchId}.json`);

export function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value == null || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "style") node.style.cssText = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? "" : value);
  }
  node.append(...children.flat(Infinity).filter((child) => child != null && child !== false));
  return node;
}

export const fmt = (value) => Math.round(value ?? 0).toLocaleString("zh-CN");
export const pct = (value) => `${(value * 100).toFixed(value >= 0.1 || value === 0 ? 0 : 1)}%`;
export const clock = (seconds) => `${Math.floor(seconds / 60)}:${String(Math.round(seconds % 60)).padStart(2, "0")}`;
export const day = (unix) => new Date(unix * 1000).toLocaleDateString("zh-CN", { month: "numeric", day: "numeric" });
export const dateTime = (unix) => new Date(unix * 1000).toLocaleString("zh-CN", { dateStyle: "short", timeStyle: "short" });
export const runHref = (matchId) => `./run.html?id=${matchId}`;
// Every explanation lives on methods.html; pages only link to the section.
export const methodLink = (anchor) => el("a", { class: "method-link", href: `./methods.html#${anchor}` }, "说明");

export const name = (kind, key) => data.names.names?.[kind]?.[key] ?? key;
export const levelName = (level) => name("level", String(level));
export const heroName = (id) => data.constants.heroes?.[id]?.name ?? `英雄 ${id}`;
export const heroSrc = (id) => `../img/heroes/${id}.webp`;
export const playerName = (account) => data.stats.players[account] ?? String(account);
export const isEldritchCost = (key) => key.includes("_affix_eldritch_");

export function icon(kind, key, attrs = {}) {
  const src = data.names.icons?.[kind]?.[key];
  return src ? el("img", { src, alt: "", loading: "lazy", ...attrs }) : null;
}

export function heroIcon(id, attrs = {}) {
  return el("img", { class: "hero-icon", src: heroSrc(id), alt: heroName(id), title: heroName(id), loading: "lazy", ...attrs });
}

// ---------- hover text ----------

// What an item, souvenir or enchantment does (data/tips.json, rpg_tips.py), read on the first hover. Any element
// with tip(kind, key, level) shows it; a number that differs by level (⟦a/b/c/d⟧) shows the one for the level.
let tips = null;
let tipBox = null;
let tipFor = null;

export const tip = (kind, key, level = null, note = null) => ({ "data-tip": `${kind}|${key}`, "data-tip-level": level, "data-tip-note": note });

// Level n takes the min(n, count)-th number; without a level every number shows.
export const atLevel = (text, level) => text.replace(/⟦([^⟧]*)⟧/g, (_, list) => {
  const numbers = list.split("/");
  return level ? numbers[Math.min(level, numbers.length) - 1] : numbers.join("/");
});

export function tipContent(kind, key, level, note, blocks) {
  const pick = (text) => atLevel(text, level);
  return [
    el("div", { class: "tip-title" }, el("strong", {}, name(kind, key).replace(/^邪异 · /, "")),
      level ? el("span", { class: `tip-level ${levelClass(level, isEldritchCost(key))}` }, `等级 ${level}`) : null,
      note ? el("span", { class: "dim" }, note) : null),
    (blocks ?? []).map(([type, first, second]) => (type === "h" ? el("div", { class: "tip-heading" }, pick(first))
      : type === "v" ? el("div", { class: "tip-stat" }, el("span", {}, pick(first)), el("b", {}, pick(second)))
        : el("p", {}, pick(first)))),
    blocks ? null : el("p", { class: "dim" }, "游戏文件里没有它的说明。"),
  ];
}

function placeTip(target) {
  const box = target.getBoundingClientRect();
  const { width, height } = tipBox.getBoundingClientRect();
  const left = Math.min(Math.max(8, box.left), window.innerWidth - width - 8);
  const below = box.bottom + 6;
  const top = below + height > window.innerHeight - 8 && box.top - height - 6 > 8 ? box.top - height - 6 : below;
  tipBox.style.left = `${left}px`;
  tipBox.style.top = `${top}px`;
}

async function showTip(target) {
  tipFor = target;
  tips ??= load("./data/tips.json").then((payload) => payload.tips ?? {}).catch(() => ({}));
  const all = await tips;
  if (tipFor !== target) return;
  const [kind, key] = target.dataset.tip.split("|");
  const level = Number(target.dataset.tipLevel) || null;
  tipBox ??= document.body.appendChild(el("div", { class: "tip-box", role: "tooltip" }));
  tipBox.replaceChildren(...tipContent(kind, key, level, target.dataset.tipNote, all[kind]?.[key]).flat().filter(Boolean));
  tipBox.hidden = false;
  placeTip(target);
}

function hideTip() {
  tipFor = null;
  if (tipBox) tipBox.hidden = true;
}

// A tap on a touch screen fires mouseover too, so one listener serves both.
if (typeof document !== "undefined") {
  document.addEventListener("mouseover", (event) => {
    const target = event.target.closest?.("[data-tip]");
    if (target === tipFor) return;
    if (target) showTip(target);
    else hideTip();
  });
  window.addEventListener("scroll", hideTip, { passive: true });
}

// Enchantment levels 1-5 take the rarity colours; an eldritch cost has its own.
export const levelClass = (level, eldritch = false) => (eldritch ? "lvl-eldritch" : `lvl-${Math.min(Math.max(level ?? 1, 1), 5)}`);

export function affixChip(key, level, cost) {
  const eldritch = isEldritchCost(key);
  return el("li", { class: `enchant ${levelClass(level, eldritch)}`, ...tip("affix", key, level ?? 1) },
    el("span", { class: "enchant-level" }, eldritch ? "邪" : `${level ?? 1}`),
    el("span", { class: "enchant-name" }, name("affix", key).replace(/^邪异 · /, "")),
    cost ? el("span", { class: "enchant-cost", ...tip("affix", cost, level ?? 1) }, `代价：${name("affix", cost).replace(/^邪异 · /, "")}`) : null);
}

// An item with the enchantments on it, as the result screen shows them.
export function itemTile(key, affixes, souvenir = false) {
  const kind = souvenir ? "souvenir" : "item";
  return el("div", { class: `item-tile ${souvenir ? "souvenir" : ""}` },
    el("div", { class: "item-head", ...tip(kind, key) },
      icon(kind, key, { class: "item-art" }) ?? el("span", { class: "item-art blank" }),
      el("div", {}, el("strong", {}, name(kind, key)), souvenir ? el("small", {}, "纪念品") : null)),
    affixes.length ? el("ul", { class: "enchants" }, affixes.map(([affix, level, cost]) => affixChip(affix, level, cost))) : null);
}
