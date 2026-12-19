"""Discovery and sampling runs.

Two jobs, deliberately separate:

* **discover** grows the set of universes we know about (charts, Rolimons,
  keyword sweeps). Cheap, and safe to re-run.
* **sample** records a timestamped reading for universes we already track. This
  is the one that matters -- an hour not sampled is an hour lost forever.
"""
from __future__ import annotations

import datetime as dt
import uuid
import time
from typing import Iterable

from .api import Client, RateLimited, GAMES_BATCH

# Cadence tiers, assigned by CCU. `playing` is the only fast-moving metric, so
# the tail does not need hourly resolution.
TIER_HOURLY, TIER_6H, TIER_DAILY = 1, 2, 3
TIER_CUTOFFS = ((TIER_HOURLY, 5000), (TIER_6H, 300))


def _utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None, microsecond=0)


def _tier_for(playing: int | None) -> int:
    for tier, floor in TIER_CUTOFFS:
        if (playing or 0) >= floor:
            return tier
    return TIER_DAILY


def _blank_to_none(v):
    """Roblox returns '' rather than null for an unset genre; '' would otherwise
    form its own bogus group in every GROUP BY."""
    if isinstance(v, str) and not v.strip():
        return None
    return v


def _parse_ts(s):
    if not s:
        return None
    try:
        return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


class Run:
    """Context manager that logs every run, success or failure, to `runs`."""

    def __init__(self, con, kind: str, client: Client):
        self.con, self.kind, self.client = con, kind, client
        self.run_id = uuid.uuid4().hex[:12]
        self.rows = 0

    def __enter__(self):
        self.started = _utcnow()
        self._req0 = self.client.requests
        return self

    def __exit__(self, exc_type, exc, tb):
        self.con.execute(
            "INSERT INTO runs VALUES (?,?,?,?,?,?,?,?)",
            [
                self.run_id, self.kind, self.started, _utcnow(),
                exc_type is None, self.rows,
                self.client.requests - self._req0,
                "" if exc_type is None else f"{exc_type.__name__}: {exc}"[:400],
            ],
        )
        return False  # never swallow the exception


def _bulk_insert(con, table, rows):
    """Bind one list per column so disk-backed DuckDB commits once per batch."""
    if rows:
        columns = [list(col) for col in zip(*rows, strict=True)]
        values = ", ".join("unnest(?)" for _ in columns)
        con.execute(f"INSERT INTO {table} SELECT {values}", columns)


def upsert_games(con, client: Client, universe_ids: Iterable[int]) -> int:
    """Refresh the dimension row for each universe. Records renames.

    Set-based on purpose: an earlier version ran a SELECT plus an INSERT per
    game, which in a column store costs ~1 game/second and made an 8k-game seed
    time out. Fetch everything, diff names in one query, then bind once.
    """
    ids = list(dict.fromkeys(int(i) for i in universe_ids))
    if not ids:
        return 0
    now = _utcnow()

    fetched = list(client.games(ids))
    return _save_details(con, fetched, ids, now)


def _save_details(con, fetched, ids, now):
    print(f"Fetched {len(fetched)} games, writing details")
    start = time.monotonic()
    if not fetched:
        return 0

    # One query for every existing name, instead of one per game.
    existing = dict(
        con.execute(
            "SELECT universe_id, name FROM games WHERE universe_id IN "
            f"({','.join('?' * len(ids))})", ids
        ).fetchall()
    )
    renames = [
        (g["id"], now, existing[g["id"]], g.get("name"))
        for g in fetched
        if existing.get(g["id"]) and existing[g["id"]] != g.get("name")
    ]
    if renames:
        _bulk_insert(con, "game_name_history", renames)

    rows = []
    for g in fetched:
        creator = g.get("creator") or {}
        rows.append((
            g["id"], g.get("rootPlaceId"), g.get("name"), creator.get("id"),
            creator.get("name"), creator.get("type"),
            _blank_to_none(g.get("genre")), _blank_to_none(g.get("genre_l1")),
            _blank_to_none(g.get("genre_l2")), g.get("maxPlayers"),
            _parse_ts(g.get("created")), _parse_ts(g.get("updated")),
            (g.get("description") or "")[:4000], now, now, now,
            _tier_for(g.get("playing")),
        ))

    # Stage, then upsert in ONE statement. Row-by-row `executemany` with
    # ON CONFLICT costs ~6ms/row in DuckDB (a column store), which turned an
    # 8k-game seed into minutes. Staging + one set-based merge is ~0.05s.
    con.execute("CREATE OR REPLACE TEMP TABLE _stage_games AS SELECT * FROM games LIMIT 0")
    _bulk_insert(con, "_stage_games", [r + (True,) for r in rows])
    con.execute(
        """INSERT INTO games SELECT * FROM _stage_games
           ON CONFLICT (universe_id) DO UPDATE SET
             root_place_id=excluded.root_place_id, name=excluded.name,
             creator_id=excluded.creator_id, creator_name=excluded.creator_name,
             creator_type=excluded.creator_type, genre=excluded.genre,
             genre_l1=excluded.genre_l1, genre_l2=excluded.genre_l2,
             max_players=excluded.max_players, updated=excluded.updated,
             description=excluded.description, last_seen=excluded.last_seen,
             last_detail=excluded.last_detail, tier=excluded.tier, alive=TRUE"""
    )
    con.execute("DROP TABLE IF EXISTS _stage_games")
    print(f"Database writes took {time.monotonic()-start:.2f}s")
    return len(rows)


def sample(con, client: Client, universe_ids: Iterable[int] | None = None,
           tiers: Iterable[int] | None = None) -> int:
    """Append one timestamped reading per universe.

    Universes missing from the response are marked ``alive=FALSE`` (deleted or
    made private) rather than deleted, so their history stays queryable.
    """
    if universe_ids is None:
        sql = "SELECT universe_id FROM games WHERE alive"
        args: list = []
        if tiers:
            tl = list(tiers)
            sql += f" AND tier IN ({','.join('?' * len(tl))})"
            args = tl
        universe_ids = [r[0] for r in con.execute(sql, args).fetchall()]
    ids = list(dict.fromkeys(int(i) for i in universe_ids))
    if not ids:
        return 0

    now = _utcnow()
    details = {g["id"]: g for g in client.games(ids)}
    votes = client.votes(list(details)) if details else {}

    rows = []
    for uid, g in details.items():
        up, down = votes.get(uid, (None, None))
        rows.append((uid, now, g.get("playing"), g.get("visits"),
                     g.get("favoritedCount"), up, down))
    start = time.monotonic()
    _bulk_insert(con, "game_snapshots", rows)
    if details:
        con.execute("""
            UPDATE games SET last_seen=?, tier=d.tier, name=d.name
            FROM (SELECT unnest(?) AS uid, unnest(?) AS tier, unnest(?) AS name) d
            WHERE games.universe_id=d.uid
        """, [now, list(details), [_tier_for(g.get("playing")) for g in details.values()],
              [g.get("name") for g in details.values()]])
    missing = [i for i in ids if i not in details]
    if missing:
        con.execute("UPDATE games SET alive=FALSE WHERE universe_id IN (SELECT unnest(?))",
                    [missing])
    print(f"Database writes took {time.monotonic()-start:.2f}s")
    return len(rows)


def chart_ids(con, client: Client) -> set[int]:
    """Record every chart sort with ranks. `up-and-coming` is the early signal."""
    now = _utcnow()
    session = str(uuid.uuid4())
    found: set[int] = set()
    for s in client.sorts():
        sort_id = s.get("sortId")
        games = client.sort_content(sort_id, session_id=session)
        _bulk_insert(con, "chart_positions",
            [(sort_id, g["universeId"], rank, g.get("playerCount"), now)
             for rank, g in enumerate(games, 1)],
        )
        found.update(g["universeId"] for g in games)
    return found


def discover_charts(con, client: Client) -> int:
    return upsert_games(con, client, chart_ids(con, client))


def discover_rolimons(con, client: Client) -> int:
    """Save broad discovery separately from Roblox universe details."""
    from .discovery import record
    games = client.rolimons()
    return record(games, dt.datetime.now(dt.timezone.utc))


def discover_keyword(con, client: Client, keyword: str, max_pages: int = 80) -> dict:
    """Sweep a keyword niche and record its size *with* the convergence flag."""
    now = _utcnow()
    items, pages, exhausted = client.search(keyword, max_pages=max_pages)
    uniq = {i["universeId"]: i for i in items}
    matching = [i for i in uniq.values() if keyword.lower() in (i.get("name") or "").lower()]

    niche_id = f"kw:{keyword.lower()}"
    con.execute(
        """INSERT INTO niches VALUES (?,?,?,?)
           ON CONFLICT (niche_id) DO NOTHING""",
        [niche_id, "keyword", keyword, now],
    )
    con.execute(
        "INSERT INTO niche_counts VALUES (?,?,?,?,?,?,?)",
        [niche_id, now, len(uniq), len(matching), pages, exhausted, None],
    )
    for i in matching:
        uid = i["universeId"]
        hit = con.execute(
            "SELECT 1 FROM niche_members WHERE niche_id=? AND universe_id=?",
            [niche_id, uid],
        ).fetchone()
        if hit:
            con.execute(
                "UPDATE niche_members SET last_seen=? WHERE niche_id=? AND universe_id=?",
                [now, niche_id, uid],
            )
        else:
            con.execute("INSERT INTO niche_members VALUES (?,?,?,?)", [niche_id, uid, now, now])

    added = upsert_games(con, client, [i["universeId"] for i in matching])
    return {"niche_id": niche_id, "seen": len(uniq), "matching": len(matching),
            "pages": pages, "exhausted": exhausted, "tracked": added}


def small_cycle(con, client: Client, charts=False) -> int:
    """Use saved readings as a durable rotation queue. Never wait out a 429."""
    client.retries = 0
    known = con.execute("""
        SELECT g.universe_id, g.tier, g.alive
        FROM games g LEFT JOIN (
            SELECT universe_id, max(ts) AS sampled FROM game_snapshots GROUP BY 1
        ) s USING (universe_id)
        WHERE g.universe_id IN (SELECT universe_id FROM chart_positions)
        ORDER BY sampled NULLS FIRST, g.universe_id
    """).fetchall()
    seen = {uid for uid, _, _ in known}
    hot = [uid for uid, tier, alive in known if alive and tier == 1]
    rest = [uid for uid, tier, alive in known if alive and tier != 1]
    size = GAMES_BATCH
    total = 0
    # Keep the first call useful even when a secondary source is unavailable.
    for slot in range(6):
        try:
            if slot == 1:
                if charts:
                    with Run(con, "small:charts", client) as run:
                        run.rows = len(chart_ids(con, client))
                # Only Roblox chart IDs are universe IDs. Keep a backlog of
                # chart entries across runs without importing place IDs.
                ids = [row[0] for row in con.execute("""
                    SELECT universe_id FROM chart_positions
                    WHERE universe_id NOT IN (SELECT universe_id FROM games)
                    GROUP BY universe_id ORDER BY max(ts) DESC, min(rank), universe_id
                    LIMIT ?
                """, [size]).fetchall()]
                if not ids:
                    ids = rest[:size]
                    del rest[:size]
                kind = "new" if ids and ids[0] not in seen else "rotation"
            else:
                queue = rest if slot == 2 or not hot else hot
                kind = "rotation" if queue is rest else "popular"
                ids = queue[:size]
                del queue[:size]
            if not ids:
                continue
            with Run(con, "small:" + kind, client) as run:
                # Roblox sometimes returns a zero-ID placeholder in an otherwise
                # valid batch. Only store verified rows, never infer their order.
                valid = {}
                rejected = 0
                for game in client.games(ids):
                    uid = game.get("id") if isinstance(game, dict) else None
                    place = game.get("rootPlaceId") if isinstance(game, dict) else None
                    if (type(uid) is not int or uid <= 0 or uid not in ids or uid in valid
                            or type(place) is not int or place <= 0):
                        rejected += 1
                        continue
                    valid[uid] = game
                games = list(valid.values())
                if rejected or not games:
                    print(f"Batch {slot+1}: kept {len(games)}/{len(ids)} games, "
                          f"ignored {rejected} invalid or duplicate rows. "
                          "Unmatched IDs remain eligible for retry.")
                if not games:
                    continue
                votes = client.votes([g["id"] for g in games]) if games else {}
                now = _utcnow()
                con.execute("BEGIN")
                try:
                    run.rows = _save_details(con, games, ids, now)
                    _bulk_insert(con, "game_snapshots", [
                        (g["id"], now, g.get("playing"), g.get("visits"),
                         g.get("favoritedCount"), *votes.get(g["id"], (None, None)))
                        for g in games
                    ])
                    missing = set(ids) - {g["id"] for g in games}
                    if missing and not rejected and kind != "new":
                        con.execute("UPDATE games SET alive=FALSE WHERE universe_id IN (SELECT unnest(?))",
                                    [list(missing)])
                    con.execute("COMMIT")
                except Exception:
                    con.execute("ROLLBACK")
                    raise
                total += run.rows
                print(f"Batch {slot+1} {kind} sampled {run.rows} games, total={total}")
        except RateLimited as exc:
            print(f"::warning::{exc}. Saving {total} completed readings.")
            break
        except (OSError, RuntimeError, ValueError) as exc:
            print(f"::warning::Batch {slot+1} stopped ({type(exc).__name__}). Saving {total} readings.")
            if not total:
                raise
            break
    print(f"sampled {total} games in {client.requests} requests")
    return 0 if total else 1
