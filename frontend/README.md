# WayTrace Frontend

The interface, served by the FastAPI backend at `/`. No framework, no build
step, no third-party host.

- `index.html`, `app.js` and `styles.css`: the application. English and
  French texts are in `app.js`.
- `strata.js`, the drawing of a site's history, one layer per year;
  `scenes.js`, where it appears outside a report (home, a scan under way, the
  list of scans); `years.js`, the bars per year and the choice of a period;
  `query.js`, the language of the search field; `pivots.js`, what links two
  findings and where to look one up; `casefile.js`, what the reader decided of
  each finding, kept in the browser; `caseexport.js`, the report, the STIX
  bundle and the MISP event made from it; `eras.js`, the periods of a site;
  `crossscan.js`, what the other scans have too and the search of a value in all
  of them; `cards.js`, which findings designate the same person, organisation
  or host, and `cardview.js`, the view of them; `pagehistory.js`, what changed
  on a page from one capture to the next; `terms.js`, the list of watched terms
  and how they are compared, and `watch.js`, its page and where the terms are in
  a report; `sitefiles.js`, the scripts and other files of a site, asked for and
  found; `scanarchive.js`, a scan saved in one file and opened from one;
  `display.js`, how a report is laid out; `demo.js`, what the sample report does
  differently; `hints.js`, what a report says of itself where somebody stops.
  Loaded before `app.js`.
- `fonts/`: Inter and Geist Mono, served by the instance from `/fonts/`.
- `icons/`, `manifest.webmanifest`, `robots.txt`.

What it does:

- Home, scope (years, depth, subdomains and pages left out before launching),
  scan history, the watched terms, the comparison of two scans, and a Settings page on a
  self-hosted instance with its first-run setup, the themes, the notes of the
  versions and the legal page. Views are hash routes (`#/scope`, `#/history`,
  `#/config`, `#/setup`, `#/terms`, `#/themes`, `#/changelog`, `#/legal`,
  `#/s/<url_id>`, `#/compare/<url_id>/<url_id>`).
- Follows a scan by polling `GET /api/s/{url_id}`: every second while it
  runs, every two seconds while it waits in the queue. The same address
  returns the report once the scan is finished.
- The report: the strata, the table of the findings with its search field, its
  filters and its groups, the detail of a finding, the timeline, the addresses
  of the site, the text of the archived pages, what changed on them from one
  capture to the next, the highlights.
- Exports: JSON, JSON Lines, CSV, a standalone HTML file and the whole scan (a
  WayTrace archive, which the list of scans opens) from the server, and
  JSON, CSV, Markdown, an investigation report, STIX 2.1 or MISP built in the
  browser from the findings already in the page.

To work on it, run the backend (see the root [README](../README.md)) and open
<http://localhost:8000>. These files are read again when they change, so a
browser reload is enough. One exception: with an instance name or a default
theme set, `index.html` is read once, when the server starts.

The interface is walked in a real Firefox by `tools/e2e`, see its
[README](../tools/e2e/README.md). The frontend tests in `backend/tests` read
these files as text, or run them under Node on a fake page.
