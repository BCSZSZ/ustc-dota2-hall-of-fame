"""Page data for 迷乱奇境英雄榜 (site/rpg): stats.json, names.json and the mode's icons.

stats.json holds every run with a league player in it and one row per league player per run, with the numbers from
the replay summary and the 最夯 score. Records, tables and filters are computed in the browser from these rows.
Players outside the league roster appear only as teammates: they count in a run's team totals (the score's shares)
but never get a row, a record or a place on a board.

names.json holds Valve's Simplified Chinese names for everything the runs mention (difficulties, rooms, items,
souvenirs, enchantments, abilities, bosses, titles) and where each icon is. Names come from the game's own
localization: the event's addon_schinese.txt (extracted from the game client by feng-yifan/cosmicchaos; the only
source of the souvenirs' and event items' names, checked 2026-12-10: dotabuff/d2vpkr and GameTracking-Dota2 have
only the base game's files and the English addon file) first, then dark_carnival_game_mode_schinese.txt and the
ability and item files from d2vpkr. A hero enchantment has no name of its own and is named from its ability and the
value it raises. tips.json holds the hover text of items, souvenirs and enchantments (rpg_tips.py). Icons already on the site are reused; the rest
are saved to site/rpg/img from Steam's CDN or, for event-only art, from feng-yifan/cosmicchaos (images extracted
from the game client). Enchantments have no icon.
"""

from __future__ import annotations

import argparse
import re
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from typing import Any

import httpx
from PIL import Image

import rpg_tips
from match_details import ABILITY_IMAGE_SIZE, IMAGE_CDN, ITEM_IMAGE_SIZE, LOCALIZATION_URL, _iso, _read, _write

SITE = Path("site")
DATA_DIR = SITE / "rpg" / "data"
IMAGE_DIR = SITE / "rpg" / "img"
LOCALIZATION_FILES = ("dark_carnival_game_mode", "abilities", "items")
# Names are fetched again when one is missing or this old.
NAMES_MAX_AGE = timedelta(days=1)
STEAM_ICONS = IMAGE_CDN + "/apps/dota2/images/dota_react"
EVENT_ICONS = "https://raw.githubusercontent.com/feng-yifan/cosmicchaos/main/site/assets"
SOUVENIR_PREFIX = "item_dark_carnival_relic_"
AFFIX_PREFIX = "item_dark_carnival_affix_"
FINAL_BOSS = "npc_dota_boss_cogliacci"
DIFFICULTY_NAMES = 5  # 0-4 have names; 5 and up are 疯魔：N
# The 最夯 score: each share is the player's part of the team total, so an even split scores 100.
WEIGHTS = {"boss": 0.35, "damage": 0.30, "kills": 0.10, "healing": 0.10, "survival": 0.15}
LEVEL_STEP = 0.25  # each difficulty level adds 25%
FULL_ROUNDS = 14  # rooms in a cleared run
# Value names Valve shares across abilities, for enchantments whose value has no tooltip of its own.
VALUE_LABELS = {"abilitycooldown": "冷却时间", "abilitymanacost": "魔法消耗", "abilitydamage": "伤害",
                "abilitycastrange": "施法距离", "abilityduration": "持续时间", "abilitycharges": "充能次数",
                "abilitychargerestoretime": "充能时间"}
# A pair may end in a comment ("dota_ability_variable_armor" "护甲" // $armor).
_PAIR = re.compile(r'^\s*"([^"]+)"\s*"(.*?)"\s*(?://.*)?$', re.MULTILINE)
_TAGS = re.compile(r"<[^>]+>")


# ---------- names ----------

def read_localization(texts: list[str]) -> dict[str, str]:
    """Lower-cased key -> text; a "key:n" variant also answers for "key"."""
    table: dict[str, str] = {}
    for text in texts:
        for key, value in _PAIR.findall(text):
            key = key.lower()
            table.setdefault(key, value)
            if ":" in key:
                table.setdefault(key.split(":")[0], value)
    return table


def _clean(text: str) -> str:
    return _TAGS.sub("", text).replace("\\n", "").strip().strip("：:").lstrip("%+").strip()


def lookup(table: dict[str, str], name: str) -> str | None:
    for key in (name, f"DOTA_Tooltip_Ability_{name}", f"DOTA_Item_{name.removeprefix('item_')}"):
        if (text := table.get(key.lower())) and _clean(text):
            return _clean(text)
    return None


def _value_labels(table: dict[str, str], ability: str, words: list[str]) -> list[str]:
    """Names of the values an enchantment raises: the longest runs of words that are values of the ability."""
    labels, start = [], 0
    while start < len(words):
        for end in range(len(words), start, -1):
            value = "_".join(words[start:end])
            if label := (VALUE_LABELS.get(value.lower()) or lookup(table, f"{ability}_{value}")):
                if label not in labels:
                    labels.append(label)
                start = end
                break
        else:
            # The last word (the quantity: damage, chance, radius...) may name a longer value: the shortest one.
            word = words[start]
            names = sorted((value for value in _values(table, ability) if word.lower() in value.split("_")), key=len)
            if start == len(words) - 1 and names and (label := lookup(table, f"{ability}_{names[0]}")) and label not in labels:
                labels.append(label)
            start += 1
    return labels


_TOOLTIP = "dota_tooltip_ability_"
_TOOLTIPS: dict[int, dict[str, list[str]]] = {}  # per table: first word of the name -> tooltip names


def _values(table: dict[str, str], ability: str) -> list[str]:
    """The ability's value names that have a tooltip."""
    if id(table) not in _TOOLTIPS:
        index: dict[str, list[str]] = {}
        for key in table:
            if key.startswith(_TOOLTIP):
                name = key.removeprefix(_TOOLTIP)
                index.setdefault(name.partition("_")[0], []).append(name)
        _TOOLTIPS[id(table)] = index
    prefix = f"{ability.lower()}_"
    return [name.removeprefix(prefix) for name in _TOOLTIPS[id(table)].get(prefix.partition("_")[0], [])
            if name.startswith(prefix)
            and not name.removeprefix(prefix).startswith(("description", "lore", "note", "shard", "scepter", "facet"))]


def affix_name(table: dict[str, str], name: str,
               targets: dict[str, tuple[str, list[str]]] | None = None) -> str | None:
    """An enchantment's own name; else "<ability> · <values>" for item_dark_carnival_affix_<ability>_<values>, the
    ability being a hero ability or a souvenir (relic_<name>); else "邪异 · <effect>" for an eldritch one. Where the
    name's words do not lead to an ability (a souvenir without a description, Valve's own misspelling), targets
    (rpg_tips.affix_targets: what the enchantment changes, from its KeyValues) names it."""
    short = name.removeprefix(AFFIX_PREFIX)
    if short.startswith("eldritch_") and (text := table.get(f"darkcarnival_eldritch_{short}_description")):
        return f"{lookup(table, 'DarkCarnival_ItemRarity_Eldritch') or '邪异'} · {_clean(re.sub(r'{[^}]*}点?|%|。', '', text))}"
    if own := lookup(table, name):
        return own
    target = (targets or {}).get(name.lower())
    target_labels = list(dict.fromkeys("等级" if var == "additional_levels" else found[0] for var in target[1]
                                       if (found := rpg_tips.label(table, target[0], var, shared=True)) and found[0])
                         ) if target else []
    parts = short.split("_")
    for cut in range(len(parts) - 1, 0, -1):
        head = "_".join(parts[:cut])
        # An ability has a description; a value's tooltip ("<ability>_<value>") does not.
        for ability in (head, f"{head}_dc", f"item_dark_carnival_{head}"):
            words = parts[cut:]
            # "<ability>_dc_<value>" names the event's own version of the ability, never a value called dc.
            if words[0] == "dc":
                continue
            if f"dota_tooltip_ability_{ability}_description" in table and (ability_text := lookup(table, ability)):
                labels = ["等级"] if words == ["level"] else _value_labels(table, ability, words) or target_labels
                return f"{ability_text} · {'/'.join(labels)}" if labels else ability_text
    if target and (ability_text := lookup(table, target[0])):
        return f"{ability_text} · {'/'.join(target_labels)}" if target_labels else ability_text
    return None


def used_keys(runs: list[dict[str, Any]]) -> dict[str, set[str]]:
    keys: dict[str, set[str]] = {kind: set() for kind in
                                 ("item", "souvenir", "affix", "ability", "boss", "room", "accolade", "level")}
    for run in runs:
        summary = run["summary"]
        if summary is None:
            keys["level"].add(str(run["level"]))
            continue
        keys["level"].add(str(summary.get("ascension_level")))
        keys["room"].update(room["encounter_name"] for room in summary.get("round_list") or [])
        keys["accolade"].update(entry["accolade"] for entry in summary.get("accolade_list") or [])
        for player in summary.get("player_list", {}).values():
            for item in player.get("item_list") or []:
                keys["souvenir" if item.get("souvenir") else "item"].add(item["name"])
                for affix in item.get("affix_list") or []:
                    keys["affix"].add(affix["name"])
                    if affix.get("eldritch_affix"):
                        keys["affix"].add(affix["eldritch_affix"])
            keys["ability"].update(ability["name"] for ability in player.get("ability_list") or [])
            # Damage and healing sources (the run page's breakdowns); attacks and regeneration are named on the page.
            for source in (player.get("damage_list") or []) + (player.get("healing_list") or []):
                ability = source.get("ability") or ""
                if ability and ability not in ("attack", "regen"):
                    kind = "souvenir" if ability.startswith(SOUVENIR_PREFIX) else "item" if ability.startswith("item_") else "ability"
                    keys[kind].add(ability)
            keys["boss"].update(boss["unit"] for boss in player.get("boss_damage_list") or [])
    return keys


def public_keys(data_dir: Path, keys: dict[str, set[str]]) -> dict[str, set[str]]:
    """Add the keys of the 全服出装 builds (rpg_public.py: public/runs) so they get names and icons too, and its
    difficulty."""
    level = _read(data_dir / "public" / "index.json").get("level")
    if level is not None:
        keys["level"].add(str(level))
    for path in (data_dir / "public" / "runs").glob("*.json"):
        run = _read(path)
        if run.get("lvl") is not None:
            keys["level"].add(str(run["lvl"]))
        for player in run.get("players", []):
            keys["accolade"].update(player.get("titles") or [])
            for kind, loadouts in (("item", player.get("items") or []), ("souvenir", player.get("souv") or [])):
                for item, affixes in loadouts:
                    keys[kind].add(item)
                    for affix, _, cost in affixes:
                        keys["affix"].add(affix)
                        if cost:
                            keys["affix"].add(cost)
    return keys


def build_names(table: dict[str, str], keys: dict[str, set[str]],
                targets: dict[str, tuple[str, list[str]]] | None = None) -> dict[str, dict[str, str]]:
    """Chinese name per key; a key without one falls back to a readable form of its ID."""
    def name(kind: str, key: str) -> str | None:
        if kind == "level":
            level = int(key)
            if level < DIFFICULTY_NAMES:
                return lookup(table, f"DOTA_DarkCarnivalGameMode_AscensionName_{level}")
            text = lookup(table, "DOTA_DarkCarnivalGameMode_AscensionName_Infinite")
            return text.replace("{d:ascension_level}", str(level - DIFFICULTY_NAMES + 1)) if text else None
        if kind == "affix":
            return affix_name(table, key, targets)
        if kind == "accolade":
            return lookup(table, f"DarkCarnival_PostGame_Accolade_{key}")
        return lookup(table, key)

    def readable(key: str) -> str:
        for prefix in (AFFIX_PREFIX, SOUVENIR_PREFIX, "item_dc_", "item_", "npc_dota_"):
            key = key.removeprefix(prefix)
        return key.replace("_", " ")

    return {kind: {key: name(kind, key) or readable(key) for key in sorted(values)} for kind, values in keys.items()}


# ---------- icons ----------

def _save(http: httpx.Client, url: str, path: Path, size: tuple[int, int]) -> bool:
    try:
        response = http.get(url)
        response.raise_for_status()
        image = Image.open(BytesIO(response.content))
        image.thumbnail(size)
        path.parent.mkdir(parents=True, exist_ok=True)
        image.save(path, "WEBP", quality=85)
        return True
    except (httpx.HTTPError, OSError):
        return False


def icon_sources(kind: str, key: str) -> list[str]:
    if kind == "souvenir":
        return [f"{EVENT_ICONS}/relics/{key.removeprefix(SOUVENIR_PREFIX)}.png"]
    if kind == "item":
        short = key.removeprefix("item_")
        base = short.removeprefix("dc_")
        return [*{f"{STEAM_ICONS}/items/{name}.png": None for name in (short, base)}, f"{EVENT_ICONS}/items/{key}.png"]
    if kind == "ability":
        base = key.removesuffix("_dc").replace("_dc_", "_")
        return [*{f"{STEAM_ICONS}/abilities/{name}.png": None for name in (key, base)}, f"{EVENT_ICONS}/abilities/{key}.png"]
    if kind == "boss":
        short = key.removeprefix("npc_dota_").removeprefix("boss_").removesuffix("_automaton")
        folder = "enemies" if key == FINAL_BOSS else "bosses"
        return [f"{EVENT_ICONS}/{folder}/{short}.png"]
    return []


def site_icon(kind: str, key: str, site: Path, ability_ids: dict[str, str]) -> str | None:
    """An icon the main site already has, as a path from site/rpg/."""
    if kind == "item":
        for short in (key.removeprefix("item_"), key.removeprefix("item_").removeprefix("dc_")):
            if (site / "img" / "items" / f"{short}.webp").exists():
                return f"../img/items/{short}.webp"
    if kind == "ability":
        for name in (key, key.removesuffix("_dc")):
            ability_id = ability_ids.get(name)
            if ability_id and (site / "img" / "abilities" / f"{ability_id}.webp").exists():
                return f"../img/abilities/{ability_id}.webp"
    return None


def ensure_icons(*, keys: dict[str, set[str]], site: Path, image_dir: Path, http: httpx.Client,
                 tried: set[str]) -> tuple[dict[str, dict[str, str]], list[str]]:
    """Icon path (from site/rpg/) per key, saving missing ones; keys in tried are not fetched again."""
    constants = _read(site / "data" / "constants.json")
    ability_ids = {Path(value.get("img", "")).stem: ability_id for ability_id, value in constants.get("abilities", {}).items()}
    sizes = {"item": ITEM_IMAGE_SIZE, "souvenir": (64, 64), "ability": ABILITY_IMAGE_SIZE, "boss": (96, 96)}
    icons: dict[str, dict[str, str]] = {}
    missing: list[str] = []
    for kind, size in sizes.items():
        icons[kind] = {}
        for key in sorted(keys.get(kind, ())):
            if found := site_icon(kind, key, site, ability_ids):
                icons[kind][key] = found
                continue
            path = image_dir / kind / f"{key}.webp"
            if not path.exists() and f"{kind}:{key}" not in tried:
                for url in icon_sources(kind, key):
                    if _save(http, url, path, size):
                        break
            if path.exists():
                icons[kind][key] = f"img/{kind}/{key}.webp"
            else:
                missing.append(f"{kind}:{key}")
    return icons, missing


# ---------- runs ----------

def _numbers(player: dict[str, Any]) -> dict[str, int]:
    return {"damage": player.get("hero_damage", 0) + player.get("unit_damage", 0), "boss": player.get("boss_damage", 0),
            "kills": player.get("creep_kills", 0) + player.get("captain_kills", 0) + player.get("elite_kills", 0),
            "healing": player.get("healing", 0), "deaths": player.get("deaths", 0)}


def scores(summary: dict[str, Any]) -> dict[str, tuple[float, float]]:
    """Per player ID: (performance, 最夯 score). Performance is the weighted team share, 100 for an even split; the
    score multiplies it by the difficulty and the result (a loss counts by how far the run got)."""
    team = {player_id: _numbers(player) for player_id, player in summary.get("player_list", {}).items()}
    size = len(team)
    if not size:
        return {}
    totals = {key: sum(numbers[key] for numbers in team.values()) for key in ("damage", "boss", "kills", "healing", "deaths")}
    level = summary.get("ascension_level") or 0
    rounds = summary.get("rounds_played") or 0
    result = 1.0 if summary.get("won_game") else 0.5 + 0.5 * min(max(rounds - 1, 0), FULL_ROUNDS) / FULL_ROUNDS
    out = {}
    for player_id, numbers in team.items():
        share = {key: numbers[key] / totals[key] if totals[key] else 1 / size for key in ("damage", "boss", "kills", "healing")}
        share["survival"] = ((1 - numbers["deaths"] / totals["deaths"]) / (size - 1)
                             if totals["deaths"] and size > 1 else 1 / size)
        performance = 100 * size * sum(WEIGHTS[key] * share[key] for key in WEIGHTS)
        out[player_id] = (round(performance, 1), round(performance * (1 + LEVEL_STEP * level) * result, 1))
    return out


def _loadout(item: dict[str, Any]) -> list[Any]:
    return [item["name"], [[affix["name"], affix.get("level"), affix.get("eldritch_affix")]
                           for affix in item.get("affix_list") or []]]


def bonus_gold(rooms: list[dict[str, Any]], player_id: str, played: list[dict[str, Any]] | None = None) -> list[list[Any]]:
    """[room, share, champion, gold, tomes, lives] for each bonus round. The share is the gold the summary gives each
    player: all four get the same, except that in four of the games the winner gets 200 or 400 more (split when tied;
    checked on the 167 runs of 2026-12-08). Hero Cannonball and Rolling Globe have no such bonus, so no one wins them.
    gold, tomes and lives are what this player picked up in the round (played: the run's "bonus", see
    rpg_replay.bonus_rounds); None when the replay was not read for them, and gold None in Hero Cannonball, whose
    gold is not picked up."""
    picked = {entry["round"]: entry["players"] for entry in played or []}
    result = []
    for number, room in enumerate(rooms, 1):
        golds = room.get("player_gold") or {}
        if not room["encounter_name"].startswith("bonus_") or player_id not in golds:
            continue
        gold, top = golds[player_id], max(golds.values())
        mine = picked.get(number, {}).get(player_id) or {}
        result.append([room["encounter_name"], gold, int(gold == top > min(golds.values())),
                       mine.get("gold"), mine.get("tomes"), mine.get("lives")])
    return result


def hero_ids(constants: dict[str, Any]) -> dict[str, int]:
    """Hero ID per unit name (npc_dota_hero_*), from constants.json."""
    return {hero["key"]: int(hero_id) for hero_id, hero in constants.get("heroes", {}).items() if hero.get("key")}


def run_heroes(run: dict[str, Any], heroes_by_unit: dict[str, int]) -> dict[str, Any]:
    """Hero ID per player ID. OpenDota's, except where it has none (0 for a player whose hero was gone at the end,
    e.g. Kotori in 9116222587): then the one hero unit that dealt the player's damage in the replay summary. Checked
    2026-12-08 on 356 runs: where OpenDota has a hero, that unit is the same hero for all 1423 players."""
    result = {}
    for player_id, player in run["players"].items():
        hero = player.get("hero_id")
        if not hero:
            summary = (run["summary"] or {}).get("player_list", {}).get(player_id) or {}
            units = {entry.get("unit") for entry in summary.get("damage_list") or [] if entry.get("is_hero")}
            found = {heroes_by_unit[unit] for unit in units if unit in heroes_by_unit}
            hero = found.pop() if len(found) == 1 else hero
        result[player_id] = hero
    return result


def build_stats(*, runs: list[dict[str, Any]], roster: set[int], names: dict[str, str], now: datetime,
                heroes_by_unit: dict[str, int] | None = None) -> dict[str, Any]:
    run_rows, rows, bare = [], [], []
    for run in sorted(runs, key=lambda item: -item["start_time"]):
        summary = run["summary"]
        team = run["players"]
        heroes = run_heroes(run, heroes_by_unit or {})
        members = [player_id for player_id, player in team.items() if player.get("account_id") in roster]
        if not members:
            continue
        if summary is None:
            # No summary: only the difficulty (from the replay's game rules), the result (the match record) and the
            # team. Kept apart so records and tables never see a run without its numbers; 肉山宝宝 counts it.
            bare.append({"m": run["match_id"], "t": run["start_time"], "lvl": run["level"], "won": bool(run.get("won")),
                         "team": [[player.get("account_id") if player.get("account_id") in roster else None, heroes[player_id]]
                                  for player_id, player in sorted(team.items(), key=lambda pair: int(pair[0]))]})
            continue
        rooms = summary.get("round_list") or []
        run_rows.append({
            "m": run["match_id"], "t": run["start_time"], "lvl": summary.get("ascension_level"),
            "won": bool(summary.get("won_game")), "rounds": summary.get("rounds_played"), "time": summary.get("game_time"),
            "end": rooms[-1]["encounter_name"] if rooms else None,
            "rooms": [[room["encounter_name"], room.get("stars_earned")] for room in rooms],
        })
        ranked = scores(summary)
        # [account (None outside the roster), hero, 最夯 score] per player slot.
        run_rows[-1]["team"] = [[player.get("account_id") if player.get("account_id") in roster else None,
                                 heroes[player_id], ranked.get(player_id, (0, 0))[1]]
                                for player_id, player in sorted(team.items(), key=lambda pair: int(pair[0]))]
        titles: dict[str, list[str]] = {}
        for entry in summary.get("accolade_list") or []:
            titles.setdefault(str(entry.get("player_id")), []).append(entry["accolade"])
        for player_id in members:
            player = summary["player_list"].get(player_id)
            if player is None:
                continue
            items = sorted((item for item in player.get("item_list") or []), key=lambda item: item.get("slot", 99))
            bosses = {boss["unit"]: boss["damage"] for boss in player.get("boss_damage_list") or []}
            performance, score = ranked[player_id]
            rows.append({
                "m": run["match_id"], "a": team[player_id]["account_id"], "h": heroes[player_id], "p": int(player_id),
                "dmg": player.get("hero_damage", 0), "unit": player.get("unit_damage", 0), "boss": player.get("boss_damage", 0),
                "final": bosses.get(FINAL_BOSS, 0), "taken": player.get("damage_taken", 0), "heal": player.get("healing", 0),
                "ck": player.get("creep_kills", 0), "cap": player.get("captain_kills", 0), "eli": player.get("elite_kills", 0),
                "d": player.get("deaths", 0), "perf": performance, "score": score,
                "titles": titles.get(player_id, []),
                # [item, [[enchantment, level, eldritch cost or None], ...]]: each enchantment stays on its item.
                "items": [_loadout(item) for item in items if not item.get("souvenir")],
                "souv": [_loadout(item) for item in items if item.get("souvenir")],
                "bosses": bosses,
                "abil": [[ability["name"], ability.get("level")] for ability in player.get("ability_list") or []],
                "bonus": bonus_gold(rooms, player_id, run.get("bonus")),
            })
    return {"schema_version": 2, "generated_at_utc": _iso(now),
            "score": {"weights": WEIGHTS, "level_step": LEVEL_STEP, "full_rounds": FULL_ROUNDS},
            "players": {str(account): names.get(str(account), str(account)) for account in sorted(roster)},
            "runs": run_rows, "rows": rows, "bare": bare}


def load_runs(data_dir: Path) -> list[dict[str, Any]]:
    """Runs with a summary, and runs without one whose difficulty was read from the replay (their result is the
    match record's: Steam's winner, else OpenDota's)."""
    matches = {row["match_id"]: row for row in _read(data_dir / "matches.json").get("matches", [])}
    runs = []
    for path in sorted((data_dir / "runs").glob("*.json")):
        run = _read(path)
        row = matches.get(run.get("match_id"))
        if row is None or not (run.get("summary") or run.get("level") is not None):
            continue
        runs.append({**run, "start_time": row["start_time"], "won": row.get("won")})
    return runs


def refresh(*, site: Path, http: httpx.Client, now: datetime) -> dict[str, int]:
    data_dir, image_dir = site / "rpg" / "data", site / "rpg" / "img"
    runs = load_runs(data_dir)
    keys = public_keys(data_dir, used_keys(runs))
    previous = _read(data_dir / "names.json")
    known = all(key in previous.get("names", {}).get(kind, {}) for kind, values in keys.items() for key in values)
    fresh = previous.get("generated_at_utc") and now - datetime.fromisoformat(previous["generated_at_utc"]) < NAMES_MAX_AGE
    if known and fresh and (data_dir / "tips.json").exists():
        payload = previous
    else:
        get = lambda url: http.get(url).raise_for_status().text  # noqa: E731
        blocks, targets, modifiers = None, None, {}
        try:
            blocks = rpg_tips.kv_blocks([get(url) for url in rpg_tips.KV_SOURCES])
            targets = rpg_tips.affix_targets(blocks)
            modifiers = rpg_tips.parse_modifiers(get(rpg_tips.MODIFIERS))
        except httpx.HTTPError as error:
            print(f"Item values: failed ({error}); keeping the previous tips")
        try:
            texts = [get(rpg_tips.ADDON_LOCALIZATION.format(language="schinese")),
                     *(get(LOCALIZATION_URL.format(group=group, language="schinese")) for group in LOCALIZATION_FILES)]
            table = read_localization(texts)
            names = build_names(table, keys, targets)
            if blocks is not None:
                _write(data_dir / "tips.json", {"generated_at_utc": _iso(now),
                                                "tips": rpg_tips.build_tips(table, blocks, modifiers, keys)})
        except httpx.HTTPError as error:
            print(f"Localization: failed ({error}); keeping the previous names")
            names = {kind: {**{key: key for key in values}, **previous.get("names", {}).get(kind, {})}
                     for kind, values in keys.items()}
        # A day later every missing icon is tried again.
        icons, missing = ensure_icons(keys=keys, site=site, image_dir=image_dir, http=http,
                                      tried=set(previous.get("missing_icons", [])) if fresh else set())
        payload = {"generated_at_utc": _iso(now), "names": names, "icons": icons, "missing_icons": missing}
        _write(data_dir / "names.json", payload)
    league = _read(site / "data" / "league.json")
    # Inactive players (site/data/inactive_players.json via league.json) count like teammates outside the roster:
    # their games are still collected in runs/, only their own rows and records leave the page.
    roster = set(_read(data_dir / "matches.json").get("roster", [])) - set(league.get("inactive_players", []))
    stats = build_stats(runs=runs, roster=roster, names=league.get("player_names", {}), now=now,
                        heroes_by_unit=hero_ids(_read(site / "data" / "constants.json")))
    # Rewritten only when something besides the time changed, so a run without new games commits nothing.
    before = _read(data_dir / "stats.json")
    if {**before, "generated_at_utc": None} != {**stats, "generated_at_utc": None}:
        _write(data_dir / "stats.json", stats)
    return {"runs": len(stats["runs"]), "rows": len(stats["rows"]), "missing_icons": len(payload.get("missing_icons", []))}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build 迷乱奇境英雄榜 page data")
    parser.add_argument("--site", type=Path, default=SITE)
    args = parser.parse_args(argv)
    with httpx.Client(timeout=30.0, follow_redirects=True, headers={"User-Agent": "ustc-dota2-hall-of-fame/1.0"}) as http:
        result = refresh(site=args.site, http=http, now=datetime.now(UTC))
    print(f"迷乱奇境 page data: {result['runs']} runs, {result['rows']} league-player rows, {result['missing_icons']} icons missing")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
