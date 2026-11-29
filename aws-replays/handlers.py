"""Lambda handlers for the recent-normal-game heatmaps (see public_maps.py and aws-replays/README.md).

planner     hourly: queue sampled games that still need a replay parse, then rebuild changed players' maps and the
            item-timing benchmarks. Invoked with {"reparse": true}, it instead queues every game parsed by an older
            version again (from the archived replay, or by STRATZ when there is none).
worker      one SQS message per game: OpenDota replay URL (asking OpenDota to fetch it when missing), download,
            archive to S3, parse with odota/parser, store each hero's cells and wards.
stratz_job  hourly, never concurrent: games whose replay is gone get STRATZ's wards, and its playback positions
            while it still has them (it rebuilds them from the same replays, so old games have wards only);
            parsed games get their ward counts checked against STRATZ.

S3 layout: replays/{id}.dem.bz2 or .dem.zst (expire after 180 days), parsed/{id}.json (one game, every hero we read;
expire after three years),
state/{id}.json (retry bookkeeping until a game is parsed), maps/{account}.json (public, read by the site),
checks/wards.json (ward-count cross-check with STRATZ).
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator

import httpx

from public_maps import (
    VERSION, aggregate, from_replay, from_stratz, from_stratz_game, item_benchmarks, sampled_games, stratz_dewards,
    wards_from_opendota,
)
from stratz import StratzError, post_graphql

OPENDOTA = "https://api.opendota.com/api"
# Valve serves either compression whatever the URL says, so the file's first bytes decide.
FORMATS = {b"BZh": ".dem.bz2", b"\x28\xb5\x2f\xfd": ".dem.zst"}
DECOMPRESS = {".dem.bz2": ["bzip2", "-dc"], ".dem.zst": ["zstd", "-dc"]}
PARSER_URL = "http://127.0.0.1:5600"
# Games queued per hourly run; two workers at about half a minute each finish them well within the hour.
MAX_ENQUEUE = int(os.environ.get("MAX_ENQUEUE", "60"))
# A queued game is not queued again until this long has passed without a result.
REQUEUE_AFTER = timedelta(hours=2)
# OpenDota is asked to fetch a missing replay URL this many times, a download is retried this many times,
# and STRATZ is tried this many times, before the game moves on to the next source or is given up.
URL_REQUESTS = 2
DOWNLOAD_TRIES = 4
STRATZ_TRIES = 3
# A game whose processing raises this many times (OpenDota errors, S3 errors, crashes in the parser) goes to STRATZ.
ERROR_LIMIT = 3
# Games STRATZ had nothing for are tried again this often.
MISSING_RETRY = timedelta(days=30)
STRATZ_BUDGET_SECONDS = 11 * 60
CHECK_BATCH = 20
# Valve keeps replays for about three months (seen up to 99 days, gone at 109 in 2026-11): an older game without
# a replay URL goes straight to STRATZ instead of asking OpenDota to fetch one.
REPLAY_MAX_AGE = timedelta(days=120)
# A download slower than this counts as failed (a trickling connection never hits the per-read timeout).
DOWNLOAD_SECONDS = 300
MAPS_CACHE = "public, max-age=900"

# STRATZ rebuilds playback from Valve's replays, so it has whole-game positions only for recent games (seen at
# 15 days, gone at 29 in 2026-11). Older games get one batched query per player for side and wards.
PLAYBACK_MAX_AGE = timedelta(days=35)
STRATZ_GAMES = """query($a: Long!, $ids: [Long]!) { player(steamAccountId: $a) {
  matches(request: {matchIds: $ids, take: %d}) { id startDateTime durationSeconds parsedDateTime
    players { heroId isRadiant lane role stats { networthPerMinute lastHitsPerMinute deniesPerMinute } }
    me: players(steamAccountId: $a) { heroId isRadiant lane role kills deaths assists
      stats { wards { type positionX positionY } wardDestruction { isWard } deathEvents { time positionX positionY }
        itemPurchases { time itemId } campStack runes { action } } } } } }""" % CHECK_BATCH
# Parsed games written by this version; older ones are redone by a planner run with {"reparse": true}.
GAME_VERSION = 2
STRATZ_PLAYBACK = """query($a: Long!, $id: Long!) { player(steamAccountId: $a) {
  matches(request: {matchIds: [$id], take: 1}) { id players(steamAccountId: $a) {
    playbackData { playerUpdatePositionEvents { time x y } } } } } }"""
STRATZ_WARDS = """query($a: Long!, $ids: [Long]!) { player(steamAccountId: $a) {
  matches(request: {matchIds: $ids, take: %d}) { id parsedDateTime players(steamAccountId: $a) { heroId
    stats { wards { type } wardDestruction { isWard } } } } } }""" % CHECK_BATCH


Constants = tuple[dict[str, str], set[str], dict[int, str]]


def constants_from(data: dict[str, Any]) -> Constants:
    """Hero unit names by hero ID, the major item keys and item keys by item ID, from the site's constants.json."""
    heroes = {hero_id: hero["key"] for hero_id, hero in (data.get("heroes") or {}).items() if hero.get("key")}
    items = data.get("items") or {}
    return heroes, {key for key, item in items.items() if item.get("major")}, \
        {item["id"]: key for key, item in items.items() if isinstance(item.get("id"), int)}


class Expired(Exception):
    """Valve no longer has the replay."""


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _due(state: dict[str, Any], now: datetime) -> bool:
    return not state.get("next") or state["next"] <= _iso(now)


# ---------- clients ----------

class OpenDotaClient:
    """Anonymous calls until OpenDota's free daily quota runs out, then the paid key for the rest of the run."""

    def __init__(self, http: httpx.Client, key: str | None, sleep: Callable[[float], None] = time.sleep) -> None:
        self.http, self.key, self.sleep, self.keyed = http, key or None, sleep, False

    def call(self, method: str, path: str) -> Any:
        for _ in range(4):
            headers = {"Authorization": f"Bearer {self.key}"} if self.keyed else {}
            response = self.http.request(method, f"{OPENDOTA}{path}", headers=headers)
            text = response.text.lower()
            if response.status_code == 429 and "daily" in text and not self.keyed and self.key:
                self.keyed = True
                continue
            if response.status_code == 429 and "minute" in text:
                self.sleep(61)
                continue
            response.raise_for_status()
            return response.json()
        raise httpx.HTTPError(f"OpenDota kept refusing {path}")


class S3Store:
    def __init__(self, bucket: str, client: Any = None) -> None:
        import boto3

        self.bucket, self.s3 = bucket, client or boto3.client("s3")

    def get_json(self, key: str) -> dict[str, Any] | None:
        try:
            return json.loads(self.s3.get_object(Bucket=self.bucket, Key=key)["Body"].read())
        except self.s3.exceptions.NoSuchKey:
            return None

    def put_json(self, key: str, value: Any, cache: str | None = None) -> None:
        extra = {"CacheControl": cache} if cache else {}
        self.s3.put_object(Bucket=self.bucket, Key=key, Body=json.dumps(value, separators=(",", ":")).encode(),
                           ContentType="application/json", **extra)

    def put_file(self, key: str, path: Path) -> None:
        self.s3.upload_file(str(path), self.bucket, key, ExtraArgs={"StorageClass": "GLACIER_IR"})

    def delete(self, key: str) -> None:
        self.s3.delete_object(Bucket=self.bucket, Key=key)

    def find_replay(self, match_id: int) -> str | None:
        return next(iter(self.list(f"replays/{match_id}.")), None)

    def get_file(self, key: str, path: Path) -> None:
        self.s3.download_file(self.bucket, key, str(path))

    def list(self, prefix: str) -> dict[str, str]:
        """Key → ETag for every object under the prefix."""
        found: dict[str, str] = {}
        for page in self.s3.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=prefix):
            for item in page.get("Contents", []):
                found[item["Key"]] = item["ETag"]
        return found


def _ids(keys: Iterable[str], prefix: str) -> dict[int, str]:
    return {int(key[len(prefix):-5]): key for key in keys if key.endswith(".json") and key[len(prefix):-5].isdigit()}


def _states(store: Any, ids: Iterable[int]) -> dict[int, dict[str, Any]]:
    return {match_id: store.get_json(f"state/{match_id}.json") or {} for match_id in ids}


# ---------- replay download and parse ----------

def download(http: httpx.Client, url: str, folder: Path, match_id: int) -> Path:
    """Save the replay as {match_id}.dem.bz2 or .dem.zst, by its contents."""
    partial = folder / f"{match_id}.part"
    deadline = time.monotonic() + DOWNLOAD_SECONDS
    with http.stream("GET", url) as response:
        if response.status_code in (403, 404, 410):
            raise Expired(f"HTTP {response.status_code}")
        response.raise_for_status()
        expected = int(response.headers.get("content-length") or 0)
        with partial.open("wb") as handle:
            for chunk in response.iter_bytes(1 << 20):
                handle.write(chunk)
                if time.monotonic() > deadline:
                    raise OSError(f"download slower than {DOWNLOAD_SECONDS} s ({handle.tell()} of {expected} bytes)")
    if expected and partial.stat().st_size != expected:
        raise OSError(f"truncated download: {partial.stat().st_size} of {expected} bytes")
    with partial.open("rb") as handle:
        head = handle.read(4)
    suffix = next((suffix for magic, suffix in FORMATS.items() if head.startswith(magic)), None)
    if suffix is None:
        raise ValueError("not a bzip2 or zstd replay")
    return partial.rename(folder / f"{match_id}{suffix}")


_parser: subprocess.Popen | None = None


def _start_parser() -> None:
    """Start odota/parser in this Lambda environment once and wait until it answers."""
    global _parser
    if _parser is not None and _parser.poll() is None:
        return
    _parser = subprocess.Popen(["java", "-Xmx2g", "-jar", "/opt/parser.jar", "5600"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(120):
        try:
            if httpx.get(f"{PARSER_URL}/healthz", timeout=1).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.5)
    raise RuntimeError("odota/parser did not start")


def parse_replay(path: Path) -> Iterator[dict[str, Any]]:
    """Stream the decompressed replay to odota/parser and read back its JSON lines."""
    _start_parser()
    suffix = "".join(path.suffixes[-2:])
    with subprocess.Popen([*DECOMPRESS[suffix], str(path)], stdout=subprocess.PIPE) as process:
        assert process.stdout is not None

        def body() -> Iterator[bytes]:
            while chunk := process.stdout.read(1 << 20):
                yield chunk

        with httpx.Client(timeout=httpx.Timeout(600.0, connect=10.0)) as http:
            with http.stream("POST", PARSER_URL, content=body()) as response:
                response.raise_for_status()
                for line in response.iter_lines():
                    if line.startswith("{"):
                        yield json.loads(line)
    if process.returncode:
        raise OSError(f"{DECOMPRESS[suffix][0]} exited with {process.returncode}")


# ---------- worker ----------

def process_game(match_id: int, *, store: Any, opendota: OpenDotaClient, http: httpx.Client, now: datetime,
                 constants: Constants = ({}, set(), {}), parse: Callable[[Path], Iterable[dict[str, Any]]] = parse_replay,
                 workdir: Path | None = None) -> str:
    """Parse one game from its replay, or record why not and when to try again. Returns what happened.

    A game parsed before whose replay is archived is parsed again from the archive, keeping OpenDota's wards from
    the earlier result instead of asking OpenDota again."""
    state = store.get_json(f"state/{match_id}.json") or {}
    archived = store.find_replay(match_id)
    earlier = store.get_json(f"parsed/{match_id}.json") if archived else None
    if earlier:
        match = {"replay_url": None}
        od_wards = {hero: player["wards"] for hero, player in earlier.get("players", {}).items()
                    if player.get("wards_source") == "opendota" and player.get("wards") is not None}
    else:
        match = opendota.call("GET", f"/matches/{match_id}")
        od_wards = {str(player["hero_id"]): wards for player in match.get("players") or []
                    if isinstance(player.get("hero_id"), int) and (wards := wards_from_opendota(player)) is not None}
    if od_wards:
        state["od_wards"] = od_wards
    url = match.get("replay_url")

    def retry(field: str, limit: int, wait: timedelta, outcome: str) -> str:
        state[field] = state.get(field, 0) + 1
        if state[field] >= limit:
            state["route"] = "stratz"
            outcome += ", handed to STRATZ"
        state["next"] = _iso(now + wait)
        state.pop("queued", None)
        store.put_json(f"state/{match_id}.json", state)
        return outcome

    if not archived and not url and now.timestamp() - (match.get("start_time") or 0) > REPLAY_MAX_AGE.total_seconds():
        state["route"] = "stratz"
        state.pop("queued", None)
        store.put_json(f"state/{match_id}.json", state)
        return "no replay URL and too old for one, handed to STRATZ"
    if not archived and not url:
        if state.get("requested", 0) < URL_REQUESTS:
            opendota.call("POST", f"/request/{match_id}")
        return retry("requested", URL_REQUESTS + 1, timedelta(hours=3), "no replay URL, asked OpenDota")
    with tempfile.TemporaryDirectory(dir=workdir) as folder:
        try:
            if archived:
                path = Path(folder) / archived.removeprefix("replays/")
                store.get_file(archived, path)
            else:
                path = download(http, url, Path(folder), match_id)
        except Expired as error:
            state["route"] = "stratz"
            state.pop("queued", None)
            store.put_json(f"state/{match_id}.json", state)
            return f"replay gone ({error}), handed to STRATZ"
        except (httpx.HTTPError, OSError, ValueError) as error:
            return retry("tries", DOWNLOAD_TRIES, timedelta(hours=1), f"download failed ({error})")
        if not archived:
            store.put_file(f"replays/{path.name}", path)
        players = from_replay(parse(path), constants[0], constants[1])
    if not players:
        return retry("tries", DOWNLOAD_TRIES, timedelta(hours=6), "parser returned no heroes")
    for hero, player in players.items():
        player["wards_source"] = "opendota" if hero in od_wards else "replay"
        if hero in od_wards:
            player["wards"] = od_wards[hero]
    store.put_json(f"parsed/{match_id}.json", {"v": GAME_VERSION, "match_id": match_id, "positions": "replay", "players": players})
    store.delete(f"state/{match_id}.json")
    return f"{'re-parsed' if archived else 'parsed'} {len(players)} heroes"


# ---------- planner ----------

def plan(sampled: dict[int, Any], parsed: set[int], states: dict[int, dict[str, Any]], now: datetime) -> list[int]:
    """Games that still need a replay attempt, oldest first (their replays are closest to expiring)."""
    todo = []
    for match_id in sorted(sampled):
        state = states.get(match_id) or {}
        if match_id in parsed or state.get("route") in ("stratz", "missing") or not _due(state, now):
            continue
        if state.get("queued") and state["queued"] > _iso(now - REQUEUE_AFTER):
            continue
        todo.append(match_id)
    return todo[:MAX_ENQUEUE]


def refresh_maps(store: Any, stats: dict[str, Any], parsed: dict[int, str], now: datetime) -> int:
    """Rewrite maps/{account}.json for players whose sampled games or parsed results changed, then the pooled item
    timings in maps/_benchmarks.json. Each player's games are read and released in turn: all parsed games at once
    would not fit the planner's memory."""
    written = 0
    for account, record in sorted((stats.get("players") or {}).items()):
        matches = record.get("matches") or []
        if not matches:
            continue
        # The format version is part of the inputs, so a new aggregate format rebuilds every map.
        inputs = hashlib.sha1(json.dumps([VERSION, matches, [parsed.get(match_id) for match_id, *_ in matches]]).encode()).hexdigest()
        current = store.get_json(f"maps/{account}.json")
        if current and current.get("inputs") == inputs:
            continue
        wanted = [match_id for match_id, *_ in matches if match_id in parsed]
        with ThreadPoolExecutor(max_workers=8) as pool:
            loaded = dict(zip(wanted, pool.map(lambda match_id: store.get_json(f"parsed/{match_id}.json"), wanted)))
        results = {match_id: result for match_id, result in loaded.items() if result}
        store.put_json(f"maps/{account}.json", {**aggregate(record, results, _iso(now)), "inputs": inputs}, cache=MAPS_CACHE)
        written += 1
    if written:
        maps = [store.get_json(f"maps/{account}.json") or {} for account in sorted(stats.get("players") or {})]
        store.put_json("maps/_benchmarks.json", {"generated_at_utc": _iso(now), "heroes": item_benchmarks(maps)}, cache=MAPS_CACHE)
    return written


def run_planner(*, store: Any, stats: dict[str, Any], send: Callable[[int], None], now: datetime) -> dict[str, int]:
    sampled = sampled_games(stats)
    listing = store.list("parsed/")
    parsed = {match_id: listing[key] for match_id, key in _ids(listing, "parsed/").items()}
    states = _states(store, _ids(store.list("state/"), "state/"))
    queued = plan(sampled, set(parsed), states, now)
    for match_id in queued:
        state = states.get(match_id) or {}
        state["queued"] = _iso(now)
        store.put_json(f"state/{match_id}.json", state)
        send(match_id)
    return {"sampled": len(sampled), "parsed": len(set(parsed) & set(sampled)), "queued": len(queued),
            "stratz": sum(1 for state in states.values() if state.get("route") == "stratz"),
            "maps": refresh_maps(store, stats, parsed, now)}


def run_reparse(*, store: Any, stats: dict[str, Any], send: Callable[[int], None]) -> dict[str, int]:
    """Queue every sampled game parsed by an older version: from its archived replay when there is one (the worker
    keeps the earlier OpenDota wards), otherwise hand it back to STRATZ, keeping OpenDota wards in its state."""
    sampled = sampled_games(stats)
    parsed = _ids(store.list("parsed/"), "parsed/")
    archived = {int(key.split("/")[1].split(".")[0]) for key in store.list("replays/")}
    queued = stratz = 0
    for match_id in sorted(set(parsed) & set(sampled)):
        earlier = store.get_json(parsed[match_id]) or {}
        if earlier.get("v", 1) >= GAME_VERSION:
            continue
        if earlier.get("positions") == "replay" and match_id in archived:
            send(match_id)
            queued += 1
            continue
        od_wards = {hero: player["wards"] for hero, player in earlier.get("players", {}).items()
                    if player.get("wards_source") == "opendota" and player.get("wards") is not None}
        store.put_json(f"state/{match_id}.json", {"route": "stratz", **({"od_wards": od_wards} if od_wards else {})})
        store.delete(parsed[match_id])
        stratz += 1
    return {"reparse_queued": queued, "back_to_stratz": stratz}


# ---------- STRATZ ----------

def run_stratz(*, store: Any, stats: dict[str, Any], http: httpx.Client, now: datetime,
               constants: Constants = ({}, set(), {}), clock: Callable[[], float] = time.monotonic) -> dict[str, int]:
    sampled = sampled_games(stats)
    parsed = set(_ids(store.list("parsed/"), "parsed/"))
    states = _states(store, _ids(store.list("state/"), "state/"))
    start = clock()
    due = [match_id for match_id, state in sorted(states.items())
           if state.get("route") in ("stratz", "missing") and match_id in sampled and match_id not in parsed and _due(state, now)]
    by_account: dict[str, list[tuple[int, int]]] = {}
    for match_id in due:
        for account, hero in sampled[match_id]:
            by_account.setdefault(account, []).append((match_id, hero))
    players: dict[int, dict[str, Any]] = {match_id: {} for match_id in due}
    asked: dict[int, set[str]] = {match_id: set() for match_id in due}
    for account, games in sorted(by_account.items()):
        for offset in range(0, len(games), CHECK_BATCH):
            if clock() - start > STRATZ_BUDGET_SECONDS:
                break
            batch = games[offset:offset + CHECK_BATCH]
            try:
                data = post_graphql(http, STRATZ_GAMES, {"a": int(account), "ids": [match_id for match_id, _ in batch]})
            except (httpx.HTTPError, ValueError, StratzError) as error:
                print(f"STRATZ failed for {account} ({error})")
                continue
            found = {game["id"]: game for game in (data.get("player") or {}).get("matches") or []}
            for match_id, hero in batch:
                asked[match_id].add(account)
                game = found.get(match_id)
                me = ((game or {}).get("me") or [None])[0]
                if not me:
                    continue
                phases = None
                if now.timestamp() - (game.get("startDateTime") or 0) <= PLAYBACK_MAX_AGE.total_seconds():
                    phases = _stratz_playback(http, account, match_id, game.get("durationSeconds") or 0)
                record = from_stratz_game(me, game.get("players") or [], game.get("durationSeconds") or 0, None,
                                          constants[2], constants[1])
                record["phases"] = phases
                if not game.get("parsedDateTime"):
                    # Stats of a game STRATZ never parsed are empty, not zero.
                    record.update({key: None for key in ("wards", "dewards", "deaths", "lane", "fight", "items")})
                od = (states[match_id].get("od_wards") or {}).get(str(hero))
                if od is not None:
                    record["wards"] = od
                record["wards_source"] = "opendota" if od is not None else "stratz"
                if phases is None and record["wards"] is None and record["deaths"] is None:
                    continue
                players[match_id][str(hero)] = record
    done = waiting = 0
    for match_id in due:
        # A game whose players were not all asked this run (time ran out) waits for the next run.
        if asked[match_id] != {account for account, _ in sampled[match_id]}:
            continue
        state = states[match_id]
        if players[match_id]:
            store.put_json(f"parsed/{match_id}.json", {"v": GAME_VERSION, "match_id": match_id, "positions": "stratz",
                                                       "players": players[match_id]})
            store.delete(f"state/{match_id}.json")
            done += 1
            continue
        state["stratz_tries"] = state.get("stratz_tries", 0) + 1
        if state["stratz_tries"] >= STRATZ_TRIES:
            state["route"] = "missing"
        state["next"] = _iso(now + (MISSING_RETRY if state["route"] == "missing" else timedelta(days=1)))
        store.put_json(f"state/{match_id}.json", state)
        waiting += 1
    checked = check_wards(store=store, sampled=sampled, parsed=parsed, http=http, budget_left=lambda: STRATZ_BUDGET_SECONDS - (clock() - start))
    return {"stratz_parsed": done, "stratz_waiting": waiting, "stratz_left": len(due) - done - waiting, "ward_checks": checked}


def _stratz_playback(http: httpx.Client, account: str, match_id: int, duration: int) -> list[list[int]] | None:
    try:
        data = post_graphql(http, STRATZ_PLAYBACK, {"a": int(account), "id": match_id})
    except (httpx.HTTPError, ValueError, StratzError) as error:
        print(f"{match_id}: STRATZ playback failed for {account} ({error})")
        return None
    game = ((data.get("player") or {}).get("matches") or [None])[0]
    player = ((game or {}).get("players") or [None])[0]
    events = ((player or {}).get("playbackData") or {}).get("playerUpdatePositionEvents") or []
    return from_stratz(events, duration) if events else None


def check_wards(*, store: Any, sampled: dict[int, Any], parsed: set[int], http: httpx.Client,
                budget_left: Callable[[], float]) -> int:
    """For each parsed hero, in batches per player: record STRATZ's bounty-credited ward kills in the game (the
    replay cannot tell who was paid), and compare our ward count with STRATZ's, logging disagreements. A game
    STRATZ never parsed gets no ward kills (unknown)."""
    record = store.get_json("checks/wards.json") or {}
    record.setdefault("games", {})
    record.setdefault("credited", {})
    todo: dict[str, list[tuple[int, int]]] = {}
    for match_id in sorted(parsed & set(sampled)):
        for account, hero in sampled[match_id]:
            if f"{match_id}:{hero}" not in record["credited"]:
                todo.setdefault(account, []).append((match_id, hero))
    checked = 0
    for account, games in sorted(todo.items()):
        for offset in range(0, len(games), CHECK_BATCH):
            if budget_left() < 60:
                store.put_json("checks/wards.json", record)
                return checked
            batch = games[offset:offset + CHECK_BATCH]
            try:
                data = post_graphql(http, STRATZ_WARDS, {"a": int(account), "ids": [match_id for match_id, _ in batch]})
            except (httpx.HTTPError, ValueError, StratzError) as error:
                print(f"Ward check failed for {account} ({error})")
                continue
            theirs = {game["id"]: (game, ((game.get("players") or [{}])[0].get("stats") or {}))
                      for game in (data.get("player") or {}).get("matches") or []}
            for match_id, hero in batch:
                key = f"{match_id}:{hero}"
                result = store.get_json(f"parsed/{match_id}.json") or {}
                ours = (result.get("players") or {}).get(str(hero))
                if ours is None:
                    continue
                game, stats = theirs.get(match_id, ({}, {}))
                if game.get("parsedDateTime"):
                    ours["dewards"], ours["dewards_source"] = stratz_dewards(stats.get("wardDestruction") or []), "stratz"
                    if ours.get("wards") is not None:
                        counts = [len(ours["wards"]) // 3, len([ward for ward in stats.get("wards") or [] if ward.get("type") in (0, 1)])]
                        record["games"][key] = counts
                        if counts[0] != counts[1]:
                            print(f"Ward count differs for {match_id} hero {hero}: ours {counts[0]}, STRATZ {counts[1]}")
                else:
                    ours["dewards"] = None
                    ours.pop("dewards_source", None)
                store.put_json(f"parsed/{match_id}.json", result)
                record["credited"][key] = 1
                checked += 1
    store.put_json("checks/wards.json", record)
    return checked


# ---------- Lambda entry points ----------

def _secret(name: str) -> str | None:
    import boto3

    if not os.environ.get(name):
        return None
    return boto3.client("ssm").get_parameter(Name=os.environ[name], WithDecryption=True)["Parameter"]["Value"]


def _site_json(name: str) -> dict[str, Any]:
    """A data file of the live site, next to position-stats.json."""
    response = httpx.get(os.environ["POSITION_STATS_URL"].rsplit("/", 1)[0] + "/" + name, timeout=60, follow_redirects=True)
    response.raise_for_status()
    return response.json()


def _stats() -> dict[str, Any]:
    return _site_json("position-stats.json")


_constants: Constants | None = None


def _site_constants() -> Constants:
    global _constants
    if _constants is None:
        _constants = constants_from(_site_json("constants.json"))
    return _constants


def planner(event: Any, context: Any) -> dict[str, int]:
    import boto3

    sqs = boto3.client("sqs")
    send = lambda match_id: sqs.send_message(QueueUrl=os.environ["QUEUE_URL"], MessageBody=json.dumps({"match_id": match_id}))
    if (event or {}).get("reparse"):
        result = run_reparse(store=S3Store(os.environ["BUCKET"]), stats=_stats(), send=send)
    else:
        result = run_planner(store=S3Store(os.environ["BUCKET"]), stats=_stats(), send=send, now=datetime.now(UTC))
    print(json.dumps(result))
    return result


def record_error(store: Any, match_id: int, now: datetime) -> str:
    """Count an exception against the game; retry it in two hours, or hand it to STRATZ after ERROR_LIMIT."""
    state = store.get_json(f"state/{match_id}.json") or {}
    state["errors"] = state.get("errors", 0) + 1
    if state["errors"] >= ERROR_LIMIT:
        state["route"] = "stratz"
    state["next"] = _iso(now + timedelta(hours=2))
    state.pop("queued", None)
    store.put_json(f"state/{match_id}.json", state)
    return "handed to STRATZ" if state.get("route") == "stratz" else "retry in 2 h"


def worker(event: Any, context: Any) -> dict[str, Any]:
    store = S3Store(os.environ["BUCKET"])
    failures = []
    # A replay server that stops sending for 30 s is dropped and the game retried an hour later. The connect
    # timeout is per address: Chinese replay hosts resolve to eight CDN addresses, tried in turn.
    with httpx.Client(timeout=httpx.Timeout(30.0, connect=5.0), follow_redirects=True) as http:
        opendota = OpenDotaClient(http, _secret("OPENDOTA_KEY_PARAMETER"))
        for record in event.get("Records", []):
            match_id = json.loads(record["body"])["match_id"]
            try:
                print(f"{match_id}: {process_game(match_id, store=store, opendota=opendota, http=http, now=datetime.now(UTC), constants=_site_constants())}")
            except Exception as error:  # noqa: BLE001 - counted in the game's state; the planner queues it again.
                try:
                    print(f"{match_id}: failed ({error!r}), {record_error(store, match_id, datetime.now(UTC))}")
                except Exception as state_error:  # noqa: BLE001 - S3 itself failed: let SQS deliver the message again.
                    print(f"{match_id}: failed ({error!r}) and its state could not be saved ({state_error!r})")
                    failures.append({"itemIdentifier": record["messageId"]})
    return {"batchItemFailures": failures}


def stratz_job(event: Any, context: Any) -> dict[str, int]:
    from stratz import stratz_client

    with stratz_client(_secret("STRATZ_TOKEN_PARAMETER")) as http:
        result = run_stratz(store=S3Store(os.environ["BUCKET"]), stats=_stats(), http=http, now=datetime.now(UTC),
                            constants=_site_constants())
    print(json.dumps(result))
    return result
