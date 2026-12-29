"""A scan while it runs, waits, stops, fails."""
import re

from bench import journey


@journey(state="live", own=True, langs=("en", "fr"))
async def running_scan(p):
    """The page of a running scan: its figures, leaving it, coming back, stopping it."""
    await p.open("/s/{running}")
    await p.see(".pub-run-live .live-row")
    p.check("132" in await p.text(".pub-run-step"), "the pages read are said")
    # The words on screen, whose spaces bench's words() makes plain; the tab
    # title is read as it is, its no-break space with it.
    p.check(await p.text(".pub-run-pct") == p.say("33%", "33 %"), "one figure, that of the pages")
    p.check((await p.js("document.title")).startswith(p.say("33%", "33\u00a0%")), "the tab says it too")
    await p.covered("#view-scan-public")
    # The page is drawn every second: what the keyboard is on must stay.
    await p.run("() => document.querySelector('.pub-stop-btn').focus()")
    await p.pause(2300e-3)
    p.check("pub-stop-btn" in await p.focus(), "the stop button keeps the focus while the figures move")
    # Language and theme in the middle of it.
    await p.click("#lang-btn")
    await p.click("#lang-btn")
    await p.click("#mode-btn")
    await p.click(".pub-stop-btn")
    p.check("pub-stop-no" in await p.focus(), "the question puts the focus on the careful answer")
    await p.pause(2300e-3)
    p.check(await p.count(".pub-stop-yes"), "the question stays while the figures move")
    await p.press("Enter")
    await p.see(".pub-stop-btn")
    # Leaving for another page: the scan does not call the reader back.
    await p.open("/legal")
    n = len(p.tab.requests)
    await p.pause(2500e-3)
    p.check(not [r for r in p.tab.requests[n:] if "/api/s/" in r["url"]], "the scan is not asked about from another page")
    p.check(await p.view() == "view-legal", "the page stays where it was led")
    await p.back()
    await p.see(".pub-run-live")
    await p.reload()
    await p.see(".pub-run-live .live-row")
    await p.click(".pub-stop-btn")
    await p.click(".pub-stop-yes")
    await p.see("#view-home.active")
    p.allow(r"HTTP 404: GET /api/s/")
    await p.open("/s/{running}")
    await p.see(".pub-end")


@journey(state="live", own=True, langs=("en", "fr"))
async def queued_scan(p):
    """A scan waiting its turn: its place, and giving it up."""
    await p.open("/s/{queued}")
    await p.see(".pub-state-num")
    await p.shot("queued")
    await p.run("() => document.querySelector('.pub-run-stop button').focus()")
    await p.pause(4500e-3)
    p.check(await p.focus(), "the button keeps the focus while the place is refreshed")
    await p.click(".pub-run-stop button")
    p.check(await p.view() == "view-scan-public", "one press does not give the scan up")
    await p.see(".pub-stop-yes")
    await p.pause(4500e-3)
    p.check(await p.count(".pub-stop-yes"), "the question stays while the place is refreshed")
    await p.click(".pub-stop-no")
    await p.click(".pub-run-stop button")
    await p.click(".pub-stop-yes")
    await p.see("#view-home.active")


@journey(state="held", langs=("en", "fr"))
async def held_scan(p):
    """A scan waiting while archive.org has asked for a pause: until when, who asked, and nothing sent again."""
    await p.open("/s/{queued}")
    await p.see(".pub-held:not([hidden]) .pub-held-say")
    said = await p.text(".pub-held-say")
    p.check(re.search(r"\d\d:\d\d", said) and "archive.org" in said, "the hour it may start at, and who asked for the pause")
    p.check(not await p.count(".pub-queue .callout"), "a line among the facts of the queue, not a box")
    n = len(p.tab.requests)
    await p.pause(4500e-3)
    p.check(not [r for r in p.tab.requests[n:] if r["method"] == "POST"], "the page asks for no scan by itself")
    p.check(not await p.count("#archive-banner.busy:not([hidden])"), "no crowd said: archive.org holds the queue")
    await p.shot("held")


@journey(own=True, langs=("en", "fr"))
async def scan_in_front_of_the_reader(p):
    """From the launch to the report without a touch, with the figures moving."""
    await p.instance.order("pace", seconds=0.02)
    await p.open("/scope/acme-industries.example")
    await p.see("#scope-adv")
    await p.click("#scope-launch-btn", budget=15)
    # Scanned already: the report that exists, or a fresh scan if it is asked for.
    await p.see("#view-results.active #r2-main", seconds=60)
    p.check(await p.hash() == "#/s/" + p.ids["report2"] or (await p.hash()).startswith("#/s/"), "the scan already made is opened")
    await p.click(".r2-scandetails > summary")
    await p.click(".r2-scandetails .rm-again", p.say("New scan of acme-industries.example", "Nouveau scan de acme-industries.example"))
    await p.see("#scope-adv")
    await p.click("#scope-launch-btn", budget=15)
    await p.see(".pub-run-live")
    seen = []
    for _ in range(200):
        seen.append(await p.text(".pub-run-pct"))
        if await p.view() == "view-results":
            break
        await p.pause(150e-3)
    await p.see("#view-results.active #r2-main .r2-row", seconds=60)
    p.check(p.say("complete", "terminé") in (await p.js("document.getElementById('toast').textContent")).lower(), "the end is said")
    figures = [int(s[:-1]) for s in seen if s.endswith("%")]
    p.check(len(set(figures)) > 3, f"the figure moved: {sorted(set(seen))}")
    p.check(figures == sorted(figures), f"and never went back: {figures}")
    await p.back()
    p.check(await p.view() in ("view-scope", "view-results"), "Back goes back")


@journey(langs=("en", "fr"))
async def scans_that_did_not_end_well(p):
    """Failed, refused, expired, unknown: a reason, and a way out that works."""
    p.allow(r"HTTP (404|410): GET /api/s/", r"HTTP 502: POST /api/scan/preflight")
    for name in ("failed", "refused", "expired", "missing"):
        await p.open("/s/{%s}" % name)
        await p.see(".pub-end")
        p.check(len(await p.text(".pub-end p")) > 20, f"{name}: the reason is said")
        await p.shot(name)
        await p.covered("#view-scan-public")
        if await p.text("#public-scan-domain") == p.say("This scan has expired", "Ce scan a expiré"):
            # Gone: a new scan starts in the field of the bar, the only place it is.
            p.check(not await p.count(".pub-end-acts a"), f"{name}: no second way to scan")
            if p.phone:
                await p.click("#nav-find")
            await p.click("#domain-input")
            await p.write("lumen-press.example")
            await p.press("Enter", keeps_place=False)
            await p.see("#view-scope.active")
            continue
        await p.click(".pub-end-acts a")
        p.check(await p.view() in ("view-scope", "view-home"), f"{name}: the way out leads somewhere")
    # From one state to the next, nothing of the previous one is left.
    await p.open("/s/{failed}")
    first = await p.text("#public-scan-domain")
    await p.open("/s/{missing}")
    p.check(await p.text("#public-scan-domain") != first, "an unknown scan does not wear the name of the previous one")


@journey(langs=("en", "fr"))
async def addresses_that_are_wrong(p):
    """Addresses no page has, written by hand."""
    p.allow(r"HTTP (404|410|400|422): ")
    for route in ("/no-such-page", "/s/%E0%A4%A", "/s/", "/scope/", "/compare/x", "/s/x/y/z"):
        await p.type_address(route)
        p.check(await p.view(), f"{route} shows a page")
        p.check(len(await p.text(".view.active")) > 20, f"{route} says something")
    await p.type_address("/no-such-page")
    await p.click(".notfound-acts a", nth=1)
    p.check(await p.view() == "view-history", "the second way out leads to the history")
    await p.type_address("/s/{report}?cat=%27)%3Balert(1)%2F%2F&in=%22%3E%3Cimg%20src%3Dx%20onerror%3Dalert(2)%3E&q=x&p=nope&view=nope&sort=zz&from=99&hl=99999")
    await p.see("#view-results.active #r2-main")
    p.check(not await p.js("!!document.querySelector('#view-results img[src=x]')"), "nothing of the address becomes a part of the page")
    p.check(await p.value("#r2-filter") == "x", "what is right in it is kept")


@journey(state="live", own=True)
async def from_one_scan_to_another(p):
    """Another scan opened while the first one is slow to answer: never the name of one over the other."""
    await p.open("/s/{queued}")
    await p.see(".pub-state-num")
    slow = p.ids["running"]
    await p.run("id => { const real = window.fetch; window.fetch = (u, o) => String(u).endsWith(id) ? new Promise(r => setTimeout(r, 900)).then(() => real(u, o)) : real(u, o); }", slow)
    await p.run("id => { location.hash = '#/s/' + id; }", slow)
    await p.pause(.3)
    await p.run("id => { location.hash = '#/s/' + id; }", p.ids["queued"])
    seen = set()
    for _ in range(16):
        seen.add(await p.text("#public-scan-domain"))
        await p.pause(.12)
    p.check("northwind-logistics.example" not in seen, f"the name of the scan left does not come back: {seen}")
    before = len([r for r in p.tab.requests if r["url"].endswith(slow)])
    await p.pause(2)
    p.check(len([r for r in p.tab.requests if r["url"].endswith(slow)]) == before, "the scan left is not asked about any more")
