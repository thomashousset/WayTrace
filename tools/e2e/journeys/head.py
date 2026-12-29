"""The head of a report, from a phone to a laptop: where its values come from
and until when, the actions on one line, and which scan it is once the head
is out of sight."""
from bench import journey

_WIDTHS = (360, 390, 768, 1024, 1280, 1440)

# What of the head ends past the window: a box that holds it cuts it off unseen.
_PAST = """() => [...document.querySelectorAll('#view-results .results-header *')].filter(e => e.checkVisibility() && e.getBoundingClientRect().right > innerWidth + 1)
  .map(e => e.tagName + '.' + e.className + ' ' + Math.round(e.getBoundingClientRect().right)).slice(0, 3)"""

# Where the page is, where its first row is, and whether the bar names the scan.
_ROW = "[scrollY, document.querySelector('#r2-main .r2-row').getBoundingClientRect().top, document.getElementById('r2-where').checkVisibility({ visibilityProperty: true })]"
# Scrolled that far, the bottom of the head is that far under the navigation.
_EDGE = """d => Math.round(document.querySelector('#view-results .results-header').getBoundingClientRect().bottom + scrollY
  - parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--h-nav')) - d)"""

# The lines the actions of the head take, and how far right the last one ends.
_ACTIONS = """() => { const all = [...document.querySelectorAll('#view-results .results-actions > *')].filter(e => __bench.shown(e)).map(e => e.getBoundingClientRect());
  return { lines: new Set(all.map(r => Math.round(r.top))).size, right: Math.round(Math.max(...all.map(r => r.right))) }; }"""


@journey(langs=("en", "fr"), sizes=("desktop",))
async def report_head_at_every_width(p):
    """At 360, 390, 768, 1024, 1280 and 1440px: the archive and the end of the scan said, the details open within the window, the actions on one line and first for the Tab key, the scan named in the bar once the head is gone, and the rows still as it comes."""
    for width in _WIDTHS:
        await p.tab.firefox.send("browsingContext.setViewport", {"context": p.tab.context, "viewport": {"width": width, "height": 900}})
        await p.type_address("/s/" + p.ids["report"])
        await p.see("#r2-main .r2-row")
        # Its words, a box of their own or not (display: contents on a phone).
        line = await p.js("[...document.querySelectorAll('#res-meta .rm-line > *')].filter(e => e.checkVisibility()).map(e => e.textContent).join(' · ')")
        p.check("Wayback Machine" in line, f"{width}px: the archive is named: {line}")
        p.check(p.say("expires ", "expire le ") in line, f"{width}px: the end of the scan is said: {line}")
        acts = await p.run(_ACTIONS)
        p.check(acts["lines"] == 1 and acts["right"] <= width, f"{width}px: the actions take {acts['lines']} line(s) and end at {acts['right']}px")
        await p.shot(f"{width}-head")
        # Open, the details of the scan keep the head within the window.
        await p.click(".r2-scandetails > summary")
        await p.see(".r2-scandetails[open]")
        past = await p.run(_PAST)
        p.check(not past, f"{width}px: the head with its details open ends past the window: {past}")
        await p.shot(f"{width}-details")
        await p.click(".r2-scandetails > summary")
        # Below the name, the Tab key meets the actions before the facts.
        await p.run("() => { const h = document.getElementById('res-domain'); h.tabIndex = -1; h.focus(); }")
        await p.press("Tab")
        p.check(await p.js("!!document.activeElement.closest('#view-results .results-actions')"), f"{width}px: the first stop after the name is an action")
        if width >= 640:
            # As the head goes and the bar names the scan, the rows move with the page and no more.
            seen = []
            for d in (6, -4):
                await p.run("y => window.scrollTo({ top: y, behavior: 'instant' })", await p.run(_EDGE, d))
                await p.pause(0.4)
                seen.append(await p.js(_ROW))
            (y0, row0, on0), (y1, row1, on1) = seen
            p.check(not on0 and on1, f"{width}px: the bar names the scan as the head goes: {seen}")
            p.check(abs((row1 - row0) + (y1 - y0)) < 1, f"{width}px: scrolled {y1 - y0}px, the rows moved {row0 - row1:.0f}px")
        await p.run("() => { const q = document.getElementById('r2-query'); window.scrollTo({ top: q.getBoundingClientRect().top + scrollY + 400, behavior: 'instant' }); }")
        await p.pause(0.4)
        where = await p.js("(e => e && e.checkVisibility({ visibilityProperty: true }) ? e.textContent : '')(document.getElementById('r2-where'))")
        if width < 640:
            p.check(not where, f"{width}px: a phone's bar does not stick and names nothing: {where}")
        else:
            p.check(where.startswith("acme-industries.example · " + p.say("scan of ", "scan du ")), f"{width}px: the bar names the scan: {where!r}")
            top = await p.js("Math.round(document.getElementById('r2-query').getBoundingClientRect().top)")
            p.check(top < 60, f"{width}px: the bar sticks under the navigation, at {top}px")
        await p.shot(f"{width}-scrolled")
        await p.run("() => window.scrollTo({ top: 0, behavior: 'instant' })")
        await p.pause(0.4)
        p.check(await p.js("!document.getElementById('r2-where').checkVisibility({ visibilityProperty: true })"), f"{width}px: back at the top, the head says it again")
