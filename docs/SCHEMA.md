# WayTrace report schema

A scan produces one report. It comes in four formats, from the API
(`/api/s/{url_id}/export.json`, `export.jsonl`, `export.csv`, `export.html`)
and from the command line (`python -m waytrace scan`, `python -m waytrace export`):

| Format | What it is | Read it with |
|---|---|---|
| `json` | The report: a few fields about the scan, its `meta`, and `results`, one list per category with each finding as its extractor stored it. | Anything that reads JSON. The reference for this document. |
| `jsonl` | JSON Lines: one line about the scan, then one line per finding, every line with the same keys. | `jq`, `grep`, an import into another tool. |
| `csv` | One row per finding: `category`, `value`, `first_seen`, `last_seen`, `occurrences`, `source`, `last_source` (the last capture that shows the value), `captures` (how many do), `presence`, `presence_at`, `proof` (its address), `property` (the tag a `meta_info` or `html_titles` value was read in), `absent_before_at`, `absent_before_url` (the capture of its page read just before it appeared, without it, when `appeared` is proved). A cell that a spreadsheet would read as a formula is prefixed with `'` (see [API.md](API.md)). | A spreadsheet. |
| `html` | The report page with the report inside, opened without a server. | A browser. |

The page makes three other files from the findings one chooses: a report in
Markdown, a STIX 2.1 bundle, a MISP event
([what the browser exports](#what-the-browser-exports)).

This document describes `json` and `jsonl`, field by field. Every field
listed here is checked against the code by `backend/tests/test_schema.py`,
which runs a scan of a synthetic archive and fails when a field appears,
disappears or changes type without this file saying so.

## Versioning

The schema version is **1**. It is written in every JSON Lines file
(`schema_version` on the first line) and printed by `python -m waytrace
version`. The JSON report does not carry it yet (see
[Inconsistencies](#inconsistencies-in-schema-1)).

What the version covers:

- **Stable** in schema 1: the JSON Lines records in full, and in the JSON
  report the fields of [Report fields](#report-fields), of
  [Fields of every finding](#fields-of-every-finding), the column
  "Always present" of [Categories](#categories), and the values of the
  [enumerations](#enumerations).
- **May change** without a new version: `meta`, its nested objects, the
  fields of a category listed as "Other fields", and `highlights`. They
  describe how the scan went and grow with the tool. A field there is not
  renamed or given a different meaning without an entry in the changelog.

`schema_version` goes up when a stable field is removed or renamed, or
changes type or meaning. A new field, a new category, a new value of an
enumerated field (a new limit, a new failure code) does not change it: a
reader of JSON Lines must ignore keys it does not know and accept enumerated
values it does not know.

## The JSON report

```json
{
  "tool": "WayTrace",
  "domain": "acme-industries.example",
  "url_id": "sTXhNdQ-fVq4xyuzDA31UEdD",
  "exported_at": "2026-12-20T05:18:29.823841+00:00",
  "completed_at": "2026-12-20T05:18:01Z",
  "meta": { "...": "..." },
  "pages": [
    ["20040307041509", "http://www.acme-industries.example/", null],
    ["20040312184402", "http://www.acme-industries.example/contact.html", null]
  ],
  "results": {
    "emails": [
      {
        "value": "oliver.grant@acme-industries.example",
        "first_seen": "2012-08",
        "last_seen": "2021-04",
        "occurrences": 14,
        "presence": "removed",
        "presence_at": "2021-05-19",
        "proof": 274,
        "source_url": "https://web.archive.org/web/20120823001148/http://www.acme-industries.example/team",
        "source_page_id": 113,
        "pages": "113,121,129-130,146,158,171,183,196,209,222,235,248,261"
      }
    ],
    "highlights": [ { "...": "..." } ]
  }
}
```

### Report fields

| Field | Type | Meaning |
|---|---|---|
| `tool` | string | Always `"WayTrace"`. |
| `domain` | string | The domain scanned, lower case, without `www.`, in punycode for an internationalised name. |
| `url_id` | string or null | The 24-character id of the scan: `/s/{url_id}` in the interface. `null` for a scan run with `--no-save`, which no database holds. |
| `exported_at` | string | When this document was written, ISO 8601 with microseconds and offset (`2026-12-20T05:18:29.823841+00:00`). |
| `completed_at` | string or null | When the scan ended, `YYYY-MM-DDTHH:MM:SSZ` in UTC. |
| `meta` | object or null | How the scan went: below. |
| `pages` | list | The captures the scan read, the oldest first: what the numbers in the `pages` and `source_page_id` of the findings point into ([below](#the-captures-read)). Absent from a scan saved before it was kept, from one that found no page to read, and from a failed one. |
| `results` | object or null | The findings: one key per category, each a list (empty when nothing was found or the category was not extracted), plus `highlights`. `null` for a failed scan, `{}` in the `export.json` of the API: `meta.error` tells one in both. |

The answer of `GET /api/s/{url_id}` holds the same `domain`, `url_id`,
`completed_at`, `meta`, `pages` and `results`, with `status`, `created_at`,
`expires_at`, `is_published`, `published_at` around them, and `owned`,
`can_publish`; `python -m waytrace export` reads either.

### The captures read

`pages[0]` is capture 1, `pages[1]` capture 2, and so on. Each is a list of
three:

1. the instant of the capture, 14 digits (`YYYYMMDDhhmmss`, UTC);
2. the archived URL, its password masked if it holds one;
3. `null` when the address of the capture is
   `https://web.archive.org/web/{1}/{2}`, else that address: a Common Crawl
   capture is linked by the index lookup that returns it (see `source_url`
   [below](#fields-of-every-finding)).

A capture is there when its page was downloaded and read, even in part, or
when the index gives it the content of one that was (same path, same digest):
the scan does not download the same page twice, and the value was there at
that date too (`meta.pages_same_content` counts them). Not for what its HTTP
headers said, which are not in the digest: a value read in the headers
(`http_headers`, and what `hosting`, `subdomains`, `csp_sources`,
`related_domains` and `darknet_addresses` take from them) has the captures
downloaded only. One the archive did not
give is not.

### meta

The `meta` of a completed scan that found pages to read. The rate figures and
timings are measurements, not promises.

| Field | Type | Meaning |
|---|---|---|
| `domain` | string | As in the report. |
| `total_snapshots_found` | integer or null | Usable captures (HTML pages answered `200`) in the part of the capture index read for the domain. With selected captures (the scope page, or `--include-subdomain`), read from the copy of the index this instance holds; `null` without one: what the archive holds is not known then. |
| `snapshots_analyzed` | integer | The pages **selected** for download (not the pages read: see `pages_scraped`). |
| `pages_attempted` | integer | Selected pages the download counted, fetched or not: the pages refused or abandoned are in it, even those never asked for. Below `snapshots_analyzed` only when the time ran out. |
| `pages_scraped` | integer | Pages downloaded with a body. |
| `pages_failed` | integer | `pages_attempted` minus `pages_scraped`: no capture behind the address, errors, and the pages counted below as blocked or abandoned. |
| `pages_blocked` | integer | Pages archive.org refused to this machine (a `403`, a block page), or not asked for because it was refusing its requests or connections. |
| `pages_abandoned` | integer | Pages not asked for because archive.org cut the connection on nearly every request. |
| `pages_unreachable` | integer | Pages never sent to archive.org: the DNS or the network of this machine failed. Absent from a scan saved before it was recorded. |
| `pages_missing` | integer | Pages the archive answered it does not have (`404`) or will not give (excluded): the only ones of `pages_failed` that are gaps of the archive. Absent from a scan saved before it was recorded. |
| `pages_truncated` | integer | Pages kept without their end: over 10 MB, or a transfer that broke off. |
| `pages_unextracted` | integer | Pages downloaded that the scan had no time left to read. |
| `pages_deduped` | integer | Captures dropped from the selection because their content was identical to one already taken. With selected captures: those not asked for because another one, at the same URL, has the same digest; `snapshots_analyzed` plus this is the number handed to the scan. |
| `site_files` | object | Only on a scan asked to read the scripts, `robots.txt`, sitemaps, `security.txt` and `ads.txt` (`config.site_files`): `files` asked for, `by_kind`, `read` (those received, by kind), `pages_left_out` to make room for them, `candidates`, `left_out` by reason, `reason` when none was read, `unlisted`, the kinds the index was read too early to list ([API.md](API.md#post-apiscanfiles)), and `captures`, the rows of [the captures read](#the-captures-read) that are files read, or count as read for having the content of one (absent from a scan saved before it was recorded). They are counted among the pages of the other fields. |
| `pages_same_content` | integer | Captures not downloaded because the index gives them the content of one that was read: they count as read, at their date ([the captures read](#the-captures-read)). |
| `last_read` | string or null | Day of the last capture read, `YYYY-MM-DD`: how far this report sees. `null` when no page was read. |
| `pages_indexed` | integer or null | Pages whose visible text the full-text search covers. |
| `search_partial` | boolean | True when the full-text search covers part of the pages read (600 at most). |
| `extractor` | integer | The version of the extraction that read the pages. Two scans with different ones differ without the site having changed: the comparison says it. Absent up to 3.1. |
| `text_lines` | boolean | The text of the pages is kept with its line breaks, which the comparison of two captures of a page reads. Absent from the scans made before 3.1, whose texts are on one line. |
| `demo` | boolean | `true` on the sample report, whose data is invented ([API.md](API.md#the-sample-report)). Absent from a scan. |
| `requests_sent` | integer or null | Requests the download sent, redirect hops and retries included. |
| `connections_opened` | integer or null | Connections the download opened. |
| `pages_redated` | integer | Pages archive.org answered with another capture than the one asked for (the nearest it could give). Each is dated by the capture received, not by the one asked for. |
| `pages_from_cache` | integer | Only on an instance that keeps pages on disk (`PAGE_CACHE_ENABLED`): of `pages_scraped`, those an earlier scan had left there, for which nothing was asked of archive.org. |
| `extraction` | object | What the extraction cut on pages too large or too slow: below. |
| `pages_inconclusive` | object | Captures read that show something else than the page, by kind: `challenge` (a bot-check screen), `outage` (the site was down that day, or under maintenance), `shell` (a JavaScript application with none of its text). What they hold is extracted; what they lack proves nothing. |
| `truncated` | boolean | True when the report covers part of the selection. |
| `truncation_reason` | string or null | Why: `scrape_budget`, `incomplete` or `extract_budget` ([enumerations](#enumerations)). |
| `unique_paths` | integer or null | Distinct addresses among the usable captures of the index. `null` with selected captures. |
| `narrow_sample` | boolean | True when that number is too small for the coverage to mean much: the report is a narrow sample of a much larger index. |
| `index_age_seconds` | integer or null | Age of the capture index the pages were chosen from, when it came from this instance's cache; `null` when it was just read from archive.org, or with selected captures. |
| `index_stale` | boolean | True when that index was an earlier answer, past its six hours, used because archive.org did not answer. |
| `index_partial` | string | Only when the capture index was read in part, addresses and subdomains being then missing: `interrupted` (a failure, the deadline, a pause, an answer cut short) or `limit` (as much as asked for was read). |
| `categories_searched` | list of strings | The categories this scan searched, in the order of the registry. A category that is not in it has an empty list in `results` because nothing looked for it: the scan was limited to others, or it collects personal data and the instance leaves those out. Absent from a scan saved before it was recorded. |
| `date_first_seen` | string or null | Month of the earliest usable capture in the period asked for, read or not; with selected captures, of the earliest one selected. `YYYY-MM`. |
| `date_last_seen` | string or null | Month of the latest usable capture in the period asked for, read or not (`last_read` is the last one read); with selected captures, of the latest one selected. `YYYY-MM`. |
| `scan_duration_seconds` | number | From the start of the scan to the end of the extraction. A wait for another WayTrace process of this machine is not part of it (`timings.turn_wait_seconds`). |
| `total_findings` | integer | Findings in `results`, highlights excluded. |
| `strata` | object or null | The outline of the site, drawn in the list of scans: how many values were first seen in one period and last seen in another. `from` and `to`, months (`YYYY-MM`); `step`, the months in a cell (1, 3, 6 or 12, calendar ones); `rows`, lists of `[first cell, last cell, number of values]`, cells counted from the one `from` falls in, 200 rows at most. `null` when nothing is dated; absent from the reports made before 3.1. |
| `timings` | object | Seconds per phase: below. |
| `archive` | object | What the scan cost archive.org: below. |
| `urls` | object | Summary of the URL inventory built from the capture index: counts by state and kind, years, what was kept. Its fields, and the inventory itself (`/api/s/{url_id}/urls`), are described in [docs/API.md](API.md). Built from the Wayback index only: a scan of Common Crawl alone has `{"available": false, "reason": "commoncrawl"}`. |
| `imported` | object | Only on a scan read from a [WayTrace archive](ARCHIVE_FORMAT.md) and not made by this instance, whose content nothing proves: `at`, when it was imported; `exported_at` and `written_by`, the date and the version the file gives; `sha256`, its checksum; `again`, whether the scan it was written from was itself imported; `left_out`, how many values could not be written in the file; `not_kept`, the findings left out because the instance does not collect these personal data, by category. |
| `source` | string | Only on a scan that read Common Crawl: the source asked for, `commoncrawl` or `both`. Absent means `wayback`. |
| `sources` | list of strings | Only on a scan that read Common Crawl: the archives the report was made from, `wayback` and/or `commoncrawl`. Absent means `["wayback"]`. |
| `sources_failed` | object | Only when an archive of a scan of both could not be read and the other made the report: `{"wayback": "cdx_timeout"}`, with the [failure code](#enumerations) of the archive that failed. |
| `commoncrawl` | object | Only on a scan that read Common Crawl: below. |

On a scan of both archives the counts above (`total_snapshots_found`,
`snapshots_analyzed`, `pages_*`, the dates) cover both, except
`pages_blocked`, `pages_abandoned`, `requests_sent`, `connections_opened`,
`archive` and `urls`, which stay archive.org's.

A completed scan whose index held no usable page has these fields only in
its meta: `domain`, `total_snapshots_found`, `snapshots_analyzed`,
`pages_scraped`, `pages_failed`, `pages_deduped`, `pages_attempted`,
`truncated`, `truncation_reason`, `date_first_seen`, `date_last_seen`, `extractor`,
`categories_searched`, `scan_duration_seconds`, `timings`, `archive` and `urls`. Every list of its results
is empty.

A scan that read Common Crawl adds its four fields to that list (`source`,
`sources`, `sources_failed` when an archive failed, `commoncrawl`).

### meta.commoncrawl

Present only when the scan read Common Crawl (`COMMONCRAWL_ENABLED`, and
`config.source` `commoncrawl` or `both`).

| Field | Type | Meaning |
|---|---|---|
| `available` | boolean | False when Common Crawl's index could not be read at all (`error` says why). |
| `error` | string or null | `commoncrawl_paused`, `commoncrawl_blocked`, `commoncrawl_unreachable` or `commoncrawl_disabled` ([failure codes](#enumerations)). |
| `html_snapshots` | integer | Usable captures in the part of the index read. |
| `unique_paths` | integer | Distinct addresses among them. |
| `hosts` | integer | Distinct hosts among them. |
| `date_range` | object | `first` and `last` month of those captures, `YYYY-MM`. |
| `crawls` | list | One object per crawl read: `id` (`CC-MAIN-YYYY-WW`), `from`, `to`, `pages_total` (index pages the crawl has for the domain), `pages_planned`, `pages_read`, `rows`, `usable`, `complete`, `error`. |
| `partial` | boolean | True when part of the index plan was left unread. |
| `stopped` | string or null | Why the reading or the download stopped early: `cc_deadline`, `cc_budget`, `commoncrawl_paused`, `blocked`, `commoncrawl_disabled` (Common Crawl turned off during the scan). |
| `selected` | integer | Common Crawl captures selected for download. |
| `dropped_as_duplicate` | integer | Common Crawl captures of an address and a month the Wayback selection already held, not downloaded, so that a capture counts once. |
| `pages_scraped` | integer | Common Crawl's share of `pages_scraped` above. |
| `pages_failed` | integer | Its share of `pages_failed`. |
| `pages_truncated` | integer | Its share of `pages_truncated`: a record whose end is missing (cut by the crawler, short, or over 10 MB). |
| `failures` | object | Pages not read, by code: `revisit`, `not_html`, `warc_mismatch`, `warc_parse`, `warc_type`, `range_ignored`, `redirect`, `http_404`, `http_4xx`, `http_503`, `http_5xx`, `conn`, `blocked`, `bad_url`. |
| `requests` | object | Requests sent to Common Crawl, retries included: `index`, `data`. |
| `request_budget` | integer | The per-scan bound, `CC_REQUEST_BUDGET` (0 = none). |
| `budget_exhausted` | boolean | Whether it was reached. |
| `searchable` | boolean | Whether the full-text search covers the Common Crawl pages: true for a scan of Common Crawl alone, false for a scan of both (a hit there opens a Wayback replay). |

### meta.extraction

| Field | Type | Meaning |
|---|---|---|
| `pages_truncated` | integer | Pages whose text was read up to the size limit only. |
| `pages_partial` | integer | Pages on which categories were skipped when the page ran out of time. |
| `pages_capped` | integer | Pages that held more new values for a category than one page may add. |
| `skipped_categories` | object | Category name to the number of pages it was skipped on. |
| `dropped_values` | object | Category name to the number of values dropped by that ceiling and, for `sensitive_paths`, of files of the index past [the thousand listed](#what-the-index-answers). |
| `shortened` | object | Category name to the number of findings whose text is cut: it ends with `…`, and the finding has its `full_length`. |
| `variants_left_out` | object | Category name to the number of contexts, forms, file names or dated copies its findings were met with and do not list. Each finding has its own `variants_left_out`. |
| `favicons_not_hashed` | integer | Icons without `md5`, `sha256` and `shodan`: archive.org is asked for the 16 newest only, and does not have them all. |

A value last seen on a page that was truncated, partial or capped is not proof
that it was removed. The last three are about what a finding shows: nothing
found is missing from the report for them.

### meta.timings

| Field | Type | Meaning |
|---|---|---|
| `queued_seconds` | number | Waiting in the queue before the scan started. |
| `turn_wait_seconds` | number | Only when the scan waited for another WayTrace process of this machine (a command-line scan) to finish with archive.org. Not counted in the scan's time limit nor in `scan_duration_seconds`. |
| `index_seconds` | number | Reading the capture index. Absent with selected captures. |
| `download_seconds` | number | The download, pauses included. |
| `extraction_seconds` | number | Reading the pages. It overlaps the download: the two do not add up. |
| `finalize_seconds` | number | Assembling the results, the favicon hashes and the highlights. |
| `search_index_seconds` | number | Writing the full-text index. |

### meta.archive

| Field | Type | Meaning |
|---|---|---|
| `requests` | object | Requests the scan sent to archive.org, by endpoint: `cdx`, `cdx_resume`, `replay` (the pages), `favicon`. An index read made for several callers at once (another scope page or scan of the same domain, which the scan waited for instead of asking again) counts whole in each of them, as if each had sent it. |
| `incidents` | object | Abnormal answers to those requests by `endpoint/kind`, the kinds being `http_429`, `http_503`, `http_5xx`, `timeout`, `conn_refused`, `conn_reset`, `http_refused` (a `403`, a block page), `http_block` (the one of them that stopped the scan) and `unreadable` (an answer whose headers or encoding could not be read). |
| `refusals` | integer | Times the rate governor was cut by a refusal while the scan ran. |
| `pauses` | integer | Pauses every request was held for while the scan ran (a 429 or a 503 with Retry-After, a cut connection). |
| `paused_seconds` | number | Their total length. |
| `rate_avg_per_minute` | number or null | Pages per minute over the download, pauses included; `null` for a download under a second. |
| `rate_end_per_minute` | number | The governor's rate when the scan ended. |

`requests` and `incidents` are the scan's own from 3.3.0 on. Up to 3.2, with
several scans or scope pages at once in a process, they also counted what the
others sent meanwhile; a scan made then keeps those figures. `refusals`,
`pauses` and `paused_seconds` are the process's, whatever caused them: a pause
holds the requests of every scan.

### meta of a failed scan

| Field | Type | Meaning |
|---|---|---|
| `domain` | string | As in the report. Absent when the scan failed before it started. |
| `error` | string | The failure code ([enumerations](#enumerations)). |
| `failed_at` | string | When it failed, `YYYY-MM-DDTHH:MM:SSZ`. |
| `scan_duration_seconds` | number | Until it failed. Absent when it failed before it started. |

The exception behind the code is kept in the database (`error_detail`) and
never exported. A failed scan has `results: null` (`{}` in the `export.json` of
the API).

### What the index answers

A page can name a file the site never served, and the archive can hold a copy
of one no page read links to. Where the capture index the scan read lists the
address, the finding says so. Nothing is asked of the archive for it.

| Field | Type | Meaning |
|---|---|---|
| `index_answer` | string | `copy`: at least one capture of that address was answered `200`. `never_ok`: none was, in the part of the index the scan read. Absent when the index does not list the address, gives no status for one of its captures, or holds one capture per address only. |
| `copy_at` | string | With `copy`: the day of the last capture answered `200`, `YYYY-MM-DD`. |
| `copy_url` | string | With `copy`: its address in the archive. |
| `copy_kind` | string | With `copy`: what it was served as, a kind of the [URL inventory](API.md). A dump or a key served as a `page` is most often the error page of the site. |
| `index_codes` | list of integers | With `never_ok`: the statuses the address was answered. |

`sensitive_paths` and `linked_documents` have either; `endpoints` and `assets`,
known by their path, only `never_ok`, when no host of the domain served it.

`sensitive_paths` also lists the files with a sensitive name (the `sensitive`
of the URL inventory) that the index has a copy of and no page read names:
their `source` is `index`, their dates and count are those of their own
captures answered `200`, their `presence` is judged on their own address, and
they have no `pages`. 1,000 at most, the leaks first; the others are counted in
`meta.extraction.dropped_values`. A file never answered `200`, or served as a
page, is not given the level of a leak.

### Fields of every finding

Each list in `results` holds objects. These fields can appear on a finding of
any category; the category adds its own ([Categories](#categories)).

| Field | Type | Meaning |
|---|---|---|
| `first_seen` | string | Month of the earliest capture carrying the value, `YYYY-MM`. |
| `last_seen` | string | Month of the latest capture carrying the value, `YYYY-MM`. |
| `occurrences` | integer | Captures carrying the value (once per capture). |
| `pages` | string | Every capture read that shows the value, by number ([the captures read](#the-captures-read)): runs in ascending order, `"1-4,9,12-15"`. Absent for a value known from the capture index only, and from scans saved before it was kept. |
| `presence` | string | Whether the value is still there, as far as the archive shows: `present`, `quiet`, `unread`, `page_gone` or `removed` ([below](#presence)). Absent when nothing can be said. |
| `presence_at` | string | The day of the capture that settles it, `YYYY-MM-DD`. |
| `proof` | integer or string | That capture: its number when the scan read it ([the captures read](#the-captures-read)), else its address. |
| `unread` | integer | More recent captures of its pages that exist and say nothing, when there are any (`unread`, after the last reading; `removed`, after the first reading without it; `page_gone`, between the last reading and the end of the page). |
| `quiet_pages` | integer | Pages that still showed the value when they were last captured, long ago, beside those that lost it since. Absent when there is none. |
| `appeared` | string | Only ever `"proved"`, and absent otherwise: the page that first showed the value had been read before without it. Absent, `first_seen` may only be the first reading of that page. |
| `appeared_after` | integer | With `appeared` only: the number of the last capture of that page read whole without the value ([the captures read](#the-captures-read)). The value appeared between that capture and `source_page_id`. Absent from scans saved before it was kept. |
| `source_url` | string | The archived capture the value was first read on, a `https://web.archive.org/web/{timestamp}/{url}` address. Absent for a subdomain seen in the URL of a capture only. Of a file known from the index (`source: "index"` in `sensitive_paths`), its last copy, which nobody read. When that capture is a Common Crawl one, the index lookup that returns it: `https://index.commoncrawl.org/{crawl}-index?url=...&output=json&from={timestamp}&to={timestamp}` (Common Crawl has no page replay: it answers JSON, with the record's file, offset and length). |
| `source_page_id` | integer | Number of that capture: the first one in `pages`. Two findings with the same number come from the same capture. In scans saved before `pages` was kept, the captures were numbered in the order they were read. |
| `read_in` | list | What showed the value, when a file of the site did: `page`, `script`, `robots`, `sitemap`, `security`, `ads`. Absent for a value only pages showed. A file is a page of its own for `presence`. An AdSense account whose `read_in` is `["ads"]` is only a record of the ads.txt: it ties the site to no other scan. |
| `sources` | object | Only on a scan that read Common Crawl: what each archive saw of the value, `{"wayback": {"first_seen", "last_seen", "occurrences"}, "commoncrawl": {...}}`, a key per archive that saw it. The fields above are their combination: the earlier `first_seen`, the later `last_seen`, the sum of `occurrences`. In a JSON Lines line it is a field of its own, `sources`. |

Findings are sorted by `occurrences`, most frequent first.

`first_seen`, `last_seen`, `occurrences`, `source_url` and `source_page_id`
all follow from `pages`: the month of its first and of its last capture, their
number, and the first of them. One category can say more than its `pages`: a
subdomain is also known by the address of a capture that could not be read,
which dates and counts it and has no number. In the other direction, a page
that held more new values of a category than one page may add
(`meta.extraction.dropped_values`) is not in the `pages` of the values it did
not get to keep, if another page brought them later.

### Presence

A value is judged on its pages, those that showed it, by the captures of them
the scan read and by the capture index it chose them from. For one page:

| Value | Meaning | `presence_at` and `proof` |
|---|---|---|
| `present` | The last capture of the page the index lists with a `200` shows the value, and is recent as the index goes: within a year of the last capture of the domain (`meta.urls.recent_since`). | That capture. |
| `quiet` | The same, but that capture is older, or the index lists a redirection of the page after it: the value was there that day. | That capture. |
| `unread` | The page showed the value when it was last read, and more recent captures exist that say nothing: not downloaded, cut short, or showing something else than the page (`meta.pages_inconclusive`). `unread` counts them. | That last reading. In a report made before 3.4 it may not show the value: it does when its number is in `pages`. |
| `page_gone` | The page answers 404 or 410 since. In a report whose `meta.extractor` is 2 or less, or absent, a redirection from its own address counted too. | The first such answer. |
| `removed` | The page was read again later without the value, and every reading since says the same. Captures after the first reading without it that nobody read are counted in `unread`: the value was missing that day, whatever they hold. Up to 3.3, such a value was `unread`. | The first reading without it: the value left between `last_seen` and that day. |

When the value was on several pages, the page that leaves the question most
open decides: `present` if one of them is, else `unread` if one is, else
`page_gone` if one is, and `removed` only when every page proves it. A `quiet`
page decides unless another showed the value later; it is then counted in
`quiet_pages`, beside the state the others give. Among pages in the same state,
the latest date is given. The reason for that order:
a value still shown somewhere is there, whatever its other pages say; while a
capture nobody read after a page last showed it may show it still, it cannot be
called gone; and `removed`, the strongest claim, is the only one that needs all
of them.

What none of the four says:

- `present` is about the last capture, not today: read it with its date. On a
  domain the archive left in 2009, a value is `present` in 2009.
- `removed` and `page_gone` are about the pages where the value was read. It
  may be on another page the scan did not read.
- An http address and its https form are one page, as is an address with or
  without its final slash. The bare domain and `www.` are one page only when
  the index shows them serving the same content at some address, or one
  replacing the other; else a capture of one proves nothing about the other.

There is no `presence` when nothing can be said: the page last answered with
an error that may pass (403, 503), the value was last seen by Common Crawl
(its captures can keep a value from being called removed, never make it so),
a subdomain is known from an address and not from a page, the scan had no
index to look at (captures handed to a server that holds none), an index with
one capture per address, or a scan saved before this was kept. **In those older
scans `presence` is only ever `removed`**, without date nor proof: every page
that carried the value was read again later without it, more recent unread
captures not being looked at.

### highlights

`results.highlights` is a list of the notable findings, grouped. A highlight
says what was found; scans made before 3.4 also carry `pivot_tip`, a sentence
on what to do with it, which nothing reads any more.

| Field | Type | Meaning |
|---|---|---|
| `severity` | string | The level: `LEAK`, `PIVOT`, `CONTEXT` or `BACKGROUND`. Older scans say `CRITICAL`, `HIGH`, `MEDIUM`, `LOW`, read as the same four in that order. |
| `category` | string | The category it is about. Two are not categories: `api_keys_public` (the public-by-design keys of `api_keys`) and `outreach` (social profiles and outgoing links together, in older scans only). |
| `title` | string | One line, in English. |
| `detail` | string | A few values, in English. |
| `values` | list of strings | The values the highlight covers, when it covers part of its category; absent when it covers the whole category. |
| `key` | string | Which rule gave the highlight, the same in every report and from one version to the next (`<level>.<category>[.<what>]`), listed below: what an interface translates the highlight by. Absent from scans made before it existed. |
| `params` | object | The numbers and names the title is made of, by name, as the template of its key says: `count` (an integer) on every key but `pivot.external_resources.parking` (`from` and `to`, two months) and, in older scans, `background.outreach`, lists of strings (`types`, `kinds`, `services`, `algs`, `providers`, `platforms`), `domain`, and for `pivot.technologies.changes` a list of `{technology, change, month}` (`change`: `appeared`, in `month`, or `removed`, at some point between `month`, when it was last seen, and `by`, when its page was read without it). Absent from older scans. |

### Highlight keys

<!-- BEGIN GENERATED: highlight keys (python -m services.extractor --write, from backend/) -->
Every key a highlight can have, with the English template of its title: an
interface writes the highlight in another language from its key and its
`params`, each `{name}` of the template being the param of that name.

| Key | Level | Title |
|---|---|---|
| `leak.api_keys.secret` | LEAK | {count} secret API key(s) ({types}) |
| `pivot.api_keys.public` | PIVOT | {count} public-by-design API key(s) ({types}) |
| `pivot.api_keys.test` | PIVOT | {count} test-mode secret key(s) ({types}) |
| `leak.cloud_buckets.sensitive` | LEAK | {count} sensitive cloud storage object(s) or signed URL(s) |
| `pivot.cloud_buckets.referenced` | PIVOT | {count} cloud bucket(s) |
| `leak.connection_strings.credentials` | LEAK | {count} connection string(s) with credentials ({types}) |
| `pivot.connection_strings.local` | PIVOT | {count} connection string(s) to the server itself (localhost), with a password |
| `leak.directory_listings` | LEAK | {count} directory listing(s) |
| `leak.jwt_tokens.sensitive_claims` | LEAK | {count} JWT token(s) with sensitive claims |
| `leak.internal_ips` | LEAK | {count} internal IP address(es) |
| `pivot.subdomains` | PIVOT | {count} subdomain(s) |
| `pivot.emails.named` | PIVOT | {count} named mailbox(es) @{domain} |
| `pivot.emails.personal` | PIVOT | {count} personal mailbox(es) (consumer webmail) |
| `leak.endpoints.sensitive_paths` | LEAK | {count} sensitive file path(s) linked |
| `leak.assets.sensitive_paths` | LEAK | {count} sensitive file path(s) linked |
| `pivot.endpoints.telling_names` | PIVOT | {count} path(s) whose name suggests a sensitive file |
| `pivot.assets.telling_names` | PIVOT | {count} archive(s) whose name suggests a sensitive file |
| `pivot.endpoints.routes` | PIVOT | {count} admin / API / auth endpoint(s) linked |
| `pivot.analytics_trackers` | PIVOT | {count} analytics tracker ID(s) ({types}) |
| `pivot.persons` | PIVOT | {count} named person(s) |
| `pivot.technologies.changes` | PIVOT | {count} technology change(s) ({changes}) |
| `pivot.jwt_tokens` | PIVOT | {count} JWT token(s) ({algs}) |
| `pivot.favicons.changes` | PIVOT | {count} favicon change(s) |
| `pivot.crypto_addresses` | PIVOT | {count} cryptocurrency address(es) ({types}) |
| `pivot.verification_tags` | PIVOT | {count} domain verification tag(s) ({services}) |
| `pivot.adsense_ids.publishers` | PIVOT | {count} Adsense publisher ID(s) |
| `pivot.hidden_fields` | PIVOT | {count} hidden form field(s) |
| `pivot.js_urls.routes` | PIVOT | {count} sensitive URL(s) in JavaScript |
| `pivot.github_repos` | PIVOT | {count} GitHub repo(s) |
| `leak.pgp_keys.private` | LEAK | {count} PGP private key block(s) published |
| `pivot.pgp_keys` | PIVOT | {count} PGP material reference(s) ({kinds}) |
| `pivot.support_chat` | PIVOT | {count} chat/support widget tenant id(s) |
| `pivot.email_marketing` | PIVOT | {count} marketing-account id(s) |
| `pivot.payment_processors` | PIVOT | {count} merchant id(s) |
| `pivot.cdn_accounts` | PIVOT | {count} media/content SaaS account id(s) |
| `pivot.mobile_apps` | PIVOT | {count} linked mobile app(s) |
| `pivot.sitemaps_and_robots.disclosures` | PIVOT | {count} disclosure file(s) ({kinds}) |
| `pivot.sitemaps_and_robots.security` | PIVOT | security.txt: contact {contacts} |
| `pivot.sitemaps_and_robots.ads` | PIVOT | ads.txt: {count} authorised seller(s) |
| `pivot.phones` | PIVOT | {count} phone number(s) |
| `pivot.french_business_ids` | PIVOT | {count} validated company identifier(s) (SIREN, SIRET, VAT, RCS) |
| `pivot.external_resources.parking` | PIVOT | Domain for sale or parked, from {from} to {to} |
| `pivot.organizations` | PIVOT | {count} organisation(s) named by the site |
| `pivot.addresses` | PIVOT | {count} postal address(es) |
| `pivot.auth_providers` | PIVOT | {count} identity provider tenant(s) |
| `pivot.job_boards` | PIVOT | {count} job board account(s) |
| `pivot.bug_bounty_programs` | PIVOT | {count} bug bounty or disclosure program(s) |
| `pivot.captcha_providers.sitekeys` | PIVOT | {count} captcha site key(s) |
| `pivot.social_profiles` | PIVOT | {count} social profile(s) |
| `leak.html_comments.credentials` | LEAK | {count} HTML comment(s) holding a credential |
| `pivot.html_comments.notes` | PIVOT | {count} developer comment(s) (TODO, debug, paths, queries) |
| `leak.linked_documents.sensitive` | LEAK | {count} sensitive document(s) linked |
| `pivot.linked_documents.telling_names` | PIVOT | {count} document(s) whose name suggests a sensitive file |
| `context.emails.generic` | CONTEXT | {count} generic mailbox(es) @{domain} |
| `context.linked_documents` | CONTEXT | {count} document(s) linked |
| `context.status_pages` | CONTEXT | {count} status page(s) |
| `context.http_headers` | CONTEXT | {count} response header value(s) |
| `context.iframe_sources` | CONTEXT | {count} embedded frame(s) |
| `context.html_titles` | CONTEXT | {count} page title(s) |
| `context.internal_ips.loopback` | CONTEXT | {count} loopback address(es) in pages |
| `context.internal_ips.defaults` | CONTEXT | {count} default address(es) or address(es) given as an example |
| `context.connection_strings.examples` | CONTEXT | {count} connection string(s) of a documentation (example host or password) |
| `context.hosting` | CONTEXT | Hosting: {providers} |
| `context.cookie_consent` | CONTEXT | Cookie consent: {platforms} |
| `context.rss_feeds` | CONTEXT | {count} feed(s) |
| `context.sitemaps_and_robots` | CONTEXT | {count} sitemap/robots/humans file(s) ({kinds}) |
| `leak.source_code_leaks` | LEAK | {count} block(s) of server code served unprocessed |
| `pivot.source_code_leaks.includes` | PIVOT | {count} server-side include(s) left unprocessed |
| `leak.url_credentials` | LEAK | {count} password(s) or token(s) written in URLs |
| `leak.assigned_secrets` | LEAK | {count} password(s) or secret(s) readable in the pages |
| `leak.error_messages` | LEAK | {count} error message(s) shown by the site's own pages |
| `context.error_messages.quoted` | CONTEXT | {count} error message(s) quoted in a page |
| `leak.server_paths.accounts` | LEAK | {count} server path(s) naming an account |
| `pivot.server_paths` | PIVOT | {count} server path(s) |
| `leak.sensitive_paths` | LEAK | {count} link(s) to a secret or backup file (repository, .env, dump, key) |
| `pivot.sensitive_paths` | PIVOT | {count} link(s) to a log, leftover or admin page |
| `context.sensitive_paths` | CONTEXT | {count} link(s) to a manifest or version file |
| `leak.internal_hosts` | LEAK | {count} internal host name(s) |
| `pivot.cms_components` | PIVOT | {count} CMS component version(s) |
| `context.cms_components` | CONTEXT | {count} CMS component(s) without a version |
| `context.js_libraries` | CONTEXT | {count} JavaScript library version(s) |
| `pivot.external_resources.scripts` | PIVOT | {count} third-party host(s) serving scripts |
| `context.external_resources` | CONTEXT | {count} third-party host(s) serving styles, images or media |
| `pivot.csp_sources` | PIVOT | {count} host(s) or report endpoint(s) allowed by the security policy |
| `context.csp_sources` | CONTEXT | {count} keyword(s) and scheme(s) of the security policy |
| `pivot.related_domains` | PIVOT | {count} other domain(s) the site declares as its own |
| `context.related_domains.redirects` | CONTEXT | {count} domain(s) a script redirected to |
| `context.related_domains.cited` | CONTEXT | {count} domain(s) cited or allowed by the site |
| `pivot.microsoft365_tenants` | PIVOT | {count} tenant identifier(s) of Microsoft 365 |
| `pivot.baas_configs` | PIVOT | {count} backend-as-a-service project identifier(s) |
| `leak.cloud_resource_ids` | LEAK | {count} AWS account number(s) or developer tunnel(s) |
| `pivot.cloud_resource_ids` | PIVOT | {count} cloud resource identifier(s) |
| `pivot.affiliate_ids` | PIVOT | {count} affiliate id(s) |
| `pivot.gravatar_hashes.matched` | PIVOT | {count} avatar(s) of an address found by the scan |
| `context.gravatar_hashes` | CONTEXT | {count} avatar hash(es) |
| `pivot.usernames` | PIVOT | {count} account name(s) of the site |
| `pivot.bank_details` | PIVOT | {count} bank account number(s) (IBAN, BIC) |
| `pivot.company_registrations` | PIVOT | {count} company number(s) in a European register |
| `pivot.invite_links` | PIVOT | {count} invitation link(s) to a workspace, a group or a meeting |
| `pivot.messaging_handles` | PIVOT | {count} messaging account(s) |
| `pivot.shared_documents` | PIVOT | {count} document(s) or workspace(s) shared by link |
| `pivot.paste_and_file_hosting` | PIVOT | {count} paste(s) or file drop(s) linked |
| `pivot.darknet_addresses.declared` | PIVOT | {count} onion service(s) the site declares as its own |
| `pivot.darknet_addresses` | PIVOT | {count} darknet address(es) or content id(s) linked |
<!-- END GENERATED: highlight keys -->

### Categories

<!-- BEGIN GENERATED: categories (python -m services.extractor --write, from backend/) -->
The 73 categories, in the order of `ALL_CATEGORIES`. "Value" is the field the
canonical value is read from (`services/extractor/item_values.py`), which is
the `value` of the CSV and of a JSON Lines line. "Always present" are the
fields every finding of the category has, besides the common ones. "Other
fields" are those some extractors add; they may change. "Level" is the
highest level a finding of the category can be given (BACKGROUND: never
highlighted), as `python -m waytrace categories` lists them.

| Category | Value | Always present | Other fields | Level |
|---|---|---|---|---|
| `emails` | `value` | `value` | `named` (the names on the links that give the address), `cited` (only a file another host serves to every site gives it) | PIVOT |
| `subdomains` | `value` | `value` | `source` (`html`, `cdx-url`...), `index_only` (seen in the capture index only: no page read names it) | PIVOT |
| `api_keys` | `value` | `type`, `value` | `tier` (`secret`, `public`, `test`), `kind` (of a private key: `rsa`, `ec`, `dsa`, `openssh`, `pkcs8`, `pkcs8_encrypted`, `putty`), `fingerprint` (of a private key: the first 16 hex digits of the SHA-256 of its body), `encrypted` (a private key under a passphrase), `service_account` (the Google service account named next to the key) | LEAK |
| `cloud_buckets` | `value` | `value` | `bucket` | LEAK |
| `analytics_trackers` | `id` | `type`, `id` | `pivot_url`, `platform` | PIVOT |
| `endpoints` | `path` | `path` | `host` (of a route on a subdomain other than www.) | LEAK |
| `assets` | `path` | `path`, `type` | `host` (of a file on a subdomain other than www.) | LEAK |
| `social_profiles` | `url`, else `handle` | `platform`, `handle`, `url` | | PIVOT |
| `technologies` | `technology`, then its `version` when there is one | `technology`, `version` | `source` (the header a version was read in: `header:server`, `header:x-powered-by`...) | PIVOT |
| `persons` | `name` | `name`, `context` | `declared` (what the JSON-LD of the person gives: `email`, `phone`, `url`, `job`, `org`) | PIVOT |
| `phones` | `normalized` | `raw`, `normalized` | `value` (display form, `+33...`) | PIVOT |
| `organizations` | `name` | `name`, `type`, `url` | `logo` | PIVOT |
| `addresses` | `value` | `value`, `street`, `city`, `postal_code`, `country` | | PIVOT |
| `linked_documents` | `url`, or `address` when it is there | `url`, `extension` | `address` (the resolved URL, when `url` alone does not tell which file it is) | LEAK |
| `html_comments` | `comment`, first 200 characters | `comment` | `has_credentials`, `secret_sha8`, `full_length`, `variants_left_out` (the same comment under other dates) | LEAK |
| `meta_info` | `content`, first 200 characters | `property`, `content` | `cdn_host`, `hreflang`, `full_length` | BACKGROUND |
| `html_titles` | `content`, first 200 characters | `property`, `content` | `full_length` | CONTEXT |
| `jwt_tokens` | `token` (its first 50 characters, then its fingerprint) | `token`, `claims`, `sensitive_claims`, `source` | `alg`, `secret_sha8` | LEAK |
| `directory_listings` | `path` | `path`, `server_type`, `url` | `entries` (the names listed, 500 at most), `sensitive_entries`, `variants_left_out` | LEAK |
| `hidden_fields` | `name:value`, the value cut at 40 characters | `name`, `value`, `form_action` | `form_actions` (every form it was in, when several), `secret_sha8` (a password: the value is masked), `full_length`, `variants_left_out` | PIVOT |
| `internal_ips` | `ip` | `ip`, `context` | `contexts` (every context it was read in, when several, 10 at most), `variants_left_out`, `example` (the page only explains with it) | LEAK |
| `adsense_ids` | `id` | `type`, `id` | `relationship` (`DIRECT` or `RESELLER`, as the ads.txt of the site writes it) | PIVOT |
| `verification_tags` | `verification_id` | `service`, `verification_id` | | PIVOT |
| `iframe_sources` | `url` | `url`, `service`, `domain` | | CONTEXT |
| `js_urls` | `url` | `url`, `context` | | PIVOT |
| `connection_strings` | `value` | `type`, `value`, `has_credentials` | `sample` (`example`, `local`) | LEAK |
| `crypto_addresses` | `address` | `type`, `address`, `validated`, `validation_method` | | PIVOT |
| `favicons` | `url` | `url`, `type`, `sizes` | `md5`, `sha256`, `shodan` (the 16 newest) | PIVOT |
| `outgoing_links` | `url` | `url`, `domain`, `category`, `service` | | BACKGROUND |
| `hosting` | `provider` | `provider`, `signal` | | CONTEXT |
| `http_headers` | `type: value` | `type`, `header`, `value` | | CONTEXT |
| `french_business_ids` | `value` | `type`, `value`, `raw`, `validated` | `siren`, `city`, `pivot_url` (the public record of an RNCP number) | PIVOT |
| `analytics_ids` | `platform:id_value` | `platform`, `id_value`, `pivot_url` | | BACKGROUND |
| `cookie_consent` | `platform:account_id`, else `platform` | `platform`, `account_id`, `pivot_url` | | CONTEXT |
| `rss_feeds` | `url` | `url`, `feed_type`, `title` | | CONTEXT |
| `github_repos` | `pivot_url`, else `owner/repo` | `owner`, `repo`, `raw_url`, `pivot_url` | | PIVOT |
| `sitemaps_and_robots` | `url` | `url`, `kind` | `expires` (the last day a security.txt read said it held to), `sellers` (the records of an ads.txt read, in its longest version) | PIVOT |
| `pgp_keys` | `identifier`, else `pivot_url` | `kind`, `identifier`, `pivot_url` | `armor`, `key_id`, `cited` (only a file another host serves to every site gives it) | LEAK |
| `bug_bounty_programs` | `pivot_url`, else `platform/handle` | `platform`, `handle`, `pivot_url` | `cited` (the pages only link to it or name it in their text) | PIVOT |
| `captcha_providers` | `provider:sitekey`, else `provider` | `provider`, `sitekey`, `pivot_url` | `cited` (the pages only link to it or name it in their text) | PIVOT |
| `status_pages` | `pivot_url`, else `slug` | `provider`, `slug`, `pivot_url` | `cited` (the pages only link to it or name it in their text) | CONTEXT |
| `job_boards` | `pivot_url`, else `platform/slug` | `platform`, `slug`, `pivot_url` | `cited` (the pages only link to it or name it in their text) | PIVOT |
| `auth_providers` | `pivot_url`, else `platform/tenant` | `platform`, `tenant`, `pivot_url` | `host` (of the tenant, when the page writes it: acme.eu.auth0.com) | PIVOT |
| `support_chat` | `vendor:tenant_id`, else `vendor` | `vendor`, `tenant_id`, `pivot_url` | `label`, `cited` (the pages only link to it or name it in their text) | PIVOT |
| `email_marketing` | `platform:account_id`, else `platform` | `platform`, `account_id`, `pivot_url` | `label`, `cited` (the pages only link to it or name it in their text) | PIVOT |
| `payment_processors` | `processor:merchant_id`, else `processor` | `processor`, `merchant_id`, `pivot_url` | `label`, `cited` (the pages only link to it or name it in their text) | PIVOT |
| `mobile_apps` | `pivot_url`, else `store:app_id` | `store`, `app_id`, `pivot_url` | `kind` (`developer` when the identifier is that of a publisher, not of an app) | PIVOT |
| `cdn_accounts` | `vendor:account_id`, else `vendor` | `vendor`, `account_id`, `pivot_url` | `label` | PIVOT |
| `source_code_leaks` | `value` | `value`, `language`, `snippet`, `has_credentials` | `included_files`, `datasource`, `ssi_directive`, `ssi_target` | LEAK |
| `url_credentials` | `value` | `value`, `kind`, `scheme`, `user`, `host`, `param`, `secret_sha8` | | LEAK |
| `assigned_secrets` | `value` | `value`, `kind`, `name`, `user`, `secret_sha8` | | LEAK |
| `error_messages` | `value` | `value`, `kind`, `message`, `rendering`, `leak` | `file`, `line`, `db_user`, `db_host`, `product_version` | LEAK |
| `server_paths` | `value` | `value`, `os`, `panel` | `os_user` | LEAK |
| `sensitive_paths` | `value` | `value`, `kind`, `tier`, `source`, `host` | `index_answer` (`copy` or `never_ok`), `copy_at`, `copy_url`, `copy_kind`, `index_codes` ([what the index answers](#what-the-index-answers)) | LEAK |
| `internal_hosts` | `value` | `value`, `kind` | | LEAK |
| `cms_components` | `value` | `value`, `cms`, `kind`, `slug`, `version` | | PIVOT |
| `js_libraries` | `value` | `value`, `library`, `version`, `source`, `host` | | CONTEXT |
| `external_resources` | `value` | `value`, `kind`, `host`, `sample_url` | `sri`, `insecure`, `known_cdn` | PIVOT |
| `csp_sources` | `value` | `value`, `directive`, `source`, `kind`, `mode`, `origin` | `report_vendor`, `report_account` | PIVOT |
| `related_domains` | `value` | `value`, `relation`, `domain`, `strength` | `evidence_url` | PIVOT |
| `microsoft365_tenants` | `value` | `value`, `kind` | `tenant_name`, `tenant_id` | PIVOT |
| `baas_configs` | `value` | `value`, `service`, `resource_id` | `region`, `cited` (the pages only link to it or name it in their text) | PIVOT |
| `cloud_resource_ids` | `value` | `value`, `provider`, `service`, `resource_id` | `region` | LEAK |
| `affiliate_ids` | `value` | `value`, `network`, `affiliate_id` | `sample_url` | PIVOT |
| `gravatar_hashes` | `value` | `value`, `algo`, `matched_email` | | PIVOT |
| `usernames` | `value` | `value`, `source` | `file`, `revision`, `date` | PIVOT |
| `bank_details` | `value` | `value`, `kind`, `country` | `bank_code` | PIVOT |
| `company_registrations` | `value` | `value`, `country`, `kind`, `validated` | | PIVOT |
| `invite_links` | `value` | `value`, `platform`, `code` | `workspace`, `tenant_id`, `has_password` | PIVOT |
| `messaging_handles` | `value` | `value`, `platform`, `handle`, `kind` | | PIVOT |
| `shared_documents` | `value` | `value`, `service`, `doc_id` | `doc_type`, `workspace_domain`, `tenant` | PIVOT |
| `paste_and_file_hosting` | `value` | `value`, `service`, `id` | `has_key` | PIVOT |
| `darknet_addresses` | `value` | `value`, `network`, `relation` | `validated` | PIVOT |

Off unless the instance sets `PERSONAL_DATA_CATEGORIES=1`, because they
collect personal data: `usernames`, `bank_details`, `messaging_handles`. A scan run
without the setting lists them with no finding.
<!-- END GENERATED: categories -->

A favicon whose icon the scan kept also carries `image`, an integer: the
number this instance serves the icon under, `GET /api/s/{url_id}/favicons/{n}`
(see [API.md](API.md)), so a report shows it without the reader's browser
asking web.archive.org for anything. The scan keeps the icons it downloads to
hash them, without a request more: PNG, GIF, JPEG, WebP and ICO, told by
their first bytes, 128 KB each at most, 16 icons and 512 KB a scan. An SVG
icon is hashed and never kept. A favicon without `image` has no copy; the
number means something only to the instance that ran the scan.

### Values compared between scans

At the end of a scan, an index keeps the values that name somebody or something,
which tells which of them the scans of other domains have
([API.md](API.md#across-scans)). A category is in it when the same value on two
unrelated sites means the same person, company, account or machine
(`services/value_keys.py`). Two sites that have it may also cite the same source
or use the same agency: the pages say which.

| Kind | Categories | Two values are the same when |
|---|---|---|
| `email` | `emails`, `messaging_handles` (XMPP, MSN, SIP), `gravatar_hashes` (the address behind the hash, when it was found) | the address is, whatever its case. |
| `phone` | `phones`, `messaging_handles` (WhatsApp, Viber) | the number is, however it is written: with its country code when the page gives it, as dialled in its country when it does not. |
| `person` | `persons` | the words of the name are, in any order, without their accents. One word alone is not kept. |
| `organization` | `organizations` | the name is, without its legal form (SA, Ltd...). |
| `address` | `addresses` | the street with its number, and the postcode, are. |
| `company` | `french_business_ids` | the SIREN is, taken out of a SIRET, a VAT number or an RCS entry. RNCP and Qualiopi numbers name a certification and are not kept. |
| `company` | `company_registrations` | the country and the number are, with the court of a German register. |
| `host` | `internal_hosts` (a full name under an internal domain) | the name is. |
| `account` | `social_profiles`, `github_repos` (the owner), `messaging_handles`, `analytics_trackers` (a `UA-` account without the number of its property), `adsense_ids` (the publisher), `affiliate_ids`, `verification_tags`, `captcha_providers` (the site key), `cookie_consent`, `support_chat`, `email_marketing`, `payment_processors`, `cdn_accounts`, `auth_providers`, `microsoft365_tenants`, `status_pages`, `job_boards`, `bug_bounty_programs`, `invite_links` (the workspace) | the service and the identifier are. |
| `app` | `mobile_apps` | the store and the identifier are. |
| `counter` | `analytics_trackers` (the number Xiti or StatCounter gives a site) | the service and the number are. A lead: a template carries the counter of the site it was copied from. |
| `login` | `usernames`, `server_paths` (the account of the path) | the login is; five characters at least. |
| `bucket`, `cloud`, `database` | `cloud_buckets`; `cloud_resource_ids`, `baas_configs`; `connection_strings` | the bucket, the resource, or the login, the server and the base are. |
| `document` | `shared_documents`, `paste_and_file_hosting`, `invite_links` | the service and the code of the link are. |
| `secret` | `api_keys`, `assigned_secrets`, `url_credentials`, `jwt_tokens`, `html_comments` and `hidden_fields` (one that holds a password) | the fingerprint is: the first 8 hex digits of its SHA-256 (`secret_sha8`). Nothing else of the secret is written. |
| `cloud`, `account` | `api_keys`, `baas_configs`: what an identifier says of its owner, worked out from its text alone | the Google project is (`gcp_project:` and its number, before the dash of an OAuth client id, in a Firebase app id, as a Firebase sender id), or the Sentry organisation of a DSN (`sentry:o…`), the Slack workspace of a webhook (`slack:t…`), the bot of a Telegram token (`telegram_bot:` and its number). The secret of a token or of a webhook is not written. |
| `pgp` | `pgp_keys` | the last 16 digits of the fingerprint are. |
| `icon`, `avatar` | `favicons`, `gravatar_hashes` | the SHA-256 of the icon, or the hash of the avatar, is. |
| `wallet`, `bank` | `crypto_addresses`, `bank_details` (IBAN; a BIC names a bank) | the address or the account number is. |
| `darknet`, `domain` | `darknet_addresses`, `related_domains` (what the site states is its own; on a host of personal pages or a social network, the account its address names) | the address is, without `www.`. |

Left out inside those categories: what belongs to a provider rather than to the
site (the addresses, the accounts, the phone numbers and the company numbers of hosts, site
builders, of the authorities a legal notice names, theme and library authors, their default icons, the applications of the
social networks, the sender id Firebase and OneSignal give every site for their
push), the values of documentations and tests, passwords everybody
uses, identifiers that are a common word, what a page only cites, and what only
the page of a parking service shows. The account an AWS key id may
hold is not worked out.

Categories left out:

- on every other site too: `technologies`, `js_libraries`, `cms_components`,
  `hosting`, `http_headers`, `external_resources`, `csp_sources`,
  `iframe_sources`, `js_urls`, `outgoing_links`, `internal_ips`;
- of one site only: `endpoints`, `assets`, `sensitive_paths`,
  `directory_listings`, `sitemaps_and_robots`, `rss_feeds`, `linked_documents`,
  `subdomains`;
- wording, which templates and translations repeat: `html_titles`, `meta_info`,
  `source_code_leaks`, `error_messages`;
- `analytics_ids`, which `analytics_trackers` holds.

## JSON Lines

One JSON object per line, UTF-8, each line ending with `\n`; a line break
inside a value is written `\n`, so a record is never split across lines. The
first line describes the scan (`"record": "scan"`), every other line is one
finding (`"record": "finding"`), in the order of the JSON report: categories
as stored, findings by occurrences. A finding without a value is left out, as
in the CSV. Months are `YYYY-MM`, instants `YYYY-MM-DDTHH:MM:SSZ` in UTC: both
ISO 8601.

```json
{"record":"scan","schema_version":1,"tool":"WayTrace","tool_version":"3.4.0","exported_at":"2026-12-20T05:18:01Z","domain":"acme-industries.example","url_id":"sTXhNdQ-fVq4xyuzDA31UEdD","status":"completed","error":null,"completed_at":"2026-12-20T05:18:01Z","period_first":"2004-03","period_last":"2025-06","last_read":"2025-06-27","snapshots_found":2710,"snapshots_selected":80,"pages_attempted":80,"pages_scraped":75,"pages_failed":5,"coverage":1.0,"truncated":false,"truncation_reason":null,"limits":[],"duration_seconds":0.9,"findings":548,"demo":null,"pages":[["20040307041509","http://www.acme-industries.example/",null],["20040312184402","http://www.acme-industries.example/contact.html",null]]}
{"record":"finding","domain":"acme-industries.example","category":"api_keys","level":"LEAK","value":"SG.FAKEfake0000FAKEfake00.FAKEfake0000","first_seen":"2018-02","last_seen":"2018-02","occurrences":1,"presence":"removed","presence_at":"2018-08-14","proof_url":"https://web.archive.org/web/20180814093120/https://www.acme-industries.example/careers","unread":null,"quiet_pages":null,"appeared":"proved","source_url":"https://web.archive.org/web/20180201041705/https://www.acme-industries.example/careers","source_captured_at":"2018-02-01T04:17:05Z","source_page_id":47,"pages":"47","last_source_url":"https://web.archive.org/web/20180201041705/https://www.acme-industries.example/careers","sources":null,"attrs":{"type":"SendGrid","tier":"secret"},"absent_before_at":"2016-07-04T09:56:20Z","absent_before_url":"https://web.archive.org/web/20160704095620/http://www.acme-industries.example/careers"}
```

### The scan line

| Field | Type | Meaning |
|---|---|---|
| `record` | string | `"scan"`. |
| `schema_version` | integer | `1`. See [Versioning](#versioning). |
| `tool` | string | `"WayTrace"`. |
| `tool_version` | string | The version of WayTrace that wrote this file. |
| `exported_at` | string | When this file was written. |
| `domain` | string | The domain scanned. |
| `url_id` | string or null | The scan's id, `null` for a scan that was not saved. |
| `status` | string | `completed` or `failed`. |
| `error` | string or null | The failure code of a failed scan. |
| `completed_at` | string or null | When the scan ended. |
| `period_first` | string or null | Month of the earliest usable capture in the period asked for, read or not (`meta.date_first_seen`). |
| `period_last` | string or null | Month of the latest usable capture in the period asked for, read or not (`meta.date_last_seen`). |
| `last_read` | string or null | Day of the last capture read (`meta.last_read`). |
| `snapshots_found` | integer or null | `meta.total_snapshots_found`. |
| `snapshots_selected` | integer or null | `meta.snapshots_analyzed`, under the name it should have. |
| `pages_attempted` | integer or null | `meta.pages_attempted`. |
| `pages_scraped` | integer or null | `meta.pages_scraped`. |
| `pages_failed` | integer or null | `meta.pages_failed`. |
| `coverage` | number or null | `pages_attempted / snapshots_selected`, from 0 to 1, three decimals; `null` when nothing was selected. Like `pages_attempted`, it counts the pages refused or abandoned: it is below 1 only when the time ran out. |
| `truncated` | boolean | `meta.truncated`. |
| `truncation_reason` | string or null | `meta.truncation_reason`. |
| `limits` | list of strings | Every limit the scan ran into ([enumerations](#enumerations)); empty for a scan that read its whole selection and all of every page. |
| `duration_seconds` | number or null | `meta.scan_duration_seconds`. |
| `findings` | integer | The number of finding lines that follow. |
| `demo` | boolean or null | `true` when the report is the sample one, whose data is invented ([API.md](API.md#the-sample-report)). |
| `pages` | list or null | The captures the scan read, as in the JSON report ([the captures read](#the-captures-read)). On this line and not on lines of their own, so that every other line stays a finding. `null` when the report has none. |

### A finding line

| Field | Type | Meaning |
|---|---|---|
| `record` | string | `"finding"`. |
| `domain` | string | The domain scanned, on every line so a line stands alone. |
| `category` | string | One of the [categories](#categories). |
| `level` | string | `LEAK`, `PIVOT`, `CONTEXT` or `BACKGROUND`: the level the report page gives this finding (below). |
| `value` | string | The canonical value, read from the field the [category table](#categories) names. |
| `first_seen` | string or null | `YYYY-MM`. |
| `last_seen` | string or null | `YYYY-MM`. |
| `occurrences` | integer | Captures carrying the value. |
| `presence` | string | `present`, `quiet`, `removed`, `page_gone`, `unread`, `in_last_capture`, `not_seen_again` or `unknown` (below). |
| `presence_at` | string or null | The day of the capture that settles it, as in the JSON report. `null` when the scan makes no claim. |
| `proof_url` | string or null | The address of that capture. |
| `unread` | integer or null | More recent captures nobody read, when there are any. |
| `quiet_pages` | integer or null | Pages that still showed the value when they were last captured, long ago, beside those that lost it. |
| `appeared` | string or null | `proved` when the page had been read before without the value. |
| `source_url` | string or null | The archived capture the value was first read on. |
| `source_captured_at` | string or null | The instant of that capture, from its address (the timestamp of a Wayback address, the `from=` of a Common Crawl index lookup): the date to the second, where `first_seen` gives the month. |
| `source_page_id` | integer or null | Number of that capture, in the `pages` of the scan line. |
| `pages` | string or null | Every capture that shows the value, by number: `"1-4,9"`. |
| `last_source_url` | string or null | The last of those captures, as an address. |
| `sources` | object or null | On a scan that read Common Crawl too, what each archive saw of the value: `{"wayback": {"first_seen", "last_seen", "occurrences"}, "commoncrawl": {...}}`, as in the JSON report. Null on a scan of the Wayback Machine only. |
| `attrs` | object | Every other field of the finding as stored, except a field whose content is exactly `value`. Its keys are those of the category table: `{"source": "html"}` for a subdomain, `{"type": "SendGrid", "tier": "secret"}` for a key. |
| `absent_before_at` | string or null | The instant of the capture `appeared_after` names: the last time its page was read without the value. `null` when `appeared` is not proved. |
| `absent_before_url` | string or null | The address of that capture. |

`level` follows the rule of the report page: a highlight that lists values
gives its `severity` to those values; one that lists none gives it to its
whole category, unless two such highlights disagree about the category; a
finding that no highlight covers is `BACKGROUND`. A finding's level can
therefore be lower than its category's (a generic `contact@` address is
`CONTEXT`, a named mailbox `PIVOT`).

`presence` is what the scan says ([Presence](#presence)) when it says
something. Otherwise it is read off the last date: `in_last_capture` when
`last_seen` is the month of the last capture read (`last_read`; in a report
from before it was kept, the latest month any finding was seen in),
`not_seen_again` when it is earlier, which says nothing about why, `unknown`
when the finding has no date.

### Enumerations

**Levels** (`level`, `highlights[].severity`): `LEAK` (exposure the owner did
not mean to publish), `PIVOT` (a lead worth following), `CONTEXT` (background
on the target), `BACKGROUND` (listed, never highlighted).

**Presence** (`presence`): `present`, `quiet`, `unread`, `page_gone`, `removed`. A JSON
Lines line, where the field is always there, can also say `in_last_capture`,
`not_seen_again` or `unknown`.

**Status** (`status`): `completed`, `failed`. In the database a scan can also
be `queued` or `running`; nothing is exported before it ends, and a cancelled
scan is deleted.

**Truncation reasons** (`truncation_reason`):

| Value | Meaning |
|---|---|
| `scrape_budget` | The download reached its time budget (`SCRAPE_BUDGET_SECONDS`, or the scan timeout less a reserve) before the end of the selection. |
| `incomplete` | The download ended before the end of the selection for another reason, a command line download stopped by Ctrl-C included. |
| `extract_budget` | Every page was downloaded and some were not read for lack of time (`pages_unextracted`). |

**Limits** (`limits` of the scan line):

| Value | Meaning |
|---|---|
| `scrape_budget`, `incomplete`, `extract_budget` | The truncation reason, when there is one. |
| `pages_blocked` | archive.org refused this machine's requests or connections for some pages. |
| `pages_abandoned` | archive.org cut the connection on nearly every request; the scan stopped asking. |
| `pages_truncated` | Some pages were downloaded without their end. |
| `extraction_truncated` | Some pages were read up to the size limit only. |
| `extraction_partial` | Some categories were skipped on some pages for lack of time. |
| `values_capped` | Some pages held more new values than one page may add to a category. |
| `search_partial` | The full-text search covers part of the pages read. |
| `narrow_sample` | The report is a narrow sample of a much larger index. |
| `index_stale` | The pages were chosen from an earlier index because archive.org did not answer. |

**Failure codes** (`meta.error`, `error`):

| Value | Meaning |
|---|---|
| `archive_paused` | Requests to archive.org were paused (circuit breaker, or archive.org rate-limiting this machine). |
| `cdx_refused` | archive.org refuses the capture index of this domain. Asking again gives the same answer. |
| `cdx_timeout` | The capture index did not answer within the time WayTrace allows. |
| `cdx_error` | archive.org answered the index request with an error. |
| `cdx_malformed` | The index answer could not be read. |
| `tls_untrusted` | This machine does not trust the certificate received for archive.org: root certificates missing, or a connection intercepted. |
| `network_unreachable` | archive.org could not be reached from this machine: its name was not resolved, or the network was unreachable. No request reached archive.org. |
| `scan_timeout` | The scan passed `SCAN_TIMEOUT_SECONDS`. |
| `restart_loop` | The scan was started several times without ever finishing, and given up. |
| `commoncrawl_paused` | A scan of Common Crawl alone: Common Crawl asked this machine to slow down and its requests were paused. |
| `commoncrawl_blocked` | A scan of Common Crawl alone: Common Crawl refused this machine's connections. |
| `commoncrawl_unreachable` | A scan of Common Crawl alone: its index answered with an error, or not in time. |
| `commoncrawl_disabled` | A scan that asked for Common Crawl on an instance where it was switched off before the scan ran. |
| `unexpected` | Anything else. |

## What the browser exports

The report page makes three more files, from the findings the reader chooses
(those kept in the review, those ticked, those the report lists, or all): a
report in Markdown, a STIX 2.1 bundle and a MISP event. They are built in the
browser (`frontend/caseexport.js`) because they carry the reader's notes, which
never go to the server; the page saved as one HTML file makes them too. The API
and the command line do not: a value nobody looked at has no place on a sharing
platform, and JSON Lines is the format for a pipeline. Their language is that of
the page.

What they share: the dates are those of the first and of the last capture that
show the value, to the second. When a report only knows the month (a scan from
before captures were listed, a value known from the index), they say the month
and claim no date. Where the scan proves when a value appeared (`appeared_after`),
the report in Markdown and the sheet also say between which two days: the last
capture of its page without it and the first with it, both linked. A password
the scan masked stays masked, and is never written as an address. Where a value
is one of these things, it is written as such:

| What it is | Categories | STIX 2.1 | MISP |
|---|---|---|---|
| An email address | `emails` | `email-addr` | `email` |
| A host | `subdomains`, `external_resources`, `csp_sources`, `cloud_buckets` (when the bucket is in the host), `darknet_addresses` (onion, I2P), `internal_hosts` (a full name under an internal domain) | `domain-name` | `hostname` |
| Another domain of the site | `related_domains` | `domain-name` | `domain` |
| An address | `outgoing_links`, `linked_documents`, `iframe_sources`, `js_urls`, `rss_feeds`, `sitemaps_and_robots`, `github_repos`, `social_profiles`, `favicons`, `csp_sources` (report endpoint), `sensitive_paths` (when the index gives its address) | `url` | `url` |
| An IP address | `internal_ips` | `ipv4-addr`, `ipv6-addr` | `ip-dst` |
| A piece of software | `technologies`, `js_libraries`, `cms_components` | `software` | `text` |
| An account | `social_profiles`, `messaging_handles` | `user-account` | `twitter-id`, `jabber-id`, else `text` |
| The icon itself | `favicons` (when its hashes are known) | `file` | `sha256` |
| What only MISP has a type for | `phones`, `persons`, `crypto_addresses`, `bank_details` | none | `phone-number`, `full-name`, `btc`, `xmr`, `dash`, `iban`, `bic` |

Every other value, and one that is not in the shape its kind demands, is text: a
STIX `note` on the scanned domain, a MISP `text` attribute. A path without its
host is not an address, the login of an account of the site is not one that can
be matched elsewhere, and an address WayTrace builds to look a value up was not
read on the page.

**STIX 2.1.** Each value is an observable inside an `observed-data` whose
`first_observed`, `last_observed` and `number_observed` are the first capture,
the last and their number; `external_references` holds the captures to open, and
`labels` the category and the state (`waytrace:emails`, `waytrace:removed`). A
`note` carries what the reader wrote, a `grouping` what the scan read and did
not, an `identity` the organisation given, if any. There is one `relationship`,
`related-to`, for the domains the pages state are the site's own. There is no
`indicator`: that a value was on an archived page is no sign of compromise.
Observables have the UUIDv5 the standard computes from their value; every other
object has a UUIDv5 of its whole content in a namespace of WayTrace, so the same
choice exported twice gives the same objects, and a changed note is another
note, not a new version of the first. A state given without a note stays in the
page. The TLP markings are the four of the standard, where `CLEAR` is
still called `WHITE`; `AMBER+STRICT` is the object of the TLP 2.0 extension
published by OASIS.

**MISP.** One event in the core format, not published, limited to the
organisation that imports it (`distribution` 0), with an undefined threat level.
One attribute per value, `to_ids` false on all of them, `first_seen` and
`last_seen` when they are known, the state, the captures and the note in the
comment, the TLP as a tag. A value given by two findings is one attribute, for
MISP takes it once. MISP has no type for an IP address without a direction, nor
a category for a bank account that is not `Financial fraud`: read `ip-dst` and
that category as the names of the format, not as a judgement. The addresses of
private networks have `disable_correlation`, or they would link every event.

Both files are checked against the rules of the two standards as
`backend/tests/exchange_formats.py` writes them down. For 3.1.0 the examples were
also read by `stix2`, its validator and PyMISP, which accept them and make the
same identifiers. Not by a platform: what OpenCTI or an instance of MISP adds to
the standard is not known from here.

## Exit status of the command line

| Status | Meaning |
|---|---|
| `0` | The report is complete. |
| `1` | The scan failed: `scan_timeout`, `unexpected`, or it could not be saved. |
| `2` | Invalid input: domain, date, category, option, file, or an output path that cannot be written (checked before the scan starts). |
| `3` | The report was written and covers part of the selection (`truncated`, or pages blocked or abandoned). |
| `4` | archive.org does not serve this domain (`cdx_refused`). |
| `5` | archive.org is unavailable (`archive_paused`, `cdx_timeout`, `cdx_error`, `cdx_malformed`), cannot be reached from this machine (`network_unreachable`) or its certificate is not trusted (`tls_untrusted`), refused this machine recently, or refused every page of the scan. |
| `130` | Interrupted by Ctrl-C (`143` for SIGTERM). With `--keep-partial`, the report of what was read is written first. |

## Inconsistencies in schema 1

The JSON report keeps these as they are, because saved reports and the
programs that read them rely on them. The JSON Lines format is where they are
smoothed over for new readers; the next section proposes how to fix them in
the report itself.

1. **The value of a finding is under a different key in each category**
   (`value`, `path`, `url`, `id`, `name`, `token`, `ip`, `address`,
   `provider`, `identifier`...), and for some it is built from two fields
   (`platform:account_id`). A reader has to know the table above. This
   caused a bug in ten categories once (changelog, 2.1.0).
2. **`value` means different things.** It is the canonical value in
   `emails`, the hidden field's own value in `hidden_fields`, the header's
   value in `http_headers`, and in `phones` the display form (`+33...`)
   while the canonical value is `normalized` (the digits as written).
3. **`type` means different things**: the key family in `api_keys`, the
   file kind in `assets`, the schema.org type in `organizations`, the
   relation in `favicons`, the header name in `http_headers`.
4. **`source` means different things**: where a subdomain was seen
   (`html`, `cdx-url`) and where a token was found (`jwt_tokens`).
5. **`meta.snapshots_analyzed` is the number of pages selected**, not
   analysed (that is `pages_scraped`). JSON Lines calls it
   `snapshots_selected`.
6. **Two fields are called `pages_truncated`**: `meta.pages_truncated` (the
   download was cut) and `meta.extraction.pages_truncated` (the reading was
   cut).
7. **`pages_failed` overlaps `pages_blocked` and `pages_abandoned`**: it
   counts them too.
8. **`requests_sent` and `meta.archive.requests.replay`** count the same
   requests.
9. **`presence` is absent when nothing can be said**, so "no claim" and "a
   report from before it was judged" look the same on a finding;
   `meta.last_read` tells the two reports apart. In the older ones `removed`
   did not look at the captures left unread.
10. **Levels are not stored on the findings.** They are derived from
    `highlights`, whose key is `severity`, and old scans use another
    vocabulary (`CRITICAL`, `HIGH`, `MEDIUM`, `LOW`).
11. **`analytics_ids` is always empty** in a saved report: its findings are
    merged into `analytics_trackers` (`merge_analytics_ids`), which then
    carries both `type` and `platform`.
12. **Four values are shortened** (`html_comments`, `meta_info`,
    `html_titles` at 200 characters, the value of `hidden_fields` at 40), so
    two findings can share a `value` in the CSV and in JSON Lines, which end
    such a value with `…`. The finding holds more of it (`comment`, `content`,
    `value`), and so does `attrs`: up to 5,000 characters of a comment, 500 of
    a hidden value, 300 of a title, 80 to 500 of a meta tag. A text longer than
    that ends with `…` there too, and the finding has its `full_length`.
13. **A category that was not searched and one that found nothing are both
    `[]`**: `meta.categories_searched` tells them apart, except in a scan
    saved before it was recorded.
14. **Dates come in four shapes**: months (`2004-03`), `completed_at` and
    `failed_at` (`2026-12-20T05:18:01Z`), `exported_at` (`...29.823841+00:00`),
    and the 14 digits of a Wayback address.
15. **The JSON report carries no `schema_version`, no `tool_version` and no
    `status`**; a failed scan is recognised by `meta.error`. Its `results` are
    `null` from the command line and `{}` from the API.
16. **`meta` has three shapes** (a scan that read pages, one that found
    none, a failed one), and `index_age_seconds: null` means "just read",
    not "unknown".

## Proposal for schema 2

Not implemented. What a version 2 of the JSON report could be, for when the
interface and the API move to it.

- **One envelope per finding**, the JSON Lines one: `category`, `value`
  (canonical, never shortened), `level`, `first_seen`, `last_seen`,
  `occurrences`, `presence` (always present, with `unknown` when nothing can
  be said), `source_url`,
  `source_captured_at`, `source_page_id`, and the category's own fields
  under `attrs`. The reader no longer needs the category table to find a
  value.
- **A stable `id` per finding**: the first 16 hex digits of
  `sha256(domain, category, full value)`, the same from one scan of a domain
  to the next, which a comparison of two scans or a note on a finding needs.
  It requires the full value (point 12 above), or two shortened values would
  share an id.
- **Levels stored with the finding**, under the name `level`, with
  `highlights[].severity` renamed `level` too; the old names translated once,
  on reading.
- **The report carries `schema_version`, `tool_version`, `status` and
  `categories_scanned`.**
- **`meta` renamed where it misleads**: `snapshots_selected`,
  `download.pages_truncated` and `extraction.pages_truncated` side by side,
  `pages_failed` without the blocked and abandoned pages, `requests_sent`
  dropped for `archive.requests`.
- **`analytics_ids` removed from `results`** (or no longer merged).
- **One date shape**: `YYYY-MM` for months, `YYYY-MM-DDTHH:MM:SSZ` for
  instants.
- **Transition**: the API serves schema 1 by default and schema 2 with
  `?schema=2` for one release, then the other way round for one more; the
  command line gains `--schema`. A JSON Schema file published beside this
  document lets other tools validate a report.
