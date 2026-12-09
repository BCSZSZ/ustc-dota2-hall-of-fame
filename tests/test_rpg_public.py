import json
import random
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

import rpg_public
from rpg_public import ANONYMOUS, build_pages, candidate, choose, collect, compact, prune

NOW = datetime(2026, 12, 10, 12, tzinfo=UTC)
T = int(NOW.timestamp()) - 3600


def steam_match(match_id: int, *, heroes=(1, 2, 3, 4), accounts=(11, 12, 13, ANONYMOUS), won=True, leaver=0,
                start=T, mode=19, humans=4) -> dict[str, Any]:
    return {"match_id": match_id, "match_seq_num": match_id + 1000, "start_time": start, "game_mode": mode,
            "lobby_type": 12, "human_players": humans,
            "players": [{"player_slot": slot, "hero_id": hero, "account_id": account, "leaver_status": leaver if slot == 0 else 0,
                         "custom_game": {"team": 2, "winner": won}}
                        for slot, (hero, account) in enumerate(zip(heroes, accounts))]}


def player(**numbers) -> dict[str, Any]:
    base = {"hero_damage": 100, "unit_damage": 0, "boss_damage": 50, "creep_kills": 10, "captain_kills": 0,
            "elite_kills": 0, "healing": 0, "deaths": 1, "damage_taken": 500, "ability_list": [], "item_list": [],
            "damage_list": []}
    return {**base, **numbers}


def summary(level=2, won=1, **players) -> dict[str, Any]:
    return {"ascension_level": level, "won_game": won, "rounds_played": 14, "game_time": 2400, "round_list": [],
            "accolade_list": [{"player_id": 1, "accolade": "least_deaths"}],
            "player_list": players or {str(index): player() for index in range(4)}}


def test_a_candidate_is_a_won_complete_four_player_run_without_leavers() -> None:
    entry = candidate(steam_match(5), NOW)
    assert entry == {"match_id": 5, "start_time": T, "heroes": [1, 2, 3, 4], "accounts": [11, 12, 13, None]}
    assert candidate(steam_match(5, won=False), NOW) is None
    assert candidate(steam_match(5, leaver=2), NOW) is None
    assert candidate(steam_match(5, mode=23), NOW) is None
    assert candidate(steam_match(5, humans=3), NOW) is None
    assert candidate(steam_match(5, start=T - 3 * 86400), NOW) is None


def test_runs_with_tracked_players_come_first_then_heroes_short_of_builds() -> None:
    plain = candidate(steam_match(1, accounts=(1, 2, 3, 4)), NOW)
    tracked = candidate(steam_match(2, accounts=(1, 2, 3, 4)), NOW) | {"accounts": [21, 2, 3, 4]}
    rare = candidate(steam_match(3, heroes=(90, 91, 92, 93), accounts=(1, 2, 3, 4)), NOW)
    picked = choose([plain, rare, tracked], tracked={"21": "x"}, hero_counts={1: 60, 2: 60, 3: 60, 4: 60}, budget=2)
    assert [entry["match_id"] for entry in picked] == [2, 3]


def test_a_compact_run_keeps_builds_and_scores_but_no_accounts() -> None:
    entry = {"match_id": 7, "start_time": T, "heroes": [0, 2, 3, 4], "accounts": [11, 12, 13, None]}
    run = summary(**{
        "0": player(hero_damage=700, damage_list=[{"unit": "npc_dota_hero_shredder", "is_hero": 1, "damage": 1}],
                    item_list=[{"name": "item_b", "slot": 1},
                               {"name": "item_a", "slot": 0, "affix_list": [{"name": "affix_x", "level": 3, "eldritch_affix": "cost"}]},
                               {"name": "item_dark_carnival_relic_y", "souvenir": 1, "slot": -1}]),
        **{str(index): player() for index in (1, 2, 3)}})
    record = compact(entry, run, {"npc_dota_hero_shredder": 98})
    assert record["m"] == 7 and record["lvl"] == 2
    first = record["players"][0]
    assert first["h"] == 98  # Steam had no hero; the damage unit names it
    assert first["items"] == [["item_a", [["affix_x", 3, "cost"]]], ["item_b", []]]
    assert first["souv"] == [["item_dark_carnival_relic_y", []]]
    assert first["score"] > record["players"][1]["score"]
    assert record["players"][1]["titles"] == ["least_deaths"]
    assert "11" not in json.dumps(record)


def test_the_window_keeps_the_newest_runs_and_writes_one_file_per_hero(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(rpg_public, "WINDOW", 2)
    runs = tmp_path / "public" / "runs"
    runs.mkdir(parents=True)
    for match_id, start, hero in ((1, 100, 5), (2, 200, 6), (3, 300, 6)):
        record = {"m": match_id, "t": start, "lvl": 2,
                  "players": [{"h": hero, "score": 150, "perf": 100, "titles": [], "items": [], "souv": []}]}
        (runs / f"{match_id}.json").write_text(json.dumps(record), encoding="utf-8")
    (tmp_path / "public" / "heroes").mkdir()
    (tmp_path / "public" / "heroes" / "5.json").write_text("{}", encoding="utf-8")
    assert build_pages(tmp_path, NOW) == {"runs": 2, "heroes": 1}
    assert sorted(path.name for path in runs.iterdir()) == ["2.json", "3.json"]
    assert sorted(path.name for path in (tmp_path / "public" / "heroes").iterdir()) == ["6.json"]
    hero = json.loads((tmp_path / "public" / "heroes" / "6.json").read_text(encoding="utf-8"))
    assert [row["m"] for row in hero["rows"]] == [3, 2]
    index = json.loads((tmp_path / "public" / "index.json").read_text(encoding="utf-8"))
    assert index["heroes"] == {"6": 2} and index["first"] == 200 and index["last"] == 300
    # Nothing but the time changed: the index is left alone.
    before = (tmp_path / "public" / "index.json").read_text(encoding="utf-8")
    build_pages(tmp_path, NOW + timedelta(hours=1))
    assert (tmp_path / "public" / "index.json").read_text(encoding="utf-8") == before


def test_prune_drops_stale_players_and_old_seen_runs() -> None:
    old, fresh = (NOW - timedelta(days=4)).isoformat(), (NOW - timedelta(hours=1)).isoformat()
    state = {"tracked": {"1": old, "2": fresh}, "checked": {"1": fresh, "2": fresh}, "seen": {"5": old, "6": fresh}}
    prune(state, NOW)
    assert state == {"tracked": {"2": fresh}, "checked": {"2": fresh}, "seen": {"6": fresh}}


class FakeOpenDota:
    def __init__(self, urls: dict[int, str]) -> None:
        self.urls = urls
        self.parsed: list[int] = []
        self.looked: list[int] = []
        self.free_exhausted = False

    def request_parse(self, match_id: int) -> None:
        self.parsed.append(match_id)

    def get_json(self, path: str) -> dict[str, Any]:
        match_id = int(path.rsplit("/", 1)[1])
        self.looked.append(match_id)
        return {"match_id": match_id, "replay_url": self.urls.get(match_id)}


def steam_transport(matches: list[dict[str, Any]], history: dict[int, list[dict[str, Any]]]) -> httpx.MockTransport:
    by_seq = {match["match_seq_num"]: match for match in matches}

    def handle(request: httpx.Request) -> httpx.Response:
        params = request.url.params
        if request.url.path.endswith("/GetMatchHistory/v1/"):
            if "account_id" in params:
                return httpx.Response(200, json={"result": {"matches": history.get(int(params["account_id"]), [])}})
            # The newest match: one past the first, so a sample one back (RANDOM_BACK = (1, 1)) lists them all.
            return httpx.Response(200, json={"result": {"matches": [{"match_seq_num": min(by_seq) + 1}]}})
        seq, count = int(params["start_at_match_seq_num"]), int(params["matches_requested"])
        found = sorted((match for key, match in by_seq.items() if key >= seq), key=lambda match: match["match_seq_num"])
        return httpx.Response(200, json={"result": {"matches": found[:count]}})

    return httpx.MockTransport(handle)


def test_collect_keeps_top_difficulty_wins_tracks_their_players_and_looks_again_for_late_urls(tmp_path: Path, monkeypatch) -> None:
    matches = [steam_match(101, heroes=(1, 2, 3, 4), accounts=(31, 32, 33, ANONYMOUS)),
               steam_match(102, heroes=(5, 6, 7, 8), accounts=(41, 42, 43, 44)),
               steam_match(103, heroes=(9, 10, 11, 12), accounts=(51, 52, 53, 54)),
               steam_match(104, won=False)]
    levels = {101: 2, 102: 1}
    downloaded: list[int] = []

    def fake_download(http, url, folder, match_id):
        downloaded.append(match_id)
        path = Path(folder) / f"{match_id}.dem.bz2"
        path.write_bytes(b"BZh")
        return path

    monkeypatch.setattr(rpg_public, "_download", fake_download)
    monkeypatch.setattr(rpg_public, "extract_run", lambda path: {"summary": summary(level=levels[int(path.name.split(".")[0])])})
    monkeypatch.setattr(rpg_public, "RANDOM_BACK", (1, 1))
    client = FakeOpenDota({101: "http://replay1.valve.net/570/101_1.dem.bz2", 102: "http://replay1.valve.net/570/102_1.dem.bz2"})
    state_path = tmp_path / "state.json"
    with httpx.Client(transport=steam_transport(matches, {})) as http:
        result = collect(data_dir=tmp_path, state_path=state_path, http=http, key="k", client=client, now=NOW, budget=3,
                         random_calls=1, track_calls=10, rng=random.Random(1), constants={}, error_type=RuntimeError,
                         sleep=lambda seconds: None)
    assert sorted(client.parsed) == [101, 102, 103]  # the lost run 104 is never asked for
    assert sorted(downloaded) == [101, 102]
    assert result["kept"] == 1 and result["other_level_or_lost"] == 1 and result["waiting"] == 1
    assert [path.name for path in (tmp_path / "public" / "runs").iterdir()] == ["101.json"]
    state = json.loads(state_path.read_text(encoding="utf-8"))
    assert sorted(state["tracked"]) == ["31", "32", "33"]  # the anonymous player cannot be followed
    assert list(state["pending"]) == ["103"]

    # Next hour: 103's URL has arrived (one look, no new parse request), and a tracked player's new run is preferred.
    matches.append(steam_match(105, heroes=(13, 14, 15, 16), accounts=(31, 61, 62, 63)))
    levels.update({103: 2, 105: 2})
    client.urls.update({103: "http://replay1.valve.net/570/103_1.dem.bz2", 105: "http://replay1.valve.net/570/105_1.dem.bz2"})
    client.parsed.clear()
    history = {31: [{"match_id": 105, "match_seq_num": 1105, "start_time": T, "lobby_type": 12}]}
    with httpx.Client(transport=steam_transport(matches, history)) as http:
        result = collect(data_dir=tmp_path, state_path=state_path, http=http, key="k", client=client, now=NOW, budget=1,
                         random_calls=0, track_calls=10, rng=random.Random(1), constants={}, error_type=RuntimeError,
                         sleep=lambda seconds: None)
    assert client.parsed == [105]
    assert result["late"] == 1 and result["kept"] == 2
    assert sorted(path.name for path in (tmp_path / "public" / "runs").iterdir()) == ["101.json", "103.json", "105.json"]
    index = json.loads((tmp_path / "public" / "index.json").read_text(encoding="utf-8"))
    assert index["runs"] == 3 and index["level"] == 2
