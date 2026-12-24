# WayTrace

**English** · [Français](README.fr.md)

WayTrace reads the pages the Wayback Machine kept of a domain and lists what
they exposed: emails, accounts, subdomains, keys, internal addresses, files,
73 categories in all. Each value comes with the first and the last time it was
seen, the captures that show it, and what became of it.

It needs no API key, and it sends nothing to the domain you look at. The pages
come from archive.org, and from Common Crawl if you turn it on.

[![Live at waytrace.org](https://img.shields.io/badge/live-waytrace.org-E87A48)](https://waytrace.org)
[![tests](https://github.com/thomashousset/WayTrace/actions/workflows/ci.yml/badge.svg)](https://github.com/thomashousset/WayTrace/actions/workflows/ci.yml)
![MIT License](https://img.shields.io/badge/license-MIT-blue)
![Python 3.12+](https://img.shields.io/badge/python-3.12+-blue)

![A report](docs/screenshots/report.png)

<sub>A report on a site that does not exist, `acme-industries.example`, read
from a simulated archive: every value in it is made up. The pictures of this
page are taken offline by [`tools/capture`](tools/capture).</sub>

To see a report before scanning anything, open the sample one from the home
page: a fictitious site, invented data, every view and every export. The guide
(`/#/guide`) follows an investigation in it.

## What a finding looks like

One line of the JSON Lines export of that report, spread out and shortened:

```json
{
  "category": "emails",
  "level": "PIVOT",
  "value": "camille.rousseau@acme-industries.example",
  "first_seen": "2009-03",
  "last_seen": "2022-05",
  "occurrences": 40,
  "presence": "removed",
  "presence_at": "2023-06-16",
  "proof_url": "https://web.archive.org/web/20230616213235/https://www.acme-industries.example/team",
  "source_url": "https://web.archive.org/web/20090323141016/http://intranet.acme-industries.example/"
}
```

Forty of the captures read show the address, from March 2009 to May 2022. On
16 June 2023 its page was read again without it. `source_url` opens the first
capture that shows the value, `proof_url` the one that settles what became of
it.

Only a subdomain known from the address of a capture, with no page read, has no
such link. What a value is, on the other hand (a person, a host, a technology),
is recognised by rules, and rules make mistakes: open the page before relying
on it.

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
anything. The self-hosted build has no accounts, a ceiling of pages per scan
that is yours to set or remove, and a Settings page for the scan and
archive.org options.

It has no password either. Started as shown above, it is reachable on
`127.0.0.1` only, and it answers to `localhost` and IP addresses only.
Reaching it by a name, through a reverse proxy or from another origin takes
one line of `.env` each, see [Upgrading](#upgrading) and
[SECURITY.md](SECURITY.md#running-your-own-instance).

## Usage

Open `http://localhost:8000`, type a domain, press Scan. The next page shows
what the archive holds, year by year, and lets you choose the depth, the
period, the subdomains, the pages to leave out and the categories. No page is
downloaded before you launch the scan.

A scan reads HTML pages. On that page, "Files of the site" (off by default)
also has it read the scripts, `robots.txt` and sitemaps the archive kept, where
API routes and internal hosts are often written. They take the place of pages,
one in five at most, so archive.org gets no more requests; known libraries and
third-party packages are left out. In the report, `read_in:script` lists the
values a script gave. On the command line: `--site-files`.

| Depth | Captures read |
|---|---|
| Quick | 12 a year at most, evenly spread |
| Standard, the default | 50 a year at most, evenly spread |
| Full | every one the index lists: one per page and per month |

A depth that asks for more than the ceiling of the instance cannot be picked.
Two captures that are the same bytes at the same address are downloaded once:
the other counts as read, at its date. The page says how many pages will be
asked for, and about how long it takes.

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

Reports export as JSON, JSON Lines, CSV, or a single HTML file that opens
offline with no server under it; the addresses of the site export as CSV or
text. The whole scan can be saved in one `.waytrace` file, to keep it after it
expires or to open it in another WayTrace with every view and without a request
to archive.org ("My scans", "Open a file"): the file is not encrypted, and
nothing proves what a file you are given says
([docs/ARCHIVE_FORMAT.md](docs/ARCHIVE_FORMAT.md)). The page also makes a report of the findings you kept, with their dates,
their captures and your notes (Markdown, or on paper), and the same as a STIX
2.1 bundle or a MISP event; these are built in your browser. Full endpoint
reference: [docs/API.md](docs/API.md).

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

# What changed on its pages from one capture to the next
python -m waytrace changes <url_id>
python -m waytrace changes <url_id> --page example.com/team

# Which of the scans have this address, account, phone or company number
python -m waytrace search jane.doe@example.com

# A saved scan in one file, then opened somewhere else
python -m waytrace export <url_id> -o example.waytrace
python -m waytrace import example.waytrace
```

With Docker: `docker compose run --rm -T waytrace python -m waytrace scan
example.com > example.jsonl` (`-T` keeps the progress out of the redirected
output; inside the container only `/data` is writable). When the server runs
in Docker, run the command this way, not from the sources on the host: a
container and a process on the host share no lock, so they would not take
turns with archive.org and their requests would add up. The command warns when
a WayTrace server answering on `127.0.0.1:8000` works in another database
than its own (`WAYTRACE_SERVER_URL`, in the environment and not in `.env`,
names another address, or `off` to skip the check); it never stops because of
it.

A scan of the same domain saved within `SCAN_RETENTION_DAYS` is returned
instead of scanning again, whatever its options, with a warning when they
differ; `--force` scans again, and so does a scan limited to some subdomains
or run with `--no-save`. `--no-save` saves no scan to the database
(archive.org's refusals and requests to slow down are still recorded there,
without the domain). Ctrl-C cancels; with `--keep-partial` it stops the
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

73 categories. Everything carries `first_seen`, `last_seen` and `occurrences`,
the number of captures that show it.

| | |
|---|---|
| **Identity** (11) | `emails` `persons` `phones` `addresses` `organizations` `social_profiles` `github_repos` `usernames` `bank_details` `messaging_handles` `gravatar_hashes` |
| **Infrastructure** (12) | `subdomains` `endpoints` `internal_ips` `hosting` `http_headers` `connection_strings` `directory_listings` `cdn_accounts` `cloud_resource_ids` `external_resources` `csp_sources` `related_domains` |
| **Leaks** (7) | `source_code_leaks` `url_credentials` `assigned_secrets` `error_messages` `server_paths` `sensitive_paths` `internal_hosts` |
| **Secrets** (7) | `api_keys` `jwt_tokens` `cloud_buckets` `crypto_addresses` `pgp_keys` `verification_tags` `adsense_ids` |
| **Stack and SaaS** (12) | `technologies` `js_urls` `payment_processors` `support_chat` `email_marketing` `mobile_apps` `captcha_providers` `auth_providers` `cms_components` `js_libraries` `baas_configs` `microsoft365_tenants` |
| **Tracking** (5) | `analytics_trackers` `analytics_ids` `cookie_consent` `rss_feeds` `affiliate_ids` |
| **Org signals** (5) | `bug_bounty_programs` `job_boards` `status_pages` `french_business_ids` `company_registrations` |
| **Channels and shares** (4) | `invite_links` `shared_documents` `paste_and_file_hosting` `darknet_addresses` |
| **Content** (10) | `html_titles` `html_comments` `meta_info` `hidden_fields` `assets` `linked_documents` `outgoing_links` `iframe_sources` `favicons` `sitemaps_and_robots` |

The exact list is `ALL_CATEGORIES` in
[`backend/services/extractor/finalize.py`](backend/services/extractor/finalize.py),
declared in the category registry
([`backend/services/extractor/registry.py`](backend/services/extractor/registry.py)).
`usernames`, `messaging_handles` and `bank_details` collect personal data:
they stay empty unless the instance sets `PERSONAL_DATA_CATEGORIES=1`.
`analytics_ids` is empty in a finished report: its findings are merged into
`analytics_trackers`. The passwords found are masked. API keys are not: they
are shown as the page had them.

Findings have one of four levels, named here as in the interface, then as in
the exports: **Leaks** (`LEAK`), what the owner did not mean to publish;
**Leads** (`PIVOT`), worth following; **Context** (`CONTEXT`); **Background**
(`BACKGROUND`), listed and never highlighted.

## Reading a report

The drawing at the top has one layer per year: what the site published that
year, and how much of it was left afterwards. Click a year, or drag over
several, to filter everything under it. The search field takes words, fields
and expressions (`cat:email`, `host:staging`, `before:2012`, `-excluded`), and
the Syntax button lists them.

Each value has a state and, when the archive settles it, the day and the capture
that show it:

| State | What it means |
|---|---|
| Still there | The last known capture of its page shows it, less than a year before the last capture of the domain |
| Not captured since | The same, but nobody has captured that page for longer: the value was there that day |
| Removed | Its page was read again later without it, and nothing more recent was left unread |
| Page gone | Its page has answered 404 or 410 since, or redirects elsewhere |
| Not read again | More recent captures of its page exist, and this scan did not read them |
| No proof | Nothing in the archive settles it |

None of them says what is online today: the archive only knows the day of its
last capture.

![The timeline](docs/screenshots/activity.png)

The timeline sets the categories side by side, year by year, and logs each
appearance and each removal with its capture. The case file keeps what you
decided of each finding (to check, kept, set aside, a note) in your browser.

A value that another of your scans has too, under another domain, says so: an
address, an account, a company number, the fingerprint of a password. Its detail
gives the domain, the period and the state there, and opens that report on it;
`scan:*` in the search field lists them all. The page My scans looks a value up
in every scan. What is compared, and what is not, is in
[docs/SCHEMA.md](docs/SCHEMA.md#values-compared-between-scans).

The page Watched terms, reached from My scans, holds the names, e-mails, phone
numbers, domains and identifiers you follow, by case. Each report marks the
findings that hold one and says which; `term:*` lists them, and a button of the
view Page text looks for all of them in the text of the archived pages. The list
stays in your browser, which does the comparing: no term is sent to the server.
Searches can be kept there under a name too, and run again on any report.

The view Page changes compares the captures of each page that were read, from
one to the next: the lines removed and added, between which dates, and the
findings that went with them. A date, a counter or a line that only moved is
shown and not counted.

The view Cards gathers what designates the same person or account, the same
organisation or the same piece of infrastructure (an advertising account, a
bucket, a host), with its dates, its pages and its captures. Each finding on a
card says why it is there: the same identifier, or the word of a page (the
structured data of a person, the text of a mail link). Two names that look
alike are only shown side by side: you put them together or not, and that stays
in your case file.

## How it works

```
1. cdx.py         ask archive.org's CDX index which captures of the domain exist
2. selection      the scope page spreads its pick over the years; filters.py
                  does it for the API and the command line, by score of the
                  path. One capture of each content is kept (same_content.py)
3. scraper.py     fetch the chosen pages whole, on reused connections,
                  concurrency-capped, under an AIMD governor that slows down
                  and pauses every request when archive.org asks it to
4. extractor/     73 categories, regular expressions and selectolax DOM parsing
5. presence.py    what became of each value, from the pages read and the index
```

FastAPI, SQLite, aiohttp, selectolax. No JavaScript framework and no build
step: the frontend is `index.html`, `styles.css`, `app.js` and a few modules
beside it, served as they are. More detail in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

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

## What is sent, what is kept

- **To your instance**: the domain, as soon as you press Scan, before any scan
  is launched; then the choices of the scan.
- **To archive.org**: the domain, to list its captures, then the pages chosen
  (or scripts, robots.txt and sitemaps in the place of some, if you ask for
  it) and 16 icons at most. archive.org sees the address of the machine WayTrace
  runs on and a User-Agent: the version of WayTrace, `OPERATOR_CONTACT` or the
  address of this project, and an identifier of the instance that never
  changes. Common Crawl sees the same when a scan reads it.
- **Kept with a scan**: the domain, the date, the options, the IP address that
  asked for it, the findings, the addresses of the site, the text of 600 pages
  at most, the icons, and an index of the values that name somebody or something,
  which tells what your scans have in common (a secret is in it by its
  fingerprint only). Deleted after `SCAN_RETENTION_DAYS` (14), or at once
  when you delete the scan.
- **Kept besides**: the list of captures of each domain looked up, even without
  a scan, 14 days at most and deleted with the last scan of the domain; the
  log, `waytrace.log`, which names those domains, as long as the scans; and what
  archive.org refused, 90 days, without the domain once the scans of that time
  are gone.
- **Kept only if you turn it on** (`PAGE_CACHE_ENABLED`, off by default): the
  archived pages themselves, whole and unencrypted, with whatever secrets and
  personal data they hold, so that a new scan does not ask archive.org for them
  again. They go with the last scan that read them.
- **Imported from a file**: what the file holds is kept like a scan made here,
  and goes the same way. A file you save is yours to delete.
- **In the browser**: the theme, the language, how you like a report laid out,
  your case file, your watched terms and your saved searches. None of it is sent;
  the page can add the case file to a `.waytrace` file it saves, in your browser,
  if you tick the box.

Unless you move it, all of it is in the folder of the database (`/data` in
Docker). A link followed from a report is a visit of yours: to web.archive.org,
whose replay decides what it loads, or to a service listed under "Look
elsewhere", beside what it learns.

## Configuration

The settings are in `.env`. The ones worth knowing:

| Variable | In `.env.example` | What it does |
|---|---|---|
| `OPERATOR_CONTACT` | empty | An email or a URL where archive.org can reach you. It goes in the User-Agent, and the instance publishes it in `/.well-known/security.txt` |
| `MAX_CONCURRENT_SCRAPES` | `4` | Per-scan request cap against archive.org |
| `ARCHIVE_GLOBAL_CONCURRENCY` | `3` | Process-wide ceiling shared by every running scan |
| `ARCHIVE_RATE_MIN` | `20` | Floor of the adaptive request rate, in requests per minute |
| `ARCHIVE_RATE_MAX` | `80` | Ceiling of that rate. A WayTrace process never sends archive.org more than 120 requests in any minute, whatever is set here or on the Settings page |
| `HOSTED_SNAPSHOT_CEILING` | `3000` | Per-scan snapshot ceiling. `0` disables it: a large domain is then read in full, for hours |
| `SCAN_TIMEOUT_SECONDS` | `3600` | Longest a scan may run |
| `SCAN_RETENTION_DAYS` | `14` | How long a finished scan is kept |
| `SCAN_IMPORT_ENABLED` | `1` | Open scans saved in a `.waytrace` file. Always off with `CONFIG_PANEL_ENABLED=0` |
| `ALLOWED_HOSTS` | empty | Host names the instance answers to, besides localhost and IP addresses. `*.example.org` covers subdomains, `*` switches the check off |
| `TRUST_PROXY_HEADERS` | `0` | `1` when a reverse proxy you control sets `X-Real-IP` or `X-Forwarded-For`. At `0` those headers are ignored |
| `CORS_ORIGINS` | empty | Other origins allowed to call the API from a browser |
| `COMMONCRAWL_ENABLED` | false | Offer Common Crawl as a second archive (see above). Its own settings start with `CC_` |
| `DATABASE_URL` | unset | SQLite path. Unset, it lands at `waytrace.db` in the repository root |
| `PERSONAL_DATA_CATEGORIES` | `0` | `1` runs the categories that collect personal data (`usernames`, `messaging_handles`, `bank_details`). Off, a scan leaves them empty |

Full list in [`.env.example`](.env.example), one line per setting.

The Settings page (`#/config`) changes most of them while the server runs and
keeps the change across restarts. The others are set in `.env` and need a
restart, among them `ALLOWED_HOSTS`, `TRUST_PROXY_HEADERS`, `TRUST_CLOUDFLARE`,
`CORS_ORIGINS`, `MAX_ACTIVE_PER_IP`, `URL_INVENTORY_MAX`, `CDX_CACHE_MAX_MB`,
`EXPOSE_API_DOCS`, `MAX_REQUEST_BODY_BYTES`, `LOG_DIR` and `DATABASE_URL`.

## Upgrading

### From 3.0

Nothing has to change in `.env`. Worth knowing:

- If you start uvicorn with a command of your own, add `--no-proxy-headers`:
  without it, uvicorn believes the `X-Forwarded-For` of a request that comes
  from the same machine, whatever `TRUST_PROXY_HEADERS` says.
- A rate above 120 requests a minute, in `.env` or saved on the Settings page,
  is brought back to 120 at start, with a line in the log.
  `SNAPSHOT_CAP_MULTIPLIER`, which changed nothing, is gone and ignored.
- Compared with a scan made by 3.0, some values look new without being so: the
  JWT tokens, written another way, and some links and documents, now known by
  the address they lead to. [CHANGELOG.md](CHANGELOG.md) has the details.

### From 2.4.1 or earlier

An instance opened at `http://localhost:8000`, or at an IP address, works as
before. Three other setups each need a line in `.env`, then a restart.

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

A listed origin can scan, read and delete. It cannot save a change of the
Settings page (`PUT`): open the instance at its own address for that.

`curl` and scripts are not affected: a request with neither an `Origin` nor a
`Sec-Fetch-Site` header does not come from a web page.

A `.env` copied from an older `.env.example` still carries
`ARCHIVE_RATE_MIN=60`. It keeps working, with a floor of 40 requests per
minute (half the ceiling) instead of 20: change the line to `20` to get the
new default.

## Tests

```bash
cd backend
pip install -r requirements-dev.txt
python -m pytest tests -q
```

The suite sends nothing over the network. [CONTRIBUTING.md](CONTRIBUTING.md) has
the rest.

## Legal

WayTrace reads public archives. It sends nothing to the domain you are
looking at, and it cannot see anything they have not already published.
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
