"""Two bounded, optional detail requests for the original search cohort."""
import http.client
import json
import time
from pathlib import Path

from .api import Client, GAMES_BATCH

PATH = Path("data/watchlist.json")


def save(state, path=PATH):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, separators=(",", ":"))+"\n", encoding="utf8")
    tmp.replace(path)


def sample(state, client, at):
    """Match by universe AND place. Unavailable counts stay null."""
    games = state["games"]
    lookup = {int(g["universe"]): i for i, g in enumerate(games)}
    if len(lookup) != len(games) or len(games) > 2*GAMES_BATCH:
        raise ValueError("Unexpected watchlist size or duplicate universe")
    counts = [None] * len(games)
    ids = list(lookup)
    # Rotate the first batch so early rate limits cannot starve the same tail.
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
    state["rows"].append([at, counts])
    state["rows"] = [r for r in state["rows"] if r[0] >= at-30*86400]
    return sum(n is not None for n in counts)


def main():
    state = json.loads(PATH.read_bytes())
    client = Client(delay=1.5, timeout=10, retries=0)
    try:
        valid = sample(state, client, int(time.time()))
    finally:
        client.close()
    save(state)
    print(f"Watchlist: {valid}/{len(state['games'])} player counts, {client.requests} requests")
    if valid < len(state["games"]):
        print("::warning::Missing watchlist counts left blank. Will retry next run.")


if __name__ == "__main__":
    main()
