from datetime import UTC, datetime

from rpg_stats import affix_name, bonus_gold, build_names, build_stats, hero_ids, read_localization, scores, used_keys

NOW = datetime(2026, 12, 8, 6, tzinfo=UTC)
LOCALIZATION = """
    "DOTA_DarkCarnivalGameMode_AscensionName_2"  "宫廷小丑"
    "DOTA_DarkCarnivalGameMode_AscensionName_Infinite"  "疯魔：{d:ascension_level}"
    "DarkCarnival_PostGame_Accolade_least_deaths"  "最少死亡"
    "DarkCarnival_ItemRarity_Eldritch"  "邪异"
    "DarkCarnival_Eldritch_eldritch_strength_Description"  "失去{d:MODIFIER_PROPERTY_STATS_STRENGTH_BONUS}点力量。"
    "DOTA_Tooltip_ability_axe_culling_blade_dc"  "淘汰之刃"
    "DOTA_Tooltip_ability_axe_culling_blade_dc_Description"  "..."
    "DOTA_Tooltip_ability_axe_culling_blade_dc_damage"  "伤害："
    "DOTA_Tooltip_ability_axe_culling_blade_dc_speed_bonus_speed"  "速度提升"
    "DOTA_Tooltip_ability_item_dark_carnival_relic_admirals_cutlass"  "统帅的弯刀"
    "DOTA_Tooltip_ability_item_dark_carnival_relic_admirals_cutlass_Description"  "..."
    "DOTA_Tooltip_ability_item_dark_carnival_relic_admirals_cutlass_cleave_damage"  "%分裂伤害："
    "DOTA_Tooltip_Ability_npc_dota_boss_cogliacci:n"  "木偶王"
"""


def player(account_ids=None, **numbers):
    base = {"hero_damage": 100, "unit_damage": 0, "boss_damage": 50, "creep_kills": 10, "captain_kills": 0,
            "elite_kills": 0, "healing": 0, "deaths": 1, "damage_taken": 500, "item_list": [], "ability_list": [],
            "boss_damage_list": [{"unit": "npc_dota_boss_cogliacci", "damage": 50}]}
    return {**base, **numbers}


def summary(level=2, won=True, rounds=14, **players):
    return {"ascension_level": level, "won_game": won, "rounds_played": rounds, "game_time": 1500,
            "round_list": [{"encounter_name": "boss_cogliacci", "stars_earned": 3}],
            "accolade_list": [{"player_id": 0, "accolade": "least_deaths"}],
            "player_list": players or {str(index): player() for index in range(4)}}


def test_an_even_split_scores_100_and_difficulty_and_a_loss_change_the_score() -> None:
    assert scores(summary(level=0)) == {str(index): (100.0, 100.0) for index in range(4)}
    assert scores(summary(level=2))["0"] == (100.0, 150.0)
    assert scores(summary(level=0, won=False, rounds=8))["0"] == (100.0, 75.0)
    carry = scores(summary(level=0, **{"0": player(hero_damage=700, boss_damage=350), **{str(i): player() for i in (1, 2, 3)}}))
    assert carry["0"][0] > 100 > carry["1"][0]


def test_enchantments_are_named_from_their_ability_or_souvenir_and_the_value_they_raise() -> None:
    table = read_localization([LOCALIZATION])
    assert affix_name(table, "item_dark_carnival_affix_axe_culling_blade_dc_damage") == "淘汰之刃 · 伤害"
    assert affix_name(table, "item_dark_carnival_affix_axe_culling_blade_dc_speed_bonus_speed") == "淘汰之刃 · 速度提升"
    assert affix_name(table, "item_dark_carnival_affix_axe_culling_blade_level") == "淘汰之刃 · 等级"
    assert affix_name(table, "item_dark_carnival_affix_relic_admirals_cutlass_damage_cleave") == "统帅的弯刀 · 分裂伤害"
    assert affix_name(table, "item_dark_carnival_affix_eldritch_strength") == "邪异 · 失去力量"


def test_names_cover_every_key_and_fall_back_to_a_readable_id() -> None:
    run = {"summary": {**summary(level=6), "player_list": {"0": player(item_list=[
        {"name": "item_dc_mystery", "affix_list": [{"name": "item_dark_carnival_affix_axe_culling_blade_dc_damage"}]}])}}}
    names = build_names(read_localization([LOCALIZATION]), used_keys([run]))
    assert names["level"] == {"6": "疯魔：2"}
    assert names["boss"] == {"npc_dota_boss_cogliacci": "木偶王"}
    assert names["accolade"] == {"least_deaths": "最少死亡"}
    assert names["item"] == {"item_dc_mystery": "mystery"}
    assert names["affix"] == {"item_dark_carnival_affix_axe_culling_blade_dc_damage": "淘汰之刃 · 伤害"}


def test_only_league_players_get_rows_but_strangers_count_in_the_team_shares() -> None:
    players = {"0": {"account_id": 1, "hero_id": 2}, "1": {"account_id": 99, "hero_id": 3},
               "2": {"account_id": None, "hero_id": 4}, "3": {"account_id": 98, "hero_id": 5}}
    runs = [{"match_id": 7, "start_time": 100, "players": players,
             "summary": summary(**{"0": player(item_list=[
                 {"name": "item_moon_shard", "slot": 1},
                 {"name": "item_dc_ballista", "slot": 0, "affix_list": [{"name": "affix_a", "level": 5, "eldritch_affix": "cost"}]},
                 {"name": "item_dark_carnival_relic_x", "souvenir": 1, "slot": -1}]), "1": player(hero_damage=900, boss_damage=900), "2": player(), "3": player()})},
            {"match_id": 8, "start_time": 200, "players": {"0": {"account_id": 99, "hero_id": 3}}, "summary": summary()}]
    stats = build_stats(runs=runs, roster={1, 2}, names={"1": "甲"}, now=NOW)
    assert [run["m"] for run in stats["runs"]] == [7]
    assert [slot[:2] for slot in stats["runs"][0]["team"]] == [[1, 2], [None, 3], [None, 4], [None, 5]]
    assert [(row["a"], row["h"], row["titles"], row["final"]) for row in stats["rows"]] == [(1, 2, ["least_deaths"], 50)]
    assert stats["rows"][0]["perf"] < 100
    assert stats["players"] == {"1": "甲", "2": "2"}
    assert stats["rows"][0]["items"] == [["item_dc_ballista", [["affix_a", 5, "cost"]]], ["item_moon_shard", []]]
    assert stats["rows"][0]["souv"] == [["item_dark_carnival_relic_x", []]]


def test_a_missing_hero_comes_from_the_hero_unit_that_dealt_the_damage() -> None:
    hits = lambda *units: [{"unit": unit, "ability": "attack", "is_hero": 1, "damage": 1} for unit in units]  # noqa: E731
    players = {"0": {"account_id": 1, "hero_id": 0}, "1": {"account_id": 2, "hero_id": 0},
               "2": {"account_id": 3, "hero_id": 9}, "3": {"account_id": 4, "hero_id": 0}}
    run = {"match_id": 7, "start_time": 100, "players": players, "summary": summary(**{
        "0": player(damage_list=hits("npc_dota_hero_shredder")),
        "1": player(damage_list=hits("npc_dota_hero_shredder", "npc_dota_hero_mirana")),  # ambiguous: kept as is
        "2": player(damage_list=hits("npc_dota_hero_shredder")),  # OpenDota's hero wins
        "3": player()})}
    units = hero_ids({"heroes": {"98": {"key": "npc_dota_hero_shredder"}, "9": {"key": "npc_dota_hero_mirana"}}})
    stats = build_stats(runs=[run], roster={1, 2, 3, 4}, names={}, now=NOW, heroes_by_unit=units)
    assert [slot[1] for slot in stats["runs"][0]["team"]] == [98, 0, 9, 0]
    assert [row["h"] for row in stats["rows"]] == [98, 0, 9, 0]


def test_the_bonus_round_winner_is_the_one_with_more_gold_and_team_rounds_have_none() -> None:
    rooms = [{"encounter_name": "combat_1_bubble_frogs", "player_gold": {"0": 100, "1": 100}},
             {"encounter_name": "bonus_unicycle_race", "player_gold": {"0": 2890, "1": 2690, "2": 2690, "3": 2690}},
             {"encounter_name": "bonus_mystery_box", "player_gold": {"0": 3500, "1": 3500, "2": 3300, "3": 3300}},
             {"encounter_name": "bonus_rolling_globe", "player_gold": {"0": 2670, "1": 2670, "2": 2670, "3": 2670}}]
    assert bonus_gold(rooms, "0") == [["bonus_unicycle_race", 2890, 1, None, None, None],
                                      ["bonus_mystery_box", 3500, 1, None, None, None],
                                      ["bonus_rolling_globe", 2670, 0, None, None, None]]
    assert bonus_gold(rooms, "2") == [["bonus_unicycle_race", 2690, 0, None, None, None],
                                      ["bonus_mystery_box", 3300, 0, None, None, None],
                                      ["bonus_rolling_globe", 2670, 0, None, None, None]]


def test_bonus_rounds_carry_what_each_player_picked_up_by_round_number() -> None:
    rooms = [{"encounter_name": "combat_1_bubble_frogs", "player_gold": {"0": 100}},
             {"encounter_name": "bonus_player_battle", "player_gold": {"0": 3900, "1": 3500}},
             {"encounter_name": "bonus_hero_cannonball", "player_gold": {"0": 2000, "1": 2000}}]
    played = [{"round": 2, "encounter_name": "bonus_player_battle", "gold": 3500,
               "players": {"0": {"gold": 1278, "tomes": 0, "lives": 0}, "1": {"gold": 987, "tomes": 1, "lives": 0}}},
              {"round": 3, "encounter_name": "bonus_hero_cannonball", "gold": 2000,
               "players": {"0": {"gold": None, "tomes": 3, "lives": 1}, "1": {"gold": None, "tomes": 6, "lives": 0}}}]
    assert bonus_gold(rooms, "0", played) == [["bonus_player_battle", 3900, 1, 1278, 0, 0],
                                              ["bonus_hero_cannonball", 2000, 0, None, 3, 1]]


def test_public_builds_get_names_and_icons_too(tmp_path) -> None:
    import json

    from rpg_stats import public_keys

    runs = tmp_path / "public" / "runs"
    runs.mkdir(parents=True)
    (runs / "1.json").write_text(json.dumps({"m": 1, "players": [{
        "titles": ["most_healing"], "items": [["item_a", [["affix_x", 2, "cost_y"]]]],
        "souv": [["item_dark_carnival_relic_z", []]]}]}), encoding="utf-8")
    keys = public_keys(tmp_path, used_keys([]))
    assert keys["item"] == {"item_a"} and keys["souvenir"] == {"item_dark_carnival_relic_z"}
    assert keys["affix"] == {"affix_x", "cost_y"} and keys["accolade"] == {"most_healing"}


def test_a_run_without_a_summary_is_kept_apart_with_its_level_result_and_team() -> None:
    players = {"0": {"account_id": 1, "hero_id": 50}, "1": {"account_id": 99, "hero_id": 3}}
    runs = [{"match_id": 9, "start_time": 300, "players": players, "summary": None, "level": 4, "won": True},
            {"match_id": 7, "start_time": 100, "players": players, "summary": summary()}]
    stats = build_stats(runs=runs, roster={1}, names={}, now=NOW)
    assert [run["m"] for run in stats["runs"]] == [7]
    assert {row["m"] for row in stats["rows"]} == {7}
    assert stats["bare"] == [{"m": 9, "t": 300, "lvl": 4, "won": True, "team": [[1, 50], [None, 3]]}]
