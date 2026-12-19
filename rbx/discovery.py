"""Broad discovery from Rolimons. These keys are place IDs, never universe IDs."""
import datetime as dt
import json
import gzip
import csv
from pathlib import Path

from .api import Client

ROOT = Path("data/rolimons")


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def chart_places(data):
    """Cross-reference only chart-confirmed universe-to-root mappings."""
    ids = set()
    for path in (data/"chart_positions").rglob("*.csv.gz"):
        with gzip.open(path, "rt", encoding="utf8") as f:
            ids.update(r["universe_id"] for r in csv.DictReader(f))
    if not ids:
        return []
    with gzip.open(data/"games.csv.gz", "rt", encoding="utf8") as f:
        return sorted({r["root_place_id"] for r in csv.DictReader(f)
                       if r["universe_id"] in ids and r["root_place_id"].isdigit()
                       and int(r["root_place_id"]) > 0})


def record(games, when, root=ROOT, minimum=1000):
    """Append counts in stable place order. Null means absent, zero means idle."""
    root = Path(root)
    if len(games) < minimum or not any(v[1] for v in games.values()):
        raise ValueError("Incomplete Rolimons response")
    if when.tzinfo is None:
        raise ValueError("Timestamp must include UTC offset")
    when = when.astimezone(dt.timezone.utc)
    ts = int(when.timestamp())
    day = when.date().isoformat()
    root.mkdir(parents=True, exist_ok=True)
    index = root / "index.json"
    meta = json.loads(index.read_text(encoding="utf8")) if index.exists() else {
        "latest": 0, "days": [], "places": []}
    if ts <= meta["latest"]:
        raise ValueError("Refusing duplicate or out-of-order reading")
    places = dict(meta["places"])
    if len(games) < meta.get("last_size", 0) * 0.75:
        raise ValueError("Source list shrank unexpectedly")
    for pid, (name, count) in games.items():
        if type(pid) is not int or pid <= 0 or not isinstance(name, str) or not name.strip():
            raise ValueError("Invalid place")
        if type(count) is not int or count < 0:
            raise ValueError("Invalid count")
        places[str(pid)] = name
    counts = [games[int(p)][1] if int(p) in games else None for p in places]
    if day not in meta["days"]:
        meta["days"].append(day)
    meta.update(latest=ts, last_size=len(games), places=list(places.items()),
                chart_places=chart_places(root.parent))
    with (root / (day + ".jsonl")).open("a", encoding="utf8", newline="\n") as f:
        f.write(encode([ts, counts]) + "\n")
    tmp = index.with_suffix(".tmp")
    tmp.write_text(encode(meta) + "\n", encoding="utf8")
    tmp.replace(index)
    print(f"Rolimons: saved {len(games)} places, {sum(v[1]>0 for v in games.values())} active at {when.isoformat()}")
    return len(games)


def capture():
    games = Client(retries=0).rolimons()
    return record(games, dt.datetime.now(dt.timezone.utc))


if __name__ == "__main__":
    capture()
