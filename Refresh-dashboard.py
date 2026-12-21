"""Build an offline dashboard beside this script. No dependencies or credentials."""
import json
import urllib.request
import urllib.parse
from pathlib import Path
from datetime import datetime, timezone

BASE = "https://raw.githubusercontent.com/responsibleriley3621/roblox-niche-intelligence/{revision}/data/rolimons/"
DEST = Path(__file__).resolve().with_name("Roblox-dashboard.html")


def revision_reader():
    url = "https://api.github.com/repos/responsibleriley3621/roblox-niche-intelligence/commits/master"
    with urllib.request.urlopen(urllib.request.Request(url, headers={"Accept": "application/vnd.github.sha"}), timeout=30) as r:
        sha = r.read().decode("ascii").strip()
    if len(sha) != 40 or not all(ch in "0123456789abcdef" for ch in sha):
        raise ValueError("No GitHub revision")
    return lambda name: download(name, sha)


def download(name, sha):
    with urllib.request.urlopen(urllib.parse.urljoin(BASE.format(revision=sha), name), timeout=30) as r:
        return r.read().decode("utf8")


def refresh(read=None, dest=DEST):
    read = read or revision_reader()
    meta = json.loads(read("index.json"))
    if not meta.get("chart_places"):
        raise ValueError("Chart mapping unavailable. Retry when GitHub has refreshed its cache.")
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
    watch = json.loads(read("../watchlist.json"))
    if len(watch["games"]) != 91 or any(len(v)!=91 for _,v in watch["rows"]):
        raise ValueError("Incomplete watchlist file")
    trials = watch.get("trials", [])
    if sum("ended" not in g for g in trials) > 9 or any(
            not isinstance(g.get("readings"), list) for g in trials):
        raise ValueError("Invalid rotating trials")
    rotating = watch.get("rotation", [])
    if (len({g["place"] for g in rotating}) != len(rotating)
            or any(not g.get("readings") or any(
                type(t) is not int or t < g["at"] or (i and t <= g["readings"][i-1][0])
                or (n is not None and (type(n) is not int or n < 0))
                for i, (t, n) in enumerate(g["readings"])) for g in rotating)
            or sum(g["readings"][-1][0] == watch["rows"][-1][0] for g in rotating) > 50):
        raise ValueError("Invalid rotation history")
    payload = json.dumps(dict(watch=watch, places=meta["places"], rows=series, chart_places=meta.get("chart_places", [])), ensure_ascii=False,
                         separators=(",", ":")).replace("<", "\\u003c")
    tmp = dest.with_suffix(".tmp")
    tmp.write_text(head+tag+payload+"</script>"+tail, encoding="utf8")
    tmp.replace(dest)
    print("Updated", len(series), "snapshots through", datetime.fromtimestamp(end,timezone.utc))


if __name__ == "__main__":
    refresh()
