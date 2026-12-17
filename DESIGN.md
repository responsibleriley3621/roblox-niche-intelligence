# Roblox niche intelligence DB — findings & proposed design

Research date: 2026-12-16. Every API claim below was tested live, not taken from docs.

## 1. Does something already exist? (mostly no)

| Tool | Verdict | Why |
|---|---|---|
| **roblox-trend-tracker** (GitHub, Sirrseals03) | **Closest match — read it, don't depend on it** | Hourly GH Actions collection, date-partitioned CSVs, niche taxonomy, trend signals, `ANALYST.md` for AI. But: **no LICENSE file** (= all rights reserved, not legally reusable), draft v0.1, 1 star, and only tracks games **≥300 CCU** |
| **RTrack** (rtrack.social) | Not viable as a feed | Has a historical API per its devforum post, but the free RapidAPI tier is ~10 requests/month. Site returns HTTP 403 to automated requests |
| **Rolimons** | Useful as a *cross-check only* | `api.rolimons.com/games/v1/gamelist` is keyless and works: 8,248 games, but only `[name, CCU, thumbnail]` and it's an opt-in list, so absence means nothing |
| **RoMonitor / Rotrends / RoWatcher** | No | Site up, no public API |
| **Official Roblox Creator Analytics** | No | Your own games only |
| SEO sites (lensblox, bloxbunny, intelbricks, rolearn, bloxguidesgg) | Ignore | Content farms; unverifiable self-reported numbers |

**Conclusion:** nothing turnkey gives queryable history + niche sizing + an AI-friendly interface.
The 300-CCU floor on the one close project is disqualifying for niche sizing — in our
"Battleground" probe, **57 of 203 games had zero players**. The dead long tail *is* the
saturation signal, so it cannot be filtered out.

Critically: **Roblox exposes only current values. History exists only if you sampled it.
Gaps can never be backfilled.** This is the single strongest argument for starting collection
early, even before the query layer is finished.

## 2. Verified API surface

| Endpoint | Gives | Batch limit (tested) |
|---|---|---|
| `games.roblox.com/v1/games?universeIds=` | playing, visits, favoritedCount, **genre_l1/genre_l2**, created, updated, creator, maxPlayers, description | **50** (51+ → HTTP 400 code 9) |
| `games.roblox.com/v1/games/votes?universeIds=` | upVotes, downVotes | **100** (101+ → 400) |
| `apis.roblox.com/search-api/omni-search` | keyword discovery, 40/page via `nextPageToken` | relevance feed, see caveat |
| `apis.roblox.com/explore-api/v1/get-sorts` | chart list: `top-trending`, `up-and-coming`, `top-playing-now`, `fun-with-friends`, `top-revisited` | — |
| `.../explore-api/v1/get-sort-content?sortId=` | ~97 games w/ playerCount + genreL1 | single page |
| `api.rolimons.com/games/v1/gamelist` | 8,248 games, CCU cross-check | whole list |

No auth, no API key, no cookie on any of the above.

**omni-search caveat:** it is a *relevance feed, not a substring filter*. A query with any real
word recommends forever (`zqx blorptastic simulator` → 1,500+ results, ~0 relevant). It is only
trustworthy when the feed **exhausts on its own** and the match count **plateaus**. "Battleground"
did both: exhausted at page 76, plateaued at 203 by page 50, reproduced exactly across two runs.
Always record `exhausted` and the convergence curve alongside any niche count.

## 3. Proposed design

**DuckDB over Parquet.** Single file, real SQL, no server, no daemon, column-store built for
exactly this time-series rollup shape, reads Parquet directly, and an AI agent can be handed the
schema and run SQL against it. Postgres/Timescale would mean running a server for a single-writer
workload; CSV-in-git (the trend-tracker approach) cannot be queried without loading everything.

```
roblox.duckdb
  games            -- dimension, slowly changing: universe_id PK, name, creator, genre_l1/l2,
                   -- created, max_players, first_seen, last_seen
  game_snapshots   -- fact, append-only: universe_id, ts, playing, visits, favorites,
                   -- up_votes, down_votes          <- the whole point; never updated in place
  game_name_history-- renames (a rename is a repositioning signal)
  niches           -- niche_id, definition (keyword | genre_l2 | manual set)
  niche_members    -- niche_id, universe_id, first_seen, last_seen
  niche_counts     -- niche_id, ts, total, exhausted, converged_at_page  <- search-derived size
  chart_positions  -- sort_id, universe_id, rank, ts  <- early-warning signal
  runs             -- audit: what ran, when, rows written, failures
```

**Tiered cadence** (the only volatile metric is `playing`; `visits`/`favorites` move slowly):
- top ~2k by CCU — hourly
- next ~10k — every 6h
- long tail — daily
- keyword niche sweeps — weekly (expensive: a converged sweep is ~76 requests)

At 50 IDs/request, a 20k-game universe is ~400 requests per full sweep.

**Rate limiting (measured 2026-12-16 — this CORRECTS an earlier note in this file that said
no rate limiting was observed; that applied only to omni-search, a different and far more
permissive host):**

`games.roblox.com/v1/games` returns on every response:

```
x-ratelimit-limit: 300, 300;w=60     300 requests per 60s window
x-ratelimit-remaining: 285           budget left in this window
x-ratelimit-reset: 44                seconds until refill
```

So the collector paces itself from the server's own budget rather than a guessed delay.
Two gotchas, both measured:

* A hard burst still trips 429 **even with budget remaining** — observed 429 after 21
  requests in 3.5s (~6 req/s). Stay under ~4 req/s.
* **Roblox 429s carry no `Retry-After` header.** Backoff is entirely the client's job;
  fall back to `x-ratelimit-reset`, or a full 60s window.

A 400-request sweep therefore takes ~2 minutes minimum (two rate windows). Hourly
sampling of 20k games is comfortably feasible; hourly sampling of 200k games is not.

Roblox has also published rate-limit tuning notices warning that bursts can trip limits
for third-party tools, so treat the ceiling as a moving target and always read the headers.

Storage in Parquet is ~1-2 GB/year at hourly granularity; downsample snapshots older than
~90 days to daily min/avg/peak.

## 3a. Legal posture (researched 2026-12-16 — NOT legal advice)

Governing text: Roblox Terms of Use, effective 2026-11-01, §9.2.

* **robots.txt does not forbid any of these endpoints.** `www.roblox.com/robots.txt`
  disallows ~30 paths, none of them ours; `games.roblox.com/robots.txt` and
  `apis.roblox.com/robots.txt` both 404, so there is no robots policy on the API hosts
  at all. That also means robots.txt grants no permission — it is simply silent.
* **§9.2 is the real exposure, and it is a contract question, not a criminal one.** It bars
  "harvest[ing] any Content or data on the Services for any purpose" and
  "access, reproduce, download, distribute, ... sell ... any part of the Service".
* **CFAA almost certainly does not apply** to public, unauthenticated endpoints
  (*Van Buren*, *hiQ v. LinkedIn* 9th Cir. 2022). But *hiQ* then **lost on breach of
  contract** on remand and settled for $500k with a permanent injunction — "CFAA doesn't
  apply" is not protection.
* **Roblox's stated direction is to close this off.** Its Data Stewardship post (2026-04-15)
  says it is "removing unauthenticated access" and reducing rate limits on cookie-based
  APIs, and that Open Cloud is the supported path. None of our four endpoints are named in
  the change plan yet. Assume they eventually will be.
* **No record found** of Roblox suing or sending C&Ds to a stats/analytics site. Rolimons
  has run openly since 2018. Enforcement to date is technical (rate limits, IP blocks),
  not legal. Tolerance is not a licence.

**Risk-reducing choices adopted in this design:**

1. **Drop creator name and ID** before any redistribution. They are personal data, many
   Roblox creators are minors, and "publicly available" is *not* a GDPR defence. This is
   also exactly the field class Roblox is most actively protecting. (We currently store
   them for private analysis; they must be stripped from anything published or sold.)
2. **Do not republish descriptions or thumbnails** — creator-authored and copyrightable.
   The *numbers* are facts and not copyrightable (*Feist*); the prose is not.
3. Sell derived insight (trends, niche sizing, rankings), never raw redistribution.
4. Honour `x-ratelimit-*`, back off on 429, send a clear User-Agent, no proxies or IP
   rotation, never scrape logged-in, never create accounts to scrape.
5. **Do not put "Roblox" in a product name.** Separate trademark risk from the data question.

Private research use: fine in practice, technically against §9.2, worst realistic case is
being blocked. Commercial resale: get a lawyer first.

## 3b. Market reality (researched 2026-12-16)

* **Solo/indie developers show no evidence of paying for market intelligence.** Median
  Roblox DevEx payout is ~$1,500/year across 42,000+ DevEx creators; 83% of creators are
  individuals. Every consumer-facing stats site (Rolimons, RoMonitor, Rotrends core) is
  free or ad-funded. Do not build a $5-25/month developer tool.
* **Brands and agencies do pay.** GEEIQ lists a platform plan from ~$12,500/year and raised
  ~$6.8M in 2026. The buyers are brands running Roblox activations, not game makers.
* **The direct competitor consolidated.** Gamebeast acquired RTrack (Jan 2026) — 7+ years
  of history and an AI research product, "Deep Aware", aimed at exactly market sizing.
* **Attrition is real.** Rotrends is shutting down; RTrack cancelled memberships before
  being acquired; Super Biz is winding down self-serve.
* **The gap is genuine but the buyer is the hard part.** Nobody found selling queryable
  historical *niche-level* data including dead/zero-CCU games, and no paid MCP for
  cross-market Roblox data. The data gap is real; the paying audience is unproven.

**Implication for this project: build it for private research first.** The collection cost
is near zero and the history compounds. Treat any commercial move as a separate decision
requiring customer validation with agencies/brands and a legal review.

**"What makes them stand out"** is a second layer on top of the metrics: description text,
game passes, badge award counts, thumbnail/icon features. Worth adding only after collection
is running — metrics first, because metrics are the part that is lost forever if not sampled.

**AI access:** expose the DuckDB as a read-only MCP server so Claude queries it directly in SQL,
rather than dumping CSVs into context.

## 4. Build order

1. Sampler + schema, writing `game_snapshots` — **start this first, history is the scarce asset**
2. Discovery: charts hourly + Rolimons + keyword sweeps → grows the tracked universe
3. Rollups + niche metrics (size, growth, saturation, like-ratio)
4. Read-only MCP for SQL-on-demand
5. Qualitative layer (passes, badges, thumbnails, descriptions)
