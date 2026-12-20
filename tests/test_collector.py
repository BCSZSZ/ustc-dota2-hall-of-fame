from pathlib import Path
from typing import Any

import httpx
import pytest

from collector import (
    SEASON_START,
    LeagueCollectionError,
    OpenDotaLeagueClient,
    PaidLimitError,
    _apply_stratz_ranks,
    _refresh_opendota_rank_tiers,
    collect_league_data,
    normalise_match,
    write_snapshot,
)


def make_match(match_id: int, *, league_id: int = 19224) -> dict[str, Any]:
    return {
        "match_id": match_id,
        "leagueid": league_id,
        "start_time": 1_790_000_000 + match_id % 100_000,  # inside the core-roster seed window
        "duration": 2_400,
        "radiant_win": True,
        "players": [
            {
                "account_id": 1000 + slot,
                "personaname": f"Player {slot}",
                "player_slot": slot if slot < 5 else 123 + slot,
                "hero_id": slot + 1,
            }
            for slot in range(10)
        ],
    }


class FakeClient:
    paid_calls = 0
    free_exhausted = False

    def __init__(self, responses: dict[str, Any]) -> None:
        self.responses = responses
        self.requested: list[str] = []

    def get_json(self, path: str) -> Any:
        self.requested.append(path)
        response = self.responses.get(path, {}) if path.startswith("/players/") else self.responses[path]
        if isinstance(response, LeagueCollectionError):
            raise response
        return response


def test_normalise_match_keeps_active_roster() -> None:
    match = normalise_match(make_match(1), 19224)

    assert match["match_id"] == 1
    assert match["radiant_win"] is True
    assert len(match["players"]) == 10
    assert match["players"][5]["player_slot"] == 128


def test_collector_reuses_old_matches_and_refreshes_recent(tmp_path: Path) -> None:
    output = tmp_path / "league.json"
    old_payload = {
        "league_id": 19224,
        "matches": [normalise_match(make_match(1), 19224)],
        "opendota_ratings": {"1000": 75},
    }
    write_snapshot(output, old_payload)
    client = FakeClient(
        {
            "/leagues/19224": {"name": "Test League", "tier": "excluded"},
            "/leagues/19224/matchIds": [1, 2],
            "/matches/2": make_match(2),
        }
    )

    payload = collect_league_data(
        league_id=19224,
        output_path=output,
        refresh_recent=1,
        client=client,  # type: ignore[arg-type]
    )

    assert [match["match_id"] for match in payload["matches"]] == [1, 2]
    assert "/matches/1" not in client.requested
    assert "/matches/2" in client.requested
    assert payload["metadata"]["matches_available"] == 2
    assert payload["metadata"]["anonymous_player_slots"] == 0
    assert payload["opendota_rank_tiers"] == {}
    assert "opendota_ratings" not in payload


def test_collector_excludes_two_player_match_until_roster_is_complete(tmp_path: Path) -> None:
    output = tmp_path / "league.json"
    match_id = 9103805656
    next_match_id = 9103813138
    complete = make_match(match_id)
    incomplete = {
        **complete,
        "duration": 3152,
        "radiant_win": False,
        "players": [complete["players"][0], complete["players"][5]],
    }
    write_snapshot(output, {"league_id": 19224, "matches": [normalise_match(incomplete, 19224)]})
    next_match = make_match(next_match_id)
    next_match["players"][0]["account_id"] = None
    responses = {
        "/leagues/19224": {"name": "Test League"},
        "/leagues/19224/matchIds": [match_id, next_match_id],
        f"/matches/{match_id}": incomplete,
        f"/matches/{next_match_id}": next_match,
    }
    client = FakeClient(responses)

    snapshot = collect_league_data(
        league_id=19224, output_path=output, refresh_recent=1, client=client,  # type: ignore[arg-type]
    )

    assert [match["match_id"] for match in snapshot["matches"]] == [next_match_id]
    assert snapshot["metadata"]["matches_available"] == 1
    assert snapshot["metadata"]["incomplete_roster_match_ids"] == [match_id]
    assert snapshot["metadata"]["anonymous_player_slots"] == 1

    write_snapshot(output, snapshot)
    responses[f"/matches/{match_id}"] = complete
    snapshot = collect_league_data(
        league_id=19224, output_path=output, refresh_recent=1, client=client,  # type: ignore[arg-type]
    )

    assert [match["match_id"] for match in snapshot["matches"]] == [match_id, next_match_id]
    assert snapshot["metadata"]["incomplete_roster_match_ids"] == []


def test_collector_refreshes_nicknames_for_players_in_cached_matches(tmp_path: Path) -> None:
    output = tmp_path / "league.json"
    old_match = make_match(1)
    old_match["players"][0].update(account_id=243513067, personaname="Old nickname")
    write_snapshot(
        output,
        {
            "league_id": 19224,
            "matches": [normalise_match(old_match, 19224)],
            "player_names": {"1001": "Previously fetched"},
        },
    )
    client = FakeClient(
        {
            "/leagues/19224": {"name": "Test League"},
            "/leagues/19224/matchIds": [1, 2],
            "/matches/2": make_match(2),
        }
    )

    def steam_profile(request: httpx.Request) -> httpx.Response:
        assert request.url.params.get("xml") == "1"
        if request.url.path == "/profiles/76561198203778795/":
            return httpx.Response(
                200,
                text="<profile><steamID64>76561198203778795</steamID64>"
                "<steamID><![CDATA[New & current]]></steamID></profile>",
            )
        return httpx.Response(503)

    with httpx.Client(
        base_url="https://steamcommunity.com", transport=httpx.MockTransport(steam_profile)
    ) as steam_client:
        snapshot = collect_league_data(
            league_id=19224,
            output_path=output,
            refresh_recent=1,
            client=client,  # type: ignore[arg-type]
            steam_client=steam_client,
        )

    assert "/matches/1" not in client.requested
    assert snapshot["matches"][0]["players"][0]["personaname"] == "Old nickname"
    assert snapshot["player_names"] == {
        "1001": "Previously fetched",
        "243513067": "New & current",
    }


def test_collector_refreshes_unique_rank_tiers_in_complete_matches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Only the accounts from the matches, so the request list below is exact.
    monkeypatch.setattr("collector.ROSTER_ADDITIONS", ())
    output = tmp_path / "league.json"
    old_match = make_match(1)
    recent_match = make_match(2)
    for match in (old_match, recent_match):
        match["players"][-1]["account_id"] = None
    incomplete_match = make_match(3)
    incomplete_match["players"] = [{**incomplete_match["players"][0], "account_id": 99}]
    write_snapshot(
        output,
        {
            "league_id": 19224,
            "matches": [normalise_match(old_match, 19224)],
            "opendota_rank_tiers": {
                "99": 21,
                "1000": 50,
                "1001": 42,
                "1002": 80,
                "1004": 77,
                "1006": "43",
            },
        },
    )
    failure = LeagueCollectionError("OpenDota server error 503")
    client = FakeClient(
        {
            "/leagues/19224": {"name": "Test League"},
            "/leagues/19224/matchIds": [1, 2, 3],
            "/matches/2": recent_match,
            "/matches/3": incomplete_match,
            "/players/1000": {"rank_tier": 75},
            "/players/1001": {"rank_tier": 0},
            "/players/1002": failure,
            "/players/1003": {"rank_tier": 10},
            "/players/1004": {"rank_tier": "54"},
            "/players/1004/ratings": [
                {"time": "2026-01-01T00:00:00Z", "rank_tier": 61},
                {"time": 1_700_000_000, "rank_tier": 34},
                {"time": "2026-02-01T00:00:00Z", "rank_tier": 81},
                {"time": "invalid", "rank_tier": 75},
            ],
            "/players/1005": {"rank_tier": True, "computed_mmr": 54},
            "/players/1005/ratings": {"rank_tier": 70},
            "/players/1006": failure,
            "/players/1006/ratings": failure,
            "/players/1007/ratings": [{"time": 1_800_000_000, "rank_tier": 35}],
            "/players/1008": None,
            "/players/1008/ratings": [],
        }
    )

    snapshot = collect_league_data(
        league_id=19224, output_path=output, refresh_recent=2, client=client,  # type: ignore[arg-type]
    )

    assert snapshot["opendota_rank_tiers"] == {
        "1000": 75,
        "1001": 42,
        "1002": 80,
        "1003": 10,
        "1004": 61,
        "1007": 35,
    }
    assert [path for path in client.requested if path.startswith("/players/")] == [
        *(f"/players/{account_id}" for account_id in range(1000, 1009)),
        *(f"/players/{account_id}/ratings" for account_id in range(1004, 1009)),
    ]


def test_opendota_client_caps_paid_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    requests: list[httpx.Request] = []

    def profile(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if "Authorization" not in request.headers:
            return httpx.Response(429, json={"error": "daily API limit exceeded"})
        return httpx.Response(503)

    monkeypatch.setattr("collector.time.sleep", lambda _: None)
    with OpenDotaLeagueClient(
        api_key="test-key", max_paid_calls=1, transport=httpx.MockTransport(profile)
    ) as client:
        with pytest.raises(LeagueCollectionError, match="paid-call safety limit reached"):
            client.get_json("/players/1000")

        assert client.free_exhausted
        assert client.paid_calls == 1
        assert [request.headers.get("Authorization") for request in requests] == [
            None,
            "Bearer test-key",
        ]


def test_classify_matches_applies_season_start_and_core_roster() -> None:
    from collector import CORE_ROSTER_SEED_END, SEASON_START, classify_matches

    def at(match_id: int, start_time: int, account_ids: list[int]) -> dict[str, Any]:
        match = normalise_match(make_match(match_id), 19224)
        match["start_time"] = start_time
        for player, account_id in zip(match["players"], account_ids, strict=True):
            player["account_id"] = account_id
        return match

    old_only = list(range(1, 11))
    seed = [1, *range(11, 20)]
    counted, excluded, core, neighbour = classify_matches(
        [
            at(1, SEASON_START - 1, old_only),
            at(2, SEASON_START, seed),
            at(3, CORE_ROSTER_SEED_END + 10, list(range(30, 40))),  # nobody from the core
            at(4, CORE_ROSTER_SEED_END + 20, [11, *range(40, 49)]),  # one core player
            at(5, CORE_ROSTER_SEED_END + 30, [40, *range(50, 59)]),  # core via match 4
        ]
    )

    assert [match["match_id"] for match in counted] == [2, 4, 5]
    assert [(match["match_id"], match["exclusion_reason"]) for match in excluded] == [
        (1, "before_season"),
        (3, "no_core_player"),
    ]
    assert 1 in core and 40 in core and 30 not in core
    assert neighbour == list(range(2, 11))


def test_roster_additions_are_core_and_collected_without_matches() -> None:
    from collector import ROSTER_ADDITIONS, _known_account_ids, classify_matches

    assert set(ROSTER_ADDITIONS) <= set(_known_account_ids([]))
    _, _, core, _ = classify_matches([])
    assert set(ROSTER_ADDITIONS) <= set(core)


def test_inactive_players_are_read_from_the_marked_file(tmp_path: Path) -> None:
    from collector import load_inactive_players

    path = tmp_path / "inactive_players.json"
    assert load_inactive_players(path) == []
    path.write_text('{"1007302804": "note", "12": "", "x": "ignored", "0": "ignored"}', encoding="utf-8")
    assert load_inactive_players(path) == [12, 1007302804]
    path.write_text("[12]", encoding="utf-8")
    with pytest.raises(LeagueCollectionError):
        load_inactive_players(path)


def test_incremental_run_fetches_only_new_matches_and_reuses_ranks(tmp_path: Path) -> None:
    output = tmp_path / "league.json"
    write_snapshot(
        output,
        {
            "league_id": 19224,
            "matches": [normalise_match(make_match(1), 19224)],
            "opendota_rank_tiers": {"1000": 55, "1001": 999, "1002": 80},
            "opendota_leaderboard_ranks": {"1000": 12, "1002": 302},
        },
    )
    client = FakeClient(
        {
            "/leagues/19224": {"name": "Test League"},
            "/leagues/19224/matchIds": [1, 2],
            "/matches/2": make_match(2),
        }
    )

    snapshot = collect_league_data(
        league_id=19224,
        output_path=output,
        refresh_recent=0,
        client=client,  # type: ignore[arg-type]
        incremental=True,
    )

    assert client.requested == ["/leagues/19224", "/leagues/19224/matchIds", "/matches/2"]
    assert [match["match_id"] for match in snapshot["matches"]] == [1, 2]
    assert snapshot["opendota_rank_tiers"] == {"1000": 55, "1002": 80}
    assert snapshot["opendota_leaderboard_ranks"] == {"1002": 302}


def test_keeps_leaderboard_places_only_for_immortal_accounts() -> None:
    failure = LeagueCollectionError("OpenDota server error 503")
    client = FakeClient({
        "/players/1": {"rank_tier": 80, "leaderboard_rank": 302},
        "/players/2": {"rank_tier": 75, "leaderboard_rank": 4808},
        "/players/3": {"rank_tier": 80, "leaderboard_rank": None},
        "/players/4": failure,
        "/players/5": {"rank_tier": 80, "leaderboard_rank": "9"},
    })

    tiers, places = _refresh_opendota_rank_tiers(
        [1, 2, 3, 4, 5], {"4": 80}, client, {"3": 50, "4": 4119}  # type: ignore[arg-type]
    )

    assert tiers == {"1": 80, "2": 75, "3": 80, "4": 80, "5": 80}
    assert places == {"1": 302, "4": 4119}


def test_stratz_medals_are_stored_beside_opendota_and_kept_when_stratz_fails() -> None:
    match = normalise_match(make_match(1), 19224)
    accounts = [str(player["account_id"]) for player in match["players"] if player["account_id"]]
    payload = {"matches": [match], "opendota_rank_tiers": {accounts[0]: 72, accounts[1]: 80}, "opendota_leaderboard_ranks": {}}
    ranks = {accounts[0]: {"rank_tier": 65}, accounts[1]: {"rank_tier": 80}, accounts[2]: {"rank_tier": 99}, "1": {"rank_tier": 80}}
    assert _apply_stratz_ranks(payload, ranks, {}) == 1
    assert payload["stratz_rank_tiers"] == {accounts[0]: 65, accounts[1]: 80}
    assert payload["opendota_leaderboard_ranks"] == {}
    _apply_stratz_ranks(payload, None, {accounts[2]: 54, "1": 30})
    assert payload["stratz_rank_tiers"] == {accounts[2]: 54}


SEASON = SEASON_START + 86_400


def test_steam_and_opendota_lists_are_merged_and_their_differences_recorded(tmp_path: Path) -> None:
    client = FakeClient({
        "/leagues/19224": {"name": "Test League"},
        "/leagues/19224/matchIds": [1, 2],
        "/matches/1": make_match(1),
        "/matches/2": make_match(2),
        "/matches/3": make_match(3),
    })
    payload = collect_league_data(league_id=19224, output_path=tmp_path / "league.json", client=client,  # type: ignore[arg-type]
                                  steam_ids={2: SEASON, 3: SEASON, 4: SEASON - 86_400 * 30})
    # Match 4 is from before the season and only Steam lists it: recorded, never asked for.
    assert [match["match_id"] for match in payload["matches"]] == [1, 2, 3]
    assert "/matches/4" not in client.requested
    assert payload["metadata"]["match_id_sources"] == {"steam": 3, "opendota": 2, "only_steam": [3, 4], "only_opendota": [1]}


def test_an_opendota_outage_keeps_the_stored_league_and_matches(tmp_path: Path) -> None:
    output = tmp_path / "league.json"
    write_snapshot(output, {"league_id": 19224, "league": {"name": "Stored", "tier": "excluded", "banner": ""},
                            "matches": [normalise_match(make_match(1), 19224)]})
    down = LeagueCollectionError("OpenDota server error 522 for /leagues/19224")
    client = FakeClient({"/leagues/19224": down, "/leagues/19224/matchIds": down})

    payload = collect_league_data(league_id=19224, output_path=output, refresh_recent=0, client=client)  # type: ignore[arg-type]

    assert [match["match_id"] for match in payload["matches"]] == [1]
    assert payload["league"]["name"] == "Stored"
    assert payload["metadata"]["match_id_sources"] == {"steam": None, "opendota": None}


def test_a_short_list_never_drops_a_stored_match(tmp_path: Path) -> None:
    output = tmp_path / "league.json"
    write_snapshot(output, {"league_id": 19224, "matches": [normalise_match(make_match(1), 19224)]})
    client = FakeClient({"/leagues/19224": {}, "/leagues/19224/matchIds": [], "/matches/2": make_match(2)})

    payload = collect_league_data(league_id=19224, output_path=output, refresh_recent=0, client=client,  # type: ignore[arg-type]
                                  steam_ids={2: SEASON})
    assert [match["match_id"] for match in payload["matches"]] == [1, 2]


def test_with_no_list_and_nothing_stored_the_run_fails(tmp_path: Path) -> None:
    down = LeagueCollectionError("OpenDota server error 522")
    client = FakeClient({"/leagues/19224": down, "/leagues/19224/matchIds": down})
    with pytest.raises(LeagueCollectionError):
        collect_league_data(league_id=19224, output_path=tmp_path / "league.json", client=client)  # type: ignore[arg-type]


def test_opendota_server_errors_wait_5_15_and_45_seconds(monkeypatch: pytest.MonkeyPatch) -> None:
    answers = iter([httpx.Response(522), httpx.Response(522), httpx.Response(502), httpx.Response(200, json={"ok": 1})])
    pauses: list[float] = []
    monkeypatch.setattr("collector.time.sleep", pauses.append)
    client = OpenDotaLeagueClient(max_paid_calls=0)
    client._client = httpx.Client(base_url="https://api.opendota.com/api",
                                  transport=httpx.MockTransport(lambda request: next(answers)))
    assert client.get_json("/leagues/19224") == {"ok": 1}
    assert [int(pause) for pause in pauses] == [5, 15, 45]


def test_opendota_client_sends_only_parse_requests_with_the_key_and_bills_them_as_ten_calls() -> None:
    requests: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"job": {"jobId": 1}} if request.method == "POST" else {"match_id": 5})

    with OpenDotaLeagueClient(api_key="test-key", max_paid_calls=25, paid_parse=True,
                              transport=httpx.MockTransport(answer)) as client:
        client.get_json("/matches/5")
        client.request_parse(5)
        client.request_parse(6)
        assert client.paid_calls == 20
        with pytest.raises(PaidLimitError, match="paid-call safety limit reached"):
            client.request_parse(7)

    assert [(request.method, request.headers.get("Authorization")) for request in requests] == [
        ("GET", None), ("POST", "Bearer test-key"), ("POST", "Bearer test-key"),
    ]


def test_opendota_client_without_a_key_sends_parse_requests_anonymously() -> None:
    requests: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"job": {"jobId": 1}})

    with OpenDotaLeagueClient(max_paid_calls=0, paid_parse=True, transport=httpx.MockTransport(answer)) as client:
        client.request_parse(5)
    assert requests[0].headers.get("Authorization") is None
