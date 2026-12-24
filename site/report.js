// The annual report: report.html?id=<account_id> is one player's boards, without id the league's, ending in the list of players.
// Red boards (红榜) commend on gold-flecked paper; white boards (白榜) criticise as an official notice.

import { loadDeaths } from "./deaths.js?v=9";
import { buildReport, FULL_REPORT_GAMES, seasonOf, sessionOf } from "./report-model.js?v=2";
import { el, formatDuration, hero, isListed, item, loadData, matchHref, playerHref, playerName, state } from "./stats-core.js?v=32";

const YEAR = 2026;
const wall = document.querySelector("#wall");
const accountId = Number(new URLSearchParams(location.search).get("id"));

// The session's date everywhere, as on the roll: a game after midnight belongs to the evening before.
const dayText = (date) => {
  const [, month, day] = date.split("-").map(Number);
  return `${month} 月 ${day} 日`;
};
const dayOf = (match) => dayText(sessionOf(match.start_time));
const clock = (seconds) => new Intl.DateTimeFormat("zh-CN", { timeZone: "Asia/Tokyo", hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).format(new Date(seconds * 1000));
const shortDate = (date) => date.slice(5).replace("-", "/");
const score = (value) => Math.round(value);

// ---------- 部件 ----------

const board = (kind, name, ...content) => el("section", { class: `board ${kind}`, "aria-label": name }, content);
const verse = (text) => el("p", { class: "verse brush" }, text);
const big = (value, unit) => el("p", { class: "big" }, el("b", {}, value), unit ? el("span", {}, unit) : null);

// A hero portrait printed in one ink: halftone dots, so the 128 px picture holds up at poster size.
const print = (id, ...marks) => el("figure", { class: "print", role: "img", "aria-label": hero(id).name },
  el("span", { class: "dots" }, el("img", { src: `./img/heroes/${id}.webp`, alt: "" })), marks);

const kdaRow = ({ k, d, a }) => el("dl", { class: "kda" },
  [["杀", k], ["死", d], ["助", a]].map(([label, value]) => el("div", {}, el("dd", {}, value ?? 0), el("dt", {}, label))));

const resultSeal = (win) => el("span", { class: "seal brush", title: win ? "胜" : "负" }, win ? "胜" : "负");

// A small one-ink picture without the dots, for lists: a hero (16:9) or an item (4:3).
const tile = (kind, key, name, count) => el("figure", { class: `print tile ${kind}`, role: "img", "aria-label": count > 1 ? `${name} ${count} 次` : name },
  el("span", { class: "dots" }, el("img", { src: `./img/${kind}/${key}.webp`, alt: "" })), count > 1 ? el("b", {}, `×${count}`) : null);

// The round office stamp: ring text on a circle, a star, what the stamp is for under it.
function officeStamp(purpose) {
  const stamp = el("span", { class: "stamp", "aria-hidden": "true" });
  const star = Array.from({ length: 10 }, (_, i) => {
    const angle = -Math.PI / 2 + (i * Math.PI) / 5;
    const radius = i % 2 ? 7.6 : 20;
    return `${(60 + radius * Math.cos(angle)).toFixed(1)},${(60 + radius * Math.sin(angle)).toFixed(1)}`;
  }).join(" ");
  stamp.innerHTML = `<svg viewBox="0 0 120 120"><defs><path id="ring-${purpose}" d="M60 60m-41 17a44.5 44.5 0 1 1 82 0"/></defs>
    <circle cx="60" cy="60" r="56" fill="none" stroke="currentColor" stroke-width="4"/><polygon points="${star}" fill="currentColor"/>
    <text font-size="15.5" fill="currentColor" text-anchor="middle"><textPath href="#ring-${purpose}" startOffset="50%">科大内战办公室</textPath></text>
    <text x="60" y="98" font-size="10.5" fill="currentColor" text-anchor="middle">${purpose}</text></svg>`;
  return stamp;
}

const signature = (purpose) => el("p", { class: "sign" }, "科大内战办公室", el("br"), `${YEAR} 年 12 月`, officeStamp(purpose));

// Tally marks: one 正 for every five.
const STROKES = ["M5 7L36 5", "M21 6L20 34", "M21 19L34 18", "M9 18L10 34", "M2 35L39 33"];
function tally(count) {
  const marks = el("span", { class: "tally", role: "img", "aria-label": `${count} 次` });
  marks.innerHTML = Array.from({ length: Math.ceil(count / STROKES.length) }, (_, group) =>
    `<svg viewBox="0 0 41 40">${STROKES.slice(0, count - group * STROKES.length).map((path) => `<path d="${path}"/>`).join("")}</svg>`).join("");
  return marks;
}

// ---------- 个人版 ----------

function coverBoard(row) {
  const { match, player, won } = row.first;
  return board("red cover", "封面和首战",
    el("header", {}, el("p", { class: "kicker" }, `${YEAR} 科大内战年报`), el("h1", { class: "brush" }, "光荣榜"), el("p", { class: "name" }, playerName(row.accountId))),
    el("div", { class: "scene" },
      print(player.hero, resultSeal(won)),
      kdaRow(player),
      el("p", { class: "say" }, `${dayOf(match)}，你用${hero(player.hero).name}第一次上榜，`, won ? "开门红。" : "榜上写的是另一队。")),
    verse(won ? "春风得意马蹄疾，一日推平对面家" : "初闻不知局中意，再听已是局中人"));
}

function rollBoard(row, report) {
  const came = new Map(row.nights.map((night) => [night.date, night]));
  const days = report.sessions.size;
  const say = row.nights.length === days && days > 1 ? `${days} 个比赛日一天没落，点名可以直接跳过你。`
    : row.nights.length * 10 >= days * 7 ? `${row.nights.length} 个比赛日都有你，剩下 ${days - row.nights.length} 天算你调休。`
      : row.nights.length * 2 >= days ? "场子热不热，先看你来没来。"
        : row.nights.length > 1 ? "不是天天来，来了就当真打。" : "露了一面，也算在册。";
  return board("white roll", "出勤",
    el("header", {}, el("h2", { class: "office" }, "内战办公室点名册"), el("p", { class: "docket" }, `内战勤〔${YEAR}〕2 号`), el("p", { class: "name" }, playerName(row.accountId))),
    el("div", { class: "scene" },
      el("ol", { class: "days", style: `--cols: ${days <= 12 ? 4 : days <= 30 ? 6 : 8}` }, [...report.sessions].map(([date, held]) => {
        const night = came.get(date);
        return el("li", { class: night ? null : "away" }, el("span", {}, shortDate(date)), el("b", { class: "brush" }, night ? "到" : "缺"), el("span", {}, `${night?.games.length ?? 0}/${held} 场`));
      })),
      big(row.games, "场"),
      el("p", { class: "say" }, say),
      el("p", { class: "what" }, `全年 ${report.matches.length} 场，出勤排第 ${row.attendance}`, el("br"), `在场上一共待了 ${row.hours.toFixed(1)} 小时`),
      signature("考勤专用章")),
    verse("月上柳梢头，人约开黑后"));
}

function recordBoard(row) {
  const run = row.winRun.length >= 3 && row.winRun.length >= row.lossRun.length ? row.winRun : row.lossRun.length >= 3 ? row.lossRun : [];
  const [from, to] = [run[0], run.at(-1)].map((game) => game && shortDate(sessionOf(game.match.start_time)));
  // Marks as large as the fullest night and the number of nights allow.
  const mark = Math.min(11, 67 / Math.max(...row.nights.map((night) => night.games.length)) - 1.1, 66 / row.nights.length - 1.8);
  const say = !run.length ? "连胜没过三，连败也没过三，稳得像排练过。"
    : run[0].won ? (run.length >= 5 ? `最长 ${run.length} 连胜，那几把对面想 ban 的不是英雄，是你。` : `最长 ${run.length} 连胜，那几把谁和你一队，谁就算沾光。`)
      : run.length >= 5 ? `最长 ${run.length} 连败，每一把你都坐下来打完了，这叫牌品。` : `最长 ${run.length} 连败，队友换了几轮，有一个人始终没换，先不点名。`;
  return board("red record", "战绩轨迹",
    el("header", {}, el("h2", { class: "brush" }, "战绩"), el("p", { class: "name" }, playerName(row.accountId))),
    el("div", { class: "scene" },
      el("p", { class: "big mid" }, el("b", {}, `${row.wins} 胜 ${row.losses} 负`)),
      el("ol", { class: "nights", style: `--mark: ${mark.toFixed(2)}` }, row.nights.map(({ date, games }) => el("li", {}, el("span", {}, shortDate(date)),
        games.map((game) => el("b", { class: `brush ${game.won ? "win" : "loss"}${run.includes(game) ? " run" : ""}` }, game.won ? "胜" : "负"))))),
      el("p", { class: "say" }, say, run.length ? el("small", {}, `${from === to ? from : `${from} 到 ${to}`}，底下画了线的就是`) : null)),
    verse(row.wins >= row.losses ? "两岸猿声啼不住，轻舟已过万重塔" : "江东子弟多才俊，重开一把未可知"));
}

function poolBoard(row) {
  const { pool, posts, games } = row;
  const most = Math.max(...posts);
  const mains = posts.flatMap((count, index) => (count === most ? [index + 1] : []));
  const favourites = pool.filter((entry) => entry.games === pool[0].games).map((entry) => hero(entry.hero).name);
  const say = pool.length === games ? `${games} 场用了 ${games} 个英雄，一个都不重样，对面想针对都没处下手。`
    : favourites.length === 1 && pool[0].games >= 4 ? `${favourites[0]}选了 ${pool[0].games} 次，队长还没开口，你的手已经点上去了。`
      : favourites.length === 1 && pool[0].games === 3 ? `${favourites[0]}选了 3 次，不算绝活，也算老相好。`
        : pool.length * 10 >= games * 8 ? `${games} 场用了 ${pool.length} 个英雄，没有哪个敢说自己是你的本命。`
          : favourites.length === 2 ? `${favourites.join("和")}各选了 ${pool[0].games} 次，哪个是本命，你自己也说不准。`
            : `${games} 场用了 ${pool.length} 个英雄，喜欢的有好几个，偏心的一个没有。`;
  return board("red pool", "英雄和号位",
    el("header", {}, el("h2", { class: "brush" }, "点将录"), el("p", { class: "name" }, playerName(row.accountId))),
    el("div", { class: "scene" },
      el("div", { class: "heroes", style: `--cols: ${pool.length <= 4 ? 2 : pool.length <= 9 ? 3 : pool.length <= 16 ? 4 : 5}` },
        pool.map((entry) => tile("heroes", entry.hero, hero(entry.hero).name, entry.games))),
      el("p", { class: "say" }, say),
      el("dl", { class: "posts" }, posts.map((count, index) => el("div", { class: count ? null : "none" }, el("dd", {}, count), el("dt", {}, `${index + 1} 号位`)))),
      el("p", { class: "what" }, mains.length > 1 ? `${mains.join("、")} 号位打得一样多，哪个算主业你自己说` : `主业是 ${mains[0]} 号位，${games} 场里打了 ${most} 场`)),
    verse("天生我材必有用，英雄换尽还复来"));
}

function bestBoard(row, report) {
  const { match, player, won } = row.best;
  const shown = score(player.score);
  const say = shown < 60 ? "今年最好的一局，先这么贴着，明年再换。"
    : won ? `全年 ${report.appearances} 张成绩单里排第 ${row.bestPlace}，这一局值得裱起来。`
      : `全年 ${report.appearances} 张成绩单里排第 ${row.bestPlace}。这局输了，但榜认你，结果不认。`;
  return board("red best", "年度高光",
    el("header", {}, el("h2", { class: "brush" }, "喜报"), el("p", { class: "name" }, `恭贺 ${playerName(row.accountId)} 同志`)),
    el("div", { class: "scene" },
      print(player.hero, resultSeal(won)),
      el("p", { class: "what" }, `${dayOf(match)} · ${hero(player.hero).name} · ${player.k} 杀 ${player.d} 死 ${player.a} 助`),
      big(shown, "评分"),
      el("p", { class: "say" }, say),
      player.titles.length ? el("p", { class: "tags" }, player.titles.slice(0, 4).map((name) => el("span", {}, name))) : null),
    verse(won ? "会当凌绝顶，一览高地小" : "此局可待成追忆，只是当时已惘然"));
}

const ALIBI_ROWS = 3;
function alibiBoard(row) {
  const { losses, excused, bestLoss } = row;
  const say = excused.length === losses ? (losses > 1 ? `全年输了 ${losses} 场，场场查明尽力，建议严查队友。` : "全年只输 1 场，查明尽力，建议严查队友。")
    : excused.length * 2 > losses ? `全年输了 ${losses} 场，其中 ${excused.length} 场查明尽力，剩下 ${losses - excused.length} 口锅自己背好。`
    : excused.length ? `全年输了 ${losses} 场，其中 ${excused.length} 场查明尽力，${excused.length > 1 ? "这几口锅" : "这口锅"}请另寻他人。`
      : losses > 1 ? `全年输了 ${losses} 场，没查到能开脱的证据。最接近的一局如下，酌情从轻。` : "只输过 1 场，没查到能开脱的证据，就一场，不追究了。";
  const shown = excused.length ? excused.slice(0, ALIBI_ROWS) : [bestLoss];
  return board("white alibi", "败局",
    el("header", {}, el("h2", { class: "title" }, excused.length ? "免责证明" : "从轻发落"), el("p", { class: "docket" }, `内战免〔${YEAR}〕4 号`), el("p", { class: "name" }, `${excused.length ? "兹证明 " : ""}${playerName(row.accountId)} 同志`)),
    el("div", { class: "scene" },
      el("p", { class: "say" }, say),
      el("ul", { class: "goods" }, shown.map(({ match, player, alibis }) => el("li", {}, tile("heroes", player.hero, hero(player.hero).name),
        el("div", {}, el("b", {}, `${hero(player.hero).name} ${player.k}/${player.d}/${player.a}`), el("span", {}, `${dayOf(match)}，评分 ${score(player.score)}`),
          excused.length ? el("span", {}, `本队最佳：${alibis.join("、")}`) : null)))),
      excused.length > ALIBI_ROWS ? el("p", { class: "what" }, `另有 ${excused.length - ALIBI_ROWS} 场，证据同样充分`) : null,
      signature(excused.length ? "免责专用章" : "从轻专用章")),
    verse(excused.length ? "不识队友真面目，只缘身在此队中" : "问君能有几多锅，一江春水向我流"),
    el("p", { class: "fine" }, "评分、击杀、助攻、伤害、净值、死得最少，至少两项本队最佳才能免责。"));
}

// The worst game of the year as a letter of self-criticism, with what went wrong by the numbers.
const FAULT_LINES = {
  lane: (gold) => `十分钟时我这一路落后 ${gold.toLocaleString("en-US")} 金，对面的第一个大件有我一份。`,
  mostDeaths: (count) => `阵亡 ${count} 次，全队第一。这个第一我不该争。`,
  deaths: (count) => `阵亡 ${count} 次，每次都觉得下次不会。`,
  fights: (share) => `参团率 ${Math.round(share * 100)}%，队友打架的时候，我在忙别的。`,
  noKill: () => "全场 0 杀，没有帮上忙，也没有伤到人。",
  goldLost: (gold) => (gold >= 2250 ? `死亡丢了 ${gold.toLocaleString("en-US")} 金，够买一把跳刀，还有找零。` : `死亡丢了 ${gold.toLocaleString("en-US")} 金，钱包比人先没。`),
  dead: (seconds) => `躺了 ${Math.floor(seconds / 60)} 分 ${seconds % 60} 秒，够泡一碗面，再吃完。`,
};
const FAULT_ROWS = 3;
function confessionBoard(row, report) {
  const { match, player, won } = row.worst;
  const faults = Object.keys(FAULT_LINES).filter((key) => row.faults[key] !== null).slice(0, FAULT_ROWS).map((key) => FAULT_LINES[key](row.faults[key]));
  return board("white confession", "最差的一局",
    el("header", {}, el("h2", { class: "title" }, "检讨书")),
    el("div", { class: "scene" },
      el("div", { class: "exhibit" }, print(player.hero), el("p", { class: "grade" }, el("b", {}, score(player.score)), "分")),
      el("div", { class: "body" },
        el("p", { class: "dear" }, "各位队友："),
        el("p", {}, `${dayOf(match)}，我用${hero(player.hero).name}打出 ${player.k} 杀 ${player.d} 死 ${player.a} 助，评分`, el("b", {}, ` ${score(player.score)}`), "，",
          row.worstPlace === 1 ? `全年 ${report.appearances} 张成绩单里垫底。` : row.worstPlace <= 10 ? `全年 ${report.appearances} 张成绩单里倒数第 ${row.worstPlace}。` : "是我全年最低的一局。",
          won ? "这局居然赢了，更要感谢各位。" : "", faults.length ? "经反省，问题如下：" : "经逐项自查，对线、参团、阵亡都没查出大毛病，那就是评分有毛病。"),
        faults.map((line, index) => el("p", {}, `${"一二三"[index]}、${line}`)),
        el("p", {}, faults.length === FAULT_ROWS ? "以上问题保证不再犯，下次换别的犯。" : faults.length ? "认识深刻，态度端正，英雄下次还选。" : "检讨到此为止。")),
      el("p", { class: "sign" }, "检讨人", el("br"), playerName(row.accountId), officeStamp("检讨专用章"))),
    verse("众里寻他千百度，那人正在读秒处"));
}

function meatlessBoard(row) {
  const name = playerName(row.accountId);
  const { meatless: total, noKill } = row;
  const { match, player } = row.mostDevout ?? row.mostKills;
  const heroName = hero(player.hero).name;
  const kinds = [noKill ? `全素 ${noKill} 场` : null, total > noKill ? `锅边素 ${total - noKill} 场` : null].filter(Boolean).join("、");
  const verdict = total >= 4 ? "功德圆满，建议食堂单开一桌素席。" : total >= 2 ? "已成习惯，建议食堂增设素菜窗口。" : "系初次持斋，念其心诚，不予追究。";
  const lines = total
    ? [`经查，${name}同志本年度内战期间持斋`, el("b", {}, ` ${total} 场`), `（${total > 1 ? kinds : noKill ? "全素" : "锅边素"}）。${total > 1 ? "最虔诚的一场在" : "时间为"} ${dayOf(match)}，该同志使用${heroName}，`,
      player.k ? "只破戒一次" : "全程不杀生", `，反以身饲虎 ${player.d} 次。${verdict}`]
    : [`经查，${name}同志本年度内战期间持斋`, el("b", {}, "零场"),
      `，顿顿见荤，杀心过重。情节最严重的一场在 ${dayOf(match)}，该同志使用${heroName}取 ${player.k} 条人命，对面五人均可作证。建议每月初一、十五改吃素。`];
  return board("white notice", "持斋通报",
    el("header", {}, el("p", { class: "office" }, "科大内战办公室文件"), el("p", { class: "docket" }, `内战通〔${YEAR}〕6 号`)),
    el("div", { class: "scene" },
      el("h2", {}, total ? "关于内战期间持斋情况的通报" : "关于内战期间顿顿开荤的通报"),
      print(player.hero),
      kdaRow(player),
      el("p", { class: "body" }, lines),
      signature("素食专用章")),
    el("p", { class: "fine" }, "阵亡至少 5 次才算持斋：0 杀是全素，1 杀是锅边素。"));
}

// One lantern per ward, all equally bright: round gold ones for observers, tall pale ones for sentries.
const LANTERN = 1.25; // height of a lantern's cell, its width being 1
const LANTERNS = [
  `<path class="round" d="M.36 .1h.28v.08h-.28zM.5 .16a.4 .29 0 0 1 0 .58a.4 .29 0 0 1 0-.58zM.36 .72h.28v.08h-.28zM.46 .8h.08v.26h-.08z"/><path class="rib" d="M.5 .16a.17 .29 0 0 1 0 .58a.17 .29 0 0 1 0-.58z"/>`,
  `<path class="tall" d="M.38 .06h.24v.08h-.24zM.4 .12h.2q.14 0 .14 .16v.4q0 .16-.14 .16h-.2q-.14 0-.14-.16v-.4q0-.16 .14-.16zM.38 .82h.24v.08h-.24zM.46 .9h.08v.18h-.08z"/><path class="rib" d="M.26 .36h.48M.26 .6h.48"/>`,
];
function lanterns(observers, sentries) {
  const total = observers + sentries;
  const columns = Math.ceil(Math.sqrt(total * 2.4));
  const rows = Math.ceil(total / columns);
  const field = el("span", { class: "lanterns", role: "img", "aria-label": `假眼 ${observers} 个，真眼 ${sentries} 个` });
  field.innerHTML = `<svg viewBox="0 0 ${columns} ${rows * LANTERN}">${Array.from({ length: rows }, (_, row) => {
    const count = Math.min(columns, total - row * columns);
    return `<g transform="translate(0 ${row * LANTERN})"><path class="rope" d="M0 .05h${columns}"/>${Array.from({ length: count }, (_, index) =>
      `<g transform="translate(${(columns - count) / 2 + index} 0)">${LANTERNS[row * columns + index < observers ? 0 : 1]}</g>`).join("")}</g>`;
  }).join("")}</svg>`;
  return field;
}

function lampBoard(row) {
  const total = row.observers + row.sentries;
  const each = total / row.games;
  return board("red lamp", "插眼",
    el("header", {}, el("h2", { class: "brush" }, "点灯"), el("p", { class: "name" }, playerName(row.accountId))),
    el("div", { class: "scene" },
      lanterns(row.observers, row.sentries),
      big(total, "个眼"),
      el("p", { class: "say" }, each >= 15 ? "有你在，队友走夜路都不用打手电。" : each >= 10 ? "有你在，队友死的时候至少看得清是谁。" : "灯不算多，省着点，也算过日子。"),
      el("p", { class: "what" }, `圆灯笼是假眼，${row.observers} 个；长灯笼是真眼，${row.sentries} 个`, el("br"), `平均一场点 ${each.toFixed(1)} 盏`)),
    verse("春蚕到死丝方尽，假眼插光泪始干"));
}

// Smokes, dusts and gems as an expense claim; gems are listed only for the few who bought one.
const PURPOSES = [["smoke", "smoke_of_deceit", "smokes", "包", "集体出行"], ["dust", "dust", "dusts", "包", "看清真相"], ["gem", "gem", "gems", "颗", "长期看清真相"]];
function expenseBoard(row) {
  const each = row.spent / row.games;
  const gold = (value) => `${value.toLocaleString("en-US")} 金`;
  const [ruling, reason] = !row.spent ? ["无需报销", "全年零申报。买雾买粉的队友，请自己去道声谢。"]
    : each >= 280 ? ["不予报销", "金额巨大，会计看完沉默了。精神上全额支持。"]
      : each >= 200 ? ["不予报销", "情况属实，全队受益。可惜办公室的账上也没钱。"]
        : each >= 100 ? ["酌情报销", "票据齐全，理由充分。请找当晚四位队友平摊。"]
          : ["自行承担", "金额太小，不值得为它开一次会。"];
  return board("white expense", "雾、粉和宝石",
    el("header", {}, el("h2", { class: "title" }, "报销单"), el("p", { class: "docket" }, `内战财〔${YEAR}〕10 号`), el("p", { class: "name" }, `报销人 ${playerName(row.accountId)}`)),
    el("div", { class: "scene" },
      el("ul", { class: "goods" }, PURPOSES.filter(([key]) => key !== "gem" || row.gems).map(([key, icon, total, unit, purpose]) => el("li", {}, tile("items", icon, item(icon).name),
        el("div", {}, el("b", {}, `${item(icon).name} ${row[total]} ${unit}`), el("span", {}, `用途：${purpose}`)), el("b", { class: "amount" }, gold(row.bills[key]))))),
      el("p", { class: "total" }, el("span", {}, "合计"), el("b", {}, gold(row.spent))),
      el("p", { class: "ruling brush" }, ruling),
      el("p", { class: "say" }, reason, row.dewarded ? el("small", {}, row.spent ? `附件：排掉对面 ${row.dewarded} 个眼，证明钱没白花` : `附件：一分没花，也排掉了对面 ${row.dewarded} 个眼`) : null),
      signature("财务专用章")),
    verse("问渠那得清如许，为有队友买粉来"));
}

function forgeBoard(row) {
  const [favourite] = row.forged;
  const name = item(favourite.key).name;
  return board("red forge", "装备",
    el("header", {}, el("h2", { class: "brush" }, "打铁铺"), el("p", { class: "name" }, `${playerName(row.accountId)}的老样子`)),
    el("div", { class: "scene" },
      el("ul", { class: "goods" }, row.forged.slice(0, 3).map(({ key, count, mean, fastest }) => el("li", {}, tile("items", key, item(key).name),
        el("div", {}, el("b", {}, item(key).name), el("span", {}, `打了 ${count} 件`), el("span", {}, count > 1 ? `平均 ${formatDuration(Math.round(mean))}，最快 ${formatDuration(fastest)}` : `${formatDuration(fastest)} 出炉`))))),
      el("p", { class: "say" }, favourite.count === row.games ? `${row.games} 场，场场都打${name}，铁匠连图纸都不用看。` : favourite.count * 2 >= row.games ? `${row.games} 场里 ${favourite.count} 场都打了${name}，铁匠见你进门就开炉。`
        : `打得最多的是${name}，也才 ${favourite.count} 次，铺子里的货你样样都要试试。`)),
    verse("十年磨一剑，剑成塔已倒"),
    el("p", { class: "fine" }, "只算成品：鞋、魔晶和后来合成大件的小件不算。"));
}

function peerBoard(row) {
  const { best, worst } = row.mates;
  const record = (mate) => `${mate.wins} 胜 ${mate.games - mate.wins} 负`;
  const praise = (mate) => (mate.wins === mate.games ? "同队就没输过，建议锁死。" : mate.wins * 2 > mate.games ? "赢多输少，明年接着组。" : "这已经是和你最合拍的一位了。");
  const revenge = (gap) => (gap > 0 ? "，还没扯平。" : gap < 0 ? "，算下来是你赚了。" : "，正好扯平。");
  return board("split", "搭档与冤家",
    el("div", { class: "red half" },
      el("h2", { class: "brush" }, "搭档"),
      best ? [
        el("p", { class: "who" }, playerName(best.accountId)),
        big(record(best)),
        el("p", { class: "say" }, praise(best),
          worst ? el("small", {}, `和 ${playerName(worst.accountId)} 同队 ${record(worst)}${worst.wins * 2 < worst.games ? "，下次分开坐。" : "，也不赖。"}`) : null),
      ] : el("p", { class: "say" }, "今年和谁都没凑满 3 场。先多来几场，再谈搭档。")),
    el("div", { class: "white half" },
      el("h2", {}, "冤家"),
      row.nemesis ? [
        el("p", { class: "who" }, playerName(row.nemesis.accountId)),
        tally(row.nemesis.count),
        el("p", { class: "say" }, `今年送你回泉水 ${row.nemesis.count} 次，没人比 TA 更勤快。`,
          row.victim ? el("small", {}, row.victim.accountId === row.nemesis.accountId ? `不过你也还了 ${row.victim.count} 次${revenge(row.nemesis.count - row.victim.count)}`
            : `你送得最多的是 ${playerName(row.victim.accountId)}，${row.victim.count} 次。`) : null),
      ] : el("p", { class: "say" }, "今年没有人亲手杀过你。"),
      verse("劝君更尽一杯酒，下局开黑是故人")));
}

const COUPLET = "海内存知己，开黑缺一人";
// The title as a picture in a window of its own: a long press saves it on a phone, the link does on a computer.
async function showPicture(row, button) {
  button.disabled = true;
  try {
    const { titlePicture } = await import("./report-share.js?v=1");
    const { title } = row;
    const name = playerName(row.accountId);
    const src = await titlePicture({
      kicker: `${YEAR} 科大内战年报`, name, title, couplet: COUPLET,
      detail: title.place ? `${title.text}，${title.of} 人里排第 ${title.place}` : title.text,
      facts: [[String(row.games), "场内战"], [`${row.wins}-${row.losses}`, "胜负"], ...(row.best ? [[String(score(row.best.player.score)), "最高评分"]] : [])],
      address: `${location.host}${location.pathname.replace(/[^/]*$/, "")}`,
    });
    const close = el("button", { type: "button", onclick: () => picture.close() }, "关闭");
    const picture = el("dialog", { class: "picture", "aria-label": "年度称号图片" },
      el("img", { src, alt: `${name}：${title.name}` }),
      el("p", {}, "手机上长按图片保存"),
      el("nav", {}, el("a", { href: src, download: `${YEAR}年报-${name}.jpg` }, "下载图片"), close));
    picture.addEventListener("close", () => picture.remove());
    picture.addEventListener("click", (event) => event.target === picture && picture.close());
    document.body.append(picture);
    picture.showModal();
  } finally {
    button.disabled = false;
  }
}

function titleBoard(row) {
  const { title } = row;
  const extras = [...row.titles].filter(([name]) => name !== title.name).sort((a, b) => b[1] - a[1] || state.titleOrder(a[0], b[0])).slice(0, 2);
  return board("red final", "年度称号",
    el("header", {}, el("p", { class: "kicker" }, `${YEAR} 年度称号`), el("p", { class: "name" }, `授予 ${playerName(row.accountId)} 同志`)),
    el("div", { class: "scroll" }, el("span", { class: "group brush" }, title.group), el("h2", { class: "brush", style: `--chars: ${title.name.length}` }, title.name)),
    el("div", { class: "scene" },
      el("p", { class: "what" }, title.text, title.place ? [el("br"), `打满 ${FULL_REPORT_GAMES} 场的 ${title.of} 人里排第 ${title.place}`] : null),
      el("p", { class: "say" }, title.line),
      extras.length ? el("p", { class: "tags" }, extras.map(([name, count]) => el("span", {}, `${name} ×${count}`))) : null),
    verse(COUPLET),
    el("nav", {}, el("button", { type: "button", onclick: (event) => showPicture(row, event.currentTarget) }, "存成图片"), el("a", { href: playerHref(row.accountId) }, "全部数据"), el("a", { href: matchHref(row.best?.match.match_id ?? row.first.match.match_id) }, "最佳一局"), el("a", { href: "./report.html#list" }, "别人的榜")));
}

// ---------- 全员版 ----------

function seasonCover(report, season) {
  const numbers = [["个比赛日", season.nights.length], ["小时", season.hours.toFixed(1)], ["人上榜", report.players.size], ["个人头", season.kills.toLocaleString("en-US")]];
  return board("red cover", "封面",
    el("header", {}, el("p", { class: "kicker" }, `${YEAR} 科大内战年报`), el("h1", { class: "brush" }, "光荣榜")),
    el("div", { class: "scene" },
      big(report.matches.length, "场内战"),
      el("dl", { class: "posts" }, numbers.map(([label, value]) => el("div", {}, el("dd", {}, value), el("dt", {}, label)))),
      season.deaths ? el("p", { class: "say" }, `平均每 ${Math.round((season.hours * 3600) / season.deaths)} 秒，就有一个人回泉水。`) : null,
      el("a", { class: "pill", href: "#list" }, "直接找我的榜")),
    verse("旧时王谢堂前燕，飞入寻常内战家"));
}

// One string of firecrackers per session, one cracker per game.
function firecrackers(games) {
  const string = el("span", { class: "string", "aria-hidden": "true" });
  const crackers = Array.from({ length: games }, (_, index) =>
    `<g transform="translate(5 ${1 + index * 3.2}) rotate(${index % 2 ? 38 : -38})"><rect x="-1.5" y=".7" width="3" height="5.2" rx=".4"/><path d="M-1.5 1.9h3M-1.5 4.7h3"/></g>`).join("");
  const end = 4.6 + games * 3.2;
  const burst = Array.from({ length: 16 }, (_, i) => {
    const radius = i % 2 ? 1.1 : 2.7;
    return `${(5 + radius * Math.sin((i * Math.PI) / 8)).toFixed(2)},${(end + 1.6 + radius * Math.cos((i * Math.PI) / 8)).toFixed(2)}`;
  }).join(" ");
  string.innerHTML = `<svg viewBox="0 0 10 ${end + 4.4}"><path class="fuse" d="M5 0V${end}"/>${crackers}<polygon points="${burst}"/></svg>`;
  return string;
}

function calendarBoard(season) {
  const { nights, busiest, latest, endOf } = season;
  const hours = (busiest.to - busiest.from) / 3600;
  const dinner = clock(busiest.from) < "18:00" && hours >= 5;
  const past = clock(endOf(latest)) < "06:00";
  return board("red calendar", "比赛日",
    el("header", {}, el("h2", { class: "brush four" }, "开战日历"), el("p", { class: "name" }, "一场一个炮仗")),
    el("div", { class: "scene" },
      el("ol", { class: "strings", style: `--cols: ${Math.min(nights.length, 9)}` }, nights.map((night) => {
        const [, month, day] = night.date.split("-").map(Number);
        return el("li", { "aria-label": `${dayText(night.date)} ${night.games} 场` }, el("span", {}, `${month}月`), el("b", {}, day), firecrackers(night.games));
      })),
      big(busiest.games, "场"),
      el("p", { class: "say" }, `${dayText(busiest.date)}最能打，${clock(busiest.from)} 开打，${clock(busiest.to)} 收工，${dinner ? "晚饭是抽空吃的。" : "谁也没舍得先走。"}`),
      el("p", { class: "what" }, `散得最晚的是 ${dayOf(latest)}，打到${past ? "第二天" : ""} ${clock(endOf(latest))}`)),
    verse("爆竹声中一岁除，春风送我回泉水"));
}

function scenesBoard(season) {
  const { longest, shortest, comeback, records } = season;
  const heads = ({ match }) => `${dayOf(match)}，人头 ${match.radiant_score} 比 ${match.dire_score}`;
  const who = ({ match, player }) => `${playerName(player.account_id)}的${hero(player.hero).name}，${dayOf(match)}`;
  const scenes = [
    [longest, `最长 ${formatDuration(longest.match.duration)}`, heads(longest), "中场应该插播广告。"],
    [shortest, `最快 ${formatDuration(shortest.match.duration)}`, heads(shortest), "去趟厕所回来，已经散了。"],
    comeback && [comeback, "最悬的翻盘", `${dayOf(comeback.match)}，胜率一度只剩 ${comeback.match.comeback}%`, "GG 都打了一个 G 了。"],
    [records.k, `一局 ${records.k.player.k} 杀`, who(records.k), `对面五个人，平均每人摊到 ${(records.k.player.k / 5).toFixed(1)} 次。`],
    [records.a, `一局 ${records.a.player.a} 助攻`, who(records.a), "哪里有架，哪里就有 TA。"],
    [records.d, `一局 ${records.d.player.d} 死`, who(records.d), "泉水的地砖都踩薄了。"],
  ].filter(Boolean);
  return board("red scenes", "名场面",
    el("header", {}, el("h2", { class: "brush" }, "名场面")),
    el("div", { class: "scene" },
      el("ul", { class: "goods" }, scenes.map(([{ match, player }, title, fact, quip]) => el("li", {}, tile("heroes", player.hero, hero(player.hero).name),
        el("div", {}, el("a", { href: matchHref(match.match_id) }, el("b", {}, title)), el("span", {}, fact), el("span", {}, quip)))))),
    verse("人生自古谁无死，留取截图照汗青"));
}

const HERO_ROWS = 3;
function heroesBoard(season) {
  const { popular, wanted, heroesSeen } = season;
  const busiest = popular.filter((row) => row.games === popular[0].games).map((row) => hero(row.hero).name);
  const absent = Object.keys(state.heroes).length - heroesSeen;
  const tiles = (rows, count) => el("div", { class: "heroes", style: `--cols: ${HERO_ROWS}` }, rows.slice(0, HERO_ROWS).map((row) => tile("heroes", row.hero, hero(row.hero).name, row[count])));
  const [first] = wanted;
  return board("split", "英雄",
    el("div", { class: "red half" },
      el("h2", { class: "brush" }, "劳模榜"),
      tiles(popular, "games"),
      el("p", { class: "say" }, busiest.length === 1 ? `${busiest[0]}出勤 ${popular[0].games} 场，全勤奖没有悬念。` : `${busiest.length} 个英雄都出勤 ${popular[0].games} 场，劳模只好并列。`,
        el("small", {}, `今年上过场的英雄有 ${heroesSeen} 个，${absent ? `还有 ${absent} 个一次都没被想起来` : "一个都没落下"}`))),
    el("div", { class: "white half" },
      el("h2", {}, "通缉令"),
      first ? [
        tiles(wanted, "bans"),
        el("p", { class: "say" }, `头号要犯${hero(first.hero).name}，全年被 ban ${first.bans} 次。`,
          el("small", {}, first.games ? `漏网 ${first.games} 场，${first.wins} 胜 ${first.games - first.wins} 负，${first.wins * 2 > first.games ? "抓得不冤" : "其实没那么可怕"}` : "一次都没让 TA 漏网")),
      ] : el("p", { class: "say" }, "今年没有英雄被 ban。"),
      verse("我劝天公重抖擞，不拘一格 ban 人才")));
}

function feudBoard(season) {
  const { pairs: { best, worst }, feud } = season;
  const names = ({ accountIds }) => accountIds.map(playerName).join(" 和 ");
  const cases = [
    best && ["模范搭档", names(best), `同队 ${best.games} 场，${best.wins === best.games ? "场场都赢" : `赢了 ${best.wins} 场`}`, "感情稳定，不予拆分"],
    worst && ["难兄难弟", names(worst), `同队 ${worst.games} 场，${worst.wins ? `赢了 ${worst.wins} 场` : "一场没赢"}`, "交情留着，座位分开"],
    feud && ["头号恩怨", `${playerName(feud.killer)} 和 ${playerName(feud.victim)}`, `前者送后者回泉水 ${feud.count} 次，后者${feud.back ? `还了 ${feud.back} 次` : "一次没还上"}`, "调解无效，建议同队"],
  ].filter(Boolean);
  return board("white feuds", "搭档与恩怨",
    el("header", {}, el("h2", { class: "title" }, "调解书"), el("p", { class: "docket" }, `内战调〔${YEAR}〕5 号`)),
    el("div", { class: "scene" },
      el("ol", { class: "cases" }, cases.map(([title, who, fact, ruling], index) => el("li", {},
        el("p", { class: "case" }, `案${"一二三"[index]}　${title}`), el("p", { class: "who" }, who), el("p", { class: "what" }, fact), el("p", { class: "ruling brush" }, ruling)))),
      signature("调解专用章")),
    verse("同是天涯沦落人，相逢何必曾同队"));
}

function seasonBoards(report) {
  const season = seasonOf(report, isListed);
  if (!report.matches.length) return [playerList(report)];
  return [seasonCover(report, season), calendarBoard(season), scenesBoard(season), heroesBoard(season), feudBoard(season), playerList(report)];
}

function playerList(report) {
  const rows = [...report.players.values()].sort((a, b) => b.games - a.games || a.accountId - b.accountId);
  const list = board("red list", "全部选手",
    el("header", {}, el("h2", { class: "brush" }, "张榜"), el("p", { class: "name" }, "点名字，看自己的年报")),
    el("ul", {}, rows.map((row) => el("li", {}, el("a", { href: `./report.html?id=${row.accountId}` }, el("b", {}, playerName(row.accountId)), el("span", {}, row.title.name))))),
    el("nav", {}, el("a", { href: "./" }, "回光荣榜首页")));
  list.id = "list";
  return list;
}

// White boards sit between red ones. A game is not both pleaded for and confessed to, and short reports leave out
// the boards that need more games.
function personalBoards(row, report) {
  const confessed = row.worst && row.worst.match !== row.best.match;
  const pleaded = row.bestLoss && (row.excused.length || !confessed || row.bestLoss.match !== row.worst.match);
  const alibi = pleaded ? alibiBoard(row) : null;
  const best = row.best ? bestBoard(row, report) : null;
  const confession = confessed ? confessionBoard(row, report) : null;
  if (row.short) return [coverBoard(row), rollBoard(row, report), best, alibi, confession, row.meatless ? meatlessBoard(row) : null, peerBoard(row), titleBoard(row)];
  return [
    coverBoard(row), rollBoard(row, report), recordBoard(row), alibi, poolBoard(row), meatlessBoard(row), best, confession,
    row.support ? lampBoard(row) : row.forged.length ? forgeBoard(row) : null, expenseBoard(row), peerBoard(row), titleBoard(row),
  ];
}

// ---------- 字体 ----------

// Brush and notice lettering from Google Fonts, cut down to the characters on this page (a few dozen KB). Only the
// report's own wording is sent; player names, dates and numbers stay in system fonts.
function loadFonts() {
  for (const [family, selector] of [["Ma Shan Zheng", ".brush"], ["Noto Serif SC:wght@900", ".office, .white h2, .stamp"]]) {
    const text = [...new Set([...wall.querySelectorAll(selector)].map((node) => node.textContent).join("").replace(/\s/g, ""))].sort().join("");
    if (!text) continue;
    const href = `https://fonts.googleapis.com/css2?family=${family.replaceAll(" ", "+")}&display=swap&text=${encodeURIComponent(text)}`;
    if (!document.querySelector(`link[href="${CSS.escape(href)}"]`)) document.head.append(el("link", { rel: "stylesheet", href }));
  }
}

// ---------- 页面 ----------

let deaths = [];
function render() {
  const report = buildReport({ matches: state.matches, deaths, listed: isListed, year: YEAR, items: state.items });
  const row = report.players.get(accountId);
  const boards = !accountId ? seasonBoards(report)
    : row ? personalBoards(row, report)
      : [board("red list", "没有这名选手", el("header", {}, el("h1", { class: "brush" }, "光荣榜")), el("p", { class: "say" }, `${YEAR} 年的内战里没有这名选手。`), el("nav", {}, el("a", { href: "./report.html#list" }, "看全部选手")))];
  document.title = `${row ? `${playerName(accountId)}的` : ""}内战年报 · 科大光荣榜`;
  wall.replaceChildren(...boards.filter(Boolean));
  // Unbreakable spaces keep a number and its unit on one line.
  for (const node of wall.querySelectorAll(".say, .say small, .what, .fine, .goods span")) {
    for (const child of node.childNodes) if (child.nodeType === Node.TEXT_NODE) child.data = child.data.replaceAll(" ", "\u00a0");
  }
  loadFonts();
}

try {
  [deaths] = await Promise.all([loadDeaths(), loadData()]);
  // Only now: names or MMR that arrive earlier would draw boards without scores.
  state.rerender = render;
  render();
  // The browser looked for #list before there was one.
  if (location.hash === "#list") document.querySelector("#list")?.scrollIntoView();
} catch (error) {
  console.error(error);
  wall.replaceChildren(el("p", { class: "note" }, "数据没有读到，刷新再试一次。"));
}
