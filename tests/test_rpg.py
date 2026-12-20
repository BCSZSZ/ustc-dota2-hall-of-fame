import bz2
import json
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

from collector import PaidLimitError
from rpg import collect, expire, harvest, players_to_check, release_tag, replay_sources, steam_matches
from test_match_details import FakeClient
from test_replays import FakeUploads
from test_rpg_replay import fake_replay

NOW = datetime(2026, 12, 8, 6, tzinfo=UTC)
START = int(datetime(2026, 12, 5, tzinfo=UTC).timestamp())
LIST = "/players/{}/matches?significant=0&game_mode=19&lobby_type=12&date=7&project=start_time"


def event_match(match_id: int, *, url: bool, accounts=(1, 2, 3, None), start: int = START, **overrides: Any) -> dict[str, Any]:
    players = [{"account_id": account, "player_slot": slot, "hero_id": 10 + slot, "deaths": 4, "last_hits": 400,
                "custom_game": {"team": 2, "winner": False}, "purchase": {}}
               for slot, account in enumerate(accounts)]
    return {"match_id": match_id, "game_mode": 19, "lobby_type": 12, "start_time": start, "duration": 1321,
            "radiant_win": False, "players": players,
            "replay_url": f"http://replay1.valve.net/570/{match_id}_9.dem.bz2" if url else None, **overrides}


class Responses(FakeClient):
    """Serves a match without its replay URL until a parse is requested, as OpenDota does."""

    def __init__(self, responses: dict[str, Any], salted_after_request: set[int] = frozenset()) -> None:
        super().__init__(responses)
        self.salted_after_request = salted_after_request

    def request_parse(self, match_id: int) -> Any:
        if match_id in self.salted_after_request:
            self.responses[f"/matches/{match_id}"] = {**self.responses[f"/matches/{match_id}"],
                                                      "replay_url": f"http://replay1.valve.net/570/{match_id}_9.dem.bz2"}
        return super().request_parse(match_id)


def read(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def run(tmp_path: Path, client: FakeClient, now: datetime = NOW, accounts=(1, 2), steam=None) -> dict[str, int]:
    return collect(data_dir=tmp_path, steam_state=tmp_path / "steam-state.json", accounts=accounts, steam=steam,
                   client=client, now=now, error_type=KeyError, sleep=lambda seconds: None)


def test_new_match_gets_its_replay_url_in_the_same_run_after_a_parse_request(tmp_path: Path) -> None:
    client = Responses({
        LIST.format(1): [{"match_id": 5, "start_time": START}, {"match_id": 6, "start_time": START},
                         {"match_id": 4, "start_time": START - 30 * 86400}],
        LIST.format(2): [{"match_id": 5, "start_time": START}, {"match_id": 8, "start_time": START}],
        "/matches/5": event_match(5, url=True),
        "/matches/6": event_match(6, url=False),
        "/matches/8": event_match(8, url=True, lobby_type=7),
    }, salted_after_request={6})
    result = run(tmp_path, client)

    assert result == {"matches": 2, "checked": 2, "fetched": 3, "waiting": 0, "players_failed": 0}
    assert "/matches/4" not in client.requested and "POST /request/5" not in client.requested
    assert client.requested.count("/matches/6") == 2
    index = read(tmp_path / "matches.json")
    assert [row["replay_url"] is not None for row in index["matches"]] == [True, True]
    # Only roster members are listed under players; account 3 played but is not on the roster.
    assert index["players"] == {"1": [5, 6], "2": [5, 6]}
    assert read(tmp_path / "matches" / "5.json")["won"] is False


class Capped(Responses):
    """Refuses parse requests past `left`, as the client does at its paid-call cap."""

    def __init__(self, responses: dict[str, Any], left: int) -> None:
        super().__init__(responses)
        self.left = left

    def request_parse(self, match_id: int) -> Any:
        if self.left == 0:
            raise PaidLimitError("OpenDota paid-call safety limit reached (20)")
        self.left -= 1
        return super().request_parse(match_id)


def test_matches_past_the_paid_call_cap_wait_for_the_next_run_without_a_failed_check(tmp_path: Path) -> None:
    (tmp_path / "pending.json").write_text(json.dumps({"matches": {
        "7": {"first_seen_utc": "2026-12-07T00:00:00+00:00", "attempts": 15, "next_check_utc": "2026-12-08T05:00:00+00:00"},
    }}), encoding="utf-8")
    client = Capped({**{f"/matches/{match_id}": event_match(match_id, url=False) for match_id in (5, 6, 7, 8)}}, left=1)
    run(tmp_path, client, accounts=[1], steam={5, 6, 8})

    # 5 is asked for and waits as usual; 6 hits the cap; 7 and 8 are not even fetched.
    assert [path for path in client.requested if not path.startswith("/players/")] == [
        "/matches/5", "POST /request/5", "/matches/6", "/matches/5"]
    queue = read(tmp_path / "pending.json")["matches"]
    assert queue["5"]["attempts"] == 1
    assert queue["6"] == queue["8"] == {"first_seen_utc": "2026-12-08T06:00:00+00:00", "attempts": 0,
                                         "next_check_utc": "2026-12-08T06:00:00+00:00"}
    assert queue["7"]["attempts"] == 15 and queue["7"]["next_check_utc"] == "2026-12-08T05:00:00+00:00"

    client.left = 5
    run(tmp_path, client, NOW + timedelta(minutes=5), accounts=[1], steam={5, 6, 8})
    assert {"POST /request/6", "POST /request/7", "POST /request/8"} <= set(client.requested)


def test_match_still_without_a_url_waits_and_is_checked_again_when_due(tmp_path: Path) -> None:
    client = Responses({LIST.format(1): [{"match_id": 6, "start_time": START}], "/matches/6": event_match(6, url=False)})
    assert run(tmp_path, client, accounts=[1])["waiting"] == 1
    run(tmp_path, client, NOW + timedelta(minutes=30), accounts=[1])
    assert client.requested.count("/matches/6") == 2

    client.responses["/matches/6"] = event_match(6, url=True)
    assert run(tmp_path, client, NOW + timedelta(hours=1), accounts=[1])["waiting"] == 0
    assert client.requested.count("/matches/6") == 3


def test_opendota_lists_are_checked_only_at_the_sweep_which_comes_sooner_without_steam() -> None:
    state: dict[str, Any] = {}
    roster = [1, 2, 3]
    assert players_to_check(accounts=roster, steam_ok=True, state=state, now=NOW) == roster  # first run sweeps
    assert players_to_check(accounts=roster, steam_ok=True, state=state, now=NOW + timedelta(hours=2)) == []
    assert players_to_check(accounts=roster, steam_ok=False, state=state, now=NOW + timedelta(minutes=30)) == []
    assert players_to_check(accounts=roster, steam_ok=False, state=state, now=NOW + timedelta(hours=2)) == roster
    assert players_to_check(accounts=roster, steam_ok=True, state=state, now=NOW + timedelta(hours=26)) == roster


def test_games_steam_lists_are_fetched_without_any_opendota_list(tmp_path: Path) -> None:
    client = Responses({LIST.format(1): [], "/matches/5": event_match(5, url=True)})
    run(tmp_path, client, accounts=[1], steam=set())  # the sweep
    client.requested.clear()

    result = run(tmp_path, client, NOW + timedelta(minutes=5), accounts=[1], steam={5})
    assert result["checked"] == 0 and result["matches"] == 1
    assert client.requested == ["/matches/5"]


def test_a_match_waiting_for_its_url_is_not_fetched_again_before_it_is_due(tmp_path: Path) -> None:
    client = Responses({"/matches/6": event_match(6, url=False)})
    run(tmp_path, client, accounts=[], steam={6})
    assert client.requested.count("/matches/6") == 2

    run(tmp_path, client, NOW + timedelta(minutes=5), accounts=[], steam={6})
    assert client.requested.count("/matches/6") == 2


def test_a_run_without_new_games_changes_no_committed_file(tmp_path: Path) -> None:
    client = Responses({LIST.format(1): [{"match_id": 5, "start_time": START}], "/matches/5": event_match(5, url=True)})
    run(tmp_path, client, accounts=[1], steam={5})
    committed = {path: path.read_bytes() for path in tmp_path.rglob("*.json") if path.name != "steam-state.json"}

    run(tmp_path, client, NOW + timedelta(minutes=5), accounts=[1], steam={5})
    assert {path: path.read_bytes() for path in committed} == committed
    assert "last_sweep_utc" in read(tmp_path / "steam-state.json")
    assert "last_sweep_utc" not in read(tmp_path / "pending.json")


def test_failed_player_list_is_counted_and_others_still_collected(tmp_path: Path) -> None:
    client = Responses({LIST.format(2): [{"match_id": 5, "start_time": START}], "/matches/5": event_match(5, url=True)})
    result = run(tmp_path, client)
    assert result["players_failed"] == 1 and result["matches"] == 1


def test_release_tag_is_the_iso_week() -> None:
    assert release_tag(START) == "replays-rpg-2026-w49"
    assert release_tag(int(datetime(2026, 12, 7, tzinfo=UTC).timestamp())) == "replays-rpg-2026-w50"


def replay_cdn(tmp_path: Path) -> httpx.Client:
    body = fake_replay(tmp_path / "source.dem.bz2").read_bytes()
    return httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, content=body)))


def test_harvest_extracts_summaries_keeps_only_recent_replays_and_deletes_local_copies(tmp_path: Path) -> None:
    old = int(datetime(2026, 12, 2, 12, tzinfo=UTC).timestamp())
    later = NOW + timedelta(days=3)  # match 7 is then over a week old, match 5 is not
    client = Responses({
        LIST.format(1): [{"match_id": 5, "start_time": START}, {"match_id": 7, "start_time": old}],
        "/matches/5": event_match(5, url=True), "/matches/7": event_match(7, url=True, start=old),
    })
    run(tmp_path, client, accounts=[1])
    uploads = FakeUploads()
    replays = tmp_path / "replays"
    result = harvest(data_dir=tmp_path, replay_dir=replays, client=client, http=replay_cdn(tmp_path), now=later, upload=uploads)

    assert result == {"summaries": 2, "archived": 1, "failed": 0}
    assert uploads.uploaded == [("replays-rpg-2026-w49", "5.dem.bz2")]
    assert list(replays.iterdir()) == []
    run_file = read(tmp_path / "runs" / "5.json")
    assert run_file["summary"]["player_list"]["0"]["boss_damage"] == 135036
    assert run_file["players"]["0"] == {"account_id": 1, "hero_id": 10}
    row = next(row for row in read(tmp_path / "matches.json")["matches"] if row["match_id"] == 5)
    assert (row["summary"], row["ascension_level"], row["won_game"]) == (True, 2, 1)

    # A later run has nothing to download, and a re-fetch from OpenDota keeps the summary fields.
    again = harvest(data_dir=tmp_path, replay_dir=replays, client=client, http=replay_cdn(tmp_path), now=later, upload=uploads)
    assert again == {"summaries": 0, "archived": 0, "failed": 0}
    client.responses[LIST.format(1)] = []
    run(tmp_path, client, later + timedelta(hours=9), accounts=[1])
    row = next(row for row in read(tmp_path / "matches.json")["matches"] if row["match_id"] == 5)
    assert row["ascension_level"] == 2


def test_harvest_stops_starting_downloads_when_its_time_budget_is_used(tmp_path: Path) -> None:
    client = Responses({
        LIST.format(1): [{"match_id": 5, "start_time": START}, {"match_id": 6, "start_time": START + 60}],
        "/matches/5": event_match(5, url=True), "/matches/6": event_match(6, url=True, start=START + 60),
    })
    run(tmp_path, client, accounts=[1])
    ticks = iter([0, 0, 61])  # budget set, first job starts, second job would start after the minute
    result = harvest(data_dir=tmp_path, replay_dir=tmp_path / "replays", client=client, http=replay_cdn(tmp_path),
                     now=NOW, upload=None, budget=timedelta(minutes=1), monotonic=lambda: next(ticks))
    # The newest match goes first; the other waits for the next run.
    assert result["summaries"] == 1
    assert (tmp_path / "runs" / "6.json").exists() and not (tmp_path / "runs" / "5.json").exists()


def test_expire_deletes_week_old_replays_then_their_empty_release(tmp_path: Path) -> None:
    (tmp_path / "matches.json").write_text(json.dumps({"matches": [
        {"match_id": 5, "start_time": START}, {"match_id": 6, "start_time": START + 86400}]}))
    (tmp_path / "replays.json").write_text(json.dumps({"replays": {
        "5": {"tag": "replays-rpg-2026-w49", "asset": "5.dem.bz2"},
        "6": {"tag": "replays-rpg-2026-w49", "asset": "6.dem.bz2"}}}))
    assets, releases = [], []

    def remove(*args):
        return lambda *values: (assets if len(values) == 2 else releases).append(values)

    first = expire(data_dir=tmp_path, now=datetime(2026, 12, 12, 1, tzinfo=UTC), remove_asset=remove(), remove_release=remove())
    assert (first, assets, releases) == (1, [("replays-rpg-2026-w49", "5.dem.bz2")], [])
    expire(data_dir=tmp_path, now=datetime(2026, 12, 13, 1, tzinfo=UTC), remove_asset=remove(), remove_release=remove())
    assert releases == [("replays-rpg-2026-w49",)]
    expire(data_dir=tmp_path, now=datetime(2026, 12, 14, 1, tzinfo=UTC), remove_asset=remove(), remove_release=remove())
    assert len(assets) == 2 and len(releases) == 1
    assert all("deleted_utc" in entry for entry in read(tmp_path / "replays.json")["replays"].values())


def test_failed_asset_delete_is_retried_next_run(tmp_path: Path) -> None:
    (tmp_path / "matches.json").write_text(json.dumps({"matches": [{"match_id": 5, "start_time": START}]}))
    (tmp_path / "replays.json").write_text(json.dumps({"replays": {"5": {"tag": "t", "asset": "5.dem.bz2"}}}))

    def refuse(*values):
        raise subprocess.CalledProcessError(1, "gh")

    later = datetime(2026, 12, 13, tzinfo=UTC)
    assert expire(data_dir=tmp_path, now=later, remove_asset=refuse, remove_release=refuse) == 0
    assert expire(data_dir=tmp_path, now=later, remove_asset=lambda *v: None, remove_release=lambda *v: None) == 1


def test_damaged_replay_fails_only_its_own_match_and_is_retried_later(tmp_path: Path) -> None:
    client = Responses({LIST.format(1): [{"match_id": 5, "start_time": START}], "/matches/5": event_match(5, url=True)})
    run(tmp_path, client, accounts=[1])
    truncated = bz2.compress(b"PBDEMS2\0" + b"\0" * 8 + b"\xff\xff")
    http = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, content=truncated)))
    result = harvest(data_dir=tmp_path, replay_dir=tmp_path / "replays", client=client, http=http, now=NOW, upload=None)
    assert result == {"summaries": 0, "archived": 0, "failed": 1}
    assert not (tmp_path / "runs" / "5.json").exists()
    assert "5" in read(tmp_path / "pending.json")["replays"]


def test_china_replay_host_is_fetched_from_valve_net_first_and_falls_back_to_the_original(tmp_path: Path) -> None:
    china = "http://replay415.dota2.com.cn/570/5_9.dem.bz2"
    assert replay_sources(china) == ["http://replay415.valve.net/570/5_9.dem.bz2", china]
    assert replay_sources("http://replay414.valve.net/570/5_9.dem.bz2") == ["http://replay414.valve.net/570/5_9.dem.bz2"]

    client = Responses({LIST.format(1): [{"match_id": 5, "start_time": START}],
                        "/matches/5": event_match(5, url=True, replay_url=china)})
    run(tmp_path, client, accounts=[1])
    body = fake_replay(tmp_path / "source.dem.bz2").read_bytes()
    asked = []

    def serve(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.host)
        return httpx.Response(503) if request.url.host.endswith("valve.net") else httpx.Response(200, content=body)

    http = httpx.Client(transport=httpx.MockTransport(serve))
    result = harvest(data_dir=tmp_path, replay_dir=tmp_path / "replays", client=client, http=http, now=NOW, upload=None)
    assert result["summaries"] == 1 and asked == ["replay415.valve.net", "replay415.dota2.com.cn"]


def test_summaries_written_by_a_stopped_run_reach_the_index(tmp_path: Path) -> None:
    client = Responses({LIST.format(1): [{"match_id": 5, "start_time": START}], "/matches/5": event_match(5, url=True)})
    run(tmp_path, client, accounts=[1])
    (tmp_path / "runs").mkdir()
    (tmp_path / "runs" / "5.json").write_text(json.dumps({"match_id": 5, "players": {}, "summary": {"ascension_level": 3, "won_game": 1}, "bonus": []}))
    harvest(data_dir=tmp_path, replay_dir=tmp_path / "replays", client=client, http=replay_cdn(tmp_path), now=NOW, upload=None)
    row = read(tmp_path / "matches.json")["matches"][0]
    assert (row["summary"], row["ascension_level"]) == (True, 3)
    assert read(tmp_path / "runs" / "5.json")["bonus"] == []


def test_a_summary_read_before_mini_games_were_is_read_again_from_its_release(tmp_path: Path) -> None:
    client = Responses({
        LIST.format(1): [{"match_id": 5, "start_time": START}, {"match_id": 6, "start_time": START}],
        "/matches/5": event_match(5, url=True), "/matches/6": event_match(6, url=True),
    })
    run(tmp_path, client, accounts=[1])
    (tmp_path / "runs").mkdir()
    for match_id in (5, 6):
        (tmp_path / "runs" / f"{match_id}.json").write_text(json.dumps({"match_id": match_id, "players": {}, "summary": {}}))
    (tmp_path / "replays.json").write_text(json.dumps(
        {"replays": {"5": {"tag": "replays-rpg-2026-w49", "asset": "5.dem.bz2", "bytes": 1}}}))
    body = fake_replay(tmp_path / "source.dem.bz2").read_bytes()
    hosts = []
    http = httpx.Client(transport=httpx.MockTransport(
        lambda request: hosts.append(request.url.host) or httpx.Response(200, content=body)))
    uploads = FakeUploads()
    result = harvest(data_dir=tmp_path, replay_dir=tmp_path / "replays", client=client, http=http, now=NOW, upload=uploads)

    # 5 comes from its Release and is not uploaded again; 6 was never archived, so it comes from Valve and is kept.
    assert result == {"summaries": 2, "archived": 1, "failed": 0}
    assert sorted(hosts) == ["github.com", "replay1.valve.net"]
    assert uploads.uploaded == [("replays-rpg-2026-w49", "6.dem.bz2")]
    assert all(read(tmp_path / "runs" / f"{match_id}.json")["bonus"] == [] for match_id in (5, 6))
    assert set(read(tmp_path / "replays.json")["replays"]) == {"5", "6"}


def test_steam_history_keeps_this_events_games_and_gives_none_when_steam_fails() -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.params["account_id"] == "2":
            return httpx.Response(503)
        return httpx.Response(200, json={"result": {"status": 1, "matches": [
            {"match_id": 5, "lobby_type": 12, "start_time": START},
            {"match_id": 6, "lobby_type": 7, "start_time": START},  # another lobby
            {"match_id": 4, "lobby_type": 12, "start_time": 1_600_000_000},  # an earlier event
        ]}})

    with httpx.Client(transport=httpx.MockTransport(answer)) as http:
        assert steam_matches(http, "key", [1]) == {5}
        assert steam_matches(http, "key", [1, 2]) is None


def test_a_run_without_a_summary_gets_its_difficulty_from_the_replay_once(tmp_path: Path) -> None:
    from test_rpg_entities import entity_demo

    client = Responses({
        LIST.format(1): [{"match_id": 5, "start_time": START}, {"match_id": 6, "start_time": START}],
        "/matches/5": event_match(5, url=True), "/matches/6": event_match(6, url=True),
    })
    run(tmp_path, client, accounts=[1])
    (tmp_path / "runs").mkdir()
    # 6 was read before difficulties were: no summary and no level, so its archived replay is read again.
    (tmp_path / "runs" / "6.json").write_text(json.dumps({"match_id": 6, "players": {}, "summary": None, "bonus": []}))
    (tmp_path / "replays.json").write_text(json.dumps(
        {"replays": {"6": {"tag": "replays-rpg-2026-w49", "asset": "6.dem.bz2", "bytes": 1}}}))
    body = entity_demo(tmp_path / "source.dem.bz2", difficulty=5).read_bytes()
    http = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, content=body)))
    result = harvest(data_dir=tmp_path, replay_dir=tmp_path / "replays", client=client, http=http, now=NOW, upload=None)

    assert result["summaries"] == 2
    for match_id in (5, 6):
        stored = read(tmp_path / "runs" / f"{match_id}.json")
        assert (stored["summary"], stored["level"]) == (None, 4)
    rows = {row["match_id"]: row for row in read(tmp_path / "matches.json")["matches"]}
    assert (rows[5]["summary"], rows[5]["ascension_level"]) == (False, 4)
    # Once the level is stored (even None, when unreadable), the replay is not read again.
    assert harvest(data_dir=tmp_path, replay_dir=tmp_path / "replays", client=client, http=http, now=NOW,
                   upload=None)["summaries"] == 0
