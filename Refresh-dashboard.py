"""Build an offline dashboard beside this script. No dependencies or credentials."""
import json
import urllib.request
from pathlib import Path
from datetime import datetime, timezone

BASE = "https://raw.githubusercontent.com/responsibleriley3621/roblox-niche-intelligence/master/data/rolimons/"
DEST = Path(__file__).resolve().with_name("Roblox-dashboard.html")


def download(name):
    with urllib.request.urlopen(BASE + name, timeout=30) as r:
        return r.read().decode("utf8")


def refresh(read=download, dest=DEST):
    meta = json.loads(read("index.json"))
    end = meta["latest"]
    series = []
    for day in meta["days"]:
        if datetime.fromisoformat(day).replace(tzinfo=timezone.utc).timestamp() + 86400 < end - 8*86400:
            continue
        for line in read(day + ".jsonl").splitlines():
            t, counts = json.loads(line)
            if end-8*86400 <= t <= end:
                series.append([t, counts])
    assert series and series[-1][0] == end, "Incomplete refresh. Try again after GitHub updates."
    assert len(series[-1][1]) == len(meta["places"])
    assert all(series[i][0] < series[i+1][0] for i in range(len(series)-1))
    page = dest.read_text(encoding="utf-8-sig")
    tag = '<script id="dataset" type="application/json">'
    head, tail = page.split(tag, 1)
    old, tail = tail.split("</script>", 1)
    if old and json.loads(old)["rows"][-1][0] > end:
        raise ValueError("Refusing older data")
    payload = json.dumps(dict(places=meta["places"], rows=series, chart_places=meta.get("chart_places", [])), ensure_ascii=False,
                         separators=(",", ":")).replace("<", "\\u003c")
    tmp = dest.with_suffix(".tmp")
    tmp.write_text(head+tag+payload+"</script>"+tail, encoding="utf8")
    tmp.replace(dest)
    print("Updated", len(series), "snapshots through", datetime.fromtimestamp(end,timezone.utc))


if __name__ == "__main__":
    refresh()
