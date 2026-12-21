"""Two watchlist batches and one independent rotation of up to 50 discoveries."""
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


def eligible_hits(searches, blocked, used, at):
    """Read fresh, well-formed pairs. Legacy searches have no universe IDs."""
    def valid_id(value):
        return (isinstance(value, str) and 0 < len(value) <= 20 and value.isascii()
                and value.isdecimal() and not value.startswith("0"))

    for row in searches:
        if (not isinstance(row, dict) or type(row.get("at")) is not int
                or not at-3*DAY <= row["at"] <= at or not isinstance(row.get("query"), str)
                or not row["query"].strip() or not isinstance(row.get("universes"), dict)
                or not isinstance(row.get("games"), dict)):
            continue
        for pid, uid in row["universes"].items():
            if not valid_id(pid) or not valid_id(uid) or pid in blocked or uid in used:
                continue
            entry = row["games"].get(pid)
            if (not isinstance(entry, list) or len(entry) != 2
                    or not isinstance(entry[0], str) or not entry[0].strip()
                    or type(entry[1]) is not int or entry[1] < 0):
                continue
            yield dict(place=pid, universe=uid, name=entry[0], query=row["query"],
                       at=row["at"], initial=entry[1])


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
    for hit in eligible_hits(searches, blocked, used, at):
        key = (hit["query"], hit["place"])
        if hit["query"] not in occupied and (key not in pool or hit["at"] > pool[key]["at"]):
            pool[key] = hit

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


def choose_batch(state, searches, coverage, at):
    """Choose up to 50 extra games, oldest check first and balanced by keyword."""
    history = {}
    for g in state.get("rotation", []):
        g["readings"] = [r for r in g["readings"] if r[0] >= at-30*DAY]
        if g["readings"]:
            history[g["place"]] = g
    state["rotation"] = list(history.values())

    blocked = set(coverage) | set(state.get("tested", {})) | {g["place"] for g in state["games"]}
    used = set(state.get("tested", {}).values()) | {g["universe"] for g in state["games"]}
    # Use the most recent observation across all search phrases before
    # applying the threshold. A newer observation can revive a quiet game.
    latest = {}
    for hit in eligible_hits(searches, blocked, used, at):
        pid = hit["place"]
        if pid not in latest or hit["at"] > latest[pid]["at"]:
            latest[pid] = hit

    pool = []
    for pid, hit in latest.items():
        old = history.get(pid)
        if old and old["universe"] != hit["universe"]:
            continue
        count = hit["initial"]
        if old:
            last, n = old["readings"][-1]
            if last >= hit["at"] and n is not None:
                count = n
        else:
            last = 0
        if count >= 10:
            pool.append((last, count, old or dict(hit, readings=[])))

    # Keep each first pass diverse, including when many games were checked
    # together. Stored objects retain the original baseline across revisits.
    batch = []
    by_query = {}
    while pool and len(batch) < GAMES_BATCH:
        pick = min(pool, key=lambda x: (x[0], by_query.get(x[2]["query"], 0),
                                       -x[1], x[2]["place"]))
        pool.remove(pick)
        g = pick[2]
        if g["universe"] in used:
            continue
        used.add(g["universe"])
        by_query[g["query"]] = by_query.get(g["query"], 0) + 1
        batch.append(g)
    return batch


def sample(state, client, at, extra=None):
    """Protect the first two requests. Match every count by universe and place."""
    pinned = state["games"]
    active = [g for g in state.get("trials", []) if "ended" not in g]
    core = pinned + active
    extra = extra or []
    games = core + extra
    lookup = {int(g["universe"]): i for i, g in enumerate(games)}
    if (len(lookup) != len(games) or len(core) > 2*GAMES_BATCH or len(active) > SLOTS
            or len(extra) > GAMES_BATCH or len({g["place"] for g in games}) != len(games)
            or len({g["query"] for g in active}) != len(active)):
        raise ValueError("Unexpected watchlist size or duplicate identity")
    counts = [None] * len(games)
    ids = list(lookup)[:len(core)]
    if state["rows"] and state["rows"][-1][0] >= at:
        raise ValueError("Out-of-order reading")
    if (at // 3600) % 2:
        ids.reverse()
    batches = [ids[pos:pos+GAMES_BATCH] for pos in range(0, len(ids), GAMES_BATCH)]
    if extra:
        batches.append([int(g["universe"]) for g in extra])
    extra_attempted = False
    for i_batch, batch in enumerate(batches):
        extra_attempted = bool(extra) and i_batch == len(batches)-1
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
    if extra_attempted:
        for i, g in enumerate(extra, start=len(core)):
            if not g["readings"]:
                state.setdefault("rotation", []).append(g)
            g["readings"].append([at, counts[i]])
    return sum(n is not None for n in counts)


def main():
    state = json.loads(PATH.read_bytes())
    if len(state["games"]) != PINNED:
        raise ValueError("Refusing to change the pinned cohort")
    at = int(time.time())
    now = dt.datetime.fromtimestamp(at, dt.timezone.utc)
    searches = list(recent(now))
    coverage = listed(PATH.parent / "rolimons")
    rotate(state, searches, coverage, at)
    extra = choose_batch(state, searches, coverage, at)
    client = Client(delay=1.5, timeout=10, retries=0)
    try:
        valid = sample(state, client, at, extra)
    finally:
        client.close()
    save(state)
    queries = [g["query"] for g in state["trials"] if "ended" not in g]
    active = len(queries)
    print(f"Trial keywords ({active}/{SLOTS}): " + ", ".join(queries))
    recent_extra = [g for g in state["rotation"] if g["readings"][-1][0] >= at-DAY
                    and any(ts > at-DAY and n is not None for ts, n in g["readings"])]
    checked = [g for g in extra if g["readings"] and g["readings"][-1][0] == at]
    print(f"Rotation: {sum(g['readings'][-1][1] is not None for g in checked)}/{len(extra)} "
          f"counts, {len({g['query'] for g in checked})} keywords, "
          f"{len(recent_extra)} distinct games measured over 24 hours")
    total = PINNED + active + len(extra)
    print(f"Watchlist: {valid}/{total} player counts, {client.requests} requests "
          f"({PINNED} pinned, {active} trials, {len(extra)} rotating)")
    if valid < total:
        print("::warning::Missing counts left blank. Later runs continue the rotation.")


if __name__ == "__main__":
    main()
