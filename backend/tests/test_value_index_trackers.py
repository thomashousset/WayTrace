"""The counters and sharing widgets of before 2015 between scans: an account
(AddThis, Quantcast, Chartbeat, a Disqus forum) ties two scans as an account
does; the number Xiti or StatCounter gives a site ties them as a lead, under
a kind of its own; what a manual writes ties nothing."""
import pytest

from services import value_index, value_keys
from services.extractor import extract_all
from services.extractor.finalize import merge_analytics_ids
from tests.node_page import needs_node, page
from tests.test_analytics_ids_extract import EARLY
from tests.test_value_index import base, rows, save, seen  # noqa: F401  (base is a fixture)


def _results(html: str, domain: str = "acme-industries.example") -> dict:
    pages = [{"html": html, "url": f"https://www.{domain}/", "timestamp": "20120601120000"}]
    results = extract_all(pages, domain)
    merge_analytics_ids(results)
    return results


def _keys(html: str) -> set[tuple[str, str]]:
    return {(e.kind, e.norm) for e in value_keys.entries(_results(html)) if e.category == "analytics_trackers"}


def test_an_account_is_kept_as_one_and_the_number_of_a_site_as_a_counter():
    page = EARLY.replace("sc_project=1234567", "sc_project=9182736")
    assert _keys(page) == {
        ("account", "addthis:ra-5a1b2c3d4e5f6a7b"), ("account", "quantcast:p-abcdef123456x"),
        ("account", "chartbeat:65432"), ("account", "disqus:acmeindustriesblog"),
        ("counter", "xiti:512345"), ("counter", "statcounter:9182736")}


@pytest.mark.parametrize("html", [
    # An install guide: the account left to fill in.
    '<pre>&lt;script src="//s7.addthis.com/js/300/addthis_widget.js#pubid=ra-xxxxxxxx"&gt;&lt;/script&gt;</pre>',
    # The number of a manual, whole on the page.
    '<p>Paste this code:</p><script>var sc_project=1234567; var sc_invisible=1;</script>',
    # The service named, its uid never written.
    "<p>Audience measured by Chartbeat.</p><script>var _sf_async_config = { domain: 'acme-industries.example' };</script>",
    # The names a guide leaves to fill in.
    "<pre>var disqus_shortname = 'yourshortname';</pre><pre>dsq.src = '//shortname.disqus.com/embed.js';</pre>",
    '<pre>var addthis_pub="YOUR-ACCOUNT-ID";</pre><pre>var addthis_pub="your-username";</pre>',
])
def test_what_a_manual_writes_ties_nothing(html):
    assert _keys(html) == set()


@pytest.mark.asyncio
async def test_the_same_account_ties_two_scans(base):  # noqa: F811
    await save("mine", "acme-industries.example", {"analytics_trackers": [seen(type="AddThis", id="ra-5a1b2c3d4e5f6a7b")]})
    await save("other", "partner.example", {"analytics_trackers": [seen(type="addthis", id="ra-5a1b2c3d4e5f6a7b", platform="addthis")]})
    await save("third", "elsewhere.example", {"analytics_trackers": [seen(type="AddThis", id="ra-0f0f0f0f0f0f0f0f")]})
    found = await value_index.elsewhere("mine", "acme-industries.example", None)
    assert [[s["domain"] for s in v["scans"]] for v in found["values"]] == [["partner.example"]]
    assert {r[0] for r in await rows("SELECT kind FROM scan_values")} == {"account"}


@pytest.mark.asyncio
async def test_the_same_counter_ties_two_scans_as_a_lead(base):  # noqa: F811
    await save("mine", "acme-industries.example", {"analytics_trackers": [seen(type="StatCounter", id="9182736")]})
    await save("other", "partner.example", {"analytics_trackers": [seen(type="statcounter", id="9182736", platform="statcounter")]})
    # The same number at another service is another site.
    await save("third", "elsewhere.example", {"analytics_trackers": [seen(type="Xiti", id="9182736")]})
    found = await value_index.elsewhere("mine", "acme-industries.example", None)
    assert [[s["domain"] for s in v["scans"]] for v in found["values"]] == [["partner.example"]]
    assert set(await rows("SELECT kind, norm FROM scan_values")) == {("counter", "statcounter:9182736"), ("counter", "xiti:9182736")}


@needs_node
def test_in_the_report_an_account_stands_with_the_script_that_carries_it():
    results = _results(EARLY)
    job = {"url_id": "e1", "domain": "acme-industries.example", "status": "completed", "created_at": "2026-12-22T03:00:00",
           "completed_at": "2026-12-22T03:02:00", "meta": {"snapshots_analyzed": 1, "pages_scraped": 1, "total_snapshots_found": 1},
           "results": {k: v for k, v in results.items() if v}}
    out = page("""page.run("report2SetGroup('id')"); out = page.run('_r2.shownList.map((f, k) => [_r2.groupAt[k].label, f.category, f.value])');""", job)
    group = [(cat, value) for label, cat, value in out if label == "ra-5a1b2c3d4e5f6a7b"]
    assert ("analytics_trackers", "ra-5a1b2c3d4e5f6a7b") in group and ("external_resources", "script:s7.addthis.com") in group
