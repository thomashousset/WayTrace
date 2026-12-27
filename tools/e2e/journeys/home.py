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


@journey(langs=("en", "fr"))
async def home_version(p):
    """What is new opens from its badge, by any means, and closes."""
    await p.open("/")
    await p.click(".home-ver-btn")
    p.check(await p.count("#home-ver-pop li"), "a press on the badge shows what is new")
    p.check(await p.attr(".home-ver-btn", "aria-expanded") == "true", "the badge says it is open")
    await p.click("#home-sample-h")
    p.check(not await p.count("#home-ver-pop li"), "a press elsewhere closes it")
    p.check(await p.attr(".home-ver-btn", "aria-expanded") == "false", "the badge says it is closed")
    if not p.phone:
        await p.hover(".home-ver-btn")
        p.check(await p.count("#home-ver-pop li"), "the mouse over the badge shows what is new")
        await p.hover(".home-title")
        p.check(not await p.count("#home-ver-pop li"), "and hides it when it leaves")
    await p.run("() => document.querySelector('.home-ver-btn').focus()")
    await p.press("Enter")
    p.check(await p.count("#home-ver-pop li"), "Enter on the badge shows what is new")
    await p.press("Escape")
    p.check(not await p.count("#home-ver-pop li"), "Escape hides it")
    await p.click(".home-ver-btn")
    if not await p.count(".hv-all"):
        await p.click(".home-ver-btn")
    await p.click(".hv-all")
    p.check(await p.view() == "view-changelog", "the last line leads to the whole list")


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
