# Offline screenshots of the interface

`capture.py` takes a picture of every screen of WayTrace, in both themes and
at four window sizes, without sending a single request anywhere. It exists so
that a change to the interface can be judged by looking at it: run it before,
run it after, compare.

```bash
# from the repository root, with the Python of the backend's virtualenv
backend/.venv/bin/python tools/capture/capture.py --out /tmp/shots
backend/.venv/bin/python tools/capture/capture.py --out /tmp/after --compare /tmp/shots
```

A full run is about 280 pictures and takes around three minutes. Open
`<out>/index.html` to review them; `captures.json` lists the same thing for a
program, with what went wrong for each picture that failed.

| Option | |
| --- | --- |
| `--out DIR` | where the pictures go (required) |
| `--only PATTERN` | a screen name, part of one, or a pattern (`3*`, `report`); several separated by commas |
| `--theme dark\|light\|both` | default `both` |
| `--viewport desktop\|wide\|tablet\|mobile\|all` | 1440x900, 1920x1080, 820x1180, 390x844; default `all` |
| `--lang en\|fr` | language of the interface, default `en` |
| `--compare DIR` | show each picture next to the one of the same name in an earlier run |
| `--jobs N`, `--timeout S` | browsers at once; seconds one browser may take before it is killed |
| `--list` | print the catalogue |
| `--serve` | start the seeded instance and keep it up, to browse it by hand |

Files are named `NN-name--theme--size.png`, with `-full` after the size for
the picture of the whole page. The exit code is 0 only if every picture was
taken as expected and nothing tried to reach the network.

## What is photographed

The **catalogue** is the `SCREENS` table at the top of `capture.py`: a stable
name, the address of the screen, the sizes it is taken at, and, where an
address is not enough, the few things a person would do to get there (type in
a field, press a button, scroll to a block). Adding a screen is adding a line.
Each entry can name an element that must be on screen; if it is not, or if a
loading placeholder is still showing, the picture is reported as failed
instead of being kept as if it were right.

The **data** is not hand-made JSON. `synthetic.py` is a small fake Wayback
Machine holding twenty years of a fictitious company site
(`acme-industries.example`, 2004 to 2025) and a few other `.example` domains.
`offline.py` starts the real application with only its three archive
functions replaced (index, page download, favicon download), then submits
scans through the API. What the pictures show went through the real queue,
extractors, highlights and database: a rich report (46 categories, about 1,700
findings, some still present, some removed, some undetermined), a sparse one,
an empty one, two failures, an expired scan, a scan about to read its first
page, a scan stopped at page 132 of 400, and two waiting behind it. Every secret in it spells FAKE.

## Why Firefox, and how a page is made ready

A headless Firefox started with `--screenshot` needs no driver, no extension
and no download, and it starts inside a sandbox where Chromium does not. The
price is that it runs no script of ours and takes the picture as soon as the
page fires `load`. So the preparation happens in the page: when an address
carries a `capture-` parameter, the capture server (and only it) adds one
script tag to the page it serves, `driver.js`. That script stores the theme
and language before the application reads them, performs the steps of the
catalogue entry, and holds `load` back, through an image the server does not
answer, until no request is in flight and the page has stopped changing.
Nothing under `frontend/` or `backend/` is modified or aware of it.

Known limits of that browser mode:

- Pictures are at density 1. Firefox ignores `layout.css.devPixelRatio` when
  taking a screenshot from the command line.
- A picture always starts at the top of the document. A scrolled screen is
  taken through a frame the size of the window, inside which the scroll is a
  real one (sticky and fixed elements behave).
- The picture of a whole page is laid out in a window 768 px high.
- `:hover`, native tooltips, and what a `confirm()` dialog would show cannot
  be reached. Tablet and mobile sizes are rendered as touch devices (no
  hover, coarse pointer), but with a desktop user agent.
- Animations are cut short so that a picture is the settled state, and the
  window's scrollbar is hidden: both would differ from one run to the next.

## The offline guarantee

Three independent things, none of which relies on the machine being offline:

1. **The archive is a double.** The functions that talk to archive.org are
   replaced before the server starts; the scope step and the scans read
   `synthetic.py`.
2. **The server cannot leave.** A guard in Python's socket module (the same
   design as the one of the test suite) raises on any attempt to resolve or
   connect to anything but loopback, and the run then exits with an error.
3. **The browser cannot leave.** Each Firefox gets a throw-away profile whose
   only route out is a proxy on loopback that refuses everything and records
   what was asked for. A page that asks for an outside address fails the run
   by name; what Firefox asks for on its own account (add-on and update
   checks) is refused the same way and listed in the summary. The report
   loads no image from another host: its favicons are the copies the scan
   kept, served by the instance. The synthetic archive answers the icon of
   the WordPress years as an SVG document, which a scan never keeps, so the
   pictures also show the placeholder of an icon without a copy.

Firefox keeps its own process sandbox. `--no-browser-sandbox` switches it off
for a container in which it cannot start; the pages it loads all come from
this machine.

`backend/tests/test_capture_tool.py` checks all of this without a browser.
