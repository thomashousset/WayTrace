"""The letters of the report, and the keyboard from page to page."""
from bench import journey

ACME = "acme-industries.example"
_ROWS = "#r2-main .r2-row"


@journey(sizes=("desktop",), langs=("en", "fr"))
async def letters_only_on_the_report(p):
    """A letter acts on the report only, never on a choice; a row is one stop of Tab; / finds the field of the view."""
    await p.open("/")
    await p.run("() => document.activeElement.blur()")
    await p.press("?", keeps_place=False)
    p.check(not await p.count("#kb-overlay.visible"), "? opens nothing away from a report")
    # The keyboard follows to the page it opened: its title, which a reader says.
    await p.click(".home-search-input")
    await p.write(ACME)
    await p.press("Enter")
    await p.see("#scope-adv")
    p.check(await p.js("document.activeElement.id") == "scope-domain", f"the title of the new page has the keyboard, not {await p.focus()}")
    # A letter pressed on a choice of the scan leaves the choice and the page as they were.
    await p.run("() => document.querySelector('#scope-depth-rows input:checked').focus()")
    depth = await p.js("document.querySelector('#scope-depth-rows input:checked').value")
    for key in ("h", "n", "t", "?"):
        await p.press(key)
        p.check(await p.view() == "view-scope" and not await p.count("#kb-overlay.visible"), f"{key} on a choice of the scan does nothing")
    p.check(await p.js("document.querySelector('#scope-depth-rows input:checked').value") == depth, "the choice is the same")
    await p.open("/s/{report}?cat=emails")
    await p.see(_ROWS)
    # Ticked, the values keep the letters of the report.
    await p.click(_ROWS + " .r2-sel")
    p.check("r2-sel" in await p.focus(), "the box ticked has the keyboard")
    await p.press("v")
    p.check(await p.count("#r2-main .r2-rev") == 1, "v marks the value ticked")
    # After its box, a row is one stop: its detail, named by its value.
    await p.press("Tab")
    p.check("r2-open" in await p.focus(), f"after the box, the detail of the row, not {await p.focus()}")
    name, value = await p.js("document.activeElement.getAttribute('aria-label')"), await p.text(_ROWS + " .r2-val-text")
    p.check(value[:20] in name, f"its name says the value: {name}")
    await p.press("Tab")
    p.check("r2-sel" in await p.focus(), f"then the box of the next row, not {await p.focus()}")
    # A view with a field of its own: / goes there.
    await p.click("#r2-vbtn-urls")
    await p.see("#u-q")
    await p.run("() => document.activeElement.blur()")
    await p.press("/")
    p.check(await p.js("document.activeElement.id") == "u-q", f"/ goes to the field of the URLs, not {await p.focus()}")


async def _window(p, width: int) -> None:
    await p.tab.firefox.send("browsingContext.setViewport", {"context": p.tab.context, "viewport": {"width": width, "height": 900}})


@journey(sizes=("desktop",), langs=("en", "fr"))
async def back_at_every_width(p):
    """From 360 to 1440px: a step from value to value and back, by Back where the detail covers the list; the line read, the panel of the keys."""
    for width in (360, 390, 768, 1024, 1280, 1440):
        await _window(p, width)
        await p.type_address("/s/{report}?cat=emails")
        await p.open_row(8)
        await p.see("#finding-drawer.open .fd-val")
        start = await p.text("#fd-body .fd-hero-value")
        await p.click("#fd-body .fd-cooccur-item")
        p.check(await p.run("() => { const r = document.getElementById('fd-back').getBoundingClientRect(); return r.width > 0 && r.left >= 0 && r.right <= innerWidth; }"),
                f"{width}px: the way back is in sight")
        await p.shot(f"{width}-trail")
        # Where the detail covers the list (narrower than 1180 px), Back takes
        # the step the link takes, then closes it; beside the list, the link.
        covers = await p.js("!_fdDocked()")
        if covers:
            await p.back()
        else:
            await p.click("#fd-back")
        p.check(await p.text("#fd-body .fd-hero-value") == start, f"{width}px: back to the value before")
        await p.shot(f"{width}-back")
        if covers:
            await p.back()
            p.check(not await p.count("#finding-drawer.open") and await p.view() == "view-results", f"{width}px: then Back closes the detail, on the report")
        else:
            await p.click("#finding-drawer .tl-close-btn")
        p.check(await p.text(_ROWS + ".was-open .r2-val-text") == start, f"{width}px: the line read stays marked")
        await p.shot(f"{width}-closed")
        await p.run("() => showKbHelp()")
        await p.see("#kb-overlay.visible .kb-panel")
        p.check(await p.run("() => { const r = document.querySelector('#kb-overlay .kb-panel').getBoundingClientRect(); return r.left >= 0 && r.right <= innerWidth && r.top >= 0 && r.bottom <= innerHeight; }"),
                f"{width}px: the panel of the keys holds in the window")
        await p.shot(f"{width}-keys")
        await p.press("Escape", keeps_place=False)
