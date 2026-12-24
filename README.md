# WayTrace

**English** · [Français](README.fr.md)

Reconstruct what a domain published, and then deleted, from the pages the
Wayback Machine kept. 71 categories of findings, each dated with the month it
first appeared and the month it was last seen.

**No API key. No traffic to the target.** Every byte comes from archive.org.

[![Live at waytrace.org](https://img.shields.io/badge/live-waytrace.org-E87A48)](https://waytrace.org)
[![tests](https://github.com/thomashousset/WayTrace/actions/workflows/ci.yml/badge.svg)](https://github.com/thomashousset/WayTrace/actions/workflows/ci.yml)
![MIT License](https://img.shields.io/badge/license-MIT-blue)
![Python 3.12+](https://img.shields.io/badge/python-3.12+-blue)

![The report](docs/screenshots/report.png)

<sub>Taken on waytrace.org. The two floating buttons bottom right are hosted-only
and are not in the self-hosted build.</sub>

## What a finding looks like

A real scan of `compaq.com`, a company absorbed into HP in 2002. 199 archived pages read,
1931 findings, 28 of them still present in the most recent snapshot.

```json
{
  "path": "/alphaserver/site_index.html",
  "first_seen": "2001-04",
  "last_seen": "2016-04",
  "occurrences": 97,
  "source_url": "https://web.archive.org/web/20010405141733/http://www.compaq.com:80/..."
}
```

```json
{
  "value": "openvms.compaq.com",
  "first_seen": "2000-06",
  "last_seen": "2009-10",
  "occurrences": 60,
  "source": "html",
  "source_url": "https://web.archive.org/web/20000620181347/http://www.compaq.com:80/..."
}
```

Every finding carries the archived page it came from, so any claim can be
opened and checked. Nothing is inferred.

## Quick start

```bash
git clone https://github.com/thomashousset/WayTrace && cd WayTrace
cp .env.example .env
docker compose up -d          # http://localhost:8000
```

Without Docker:

```bash
cd backend
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp ../.env.example ../.env
uvicorn main:app --no-proxy-headers     # http://localhost:8000
```

`--no-proxy-headers` leaves the client's address to WayTrace, which believes a
proxy only if you say there is one (`TRUST_PROXY_HEADERS`). To work on the code,
add `--reload`, or use `docker compose -f docker-compose.dev.yml up`; the
restart button of the Settings page does not work in that mode.

Hosted at [waytrace.org](https://waytrace.org) if you would rather not install
anything. The self-hosted build has no accounts, a per-scan snapshot ceiling
that is yours to set or remove, and a Settings page for the scan and
archive.org options.

It has no password either. Started as shown above, it is reachable on
`127.0.0.1` only, and it answers to `localhost` and IP addresses only.
Reaching it by a name, through a reverse proxy or from another origin takes
one line of `.env` each, see [Upgrading](#upgrading) and
[SECURITY.md](SECURITY.md#running-your-own-instance).

## Usage

Open `http://localhost:8000`, type a domain, press Scan. Press Enter instead
to pick subdomains, a date range and a snapshot density before launching.

Or drive it over HTTP:

```bash
# What is in the archive, without scraping anything
curl -X POST localhost:8000/api/scan/preflight \
     -H 'Content-Type: application/json' \
     -d '{"domain":"example.com"}'

# Run a scan
curl -X POST localhost:8000/api/scan \
     -H 'Content-Type: application/json' \
     -d '{"domain":"example.com","config":{"depth":"quick","cap":400}}'

# Poll it, then read the report
curl localhost:8000/api/s/<url_id>
```

Reports export as JSON, CSV, or a single self-contained HTML file that opens
offline with no server under it. Full endpoint reference: [docs/API.md](docs/API.md).

## Command line

The same scans, from a terminal and without the server: `python -m waytrace`,
run from `backend/` (or through Docker, see below). It runs the server's own
pipeline in the process, with the settings of your `.env` and of the Settings
page, and saves to the same database, so the interface lists what it scanned.
The report goes to stdout or to `-o` as JSON Lines (the default), JSON, CSV
or standalone HTML; progress goes to stderr.

```bash
cd backend

# What the archive holds, and how long a scan would take: reads the index only
python -m waytrace preflight example.com

# A quick scan, one JSON line per finding
python -m waytrace scan example.com --depth quick -o example.jsonl

# The leaks only, still there in the last capture of their page, straight into jq
python -m waytrace scan example.com --format jsonl \
  | jq -c 'select(.record == "finding" and .level == "LEAK" and .presence == "present")
           | {category, value, presence_at, proof_url}'

# One subdomain, a period, two categories, as CSV
python -m waytrace scan example.com --include-subdomain shop.example.com \
  --from 2015-01 --to 2020-12 --category emails --category api_keys -o shop.csv

# The scans already saved, then one of them as a standalone page
python -m waytrace list
python -m waytrace export <url_id> -o report.html
```

With Docker: `docker compose run --rm -T waytrace python -m waytrace scan
example.com > example.jsonl` (`-T` keeps the progress out of the redirected
output; inside the container only `/data` is writable). When the server runs
in Docker, run the command this way, not from the sources on the host: a
container and a process on the host share no lock, so they would not take
turns with archive.org and their requests would add up. The command warns when
a WayTrace server answering on `127.0.0.1:8000` works in another database
than its own (`WAYTRACE_SERVER_URL` names another address, `off` turns the
check off); it never stops because of it.

A scan of the same domain saved within `SCAN_RETENTION_DAYS` is returned
instead of scanning again, whatever its options, with a warning when they
differ (`--force` scans again), `--no-save` saves no scan to the
database (archive.org's refusals and requests to slow down are still recorded
there, without the domain), and Ctrl-C cancels; with `--keep-partial` it stops the
download and writes what was read. The command has no option for the request
rate or the concurrency: it runs under the same governor, pauses and circuit
breaker as the server, one scan at a time, and two commands on one machine
take turns. Whoever takes the turn first takes up the pause and the slower
rate that what archive.org answered the other one calls for (the incident log
of the database), and so does the server when it starts. Exit status: 0 complete, 1 failed, 2 invalid input, 3 partial,
4 domain refused by archive.org, 5 archive.org unavailable, 130 interrupted.
A file written with `-o` is readable by you only.

From Python, with `backend/` on the path:

```python
import waytrace
report = waytrace.scan_domain_sync("example.com", depth="quick")   # or: await waytrace.scan_domain(...)
for line in waytrace.jsonl_lines(report):
    ...
```

Every field of the JSON report and of the JSON Lines, and what is guaranteed
stable, is in [docs/SCHEMA.md](docs/SCHEMA.md). `python -m waytrace --help`
has the rest.

## What it extracts

71 categories. Everything carries `first_seen`, `last_seen` and `occurrences`.

| | |
|---|---|
| **Identity** (11) | `emails` `persons` `phones` `addresses` `organizations` `social_profiles` `github_repos` `usernames` `bank_details` `messaging_handles` `gravatar_hashes` |
| **Infrastructure** (12) | `subdomains` `endpoints` `internal_ips` `hosting` `http_headers` `connection_strings` `directory_listings` `cdn_accounts` `cloud_resource_ids` `external_resources` `csp_sources` `related_domains` |
| **Leaks** (6) | `source_code_leaks` `url_credentials` `assigned_secrets` `error_messages` `server_paths` `sensitive_paths` |
| **Secrets** (7) | `api_keys` `jwt_tokens` `cloud_buckets` `crypto_addresses` `pgp_keys` `verification_tags` `adsense_ids` |
| **Stack and SaaS** (12) | `technologies` `js_urls` `payment_processors` `support_chat` `email_marketing` `mobile_apps` `captcha_providers` `auth_providers` `cms_components` `js_libraries` `baas_configs` `microsoft365_tenants` |
| **Tracking** (5) | `analytics_trackers` `analytics_ids` `cookie_consent` `rss_feeds` `affiliate_ids` |
| **Org signals** (4) | `bug_bounty_programs` `job_boards` `status_pages` `french_business_ids` |
| **Channels and shares** (4) | `invite_links` `shared_documents` `paste_and_file_hosting` `darknet_addresses` |
| **Content** (10) | `html_titles` `html_comments` `meta_info` `hidden_fields` `assets` `linked_documents` `outgoing_links` `iframe_sources` `favicons` `sitemaps_and_robots` |

The exact list is `ALL_CATEGORIES` in
[`backend/services/extractor/finalize.py`](backend/services/extractor/finalize.py),
declared in the category registry
([`backend/services/extractor/registry.py`](backend/services/extractor/registry.py)).
`usernames`, `messaging_handles` and `bank_details` collect personal data:
they stay empty unless the instance sets `PERSONAL_DATA_CATEGORIES=1`. The
password of a login written in a URL is masked in every category.

Findings are ranked into four tiers: **LEAK** for exposure the owner did not
mean to publish, **PIVOT** for a lead worth chasing, **CONTEXT** for
background, **BACKGROUND** for everything listed but never highlighted.

## Reading a report

![Activity over time](docs/screenshots/activity.png)

The Activity view puts categories on a shared time axis and marks the month
each value appeared and the month it stopped. **Seen in** the scan's last
month means a value reached the most recent archived snapshot this scan
looked at, which is not the same as being live on the site today. **Removed**
is stronger: every page that carried the value was archived again later, and
read without it. A value that was simply not seen again carries no such claim.

## How it works

```
1. cdx.py         ask archive.org's CDX index which HTML captures exist
2. filters.py     score paths by OSINT value, spread the pick across years,
                  drop captures whose digest is identical to one already taken
3. scraper.py     fetch the chosen pages whole, on reused connections,
                  concurrency-capped, under an AIMD governor that slows down
                  and pauses every request when archive.org asks it to
4. extractor/     71 category modules, regex plus selectolax DOM parsing
```

FastAPI, SQLite, aiohttp, selectolax. No JavaScript framework and no build
step: the frontend is `index.html`, `app.js` and `styles.css`, served as they
are. More detail in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Common Crawl, a second archive (off by default)

Set `COMMONCRAWL_ENABLED=true` (or switch it on in the Settings page) and a
scan may read [Common Crawl](https://commoncrawl.org) instead of the Wayback
Machine, or both merged into one report (`"source"` in the scan request: see
[docs/API.md](docs/API.md)). Off, nothing is ever asked of Common Crawl.

What it adds: an archive independent of archive.org (its own servers, its own
limits), the full HTTP headers of each response, and pages the Wayback
Machine may not have. What it does not: it is a sample of the web, not an
archive of each site, so a domain usually has far fewer captures there; the
reader takes one crawl a year (the newest of each year), so two captures of a
page may be a year apart; coverage starts in 2013 (the older collections are
in a format not read here); there is no page replay to check a finding with,
only the index record. As general knowledge, not checked from here: Common
Crawl's crawler follows `robots.txt`, stores mostly HTML, and cuts payloads
past about a megabyte.

In a report of both archives a capture counts once (a Common Crawl capture of
a page and month the Wayback selection already has is not downloaded), the
dates span both, each finding says which archive saw it (`sources`), and
"Removed" still rests on Wayback captures alone. Common Crawl gets its own
slow governors and breakers: its index server takes one connection at a time
from an instance, and a slow-down it asks for never slows archive.org down,
nor the reverse. Turning it on tells Common Crawl the domains you look up,
with this instance's address and User-Agent.

## Configuration

Everything lives in `.env`. The ones worth knowing:

| Variable | In `.env.example` | What it does |
|---|---|---|
| `MAX_CONCURRENT_SCRAPES` | `4` | Per-scan request cap against archive.org |
| `ARCHIVE_GLOBAL_CONCURRENCY` | `3` | Process-wide ceiling shared by every running scan |
| `ARCHIVE_RATE_MIN` | `20` | Floor of the adaptive request rate, in requests per minute. It was `60`, which left a refusal almost nothing to cut |
| `ARCHIVE_RATE_MAX` | `80` | Ceiling of that rate. WayTrace never sends archive.org more than 120 requests in any minute, whatever is set here or on the Settings page |
| `HOSTED_SNAPSHOT_CEILING` | `3000` | Per-scan snapshot ceiling. `0` disables it: a large domain is then read in full, for hours |
| `SCAN_TIMEOUT_SECONDS` | `3600` | Longest a scan may run |
| `SCAN_RETENTION_DAYS` | `14` | How long a finished scan is kept |
| `ALLOWED_HOSTS` | empty | Host names the instance answers to, besides localhost and IP addresses. `*.example.org` covers subdomains, `*` switches the check off |
| `TRUST_PROXY_HEADERS` | `0` | `1` when a reverse proxy you control sets `X-Real-IP` or `X-Forwarded-For`. At `0` those headers are ignored |
| `CORS_ORIGINS` | empty | Other origins allowed to call the API from a browser. It used to default to `http://localhost:5173,http://localhost:3000` |
| `COMMONCRAWL_ENABLED` | false | Offer Common Crawl as a second archive (see above). Its own settings start with `CC_` |
| `DATABASE_URL` | unset | SQLite path. Unset, it lands at `waytrace.db` in the repository root |
| `PERSONAL_DATA_CATEGORIES` | `0` | `1` runs the categories that collect personal data (`usernames`, `messaging_handles`, `bank_details`). Off, a scan leaves them empty |

Full list in [`.env.example`](.env.example), one line per setting.

The Settings page (`#/config`) changes most of them while the server runs and
keeps the change across restarts. Three are read once, when the server starts,
and are set in `.env` only: `CORS_ORIGINS`, `EXPOSE_API_DOCS` and
`MAX_REQUEST_BODY_BYTES`. The Settings page used to list them, and a value
saved there was never applied.

## Upgrading

Coming from 2.4.1 or earlier: an instance opened at `http://localhost:8000`,
or at an IP address, works as before. Three other setups each need a line in
`.env`, then a restart.

**You reach the instance by a name** (`waytrace.lan`, a domain of yours). Set
`ALLOWED_HOSTS=waytrace.lan`. Until then every request to that name is
answered `400`, in plain text:

```
Invalid Host header: this WayTrace instance does not answer to "waytrace.lan". If that is the address you reach it at (reverse proxy, custom domain), set ALLOWED_HOSTS=waytrace.lan in .env and restart.
```

**A reverse proxy sits in front.** Set `TRUST_PROXY_HEADERS=1`, and
`ALLOWED_HOSTS` to the name you browse to. The client address is then read
from the last entry of `X-Forwarded-For`, which the proxy must append (nginx:
`proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;`), and from
`X-Real-IP` only when there is none. Without the first, nothing fails at
once: `X-Real-IP` and `X-Forwarded-For` are ignored, so every visitor counts
as the proxy's own address, and once `MAX_ACTIVE_PER_IP` scans (2) are in
flight the next one, whoever sends it, is answered `429`:

```json
{"detail": {"error": "per_ip_limit", "limit": 2, "message": "You already have the maximum number of scans in flight from this connection."}}
```

The log says why, once, at the first scan submitted through the proxy:

```
A request carries X-Real-IP / X-Forwarded-For but TRUST_PROXY_HEADERS is off, so the header is ignored. If a reverse proxy you control sets it, set TRUST_PROXY_HEADERS=1: until then every visitor shares the proxy's address and the per-IP scan cap with it.
```

**The interface is served from another origin than the API** (your own
frontend, a development server on another port). Set
`CORS_ORIGINS=http://localhost:5173`, with the origin of that page. Until then
the browser refuses to hand the API's answers to the page, and a request that
changes something (`POST`, `PUT`, `DELETE`) is answered `403`:

```json
{"detail": {"error": "cross_origin", "message": "Cross-origin request refused. If the page you are on is this instance's own address, add its host name to ALLOWED_HOSTS. For any other address that may call the API (another site, a non-standard port), add its origin to CORS_ORIGINS."}}
```

`curl` and scripts are not affected: a request with neither an `Origin` nor a
`Sec-Fetch-Site` header does not come from a web page.

A `.env` copied from an older `.env.example` still carries
`ARCHIVE_RATE_MIN=60`. It keeps working, with a floor of 40 requests per
minute (half the ceiling) instead of 20: change the line to `20` to get the
new default.

## Tests

```bash
cd backend && python -m pytest tests/ -q
```

## Legal

WayTrace reads a public archive. It sends nothing to the domain you are
looking at, and it cannot see anything archive.org has not already published.
That does not make everything it surfaces free to use: archived pages can hold
personal data, and what you may do with that is governed by the law where you
are, not by this tool.

Use it on domains you own, or within a mandate, or on subjects where the
public interest is real. Do not use it to profile private individuals.

## Author

Built and maintained by [Thomas Housset](https://thomashousset.com/).

Bugs and ideas are welcome as issues. For anything security related, read
[SECURITY.md](SECURITY.md) first: testing waytrace.org itself is worth a word
beforehand, and the reasons are in there.

## License

MIT. See [LICENSE](LICENSE).
