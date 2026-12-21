# Roblox niche intelligence

A sampler + queryable database for judging the size and saturation of Roblox game niches.

**Why it exists:** Roblox exposes only *current* values. There is no historical API.
History exists only because something sampled it, and a gap can never be backfilled.
So the collector runs on a schedule and never rewrites a past reading.

See [DESIGN.md](DESIGN.md) for the API research, measured rate limits, and the legal
and market findings behind the design.

## [Read the daily game ideas](reports/latest.md)

The [report archive](reports/) contains a dated Markdown report for each UTC day.
Open [the workflow](https://github.com/responsibleriley3621/roblox-niche-intelligence/actions/workflows/collect.yml)
to see collection status. The design notes and DuckDB commands below describe
the original research tools. The scheduled pipeline uses only Python 3.12.

## Search watchlist

The dashboard opens at 10+ current players. The shared Minimum players
control filters the market, niche comparisons, watchlist and CSV exports.
Select Any size to inspect quiet games and missing follow-ups. Collection
and saved history remain independent of this display filter.

Open the Search watchlist tab in Roblox-dashboard.html. The fixed group is
the 91 root places found outside the Rolimons list in the first five searches
on December 20, 2026. The initial titles and counts are from those searches.
Resolved universe IDs are stored alongside root place IDs in data/watchlist.json.

After the keyword search, the first two Roblox game-detail requests cover
the pins and trials in batches of up to 50 with no retries. A missing or mismatched result stays null. The 91 pinned
games retain their search baselines and 30 days of hourly history. Two also
have earlier verified archive readings.

### Nine rotating places

The other nine slots take previously untried, unsponsored keyword hits from
the last 72 hours, excluding current Rolimons listings and pinned games.
Each active trial must come from a different search phrase. A spare slot
waits for a new phrase if fewer than nine have eligible games. Pinned
games do not count against this limit. Search provides both IDs, so no
extra lookup is needed. Selection favors 20–999 concurrent players, then
other active games, then idle games. Within each group it favors keywords
that have waited longest for a trial, followed by recent search results.

The first rotation under this rule archived duplicate keyword trials early
and kept their readings. New trials run for 24 hours even if they leave
search. At the next run after expiry they move to Completed for 30 days.
The search count is a baseline, not necessarily the trial's first hour.
Each game owns its readings. The compact tested-ID map prevents repeats
after the readings age out. All watchlist views support CSV export.
The optional watchlist step does not block collection or daily reports.

### Rotating 50

A separate third Roblox game-detail request checks up to 50 more places
outside the current Rolimons list. The candidates come from the past 72
hours of search results. They need a valid universe ID and at least 10
players at the most recent known check or search. Pins and games already
used for trials are excluded. Each batch takes unmeasured games first,
then those checked least recently. Games with the same last check are
spread across keywords, with larger audiences first within each keyword.

The dashboard opens this group on the latest batch. Use the time menu to
see distinct games checked over the past 24 hours, 7 days or 30 days.
Readings belong to individual games, including gaps between visits. Date
ranges use the latest collector run as their endpoint. A quiet game can
return after a new qualifying search. A throttle stops further requests
for the run and leaves missing counts blank. Valid earlier batches survive.

There are at most five scheduled API calls per normal run (Rolimons, one
keyword search and three game-detail batches). At 24 complete runs per day
the extra batch provides 1,200 checks. The number of distinct games depends
on search results, repeat checks, rate limits and scheduling delays.

## How it runs

Every hour at :07 UTC, subject to GitHub scheduling delays, the public repository
uses a standard Linux runner. No AI credits, hosting subscriptions or API keys.

1. Save the public [Rolimons list](https://api.rolimons.com/games/v1/gamelist).
2. Search one of 48 rotating phrases from [keywords.py](rbx/keywords.py), oldest attempt
   first. Only the first page of unsponsored results is saved, in data/search.
   Missing or throttled searches are recorded and do not block the report.
3. The first successful capture each UTC day creates a dated report and updates
   [latest.md](reports/latest.md). Subsequent runs leave that report unchanged.
   The report compares the nearest prior-day reading within 90 minutes, counts
   repeated breakouts, and lists keyword results outside the current sample.
   The dashboard shows newer observations as they arrive.
4. Each idea comes from [an editable library](rbx/ideas.py), selected by median
   change in related title keywords. The ideas are prompts for playtests.
   Published examples are not evidence of low competition.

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

Default scope includes the whole current Rolimons list. Chart filters use
archived positions from before the switch. Unmatched places are discovery
candidates, not proof of never charting. A breakout needs at least 100 starting
players, 2x growth and 1,000 players at the end. Title patterns can overlap.
Emerging themes require five or more titles with starting counts of at least 100,
median growth of 20% or higher, at least three games up 25% or more, and positive
net gains. Inspect the underlying games before acting on a title pattern.
The default uses a 24-hour comparison within 90 minutes when possible, otherwise
the earliest loaded reading. Short intervals and repeated source counts can be noisy.

### Archived Roblox details

The workflow no longer runs game details, votes, charts or DuckDB. Their old
files remain available for historical research. Rolimons and search results
share root place IDs. Neither is used as a universe ID.

## Optional local research tools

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
players in a single game, while Sports showed 18% â€” same genre list, completely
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

The statistics themselves are facts and not copyrightable (*Feist*). DESIGN.md Â§3a has
the legal detail. Not legal advice.
