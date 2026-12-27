"""Reports no synthetic site gives: hostile values, thousands of lines, no date."""
import csv
import io

from bench import journey

_JOB = {"url_id": "made-up-report-000000000", "status": "completed", "domain": "made-up.example",
        "created_at": "2026-10-01T00:00:00Z", "expires_at": "2027-10-01T00:00:00Z", "meta": {"snapshots_analyzed": 12, "pages_scraped": 12}}

_HOSTILE = ('x" onmouseover="window.__hit=1', "<img src=x onerror=window.__hit=2>", "javascript:window.__hit=3", "'); window.__hit=4; ('", "</script><script>window.__hit=5</script>",
            "=HYPERLINK(\"https://evil.example\")", "＝HYPERLINK(1)", "@SUM(1+1)", "a | b\n|---|\n# c", "‮gnp.exe", "${window.__hit=6}", "x`y``z", "é́́ \U0001f512", "a" * 4000)


async def _show(p, results, meta=None):
    """Put a finished scan on the page, as the poll of a scan does."""
    await p.open("/legal")
    job = {**_JOB, "results": results, "meta": {**_JOB["meta"], **(meta or {})}}
    await p.run("job => { location.hash = '#/s/' + job.url_id; }", job)
    await p.see(".pub-end")
    await p.run("job => { renderPublicScan(job); }", job)
    await p.see("#view-results.active #r2-main")
    await p.tab.settle()


def _row(value, first="2015-01", last="2024-06", n=2, **more):
    return {"value": value, "first_seen": first, "last_seen": last, "occurrences": n, **more}


@journey(langs=("en", "fr"), allow=(r"HTTP 404: GET /api/s/made-up",))
async def hostile_values(p):
    """What a page of twenty years ago may hold is text everywhere, and does nothing."""
    source = 'https://web.archive.org/web/20200101000000/http://made-up.example/"onerror="window.__hit=7"'
    rows = [_row(v, source_url=source, context=v[:300], source_page_id=1) for v in _HOSTILE]
    await _show(p, {"emails": rows, "html_comments": [_row(v) for v in _HOSTILE], "favicons": [_row("https://made-up.example/f.ico", source_url=source, md5="d41d8")],
                    "endpoints": [_row("/a/<b>b</b>?c='\"")],
                    "highlights": [{"severity": "LEAK", "category": "emails", "title": _HOSTILE[1], "values": [_HOSTILE[0]]}]})
    drawn = await p.run("() => [...document.querySelectorAll('#r2-main .r2-val-text')].map(e => e.textContent)")
    for value in _HOSTILE[:6]:
        p.check(value in drawn, f"written as it is: {value[:40]}")
    for view in ("activity", "urls", "text", "marks", "cats"):
        await p.click(f"#r2-vbtn-{view}")
    for i in range(len(_HOSTILE)):
        await p.open_row(i)
        p.check(await p.count("#finding-drawer.open"), f"the detail of value no. {i + 1} opens")
        if p.phone:
            await p.click("#finding-drawer .tl-close-btn")
    if not p.phone:
        await p.press("Escape", keeps_place=False)
        await p.hover("#r2-main .r2-val-text", nth=0)
    await p.fill("#r2-filter", "<img")
    await p.pause(0.25)     # the report is drawn again once the typing pauses
    p.check(await p.count("#r2-main .r2-row"), "a value with a tag is found by its text")
    await p.click("#r2-main .r2-copy")
    p.check((await p.clipboard()) in _HOSTILE, "and copied as it is")
    await p.click("#r2-filterx")
    await p.run("() => document.activeElement.blur()")
    await p.press("e", keeps_place=False)
    await p.click("#exp-format-group label:has(input[value=csv])")
    _, body = await p.download(p.click("#export-drawer .exp-footer .btn-primary"))
    cells = [c for r in csv.reader(io.StringIO(body.decode())) for c in r]
    p.check(not [c for c in cells if c[:1] in "=@+＝" and c], "no cell of the CSV is a formula")
    p.check(await p.js("window.__hit === undefined"), f"nothing ran: {await p.js('window.__hit')}")
    p.check(not await p.js("!!document.querySelector('#view-results img[src=x], #finding-drawer img[src=x], #view-results script')"), "nothing became a part of the page")


@journey(allow=(r"HTTP 404: GET /api/s/made-up",))
async def six_thousand_lines(p):
    """A category of six thousand values shown whole, the page still answering."""
    await _show(p, {"endpoints": [_row(f"/path/{i:05d}", n=6000 - i) for i in range(6000)]})
    p.check(await p.count("#r2-main .r2-row") == 200, "two hundred lines to start with")
    await p.run("() => { window.__late = 0; let t = performance.now(); (function f() { const n = performance.now(); window.__late = Math.max(window.__late, n - t); t = n; requestAnimationFrame(f); })(); }")
    await p.click("#r2-main .r2-morebtn", nth=1, budget=40)
    await p.until("document.querySelectorAll('#r2-main .r2-row').length === 6000", "all the lines", seconds=40)
    late = await p.js("Math.round(window.__late)")
    p.check(late < 2500, f"the page never stops answering for long ({late} ms)")
    await p.fill("#r2-filter", "/path/000")
    await p.pause(0.25)     # the report is drawn again once the typing pauses
    p.check(await p.count("#r2-main .r2-row") == 100, "the search follows")


@journey(langs=("en", "fr"), allow=(r"HTTP 404: GET /api/s/made-up",))
async def reports_with_holes(p):
    """No value, no date, no count: nothing is invented, nothing breaks."""
    await _show(p, {})
    await p.see("#r2-main .r2-noresults, #r2-main .r2-emptystate")
    await p.click("#r2-vbtn-activity")
    await _show(p, {"emails": [{"value": "a@made-up.example"}]}, {"snapshots_analyzed": 4800, "total_snapshots_found": 5200, "pages_scraped": None})
    p.check(" 0 " not in f" {await p.text('#res-meta')} ", "a count nobody wrote is not a zero")
    await p.click("#r2-vbtn-activity")
    p.check(len(await p.text("#r2-main")) > 5, "a timeline without a date says so")
    await p.click("#r2-vbtn-cats")
    await p.open_row()
    await p.see("#finding-drawer.open .fd-val")


@journey(sizes=("desktop",))
async def on_paper(p):
    """The rules of the printed page, put on the screen: dark on light under every theme."""
    await p.open("/s/{report}")
    await p.run("""() => { const sheet = new CSSStyleSheet();
        for (const s of document.styleSheets) for (const r of s.cssRules) if (r instanceof CSSMediaRule && r.conditionText === 'print') for (const x of r.cssRules) sheet.insertRule(x.cssText, sheet.cssRules.length);
        window.__paper = sheet.cssRules.length; document.adoptedStyleSheets = [sheet]; }""")
    p.need(await p.js("window.__paper") > 10, "the printed page has rules")
    themes = await p.js("Object.keys(THEME_PRESETS)")
    p.need(len(themes) > 20, "the themes are known")
    for theme in themes:
        await p.run("t => setThemePref({ preset: t, mode: 'dark' })", theme)
        ratio = await p.run("""() => { const lum = c => { const [r, g, b] = c.match(/[\\d.]+/g).slice(0, 3).map(v => v / 255).map(v => v <= .03928 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4); return .2126 * r + .7152 * g + .0722 * b; };
            const s = getComputedStyle(document.body), a = lum(s.backgroundColor), b = lum(s.color); return a > b ? (a + .05) / (b + .05) : 0; }""")
        p.check(ratio >= 7, f"{theme}: dark on light on paper ({ratio:.1f})")
    p.check(not await p.count(".navbar"), "the bar is not printed")
