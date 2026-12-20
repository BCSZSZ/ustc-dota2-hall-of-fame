"""迷乱奇境英雄榜: the league roster's games of the 迷乱奇境 (Midway of Madness) event mode, kept apart from the
league data in site/rpg/data. Run every 5 minutes by .github/workflows/rpg.yml.

OpenDota lists these games as game_mode 19 (event) in lobby_type 12. game_mode 19 also covers every earlier event
(Siltbreaker, Aghanim's Labyrinth, Diretide ...), and the roster's last such game before this one was in 2023-01, so
only games since EVENT_START count. Each game is one 4-player co-op run on Radiant.

OpenDota's numbers for this mode are thin (no difficulty, boss damage, damage taken, enchantments or souvenirs),
so the run's results come from the replay's end-of-game summary (rpg_replay.py). Only the replay URL needs
OpenDota: it appears after a parse request, usually within seconds.

New games are found with Steam's match history (free; one call per player), which listed every one of the 336
event games OpenDota had for the roster on 2026-12-08 and newer ones before OpenDota did. OpenDota is called only
for the new games. OpenDota's player lists are checked too, as the cross-check, once every SWEEP_EVERY, or every
SWEEP_WITHOUT_STEAM when STEAM_API_KEY is missing or Steam fails.
Replays are kept as weekly GitHub Release assets for KEEP_REPLAYS, then deleted.
STRATZ is not used yet: its coverage of this mode has not been checked.
"""

from __future__ import annotations

import argparse
import math
import os
import subprocess
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterable
from urllib.parse import urlsplit, urlunsplit

import httpx
from dotenv import load_dotenv

from collector import LeagueCollectionError, OpenDotaLeagueClient, PaidLimitError, _known_account_ids
from match_details import GIVE_UP_AFTER, _iso, _read, _write, schedule_retry
from replays import REPO, Uploader, download, gh_uploader, plan_downloads, read_manifest, record_archives
import rpg_entities
from rpg_replay import REPLAY_ERRORS, extract_run

TITLE = "迷乱奇境英雄榜"
GAME_MODE = 19
LOBBY_TYPE = 12
# The mode launched on 2026-12-03 (Asia); this leaves a day of margin.
EVENT_START = datetime(2026, 12, 2, tzinfo=UTC)
SWEEP_EVERY = timedelta(hours=24)
SWEEP_WITHOUT_STEAM = timedelta(hours=1)
KEEP_REPLAYS = timedelta(days=7)
# Seconds between a parse request and the replay URL check in the same run.
URL_WAIT_SECONDS = 20
STEAM_HISTORY = "https://api.steampowered.com/IDOTA2Match_570/GetMatchHistory/v1/"
LEAGUE = Path("site/data/league.json")
DATA_DIR = Path("site/rpg/data")
REPLAY_DIR = Path("replays/rpg")
# When OpenDota's player lists were last checked: kept in the Actions cache, not in git, so a run without new games
# commits nothing.
STEAM_STATE = REPLAY_DIR / "steam-state.json"
MATCH_FIELDS = ("match_id", "start_time", "duration", "pre_game_duration", "cluster", "human_players", "patch",
                "replay_url")
PLAYER_FIELDS = ("account_id", "player_slot", "party_id", "party_size", "hero_id", "hero_variant", "level", "deaths",
                 "last_hits", "net_worth", "gold", "gold_spent", "total_gold", "total_xp", "gold_per_min", "xp_per_min",
                 "item_0", "item_1", "item_2", "item_3", "item_4", "item_5", "backpack_0", "backpack_1", "backpack_2",
                 "item_neutral", "item_neutral2", "ability_upgrades_arr", "rank_tier", "leaver_status")
# Index fields taken from the replay summary: whether there is one, then its key facts.
SUMMARY_FIELDS = ("summary", "ascension_level", "won_game", "rounds_played", "game_time")


def release_tag(start_time: int) -> str:
    """One Release per ISO week: about 450 replays at the first week's pace, under GitHub's 1000-asset limit."""
    year, week, _ = datetime.fromtimestamp(start_time, UTC).isocalendar()
    return f"replays-rpg-{year}-w{week:02d}"


def roster(league_path: Path = LEAGUE) -> list[int]:
    """The league's players: everyone in a counted match plus the hand-added core players."""
    return _known_account_ids(_read(league_path).get("matches", []))


def steam_matches(http: httpx.Client, key: str, accounts: Iterable[int]) -> set[int] | None:
    """The roster's event games in Steam's match history, or None when Steam does not answer for someone.
    Private profiles answer with no games; the OpenDota sweep covers them."""
    found: set[int] = set()
    for account in accounts:
        try:
            response = http.get(STEAM_HISTORY, params={"key": key, "account_id": account, "game_mode": GAME_MODE,
                                                       "matches_requested": 100})
            response.raise_for_status()
            rows = response.json()["result"].get("matches", [])
        except (httpx.HTTPError, ValueError, KeyError, AttributeError) as error:
            print(f"Steam: match history of {account} failed ({type(error).__name__})")
            return None
        found.update(row["match_id"] for row in rows
                     if isinstance(row, dict) and row.get("match_id") and row.get("lobby_type") == LOBBY_TYPE and (row.get("start_time") or 0) >= EVENT_START.timestamp())
    return found


def players_to_check(*, accounts: list[int], steam_ok: bool, state: dict[str, Any], now: datetime) -> list[int]:
    """Whose OpenDota lists to check: everyone once the sweep is due, which is sooner when Steam gave nothing."""
    last_sweep = state.get("last_sweep_utc")
    every = SWEEP_EVERY if steam_ok else SWEEP_WITHOUT_STEAM
    if last_sweep is None or now - datetime.fromisoformat(last_sweep) >= every:
        state["last_sweep_utc"] = _iso(now)
        return accounts
    return []


def list_matches(get_json: Any, account: int, now: datetime) -> list[int]:
    days = math.ceil((now - EVENT_START).total_seconds() / 86400)
    rows = get_json(f"/players/{account}/matches?significant=0&game_mode={GAME_MODE}&lobby_type={LOBBY_TYPE}"
                    f"&date={days}&project=start_time")
    if not isinstance(rows, list):
        raise ValueError("OpenDota returned no match list")
    start = EVENT_START.timestamp()
    return [row["match_id"] for row in rows if (row.get("start_time") or 0) >= start]


def is_event_match(raw: dict[str, Any]) -> bool:
    return (raw.get("game_mode") == GAME_MODE and raw.get("lobby_type") == LOBBY_TYPE
            and (raw.get("start_time") or 0) >= EVENT_START.timestamp())


def summarise(raw: dict[str, Any]) -> dict[str, Any]:
    """OpenDota's record of the match: what the replay summary lacks (account IDs, levels, item IDs, skill order)."""
    players = [{field: player[field] for field in PLAYER_FIELDS if player.get(field) is not None}
               for player in raw.get("players") or []]
    winners = [(player.get("custom_game") or {}).get("winner") for player in raw.get("players") or []]
    won = next((winner for winner in winners if isinstance(winner, bool)), raw.get("radiant_win"))
    return {**{field: raw[field] for field in MATCH_FIELDS if raw.get(field) is not None}, "won": won, "players": players}


def _index_row(summary: dict[str, Any], previous: dict[str, Any] | None) -> dict[str, Any]:
    row = {"match_id": summary["match_id"], "start_time": summary["start_time"], "duration": summary.get("duration"),
           "won": summary.get("won"), "replay_url": summary.get("replay_url"),
           "players": [[player.get("account_id"), player.get("hero_id")] for player in summary["players"]]}
    # Fields from the replay summary survive a re-fetch from OpenDota.
    return {**{key: value for key, value in (previous or {}).items() if key in SUMMARY_FIELDS}, **row}


def _fetch(client: Any, match_id: int, error_type: type[Exception]) -> dict[str, Any] | None:
    try:
        raw = client.get_json(f"/matches/{match_id}")
    except error_type as error:
        print(f"OpenDota: match {match_id} failed ({error})")
        return None
    return raw if isinstance(raw, dict) and raw.get("players") else None


def collect(*, data_dir: Path, steam_state: Path, accounts: Iterable[int], steam: set[int] | None, client: Any,
            now: datetime, error_type: type[Exception] = Exception,
            sleep: Callable[[float], None] = time.sleep) -> dict[str, int]:
    """Add the new event matches (Steam's, plus the checked players' OpenDota lists) and get each one's replay URL;
    write matches/{id}.json, the matches.json index, pending.json ("matches": waiting for a replay URL) and the
    sweep state."""
    accounts = sorted(set(accounts))
    previous = _read(data_dir / "matches.json")
    index = {row["match_id"]: row for row in previous.get("matches", [])}
    state = _read(data_dir / "pending.json")
    queue: dict[str, dict[str, Any]] = state.get("matches", {})
    sweep = _read(steam_state)
    sweep.pop("in_dota_utc", None)  # from the earlier online check
    checked = players_to_check(accounts=accounts, steam_ok=steam is not None, state=sweep, now=now)
    _write(steam_state, sweep)
    listed: set[int] = set(steam or ())
    failed = 0
    for account in checked:
        try:
            listed.update(list_matches(client.get_json, account, now))
        except (error_type, ValueError) as error:
            failed += 1
            print(f"OpenDota: event matches of {account} failed ({error})")
    due = {int(key) for key, entry in queue.items() if datetime.fromisoformat(entry["next_check_utc"]) <= now}
    fetched = 0
    waiting: list[int] = []
    capped = False

    def store(match_id: int, raw: dict[str, Any] | None) -> bool:
        """Save a fetched match; True when it needs nothing more from OpenDota."""
        nonlocal fetched
        if raw is None:
            return False
        if not is_event_match(raw):
            return True
        summary = summarise(raw)
        _write(data_dir / "matches" / f"{match_id}.json", summary)
        index[match_id] = _index_row(summary, index.get(match_id))
        fetched += 1
        return bool(raw.get("replay_url"))

    # A queued match waits for its next check even while Steam keeps listing it.
    for match_id in sorted((listed - index.keys() - {int(key) for key in queue}) | due):
        if capped:
            # Past the paid-call cap: due again on the next run, without counting a failed check.
            queue.setdefault(str(match_id), {"first_seen_utc": _iso(now), "attempts": 0, "next_check_utc": _iso(now)})
            continue
        if store(match_id, _fetch(client, match_id, error_type)):
            queue.pop(str(match_id), None)
            continue
        try:
            client.request_parse(match_id)
        except PaidLimitError as error:
            print(f"OpenDota: no more parse requests this run ({error})")
            capped = True
            queue.setdefault(str(match_id), {"first_seen_utc": _iso(now), "attempts": 0, "next_check_utc": _iso(now)})
            continue
        except error_type as error:
            print(f"OpenDota: parse request for {match_id} failed ({error})")
        waiting.append(match_id)
    if waiting:
        # The replay salt usually reaches OpenDota within seconds of the request.
        sleep(URL_WAIT_SECONDS)
    for match_id in waiting:
        key = str(match_id)
        if store(match_id, _fetch(client, match_id, error_type)):
            queue.pop(key, None)
            continue
        entry = queue.get(key) or {"first_seen_utc": _iso(now), "attempts": 0}
        if now - datetime.fromisoformat(entry["first_seen_utc"]) >= GIVE_UP_AFTER:
            queue.pop(key, None)
        else:
            queue[key] = schedule_retry(entry, now)
    members = set(accounts)
    players: dict[str, list[int]] = {}
    for row in sorted(index.values(), key=lambda item: -item["start_time"]):
        for account, _ in row["players"]:
            if account in members:
                players.setdefault(str(account), []).append(row["match_id"])
    payload = {
        "schema_version": 1, "title": TITLE, "generated_at_utc": _iso(now),
        "event": {"game_mode": GAME_MODE, "lobby_type": LOBBY_TYPE, "start_utc": _iso(EVENT_START)},
        "roster": accounts, "players": players,
        "matches": sorted(index.values(), key=lambda item: -item["start_time"]),
    }
    # Rewritten only when something besides the time changed.
    if {**previous, "generated_at_utc": None} != {**payload, "generated_at_utc": None}:
        _write(data_dir / "matches.json", payload)
    state["matches"] = dict(sorted(queue.items()))
    for moved in ("in_dota_utc", "last_sweep_utc"):  # now in steam_state
        state.pop(moved, None)
    _write(data_dir / "pending.json", state)
    return {"matches": len(index), "checked": len(checked), "fetched": fetched, "waiting": len(queue),
            "players_failed": failed}


def replay_sources(url: str) -> list[str]:
    """Where to download a replay from, best first. OpenDota gives some Perfect World replays on replayN.dota2.com.cn,
    which timed out or stalled from Japan in 2026-12 while the same file on replayN.valve.net downloaded in seconds."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    if host.endswith(".dota2.com.cn"):
        return [urlunsplit(parts._replace(netloc=host.removesuffix(".dota2.com.cn") + ".valve.net")), url]
    return [url]


def _download(http: httpx.Client, url: str, replay_dir: Path, match_id: int) -> Path:
    sources = replay_sources(url)
    for source in sources:
        try:
            return download(http, source, replay_dir, match_id)
        except (httpx.HTTPError, OSError) as error:
            if source == sources[-1]:
                raise
            print(f"Replay {match_id}: {source} failed ({error}); trying {sources[-1]}")
    raise AssertionError("unreachable")


def record_summary(data_dir: Path, row: dict[str, Any], summary: dict[str, Any] | None,
                   bonus: list[dict[str, Any]] | None = None, level: int | None = None) -> None:
    """Write runs/{id}.json (the replay summary and mini-games with each player's account and hero) and the
    summary's key facts to the row. bonus None: the replay was read before mini-games were, so the file has none.
    Without a summary, level is the difficulty read from the replay's game rules (None if it could not be read):
    the file always has it then, so the replay is not read again for it."""
    accounts = {str(player_id): {"account_id": account, "hero_id": hero} for player_id, (account, hero) in enumerate(row["players"])}
    run: dict[str, Any] = {"match_id": row["match_id"], "players": accounts, "summary": summary}
    if summary is None:
        run["level"] = level
    _write(data_dir / "runs" / f"{row['match_id']}.json", run if bonus is None else {**run, "bonus": bonus})
    row["summary"] = summary is not None
    if summary is not None:
        row.update({key: summary.get(key) for key in SUMMARY_FIELDS[1:]})
    elif level is not None:
        row["ascension_level"] = level


def _unread(run: dict[str, Any]) -> bool:
    """Whether the replay still has something to give: mini-games, or the difficulty of a run without a summary."""
    return "bonus" not in run or (run.get("summary") is None and "level" not in run)


def read_replay(path: Path) -> dict[str, Any]:
    """extract_run, plus the difficulty from the game rules when Valve wrote no summary (2 of 970 runs, 2026-12)."""
    run = extract_run(path)
    if run["summary"] is None:
        try:
            run["level"] = rpg_entities.ascension_level(path)
        except REPLAY_ERRORS as error:
            print(f"Replay {path.name}: no summary, and its difficulty could not be read ({error})")
            run["level"] = None
    return run


def release_url(entry: dict[str, Any], repo: str = REPO) -> str:
    return f"https://github.com/{repo}/releases/download/{entry['tag']}/{entry['asset']}"


def harvest(*, data_dir: Path, replay_dir: Path, client: Any, http: httpx.Client, now: datetime,
            upload: Uploader | None, budget: timedelta | None = None,
            monotonic: Callable[[], float] = time.monotonic) -> dict[str, int]:
    """Download each replay that still has work: its summary or mini-games are missing, or it is under KEEP_REPLAYS
    old and not archived yet (upload is None: keep nothing). An archived replay comes from its Release. Extract the
    summary and mini-games, upload, and delete the local copy. Missing summaries go first, then missing mini-games,
    then newest first; no new download starts once budget has passed, and the next run goes on from there."""
    payload = _read(data_dir / "matches.json")
    rows = payload.get("matches", [])
    # A run stopped mid-way leaves summaries the index does not know yet.
    stored: dict[int, dict[str, Any]] = {}
    for row in rows:
        path = data_dir / "runs" / f"{row['match_id']}.json"
        if path.exists():
            stored[row["match_id"]] = run = _read(path)
            if "summary" not in row:
                record_summary(data_dir, row, run.get("summary"), run.get("bonus"), run.get("level"))
    archived = read_manifest(data_dir)
    state = _read(data_dir / "pending.json")
    recent = (now - KEEP_REPLAYS).timestamp()
    todo = [row for row in rows if row.get("replay_url") and (
        _unread(stored.get(row["match_id"], {})) or (upload is not None and row["start_time"] >= recent))]
    # Read again from its Release: a summary stored before mini-games were read, or a run without one whose
    # difficulty was not read yet.
    again = [row for row in todo if str(row["match_id"]) in archived and _unread(stored.get(row["match_id"], {}))]
    jobs = plan_downloads(
        matches=[row for row in todo if row not in again], archived=archived if upload is not None else {},
        raw_by_id={row["match_id"]: {"replay_url": row.get("replay_url")} for row in todo},
        pending=state.get("replays", {}), unavailable=set(state.get("replays_unavailable", [])),
        client=client, error_type=LeagueCollectionError, now=now,
    )
    jobs += [(row["match_id"], release_url(archived[str(row["match_id"])]), "") for row in again]
    by_id = {row["match_id"]: row for row in rows}
    jobs.sort(key=lambda job: (job[0] in stored, "bonus" in stored.get(job[0], {}), -by_id[job[0]]["start_time"]))
    results: dict[int, dict[str, Any] | str] = {}
    summaries = kept = 0
    stop_at = monotonic() + budget.total_seconds() if budget is not None else None
    for done, (match_id, url, _) in enumerate(jobs):
        if stop_at is not None and monotonic() >= stop_at:
            print(f"Replays: time budget used; {len(jobs) - done} left for the next run")
            break
        row = by_id[match_id]
        tag = release_tag(row["start_time"])
        path = None
        try:
            path = _download(http, url, replay_dir, match_id)
            run = read_replay(path)
            record_summary(data_dir, row, run["summary"], run["bonus"], run.get("level"))
            summaries += 1
            if upload is not None and row["start_time"] >= recent and str(match_id) not in archived:
                upload(tag, path)
                results[match_id] = {"tag": tag, "asset": path.name, "bytes": path.stat().st_size}
                kept += 1
        except (httpx.HTTPError, OSError, ValueError, subprocess.CalledProcessError, *REPLAY_ERRORS) as error:
            print(f"Replay {match_id}: {error}")
            results[match_id] = str(error) or type(error).__name__
        finally:
            if path is not None:
                path.unlink(missing_ok=True)
    _write(data_dir / "matches.json", payload)
    # Only failures and uploads go through the archive bookkeeping (1/2/4/8 hour retries, give up after 7 days).
    tracked = [job for job in jobs if job[0] in results and str(job[0]) not in archived]
    record_archives(data_dir=data_dir, jobs=tracked, results=results, match_ids=by_id, now=now)
    return {"summaries": summaries, "archived": kept, "failed": sum(isinstance(value, str) for value in results.values())}


def gh_remove_asset(tag: str, asset: str, repo: str = REPO) -> None:
    subprocess.run(["gh", "release", "delete-asset", tag, asset, "-y", "-R", repo], check=True, capture_output=True)


def gh_remove_release(tag: str, repo: str = REPO) -> None:
    subprocess.run(["gh", "release", "delete", tag, "-y", "--cleanup-tag", "-R", repo], check=True, capture_output=True)


def expire(*, data_dir: Path, now: datetime, remove_asset: Callable[[str, str], None],
           remove_release: Callable[[str], None]) -> int:
    """Delete archived replays older than KEEP_REPLAYS, and each Release once all its replays are gone. The manifest
    keeps the entry with deleted_utc, so the replay is not downloaded again."""
    path = data_dir / "replays.json"
    manifest = read_manifest(data_dir)
    starts = {str(row["match_id"]): row["start_time"] for row in _read(data_dir / "matches.json").get("matches", [])}
    oldest = (now - KEEP_REPLAYS).timestamp()
    removed = 0
    for key, entry in manifest.items():
        if "deleted_utc" in entry or starts.get(key, 0) >= oldest:
            continue
        try:
            remove_asset(entry["tag"], entry["asset"])
        except subprocess.CalledProcessError as error:
            print(f"Replay {key}: delete failed ({error})")
            continue
        entry["deleted_utc"] = _iso(now)
        removed += 1
    live = {entry["tag"] for entry in manifest.values() if "deleted_utc" not in entry}
    for tag in sorted({entry["tag"] for entry in manifest.values()} - live):
        if all(entry.get("release_deleted") for entry in manifest.values() if entry["tag"] == tag):
            continue
        try:
            remove_release(tag)
        except subprocess.CalledProcessError as error:
            print(f"Release {tag}: delete failed ({error})")
            continue
        for entry in manifest.values():
            if entry["tag"] == tag:
                entry["release_deleted"] = True
    _write(path, {"replays": dict(sorted(manifest.items()))})
    return removed


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(description=f"Collect {TITLE} data")
    parser.add_argument("--data-dir", type=Path, default=DATA_DIR)
    parser.add_argument("--league", type=Path, default=LEAGUE)
    parser.add_argument("--replay-dir", type=Path, default=REPLAY_DIR)
    parser.add_argument("--keep-replays", action="store_true",
                        help="upload replays to GitHub Releases for a week and delete older ones")
    parser.add_argument("--max-paid-calls", type=int, default=int(os.getenv("OPENDOTA_MAX_PAID_CALLS", "250")))
    parser.add_argument("--harvest-minutes", type=float, default=None,
                        help="start no new replay download after this many minutes (the rest waits for the next run)")
    args = parser.parse_args(argv)
    now = datetime.now(UTC)
    accounts = roster(args.league)
    steam_key = os.getenv("STEAM_API_KEY")
    with (
        # Parse requests use the key (10 billed calls each, counted against --max-paid-calls); the rest is anonymous.
        OpenDotaLeagueClient(api_key=os.getenv("OPENDOTA_API_KEY"), max_paid_calls=args.max_paid_calls,
                             paid_parse=True) as client,
        # A stalled replay download gives up after 30 s without data and tries the next source.
        httpx.Client(timeout=httpx.Timeout(30.0, connect=15.0), follow_redirects=True) as http,
    ):
        steam = steam_matches(http, steam_key, accounts) if steam_key else None
        result = collect(data_dir=args.data_dir, steam_state=args.replay_dir / STEAM_STATE.name, accounts=accounts,
                         steam=steam, client=client, now=now, error_type=LeagueCollectionError)
        print(f"{TITLE}: Steam lists {len(steam) if steam is not None else 'unknown'} event games, "
              f"{result['checked']} OpenDota player lists checked, "
              f"{result['matches']} matches, {result['fetched']} fetched, {result['waiting']} waiting for a replay URL, "
              f"{result['players_failed']} player lists failed; OpenDota paid calls {client.paid_calls}")
        notes = f"{TITLE} replays, kept {KEEP_REPLAYS.days} days; see site/rpg/data/replays.json."
        harvested = harvest(data_dir=args.data_dir, replay_dir=args.replay_dir, client=client, http=http, now=now,
                            upload=gh_uploader(notes=notes) if args.keep_replays else None,
                            budget=timedelta(minutes=args.harvest_minutes) if args.harvest_minutes else None)
        print(f"Replays: {harvested['summaries']} summaries extracted, {harvested['archived']} kept in Releases, "
              f"{harvested['failed']} failed")
    if args.keep_replays:
        removed = expire(data_dir=args.data_dir, now=now, remove_asset=gh_remove_asset, remove_release=gh_remove_release)
        print(f"Replays: {removed} older than {KEEP_REPLAYS.days} days deleted")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
