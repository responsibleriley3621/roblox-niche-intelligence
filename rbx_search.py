#!/usr/bin/env python3
"""Count Roblox game-search results for one or more query strings.

Uses the undocumented but public omni-search endpoint that the Roblox website
itself calls. No auth, no cookie, no API key -- sessionId is any GUID.

IMPORTANT CAVEAT
----------------
omni-search is a relevance-ranked recommendation feed, NOT a substring filter.
It does not return "games whose name matches X". A query containing any real
word keeps returning recommendations more or less indefinitely:

    'zqx blorptastic'           ->  95 results,    0 with the string in the name
    'zqx blorptastic simulator' -> 1500+ results,  ~0 relevant (it recommends
                                   simulators forever, because "simulator" is
                                   a real token)

So `returned` measures how deep the feed goes, not how many games match.
Use the `matching` column if you want a number that means what you expect.

There is no total-count field in the response, so counting means paginating
until nextPageToken runs out. Always keep --max-pages capped: a broad query
will not terminate on its own.

Usage:
    python -I rbx_search.py "tower of hell" "brookhaven"
    python -I rbx_search.py --max-pages 25 --names "obby"
    python -I rbx_search.py --json "tower of hell" > out.json
"""

import argparse
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

# Roblox game names are full of emoji; Windows consoles default to cp1252 and
# would crash on them. `python -I` ignores PYTHONIOENCODING, so fix it here.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

API = "https://apis.roblox.com/search-api/omni-search"
PAGE_SIZE = 40  # the endpoint's fixed page size; a `limit` param is ignored


def search(query, max_pages=10, delay=0.4, progress=False):
    """Paginate omni-search for `query`. Returns (items, pages, hit_end)."""
    session = str(uuid.uuid4())
    token, pages, items = "", 0, []
    hit_end = False

    while pages < max_pages:
        params = {"searchQuery": query, "sessionId": session, "pageType": "all"}
        if token:
            params["pageToken"] = token
        req = urllib.request.Request(
            API + "?" + urllib.parse.urlencode(params),
            headers={"Accept": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                data = json.load(r)
        except urllib.error.HTTPError as e:
            print(f"  HTTP {e.code} on page {pages + 1}; stopping", file=sys.stderr)
            break
        except urllib.error.URLError as e:
            print(f"  network error on page {pages + 1}: {e.reason}", file=sys.stderr)
            break

        got = [
            c
            for group in data.get("searchResults", [])
            for c in group.get("contents", [])
            if c.get("contentType") == "Game"
        ]
        items += got
        pages += 1
        if progress:
            print(f"  page {pages}: +{len(got)} (running {len(items)})")

        token = data.get("nextPageToken") or ""
        if not token or not got:
            hit_end = True
            break
        time.sleep(delay)

    return items, pages, hit_end


def summarize(query, items, pages, hit_end):
    uniq = {i["universeId"]: i for i in items}
    matching = [i for i in uniq.values() if query.lower() in i.get("name", "").lower()]
    return {
        "query": query,
        "returned": len(items),
        "unique": len(uniq),
        "matching": len(matching),
        "pages": pages,
        "exhausted": hit_end,
        "matches": [
            {
                "name": i["name"],
                "universeId": i["universeId"],
                "rootPlaceId": i.get("rootPlaceId"),
                "playerCount": i.get("playerCount"),
                "url": "https://www.roblox.com" + i.get("canonicalUrlPath", ""),
            }
            for i in matching
        ],
    }


def main():
    ap = argparse.ArgumentParser(
        description="Count Roblox game-search results for a string.",
        epilog="Note: omni-search is a relevance feed, not a substring filter. "
        "See the module docstring.",
    )
    ap.add_argument("queries", nargs="+", help="search string(s)")
    ap.add_argument(
        "--max-pages",
        type=int,
        default=10,
        help=f"pages to fetch per query, {PAGE_SIZE} results each (default: 10). "
        "Broad queries never terminate, so keep this capped.",
    )
    ap.add_argument(
        "--delay", type=float, default=0.4, help="seconds between pages (default: 0.4)"
    )
    ap.add_argument(
        "--names", action="store_true", help="list the name-matching games"
    )
    ap.add_argument("--progress", action="store_true", help="show per-page counts")
    ap.add_argument("--json", action="store_true", help="emit JSON instead of a table")
    args = ap.parse_args()

    results = []
    for q in args.queries:
        if args.progress:
            print(f"query: {q!r}")
        items, pages, hit_end = search(
            q, max_pages=args.max_pages, delay=args.delay, progress=args.progress
        )
        results.append(summarize(q, items, pages, hit_end))

    if args.json:
        json.dump(results, sys.stdout, indent=2, ensure_ascii=False)
        print()
        return

    width = max(len(r["query"]) for r in results) + 2
    print(f"{'query':<{width}} {'returned':>8} {'unique':>7} {'matching':>8} {'pages':>6}  end")
    print("-" * (width + 42))
    for r in results:
        print(
            f"{r['query']:<{width}} {r['returned']:>8} {r['unique']:>7} "
            f"{r['matching']:>8} {r['pages']:>6}  {'yes' if r['exhausted'] else 'capped'}"
        )
    if args.names:
        for r in results:
            print(f"\nname matches for {r['query']!r}:")
            if not r["matches"]:
                print("  (none)")
            for m in r["matches"]:
                print(f"  {m['name']}  [{m['playerCount']} playing]  {m['url']}")


if __name__ == "__main__":
    main()
