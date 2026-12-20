"""Daily report from saved observations only. No model calls or external services."""
import datetime as dt
import json
import re
import statistics
from pathlib import Path
from .ideas import IDEAS
from .keywords import recent

UTC = dt.timezone.utc


def stamp(t):
    return dt.datetime.fromtimestamp(t, UTC).strftime("%b %d %H:%M UTC")


def game(pid, name):
    assert str(pid).isdigit()
    label = re.sub(r"([\\*_\x60\[\]<>|@])", r"\\\1", " ".join(name.split()))
    return f"[{label}](https://www.roblox.com/games/{pid})"


def read_counts(root):
    meta = json.loads((root / "index.json").read_text(encoding="utf8"))
    rows = []
    for day in meta["days"][-4:]:
        for line in (root / (day + ".jsonl")).read_text(encoding="utf8").splitlines():
            t, a = json.loads(line)
            rows.append((t, {k: n for (k, _), n in zip(meta["places"], a) if n is not None}))
    return dict(meta["places"]), rows


def match(rows, t):
    nearest = min(rows, key=lambda r: abs(r[0] - t + 86400))
    return nearest if abs(nearest[0] - t + 86400) <= 5400 else (None, {})


def breakout(a, b):
    return a is not None and a >= 100 and b is not None and b >= max(1000, 2*a)


def render(names, rows, searches):
    searches = list(searches)
    t, now = rows[-1]
    day = dt.datetime.fromtimestamp(t, UTC).date()
    earlier, old = match(rows, t)
    common = now.keys() & old.keys()
    gained = sorted((p for p in common if breakout(old[p], now[p])),
                    key=lambda p: now[p]-old[p], reverse=True)
    checks = []
    for ts, cur in reversed(rows):
        if ts < t-5*3600:
            break
        if checks and (checks[-1][0]-ts < 1800 or checks[-1][1] == cur):
            continue
        bt, prev = match(rows, ts)
        if bt and all(check[2] != bt for check in checks):
            checks.append((ts, cur, bt, prev))
        if len(checks) == 3:
            break
    repeat = [p for p in gained if len(checks)==3 and
              all(breakout(prev.get(p), cur.get(p)) for _,cur,_,prev in checks)]
    out = [f"# Roblox discovery · {day}", "",
           f"**{len(now):,} Rolimons listings** at {stamp(t)}. "
           "Counts are concurrent players in the tracked sample. Roblox-wide coverage is unknown.", ""]
    if earlier:
        out += [f"Compared with {stamp(earlier)}, **{len(gained)} breakouts** among "
                f"{len(common):,} matched listings. **{len(repeat)}** passed at three checks."
                if len(checks)==3 else f"Compared with {stamp(earlier)}, **{len(gained)} breakouts**. "
                "Too few distinct checks to assess repeat growth.", ""]
    else:
        out += ["No comparable reading within 90 minutes of yesterday’s time. Growth is unavailable.", ""]
    out += ["## Most played across the whole sample", "",
            "| Game | Players | Change vs yesterday |", "|---|---:|---:|"]
    for p in sorted(now, key=now.get, reverse=True)[:5]:
        diff = f"{now[p]-old[p]:+,}" if p in old else "—"
        out.append(f"| {game(p,names[p])} | {now[p]:,} | {diff} |")
    out += ["", "## Prototype ideas", "",
            "Ranked by median change across title matches. Rising themes need 10% median growth and three growing games. Other ideas are exploratory.", ""]
    themes = []
    for query, (pattern, *_) in IDEAS.items():
        hits = [p for p in common if old[p] >= 100 and
                re.search(r"\b(?:"+pattern+r")\b", re.sub(r"\[.*?\]", "", names[p]), re.I)]
        if len(hits) < 3:
            continue
        med = statistics.median(100*(now[p]/old[p]-1) for p in hits)
        rising = [p for p in hits if now[p]>old[p]]
        lead = max(hits,key=lambda p:now[p]-old[p])
        themes.append((med, query, len(hits), len(rising), lead))
    ranked = sorted(themes,reverse=True)
    chosen = []
    for item in ranked:
        if item[-1] not in {r[-1] for r in chosen}:
            chosen.append(item)
        if len(chosen)==3:
            break
    for med,q,n,up,p in chosen:
        title, pitch, test = IDEAS[q][1+day.toordinal()%2]
        signal = "Rising" if med>=10 and up>=3 else "Exploratory"
        extra = {pid for r in searches if r["query"]==q and t-86400 <= r["at"] <= t+600
                 for pid in r["games"] if pid not in now}
        context = f" Search also found {len(extra)} places outside the list." if extra else ""
        out += [f"### {title}", "", pitch, "",
                f"**{signal} · {q}** — {up} of {n} titles grew. Median change {med:+.1f}%. "
                f"Example: {game(p,names[p])} went from {old[p]:,} to {now[p]:,}.{context}",
                "", f"**First playtest** — {test}", ""]
    if not chosen:
        out.append("Insufficient matched titles for evidence-based ideas today.")
    out += ["## Breakouts to inspect", "",
            "At least 100 players yesterday, at least double that figure and 1,000+ now. "
            "Repeat means three distinct paired checks in the last five hours, at least 30 minutes apart.", ""]
    for p in sorted(gained, key=lambda p:p not in repeat)[:10]:
        out.append(f"- {game(p,names[p])} · {old[p]:,} → **{now[p]:,}** "
                   f"({now[p]/old[p]:.1f}×)" + (" · repeat" if p in repeat else ""))
    if not gained:
        out.append("No qualifying comparisons.")
    if earlier:
        added = sorted(now.keys()-old.keys(), key=now.get, reverse=True)
        out += ["", f"## {len(added)} listings absent from yesterday’s comparison", "",
                "These can be older games added to the sample.", ""]
        out.extend(f"- {game(p,names[p])} · {now[p]:,}" for p in added[:8])
    attempts = [r for r in searches if t-86400 <= r["at"] <= t+600]
    found = {}
    for r in attempts:
        for p,(name,n) in r["games"].items():
            if p not in now:
                found[p] = (name,n,r["query"],r["at"])
    out += ["", "## Targeted searches beyond Rolimons", "",
            f"{sum(bool(r['games']) for r in attempts)} of {len(attempts)} attempts returned games in the last day. "
            f"**{len(found)} distinct places outside the current list.** "
            "Showing 20–999 player games first, then other matches. Counts are from Roblox at search time.", ""]
    for p,(name,n,q,ts) in sorted(found.items(),key=lambda x:(not 20<=x[1][1]<1000,-x[1][1]))[:12]:
        out.append(f"- {game(p,name)} · {n:,} players · {q} · {stamp(ts)}")
    if not found:
        out.append("No additional places observed. Missing search results do not imply low competition.")
    out += ["", "## Reading the evidence", "",
            "Sources: [Rolimons](https://www.rolimons.com/games) and the first page of each Roblox search. "
            "One root place ID per listing. Search order reflects relevance, not an exhaustive market count. "
            "Title patterns can overlap. Theme comparisons require at least three games starting at 100+ players. "
            "Updates, events, and time of day can shift player counts. Ideas rotate from an editable prompt library.", ""]
    return "\n".join(out)


def generate(data=Path("data"), reports=Path("reports")):
    names, rows = read_counts(data/"rolimons")
    now = dt.datetime.fromtimestamp(rows[-1][0], UTC)
    archive = reports / f"{now.date()}.md"
    if archive.exists():
        print(f"Report already saved for {now.date()}")
        return
    text = render(names, rows, recent(now, data/"search"))
    reports.mkdir(parents=True, exist_ok=True)
    for path in (archive, reports/"latest.md"):
        path.write_text(text,encoding="utf8")
    print(f"Wrote {archive}")


if __name__ == "__main__":
    generate()
