import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from match_details import SUMMARY_VERSION, build_constants, refresh_match_details, summarise

HEROES = {"1": {"id": 1, "name": "npc_dota_hero_antimage", "localized_name": "Anti-Mage", "img": "/am.png"}}
ITEMS = {
    "blink": {"id": 1, "dname": "Blink Dagger", "cost": 2250, "qual": "component"},
    "black_king_bar": {"id": 116, "dname": "Black King Bar", "cost": 4050, "components": ["ogre_axe"]},
    "ogre_axe": {"id": 22, "dname": "Ogre Axe", "cost": 1000},
    "tango": {"id": 44, "dname": "Tango", "cost": 90, "qual": "consumable"},
    "ultimate_scepter": {"id": 108, "dname": "Aghanim's Scepter", "cost": 4200, "components": ["ogre_axe"]},
}
START = datetime(2026, 12, 1, 12, tzinfo=UTC)


def raw_match(match_id: int, *, parsed: bool) -> dict[str, Any]:
    return {
        "match_id": match_id,
        "start_time": 1_800_000_000,
        "duration": 2400,
        "radiant_win": True,
        "radiant_score": 30,
        "dire_score": 20,
        "od_data": {"has_parsed": parsed},
        "picks_bans": [{"order": 1, "is_pick": True, "team": 1, "hero_id": 1},
                       {"order": 0, "is_pick": False, "team": 0, "hero_id": 2}],
        "radiant_gold_adv": [0, 100] if parsed else None,
        "objectives": [{"time": 900, "type": "CHAT_MESSAGE_ROSHAN_KILL", "team": 2},
                       {"time": 10, "type": "CHAT_MESSAGE_FIRSTBLOOD"}],
        "players": [
            {
                "account_id": 100 + slot,
                "player_slot": slot if slot < 5 else 123 + slot,
                "hero_id": 1,
                "item_0": 116,
                "item_1": 22,
                "aghanims_scepter": 1,
                "purchase_log": (
                    [{"time": -60, "key": "tango"}, {"time": 600, "key": "blink"},
                     {"time": 700, "key": "ogre_axe"}, {"time": 1300, "key": "black_king_bar"}]
                    if parsed else None
                ),
            }
            for slot in range(10)
        ],
    }


class FakeClient:
    def __init__(self, responses: dict[str, Any]) -> None:
        self.responses = responses
        self.requested: list[str] = []

    def get_json(self, path: str) -> Any:
        self.requested.append(path)
        return self.responses[path]

    def request_parse(self, match_id: int) -> Any:
        self.requested.append(f"POST /request/{match_id}")
        return {}


def run(tmp_path: Path, client: FakeClient, now: datetime, raw: dict[int, Any] | None = None) -> dict[str, Any]:
    refresh_match_details(
        data_dir=tmp_path, counted=[{"match_id": 7}], raw_by_id=raw or {}, client=client,
        error_type=KeyError, refresh_constants=False, now=now,
    )
    return {
        "summary": json.loads((tmp_path / "matches.json").read_text())["matches"][0],
        "pending": json.loads((tmp_path / "pending.json").read_text())["matches"],
    }


def test_summary_keeps_major_first_purchases_and_consumed_scepter() -> None:
    constants = build_constants(HEROES, ITEMS)
    assert constants["items"]["blink"]["major"] is True
    assert constants["items"]["ogre_axe"]["major"] is False
    assert constants["items"]["tango"]["major"] is False

    summary = summarise(raw_match(7, parsed=True), constants)

    assert summary["parse"] == "parsed"
    assert summary["picks_bans"] == [[0, 0, 0, 2], [1, 1, 1, 1]]
    assert summary["players"][0]["items"] == ["black_king_bar", "ogre_axe"]
    assert summary["players"][0]["built"] == {"blink": 600, "black_king_bar": 1300, "ultimate_scepter": None}


def test_unparsed_match_is_rechecked_after_1_2_4_8_8_hours_then_given_up(tmp_path: Path) -> None:
    (tmp_path / "constants.json").write_text(json.dumps(build_constants(HEROES, ITEMS)))
    client = FakeClient({"/matches/7": raw_match(7, parsed=False)})

    state = run(tmp_path, client, START)
    assert json.loads((tmp_path / "names.json").read_text()) == {
        "heroes": {"1": {"name": "敌法师"}},
        "items": {key: {"name": item["dname"], **({"parts": item["components"]} if "components" in item else {})}
                  for key, item in ITEMS.items()},
    }
    assert client.requested == ["/matches/7", "POST /request/7"]
    assert state["summary"]["parse"] == "pending"
    gaps = [datetime.fromisoformat(state["pending"]["7"]["next_check_utc"]) - START]

    now = START
    for _ in range(4):
        now = datetime.fromisoformat(state["pending"]["7"]["next_check_utc"])
        state = run(tmp_path, client, now)
        gaps.append(datetime.fromisoformat(state["pending"]["7"]["next_check_utc"]) - now)
    assert [gap / timedelta(hours=1) for gap in gaps] == [1, 2, 4, 8, 8]
    assert client.requested.count("POST /request/7") == 1

    requests_before = len(client.requested)
    state = run(tmp_path, client, now + timedelta(minutes=10))
    assert len(client.requested) == requests_before  # not due yet: no OpenDota call

    state = run(tmp_path, client, START + timedelta(days=7, hours=1))
    assert state["summary"]["parse"] == "unavailable"
    assert state["pending"] == {}


def test_parsed_recheck_writes_detail_and_clears_queue(tmp_path: Path) -> None:
    (tmp_path / "constants.json").write_text(json.dumps(build_constants(HEROES, ITEMS)))
    client = FakeClient({"/matches/7": raw_match(7, parsed=False)})
    run(tmp_path, client, START)

    client.responses["/matches/7"] = raw_match(7, parsed=True)
    state = run(tmp_path, client, START + timedelta(hours=1))

    assert state["summary"]["parse"] == "parsed"
    assert state["pending"] == {}
    detail = json.loads((tmp_path / "matches" / "7.json").read_text())
    assert detail["gold_adv"] == [0, 100]
    assert [objective["type"] for objective in detail["objectives"]] == ["CHAT_MESSAGE_ROSHAN_KILL"]


def test_a_refetch_for_new_fields_keeps_percentiles_and_talent_texts(tmp_path: Path) -> None:
    constants = build_constants(HEROES, ITEMS)
    constants["talents"] = {"1": [{"id": 901, "tier": 1, "text": "+30 damage"}, {"id": 902, "tier": 1, "text": "+200 Health"}]}
    (tmp_path / "constants.json").write_text(json.dumps(constants))
    raw = raw_match(7, parsed=True)
    raw["players"][0].update(ability_upgrades_arr=[901], benchmarks={"gold_per_min": {"pct": 0.5}})
    client = FakeClient({"/matches/7": raw})
    old = run(tmp_path, client, START)["summary"]
    old["v"] = SUMMARY_VERSION - 1
    old["players"][0]["talents"][0]["text"] = "+25 damage"
    (tmp_path / "matches.json").write_text(json.dumps({"matches": [old]}))
    raw["players"][0]["benchmarks"] = {"gold_per_min": {"pct": 0.7}, "xp_per_min": {"pct": 0.6}}

    summary = run(tmp_path, client, START)["summary"]

    assert summary["v"] == SUMMARY_VERSION
    assert summary["players"][0]["bm"] == {"gpm": 50, "xpm": 60}
    assert summary["players"][0]["talents"][0]["text"] == "+25 damage"


def test_lane_results_compare_ten_minute_gold_by_lane() -> None:
    from match_details import lane_results

    def player(slot: int, role: int, gold: int) -> dict[str, Any]:
        return {"player_slot": slot, "lane_role": role, "gold_t": [0] * 10 + [gold]}

    results = lane_results([
        player(0, 1, 3000), player(1, 1, 1500),    # radiant safe lane (bottom)
        player(128, 3, 3000),                       # dire off lane (bottom)
        player(2, 2, 3000), player(129, 2, 2900),  # mid: within 10%
        player(3, 3, 1000), player(130, 1, 4000),  # radiant off lane vs dire safe lane (top)
        player(4, 4, 2000),                         # jungle: no lane result
    ])

    assert results[0] == {"lane": "W", "lane_diff": 1500}
    assert results[128]["lane"] == "L"
    assert results[2]["lane"] == "D" and results[129]["lane"] == "D"
    assert results[3]["lane"] == "L" and results[130]["lane"] == "W"
    assert 4 not in results


def test_ensure_images_saves_small_webp_once(tmp_path: Path) -> None:
    import io

    import httpx
    from PIL import Image

    from match_details import ensure_images

    data = tmp_path / "data"
    data.mkdir()
    (data / "constants.json").write_text(json.dumps(build_constants(HEROES, {**ITEMS, "blink": {**ITEMS["blink"], "img": "/blink.png"}})))
    constants = json.loads((data / "constants.json").read_text())
    constants["abilities"] = {"5": {"name": "Mana Break", "img": "/mana_break.png"}}
    (data / "constants.json").write_text(json.dumps(constants))
    (data / "matches.json").write_text(json.dumps({"matches": [{"players": [{"items": ["blink"], "built": {}, "skills": [5, 901]}]}]}))
    png = io.BytesIO()
    Image.new("RGBA", (256, 144), "red").save(png, "PNG")
    requested: list[str] = []

    def cdn(request: httpx.Request) -> httpx.Response:
        requested.append(request.url.path)
        return httpx.Response(200, content=png.getvalue())

    with httpx.Client(transport=httpx.MockTransport(cdn)) as http:
        assert ensure_images(image_dir=tmp_path / "img", data_dir=data, http=http) == 3
        assert ensure_images(image_dir=tmp_path / "img", data_dir=data, http=http) == 0

    assert sorted(requested) == ["/am.png", "/blink.png", "/mana_break.png"]
    assert Image.open(tmp_path / "img" / "abilities" / "5.webp").size == (48, 27)
    assert Image.open(tmp_path / "img" / "heroes" / "1.webp").size == (128, 72)


def test_summary_keeps_benchmark_percentiles_and_support_stats() -> None:
    raw = raw_match(7, parsed=True)
    raw["players"][0].update(
        benchmarks={"gold_per_min": {"raw": 500, "pct": 0.815}, "deaths_per_min": {"raw": 0.1, "pct": 0.2}},
        teamfight_participation=0.71234, obs_placed=6, sen_placed=4, camps_stacked=3, stuns=12.345,
    )

    player = summarise(raw, build_constants(HEROES, ITEMS))["players"][0]

    assert player["bm"] == {"gpm": 82, "death": 20}
    assert (player["tf"], player["obs"], player["sen"], player["stacks"], player["stuns"]) == (0.712, 6, 4, 3, 12.3)
    assert summarise(raw_match(8, parsed=False), build_constants(HEROES, ITEMS))["players"][0]["bm"] is None


def test_talent_picks_record_first_choice_and_side_per_tier() -> None:
    heroes = {"1": {"id": 1, "name": "npc_dota_hero_antimage", "localized_name": "Anti-Mage"}}
    hero_abilities = {"npc_dota_hero_antimage": {"abilities": ["blink", "generic_hidden"], "talents": [
        {"name": "special_bonus_a", "level": 1}, {"name": "special_bonus_b", "level": 1},
        {"name": "special_bonus_c", "level": 2}, {"name": "special_bonus_d", "level": 2},
    ]}}
    abilities = {"special_bonus_a": {"dname": "+10 Agility"}, "special_bonus_b": {"dname": "+200 Health"}, "blink": {"dname": "Blink", "img": "/blink.png"}}
    ability_ids = {"901": "special_bonus_a", "902": "special_bonus_b", "903": "special_bonus_c", "904": "special_bonus_d", "5": "blink"}
    constants = build_constants(heroes, ITEMS, hero_abilities, abilities, ability_ids)
    assert constants["talents"]["1"][0] == {"id": 901, "tier": 1, "text": "+10 Agility"}
    assert constants["abilities"] == {"5": {"name": "Blink", "img": "/blink.png"}}

    raw = raw_match(7, parsed=True)
    raw["players"][0]["ability_upgrades_arr"] = [5, 902, 5, 903, 901]

    assert summarise(raw, constants)["players"][0]["talents"] == [
        {"tier": 1, "id": 902, "both": True, "side": "L", "text": "+200 Health"},
        {"tier": 2, "id": 903, "both": False, "side": "R", "text": "special_bonus_c"},
    ]
    assert summarise(raw, constants)["players"][0]["skills"] == [5, 902, 5, 903, 901]


def test_summary_keeps_title_inputs() -> None:
    raw = raw_match(7, parsed=True)
    raw["radiant_gold_adv"] = [0, -1500, 4200, -300]
    raw["objectives"] = [{"type": "CHAT_MESSAGE_AEGIS", "player_slot": 1, "time": 1200},
                         {"type": "CHAT_MESSAGE_AEGIS_STOLEN", "player_slot": 0, "time": 2400}]
    raw["players"][0].update(
        multi_kills={"2": 3, "4": 1}, kill_streaks={"3": 2, "10": 1}, firstblood_claimed=1,
        damage_taken={"npc_dota_hero_axe": 900, "npc_dota_creep_goodguys_melee": 400, "npc_dota_hero_lion": 100},
    )

    summary = summarise(raw, build_constants(HEROES, ITEMS))
    player, other = summary["players"][0], summary["players"][1]

    assert summary["max_lead"] == {"radiant": 4200, "dire": 1500}
    assert (player["multi"], player["streak"], player["taken"], player["fb"], player["aegis_stolen"]) == (4, 10, 1000, 1, 1)
    assert (other["multi"], other["streak"], other["taken"], other["fb"], other["aegis_stolen"]) == (0, 0, None, 0, 0)


def test_site_names_keep_item_recipes() -> None:
    from match_details import site_names

    items = {**ITEMS, "hurricane_pike": {"id": 263, "dname": "Hurricane Pike", "cost": 4450, "components": ["ogre_axe", "missing"]}}
    names = site_names(build_constants(HEROES, items))["items"]
    assert names["black_king_bar"] == {"name": "Black King Bar", "parts": ["ogre_axe"]}
    assert names["hurricane_pike"]["parts"] == ["ogre_axe"]
    assert names["ogre_axe"] == {"name": "Ogre Axe"}


def test_summary_totals_the_death_log() -> None:
    raw = raw_match(7, parsed=True)
    raw["players"][0]["deaths_log"] = [
        {"time": 600, "key": "npc_dota_hero_axe", "gold_lost": 200, "time_dead": 30},
        {"time": 600, "key": "npc_dota_hero_axe", "gold_lost": 200, "time_dead": 30},  # same second: counted once
        {"time": 640, "key": "npc_dota_hero_lion", "gold_lost": 300, "time_dead": 80},  # 10 s after respawning
        {"time": 700, "key": "npc_dota_hero_axe", "gold_lost": 100, "time_dead": 50},  # bought back: gap -20 s
        {"time": 900, "key": "npc_dota_hero_axe", "gold_lost": 0, "time_dead": 60},  # 150 s later
    ]
    raw["players"][1]["deaths_log"] = []
    players = summarise(raw, build_constants(HEROES, ITEMS))["players"]

    assert (players[0]["dead"], players[0]["gold_lost"], players[0]["quick"]) == (220, 600, 2)
    assert (players[1]["dead"], players[1]["gold_lost"], players[1]["quick"]) == (0, 0, 0)
    unparsed = summarise(raw_match(8, parsed=False), build_constants(HEROES, ITEMS))["players"][0]
    assert (unparsed["dead"], unparsed["gold_lost"], unparsed["quick"]) == (None, None, None)


def test_summary_counts_support_purchases_and_errands() -> None:
    raw = raw_match(7, parsed=True)
    raw["players"][0].update(
        purchase_log=[{"time": 0, "key": "dust"}, {"time": 60, "key": "smoke_of_deceit"}, {"time": 90, "key": "smoke_of_deceit"},
                      {"time": 1500, "key": "gem"}],
        pings=31, courier_kills=1, observer_kills=2, sentry_kills=3, buyback_count=1, rune_pickups=4,
    )
    raw["players"][1].update(purchase_log=[], courier_kills=0, observer_kills=0, sentry_kills=0, buyback_count=0, rune_pickups=0)
    raw["players"][2]["purchase_log"] = None
    keys = ("smoke", "dust", "gem", "pings", "couriers", "dewards", "buybacks", "runes")

    players = summarise(raw, build_constants(HEROES, ITEMS))["players"]

    assert [players[0][key] for key in keys] == [2, 1, 1, 31, 1, 5, 1, 4]
    assert [players[1][key] for key in keys] == [0] * 8
    assert [players[2][key] for key in keys] == [None] * 8


def test_detail_keeps_opendota_death_and_buyback_logs() -> None:
    from match_details import detail

    raw = raw_match(7, parsed=True)
    raw["players"][0]["deaths_log"] = [{"time": 300, "key": "npc_dota_hero_axe", "gold_lost": 120, "time_dead": 18}]
    raw["players"][5]["buyback_log"] = [{"time": 1500, "slot": 5}]
    result = detail(raw, build_constants(HEROES, ITEMS))
    assert result["deaths"] == [[0, 300, "npc_dota_hero_axe", 120, 18]]
    assert result["buybacks"] == [[128, 1500]]


def test_detail_keeps_every_minute_of_each_series() -> None:
    from match_details import detail

    raw = raw_match(7, parsed=True)
    raw["players"][0].update({"gold_t": list(range(0, 4000, 100)), "xp_t": [0, 5], "lh_t": [0, 1], "dn_t": [0, 0]})
    result = detail(raw, build_constants(HEROES, ITEMS))
    assert result["series"]["0"]["gold"] == list(range(0, 4000, 100))
    assert result["series"]["0"]["xp"] == [0, 5]


def test_laning_counts_runes_and_stacks_before_ten_minutes_and_first_purchases() -> None:
    from match_details import laning

    raw = raw_match(7, parsed=True)
    raw["players"][0].update({
        "runes_log": [{"time": 0, "key": "5"}, {"time": 121, "key": "7"}, {"time": 361, "key": "6"}, {"time": 700, "key": "0"}],
        "camps_stacked_t": [0] * 8 + [1, 2, 2, 3],
        "purchase_log": [{"time": -80, "key": "tango"}, {"time": 260, "key": "boots"}, {"time": 600, "key": "blink"}],
    })
    result = laning(raw, build_constants(HEROES, ITEMS))["0"]
    assert result == {"runes": {"power": 1, "bounty": 1, "water": 1, "wisdom": 0}, "stacks": 2, "boots": 260,
                      "first_item": [600, "blink"]}


def test_summary_records_first_blood_tower_and_roshan() -> None:
    raw = raw_match(7, parsed=True)
    raw["first_blood_time"] = 95
    raw["players"][1]["firstblood_claimed"] = 1
    raw["objectives"] = [{"type": "CHAT_MESSAGE_ROSHAN_KILL", "team": 3, "time": 1300},
                         {"type": "building_kill", "key": "npc_dota_badguys_tower1_top", "time": 700},
                         {"type": "building_kill", "key": "npc_dota_goodguys_tower1_mid", "time": 610}]
    firsts = summarise(raw, build_constants(HEROES, ITEMS))["firsts"]
    side = "radiant" if raw["players"][1]["player_slot"] < 128 else "dire"
    assert firsts == {"blood": [side, 95], "tower": ["dire", 610], "roshan": ["dire", 1300]}
    raw["objectives"] = []
    assert summarise(raw, build_constants(HEROES, ITEMS))["firsts"]["roshan"] is None


def test_talent_and_ability_names_use_valve_chinese_strings() -> None:
    from match_details import chinese_text, read_localization

    english = read_localization('\t\t"DOTA_Tooltip_ability_special_bonus_unique_x""-{s:bonus_AbilityCooldown}s Vacuum Cooldown"\n'
                                '\t\t"DOTA_Tooltip_Ability_blink"   "Blink"\n')
    chinese = read_localization('\ufeff\t\t"DOTA_Tooltip_ability_special_bonus_unique_x""-{s:bonus_AbilityCooldown}秒 真空冷却"\n'
                                '\t\t"DOTA_Tooltip_ability_blink"   "闪烁"\n')
    localization = (english, chinese)
    assert chinese_text("special_bonus_unique_x", "-4s Vacuum Cooldown", localization) == "-4秒 真空冷却"
    assert chinese_text("blink", "Blink", localization) == "闪烁"
    # OpenDota's text no longer matches Valve's template, or the key is unknown: keep the English text.
    assert chinese_text("special_bonus_unique_x", "+4 Vacuum Radius", localization) == "+4 Vacuum Radius"
    assert chinese_text("missing", "Missing", localization) == "Missing"
    assert chinese_text("blink", "Blink", None) == "Blink"
    # Plain names need no template match.
    assert chinese_text("blink", "Blink (renamed)", localization) == "闪烁"
