"""Roblox public API client.

Every limit here was measured against the live API on 2026-12-16, not read from
docs (there are none for most of these endpoints):

* ``/v1/games``       -- max 50 universeIds; 51+ returns HTTP 400 code 9
* rate limit          -- ``x-ratelimit-limit: 300, 300;w=60`` (300 req / 60 s window).
  The server also reports ``x-ratelimit-remaining`` and ``x-ratelimit-reset`` on every
  response, so this client paces itself from the server's own budget rather than guessing.
  A hard burst still trips 429: measured 429 after 21 requests in 3.5 s (~6 req/s) even
  with budget left, and **429 carries no Retry-After header**, so backoff is on us.
* ``/v1/games/votes`` -- max 100 universeIds; 101+ returns HTTP 400
* omni-search         -- 40 results/page via nextPageToken
* get-sort-content    -- ~97 games, single page

No endpoint used here needs auth, a cookie, or an API key.
"""
from __future__ import annotations

import http.client
import json
import time
import urllib.parse
import uuid
from typing import Iterable, Iterator
from urllib.parse import urlsplit

GAMES_BATCH = 50       # hard server limit
VOTES_BATCH = 100      # hard server limit
USER_AGENT = "roblox-niche-collector/0.1"

GAMES_URL = "https://games.roblox.com/v1/games"
VOTES_URL = "https://games.roblox.com/v1/games/votes"
SEARCH_URL = "https://apis.roblox.com/search-api/omni-search"
SORTS_URL = "https://apis.roblox.com/explore-api/v1/get-sorts"
SORT_CONTENT_URL = "https://apis.roblox.com/explore-api/v1/get-sort-content"
ROLIMONS_URL = "https://api.rolimons.com/games/v1/gamelist"


class RateLimited(RuntimeError):
    pass


class Client:
    """Polite, retrying JSON client. Counts its own requests for the run log."""

    def __init__(self, delay: float = 0.25, retries: int = 5, timeout: int = 15):
        self.delay = delay
        self.retries = retries
        self.timeout = timeout
        self.requests = 0
        self._last = 0.0
        # Populated from x-ratelimit-* on every response.
        self.remaining: int | None = None
        self.reset_in: int | None = None
        self.throttled = 0  # times we slept waiting for a window to refill
        self._conns: dict[str, http.client.HTTPSConnection] = {}

    # ---- plumbing -------------------------------------------------------
    # NOTE on `timeout`: kept deliberately short. On some Windows networks a
    # Python request intermittently stalls ~115s while curl on the same box is a
    # steady 0.13s; a tight socket timeout turns that stall into a fast retry
    # rather than a hang. Retries are generous to compensate.
    def _conn(self, host: str) -> http.client.HTTPSConnection:
        c = self._conns.get(host)
        if c is None:
            c = http.client.HTTPSConnection(host, timeout=self.timeout)
            self._conns[host] = c
        return c

    def _drop(self, host: str) -> None:
        c = self._conns.pop(host, None)
        if c is not None:
            try:
                c.close()
            except Exception:
                pass

    def _raw(self, url: str):
        """One GET over a reused connection. Returns (status, headers, body).

        Connection reuse is not just a speed tweak: a fresh connection re-resolves
        DNS, and **DNS resolution is not covered by the socket timeout**. Measured
        on this network, roughly one request in twenty stalled ~115s that way while
        its neighbours took 0.8s, which is what made bulk seeding appear to hang.
        One live connection per host resolves once.
        """
        parts = urlsplit(url)
        host = parts.netloc
        path = parts.path + (("?" + parts.query) if parts.query else "")
        headers = {"Accept": "application/json", "User-Agent": USER_AGENT,
                   "Connection": "keep-alive"}
        for attempt in (0, 1):  # a pooled connection may have gone stale
            conn = self._conn(host)
            try:
                conn.request("GET", path, headers=headers)
                resp = conn.getresponse()
                body = resp.read()          # must drain to reuse the connection
                return resp.status, resp.headers, body
            except (http.client.HTTPException, OSError):
                self._drop(host)
                if attempt:
                    raise
        raise RuntimeError("unreachable")

    def get(self, url: str, params: dict | None = None) -> dict:
        if params:
            url = url + "?" + urllib.parse.urlencode(params)
        backoff = 1.0
        for attempt in range(self.retries + 1):
            # If the server says the window is nearly spent, wait for the refill
            # instead of earning a 429 that carries no Retry-After.
            if self.remaining is not None and self.remaining <= 2 and self.reset_in:
                self.throttled += 1
                print(f"Rate budget low, waiting {self.reset_in + 1}s")
                time.sleep(self.reset_in + 1)
                self.remaining = None
            gap = time.monotonic() - self._last
            if gap < self.delay:
                time.sleep(self.delay - gap)
            try:
                self.requests += 1
                self._last = time.monotonic()
                status, headers, body = self._raw(url)
            except (http.client.HTTPException, OSError):
                if attempt == self.retries:
                    raise
                time.sleep(backoff)
                backoff = min(backoff * 2, 60)
                continue

            self._read_budget(headers)
            if self.requests == 1 or self.requests % 20 == 0:
                print(f"Request {self.requests} {urlsplit(url).path} HTTP {status} "
                      f"remaining={self.remaining} reset={self.reset_in}s")
            if status == 200:
                try:
                    return json.loads(body)
                except json.JSONDecodeError:
                    if attempt == self.retries:
                        raise
                    time.sleep(backoff)
                    backoff = min(backoff * 2, 60)
                    continue
            if status == 429 or 500 <= status < 600:
                if attempt == self.retries:
                    error = RateLimited if status == 429 else RuntimeError
                    raise error(f"HTTP {status} from {url[:90]} after retries")
                retry_after = headers.get("Retry-After")
                if retry_after:
                    wait = float(retry_after)
                elif status == 429:
                    # Roblox 429s carry no Retry-After; prefer the reset hint.
                    wait = float(self.reset_in or 60)
                else:
                    wait = backoff
                print(f"HTTP {status} on {urlsplit(url).path}, waiting {wait}s")
                time.sleep(wait)
                backoff = min(backoff * 2, 60)
                continue
            # 4xx other than 429 means we built a bad request: surface it.
            raise RuntimeError(
                f"HTTP {status} from {url[:90]}: {body[:200].decode('utf-8', 'replace')}"
            )
        raise RuntimeError("unreachable")

    def close(self) -> None:
        for host in list(self._conns):
            self._drop(host)

    # ---- per-game stats -------------------------------------------------
    def games(self, universe_ids: Iterable[int]) -> Iterator[dict]:
        """Full detail. Universes that are private/deleted are simply absent."""
        for chunk in _chunks(list(universe_ids), GAMES_BATCH):
            d = self.get(GAMES_URL, {"universeIds": ",".join(map(str, chunk))})
            yield from d.get("data", [])

    def votes(self, universe_ids: Iterable[int]) -> dict[int, tuple[int, int]]:
        out: dict[int, tuple[int, int]] = {}
        for chunk in _chunks(list(universe_ids), VOTES_BATCH):
            d = self.get(VOTES_URL, {"universeIds": ",".join(map(str, chunk))})
            for v in d.get("data", []):
                out[v["id"]] = (v.get("upVotes", 0), v.get("downVotes", 0))
        return out

    # ---- discovery ------------------------------------------------------
    def sorts(self, session_id: str | None = None) -> list[dict]:
        d = self.get(SORTS_URL, {"sessionId": session_id or str(uuid.uuid4())})
        return [s for s in d.get("sorts", []) if s.get("contentType") != "Filters"]

    def sort_content(self, sort_id: str, session_id: str | None = None) -> list[dict]:
        d = self.get(
            SORT_CONTENT_URL,
            {"sessionId": session_id or str(uuid.uuid4()), "sortId": sort_id},
        )
        return d.get("games", [])

    def search(self, query: str, max_pages: int = 60) -> tuple[list[dict], int, bool]:
        """Paginate omni-search.

        Returns (games, pages, exhausted). **exhausted matters**: omni-search is a
        relevance feed, not a substring filter, so a capped crawl's count is not
        comparable to one where the feed ended by itself. Callers must record it.
        """
        session, token, pages, items = str(uuid.uuid4()), "", 0, []
        exhausted = False
        while pages < max_pages:
            p = {"searchQuery": query, "sessionId": session, "pageType": "all"}
            if token:
                p["pageToken"] = token
            d = self.get(SEARCH_URL, p)
            got = [
                c
                for g in d.get("searchResults", [])
                for c in g.get("contents", [])
                if c.get("contentType") == "Game"
            ]
            items += got
            pages += 1
            token = d.get("nextPageToken") or ""
            if not token or not got:
                exhausted = True
                break
        return items, pages, exhausted

    def rolimons(self) -> dict[int, tuple[str, int]]:
        """Public list keyed by place ID. Absence means unknown."""
        d = self.get(ROLIMONS_URL)
        if not d.get("success") or d.get("game_count") != len(d.get("games") or {}):
            raise ValueError("Incomplete Rolimons list")
        return {
            int(k): (v[0], v[1]) for k, v in (d.get("games") or {}).items()
        }


    def _read_budget(self, headers) -> None:
        """Track the server-reported rate-limit budget."""
        rem, rst = headers.get("x-ratelimit-remaining"), headers.get("x-ratelimit-reset")
        try:
            self.remaining = int(rem) if rem is not None else self.remaining
        except ValueError:
            pass
        try:
            self.reset_in = int(rst) if rst is not None else self.reset_in
        except ValueError:
            pass


def _chunks(seq: list, n: int) -> Iterator[list]:
    for i in range(0, len(seq), n):
        yield seq[i : i + n]
