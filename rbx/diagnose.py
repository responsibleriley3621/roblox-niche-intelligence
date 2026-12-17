"""Small read-only connectivity check for Linux Actions runners."""
import json
import signal
import time
import uuid
from urllib.parse import urlencode

from . import api


class Deadline(Exception):
    pass


def expire(*_):
    raise Deadline("20 second wall-clock limit")


def main():
    signal.signal(signal.SIGALRM, expire)
    failed = []

    def probe(name, url, key, **params):
        time.sleep(1)
        print(f"Checking {name} {url}")
        client = api.Client(timeout=8)
        start = time.monotonic()
        signal.alarm(20)
        try:
            status, headers, body = client._raw(url + ("?" + urlencode(params) if params else ""))
            limits = {k: v for k, v in headers.items()
                      if "ratelimit" in k.lower() or k.lower() == "retry-after"}
            print(f"{name} HTTP {status} {time.monotonic()-start:.2f}s {len(body)} bytes {limits!r}")
            if status != 200:
                raise ValueError(f"HTTP {status}")
            rows = json.loads(body)[key]
            if not isinstance(rows, (list, dict)) or not rows:
                raise ValueError(f"empty or invalid {key}")
            print(f"{name} {key} count={len(rows)}")
            return rows
        except Exception as exc:
            print(f"{name} failed after {time.monotonic()-start:.2f}s {exc!r}")
            failed.append(name)
            return []
        finally:
            signal.alarm(0)
            client.close()

    session = str(uuid.uuid4())
    sorts = probe("charts", api.SORTS_URL, "sorts", sessionId=session)
    sort = next((s["sortId"] for s in sorts if isinstance(s, dict)
                 and s.get("sortId") and s.get("contentType") != "Filters"), None)
    if sort:
        probe("chart-content", api.SORT_CONTENT_URL, "games", sessionId=session, sortId=sort)
    else:
        print("chart-content skipped because no chart ID was available")
        failed.append("chart-content")
    probe("games", api.GAMES_URL, "data", universeIds="920587237")
    probe("votes", api.VOTES_URL, "data", universeIds="920587237")
    probe("search", api.SEARCH_URL, "searchResults", sessionId=str(uuid.uuid4()),
          searchQuery="obby", pageType="all")
    probe("Rolimons", api.ROLIMONS_URL, "games")
    if failed:
        raise SystemExit("Failed or skipped: " + ", ".join(failed))


if __name__ == "__main__":
    main()
