"""Every file the report gives, saved then read."""
import csv
import hashlib
import io
import json
import re

from bench import journey

_DRAWER = "#export-drawer"


async def _open(p, query=""):
    await p.open("/s/{report}" + query)
    await p.see("#view-results.active #r2-main")


async def _format(p, fmt):
    """Choose a format, brought to the middle of the drawer first: at its foot,
    half under the buttons, a finger takes the button for it."""
    await p.run("f => document.querySelector(`#exp-format-group input[value=${f}]`).closest('label').scrollIntoView({ block: 'center', behavior: 'instant' })", fmt)
    await p.click(f"#exp-format-group label:has(input[value={fmt}])")


async def _save(p, fmt, pick=None):
    """A format of the drawer Export opens, saved: its name and its bytes."""
    if not await p.count(_DRAWER + ".open"):
        await p.click("#v2-download-btn")
        await p.see(_DRAWER + ".open")
        await p.pause(0.4)      # it slides in
    await _format(p, fmt)
    if pick:
        await p.click(f"#exp-picks label:has(input[value={pick}])")
    return await p.download(p.click(_DRAWER + " .exp-footer .btn-primary"))


async def _server(p, file):
    """The SHA-256 of a file of the scan, as its link gives it."""
    return await p.run("""async (f) => { const r = await fetch('/api/s/' + encodeURIComponent(_r2.job.url_id) + '/' + f);
      return [...new Uint8Array(await crypto.subtle.digest('SHA-256', await r.arrayBuffer()))].map(b => b.toString(16).padStart(2, '0')).join(''); }""", file)


@journey(essential=True, langs=("en", "fr"))
async def exports_of_the_whole_scan(p):
    """Export opens the drawer of every format; the files of the whole scan are those of the server, each saved and read."""
    await _open(p)
    total = await p.js("allFindings.length")
    await p.click("#v2-download-btn")
    await p.see(_DRAWER + ".open")
    await p.shot("drawer")
    await p.covered(_DRAWER)
    p.check(await p.value("#exp-picks input:checked") == "all", "nothing ticked nor filtered: the whole scan")
    name, body = await _save(p, "csv")
    rows = list(csv.reader(io.StringIO(body.decode("utf-8-sig"))))
    p.check(len(rows) - 1 >= total * .95, f"{name}: {len(rows) - 1} lines for {total} values")
    p.check(len({len(r) for r in rows}) == 1, f"{name}: every line has the same columns")
    p.check(hashlib.sha256(body).hexdigest() == await _server(p, "export.csv"), f"{name} is the file of the server, byte for byte")
    name, body = await _save(p, "json")
    data = json.loads(body)
    p.check(name.endswith(".json") and data.get("domain") == "acme-industries.example", f"{name}: the JSON names the domain")
    name, body = await _save(p, "jsonl")
    lines = [json.loads(line) for line in body.decode().splitlines() if line]
    p.check(len(lines) >= total * .95, f"{name}: {len(lines)} lines for {total} values")
    name, body = await _save(p, "urlscsv")
    p.check(len(list(csv.reader(io.StringIO(body.decode("utf-8-sig"))))) > 10, f"{name} lists the addresses")
    name, body = await _save(p, "urlstxt")
    p.check(all(re.match(r"https?://", line) for line in body.decode().split()), f"{name} has an address a line")
    name, body = await _save(p, "html")
    p.check(b"__WAYTRACE_PRELOAD__" in body and body.lstrip().lower().startswith(b"<!doctype html"), f"{name} is the report")


@journey(langs=("en", "fr"))
async def exports_with_the_case_file(p):
    """With a case file, its states and notes go with the export, under one box; the detail closes for it."""
    await _open(p, "?cat=api_keys")
    await p.open_row()
    await p.click("#fd-case [data-fk='case:kept']")
    await p.click("#fd-case [data-fk='case:note']")
    await p.write("Ask the client, =1+1")
    await p.pause(700e-3)
    if p.phone:
        await p.click("#finding-drawer .tl-close-btn")
    await p.click("#v2-download-btn")
    await p.see(_DRAWER + ".open #exp-case-row")
    await p.shot("drawer")
    p.check(not await p.count("#finding-drawer.open"), "one drawer at a time: the detail is closed")
    await p.covered(_DRAWER)
    for fmt in ("json", "csv", "jsonl", "html"):
        name, body = await _save(p, fmt, "all")
        p.check(b"Ask the client" in body, f"{name} has the note")
    await p.click("#exp-case-row")
    name, body = await _save(p, "json", "all")
    p.check(b"Ask the client" not in body, f"{name}: without its box, the case file stays here")
    await p.click(_DRAWER + " .tl-close-btn")
    p.check(await p.focus() == await p.run("() => __bench.name(document.getElementById('v2-download-btn'))"), "the keyboard is back on Export")


@journey(langs=("en", "fr"))
async def exports_of_the_drawer(p):
    """The drawer: what the list shows, in three formats, copied or saved; ticked values stay ticked from one format to the next."""
    await _open(p, "?cat=emails")
    n = await p.js("report2State && document.querySelectorAll('#r2-main .r2-row').length")
    await p.run("() => document.activeElement.blur()")
    await p.press("e", keeps_place=False)
    await p.see(_DRAWER + ".open")
    await p.pause(120e-3)
    p.check(await p.js("document.activeElement.name") == "exp-pick", "the drawer has the focus, on the findings it takes")
    p.check(await p.value("#exp-picks input:checked") == "listed", "those of the list")
    await p.covered(_DRAWER)
    name, body = await _save(p, "json")
    p.check(name.endswith(".json") and len(json.loads(body)) == n, f"{name} has the {n} values of the list")
    name, body = await _save(p, "csv")
    rows = list(csv.reader(io.StringIO(body.decode())))
    p.check(name.endswith(".csv") and len(rows) == n + 1, f"{name} has the {n} values of the list")
    name, body = await _save(p, "markdown")
    p.check(name.endswith(".md") and body.startswith(b"# acme-industries.example"), f"{name} says what it is about")
    await p.click(_DRAWER + " .exp-footer .btn", nth=0)
    p.check((await p.clipboard()).strip() == body.decode().strip(), "Copy copies the same text")
    await p.click("#exp-cat-list input")
    await p.click(_DRAWER + " .exp-footer .btn", nth=0)
    await p.click(_DRAWER + " .tl-close-btn")
    p.check(not await p.count(_DRAWER + ".open"), "the drawer closes")
    # Two values ticked: the drawer takes them, and a file of the whole scan
    # does not lose them.
    await p.click("#r2-main .r2-row .r2-sel", nth=0)
    await p.click("#r2-main .r2-row .r2-sel", nth=2)
    await p.click("#r2-selbar .btn", p.say("Export", "Exporter"))
    await p.see(_DRAWER + ".open")
    await p.pause(0.4)
    p.check(await p.value("#exp-picks input:checked") == "ticked", "the ticked values, from the bar")
    await _format(p, "html")
    p.check(await p.value("#exp-picks input:checked") == "all" and await p.count("#exp-picks .exp-say"), "a file of the whole scan says that it is one")
    await p.shot("whole")
    # Not the format of the next time: it took the whole scan over the ticks.
    await p.click(_DRAWER + " .tl-close-btn")
    await p.click("#r2-selbar .btn", p.say("Export", "Exporter"))
    await p.see(_DRAWER + ".open")
    await p.pause(0.4)
    p.check(await p.value("#exp-picks input:checked") == "ticked" and await p.value("#exp-format-group input:checked") == "report",
            "opened again from the bar: the ticked values, in a written report")
    await _format(p, "csv")
    p.check(await p.value("#exp-picks input:checked") == "ticked", "another format: the ticked values again")
    await p.click("#exp-cat-list input")      # the category left out above, back in
    name, body = await p.download(p.click(_DRAWER + " .exp-footer .btn-primary"))
    p.check(len(list(csv.reader(io.StringIO(body.decode())))) == 3, f"{name} has the two values ticked")
    if not p.phone:
        # A value opened beside the drawer: one drawer at a time, that way too.
        await p.open_row()
        await p.see("#finding-drawer.open")
        p.check(not await p.count(_DRAWER + ".open"), "the detail of a value closes the export")
        return
    await p.click(_DRAWER + " .tl-close-btn")


@journey(essential=True, langs=("en", "fr"))
async def offline_copy(p):
    """The HTML export, opened from the disk: no server, no request, and it works."""
    await _open(p)
    name, body = await _save(p, "html")
    file = p.tab.firefox.downloads / name
    await p.tab.goto(file.as_uri())
    p.steps.append("open the saved file")
    await p.tab.settle()
    p.tab.requests.clear()
    await p.look()
    await p.see("#view-results.active #r2-main .r2-row")
    p.check(await p.text("#res-domain") == "acme-industries.example", "it is the report")
    p.check(await p.js("document.documentElement.lang") == p.lang, "in the language of the reader")
    p.check((await p.js("[...document.querySelectorAll('link[rel~=icon]')].map(l => l.href.slice(0, 26)).join()")) == "data:image/svg+xml;base64,",
            "its tab shows the mark, written in the file")
    p.check(await p.js("allFindings.length && _r2.job.created_at.slice(0, 10)") in await p.text(".export-banner"), "it says that it is a copy, and of when")
    if not p.phone:
        await p.press("?", keeps_place=False)
        shown = await p.run("() => __bench.find('#kb-overlay .kb-desc', null).map(e => e.dataset.i18n)")
        p.check("kb.e" in shown and "kb.h" not in shown and "kb.n" not in shown, f"the panel of the keys promises only what a file can do: {shown}")
        await p.press("Escape", keeps_place=False)
    p.check(await p.js("getComputedStyle(document.body).backgroundColor") not in ("rgba(0, 0, 0, 0)", "rgb(255, 255, 255)"), "it is styled")
    await p.covered("#view-results")
    await p.shot("file")
    # What needs a server is not there.
    for css in ("#domain-input", "#history-btn", "#v2-download-btn", "#r2-vbtn-text", "#settings-btn"):
        p.check(not await p.count(css), f"{css} is not offered by a file")
    total = await p.js("allFindings.length")
    for view in ("activity", "urls", "marks", "cats"):
        if await p.count(f"#r2-vbtn-{view}"):
            await p.click(f"#r2-vbtn-{view}")
            p.check(len(await p.text("#r2-main")) > 20, f"{view} is drawn")
    if p.phone:
        await p.click("#r2-catbtn")
    await p.click("#r2-rail [data-fk='cat:emails']")
    p.check(await p.count("#r2-main .r2-row") < total, "a category filters")
    await p.fill("#r2-filter", "acme")
    await p.pause(0.25)     # the report is drawn again once the typing pauses
    p.check(await p.count("#r2-main .r2-row"), "the search finds")
    # The list is drawn once more after the last letter: on a slow machine the
    # line aimed at was replaced under the finger.
    await p.pause(0.6)
    await p.open_row()
    await p.see("#finding-drawer.open .fd-val")
    if p.phone:
        await p.click("#finding-drawer .tl-close-btn")
    else:
        await p.press("Escape", keeps_place=False)
    ground = await p.js("getComputedStyle(document.body).backgroundColor")
    if await p.count("#mode-btn"):
        await p.click("#mode-btn")
        p.check(await p.js("getComputedStyle(document.body).backgroundColor") != ground, "the theme changes")
    await p.run("() => document.activeElement.blur()")
    await p.press("e", keeps_place=False)
    await p.see("#export-drawer.open")
    p.check(not await p.count("#exp-format-group input[value=html], #exp-format-group input[value=archive]"), "a file offers no file of a server")
    name, body = await _save(p, "json")
    p.check(json.loads(body), "the drawer still saves a file")
    p.check(not [r for r in p.tab.requests if r["url"].startswith("http")], f"nothing was asked for: {[r['url'] for r in p.tab.requests][:3]}")


@journey(langs=("en", "fr"))
async def exports_of_the_addresses(p):
    """The inventory filtered to its documents: the files of the addresses say so, take no finding, and hold what the inventory lists."""
    await _open(p, "?view=urls&uk=document")
    await p.see("#r2-main .u-row")
    listed = await p.js("_urls.total")
    await p.click("#v2-download-btn")
    await p.see(_DRAWER + ".open")
    await p.pause(0.4)
    await _format(p, "urlstxt")
    head = await p.run("() => document.querySelector('#exp-format-group input[value=urlstxt]').closest('.exp-fgroup').querySelector('.exp-fgroup-h').textContent")
    p.check(head == p.say("Addresses", "Adresses"), f"the addresses are a group of their own, not the whole scan: {head}")
    picks = await p.run("() => [...document.querySelectorAll('#exp-picks input')].map(i => [i.checked, i.disabled])")
    p.check(picks and all(d and not c for c, d in picks), f"no finding is taken: {picks}")
    said = await p.texts("#exp-format-group label:has(input[value^=urls]) small")
    p.check(len(said) == 2 and all(p.say("with the filters in force", "avec les filtres en cours") in x for x in said), f"both say that the filters narrow them: {said}")
    await p.run("() => { document.querySelector('#export-drawer .exp-body').scrollTop = 0; }")
    await p.shot("drawer")
    name, body = await p.download(p.click(_DRAWER + " .exp-footer .btn-primary"))
    lines = body.decode().split()
    p.check(len(lines) == listed, f"{name} has the {listed} addresses the inventory lists: {len(lines)}")


@journey(langs=("en", "fr"), sizes=("desktop",))
async def exports_at_every_width(p):
    """From a narrow phone to a laptop: the bar of a selection and the drawer it opens keep to the window, the findings and the case file first, the marking under its format."""
    await _open(p, "?cat=emails")
    for nth in (0, 1, 2):
        await p.click("#r2-main .r2-row .r2-sel", nth=nth)
    # Sorted: the box that takes the case file comes with the drawer.
    await p.choose("#r2-selbar .selbar-case", "check")
    for width, height in ((360, 800), (390, 844), (768, 1024), (1024, 768), (1280, 800), (1440, 900)):
        await p.tab.firefox.send("browsingContext.setViewport", {"context": p.tab.context, "viewport": {"width": width, "height": height}})
        await p.see("#r2-selbar:not([hidden])")
        bar = await p.run("""() => { const b = document.getElementById('r2-selbar').getBoundingClientRect();
          return [Math.round(b.left), Math.round(b.right), Math.round(b.height)]; }""")
        p.check(bar[0] >= 0 and bar[1] <= width, f"{width}px: the bar of the selection keeps to the window: {bar}")
        # One line from a laptop on, two on a tablet, three at most on a phone.
        p.check(bar[2] <= (150 if width < 640 else 100 if width < 1024 else 60), f"{width}px: the bar is {bar[2]}px high")
        await p.click("#r2-selbar .btn", p.say("Export", "Exporter"))
        await p.see(_DRAWER + ".open")
        await p.pause(0.4)      # it slides in
        box = await p.run("""() => { const d = document.getElementById('export-drawer'), r = d.getBoundingClientRect(), body = d.querySelector('.exp-body'),
            first = d.querySelector('.exp-section'), foot = d.querySelector('.exp-footer').getBoundingClientRect();
          return { left: Math.round(r.left), right: Math.round(r.right), wide: body.scrollWidth - body.clientWidth, first: first.contains(document.getElementById('exp-picks')),
                   foot: Math.round(foot.bottom), shown: [...d.querySelectorAll('.exp-footer .btn')].filter(b => b.checkVisibility()).length }; }""")
        p.check(box["left"] >= 0 and box["right"] == width and box["wide"] <= 0, f"{width}px: the drawer keeps to the window: {box}")
        p.check(box["first"] and await p.value("#exp-picks input:checked") == "ticked", f"{width}px: the three ticked values first")
        p.check(box["foot"] <= height and box["shown"] == 3, f"{width}px: its buttons are in view: {box}")
        p.check(await p.run(_IN_VIEW, "exp-case-row"), f"{width}px: the box of the case file, ticked, is in view at the opening")
        await p.shot(f"{width}")
        await _format(p, "misp")
        for part in ("exp-say", "exp-tlp-row"):
            p.check(await p.run(_IN_VIEW, part), f"{width}px: MISP chosen, {part} is in view under it")
        await p.shot(f"{width}-misp")
        await _format(p, "report")      # the format of the next opening
        await p.click(_DRAWER + " .tl-close-btn")


# Seen in the drawer: between its head and its buttons.
_IN_VIEW = """(id) => { const e = document.getElementById(id), d = document.getElementById('export-drawer');
  if (!e || !e.checkVisibility()) return false;
  const r = e.getBoundingClientRect(), top = d.querySelector('.exp-body').getBoundingClientRect().top, foot = d.querySelector('.exp-footer').getBoundingClientRect().top;
  return r.top >= top && r.bottom <= foot; }"""
