from public_maps import (
    MIN_GAMES, STRATZ_GAP_CAP, aggregate, from_replay, from_stratz, from_stratz_game, item_benchmarks, sampled_games,
    wards_from_opendota, wards_from_stratz,
)

KEYS = {"27": "npc_dota_hero_shadow_shaman", "38": "npc_dota_hero_beastmaster", "1": "npc_dota_hero_antimage",
        "2": "npc_dota_hero_axe"}


def interval(slot: int, time: int, x: float, y: float, hero: int, alive: bool = True, **values) -> dict:
    return {"type": "interval", "slot": slot, "time": time, "x": x, "y": y, "hero_id": hero, "life_state": 0 if alive else 1, **values}


def test_replay_extraction_covers_phases_wards_lanes_items_and_fights() -> None:
    entries = [
        interval(0, -10, 100, 100, 27),  # before the horn: not counted
        interval(0, 0, 100.5, 100.5, 27), interval(0, 400, 101.9, 101.0, 27), interval(0, 1300, 102, 100, 27),
        interval(0, 1400, 150, 150, 27, alive=False),
        # Bottom lane at 2:00-8:00 for both sides; at 10:00 the radiant core has 40 last hits, the dire core 30.
        *[interval(1, t, 172, 93, 1, lh=40 if t == 600 else 0, networth=4000 if t == 600 else 600, xp=3000, denies=5)
          for t in range(120, 601, 60)],
        *[interval(5, t, 173, 94, 38, lh=30 if t == 600 else 0, networth=3000 if t == 600 else 600, xp=2500, denies=2)
          for t in range(120, 601, 60)],
        {"type": "obs", "slot": 5, "x": 120.04, "y": 130.96, "time": 300, "ehandle": 7},
        {"type": "obs_left", "slot": 5, "time": 400, "ehandle": 7, "attackername": "npc_dota_hero_antimage"},
        {"type": "sen", "slot": 5, "x": 121.0, "y": 131.0, "time": 310, "ehandle": 8},
        {"type": "DOTA_COMBATLOG_PURCHASE", "time": 500, "targetname": "npc_dota_hero_antimage", "valuename": "item_bfury"},
        {"type": "DOTA_COMBATLOG_PURCHASE", "time": 900, "targetname": "npc_dota_hero_antimage", "valuename": "item_bfury"},
        {"type": "DOTA_COMBATLOG_PURCHASE", "time": 50, "targetname": "npc_dota_hero_antimage", "valuename": "item_tango"},
        {"type": "DOTA_COMBATLOG_ITEM", "attackername": "npc_dota_hero_beastmaster", "inflictor": "item_smoke_of_deceit"},
        {"type": "DOTA_COMBATLOG_DAMAGE", "slot": 0},
    ]
    result = from_replay(entries, KEYS, {"bfury"})
    shaman = result["27"]
    assert shaman["radiant"] is True and shaman["phases"] == [[18, 18, 1], [18, 18, 1], [19, 18, 1]]
    antimage, beastmaster = result["1"], result["38"]
    # Ward kills are paid to whoever provided the true sight, which the replay cannot tell: STRATZ fills them in.
    assert antimage["items"] == [["bfury", 500]] and antimage["dewards"] is None
    assert antimage["lane"] == {"lane": "bot", "lh": 40, "dn": 5, "gold": 4000, "xp": 3000, "core": True,
                                "opp_lh": 30, "opp_dn": 2, "opp_gold": 3000, "opp_xp": 2500, "result": "W", "lane_diff": 1000}
    assert beastmaster["radiant"] is False and beastmaster["lane"]["result"] == "L"
    # The observer left after 100 s (destroyed by Anti-Mage); the sentry was still up when the game ended.
    assert beastmaster["wards"] == [0, 120.0, 131.0, 1, 121.0, 131.0]
    assert beastmaster["ward_life"] == [[0, 300, 100, 1], [1, 310, None, 0]]
    assert beastmaster["fight"]["smokes"] == 1 and antimage["fight"]["smokes"] == 0


def test_smokes_need_a_hero_name() -> None:
    entries = [interval(0, 0, 100, 100, 27), interval(0, 600, 100, 100, 27)]
    shaman = from_replay(entries, {}, set())["27"]
    assert shaman["fight"]["smokes"] is None


def test_stratz_positions_are_split_into_phases_and_hold_until_the_next_event() -> None:
    events = [{"time": -30, "x": 70, "y": 70}, {"time": 0, "x": 100, "y": 100}, {"time": 2, "x": 110, "y": 100},
              {"time": 358, "x": 100, "y": 100}]
    # 0-2 s at (18, 18); 2-358 s at (23, 18), capped; from 358 s to the end (365 s) at (18, 18), still the laning phase.
    assert from_stratz(events, duration=365) == [[18, 18, 2 + STRATZ_GAP_CAP, 23, 18, STRATZ_GAP_CAP], [], []]


def test_stratz_game_uses_its_lanes_roles_and_per_minute_numbers() -> None:
    def player(hero, radiant, lane, role, lh, worth):
        return {"heroId": hero, "isRadiant": radiant, "lane": lane, "role": role,
                "stats": {"lastHitsPerMinute": [lh] * 12, "deniesPerMinute": [1] * 12, "networthPerMinute": [worth] * 12}}
    everyone = [player(1, True, "SAFE_LANE", "CORE", 4, 4000), player(5, True, "SAFE_LANE", "HARD_SUPPORT", 1, 2000),
                player(2, False, "OFF_LANE", "CORE", 3, 3000), player(38, False, "OFF_LANE", "LIGHT_SUPPORT", 0, 1500)]
    me = {**everyone[1], "kills": 1, "deaths": 4, "assists": 9,
          "stats": {**everyone[1]["stats"], "wards": [{"type": 0, "positionX": 120, "positionY": 140}],
                    "wardDestruction": [{"isWard": True}, {"isWard": False}, {"isWard": False}],
                    "deathEvents": [{"time": 300, "positionX": 150, "positionY": 90}],
                    "itemPurchases": [{"time": 700, "itemId": 3}, {"time": 30, "itemId": 9}], "campStack": [0, 2, 3],
                    "runes": [{"action": "PICKUP"}, {"action": "BOTTLE"}]}}
    game = from_stratz_game(me, everyone, 1800, None, {3: "glimmer_cape", 9: "tango"}, {"glimmer_cape"})
    assert game["phases"] is None and game["ward_life"] is None and game["dewards"] == [1, 2]
    assert game["deaths"] == [[300, 150, 90, None]] and game["items"] == [["glimmer_cape", 700]]
    assert game["lane"] == {"lane": "bot", "lh": 10, "dn": 10, "gold": 2000, "xp": None, "core": False, "opp_lh": 0,
                            "opp_dn": 10, "opp_gold": 1500, "opp_xp": None, "result": "W", "lane_diff": 1500}
    assert game["fight"]["camps_stacked"] == 3 and game["fight"]["rune_pickups"] == 1 and game["fight"]["smokes"] is None


def test_ward_sources() -> None:
    assert wards_from_stratz([{"type": 1, "positionX": 156, "positionY": 88}, {"type": 0, "positionX": 70, "positionY": 172}]) == \
        [1, 156, 88, 0, 70, 172]
    assert wards_from_opendota({"obs_log": [{"x": 169.3, "y": 100.6}], "sen_log": [{"x": 156.3, "y": 89.1}]}) == \
        [0, 169.3, 100.6, 1, 156.3, 89.1]
    assert wards_from_opendota({"obs_log": [], "sen_log": []}) == []
    assert wards_from_opendota({"hero_id": 1}) is None


def test_sampled_games_join_players_by_match() -> None:
    stats = {"players": {"7": {"matches": [[1, 2, 11], [2, 4, None]]}, "8": {"matches": [[1, 5, 12]]}}}
    assert sampled_games(stats) == {1: [("7", 11), ("8", 12)]}


def game(radiant: bool, phases=([10, 10, 30], [], []), wards=(0, 100.0, 100.0), source="replay") -> dict:
    return {"radiant": radiant, "phases": [list(cells) for cells in phases] if phases is not None else None,
            "wards": list(wards) if wards is not None else None, "wards_source": source, "ward_life": [[0, 60, 300, 1]],
            "dewards": [1, 2], "deaths": [[300, 150.0, 90.0, 1], [900, 150.0, 90.0, 0]],
            "lane": {"lane": "bot", "lh": 40, "dn": 4, "gold": 4000, "xp": 3000, "opp_lh": 30, "opp_gold": 3500,
                     "result": "W"}, "fight": {"kills": 5, "teamfight_participation": 0.5, "smokes": None},
            "items": [["bfury", 600]]}


def test_aggregate_splits_sides_phases_and_numbers() -> None:
    sampled = [[match_id, 1, 5] for match_id in range(MIN_GAMES)] + [[100, 4, 9], [101, 1, 5]]
    record = {"since": "2026-09-01", "matches": sampled}
    results = {match_id: {"positions": "replay", "players": {"5": game(match_id < 4)}} for match_id in range(MIN_GAMES - 1)}
    # An old game: STRATZ wards and deaths, no positions anywhere.
    results[MIN_GAMES - 1] = {"positions": "stratz", "players": {"5": game(False, phases=None, source="stratz")}}
    results[100] = {"positions": "replay", "players": {"9": game(True)}}
    out = aggregate(record, results, "2026-11-29T00:00:00Z")
    assert out["sources"] == {"positions": {"replay": 10, "stratz": 0, "none": 2},
                              "wards": {"opendota": 0, "replay": 10, "stratz": 1, "none": 1}}
    assert list(out["positions"]) == ["1"] and list(aggregate(record, {}, "")["positions"]) == ["1"]
    position = out["positions"]["1"]
    assert position["games"] == MIN_GAMES + 1
    radiant = position["radiant"]
    assert radiant["heat_games"] == 4 and radiant["phases"] == [[10, 10, 120], [], []]
    assert radiant["ward_games"] == 4 and radiant["wards"] == [[18, 18, 4], []] and radiant["death_games"] == 4
    assert radiant["deaths"] == [43, 13, 8]
    assert position["dire"]["heat_games"] == MIN_GAMES - 5 and position["dire"]["ward_games"] == MIN_GAMES - 4
    assert position["lane"]["d_lh"] == [10.0, MIN_GAMES] and position["lane"]["W"] == [1.0, MIN_GAMES]
    assert position["vision"]["obs"] == [1.0, MIN_GAMES] and position["vision"]["obs_life"] == [300.0, MIN_GAMES]
    assert position["deaths"]["deaths"] == [2.0, MIN_GAMES] and position["deaths"]["early"] == [1.0, MIN_GAMES]
    assert position["deaths"]["alone"] == [0.5, MIN_GAMES] and "smokes" not in position["fight"]
    assert out["heroes"]["5"] == {"games": MIN_GAMES, "items": {"bfury": [MIN_GAMES, 600 * MIN_GAMES]}}


def test_item_benchmarks_pool_players() -> None:
    maps = [{"heroes": {"5": {"games": 2, "items": {"bfury": [2, 1200]}}}},
            {"heroes": {"5": {"games": 1, "items": {"bfury": [1, 900], "bkb": [1, 1500]}}}}]
    assert item_benchmarks(maps) == {"5": {"bfury": [3, 2100], "bkb": [1, 1500]}}
