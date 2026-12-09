"""全服出装: builds from public 迷乱奇境 runs won on the top difficulty, kept apart from the roster's board in
site/rpg/data/public. Run hourly by .github/workflows/rpg-public.yml.

Sources, cheapest first (checked 2026-12-10):
- Steam (free, about 100k calls a day) finds the runs. GetMatchHistoryBySequenceNum gives 100 consecutive public
  matches per call, about half of them this mode, with heroes, the result (custom_game.winner), leavers and account
  IDs; GetMatchHistory gives a player's recent games. Neither has the difficulty, the replay summary's numbers or the
  replay salt, and GetMatchDetails answers 500.
- OpenDota gives the replay URL after a parse request: 11 calls per run (the request costs 10) of an anonymous quota
  of about 3000 a day and 60 a minute per IP address, so only chosen runs are requested, one every PARSE_GAP seconds.
- STRATZ is not used: whether it has the replay salt of new public runs is not checked yet (no token at hand).
The replay itself comes from Valve and is read by rpg_replay.py; only the summary's build fields are kept.

The difficulty is only in the replay. Steam's fields do not differ by difficulty (checked on 24 of our won runs), but
players stay on the difficulty they cleared: after a roster player cleared level 2, 413 of their next 484 runs were
level 2. So the players of every top-difficulty run found are tracked, and their new runs (Steam, free) are preferred
over random ones: in a random sample of 12 won public runs on 2026-12-10, 3 were level 2.

Account IDs are used only to follow players. They stay in the state file (an Actions cache), never in site/.
"""

from __future__ import annotations

import argparse
import os
import random
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterable

import httpx
from dotenv import load_dotenv

from collector import LeagueCollectionError, OpenDotaLeagueClient
from match_details import _iso, _read, _write
from rpg import GAME_MODE, LOBBY_TYPE, _download
from rpg_replay import REPLAY_ERRORS, extract_run
from rpg_stats import _loadout, hero_ids, run_heroes, scores

STEAM = "https://api.steampowered.com/IDOTA2Match_570"
DATA_DIR = Path("site/rpg/data")
PUBLIC = "public"
STATE = Path("replays/rpg-public/state.json")
CONSTANTS = Path("site/data/constants.json")
# The top difficulty (ascension_level, 0-based: 2 is 宫廷小丑, the third). Only won runs on it are kept.
TOP_LEVEL = 2
# The newest runs kept; older ones leave the window.
WINDOW = 1000
# Builds a hero should have in the window before its runs stop being preferred.
HERO_TARGET = 60
# Runs older than this are not requested (and seen IDs are forgotten a day later).
MAX_AGE = timedelta(days=2)
# Tracked players not seen on the top difficulty for this long are dropped; the newest MAX_TRACKED are kept.
TRACK_FOR = timedelta(days=3)
MAX_TRACKED = 400
# Steam account_id of a player who hides their match data.
ANONYMOUS = 4294967295
# Seconds between parse requests (10 calls each, 60 calls a minute) and before the replay URLs are read.
PARSE_GAP = 11
URL_WAIT = 20
# Sequence numbers back from the newest match that random samples come from: about 3 to 20 hours.
RANDOM_BACK = (200_000, 1_700_000)


class SteamError(RuntimeError):
    pass


def steam_get(http: httpx.Client, key: str, method: str, **params: Any) -> dict[str, Any]:
    try:
        response = http.get(f"{STEAM}/{method}/v1/", params={"key": key, **params})
        response.raise_for_status()
        result = response.json()["result"]
    except (httpx.HTTPError, ValueError, KeyError) as error:
        raise SteamError(f"{method} failed ({type(error).__name__})") from error
    if not isinstance(result, dict):
        raise SteamError(f"{method} returned no result")
    return result


def latest_seq(http: httpx.Client, key: str) -> int:
    matches = steam_get(http, key, "GetMatchHistory", game_mode=GAME_MODE, matches_requested=1).get("matches") or []
    if not matches:
        raise SteamError("GetMatchHistory listed no match")
    return int(matches[0]["match_seq_num"])


def by_seq(http: httpx.Client, key: str, seq: int, count: int = 100) -> list[dict[str, Any]]:
    return steam_get(http, key, "GetMatchHistoryBySequenceNum", start_at_match_seq_num=seq,
                     matches_requested=count).get("matches") or []


def player_history(http: httpx.Client, key: str, account: int, count: int = 10) -> list[dict[str, Any]]:
    return steam_get(http, key, "GetMatchHistory", account_id=account, game_mode=GAME_MODE,
                     matches_requested=count).get("matches") or []


def candidate(match: dict[str, Any], now: datetime) -> dict[str, Any] | None:
    """A won, complete 4-player run of this mode without leavers, as {match_id, start_time, heroes, accounts}."""
    players = sorted(match.get("players") or [], key=lambda player: player.get("player_slot", 0))
    if (match.get("game_mode") != GAME_MODE or match.get("lobby_type") != LOBBY_TYPE
            or match.get("human_players") != 4 or len(players) != 4
            or (match.get("start_time") or 0) < (now - MAX_AGE).timestamp()
            or not all((player.get("custom_game") or {}).get("winner") is True for player in players)
            or any(player.get("leaver_status") for player in players)):
        return None
    return {"match_id": int(match["match_id"]), "start_time": int(match["start_time"]),
            "heroes": [int(player.get("hero_id") or 0) for player in players],
            "accounts": [None if player.get("account_id") in (None, ANONYMOUS) else int(player["account_id"])
                         for player in players]}


def find_candidates(*, http: httpx.Client, key: str, state: dict[str, Any], now: datetime, random_calls: int,
                    track_calls: int, rng: random.Random, sleep: Callable[[float], None] = time.sleep) -> list[dict[str, Any]]:
    """Runs to choose from: the tracked players' new runs (the longest-unchecked players first), then random samples
    of the match sequence. Matches already seen are skipped."""
    seen = state.setdefault("seen", {})
    checked = state.setdefault("checked", {})
    tracked = state.setdefault("tracked", {})
    found: dict[int, dict[str, Any]] = {}
    top = latest_seq(http, key)

    order = sorted(tracked, key=lambda account: checked.get(account, ""))[:track_calls]
    wanted: dict[int, int] = {}  # match_id -> seq of the tracked players' unseen recent runs
    for account in order:
        try:
            rows = player_history(http, key, int(account))
        except SteamError as error:
            print(f"Steam: history of a tracked player failed ({error})")
            continue
        checked[account] = _iso(now)
        for row in rows:
            if (str(row["match_id"]) not in seen and row.get("lobby_type") == LOBBY_TYPE
                    and (row.get("start_time") or 0) >= (now - MAX_AGE).timestamp()):
                wanted[int(row["match_id"])] = int(row["match_seq_num"])
        sleep(0.1)
    for match_id, seq in wanted.items():
        try:
            rows = by_seq(http, key, seq, 1)
        except SteamError as error:
            print(f"Steam: details of a tracked run failed ({error})")
            continue
        if rows and int(rows[0]["match_id"]) == match_id and (entry := candidate(rows[0], now)):
            found[match_id] = entry
        else:
            seen[str(match_id)] = _iso(now)  # lost or abandoned: never worth a look again
        sleep(0.1)

    for _ in range(random_calls):
        try:
            rows = by_seq(http, key, top - rng.randint(*RANDOM_BACK))
        except SteamError as error:
            print(f"Steam: a random sample failed ({error})")
            continue
        for row in rows:
            if str(row.get("match_id")) not in seen and (entry := candidate(row, now)):
                found.setdefault(entry["match_id"], entry)
        sleep(0.1)
    return list(found.values())


def choose(candidates: list[dict[str, Any]], *, tracked: dict[str, str], hero_counts: dict[int, int],
           budget: int) -> list[dict[str, Any]]:
    """The budget's worth of runs most likely to be on the top difficulty (tracked players in them), then the ones
    with the most heroes still short of HERO_TARGET builds, then the newest."""
    def need(entry: dict[str, Any]) -> float:
        return sum(max(0, HERO_TARGET - hero_counts.get(hero, 0)) for hero in entry["heroes"]) / HERO_TARGET

    def known(entry: dict[str, Any]) -> int:
        return sum(1 for account in entry["accounts"] if account is not None and str(account) in tracked)

    ranked = sorted(candidates, key=lambda entry: (-known(entry), -need(entry), -entry["start_time"]))
    picked: list[dict[str, Any]] = []
    counts = dict(hero_counts)
    for entry in ranked:
        if len(picked) >= budget:
            break
        picked.append(entry)
        for hero in entry["heroes"]:
            counts[hero] = counts.get(hero, 0) + 1
    return picked


def compact(entry: dict[str, Any], summary: dict[str, Any], heroes_by_unit: dict[str, int]) -> dict[str, Any]:
    """What the page keeps of a run: per player the hero, 最夯 score, titles, items and souvenirs (with their
    enchantments). No account IDs."""
    team = {str(slot): {"hero_id": hero} for slot, hero in enumerate(entry["heroes"])}
    heroes = run_heroes({"players": team, "summary": summary}, heroes_by_unit)
    ranked = scores(summary)
    titles: dict[str, list[str]] = {}
    for accolade in summary.get("accolade_list") or []:
        titles.setdefault(str(accolade.get("player_id")), []).append(accolade["accolade"])
    players = []
    for player_id, player in sorted(summary.get("player_list", {}).items(), key=lambda pair: int(pair[0])):
        items = sorted(player.get("item_list") or [], key=lambda item: item.get("slot", 99))
        performance, score = ranked.get(player_id, (0, 0))
        players.append({"h": heroes.get(player_id), "score": score, "perf": performance,
                        "titles": titles.get(player_id, []),
                        "items": [_loadout(item) for item in items if not item.get("souvenir")],
                        "souv": [_loadout(item) for item in items if item.get("souvenir")]})
    return {"m": entry["match_id"], "t": entry["start_time"], "lvl": summary.get("ascension_level"), "players": players}


def replay_url(client: Any, match_id: int, error_type: type[Exception]) -> str | None:
    try:
        raw = client.get_json(f"/matches/{match_id}")
    except error_type as error:
        print(f"OpenDota: match {match_id} failed ({error})")
        return None
    return raw.get("replay_url") if isinstance(raw, dict) else None


def request_urls(client: Any, picked: list[dict[str, Any]], *, error_type: type[Exception],
                 sleep: Callable[[float], None] = time.sleep) -> tuple[dict[int, str], list[int]]:
    """Replay URL per run that got one: a parse request each, PARSE_GAP apart, then one look at each match. Also the
    runs asked for whose URL has not arrived yet."""
    asked = []
    for index, entry in enumerate(picked):
        if index:
            sleep(PARSE_GAP)
        try:
            client.request_parse(entry["match_id"])
            asked.append(entry["match_id"])
        except error_type as error:
            print(f"OpenDota: parse request for {entry['match_id']} failed ({error})")
            if getattr(client, "free_exhausted", False):
                break
    if asked:
        sleep(URL_WAIT)
    urls = {match_id: url for match_id in asked if (url := replay_url(client, match_id, error_type))}
    return urls, [match_id for match_id in asked if match_id not in urls]


def window_runs(data_dir: Path) -> list[dict[str, Any]]:
    runs = [_read(path) for path in (data_dir / PUBLIC / "runs").glob("*.json")]
    return sorted((run for run in runs if run.get("m")), key=lambda run: (-run["t"], -run["m"]))


def hero_counts(runs: Iterable[dict[str, Any]]) -> dict[int, int]:
    counts: dict[int, int] = {}
    for run in runs:
        for player in run["players"]:
            counts[player["h"]] = counts.get(player["h"], 0) + 1
    return counts


def track(state: dict[str, Any], accounts: Iterable[int | None], now: datetime) -> None:
    for account in accounts:
        if account is not None:
            state.setdefault("tracked", {})[str(account)] = _iso(now)


def prune(state: dict[str, Any], now: datetime) -> None:
    tracked = {account: when for account, when in state.get("tracked", {}).items()
               if now - datetime.fromisoformat(when) < TRACK_FOR}
    state["tracked"] = dict(sorted(tracked.items(), key=lambda pair: pair[1], reverse=True)[:MAX_TRACKED])
    state["checked"] = {account: when for account, when in state.get("checked", {}).items() if account in state["tracked"]}
    state["seen"] = {match_id: when for match_id, when in state.get("seen", {}).items()
                     if now - datetime.fromisoformat(when) < MAX_AGE + timedelta(days=1)}


def build_pages(data_dir: Path, now: datetime) -> dict[str, int]:
    """Keep the newest WINDOW runs and write index.json (the window and builds per hero) and heroes/{id}.json (each
    hero's builds, newest first). Files are rewritten only when something besides the time changed."""
    root = data_dir / PUBLIC
    runs = window_runs(data_dir)
    for run in runs[WINDOW:]:
        (root / "runs" / f"{run['m']}.json").unlink(missing_ok=True)
    runs = runs[:WINDOW]
    rows: dict[int, list[dict[str, Any]]] = {}
    for run in runs:
        for player in run["players"]:
            if player.get("h"):
                rows.setdefault(player["h"], []).append({"m": run["m"], "t": run["t"], **{key: value for key, value in player.items() if key != "h"}})
    for hero, hero_rows in rows.items():
        path = root / "heroes" / f"{hero}.json"
        payload = {"hero": hero, "rows": hero_rows}
        if _read(path) != payload:
            _write(path, payload)
    for path in (root / "heroes").glob("*.json"):
        if int(path.stem) not in rows:
            path.unlink()
    index = {"schema_version": 1, "generated_at_utc": _iso(now), "level": TOP_LEVEL, "window": WINDOW,
             "runs": len(runs), "first": runs[-1]["t"] if runs else None, "last": runs[0]["t"] if runs else None,
             "heroes": {str(hero): len(hero_rows) for hero, hero_rows in sorted(rows.items())}}
    before = _read(root / "index.json")
    if {**before, "generated_at_utc": None} != {**index, "generated_at_utc": None}:
        _write(root / "index.json", index)
    return {"runs": len(runs), "heroes": len(rows)}


def collect(*, data_dir: Path, state_path: Path, http: httpx.Client, key: str, client: Any, now: datetime,
            budget: int, random_calls: int, track_calls: int, rng: random.Random, constants: dict[str, Any],
            error_type: type[Exception] = LeagueCollectionError,
            sleep: Callable[[float], None] = time.sleep) -> dict[str, int]:
    state = _read(state_path)
    prune(state, now)
    runs = window_runs(data_dir)
    in_window = {str(run["m"]) for run in runs}
    for match_id in in_window:
        state.setdefault("seen", {}).setdefault(match_id, _iso(now))
    candidates = find_candidates(http=http, key=key, state=state, now=now, random_calls=random_calls,
                                 track_calls=track_calls, rng=rng, sleep=sleep)
    picked = choose(candidates, tracked=state.get("tracked", {}), hero_counts=hero_counts(runs[:WINDOW]), budget=budget)
    for entry in picked:
        state["seen"][str(entry["match_id"])] = _iso(now)
    # Runs asked for in the last run whose URL had not arrived: one more look each (1 call), then they are dropped.
    late = [entry for entry in state.pop("pending", {}).values()
            if entry["start_time"] >= (now - MAX_AGE).timestamp()]
    urls = {entry["match_id"]: url for entry in late if (url := replay_url(client, entry["match_id"], error_type))}
    fresh, waiting = request_urls(client, picked, error_type=error_type, sleep=sleep)
    urls.update(fresh)
    by_id = {entry["match_id"]: entry for entry in [*late, *picked]}
    state["pending"] = {str(match_id): by_id[match_id] for match_id in waiting}
    heroes_by_unit = hero_ids(constants)
    kept = other = failed = 0
    with tempfile.TemporaryDirectory() as folder:
        for entry in [*late, *picked]:
            url = urls.get(entry["match_id"])
            if not url:
                continue
            path = None
            try:
                path = _download(http, url, Path(folder), entry["match_id"])
                summary = extract_run(path)["summary"]
            except (httpx.HTTPError, OSError, *REPLAY_ERRORS) as error:
                failed += 1
                print(f"Replay {entry['match_id']}: {type(error).__name__}: {error}")
                continue
            finally:
                if path is not None:
                    path.unlink(missing_ok=True)
            if not summary or not summary.get("won_game") or summary.get("ascension_level") != TOP_LEVEL:
                other += 1
                continue
            _write(data_dir / PUBLIC / "runs" / f"{entry['match_id']}.json", compact(entry, summary, heroes_by_unit))
            track(state, entry["accounts"], now)
            kept += 1
    prune(state, now)
    _write(state_path, state)
    pages = build_pages(data_dir, now)
    return {"candidates": len(candidates), "picked": len(picked), "late": len(late), "urls": len(urls), "kept": kept,
            "other_level_or_lost": other, "failed": failed, "waiting": len(state["pending"]),
            "tracked": len(state["tracked"]), **pages}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Collect top-difficulty public 迷乱奇境 builds")
    parser.add_argument("--data-dir", type=Path, default=DATA_DIR)
    parser.add_argument("--state", type=Path, default=STATE)
    parser.add_argument("--budget", type=int, default=10, help="runs to request from OpenDota (11 calls each)")
    parser.add_argument("--random-calls", type=int, default=5, help="random Steam sequence samples (100 matches each)")
    parser.add_argument("--track-calls", type=int, default=200, help="tracked players whose Steam history is read")
    args = parser.parse_args(argv)
    load_dotenv()
    key = os.getenv("STEAM_API_KEY")
    if not key:
        print("全服出装: STEAM_API_KEY is missing; nothing to do")
        return 0
    now = datetime.now(UTC)
    with (
        httpx.Client(timeout=120.0, follow_redirects=True, headers={"User-Agent": "ustc-dota2-hall-of-fame/1.0"}) as http,
        # Anonymous calls only: no paid fallback for this page.
        OpenDotaLeagueClient(max_paid_calls=0) as client,
    ):
        result = collect(data_dir=args.data_dir, state_path=args.state, http=http, key=key, client=client, now=now,
                         budget=args.budget, random_calls=args.random_calls, track_calls=args.track_calls,
                         rng=random.Random(), constants=_read(CONSTANTS))
    print("全服出装: " + ", ".join(f"{name} {value}" for name, value in result.items()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
