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

**Errors:** `503` with `error: "archive_paused"` while requests to archive.org
are paused, `502` when the index could not be read, with `detail.error` one of
`archive_paused`, `cdx_refused` (archive.org does not serve this domain),
`cdx_malformed`, `cdx_timeout`, `cdx_error`, `unexpected`, and a sentence in
`detail.message`.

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
    "categories": ["emails", "subdomains"]
  }
}
```
Everything except `domain` is optional. `depth` is one of `quick`,
`standard`, `full`, `max`. Dates are `YYYY-MM`. Two more fields sit beside
`config`:

- `force` (boolean): scan again even though a recent scan of the domain
  exists.
- `selected_snapshots`: the exact captures to scan, as a list of
  `{ "timestamp": "20200101120000", "url": "http://example.com/page" }`, at
  most 5000. With it the index is not queried. Each URL must be a plain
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
  "retention_days": null
}
```

`reused: true` means a recent scan of the same domain already existed and was
returned instead of re-scanning (send `"force": true` to bypass). If the
domain is already being scanned right now, you are attached to that live scan
(`reused` + `live` both true). In both cases `job_id` is empty, `url_id` is
the one to follow, and `retention_days` says how long scans are kept.

**Errors:** `422` (invalid domain, date, category, snapshot or unknown
field), `429` with `error: "per_ip_limit"` (too many scans in flight from one
address, `MAX_ACTIVE_PER_IP`), `503` with `error: "archive_paused"` (requests
to archive.org are paused, `retry_after` in seconds) or
`error: "service_full"` (the queue is full, with a `Retry-After` header).

### Following a scan

`GET /api/s/{url_id}` is the one to poll: it answers while the scan is queued
or running (`status`, `progress` 0-100, `step`, `position`, `eta_seconds`,
`total_in_queue`, and `live_counts`, the findings counted so far per
category), and it is the report once the scan is finished. This is what the
interface does.

`status` is `queued`, `running`, `completed` or `failed`. A failed scan
carries `meta.error`, a code such as `cdx_timeout` or `scan_timeout`; the
exception behind it stays in the server's database and log.

### GET /api/jobs/{job_id}

The same progress, addressed by `job_id`: `status`, `progress`, `step`,
`meta`, `results`, `url_id`, `total_in_queue`, and `position` /
`eta_seconds` while queued. It only knows scans that are queued or running:
once a scan has ended and been saved it answers `404`, and the report is read
from `/api/s/{url_id}`.

### GET /api/jobs/{job_id}/stream

The same progress as Server-Sent Events. Events are `progress` (`status`,
`progress`, `step`), `complete` (the same plus `meta` and `results`), `error`
(the scan failed) and `expired` (the scan is no longer in memory: it ended, or
was deleted). A stream opened on a running scan may end on `expired` rather
than `complete`; either way the report is at `/api/s/{url_id}`. A comment line
is sent every 15 seconds without news. A numeric `Last-Event-ID` header
continues the event numbering; anything else is ignored.

### Stopping a scan

`DELETE /api/s/{url_id}` on a scan that is queued or running stops it: the
download is cancelled, its slot in the queue is freed and nothing is kept. The
answer is `{ "url_id": "...", "deleted": true }`, or `404` for an unknown id.
There is no way to pause a scan or to keep what it had found so far.

## Reports (by url_id)

A scan is addressed by its 24-char `url_id`; knowing it is the only
capability needed. Answers under `/api/s/` are sent with
`Cache-Control: no-store`.

| Method and path | Description |
|---|---|
| `GET /api/s/{url_id}` | The scan: progress while it runs (see above), then `status`, `meta` (counts, coverage, dates) and `results` (one list per category, plus `highlights`). |
| `GET /api/s/{url_id}/search?q=...&limit=50` | Full-text search inside the scan's archived pages. Returns `results`, `count`, and `pages_indexed`, `pages_scraped` and `partial`, which say how much of the scan the search covers. |
| `GET /api/s/{url_id}/export.html` | Standalone HTML report (offline viewing). |
| `GET /api/s/{url_id}/export.json` | `tool`, `domain`, `url_id`, `exported_at`, `completed_at`, `meta` and `results` as JSON. |
| `GET /api/s/{url_id}/export.csv` | Findings as CSV: `category`, `value`, `first_seen`, `last_seen`, `occurrences`, `source`. A value starting with `=`, `+`, `-`, `@`, their full-width forms, a tab or a carriage return is prefixed with an apostrophe so a spreadsheet reads it as text rather than as a formula. That includes international phone numbers and `@handles`. Strip one leading character to get the archived value back, or use `export.json`, which is untouched. |
| `DELETE /api/s/{url_id}` | Stop the scan if it is queued or running, and permanently delete it. |
| `GET /api/local-scans?limit=50` | The scans this instance has run and still keeps, newest first (at most 100). |
| `GET /api/example-scan` | `url_id` and `domain` of the demo scan named by `EXAMPLE_SCAN_DOMAIN`; `404` when none is configured or it has not been run. |

The three exports and the search answer `404` for an unknown scan and `410`
for an expired one. They read the saved scan: one that is still queued or
running has no findings saved yet, and comes out empty.

## Status

| Method and path | Description |
|---|---|
| `GET /api/health` | `{ status, active_jobs, uptime_seconds, version, commit, built_at }`. The last two are empty outside a Docker build. |
| `GET /api/stats` | `{ total_scans_run, active_jobs }`. |
| `GET /api/service-status` | One call for the interface: `archive` (archive.org health and the current request rate) and `service`, described below. |
| `GET /api/archive-status` | archive.org health alone: `state` (`ok`, `slow` or `paused`), `message`, `cooldown_remaining`, `last_latency`, `rate_per_minute`. |

`service` in `/api/service-status`:

| Field | Meaning |
|---|---|
| `state` | `ok`, `busy` (three scans or more waiting) or `maintenance`. |
| `active`, `waiting` | Scans running and scans waiting. |
| `max_active`, `max_queue` | `MAX_ACTIVE_TOTAL` and `MAX_QUEUE_TOTAL`. |
| `maintenance`, `maintenance_message`, `notice` | Operator messages, when set. |
| `last_scan_at` | When the last scan was submitted. |
| `retention_days` | `SCAN_RETENTION_DAYS`. |
| `config_panel`, `setup_completed` | Whether `/api/config` is enabled, and whether the first-run wizard is done. |
| `snapshot_ceiling` | The ceiling a scan is trimmed to (`HOSTED_SNAPSHOT_CEILING`); `0` means none. |
| `max_selected_snapshots` | The longest `selected_snapshots` list a scan request may carry (5000). |

## Self-host configuration

The Settings page in the UI is backed by these. All of them answer `404` when
`CONFIG_PANEL_ENABLED=0`.

| Method and path | Description |
|---|---|
| `GET /api/config` | Current value, value at startup, recommended value, bounds and risk zones of every editable setting, grouped. |
| `PUT /api/config` | `{ "key": value, ... }`: validates, applies while the server runs and stores the values so they survive a restart. Answers `{ "applied": [...], "restart_required": [...] }`, or `400` for an unknown setting, a value out of bounds or a body that is not JSON. |
| `POST /api/config/reset` | `{ "keys": ["..."] }` drops those stored values, `{}` drops all of them: the settings go back to what the server started with (`.env`). |
| `POST /api/config/restart` | Restart the server process. |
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
  An origin listed in `CORS_ORIGINS` is let in.
- **`413`, `Request body too large.`**: the body is longer than
  `MAX_REQUEST_BODY_BYTES` (2 MB by default).

## Errors

Errors follow FastAPI conventions: `{ "detail": ... }`, where `detail` is a
sentence or an object with an `error` code and a `message`. `400` (host not
allowed, or a refused setting), `403` (`cross_origin`), `404` (unknown job or
scan), `410` (scan expired), `413` (body too large), `422` (validation),
`429` (per-address limit), `502` (the archive.org index could not be read) and
`503` (requests to archive.org paused, or queue full).
