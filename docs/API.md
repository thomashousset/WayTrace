# WayTrace API Reference

Base URL: `http://localhost:8000`

Interactive docs: set `EXPOSE_API_DOCS=1` in `.env`, restart, then open
`http://localhost:8000/api/docs` (Swagger UI; `/api/redoc` and
`/api/openapi.json` come with it). Hidden by default.

There are no accounts and no API key. Two checks apply to every request
before any route sees it, see [Refused before the route](#refused-before-the-route).

---

## Scanning

### POST /api/scan/preflight

Lightweight domain analysis: fetches the CDX index only and returns stats plus
a suggested configuration. No page is downloaded.

**Request body:**
```json
{ "domain": "example.com" }
```

A full URL is accepted and reduced to its host. Internationalised names are
converted to punycode. IP addresses are refused (422).

**Success response (200):**
```json
{
  "domain": "example.com",
  "total_snapshots": 47404,
  "html_snapshots": 47404,
  "unique_paths": 971,
  "unique_content": 8120,
  "date_range": { "first": "2003-08", "last": "2026-03" },
  "suggested_config": { "depth": "standard", "cap": 800 },
  "path_groups": [ ... ],
  "subdomain_groups": [ ... ]
}
```

Each capture of `path_groups[].snapshots` has its `timestamp`, `url`, `digest`
and `content`: the number of its content, shared by the captures that are the
same bytes at the same URL (`null` when the index gives no digest). A scan
handed several of them downloads one.

**Errors:** `503` with `error: "archive_paused"` while requests to archive.org
are paused, or `"archive_busy_local"` while another WayTrace process of this
machine (a command-line scan) has its turn with archive.org, both with
`retry_after` in seconds; `502` when the index could not be read, with
`detail.error` one of `cdx_refused` (archive.org does not serve this domain),
`cdx_malformed`, `cdx_timeout`, `cdx_error`, `tls_untrusted`, `network_unreachable`, `unexpected`, and a sentence in
`detail.message`. A failed index is not asked again for a minute or two, and
`detail.retry_after` says for how many seconds: until then the same answer
comes back at once. A call can take up to two minutes, archive.org's index
being slow or busy at times.

**Another archive.** With `COMMONCRAWL_ENABLED` set (`/api/service-status`
lists `"commoncrawl"` in `service.sources`), `config.source` chooses what the
preview reads: `"wayback"` (the default, the answer above), `"commoncrawl"`
or `"both"`:

```json
{ "domain": "example.com", "config": { "source": "both" } }
```

The answer has the same fields, built from the Wayback index (from Common
Crawl's for `"commoncrawl"`), `suggested_config.source` set to the source
asked for, and `sources`, what each archive holds:

```json
"sources": {
  "wayback": { "html_snapshots": 47404, "unique_paths": 971, "hosts": 12,
               "date_range": { "first": "2003-08", "last": "2026-03" } },
  "commoncrawl": {
    "available": true, "error": null,
    "html_snapshots": 412, "unique_paths": 233, "hosts": 4,
    "date_range": { "first": "2013-12", "last": "2026-02" },
    "crawls": [ { "id": "CC-MAIN-2025-51", "from": "2025-12-04", "to": "2025-12-17",
                  "pages_total": 3, "pages_read": 2, "pages_planned": 2, "rows": 5940,
                  "usable": 211, "complete": true, "error": null } ],
    "partial": false, "stopped": null
  }
}
```

Common Crawl's index is read for `CC_PREFLIGHT_DEADLINE_SECONDS` (45) at
most, and only what this server does not already hold. `partial: true` means
part of the plan was left unread (`stopped`: `cc_deadline`,
`commoncrawl_paused`, `blocked`); what was read is kept and the scan reads the
rest. A Common Crawl that is paused or fails is reported here
(`available: false`, `error`: `commoncrawl_paused`, `commoncrawl_blocked`,
`commoncrawl_unreachable`), never as an HTTP error. One reading per client
address runs at a time; a second one waits for it. With the switch off, a
`source` other than `"wayback"` is refused: `422` with
`error: "commoncrawl_disabled"`. `selected_snapshots` is refused with another
source (`422`, `error: "selection_unsupported"`).

### POST /api/scan/files

Which scripts, `robots.txt`, sitemaps, `security.txt` and `ads.txt` a scan
would read with `config.site_files`, and what it takes from its pages. The body is the one of
`POST /api/scan`, `selected_snapshots` included; nothing is queued. Read from
the capture index this server already holds: archive.org is asked nothing.

```json
{
  "domain": "example.com", "requests": 625, "pages": 613, "files": 12,
  "by_kind": { "script": 5, "robots": 3, "sitemap": 2, "security": 1, "ads": 1 },
  "pages_left_out": 12, "candidates": 12,
  "left_out": { "same_content": 383, "library": 1 },
  "reason": null,
  "chosen": [ { "timestamp": "20181103101500", "url": "https://www.example.com/assets/config.js", "kind": "script" } ],
  "listed": 12
}
```

`requests` is the number of captures the scan asks for, the same with the option
as without. `candidates` counts the contents worth reading, `left_out` those
that are not, by reason (`same_content`, `library`, `vendor`), and `chosen`
lists 200 files at most. When none is read, `reason` says why: `none` (nothing
to read in the index), `few_pages` (under five pages), `old_index` (the index
kept here was read before the files were listed in it; it is not asked again),
`no_index`, `commoncrawl`, `error` (the list could not be built). `by_kind`
counts the files chosen by kind: `script`, `robots`, `sitemap`, `security`
(`/.well-known/security.txt` or `/security.txt`) and `ads` (`/ads.txt` or
`/app-ads.txt`), the last two read only at those addresses and served as text.
`unlisted`, present when the index kept here was read before some kinds were
listed with it, names them: none of them is read, and the index is not asked
again for that (never on the hosted service, where it would say that somebody
looked the domain up). `422` when `config.site_files` is not set.

### POST /api/scan

Submit a full scan. Returns immediately with a job id and the public `url_id`
of the future report; the scan itself runs through the queue.

**Request body:**
```json
{
  "domain": "example.com",
  "config": {
    "depth": "standard",
    "cap": 500,
    "date_from": "2015-01",
    "date_to": "2026-01",
    "exclude_keywords": ["blog"],
    "categories": ["emails", "subdomains"],
    "source": "wayback",
    "site_files": false
  }
}
```
Everything except `domain` is optional. `depth` says how many pages the server
picks from the index: `quick`, 500 at most, spread over the years; `standard`
(the default) and `full`, which are the same here, every distinct capture up to
the instance ceiling (`HOSTED_SNAPSHOT_CEILING`, 3000); `max`, identical
captures included, 10000 at most and never above that ceiling. These are not
the depths of the interface, which picks a number of captures per year itself
and sends them as `selected_snapshots`. Use `cap` for a scan of a given size.
Dates are `YYYY-MM`. `source` is the archive read:
`"wayback"` (the default), and, only when `COMMONCRAWL_ENABLED` is set,
`"commoncrawl"` or `"both"` (one report from the two archives; see
[ARCHITECTURE.md](ARCHITECTURE.md#common-crawl-a-second-archive-off-by-default)).
`site_files` (false by default) also reads scripts, `robots.txt`, sitemaps,
`security.txt` and `ads.txt`, in the place of one page in five at most and never
on top of them; a recent scan kept is then not handed back in place of a new
one. `meta.site_files` of the report gives the same counts by kind, and `read`,
those received.
Two more fields sit beside `config`:

- `force` (boolean): scan again even though a recent scan of the domain
  exists.
- `selected_snapshots`: the exact captures to scan, as a list of
  `{ "timestamp": "20200101120000", "url": "http://example.com/page" }`, at
  most 5000. With it the index is not queried. When this instance still holds
  the index the preflight read, one capture of each content is downloaded and
  the others count as read, at their date (`meta.pages_deduped`);
  `"smart_dedup": false` or `"depth": "max"` in `config` downloads them all.
  Each URL must be a plain
  `http(s)` URL on the scanned domain or one of its subdomains, without a
  `..` path segment, and each timestamp 14 ASCII digits.

On an instance with a snapshot ceiling (`HOSTED_SNAPSHOT_CEILING`, published
by `/api/service-status`), `cap` is lowered to it and a longer
`selected_snapshots` list is trimmed to it, spread over the years.

**Success response (200):**
```json
{
  "job_id": "550e8400-e29b-41d4-a716-446655440000",
  "url_id": "a1b2c3d4e5f6a7b8c9d0e1f2",
  "url": "/s/a1b2c3d4e5f6a7b8c9d0e1f2",
  "status": "queued",
  "position": 0,
  "eta_seconds": 0,
  "reused": false,
  "live": false,
  "retention_days": null,
  "older_reading": false
}
```

`reused: true` means a recent scan of the same domain, from the same
`source`, already existed and was returned instead of re-scanning (send
`"force": true` to bypass). A request whose `config` differs from the default
is answered only by a scan made with that same `config`, from the index rather
than from `selected_snapshots`. `older_reading: true` says the scan returned
was read by an earlier version of the extractors (`meta.extractor`): a new
scan, with `force`, reads its pages again with the current one. If the
domain is already being scanned right now, you are attached to that live scan
(`reused` + `live` both true), under the same rule for `config`. In both cases `job_id` is empty, `url_id` is
the one to follow, and `retention_days` says how long scans are kept.

While requests to archive.org are paused, the scan is not refused: it is
answered `queued`, at a `position` of 1 or more, and waits for the end of the
pause (see `held` below). A scan of Common Crawl alone asks archive.org
nothing and is not held.

**Errors:** `422` (invalid domain, date, category, snapshot or unknown
field), `429` with `error: "per_ip_limit"` (too many scans in flight from one
address, `MAX_ACTIVE_PER_IP`), `503` with `error: "service_full"` (the queue
is full, with a `Retry-After` header).
With another `source` than `"wayback"`: `422` with
`error: "commoncrawl_disabled"` when the switch is off, `422` with
`error: "selection_unsupported"` beside `selected_snapshots`. A pause of
Common Crawl's own is not a refusal: the scan waits it out, or fails with
`commoncrawl_paused`, `commoncrawl_blocked` or `commoncrawl_unreachable` when
it ran on Common Crawl alone.

### Following a scan

`GET /api/s/{url_id}` is the one to poll: it answers while the scan is queued
or running (`status`, `progress` 0-100, `step`, `position`, `eta_seconds`,
`total_in_queue`, `live_counts`, the findings counted so far per category,
`live_preview`, the first values found per category (`n`, `top`), masked as in
the report,
`live_history`, the captures the index listed (`null` for a scan handed its
captures), the pages chosen and, in the
form of [`meta.strata`](SCHEMA.md#meta), how many of the values read so far
were seen from one month to another, over the whole period to read,
`timings`, the seconds of each step already over, `archive_pause`, the pause
that holds every request now (`seconds` left, `by`: `rate` for a refusal or a
`Retry-After`, `breaker` for the circuit breaker) or `null`, `held`, the
pause a queued scan waits for (`seconds`, the least it still waits, and `by`:
`block` when archive.org refuses this server, `asked` when archive.org asked
for it with a `Retry-After` or a `429`, `own` when this server decided it
after failures or the index of the domain failed a moment ago) or `null`, and `source`, the
archive the scan reads: `wayback`, `commoncrawl` or `both`; and, only with
`PAGE_CACHE_ENABLED`, `pages_from_cache`, how many of the pages `step` counts
came from this server's disk), and it is the
report once the scan is finished. This is what the interface does. `held` is
worked out at each answer from the pauses of the whole server, the same
whichever account asks.

`status` is `queued`, `running`, `completed` or `failed`. A failed scan
carries `meta.error`, a code such as `cdx_timeout` or `scan_timeout`; the
exception behind it stays in the server's database and log.

### GET /api/jobs/{job_id}

The same progress, addressed by `job_id`: `status`, `progress`, `step`,
`meta`, `results`, `url_id`, `total_in_queue`, and `position` /
`eta_seconds` / `held` while queued. Once the scan has ended it keeps answering, from
the saved scan, for as long as the scan is kept: `status` `completed`
(`progress` 100, `step` `Scan complete`, with `meta` and `results`; the
captures the findings number are in `GET /api/s/{url_id}`) or
`failed` (`step` `Scan failed`, `meta.error`). It answers `404` for an
unknown `job_id`, a scan deleted or past its retention, and a scan saved as
queued or running that waits to be restored after a restart.

### GET /api/jobs/{job_id}/stream

The same progress as Server-Sent Events. Events are `progress` (`status`,
`progress`, `step`), `complete` (the same plus `meta` and `results`), `error`
(the scan failed, with `error`, the failure code) and `expired`. A stream
opened on a running scan ends on `complete` or `error` when the scan ends,
even if it ends between two looks (the saved scan answers then). `expired`
is sent only when the scan is gone: deleted, past its retention, or saved as
queued or running and waiting to be restored after a restart. Opening
the stream answers `404` when `/api/jobs/{job_id}` would. A comment line is
sent every 15 seconds without news. A numeric `Last-Event-ID` header
continues the event numbering; anything else is ignored.

### Stopping a scan

`DELETE /api/s/{url_id}` on a scan that is queued or running stops it: the
download is cancelled, its slot in the queue is freed and nothing of the scan
is kept (the server's log still names the domain, until `SCAN_RETENTION_DAYS`
have passed). The answer is `{ "url_id": "...", "deleted": true }`, or `404` for an unknown id.
There is no way to pause a scan or to keep what it had found so far.

## Reports (by url_id)

A scan is addressed by its 24-char `url_id`; knowing it is the only
capability needed. Answers under `/api/s/` are sent with
`Cache-Control: no-store`.

| Method and path | Description |
|---|---|
| `GET /api/s/{url_id}` | The scan: progress while it runs (see above), then `status`, `meta` (counts, coverage, dates), `results` (one list per category, plus `highlights`) and `pages`, the captures read: each finding carries the numbers of those that show it (see [SCHEMA.md](SCHEMA.md#the-captures-read)). Compressed with gzip when the client accepts it. |
| `GET /api/s/{url_id}/search?q=...&limit=50` | Full-text search inside the scan's archived pages. Returns `results`, the `limit` best pages (200 at most) with an excerpt, and `count`, their number; `total`, the number of all the pages that match; `addresses`, the addresses of those pages, the oldest first, 500 at most, each with `address` (as the URL inventory writes it: the forms of an address that differ by the scheme, a `www.` or a default port are one), `captures` (its pages that match), `first` and `last` (the timestamps of the first and the last of them), `url` and `last_url` (the archived URLs of these two), and `address_count`, the number of them all; and `pages_indexed`, `pages_scraped` and `partial`, which say how much of the scan the search covers: a word is dated on the pages kept only. With `&url=` and an archived URL, `results` are the captures that match of its address, in any of its forms, the oldest first, and the answer has `url` instead of `total`, `address_count` and `addresses`. The first 40 different words are looked for, and the last one as the start of a word once it has three letters. |
| `GET /api/s/{url_id}/export.html` | Standalone HTML report (offline viewing). The favicons the scan kept are embedded in it as `data:` images, and from the URL inventory the addresses shown removed then those with a sensitive name, 300 at most; it loads nothing from anywhere. |
| `GET /api/s/{url_id}/export.json` | `tool`, `domain`, `url_id`, `exported_at`, `completed_at`, `meta`, `pages` and `results` as JSON. A failed scan has `meta.error`, and `{}` for `results`. |
| `GET /api/s/{url_id}/export.jsonl` | JSON Lines (`application/x-ndjson`): a `scan` record, then one `finding` record per line, with the same keys for every category. The format of `python -m waytrace scan --format jsonl`; fields in [SCHEMA.md](SCHEMA.md). |
| `GET /api/s/{url_id}/export.csv` | Findings as CSV: `category`, `value`, `first_seen`, `last_seen`, `occurrences`, `source`, `last_source`, `captures`, `presence`, `presence_at`, `proof`, `property`, `absent_before_at`, `absent_before_url`: the first capture that shows the value, the last one, and how many do; then `presence`, `presence_at` and `proof`, whether it is still there, the day that settles it and the address of the capture that proves it (empty where nothing is said, and for a scan saved before they were kept, `presence` aside); `property`, the tag a `meta_info` or `html_titles` value was read in; then `absent_before_at` and `absent_before_url`, the instant and the address of the last capture of its page read without the value, when the scan proves where it appeared (empty otherwise). A value starting with `=`, `+`, `-`, `@`, their full-width forms, a tab or a carriage return is prefixed with an apostrophe so a spreadsheet reads it as text rather than as a formula, and so is what a `;`, a tab or a line break opens inside a value. That includes international phone numbers and `@handles`. Take those apostrophes off to get the archived value back, or use `export.json`, which is untouched. The file opens with the UTF-8 byte order mark, by which a spreadsheet reads the accents; `waytrace export` writes none. |
| `GET /api/s/{url_id}/export.waytrace` | The whole scan as a WayTrace archive (gzip), to keep it or import it elsewhere: findings, captures, addresses, text of the pages, icons, in clear. `X-WayTrace-Checksum` has its checksum. `409` with `error: "not_archivable"` for a scan that did not complete, one past the limits of the format, or the sample report. See [ARCHIVE_FORMAT.md](ARCHIVE_FORMAT.md). |
| `POST /api/import` | Store the scan of such a file, sent as the body of the request (50 MB at most), under a new id: `{ "url_id", "domain", "case_ignored" }`, the last one `true` when the file also had a case file, which the server does not read. `422` with an `error` code when it is refused, `408` with `error: "upload_timeout"` when the file took over five minutes to arrive, `409` with `error: "import_busy"` while another file is being imported, `404` where the import is off. See [ARCHIVE_FORMAT.md](ARCHIVE_FORMAT.md#what-is-refused). |
| `GET /api/s/{url_id}/urls` | The scan's URL inventory, a page at a time, filtered and sorted. See [URL inventory](#url-inventory). |
| `GET /api/s/{url_id}/urls.csv` | The same addresses as CSV, every one the filters keep, formulas neutralised as in `export.csv`. |
| `GET /api/s/{url_id}/urls.txt` | One archived URL per line, for another tool. |
| `GET /api/s/{url_id}/changes` | The pages whose text changed from one capture to the next. See [What changed on a page](#what-changed-on-a-page). |
| `GET /api/s/{url_id}/changes/page?address=...` | The captures of one page, and what changed between them. |
| `GET /api/s/{url_id}/changes/diff?address=...&from=...&to=...` | Two captures of a page, line by line. |
| `GET /api/s/{url_id}/compare?with={url_id}` | What appeared, disappeared and changed between two scans of the domain. See [Comparing two scans](#comparing-two-scans). |
| `GET /api/s/{url_id}/comparable` | The other scans of the domain this one can be compared with. |
| `GET /api/s/{url_id}/keys` | The normal form of the findings, for the terms a reader watches. See [Watched terms](#watched-terms). |
| `GET /api/s/{url_id}/texts` | The text kept of the pages, 40 at a time. See [Watched terms](#watched-terms). |
| `GET /api/s/{url_id}/elsewhere` | The findings of this scan that the scans of other domains have too. See [Across scans](#across-scans). |
| `GET /api/s/{url_id}/favicons/{n}` | A favicon the scan downloaded to hash it, kept so the report shows it from this instance rather than from web.archive.org. `n` is the finding's `image` (see [SCHEMA.md](SCHEMA.md)). The body is the icon as archived, sent as `image/png`, `image/gif`, `image/jpeg`, `image/webp` or `image/x-icon`, the type told by its first bytes, with `X-Content-Type-Options: nosniff`. `404` for a number the scan did not keep. |
| `DELETE /api/s/{url_id}` | Stop the scan if it is queued or running, and permanently delete it, URL inventory, kept favicons, list of captures and index of values included. |
| `POST /api/search` | The scans that have a value. See [Across scans](#across-scans). |
| `GET /api/local-scans` | The scans this instance has run and still keeps, newest first, a page at a time. See below. |
| `GET /api/example-scan` | `url_id` and `domain` of the report the home page offers to whoever has not run a scan, and `invented`: `true` for [the sample report](#the-sample-report), `false` for the latest scan of the domain named by `EXAMPLE_SCAN_DOMAIN`. |

### The sample report

Every instance ships a finished report of a site that does not exist,
`acme-industries.example`, under the id `demo`, and an earlier scan of it,
`demo-2022`, to compare it with. Every `GET` route under `/api/s/{url_id}`
answers for them as for a scan, without an account, except `export.waytrace`
(`409`, `not_archivable`). The company, the people, the keys and
the captures are invented: `meta.demo` is `true`, and the name of a downloaded
file starts with `waytrace-sample-invented-data-`.

- They are read-only: any method but `GET` answers `403`, code `sample_report`.
- They are in no list, count, search across scans or purge.
- The links to captures, on `web.archive.org` for a scan, are paths of the
  instance here (`/s/demo/web/{timestamp}/{url}`): a page that says the capture
  is invented and shows the text the sample keeps of it.

The investigation report (Markdown), the STIX 2.1 bundle and the MISP event have
no endpoint: the page builds them in the browser, because they carry the notes
of the reader, which are never sent
([what the browser exports](SCHEMA.md#what-the-browser-exports)).

The exports, the search, the inventory, the changes, the keys, the texts, the favicons and the comparison answer `404` for
an unknown scan and `410` for an expired one. They read the saved scan: one
that is still queued or running has no findings saved yet, and comes out
empty (the inventory, the changes, the keys and the texts answer `available: false`).

`GET /api/local-scans` takes `limit` (50 by default, 100 at most), `before`
and `q`. It answers `scans` (`url_id`, `domain`, `status`, `is_published`,
`created_at`, `completed_at`, `findings`, the number of findings, `pages`,
the pages read, `first` and `last`, the months of the earliest and latest
usable capture in the period asked for, read or not (of the captures selected,
for a scan handed its captures), `imported`, whether it was read from a file, and `strata`, the
outline of the site ([`meta.strata`](SCHEMA.md#meta)), all `null` but `imported` while a scan has not finished
and `strata` for the scans made before 3.1; newest first) and `next_before`:
pass it as
`before` to get the following page; it is `null` on the last one (a page
shorter than `limit`). `q` keeps the scans whose domain contains that text,
taken literally (`%` and `_` are not wildcards). It lists every scan of the
instance: it is the self-hosted "My scans", for an instance that has no
accounts.

## URL inventory

The capture index a scan reads lists every capture of the domain: when,
which URL, what the server answered, the MIME type, a digest of the body.
The scan downloads a few of the HTML pages answered `200`; the inventory
keeps, from the same rows, one line per address. It costs no request: it is
built from the rows the index request brings anyway, kept beside the cached
index (so a scan that was handed its captures by the scope page gets the
inventory of the index that page read, from the cache), and stored with the
scan. It is deleted with the scan.

**Addresses.** Two captures are of the same address when they differ only by
the scheme, a leading `www.`, a default port (80, 443), the case of the
host, or tracking and session parameters (`utm_*`, `fbclid`, `gclid`,
`PHPSESSID`, `;jsessionid=`...). The case of the path, a trailing slash and
every other parameter are kept: `/About` and `/about` are two addresses.

**States**, decided on every capture of the address, never on a guess:

| `state` | Rule |
|---|---|
| `removed` | Answered `200`, then, after the last `200` (and after any capture whose status the index does not give), captured again and answered `404` or `410` (`removed_by: "gone"`), or redirected from that very URL, same scheme and same host (`removed_by: "redirect"`). `gone` names the first capture that shows it, with its link. A redirect from another form of the address (`http://` to `https://`, the bare host to `www.`) is the site pointing at the form that answered, and proves nothing; nor do `401`, `403`, `451` or `5xx`. A `200` after a `404` is an outage that ended. |
| `live` | Not removed, and the last `200` falls within the twelve months that end with the latest capture of the domain in the index (`meta.urls.recent_since`). |
| `gone_quiet` | Not removed, and the last `200` is older: never captured again, or captured with an answer that proves nothing. The archive does not say it went away. |
| `never_ok` | Never answered `200`. |

A site that answers `200` on its error page escapes the method: such a
removal is not seen. The index is a window (a capped number of rows, sorted
by address, one capture per address and per month): `meta.urls.rows_read`
says how many rows the inventory was built from, and `sampling` is
`one_per_address` when the index had to fall back to one capture per
address, in which case no removal can be seen at all.

**Kinds**: `page`, `document` (PDF, office files, plain text), `archive`
(ZIP, TAR, GZ, 7Z, RAR, SQL, BAK), `script`, `stylesheet`, `image`, `data`
(JSON, XML, CSV, feeds, YAML), `other`. Taken from the MIME type of the last
capture answered `200`, else from the extension of the path, else from the
MIME type of any capture.

**Sensitive names.** `sensitive` names the rule a path matched, from its
name alone (nothing is downloaded for it): `vcs` (`/.git/`, `/.svn/`...),
`env` (`.env`, `.htpasswd`, `/.ssh/`...), `key_material`, `db_dump`,
`backup_archive`, `config_backup`, `backup_file`, `config_file`, `logs`,
`export` (rows of data somebody exported, and any document named as a leak:
`liste-mots-de-passe.pdf`), `info_page` (`phpinfo.php`, `server-status`...),
`os_artifact`. The name of an archive or a document is read as words, as in the
report: `bakery-menu.zip` and `temoignages-clients.xlsx` are not flagged. Those
with a copy are findings of `sensitive_paths`
([SCHEMA.md](SCHEMA.md#what-the-index-answers)).
A sensitive name served as `page` is most often an error page.

**Bounds.** `URL_INVENTORY_MAX` addresses are kept (25 000 by default; `0`
keeps no inventory). Past it, the least telling addresses are left out and
counted in `dropped`, in this order of keeping: sensitive names, removed
addresses, documents, archives and data files, pages that answered `200`,
scripts and style sheets, then the rest; the most captured first within
each. The totals of `meta.urls` count every address, kept or not.

### meta.urls

In the report (`GET /api/s/{url_id}`, `meta.urls`), enough to draw the view
without listing anything:

```json
{
  "available": true,
  "addresses": 377, "kept": 377, "dropped": 0,
  "rows_read": 2747, "rows_skipped": 0,
  "sampling": "monthly",
  "index_first": "2004-03", "index_last": "2025-06", "recent_since": "2024-07",
  "index_age_seconds": null,
  "by_state": { "live": 43, "removed": 9, "gone_quiet": 64, "never_ok": 261 },
  "by_kind": { "page": 359, "document": 7, "archive": 2, "script": 2,
               "stylesheet": 2, "image": 2, "data": 3, "other": 0 },
  "sensitive": 7,
  "downloaded": 31,
  "downloaded_total": 31,
  "most_active_years": ["2019", "2024", "2012"],
  "years": [ { "year": "2004", "captures": 21, "appeared": 9, "removed": 0, "went_quiet": 0 } ]
}
```

`years` has one row per year: `captures` (index rows of that year),
`appeared` (addresses first captured that year), `removed` (addresses whose
proving capture is of that year), `went_quiet` (`gone_quiet` addresses last
answered `200` that year). `downloaded` counts the kept addresses this scan
downloaded, `downloaded_total` every address it downloaded, kept or not.
`index_age_seconds` is the age of the cached index the inventory came from,
`null` when the index was read for this scan. `rows_skipped` counts rows not
kept: off the domain, unreadable, a URL over 2048 characters.

When there is none: `{ "available": false, "reason": ... }`, `reason` being
`disabled` (`URL_INVENTORY_MAX=0`), `no_index` (the scan was handed its
captures and this server holds no index of the domain: none is asked for),
`old_index` (the cached index dates from before inventories), `commoncrawl`
(the scan read Common Crawl alone: the inventory is built from the Wayback
index), or `error`. A scan of both archives whose Wayback index failed has
`no_index`.

### GET /api/s/{url_id}/urls

| Parameter | Meaning |
|---|---|
| `state` | One or more states, comma-separated. |
| `kind` | One or more kinds, comma-separated. |
| `status` | A code (`404`) or a class (`4xx`): the addresses answered so at least once. |
| `q` | Text the address (host and path) contains, case ignored. |
| `from`, `to` | `YYYY`, `YYYY-MM` or `YYYY-MM-DD`: the addresses whose captures overlap the period. |
| `sensitive` | `true` or `false`. |
| `downloaded` | `true` or `false`: downloaded by this scan. |
| `sort` | `first_seen` (default), `last_seen`, `captures` or `address`; a leading `-` reverses it. |
| `limit` | 100 by default, 500 at most. |
| `cursor` | The `next_cursor` of the previous page, with the same filters. |

```json
{
  "url_id": "a1b2c3d4e5f6a7b8c9d0e1f2", "domain": "example.com",
  "available": true, "total": 9, "next_cursor": null,
  "items": [{
    "address": "example.com/team", "url": "https://www.example.com/team",
    "host": "example.com", "path": "/team",
    "kind": "page", "sensitive": null,
    "state": "removed", "removed_by": "gone",
    "first_seen": "2005-01-14", "last_seen": "2019-01-02", "captures": 14,
    "statuses": [ { "status": 200, "from": "2005-01-14", "to": "2017-06-02", "captures": 11 },
                  { "status": 404, "from": "2018-02-11", "to": "2019-01-02", "captures": 3 } ],
    "statuses_elided": 0, "codes": [200, 404],
    "mimetypes": ["text/html"], "versions": 6, "size": null,
    "last_ok": "2017-06-02",
    "gone": { "date": "2018-02-11", "status": 404,
              "capture_url": "https://web.archive.org/web/20180211093000/https://www.example.com/team" },
    "downloaded": true, "read_last": "2016-05-03",
    "first_capture_url": "https://web.archive.org/web/20050114000000/http://www.example.com/team",
    "last_capture_url": "https://web.archive.org/web/20190102000000/https://www.example.com/team",
    "last_ok_capture_url": "https://web.archive.org/web/20170602000000/https://www.example.com/team"
  }],
  "summary": { "...": "as meta.urls" }
}
```

`statuses` is the answers over time, consecutive captures with the same code
merged (the 40 latest runs; `statuses_elided` counts the older ones left
out); `status` is `null` when the index gives none. `codes` lists every code
seen. `versions` counts distinct content digests. `size` is `null`: the
index query does not ask for it. `read_last` is the latest capture of the
address this scan downloaded and read in full. A filter that means nothing
(an unknown state or kind, a malformed date, status or cursor) is a `422`
with `error: "invalid_filter"` or `"invalid_cursor"`. Without an inventory:
`available: false` and its `reason` (as in `meta.urls`, plus
`not_completed`, `not_recorded`, a scan from before inventories, and
`unreadable`, an inventory that could not be read).

`urls.csv` and `urls.txt` take the same filters and `sort`, not `limit` or
`cursor`. The CSV has the columns `address`, `url`, `kind`, `sensitive`,
`state`, `removed_by`, `first_seen`, `last_seen`, `captures`, `statuses`
(`200:2005-01-14..2017-06-02(11) 404:...`), `mimetypes`, `versions`, `size`,
`downloaded`, `last_ok`, `gone_date`, `gone_status`, `first_capture_url`,
`last_capture_url`, `gone_capture_url`, each cell neutralised as in
`export.csv`. The text file has the archived URL of each address (its latest
form), one per line, leaving out the few a space or a control character
would split. Both answer `404` with `error: "no_inventory"` and its `reason`
when there is no inventory.

## What changed on a page

A scan reads several captures of the same address and keeps the visible text
of each for the search: 600 pages at most, 40 000 characters of each,
passwords masked. These three routes compare those texts. They ask nothing of
an archive and keep nothing.

**What is compared.** Each capture of an address with the last one before it
that can be. Addresses are those of the [URL inventory](#url-inventory). A
capture has nothing to compare when its `why` is one of:

| `why` | |
|---|---|
| `limit` | Its text is not among the pages kept. |
| `file` | It is a script, `robots.txt` or a sitemap, whose text is not kept. |
| `empty` | It was read and has no visible text. |
| `challenge`, `outage`, `shell` | It is a bot-check screen, an outage page or the empty shell of an application, not the page. |
| `other_archive` | It was read from Common Crawl, in a scan of both archives. |
| `not_recorded` | Its text was not kept, and the scan did not record why: one made before 3.1, or without a URL inventory. |

Such a capture is passed over (`passed_over` counts them) and the change is
dated by the two around it: nothing is ever said to have gone on the ground of
a capture whose text is missing. A capture that was not downloaded because it
has the content of one that was takes its text (`"text": "same_content"`). When
the bare domain and `www.` are captured in turn with next to nothing in common
(a parking page on one, the site on the other), each is compared with its own
captures only.

**What is not a change.** A line is counted as removed or added unless, in
`set_aside`:

| Reason | The line |
|---|---|
| `dates` | is the same but for a date, or for the year of a copyright. |
| `counters` | is the same but for a number, and says that it counts (visitors, comments, seconds), or its number is another one in each of at least three captures of the page. Never an amount of money, nor a number long enough for a telephone or a registration. |
| `elsewhere` | is still on the page, word for word, in another place or cut otherwise. |
| `past_end` | stands after the end of what was kept of the other text: it is said neither removed nor added. |

`order` is `true` when both have the same lines in another order. White space,
capitals and the shape of quotes are ignored. Any other number that differs is
a change: a house number may be what is looked for. What is set aside is
counted, and always in the comparison.

**Bounds.** 4 000 lines of a text are compared, a line longer than 240
characters being read sentence by sentence. A reading stops after a few
seconds with `partial: true`. The texts of a scan made before 3.1 have no line
breaks (`lines: false`): they are read sentence by sentence.

### GET /api/s/{url_id}/changes

```json
{
  "url_id": "a1b2c3d4e5f6a7b8c9d0e1f2", "domain": "example.com",
  "available": true, "reason": null, "lines": true, "partial": false,
  "counts": { "pages": 98, "captures": 1171, "compared": 82, "changed": 61, "set_aside": 3,
              "same": 18, "once": 11, "never": 5, "without_text": 217, "not_compared": 0 },
  "pages": [{
    "address": "example.com/team", "captures": 42, "read": 50,
    "steps": [{
      "from": "20111115022050", "to": "20141009195018",
      "from_date": "2011-11-15", "to_date": "2014-10-09",
      "status": "changed", "removed": 6, "added": 6,
      "shared": { "removed": 3, "added": 5 }, "share": 22,
      "set_aside": { "dates": 1 }, "values": { "gone": 6, "new": 11 }
    }]
  }]
}
```

One entry per page that has at least two captures to compare and whose text is
not always the same, the one with the largest change first; `steps` has its
changes, the oldest first, those with nothing but lines set aside included
(`"status": "set_aside"`). `removed` and `added` leave out the lines many pages
carry, a menu or a footer (three addresses at least, and a tenth of those of
the scan): they are in `shared`, or a new menu would put every page at the top.
`share` is the part of both texts that differs, in percent, menu included.
`values` counts the findings the first capture shows and the second does not,
and the reverse; absent when the scan has no list of captures. In `counts`,
`compared` is `changed`, `set_aside` and `same` together; `once` and `never`
are the pages with one capture to compare and with none; `without_text` the
captures passed over; `not_compared` the pages left when the time was up.
`captures` is, for a page, how many could be compared, and `read` how many the
scan read. `available` is `false`, with `reason: "no_text"`, when the scan kept
no text of its pages.

### GET /api/s/{url_id}/changes/page

`address` is the address of a page, with or without its scheme, in any of the
forms the inventory takes for one. `422` when it cannot be read.

```json
{
  "url_id": "a1b2c3d4e5f6a7b8c9d0e1f2", "domain": "example.com",
  "address": "example.com/team", "available": true, "lines": true, "partial": false,
  "archive": { "state": "removed", "removed_by": "gone", "captures": 53,
               "first_seen": "2005-01-26", "last_seen": "2025-06-13", "last_ok": "2025-06-13",
               "gone": { "date": "2025-09-02", "status": 404, "capture_url": "https://web.archive.org/web/..." } },
  "captures": [{
    "id": "20141009195018", "n": 488, "date": "2014-10-09",
    "url": "http://www.example.com/team",
    "capture_url": "https://web.archive.org/web/20141009195018/http://www.example.com/team",
    "text": "kept", "why": null, "lines": 27, "cut": false,
    "change": { "from": "20111115022050", "passed_over": 5, "status": "changed",
                "removed": 6, "added": 6, "share": 22, "set_aside": { "dates": 1 },
                "gone": ["Alain Durand", "Technical director"], "new": ["Sofia Keller"],
                "values": { "gone": 6, "new": 11 } }
  }]
}
```

Every capture of the page the scan read, the oldest first. `archive` is what
the inventory says of the address (`null` without one): how many captures
exist besides those read, and whether it answered `404` since. `n` is the
number of the capture in `pages` of the report, `null` on a scan that has no
such list. `cut` says that the end of the page is missing. `change` is `null`
where nothing can be said; `status` is `first`, `same`, `set_aside` or
`changed`, `same` with `"identical": true` when the archive itself gives both
captures the same content. `gone` and `new` quote three lines at most, the
longest, of 160 characters. A page the scan did not read has no capture.

### GET /api/s/{url_id}/changes/diff

`from` and `to` are the `id` of two captures of `address`; they are read in the
order of their dates, whichever is named first. `404` (`"no_capture"`) when the
scan read no such capture of this page.

```json
{
  "url_id": "a1b2c3d4e5f6a7b8c9d0e1f2", "domain": "example.com",
  "address": "example.com/team", "lines": true, "available": true,
  "from": { "id": "20111115022050", "...": "as in /changes/page" },
  "to": { "id": "20141009195018", "...": "as in /changes/page" },
  "change": { "status": "changed", "removed": 6, "added": 6, "share": 22, "set_aside": { "dates": 1 } },
  "blocks": [
    { "op": "same", "lines": ["Home", "Our team"] },
    { "op": "change", "real": true, "rows": [
      { "op": "removed", "text": "Office at 12 rue de la Paix",
        "parts": [[0, "Office at "], [1, "12"], [0, " rue de la Paix"]] },
      { "op": "added", "text": "Office at 14 rue de la Paix",
        "parts": [[0, "Office at "], [1, "14"], [0, " rue de la Paix"]] },
      { "op": "removed", "text": "Updated 12 March 2012", "set_aside": "dates" }
    ] }
  ],
  "values": { "gone": [{ "category": "emails", "index": 12, "value": "a.durand@example.com", "seen_later": false }],
              "new": [], "gone_total": 1, "new_total": 0 }
}
```

`blocks` holds both texts whole, in reading order. A row with `set_aside` is
not counted; `real` is `false` when all those of a block are. `parts` marks
with `1` the words the other state of the line has not. `values` lists the
findings one capture shows and the other does not (1 000 of each at most),
`index` being the place of the finding in `results[category]`; `seen_later` and
`seen_before` say that another capture still showed it after, or already did
before. It is `null` when the scan has no list of captures. When one of the two
texts is missing, `available` is `false`, there is neither `change` nor
`blocks`, and `why` says the reason in `from` or `to`.

## Comparing two scans

`GET /api/s/{url_id}/compare?with={other_url_id}` compares two completed
scans of the same domain. Holding both `url_id`s is what it takes. `before`
is the older scan, whichever id is in the path. `category` restricts it to
one category of findings, or to `urls` for the inventories alone; `limit`
(50 by default, 1000 at most) bounds each list, the totals count everything.

Two scans did not read the same pages, and the later one may see captures
made since. A value one of them lacks is therefore not called deleted: each
one carries an `absence`, what can be told about why the other scan lacks
it, from the record of the pages each scan read:

| `absence` | Meaning |
|---|---|
| `newer_than_scan` | Only in `appeared`: first seen after the latest capture the earlier scan could see. It could not have found it. |
| `not_reread` | The other scan did not read the page the value was last seen on (the one it was first found on, `source_url`, for a scan that kept no list of its captures). The absence says nothing. |
| `reread_before` | It read that page, at older captures only. |
| `reread_after` | It read that page at a capture as late as the value's last sighting, or later, and did not find it there. |
| `maybe_not_searched` | It read that page, but may not have looked for this value: it has nothing in the category and does not say whether it searched it (`categories_recorded` is `false`), or it did not search another category that also fills this one. |
| `other_extractor` | It read that page with another version of the extraction, which may not know this value, or no longer take it for one. No change of the site is proved. |
| `unknown` | Nothing to tell it by: no source page, or a scan from before this record existed. |

A category one of the two scans did not search (its launch or its instance
limited it to others, or the category collects personal data and the instance
leaves those out) is not compared. It is named in `findings.not_searched`,
under the scan that did not search it, or under both; it is not in
`findings.categories`, and none of its values is listed or counted.
`findings.compared` is how many categories were compared. A scan records the
categories it searched in `meta.categories_searched`; one saved before that is
read from the categories it was launched with, when it names them, and from
those its version had. What these do not tell is said by `maybe_not_searched`.

```json
{
  "domain": "example.com",
  "before": { "url_id": "...", "created_at": "...", "completed_at": "...", "pages_scraped": 240,
              "snapshots_analyzed": 240, "date_first_seen": "2004-03", "date_last_seen": "2024-12",
              "index_last": "2024-12", "reads_recorded": true, "captures_recorded": true,
              "extractor": 2, "categories_recorded": true, "imported": false },
  "after": { "...": "the same" },
  "coverage": { "known": true, "read_by_both": 180, "read_only_before": 60, "read_only_after": 90 },
  "findings": {
    "totals": { "appeared": 12, "disappeared": 7, "changed": 30, "unchanged": 400,
                "absence": { "appeared": { "newer_than_scan": 5, "not_reread": 6, "reread_before": 0,
                                           "reread_after": 1, "maybe_not_searched": 0,
                                           "other_extractor": 0, "unknown": 0 },
                             "disappeared": { "not_reread": 6, "reread_before": 0, "reread_after": 1,
                                              "maybe_not_searched": 0, "other_extractor": 0, "unknown": 0 } } },
    "compared": 68,
    "dates_compared": true,
    "not_searched": { "before": ["usernames", "bank_details", "messaging_handles"],
                      "after": ["usernames", "bank_details", "messaging_handles"] },
    "categories": {
      "emails": {
        "totals": { "...": "as above, for this category" },
        "appeared": [ { "value": "new@example.com", "first_seen": "2025-03", "last_seen": "2025-03",
                        "occurrences": 1, "presence": "present", "presence_at": "2025-03-14",
                        "source_url": "...",
                        "absence": "newer_than_scan" } ],
        "disappeared": [ "..." ],
        "changed": [ { "value": "b@example.com", "source_url": "...",
                       "changes": { "last_seen": ["2020-01", "2024-05"], "occurrences": [2, 5] } } ],
        "truncated": false
      }
    }
  },
  "urls": {
    "available": true,
    "totals": { "appeared": 3, "disappeared": 1, "changed": 4, "unchanged": 370,
                "appeared_newer_than_scan": 2, "appeared_not_listed": 1 },
    "transitions": { "live->removed": 2 },
    "appeared": [ { "address": "...", "url": "...", "kind": "page", "sensitive": null, "state": "live",
                    "first_seen": "...", "last_seen": "...", "captures": 1, "absence": "newer_than_scan" } ],
    "disappeared": [ { "...": "the same", "absence": "not_listed" } ],
    "changed": [ { "address": "example.com/team", "changes": { "state": ["live", "removed"] } } ],
    "truncated": false,
    "index": { "before": { "rows_read": 37500, "addresses": 9000, "dropped": 0, "sampling": "monthly",
                           "index_first": "2004-03", "index_last": "2024-12" },
               "after": { "...": "the same" } }
  }
}
```

`changes` lists only the fields that differ (`first_seen`, `last_seen`,
`occurrences`, `presence` for a finding; `state`, `first_seen`, `last_seen`,
`captures`, `last_ok` for an address), as `[before, after]`. `occurrences` is
the number of captures read that show the value; between two scans of version
3.0 or earlier (`captures_recorded` is `false` on both), the number of times
the value was met, several to a page. `captures` is the number of captures of
the address in the index. `date_first_seen` and `date_last_seen` of each scan
are the months of the first and the last usable capture in the period it asked
for, read or not (of the captures selected, for a scan handed its captures). An address one
index lists and the other does not (`not_listed`) was most often outside the
other index's window or past its `URL_INVENTORY_MAX` cut: the archive seldom
deletes captures. `urls.available` is `false`, with `missing` (`before`,
`after` or `both`), when a scan has no inventory.

A scan made with version 3.0 or earlier did not keep the captures it read
(`captures_recorded` is `false`) and dated, counted and judged its values
another way. Set against a scan made since, `findings.dates_compared` is
`false`: `first_seen` and `occurrences` are not compared, and a value is in
`changed` only when a capture the earlier scan could not see says so, by its
`last_seen`, or by a `presence` of `removed` or `page_gone` dated after the
last capture of that scan's index.

The same holds between two scans made by two versions of the extraction
(`extractor`, `null` up to 3.1): one may see a value on captures where the other
did not. A value that only one of them has, on a page both read, is then
`other_extractor` and never `reread_after`.

Refused: the same scan twice (`422`, `error: "same_scan"`), two domains
(`422`, `"different_domains"`), a scan not completed (`409`,
`"not_completed"`, with its `url_id`), an unknown `category` (`422`). `404`
and `410` for either scan.

`GET /api/s/{url_id}/comparable` lists, newest first (`limit`, 20 by
default, 50 at most), the other completed, unexpired scans of the domain:
`url_id`, `created_at`, `completed_at`, `pages_scraped`,
`snapshots_analyzed`, `date_first_seen`, `date_last_seen`,
`total_findings`, `has_urls`, `addresses` (its inventory) and `imported`,
whether it was read from a file. It shows the
scans the "already scanned" guardrail would hand the asker and no more: on
this build, which has no accounts, the scans of the instance; for a scan
owned by an account, nothing to anyone else.

## Across scans

At the end of a scan, the values that name somebody or something are written in
an index: e-mails, phone numbers, people, companies, accounts, identifiers,
fingerprints. [SCHEMA.md](SCHEMA.md#values-compared-between-scans) lists the
categories, those left out and why, and when two values are the same one. These
routes read that index and send nothing anywhere. It holds 5000 values a scan
at most, and goes with the scan.

A scan saved before 3.1 is indexed by the hourly housekeeping, which also runs
when the server starts, after it has started answering.

### GET /api/s/{url_id}/elsewhere

The findings of a scan that the scans of other domains have too. Two scans of
one domain do not count, nor do a domain and its own subdomain.

```json
{
  "url_id": "sTXhNdQ-fVq4xyuzDA31UEdD",
  "domain": "acme-industries.example",
  "available": true,
  "values": [
    {
      "category": "emails", "at": 32, "domains": 1,
      "scans": [
        {
          "url_id": "x0Jm4fJq1cVbYt7uQeWnR2sK", "domain": "meridian-outillage.example",
          "completed_at": "2026-12-20T06:02:44Z", "category": "emails", "at": 1,
          "first_seen": "2009-03", "last_seen": "2016-02",
          "presence": "present", "presence_at": "2016-02-12", "imported": false
        }
      ]
    }
  ],
  "domains": [{ "domain": "meridian-outillage.example", "values": 15 }]
}
```

| Field | Meaning |
|---|---|
| `available` | `false` while the scan is not indexed: it has just ended, it was saved by an earlier version and waits its turn, or it is not one of the asker's. `values` and `domains` are then empty. |
| `values[].category`, `values[].at` | The finding, by its category and its place in `results[category]`, from 0. A value is not repeated here: two findings may be written the same, and a secret is not written at all. |
| `values[].domains` | How many other domains have it. `scans` lists 50 of them at most, the earliest seen first. |
| `values[].scans[]` | One entry per other domain, its latest scan that has the value, one made here before one read from a file (`imported`): the finding there (`category`, `at`), over which period and in what state. `presence` has the values of the [JSON Lines field](SCHEMA.md#a-finding-line) of that name. |
| `domains` | Every other domain, with how many findings it shares, the most first. |

`/s/{url_id}?at={category}.{at}`, after the `#`, opens a report on that finding.

### POST /api/search

The scans that have a value, or a value that holds a text.

```bash
curl -s localhost:8000/api/search -H 'Content-Type: application/json' \
  -d '{"q": "p.lefebvre@acme-industries.example"}'
```

| Field of the request | Meaning |
|---|---|
| `q` | What to look for, 3 characters at least (`422` with `error: "too_short"` otherwise), 500 at most. Several words must all be in the value. A phone number is found however it is written, a company by its SIREN, SIRET or VAT number, a profile by its address. A secret is found by its fingerprint, computed here from the whole of it: a part finds nothing. |
| `limit` | Lines at most, a line being a value in a scan: 200 by default, 1000 at most. |

It is a `POST`, though it changes nothing, so that what is looked for does not
end up in the address, hence in the log of a proxy.

| Field of the answer | Meaning |
|---|---|
| `query` | `q`, as it was sent. |
| `values[]` | One entry per value: `value` as a report writes it (a secret by its name and its fingerprint), `category`, `kind`, the kind it is compared as, and `scans`, the newest first, each with the fields of `values[].scans[]` above and its own `value`. A value found whole comes first, then those that the most domains have. |
| `count`, `truncated` | Lines in the answer, and whether there were more. |
| `searched` | Scans searched. |
| `waiting` | Scans that are not indexed yet, and were not searched. |
| `cut` | Scans that had more than 5000 values: some of theirs may be missing. |

Both show the scans of whoever asks and no others: on this build, which has no
accounts, those of the instance. For a scan owned by an account, `elsewhere`
answers anybody else as if the scan were not indexed.

### GET /api/my/keys

The keys of the asker's scans, for the page of the watched terms, which
compares the terms of a case with them in the browser. It takes no parameter:
nothing of the list is sent. It gives the 200 latest scans, the newest first,
and 50 000 keys in all. The keys are those of `/api/s/{url_id}/keys`,
fingerprints and hashes left out as there, each with its period and its state.
The sample report is not among the scans. A scan with the 153 keys of the
sample report weighs some 13 KB, under 3 KB compressed.

```json
{
  "scans": [
    {
      "url_id": "x0Jm4fJq1cVbYt7uQeWnR2sK", "domain": "meridian-outillage.example",
      "completed_at": "2026-12-20T06:02:44Z", "imported": false,
      "keys": [["email", "p.lefebvre@acme-industries.example", "emails", 1, "2009-03", "2016-02", "present"]]
    }
  ],
  "truncated": false
}
```

| Field | Meaning |
|---|---|
| `scans[]` | One entry per scan, the newest first: `url_id`, `domain`, `completed_at`, and `imported` for one read from a file. A scan that has no key is listed too, with an empty `keys`: it was compared. A scan not indexed yet is not. |
| `scans[].keys[]` | `[kind, norm, category, at, first_seen, last_seen, presence]`: the key, by the rules of [the values compared between scans](SCHEMA.md#values-compared-between-scans); the finding, by its category and its place in `results[category]`, which `/s/{url_id}?at={category}.{at}` opens; the period it was seen over, and `presence` as in `elsewhere`. |
| `truncated` | `true` when there are more than the 200 latest scans, or more than 50 000 keys in them: the oldest were left out. |

It reads the scans of whoever asks, as `/api/search` does. On an instance
without accounts, that is every scan of the instance: whoever reaches the
instance reads their keys, as `/api/search` already lets them find their
values. The instance listens on `127.0.0.1` by default.

## Watched terms

The list of names, e-mails, numbers and domains a reader follows stays in the
browser, and is compared there (`frontend/terms.js`). These two routes give what
it is compared with. Neither takes a term, and both have the access of the
report: the `url_id`. They answer `404` for an unknown scan, `410` for an
expired one, and `available: false` with `reason: "not_completed"` for one that
has not ended.

### GET /api/s/{url_id}/keys

The normal form of the findings that name somebody or something, by the rules of
[the values compared between scans](SCHEMA.md#values-compared-between-scans).
Each key is the category of the finding, its place in `results[category]`, the
kind of the key and its normal form. Fingerprints and hashes are left out.

```json
{
  "url_id": "sTXhNdQ-fVq4xyuzDA31UEdD",
  "available": true,
  "keys": [["emails", 32, "email", "p.lefebvre@acme-industries.example"], ["phones", 0, "phone", "33199001234"]]
}
```

### GET /api/s/{url_id}/texts

The text kept of the pages, the one `/search` looks in, its passwords masked, 40 pages
at a time. `after` is the number of pages already read (0 by default); `next` is
the `after` of the following answer, `null` at the end. `total` counts the pages
whose text is kept; `partial`, `pages_indexed` and `pages_scraped` are those of
`/search`. `reason` is `"no_text"` when the scan kept none.

```json
{
  "url_id": "sTXhNdQ-fVq4xyuzDA31UEdD",
  "available": true, "reason": null,
  "total": 132, "next": 40,
  "pages": [{ "timestamp": "20120922234842", "url": "http://acme-industries.example/contact", "text": "Contact us..." }],
  "pages_indexed": 132, "pages_scraped": 132, "partial": false
}
```

## Status

| Method and path | Description |
|---|---|
| `GET /api/health` | `{ status, active_jobs, uptime_seconds, version, commit, built_at, instance }`. `commit` and `built_at` are empty outside a Docker build. `instance` is a salted hash of the instance id (not the id archive.org sees): the command line compares it with its own to tell a server working in another database, which does not take turns with it. |
| `GET /api/stats` | `{ total_scans_run, active_jobs }`. |
| `GET /.well-known/security.txt`, `GET /security.txt` | Where to report a vulnerability of this instance: the `OPERATOR_CONTACT`, published to whoever can reach it. `404` when none is set. |
| `GET /api/service-status` | One call for the interface: `archive` (archive.org health and the current request rate) and `service`, described below; with `COMMONCRAWL_ENABLED`, `commoncrawl` too: `state` (`ok`, `slow`, `paused`), `message`, `cooldown_remaining`, and the state of each host (`index`, `data`). |
| `GET /api/archive-status` | archive.org health alone: `state` (`ok`, `slow` or `paused`), `message`, `cooldown_remaining`, `last_latency`, `rate_per_minute`. |
| `GET /api/diagnostics` | For whoever runs the instance, after archive.org has slowed it down or blocked it. Answered only when `CONFIG_PANEL_ENABLED` (`404` otherwise). Names no domain and no scan. Described below. |

`service` in `/api/service-status`:

| Field | Meaning |
|---|---|
| `state` | `ok`, `busy` (three scans or more waiting for a slot; a scan held by a pause of archive.org is not counted) or `maintenance`. |
| `active`, `waiting` | Scans running and scans waiting. |
| `max_active`, `max_queue` | `MAX_ACTIVE_TOTAL` and `MAX_QUEUE_TOTAL`. |
| `maintenance`, `maintenance_message`, `notice` | Operator messages, when set. |
| `last_scan_at` | When the last scan was submitted. |
| `retention_days` | `SCAN_RETENTION_DAYS`. |
| `config_panel`, `setup_completed` | Whether `/api/config` is enabled, and whether the first-run wizard is done. |
| `snapshot_ceiling` | The ceiling a scan is trimmed to (`HOSTED_SNAPSHOT_CEILING`); `0` means none. |
| `max_selected_snapshots` | The longest `selected_snapshots` list a scan request may carry (5000). |
| `sources` | The archives a scan may read here: `["wayback"]`, or `["wayback", "commoncrawl"]` when `COMMONCRAWL_ENABLED` is set. The scan form offers a choice only in the second case. |
| `scan_import`, `scan_import_max_bytes` | Whether this instance imports scans from a file (`SCAN_IMPORT_ENABLED`, with the Settings page on), and the largest it takes. |
| `page_cache` | `true` when this instance keeps pages on disk (`PAGE_CACHE_ENABLED`, with the Settings page on): a scan may then take less time than its number of pages says. Absent otherwise. |

`/api/diagnostics`:

| Field | Meaning |
|---|---|
| `uptime_seconds` | Since the process started. |
| `rate` | The request rate in force (`per_minute`), its `start`, `min` and `max`, the pause in progress (`pause_remaining`, seconds), and since the start the rate cuts (`refusals`), `pauses` and `paused_seconds`. |
| `breaker` | The circuit breaker: `open`, `hard_block`, `cooldown_remaining`, `recent_failures`, `last_latency`, `seconds_since_last_success`, and for the index alone `index_paused`, `index_cooldown_remaining`, `index_recent_timeouts`, `index_timeouts_total`. |
| `requests` | Requests sent to archive.org since the start, per endpoint (`cdx`, `cdx_resume`, `replay`, `favicon`). |
| `incidents` | Abnormal answers: `since_start` per `endpoint/kind`, `last_24h` the same from the incident log, `last` the latest (`kind`, `endpoint`, `http_status`, `at`). |
| `queue` | Scans `active` and `waiting`. |
| `index_cache` | The cached indexes: `files`, `bytes`, `max_bytes`, `max_age_seconds`, queries `not_asked_again` for now (a recent failure), index requests `in_flight`. |
| `page_cache` | Only when pages are kept on disk (`PAGE_CACHE_ENABLED`): `files`, `bytes`, `max_bytes`. |
| `commoncrawl` | Only with `COMMONCRAWL_ENABLED`. Per host (`index`, `data`): the rate in force (`rate_per_minute`), `pause_remaining`, `refusals`, `pauses`, `paused_seconds`, `requests` sent and `answers` by outcome since the start, and the `breaker` (`open`, `hard_block`, `cooldown_remaining`, `recent_failures`, `seconds_since_last_success`). Kept apart from the archive.org figures above. |
| `last_scans` | The last ten scans that ended: an eight-character reference (`job`, not the id), `status`, `error`, `ended_at`, `pages_selected`, `pages_scraped`, `pages_failed`, `connections_opened`, `duration_seconds`, what each cost archive.org (`archive`: requests, incidents, rate cuts, pauses, average and final rate) and where its time went (`timings`, seconds per phase). The same two objects are in each scan's `meta` (`archive`, `timings`). |

## Self-host configuration

The Settings page in the UI is backed by these. All of them answer `404` when
`CONFIG_PANEL_ENABLED=0`.

| Method and path | Description |
|---|---|
| `GET /api/config` | Current value, value at startup, recommended value, bounds and risk zones of every editable setting, grouped. |
| `PUT /api/config` | `{ "key": value, ... }`: validates, applies while the server runs and stores the values so they survive a restart. Answers `{ "applied": [...], "restart_required": [...] }`, or `400` for an unknown setting, a value out of bounds or a body that is not JSON. |
| `POST /api/config/reset` | `{ "keys": ["..."] }` drops those stored values, `{}` drops all of them: the settings go back to what the server started with (`.env`). |
| `POST /api/config/restart` | Restart the server process. `409` with `error: "restart_unavailable"` when it runs under `--reload` or `--workers`: the process that started it has to be restarted. |
| `POST /api/config/complete-setup` | Mark the first-run wizard as done. |

`CORS_ORIGINS`, `EXPOSE_API_DOCS` and `MAX_REQUEST_BODY_BYTES` are not
editable here: they are read once, when the server starts, from `.env` or
the environment.

## Refused before the route

- **`400`, plain text, `Invalid Host header: ...`**: the `Host` header is not
  a name this instance answers to. `localhost`, IP addresses, the hosts of
  `CORS_ORIGINS` and the names in `ALLOWED_HOSTS` are accepted. The message
  names the line to add to `.env`.
- **`403` with `error: "cross_origin"`**: a `POST`, `PUT`, `PATCH` or `DELETE`
  sent by a page of another origin. A request that carries neither an
  `Origin` nor a `Sec-Fetch-Site` header (curl, a script) is not concerned.
  An origin listed in `CORS_ORIGINS` is let in, for `GET`, `POST` and
  `DELETE`: `PUT /api/config` fails its preflight request, so an interface
  served elsewhere cannot save a setting.
- **`413`, `Request body too large.`**: the body is longer than
  `MAX_REQUEST_BODY_BYTES` (2 MB by default). `POST /api/import` has its own
  limit, 50 MB.

## Errors

Errors follow FastAPI conventions: `{ "detail": ... }`, where `detail` is a
sentence or an object with an `error` code and a `message`. `400` (host not
allowed, or a refused setting), `403` (`cross_origin`, `sample_report`), `404`
(unknown job or scan), `408` (`upload_timeout`, an imported file that took over
five minutes to arrive), `409` (`not_completed`, a scan compared before it
completed; `not_archivable`, `import_busy`, `restart_unavailable`), `410` (scan
expired),
`413` (body too large), `422` (validation), `429` (per-address limit), `502`
(the archive.org index could not be read) and `503` (requests to archive.org
paused, for the preview, or queue full).
