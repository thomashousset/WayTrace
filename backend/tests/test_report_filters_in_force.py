"""What narrows a report is said once and the same way by the list, the tokens
over it, the rail and the address (_r2InForce in frontend/app.js).

The search covers the whole report: a category, a tier or a highlight that was
open is put aside while the field holds text. The tokens went on naming them
over rows of every category, and dropping one did nothing."""
import re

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


# The rail as drawn: the category lines before the fold and in it, the fold
# itself, the heading of each tier with its count, the states.
RAIL = r"""const rail = () => { const h = page.el('r2-rail').innerHTML, cut = h.indexOf('data-fk="rail-unmatched"');
  const cats = (part) => [...part.matchAll(/data-fk="cat:(\w+)"/g)].map(m => m[1]);
  const fold = cut < 0 ? null : h.slice(cut).match(/^data-fk="rail-unmatched"[^>]*aria-expanded="(\w+)"[^>]*>([\s\S]*?)<\/div>/);
  return { shown: cats(cut < 0 ? h : h.slice(0, cut)), folded: cut < 0 ? [] : cats(h.slice(cut)),
    fold: fold && fold[2].replace(/<[^>]+>/g, '').trim(), open: fold && fold[1],
    faint: cut < 0 ? [] : [...h.slice(cut).matchAll(/class="r2-rlink scrub-empty" [^>]*data-fk="cat:(\w+)"/g)].map(m => m[1]),
    tiers: Object.fromEntries([...h.matchAll(/data-fk="tier:(\w+)"[\s\S]*?class="r2-rgn">([^<]*)</g)].map(m => [m[1], m[2]])),
    states: [...h.matchAll(/data-fk="pres:(\w+)"/g)].map(m => m[1]),
    matching: page.run("_r2.found.filter(c => _r2CatRows(c).length > 0)"), found: page.run('_r2.found') }; };
"""


@needs_node
def test_during_a_search_the_categories_without_a_match_fold_into_one_line():
    out = page(RAIL + """
      out.tier = page.run("_r2Tier('outgoing_links')"); out.alone = page.run("_r2.found.filter(c => _r2Tier(c) === _r2Tier('outgoing_links')).length");
      out.before = rail();
      page.run("report2Filter('staging')"); out.staging = rail();
      page.run("report2ToggleUnmatched()"); out.open = rail();
      page.run("report2Filter('bob')"); out.bob = rail();
      page.run("report2Filter('')"); out.none = rail();
      page.run("report2Filter('staging')"); out.again = rail();""", JOB)
    before, staging = out["before"], out["staging"]
    # Without a filter, every category has its line, as before.
    assert before["shown"] == before["found"] and before["fold"] is None and before["folded"] == []
    # During one, the lines are the categories with a match, the rest counted in the fold.
    assert staging["shown"] == staging["matching"] == ["api_keys", "emails"]
    assert staging["fold"] == "1 without a match" and staging["open"] == "false" and staging["folded"] == []
    assert len(staging["shown"]) + 1 == len(staging["found"])
    # A tier left with no line keeps its heading, at 0; the states stay as they are.
    assert out["alone"] == 1 and staging["tiers"][out["tier"]] == "0"
    assert staging["states"] == before["states"]
    # Opened, the fold lists them, faint; it stays open through the next search.
    assert out["open"]["open"] == "true" and out["open"]["folded"] == out["open"]["faint"] == ["outgoing_links"]
    bob = out["bob"]
    assert bob["shown"] == bob["matching"] == ["emails"] and bob["fold"] == "2 without a match"
    assert sorted(bob["folded"]) == ["api_keys", "outgoing_links"] and len(bob["shown"]) + len(bob["folded"]) == len(bob["found"])
    assert out["none"]["shown"] == before["found"] and out["none"]["fold"] is None
    assert out["again"]["open"] == "true"


@needs_node
def test_the_fold_says_its_number_and_keeps_the_category_searched_in():
    out = page(RAIL + """
      page.run("report2Filter('staging')"); out.one = rail();
      page.run("report2Filter('bob')"); out.two = rail();
      page.run("report2Filter('staging'); report2OpenCat('api_keys'); report2Filter('bob')"); out.kept = rail();
      const empty = (cats) => { page.win.__e = cats; page.run('report2Filter(""); _r2.empty = __e; _r2.info.scanMeta.categories_searched = _r2.found.concat(__e); report2RenderRail()');
        return page.el('r2-rail').innerHTML.match(/data-fk="rail-empty"[^>]*>([\\s\\S]*?)<\\/div>/)[1].replace(/<[^>]+>/g, '').trim(); };
      out.empty1 = empty(['html_comments']); out.empty2 = empty(['html_comments', 'phones']);""", JOB, lang="fr")
    # "Searched" is said by a scan that recorded what it searched (_r2EmptyCatsText).
    assert out["empty1"] == "1 catégorie vide (cherchée)" and out["empty2"] == "2 catégories vides (cherchées)"
    assert out["one"]["fold"] == "1 sans correspondance" and out["two"]["fold"] == "2 sans correspondance"
    # The category the search is narrowed to stays in its place at 0.
    assert out["kept"]["shown"] == ["api_keys", "emails"] and out["kept"]["fold"] == "1 sans correspondance"


@needs_node
def test_the_focus_on_a_line_that_folds_goes_to_the_fold():
    # A focus that follows the rail as drawn: an element for each key in it.
    out = page("""const doc = page.win.document, q = doc.querySelector.bind(doc), rail = page.el('r2-rail');
      doc.querySelector = (sel) => { const m = /^\\[data-fk="([^"]+)"\\]$/.exec(sel); if (!m) return q(sel);
        if (!rail.innerHTML.includes(`data-fk="${m[1]}"`)) return null;
        return { fk: m[1], disabled: false, tabIndex: 0, isConnected: true, closest: () => ({ getAttribute: () => m[1] }), matches: () => true, focus() { doc.activeElement = this; } }; };
      const on = (fk) => { doc.activeElement = { isConnected: false, closest: () => ({ getAttribute: () => fk }) }; };
      const after = (fk, filter) => { page.run("report2Filter('')"); on(fk); page.win.__f = filter; page.run('report2State.filter = __f; report2RenderRail()'); return doc.activeElement.fk || null; };
      out.folded = after('cat:outgoing_links', 'staging'); out.sub = after('cat:outgoing_links:domains', 'staging');
      out.kept = after('cat:emails', 'staging'); out.other = after('pres:unread', 'staging');""", JOB)
    assert out["folded"] == out["sub"] == "rail-unmatched"
    assert out["kept"] == "cat:emails" and out["other"] is None


@needs_node
def test_the_fold_holds_on_one_line_of_the_rail():
    """It is the last line the rail shows at 1440x900 during a search of the
    sample: "N catégories sans correspondance" took two, and the second went
    under the window. Some 26 characters fit; three digits leave a margin."""
    out = page("""for (const lang of ['en', 'fr']) { page.run(`LANG = '${lang}'`); out[lang] = page.run("t('rp.rail.unmatched').replace('{n}', nfmt(999))"); }""")
    assert out == {"en": "999 without a match", "fr": "999 sans correspondance"}
    assert all(len(w) <= 24 for w in out.values())


@needs_node
def test_a_category_of_the_rail_gives_its_total_alone():
    # "API keys 5 of 9" read as a page or a filter in force: the line says 9,
    # the part at the level of its group is said on hover.
    for lang in ("en", "fr"):
        out = page("""out.rail = page.el('r2-rail').innerHTML;
          out.mixed = page.run("_r2.found.filter(c => _r2.byCat.get(c).some(f => !_r2RowAtGroup(f)))");
          out.n = page.run("Object.fromEntries(_r2.found.map(c => [c, _r2.byCat.get(c).length]))");""", JOB, lang=lang)
        for c, n in out["n"].items():
            attrs, said = re.search(rf'data-fk="cat:{c}"[^>]*>\s*<span class="r2-rname">[^<]*</span><span class="r2-c"([^>]*)>([^<]*)</span>', out["rail"]).groups()
            assert said == str(n), (lang, c, said)
            assert ("title=" in attrs) == (c in out["mixed"]), (lang, c)
        assert out["mixed"]
        assert not re.search(r"\d\s*(of|sur)\s*\d", re.sub(r"<[^>]+>", " ", out["rail"])) and "<b " not in out["rail"]


@needs_node
def test_the_fold_of_the_heavy_categories_opens_and_shuts_by_its_own_click():
    """Its handler took its state as a string: "false" is true, and a click
    never opened the fold (tools/capture: 57a, 57b)."""
    job = {**JOB, "results": {**JOB["results"], "assets": [_i(f"/img/{n}.png") for n in range(30)]}}
    out = page("""const state = () => (/data-fk="rail-heavy"[^>]*aria-expanded="(\\w+)"/.exec(page.el('r2-rail').innerHTML) || [])[1];
      const click = () => { const h = /data-fk="rail-heavy"[^>]*onclick="([^"]*)"/.exec(page.el('r2-rail').innerHTML)[1].replace(/&quot;/g, '"'); page.win.__h = h; page.run(page.win.__h); };
      out.seen = [state()]; click(); out.seen.push(state()); click(); out.seen.push(state());""", job)
    assert out["seen"] == ["false", "true", "false"]


@needs_node
def test_the_routes_meta_tags_and_static_files_fold_into_one_line():
    # Hundreds of values of context each, listed among the leaks for two of
    # them: one line after the levels says which, the one open unfolds it.
    job = {**JOB, "results": {**JOB["results"], "assets": [_i(f"/img/{n}.png") for n in range(30)],
                              "endpoints": [_i(f"/api/v1/{n}") for n in range(20)]}}
    out = page(RAIL + """
      const line = () => { const m = /data-fk="rail-heavy"[^>]*aria-expanded="(\\w+)"[^>]*>([\\s\\S]*?)<\\/div>/.exec(page.el('r2-rail').innerHTML); return m && [m[1], m[2].replace(/<[^>]+>/g, '').trim()]; };
      out.closed = [rail(), line()];
      page.run("report2OpenCat('assets', true)"); out.chosen = [rail(), line()];
      page.run("report2ToggleHeavy(true)"); out.shut = [rail(), line()];
      page.run("report2OpenCat('emails', true); report2ToggleHeavy(false)"); out.open = [rail(), line()];
      page.run("report2ToggleHeavy(true); report2Filter('api')"); out.search = [rail(), line()];""", job)
    closed, chosen, shut, opened = out["closed"], out["chosen"], out["shut"], out["open"]
    assert closed[1][0] == "false" and sorted(closed[1][1].split(", ")) == ["Asset files", "Endpoints"] and not {"assets", "endpoints"} & set(closed[0]["shown"])
    assert {"api_keys", "emails"} <= set(closed[0]["shown"])
    # The one open is shown in it, the fold open; closed by hand, it stays closed.
    assert chosen[1][0] == "true" and chosen[0]["shown"].count("assets") == 1
    assert shut[1][0] == "false" and "assets" not in shut[0]["shown"]
    assert opened[1][0] == "true" and {"assets", "endpoints"} <= set(opened[0]["shown"])
    # During a search the rail says where the matches are: none is folded away.
    assert out["search"][1] is None and "endpoints" in out["search"][0]["shown"]
    # A route that leaks stays under the leaks, whose count holds it: the
    # heading of a level is the sum of the lines under it.
    job["results"]["highlights"] = JOB["results"]["highlights"] + [
        {"category": "endpoints", "severity": "LEAK", "title": "1 route", "values": ["/api/v1/3"]}]
    out = page(RAIL + """
      const line = () => { const m = /data-fk="rail-heavy"[^>]*aria-expanded="(\\w+)"[^>]*>([\\s\\S]*?)<\\/div>/.exec(page.el('r2-rail').innerHTML); return m && [m[1], m[2].replace(/<[^>]+>/g, '').trim()]; };
      out.leak = [rail(), line(), page.run("_r2Tier('endpoints')"), page.el('r2-rail').innerHTML];""", job)
    shown, folded, tier, html = out["leak"]
    assert tier == "LEAK" and "endpoints" in shown["shown"] and folded == ["false", "Asset files"]
    # The fold is the last line of the background, whose count holds it.
    assert shown["tiers"]["LEAK"] == "3" and shown["tiers"]["BACKGROUND"] == str(30 + 2), shown["tiers"]
    assert re.search(r'class="r2-rgroup tier-background">(?:(?!class="r2-rgroup).)*data-fk="rail-heavy"', html, re.S)
    # Its names hold on one line, cut short as those of the categories are.
    assert re.search(r'data-fk="rail-heavy"[^>]*>(?:(?!</div>).)*<span class="r2-rname">Asset files</span>', html)
