"""The detail of a value: what it says, where it leads, the case file."""
from bench import journey

_ROWS = "#r2-main .r2-row"
_VALUE = "#fd-body .fd-hero-value"


async def _detail(p, query="?cat=api_keys", nth=0):
    await p.open("/s/{report}" + query)
    await p.open_row(nth)
    await p.see("#finding-drawer.open .fd-val")


@journey(essential=True, langs=("en", "fr"))
async def detail_of_a_value(p):
    """Open a value, go on to the next, copy it, close it, find one's place again."""
    await _detail(p)
    await p.shot("open")
    await p.covered("#finding-drawer")
    first = await p.text(_VALUE)
    p.check(first == await p.text(_ROWS + ".is-open .r2-val-text"), "the line of the open value is marked")
    await p.click("#finding-drawer button[onclick='report2Step(1)']")
    second = await p.text(_VALUE)
    p.check(second != first, "the next value")
    await p.click("#finding-drawer button[onclick='report2Step(-1)']")
    p.check(await p.text(_VALUE) == first, "and back")
    await p.click("#fd-body .fd-val > .btn")
    p.check((await p.clipboard()).strip() == first.strip(), "Copy copies the value")
    await p.press("Escape", keeps_place=False)
    p.check(not await p.count("#finding-drawer.open"), "Escape closes the detail")
    await p.run("() => document.querySelector('#r2-main .r2-row .r2-open').focus()")
    await p.press("Enter")
    await p.see("#finding-drawer.open .fd-val")
    await p.press("Escape")
    p.check("r2-open" in await p.focus(), "the keyboard is back on the line it opened")


@journey(langs=("en", "fr"))
async def detail_follow_and_back(p):
    """From a value to those it is tied to, and all the way back."""
    await _detail(p, "?cat=emails")
    start = await p.text(_VALUE)
    trail = [start]
    for _ in range(3):
        if not await p.count("#fd-body .fd-cooccur-item"):
            break
        await p.click("#fd-body .fd-cooccur-item")
        now = await p.text(_VALUE)
        p.check(now != trail[-1], "the value pressed is the one shown")
        trail.append(now)
        p.check(await p.count("#fd-back"), "a way back is offered")
    p.need(len(trail) > 1, "a value is tied to others")
    for value in reversed(trail[:-1]):
        await p.click("#fd-back")
        p.check(await p.text(_VALUE) == value, "Back returns to the value before")
    p.check(not await p.count("#fd-back"), "no way back from where one started")
    # Everything seen with it, by the keyboard.
    more = "#fd-body button[onclick='report2NearAll()']"
    if await p.count(more):
        n = await p.count("#fd-body .is-near tr")
        await p.run("c => { const b = __bench.find(c, null).pop(); b.scrollIntoView(); b.focus(); }", more)
        await p.press("Enter")
        p.check(await p.count("#fd-body .is-near tr") > n, "the rest of the list comes")
    # A group becomes the filter of the report.
    groups = "#fd-body .fd-gf"
    if await p.count(groups):
        await p.click(groups)
        p.check(await p.value("#r2-filter"), "a group becomes the search")
        p.check(await p.count(_ROWS) > 0, "the search finds the group")
        await p.back()
        p.check("cat=emails" in await p.hash(), "Back returns to the list one came from")


@journey(langs=("en", "fr"))
async def detail_pivots(p):
    """Where to look a value up: links, what each learns, nothing for a secret."""
    await _detail(p, "?cat=subdomains")
    await p.see("#fd-body .fd-out tbody tr")
    links = await p.run("() => [...document.querySelectorAll('#fd-body a[target=_blank]')].map(a => [a.href, a.rel])")
    p.check(all(h.startswith("https://") and "noopener" in r and "noreferrer" in r for h, r in links), f"every link leaves without saying where from: {links[:3]}")
    await p.click("#fd-body .fd-out a")
    await p.until("true", "")
    p.check(len(p.tab.opened) == 1, "a press on a service opens one window")
    await p.tab.activate()
    await p.open("/s/{report}?cat=private_keys")
    await _detail(p, "?tier=LEAK")
    secret = await p.text(_VALUE)
    for link in await p.run("() => [...document.querySelectorAll('#fd-body .fd-out a')].map(a => decodeURIComponent(a.href))"):
        p.check(secret not in link, f"a secret is in no link: {link}")


@journey(essential=True, langs=("en", "fr"))
async def case_file(p):
    """States and notes: given, taken back, filtered, kept after a reload, seen in another tab."""
    await _detail(p)
    for state in ("check", "kept", "aside"):
        await p.click(f"#fd-case [data-fk='case:{state}']")
        p.check(await p.attr(f"#fd-case [data-fk='case:{state}']", "aria-pressed") == "true", f"{state}: chosen")
        p.check(await p.count("#r2-main .r2-rev") == 1 or p.phone, f"{state}: written on the line")
    await p.click("#fd-case [data-fk='case:note']")
    p.check("fd-case-n" in await p.focus(), "the note has the focus")
    await p.write("Same account as 2012 <b>?</b>")
    await p.pause(700e-3)
    p.check(await p.value("#fd-case-n") == "Same account as 2012 <b>?</b>", "the note is what was typed")
    await p.press("Escape")
    p.check(await p.count("#finding-drawer.open"), "Escape leaves the note, not the detail")
    if p.phone:
        await p.click("#finding-drawer .tl-close-btn")
        await p.click("#r2-catbtn")
    await p.click("#r2-rail [data-fk^='case-r:']")
    p.check(await p.value("#r2-filter"), "a line of the case file is a term of the search")
    await p.reload()
    await p.see("#view-results.active #r2-main")
    p.check(await p.js("Object.keys(localStorage).some(k => /case/.test(k) && localStorage[k].includes('Same account'))"), "the note is kept in this browser")
    await p.open("/s/{report}?cat=api_keys")
    # Another tab of the same browser on the same report: it follows.
    other = await p.second_tab(f"/s/{p.ids['report']}?cat=api_keys")
    await other.see("#r2-main .r2-rev")
    await other.open_row(1)
    await other.click("#fd-case [data-fk='case:kept']")
    await p.tab.activate()
    await p.until("document.querySelectorAll('#r2-main .r2-rev').length === 2", "the decision made in the other tab")
    # On the second scan of the domain, the same values wear the same decisions.
    await p.open("/s/{report2}?cat=api_keys")
    p.check(await p.count("#r2-main .r2-rev") >= 1, "the case file goes from one scan of the domain to the next")


@journey(essential=True, langs=("en", "fr"))
async def back_with_something_open(p):
    """Back, or a link, while something is open over the page: it does not stay over the next one."""
    openers = {
        "detail": (lambda: p.open_row(), "#finding-drawer.open"),
        "export": (lambda: p.run("() => openExportDrawer()"), "#export-drawer.open"),
        "keys": (lambda: p.run("() => showKbHelp()"), "#kb-overlay.visible"),
        "menu": (lambda: p.click("#v2-download-btn"), "#v2-export-menu[open] .wt-menu-pop"),
    }
    if p.phone:
        openers["sheet"] = (lambda: p.click("#r2-catbtn"), "#r2-rail.is-open")
    for name, (opens, sign) in openers.items():
        await p.type_address("/history")
        await p.see("#my-scans .hist-row")
        await p.open("/s/{report}")
        await p.see("#r2-main .r2-row")
        await opens()
        await p.see(sign)
        await p.back()
        # On a phone the detail and the sheet cover the report: Back closes
        # them first, and the report stays.
        if p.phone and name in ("detail", "sheet"):
            p.check(await p.view() == "view-results" and not await p.count(sign), f"{name}: on a phone, Back closes it and stays on the report")
            await p.back()
        p.check(await p.view() == "view-history", f"{name}: Back leads to the page before")
        p.check(not await p.count(sign), f"{name}: it does not stay over the page before")
        await p.click("#my-scans .hist-row .row-link", nth=2)
        await p.see(".view.active h1")
        p.check(not await p.count(sign), f"{name}: nor over the next one")
    # Inside the report: the list under a detail that covers it is not what is seen.
    await p.type_address("/s/{report}")
    await p.see("#r2-main .r2-row")
    await p.click("#r2-vbtn-marks")
    await p.click("#r2-vbtn-cats")
    await p.open_row()
    await p.see("#finding-drawer.open")
    await p.back()
    if p.phone:
        p.check(not await p.count("#finding-drawer.open"), "on a phone, Back closes the detail that covers the page")
        p.check(await p.attr("#r2-vbtn-cats", "aria-selected") == "true", "and that is all it does")
        await p.back()
    p.check(await p.attr("#r2-vbtn-marks", "aria-selected") == "true" or not p.phone, "and goes back one step")
    if p.phone:
        # Closed by its own button, it leaves nothing in the history: Back goes back one step.
        await p.click("#r2-vbtn-cats")
        await p.open_row()
        await p.see("#finding-drawer.open")
        await p.click("#finding-drawer .tl-close-btn")
        await p.back()
        p.check(await p.attr("#r2-vbtn-marks", "aria-selected") == "true", "a detail closed by its button costs no Back")
        # Its step in the history once it is gone: after a reload, or Back then Forward.
        for gone in ("reload", "forward"):
            await p.type_address("/history")
            await p.see("#my-scans .hist-row")
            await p.open("/s/{report}")
            await p.open_row()
            await p.see("#finding-drawer.open")
            if gone == "reload":
                await p.reload()
                await p.see("#view-results.active #r2-main .r2-row")
            else:
                await p.back()
                # By the page: the step back it takes at once would leave
                # the browser's own Forward waiting for its entry.
                await p.run("() => history.forward()")
                await p.pause(0.5)
            p.check(not await p.count("#finding-drawer.open"), f"{gone}: the detail is not over the report")
            await p.back()
            p.check(await p.view() == "view-history", f"{gone}: one Back leads to the page before")
