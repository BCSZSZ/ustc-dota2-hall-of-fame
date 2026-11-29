import bz2
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "aws-replays"))

import handlers  # noqa: E402
from handlers import OpenDotaClient, plan, process_game, run_planner, run_reparse, run_stratz  # noqa: E402

NOW = datetime(2026, 12, 1, 12, tzinfo=UTC)
REPLAY = bz2.compress(b"demo")


class Store:
    def __init__(self) -> None:
        self.objects: dict[str, object] = {}
        self.files: list[str] = []
        self.archive: dict[str, bytes] = {}

    def find_replay(self, match_id):
        return next((key for key in self.archive if key.startswith(f"replays/{match_id}.")), None)

    def get_file(self, key, path):
        path.write_bytes(self.archive[key])

    def get_json(self, key):
        return json.loads(json.dumps(self.objects[key])) if key in self.objects else None

    def put_json(self, key, value, cache=None):
        self.objects[key] = json.loads(json.dumps(value))

    def put_file(self, key, path):
        self.files.append(key)

    def delete(self, key):
        self.objects.pop(key, None)

    def list(self, prefix):
        found = {key: f"etag-{hash(json.dumps(value)) & 0xffff}" for key, value in self.objects.items() if key.startswith(prefix)}
        return {**found, **{key: "etag" for key in self.archive if key.startswith(prefix)}}


def opendota(matches: dict[int, dict], calls: list) -> OpenDotaClient:
    def handle(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path, request.headers.get("Authorization")))
        if request.url.host == "replays.test":
            return httpx.Response(404) if "gone" in request.url.path else httpx.Response(200, content=REPLAY)
        match_id = int(request.url.path.rsplit("/", 1)[1])
        if request.method == "POST":
            return httpx.Response(200, json={"job": {"jobId": 1}})
        return httpx.Response(200, json=matches[match_id])
    http = httpx.Client(transport=httpx.MockTransport(handle))
    return OpenDotaClient(http, "key"), http


def fake_parse(path):
    assert path.name.endswith(".dem.bz2") and bz2.decompress(path.read_bytes()) == b"demo"
    return [{"type": "interval", "slot": 0, "time": 1, "x": 100, "y": 100, "hero_id": 5, "life_state": 0},
            {"type": "interval", "slot": 6, "time": 1, "x": 150, "y": 150, "hero_id": 9, "life_state": 0},
            {"type": "obs", "slot": 6, "x": 120, "y": 120}]


def test_worker_parses_a_replay_and_prefers_opendota_wards(tmp_path: Path) -> None:
    store, calls = Store(), []
    client, http = opendota({1: {"replay_url": "http://replays.test/1.dem.bz2",
                                 "players": [{"hero_id": 5, "obs_log": [{"x": 101, "y": 99}], "sen_log": []}, {"hero_id": 9}]}}, calls)
    store.put_json("state/1.json", {"queued": "2026-12-01T11:00:00Z"})
    outcome = process_game(1, store=store, opendota=client, http=http, now=NOW, parse=fake_parse, workdir=tmp_path)
    assert outcome == "parsed 2 heroes"
    assert store.files == ["replays/1.dem.bz2"] and "state/1.json" not in store.objects
    parsed = store.objects["parsed/1.json"]
    assert parsed["v"] == handlers.GAME_VERSION
    shaman, other = parsed["players"]["5"], parsed["players"]["9"]
    assert shaman["radiant"] is True and shaman["phases"] == [[18, 18, 1], [], []]
    assert shaman["wards"] == [0, 101, 99] and shaman["wards_source"] == "opendota"
    assert other["radiant"] is False and other["wards"] == [0, 120, 120] and other["wards_source"] == "replay"
    assert [call[2] for call in calls] == [None, None]  # free quota first


def test_worker_reparses_an_archived_replay_without_asking_opendota(tmp_path: Path) -> None:
    store, calls = Store(), []
    client, http = opendota({}, calls)
    store.archive["replays/1.dem.bz2"] = REPLAY
    store.put_json("parsed/1.json", {"v": 1, "positions": "replay", "players": {
        "5": {"radiant": True, "heat": [], "wards": [0, 101, 99], "wards_source": "opendota"}}})
    assert process_game(1, store=store, opendota=client, http=http, now=NOW, parse=fake_parse, workdir=tmp_path) == "re-parsed 2 heroes"
    assert calls == [] and store.files == []
    players = store.objects["parsed/1.json"]["players"]
    assert players["5"]["wards"] == [0, 101, 99] and players["5"]["wards_source"] == "opendota" and "phases" in players["5"]


def test_worker_asks_opendota_for_a_missing_url_then_hands_over_to_stratz(tmp_path: Path) -> None:
    store, calls = Store(), []
    client, http = opendota({2: {"players": [], "start_time": int(NOW.timestamp()) - 86400}}, calls)
    for _ in range(3):
        process_game(2, store=store, opendota=client, http=http, now=NOW, parse=fake_parse, workdir=tmp_path)
    assert [call[0] for call in calls] == ["GET", "POST", "GET", "POST", "GET"]
    state = store.objects["state/2.json"]
    assert state["route"] == "stratz" and state["requested"] == 3 and state["next"] == "2026-12-01T15:00:00Z"


def test_worker_sends_old_games_without_a_url_straight_to_stratz(tmp_path: Path) -> None:
    store, calls = Store(), []
    client, http = opendota({5: {"players": [], "start_time": int(NOW.timestamp()) - 200 * 86400}}, calls)
    assert process_game(5, store=store, opendota=client, http=http, now=NOW, parse=fake_parse, workdir=tmp_path).endswith("handed to STRATZ")
    assert [call[0] for call in calls] == ["GET"] and store.objects["state/5.json"]["route"] == "stratz"


def test_worker_hands_a_deleted_replay_to_stratz(tmp_path: Path) -> None:
    store, calls = Store(), []
    client, http = opendota({3: {"replay_url": "http://replays.test/gone.dem.bz2", "players": []}}, calls)
    assert process_game(3, store=store, opendota=client, http=http, now=NOW, parse=fake_parse, workdir=tmp_path).startswith("replay gone")
    assert store.objects["state/3.json"]["route"] == "stratz" and not store.files


def test_opendota_switches_to_the_key_after_the_daily_quota() -> None:
    seen = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("Authorization"))
        if "Authorization" not in request.headers:
            return httpx.Response(429, json={"error": "daily API limit exceeded"})
        return httpx.Response(200, json={"ok": True})
    client = OpenDotaClient(httpx.Client(transport=httpx.MockTransport(handle)), "key")
    assert client.call("GET", "/matches/1") == {"ok": True} and client.call("GET", "/matches/2") == {"ok": True}
    assert seen == [None, "Bearer key", "Bearer key"]


def test_plan_skips_parsed_queued_stratz_and_waiting_games() -> None:
    sampled = {match_id: [("7", 1)] for match_id in range(1, 7)}
    states = {2: {"queued": "2026-12-01T11:00:00Z"}, 3: {"queued": "2026-12-01T09:00:00Z"}, 4: {"route": "stratz"},
              5: {"next": "2026-12-01T13:00:00Z"}}
    assert plan(sampled, {6}, states, NOW) == [1, 3]


def test_planner_queues_and_maps_rebuild_only_when_inputs_change() -> None:
    store, sent = Store(), []
    stats = {"players": {"7": {"since": "2026-09-01", "matches": [[1, 1, 5], [2, 1, 5]]}}}
    store.put_json("parsed/1.json", {"positions": "replay", "players": {"5": {"radiant": True, "phases": [[1, 1, 3], [], []],
                                                                              "wards": [], "items": [["bfury", 600]]}}})
    result = run_planner(store=store, stats=stats, send=sent.append, now=NOW)
    assert sent == [2] and result["queued"] == 1 and result["maps"] == 1
    assert store.objects["maps/_benchmarks.json"]["heroes"] == {"5": {"bfury": [1, 600]}}
    assert store.objects["maps/7.json"]["sources"] == {"positions": {"replay": 1, "stratz": 0, "none": 1},
                                                       "wards": {"opendota": 0, "replay": 1, "stratz": 0, "none": 1}}
    assert store.objects["state/2.json"]["queued"] == "2026-12-01T12:00:00Z"
    later = NOW + timedelta(minutes=30)
    assert run_planner(store=store, stats=stats, send=sent.append, now=later)["maps"] == 0 and sent == [2]


def stratz_http(players_by_account: dict, calls: list, age_days: float = 1) -> httpx.Client:
    """Batched game queries ("ids") return each requested game the account has, with the account's player as "me"
    and everyone as "players"; playback queries ("id") return its events."""
    def handle(request: httpx.Request) -> httpx.Response:
        variables = json.loads(request.content)["variables"]
        calls.append(variables)
        player = players_by_account.get(variables["a"])
        if "ids" in variables:
            matches = [{"id": match_id, "startDateTime": int(NOW.timestamp() - age_days * 86400), "durationSeconds": 10,
                        "parsedDateTime": 1, "me": [player], "players": list(players_by_account.values())}
                       for match_id in variables["ids"]] if player else []
        else:
            matches = [{"id": variables["id"], "players": [player]}] if player else []
        return httpx.Response(200, json={"data": {"player": {"matches": matches}}})
    return httpx.Client(transport=httpx.MockTransport(handle))


def test_stratz_fills_games_whose_replay_is_gone_and_checks_ward_counts() -> None:
    store, calls = Store(), []
    stats = {"players": {"7": {"matches": [[3, 1, 5], [1, 1, 5]]}, "8": {"matches": [[3, 4, 9]]}}}
    store.put_json("state/3.json", {"route": "stratz", "od_wards": {"9": [1, 150, 150]}})
    store.put_json("parsed/1.json", {"positions": "replay", "players": {"5": {"radiant": True, "wards": [0, 1, 1]}}})
    events = [{"time": 0, "x": 100, "y": 100}]
    http = stratz_http({7: {"heroId": 5, "isRadiant": True, "kills": 3, "playbackData": {"playerUpdatePositionEvents": events},
                            "stats": {"wards": [{"type": 1, "positionX": 80, "positionY": 90}],
                                      "deathEvents": [{"time": 100, "positionX": 120, "positionY": 120}]}},
                        8: {"heroId": 9, "isRadiant": False, "playbackData": {"playerUpdatePositionEvents": events}, "stats": {}}}, calls)
    result = run_stratz(store=store, stats=stats, http=http, now=NOW)
    assert result == {"stratz_parsed": 1, "stratz_waiting": 0, "stratz_left": 0, "ward_checks": 1}
    parsed = store.objects["parsed/3.json"]
    assert parsed["v"] == handlers.GAME_VERSION
    mine = parsed["players"]["5"]
    assert mine["radiant"] is True and mine["phases"] == [[18, 18, 5], [], []] and mine["wards"] == [1, 80, 90]
    assert mine["wards_source"] == "stratz" and mine["deaths"] == [[100, 120, 120, None]] and mine["fight"]["kills"] == 3
    assert parsed["players"]["9"]["wards"] == [1, 150, 150] and parsed["players"]["9"]["wards_source"] == "opendota"
    assert "state/3.json" not in store.objects
    assert store.objects["checks/wards.json"]["games"] == {"1:5": [1, 1]}


def test_stratz_skips_playback_for_old_games_and_keeps_their_wards() -> None:
    store, calls = Store(), []
    stats = {"players": {"7": {"matches": [[3, 1, 5], [4, 1, 5]]}}}
    store.put_json("state/3.json", {"route": "stratz"})
    store.put_json("state/4.json", {"route": "stratz"})
    http = stratz_http({7: {"heroId": 5, "isRadiant": False, "playbackData": None,
                            "stats": {"wards": [{"type": 0, "positionX": 120, "positionY": 140}]}}}, calls, age_days=200)
    assert run_stratz(store=store, stats=stats, http=http, now=NOW)["stratz_parsed"] == 2
    mine = store.objects["parsed/3.json"]["players"]["5"]
    assert mine["phases"] is None and mine["wards"] == [0, 120, 140] and mine["wards_source"] == "stratz"
    # One batched query for both games and no playback query (their ward check comes in a later run).
    assert calls == [{"a": 7, "ids": [3, 4]}]


def test_reparse_requeues_archived_games_and_hands_the_rest_to_stratz() -> None:
    store, sent = Store(), []
    stats = {"players": {"7": {"matches": [[1, 1, 5], [2, 1, 5], [3, 1, 5]]}}}
    store.archive["replays/1.dem.zst"] = b""
    store.put_json("parsed/1.json", {"v": 1, "positions": "replay", "players": {}})
    store.put_json("parsed/2.json", {"v": 1, "positions": "stratz", "players": {
        "5": {"wards": [0, 1, 1], "wards_source": "opendota"}}})
    store.put_json("parsed/3.json", {"v": handlers.GAME_VERSION, "positions": "replay", "players": {}})
    assert run_reparse(store=store, stats=stats, send=sent.append) == {"reparse_queued": 1, "back_to_stratz": 1}
    assert sent == [1] and "parsed/2.json" not in store.objects
    assert store.objects["state/2.json"] == {"route": "stratz", "od_wards": {"5": [0, 1, 1]}}


def test_stratz_marks_missing_after_repeated_empty_answers_and_retries_monthly() -> None:
    store = Store()
    stats = {"players": {"7": {"matches": [[3, 1, 5]]}}}
    store.put_json("state/3.json", {"route": "stratz", "stratz_tries": handlers.STRATZ_TRIES - 1})
    run_stratz(store=store, stats=stats, http=stratz_http({}, []), now=NOW)
    state = store.objects["state/3.json"]
    assert state["route"] == "missing" and state["next"] == "2026-12-31T12:00:00Z"
    calls: list = []
    run_stratz(store=store, stats=stats, http=stratz_http({}, calls), now=NOW + timedelta(days=31))
    assert len(calls) == 1 and store.objects["state/3.json"]["next"] == "2027-01-31T12:00:00Z"


def test_errors_are_retried_then_handed_to_stratz() -> None:
    store = Store()
    store.put_json("state/4.json", {"queued": "2026-12-01T11:00:00Z"})
    assert handlers.record_error(store, 4, NOW) == "retry in 2 h"
    assert store.objects["state/4.json"] == {"errors": 1, "next": "2026-12-01T14:00:00Z"}
    handlers.record_error(store, 4, NOW)
    assert handlers.record_error(store, 4, NOW) == "handed to STRATZ" and store.objects["state/4.json"]["route"] == "stratz"


def test_ward_check_records_stratz_bounty_credited_ward_kills() -> None:
    store, calls = Store(), []
    stats = {"players": {"7": {"matches": [[1, 1, 5], [2, 1, 5]]}}}
    store.put_json("parsed/1.json", {"positions": "replay", "players": {"5": {"radiant": True, "wards": [0, 1, 1], "dewards": None}}})
    store.put_json("parsed/2.json", {"positions": "replay", "players": {"5": {"radiant": True, "wards": [], "dewards": [3, 0]}}})

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content)["variables"])
        return httpx.Response(200, json={"data": {"player": {"matches": [
            {"id": 1, "parsedDateTime": 1, "players": [{"heroId": 5, "stats": {"wards": [{"type": 0}],
                                                                          "wardDestruction": [{"isWard": True}, {"isWard": False}]}}]},
            {"id": 2, "parsedDateTime": None, "players": [{"heroId": 5, "stats": {"wards": [], "wardDestruction": []}}]}]}}})
    checked = handlers.check_wards(store=store, sampled={1: [("7", 5)], 2: [("7", 5)]}, parsed={1, 2},
                                   http=httpx.Client(transport=httpx.MockTransport(handle)), budget_left=lambda: 600)
    assert checked == 2 and calls == [{"a": 7, "ids": [1, 2]}]
    first = store.objects["parsed/1.json"]["players"]["5"]
    assert first["dewards"] == [1, 1] and first["dewards_source"] == "stratz"
    # STRATZ never parsed game 2: its ward kills are unknown, and the earlier killing-blow count is dropped.
    assert store.objects["parsed/2.json"]["players"]["5"]["dewards"] is None
    assert store.objects["checks/wards.json"]["games"] == {"1:5": [1, 1]}
    handlers.check_wards(store=store, sampled={1: [("7", 5)], 2: [("7", 5)]}, parsed={1, 2},
                         http=httpx.Client(transport=httpx.MockTransport(handle)), budget_left=lambda: 600)
    assert len(calls) == 1  # each game is credited once
