from public_maps import (
    MIN_GAMES, STRATZ_GAP_CAP, aggregate, from_replay, from_stratz, sampled_games, wards_from_opendota, wards_from_stratz,
)


def interval(slot: int, time: int, x: float, y: float, hero: int, alive: bool = True) -> dict:
    return {"type": "interval", "slot": slot, "time": time, "x": x, "y": y, "hero_id": hero, "life_state": 0 if alive else 1}


def test_replay_positions_count_alive_seconds_per_cell_by_hero() -> None:
    entries = [
        interval(0, -10, 100, 100, 27),  # before the horn: not counted
        interval(0, 0, 100.5, 100.5, 27), interval(0, 1, 101.9, 101.0, 27), interval(0, 2, 102, 100, 27),
        interval(0, 3, 150, 150, 27, alive=False),
        interval(7, 5, 180, 180, 38),
        {"type": "obs", "slot": 7, "x": 120.04, "y": 130.96, "time": 300},
        {"type": "sen", "slot": 7, "x": 121.0, "y": 131.0, "time": 310},
        {"type": "DOTA_COMBATLOG_DAMAGE", "slot": 0},
    ]
    result = from_replay(entries)
    assert result["27"] == {"radiant": True, "heat": [18, 18, 2, 19, 18, 1], "wards": []}
    assert result["38"] == {"radiant": False, "heat": [58, 58, 1], "wards": [0, 120.0, 131.0, 1, 121.0, 131.0]}


def test_stratz_positions_hold_until_the_next_event_with_a_cap() -> None:
    events = [{"time": -30, "x": 70, "y": 70}, {"time": 0, "x": 100, "y": 100}, {"time": 2, "x": 110, "y": 100},
              {"time": 40, "x": 100, "y": 100}]
    # 0-2 s at (18, 18), 2-40 s at (23, 18) capped, 40-43 s (match end) back at (18, 18).
    assert from_stratz(events, duration=43) == [18, 18, 2 + 3, 23, 18, STRATZ_GAP_CAP]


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


def test_aggregate_splits_sides_counts_sources_and_drops_rare_positions() -> None:
    sampled = [[match_id, 1, 5] for match_id in range(MIN_GAMES)] + [[100, 4, 9], [101, 1, 5]]
    record = {"since": "2026-09-01", "matches": sampled}
    radiant = {"radiant": True, "heat": [10, 10, 30], "wards": [0, 100.0, 100.0], "wards_source": "replay"}
    dire = {"radiant": False, "heat": [50, 50, 20], "wards": [1, 150.0, 150.0], "wards_source": "opendota"}
    # An old game: STRATZ wards, no positions anywhere.
    old = {"radiant": False, "heat": None, "wards": [1, 150.0, 150.0], "wards_source": "stratz"}
    results = {match_id: {"positions": "replay" if match_id < 6 else "stratz",
                          "players": {"5": radiant if match_id < 4 else dire}} for match_id in range(MIN_GAMES - 1)}
    results[MIN_GAMES - 1] = {"positions": "stratz", "players": {"5": old}}
    results[100] = {"positions": "replay", "players": {"9": radiant}}
    out = aggregate(record, results, "2026-11-29T00:00:00Z")
    assert out["games"] == MIN_GAMES + 2
    assert out["sources"] == {"positions": {"replay": 7, "stratz": 3, "none": 2},
                              "wards": {"opendota": 5, "replay": 5, "stratz": 1, "none": 1}}
    assert out["positions_played"] == {"1": MIN_GAMES + 1, "2": 0, "3": 0, "4": 1, "5": 0}
    assert list(out["positions"]) == ["1"]
    assert list(aggregate(record, {}, "")["positions"]) == ["1"]
    position = out["positions"]["1"]
    assert position["games"] == MIN_GAMES + 1
    assert position["radiant"] == {"heat_games": 4, "heat": [10, 10, 120], "ward_games": 4, "wards": [[18, 18, 4], []],
                                   "ward_counts": [4, 0]}
    dire_side = position["dire"]
    assert dire_side["heat_games"] == MIN_GAMES - 5 and dire_side["heat"] == [50, 50, 100]
    assert dire_side["ward_games"] == MIN_GAMES - 4 and dire_side["wards"] == [[], [43, 43, 6]] and dire_side["ward_counts"] == [0, 6]
