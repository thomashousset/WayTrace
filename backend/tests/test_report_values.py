"""The value a row shows: a document with its host, a route linked on
another host with that host, the account of an identity provider rather
than a console address made from it, and the level the highlights of an
older report gave these rows."""
import copy

from tests.node_page import needs_node, page
from tests.test_report_query_language import JOB, HOME

CONSOLE = "https://console.idp.example/acme/admin"


def _job():
    job = copy.deepcopy(JOB)
    seen = {"first_seen": "2012-09", "last_seen": "2012-09", "occurrences": 1, "source_url": HOME, "source_page_id": 1}
    job["results"]["linked_documents"] = [{"url": "/robots.txt", "address": "staging.a.example/robots.txt", **seen}]
    job["results"]["endpoints"] = [{"path": "/login", "host": "extranet.a.example", **seen}, {"path": "/admin", **seen}]
    job["results"]["auth_providers"] = [{"platform": "okta", "tenant": "acme", "pivot_url": CONSOLE, **seen},
                                        {"platform": "workos", "pivot_url": "https://dashboard.idp.example/", **seen}]
    # A highlight of a report saved before: it names the console address.
    job["results"]["highlights"].append({"severity": "PIVOT", "category": "auth_providers", "title": "1 account", "values": [CONSOLE]})
    return job


@needs_node
def test_the_value_of_a_document_a_route_and_an_identity_provider():
    out = page("out.v = page.run('_r2.findings.map(f => [f.category, f.value, _r2RowTier(f)])');", _job())
    got = {(c, v): lvl for c, v, lvl in out["v"]}
    assert ("linked_documents", "staging.a.example/robots.txt") in got
    assert ("endpoints", "extranet.a.example/login") in got and ("endpoints", "/admin") in got
    assert ("auth_providers", "workos") in got and not any(CONSOLE in v or "dashboard" in v for _, v in got)
    # The row keeps the level the older highlight gave it, and the highlight its row.
    assert got[("auth_providers", "okta/acme")] == "PIVOT"
    out = page("""page.run('report2Pick(1)'); out.rows = page.run('_r2List().rows.map(f => f.value)');""", _job())
    assert out["rows"] == ["okta/acme"]
