# Contributing to WayTrace

Thanks for your interest in WayTrace.

## Where to start

Three kinds of change come up most. A value read wrong, or one a capture shows
and the report does not, starts as an issue with the address of the capture
(the "A value read wrong" form asks for what is needed). The fix is a rule and
a test page made from it, with its values invented: see the extraction bench
below. A category WayTrace does not have yet is described the same way, or
written: [Adding a new extractor](#adding-a-new-extractor) goes through it, and
the smallest existing modules are the best models. A change to the interface
is easiest to review with the pictures of
[tools/capture](#screenshots-of-the-interface), before and after.

If you want to take one up, say so in its issue, so that two people do not
write the same thing.

## Getting started

1. Fork the repository and clone your fork.
2. Create a feature branch from `main`:
   ```bash
   git checkout -b feature/your-feature
   ```
3. Install the dependencies:
   ```bash
   cd backend
   python3 -m venv .venv && source .venv/bin/activate
   pip install -r requirements.txt -r requirements-dev.txt
   ```
4. Make your change and add tests.
5. Run the suite (see [Tests](#tests)):
   ```bash
   python -m pytest tests -q
   ```
6. Open a PR targeting `main`.

## Tests

```bash
cd backend
python -m pytest tests -q     # a few minutes, no network needed
```

- **The suite never touches the network.** `tests/conftest.py` blocks every
  connection and DNS lookup that is not loopback, and fails the test that
  attempted one with the host it asked for. This is what keeps a test run
  from sending requests to archive.org. If your test needs a scan or a fetch,
  replace it with a test double: see `dispatched_scans` in `tests/test_api.py`,
  or patch `fetch_cdx_snapshots` / `scrape_snapshots` as the pipeline tests do.
- **The suite writes nothing in the repository.** Its database, log and CDX
  cache go to a temporary directory.
- Lint with `ruff check .` from the repository root (`pip install ruff`; CI
  uses the version pinned in `.github/workflows/ci.yml`). The rule set in
  `pyproject.toml` is narrow on purpose: real errors only, no formatting.

CI runs four jobs on every pull request: the lint, the suite on Python 3.12
and 3.13, the essential journeys of the interface in Firefox, and a build of
the Docker image followed by a smoke test (the container starts and answers on
`/api/health`).

## The interface in a browser

The suite reads the page as text or runs it under Node on a fake document.
`tools/e2e` opens it in a headless Firefox, against the same synthetic archive
as the screenshots below, and uses it with a real mouse, keyboard and finger:

```bash
backend/.venv/bin/python tools/e2e/bench.py --essential        # a few minutes
backend/.venv/bin/python tools/e2e/bench.py --only report      # some journeys
```

A change to `frontend/` goes through it before a pull request. It fails on a
script error, a request that fails, a control under another one, a page wider
than its window, a keyboard left nowhere. A new thing to do on a page gets a
journey: one function, see `tools/e2e/README.md`.

## Screenshots of the interface

A change to `frontend/` is easier to review with pictures. `tools/capture`
takes one of every screen (home, scope, a scan in each state, the report and
its views, history, settings, the other pages), in both themes and at desktop,
wide, tablet and mobile sizes:

```bash
backend/.venv/bin/python tools/capture/capture.py --out /tmp/before
# ... make your change ...
backend/.venv/bin/python tools/capture/capture.py --out /tmp/after --compare /tmp/before
```

Open `index.html` in the output directory; with `--compare` each picture sits
next to the earlier one. `--only report --theme dark --viewport mobile` narrows
a run while you iterate.

- **It runs offline, by construction.** The real application is started on
  loopback against a synthetic archive: its three archive functions are
  replaced, a guard refuses any connection that is not loopback, and the
  browser's only way out is a local proxy that refuses everything. No request
  reaches archive.org or any other host, sandbox or not.
- **It needs Firefox**, nothing else: a headless Firefox takes screenshots
  from the command line without a driver or a download, and starts in
  sandboxes where Chromium does not.
- The screens are listed at the top of `tools/capture/capture.py`. A new page
  or a new state of one gets a line there.

`tools/capture/README.md` has the options and the limits.

## Commit messages

We follow [Conventional Commits](https://www.conventionalcommits.org/):

| Prefix     | Use for                                       |
|------------|-----------------------------------------------|
| `feat:`    | A new user-facing feature                     |
| `fix:`     | A bug fix                                     |
| `refactor:`| Code restructure without behaviour change     |
| `perf:`    | Performance work                              |
| `test:`    | Test-only changes                             |
| `docs:`    | Documentation only                            |
| `chore:`   | Tooling, config, dependency updates           |

One logical change per commit.

## Adding a new extractor

A category is declared once, in the category registry
(`backend/services/extractor/registry.py`); everything else is derived from
it. To add one:

1. Create `backend/services/extractor/<name>_extract.py`. It holds the
   regexes (compiled at module level, so the literal pre-filter gates them
   and `tests/test_extractor_linearity.py` checks them), the extractor, a
   function of the page context that writes with `update_entity`, and ends
   with `CATEGORY = CategorySpec(...)`: name, level, picker group, label and
   description in English and French, the fields every finding has, where
   its value is (`value` terms), its highlight rules (`rules`), optional
   `triggers` (lowercase literals the page must hold for it to run) and
   `personal=True` if it collects personal data (then it only runs when
   `PERSONAL_DATA_CATEGORIES=1`). Model it on an existing one, for example
   `source_code_leaks_extract.py`.
2. Add the module name to `CATEGORY_MODULES` in `registry.py`: its place
   there is its place in the report.
3. From `backend/`, run `python -m services.extractor --write`. It writes
   the category table of `docs/SCHEMA.md` and the category declarations of
   `frontend/app.js` (labels, descriptions, French texts, picker groups,
   levels, value terms). Never edit those generated blocks by hand.
4. Write the tests: `backend/tests/test_<name>_extract.py` (at least five
   pages that fill the category and five near misses), one entry in
   `CONTRACT` of `tests/test_category_contract.py` (a page that fills it and
   one that must not), and at least one decoy in `tests/extractor_decoys.py`
   (append at the end). A vendor table gets one example and one near miss per
   entry in `tests/test_extractor_tables.py`.
5. Add its row to the "What it extracts" table of `README.md` and
   `README.fr.md`, and correct the number of categories there.

A change to what an extractor reads is judged on annotated pages:
`python -m tests.extraction_bench` (from `backend/`) gives, category by
category, how many values are found, missed and invented on fictional pages
from 1997 to 2025, and `--details` lists them. Correct the extractor on the
`tuning` pages. The `held_out` ones say what a correction is worth elsewhere:
once one has been used to correct something, move it to `tuning` and write
another. `tests/test_extraction_bench.py` fails when a category gets worse.
The bench covers 19 of the categories, those that identify somebody or
something; a new page can add to `KINDS`.

In a release that changes what a page gives, raise `EXTRACTOR`
(`services/extractor/version.py`), once: the comparison of a scan with an older
one then says which differences may come from WayTrace and not from the site.

`tests/test_category_registry.py` fails while a category is declared by half
(a missing French text, a value read from a field it never stores, a level
its rules do not give, a module not listed, a generated file not written
again, a missing contract page or decoy).

Every extracted entity must include `first_seen`, `last_seen`, and
`occurrences` (`update_entity` sets them).

## Code style

- Python 3.12+, type hints throughout.
- `loguru` for logging (not the stdlib `logging` module).
- `selectolax` for HTML parsing (not BeautifulSoup).
- Pydantic v2 for schemas, `pydantic-settings` for config.
- All I/O via `aiohttp`. Never block in an async function.

## License

By contributing, you agree that your work is released under the MIT
License (see [LICENSE](LICENSE)).
