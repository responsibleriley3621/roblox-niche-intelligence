"""One page per run. Keep search observations separate from Rolimons."""
import datetime as dt
import json
import re
import http.client
from pathlib import Path

from .api import Client

QUERIES = ("co op horror", "bus simulator", "tower defense", "find the",
           "survival crafting", "physics sandbox", "escape obby", "shop tycoon",
           "fishing", "football", "school roleplay", "build a boat",
           "kart racing", "rhythm game", "pet collecting", "dungeon crawler",
           "zombie survival", "restaurant simulator", "dress up", "train simulator",
           "mining tycoon", "hide and seek", "martial arts", "farming simulator",
           "co op puzzle", "city building", "basketball", "animal roleplay",
           "sword fighting", "factory automation", "parkour", "social deduction",
           "truck driving", "cooking game", "pirate adventure", "incremental game",
           "disaster survival", "skateboarding", "card battle", "flight simulator",
           "base building", "horse riding", "tactical shooter", "music creation",
           "monster collecting", "detective mystery", "ocean exploration", "drawing game")
ROOT = Path("data/search")


def recent(now, root=ROOT, days=3):
    for offset in range(days, -1, -1):
        path = root / ((now.date() - dt.timedelta(days=offset)).isoformat() + ".jsonl")
        if path.exists():
            for line in path.read_text(encoding="utf8").splitlines():
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    print(f"::warning::Skipping a malformed search record in {path.name}")
                    continue
                if (isinstance(row, dict) and type(row.get("at")) is int
                        and isinstance(row.get("query"), str) and isinstance(row.get("games"), dict)):
                    yield row


def choose(history):
    previous = {r["query"]: r["at"] for r in history}
    return min(QUERIES, key=lambda q: previous.get(q, 0))


def clean(items):
    out = {}
    for item in items:
        p, n, title = item.get("rootPlaceId"), item.get("playerCount"), item.get("name")
        if (item.get("isSponsored") or type(p) is not int or p <= 0 or type(n) is not int
                or n < 0 or not isinstance(title, str) or not title.strip()):
            continue
        out.setdefault(str(p), [" ".join(title.split())[:150], n])
    return out


def capture(root=ROOT, client=None):
    now = dt.datetime.now(dt.timezone.utc)
    q = choose(recent(now, root, days=7))
    client = client or Client(retries=0, timeout=10)
    games = {}
    universes = {}
    try:
        items = client.search(q, max_pages=1)[0]
        games = clean(items)
        # Retain the ID supplied by search. No per-place lookup is needed.
        for item in items:
            pid, uid = str(item.get("rootPlaceId")), item.get("universeId")
            if pid in games and not item.get("isSponsored") and type(uid) is int and uid > 0:
                universes.setdefault(pid, str(uid))
        status = "ok" if games else "empty"
    except (OSError, http.client.HTTPException, ValueError, RuntimeError, KeyError,
            TypeError, AttributeError) as exc:
        code = re.search(r"HTTP [0-9]{3}", str(exc))
        status = code.group() if code else type(exc).__name__
    if not games:
        print(f"::warning::Search unavailable ({status}). Rolimons and reports continue.")
    row = dict(at=int(now.timestamp()), query=q, status=status, games=games, universes=universes)
    root.mkdir(exist_ok=True, parents=True)
    with (root / (now.date().isoformat() + ".jsonl")).open("a", encoding="utf8", newline="\n") as f:
        f.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
    print(f"Search {q}: {len(games)} distinct unsponsored places")
    return row


if __name__ == "__main__":
    capture()
