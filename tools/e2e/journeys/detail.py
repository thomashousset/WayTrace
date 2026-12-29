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
    await p.click("#fd-body .fd-acts .fd-copy")
    p.check((await p.clipboard()).strip() == first.strip(), "Copy copies the value")
    await p.click("#fd-body .fd-acts .fd-cite")
    p.check((await p.clipboard()).startswith(first.strip() + "\n"), "Copy proof copies the value, then where it was seen")
    await p.press("Escape", keeps_place=False)
    p.check(not await p.count("#finding-drawer.open"), "Escape closes the detail")
    p.check(await p.text(_ROWS + ".was-open .r2-val-text") == first, "the line just read stays marked")
    await p.shot("closed")
    await p.run("() => document.querySelector('#r2-main .r2-row .r2-open').focus()")
    # On the line by the keys, as one who reads with them: not by a script.
    await p.press("Tab", "Shift+Tab")
    await p.press("Enter")
    await p.see("#finding-drawer.open .fd-val")
    await p.until("document.activeElement.matches('#fd-body .fd-hero-value')", "the keyboard on the value, not on the whole detail")
    p.check(await p.js("getComputedStyle(document.activeElement).outlineStyle") != "none", "and the value shows the ring of the keyboard")
    one = await p.text(_VALUE)
    await p.press("j", keeps_place=False)
    p.check(await p.text(_VALUE) != one, "j goes on from the value to the next")
    p.check("fd-hero-value" in await p.focus(), "and the keyboard stays on the value")
    # A click on the words of the detail, then j: the next value, as before.
    two = await p.text(_VALUE)
    await p.click("#fd-body .fd-dl dt")
    await p.press("j", keeps_place=False)
    p.check(await p.text(_VALUE) != two, "j goes on after a click in the text of the detail")
    await p.press("Escape")
    p.check("r2-open" in await p.focus(), "the keyboard is back on the line it opened")


@journey(langs=("en", "fr"))
async def detail_follow_and_back(p):
    """From a value to those it is tied to and back, by the link or by Back; to its page; to a group, read from its top."""
    await p.open("/s/{report}?cat=emails")
    # A row in the middle of the list: a place to come back to.
    await p.open_row(8)
    await p.see("#finding-drawer.open .fd-val")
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
    await p.shot("trail")
    # On a phone Back takes the step the link takes, and the link stays in sight.
    for k, value in enumerate(reversed(trail[:-1])):
        if p.phone and k % 2 == 0:
            await p.back()
            p.check(await p.count("#finding-drawer.open"), "Back after a step from value to value keeps the detail")
        else:
            await p.click("#fd-back")
        p.check(await p.text(_VALUE) == value, "Back returns to the value before")
    p.check(not await p.count("#fd-back"), "no way back from where one started")
    if p.phone:
        await p.back()
        p.check(not await p.count("#finding-drawer.open"), "then Back closes the detail")
        p.check("cat=emails" in await p.hash() and await p.view() == "view-results", "and stays on the list")
        # Forward after Back takes no step back. After the arrow to the next
        # row the way back starts from that row: one Back closes the detail.
        await p.open_row(8)
        await p.see("#finding-drawer.open .fd-val")
        for _ in trail[1:]:
            await p.click("#fd-body .fd-cooccur-item")
        await p.back()
        await p.run("() => history.forward()")
        await p.pause(0.5)
        now = await p.text(_VALUE)
        p.check(now == trail[-2], f"Forward after Back stays on {trail[-2]}, not {now}")
        await p.click("#finding-drawer .tl-btn[onclick='report2Step(1)']")
        await p.shot("next-row")
        await p.back()
        p.check(not await p.count("#finding-drawer.open"), "after the arrow to the next row, one Back closes the detail")
        await p.shot("next-row-back")
        await p.open_row(8)
        await p.see("#finding-drawer.open .fd-val")
    # Everything seen with it, by the keyboard; the captures stay as they were.
    more = "#fd-body button[onclick='report2NearAll(\"near\")']"
    if await p.count(more):
        n, caps = await p.count("#fd-body .is-near tr"), await p.count("#fd-body .fd-caps li")
        await p.run("c => { const b = __bench.find(c, null).pop(); b.scrollIntoView(); b.focus(); }", more)
        await p.press("Enter")
        p.check(await p.count("#fd-body .is-near tr") > n, "the rest of the list comes")
        p.check(await p.count("#fd-body .fd-caps li") == caps, "and no other list with it")
    # The rest of the captures, and of them alone.
    more = "#fd-body button[onclick='report2NearAll(\"caps\")']"
    if await p.count(more):
        near, caps = await p.count("#fd-body .is-near tr"), await p.count("#fd-body .fd-caps li")
        await p.click(more)
        p.check(await p.count("#fd-body .fd-caps li") > caps, "the rest of the captures comes")
        p.check(await p.count("#fd-body .is-near tr") <= near, "and not the values of the same captures")
    # Its page: the address changes to the changes of that page.
    await p.shot("before-its-page")
    await p.click("#fd-body a[onclick*='PageHistory.leave']")
    await p.until("location.hash.includes('view=changes')", "the address of the changes of its page", seconds=3)
    p.check(await p.attr("#r2-vbtn-changes", "aria-selected") == "true", "its page is what is shown")
    await p.shot("its-page")
    await p.back()
    p.check("cat=emails" in await p.hash() and "view=" not in await p.hash(), "Back returns to the list")
    if not await p.count("#finding-drawer.open"):
        await p.open_row(8)
        await p.see("#finding-drawer.open .fd-val")
    # A group becomes the filter of the report: another list, read from its
    # top. The smallest: a list shorter than the place left in this one.
    groups = "#fd-body .fd-gf"
    if await p.count(groups):
        k = await p.run("c => { const n = __bench.find(c, null).map(b => Number(b.closest('li').querySelector('.fd-gn').textContent.replace(/\\D/g, '')));"
                        " return n.indexOf(Math.min(...n)); }", groups)
        await p.run("(c, k) => __bench.find(c, null)[k].scrollIntoView({ block: 'center', behavior: 'instant' })", groups, k)
        y = await p.js("Math.round(scrollY)")
        await p.click(groups, nth=k)
        p.check(await p.value("#r2-filter"), "a group becomes the search")
        p.check(await p.count(_ROWS) > 0, "the search finds the group")
        p.check(await p.js("document.getElementById('r2-filter').getBoundingClientRect().top >= 0"
                           " && document.querySelector('#r2-main .r2-name').getBoundingClientRect().bottom <= innerHeight"),
                f"the new list is read from its top, its search in sight (scrollY {await p.js('Math.round(scrollY)')})")
        await p.shot("filtered")
        await p.back()
        p.check("cat=emails" in await p.hash(), "Back returns to the list one came from")
        back = await p.js("Math.round(scrollY)")
        p.check(abs(back - y) <= 40, f"where it was in it ({y}, then {back})")
        await p.shot("back-from-filtered")


@journey(langs=("en", "fr"))
async def detail_pivots(p):
    """Where to look a value up, after all the rest: links, what each learns, nothing at all for a secret."""
    await _detail(p, "?cat=subdomains")
    await p.see("#fd-body .fd-out tbody tr")
    heads = await p.texts("#fd-body > section > h3, #fd-body > section > .fd-h > h3")
    p.check(heads and heads[0].startswith(p.say("Captures that show it", "Captures qui la montrent")) and heads[-1] == p.say("Look elsewhere", "Chercher ailleurs"),
            f"the captures first, the services last: {heads}")
    links = await p.run("() => [...document.querySelectorAll('#fd-body a[target=_blank]')].map(a => [a.href, a.rel])")
    p.check(all(h.startswith("https://") and "noopener" in r and "noreferrer" in r for h, r in links), f"every link leaves without saying where from: {links[:3]}")
    await p.click("#fd-body .fd-out a")
    await p.until("true", "")
    p.check(len(p.tab.opened) == 1, "a press on a service opens one window")
    await p.tab.activate()
    await p.open("/s/{report}?cat=private_keys")
    await _detail(p, "?tier=LEAK")
    secret = await p.text(_VALUE)
    p.check(not await p.count("#fd-body h3", p.say("Look elsewhere", "Chercher ailleurs")), "a secret is offered no service, and no section says so")
    for link in await p.run("() => [...document.querySelectorAll('#fd-body .fd-out a')].map(a => decodeURIComponent(a.href))"):
        p.check(secret not in link, f"a secret is in no link: {link}")


@journey(essential=True, langs=("en", "fr"))
async def case_file(p):
    """States and notes: given, taken back, filtered, kept after a reload, seen in another tab."""
    await _detail(p)
    boxes = "[...document.querySelectorAll('#fd-case .fd-case-b button')].map(b => { const r = b.getBoundingClientRect(); return [Math.round(r.left), Math.round(r.right)]; })"
    unsorted = await p.js(boxes)
    for state in ("check", "kept", "aside"):
        await p.click(f"#fd-case [data-fk='case:{state}']")
        p.check(await p.attr(f"#fd-case [data-fk='case:{state}']", "aria-pressed") == "true", f"{state}: chosen")
        p.check(await p.js(boxes) == unsorted, f"{state}: no option has moved under the finger: {unsorted} then {await p.js(boxes)}")
        marks = await p.js("[...document.querySelectorAll('#fd-case .seg-opt')].map(b => getComputedStyle(b, '::before').content.includes('\u2713'))")
        p.check(marks == [s == state for s in ("check", "kept", "aside")], f"{state}: the one chosen, and it alone, is marked: {marks}")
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
        "menu": (lambda: p.click("#r2-display > summary"), "#r2-display[open]"),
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
        # On a phone the detail, the sheet and the export cover the report:
        # Back closes them first, and the report stays.
        if p.phone and name in ("detail", "sheet", "export"):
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


# What a width does to the head of the detail: the copies on a line, the
# sorting on its own under them, at the same place whatever the value, each
# button whole and inside the detail; the term, when there is one, after them.
_HEAD = """(last) => { const d = document.getElementById('finding-drawer'), v = d.querySelector('.fd-val'), a = v.querySelector('.fd-acts'), c = v.querySelector('.fd-case-b'), box = (e) => e.getBoundingClientRect();
  const tops = (l) => new Set([...l].map(e => Math.round(box(e).top))).size, seen = [...d.querySelectorAll('.fd-dl dt')].find(e => e.textContent === last), w = v.querySelector('[data-fk="tm-follow"]');
  return { first: a.firstElementChild.matches('.fd-cite'), under: box(c).top >= box(a).bottom - 1, left: Math.round(box(c).left - box(a).left), acts: tops(a.children), sort: tops(c.children),
           place: Math.round(box(c).top - box(a).top), term: !w || box(w).top >= box(c).bottom - 1,
           cut: [...a.children, ...c.children, ...(w ? [w] : [])].filter(b => box(b).right > box(d).right + 0.5 || b.scrollWidth > b.clientWidth + 1).map(b => b.textContent),
           seen: seen ? Math.round(box(seen.parentElement).bottom) : 0, high: innerHeight }; }"""


@journey(langs=("en", "fr"))
async def detail_at_every_width(p):
    """From 360 to 1440px, a value that can be watched and a secret: the proof first, the copies on their line, the sorting on its own, no word cut; on a phone the dates on the first screen."""
    for width in (360, 390) if p.phone else (768, 1024, 1280, 1440):
        await p.tab.firefox.send("browsingContext.setViewport", {"context": p.tab.context, "viewport": {"width": width, "height": 844 if p.phone else 900}})
        places = set()
        for query in ("?cat=emails", "?cat=api_keys"):
            await _detail(p, query)
            at = await p.run(_HEAD, p.say("Last seen", "Dernière vue"))
            said = f"{width}px, {query}"
            places.add(at["place"])
            p.check(at["first"], f"{said}: the proof is the first button")
            p.check(at["under"] and at["left"] == 0, f"{said}: the sorting has its own line, from the edge: {at}")
            p.check(at["sort"] == 1, f"{said}: the sorting takes {at['sort']} lines")
            p.check(at["acts"] == 1, f"{said}: the copies take {at['acts']} lines")
            p.check(at["term"], f"{said}: the term comes after the sorting: {at}")
            p.check(not at["cut"], f"{said}: cut or out of the detail: {at['cut']}")
            p.check(not p.phone or 0 < at["seen"] <= at["high"], f"{said}: the last date ends at {at['seen']}px of {at['high']}")
            await p.shot(f"{width}-{query[5:]}")
            await p.press("Escape", keeps_place=False)
        p.check(len(places) == 1, f"{width}px: the sorting stands at the same place under the copies for both values: {places}")
