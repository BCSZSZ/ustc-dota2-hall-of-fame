// 肉山宝宝: each roster player's progress toward winning 木偶王 (or harder) with every hero of the mode.
import { dateTime, el, heroName, heroSrc, levelName, loadData, methodLink, playerName, runHref } from "./rpg-core.js?v=3";

const PUPPET_KING = 4; // ascension_level of 木偶王, the in-game 5th level; 疯魔 1-5 above it count too
const [{ stats }, publicIndex] = await Promise.all([
  loadData(() => render()),
  fetch("./data/public/index.json").then((response) => (response.ok ? response.json() : { heroes: {} })),
]);

// The mode's hero pool: every hero seen in the league runs or the server-wide 木偶王 clears.
const pool = new Set([
  ...stats.runs.flatMap((run) => run.team.map(([, hero]) => hero)),
  ...Object.keys(publicIndex.heroes ?? {}).map(Number),
].filter((hero) => hero > 0));

// account -> hero -> that player's first 木偶王-or-harder clear with the hero.
const clears = new Map(Object.keys(stats.players).map((account) => [Number(account), new Map()]));
const qualifying = stats.runs.filter((run) => run.won && run.lvl >= PUPPET_KING).sort((a, b) => a.t - b.t);
for (const run of qualifying) {
  for (const [account, hero] of run.team) {
    const done = clears.get(account);
    if (done && hero > 0 && !done.has(hero)) done.set(hero, run);
  }
}

// Heroes cleared by more players come first, so every row fills from the left and columns line up.
const clearedBy = (hero) => [...clears.values()].filter((heroes) => heroes.has(hero)).length;
const heroes = [...pool].sort((a, b) => clearedBy(b) - clearedBy(a) || heroName(a).localeCompare(heroName(b), "zh-CN"));

function heroCell(hero, run) {
  const image = el("img", { src: heroSrc(hero), alt: heroName(hero), loading: "lazy" });
  return run
    ? el("a", { class: "pet-hero done", href: runHref(run.m), title: `${heroName(hero)} · 首次通关 ${dateTime(run.t)} · ${levelName(run.lvl)}` }, image)
    : el("span", { class: "pet-hero", title: `${heroName(hero)} · 未通关` }, image);
}

function render() {
  const players = [...clears].map(([account, done]) => ({ account, done }))
    .sort((a, b) => b.done.size - a.done.size || playerName(a.account).localeCompare(playerName(b.account), "zh-CN"));
  const view = document.getElementById("view");
  view.replaceChildren(
    el("div", { class: "panel-heading" },
      el("div", {}, el("p", { class: "eyebrow" }, "ROSHAN PET"), el("h2", {}, "木偶王全英雄通关", methodLink("roshan"))),
      el("p", { class: "caption" }, `在木偶王或更高难度用 ${pool.size} 个英雄各通关一次。彩色是已通关的英雄（点开是首次通关那局），灰色是还没通关的。`)),
    el("ol", { class: "pet-board" }, players.map(({ account, done }) => {
      const complete = done.size >= pool.size;
      return el("li", { class: `pet-row ${complete ? "complete" : ""}` },
        el("div", { class: "pet-who" },
          el("strong", {}, playerName(account)),
          complete ? el("span", { class: "pet-badge" }, "肉山宝宝") : null),
        el("div", { class: "pet-progress" },
          el("span", { class: "pet-count" }, el("b", {}, String(done.size)), ` / ${pool.size}`),
          el("span", { class: "pet-bar", role: "progressbar", "aria-valuemin": "0", "aria-valuemax": String(pool.size), "aria-valuenow": String(done.size) },
            el("i", { style: `width: ${(done.size / pool.size) * 100}%` }))),
        el("div", { class: "pet-heroes" }, heroes.map((hero) => heroCell(hero, done.get(hero)))));
    })),
  );
}

const counts = [...clears.values()].map((done) => done.size);
document.getElementById("heroStats").append(...[
  [counts.filter((count) => count >= pool.size).length, "人已获得肉山宝宝"],
  [counts.filter((count) => count > 0).length, "人有木偶王通关"],
  [clears.size, "名光荣榜选手"],
  [pool.size, "个可选英雄"],
].map(([value, label]) => el("li", {}, el("strong", {}, String(value)), el("span", {}, label))));
document.getElementById("generated").textContent = `更新于 ${new Date(stats.generated_at_utc).toLocaleString("zh-CN")}`;
render();
