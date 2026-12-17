"""DuckDB schema and connection.

Design notes
------------
* ``games`` is a slowly-changing dimension: one row per universe, upserted.
* ``game_snapshots`` is an append-only fact table. A reading is never updated in
  place -- if we sampled it, it stays. This is the asset that cannot be rebuilt.
* ``visits`` is lifetime and monotonic; ``playing`` is instantaneous and therefore
  meaningless without its timestamp. Both are stored raw; deltas are derived at
  query time so a bad run can't corrupt history.
* All timestamps are UTC, naive (DuckDB TIMESTAMP), written by the collector.
"""
from __future__ import annotations

import os
from pathlib import Path

import duckdb

DEFAULT_DB = Path(__file__).resolve().parent.parent / "roblox.duckdb"

SCHEMA = """
CREATE TABLE IF NOT EXISTS games (
    universe_id    BIGINT PRIMARY KEY,
    root_place_id  BIGINT,
    name           VARCHAR,
    creator_id     BIGINT,
    creator_name   VARCHAR,
    creator_type   VARCHAR,
    genre          VARCHAR,
    genre_l1       VARCHAR,
    genre_l2       VARCHAR,
    max_players    INTEGER,
    created        TIMESTAMP,
    updated        TIMESTAMP,
    description    VARCHAR,
    first_seen     TIMESTAMP,
    last_seen      TIMESTAMP,
    last_detail    TIMESTAMP,
    tier           SMALLINT DEFAULT 3,
    alive          BOOLEAN  DEFAULT TRUE
);

-- Append-only. No primary key: writes are bulk appends and we never upsert here.
CREATE TABLE IF NOT EXISTS game_snapshots (
    universe_id BIGINT    NOT NULL,
    ts          TIMESTAMP NOT NULL,
    playing     INTEGER,
    visits      BIGINT,
    favorites   BIGINT,
    up_votes    BIGINT,
    down_votes  BIGINT
);

-- A rename is a repositioning signal, so it is worth its own history.
CREATE TABLE IF NOT EXISTS game_name_history (
    universe_id BIGINT,
    ts          TIMESTAMP,
    old_name    VARCHAR,
    new_name    VARCHAR
);

CREATE TABLE IF NOT EXISTS chart_positions (
    sort_id      VARCHAR,
    universe_id  BIGINT,
    rank         INTEGER,
    player_count INTEGER,
    ts           TIMESTAMP
);

CREATE TABLE IF NOT EXISTS niches (
    niche_id   VARCHAR PRIMARY KEY,
    kind       VARCHAR,          -- 'keyword' | 'genre_l2' | 'manual'
    definition VARCHAR,
    created    TIMESTAMP
);

CREATE TABLE IF NOT EXISTS niche_members (
    niche_id    VARCHAR,
    universe_id BIGINT,
    first_seen  TIMESTAMP,
    last_seen   TIMESTAMP
);

-- Search-derived niche size. `exhausted` records whether the omni-search feed
-- ended by itself; a count taken from a capped crawl is NOT comparable to one
-- that converged, so the flag travels with the number.
CREATE TABLE IF NOT EXISTS niche_counts (
    niche_id          VARCHAR,
    ts                TIMESTAMP,
    total_seen        INTEGER,
    matching          INTEGER,
    pages             INTEGER,
    exhausted         BOOLEAN,
    converged_at_page INTEGER
);

CREATE TABLE IF NOT EXISTS runs (
    run_id   VARCHAR,
    kind     VARCHAR,
    started  TIMESTAMP,
    finished TIMESTAMP,
    ok       BOOLEAN,
    rows     INTEGER,
    requests INTEGER,
    note     VARCHAR
);
"""


def connect(path: str | os.PathLike | None = None, read_only: bool = False):
    """Open the database, creating the schema if needed."""
    p = Path(path) if path else DEFAULT_DB
    if read_only and not p.exists():
        raise FileNotFoundError(f"no database at {p}; run a collection first")
    con = duckdb.connect(str(p), read_only=read_only)
    if not read_only:
        con.execute(SCHEMA)
    return con


def stats(con) -> dict:
    """Quick health numbers, for the CLI and for sanity checks."""
    q = lambda sql: con.execute(sql).fetchone()[0]
    out = {
        "games": q("SELECT count(*) FROM games"),
        "alive": q("SELECT count(*) FROM games WHERE alive"),
        "snapshots": q("SELECT count(*) FROM game_snapshots"),
        "runs": q("SELECT count(*) FROM runs"),
    }
    span = con.execute(
        "SELECT min(ts), max(ts) FROM game_snapshots"
    ).fetchone()
    out["first_snapshot"], out["last_snapshot"] = span
    return out
