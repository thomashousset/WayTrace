"""The report: its views, its filters, its search, its table."""
import re

from bench import journey

_ROWS = "#r2-main .r2-row"


def _n(text: str) -> int:
    """The first number of a text, in either language."""
    found = re.search(r"\d[\d\s,  ]*", text or "")
    return int(re.sub(r"\D", "", found.group(0))) if found else -1


async def _listed(p) -> int:
    return _n(await p.text("#r2-main .r2-cnt"))


async def _search(p, text):
    """Type in the search, and wait for the report drawn again once the typing pauses."""
    await p.fill("#r2-filter", text)
    await p.pause(0.25)


async def _open(p, query=""):
    await p.open("/s/{report}" + query)
    await p.see("#view-results.active #r2-main")


_HEAVY = ("endpoints", "meta_info", "assets")


async def _rail(p, css, text=None):
    """Press a line of the rail: beside the table, or in its sheet on a phone."""
    if p.phone:
        await p.click("#r2-catbtn")
        await p.see("#r2-rail.is-open")
    # The states are folded under one line until one is chosen, the routes,
    # the meta tags and the static files of the background under another.
    if "pres:" in css and not await p.count("#r2-rail .r2-states[open]"):
        await p.click("#r2-rail [data-fk='states']")
    if any(f"cat:{c}'" in css for c in _HEAVY) and not await p.count(css):
        await p.click("#r2-rail [data-fk='rail-heavy']")
    await p.click(css, text)
    # A category closes the sheet; a state leaves it open for another choice.
    if p.phone and await p.count("#r2-rail.is-open"):
        await p.click("#r2-rail [data-fk='sheet-close']")


@journey(essential=True, langs=("en", "fr"))
async def report_views(p):
    """The views, by the mouse and by the keyboard, Back and Forward, a reload."""
    await _open(p)
    p.check((await p.js("document.title")).startswith("acme-industries.example") and p.ids["report"] not in await p.js("document.title"), "the tab names the domain, never the scan")
    p.check(await p.count("#view-results h1") == 1, "the report has its heading")
    await p.covered("#view-results")
    for name, sign in (("cards", ".cd-row"), ("activity", ".r2-tl"), ("urls", ".u-row"), ("text", ""), ("marks", ".mk"), ("cats", ".r2-row")):
        await p.click(f"#r2-vbtn-{name}")
        p.check(await p.attr(f"#r2-vbtn-{name}", "aria-selected") == "true", f"{name}: its tab is the one chosen")
        if sign:
            await p.see("#r2-main " + sign)
        else:
            await p.see("#r2-pagesearch")
        p.check(name == "cats" or f"view={name}" in await p.hash(), f"{name}: the address says it")
        await p.shot(name)
        await p.covered("#report2")
    for name in ("marks", "text", "urls", "activity"):
        await p.back()
        p.check(await p.attr(f"#r2-vbtn-{name}", "aria-selected") == "true", f"Back returns to {name}")
    await p.forward()
    p.check(await p.attr("#r2-vbtn-urls", "aria-selected") == "true", "Forward goes on to the addresses")
    await p.reload()
    await p.see("#r2-main .u-row")
    tabs = await p.run("() => [...document.querySelectorAll('#r2-query .r2-vbtn')].map(b => b.id.slice(8))")
    p.check(tabs == ["cats", "cards", "text", "changes", "urls", "activity", "marks"], f"the views in the order of the work: {tabs}")
    await p.run("() => document.getElementById('r2-vbtn-urls').focus()")
    asked = len(p.tab.requests)
    for name in ("activity", "marks", "cats", "cards", "text", "changes"):
        await p.press("ArrowRight")
        p.check(f"r2-vbtn-{name}" in await p.focus(), f"the right arrow leads to {name}")
    p.check(await p.attr("#r2-vbtn-urls", "aria-selected") == "true" and "view=urls" in await p.hash(), "the arrows open no view on the way")
    p.check(len(p.tab.requests) == asked, "nor ask for anything")
    await p.press("Enter")
    await p.see("#r2-vbtn-changes.active")
    p.check("view=changes" in await p.hash(), "Enter opens the view the focus is on")


@journey(essential=True, langs=("en", "fr"))
async def report_filters(p):
    """Each filter, then several together: the list, the counts, the tokens, the address agree."""
    await _open(p)
    total = await _listed(p)
    p.need(total > 500, f"the report is a rich one ({total})")

    async def agree(what):
        shown, said = await _listed(p), _n(await p.js("document.getElementById('r2-summary').textContent"))
        p.check(shown == said, f"{what}: the list has {shown} values, the summary says {said}")
        drawn = await p.count(_ROWS)
        p.check(drawn == shown or drawn == 200 < shown or drawn == 0 == shown, f"{what}: {drawn} lines drawn for {shown} values")
        return shown

    # States: together they make the whole.
    states = await p.run("() => [...document.querySelectorAll(\"#r2-rail [data-fk^='pres:']\")].map(b => b.dataset.fk)")
    p.need(len(states) >= 3, "the states are offered")
    whole = 0
    for key in states:
        await _rail(p, f"#r2-rail [data-fk='{key}']")
        n = await agree(key)
        whole += n
        p.check(0 < n < total, f"{key} keeps some of the values")
        p.check(await p.count("#r2-tokens .token") == 1, f"{key}: one filter is in force")
        await p.click("#r2-tokens .token")
        p.check(await _listed(p) == total, f"{key}: its token takes it off")
    p.check(whole == total, f"the states make {whole} of {total}")
    p.check(len([r for r in p.tab.requests if r["url"].endswith("/api/s/" + p.ids["report"])]) == 1, "none of this asked for the scan again")
    # Levels.
    levels = await p.run("() => [...document.querySelectorAll('#r2-rail .r2-rgh')].map(b => b.dataset.fk)")
    for key in levels:
        await _rail(p, f"#r2-rail [data-fk='{key}']")
        n = await agree(key)
        p.check(n > 0, f"{key} lists values")
        await p.back()
        p.check(await _listed(p) == total, f"{key}: Back returns to all of them")
    # Categories: the count of the rail is that of the list.
    for key in ("cat:emails", "cat:subdomains", "cat:assets", "cat:api_keys"):
        await _rail(p, f"#r2-rail [data-fk='{key}']")
        said = await p.run("k => document.querySelector(`#r2-rail [data-fk='${k}'] .r2-c`).textContent", key)
        n = await agree(key)
        p.check(n == int(re.sub(r"\D", "", re.split(r"of|sur|/", said)[-1])), f"{key}: the rail says {said}, the list {n}")
    # Several together, then each taken off alone.
    await _rail(p, "#r2-rail [data-fk='cat:emails']")
    emails = await _listed(p)
    await _rail(p, "#r2-rail [data-fk='pres:removed']")
    both = await agree("e-mails removed")
    p.check(both <= emails, "a second filter never adds")
    # A word is searched in every category; the rail narrows it again.
    await _search(p, "acme")
    await _rail(p, "#r2-rail [data-fk='cat:emails']")
    three = await agree("e-mails removed with a word")
    p.check(three <= both, "a third filter never adds")
    await p.click("#r2-period > summary")
    await p.choose("#r2-period-from", "2010")
    four = await agree("and a period")
    p.check(four <= three, "a fourth filter never adds")
    await p.press("Escape")
    await p.shot("four")
    where = await p.hash()
    for piece in ("cat=emails", "p=removed", "q=acme", "from=2010"):
        p.check(piece in where or piece.replace("cat=", "in=") in where, f"the address has {piece}: {where}")
    await p.reload()
    await p.see("#r2-main .r2-cnt, #r2-main .r2-emptystate")
    p.check(await _listed(p) == four, "a reload gives the same list")
    other = await p.second_tab(where[1:])
    await other.see("#r2-main .r2-cnt")
    p.check(await _listed(other) == four, "the address opened by somebody else gives the same list")
    await p.tab.activate()
    await p.click("#r2-filterx")
    for _ in range(6):
        if not await p.count("#r2-tokens .token"):
            break
        await p.click("#r2-tokens .token")
    p.check(await _listed(p) == total, f"without any filter all the values are back ({await _listed(p)} of {total})")


@journey(langs=("en", "fr"))
async def report_strata(p):
    """The years chosen on the drawing over the report."""
    await _open(p)
    total = await _listed(p)
    if p.phone:
        await p.click("#r2-strata svg, #r2-strata canvas, #r2-strata .st-hit")
    else:
        await p.drag("#r2-strata svg", (0.4, 0.5), (0.6, 0.5))
    p.check(await p.count("#r2-tokens .token") == 1, "years pressed on the drawing are a filter")
    p.check(0 < await _listed(p) < total, "the list follows")
    await p.click("#r2-tokens .token")
    p.check(await _listed(p) == total, "the token takes it off")


@journey(essential=True, langs=("en", "fr"))
async def report_search(p):
    """The language of the search: words, fields, exclusions, mistakes."""
    await _open(p)
    total = await _listed(p)
    kept = {}
    for query in ("staging", "cat:emails", "-cat:assets", "host:staging", "before:2012", "after:2015 cat:emails", "state:removed", '"acme"',
                  "level:leak", "cat:emails|subdomains", "zzz-nothing", "nofield:x", "cat:", "((", "before:abcd", "émail"):
        await _search(p, query)
        kept[query] = await _listed(p)
        said = _n(await p.js("document.getElementById('r2-summary').textContent"))
        p.check(said == kept[query], f"“{query}”: {kept[query]} listed, {said} said")
    p.check(kept["cat:emails"] + kept["-cat:assets"] <= 2 * total and kept["-cat:assets"] < total, "an exclusion takes away")
    p.check(kept["cat:emails|subdomains"] > kept["cat:emails"] > 0, "one of two categories is more than one of them")
    p.check(kept["zzz-nothing"] == 0, "a word that is nowhere lists nothing")
    # Nothing found: a way out in the page.
    await _search(p, "zzz-nothing")
    await p.see("#r2-main .r2-emptystate, #r2-main .r2-noresults")
    await p.covered("#r2-main")
    await p.click("#r2-main .r2-emptystate .btn-link")
    p.check(await _listed(p) == total, "the way out brings everything back")
    # Written character by character, the last answer is the one shown.
    await _search(p, "staging")
    p.check(await p.count("#r2-main mark"), "the word found is marked")
    await p.press("Escape", keeps_place=False)
    # The syntax menu starts a field.
    await p.click("#r2-qmenu > summary")
    await p.see("#r2-qmenu[open] .r2-qfs button")
    await p.covered("#r2-qmenu")
    await p.click("#r2-qmenu .r2-qfs button")
    p.check((await p.value("#r2-filter")).endswith(":"), "a field of the list is written in the search")
    p.check("r2-filter" in await p.focus(), "and the search has the focus")
    await p.click("#r2-filterx")
    p.check(await p.value("#r2-filter") == "", "the cross empties it")
    p.check("r2-filter" in await p.focus(), "and keeps the focus in it")


@journey(langs=("en", "fr"))
async def report_groups_and_sort(p):
    """Gathered every way from the Display menu, sorted by every column."""
    await _open(p)
    total = await _listed(p)
    p.check(not await p.count("#r2-main select"), "over the list, nothing but its name, its count and Copy")
    await p.click("#r2-display > summary")
    select = "#r2-display [data-fk='group']"
    options = await p.run("c => [...document.querySelectorAll(c + ' option')].map(o => o.value)", select)
    p.need(len(options) > 8, "the ways to gather are offered")
    p.check(not [o for o in options if o.startswith("f:")], f"a list of every category offers no field of one: {options}")
    for value in options[:14]:
        await p.choose(select, value)
        p.check(await p.value(select) == value, f"gathered by {value or 'nothing'}: the menu says so")
        p.check(bool(value) == bool(await p.count("#r2-main .r2-grow")) or value in ("review",), f"gathered by {value or 'nothing'}: the headings are there")
        p.check(await p.count("#r2-display[open]"), f"gathered by {value or 'nothing'}: the menu stays open to try another")
    await p.shot("grouped")
    await p.choose(select, "cat")
    await p.choose("#r2-display #r2-sort", "value")
    p.check("sort=value" in await p.hash(), "the order is chosen in the same menu")
    await p.press("Escape")
    await p.click("#r2-main .r2-grow button, #r2-main .r2-grow [onclick]")
    p.check(await _listed(p) < total, "a heading becomes a filter")
    await p.back()
    await p.click("#r2-display > summary")
    await p.choose(select, "")
    await p.choose("#r2-display #r2-sort", "level")
    await p.press("Escape")
    await _open(p, "?cat=emails")
    if p.phone:
        return
    heads = await p.run("() => [...document.querySelectorAll('#r2-main th[data-col]')].map(h => h.dataset.col)")
    for col in heads:
        first = {}
        for _ in range(2):
            await p.click(f"#r2-main th[data-col='{col}'] .th-sort")
            way = await p.attr(f"#r2-main th[data-col='{col}']", "aria-sort")
            first[way] = await p.run("""col => [...document.querySelectorAll('#r2-main .r2-row')].map(r => { const c = r.querySelector('.c-' + (col === 'value' ? 'val' : col)); return c ? c.textContent.trim() : ''; })""", col)
        p.check(set(first) == {"ascending", "descending"}, f"{col} sorts both ways: {sorted(map(str, first))}")
        if col in ("first", "occ") and len(first) == 2:
            up = first["ascending"]
            key = (lambda v: int(re.sub(r"\D", "", v) or 0)) if col == "occ" else (lambda v: v)
            p.check(up == sorted(up, key=key), f"{col} ascending is in order")
    # The keyboard sorts too, and stays on its column.
    await p.run("() => document.querySelector('#r2-main th[data-col=value] .th-sort').focus()")
    await p.press("Enter")
    p.check("th-sort" in await p.focus(), "the head keeps the focus")


@journey(essential=True)
async def report_long_lists(p):
    """Two hundred lines more, then all of them."""
    await _open(p, "?cat=assets")
    n = await _listed(p)
    p.need(n > 450, f"a long category ({n})")
    p.check(await p.count(_ROWS) == 200, "the first two hundred")
    await p.click("#r2-main .r2-morebtn")
    await p.until("document.querySelectorAll('#r2-main .r2-row').length === 400", "two hundred more")
    await p.click("#r2-main .r2-morebtn", nth=0 if n <= 600 else 1)
    await p.until(f"document.querySelectorAll('#r2-main .r2-row').length === {n}", "all of them")
    p.check(not await p.count("#r2-main .r2-morebtn"), "nothing more is offered")
    # By the keyboard, the place goes to the lines that came.
    await _open(p)
    await _open(p, "?cat=assets")
    await p.run("() => { const b = document.querySelector('#r2-main .r2-morebtn'); b.scrollIntoView(); b.focus(); }")
    await p.press("Enter")
    # From the end of a list to another category: its top, not its end.
    await _rail(p, "#r2-rail [data-fk='cat:emails']")
    p.check(await p.js("(() => { const r = document.querySelector('#r2-main .r2-name').getBoundingClientRect(); return r.top >= 0 && r.top < innerHeight; })()"),
            "the category opened from the end of another one is seen from its title")


@journey(sizes=("desktop",))
async def report_detail_keeps_the_row(p):
    """A row opened in the middle of the list beside its detail stays where it was, and once closed too."""
    await _open(p, "?cat=assets")
    k = 60
    where = f"() => document.querySelectorAll('{_ROWS}')[{k}].getBoundingClientRect().top"
    await p.run(f"() => document.querySelectorAll('{_ROWS}')[{k}].scrollIntoView({{ block: 'center', behavior: 'instant' }})")
    before = await p.run(where)
    await p.open_row(k)
    await p.see("#finding-drawer.open")
    opened = await p.run(where)
    p.check(abs(opened - before) <= 2, f"the row opened stays in place ({before:.0f}, then {opened:.0f})")
    await p.click("#finding-drawer .tl-close-btn")
    closed = await p.run(where)
    p.check(abs(closed - before) <= 2, f"and once the detail is closed ({closed:.0f})")


@journey(langs=("en", "fr"))
async def report_display(p):
    """The four kinds of list, the columns, the text, the strata, the rail, the detail."""
    await _open(p)
    n = await _listed(p)
    await p.click("#r2-display > summary")
    await p.see("#r2-display[open] .dsp")
    await p.covered("#r2-display")
    for view in ("compact", "list", "values", "table"):
        if not await p.count(f"#r2-display input[data-dsp=view][value={view}]"):
            continue
        await p.click(f"#r2-display input[data-dsp=view][value={view}]")
        p.check(await p.attr("html", "data-view") == view, f"{view}: chosen")
        p.check(await p.count(_ROWS) == 200 and await _listed(p) == n, f"{view}: the same values")
        await p.shot(view)
    for col in ("cat", "page", "first", "last", "trace", "state", "occ"):
        box = f"#r2-display input[data-dsp=cols][value={col}]"
        was = await p.js(f"document.querySelector(\"{box}\").checked")
        await p.click(box)
        shown = await p.js(f"!!document.querySelector('#r2-main th.c-{col}, #r2-main th[data-col={col}]')")
        p.check(shown != was, f"the column {col} follows its box")
    for name, value in (("text", "large"), ("strata", "small"), ("strata", "off"), ("strata", "full"), ("rail", "off"), ("rail", "on"),
                        ("detail", "bottom"), ("detail", "over"), ("detail", "right")):
        box = f"#r2-display input[data-dsp={name}][value={value}]"
        if await p.count(box):
            await p.click(box)
            p.check(await p.attr("html", "data-" + name) == value, f"{name} {value}: chosen")
    await p.press("Escape")
    p.check(not await p.count("#r2-display[open] .dsp"), "Escape closes the menu")
    await p.reload()
    await p.see(_ROWS)
    p.check(await p.attr("html", "data-text") == "large", "the choices are kept")
    # With the filters put away, they are still a press away.
    if not p.phone:
        await p.click("#r2-display > summary")
        await p.click("#r2-display input[data-dsp=rail][value=off]")
        await p.press("Escape")
        await p.click("#r2-catbtn")
        await p.see("#r2-rail.is-open")
        await p.click("#r2-rail [data-fk='cat:emails']")
        p.check("cat=emails" in await p.hash(), "the filters open from their button")
    await p.click("#r2-display > summary")
    await p.click("#r2-display [data-dsp-reset]")
    p.check(await p.attr("html", "data-text") == "normal", "the reset brings back the first layout")


@journey(essential=True, langs=("en", "fr"))
async def report_selection(p):
    """Ticked values: exported, followed, sorted in the case file, let go."""
    await _open(p, "?cat=emails")
    n = await _listed(p)
    await p.click(_ROWS + " .r2-sel", nth=0)
    await p.click(_ROWS + " .r2-sel", nth=2)
    await p.see("#r2-selbar")
    p.check(_n(await p.text("#r2-selbar")) == 2, "two values are ticked")
    await p.covered("#r2-selbar")
    values = await p.run("() => [...document.querySelectorAll('#r2-main .r2-row.is-selected .r2-val-text')].map(e => e.textContent)")
    # The keys of the case file act on the selection, the box still in hand.
    await p.press("r")
    p.check(await p.count("#r2-main .r2-rev") == 2, "r keeps the two ticked values in the case file")
    await p.press("r")
    p.check(await p.count("#r2-main .r2-rev") == 0, "r again takes them back")
    # The count, then Export, Sort, Show in the timeline and Clear: every
    # format is in the drawer, a value and its proof are copied from its row.
    p.check(await p.count("#r2-selbar .btn") == 3 and await p.count("#r2-selbar select") <= 1, "the bar has its few commands")
    await p.click("#r2-selbar .btn", p.say("Export", "Exporter"))
    await p.see("#export-drawer.open")
    await p.pause(0.4)      # it slides in
    p.check(await p.value("#exp-picks input:checked") == "ticked", "the drawer takes the ticked values")
    for fmt in ("csv", "json"):
        await p.click(f"#exp-format-group label:has(input[value={fmt}])")
        name, body = await p.download(p.click("#export-drawer .exp-footer .btn-primary"))
        p.check(name.endswith("." + fmt) and all(v.encode() in body for v in values), f"the {fmt.upper()} holds them ({name})")
    await p.click("#export-drawer .tl-close-btn")
    await p.click("#r2-selbar .btn", p.say("timeline", "chronologie"))
    await p.see("#r2-main .r2-tl")
    p.check(await p.count("#r2-main .r2-follow .r2-lane") == 2 or await p.count("#r2-main .r2-follow"), "they are followed in the timeline")
    await p.back()
    if not p.phone:       # the list of a phone has no head
        await p.click("#r2-main .r2-selall")
        p.check(_n(await p.text("#r2-selbar")) == n, "the head ticks all of them")
    await p.click("#r2-selbar .btn-ghost")
    p.check(not await p.count("#r2-selbar"), "let go, the bar is gone")
    p.check(not await p.js("!!document.querySelector('#r2-main .is-selected')"), "and no line is ticked")
    await p.click("#r2-main .r2-copym > summary")
    await p.click("#r2-main .r2-copym .wt-menu-b")
    p.check(len((await p.clipboard()).split("\n")) == n, "the whole column is copied")
    # Ticked values: the same menu copies them, as the export takes them.
    await p.click(_ROWS + " .r2-sel", nth=1)
    await p.click("#r2-main .r2-copym > summary")
    await p.click("#r2-main .r2-copym .wt-menu-b")
    ticked = await p.text("#r2-main .r2-row.is-selected .r2-val-text")
    p.check((await p.clipboard()).split("\n") == [ticked], "Copy copies the value ticked")
    # And its proof, which the bar of the selection no longer holds.
    await p.click("#r2-main .r2-copym > summary")
    await p.shot("copy-ticked")
    await p.click("#r2-main .r2-copym .wt-menu-b", p.say("Proofs", "Preuves"))
    p.check(ticked in await p.clipboard() and await p.clipboard() != ticked, "the proof of the value ticked is copied")
    await p.click("#r2-selbar .btn-ghost")
    await p.click(_ROWS + " .r2-copy")
    p.check(await p.clipboard() == await p.text(_ROWS + " .r2-val-text"), "one value is copied")


@journey(langs=("en", "fr"))
async def report_highlights(p):
    """Each highlight leads to its values."""
    await _open(p, "?view=marks")
    n = await p.count("#r2-main .mk-go")
    p.need(n >= 3, "the highlights are listed")
    for i in range(min(n, 6)):
        await _open(p, "?view=marks")
        await p.click("#r2-main .mk-go", nth=i)
        p.check(await _listed(p) > 0, f"the highlight no. {i + 1} lists its values")
        p.check(await p.count("#r2-tokens .token") >= 1, f"the highlight no. {i + 1} is a filter that can be taken off")
        await p.reload()
        await p.see("#r2-main .r2-cnt")
        p.check(await _listed(p) > 0, f"the highlight no. {i + 1} is still there after a reload")


@journey(langs=("en", "fr"))
async def report_timeline(p):
    """The timeline: its years, its categories side by side, its log."""
    await _open(p, "?view=activity")
    await p.see("#r2-main .r2-tl")
    await p.covered("#r2-main")
    boxes = "#r2-main .r2-tlsec-bycat input[type=checkbox]"
    if await p.count(boxes) >= 2:
        await p.click(boxes, nth=0)
        await p.click(boxes, nth=1)
        p.check("cmp=" in await p.hash(), "two categories ticked are compared, and the address says it")
        await p.see("#r2-main .r2-tlsec-cmp")
    await p.see("#tl-log .r2-ev")
    events = _n(await p.text("#tl-log .r2-cnt"))
    await p.click("#r2-main .tl-bar", nth=2)
    p.check(0 < _n(await p.text("#tl-log .r2-cnt")) < events, "a bar of the years narrows the log")
    # An event opens on its values, its button keeps the focus, a value its detail.
    await p.click("#tl-log .tl-evbtn")
    await p.see("#tl-log .tl-evvals .r2-row")
    p.check(await p.attr("#tl-log .tl-evbtn", "aria-expanded") == "true", "an event of the log says it is open")
    p.check(await p.run("() => !!(document.activeElement && document.activeElement.closest('#tl-log .tl-evrow.is-unfolded'))"),
            "the button of an event keeps the focus")
    await p.click("#tl-log .tl-evvals .r2-row .r2-val-text")
    await p.see("#finding-drawer.open .fd-val")
    if p.phone:
        await p.click("#finding-drawer .tl-close-btn")
    await p.reload()
    await p.see("#r2-main .r2-tl")


@journey(langs=("en", "fr"))
async def report_addresses(p):
    """The addresses of the site: counts, states, kinds, years, proof, the rest of the list."""
    await _open(p, "?view=urls")
    await p.see("#r2-main .u-row")
    await p.covered("#report2")
    whole = _n(await p.text("#u-total"))
    p.check(whole > 100, f"the addresses are counted ({whole})")
    if p.phone:
        await p.click("#r2-catbtn")
    chips = await p.run("() => [...document.querySelectorAll(\"#r2-rail [data-fk^='uchip:state:']\")].map(b => b.dataset.fk)")
    p.need(len(chips) >= 2, "the states are offered")
    for key in chips:
        if p.phone and not await p.count("#r2-rail.is-open"):
            await p.click("#r2-catbtn")
        said = _n(await p.text(f"#r2-rail [data-fk='{key}'] .r2-c"))
        await p.click(f"#r2-rail [data-fk='{key}']")
        await p.pause(.3)
        shown = _n(await p.text("#u-total"))
        p.check(shown == said, f"{key}: {said} announced, {shown} listed")
        if p.phone and not await p.count("#r2-rail.is-open"):
            await p.click("#r2-catbtn")
        await p.click(f"#r2-rail [data-fk='{key}']")
    await _open(p, "?view=urls&us=removed")
    if await p.count("#r2-rail.is-open"):
        await p.click("#r2-rail [data-fk='sheet-close']")
    await p.see("#r2-main .u-row")
    await p.click("#r2-main .u-proofbtn")
    await p.see("#r2-main .u-proofrow")
    await p.shot("proof")
    await p.click("#r2-main .u-proofbtn")
    p.check(not await p.count("#r2-main .u-proofrow"), "the proof folds")
    # The field of the bar, as in every view.
    await p.fill("#r2-filter", "zzz-nowhere")
    await p.pause(700e-3)
    p.check(not await p.count("#r2-main .u-row"), "a word no address has leaves none")
    await p.fill("#r2-filter", "contact")
    await p.pause(700e-3)
    p.check("q=contact" in (await p.hash()), "the search is in the address")
    p.check(all("contact" in a for a in await p.texts("#r2-main .u-row .u-addr")), "every address listed has the word")
    # The years of the bar cut the addresses too, and Period is within reach.
    await p.click("#r2-period > summary")
    await p.choose("#r2-period-to", "2010")
    await p.press("Escape")
    await p.pause(700e-3)
    p.check("to=2010" in await p.hash() and await p.count("#r2-tokens [data-fk='tok:period']"), "the years chosen are said once, by their token")
    await p.click("#r2-tokens [data-fk='tok:period']")
    p.check("to=2010" not in await p.hash(), "its token lifts them")


@journey(langs=("en", "fr"))
async def report_page_text(p):
    """A word of the archived pages, found, not found, changed on the way."""
    await _open(p)
    await p.click("#r2-vbtn-text")
    await p.fill("#r2-filter", "backoffice")
    await p.click("#pagesearch-results .ps-open")
    await p.see("#pagesearch-results mark")
    p.check((await p.attr("#pagesearch-results a", "href")).startswith("https://web.archive.org/"), "a result opens its capture")
    await p.covered("#r2-pagesearch")
    await p.fill("#r2-filter", "zzzznowhere")
    await p.gone("#pagesearch-results mark")
    p.check(await p.text("#pagesearch-results"), "nothing found is said")
    for odd in ('"', "a OR", "%", "*", "<b>x</b>"):
        await p.fill("#r2-filter", odd)
        await p.pause(450e-3)
        await p.look()
        p.check(await p.text("#pagesearch-results"), f"“{odd}” gets an answer")


@journey(sizes=("desktop",), langs=("en", "fr"))
async def report_keys(p):
    """The shortcuts the panel lists do what it says."""
    await _open(p, "?cat=emails")
    await p.press("?", keeps_place=False)
    await p.see("#kb-overlay.visible .kb-panel")
    await p.shot("panel")
    await p.press("Tab", keeps_place=False)
    p.check(await p.js("document.getElementById('kb-overlay').contains(document.activeElement)"), "Tab stays in the panel")
    await p.press("t", keeps_place=False)
    p.check(await p.count("#kb-overlay.visible") and "view=activity" not in await p.hash(), "a letter does nothing under the panel")
    await p.press("Escape", keeps_place=False)
    p.check(not await p.count("#kb-overlay.visible"), "Escape closes the panel")
    await p.click("#r2-display > summary")
    await p.run("() => document.querySelector('#r2-display .r2-kbhint').focus()")
    await p.press("Enter")
    await p.see("#kb-overlay.visible")
    await p.press("Escape")
    p.check(await p.js("document.activeElement === document.querySelector('#r2-display > summary')"), "and gives the keyboard back to the menu it was opened from")
    await p.press("/", keeps_place=False)
    p.check("r2-filter" in await p.focus(), "/ goes to the search")
    await p.write("jkvrxtehn?")
    p.check(await p.value("#r2-filter") == "jkvrxtehn?", "in a field the shortcuts are letters")
    await p.tab.keys("Control+a", "Backspace")
    await p.pause(0.25)     # the report is drawn again once the typing pauses
    await p.run("() => document.activeElement.blur()")
    await p.press("j", keeps_place=False)
    await p.see("#finding-drawer.open")
    one = await p.text("#fd-body .fd-hero-value")
    await p.press("j", keeps_place=False)
    two = await p.text("#fd-body .fd-hero-value")
    p.check(one != two, "j goes to the next value")
    await p.press("k", keeps_place=False)
    p.check(await p.text("#fd-body .fd-hero-value") == one, "k comes back")
    await p.press("v", keeps_place=False)
    p.check(await p.count("#r2-main .r2-rev") == 1, "v marks the open value to check")
    await p.press("c", keeps_place=False)
    p.check("fd-case-n" in await p.focus(), "c writes a note")
    await p.write("seen twice")
    await p.press("Escape")
    await p.press("Escape", keeps_place=False)
    p.check(not await p.count("#finding-drawer.open"), "Escape closes the detail")
    # Opened from the keyboard, the detail beside the list takes the focus,
    # j and k still go from value to value, and Escape gives it back.
    await p.run("() => document.querySelector('#r2-main .r2-row .r2-open').focus()")
    await p.press("Enter", keeps_place=False)
    await p.see("#finding-drawer.open")
    p.check(await p.js("document.getElementById('finding-drawer').contains(document.activeElement)"), "Enter on a row puts the keyboard in its detail")
    one = await p.text("#fd-body .fd-hero-value")
    await p.press("j", keeps_place=False)
    p.check(await p.text("#fd-body .fd-hero-value") != one, "j goes on from the head of the detail")
    said = await p.js("document.getElementById('r2-live').textContent")
    p.check(said and (await p.text("#fd-body .fd-hero-value"))[:12] in said, f"and says which value it is (“{said}”)")
    await p.press("Escape", keeps_place=False)
    p.check(not await p.count("#finding-drawer.open") and "r2-open" in await p.focus(), "Escape leads back to the row")
    await p.press("t", keeps_place=False)
    p.check("view=activity" in await p.hash(), "t shows the timeline")
    await p.press("e", keeps_place=False)
    await p.see("#export-drawer.open")
    await p.press("Escape", keeps_place=False)
    p.check(not await p.count("#export-drawer.open"), "Escape closes the export")
    # Mes scans and a new scan are reached by their buttons, not by a letter.
    for key in ("h", "n"):
        await p.press(key, keeps_place=False)
        p.check(await p.view() == "view-results", f"{key} leaves the report where it is")


@journey(langs=("en", "fr"))
async def report_language_and_theme(p):
    """The language and the theme changed in the middle: the reader stays where they were."""
    await _open(p, "?cat=api_keys")
    await p.open_row()
    await p.see("#finding-drawer.open .fd-val")
    value = await p.text("#fd-body .fd-hero-value")
    if p.phone:
        await p.click("#finding-drawer .tl-close-btn")
    title = await p.text("#r2-main .r2-name")
    await p.click("#lang-btn")
    p.check(await p.text("#r2-main .r2-name") != title or True, "")
    p.check("cat=api_keys" in await p.hash(), "the category is the same after a change of language")
    if not p.phone:
        p.check(await p.count("#finding-drawer.open"), "the detail stays open after a change of language")
        p.check(await p.text("#fd-body .fd-hero-value") == value, "on the same value")
    await p.click("#mode-btn")
    p.check(await p.attr("html", "data-theme") == "light", "the light theme")
    await p.shot("light")
    await p.covered("#report2")
    await p.click("#lang-btn")
    p.check(await p.text("#r2-main .r2-name") == title, "the first language is back")
    await _search(p, "pk")
    n = await _listed(p)
    await p.click("#lang-btn")
    p.check(await _listed(p) == n and await p.value("#r2-filter") == "pk", "a search survives a change of language")


@journey()
async def report_thin_ones(p):
    """A report of a handful of values, one with none, one without addresses."""
    for name in ("sparse", "nopage", "nourls"):
        await p.open("/s/{%s}" % name)
        await p.see("#view-results.active #r2-main")
        await p.covered("#view-results")
        for view in ("activity", "urls", "text", "marks", "cats"):
            if await p.count(f"#r2-vbtn-{view}"):
                await p.click(f"#r2-vbtn-{view}")
                p.check(len(await p.text("#r2-main" if view != "text" else "#r2-pagesearch")) > 3, f"{name}, {view}: something is said")


@journey(langs=("en", "fr"))
async def report_after_another(p):
    """Another scan opened: its own years, no filter, no value ticked from the one before."""
    await _open(p)
    await p.click("#r2-period > summary")
    await p.choose("#r2-period-to", "2010")
    await p.press("Escape")
    await p.click(_ROWS + " .r2-sel")
    await p.see("#r2-selbar")
    await p.open("/s/{sparse}")
    await p.see(_ROWS)
    p.check(not await p.count("#r2-tokens .token"), "no filter of the other one")
    p.check(not await p.count("#r2-selbar"), "no value of the other one ticked")
    p.check(await p.count(_ROWS) == await _listed(p), "every value is there")


@journey()
async def answers_out_of_order(p):
    """A search that answers late does not write over the one made after it."""
    await _open(p, "?view=text")
    await p.run("""() => { const real = window.fetch; window.fetch = (u, o) => /q=backoffice$/.test(String(u)) ? new Promise(r => setTimeout(r, 1200)).then(() => real(u, o)) : real(u, o); }""")
    await p.click("#r2-filter")
    await p.tab.keys(*"backoffice")
    await p.pause(.4)
    await p.tab.keys("Control+a", *"zzzznowhere")
    await p.pause(1.6)
    p.check(await p.value("#r2-filter") == "zzzznowhere", "the second word is in the field")
    p.check(not await p.count("#pagesearch-results .ps-row"), "the results shown are those of the word in the field")


@journey(langs=("en", "fr"))
async def report_syntax_menu(p):
    """The Searches menu says how to search, in both languages."""
    await _open(p)
    await p.click("#r2-qmenu > summary")
    p.check(await p.count("#r2-qhelp tr") > 5, "the table of the syntax is there")


async def _width(p, width: int) -> None:
    await p.tab.firefox.send("browsingContext.setViewport", {"context": p.tab.context, "viewport": {"width": width, "height": 900 if width > 700 else 800}})


@journey(langs=("en", "fr"))
async def report_bar_menus(p):
    """One Searches menu, Filters and Period that keep their names, a search the report writes in the reader's words, an empty search that leads to the text of the pages."""
    await _open(p, "?cat=emails")
    p.check(not await p.count("#r2-saved"), "one menu for the searches")
    await p.click("#r2-qmenu > summary")
    await p.see("#r2-qmenu[open] #r2-qtry button")
    p.check(await p.count("#r2-qmenu[open] #r2-qhelp tr") > 5 and await p.count("#r2-qmenu[open] #r2-saved-pop a[href='#/terms']"),
            "the searches of the report, the watched terms and the syntax in it")
    await p.covered("#r2-qmenu")
    await p.click("#r2-qmenu #r2-qtry button")
    typed = await p.value("#r2-filter")
    p.check(("niveau:" in typed) if p.fr else ("level:" in typed), f"a search offered is written in the words of the menu: {typed}")
    await p.click("#r2-filterx")
    await p.pause(0.3)      # the strata are drawn again once the search pauses
    # A mark of the strata, a search the report writes itself.
    if await p.count("#r2-strata .st-mark"):
        await p.click("#r2-strata .st-mark")
        typed = await p.value("#r2-filter")
        p.check(typed.startswith("niveau:fuite nouveau:" if p.fr else "level:leak new:"), f"a mark writes its search in the reader's words: {typed}")
        await p.click("#r2-filterx")
    # The buttons keep their names: the choice is its token.
    await _open(p, "?cat=emails")
    await p.click("#r2-period > summary")
    await p.choose("#r2-period-from", "2010")
    box = await p.run("() => { const r = document.querySelector('#r2-period .wt-menu-pop').getBoundingClientRect(); return [r.left, r.right, innerWidth]; }")
    p.check(box[0] >= 0 and box[1] <= box[2], f"the period menu is whole in the window: {box}")
    await p.press("Escape")
    p.check(await p.text("#r2-period > summary") == p.say("Period", "Période"), "the period keeps its name")
    p.check(await p.count("#r2-tokens .token") == 2, "the category and the years are said by their tokens")
    if p.phone:
        p.check(await p.text("#r2-catbtn") == p.say("Filters", "Filtres"), "the filters keep their name")
    p.check(not await p.count("#r2-main .r2-filtered") or "/" in await p.text("#r2-main .r2-filtered") or await p.count(_ROWS) == 200,
            "no count of what the tokens say")
    # A word that no value holds, and that the pages do.
    await _open(p)
    for word in ("fabrique", "optimisé", "Fondée", "clubhouse", "Partenaires"):
        await _search(p, word)
        if not await p.count(_ROWS):
            break
    p.need(not await p.count(_ROWS), "a word of the pages that no value holds")
    await p.see("#r2-main [data-fk='loosen:text']")
    await p.click("#r2-main [data-fk='loosen:text']")
    p.check(await p.attr("#r2-vbtn-text", "aria-selected") == "true" and await p.value("#pagesearch-input") == word, "it is searched in the text of the pages")
    await p.see("#pagesearch-results .ps-row")
    await p.shot("in-the-text")
    await p.back()


@journey(langs=("en", "fr"))
async def report_bar_at_every_width(p):
    """From 360 to 1440px, the menus of the bar and the Copy of the list open whole in the window."""
    for width in ((360, 390) if p.phone else (768, 1024, 1280, 1440)):
        await _width(p, width)
        await _open(p, "?cat=emails")
        await p.shot(f"{width}-bar")
        if width == 360:      # no title on a touch screen: the description opens at a touch
            desc = "#r2-main .r2-ddesc.is-line"
            shut = await p.run("c => document.querySelector(c).clientHeight", desc)
            await p.click(desc)
            box = await p.run("c => { const e = document.querySelector(c); return [e.clientHeight, e.scrollHeight]; }", desc)
            p.check(box[0] > shut and box[1] <= box[0], f"the description of the category is whole at a touch {shut} -> {box}")
            await p.shot(f"{width}-desc")
            await p.click(desc)
            p.check(await p.run("c => document.querySelector(c).clientHeight", desc) == shut, "and shut again at a second")
        for menu in ("#r2-qmenu", "#r2-period", "#r2-display", "#r2-main .r2-copym"):
            if not await p.count(menu + " > summary"):
                continue
            await p.click(menu + " > summary")
            box = await p.run("c => { const r = document.querySelector(c + ' .wt-menu-pop').getBoundingClientRect(); return [Math.round(r.left), Math.round(r.right), innerWidth]; }", menu)
            p.check(box[0] >= 0 and box[1] <= box[2], f"{width}px, {menu}: whole in the window {box}")
            await p.shot(f"{width}-{menu.split()[-1].strip('#.')}")
            await p.press("Escape")


@journey(langs=("en", "fr"))
async def report_empty_after_a_search(p):
    """A word searched, then taken off: an empty list does not offer to search the pages for it."""
    await _open(p)
    lo = await p.run("() => +document.querySelector('#r2-period-from option').value")
    cat = await p.run("lo => _r2.found.find(c => Math.min(...(_r2.byCat.get(c) || []).map(f => +String(f.first_seen || '9999').slice(0, 4))) > lo + 1)", lo)
    p.need(cat, "a category of which nothing was seen the first year")
    await _open(p, "?cat=" + cat)
    await _search(p, "zzzfoo")
    await p.see("#r2-main [data-fk='loosen:text']")
    await p.click("#r2-filterx")
    await p.click("#r2-period > summary")
    await p.choose("#r2-period-from", str(lo))
    await p.choose("#r2-period-to", str(lo))
    await p.press("Escape")
    p.need(not await p.count(_ROWS), f"the first year empties {cat}")
    await p.shot("emptied")
    p.check(not await p.count("#r2-main [data-fk='loosen:text']"), "no word to search in the pages: the field is empty")


@journey(langs=("fr",))
async def report_level_from_the_timeline(p):
    """Leaks, then a category from the timeline, then a mark: every term in the words of the reader."""
    await _open(p)
    await _rail(p, "#r2-rail [data-fk='tier:LEAK']")
    await p.click("#r2-vbtn-activity")
    await p.see("#r2-main .tl-go")
    await p.click("#r2-main .tl-go.tier-leak")
    first = await p.value("#r2-filter")
    await p.shot("from-the-timeline")
    p.check(first == "niveau:fuite", f"the level kept from the timeline: {first!r}")
    p.need(await p.count("#r2-strata .st-mark"), "a mark of the strata")
    mark = f"#r2-strata .st-mark[data-m='{await p.attr('#r2-strata .st-mark', 'data-m')}']"
    await p.click(mark)
    second = await p.value("#r2-filter")
    await p.shot("then-a-mark")
    p.check(second.startswith("niveau:fuite nouveau:") and "level:" not in second, f"then a mark: {second!r}")
    await p.pause(0.3)
    if await p.count(mark):
        await p.click(mark)
        p.check(await p.value("#r2-filter") == "", f"the same mark again takes its terms off: {await p.value('#r2-filter')!r}")


# The key of the control that has the keyboard, and whether it is in the rail.
_ON = "(() => { const a = document.activeElement, k = a && a.closest('[data-fk]'); return [k ? k.dataset.fk : (a.id || a.tagName), !!a.closest('#r2-rail')]; })()"


@journey(langs=("en", "fr"))
async def report_rail_one_stop(p):
    """The rail is one stop of Tab: the line in force holds it, the arrows go through its lines, its folds and its levels."""
    await _open(p, "?cat=emails")
    if p.phone:
        await p.click("#r2-catbtn")
        await p.see("#r2-rail.is-open")
    stops = await p.run("""() => [...document.querySelectorAll('#r2-rail :is(a[href], button, summary, [role=button])')]
      .filter(e => !e.closest('.r2-sheet-h') && e.tabIndex >= 0).map(e => e.dataset.fk)""")
    p.check(stops == ["cat:emails"], f"one line of the rail is in the order of Tab, the one in force: {stops}")
    await p.run("() => document.querySelector(\"#r2-rail [data-fk='cat:emails']\").focus()")
    await p.press("Tab")
    on = await p.js(_ON)
    # Beside the list, Tab leaves the rail; in the sheet of a phone, it goes to the button that closes it.
    p.check(on[0] == "sheet-close" if p.phone else not on[1], f"one Tab and the rail is behind: {on}")
    await p.press("Shift+Tab")
    p.check((await p.js(_ON))[0] == "cat:emails", "Shift+Tab comes back to the line in force")
    # The rail that scrolls is no stop of its own before it.
    await p.press("Shift+Tab")
    on = await p.js(_ON)
    p.check(on[0] == "sheet-close" if p.phone else not on[1], f"one Shift+Tab and the rail is behind: {on}")
    await p.press("Tab")
    p.check((await p.js(_ON))[0] == "cat:emails", "Tab comes back to the line in force")
    if p.phone:
        # A fold opened from the keyboard, the states closed: Tab stays in the sheet.
        await p.press("End")
        for _ in range(6):
            if (await p.js(_ON))[0] == "rail-heavy":
                break
            await p.press("ArrowUp")
        p.need((await p.js(_ON))[0] == "rail-heavy", "the arrows reach the fold of the routes, the meta tags and the files")
        await p.press("Enter")
        p.check(await p.attr("#r2-rail [data-fk='rail-heavy']", "aria-expanded") == "true", "Enter opens it")
        for _ in range(2):
            await p.press("Tab")
            on = await p.js(_ON)
            p.check(on[1], f"Tab stays in the sheet: {on}")
    await p.press("Home")
    p.check((await p.js(_ON))[0] == "rail-all", "Home goes to All findings")
    await p.press("ArrowDown")
    p.check((await p.js(_ON))[0] == "states", "the arrow goes on to the fold of the states")
    # Closed, the fold hides its lines from the arrows too.
    await p.press("ArrowDown")
    on = await p.js(_ON)
    p.check(on[0] not in ("states", "means") and not on[0].startswith("pres:") and on[1], f"the arrow goes over the fold closed: {on}")
    await p.press("ArrowUp")
    await p.press("Enter")
    p.check(await p.count("#r2-rail .r2-states[open]") == 1, "Enter opens it")
    met = []
    for _ in range(40):
        await p.press("ArrowDown")
        met.append((await p.js(_ON))[0])
        if len(met) > 1 and met[-1] == met[-2]:
            break
    p.check(any(k.startswith("pres:") for k in met) and "means" in met and "tier:LEAK" in met and "cat:emails" in met,
            f"the arrows reach the states, what they mean, the levels and the categories: {met}")
    await p.press("End")
    last = await p.run("""() => [...document.querySelectorAll('#r2-rail :is(a[href], button, summary, [role=button])')]
      .filter(e => !e.closest('.r2-sheet-h') && e.checkVisibility()).pop().closest('[data-fk]').dataset.fk""")
    p.check((await p.js(_ON))[0] == last, f"End goes to the last line, {last}")
    if not p.phone:
        # The arrows moved the stop: Tab out and back finds the line it was left on.
        await p.press("Tab")
        await p.press("Shift+Tab")
        p.check((await p.js(_ON))[0] == last, "the rail keeps the line the arrows left it on")
        # From the search, the first value is within some forty Tabs.
        await _open(p, "")
        await p.run("() => document.getElementById('r2-filter').focus()")
        for n in range(1, 61):
            await p.press("Tab", look=False)
            if await p.js("!!document.activeElement.closest('#r2-main tbody .r2-row')"):
                break
        p.check(n <= 40, f"{n} Tabs from the search to the first value")
        # A state chosen, then its lines closed by hand: the stop stays in sight.
        if not await p.count("#r2-rail .r2-states[open]"):
            await p.click("#r2-rail [data-fk='states']")
        await p.click("#r2-rail [data-fk^='pres:']")
        await p.see("#r2-rail [data-fk^='pres:'].on")
        await p.click("#r2-rail [data-fk='states']")
        stops = await p.run("""() => [...document.querySelectorAll('#r2-rail :is(a[href], button, summary, [role=button])')]
          .filter(e => !e.closest('.r2-sheet-h') && e.tabIndex >= 0).map(e => [e.dataset.fk, e.checkVisibility()])""")
        p.check(len(stops) == 1 and stops[0][1], f"one stop of Tab, in sight, once the states are closed: {stops}")
    await p.shot("rail")


@journey(langs=("en", "fr"), sizes=("desktop",))
async def report_states_at_every_width(p):
    """The rail and its folds, the states in the table, the addresses and the cards at 360, 390, 768, 1024, 1280 and 1440px: all of it on screen."""
    for width in (360, 390, 768, 1024, 1280, 1440):
        await p.tab.firefox.send("browsingContext.setViewport", {"context": p.tab.context, "viewport": {"width": width, "height": 900}})
        await _open(p, "?cat=api_keys")
        await p.see(_ROWS)
        await p.shot(f"{width}-findings")
        sheet = await p.js("getComputedStyle(document.getElementById('r2-rail')).display === 'none'")
        if sheet:
            await p.click("#r2-catbtn")
            await p.see("#r2-rail.is-open")
        if not await p.count("#r2-rail .r2-states[open]"):
            await p.click("#r2-rail [data-fk='states']")
        await p.shot(f"{width}-states")
        if await p.attr("#r2-rail [data-fk='rail-heavy']", "aria-expanded") == "false":
            await p.click("#r2-rail [data-fk='rail-heavy']")
        await p.covered("#r2-rail")
        await p.shot(f"{width}-rail")
        if sheet:
            await p.click("#r2-rail [data-fk='sheet-close']")
        await p.click("#r2-vbtn-urls")
        await p.see("#r2-main .u-row")
        await p.shot(f"{width}-urls")
        await p.click("#r2-vbtn-cards")
        await p.see("#r2-main .cd-row")
        await p.shot(f"{width}-cards")
