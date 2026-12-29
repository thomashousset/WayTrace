"""The home page, and what people type in it."""
from bench import journey

ACME = "acme-industries.example"


@journey(essential=True, langs=("en", "fr"))
async def home_to_report(p):
    """Type a domain, change nothing, launch, read the report."""
    await p.instance.order("pace", seconds=0.02)
    await p.open("/")
    if not p.phone:
        p.check(await p.js("document.activeElement.className") == "home-search-input", "the field of the home page has the focus")
    await p.click(".home-search-input")
    await p.write("lumen-press.example")
    await p.press("Enter")
    await p.see("#scope-adv")
    p.check(await p.text("#scope-domain") == "lumen-press.example", "the scope page names the domain")
    await p.click("#scope-launch-btn")
    await p.see("#view-results.active #r2-main", seconds=60)
    p.check((await p.hash()).startswith("#/s/"), "the address is the one of the scan")
    p.check(await p.text("#res-domain") == "lumen-press.example", "the report names the domain")
    await p.back()
    p.check(await p.view() == "view-scope", f"Back leads to the scope page, not to {await p.view()}")
    await p.back()
    p.check(await p.view() == "view-home", f"Back again leads to the home page, not to {await p.view()}")
    await p.forward()
    await p.forward()
    await p.see("#view-results.active #r2-main")
    await p.instance.order("pace", seconds=0)


@journey(langs=("en", "fr"))
async def home_what_is_typed(p):
    """An address pasted whole, an e-mail, a platform, a mistake, nothing."""
    await p.open("/")
    await p.click(".home-search-btn")
    p.check(await p.view() == "view-home", "nothing typed: the page stays")
    p.check(await p.text("#toast.show") or await p.text("#home-guide"), "nothing typed: Scan says that a domain is missing")
    p.check(await p.js("document.activeElement.className") == "home-search-input", "nothing typed: the field takes the focus")

    for typed in ("someone@" + ACME, "gmail.com", "not a domain", "localhost", "192.168.1.1", "@someone"):
        await p.type_address("/")
        await p.fill(".home-search-input", typed)
        await p.press("Enter")
        said = await p.text("#home-guide")
        p.check(await p.view() == "view-home", f"“{typed}” does not leave the home page")
        p.check(said, f"“{typed}” is explained")
    # The guidance goes as soon as the field changes.
    await p.write("x")
    p.check(not await p.count("#home-guide"), "the guidance goes when one types again")

    # An e-mail: the domain it names is offered.
    await p.type_address("/")
    await p.fill(".home-search-input", "someone@" + ACME)
    await p.press("Enter")
    await p.click("#home-guide button")
    p.check(await p.view() == "view-scope" or ACME in (await p.value(".home-search-input") or ""), "the domain of the e-mail is taken up")

    await p.type_address("/")
    await p.fill(".home-search-input", f"https://www.{ACME}/contact?x=1#top")
    await p.press("Enter")
    await p.see("#view-scope.active")
    p.check(ACME in await p.hash(), "an address pasted whole gives its domain")


# What the home page shows, each time it changes, from its first frame: 1 the
# example of a report, 2 the scans, 3 both.
_FRAMES = r"""() => { const rec = window.__frames = [], t0 = performance.now(), seen = e => !!e && e.checkVisibility({ visibilityProperty: true });
  const tick = () => { const s = (seen(document.querySelector('.home-ex')) && !!document.querySelector('#home-strata .strata') ? 1 : 0) + (seen(document.getElementById('home-scans')) ? 2 : 0);
    if (rec[rec.length - 1] !== s) rec.push(s); if (performance.now() - t0 < 5000) requestAnimationFrame(tick); };
  requestAnimationFrame(tick); }"""


async def frames(p, route: str, ready: str) -> list[int]:
    """Open *route* afresh and say what the home page showed until *ready* was there."""
    added = await p.tab.firefox.send("script.addPreloadScript", {"functionDeclaration": _FRAMES, "contexts": [p.tab.context]})
    try:
        await p.type_address(route)
        await p.see(ready)
        await p.pause(0.5)
        return await p.js("window.__frames")
    finally:
        await p.tab.firefox.send("script.removePreloadScript", {"script": added["script"]})


@journey(langs=("en", "fr"))
async def home_with_scans_shows_them(p):
    """An instance that has scanned: its scans under the field, on the first screen of a phone too, and no example, not even before they came."""
    seen = await frames(p, "/", "#home-scans .home-scan")
    p.check(1 not in seen and 3 not in seen, f"the example of a report was shown before the scans came: {seen}")
    p.check(not await p.count("#home-strata .strata, #home-sample-rows tr"), "no example of a report")
    await ends_above_the_foot(p)
    p.check(await p.count("#home-try-link"), "the sample report is still offered")
    p.check(not await p.count(".home-ver-btn"), "the version is at the foot of the page only")
    bottom = await p.js("Math.round(document.querySelector('#home-scans .home-scan').getBoundingClientRect().bottom)")
    p.check(bottom <= await p.js("innerHeight"), f"the first scan is on the first screen, not at {bottom}px")
    await p.shot("scans")
    await p.click("#home-scans .home-sec-link")
    await p.see("#view-history.active #my-scans .hist-row")


@journey(langs=("en", "fr"), state="empty")
async def home_without_scans_shows_the_example(p):
    """An instance that has not scanned yet: the example of a report, once it is known that there is no scan, and no empty list."""
    seen = await frames(p, "/", "#home-sample-rows tr")
    p.check(seen[-1] == 1 and 2 not in seen, f"what the page showed: {seen}")
    await p.see("#home-strata .strata")
    p.check(not await p.count("#home-scans"), "no list of scans")
    await ends_above_the_foot(p)
    await p.click(".home-foot a[href='#/changelog']")
    p.check(await p.view() == "view-changelog", "what is new is reached from the foot of the page")


async def ends_above_the_foot(p) -> None:
    """The line at the end of every page, above the foot of the home page, which does not say it again."""
    order = await p.js("(a => a ? a.getBoundingClientRect().bottom <= document.querySelector('.home-foot').getBoundingClientRect().top : null)(document.getElementById('wt-ask'))")
    p.check(order is True, f"the line at the end comes above the foot: {order}")
    p.check(await p.count("#wt-ask a[href*='github.com']"), "the star is asked on the home page too")
    p.check(not await p.count(".home-foot [onclick]"), "the foot does not ask again what the line asks")


@journey(sizes=("phone",), langs=("en", "fr"))
async def phone_bar(p):
    """The domain field put over the bar of a phone."""
    await p.open("/changelog")
    await p.click("#nav-find")
    await p.see(".navbar.is-finding .nav-input")
    p.check(await p.js("document.activeElement.id") == "domain-input", "the field has the focus")
    await p.write("lumen-press.example")
    await p.press("Enter", keeps_place=False)
    await p.see("#view-scope.active")
    p.check(not await p.count(".navbar.is-finding"), "the bar is back")
    await p.click("#nav-find")
    await p.click(".nav-search button[aria-label='" + p.say("Close", "Fermer") + "']")
    p.check(not await p.count(".navbar.is-finding"), "its cross closes it")


@journey(sizes=("phone",), langs=("en", "fr"))
async def a_page_opens_at_its_top(p):
    """From the foot of the home page to the legal page, and back by the logo: each opens at its top."""
    await p.open("/")
    await p.click(".home-foot a[href='#/legal']")
    await p.see("#view-legal.active h1")
    p.check(await p.js("Math.round(document.querySelector('#view-legal h1').getBoundingClientRect().top)") >= 0,
            "the title of the legal page is on the screen")
    await p.run("() => window.scrollTo(0, document.body.scrollHeight)")
    await p.click(".nav-brand")
    await p.see("#view-home.active .home-search-input")
    p.check(await p.run("() => { const r = document.querySelector('.home-search-input').getBoundingClientRect(); "
                        "return r.top >= 0 && r.bottom <= innerHeight; }"),
            "the field of the home page is on the screen")


@journey(sizes=("desktop",))
async def skip_link_and_landmarks(p):
    """Tab once, Enter: the content, and the address stays."""
    await p.open("/legal")
    await p.press("Tab", keeps_place=False)
    p.check(await p.js("document.activeElement.className") == "skip-link", "the first stop is the link to the content")
    await p.press("Enter")
    p.check(await p.view() == "view-legal", "the page is the same")
    p.check(await p.js("document.activeElement.id") == "wt-main", "the content has the focus")
    p.check(await p.hash() == "#/legal", "the address is the same")
    p.check(await p.count("main") == 1, "there is one main region")


@journey(sizes=("desktop",))
async def home_focus_is_seen(p):
    """The keyboard is where the eye is: in the field, then on its button."""
    await p.open("/")
    await p.write("lumen")
    p.check(await p.value(".home-search-input") == "lumen", "what is typed at once goes in the field")
    p.check(await p.js("getComputedStyle(document.querySelector('.nav-search')).visibility") == "hidden", "the field of the bar is out of the way on this page")
    p.check(await p.js("getComputedStyle(document.querySelector('.home-search')).boxShadow") != "none", "the field shows its focus")
    await p.press("Tab")
    p.check("home-search-btn" in await p.focus(), "Tab goes to the button")
    p.check(await p.js("getComputedStyle(document.querySelector('.home-search-btn')).outlineStyle") == "solid", "the button shows its focus")


@journey(sizes=("desktop",))
async def quick_second_navigation(p):
    """A page change interrupted by another one is not an error."""
    await p.open("/")
    await p.run("() => { location.hash = '#/legal'; setTimeout(() => { location.hash = '#/'; }, 0); }")
    await p.until("document.querySelector('.view.active').id === 'view-home'", "the home page")
    await p.look()
    p.check(not await p.count("#toast.show"), "no message")


# Where a brief message is, in the window, against what is read: the bar of a
# report, and each line of it that shows under the bar of the site.
_TOAST = """() => { const box = e => e.getBoundingClientRect(), t = box(document.getElementById('toast')), nav = box(document.querySelector('.navbar'));
  const under = e => { const r = box(e), top = Math.max(r.top, nav.bottom); return top < r.bottom && top < t.bottom && t.top < r.bottom && r.left < t.right && t.left < r.right; };
  return { shown: document.getElementById('toast').classList.contains('show'), box: [t.left, t.top, t.right, t.bottom].map(Math.round), nav: Math.round(nav.bottom),
    covered: [...document.querySelectorAll('.rp-query, #r2-main .r2-row')].filter(__bench.shown).filter(under).map(__bench.name).slice(0, 2) }; }"""


async def brief_message(p, said: str) -> None:
    """A value copied in the middle of a report scrolled: the message says it on the bar of the site, over nothing read."""
    await p.run("() => window.scrollTo(0, 700)")
    await p.pause(0.3)
    await p.run("""() => [...document.querySelectorAll('#r2-main .r2-row button.r2-copy')].find(b => { const r = b.getBoundingClientRect(); return r.top > innerHeight / 3 && r.bottom < innerHeight * 2 / 3; }).click()""")
    await p.until("document.getElementById('toast').classList.contains('show')", "the message")
    where = await p.run(_TOAST)
    await p.pause(0.4)              # its fade in, for the picture
    await p.shot(f"message-{said}")
    p.check(where["shown"] and not where["covered"] and where["box"][3] <= where["nav"] and where["box"][0] >= 0, f"{said}: the message at {where['box']} covers {where['covered']}")


_WIDTHS = (360, 390, 768, 1024, 1280, 1440)
_RIGHT = "c => Math.max(0, ...[...document.querySelectorAll(c)].filter(__bench.shown).map(e => Math.round(e.getBoundingClientRect().right)))"
# The lines of My scans where the day of the deletion runs under the drawing of the scan.
_UNDER = """() => { const hit = (a, b) => a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom;
  return [...document.querySelectorAll('#my-scans .hist-t tr')].filter(tr => { const e = tr.querySelector('.hist-exp'), o = tr.querySelector('td.c-outline > *');
    return e && o && hit(e.getBoundingClientRect(), o.getBoundingClientRect()); }).length; }"""


@journey(langs=("en", "fr"), sizes=("desktop",))
async def home_and_my_scans_at_every_width(p):
    """At 360, 390, 768, 1024, 1280 and 1440px: the scans under the field on the first screen, the day each scan is deleted, the list of the terms before its form, a brief message over nothing read, the line at the end of a page."""
    for width in _WIDTHS:
        await p.tab.firefox.send("browsingContext.setViewport", {"context": p.tab.context, "viewport": {"width": width, "height": 800}})
        await p.type_address("/")
        await p.see("#home-scans .home-scan")
        bottom = await p.js("Math.round(document.querySelector('#home-scans .home-scan').getBoundingClientRect().bottom)")
        p.check(bottom <= 800, f"{width}px: the first scan ends at {bottom}px, under the first screen")
        if width < 640:
            # The domain names the line: a long state takes two lines, not its room.
            room = await p.js("Math.round(document.querySelector('#home-scans td.c-dom').getBoundingClientRect().width)")
            p.check(room >= width - 210, f"{width}px: the domain has {room}px")
        await p.shot(f"home-{width}")
        await p.type_address("/history")
        await p.see("#my-scans .hist-t .hist-exp")
        right = await p.run(_RIGHT, "#my-scans .hist-exp, #my-scans .myscans-del")
        p.check(right <= width, f"{width}px: the day of the deletion or its button ends at {right}px")
        under = await p.run(_UNDER)
        p.check(not under, f"{width}px: on {under} lines the day of the deletion runs under the drawing")
        await p.shot(f"history-{width}")
        await p.type_address("/terms")
        await p.see("#view-terms.active #tm-in")
        await p.type_address("/s/{report}")
        await p.see("#r2-main .r2-row")
        await brief_message(p, f"{width}px")
        await p.run("() => window.scrollTo(0, document.body.scrollHeight)")
        await p.see("#wt-ask .btn-link")
        right = await p.run(_RIGHT, "#wt-ask > *")
        p.check(right <= width, f"{width}px: the line at the end of the report ends at {right}px")
        await p.shot(f"report-end-{width}")
