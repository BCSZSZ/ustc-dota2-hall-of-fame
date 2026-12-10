"""Hover text for the 迷乱奇境 pages (site/rpg/data/tips.json): what an item, souvenir or enchantment does.

The text is Valve's own: the event's localization (addon_schinese.txt, extracted from the game client by
feng-yifan/cosmicchaos, as are the event's icons) and the base game's (dotabuff/d2vpkr), with the numbers filled in
from the game's KeyValues: the event's items, souvenirs and enchantments (cosmicchaos raw/npc), the base game's
items (d2vpkr items.txt) and the eldritch costs' modifiers (SteamDatabase/GameTracking-Dota2).

A tip is a list of blocks: ["h", heading], ["p", text] or ["v", label, value]. A number that differs by level is
written ⟦a/b/c/d⟧; the page shows the one for an enchantment's level (level n takes the min(n, count)-th: checked
2026-12-10, "bonus_charges" "0 0 0 1" appears only at levels 4 and 5) and all of them where no level is known.
"""

from __future__ import annotations

import re
from typing import Any

EVENT_NPC = "https://raw.githubusercontent.com/feng-yifan/cosmicchaos/main/raw"
ADDON_LOCALIZATION = EVENT_NPC + "/localization/addon_{language}.txt"
KV_SOURCES = (
    EVENT_NPC + "/npc/npc_items_custom.txt",
    EVENT_NPC + "/npc/npc_items_relics.txt",
    EVENT_NPC + "/npc/npc_items_affixes.txt",
    EVENT_NPC + "/npc/npc_items_souvenir_affixes.txt",
    EVENT_NPC + "/npc/npc_items_affixes_event_npcs.txt",
    "https://raw.githubusercontent.com/dotabuff/d2vpkr/master/dota/scripts/npc/items.txt",
)
MODIFIERS = ("https://raw.githubusercontent.com/SteamDatabase/GameTracking-Dota2/master/game/dota/pak01_dir/scripts/"
             "dark_carnival_game_mode_modifiers.vdata")
ELDRITCH_LEVELS = 5  # an eldritch cost grows by its per-rarity value with the enchantment's level (1-5)
# Value names Valve shares across abilities, for values without a tooltip of their own.
VALUE_LABELS = {"abilitycooldown": "冷却时间", "abilitymanacost": "魔法消耗", "abilitydamage": "伤害",
                "abilitycastrange": "施法距离", "abilityduration": "持续时间", "abilitycharges": "充能次数",
                "abilitychargerestoretime": "充能时间", "additional_levels": "技能等级"}
REDUCED = ("abilitycooldown", "abilitymanacost")
OPEN, CLOSE = "⟦", "⟧"

_TOKEN = re.compile(r'"((?:[^"\\]|\\.)*)"|([{}])|//[^\n]*|([^\s{}"]+)')
_PLACEHOLDER = re.compile(r"%(\w*)%|\{[sdf]:(\w+)\}")
_TAG = re.compile(r"<[^>]+>")
_HEADING = re.compile(r"<h1>(.*?)</h1>", re.IGNORECASE | re.DOTALL)
_BREAK = re.compile(r"<br\s*/?>|\\n|\n", re.IGNORECASE)
_STAT = re.compile(r"^([+-]?)\s*(%?)\s*([+-]?)\s*\$(\w+)$")
_NUMBERS = re.compile(r"^-?[\d.]+(\s+-?[\d.]+)*$")


# ---------- KeyValues ----------

def parse_kv(text: str) -> dict[str, Any]:
    """Valve KeyValues as nested dicts; the first of a repeated key wins, repeated blocks merge."""
    root: dict[str, Any] = {}
    stack, key = [root], None
    for match in _TOKEN.finditer(text):
        quoted, brace, bare = match.groups()
        if brace == "{":
            block = stack[-1].get(key) if key is not None else None
            if not isinstance(block, dict):
                block = {}
                if key is not None:
                    stack[-1][key] = block
            stack.append(block)
            key = None
        elif brace == "}":
            if len(stack) > 1:
                stack.pop()
            key = None
        elif quoted is not None or bare is not None:
            token = quoted if quoted is not None else bare
            if key is None:
                key = token
            else:
                stack[-1].setdefault(key, token)
                key = None
    return root


def kv_blocks(texts: list[str]) -> dict[str, dict[str, Any]]:
    """Lower-cased ability or item name -> its block, from files whose root holds the blocks (DOTAAbilities)."""
    blocks: dict[str, dict[str, Any]] = {}
    for text in texts:
        for root in parse_kv(text).values():
            if isinstance(root, dict):
                for name, block in root.items():
                    if isinstance(block, dict):
                        blocks.setdefault(name.lower(), block)
    return blocks


def _split(value: str) -> list[str]:
    return value.split() or [value]


def own_values(block: dict[str, Any]) -> dict[str, list[str]]:
    """The block's own values (AbilityValues, the older AbilitySpecial, cooldown and mana cost), in file order."""
    values: dict[str, list[str]] = {}
    for name, value in (block.get("AbilityValues") or {}).items():
        if isinstance(value, str):
            values[name.lower()] = _split(value)
        elif isinstance(value, dict) and isinstance(value.get("value"), str):
            values[name.lower()] = _split(value["value"])
    for entry in (block.get("AbilitySpecial") or {}).values():
        if isinstance(entry, dict):
            for name, value in entry.items():
                if isinstance(value, str) and name.lower() not in ("var_type", "linkedspecialbonus", "requiresscepter"):
                    values.setdefault(name.lower(), _split(value))
    # Top-level numbers (AbilityCooldown, AbilityCharges, AbilityHealthCost...) are placeholders too.
    for name, value in block.items():
        if name.startswith("Ability") and isinstance(value, str) and _NUMBERS.match(value.strip()):
            values.setdefault(name.lower(), _split(value))
    return values


def changed_values(block: dict[str, Any]) -> dict[str, dict[str, list[str]]]:
    """An enchantment's changes to another ability or souvenir: ability -> value -> amounts per level."""
    changes: dict[str, dict[str, list[str]]] = {}
    for name, value in (block.get("AbilityValues") or {}).items():
        if isinstance(value, dict) and "value" not in value:
            changes[name] = {var.lower(): _split(amount) for var, amount in value.items() if isinstance(amount, str)}
    return changes


def parse_modifiers(text: str) -> dict[str, dict[str, float]]:
    """Eldritch modifier -> property or game-mode attribute -> amount per rarity (KV3 vdata)."""
    modifiers: dict[str, dict[str, float]] = {}
    for match in re.finditer(r"^\t(\w+) =\s*\{(.*?)^\t\}", text, re.MULTILINE | re.DOTALL):
        amounts: dict[str, float] = {}
        for kind in ("ModifierFunctions", "GameModeAttributes"):
            found = (re.search(rf"m_map{kind}PerRarity =\s*\{{(.*?)\}}", match.group(2), re.DOTALL)
                     or re.search(rf"m_map{kind} =\s*\{{(.*?)\}}", match.group(2), re.DOTALL))
            for name, amount in re.findall(r"(\w+) = (-?[\d.]+)", found.group(1) if found else ""):
                amounts.setdefault(name.lower().removeprefix("edarkcarnivalgamemodeattribute_"), float(amount))
        if amounts:
            modifiers[match.group(1).lower()] = amounts
    return modifiers


# ---------- text ----------

def _number(value: str) -> str:
    try:
        number = float(value)
    except ValueError:
        return value
    return str(int(number)) if number == int(number) else f"{number:g}"


def show(values: list[str], sign: bool = False) -> str:
    """One number, or ⟦a/b/c⟧ when it differs by level."""
    shown = [_number(value) for value in values]
    if sign:
        shown = [value if value.startswith("-") else f"+{value}" for value in shown]
    return shown[0] if len(set(shown)) == 1 else OPEN + "/".join(shown) + CLOSE


def _plain(text: str) -> str:
    return re.sub(r"\s+", " ", _TAG.sub("", text)).strip()


def fill(text: str, values: dict[str, list[str]]) -> str:
    """Valve's placeholders (%name%, %% and {s:name}) with the values; an unknown one becomes ?."""
    text = re.sub(r"\{s:\w*_icon\}", "", text)

    def number(match: re.Match[str]) -> str:
        if match.group(0) == "%%":
            return "%"
        name = (match.group(1) or match.group(2)).lower()
        return show(values[name]) if name in values else "?"

    return _PLACEHOLDER.sub(number, text)


def paragraphs(text: str) -> list[list[str]]:
    """A tooltip's <h1> headings and paragraphs as blocks."""
    blocks: list[list[str]] = []
    for index, part in enumerate(_HEADING.split(text)):
        if index % 2:
            if heading := _plain(part):
                blocks.append(["h", heading])
            continue
        blocks.extend(["p", line] for line in map(_plain, _BREAK.split(part)) if line)
    return blocks


def stat_words(table: dict[str, str]) -> dict[str, str]:
    """The $name words of stat lines ("+$damage" -> 攻击力)."""
    prefix = "dota_ability_variable_"
    return {key.removeprefix(prefix): _plain(text) for key, text in table.items() if key.startswith(prefix)}


def label(table: dict[str, str], ability: str, var: str, shared: bool = False) -> tuple[str, bool] | None:
    """A value's tooltip label and whether it is a percentage. shared: also the event ability's base-game
    counterpart (<ability>_dc), a <value>_tooltip, and the value names Valve shares across abilities."""
    names = [f"{ability}_{var}"]
    if shared:
        base = ability.removesuffix("_dc")
        names += [f"{base}_{var}", f"{ability}_{var}_tooltip", f"{base}_{var}_tooltip"]
    for name in names:
        if (text := table.get(f"dota_tooltip_ability_{name}".lower())) is not None:
            text = _plain(text)
            return text.lstrip("%+").strip().rstrip("：:").strip(), text.startswith("%")
    return (VALUE_LABELS[var], False) if shared and var in VALUE_LABELS else None


def stat_line(table: dict[str, str], words: dict[str, str], ability: str, var: str, values: list[str],
              sign: bool = False) -> list[str] | None:
    text = _plain(table.get(f"dota_tooltip_ability_{ability}_{var}".lower(), ""))
    if stat := _STAT.match(text):
        plus, percent, plus_after, word = stat.groups()
        plus = plus or plus_after
        amount = show(values) + ("%" if percent else "")
        return ["v", words.get(word.lower(), word), f"{plus}{amount}" if plus and not amount.startswith("-") else amount]
    if found := label(table, ability, var):
        name, percent = found
        return ["v", name, show(values, sign) + ("%" if percent else "")] if name else None
    return None


# ---------- tips ----------

def item_tip(table: dict[str, str], words: dict[str, str], key: str, block: dict[str, Any] | None) -> list[list[str]]:
    """An item's or souvenir's stats and description."""
    values = own_values(block) if block else {}
    lines = [line for var, amounts in values.items() if (line := stat_line(table, words, key, var, amounts))]
    if text := table.get(f"dota_tooltip_ability_{key}_description".lower()):
        lines += paragraphs(fill(text, values))
    return lines


def affix_tip(table: dict[str, str], words: dict[str, str], key: str, block: dict[str, Any] | None,
              modifiers: dict[str, dict[str, float]]) -> list[list[str]]:
    """An enchantment: its own text, or what it adds to an ability or souvenir; an eldritch cost: what it takes."""
    if block is None:
        return []
    if modifier := (block.get("EldritchModifier") or "").lower():
        text = table.get(f"darkcarnival_eldritch_{modifier}_description")
        amounts = {name: [str(abs(amount) * level) for level in range(1, ELDRITCH_LEVELS + 1)]
                   for name, amount in modifiers.get(modifier, {}).items()}
        return paragraphs(fill(text, amounts)) if text else []
    lines: list[list[str]] = []
    values = own_values(block)
    # Splashy's enchantments trade one attribute for another (SplashyAttributeGain/Loss) and have no text.
    if gain := block.get("SplashyAttributeGain"):
        loss = block.get("SplashyAttributeLoss", "")
        return [["v", words.get(gain, gain), f"+{show(values.get('attribute_amount', ['?']))}"],
                ["v", words.get(loss, loss), f"-{show(values.get('attribute_penalty', ['?']))}"]]
    if text := table.get(f"dota_tooltip_ability_{key}_description".lower()):
        # Every enchantment says how it is put on an item; the page only needs what it does.
        text = re.sub(r"<h1>[^<]*</h1>", "", text).replace("把这个强化拖到有空镶孔的物品上，", "")
        lines += paragraphs(fill(text, values))
    else:
        lines += [line for var, amounts in values.items() if (line := stat_line(table, words, key, var, amounts))]
    for ability, changes in changed_values(block).items():
        lines.append(["h", ability_name(table, ability)])
        # A value without a label of its own is left out: it is usually a companion of a labelled one (a width's
        # end, a tooltip copy).
        lines += [["v", found[0], change(var, amounts, found[1])]
                  for var, amounts in changes.items() if (found := label(table, ability, var, shared=True)) and found[0]]
    return lines


def change(var: str, amounts: list[str], percent: bool) -> str:
    """What an enchantment adds to a value. Cooldown and mana cost enchantments carry the same numbers for every
    ability (8/12/16/20 and 4/6/8/10, checked 2026-12-10), whatever its own cooldown: a percentage taken off."""
    if var in REDUCED:
        return f"-{show(amounts)}%"
    return show(amounts, sign=True) + ("%" if percent else "")


def ability_name(table: dict[str, str], ability: str) -> str:
    text = table.get(f"dota_tooltip_ability_{ability}".lower())
    return _plain(text).strip("：:") if text else ability.replace("_", " ")


def affix_targets(blocks: dict[str, dict[str, Any]]) -> dict[str, tuple[str, list[str]]]:
    """Enchantment -> the ability or souvenir it changes and the values it changes."""
    targets = {}
    for name, block in blocks.items():
        if changes := changed_values(block):
            ability, values = next(iter(changes.items()))
            targets[name] = (ability, list(values))
    return targets


def build_tips(table: dict[str, str], blocks: dict[str, dict[str, Any]], modifiers: dict[str, dict[str, float]],
               keys: dict[str, set[str]]) -> dict[str, dict[str, list[list[str]]]]:
    """Tips for the items, souvenirs and enchantments in keys; a key without text is left out."""
    words = stat_words(table)
    tips: dict[str, dict[str, list[list[str]]]] = {}
    for kind in ("item", "souvenir", "affix"):
        tips[kind] = {}
        for key in sorted(keys.get(kind, ())):
            block = blocks.get(key.lower())
            tip = affix_tip(table, words, key, block, modifiers) if kind == "affix" else item_tip(table, words, key, block)
            if tip:
                tips[kind][key] = tip
    return tips
