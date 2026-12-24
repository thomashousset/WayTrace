"""What narrows a report is said once and the same way by the list, the tokens
over it, the rail and the address (_r2InForce in frontend/app.js).

The search covers the whole report: a category, a tier or a highlight that was
open is put aside while the field holds text. The tokens went on naming them
over rows of every category, and dropping one did nothing."""
from tests.node_page import needs_node, page


def _i(value, first="2010-01", last="2012-06", **more):
    return {"value": value, "first_seen": first, "last_seen": last, "occurrences": 2, **more}


KEYS = ["AKIAFAKEFAKE0000FAKE", "staging_key_fake"]
JOB = {"url_id": "u1", "domain": "a.example", "status": "completed", "created_at": "2026-12-22T03:00:00",
       "meta": {"snapshots_analyzed": 3, "pages_scraped": 3},
       "results": {
           "emails": [_i("staging-admin@a.example"), _i("bob@a.example", "2014-02", "2024-05")],
           "api_keys": [_i(k, "2013-01", "2013-05", type="AWS", tier="secret") for k in KEYS] + [_i("pk_test_fake", type="Stripe", tier="public")],
           "outgoing_links": [{"url": "https://x.example/a", "domain": "x.example", **_i(None)}, {"url": "https://fox.example/b", "domain": "fox.example", **_i(None)}],
           "highlights": [{"category": "api_keys", "severity": "LEAK", "title": "2 secret API key(s) exposed", "key": "leak.api_keys.secret",
                           "params": {"count": 2, "types": ["AWS"]}, "values": KEYS},
                          {"category": "emails", "severity": "PIVOT", "title": "2 emails"}]}}

SAY = """const say = () => ({ tokens: [...page.el('r2-tokens').innerHTML.matchAll(/data-fk="tok:(\\w+)"/g)].map(m => m[1]).filter(k => k !== 'all'),
  rows: page.run("_r2List().rows.map(f => f.value).sort()"), url: page.run('_r2UrlQuery()'),
  on: [...page.el('r2-rail').innerHTML.matchAll(/class="r2-[\\w -]*\\bon"[^>]*data-fk="([^"]+)"|data-fk="([^"]+)"[^>]*class="r2-[\\w -]*\\bon"/g)].map(m => m[1] || m[2]) });
"""
STAGING = ["staging-admin@a.example", "staging_key_fake"]


@needs_node
def test_a_search_puts_aside_what_was_open_and_the_tokens_say_so():
    out = page(SAY + """
      page.run("report2OpenCat('api_keys')"); page.run("report2Filter('staging')"); out.cat = say();
      page.run("report2Filter('')"); out.back = say();
      page.run("report2OpenTier('LEAK')"); page.run("report2Filter('staging')"); out.tier = say();
      page.run("report2Filter('')"); out.tierBack = say();
      page.run("report2Pick(0)"); page.run("report2Filter('staging')"); out.pick = say();
      page.run("report2Filter('')"); out.pickBack = say();""", JOB)
    for k in ("cat", "tier", "pick"):
        assert out[k]["tokens"] == [] and out[k]["rows"] == STAGING and out[k]["on"] == ["rail-all"], (k, out[k])
    assert out["back"]["tokens"] == ["cat"] and out["back"]["on"] == ["cat:api_keys"]
    assert out["tierBack"]["tokens"] == ["tier"] and out["tierBack"]["rows"] == sorted(KEYS)
    assert out["pickBack"]["tokens"] == ["cat", "pick"] and out["pickBack"]["rows"] == sorted(KEYS)


@needs_node
def test_what_is_chosen_during_a_search_narrows_it_and_can_be_dropped():
    out = page(SAY + """
      page.run("report2Filter('staging')"); page.run("report2OpenTier('LEAK')"); out.tier = say();
      page.run("report2DropToken('tier')"); out.noTier = say();
      page.run("report2OpenCat('emails')"); out.cat = say();
      page.run("report2DropToken('cat')"); out.noCat = say();""", JOB)
    assert out["tier"] == {"tokens": ["tier"], "rows": ["staging_key_fake"], "url": "tier=LEAK&q=staging", "on": ["tier:LEAK"]}
    assert out["cat"]["tokens"] == ["cat"] and out["cat"]["rows"] == ["staging-admin@a.example"] and "in=emails" in out["cat"]["url"]
    assert out["noTier"]["rows"] == out["noCat"]["rows"] == STAGING and out["noTier"]["tokens"] == out["noCat"]["tokens"] == []


@needs_node
def test_a_filter_alone_on_the_report_takes_every_other_one_with_it():
    """The link of a group in the detail: the search it writes stands alone,
    and the page around the list is drawn again with it."""
    out = page(SAY + """
      page.run("report2OpenCat('emails')"); page.run('report2SetPeriod(2014, 2015)'); page.run("report2SetView('marks')");
      page.run("report2AddQuery('AKIA', true)"); out = say(); out.view = page.el('r2-vbtn-cats').attrs['aria-selected'];
      page.run("report2Filter('staging')"); page.run("report2OpenCat('emails')"); page.run("report2AddQuery('AKIA', true)"); out.again = say();""", JOB)
    assert out["tokens"] == [] and out["rows"] == [KEYS[0]] and out["url"] == "q=AKIA" and out["view"] == "true"
    assert out["again"]["tokens"] == [] and out["again"]["rows"] == [KEYS[0]]


@needs_node
def test_a_highlight_opened_is_in_the_address_and_leaves_with_it():
    out = page(SAY + """
      page.run("report2Pick(0)"); out.open = say();
      page.run("_r2ReadUrlState('cat=api_keys&hl=0'); _r2PickFromUrl(); report2Render()"); out.link = say();
      page.run("_r2ReadUrlState('cat=api_keys'); _r2PickFromUrl(); report2Render()"); out.back = say();
      for (const q of ['cat=api_keys&hl=99', 'cat=emails&hl=0', 'cat=api_keys&hl=1', 'hl=x']) { page.win.__q = q; page.run('_r2ReadUrlState(__q); _r2PickFromUrl()'); out[q] = page.run('report2State.pick'); }
      page.run("report2Pick(0)"); out.title = page.el('r2-tokens').textContent;""", JOB, lang="fr")
    assert out["open"]["url"] == "cat=api_keys&hl=0" and out["open"]["rows"] == sorted(KEYS)
    assert out["link"] == out["open"]
    assert out["back"]["tokens"] == ["cat"] and len(out["back"]["rows"]) == 3
    assert all(out[q] is None for q in ("cat=api_keys&hl=99", "cat=emails&hl=0", "cat=api_keys&hl=1", "hl=x"))
    assert "API secrètes (AWS)" in out["title"], "the token of a highlight was in English in a French page"


@needs_node
def test_all_findings_lifts_the_tier_too():
    out = page(SAY + """page.run("report2OpenTier('LEAK')"); page.run("report2OpenCat('__all__', true)"); out = say();""", JOB)
    assert out["tokens"] == [] and len(out["rows"]) == 7 and out["url"] == "", "the line was pressed and nothing changed"
