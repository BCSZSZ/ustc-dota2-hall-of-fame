import json
import random
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

import rpg_public
from rpg_public import ANONYMOUS, BACKFILL, Metered, Mode, backfill, build_pages, candidate, choose, collect, compact, prune

NOW = datetime(2026, 12, 10, 12, tzinfo=UTC)
T = int(NOW.timestamp()) - 3600
# Random samples one sequence number back from the newest match, and no waiting between parse requests.
NEAR = Mode(random_back=(1, 1), parse_gap=0)
TOP = rpg_public.TOP_LEVEL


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


def summary(level=TOP, won=1, **players) -> dict[str, Any]:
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
    picked = choose([plain, rare, tracked], tracked={"21": TOP}, hero_counts={1: 60, 2: 60, 3: 60, 4: 60}, budget=2)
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
    assert record["m"] == 7 and record["lvl"] == TOP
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
    # Run 4 is the newest but of another difficulty (kept before TOP_LEVEL changed): it leaves too.
    for match_id, start, hero, level in ((1, 100, 5, TOP), (2, 200, 6, TOP), (3, 300, 6, TOP), (4, 400, 7, TOP - 2)):
        record = {"m": match_id, "t": start, "lvl": level,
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
    # 3 cleared only a level the top one no longer follows from (tracked before TOP_LEVEL changed).
    state = {"tracked": {"1": old, "2": fresh, "3": fresh}, "levels": {"1": TOP, "2": TOP - 1, "3": TOP - 2},
             "checked": {"1": fresh, "2": fresh}, "seen": {"5": old, "6": fresh}}
    prune(state, NOW)
    assert state == {"tracked": {"2": fresh}, "levels": {"2": TOP - 1}, "checked": {"2": fresh}, "seen": {"6": fresh}}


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
            # The newest match: one past the first, so a sample one back (random_back = (1, 1)) lists them all.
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
    levels = {101: TOP, 102: TOP - 1}
    downloaded: list[int] = []

    def fake_download(http, url, folder, match_id):
        downloaded.append(match_id)
        path = Path(folder) / f"{match_id}.dem.bz2"
        path.write_bytes(b"BZh")
        return path

    monkeypatch.setattr(rpg_public, "_download", fake_download)
    monkeypatch.setattr(rpg_public, "extract_run", lambda path: {"summary": summary(level=levels[int(path.name.split(".")[0])])})
    client = FakeOpenDota({101: "http://replay1.valve.net/570/101_1.dem.bz2", 102: "http://replay1.valve.net/570/102_1.dem.bz2"})
    state_path = tmp_path / "state.json"
    with httpx.Client(transport=steam_transport(matches, {})) as http:
        result = collect(data_dir=tmp_path, state_path=state_path, http=http, key="k", client=client, now=NOW, budget=3,
                         random_calls=1, track_calls=10, rng=random.Random(1), constants={}, error_type=RuntimeError, mode=NEAR,
                         sleep=lambda seconds: None)
    assert sorted(client.parsed) == [101, 102, 103]  # the lost run 104 is never asked for
    assert sorted(downloaded) == [101, 102]
    assert result["kept"] == 1 and result["other_level_or_lost"] == 1 and result["waiting"] == 1
    assert [path.name for path in (tmp_path / "public" / "runs").iterdir()] == ["101.json"]
    state = json.loads(state_path.read_text(encoding="utf-8"))
    # The anonymous player cannot be followed; 102 was won one level lower, so its players are followed too.
    assert sorted(state["tracked"]) == ["31", "32", "33", "41", "42", "43", "44"]
    assert list(state["pending"]) == ["103"]

    # Next hour: 103's URL has arrived (one look, no new parse request), and a tracked player's new run is preferred.
    matches.append(steam_match(105, heroes=(13, 14, 15, 16), accounts=(31, 61, 62, 63)))
    levels.update({103: TOP, 105: TOP})
    client.urls.update({103: "http://replay1.valve.net/570/103_1.dem.bz2", 105: "http://replay1.valve.net/570/105_1.dem.bz2"})
    client.parsed.clear()
    history = {31: [{"match_id": 105, "match_seq_num": 1105, "start_time": T, "lobby_type": 12}]}
    with httpx.Client(transport=steam_transport(matches, history)) as http:
        result = collect(data_dir=tmp_path, state_path=state_path, http=http, key="k", client=client, now=NOW, budget=1,
                         random_calls=0, track_calls=10, rng=random.Random(1), constants={}, error_type=RuntimeError, mode=NEAR,
                         sleep=lambda seconds: None)
    assert client.parsed == [105]
    assert result["late"] == 1 and result["kept"] == 2
    assert sorted(path.name for path in (tmp_path / "public" / "runs").iterdir()) == ["101.json", "103.json", "105.json"]
    index = json.loads((tmp_path / "public" / "index.json").read_text(encoding="utf-8"))
    assert index["runs"] == 3 and index["level"] == TOP


def test_the_meter_counts_a_parse_request_as_ten_calls_and_stops_at_the_cap() -> None:
    meter = Metered(FakeOpenDota({}), cap=21, error_type=RuntimeError)
    meter.request_parse(1)
    meter.get_json("/matches/1")
    assert meter.units == 11 and meter.capped is False
    meter.request_parse(2)
    assert meter.units == 21 and meter.capped is True
    with pytest.raises(RuntimeError):
        meter.get_json("/matches/2")


def test_a_backfill_stops_when_the_window_is_full_and_counts_calls_per_workflow_run(tmp_path: Path, monkeypatch) -> None:
    calls = []

    def fake_collect(*, state_path, client, budget, mode, **rest):
        calls.append(budget)
        assert mode is BACKFILL
        client.request_parse(1)
        return {"picked": budget, "kept": 1, "runs": rpg_public.WINDOW - 2 + len(calls)}

    monkeypatch.setattr(rpg_public, "collect", fake_collect)
    state = tmp_path / "state.json"
    state.write_text(json.dumps({"backfill": {"old": {"units": 500, "kept": 9}}}), encoding="utf-8")
    ticks = iter(range(100))
    done = backfill(state_path=state, run_id="r1", max_units=1000, minutes=60, budget=5,
                    make_client=lambda: FakeOpenDota({}), clock=lambda: next(ticks))
    assert done is True and calls == [5, 5]
    assert json.loads(state.read_text(encoding="utf-8"))["backfill"] == {"r1": {"units": 20, "kept": 2}}


def test_a_backfill_stops_before_a_round_would_pass_the_cap(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(rpg_public, "collect", lambda **kwargs: pytest.fail("no round fits under the cap"))
    state = tmp_path / "state.json"
    state.write_text(json.dumps({"backfill": {"r1": {"units": 950, "kept": 0}}}), encoding="utf-8")
    assert backfill(state_path=state, run_id="r1", max_units=1000, minutes=60, budget=5,
                    make_client=lambda: FakeOpenDota({}), clock=lambda: 0) is True


def test_a_tracked_player_read_recently_is_not_read_again_in_a_backfill() -> None:
    state = {"tracked": {"31": NOW.isoformat(), "32": NOW.isoformat()},
             "checked": {"31": (NOW - timedelta(minutes=5)).isoformat(), "32": (NOW - timedelta(hours=2)).isoformat()}}
    asked = []

    def handle(request: httpx.Request) -> httpx.Response:
        if "account_id" in request.url.params:
            asked.append(request.url.params["account_id"])
            return httpx.Response(200, json={"result": {"matches": []}})
        return httpx.Response(200, json={"result": {"matches": [{"match_seq_num": 5}]}})

    with httpx.Client(transport=httpx.MockTransport(handle)) as http:
        rpg_public.find_candidates(http=http, key="k", state=state, now=NOW, random_calls=0, track_calls=10,
                                   rng=random.Random(1), mode=BACKFILL, sleep=lambda seconds: None)
    assert asked == ["32"]


def test_a_throttled_steam_call_is_tried_again_after_a_pause() -> None:
    answers = iter([httpx.Response(429), httpx.Response(200, json={"result": {"matches": []}})])
    pauses = []
    with httpx.Client(transport=httpx.MockTransport(lambda request: next(answers))) as http:
        assert rpg_public.by_seq(http, "k", 5, pause=pauses.append) == []
    assert pauses == [5]


def test_tracked_runs_past_the_lookup_limit_wait_for_the_next_run() -> None:
    state = {"tracked": {"31": NOW.isoformat()}}
    history = [{"match_id": match_id, "match_seq_num": match_id + 1000, "start_time": T, "lobby_type": 12}
               for match_id in (1, 2, 3)]

    def handle(request: httpx.Request) -> httpx.Response:
        if "account_id" in request.url.params:
            return httpx.Response(200, json={"result": {"matches": history}})
        seq = int(request.url.params.get("start_at_match_seq_num", 0))
        found = [steam_match(seq - 1000)] if seq else [{"match_seq_num": 9999}]
        return httpx.Response(200, json={"result": {"matches": found}})

    with httpx.Client(transport=httpx.MockTransport(handle)) as http:
        found = rpg_public.find_candidates(http=http, key="k", state=state, now=NOW, random_calls=0, track_calls=10,
                                           rng=random.Random(1), lookups=2, sleep=lambda seconds: None)
    assert sorted(entry["match_id"] for entry in found) == [2, 3]  # the newest first
    assert state["wanted"] == {"1": 1001}


def test_a_backfill_stops_once_it_kept_the_target(tmp_path: Path, monkeypatch) -> None:
    rounds = []

    def fake_collect(*, client, budget, **rest):
        rounds.append(budget)
        return {"picked": budget, "kept": 2, "runs": 10}

    monkeypatch.setattr(rpg_public, "collect", fake_collect)
    state = tmp_path / "state.json"
    ticks = iter(range(100))
    assert backfill(state_path=state, run_id="r1", max_units=1000, minutes=60, budget=5, target=3,
                    make_client=lambda: FakeOpenDota({}), clock=lambda: next(ticks)) is True
    assert len(rounds) == 2
    # Called again in the same workflow run (the next pass): nothing more to do.
    assert backfill(state_path=state, run_id="r1", max_units=1000, minutes=60, budget=5, target=3,
                    make_client=lambda: FakeOpenDota({}), clock=lambda: 0) is True
    assert len(rounds) == 2


def test_runs_with_players_seen_on_the_top_level_come_before_those_seen_one_level_lower() -> None:
    lower = candidate(steam_match(1, accounts=(31, 2, 3, 4)), NOW)
    top = candidate(steam_match(2, accounts=(41, 2, 3, 4)), NOW)
    old = candidate(steam_match(3, accounts=(51, 52, 53, 54)), NOW)
    picked = choose([old, lower, top], tracked={"31": TOP - 1, "41": TOP, "51": TOP - 2, "52": TOP - 2},
                    hero_counts={}, budget=3)
    assert [entry["match_id"] for entry in picked] == [2, 1, 3]


def test_without_steam_s_newest_match_the_tracked_players_still_count() -> None:
    state = {"tracked": {"31": NOW.isoformat()}}
    history = [{"match_id": 2, "match_seq_num": 1002, "start_time": T, "lobby_type": 12}]
    sampled = []

    def handle(request: httpx.Request) -> httpx.Response:
        params = request.url.params
        if "account_id" in params:
            return httpx.Response(200, json={"result": {"matches": history}})
        if "start_at_match_seq_num" not in params:
            return httpx.Response(522)  # Cloudflare: Steam's server is not answering
        sampled.append(int(params["matches_requested"]))
        return httpx.Response(200, json={"result": {"matches": [steam_match(int(params["start_at_match_seq_num"]) - 1000)]}})

    pauses = []
    with httpx.Client(transport=httpx.MockTransport(handle)) as http:
        found = rpg_public.find_candidates(http=http, key="k", state=state, now=NOW, random_calls=3, track_calls=10,
                                           rng=random.Random(1), lookups=5, sleep=pauses.append)
    assert [entry["match_id"] for entry in found] == [2]
    assert sampled == [1]  # the tracked run's own lookup, no random samples
    assert [pause for pause in pauses if pause >= 5] == [5, 15, 45]
