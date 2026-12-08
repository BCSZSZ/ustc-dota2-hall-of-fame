// The player page's teammates and opponents (队友与对手): games and record with and against every other league
// player in the chosen range, this player's mean score in those games, and last hits between the two from the
// death log (克星: killed this player most; 苦主: killed by this player most).

import { loadDeaths } from "./deaths.js?v=9";
import {
  el, isListed, isRadiant, meanOf, methodLink, playerLink, playerName, rate, record, scoreText, section, smoothed, sortableTable, state, statCard,
} from "./stats-core.js?v=32";

// Best teammate and toughest opponent need this many games together.
const MIN_GAMES = 3;
let deaths = null;

function readDeaths() {
  if (deaths) return deaths;
  deaths = [];
  loadDeaths().then((rows) => {
    deaths = rows;
    if (rows.length) state.rerender();
  });
  return deaths;
}

function peerRows(games) {
  const rows = new Map();
  const rowOf = (accountId) => {
    if (!rows.has(accountId)) {
      rows.set(accountId, { accountId, with: 0, withWins: 0, withScores: [], against: 0, againstWins: 0, againstScores: [], killed: 0, killedBy: 0 });
    }
    return rows.get(accountId);
  };
  const byMatch = new Map(games.map((game) => [game.match.match_id, game]));
  for (const { match, player, won } of games) {
    for (const other of match.players) {
      if (other === player || !other.account_id) continue;
      const row = rowOf(other.account_id);
      const side = isRadiant(other) === isRadiant(player) ? "with" : "against";
      row[side] += 1;
      row[`${side}Wins`] += won ? 1 : 0;
      row[`${side}Scores`].push(player.score);
    }
  }
  for (const death of readDeaths()) {
    const game = byMatch.get(death.match_id);
    if (!game || typeof death.killer !== "number") continue;
    const slotOf = (slot) => game.match.players.find((entry) => entry.slot === slot);
    if (death.killer === game.player.slot) {
      const victim = slotOf(death.slot);
      if (victim?.account_id && victim !== game.player) rowOf(victim.account_id).killed += 1;
    } else if (death.slot === game.player.slot) {
      const killer = slotOf(death.killer);
      if (killer?.account_id) rowOf(killer.account_id).killedBy += 1;
    }
  }
  return [...rows.values()].filter((row) => isListed(row.accountId));
}

function highlights(rows) {
  const top = (list, value) => list.sort((a, b) => value(b) - value(a) || (b.with + b.against) - (a.with + a.against))[0];
  const best = top(rows.filter((row) => row.with >= MIN_GAMES), (row) => smoothed(row.withWins, row.with));
  const hardest = top(rows.filter((row) => row.against >= MIN_GAMES), (row) => -smoothed(row.againstWins, row.against));
  const nemesis = top(rows.filter((row) => row.killedBy > 0), (row) => row.killedBy);
  const victim = top(rows.filter((row) => row.killed > 0), (row) => row.killed);
  const card = (label, row, value, sub) => statCard(label, row ? playerName(row.accountId) : "—", row ? `${value(row)} · ${sub(row)}` : "样本不够");
  return el("div", { class: "stat-cards" },
    card("最佳队友", best, (row) => `同队 ${record(row.withWins, row.with)}`, () => `同队至少 ${MIN_GAMES} 场里修正胜率最高`),
    card("最难对手", hardest, (row) => `对阵 ${record(row.againstWins, row.against)}`, () => `对阵至少 ${MIN_GAMES} 场里修正胜率最低`),
    card("克星", nemesis, (row) => `被他击杀 ${row.killedBy} 次`, (row) => `对阵 ${row.against} 场`),
    card("苦主", victim, (row) => `击杀他 ${row.killed} 次`, (row) => `对阵 ${row.against} 场`));
}

export function peersSection(games) {
  const rows = peerRows(games);
  if (!rows.length) return null;
  const known = deaths?.length > 0;
  return section("队友与对手", ["所选时间内和每名选手同队、对阵的战绩，以及这些场次里本人的场均评分；击杀按死亡记录的最后一击计。胜率不足 5 场不显示，排序用修正胜率。", methodLink("winrate-peers")],
    highlights(rows),
    sortableTable("playerPeers", [
      { key: "name", label: "选手", value: (row) => playerName(row.accountId), render: (row) => playerLink(row.accountId) },
      { key: "games", label: "共同场次", value: (row) => row.with + row.against, align: "num" },
      { key: "with", label: "同队", value: (row) => row.with, render: (row) => (row.with ? record(row.withWins, row.with) : "—"), align: "num" },
      { key: "withRate", label: "同队胜率", value: (row) => (row.with ? smoothed(row.withWins, row.with) : -1), render: (row) => rate(row.withWins, row.with), align: "num" },
      { key: "withScore", label: "同队时评分", value: (row) => meanOf(row.withScores) ?? -1, render: (row) => scoreText(meanOf(row.withScores)), align: "num" },
      { key: "against", label: "对阵", value: (row) => row.against, render: (row) => (row.against ? record(row.againstWins, row.against) : "—"), align: "num" },
      { key: "againstRate", label: "对阵胜率", value: (row) => (row.against ? smoothed(row.againstWins, row.against) : -1), render: (row) => rate(row.againstWins, row.against), align: "num" },
      { key: "againstScore", label: "对阵时评分", value: (row) => meanOf(row.againstScores) ?? -1, render: (row) => scoreText(meanOf(row.againstScores)), align: "num" },
      { key: "killed", label: "击杀他", value: (row) => (known ? row.killed : -1), render: (row) => (known ? String(row.killed) : "—"), align: "num" },
      { key: "killedBy", label: "被他击杀", value: (row) => (known ? row.killedBy : -1), render: (row) => (known ? String(row.killedBy) : "—"), align: "num" },
    ], rows, "games"));
}
