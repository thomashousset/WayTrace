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
│  ├── crossscan.py  values shared by scans    │
│  ├── changes.py    what changed on a page    │
│  ├── watched.py    what terms are compared   │
│  │                 with, in the browser      │
│  ├── scan_archive.py   a scan in one file    │
│  ├── site_files.py scripts, sitemaps to read │
│  ├── demo.py       captures of the sample    │
│  └── selfhost_config.py   /api/config        │
├──────────────────────────────────────────────┤
│  State                                       │
│  ├── store.py   in-memory job index + queue  │
│  └── db.py      SQLite (jobs, findings,      │
│                 page FTS, URL inventories,   │
│                 values shared by the scans,  │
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
   bounded by `limit`, collapsed to one capture per URL and month, paginated
   via resumeKey, and its answer is cached on disk for six hours. archive.org
   turns a request away with a `503` after five seconds when it is busy, and
   may take a minute to answer: the query is sent four times at most, within
   105 s, and a slow answer is waited for up to 90 s. The rows
   that are not a `text/html` capture answered `200` are dropped on our side
   (`filters.is_usable_capture`), after every row, those included, has been
   counted into the URL inventory (see [URL inventory](#url-inventory)).
2. **Smart filter** (`services/filters.py`): score each path by OSINT value,
   apply the depth and date range, and select a diverse, year-proportional set
   of snapshots within the cap (`quick`: 500 pages; `standard`: 50 captures a
   year at most, evenly spread, as the interface's Standard; `full`: every
   distinct capture up to the instance ceiling; `max`: the same, identical
   captures kept). A scan started
   from the interface skips this step: the scope page picks a number of
   captures per year and hands them over (`selected_snapshots`). The index that
   page read, still in the cache, tells which are the same bytes at the same
   URL, and one of each is asked for (`services/same_content.py`).
   With `config.site_files`, `services/site_files.py` then gives the place of
   some of these pages, one in five at most, to scripts, `robots.txt`,
   sitemaps, `security.txt` and `ads.txt`. The index answer already lists them
   (it has no MIME filter), so no request finds them, and each is asked for
   once: no retry, no redirect.
   The scan sends no more requests than without it
   (`tests/test_site_files.py` counts them). `extractor/file_reader.py` says
   which categories are read in each kind of file.
3. **Download** (`services/scraper.py`): fetch the selected pages from the
   Wayback Machine, as the bytes the site sent (`id_` captures). See
   [Downloading the pages](#downloading-the-pages) below.
4. **OSINT extraction** (`services/extractor/`): a package with one module per
   category, each declared once in `registry.py`, orchestrated by `extract.py` and
   `finalize.py`. Parsing uses regex + selectolax DOM. Every extracted entity
   carries `first_seen`, `last_seen` and `occurrences`, and the captures that
   showed it; `highlights.py` ranks the notable findings.
5. **What became of each value** (`extractor/captures.py`, `presence.py`):
   the captures read are numbered by date, each finding gets the numbers of
   those that show it, and is judged on its pages: still there, page gone,
   removed, or more recent captures nobody read. The evidence is the index
   the scan already holds (`services/known_captures.py`), no request more: a
   capture with the content of one that was read counts as read. The rule is
   in the module and in [SCHEMA.md](SCHEMA.md#presence).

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
  value". The categories each scan searched (`meta.categories_searched`,
  `services/scan_scope.py`) are what tells "not found" from "not looked for".

## Values shared by the scans

A value found on two sites is a lead: `services/value_index.py` keeps, for each
scan, those that name somebody or something, so that a report says which of its
values the other scans have, and the history finds a value in all of them.

- **What is kept.** `services/value_keys.py` reads the findings and gives each
  its keys: a kind, and a normal form (a phone number with its country code, the
  SIREN of any French company number, an e-mail in lower case, an account without
  the address around it). Every category of the registry is either read there or
  left out with a reason, and a test holds it to that. A secret has its
  fingerprint for a key, and nothing else of it is written.
- **When.** Once the scan is saved, in a transaction of its own that never costs
  the save. Scans saved before are indexed one at a time by the hourly
  housekeeping (`value_index.catch_up`), which first runs when the server
  starts, beside it: the row of `scan_index` says that a scan is done, so an
  interruption costs one scan. Raising `value_index.VERSION` has them all read
  again the same way.
- **How much.** 5000 values a scan at most, the secrets and the accounts first
  when there are more. Measured on 500 scans of 20 000 values, all at that limit
  (2.5 million rows, 0.46 GB): 0.15 s for a text anywhere in a value, 0.1 s for
  what one report shares with the others; 0.14 s added to the end of a scan.
- **Whose.** Every query starts from the scans of one owner (`_MINE`), given by
  one function of the router (`crossscan._asker`). The owner is read in `jobs`
  and not copied in the index.
- **Until when.** Deleted with the scan, in the same transaction, and swept with
  the expired ones. An HTML export carries none of it: it would name the other
  domains to whoever the file is given to.

## The sample report

A finished report of a fictitious site ships with the application, so that
nobody has to wait for a scan, or to have an account, to see what one gives.
`services/demo.py` holds all that is particular to it.

- **What it is.** Two real scans of the site of the capture tool
  (`tools/capture/synthetic.py`), made by `tools/demo/build.py` and written in
  `backend/demo/report.json.gz` (314 KB). Read through the ordinary routes: a
  view added to the report works on it.
- **Where it is read.** In a SQLite base of its own, in memory, made at the first
  reading (about 0.1 s). `db._base_of` picks it for the two ids of the sample;
  every other query goes to the database of the instance, which has no row of it.
  So it is in no history, count, index of values or purge, and cannot be deleted.
- **Its door.** `demo.ReadOnly`, an ASGI wrapper on the paths of the two ids:
  it refuses to write, and turns the links to `web.archive.org`, where these
  captures are not, into paths of the instance (`routers/demo.py`).
- **Whose.** Nobody's, and the same for everybody: it needs no owner filter.

Run `tools/demo/build.py` again when the extractors or the synthetic site
change; `--check` says whether it is needed.

## What changed on a page

The report compares the captures of a page with one another
(`services/page_history.py`, read from the database by
`services/page_changes.py`, served by `routers/changes.py`). It sends nothing
and has no table of its own: the texts are those the page search already keeps
(`scan_pages_fts`, 600 pages, 40 000 characters each), the captures those of
`scan_captures`.

- **Lines.** The text of a page used to be stored on one line. A line break
  now takes the place of a space where the page starts a new line
  (`services/page_lines.py`): not a character more is kept, and the words the
  search finds are the same. The passwords are masked on the text as one line,
  as before, and the breaks put back after, so that a name and its value on two
  lines are still read together. A secret one page gives next to its name is
  also taken out of the text of the others: a later capture that dropped the
  word "Password" would show, beside the one that masks it, what it masks.
  `meta.text_lines` tells such a scan from an older one, whose texts are
  compared sentence by sentence.
- **What the texts do not say** is noted at the end of the scan, in the
  `texts` key of the stored inventory: the captures that are not the page,
  broke off or have no text, and those that have the content of another, which
  is what dates a change closely. Nothing is written of an ordinary capture,
  so there is at most a short line per capture the scan already lists.
- **No removal without a reading.** A capture without a text, or that is not
  the page, is passed over; what stands after the end of a text that was cut is
  said neither removed nor added.
- **What is not a change** (a date, a counter, a line that moved) is counted
  apart and stays in the comparison; the rules are in the module and in
  [API.md](API.md#what-changed-on-a-page). A line many pages carry is counted
  apart in the list of the pages.
- **Hostile pages.** What is said to have gone rests on sets of lines and of
  words that follow one another, linear in the text. Only the order the lines
  are shown in needs an alignment, and it has a budget: landmarks first (the
  lines each text has once), then an exact comparison of the small blocks left.
  Two texts of 1 MB without a line in common take 0.1 to 0.2 s, where difflib
  is quadratic. 4 000 lines of a text are compared, a reading stops after 6 s
  (12 for the whole scan) and says so, and two run at once, in threads.

## Watched terms

What somebody watches says whom they investigate, so the list never reaches the
server: it is in the storage of the browser (`wt_terms`), and the comparison is
made there. The server gives what it is compared with (`routers/watched.py`).

- **In the findings.** `frontend/terms.js` cuts a text into words and looks up
  each one, so the time follows the text and not the number of terms. Beside the
  text, the keys of `services/value_keys.py` find a value written another way
  (a SIRET for a SIREN, the account behind the address of a profile). The keys
  of a term are worked out in the browser by the same rules, and
  `tests/test_terms.py` runs both on the same values.
- **In the texts.** On a button, the browser asks for the texts kept of the
  pages, 40 at a time, and compares each as it arrives: 24 MB at most before
  compression, never all in memory at once.
- **Without freezing the tab.** Both work by slices of 12 ms.
- **What leaves the browser.** Nothing but a file the reader exports. A term in
  the search field is left out of the address of the report, an HTML export
  holds none, and the marks are not printed.

## A scan in one file

`services/scan_archive.py` writes a stored scan as a file and reads one back;
[ARCHIVE_FORMAT.md](ARCHIVE_FORMAT.md) describes it.

- **One stream, not a folder.** JSON Lines in a gzip member: no names, so no path
  to escape from, and no size announced that would have to be believed. It is
  read a line at a time, with a bound on what it expands to, on a line, on the
  number of lines and of each thing, and on the time it takes.
- **One description of what may be in it**, `services/scan_archive_schema.py`, a
  closed list of fields with the type and the bounds of each. The writer goes
  through it too and leaves out what does not fit, counted in the file, so that
  what is written can be read. A field added to a finding or to `meta` has to be
  added there: a test runs every category through it.
- **Stored at once or not at all** (`db.insert_imported_scan`): one transaction,
  under an id drawn here, and `INSERT` only. The highlights, the totals and the
  outline are computed from the findings, not read.
- **Whose it is**: that of `crossscan._asker`, the one place that says who asks.
- **Never taken for a scan made here**: `meta.imported` marks it, and `db.IMPORTED`
  keeps it out of the reuse of a recent scan, of the example scan and of the date
  of the last scan.
- **The case file** never reaches the server: `frontend/scanarchive.js` adds it
  behind the file that is saved, and takes it off a file before it is sent.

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
  hops, index requests and favicons alike. The capture index, whose requests
  weigh far more than a page's, has a lane of its own inside it: two at a time
  and 15 in any minute.
- **A pause is for everyone.** A `429`, or a `503` that carries
  `Retry-After`, on a page or on an index request, halves the rate and holds
  every request of the process, queued pages and other scans included, for
  the time asked, in seconds or as a date (kept between 2 seconds and an
  hour), or for our own back-off when none is given. Nobody sits through a long
  one: a scan whose deadline comes first ends with the pages it has, the rest
  marked `blocked`, and the preview answers `503` at once. The bucket comes out of a pause empty, so
  requests resume one at a time. A connection cut or a timeout also holds
  every request, for a few seconds, and counts towards the circuit breaker.
  Changing a setting does not lift a pause in progress.
- **Giving up.** When archive.org refuses connections outright (two refusals
  open the breaker), the pages left are marked `blocked` and the scan ends
  with what it has. The capture index stops at the first refused connection
  too, the rate halved and the refusal counted towards the block: no retry,
  and an index kept from earlier is served if there is
  one. Its resume pages stop as soon as the breaker opens. When it cuts the connection on nearly every request (ten
  cuts or more, and ten for each page downloaded), the scan stops asking and
  the pages left are marked `abandoned`.
- **Bounded backlog.** Extraction can be slower than the download. The HTML
  downloaded and not yet extracted is capped at 8 million characters: past
  it no new request is sent until the extraction catches up, so a slow
  extraction slows the download down instead of filling the memory. Pages go
  to the extraction thread in batches of 25, or 2 million characters, or
  whatever has come once five seconds have passed.
- **Inside the timeout.** The download stops five minutes before
  `SCAN_TIMEOUT_SECONDS` (or at 80 % of it, whichever comes later), so the
  scan ends with what it fetched, and the extraction stops taking pages when
  one minute is left (or 5 % of the timeout, if that is less) for the
  finalisation. Pages downloaded but not extracted are counted
  (`pages_unextracted`), the scan is saved as partial
  (`truncation_reason: "extract_budget"`), and the report says so.

### Pages kept on disk (off by default)

With `PAGE_CACHE_ENABLED` set, the pages archive.org gave are kept in a
`page-cache` folder beside the database (`services/page_cache.py`), and a scan
that comes to the same captures reads them there: no request, no rate token, no
wait. Off, nothing is written. The pages can hold secrets and personal data,
and the files are not encrypted.

- **What names a page** is the capture, its date and its URL, hashed. Not the
  digest of the index, which covers the body alone: the charset the page is
  decoded with and the headers the report lists are not in it, it is missing
  from a scan handed its captures, and it says nothing of the capture
  archive.org really gave after a redirect. Such a page is kept under the
  capture received; the one asked for is asked for again by the next scan.
- **What is kept** is a `200` that carries the headers of a capture, received to
  its end, under the 10 MB cap and not blank. Never a refusal, an error, a
  block page or a page cut short.
- **For how long.** The table `scan_kept_pages` says which scans justify each
  page. A page two scans share goes with the last of them, deleted by hand or
  by the hourly purge, and in any case `SCAN_RETENTION_DAYS` after its download.
  Past `PAGE_CACHE_MAX_MB` (500) the oldest go first. A file no stored scan
  justifies is deleted at the next pass, and switching the setting off deletes
  them all.
- **On the disk.** Folder `0700`, files `0600`, written aside then moved into
  place, compressed, decompressed up to what a page may be. A file that cannot
  be read is deleted and the page asked for again. Nothing is written when less
  than 200 MB would be left, and a write that fails stops the keeping of pages
  for that scan, not the scan.
- **Where.** Only where the Settings page is on (`CONFIG_PANEL_ENABLED`): on an
  instance open to visitors, a page read for one would tell the next that the
  domain has been looked at. `--no-save` neither reads nor keeps any.
- **What it does not change.** The rate, the pauses, the breaker and the rules
  that end a scan count what archive.org answers, and a page from disk is none
  of it. Favicons, the capture index (which has its own cache) and Common Crawl
  are not concerned. `meta.pages_from_cache` counts these pages; the scope page
  says a scan may take less time than announced, the time left of a running
  scan goes by the pace of the pages asked for, and the wait announced in the
  queue leaves such scans out of its average.
- **One page never costs the scan.** Markup nested past 512 levels is
  flattened before it is parsed. A page still being read after two minutes is
  left behind and counted as not read, the next ones go on in another thread,
  and a scan that meets its time limit while it reads saves what it has.

## archive.org Politeness

The request rate is driven by an adaptive AIMD governor
(`services/archive_rate.py`): it starts at `ARCHIVE_RATE_PER_MINUTE` (75),
creeps up by `ARCHIVE_RATE_STEP` after `ARCHIVE_RATE_INCREASE_INTERVAL` clean
seconds, and is multiplied by `ARCHIVE_RATE_DECREASE_FACTOR` (0.5) the moment
archive.org refuses a connection or asks to slow down, within
[`ARCHIVE_RATE_MIN`, `ARCHIVE_RATE_MAX`] (20 to 80). The same module holds
the pauses described above. Over all of it, 120 requests in any minute is a
limit no setting moves (`ARCHIVE_RATE_HARD_CAP` in `config.py`, counted by the
token bucket, burst included): the Settings page stops there, and a higher
value in `.env` or saved by an earlier version is brought back to it at start,
with a warning in the log.

`services/archive_health.py` is the circuit breaker. Five failures in two
minutes, or half of the last twenty answers failed, pause every scan for
three minutes. Two refused connections count as a block of this server's
address: the pause then starts at `ARCHIVE_HARD_COOLDOWN_BASE` (2 minutes) and
doubles while refusals recur, up to `ARCHIVE_HARD_COOLDOWN_MAX` (30 minutes).
While the breaker is open, or a pause of more than five seconds runs, no scan
that reads archive.org starts: a new one is accepted and waits in the queue
with the others, even with a slot free (`_PAUSED_SCANS_WAIT_IN_QUEUE` in
`routers/scan.py`, which refuses it with a `503` when false). Its page says
until when at the earliest, and whether archive.org asked for the pause, this
server decided it, or archive.org refuses this server. After a block, a single
scan starts until archive.org has answered it cleanly. A scan launched although
its index failed a moment ago waits until that index may be asked again.

archive.org can also refuse with an answer (`services/refusals.py`): a `401`,
`403` or `451`, or a block page answered with a `200`. One holds every request
back for fifteen seconds. Three in a row on different addresses, or five on
any, with no good answer in between, are a block: the scan ends as on refused connections,
and the pause starts at 15 minutes. Two answers with the same status are not
refusals and stop nothing: a capture of a page that answered `403` itself, told
by the headers archive.org puts on every page it replays, and an address
archive.org excludes for everyone, told by its error header or its text (a scan
that meets only those stops asking after ten).

The governor, the pauses and the breaker live in the memory of a process; the
incidents that drive them (refusals, blocks, `429`, `503` with `Retry-After`) are also
written to the `archive_events` table (`services/archive_events.py`). A process
takes them up from there when the server starts, and whenever it takes this
machine's turn with archive.org from another process
(`services/archive_lock.py`): the refusals are replayed through the breaker's
rule, so a block in progress stays open and the next one escalates from the
same streak, a pause asked for runs to its end, and the rate starts no higher
than the one the other process could have climbed back to. A restart, the
Settings page's restart button included, or a command-line scan handing over
to the server, no longer starts again at full rate.

The turn is a file lock (`services/archive_lock.py`), beside the database and
in the temporary directory. A server in a container and a command run from
the sources on the host share neither: nothing makes them take turns, and the
command line only warns when the server it finds on `127.0.0.1:8000` reports
another instance than its own (`instance` in `/api/health`, a hash of the
instance id). With the server in Docker, the command is run in its container.

Every instance sends a stable, identifiable User-Agent
(`services/identity.py`): the version of WayTrace, the operator's contact when
there is one or else a link to this project, and an identifier of the instance
that never changes.

## Common Crawl, a second archive (off by default)

With `COMMONCRAWL_ENABLED` set, a scan may read Common Crawl instead of the
Wayback Machine, or both (`config.source`: `"wayback"`, the default,
`"commoncrawl"` or `"both"`). Off, none of the modules below runs, a request
naming another source is refused with `422 commoncrawl_disabled`, and a
Wayback scan sends archive.org exactly what it sent before (tested with the
real scraper).

| Module | Role |
|---|---|
| `services/commoncrawl.py` | The capture index, one pywb CDX index per crawl on `index.commoncrawl.org`. The newest crawl of each year in the scan's dates (`CC_MAX_CRAWLS`), a page count then `CC_MAX_PAGES_PER_CRAWL` pages spread over each crawl, read in rounds in an order spread over the years. Every page read is kept on disk, crawl by crawl, beside the Wayback indexes (no expiry for a closed crawl, a day for the newest; the same purge, size bound and "forget this domain"). |
| `services/cc_fetch.py` | One `Range` request per capture on `data.commoncrawl.org`, a 206 with the exact range or nothing read, the body read to its last byte, the record checked against the index row (target URI and date), the page decoded as a Wayback one. |
| `services/warc.py` | Reads one WARC record: bounded decompression, `X-Crawler-` headers restored, a body de-chunked or decompressed only when it really is, and `truncated` set when the end of the record is missing (`record`, `size`, `crawler`). Revisit and non-HTML records are told apart. |
| `services/cc_politeness.py` | Common Crawl's own rate governors and circuit breakers, one pair per host, apart from archive.org's. |
| `services/sources.py` | The choice of source, the selection across archives and the merge of their findings. |

**Politeness.** The index server is a small shared machine: it takes one
connection at a time from this process, all scans and previews together, at
`CC_INDEX_RATE_PER_MINUTE` (20) up to `CC_INDEX_RATE_MAX` (30). Records go
`CC_DATA_CONCURRENCY` (2) at a time at `CC_DATA_RATE_PER_MINUTE` (60) up to
`CC_DATA_RATE_MAX` (120). A 503 ("SlowDown"), 429, 502 or 504 halves the rate
of its host and pauses it, for `Retry-After` (at most an hour) or for ten
seconds doubled at each retry. The breakers have archive.org's thresholds and
their own state: a Common Crawl pause never holds an archive.org request, and
an archive.org block never holds a Common Crawl one. Every scan has a budget,
`CC_REQUEST_BUDGET` (400 requests, index and records, retries included), and
downloads at most `CC_MAX_PAGES_PER_SCAN` (300) records chosen year by year.
The User-Agent is the archive.org one. Common Crawl's answers are not written
to the archive.org incident log, so `meta.archive` and `/api/diagnostics`
keep describing archive.org alone; `/api/diagnostics` has a `commoncrawl`
block of its own.

**What is trusted.** The hosts allowed are `index.commoncrawl.org` and
`data.commoncrawl.org`, https, default port (`net_guard.is_commoncrawl_url`),
checked on the first address of each request and on every redirect. The
crawl list's per-crawl address (`cdx-api`) is ignored: the index address is
built from the crawl id once the id has matched `CC-MAIN-YYYY-WW`. A file
name must look like a crawl file, a URL must be on the scanned domain, a page
count and every answer are size-bounded, and an empty crawl list is never
kept.

**One report from two archives.** Both indexes are read at once. A Common
Crawl capture of an address and a month the Wayback selection already holds
is dropped before download (the Wayback one has a replay link), so a capture
is counted once. The pages of each archive go to an accumulator of their own
and are merged value by value: `first_seen` the earlier, `last_seen` the
later, `occurrences` the sum, the link that of the earliest capture, and
`sources` says what each archive saw. A value is only called `removed` on the
Wayback Machine's evidence: a Common Crawl capture can show a value still
there, never that it went. A Common Crawl report alone makes no such claim.
The favicon hashing asks the Wayback Machine only for the icons a Wayback
page carried, as a Wayback scan does; the page search covers the Wayback
pages only (a hit opens a replay). When one index fails the other makes the
report, and `meta.sources_failed` says which.

**Preview.** `POST /api/scan/preflight` with another source reads Common
Crawl's index for `CC_PREFLIGHT_DEADLINE_SECONDS` (45) at most, one reading
per client address at a time, one per domain however many ask, and returns
what each archive holds (`sources`). What it read is kept, and the scan reads
the rest.

Not verified from here, since no request is made to write or test this code:
the formats are those the fork the modules come from observed on
CC-MAIN-2026-39, the older crawls' habits (decoded bodies under unprefixed
transport headers) are general knowledge, and so are the limits Common Crawl
asks clients to keep.

## State and Persistence

- `store.py` keeps an in-memory index of live jobs for cheap progress polling,
  plus the scan queue (one scan runs at a time by default; the rest wait).
- `db.py` persists everything in SQLite: finished scans and their findings,
  full-text search over the scraped pages, the URL inventory of each scan
  (`scan_urls`), the captures it read (`scan_captures`), its icons
  (`scan_favicons`), the pages on disk it justifies (`scan_kept_pages`, empty
  by default), the values it may share with the others (`scan_index`,
  `scan_values`), the incidents met at archive.org (`archive_events`), and an
  `app_state` key/value table (instance settings, runtime config overrides).
- The queue is restart-proof: queued and running jobs persist their submission
  and are re-enqueued on startup under the same `job_id` / `url_id`.
- A finished scan is addressed by its `url_id`, a 24-char random token
  generated server-side.
- Scans expire after `SCAN_RETENTION_DAYS` (14 by default, 0 keeps them
  forever). Within that window, re-submitting the same domain returns the
  existing scan unless `force` is set, provided it read the same archive
  (`jobs.source`, NULL for a Wayback scan) and, for a request with options of
  its own, was made with the same ones (`jobs.config_json`). The answer says
  when an earlier version of the extractors read it (`older_reading`).

## Frontend

A single-page vanilla JS app (`frontend/index.html`, `app.js`, `styles.css`, and the modules `app.js` is
built on, listed in `frontend/README.md`)
served by the backend itself, with its fonts: no build step, no framework, no
third-party host. Progress is polled from `/api/s/{url_id}`, every second
while a scan runs and every two seconds while it waits; the report offers
filtering, full-text search and JSON, JSON Lines, CSV and standalone HTML
exports, and builds the report, STIX and MISP files in the browser. The UI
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
