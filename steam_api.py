"""Steam Web API calls shared by the collectors (IDOTA2Match_570).

Steam is the first source for match lists (it costs no OpenDota quota); OpenDota's list is the cross-check and the
fallback. A throttled (429), failing (5xx, Cloudflare's 522 included) or dropped call is tried again after 5, 15 and
45 seconds: GetMatchHistoryBySequenceNum answers 429 after about a hundred quick calls (seen 2026-12-10).
"""

from __future__ import annotations

import time
from typing import Any, Callable

import httpx

STEAM = "https://api.steampowered.com/IDOTA2Match_570"
PAUSES = (5, 15, 45)


class SteamError(RuntimeError):
    pass


def steam_get(http: httpx.Client, key: str, method: str, *, pause: Callable[[float], None] = time.sleep,
              **params: Any) -> dict[str, Any]:
    """One Steam call's result, after up to three retries."""
    for attempt in range(len(PAUSES) + 1):
        last = attempt == len(PAUSES)
        try:
            response = http.get(f"{STEAM}/{method}/v1/", params={"key": key, **params})
        except httpx.TransportError as error:
            if last:
                raise SteamError(f"{method} failed ({type(error).__name__})") from error
            pause(PAUSES[attempt])
            continue
        if (response.status_code == 429 or response.status_code >= 500) and not last:
            pause(PAUSES[attempt])
            continue
        try:
            response.raise_for_status()
            result = response.json()["result"]
        except (httpx.HTTPError, ValueError, KeyError) as error:
            raise SteamError(f"{method} failed ({type(error).__name__})") from error
        if not isinstance(result, dict):
            raise SteamError(f"{method} returned no result")
        return result
    raise AssertionError("unreachable")


def league_match_ids(http: httpx.Client, key: str, league_id: int, *,
                     pause: Callable[[float], None] = time.sleep) -> dict[int, int]:
    """Every match of a league in Steam's match history with its start time, read newest first in pages of 100.
    Checked 2026-12-10: 54 for league 19224, the 35 OpenDota lists plus 19 from before the season that OpenDota does
    not have at all."""
    found: dict[int, int] = {}
    start: int | None = None
    while True:
        params: dict[str, Any] = {"league_id": league_id, "matches_requested": 100}
        if start is not None:
            params["start_at_match_id"] = start
        result = steam_get(http, key, "GetMatchHistory", pause=pause, **params)
        page = {int(row["match_id"]): int(row.get("start_time") or 0) for row in result.get("matches") or []
                if isinstance(row, dict) and int(row.get("match_id") or 0) > 0}
        new = page.keys() - found.keys()
        found.update(page)
        if not new or not result.get("results_remaining"):
            return found
        start = min(page) - 1
