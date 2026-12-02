import json
import re
from datetime import UTC, datetime
from pathlib import Path

import httpx

from hero_builds import full_weeks, refresh_hero_builds

NOW = datetime(2026, 12, 2, 12, tzinfo=UTC)
CONSTANTS = {
    "items": {"blink": {"id": 1, "major": True, "cost": 2250}, "branches": {"id": 16, "cost": 50}},
    "abilities": {"5028": {"name": "Blade Fury", "img": ""}},
    "talents": {"8": [{"id": 628, "tier": 1, "text": "R"}, {"id": 7021, "tier": 1, "text": "L"},
                      {"id": 1787, "tier": 2, "text": "new"}, {"id": 915, "tier": 2, "text": "old"}]},
}


def setup(tmp_path: Path) -> None:
    (tmp_path / "constants.json").write_text(json.dumps(CONSTANTS), encoding="utf-8")
    match = {"match_id": 1, "players": [{"slot": 0, "hero": 8, "pos": 2, "built": {"blink": 900, "branches": 10}}]}
    (tmp_path / "matches.json").write_text(json.dumps({"matches": [match]}), encoding="utf-8")
    # The replay parse corrected this player to position 1.
    (tmp_path / "positions.json").write_text(json.dumps({"1": {"0": {"pos": 1, "source": "replay"}}}), encoding="utf-8")


def stratz(calls: list, fail: bool = False) -> httpx.Client:
    rows = {
        "f": [{"itemId": 1, "instance": 0, "time": 14, "matchCount": 30, "winCount": 18},
              {"itemId": 1, "instance": 0, "time": 20, "matchCount": 10, "winCount": 4},
              {"itemId": 1, "instance": 1, "time": 30, "matchCount": 5, "winCount": 5},
              {"itemId": 16, "instance": 0, "time": 0, "matchCount": 90, "winCount": 45}],
        "t": [{"abilityId": 628, "matchCount": 10, "winCount": 6}, {"abilityId": 7021, "matchCount": 70, "winCount": 35},
              {"abilityId": 915, "matchCount": 40, "winCount": 20}, {"abilityId": 730, "matchCount": 99, "winCount": 50}],
        "n": [{"abilityId": 5028, "level": 1, "matchCount": 80, "winCount": 40}, {"abilityId": 0, "level": 16, "matchCount": 25, "winCount": 12},
              {"abilityId": 0, "level": 18, "matchCount": 5, "winCount": 2}],
    }

    def handle(request: httpx.Request) -> httpx.Response:
        query = json.loads(request.content)["query"]
        calls.append(query)
        if fail:
            return httpx.Response(500)
        aliases = re.findall(r"(\w+): (?:itemFullPurchase|talent|abilityMinLevel)\(", query)
        return httpx.Response(200, json={"data": {"heroStats": {alias: rows[alias[0]] for alias in aliases}}})
    return httpx.Client(transport=httpx.MockTransport(handle))


class OpenDota:
    def __init__(self, fail: bool = False):
        self.fail = fail
        self.paths: list[str] = []

    def get_json(self, path: str):
        self.paths.append(path)
        if self.fail:
            raise RuntimeError("down")
        return [{"hero_id": 8, "item": "blink", "time": 900, "games": "7", "wins": "3"},
                {"hero_id": 8, "item": "blink", "time": 600, "games": "2", "wins": "2"},
                {"hero_id": 99, "item": "blink", "time": 600, "games": "5", "wins": "1"}]


def read(tmp_path: Path) -> dict:
    return json.loads((tmp_path / "hero-builds.json").read_text(encoding="utf-8"))


def test_weeks_are_the_last_two_finished_stratz_weeks() -> None:
    # 2026-12-02 is a Wednesday; the current week started Thursday 2026-11-26.
    assert full_weeks(NOW) == [1795046400 - 604800, 1795046400]


def test_combines_stratz_builds_and_opendota_timings_for_league_heroes(tmp_path: Path) -> None:
    setup(tmp_path)
    calls: list = []
    opendota = OpenDota()
    assert refresh_hero_builds(data_dir=tmp_path, stratz=stratz(calls), opendota=opendota, now=NOW) == {"stratz": True, "opendota": True}
    stored = read(tmp_path)
    assert len(calls) == 1 and "POSITION_1" in calls[0] and "matchLimit: 10" in calls[0]
    # Two weeks of identical rows: first copies only, mean minute weighted by games, major items only.
    build = stored["stratz"]["8"]["1"]
    assert build["matches"] == 160
    assert build["items"] == {"blink": [80, 15.5, 44]}
    # 1787 is unknown to STRATZ and the hero's only such talent, so it takes the ability-0 rows, without wins.
    assert build["talents"] == {"628": [20, 12], "7021": [140, 70], "1787": [60, None], "915": [80, 40]}
    assert build["skills"] == {"5028": [[1, 160]]}
    assert stored["weeks"] == [2967, 2968]
    # Only items costing 1400 or more that league players built are asked for, and only league heroes kept.
    assert opendota.paths == ["/scenarios/itemTimings?item=blink"]
    assert stored["opendota"] == {"8": {"blink": [[600, 2, 2], [900, 7, 3]]}}


def test_each_failed_source_keeps_its_previous_part(tmp_path: Path) -> None:
    setup(tmp_path)
    refresh_hero_builds(data_dir=tmp_path, stratz=stratz([]), opendota=OpenDota(), now=NOW)
    before = read(tmp_path)
    result = refresh_hero_builds(data_dir=tmp_path, stratz=stratz([], fail=True), opendota=OpenDota(fail=True),
                                 now=datetime(2026, 12, 3, tzinfo=UTC), error_type=RuntimeError)
    assert result == {"stratz": False, "opendota": False}
    assert read(tmp_path) == before
