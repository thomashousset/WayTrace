"""Which captures the scope page hands the scan, at a depth under Max.

They were chosen by date alone, evenly spaced in each year: the page archived
the most, the home page, took nearly all of them, and the legal notice, which
names the company, was observed never read, though it was in the index.
Each of those captures is now changed for one near it in time: the page read
least so far, then the best scored. The same number of captures is handed
over, over the same months, with the first and last captures of the scope.
And archive.org is asked for no more: the copies of a home page that did not
change are read once, so another page is taken only where the whole still
asks for no more contents than the choice by date.

The page's own code runs under Node, on tests/fake_page.js.
"""
import json

from services import same_content
from tests.node_page import needs_node, page

HOST = "acme-industries.example"


def _groups() -> list[dict]:
    def snaps(path, days):
        return [{"timestamp": d + "120000", "url": f"https://{HOST}{path}"} for d in days]
    home = [f"2025{m:02d}{d:02d}" for m in range(1, 13) for d in (2, 8, 14, 20, 26)]
    return [
        {"path": "/", "score": 1, "snapshots": snaps("/", home)},
        {"path": "/mentions-legales", "score": 3, "snapshots": snaps("/mentions-legales", ["20250305", "20250709", "20251111"])},
        {"path": "/contact", "score": 2, "snapshots": snaps("/contact", ["20250417", "20250923"])},
    ]


def _pick(idx: int) -> dict:
    return page(f"""
page.win.__groups = {json.dumps(_groups())};
page.run("_scopePathGroups = __groups; scopeCheckedSubs = new Set(['{HOST}']); _scopeCap = 1000;");
const sel = page.run('_scopeAssembleSelected({idx})');
out.n = sel.length;
out.paths = {{}};
for (const s of sel) {{ const p = new URL(s.url).pathname; out.paths[p] = (out.paths[p] || 0) + 1; }}
out.months = [...new Set(sel.map(s => s.timestamp.slice(4, 6)))].length;
out.first = sel[0].timestamp; out.last = sel[sel.length - 1].timestamp;
""")


@needs_node
def test_quick_reads_every_page_of_the_index_and_not_the_home_page_twelve_times():
    out = _pick(2)                    # Quick: 12 a year
    assert out["n"] == 12             # as many captures as before
    assert out["paths"].get("/mentions-legales") and out["paths"].get("/contact"), out["paths"]
    assert out["months"] == 12        # still spread over the year
    assert out["first"] == "20250102120000" and out["last"] == "20251226120000"


@needs_node
def test_a_page_already_read_comes_after_one_that_is_not():
    out = _pick(1)                    # 6 a year, and the legal notice near 3 of them
    assert out["n"] == 6
    assert out["paths"].get("/mentions-legales", 0) >= 2, out["paths"]


def _static() -> tuple[list[dict], list[dict]]:
    """A site that hardly changes, over three years: a home page of two
    contents, archived every few days, and pages of one content each."""
    rows = []
    for year in (2023, 2024, 2025):
        rows += [(f"{year}{m:02d}{d:02d}", "/", "H" if year < 2025 else "H2") for m in range(1, 13) for d in (3, 17)]
        rows += [(f"{year}0{1 + n % 9}{10 + n:02d}", f"/p{n}", f"P{n}") for n in range(8)]
        rows += [(f"{year}0610", "/mentions-legales", "L")]
    index = [{"timestamp": t + "120000", "url": f"https://{HOST}{p}", "digest": d} for t, p, d in sorted(rows)]
    groups: dict = {}
    for row, content in zip(index, same_content.numbered(index)):
        path = row["url"].split(HOST, 1)[1]
        groups.setdefault(path, {"path": path, "score": 3 if path == "/mentions-legales" else 1 if path == "/" else 2,
                                 "snapshots": []})["snapshots"].append({"timestamp": row["timestamp"], "url": row["url"], "content": content})
    return index, list(groups.values())


@needs_node
def test_archive_org_is_asked_for_no_more_than_by_date():
    # Chosen page by page, the captures of a site that hardly changes were
    # each a content of their own, where the copies of its home page chosen by
    # date were read once: more requests at the same depth.
    index, groups = _static()
    for idx, cap in ((0, 1000), (1, 1000), (2, 1000), (4, 1000), (5, 40)):
        out = page(f"""
page.win.__groups = {json.dumps(groups)};
page.run("_scopePathGroups = __groups; scopeCheckedSubs = new Set(['{HOST}']); _scopeCap = {cap};");
const sel = page.run('_scopeAssembleSelected({idx})');
out.sel = JSON.parse(JSON.stringify(sel)); out.asked = sel.asked;
// The choice by date alone, as the page made it.
out.by_date = JSON.parse(JSON.stringify(page.run(`(() => {{
  const d = SCOPE_DENSITY[{idx}], all = _scopeInScope(), byYear = {{}};
  if (!isFinite(d.perYear)) return _scopeProportionalByYear(all, _scopeCap, SCOPE_YEAR_FLOOR).map(s => ({{ timestamp: s.ts, url: s.url }}));
  for (const s of all) (byYear[s.year] = byYear[s.year] || []).push(s);
  return Object.keys(byYear).flatMap(y => _scopeEvenlySpaced(byYear[y].sort((a, b) => a.ts.localeCompare(b.ts)), d.perYear))
    .map(s => ({{ timestamp: s.ts, url: s.url }}));
}})()`)));
""")
        asked, _ = same_content.one_of_each(out["sel"], {"snapshots": index})
        before, _ = same_content.one_of_each(out["by_date"], {"snapshots": index})
        assert len(out["sel"]) == len(out["by_date"]), idx
        assert len(asked) == out["asked"] <= len(before), (idx, len(asked), len(before))
