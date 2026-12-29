"""What the reader follows: cards, watched terms, the files of a site, a scan
kept in a file, the sample report."""
import gzip
import json
import re
from urllib.parse import quote

from bench import journey

_CARDS = "/s/{report}?view=cards"


async def _type_of(p, value):
    await p.choose("#r2-main select[onchange*='setType']", value)


@journey(essential=True, langs=("en", "fr"))
async def cards_from_the_list_to_one(p):
    """The cards: sorted, searched, one opened, a finding on it, and Back through all of it."""
    await p.open("/s/{report}")
    await p.click("#r2-vbtn-cards")
    await p.see("#r2-main .cd-all .cd-row")
    p.check(await p.count("#r2-main .cd-row") > 20, "the cards of the report")
    await p.covered("#r2-main")
    await _type_of(p, "person")
    # The field of the bar: the same one in every view.
    p.check(not await p.count("#r2-main input[type=search]"), "no field of their own")
    await p.fill("#r2-filter", "grant")
    await p.until("document.querySelectorAll('#cd-list .cd-row').length === 1", "one card has these words")
    await p.until("location.hash.includes('q=grant')", "the words are in the address")
    await p.click("#cd-list .cd-name")
    await p.see("#r2-main .cd-mem .cd-row")
    p.check("Oliver Grant" in await p.text("#cd-h"), "the card of Oliver Grant")
    p.check("undefined" not in await p.text("#r2-main") and "cd." not in await p.text("#r2-main .cd-facts"), "every word is written")
    await p.shot("card")
    await p.covered("#r2-main")
    await p.click("#r2-main .cd-mem .cd-f")
    await p.see("#finding-drawer.open .fd-hero-value", "Oliver Grant")
    # The detail leads back to the card.
    await p.click("#finding-drawer .cd-of")
    await p.see("#r2-main .cd-mem .cd-row")
    await p.reload()
    await p.see("#r2-main .cd-mem .cd-row")
    p.check("Oliver Grant" in await p.text("#cd-h"), "the address holds the card")
    await p.click("#r2-main [data-fk=cdback]")
    await p.see("#cd-list .cd-row")
    await p.back()
    await p.see("#cd-h", "Oliver Grant")


@journey(essential=True, langs=("en", "fr"), own=True)
async def cards_the_reader_decides(p):
    """Two names put together, told apart, taken out; kept by a reload."""
    await p.open("/s/{report}?view=cards&ct=like")
    await p.see("#cd-list .cd-pairs .cd-row")
    name = await p.text("#cd-list .cd-pairs .cd-name")
    n = await p.count("#cd-list .cd-pairs .cd-row")
    await p.click("#cd-list [data-fk^='cdu:']")
    await p.until(f"document.querySelectorAll('#cd-list .cd-pairs .cd-row').length < {n}", "the pair put together leaves the list")
    p.check(await p.focus(), "the keyboard is somewhere after the line went")
    await p.reload()
    p.check(await p.count("#cd-list .cd-pairs .cd-row") < n, "the decision is kept")
    # The two are on one card, found by the name of either.
    await p.open("/s/{report}?view=cards&q=" + quote(name))
    await p.click("#cd-list .cd-name")
    await p.see("#r2-main .cd-mem .cd-how", p.say("Your decision", "Votre décision"))
    await p.click("#r2-main .cd-mem [data-fk^='cds:']")
    await p.see("#r2-main .cd-apart li")
    await p.click("#r2-main .cd-apart [data-fk^='cda:']")
    await p.gone("#r2-main .cd-apart li")


@journey(langs=("en", "fr"))
async def cards_by_the_keyboard(p):
    """A card opened and left without a mouse."""
    await p.open(_CARDS)
    await p.see("#cd-list .cd-row")
    await p.run("() => document.querySelector('#cd-list .cd-name').focus()")
    await p.press("Enter")
    await p.see("#r2-main .cd-mem")
    await p.press("Tab")
    await p.run("() => document.querySelector('[data-fk=cdback]').focus()")
    await p.press("Enter")
    await p.see("#cd-list .cd-row")


@journey(essential=True, langs=("en", "fr"), own=True)
async def watched_terms_from_the_list_to_a_report(p):
    """A list typed, found in the findings and in the texts, and nothing of it in an address or a request."""
    await p.open("/history")
    await p.click(".history-acts a[href='#/terms']")
    await p.see("#view-terms.active #tm-in")
    await p.click("#tm-in")
    await p.write("p.lefebvre@acme-industries.example")
    await p.press("Enter", keeps_place=False)
    await p.write("10.12.4.17")
    await p.click(".tm-form button[type=submit]")
    await p.see("#tm-body .tm-list tbody tr", "10.12.4.17")
    await p.covered("#view-terms")
    await p.shot("list")
    await p.open("/s/{report}")
    await p.see("#r2-main .r2-watch")
    if p.phone:
        await p.click("#r2-catbtn")
    await p.click("#r2-rail .r2-rwatch [data-fk='tm:any']")
    if p.phone and await p.count("#r2-rail.is-open"):
        await p.click("#r2-rail [data-fk=sheet-close]")
    await p.until("document.querySelectorAll('#r2-main .r2-row').length > 3 && !document.querySelector('#r2-main .r2-row:not(:has(.r2-watch))')", "only the findings that hold one")
    await p.open_row()
    await p.see("#finding-drawer.open .fd-watch tbody tr")
    await p.shot("detail")
    await p.click("#finding-drawer .fd-watch .btn-link")
    p.check(not re.search("Lefebvre|10\\.12", await p.js("decodeURIComponent(location.hash)"), re.I), "a watched term is not in the address")
    if await p.count("#finding-drawer.open .tl-close-btn"):
        await p.click("#finding-drawer .tl-close-btn")
    await p.open("/s/{report}?view=text")
    await p.click("#watch-texts [data-fk=tm-read]")
    await p.see("#watch-texts .tm-t tbody tr", seconds=20)
    await p.shot("texts")
    await p.covered("#watch-texts")


@journey(langs=("en", "fr"), own=True)
async def watched_terms_in_a_file(p):
    """The list saved, erased, and read again; a search kept and run."""
    await p.open("/terms")
    await p.fill("#tm-in", "Jeanne Martin")
    await p.click(".tm-form button[type=submit]")
    await p.see("#tm-body .tm-list tbody tr", "Jeanne Martin")
    name, body = await p.download(p.click("#view-terms button", p.say("Export", "Exporter")))
    p.check("Jeanne Martin" in body.decode(), f"{name} has the term")
    await p.click("[data-fk='tm-ask:all']")
    await p.click("#tm-more .tm-ask button")
    await p.gone("#tm-body .tm-list tbody tr", "Jeanne Martin")
    await p.give_file("#view-terms input[type=file]", p.tab.firefox.downloads / name)
    await p.see("#tm-body .tm-list tbody tr", "Jeanne Martin")
    await p.open("/s/{report}?q=level%3Aleak")
    await p.click("#r2-qmenu > summary")
    await p.see("#r2-qmenu[open] .tm-keep")
    await p.fill("#r2-qmenu .tm-keep input", "Leaks")
    await p.click("#r2-qmenu .tm-keep button")
    await p.open("/terms")
    await p.see("#tm-more .tm-list", "Leaks")


@journey(essential=True, langs=("en", "fr"), own=True)
async def the_files_of_a_site(p):
    """The option on the scope page: what it says is what is launched, for as many requests; and what the report says of it."""
    await p.open("/scope/acme-industries.example")
    await p.see("#scope-adv")
    # The setting stands with the others, folded.
    if not await p.count("#scope-set-files > summary"):
        await p.click("#scope-custom-toggle")
    await p.click("#scope-set-files > summary")
    await p.click("#scope-files-on")
    await p.see("#scope-files-plan .sc-files tbody tr")
    p.check(re.match(r"\d+ ", await p.text("#scope-val-files")), "the setting says how many")
    # A phone has the line of the setting only.
    said = "" if p.phone else await p.text("#scope-files-sum")
    if said:
        # "1 209" and "1,209" are one number each; the sentence gives the
        # files first, then the requests, then the pages (sf.sum).
        files, total, pages = (int(re.sub(r"\D", "", x)) for x in re.findall(r"\d+(?:[\s,.]\d{3})*", said)[:3])
        p.check(total == files + pages and files > 0, f"as many requests, shared between the two: {said}")
    await p.covered("#scope-set-files")
    await p.shot("plan")
    await p.run("""() => { const real = window.fetch; window.fetch = (u, o) => {
        if (String(u).endsWith('/api/scan')) window.__asked = JSON.parse(o.body); return real(u, o); }; }""")
    await p.click("#scope-launch-btn")
    asked = await p.js("window.__asked")
    p.check(asked["config"].get("site_files") is True, "the launch asks for the files")
    await p.see("#view-results.active #r2-main .r2-row", seconds=60)
    meta = await p.js("_r2.job.meta")
    p.check(meta["site_files"]["files"] == meta["site_files"]["pages_left_out"] > 0, "a file read, a page less")
    if said:
# A capture that failed is replaced by another of the same content.
        p.check(meta["site_files"]["files"] == files and 0 <= meta["snapshots_analyzed"] - total <= meta["pages_failed"], f"what was announced is what was read: {said}, {meta['snapshots_analyzed']}")
    await p.click(".r2-scandetails > summary")
    await p.see(".r2-scandetails[open]", p.say("script", "script"))
    await p.open(re.sub(r"\?.*", "", (await p.hash())[1:]) + "?q=read_in%3Ascript")
    await p.see("#r2-main .r2-infile")
    await p.open_row()
    await p.see("#finding-drawer.open .fd-val")
    await p.shot("detail")


@journey(essential=True, langs=("en", "fr"), own=True)
async def a_scan_saved_then_opened(p):
    """The whole scan in a file with the case file, opened again: the same findings, said to be imported."""
    await p.open("/s/{report}?cat=api_keys")
    await p.open_row()
    await p.click("#fd-case [data-fk='case:kept']")
    if await p.count("#finding-drawer.open .tl-close-btn"):
        await p.click("#finding-drawer .tl-close-btn")
    total = await p.js("allFindings.length")
    await p.click("#v2-download-btn")
    await p.click("#exp-format-group label:has(input[value=archive])")
    await p.click("#export-drawer .exp-footer .btn-primary")
    await p.see("#archive-drawer.open #arc-case")
    p.check(not await p.js("document.getElementById('arc-case').checked"), "the case file is not taken by itself")
    await p.covered("#archive-drawer")
    await p.click("#arc-case")
    name, body = await p.download(p.click("#arc-go"))
    p.check(name.endswith(".waytrace") and b'"record":"case"' in gzip.decompress(body), f"{name}: the scan, then the case file")
    await p.see("#archive-drawer.open .arc-sum")
    checksum = await p.text("#archive-drawer .arc-sum")
    p.check(json.loads(gzip.decompress(body).split(b"\n")[-3]).get("sha256") == checksum, "the checksum shown is that of the file")
    await p.click("#archive-drawer .tl-close-btn")
    # Opened by somebody who has none of it.
    await p.run("() => localStorage.removeItem('wt_case:acme-industries.example')")
    await p.open("/history")
    await p.click("#hist-import")
    await p.give_file("#arc-file", p.tab.firefox.downloads / name)
    await p.see("#archive-drawer.open #arc-case")
    await p.click("#arc-case")
    await p.shot("asked")
    await p.click("#arc-go", budget=20)
    await p.see("#view-results.active #res-meta .arc-note", seconds=30)
    p.check(await p.js("allFindings.length") == total, "every finding is there")
    p.check(checksum in await p.js("document.getElementById('view-results').textContent"), "the report gives the same checksum")
    p.check(await p.js("_r2.case.size()") == 1, "the case file came with it")
    await p.shot("opened")
    await p.open("/history")
    await p.see("#my-scans .hist-row .c-status", p.say("Imported", "Importé"))


@journey(langs=("en", "fr"), own=True, allow=(r"HTTP 422: POST /api/import",))
async def a_file_that_is_no_scan(p):
    """A file cut short, and one that is something else: refused, with the reason, and nothing is added."""
    await p.open("/history")
    n = await p.count("#my-scans .hist-row")
    for name, body in (("cut.waytrace", gzip.compress(b'{"record":"waytrace-archive","format":1}\n')[:-6]), ("photo.waytrace", b"\x89PNG not a scan")):
        path = p.tab.firefox.downloads / name
        path.write_bytes(body)
        await p.click("#hist-import")
        await p.give_file("#arc-file", path)
        await p.click("#arc-go")
        await p.see("#archive-drawer.open .arc-say.is-error")
        p.check(len(await p.text("#archive-drawer .arc-say")) > 20, "the reason is given")
        await p.press("Escape", keeps_place=False)
        await p.gone("#archive-drawer.open")
    await p.reload()
    p.check(await p.count("#my-scans .hist-row") == n, "the list is as it was")


@journey(state="empty", essential=True, langs=("en", "fr"))
async def the_sample(p):
    """From the home page of a new instance to the sample: every view, said to be invented, and no link to an archive that never had it."""
    await p.open("/")
    await p.click("#home-try-link")
    await p.see("#view-results.active #res-meta .demo-note")
    for tab in ("cards", "activity", "urls", "text", "changes", "marks", "cats"):
        await p.click(f"#r2-vbtn-{tab}")
        p.check(await p.count("#res-meta .demo-note"), f"{tab}: said to be invented")
        # Not a capture, and not the archive itself at the head of the report.
        links = await p.run("() => [...document.querySelectorAll('#view-results a[href]')].filter(a => /web\\.archive\\.org\\/web\\/\\d/.test(a.getAttribute('href')) || (a.closest('#res-meta') && /web\\.archive\\.org/.test(a.getAttribute('href')))).map(a => a.getAttribute('href')).slice(0, 3)")
        p.check(not links, f"{tab}: no link to an archive that never had it: {links}")
    await p.click("#v2-download-btn")
    p.check(await p.count("#exp-format-group input[value=html]") and not await p.count("#exp-format-group input[value=archive]"), "the sample is not offered as an archive")
    await p.click("#export-drawer .tl-close-btn")
    # A capture opens here, and says that it is one of the sample.
    await p.open("/s/demo?q=cat%3Aconnection_strings")
    await p.open_row()
    href = await p.attr("#finding-drawer .fd-caps a", "href")
    p.check((href or "").startswith("/s/demo/web/"), f"its captures open on the instance: {href}")


@journey(langs=("en", "fr"), sizes=("desktop",))
async def the_tabs_and_the_bar_at_every_width(p):
    """The views of the report and the bar at the top, from a phone to a wide screen: nothing over another, every view on screen, one field."""
    for width in (360, 390, 768, 1024, 1280, 1440):
        await p.tab.firefox.send("browsingContext.setViewport", {"context": p.tab.context, "viewport": {"width": width, "height": 900}})
        await p.type_address("/s/{report}?view=marks".replace("{report}", p.ids["report"]))
        await p.see("#r2-vbtn-marks.active")
        at = await p.run("""() => { const q = document.querySelector('.nav-search'), s = q && q.checkVisibility() ? document.querySelector('#domain-input') : null;
          const over = []; const all = [...document.querySelectorAll('.navbar a, .navbar button, .navbar input, .r2-views button')].filter(e => __bench.shown(e)).map(e => [e, e.getBoundingClientRect()]).filter(([, b]) => b.width > 2);
          for (const [a, x] of all) for (const [b, y] of all) if (a !== b && x.left < y.right - 1 && y.left < x.right - 1 && x.top < y.bottom - 1 && y.top < x.bottom - 1 && a.closest('.navbar') === b.closest('.navbar')) over.push(a.id + ' ' + b.id);
          const off = [...document.querySelectorAll('.r2-views .r2-vbtn')].filter(b => { const r = b.getBoundingClientRect(); return r.left < -1 || r.right > innerWidth + 1 || !__bench.shown(b); }).map(b => b.id);
          return { off, over, cut: s ? s.clientWidth < 130 : false, field: !!s, find: __bench.words(document.getElementById('nav-find')) }; }""")
        p.check(not at["off"], f"{width}px: every view is on screen: {at['off']} is not")
        p.check(not at["over"], f"{width}px: one over the other: {at['over'][:3]}")
        p.check(not at["cut"], f"{width}px: no room in the search field")
        # The report has its field: the one to scan a domain waits behind a button that says so.
        p.check(not at["field"] and at["find"] == p.say("Scan", "Analyser"), f"{width}px: the bar at the top shows {at}")
        right = await p.js("Math.max(...[...document.querySelectorAll('.navbar a, .navbar button')].filter(e => __bench.shown(e)).map(e => Math.round(e.getBoundingClientRect().right)))")
        p.check(right <= width, f"{width}px: the bar at the top ends at {right}px")
        await p.shot(str(width))
        # Every view at that width: the same bar, in the same place, within the screen.
        where = None
        for view in ("cats", "cards", "text", "changes", "urls", "activity"):
            await p.click(f"#r2-vbtn-{view}")
            await p.see(f"#r2-vbtn-{view}.active")
            bar = await p.run("""() => ['#r2-filter', '#r2-qmenu', '#r2-saved', '#r2-period', '#r2-display'].map(c => { const r = document.querySelector(c).getBoundingClientRect(); return [Math.round(r.left), Math.round(r.top - document.getElementById('r2-query').getBoundingClientRect().top), Math.round(r.right)]; })""")
            p.check(all(r <= width for _, _, r in bar), f"{width}px, {view}: the bar ends within the screen: {bar}")
            p.check(where is None or bar == where, f"{width}px, {view}: the bar moved: {bar} after {where}")
            where = bar
            if width in (360, 1024) and view in ("cards", "urls"):
                await p.shot(f"{width}-{view}")
    await p.click("#nav-find")
    await p.see(".navbar.is-finding .nav-input")
    p.check(await p.js("document.activeElement.id") == "domain-input", "its button opens the field to scan a domain")
    await p.press("Escape")
    p.check(not await p.count(".navbar.is-finding") and await p.js("document.activeElement.id") == "nav-find", "Escape folds it again")
