"""全服出装: builds from public 迷乱奇境 runs won on the top difficulty, kept apart from the roster's board in
site/rpg/data/public. Run every 2 hours by .github/workflows/rpg-public.yml (about 100 runs requested a day).

Sources, cheapest first (checked 2026-12-10):
- Steam (free, about 100k calls a day) finds the runs. GetMatchHistoryBySequenceNum gives 100 consecutive public
  matches per call, about half of them this mode, with heroes, the result (custom_game.winner), leavers and account
  IDs; GetMatchHistory gives a player's recent games. Neither has the difficulty, the replay summary's numbers or the
  replay salt, and GetMatchDetails answers 500.
- OpenDota gives the replay URL after a parse request: 11 calls per run (the request costs 10), so only chosen runs
  are requested, one every PARSE_GAP seconds. Since 2026-12-16 OpenDota refuses anonymous parse requests for event
  matches ("api key required to parse event matches"), so the request uses the paid key, capped at the budget's
  worth; the match lookups stay anonymous (about 3000 a day and 60 a minute per IP address).
- STRATZ is not used: whether it has the replay salt of new public runs is not checked yet (no token at hand).
The replay itself comes from Valve and is read by rpg_replay.py; only the summary's build fields are kept.

--backfill (not in use: the window fills from the regular runs) fills the window once with OpenDota's paid key (.github/workflows/rpg-public-backfill.yml): paid calls
have no daily limit and 3000 a minute, but a parse request still costs 10 (checked 2026-12-10), so a run costs 11
calls either way. It looks back a week instead of two days, reads more of each tracked player's history, downloads
in parallel and stops at a cap of billed calls.

The difficulty is only in the replay. Steam's fields do not differ by difficulty (checked on 24 of our won runs), but
players stay on the difficulty they cleared: after a roster player cleared level 2, 413 of their next 484 runs were
level 2. So the players of every top-difficulty run found are tracked, and their new runs (Steam, free) are preferred
over random ones: in a random sample of 12 won public runs on 2026-12-10, 3 were level 2. A new top difficulty is
opened by clearing the one below, so the players of runs won one level lower are tracked too.

Account IDs are used only to follow players. They stay in the state file (an Actions cache), never in site/.
"""

from __future__ import annotations

import argparse
import os
import random
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterable

import httpx
from dotenv import load_dotenv

from collector import LeagueCollectionError, OpenDotaLeagueClient, PaidLimitError
from match_details import _iso, _read, _write
from rpg import GAME_MODE, LOBBY_TYPE, _download
from rpg_replay import REPLAY_ERRORS, extract_run
from rpg_stats import _loadout, hero_ids, run_heroes, scores
from steam_api import SteamError, steam_get

DATA_DIR = Path("site/rpg/data")
PUBLIC = "public"
STATE = Path("replays/rpg-public/state.json")
CONSTANTS = Path("site/data/constants.json")
# The top difficulty (ascension_level, 0-based: 4 is the fifth, released 2026-12). Only won runs on it are kept;
# runs of another level leave the window when this changes.
TOP_LEVEL = 4
# The newest runs kept; older ones leave the window.
WINDOW = 500
# Builds a hero should have in the window before its runs stop being preferred.
HERO_TARGET = 15
# Tracked players not seen on the top difficulty for this long are dropped; the newest MAX_TRACKED are kept.
TRACK_FOR = timedelta(days=3)
MAX_TRACKED = 300
# Steam account_id of a player who hides their match data.
ANONYMOUS = 4294967295
# Seconds after the parse requests before the replay URLs are read.
URL_WAIT = 20
# OpenDota's billed calls: a parse request costs 10, a match 1.
PARSE_COST = 10


@dataclass(frozen=True)
class Mode:
    # Runs older than this are not requested (and seen IDs are forgotten a day later).
    max_age: timedelta = timedelta(days=2)
    # Recent runs read per tracked player, and how soon a player is read again.
    history: int = 10
    recheck: timedelta = timedelta(0)
    # Sequence numbers back from the newest match that random samples come from (about 1.9 million a day).
    random_back: tuple[int, int] = (200_000, 1_700_000)
    # Seconds between parse requests: 60 anonymous calls a minute, 3000 paid.
    parse_gap: float = 11
    # Replays downloaded at once.
    workers: int = 1


REGULAR = Mode()
# Valve keeps replays for about a week or more; older requests mostly fail and count as failed.
BACKFILL = Mode(max_age=timedelta(days=7), history=20, recheck=timedelta(minutes=30),
                random_back=(200_000, 12_500_000), parse_gap=0.25, workers=8)


def latest_seq(http: httpx.Client, key: str, pause: Callable[[float], None] = time.sleep) -> int:
    matches = steam_get(http, key, "GetMatchHistory", pause=pause, game_mode=GAME_MODE,
                        matches_requested=1).get("matches") or []
    if not matches or not matches[0].get("match_seq_num"):
        raise SteamError("GetMatchHistory listed no match")
    return int(matches[0]["match_seq_num"])


def by_seq(http: httpx.Client, key: str, seq: int, count: int = 100,
           pause: Callable[[float], None] = time.sleep) -> list[dict[str, Any]]:
    return steam_get(http, key, "GetMatchHistoryBySequenceNum", pause=pause, start_at_match_seq_num=seq,
                     matches_requested=count).get("matches") or []


def player_history(http: httpx.Client, key: str, account: int, count: int = 10,
                   pause: Callable[[float], None] = time.sleep) -> list[dict[str, Any]]:
    return steam_get(http, key, "GetMatchHistory", pause=pause, account_id=account, game_mode=GAME_MODE,
                     matches_requested=count).get("matches") or []


def candidate(match: dict[str, Any], now: datetime, max_age: timedelta = REGULAR.max_age) -> dict[str, Any] | None:
    """A won, complete 4-player run of this mode without leavers, as {match_id, start_time, heroes, accounts}."""
    players = sorted(match.get("players") or [], key=lambda player: player.get("player_slot", 0))
    if (match.get("game_mode") != GAME_MODE or match.get("lobby_type") != LOBBY_TYPE
            or match.get("human_players") != 4 or len(players) != 4
            or (match.get("start_time") or 0) < (now - max_age).timestamp()
            or not all((player.get("custom_game") or {}).get("winner") is True for player in players)
            or any(player.get("leaver_status") for player in players)):
        return None
    return {"match_id": int(match["match_id"]), "start_time": int(match["start_time"]),
            "heroes": [int(player.get("hero_id") or 0) for player in players],
            "accounts": [None if player.get("account_id") in (None, ANONYMOUS) else int(player["account_id"])
                         for player in players]}


def find_candidates(*, http: httpx.Client, key: str, state: dict[str, Any], now: datetime, random_calls: int,
                    track_calls: int, rng: random.Random, mode: Mode = REGULAR, lookups: int = 40,
                    sleep: Callable[[float], None] = time.sleep) -> list[dict[str, Any]]:
    """Runs to choose from: the tracked players' new runs (the longest-unchecked players first), then random samples
    of the match sequence. Matches already seen are skipped. A tracked run's result needs one sequence call of its
    own, so at most `lookups` are made, a second apart, newest first; the rest wait in the state for the next run."""
    oldest = (now - mode.max_age).timestamp()
    seen = state.setdefault("seen", {})
    checked = state.setdefault("checked", {})
    tracked = state.setdefault("tracked", {})
    found: dict[int, dict[str, Any]] = {}
    # Without the newest sequence number there is nothing to sample from; the tracked players still count.
    try:
        top: int | None = latest_seq(http, key, pause=sleep)
    except SteamError as error:
        print(f"Steam: the newest match failed ({error}); no random samples this run")
        top = None

    due = _iso(now - mode.recheck)
    order = sorted((account for account in tracked if checked.get(account, "") <= due),
                   key=lambda account: checked.get(account, ""))[:track_calls]
    # match_id -> seq of the tracked players' unseen recent runs, starting with those left from the last run
    wanted: dict[int, int] = {int(match_id): seq for match_id, seq in state.pop("wanted", {}).items()
                              if match_id not in seen}
    for account in order:
        try:
            rows = player_history(http, key, int(account), mode.history, pause=sleep)
        except SteamError as error:
            print(f"Steam: history of a tracked player failed ({error})")
            continue
        checked[account] = _iso(now)
        for row in rows:
            if (row.get("match_id") and row.get("match_seq_num") and str(row["match_id"]) not in seen
                    and row.get("lobby_type") == LOBBY_TYPE and (row.get("start_time") or 0) >= oldest):
                wanted[int(row["match_id"])] = int(row["match_seq_num"])
        sleep(0.1)
    ordered = sorted(wanted.items(), key=lambda pair: -pair[1])
    state["wanted"] = {str(match_id): seq for match_id, seq in ordered[lookups:lookups + 2000]}
    for match_id, seq in ordered[:lookups]:
        try:
            rows = by_seq(http, key, seq, 1, pause=sleep)
        except SteamError as error:
            print(f"Steam: details of a tracked run failed ({error})")
            continue
        if rows and int(rows[0].get("match_id") or 0) == match_id and (entry := candidate(rows[0], now, mode.max_age)):
            found[match_id] = entry
        else:
            seen[str(match_id)] = _iso(now)  # lost or abandoned: never worth a look again
        sleep(1)

    for _ in range(random_calls if top is not None else 0):
        try:
            rows = by_seq(http, key, top - rng.randint(*mode.random_back), pause=sleep)
        except SteamError as error:
            print(f"Steam: a random sample failed ({error})")
            continue
        for row in rows:
            if str(row.get("match_id")) not in seen and (entry := candidate(row, now, mode.max_age)):
                found.setdefault(entry["match_id"], entry)
        sleep(0.1)
    return list(found.values())


def choose(candidates: list[dict[str, Any]], *, tracked: dict[str, int], hero_counts: dict[int, int],
           budget: int) -> list[dict[str, Any]]:
    """The budget's worth of runs most likely to be on the top difficulty (tracked players in them, by the level
    they were seen clearing: 2 for the top one, 1 for the one below), then the ones with the most heroes still short
    of HERO_TARGET builds, then the newest."""
    def need(entry: dict[str, Any]) -> float:
        return sum(max(0, HERO_TARGET - hero_counts.get(hero, 0)) for hero in entry["heroes"]) / HERO_TARGET

    def known(entry: dict[str, Any]) -> int:
        return sum({TOP_LEVEL: 2, TOP_LEVEL - 1: 1}.get(tracked.get(str(account)), 0)
                   for account in entry["accounts"] if account is not None)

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


class Metered:
    """An OpenDota client that counts billed calls and refuses any past the cap."""

    def __init__(self, client: Any, cap: int, error_type: type[Exception] = LeagueCollectionError) -> None:
        self.client, self.cap, self.error_type, self.units = client, cap, error_type, 0

    @property
    def capped(self) -> bool:
        return self.units + PARSE_COST > self.cap

    def _spend(self, units: int) -> None:
        if self.units + units > self.cap:
            raise self.error_type(f"billed-call cap reached ({self.cap})")
        self.units += units

    def request_parse(self, match_id: int) -> Any:
        self._spend(PARSE_COST)
        return self.client.request_parse(match_id)

    def get_json(self, path: str) -> Any:
        self._spend(1)
        return self.client.get_json(path)


def request_urls(client: Any, picked: list[dict[str, Any]], *, error_type: type[Exception],
                 parse_gap: float = REGULAR.parse_gap,
                 sleep: Callable[[float], None] = time.sleep) -> tuple[dict[int, str], list[int]]:
    """Replay URL per run that got one: a parse request each, parse_gap apart, then one look at each match. Also the
    runs asked for whose URL has not arrived yet."""
    asked = []
    for index, entry in enumerate(picked):
        if index:
            sleep(parse_gap)
        try:
            client.request_parse(entry["match_id"])
            asked.append(entry["match_id"])
        except error_type as error:
            print(f"OpenDota: parse request for {entry['match_id']} failed ({error})")
            if (isinstance(error, PaidLimitError) or getattr(client, "free_exhausted", False)
                    or getattr(client, "capped", False)):
                break
    if asked:
        sleep(URL_WAIT)
    urls = {match_id: url for match_id in asked if (url := replay_url(client, match_id, error_type))}
    return urls, [match_id for match_id in asked if match_id not in urls]


def window_runs(data_dir: Path) -> list[dict[str, Any]]:
    runs = [_read(path) for path in (data_dir / PUBLIC / "runs").glob("*.json")]
    return sorted((run for run in runs if run.get("m") and run.get("lvl") == TOP_LEVEL),
                  key=lambda run: (-run["t"], -run["m"]))


def hero_counts(runs: Iterable[dict[str, Any]]) -> dict[int, int]:
    counts: dict[int, int] = {}
    for run in runs:
        for player in run["players"]:
            counts[player["h"]] = counts.get(player["h"], 0) + 1
    return counts


def track(state: dict[str, Any], accounts: Iterable[int | None], now: datetime, level: int = TOP_LEVEL) -> None:
    """Follow these players, remembering the highest level they were seen clearing."""
    levels = state.setdefault("levels", {})
    for account in accounts:
        if account is not None:
            state.setdefault("tracked", {})[str(account)] = _iso(now)
            levels[str(account)] = max(level, levels.get(str(account), level))


def prune(state: dict[str, Any], now: datetime, mode: Mode = REGULAR) -> None:
    # Players of older levels (followed before TOP_LEVEL changed) are dropped.
    levels = state.get("levels", {})
    tracked = {account: when for account, when in state.get("tracked", {}).items()
               if now - datetime.fromisoformat(when) < TRACK_FOR and levels.get(account, -1) >= TOP_LEVEL - 1}
    state["tracked"] = dict(sorted(tracked.items(), key=lambda pair: pair[1], reverse=True)[:MAX_TRACKED])
    state["levels"] = {account: level for account, level in levels.items() if account in state["tracked"]}
    state["checked"] = {account: when for account, when in state.get("checked", {}).items() if account in state["tracked"]}
    state["seen"] = {match_id: when for match_id, when in state.get("seen", {}).items()
                     if now - datetime.fromisoformat(when) < mode.max_age + timedelta(days=1)}


def build_pages(data_dir: Path, now: datetime) -> dict[str, int]:
    """Keep the newest WINDOW runs and write index.json (the window and builds per hero) and heroes/{id}.json (each
    hero's builds, newest first). Files are rewritten only when something besides the time changed."""
    root = data_dir / PUBLIC
    runs = window_runs(data_dir)
    keep = {f"{run['m']}.json" for run in runs[:WINDOW]}
    for path in (root / "runs").glob("*.json"):
        if path.name not in keep:  # past the window, or another difficulty
            path.unlink()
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


def fetch_summary(http: httpx.Client, url: str, folder: Path, match_id: int) -> dict[str, Any]:
    """Download a replay (a second time if the connection drops), read its summary and delete it."""
    for attempt in range(2):
        path = None
        try:
            path = _download(http, url, folder, match_id)
            return extract_run(path)["summary"]
        except httpx.TransportError:
            if attempt:
                raise
        finally:
            if path is not None:
                path.unlink(missing_ok=True)
    raise AssertionError("unreachable")


def collect(*, data_dir: Path, state_path: Path, http: httpx.Client, key: str, client: Any, now: datetime,
            budget: int, random_calls: int, track_calls: int, rng: random.Random, constants: dict[str, Any],
            mode: Mode = REGULAR, error_type: type[Exception] = LeagueCollectionError,
            sleep: Callable[[float], None] = time.sleep) -> dict[str, int]:
    state = _read(state_path)
    prune(state, now, mode)
    runs = window_runs(data_dir)
    in_window = {str(run["m"]) for run in runs}
    for match_id in in_window:
        state.setdefault("seen", {}).setdefault(match_id, _iso(now))
    candidates = find_candidates(http=http, key=key, state=state, now=now, random_calls=random_calls,
                                 track_calls=track_calls, rng=rng, mode=mode, lookups=budget * 4, sleep=sleep)
    picked = choose(candidates, tracked=state.get("levels", {}), hero_counts=hero_counts(runs[:WINDOW]), budget=budget)
    for entry in picked:
        state["seen"][str(entry["match_id"])] = _iso(now)
    # Runs asked for in the last run whose URL had not arrived: one more look each (1 call), then they are dropped.
    late = [entry for entry in state.pop("pending", {}).values()
            if entry["start_time"] >= (now - mode.max_age).timestamp()]
    urls = {entry["match_id"]: url for entry in late if (url := replay_url(client, entry["match_id"], error_type))}
    fresh, waiting = request_urls(client, picked, error_type=error_type, parse_gap=mode.parse_gap, sleep=sleep)
    urls.update(fresh)
    by_id = {entry["match_id"]: entry for entry in [*late, *picked]}
    state["pending"] = {str(match_id): by_id[match_id] for match_id in waiting}
    heroes_by_unit = hero_ids(constants)
    kept = other = failed = 0
    jobs = [entry for entry in [*late, *picked] if entry["match_id"] in urls]
    with tempfile.TemporaryDirectory() as folder, ThreadPoolExecutor(max_workers=mode.workers) as pool:
        futures = {pool.submit(fetch_summary, http, urls[entry["match_id"]], Path(folder), entry["match_id"]): entry
                   for entry in jobs}
        for future in as_completed(futures):
            entry = futures[future]
            try:
                summary = future.result()
            except (httpx.HTTPError, OSError, *REPLAY_ERRORS) as error:
                failed += 1
                print(f"Replay {entry['match_id']}: {type(error).__name__}: {error}")
                continue
            if not summary or not summary.get("won_game") or summary.get("ascension_level") != TOP_LEVEL:
                if summary and summary.get("won_game") and summary.get("ascension_level") == TOP_LEVEL - 1:
                    # Cleared the level below: likely to try the top one next.
                    track(state, entry["accounts"], now, TOP_LEVEL - 1)
                other += 1
                continue
            _write(data_dir / PUBLIC / "runs" / f"{entry['match_id']}.json", compact(entry, summary, heroes_by_unit))
            track(state, entry["accounts"], now)
            kept += 1
    prune(state, now, mode)
    _write(state_path, state)
    pages = build_pages(data_dir, now)
    return {"candidates": len(candidates), "picked": len(picked), "late": len(late), "urls": len(urls), "kept": kept,
            "other_level_or_lost": other, "failed": failed, "waiting": len(state["pending"]),
            "tracked": len(state["tracked"]), **pages}


def report(result: dict[str, int]) -> str:
    return "全服出装: " + ", ".join(f"{name} {value}" for name, value in result.items())


# Exit code of --backfill when it should not be run again: the window is full, the cap is spent or no runs are left.
BACKFILL_DONE = 3


def backfill(*, state_path: Path, run_id: str, max_units: int, minutes: float, budget: int, make_client: Callable[[], Any],
             target: int = 0, idle_rounds: int = 3, clock: Callable[[], float] = time.monotonic,
             **collect_args: Any) -> bool:
    """Collect rounds of `budget` runs in BACKFILL mode for `minutes`. Billed calls and runs kept are counted per
    run_id in the state file, so one workflow run that calls this several times stays under max_units and stops after
    `target` runs kept (0: when the window is full). True when done."""
    deadline = clock() + minutes * 60
    idle = 0
    while clock() < deadline:
        state = _read(state_path)
        counts = state.get("backfill", {}).get(run_id, {})
        spent, kept = counts.get("units", 0), counts.get("kept", 0)
        if target and kept >= target:
            print(f"全服出装 backfill: {kept} runs kept, the target of {target} is reached")
            return True
        if spent + budget * (PARSE_COST + 1) > max_units:
            print(f"全服出装 backfill: {spent} of {max_units} billed calls spent; stopping")
            return True
        client = Metered(make_client(), max_units - spent)
        result = collect(state_path=state_path, client=client, now=datetime.now(UTC), budget=budget, mode=BACKFILL,
                         **collect_args)
        state = _read(state_path)
        spent, kept = spent + client.units, kept + result["kept"]
        state["backfill"] = {run_id: {"units": spent, "kept": kept}}  # older runs' counts are dropped
        _write(state_path, state)
        print(report({**result, "billed_calls": spent, "kept_in_backfill": kept}), flush=True)
        if target and kept >= target:
            print(f"全服出装 backfill: {kept} runs kept, the target of {target} is reached")
            return True
        if result["runs"] >= WINDOW:
            print("全服出装 backfill: the window is full")
            return True
        idle = idle + 1 if not result["picked"] else 0
        if idle >= idle_rounds:
            print("全服出装 backfill: no candidates left")
            return True
    return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Collect top-difficulty public 迷乱奇境 builds")
    parser.add_argument("--data-dir", type=Path, default=DATA_DIR)
    parser.add_argument("--state", type=Path, default=STATE)
    parser.add_argument("--budget", type=int, default=None,
                        help="runs to request from OpenDota per run (per round with --backfill), 11 calls each")
    parser.add_argument("--random-calls", type=int, default=None, help="random Steam sequence samples (100 matches each)")
    parser.add_argument("--track-calls", type=int, default=100, help="tracked players whose Steam history is read")
    parser.add_argument("--backfill", action="store_true", help="fill the window with OpenDota's paid key")
    parser.add_argument("--minutes", type=float, default=10, help="--backfill: minutes to run")
    parser.add_argument("--max-units", type=int, default=3_000, help="--backfill: cap of billed OpenDota calls")
    parser.add_argument("--run-id", default="local", help="--backfill: the workflow run the cap counts for")
    parser.add_argument("--target", type=int, default=0, help="--backfill: stop after this many runs kept (0: window full)")
    args = parser.parse_args(argv)
    load_dotenv()
    key = os.getenv("STEAM_API_KEY")
    if not key:
        print("全服出装: STEAM_API_KEY is missing; nothing to do")
        return 0
    common = {"data_dir": args.data_dir, "key": key, "track_calls": args.track_calls, "rng": random.Random(),
              "constants": _read(CONSTANTS)}
    with httpx.Client(timeout=120.0, follow_redirects=True,
                      headers={"User-Agent": "ustc-dota2-hall-of-fame/1.0"}) as http:
        if args.backfill:
            api_key = os.getenv("OPENDOTA_API_KEY")
            if not api_key:
                print("全服出装 backfill: OPENDOTA_API_KEY is missing")
                return 1
            # Paid from the first call; the client's own count is only a backstop under the billed-call cap.
            with OpenDotaLeagueClient(api_key=api_key, max_paid_calls=args.max_units, paid_only=True) as client:
                done = backfill(state_path=args.state, run_id=args.run_id, max_units=args.max_units,
                                minutes=args.minutes, budget=args.budget or 30, target=args.target, make_client=lambda: client, http=http,
                                random_calls=args.random_calls or 10, **common)
            return BACKFILL_DONE if done else 0
        # Parse requests use the key (OpenDota refuses anonymous ones for event matches since 2026-12-16), at most
        # the budget's worth; everything else stays anonymous, with no paid fallback.
        budget = args.budget or 8
        if not os.getenv("OPENDOTA_API_KEY"):
            print("全服出装: OPENDOTA_API_KEY is missing; OpenDota will refuse the parse requests")
        with OpenDotaLeagueClient(api_key=os.getenv("OPENDOTA_API_KEY"), max_paid_calls=budget * PARSE_COST,
                                  paid_parse=True) as client:
            result = collect(state_path=args.state, http=http, client=client, now=datetime.now(UTC),
                             budget=budget, random_calls=args.random_calls or 5, **common)
    print(report(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
