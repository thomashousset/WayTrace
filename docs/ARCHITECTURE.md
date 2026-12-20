# WayTrace Architecture

## Overview

```
Client (Browser / curl)
    │
    ▼
┌──────────────────────────────────────────────┐
│  FastAPI (main.py)                           │
│  Serves the frontend files + the API         │
│  Host and origin checks, CORS, CSP,          │
│  body-size cap, compression, cache headers   │
├──────────────────────────────────────────────┤
│  Routers                                     │
│  ├── scan.py       preflight, scan, jobs     │
│  ├── health.py     health, stats, status     │
│  ├── public.py     /s/{url_id}, search,      │
│  │                 exports, URL inventory,   │
│  │                 comparison, local scans   │
│  └── selfhost_config.py   /api/config        │
├──────────────────────────────────────────────┤
│  State                                       │
│  ├── store.py   in-memory job index + queue  │
│  └── db.py      SQLite (jobs, findings,      │
│                 page FTS, URL inventories,   │
│                 app_state KV)                │
├──────────────────────────────────────────────┤
│  Scan Pipeline (run_scan)                    │
│  ┌────────────────────────────────┐          │
│  │ 1. CDX index      (cdx.py)     │          │
│  │ 2. Smart filter   (filters.py) │          │
│  │ 3. Scrape         (scraper.py) │          │
│  │ 4. Extract        (extractor/) │          │
│  └────────────────────────────────┘          │
└──────────────────────────────────────────────┘
    │
    ▼
archive.org (CDX API + Wayback Machine)
```

## Scan Pipeline

1. **CDX query** (`services/cdx.py`): ask the archive.org CDX API for the
   captures of the domain. The query carries no server-side filter: it is
   bounded by `limit`, collapsed to one capture per URL and month (one per
   URL in the fallback query sent when that one fails), paginated via
   resumeKey, and its answer is cached on disk for six hours. The rows
   that are not a `text/html` capture answered `200` are dropped on our side
   (`filters.is_usable_capture`), after every row, those included, has been
   counted into the URL inventory (see [URL inventory](#url-inventory)).
2. **Smart filter** (`services/filters.py`): score each path by OSINT value,
   apply the depth preset and date range, and select a diverse,
   year-proportional set of snapshots within the cap budget.
3. **Download** (`services/scraper.py`): fetch the selected pages from the
   Wayback Machine, as the bytes the site sent (`id_` captures). See
   [Downloading the pages](#downloading-the-pages) below.
4. **OSINT extraction** (`services/extractor/`): a package with one module per
   category, 48 categories total, orchestrated by `extract.py` and
   `finalize.py`. Parsing uses regex + selectolax DOM. Every extracted entity
   carries `first_seen`, `last_seen` and `occurrences`; `highlights.py` ranks
   the notable findings.

Steps 3 and 4 overlap: each page is handed to the extraction as it arrives,
so findings start appearing while pages are still coming in.

## URL inventory

`services/url_inventory.py` turns the rows of the capture index into one line
per address: first and last capture, number of captures, MIME types, the
statuses over time, distinct digests, the kind of file, a flag on obviously
sensitive names, and a state (`live`, `removed`, `gone_quiet`, `never_ok`;
the rule is in the module and in [API.md](API.md#url-inventory)). It sends
nothing: the rows are the ones the index request brings anyway.

- **Where it is built.** In `services/cdx.py`, while the index is read: each
  page of rows, once parsed, is handed to a `url_inventory.Builder` (in a
  thread) before the usable captures are picked out, the resume pages too.
  The builder does not keep the rows: each one becomes 18 bytes in four flat
  arrays, and each address an entry keyed by a hash of its normalised form.
  When the index has been read, each address's captures are sorted, its
  state decided, the `URL_INVENTORY_MAX` (25 000) addresses that matter most
  kept, and the result written straight into a compressed stream. Measured
  on a 37 500-row index: 4.5 MB while it is read, 7.4 MB at the peak, about
  0.7 s of CPU, 0.33 MB kept; on 500 000 rows, 34 MB, 44 MB and 0.4 MB.
- **Where it is kept.** Beside the cached index, in a file of its own
  (`<domain>~inventory.json.gz`), so the preflight, which reads the index on
  every look at the scope page, never loads it. A scan that was handed its
  captures by the scope page does not read the index, and takes the
  inventory from there; none is asked for when there is none. The file goes
  with its index: same age bound, same size bound, deleted when the last
  scan of the domain is.
- **Where it is stored.** At the end of the scan the pages it downloaded are
  marked on it (downloaded, and read in full), and it is stored compressed,
  one row per scan, in the `scan_urls` table: written once, read whole by
  the listing, the exports and the comparison, 15 to 35 bytes an address
  on the synthetic indexes measured.
  `meta.urls` carries its totals. It is deleted with the scan, and swept
  with the expired ones.
- **Comparing two scans** (`services/scan_compare.py`) reads both stored
  inventories: the record of the pages each scan read is what tells "this
  page was not read again" from "this page was read again without the
  value".

## Downloading the pages

- **Order.** The selection is sorted by date, and the downloads start in a
  spread order over it (bit-reversed indexes): any prefix of the run covers
  the whole period. A scan cut short thins every period a little instead of
  losing its most recent years.
- **Whole pages.** A body is read to its end, up to 10 MB. A longer page is
  cut there, and a transfer that breaks off keeps what arrived; both are kept
  and counted (`pages_truncated` in the scan's meta), and neither is asked
  for again.
- **Reused connections.** One HTTP session per scan, with keep-alive. Because
  bodies are read to the end, the short body of a 404 and the body of a
  redirect included, a connection goes back to the pool and serves the next
  request instead of costing a TCP and TLS handshake per page.
- **Redirects** are followed by hand, at most five, only to an archive.org
  host, over HTTPS on the default port (`services/net_guard.py`). Each hop
  takes its own rate token.
- **Encoding.** `id_` captures come in the site's own encoding. A page is
  decoded from, in order: a byte-order mark, the charset of the original
  `Content-Type` header, the charset declared in the first 4096 bytes of the
  document, then UTF-8 if the bytes are UTF-8 and Windows-1252 otherwise. A
  declaration is not believed against the bytes.
- **Concurrency and rate.** `MAX_CONCURRENT_SCRAPES` requests per scan (4),
  `ARCHIVE_GLOBAL_CONCURRENCY` for the whole process (3), a random delay
  before each request (`SCRAPE_DELAY_MIN` to `SCRAPE_DELAY_MAX`), and one
  token bucket that every request to archive.org draws from: pages, redirect
  hops, index requests and favicons alike.
- **A pause is for everyone.** A `429`, or a `503` that carries
  `Retry-After`, on a page or on an index request, halves the rate and holds
  every request of the process, queued pages and other scans included, for
  the time asked (kept between 2 seconds and 10 minutes), or for our own
  back-off when none is given. The bucket comes out of a pause empty, so
  requests resume one at a time. A connection cut or a timeout also holds
  every request, for a few seconds, and counts towards the circuit breaker.
  Changing a setting does not lift a pause in progress.
- **Giving up.** When archive.org refuses connections outright (two refusals
  open the breaker), the pages left are marked `blocked` and the scan ends
  with what it has. When it cuts the connection on nearly every request (ten
  cuts or more, and ten for each page downloaded), the scan stops asking and
  the pages left are marked `abandoned`.
- **Bounded backlog.** Extraction can be slower than the download. The HTML
  downloaded and not yet extracted is capped at 8 million characters: past
  it no new request is sent until the extraction catches up, so a slow
  extraction slows the download down instead of filling the memory. Pages go
  to the extraction thread in batches of 25, or 2 million characters.
- **Inside the timeout.** The download stops five minutes before
  `SCAN_TIMEOUT_SECONDS` (or at 80 % of it, whichever comes later), so the
  scan ends with what it fetched, and the extraction stops taking pages when
  one minute is left (or 5 % of the timeout, if that is less) for the
  finalisation. Pages downloaded but not extracted are counted
  (`pages_unextracted`), the scan is saved as partial
  (`truncation_reason: "extract_budget"`), and the report says so.

## archive.org Politeness

The request rate is driven by an adaptive AIMD governor
(`services/archive_rate.py`): it starts at `ARCHIVE_RATE_PER_MINUTE` (75),
creeps up by `ARCHIVE_RATE_STEP` after `ARCHIVE_RATE_INCREASE_INTERVAL` clean
seconds, and is multiplied by `ARCHIVE_RATE_DECREASE_FACTOR` (0.5) the moment
archive.org refuses a connection or asks to slow down, within
[`ARCHIVE_RATE_MIN`, `ARCHIVE_RATE_MAX`] (20 to 80). The same module holds
the pauses described above.

`services/archive_health.py` is the circuit breaker. Five failures in two
minutes, or half of the last twenty answers failed, pause every scan for
three minutes. Two refused connections count as a block of this server's
address: the pause then starts at `ARCHIVE_HARD_COOLDOWN_BASE` (2 minutes) and
doubles while refusals recur, up to `ARCHIVE_HARD_COOLDOWN_MAX` (30 minutes).
While the breaker is open no new scan is accepted.

Every instance sends a stable, identifiable User-Agent
(`services/identity.py`) with a link to this project and an optional operator
contact.

## State and Persistence

- `store.py` keeps an in-memory index of live jobs for cheap progress polling,
  plus the scan queue (one scan runs at a time by default; the rest wait).
- `db.py` persists everything in SQLite: finished scans and their findings,
  full-text search over the scraped pages, the URL inventory of each scan
  (`scan_urls`), and an `app_state` key/value table (instance settings,
  runtime config overrides).
- The queue is restart-proof: queued and running jobs persist their submission
  and are re-enqueued on startup under the same `job_id` / `url_id`.
- A finished scan is addressed by its `url_id`, a 24-char random token
  generated server-side.
- Scans expire after `SCAN_RETENTION_DAYS` (14 by default, 0 keeps them
  forever). Within that window, re-submitting the same domain returns the
  existing scan unless `force` is set.

## Frontend

A single-page vanilla JS app (`frontend/index.html`, `app.js`, `styles.css`)
served by the backend itself, with its fonts: no build step, no framework, no
third-party host. Progress is polled from `/api/s/{url_id}`, every second
while a scan runs and every two seconds while it waits; the report offers
filtering, full-text search and JSON / CSV / standalone-HTML export. The UI
is bilingual (English / French) and themeable.

## Key Design Decisions

- **SQLite over a database server**: one container, one volume, no extra
  dependency. WAL journal, accessed via `aiosqlite`.
- **Async everything**: FastAPI + aiohttp, no blocking calls in the event loop.
- **No server-side CDX filter**: a `filter=` on the query keeps archive.org
  from stopping at `limit`, so it walks the whole index of the domain; small
  indexes then took longer than the deadline. The rows are filtered here
  instead, at the cost of transferring some that are discarded.
- **Adaptive rate control**: an AIMD governor instead of fixed delays, so the
  scan is as fast as archive.org tolerates that day, and no faster.
- **selectolax**: C-based HTML parser, significantly faster than
  BeautifulSoup.
- **Preflight step**: a cheap CDX-only call (`/api/scan/preflight`) lets the
  user see how large a domain is and tune depth / dates / cap before the real
  scan.
