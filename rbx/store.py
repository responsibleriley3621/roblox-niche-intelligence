"""Plain-text storage so the data can live in git.

The DuckDB file is a derived artifact, never committed: a binary blob would grow
without bound and conflict on every concurrent run. Instead each run writes
gzipped CSV, and the database is rebuilt from it with ``load``.

Snapshots are partitioned by UTC date (``snapshots/YYYY/MM/YYYY-MM-DD.csv.gz``)
so a day's file stops changing once the day is over -- git then stores each day
once instead of re-diffing one ever-growing file.
"""
from __future__ import annotations

import csv
import gzip
import io
from pathlib import Path

# Tables rewritten whole each run. Small, and this makes the export idempotent:
# a re-run repairs the files rather than appending duplicates.
WHOLE = ["games", "niches", "niche_members", "niche_counts", "runs"]
# Tables partitioned by date.
PARTITIONED = {"game_snapshots": "ts", "chart_positions": "ts", "game_name_history": "ts"}


def _cols(con, table: str) -> list[str]:
    return [r[0] for r in con.execute(f"DESCRIBE {table}").fetchall()]


def _write(path: Path, cols: list[str], rows) -> int:
    """Write gzipped CSV deterministically.

    mtime=0 matters: gzip stamps the current time into its header by default, so
    an unchanged table would produce different bytes every run and git would
    record a change on every single hourly commit. With a fixed mtime, identical
    content gives identical bytes and the diff means something.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = io.BytesIO()
    with gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as gz:
        fh = io.TextIOWrapper(gz, newline="", encoding="utf-8", write_through=True)
        w = csv.writer(fh)
        w.writerow(cols)
        n = 0
        for r in rows:
            w.writerow(["" if v is None else v for v in r])
            n += 1
        fh.flush()
        fh.detach()
    path.write_bytes(raw.getvalue())
    return n


# Export is the publishing boundary, so personal data is removed here.
#
# `description` is dropped outright. It is creator-authored prose, so it is
# copyrightable and not ours to redistribute -- and it also leaks individuals:
# a real row here read "Game made by <username> and <username>", naming people
# whose creator_name field had been correctly scrubbed. Descriptions stay in the
# local database for analysis; they are simply never published.
# Roblox creators are frequently minors, and "publicly available" is not a
# lawful basis under GDPR. Group creators are organisations, not individuals,
# so their names are kept -- that is the studio-level signal worth having.
SCRUB = {
    "games": """SELECT universe_id, root_place_id, name,
                  CASE WHEN creator_type = 'Group' THEN creator_id   END AS creator_id,
                  CASE WHEN creator_type = 'Group' THEN creator_name END AS creator_name,
                  creator_type, genre, genre_l1, genre_l2, max_players, created,
                  updated,
                  NULL AS description,
                  first_seen, last_seen, last_detail, tier, alive
                FROM games"""
}


def export(con, data_dir: str | Path) -> dict[str, int]:
    """Write every table out as gzipped CSV, scrubbed of personal data. Idempotent."""
    root = Path(data_dir)
    counts: dict[str, int] = {}
    for t in WHOLE:
        cols = _cols(con, t)
        rows = con.execute(SCRUB.get(t, f"SELECT * FROM {t}")).fetchall()
        counts[t] = _write(root / f"{t}.csv.gz", cols, rows)
    for t, tscol in PARTITIONED.items():
        cols = _cols(con, t)
        days = [r[0] for r in con.execute(
            f"SELECT DISTINCT CAST({tscol} AS DATE) d FROM {t} WHERE {tscol} IS NOT NULL ORDER BY d"
        ).fetchall()]
        total = 0
        for d in days:
            rows = con.execute(
                f"SELECT * FROM {t} WHERE CAST({tscol} AS DATE) = ?", [d]
            ).fetchall()
            total += _write(
                root / t / f"{d:%Y}" / f"{d:%m}" / f"{d:%Y-%m-%d}.csv.gz", cols, rows
            )
        counts[t] = total
    return counts


def load(con, data_dir: str | Path) -> dict[str, int]:
    """Rebuild the tables from the CSVs. Replaces current contents."""
    root = Path(data_dir)
    counts: dict[str, int] = {}
    for t in WHOLE:
        f = root / f"{t}.csv.gz"
        if not f.exists():
            counts[t] = 0
            continue
        con.execute(f"DELETE FROM {t}")
        con.execute(
            f"INSERT INTO {t} SELECT * FROM read_csv(?, header=true, "
            f"compression='gzip', all_varchar=false)", [str(f)]
        )
        counts[t] = con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
    for t in PARTITIONED:
        files = sorted((root / t).rglob("*.csv.gz"))
        con.execute(f"DELETE FROM {t}")
        for f in files:
            con.execute(
                f"INSERT INTO {t} SELECT * FROM read_csv(?, header=true, "
                f"compression='gzip', all_varchar=false)", [str(f)]
            )
        counts[t] = con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
    return counts
