"""High-bracket item timings and talent picks for the heroes league players use (site/data/hero-builds.json).

The match page's 本局表现 compares a player's item timings and talents with these. For every hero and position
seen in league matches, STRATZ gives Divine-Immortal ranked games of the last two full weeks: each completed
item's first-purchase minute histogram, each talent's picks and wins, and each ability's first-learned level
(whose level-1 rows count the hero's matches, and which the 技能加点 table shows per ability). OpenDota gives each major item's purchase timings per hero in
all ranks over four weeks (/scenarios/itemTimings: every purchase up to 30 minutes of items costing 1400 or more,
in buckets). OpenDota has no aggregate talent or skill data, so talents come from STRATZ alone.

STRATZ's talent statistics drop talents it does not know yet (newer than its constants); when a hero has
exactly one such talent, its picks are the abilityMinLevel rows STRATZ labels ability 0. Each source that
fails keeps its part of the previous file.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

import httpx

from match_details import _iso, _read, _write
from stratz import StratzError, post_graphql

WEEKS = 2
WEEK_SECONDS = 7 * 86400
# STRATZ drops histogram cells under its default match limit (about 250); 10 keeps the tails.
MATCH_LIMIT = 10
# Larger batches (150 fields) get "analytics database is at capacity" from STRATZ (2026-12-02).
FIELDS_PER_REQUEST = 60
# OpenDota counts only items costing at least this much in /scenarios/itemTimings.
OPENDOTA_MIN_COST = 1400
ATTRIBUTE_BONUS = 730
FIELDS = {
    "f": "itemFullPurchase(heroId: {hero}, week: {week}, bracketBasicIds: [DIVINE_IMMORTAL], positionIds: [POSITION_{pos}], "
         "matchLimit: %d) {{ itemId instance time matchCount winCount }}" % MATCH_LIMIT,
    "t": "talent(heroId: {hero}, week: {week}, bracketBasicIds: [DIVINE_IMMORTAL], positionIds: [POSITION_{pos}]) "
         "{{ abilityId matchCount winCount }}",
    "n": "abilityMinLevel(heroId: {hero}, week: {week}, bracketBasicIds: [DIVINE_IMMORTAL], positionIds: [POSITION_{pos}]) "
         "{{ abilityId level matchCount winCount }}",
}


def full_weeks(now: datetime) -> list[int]:
    """Start times of the last WEEKS finished STRATZ weeks (they start Thursday 00:00 UTC, as the epoch did)."""
    current = int(now.timestamp()) // WEEK_SECONDS
    return [(current - back) * WEEK_SECONDS for back in range(WEEKS, 0, -1)]


def league_pairs(data_dir: Path) -> list[tuple[int, int]]:
    """Every (hero, position) in counted league matches, with the corrected positions the site uses."""
    fixes = _read(data_dir / "positions.json")
    pairs = set()
    for match in _read(data_dir / "matches.json").get("matches", []):
        for player in match.get("players", []):
            fixed = (fixes.get(str(match["match_id"])) or {}).get(str(player.get("slot")))
            position = fixed["pos"] if fixed else player.get("pos")
            if isinstance(player.get("hero"), int) and position in (1, 2, 3, 4, 5):
                pairs.add((player["hero"], position))
    return sorted(pairs)


def _stratz_rows(http: httpx.Client, pairs: list[tuple[int, int]], weeks: list[int]) -> dict[tuple[int, int], dict[str, list]]:
    fields = [(f"{kind}{hero}_{pos}_{index}", template.format(hero=hero, pos=pos, week=week), (hero, pos), kind)
              for hero, pos in pairs for index, week in enumerate(weeks) for kind, template in FIELDS.items()]
    rows: dict[tuple[int, int], dict[str, list]] = {}
    for start in range(0, len(fields), FIELDS_PER_REQUEST):
        batch = fields[start:start + FIELDS_PER_REQUEST]
        data = post_graphql(http, "query { heroStats { %s } }" % " ".join(f"{alias}: {body}" for alias, body, _, _ in batch))
        stats = data.get("heroStats") or {}
        for alias, _, pair, kind in batch:
            rows.setdefault(pair, {"f": [], "t": [], "n": []})[kind].extend(stats.get(alias) or [])
    return rows


def _summarise(rows: dict[str, list], items_by_id: dict[int, str], talents: list[dict[str, Any]],
               abilities: set[str] = frozenset()) -> dict[str, Any] | None:
    matches = sum(row["matchCount"] for row in rows["n"] if row.get("level") == 1)
    if not matches:
        return None
    items: dict[str, list[float]] = {}
    for row in rows["f"]:
        key = items_by_id.get(row.get("itemId"))
        if key is None or row.get("instance") != 0:
            continue
        entry = items.setdefault(key, [0, 0.0, 0])
        entry[0] += row["matchCount"]
        entry[1] += row["time"] * row["matchCount"]
        entry[2] += row["winCount"]
    picks: dict[int, list[int | None]] = {}
    for row in rows["t"]:
        if row.get("abilityId") != ATTRIBUTE_BONUS:
            entry = picks.setdefault(row["abilityId"], [0, 0])
            entry[0] += row["matchCount"]
            entry[1] += row["winCount"]
    first: dict[str, dict[int, int]] = {}
    for row in rows["n"]:
        if str(row.get("abilityId")) in abilities:
            levels = first.setdefault(str(row["abilityId"]), {})
            levels[row["level"]] = levels.get(row["level"], 0) + row["matchCount"]
    unknown = [talent["id"] for talent in talents if talent["id"] not in picks]
    if len(unknown) == 1:
        picks[unknown[0]] = [sum(row["matchCount"] for row in rows["n"] if row.get("abilityId") == 0), None]
    return {
        "matches": matches,
        # Item: [games bought, mean first-purchase minute, wins].
        "items": {key: [count, round(total / count, 1), wins] for key, (count, total, wins) in sorted(items.items()) if count},
        # Talent ability ID: [games picked, wins or null when recovered from unlabelled rows].
        "talents": {str(talent["id"]): picks[talent["id"]] for talent in talents if talent["id"] in picks},
        # Ability ID: [[level first learned, games], ...].
        "skills": {key: sorted(levels.items()) for key, levels in sorted(first.items(), key=lambda item: int(item[0]))},
    }


def _stratz_builds(http: httpx.Client, pairs: list[tuple[int, int]], weeks: list[int], constants: dict[str, Any]) -> dict[str, Any]:
    items_by_id = {item["id"]: key for key, item in constants.get("items", {}).items() if item.get("major") and isinstance(item.get("id"), int)}
    builds: dict[str, Any] = {}
    for (hero, pos), rows in _stratz_rows(http, pairs, weeks).items():
        summary = _summarise(rows, items_by_id, constants.get("talents", {}).get(str(hero), []), set(constants.get("abilities", {})))
        if summary:
            builds.setdefault(str(hero), {})[str(pos)] = summary
    if not builds:
        raise ValueError("STRATZ returned no hero builds")
    return builds


def _opendota_timings(get_json: Any, data_dir: Path, constants: dict[str, Any], heroes: set[int]) -> dict[str, Any]:
    items = constants.get("items", {})
    wanted = sorted({key for match in _read(data_dir / "matches.json").get("matches", []) for player in match.get("players", [])
                     for key in player.get("built", {}) if (items.get(key) or {}).get("cost", 0) >= OPENDOTA_MIN_COST})
    timings: dict[str, dict[str, list[list[int]]]] = {}
    for key in wanted:
        rows = get_json(f"/scenarios/itemTimings?item={key}")
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict) or row.get("hero_id") not in heroes:
                continue
            try:  # OpenDota writes games and wins as strings
                timing = [int(row["time"]), int(row["games"]), int(row["wins"])]
            except (KeyError, TypeError, ValueError):
                continue
            timings.setdefault(str(row["hero_id"]), {}).setdefault(key, []).append(timing)
    for hero in timings.values():
        for rows in hero.values():
            rows.sort()
    if not timings:
        raise ValueError("OpenDota returned no item timings")
    return dict(sorted(timings.items(), key=lambda item: int(item[0])))


def refresh_hero_builds(*, data_dir: Path, stratz: httpx.Client | None, opendota: Any, now: datetime,
                        error_type: type[Exception] = Exception) -> dict[str, bool]:
    previous = _read(data_dir / "hero-builds.json")
    builds = {key: previous[key] for key in ("stratz", "weeks", "stratz_updated_utc", "opendota", "opendota_updated_utc") if key in previous}
    constants = _read(data_dir / "constants.json")
    pairs = league_pairs(data_dir)
    updated = {"stratz": False, "opendota": False}
    if stratz is not None and pairs:
        weeks = full_weeks(now)
        try:
            builds["stratz"] = _stratz_builds(stratz, pairs, weeks, constants)
            builds["weeks"] = [week // WEEK_SECONDS for week in weeks]
            builds["stratz_updated_utc"] = _iso(now)
            updated["stratz"] = True
        except (httpx.HTTPError, ValueError, KeyError, StratzError) as error:
            print(f"STRATZ: hero builds failed ({error}); keeping the previous ones")
    try:
        builds["opendota"] = _opendota_timings(opendota.get_json, data_dir, constants, {hero for hero, _ in pairs})
        builds["opendota_updated_utc"] = _iso(now)
        updated["opendota"] = True
    except (error_type, ValueError, KeyError) as error:
        print(f"OpenDota: item timings failed ({error}); keeping the previous ones")
    if any(updated.values()):
        _write(data_dir / "hero-builds.json", {
            "schema_version": 1,
            "generated_at_utc": _iso(now),
            "stratz_label": f"STRATZ 神话和冠绝一世排位，最近 {WEEKS} 个整周，同英雄同号位",
            "opendota_label": "OpenDota 全分段公开比赛，最近 4 周，30 分钟内的每次购买",
            **builds,
        })
    return updated
