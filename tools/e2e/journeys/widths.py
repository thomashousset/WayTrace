"""The room each view of a report gives what it is about, at the widths of a
laptop and of a tablet, with the detail of a value open beside it or not."""
from bench import journey

# The widest column of the findings, the one the value takes.
_COLUMNS = """() => { const out = {};
  for (const th of document.querySelectorAll('#r2-main table.findings > thead th')) out[th.className.split(' ')[0]] = Math.round(th.getBoundingClientRect().width);
  return out; }"""

# What the line of each view is about: the page of an event, the address of
# a page, the values a card gathers, the address of a URL.
_MAIN = {"activity": ".tl-ev tbody td.tl-page", "changes": ".ph-dt tbody td.ph-c-page",
         "cards": ".cd-all tbody td.cd-c-ids:not([data-zero], :empty)", "urls": ".u-dt tbody td.u-addr"}


async def _window(p, width: int) -> None:
    await p.tab.firefox.send("browsingContext.setViewport", {"context": p.tab.context, "viewport": {"width": width, "height": 900}})


async def _report(p, route: str, opened: bool) -> None:
    await p.type_address(route.replace("{report}", p.ids["report"]))
    await p.see("#r2-main .r2-row")
    if opened:
        await p.open_row(2)
        await p.see("#finding-drawer.open")


@journey(langs=("en", "fr"), sizes=("desktop",))
async def report_value_at_laptop_widths(p):
    """At 1280 and 1440px, the detail closed and open, a long list and a grouped one: the value is the widest column, the state stays, a column that says the same on every line goes first; the List view keeps the state and the dates."""
    for width in (1280, 1440):
        await _window(p, width)
        for route in ("/s/{report}", "/s/{report}?cat=emails&g=page", "/s/{report}?cat=subdomains"):
            for opened in (False, True):
                await _report(p, route, opened)
                cols = await p.run(_COLUMNS)
                value = cols.pop("c-val", 0)
                said = f"{width}px, {route}, detail {'open' if opened else 'closed'}"
                p.check(value >= 200, f"{said}: the value has {value}px")
                p.check(all(value > w for w in cols.values()), f"{said}: a column is wider than the value: {cols}")
                # Going through the keys with the detail open, which are still there.
                p.check(cols.get("c-state", 0) >= 60, f"{said}: the state has {cols.get('c-state', 0)}px")
                if opened and "subdomains" in route:
                    p.check(not cols.get("c-note"), f"{said}: “html” on every line still takes {cols.get('c-note')}px")
        await _report(p, "/s/{report}", True)
        await p.click("#r2-display > summary")
        await p.click("#r2-display input[data-dsp=view][value=list]")
        await p.press("Escape")
        seen = await p.run("""() => [...document.querySelector('#r2-main .r2-row').children]
          .filter(td => td.checkVisibility({ visibilityProperty: true }) && td.getBoundingClientRect().width > 0).map(td => td.classList[0])""")
        p.check({"c-state", "c-first", "c-last"} <= set(seen), f"{width}px, the List view: {seen}")
        await p.click("#r2-display > summary")
        await p.click("#r2-display [data-dsp-reset]")
        await p.press("Escape")


@journey(langs=("en", "fr"), sizes=("desktop",))
async def report_views_at_every_width(p):
    """The timeline, the pages changed, the cards and the URLs, from a tablet to a laptop, the detail open or not: what a line is about is never squeezed."""
    for width, opened in ((820, False), (1024, False), (1200, False), (1280, False), (1280, True), (1440, True)):
        await _window(p, width)
        await _report(p, "/s/{report}", opened)
        for view, cell in _MAIN.items():
            await p.click(f"#r2-vbtn-{view}")
            await p.until(f"!!document.querySelector('#r2-main {cell}')", f"{view}: its lines")
            room = await p.run("""c => { const e = document.querySelector('#r2-main ' + c), s = getComputedStyle(e);
              return Math.round(e.getBoundingClientRect().width - parseFloat(s.paddingLeft) - parseFloat(s.paddingRight)); }""", cell)
            p.check(room >= 140, f"{width}px, detail {'open' if opened else 'closed'}, {view}: {room}px for what the line is about")


@journey(langs=("en", "fr"), sizes=("desktop",))
async def compare_and_report_on_every_width(p):
    """The table of the two scans compared, from a tablet up, whole on screen; on a wide screen the bar, the comparison and the title of the drawing on one edge."""
    route = "/compare/{report}/{report2}".replace("{report2}", p.ids["report2"]).replace("{report}", p.ids["report"])
    for width in (700, 820, 1920):
        await _window(p, width)
        await p.type_address(route)
        await p.see("#cmp-body .cmp-scans")
        hidden = await p.js("(() => { const b = document.querySelector('#cmp-body .cmp-scans').closest('.sc-wide'); return b.scrollWidth - b.clientWidth; })()")
        p.check(hidden <= 0, f"{width}px: {hidden}px of the two scans out of sight")
        edges = await p.js("[document.querySelector('.nav-brand'), document.querySelector('#cmp-body')].map(e => Math.round(e.getBoundingClientRect().left))")
        p.check(edges[0] == edges[1], f"{width}px: the bar starts at {edges[0]}px, the comparison at {edges[1]}px")
    await _window(p, 2560)
    await _report(p, "/s/{report}", False)
    edges = await p.js("['#view-results h1', '.st-head h2'].map(c => Math.round(document.querySelector(c).getBoundingClientRect().left))")
    p.check(edges[0] == edges[1], f"2560px: the report starts at {edges[0]}px, the title of its drawing at {edges[1]}px")


@journey(langs=("en", "fr"), sizes=("phone",))
async def phone_rows_keep_to_the_screen(p):
    """At 360 and 390px: what a card gathers ends on screen, the lists of the URLs too, the sorting of a value has its own line under the copies, the bar of a selection keeps to the foot."""
    report = p.ids["report"]
    for width in (360, 390):
        await p.tab.firefox.send("browsingContext.setViewport", {"context": p.tab.context, "viewport": {"width": width, "height": 740}})
        await p.type_address(f"/s/{report}?view=cards")
        await p.see("#r2-main .cd-row")
        right = await p.js("Math.max(...[...document.querySelectorAll('#r2-main td.cd-c-ids')].map(e => Math.round(e.getBoundingClientRect().right)))")
        p.check(right <= width, f"{width}px: what a card gathers ends at {right}px")
        await p.type_address(f"/s/{report}?view=urls")
        await p.see("#r2-main .u-row")
        right = await p.js("Math.max(...[...document.querySelectorAll('#r2-main .u-row2 select')].map(e => Math.round(e.getBoundingClientRect().right)))")
        p.check(right <= width, f"{width}px: a list of the URLs ends at {right}px")
        # A value that can be followed, and one that cannot.
        for query in ("?cat=emails", "?cat=api_keys"):
            await p.type_address(f"/s/{report}{query}")
            await p.see("#r2-main .r2-row")
            await p.open_row(0)
            await p.see("#finding-drawer.open .fd-case-b .seg-opt")
            at = await p.js("""(() => { const v = document.querySelector('#finding-drawer .fd-val'), a = v.querySelector('.fd-acts'), c = v.querySelector('.fd-case-b'), box = (e) => e.getBoundingClientRect();
              return { left: Math.round(box(c).left - box(v).left), under: box(c).top >= box(a).bottom, lines: new Set([...c.children].map(e => Math.round(box(e).top))).size,
                       right: Math.round(Math.max(...[...a.children, ...c.children].map(e => box(e).right))), first: a.firstElementChild.matches('.fd-cite') }; })()""")
            p.check(at["first"], f"{width}px, {query}: the proof is the first button")
            p.check(at["under"] and at["left"] == 0, f"{width}px, {query}: the sorting starts {at['left']}px from the edge, under the copies: {at}")
            p.check(at["lines"] == 1, f"{width}px, {query}: the sorting takes {at['lines']} lines")
            p.check(at["right"] <= width, f"{width}px, {query}: a button ends at {at['right']}px")
        await p.type_address(f"/s/{report}")
        await p.see("#r2-main .r2-row")
        await p.click("#r2-main .r2-row .r2-sel")
        await p.see("#r2-selbar:not([hidden])")
        high = await p.js("Math.round(document.getElementById('r2-selbar').getBoundingClientRect().height)")
        p.check(high <= 150, f"{width}px: the bar of a selection is {high}px high")
        p.check(await p.count("#r2-selbar .btn", p.say("timeline", "chronologie")), f"{width}px: the selection is still followed in the timeline")


@journey(langs=("en", "fr"), sizes=("phone",))
async def phone_fields_and_links_to_the_finger(p):
    """Under a finger: a field typed in is at 16px, a link to a capture is tall enough to press, the launch bar keeps to its line, an example in a field ends with dots."""
    report = p.ids["report"]
    await p.type_address(f"/s/{report}?cat=emails")
    await p.see("#r2-main .r2-row")
    await p.open_row(0)
    await p.click("#finding-drawer [data-fk='case:note']")
    await p.see("#fd-case-n")
    for field in ("#domain-input", "#fd-case-n", "#setup-name"):
        size = await p.js(f"(e => e ? parseFloat(getComputedStyle(e).fontSize) : 16)(document.querySelector('{field}'))")
        p.check(size >= 16, f"{field} is at {size}px: the phone zooms in on it")
    high = await p.js("Math.min(...[...document.querySelectorAll('#finding-drawer .fd-dl dd a')].map(a => a.getBoundingClientRect().height))")
    p.check(high >= 30, f"a date of the detail is {high:.0f}px high to the finger")
    await p.type_address("/scope/acme-industries.example")
    await p.click("#scope-histogram .yr[data-y='2012']")
    await p.see("#scope-histogram .yr.is-out")
    high = await p.js("Math.round(document.getElementById('scope-output').getBoundingClientRect().height)")
    p.check(high <= 120, f"with few pages to read, the launch bar is {high}px high")
    await p.type_address("/history")
    await p.see("#ms-q")
    p.check(await p.js("getComputedStyle(document.getElementById('ms-q')).textOverflow") == "ellipsis", "the example of the search of the scans ends with dots")


# Whether the element with the focus can be seen: a point of it that is not
# under something else.
_SEEN = """() => { const e = document.activeElement; if (!e || e === document.body) return null; const r = e.getBoundingClientRect();
  for (const fx of [.1, .5, .9]) for (const fy of [.1, .5, .9]) { const x = r.left + r.width * fx, y = r.top + r.height * fy;
    if (x < 0 || y < 0 || x >= innerWidth || y >= innerHeight) continue; const h = document.elementFromPoint(x, y); if (h && (h === e || e.contains(h) || h.contains(e))) return true; }
  return __bench.name(e); }"""


@journey(langs=("en",), sizes=("desktop",))
async def focus_and_bars_that_stick(p):
    """Back up a report with Shift+Tab: what has the focus is never under the bars that stick; the launch bar of a scan does not take half of a low window."""
    await p.type_address("/s/{report}")
    await p.see("#r2-main .r2-row")
    await p.run("() => { const b = document.querySelectorAll('#r2-main .r2-row .r2-sel')[30]; b.scrollIntoView({ block: 'center', behavior: 'instant' }); b.focus({ preventScroll: true }); }")
    hidden = []
    for _ in range(50):
        await p.tab.keys("Shift+Tab")
        await p.pause(0.1)
        seen = await p.run(_SEEN)
        if seen is not True and seen is not None:
            hidden.append(seen)
    p.check(not hidden, f"{len(hidden)} of 50 under a bar: {hidden[:3]}")
    # 1280 by 720 at 200%.
    await p.tab.firefox.send("browsingContext.setViewport", {"context": p.tab.context, "viewport": {"width": 640, "height": 360}})
    await p.type_address("/scope/acme-industries.example")
    await p.see("#scope-output")
    over = await p.js("(() => { const r = document.getElementById('scope-output').getBoundingClientRect(); return Math.round(Math.max(0, Math.min(r.bottom, innerHeight) - Math.max(r.top, 0))); })()")
    p.check(over < 120, f"640x360: the launch bar covers {over}px of 360")


# The right edge of the words of an element, not of its box.
_WORDS_RIGHT = """e => { const r = document.createRange(), w = document.createTreeWalker(e, NodeFilter.SHOW_TEXT); let n, right = null;
  while ((n = w.nextNode())) if (n.textContent.trim()) { r.selectNodeContents(n); right = Math.max(right ?? -1e9, r.getBoundingClientRect().right); }
  return right; }"""


@journey(langs=("en", "fr"), sizes=("desktop",))
async def report_heads_and_small_words(p):
    """A head over its numbers, words to read at 13px at least and not in the palest grey, the mark of Never in 200 level with its word."""
    report = p.ids["report"]
    await p.type_address(f"/s/{report}?view=urls")
    await p.see("#r2-main .u-row")
    gap = await p.run(f"""() => {{ const right = {_WORDS_RIGHT};
      const th = document.querySelector('#r2-main .u-dt thead th.t-right'), i = [...th.parentNode.children].indexOf(th);
      const td = document.querySelector('#r2-main .u-dt tbody tr.u-row').children[i];
      return Math.round(right(td) - right(th)) || 0; }}""")
    p.check(abs(gap) <= 2, f"the head of the captures ends {gap}px from its numbers")
    mark = await p.js("(e => e ? [e.getBoundingClientRect().height, getComputedStyle(e).borderTopWidth] : null)(document.querySelector('#r2-main .st-word .glyph-never'))")
    p.check(mark is None or mark[0] <= 2, f"the mark of Never in 200 is a box {mark}, its line at its top")
    await p.type_address(f"/s/{report}?view=text")
    await p.see("#r2-pagesearch:not([hidden]) .ps-say")
    size = await p.js("parseFloat(getComputedStyle(document.querySelector('#r2-pagesearch .ps-say')).fontSize)")
    p.check(size >= 13, f"the line of the search of the pages is at {size}px")
    await p.type_address(f"/s/{report}?tier=LEAK")
    await p.see("#r2-main .r2-row")
    said = await p.js("""(() => { const probe = document.createElement('i'); probe.style.color = 'var(--text-dim)'; document.body.append(probe);
      const c = getComputedStyle(probe).color; probe.remove(); const k = document.querySelector('#r2-tokens .token-k'); return [c, k ? getComputedStyle(k).color : null]; })()""")
    p.check(said[1] == said[0], f"the name of a filter in force is in {said[1]}, not in that of the text beside it ({said[0]})")
    await p.type_address(f"/s/{report}")
    await p.see("#r2-main .r2-more")
    more = await p.js("(e => [parseFloat(getComputedStyle(e).fontSize), getComputedStyle(e).color])(document.querySelector('#r2-main .r2-more'))")
    p.check(more[0] >= 13 and more[1] == said[0], f"where the list stops is said at {more[0]}px in {more[1]}")


@journey(langs=("en", "fr"), sizes=("desktop",))
async def highlights_states_and_home_at_every_width(p):
    """From 360 to 1440px: the highlights keep their months on screen, a value removed with captures since that nobody read says so, and the examples of the home page keep to the window."""
    report = p.ids["report"]
    for width in (360, 390, 768, 1024, 1280, 1440):
        await _window(p, width)
        await p.type_address(f"/s/{report}?view=marks")
        await p.see("#r2-main .mk .mk-go")
        right = await p.js("Math.max(document.documentElement.scrollWidth, ...[...document.querySelectorAll('#r2-main .mk-p')].map(e => Math.round(e.getBoundingClientRect().right)))")
        p.check(right <= width, f"{width}px: the highlights end at {right}px")
        p.check(await p.js("[...document.querySelectorAll('#r2-main .mk-p')].filter(e => e.textContent.trim()).length") > 20, f"{width}px: the highlights are dated")
        await p.shot(f"marks-{width}")
        await p.type_address(f"/s/{report}?cat=api_keys")
        await p.see("#r2-main .r2-row")
        n = await p.js("_r2CatList('api_keys').findIndex(f => _r2State(f) === 'removed' && (f.metadata || {}).unread)")
        p.check(n >= 0, f"{width}px: a key removed with captures since that nobody read")
        await p.open_row(max(n, 0))
        await p.see("#finding-drawer.open .fd-why", p.say("later capture", "plus récente"))
        if width == 360:
            p.check(not await p.js("_r2.findings.some(f => _r2State(f) === 'unread' && /missing|absente/.test(_r2StateSay(f)))"),
                    "no value is said not read again and missing at once")
        await p.shot(f"removed-{width}")
        await p.type_address("/")
        await p.see("#home-sample-rows .home-srow")
        right = await p.js("Math.max(document.documentElement.scrollWidth, ...[...document.querySelectorAll('#home-sample-rows .home-srow')].map(e => Math.round(e.getBoundingClientRect().right)))")
        p.check(right <= width, f"{width}px: the examples end at {right}px")
        await p.shot(f"home-{width}")
