"""The other pages: history, comparison, settings, appearance, first run."""
import json

from bench import journey


@journey(essential=True, state="live", own=True, langs=("en", "fr"))
async def history(p):
    """My scans: opened, filtered, deleted, by the mouse and by the keyboard."""
    await p.open("/history")
    await p.see("#my-scans .hist-row")
    n = await p.count("#my-scans .hist-row")
    p.need(n >= 8, f"the scans are listed ({n})")
    await p.covered("#view-history")
    await p.shot("list")
    await p.fill("#ms-q", "acme")
    await p.pause(400e-3)
    p.check(0 < await p.count("#my-scans .hist-row") < n, "the filter keeps the scans of the domain")
    await p.fill("#ms-q", "zzz")
    await p.pause(400e-3)
    p.check(not await p.count("#my-scans .hist-row") and await p.count(".hist-none"), "a domain never scanned is said to have none")
    await p.reload()
    await p.see("#my-scans .hist-row")
    await p.click("#my-scans .hist-row .row-link", "acme-industries.example")
    await p.see("#view-results.active #r2-main")
    await p.back()
    await p.see("#my-scans .hist-row")
    # Delete: asked first, by the mouse, then by the keyboard.
    await p.click("#my-scans .myscans-del", nth=n - 1)
    await p.see(".myscans-del-yes")
    await p.click(".myscans-del-no")
    p.check(not await p.count(".myscans-del-yes"), "Keep keeps it")
    await p.run("() => [...document.querySelectorAll('#my-scans .myscans-del')].pop().focus()")
    await p.press("Enter")
    p.check("myscans-del-no" in await p.focus(), "the question puts the keyboard on the careful answer")
    await p.press("Enter")
    p.check("myscans-del" in await p.focus(), "Keep gives the keyboard back to the button")
    await p.press("Enter")
    await p.press("Shift+Tab")
    await p.press("Enter")
    await p.until(f"document.querySelectorAll('#my-scans .hist-row').length === {n - 1}", "one scan less")
    p.check(await p.focus(), "after a deletion the keyboard is still in the list")
    # A scan that waits is given up from here too.
    await p.click("#my-scans .hist-row .myscans-del", nth=0)
    await p.click(".myscans-del-yes")
    await p.until(f"document.querySelectorAll('#my-scans .hist-row').length === {n - 2}", "two scans less")


@journey(essential=True, langs=("en", "fr"))
async def compare(p):
    """Two scans of a domain, from the report, and back."""
    await p.open("/s/{report}")
    await p.see("#v2-compare-btn")
    await p.click("#v2-compare-btn")
    await p.click("#v2-compare-pop a")
    await p.see("#view-compare.active .cmp-scans")
    p.check(p.say("acme", "acme") in await p.js("document.title"), "the tab names the domain")
    await p.covered("#view-compare")
    await p.shot("two")
    title = await p.text("#view-compare h1")
    await p.click("#lang-btn")
    p.check(await p.text("#view-compare") and await p.view() == "view-compare", "the comparison stays when the language changes")
    await p.click("#lang-btn")
    p.check(await p.text("#view-compare h1") == title, "and comes back as it was")
    selects = await p.count("#view-compare select")
    for i in range(selects):
        options = await p.run("i => __bench.find('#view-compare select', null)[i] && [...__bench.find('#view-compare select', null)[i].options].map(o => o.value)", i)
        for value in options or []:
            await p.run("i => __bench.find('#view-compare select', null)[i].focus()", i)
            await p.run("([i, v]) => { const s = __bench.find('#view-compare select', null)[i]; s.value = v; s.dispatchEvent(new Event('change', { bubbles: true })); }", [i, value])
            await p.look()
    await p.back()
    await p.see("#view-results.active #r2-main")
    p.allow(r"HTTP (4\d\d): GET /api/s/.*/compare")
    for route in ("/compare/{report}/{report}", "/compare/{report}/{sparse}", "/compare/{report}/{missing}", "/compare/{report}/{expired}", "/compare/{report}/{failed}"):
        await p.open(route)
        await p.see(".cmp-err")
        p.check(len(await p.text(".cmp-err .cmp-note")) > 15, f"{route}: the reason is said")


@journey(own=True, langs=("en", "fr"))
async def settings(p):
    """The settings: one changed, one refused, one searched, all put back."""
    await p.open("/")
    await p.click("#settings-btn")
    await p.see("#config-groups .config-row")
    await p.covered("#view-config")
    row, other = "#config-groups .config-row[data-key='max_queue_total']", "#config-groups .config-row[data-key='scan_retention_days']"
    for css in (row, other):
        await p.run("c => { let d = document.querySelector(c).closest('details'); while (d) { d.open = true; d = d.parentElement.closest('details'); } }", css)
    before = await p.value(row + " input")
    await p.fill(row + " input", "97")
    await p.fill(other + " input", "21")
    p.check(await p.count(row + " .config-save") and await p.count(other + " .config-save"), "a changed line offers to be saved")
    await p.click(row + " .config-save")
    p.check(await p.value(row + " input") == "97" and not await p.count(row + " .config-save"), "the line is saved")
    p.check(await p.value(other + " input") == "21" and await p.count(other + " .config-save"), "the other one still waits")
    await p.click("#lang-btn")
    p.check(await p.value(other + " input") == "21" and await p.count(other + " .config-save"), "a change of language keeps what was typed")
    await p.click("#lang-btn")
    await p.fill(row + " input", "999999")
    p.check(not await p.count(row + " .config-save") and await p.text(row + " .config-err"), "a value out of bounds is refused, with the bounds")
    await p.fill(row + " input", "97")
    # Leaving with a line unsaved, then back.
    await p.reload()
    await p.see("#config-groups .config-row")
    p.check(await p.value(row + " input") == "97", "the saved value is still there after a reload")
    await p.run("c => { let d = document.querySelector(c).closest('details'); while (d) { d.open = true; d = d.parentElement.closest('details'); } }", row)
    await p.run("c => document.querySelector(c + ' .config-reset').focus()", row)
    await p.press("Enter")
    p.check(await p.value(row + " input") == before, "the reset brings the first value back")
    # "No limit" fills the field, and Save confirms it: nothing is saved before.
    # Under the settings, no button: none writes every recommended value, and
    # none opens the wizard, whose two settings are on this page.
    p.check(not await p.count("#view-config .themes-actions"), "no button under the settings")
    await p.run("c => { let d = document.querySelector(c).closest('details'); while (d) { d.open = true; d = d.parentElement.closest('details'); } }", other)
    kept = await p.value(other + " input")
    await p.click(other + " .config-inf")
    p.check(await p.value(other + " input") == "0" and await p.count(other + " .config-save"), "No limit fills the field and waits for Save")
    await p.reload()
    await p.see("#config-groups .config-row")
    p.check(await p.value(other + " input") == kept, "nothing was saved without Save")
    await p.fill("#config-find", p.say("queue", "file"))
    p.check(await p.count("#config-groups .config-row"), "a setting is found by a word")
    await p.fill("#config-find", "zzzz")
    p.check(await p.count("#config-none") and not await p.count("#config-groups .config-row"), "a word of no setting is said to have none")
    await p.shot("none")
    await p.fill("#config-find", "")
    await p.see("#config-groups .config-row")


@journey(state="fresh", langs=("en", "fr"))
async def first_run(p):
    """The wizard of a new instance, filled in then saved."""
    await p.open("/")
    await p.see("#view-setup.active #setup-contact")
    await p.covered("#view-setup")
    # The contact comes first, and the two buttons are in view without scrolling.
    p.check(await p.js("document.querySelector('#view-setup input').id") == "setup-contact", "the contact is the first field")
    p.check(await p.js("document.querySelector('.setup-footer .btn-primary').getBoundingClientRect().bottom <= innerHeight"),
            "Save is in view without scrolling")
    p.check(await p.count(".setup-footer button") == 2 and not await p.count("#view-setup .setup-head button"), "one way out beside the save")
    await p.fill("#setup-contact", "ops@atelier.example")
    p.check("ops@atelier.example" in await p.text("#setup-ua-preview"), "the signature sent to the archive names the contact")
    await p.fill("#setup-name", "Atelier <b>5</b>")
    p.check("Atelier <b>5</b>" in await p.text("#setup-brand-preview"), "the name is shown as it was typed")
    await p.shot("filled")
    await p.click(".setup-footer .btn-primary")
    await p.see("#view-home.active")
    p.check("Atelier" in await p.text(".nav-brand"), "the bar wears the name")
    await p.reload()
    p.check(await p.view() == "view-home", "the wizard does not come back")
    p.check("Atelier" in await p.js("document.title"), "the tab wears the name")
    await p.open("/setup")
    p.check(await p.value("#setup-name") == "Atelier <b>5</b>", "opened again, the wizard has what was saved")
    p.check(await p.value("#setup-contact") == "ops@atelier.example", "and the contact")


@journey(state="fresh", sizes=("desktop",))
async def first_run_skipped(p):
    """The wizard put off, then the first page of an instance with no scan."""
    await p.open("/")
    await p.see("#view-setup.active")
    await p.click(".setup-footer .btn-ghost")
    await p.see("#view-home.active")
    await p.open("/history")
    await p.see("#my-scans .hist-empty")
    p.check(not await p.count("#my-scans .hist-empty :is(a, button), .history-header .hist-new"), "an empty history is one line, with no second way to scan")
    await p.click("#domain-input")
    await p.write("lumen-press.example")
    await p.press("Enter", keeps_place=False)
    await p.see("#view-scope.active")


@journey(essential=True, langs=("en",))
async def themes(p):
    """The themes, one by one, dark then light, kept after a reload, and one of one's own."""
    await p.open("/themes")
    await p.see("#themes-grid .theme-card")
    cards = await p.count("#themes-grid .theme-card")
    p.check(cards == 24, f"24 themes are offered ({cards})")
    await p.covered("#view-themes")
    contrast = """() => { const lum = c => { const [r, g, b] = c.match(/[\\d.]+/g).slice(0, 3).map(v => v / 255).map(v => v <= .03928 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4); return .2126 * r + .7152 * g + .0722 * b; };
        const s = getComputedStyle(document.body), a = lum(s.backgroundColor), b = lum(s.color); return (Math.max(a, b) + .05) / (Math.min(a, b) + .05); }"""
    seen = set()
    for i in range(cards):
        await p.click("#themes-grid .theme-card", nth=i)
        p.check(await p.count("#themes-grid .theme-card.on, #themes-grid .theme-card.active, #themes-grid .theme-card[aria-pressed=true]") == 1, f"theme {i + 1}: one card is chosen")
        for _ in range(2):
            ground = await p.js("getComputedStyle(document.documentElement).getPropertyValue('--bg') + getComputedStyle(document.body).backgroundColor + getComputedStyle(document.documentElement).getPropertyValue('--accent')")
            seen.add(ground)
            p.check(await p.run(contrast) >= 4.5, f"theme {i + 1}: the text is easy to read ({await p.run(contrast):.1f})")
            await p.click("#mode-btn")
    p.check(len(seen) >= cards * 2 - 2, f"each theme is a look of its own: {len(seen)} of {cards * 2}")
    chosen = await p.js("getComputedStyle(document.body).backgroundColor")
    await p.reload()
    p.check(await p.js("getComputedStyle(document.body).backgroundColor") == chosen, "the theme is kept")
    await p.open("/s/{report}")
    p.check(await p.js("getComputedStyle(document.body).backgroundColor") == chosen, "on every page")
    await p.back()
    await p.click(".themes-actions .btn")
    p.check(await p.js("localStorage.getItem('wt_theme_pref')") in (None, "null"), "the reset forgets it")
    # A palette of one's own: the colour field cannot be driven, its event can.
    await p.run("() => { const i = document.getElementById('cust-dark-bg'); i.value = '#102030'; i.dispatchEvent(new Event('input', { bubbles: true })); i.dispatchEvent(new Event('change', { bubbles: true })); }")
    await p.tab.settle()
    p.check(json.dumps(await p.js("localStorage.getItem('wt_theme_pref')")).find("102030") > 0, "a palette of one's own is kept")


@journey(langs=("en", "fr"))
async def language_everywhere(p):
    """The language changed on every page: no word of the other one is left, and the page stays."""
    routes = ("/", "/history", "/themes", "/legal", "/changelog", "/config", "/no-such-page", "/scope/acme-industries.example",
              "/s/{report}", "/s/{report}?view=urls", "/s/{report}?view=activity", "/s/{failed}", "/s/{missing}", "/compare/{report}/{report2}")
    p.allow(r"HTTP 404: GET /api/s/")
    for route in routes:
        await p.type_address(route)
        here, view = await p.hash(), await p.view()
        first = await p.text("#wt-main")
        await p.click("#lang-btn")
        p.check(await p.hash() == here and await p.view() == view, f"{route}: the page stays")
        p.check(await p.text("#wt-main") != first, f"{route}: the words change")
        p.check(await p.js("document.documentElement.lang") != p.lang, f"{route}: the document says its language")
        # From a page read in the other language to the same one opened in it.
        turned = await p.run(_WORDS)
        await p.reload()
        opened = await p.run(_WORDS)
        left = sorted(set(turned) - set(opened))
        p.check(not left, f"{route}: words of the first language left after the change: {left[:6]}")
        await p.click("#lang-btn")


# The sentences on screen, without the figures and what the archive said.
_WORDS = """() => { const out = new Set(), walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (walk.nextNode()) { const p = walk.currentNode.parentElement; const s = walk.currentNode.textContent.replace(/[\\d\\s,.:%]+/g, ' ').trim();
    if (s.length < 4 || !p || p.closest('code, pre, script, style, .c-val, .toast, #home-sample-rows, .live-pv-val, .home-ver, #my-scans td') || !__bench.shown(p)) continue; out.add(s); }
  document.querySelectorAll('#wt-main [title], #wt-main [aria-label], #wt-main [placeholder], nav [title], nav [aria-label]').forEach(e => { if (!__bench.shown(e) || e.closest('.r2-row, .home-ex, .c-outline, #home-sample-rows')) return;
    ['title', 'aria-label', 'placeholder'].forEach(a => { const v = (e.getAttribute(a) || '').replace(/[\\d\\s,.:%]+/g, ' ').trim(); if (v.length > 3) out.add('[' + a + '] ' + v); }); });
  return [...out]; }"""


# Words of an English sentence that no French one has.
_ENGLISH = """() => { const re = /\\b(the|your|you|we|please|what|went|wrong|attach|cancel|send|sign in|keep|before|happened|expect|retrieved|findings|categories|still|disappeared|with|from|this|and)\\b/i;
  const french = /[éèêàçûôîùœ]|\\b(le|la|les|un|une|des|du|de|et|pour|avec|sur|par|vous|votre|dans|est|sont|ce|cette|qui|que)\\b/i;
  const out = new Set(), walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (walk.nextNode()) { const p = walk.currentNode.parentElement, s = walk.currentNode.textContent.replace(/\\s+/g, ' ').trim();
    if (s.length < 6 || !p || p.closest('code, pre, script, style, tbody, .toast, .u-dt') || !__bench.shown(p) || french.test(s) || !re.test(s)) continue; out.add(s.slice(0, 80)); }
  return [...out]; }"""


@journey(langs=("fr",))
async def no_english_in_french(p):
    """Every page read in French, for a sentence nobody translated."""
    p.allow(r"HTTP 404: GET /api/s/", r"HTTP 502: POST /api/scan/preflight")
    for route in ("/", "/history", "/themes", "/legal", "/changelog", "/config", "/setup", "/no-such-page", "/scope/acme-industries.example", "/scope/slow-index.example",
                  "/scope/never-archived.example", "/s/{report}", "/s/{report}?view=urls", "/s/{report}?view=activity", "/s/{report}?view=marks", "/s/{failed}", "/s/{refused}",
                  "/s/{missing}", "/compare/{report}/{report2}"):
        await p.type_address(route)
        await p.run("() => document.querySelectorAll('#wt-main details').forEach(d => { d.open = true; })")
        left = await p.run(_ENGLISH)
        p.check(not left, f"{route}: in English: {left[:5]}")


@journey(langs=("en", "fr"))
async def page_text_addresses(p):
    """A word of the text of the pages: every page counted, each address dated, one opened on its captures."""
    await p.open("/s/{report}?view=text")
    await p.fill("#r2-filter", "Partenaires")
    await p.see("#pagesearch-results .ps-row")
    await p.until("location.hash.includes('q=Partenaires')", "the words are in the address")
    rows = await p.run("() => [...document.querySelectorAll('#pagesearch-results .ps-row')].map(r => [...r.cells].map(c => c.textContent.trim()))")
    total = sum(int(r[1]) for r in rows)
    said = await p.text("#pagesearch-results .ps-count")
    p.check(said == p.say(f"{total} pages, {len(rows)} addresses", f"{total} pages, {len(rows)} adresses"), f"every page and every address is counted: {said}")
    p.check(total > 50, f"more pages than the 50 excerpts of the answer ({total})")
    p.check([r[2] for r in rows] == sorted(r[2] for r in rows), "the oldest address first")
    p.check(all(r[2] <= r[3] for r in rows), "each address from its first capture to its last")
    labels = [r[0] for r in rows]
    p.check(len(set(labels)) == len(labels), f"one line per address, whatever its forms: {sorted(x for x in labels if labels.count(x) > 1)[:5]}")
    await p.covered("#r2-pagesearch")
    await p.shot("addresses")
    at = max(range(len(rows)), key=lambda i: int(rows[i][1]))
    await p.click("#pagesearch-results .ps-open", nth=at)
    await p.see("#pagesearch-results .ps-caps .ps-hit mark")
    dates = await p.texts("#pagesearch-results .ps-caps .ps-hit-date")
    p.check(len(dates) == int(rows[at][1]), f"the address opens on each of its captures ({len(dates)} of {rows[at][1]})")
    p.check(dates == sorted(dates) and dates[:1] == [rows[at][2]] and dates[-1:] == [rows[at][3]], "by date, from the first of the table to the last")
    links = await p.run("() => [...document.querySelectorAll('#pagesearch-results .ps-caps .ps-hit')].map(a => a.href)")
    p.check(links and all(h.startswith("https://web.archive.org/web/") for h in links), "each opens its capture")
    p.check(await p.run("i => document.querySelectorAll('#pagesearch-results .ps-open')[i].getAttribute('aria-expanded')", at) == "true", "the line says it is open")
    await p.shot("opened")
    await p.run("i => document.querySelectorAll('#pagesearch-results .ps-open')[i].focus()", at)
    await p.press("Enter")
    p.check(not await p.count("#pagesearch-results .ps-caps .ps-hit"), "the keyboard folds it again")
    await p.press("Enter")
    asked = await p.js("performance.getEntriesByType('resource').filter(e => /\\/search\\?.*&url=/.test(e.name)).length")
    p.check(await p.count("#pagesearch-results .ps-caps .ps-hit") == len(dates) and asked == 1, f"and opens it, without asking twice ({asked})")
    # Another report opened in the page: the words and the table of this one
    # are not about it.
    await p.open("/s/{report2}?view=text")
    p.check(await p.value("#r2-filter") == "" and not await p.count("#pagesearch-results .ps-row"),
            "another report starts with no search of the last one")
