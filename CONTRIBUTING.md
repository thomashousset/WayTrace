# Contributing to WayTrace

Thanks for your interest in WayTrace.

## Getting started

1. Fork the repository and clone your fork.
2. Create a feature branch from `main`:
   ```bash
   git checkout -b feature/your-feature
   ```
3. Install the backend in editable mode:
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
python -m pytest tests -q     # about a minute, no network needed
```

- **The suite never touches the network.** `tests/conftest.py` blocks every
  connection and DNS lookup that is not loopback, and fails the test that
  attempted one with the host it asked for. This is what keeps a test run
  from sending requests to archive.org. If your test needs a scan or a fetch,
  replace it with a test double: see `dispatched_scans` in `tests/test_api.py`,
  or patch `fetch_cdx_snapshots` / `scrape_snapshots` as the pipeline tests do.
- **The suite writes nothing in the repository.** Its database, log and CDX
  cache go to a temporary directory.
- The browser tests in `tests/e2e` are skipped unless you opt in:
  `playwright install chromium`, then `WT_E2E=1 python -m pytest tests/e2e`.
- Lint with `ruff check .` from the repository root (`pip install ruff`; CI
  uses the version pinned in `.github/workflows/ci.yml`). The rule set in
  `pyproject.toml` is narrow on purpose: real errors only, no formatting.

CI runs three jobs on every pull request: the lint, the suite on Python 3.12
and 3.13, and a build of the Docker image followed by a smoke test (the
container starts and answers on `/api/health`).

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

Each extraction category lives in its own module under `backend/services/extractor/`:

1. Add the regex(es) to `patterns.py`.
2. Create `<name>_extract.py` exposing `extract_<name>(...)` that writes
   into the shared `accum` dict.
3. Register it in `extract.py`'s `CATEGORY_EXTRACTORS` map.
4. Append the category name to `ALL_CATEGORIES` in `finalize.py` (and to
   `finalize_accum` if it needs post-processing).
5. Add a row in `_item_value` / `_item_severity` in `routers/analyze.py`
   so the finding is persisted.
6. Write ≥5 positive and ≥5 false-positive tests under `backend/tests/`.
7. Describe it in `CATEGORY_INFO` (`services/export_formats.py`) and in the category table of `docs/SCHEMA.md`; `tests/test_schema.py` fails until both match the code.

Every extracted entity must include `first_seen`, `last_seen`, and
`occurrences`.

## Code style

- Python 3.12+, type hints throughout.
- `loguru` for logging (not the stdlib `logging` module).
- `selectolax` for HTML parsing (not BeautifulSoup).
- Pydantic v2 for schemas, `pydantic-settings` for config.
- All I/O via `aiohttp`. Never block in an async function.

## License

By contributing, you agree that your work is released under the MIT
License (see [LICENSE](LICENSE)).
