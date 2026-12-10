import httpx
import pytest

from steam_api import SteamError, league_match_ids, steam_get


def test_a_522_or_a_dropped_connection_is_tried_again_after_5_15_and_45_seconds() -> None:
    answers = iter([httpx.Response(522), httpx.ConnectError("reset"), httpx.Response(503),
                    httpx.Response(200, json={"result": {"matches": []}})])

    def handle(request: httpx.Request) -> httpx.Response:
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return answer

    pauses = []
    with httpx.Client(transport=httpx.MockTransport(handle)) as http:
        assert steam_get(http, "k", "GetMatchHistory", pause=pauses.append) == {"matches": []}
    assert pauses == [5, 15, 45]


def test_a_server_that_stays_down_ends_in_a_steam_error() -> None:
    with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(522))) as http:
        with pytest.raises(SteamError):
            steam_get(http, "k", "GetMatchHistory", pause=lambda seconds: None)


def test_a_league_s_matches_are_read_page_by_page() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        assert request.url.params["league_id"] == "7"
        start = int(request.url.params.get("start_at_match_id", 10**9))
        page = [match_id for match_id in (250, 200, 150, 100) if match_id <= start][:2]
        remaining = len([match_id for match_id in (250, 200, 150, 100) if match_id <= start]) - len(page)
        return httpx.Response(200, json={"result": {"matches": [{"match_id": match_id, "start_time": match_id * 10}
                                                                for match_id in page],
                                                    "results_remaining": remaining}})

    with httpx.Client(transport=httpx.MockTransport(handle)) as http:
        assert league_match_ids(http, "k", 7, pause=lambda seconds: None) == {100: 1000, 150: 1500, 200: 2000, 250: 2500}
