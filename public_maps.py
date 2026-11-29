"""Position and ward heatmaps from league players' recent normal games, for the player page.

The sampled games are each player's last 100 in position-stats.json ([match ID, position, hero ID]). A game is
read from its replay when Valve still has it: our own odota/parser run gives whole-game positions (alive seconds
per map cell) and every ward. Wards come from OpenDota's parse when OpenDota has one (the same parser), otherwise
from our parse. Games whose replay is gone fall back to STRATZ: playback positions, weighted by the time to the
next position event capped at STRATZ_GAP_CAP seconds (0.94 overlap with our replay heatmaps per game, 0.97 pooled,
on 20 league player-games in 2026-11), and STRATZ's ward list (identical to OpenDota's on the games checked).

This module is pure logic: the AWS Lambdas in aws-replays/ fetch, store and schedule around it.
"""

from __future__ import annotations

from collections import Counter
from typing import Any, Iterable

from replay_events import LANE_EDGE, _pair, death_events, lane_events, player_slot

VERSION = 4
BIN = 2
STRATZ_GAP_CAP = 5
MIN_GAMES = 10
WARD_KINDS = {"obs": 0, "sen": 1}
# Sides keyed the way the page names them.
SIDES = ("radiant", "dire")


def _cell(value: float) -> int:
    return int((value - 64) // BIN)


def _flatten(counts: Counter) -> list[int]:
    return [value for (column, row), total in sorted(counts.items()) for value in (column, row, round(total))]


def _ward(kind: int, x: float, y: float) -> list[float]:
    return [kind, round(x, 1), round(y, 1)]


# ---------- one game ----------

# Time phases of the position heatmaps: laning (0-6 min), midgame (6-20 min), late game (20 min on).
PHASE_ENDS = (360, 1200)
# Full lifetimes; a ward that left sooner was destroyed (the same rule as the league match pages).
FULL_WARD_SECONDS = {0: 360, 1: 420}
WARD_GRACE = 5
LANING_SECONDS = 600
FIGHT_KEYS = ("kills", "deaths", "assists", "teamfight_participation", "camps_stacked", "rune_pickups", "stuns",
              "roshans_killed", "towers_killed")


def _phase(time: float) -> int:
    return 0 if time < PHASE_ENDS[0] else 1 if time < PHASE_ENDS[1] else 2


def _lane_result(own: float, other: float) -> str:
    edge = (own - other) / max(own, other, 1)
    return "W" if edge >= LANE_EDGE else "L" if edge <= -LANE_EDGE else "D"


def lane_summary(slot: int, lane_of: dict[int, str | None], at10: dict[int, dict[str, Any]], radiant_of: dict[int, bool],
                 role_of: dict[int, str] | None = None) -> dict[str, Any] | None:
    """A hero's laning outcome at 10:00 against its counterpart: the enemy core for a core, the enemy support for a
    support. Within a side's lane, the hero with more last hits is the core unless role_of says otherwise."""
    lane = lane_of.get(slot)
    own = at10.get(slot)
    if not lane or not own:
        return None
    summary = {"lane": lane, **{key: own.get(key) for key in ("lh", "dn", "gold", "xp")}}
    if lane == "jungle":
        return summary
    mates = [other for other in at10 if lane_of.get(other) == lane and radiant_of[other] == radiant_of[slot]]
    rivals = [other for other in at10 if lane_of.get(other) == lane and radiant_of[other] != radiant_of[slot]]
    pos_of = {}
    for group in (mates, rivals):
        ranked = sorted(group, key=lambda other: (-(at10[other].get("lh") or 0), -(at10[other].get("gold") or 0), other))
        for index, other in enumerate(ranked):
            core = (role_of or {}).get(other, "core" if index == 0 else "support") == "core"
            pos_of[other] = 1 if core else 5
    pairs = dict(_pair([{"slot": other} for other in mates], [{"slot": other} for other in rivals], pos_of))
    rival = pairs.get(slot)
    summary["core"] = pos_of.get(slot) == 1
    if rival is not None:
        summary.update({f"opp_{key}": at10[rival].get(key) for key in ("lh", "dn", "gold", "xp")})
    if rivals:
        totals = [sum(at10[other].get("gold") or 0 for other in group) for group in (mates, rivals)]
        summary["result"] = _lane_result(*totals)
        summary["lane_diff"] = totals[0] - totals[1]
    return summary


def from_replay(entries: Iterable[dict[str, Any]], hero_keys: dict[str, str] | None = None,
                major_items: set[str] | None = None) -> dict[str, dict[str, Any]]:
    """Each hero's game from odota/parser events, keyed by hero ID: side, alive seconds per map cell in each time
    phase, wards placed with their lifetimes, enemy wards destroyed, deaths, laning at 10:00, fight and resource
    numbers from the final per-second state, smokes used and the first purchase of each major item.

    hero_keys maps hero IDs to their unit names (npc_dota_hero_...), which the combat log uses."""
    entries = list(entries)
    hero_keys = hero_keys or {}
    heroes: dict[int, int] = {}
    phases: dict[int, list[Counter]] = {}
    last: dict[int, dict[str, Any]] = {}
    at10: dict[int, dict[str, Any]] = {}
    placed: dict[Any, tuple[int, int, float, float, float]] = {}
    left: dict[Any, tuple[float, str | None]] = {}
    # Purchases and smokes name the hero (most purchases carry no slot); they are matched to slots at the end.
    purchases: dict[str, dict[str, float]] = {}
    smokes: Counter = Counter()
    for entry in entries:
        kind, slot = entry.get("type"), entry.get("slot")
        if kind == "DOTA_COMBATLOG_ITEM" and entry.get("inflictor") == "item_smoke_of_deceit":
            smokes[entry.get("attackername")] += 1
            continue
        if kind == "DOTA_COMBATLOG_PURCHASE" and isinstance(entry.get("time"), (int, float)):
            item = str(entry.get("valuename") or "").removeprefix("item_")
            if item and (major_items is None or item in major_items):
                purchases.setdefault(entry.get("targetname"), {}).setdefault(item, entry["time"])
            continue
        if not isinstance(slot, int):
            continue
        time = entry.get("time")
        if kind == "interval":
            if isinstance(entry.get("hero_id"), int) and entry["hero_id"] > 0:
                heroes[slot] = entry["hero_id"]
            x, y = entry.get("x"), entry.get("y")
            if entry.get("life_state") in (0, None) and isinstance(time, (int, float)) and time >= 0 and x is not None and y is not None:
                phases.setdefault(slot, [Counter(), Counter(), Counter()])[_phase(time)][(_cell(x), _cell(y))] += 1
            if isinstance(time, (int, float)):
                last[slot] = entry
                if time <= LANING_SECONDS:
                    at10[slot] = {"lh": entry.get("lh"), "dn": entry.get("denies"), "gold": entry.get("networth"),
                                  "xp": entry.get("xp"), "level": entry.get("level")}
        elif kind in WARD_KINDS and entry.get("x") is not None and entry.get("y") is not None:
            placed[entry.get("ehandle") or (slot, time, kind)] = (slot, WARD_KINDS[kind], time, entry["x"], entry["y"])
        elif kind in ("obs_left", "sen_left") and entry.get("ehandle") is not None:
            left.setdefault(entry["ehandle"], (time, entry.get("attackername")))
    lanes = lane_events(entries)["lanes"]
    lane_of = {slot: lanes.get(str(player_slot(slot))) for slot in heroes}
    radiant_of = {slot: slot < 5 for slot in heroes}
    deaths: dict[int, list[list[Any]]] = {}
    for death in death_events(entries, hero_keys):
        index = death["slot"] if death["slot"] < 128 else death["slot"] - 128 + 5
        deaths.setdefault(index, []).append([death["t"], death["x"], death["y"], int(death["allies"] == 0)])
    key_of = {slot: hero_keys.get(str(hero)) for slot, hero in heroes.items()}
    wards: dict[int, list[float]] = {}
    lives: dict[int, list[list[Any]]] = {}
    for handle, (owner, kind, time, x, y) in placed.items():
        wards.setdefault(owner, []).extend(_ward(kind, x, y))
        gone = left.get(handle)
        life = round(gone[0] - time) if gone and gone[0] is not None and time is not None else None
        destroyed = life is not None and life < FULL_WARD_SECONDS[kind] - WARD_GRACE
        lives.setdefault(owner, []).append([kind, time, life, int(destroyed)])
    players = {}
    for slot, hero in sorted(heroes.items()):
        final = last.get(slot, {})
        fight = {key: final.get(key) for key in FIGHT_KEYS}
        fight["smokes"] = smokes.get(key_of.get(slot), 0) if key_of.get(slot) else None
        players[str(hero)] = {
            "radiant": slot < 5,
            "phases": [_flatten(counter) for counter in phases.get(slot, [Counter(), Counter(), Counter()])],
            "wards": wards.get(slot, []),
            "ward_life": lives.get(slot, []),
            # Ward kills count the way the game pays the bounty (to whoever provided the true sight), which only
            # STRATZ records; the STRATZ job fills them in later.
            "dewards": None,
            "deaths": deaths.get(slot, []),
            "lane": lane_summary(slot, lane_of, at10, radiant_of),
            "fight": fight,
            "items": sorted(([item, round(time)] for item, time in purchases.get(key_of.get(slot), {}).items()), key=lambda row: row[1]),
        }
    return players


def from_stratz(events: Iterable[dict[str, Any]], duration: int) -> list[list[int]]:
    """Seconds per cell in each time phase from STRATZ position events, each held until the next event, at most
    STRATZ_GAP_CAP seconds."""
    ordered = sorted((event for event in events if event.get("x") is not None and event.get("y") is not None),
                     key=lambda event: event["time"])
    counts = [Counter(), Counter(), Counter()]
    for current, following in zip(ordered, [*ordered[1:], {"time": duration}]):
        if current["time"] < 0:
            continue
        held = min(max(0, following["time"] - current["time"]), STRATZ_GAP_CAP)
        counts[_phase(current["time"])][(_cell(current["x"]), _cell(current["y"]))] += held
    return [_flatten(counter) for counter in counts]


# STRATZ lanes are relative to the side; ours are the physical lanes.
STRATZ_LANES = {"MID_LANE": "mid", "JUNGLE": "jungle", "ROAMING": "jungle"}


def _stratz_lane(player: dict[str, Any]) -> str | None:
    lane = player.get("lane")
    if lane in STRATZ_LANES:
        return STRATZ_LANES[lane]
    if lane in ("SAFE_LANE", "OFF_LANE"):
        return "bot" if (lane == "SAFE_LANE") == bool(player.get("isRadiant")) else "top"
    return None


def stratz_dewards(destroyed: Iterable[dict[str, Any]]) -> list[int]:
    """Enemy [observer, sentry] wards a player was paid the bounty for, from STRATZ's wardDestruction (isWard: observer)."""
    destroyed = list(destroyed)
    return [sum(1 for ward in destroyed if ward.get("isWard")), sum(1 for ward in destroyed if not ward.get("isWard"))]


def from_stratz_game(me: dict[str, Any], everyone: list[dict[str, Any]], duration: int,
                     events: Iterable[dict[str, Any]] | None, item_keys: dict[int, str],
                     major_items: set[str] | None = None) -> dict[str, Any]:
    """One hero's game from STRATZ in the same shape as from_replay, for games whose replay Valve has deleted.

    STRATZ has no ward lifetimes, alone-death flags, teamfight participation, stuns or smokes (None), and has
    whole-game positions only while it can still rebuild them (events). Laning uses STRATZ's lanes and roles with
    its per-minute last hits and net worth; its per-minute experience did not add up to the replay's, so XP is None.
    """
    stats = me.get("stats") or {}
    slots = {index: player for index, player in enumerate(everyone)}
    lane_of = {index: _stratz_lane(player) for index, player in slots.items()}
    radiant_of = {index: bool(player.get("isRadiant")) for index, player in slots.items()}
    role_of = {index: "core" if player.get("role") == "CORE" else "support" for index, player in slots.items()}

    def at10(player: dict[str, Any]) -> dict[str, Any] | None:
        numbers = player.get("stats") or {}
        worth = numbers.get("networthPerMinute") or []
        if len(worth) <= 10:
            return None
        return {"lh": sum((numbers.get("lastHitsPerMinute") or [])[:10]), "dn": sum((numbers.get("deniesPerMinute") or [])[:10]),
                "gold": worth[10], "xp": None}

    tenth = {index: values for index, player in slots.items() if (values := at10(player))}
    mine = next((index for index, player in slots.items() if player.get("heroId") == me.get("heroId")), None)
    purchases: dict[str, int] = {}
    for purchase in sorted(stats.get("itemPurchases") or [], key=lambda row: row["time"]):
        item = item_keys.get(purchase.get("itemId"))
        if item and (major_items is None or item in major_items):
            purchases.setdefault(item, purchase["time"])
    destroyed = stats.get("wardDestruction") or []
    return {
        "radiant": bool(me.get("isRadiant")),
        "phases": from_stratz(events, duration) if events else None,
        "wards": wards_from_stratz(stats.get("wards") or []),
        "ward_life": None,
        "dewards": stratz_dewards(destroyed),
        "dewards_source": "stratz",
        "deaths": [[death["time"], death["positionX"], death["positionY"], None] for death in stats.get("deathEvents") or []
                   if death.get("positionX") is not None],
        "lane": lane_summary(mine, lane_of, tenth, radiant_of, role_of) if mine is not None else None,
        "fight": {"kills": me.get("kills"), "deaths": me.get("deaths"), "assists": me.get("assists"),
                  "teamfight_participation": None, "camps_stacked": (stats.get("campStack") or [None])[-1],
                  "rune_pickups": sum(1 for rune in stats.get("runes") or [] if rune.get("action") == "PICKUP"),
                  "stuns": None, "roshans_killed": None, "towers_killed": None, "smokes": None},
        "items": sorted(([item, time] for item, time in purchases.items()), key=lambda row: row[1]),
    }


def wards_from_stratz(wards: Iterable[dict[str, Any]]) -> list[float]:
    """STRATZ ward events (type 0 observer, 1 sentry, the same codes as ours)."""
    return [value for ward in wards if ward.get("type") in (0, 1)
            for value in _ward(ward["type"], ward["positionX"], ward["positionY"])]


def wards_from_opendota(player: dict[str, Any]) -> list[float] | None:
    """A parsed OpenDota player's placed wards, or None when OpenDota has no parse."""
    if player.get("obs_log") is None and player.get("sen_log") is None:
        return None
    return [value for key, kind in (("obs_log", 0), ("sen_log", 1)) for ward in player.get(key) or []
            if ward.get("x") is not None for value in _ward(kind, ward["x"], ward["y"])]


# ---------- the batch ----------

def sampled_games(position_stats: dict[str, Any]) -> dict[int, list[tuple[str, int]]]:
    """Every sampled match with the (account, hero) pairs it is sampled for; games without a hero are skipped."""
    games: dict[int, list[tuple[str, int]]] = {}
    for account, record in (position_stats.get("players") or {}).items():
        for match_id, _, hero in record.get("matches") or []:
            if isinstance(hero, int):
                games.setdefault(match_id, []).append((account, hero))
    return games


class _Mean:
    """Running sums for averages that skip missing values: {key: [sum, count]}."""

    def __init__(self) -> None:
        self.sums: dict[str, list[float]] = {}

    def add(self, key: str, value: Any) -> None:
        if isinstance(value, bool):
            value = int(value)
        if isinstance(value, (int, float)):
            entry = self.sums.setdefault(key, [0.0, 0])
            entry[0] += value
            entry[1] += 1

    def out(self) -> dict[str, list[float]]:
        """{key: [mean, games]}"""
        return {key: [round(total / count, 2), count] for key, (total, count) in sorted(self.sums.items())}


def _phases_of(player: dict[str, Any]) -> list[list[int]] | None:
    """Per-phase cells; a version-1 game has only whole-game cells, counted in the late phase-less total."""
    if player.get("phases") is not None:
        return player["phases"]
    return None


def aggregate(record: dict[str, Any], results: dict[int, dict[str, Any]], now_iso: str) -> dict[str, Any]:
    """One player's maps and numbers by position over the sampled games, for positions with MIN_GAMES or more.

    Per side: position cells in each time phase, ward and death cells. Per position: laning at 10:00, vision,
    deaths, fights and resources as [mean, games with the value]. Per hero: first purchase time of each major item
    as [games, sum of seconds], so averages can be pooled across players. Any part of a game may be missing (None):
    once Valve has deleted a replay nobody has whole-game positions, and STRATZ lacks ward lifetimes and some
    fight numbers; each average counts only the games that have its value."""
    sampled = record.get("matches") or []
    played = Counter(str(position) for _, position, _ in sampled)
    positions: dict[str, Any] = {
        position: {"sides": {side: {"heat_games": 0, "phases": [Counter(), Counter(), Counter()], "ward_games": 0,
                                    "wards": [Counter(), Counter()], "ward_counts": [0, 0], "death_games": 0,
                                    "deaths": Counter()} for side in SIDES},
                   "lane": _Mean(), "vision": _Mean(), "deaths": _Mean(), "fight": _Mean()}
        for position in sorted(played) if played[position] >= MIN_GAMES}
    heroes: dict[str, dict[str, list[float]]] = {}
    hero_games: Counter = Counter()
    heat_sources: Counter = Counter()
    ward_sources: Counter = Counter()
    for match_id, position, hero in sampled:
        result = results.get(match_id)
        player = (result or {}).get("players", {}).get(str(hero)) if isinstance(hero, int) else None
        phases = _phases_of(player or {})
        wards = (player or {}).get("wards")
        heat_sources[result["positions"] if phases is not None else "none"] += 1
        ward_sources[player.get("wards_source", "replay") if wards is not None else "none"] += 1
        if not player:
            continue
        if player.get("items") is not None:
            hero_games[str(hero)] += 1
            for item, time in player["items"]:
                entry = heroes.setdefault(str(hero), {}).setdefault(item, [0, 0])
                entry[0] += 1
                entry[1] += time
        if str(position) not in positions:
            continue
        bucket = positions[str(position)]
        side = bucket["sides"]["radiant" if player["radiant"] else "dire"]
        if phases is not None:
            side["heat_games"] += 1
            for phase, flat in enumerate(phases):
                for index in range(0, len(flat), 3):
                    side["phases"][phase][(flat[index], flat[index + 1])] += flat[index + 2]
        if wards is not None:
            side["ward_games"] += 1
            for index in range(0, len(wards), 3):
                kind = int(wards[index])
                side["ward_counts"][kind] += 1
                side["wards"][kind][(_cell(wards[index + 1]), _cell(wards[index + 2]))] += 1
            vision = bucket["vision"]
            vision.add("obs", sum(1 for index in range(0, len(wards), 3) if wards[index] == 0))
            vision.add("sen", sum(1 for index in range(0, len(wards), 3) if wards[index] == 1))
        # Only bounty-credited ward kills (STRATZ) count; earlier parses counted the killing blow instead.
        if player.get("dewards") is not None and player.get("dewards_source") == "stratz":
            bucket["vision"].add("dewards", sum(player["dewards"]))
        observers = [ward for ward in player.get("ward_life") or [] if ward[0] == 0 and ward[2] is not None]
        if player.get("ward_life") is not None and observers:
            bucket["vision"].add("obs_life", sum(ward[2] for ward in observers) / len(observers))
            bucket["vision"].add("obs_lost", sum(ward[3] for ward in observers) / len(observers))
        deaths = player.get("deaths")
        if deaths is not None:
            side["death_games"] += 1
            for death in deaths:
                side["deaths"][(_cell(death[1]), _cell(death[2]))] += 1
            bucket["deaths"].add("deaths", len(deaths))
            bucket["deaths"].add("early", sum(1 for death in deaths if death[0] < LANING_SECONDS))
            flagged = [death[3] for death in deaths if death[3] is not None]
            if flagged:
                bucket["deaths"].add("alone", sum(flagged) / len(flagged))
        lane = player.get("lane")
        if lane:
            mean = bucket["lane"]
            mean.add("jungle", lane["lane"] == "jungle")
            for key in ("lh", "dn", "gold", "xp"):
                mean.add(key, lane.get(key))
                if lane.get(f"opp_{key}") is not None and lane.get(key) is not None:
                    mean.add(f"d_{key}", lane[key] - lane[f"opp_{key}"])
            if lane.get("result"):
                for outcome in "WDL":
                    mean.add(outcome, lane["result"] == outcome)
        for key, value in (player.get("fight") or {}).items():
            bucket["fight"].add(key, value)
    for position, bucket in positions.items():
        for side in SIDES:
            data = bucket["sides"][side]
            data["phases"] = [_flatten(cells) for cells in data["phases"]]
            data["wards"] = [_flatten(cells) for cells in data["wards"]]
            data["deaths"] = _flatten(data["deaths"])
        bucket.update({"games": played[position], **{key: bucket[key].out() for key in ("lane", "vision", "deaths", "fight")}})
        bucket.update(bucket.pop("sides"))
    return {"v": VERSION, "generated_at_utc": now_iso, "bin": BIN, "min_games": MIN_GAMES, "games": len(sampled),
            "since": record.get("since"), "phase_ends": list(PHASE_ENDS),
            "sources": {"positions": {key: heat_sources[key] for key in ("replay", "stratz", "none")},
                        "wards": {key: ward_sources[key] for key in ("opendota", "replay", "stratz", "none")}},
            "positions_played": {position: played[position] for position in "12345"}, "positions": positions,
            "heroes": {hero: {"games": hero_games[hero], "items": items} for hero, items in sorted(heroes.items())}}


def item_benchmarks(maps: Iterable[dict[str, Any]]) -> dict[str, dict[str, list[float]]]:
    """Every player's item timings pooled by hero: {hero: {item: [games, sum of seconds]}}."""
    pooled: dict[str, dict[str, list[float]]] = {}
    for data in maps:
        for hero, entry in (data.get("heroes") or {}).items():
            for item, (games, seconds) in entry["items"].items():
                total = pooled.setdefault(hero, {}).setdefault(item, [0, 0])
                total[0] += games
                total[1] += seconds
    return pooled
