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

VERSION = 3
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

def from_replay(entries: Iterable[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Each hero's side, alive seconds per cell and wards from odota/parser events, keyed by hero ID."""
    heroes: dict[int, int] = {}
    cells: dict[int, Counter] = {}
    wards: dict[int, list[float]] = {}
    for entry in entries:
        kind, slot = entry.get("type"), entry.get("slot")
        if not isinstance(slot, int):
            continue
        if kind == "interval":
            if isinstance(entry.get("hero_id"), int) and entry["hero_id"] > 0:
                heroes[slot] = entry["hero_id"]
            time, x, y = entry.get("time"), entry.get("x"), entry.get("y")
            if entry.get("life_state") in (0, None) and isinstance(time, (int, float)) and time >= 0 and x is not None and y is not None:
                cells.setdefault(slot, Counter())[(_cell(x), _cell(y))] += 1
        elif kind in WARD_KINDS and entry.get("x") is not None and entry.get("y") is not None:
            wards.setdefault(slot, []).extend(_ward(WARD_KINDS[kind], entry["x"], entry["y"]))
    return {str(hero): {"radiant": slot < 5, "heat": _flatten(cells.get(slot, Counter())), "wards": wards.get(slot, [])}
            for slot, hero in sorted(heroes.items())}


def from_stratz(events: Iterable[dict[str, Any]], duration: int) -> list[int]:
    """Seconds per cell from STRATZ position events, each held until the next event, at most STRATZ_GAP_CAP."""
    ordered = sorted((event for event in events if event.get("x") is not None and event.get("y") is not None),
                     key=lambda event: event["time"])
    counts: Counter = Counter()
    for current, following in zip(ordered, [*ordered[1:], {"time": duration}]):
        if current["time"] < 0:
            continue
        counts[(_cell(current["x"]), _cell(current["y"]))] += min(max(0, following["time"] - current["time"]), STRATZ_GAP_CAP)
    return _flatten(counts)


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


def aggregate(record: dict[str, Any], results: dict[int, dict[str, Any]], now_iso: str) -> dict[str, Any]:
    """One player's heatmaps by position and side over the sampled games, for positions with MIN_GAMES or more.

    A hero's heat or wards may be None: once Valve has deleted a replay, STRATZ still has the wards but nobody has
    whole-game positions. Position and ward maps therefore count their games separately."""
    sampled = record.get("matches") or []
    played = Counter(str(position) for _, position, _ in sampled)
    # Every position with enough games is listed, even before any of its games has data.
    positions: dict[str, Any] = {
        position: {side: {"heat_games": 0, "heat": Counter(), "ward_games": 0, "wards": [Counter(), Counter()], "ward_counts": [0, 0]}
                   for side in SIDES}
        for position in sorted(played) if played[position] >= MIN_GAMES}
    heat_sources: Counter = Counter()
    ward_sources: Counter = Counter()
    for match_id, position, hero in sampled:
        result = results.get(match_id)
        player = (result or {}).get("players", {}).get(str(hero)) if isinstance(hero, int) else None
        heat = (player or {}).get("heat")
        wards = (player or {}).get("wards")
        heat_sources[result["positions"] if heat is not None else "none"] += 1
        ward_sources[player.get("wards_source", "replay") if wards is not None else "none"] += 1
        if not player or played[str(position)] < MIN_GAMES:
            continue
        side = positions[str(position)]["radiant" if player["radiant"] else "dire"]
        if heat is not None:
            side["heat_games"] += 1
            for index in range(0, len(heat), 3):
                side["heat"][(heat[index], heat[index + 1])] += heat[index + 2]
        if wards is not None:
            side["ward_games"] += 1
            for index in range(0, len(wards), 3):
                kind = int(wards[index])
                side["ward_counts"][kind] += 1
                side["wards"][kind][(_cell(wards[index + 1]), _cell(wards[index + 2]))] += 1
    for position, bucket in positions.items():
        for side in SIDES:
            data = bucket[side]
            data["heat"] = _flatten(data["heat"])
            data["wards"] = [_flatten(cells) for cells in data["wards"]]
        bucket["games"] = played[position]
    return {"v": VERSION, "generated_at_utc": now_iso, "bin": BIN, "min_games": MIN_GAMES, "games": len(sampled),
            "since": record.get("since"),
            "sources": {"positions": {key: heat_sources[key] for key in ("replay", "stratz", "none")},
                        "wards": {key: ward_sources[key] for key in ("opendota", "replay", "stratz", "none")}},
            "positions_played": {position: played[position] for position in "12345"}, "positions": positions}
