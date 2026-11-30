"""Each league player's recent normal games (常规比赛) by position (site/data/position-stats.json).

Both sources' match lists are joined (STRATZ misses some accounts entirely, OpenDota knows few lanes). Each
match takes STRATZ's position when STRATZ has one, otherwise one derived from OpenDota's lane and last hits,
which agreed with STRATZ on 96% of 537 overlapping league-player matches in 2026-11 (95.5% of 1487 on
2026-11-30); every run records how often the two agree. The draft tool turns each position's win rate into a
per-position rating; positions played fewer than POSITION_MIN_GAMES times (site/matchmaker-model.js) count as
rarely played.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterable

import httpx

from match_details import _iso, _read, _write
from stratz import StratzError, post_graphql

SAMPLE = 100
MAX_AGE = timedelta(days=365)
OPENDOTA_LIMIT = 300
STRATZ_PAGE = 50
STRATZ_PAGES = 6
# Modes played like a normal game; turbo and ability draft are not.
STRATZ_MODES = {"ALL_PICK_RANKED", "ALL_PICK", "CAPTAINS_MODE", "CAPTAINS_DRAFT", "RANDOM_DRAFT", "SINGLE_DRAFT"}
OPENDOTA_MODES = {1, 2, 3, 4, 16, 22}
# A safe- or off-lane player with at least this many last hits a minute is the lane's core.
CORE_LAST_HITS_PER_MINUTE = 3.5
OPENDOTA_FIELDS = ("match_id", "player_slot", "radiant_win", "duration", "game_mode", "start_time", "lane_role", "last_hits", "hero_id",
                   "kills", "deaths", "assists", "gold_per_min", "xp_per_min", "hero_damage")
# Per-game numbers both sources have, in the order stored: kills, deaths, assists, GPM, XPM, last hits, hero damage.
OPENDOTA_STATS = ("kills", "deaths", "assists", "gold_per_min", "xp_per_min", "last_hits", "hero_damage")
STRATZ_STATS = ("kills", "deaths", "assists", "goldPerMinute", "experiencePerMinute", "numLastHits", "heroDamage")
TOP_HEROES = 5
# Each position's hero pool over every counted game in the window (BP suggestions read it).
POOL_SIZE = 10
STRATZ_QUERY = """query($a: Long!, $skip: Int!) { player(steamAccountId: $a) {
  matches(request: {take: %d, skip: $skip}) { id startDateTime gameMode durationSeconds
    players(steamAccountId: $a) { isVictory position heroId %s imp } } } }""" % (STRATZ_PAGE, " ".join(STRATZ_STATS))


def _stats(record: dict[str, Any], fields: tuple[str, ...]) -> list[int] | None:
    values = [record.get(field) for field in fields]
    return values if all(isinstance(value, int) for value in values) else None


def opendota_position(match: dict[str, Any]) -> str | None:
    lane, duration = match.get("lane_role"), match.get("duration") or 0
    if lane == 2:
        return "2"
    if lane not in (1, 3) or duration <= 0:
        return None
    core = (match.get("last_hits") or 0) / (duration / 60) >= CORE_LAST_HITS_PER_MINUTE
    return ("1" if core else "5") if lane == 1 else ("3" if core else "4")


def _opendota_games(get_json: Any, account: int, oldest: float) -> list[dict[str, Any]]:
    """Counted games, newest first: {id, start, won, position (derived or None)}."""
    query = "&".join([f"limit={OPENDOTA_LIMIT}"] + [f"project={field}" for field in OPENDOTA_FIELDS])
    matches = get_json(f"/players/{account}/matches?{query}")
    if not isinstance(matches, list):
        raise ValueError("OpenDota returned no match list")
    games = []
    for match in sorted(matches, key=lambda item: -(item.get("start_time") or 0)):
        if (match.get("start_time") or 0) < oldest:
            break
        if (match.get("game_mode") in OPENDOTA_MODES and (match.get("duration") or 0) >= 600
                and isinstance(match.get("radiant_win"), bool) and isinstance(match.get("player_slot"), int)):
            games.append({"id": match.get("match_id"), "start": match["start_time"], "hero": match.get("hero_id"),
                          "won": (match["player_slot"] < 128) == match["radiant_win"], "position": opendota_position(match),
                          "stats": _stats(match, OPENDOTA_STATS)})
    return games


def _stratz_games(http: httpx.Client, account: int, oldest: float) -> list[dict[str, Any]]:
    """Counted games STRATZ has a position for, newest first, in the same shape."""
    games = []
    for page in range(STRATZ_PAGES):
        data = post_graphql(http, STRATZ_QUERY, {"a": account, "skip": page * STRATZ_PAGE})
        matches = (data.get("player") or {}).get("matches") or []
        for match in matches:
            if (match.get("startDateTime") or 0) < oldest:
                return games
            player = (match.get("players") or [{}])[0]
            position = (player.get("position") or "")[-1:]
            if (match.get("gameMode") in STRATZ_MODES and (match.get("durationSeconds") or 0) >= 600
                    and position in {"1", "2", "3", "4", "5"} and isinstance(player.get("isVictory"), bool)):
                games.append({"id": match.get("id"), "start": match["startDateTime"], "hero": player.get("heroId"),
                              "won": player["isVictory"], "position": position, "stats": _stats(player, STRATZ_STATS),
                              "imp": player.get("imp")})
        if len(matches) < STRATZ_PAGE:
            break
    return games


def _top(heroes: dict[int, list[int]], size: int) -> list[list[int]]:
    """[hero ID, games, wins] rows, most games first."""
    return sorted(([hero, *record] for hero, record in heroes.items()), key=lambda row: (-row[1], -row[2], row[0]))[:size]


def refresh_position_stats(*, data_dir: Path, account_ids: Iterable[int], opendota: Any, stratz: httpx.Client | None,
                           now: datetime, error_type: type[Exception] = Exception) -> dict[str, int]:
    """Replace each player's position record from both sources. A player keeps the previous record when neither
    answers, or when STRATZ fails and the previous record had STRATZ positions: OpenDota alone knows the lane of
    only a few matches, so its record would be much thinner."""
    stored = _read(data_dir / "position-stats.json").get("players", {})
    oldest = (now - MAX_AGE).timestamp()
    players: dict[str, Any] = {}
    failed = 0
    for account in sorted(set(account_ids)):
        key = str(account)
        listed = stratz_games = None
        try:
            listed = _opendota_games(opendota.get_json, account, oldest)
        except (error_type, ValueError) as error:
            print(f"OpenDota: match list for {account} failed ({error})")
        if stratz is not None:
            try:
                stratz_games = _stratz_games(stratz, account, oldest)
            except (httpx.HTTPError, ValueError, StratzError) as error:
                print(f"STRATZ: position history for {account} failed ({error})")
        # A source that failed this run would leave a thinner record: keep the previous one if there is one.
        if (listed is None or (stratz is not None and stratz_games is None)) and key in stored:
            players[key] = stored[key]
            failed += 1
            continue
        if listed is None and stratz_games is None:
            failed += 1
            continue
        known = {game["id"]: game for game in stratz_games or []}
        derived = {game["id"]: game for game in listed or []}
        compared = agreed = stats_compared = stats_agreed = 0
        every = []
        numbers: dict[int, list[Any]] = {}
        for match_id in sorted(known.keys() | derived.keys(), key=lambda item: -(known.get(item) or derived[item])["start"]):
            game = known.get(match_id) or derived[match_id]
            other = derived.get(match_id, {}).get("position")
            if match_id in known and other:
                compared += 1
                agreed += other == game["position"]
            position = game["position"] or other
            # Per-game numbers: OpenDota's when it has them, else STRATZ's; where both have them, count agreement.
            od_stats, sz_stats = derived.get(match_id, {}).get("stats"), known.get(match_id, {}).get("stats")
            if od_stats and sz_stats:
                stats_compared += 1
                stats_agreed += od_stats == sz_stats
            imp = known.get(match_id, {}).get("imp")
            numbers[match_id] = [*(od_stats or sz_stats or [None] * len(OPENDOTA_STATS)), imp if isinstance(imp, int) else None]
            if position:
                every.append((game["start"], position, game["won"], game["hero"] or derived.get(match_id, {}).get("hero"), match_id in known, match_id))
        games = every[:SAMPLE]
        from_stratz = sum(game[4] for game in games)
        sources = {"stratz": from_stratz, "opendota": len(games) - from_stratz}
        positions = {position: [0, 0] for position in "12345"}
        heroes: dict[int, list[int]] = {}
        for _, position, won, hero, *_ in games:
            positions[position][0] += 1
            positions[position][1] += won
            if isinstance(hero, int) and hero > 0:
                heroes.setdefault(hero, [0, 0])
                heroes[hero][0] += 1
                heroes[hero][1] += won
        pool: dict[str, dict[int, list[int]]] = {position: {} for position in "12345"}
        for _, position, won, hero, *_ in every:
            if isinstance(hero, int) and hero > 0:
                record = pool[position].setdefault(hero, [0, 0])
                record[0] += 1
                record[1] += won
        players[key] = {
            "games": len(games),
            "since": datetime.fromtimestamp(min(game[0] for game in games), now.tzinfo).date().isoformat() if games else None,
            "positions": positions,
            # The most played heroes in the same games: [hero ID, games, wins].
            "heroes": _top(heroes, TOP_HEROES),
            "sources": sources,
            # Matches both sources place: [same position, compared].
            "position_check": [agreed, compared],
            # Every counted game in the window: [games, wins] overall and each position's most played heroes.
            "pool_games": [len(every), sum(game[2] for game in every)],
            "pool": {position: _top(record, POOL_SIZE) for position, record in pool.items()},
            # The sampled games, newest first: [match ID, position, hero ID or None]. The heatmap batch reads
            # them and finds the player in a replay by hero, since hidden profiles have no account ID there.
            "matches": [[game[5], int(game[1]), game[3] if isinstance(game[3], int) and game[3] > 0 else None] for game in games],
            # The same games' [won, start, kills, deaths, assists, GPM, XPM, last hits, hero damage, STRATZ IMP];
            # numbers a source lacked are None.
            "stats": [[int(game[2]), game[0], *numbers[game[5]]] for game in games],
            # Games both sources have numbers for: [identical, compared].
            "stats_check": [stats_agreed, stats_compared],
        }
    _write(data_dir / "position-stats.json", {"schema_version": 1, "generated_at_utc": _iso(now), "sample": SAMPLE, "players": players})
    return {"players": len(players), "failed": failed}
