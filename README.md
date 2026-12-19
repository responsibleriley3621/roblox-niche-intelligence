# Roblox niche intelligence

A sampler + queryable database for judging the size and saturation of Roblox game niches.

**Why it exists:** Roblox exposes only *current* values. There is no historical API.
History exists only because something sampled it, and a gap can never be backfilled.
So the collector runs on a schedule and never rewrites a past reading.

See [DESIGN.md](DESIGN.md) for the API research, measured rate limits, and the legal
and market findings behind the design.

## How it runs

Hourly on the public repository's standard GitHub Actions runner. No paid
hosting, database or API keys. GitHub may delay or skip scheduled jobs.

1. `python -m rbx.discovery` reads the [Rolimons list](https://api.rolimons.com/games/v1/gamelist)
   once and commits it before any Roblox calls. The list is a sample, not all
   Roblox games. Counts can lag. Timestamps are UTC retrieval times.
2. The existing Roblox sample runs separately for chart-verified games.
   If discovery fails, the detail pass can still run and the job reports failure.

### Discovery data

`data/rolimons/index.json` stores stable pairs of place ID and latest title.
Each YYYY-MM-DD.jsonl line contains [UTC epoch seconds, player counts in index
order]. Null or a missing tail means unobserved. Zero means measured idle.
The two initial rows were imported from the original local Rolimons captures
at 04:17 UTC Dec 17 and 23:52 UTC Dec 18, 2026. No estimated history.
Place IDs must never be sent to the Roblox universe details endpoint.

### Breakout dashboard

Download [Roblox-dashboard.html](Roblox-dashboard.html) and open it locally.
The repository template fetches public data on open. For an offline copy, save
[Refresh-dashboard.py](Refresh-dashboard.py) beside it and run
`python Refresh-dashboard.py` (Python 3.10+, standard library only).
The embedded copy has a manual refresh button and retains eight days of history.
The original DuckDB export stays separate.

Default scope excludes root place IDs from previously recorded Roblox chart
positions, using the last committed detail pass. Unmatched places are discovery
candidates, not proof of never charting. A breakout needs at least 100 starting
players, 2x growth and 1,000 players at the end. Title patterns can overlap.
Emerging themes require five or more titles with starting counts of at least 100,
median growth of 20% or higher, at least three games up 25% or more, and positive
net gains. Inspect the underlying games before acting on a title pattern.
The default uses a 24-hour comparison within 90 minutes when possible, otherwise
the earliest loaded reading. Short intervals and repeated source counts can be noisy.

### Roblox detail data

GitHub runs `python -m rbx --delay 1 cycle --small` hourly. Each run attempts
up to six batches of 50 games, with the oldest readings first within each group.

- Up to four batches of popular games (5,000 or more concurrent players).
- One batch of new Roblox chart entries. Refresh chart positions every six
  hours or when the manual seed checkbox is selected. If no new entries are
  waiting, use that slot for more tracked games.
- One batch of other tracked games, plus unused popular slots.

Only games verified by Roblox chart positions are eligible. This excludes
legacy test records without deleting them. For analysis, filter games and
snapshots by `universe_id IN (SELECT universe_id FROM chart_positions)`.
Rolimons list keys are place IDs and cannot be used directly as universe IDs.

A rate limit stops the run early. Completed batches are saved together at the
end of the run. A run with no readings fails. The next run uses saved snapshot
times to prioritize games that have waited longest. There is no guarantee that
every game gets sampled each hour or day. The local `cycle` command without
`--small` retains its original full schedule.

## Setup

```powershell
pip install duckdb
python -m rbx init
```

## Use

```powershell
python -m rbx discover --charts            # seed from the public charts (~340 games)
python -m rbx discover --keyword Battleground
python -m rbx sample --all                 # one timestamped reading per tracked game
python -m rbx sample --tier 1              # hourly tier only (>=5000 CCU)
python -m rbx stats
python -m rbx query "SELECT ..."
```

Cadence tiers are assigned automatically by CCU, because `playing` is the only
fast-moving metric: tier 1 >=5000 (hourly), tier 2 >=300 (6-hourly), tier 3 the tail (daily).

## Example: which niches are winner-take-all?

```sql
SELECT g.genre_l2 AS niche,
       count(*) AS games,
       sum(s.playing) AS ccu,
       round(100.0*max(s.playing)/sum(s.playing),1) AS top_game_pct
FROM games g JOIN game_snapshots s USING (universe_id)
GROUP BY 1 HAVING count(*) >= 4 ORDER BY ccu DESC;
```

`top_game_pct` is the useful column: Turn-based RPG showed **98%** of its concurrent
players in a single game, while Sports showed 18% — same genre list, completely
different prospect for a new entrant.

## Two things that will bite you

1. **omni-search is a relevance feed, not a substring filter.** It keeps recommending
   past the point of relevance, so a result count is only meaningful when the feed
   *exhausts by itself* and the match count plateaus. `niche_counts.exhausted` records
   this; a count from a capped crawl is not comparable to a converged one.
2. **`/v1/games` is rate limited to 300 req/60s** and its 429s carry **no `Retry-After`**.
   The client paces from `x-ratelimit-remaining` / `x-ratelimit-reset`. A hard burst
   trips 429 even with budget left, so stay under ~4 req/s.

## What is and isn't published

`rbx export` is the publishing boundary and scrubs as it writes, so the committed
`data/` never contains:

* **Individual creators' names and IDs.** Roblox creators are often minors, and public
  availability is not a lawful basis under GDPR. Group (studio) creators are kept --
  organisations, not individuals.
* **Game descriptions.** Creator-authored prose: copyrightable, and not ours to
  redistribute. They also leak individuals indirectly -- one real row read "Game made by
  <username> and <username>" while its creator field had been correctly scrubbed.

Both remain in your local `roblox.duckdb` for analysis. They are simply never published.

Game *names* are published: they are titles of works and essential to niche matching.

The statistics themselves are facts and not copyrightable (*Feist*). DESIGN.md §3a has
the legal detail. Not legal advice.
