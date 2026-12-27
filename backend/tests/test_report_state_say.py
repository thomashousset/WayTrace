"""The sentence of a state agrees with the dates beside it and with the
capture it leads to, for a value seen on several pages."""
import copy
import html

from tests.node_page import needs_node, page
from tests.test_report_query_language import JOB

PAGES = [["20150101000000", "http://www.a.example/contact", None], ["20180101000000", "http://www.a.example/contact", None],
         ["20200101000000", "http://www.a.example/equipe", None], ["20210101000000", "http://www.a.example/equipe", None]]


def _say(item, lang="en"):
    job = copy.deepcopy(JOB)
    job["pages"] = PAGES
    job["results"]["emails"] = [{"value": "x@a.example", "occurrences": 2, **item}]
    return page("out.say = page.run(\"_r2StateSay(_r2.findings.find(f => f.value === 'x@a.example'))\");", job, lang)["say"]


@needs_node
def test_a_value_unread_where_the_proof_does_not_show_it_is_said_missing_there():
    # Seen on /contact in 2015 and on /equipe in 2020; /contact read again without it in 2018.
    item = {"first_seen": "2015-01", "last_seen": "2020-01", "pages": "1,3", "presence": "unread", "presence_at": "2018-01-01", "proof": 2, "unread": 1}
    assert _say(item) == "Seen elsewhere until 2020-01, missing from one of its pages on 2018-01-01, when that page was last read. 1 later capture not read."
    assert _say(item, "fr") == ("Vue ailleurs jusqu'en 2020-01, absente de l'une de ses pages le 2018-01-01, à la dernière lecture de celle-ci. "
                                "1 capture plus récente non lue.")
    # The proof shows it: on its page that day.
    item = {**item, "pages": "1-3", "proof": 2}
    assert _say(item).startswith("On its page on 2018-01-01")


@needs_node
def test_a_value_still_there_and_seen_later_elsewhere_says_on_which_page():
    item = {"first_seen": "2015-01", "last_seen": "2020-01", "pages": "1,3", "presence": "present", "presence_at": "2015-01-01", "proof": 1}
    assert _say(item) == "Still on one of its pages on 2015-01-01, the last capture of that page listed with a 200 answer."
    item = {**item, "presence_at": "2020-01-01", "proof": 3}
    assert _say(item) == "Still there on 2020-01-01, the last capture of its page listed with a 200 answer."


@needs_node
def test_a_subdomain_seen_in_the_index_only_claims_nothing_else():
    job = copy.deepcopy(JOB)
    job["results"]["subdomains"].append({"value": "old.a.example", "first_seen": "2009-01", "last_seen": "2025-06", "occurrences": 4, "index_only": True})
    out = page("""page.run("report2OpenCat('subdomains')");
      const f = page.run("_r2.findings.findIndex(f => f.value === 'old.a.example')");
      out.state = page.run(`_r2State(_r2.findings[${f}])`); out.say = page.run(`_r2StateSay(_r2.findings[${f}])`);
      out.page = page.run(`_R2_TD.page(_r2.findings[${f}])`);
      page.run(`openFindingDrawer(_r2.findings[${f}].id)`); out.detail = page.text('fd-body');""", job, "fr")
    assert out["state"] == "gone" and out["page"] == '<td class="c-page">vu dans l&#39;index</td>'
    assert out["say"].startswith("Vu seulement dans l'index des captures")
    # Its detail says it once, by its state, and not by the name of a field.
    detail = html.unescape(out["detail"])
    assert "Vu seulement dans l'index des captures" in detail and "index only" not in detail.lower()
