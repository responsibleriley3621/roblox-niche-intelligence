"""Two optional batches. The pinned columns never move. Trials own their history."""
import datetime as dt
import http.client
import json
import time
from pathlib import Path

from .api import Client, GAMES_BATCH
from .keywords import recent

PATH = Path("data/watchlist.json")
DAY = 86400
PINNED = 91
SLOTS = 2 * GAMES_BATCH - PINNED


def save(state, path=PATH):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, separators=(",", ":"))+"\n", encoding="utf8")
    tmp.replace(path)


def listed(root):
    """Read the current Rolimons coverage locally. A real zero is still listed."""
    meta = json.loads((root / "index.json").read_bytes())
    path = root / (meta["days"][-1] + ".jsonl")
    ts, counts = json.loads(path.read_text(encoding="utf8").splitlines()[-1])
    if ts != meta["latest"] or len(counts) != len(meta["places"]):
        raise ValueError("Inconsistent Rolimons snapshot")
    return {pid for (pid, _), n in zip(meta["places"], counts) if n is not None}


def rotate(state, searches, coverage, at):
    """Reserve each trial slot for a different keyword, independent of the pins."""
    trials = state.setdefault("trials", [])
    tested = state.setdefault("tested", {})
    occupied = set()
    last_start = {}
    for g in trials:
        tested[g["place"]] = g["universe"]
        q = g["query"]
        last_start[q] = max(last_start.get(q, 0), g["started"])
        if "ended" in g:
            continue
        if at >= g["started"] + DAY:
            g["ended"] = at
        elif q in occupied:
            # Keep the first trial from the old single-keyword group and
            # archive the others without discarding any of their readings.
            g.update(ended=at, end_reason="duplicate_keyword")
        else:
            occupied.add(q)
    trials[:] = [g for g in trials if g.get("ended", at) >= at-30*DAY]
    if len(occupied) >= SLOTS:
        return
    blocked = set(coverage) | set(tested) | {g["place"] for g in state["games"]}
    used = set(tested.values()) | {g["universe"] for g in state["games"]}
    # A game can appear in several searches. Preserve its latest observation
    # per phrase until selection, but only admit a place or universe once.
    pool = {}
    for row in searches:
        q = row["query"]
        if q in occupied or not at-3*DAY <= row["at"] <= at:
            continue
        for pid, uid in row.get("universes", {}).items():
            if (pid in blocked or uid in used or pid not in row["games"]
                    or not pid.isdigit() or not uid.isdigit() or min(int(pid), int(uid)) < 1):
                continue
            name, n = row["games"][pid]
            key = (q, pid)
            if key not in pool or row["at"] > pool[key]["at"]:
                pool[key] = dict(place=pid, universe=uid, name=name, query=q,
                                 at=row["at"], initial=n)

    def priority(g):
        n = g["initial"]
        return (0 if 20 <= n < 1000 else 1 if n else 2,
                last_start.get(g["query"], 0), -g["at"], -n, g["place"])

    for pick in sorted(pool.values(), key=priority):
        if len(occupied) == SLOTS:
            break
        if (pick["query"] in occupied or pick["place"] in blocked
                or pick["universe"] in used):
            continue
        occupied.add(pick["query"])
        blocked.add(pick["place"])
        used.add(pick["universe"])
        tested[pick["place"]] = pick["universe"]
        trials.append(dict(pick, started=at, readings=[]))


def sample(state, client, at):
    """Match by universe AND place. Unavailable counts stay null."""
    pinned = state["games"]
    active = [g for g in state.get("trials", []) if "ended" not in g]
    games = pinned + active
    lookup = {int(g["universe"]): i for i, g in enumerate(games)}
    if (len(lookup) != len(games) or len(games) > 2*GAMES_BATCH or len(active) > SLOTS
            or len({g["place"] for g in games}) != len(games)
            or len({g["query"] for g in active}) != len(active)):
        raise ValueError("Unexpected watchlist size or duplicate identity")
    counts = [None] * len(games)
    ids = list(lookup)
    if state["rows"] and state["rows"][-1][0] >= at:
        raise ValueError("Out-of-order reading")
    if (at // 3600) % 2:
        ids.reverse()
    for pos in range(0, len(ids), GAMES_BATCH):
        batch = ids[pos:pos+GAMES_BATCH]
        try:
            for row in client.games(batch):
                if not isinstance(row, dict):
                    continue
                uid, n = row.get("id"), row.get("playing")
                if type(uid) is not int or uid not in batch or type(n) is not int or n < 0:
                    continue
                i = lookup[uid]
                if str(row.get("rootPlaceId")) == games[i]["place"]:
                    counts[i] = n
        except (http.client.HTTPException, OSError, ValueError, RuntimeError, AttributeError) as exc:
            print(f"::warning::Watchlist stopped ({type(exc).__name__}). Keeping valid readings.")
            break
    state["rows"].append([at, counts[:len(pinned)]])
    state["rows"] = [r for r in state["rows"] if r[0] >= at-30*DAY]
    for i, g in enumerate(active, start=len(pinned)):
        g["readings"].append([at, counts[i]])
    return sum(n is not None for n in counts)


def main():
    state = json.loads(PATH.read_bytes())
    if len(state["games"]) != PINNED:
        raise ValueError("Refusing to change the pinned cohort")
    at = int(time.time())
    now = dt.datetime.fromtimestamp(at, dt.timezone.utc)
    rotate(state, recent(now), listed(PATH.parent / "rolimons"), at)
    client = Client(delay=1.5, timeout=10, retries=0)
    try:
        valid = sample(state, client, at)
    finally:
        client.close()
    save(state)
    queries = [g["query"] for g in state["trials"] if "ended" not in g]
    active = len(queries)
    print(f"Trial keywords ({active}/{SLOTS}): " + ", ".join(queries))
    print(f"Watchlist: {valid}/{PINNED+active} player counts, {client.requests} requests "
          f"({PINNED} pinned, {active} trials)")
    if valid < PINNED+active:
        print("::warning::Missing counts left blank. Active games will be retried next run.")


if __name__ == "__main__":
    main()
