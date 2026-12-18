"""CLI: python -m rbx <command>

    init                       create the database
    discover [--charts] [--rolimons] [--keyword K ...]
    sample   [--tier 1,2,3] [--all]
    stats                      health check
    query    "SQL"             ad-hoc read-only SQL
"""
from __future__ import annotations

import argparse
import sys

from . import collect, db, store
from .api import Client

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def main(argv=None):
    ap = argparse.ArgumentParser(prog="rbx", description="Roblox niche collector")
    ap.add_argument("--db", default=None, help="database path")
    ap.add_argument("--delay", type=float, default=0.25, help="seconds between requests")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init", help="create the database")
    sub.add_parser("stats", help="show health numbers")

    d = sub.add_parser("discover", help="grow the tracked universe")
    d.add_argument("--charts", action="store_true", help="all chart sorts + ranks")
    d.add_argument("--rolimons", action="store_true", help="save Rolimons place counts separately")
    d.add_argument("--keyword", action="append", default=[], help="keyword niche sweep")
    d.add_argument("--max-pages", type=int, default=80)

    s = sub.add_parser("sample", help="append one reading per tracked game")
    s.add_argument("--tier", default=None, help="comma-separated tiers, e.g. 1 or 1,2")
    s.add_argument("--all", action="store_true", help="every alive game")

    c = sub.add_parser("cycle", help="scheduled run: picks work from the clock")
    c.add_argument("--small", action="store_true", help="bounded rotating batches for Actions")
    c.add_argument("--seed", action="store_true", help="include charts and Rolimons once")
    c.add_argument("--hour", type=int, default=None, help="override UTC hour (testing)")

    e = sub.add_parser("export", help="write tables out as gzipped CSV for git")
    e.add_argument("--data-dir", default="data")
    l = sub.add_parser("load", help="rebuild the database from the CSVs")
    l.add_argument("--data-dir", default="data")

    q = sub.add_parser("query", help="run read-only SQL")
    q.add_argument("sql")

    a = ap.parse_args(argv)
    client = Client(delay=a.delay)

    if a.cmd == "stats":
        con = db.connect(a.db, read_only=True)
        for k, v in db.stats(con).items():
            print(f"  {k:<16} {v}")
        return 0

    if a.cmd == "query":
        con = db.connect(a.db, read_only=True)
        cur = con.execute(a.sql)
        cols = [c[0] for c in cur.description]
        rows = cur.fetchall()
        print(" | ".join(cols))
        for r in rows:
            print(" | ".join("" if v is None else str(v) for v in r))
        print(f"({len(rows)} rows)")
        return 0

    con = db.connect(a.db)

    if a.cmd == "init":
        print(f"database ready at {a.db or db.DEFAULT_DB}")
        return 0

    if a.cmd == "discover":
        if not (a.charts or a.rolimons or a.keyword):
            print("nothing to do: pass --charts, --rolimons and/or --keyword", file=sys.stderr)
            return 2
        if a.charts:
            with collect.Run(con, "discover:charts", client) as run:
                run.rows = collect.discover_charts(con, client)
                print(f"  charts    -> {run.rows} games tracked")
        if a.rolimons:
            with collect.Run(con, "discover:rolimons", client) as run:
                run.rows = collect.discover_rolimons(con, client)
                print(f"  rolimons  -> {run.rows} places recorded")
        for kw in a.keyword:
            with collect.Run(con, f"discover:kw:{kw}", client) as run:
                r = collect.discover_keyword(con, client, kw, max_pages=a.max_pages)
                run.rows = r["matching"]
                flag = "converged" if r["exhausted"] else "CAPPED (count not comparable)"
                print(f"  '{kw}' -> {r['matching']} matching of {r['seen']} seen, "
                      f"{r['pages']} pages, {flag}")
        return 0

    if a.cmd == "export":
        for t, n in store.export(con, a.data_dir).items():
            print(f"  {t:<20} {n:>8} rows")
        return 0

    if a.cmd == "load":
        for t, n in store.load(con, a.data_dir).items():
            print(f"  {t:<20} {n:>8} rows")
        return 0

    if a.cmd == "cycle":
        # One entry point for the scheduler. The hour decides the work, so the
        # task definition never has to change.
        import datetime as _dt
        hour = a.hour if a.hour is not None else _dt.datetime.now(_dt.timezone.utc).hour
        if a.small:
            return collect.small_cycle(con, client, charts=a.seed or hour % 6 == 0)
        daily, six_hourly = hour == 3, hour % 6 == 0
        plan = ("all" if daily else ([1, 2] if six_hourly else [1]))
        charts, rolimons = six_hourly or a.seed, daily or a.seed
        print(f"cycle @ {hour:02d}:00 UTC -> sample {plan}"
              f"{' + charts' if charts else ''}{' + rolimons' if rolimons else ''}")
        if charts:
            with collect.Run(con, "discover:charts", client) as run:
                run.rows = collect.discover_charts(con, client)
                print(f"  charts   -> {run.rows} games")
        if rolimons:
            with collect.Run(con, "discover:rolimons", client) as run:
                run.rows = collect.discover_rolimons(con, client)
                print(f"  rolimons -> {run.rows} games")
        with collect.Run(con, f"cycle:{plan}", client) as run:
            run.rows = collect.sample(
                con, client, tiers=None if plan == "all" else plan
            )
            print(f"  sampled {run.rows} games in {client.requests} requests"
                  f"{f', throttled {client.throttled}x' if client.throttled else ''}")
        return 0

    if a.cmd == "sample":
        tiers = None if a.all else (
            [int(t) for t in a.tier.split(",")] if a.tier else [collect.TIER_HOURLY]
        )
        with collect.Run(con, f"sample:{'all' if a.all else tiers}", client) as run:
            run.rows = collect.sample(con, client, tiers=tiers)
            print(f"  sampled {run.rows} games in {client.requests} requests")
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
