# WayTrace Frontend

The interface, served by the FastAPI backend at `/`. No framework, no build
step, no third-party host.

- `index.html`, `app.js` and `styles.css`: the application. English and
  French texts are in `app.js`, but for those of the guide.
- `strata.js`, the drawing of a site's history, one layer per year;
  `scenes.js`, where it appears outside a report (home, a scan under way, the
  list of scans); `years.js`, the bars per year and the choice of a period;
  `query.js`, the language of the search field; `pivots.js`, what links two
  findings and where to look one up; `casefile.js`, what the reader decided of
  each finding, kept in the browser; `caseexport.js`, the report, the STIX
  bundle and the MISP event made from it; `eras.js`, the periods of a site;
  `crossscan.js`, what the other scans have too and the search of a value in all
  of them; `pagehistory.js`, what changed on a page from one capture to the
  next; `display.js`, how a report is laid out; `demo.js`, what the sample
  report does differently; `hints.js`, what a report says of itself where
  somebody stops; `guide.js`, the page `#/guide`. Loaded before `app.js`.
- `fonts/`: Inter and Geist Mono, served by the instance from `/fonts/`.
- `icons/`, `manifest.webmanifest`, `robots.txt`.

What it does:

- Home, scope (years, depth, subdomains and pages left out before launching),
  scan history, the comparison of two scans, and a Settings page on a
  self-hosted instance. Views are hash routes (`#/scope`, `#/history`,
  `#/config`, `#/s/<url_id>`, `#/compare/<url_id>/<url_id>`).
- Follows a scan by polling `GET /api/s/{url_id}`: every second while it
  runs, every two seconds while it waits in the queue. The same address
  returns the report once the scan is finished.
- The report: the strata, the table of the findings with its search field, its
  filters and its groups, the detail of a finding, the timeline, the addresses
  of the site, the text of the archived pages, what changed on them from one
  capture to the next, the highlights.
- Exports: JSON, JSON Lines, CSV and a standalone HTML file from the server, and
  JSON, CSV, Markdown, an investigation report, STIX 2.1 or MISP built in the
  browser from the findings already in the page.

To work on it, run the backend (see the root [README](../README.md)) and open
<http://localhost:8000>. These files are read again when they change, so a
browser reload is enough. One exception: with an instance name or a default
theme set, `index.html` is read once, when the server starts.

The browser tests are in `backend/tests/e2e` and are skipped unless asked for,
see [CONTRIBUTING.md](../CONTRIBUTING.md). The other frontend tests in
`backend/tests` read these files as text.
