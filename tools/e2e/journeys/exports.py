"""Every file the report gives, saved then read."""
import csv
import io
import json
import re

from bench import journey

_MENU = "#v2-export-menu"


async def _open(p, query=""):
    await p.open("/s/{report}" + query)
    await p.see("#view-results.active #r2-main")


async def _save(p, link):
    if not await p.count(_MENU + "[open]"):
        await p.click("#v2-download-btn")
    return await p.download(p.click(f"{_MENU} a[href*='{link}']"))


@journey(essential=True, langs=("en", "fr"))
async def exports_of_the_menu(p):
    """HTML, JSON, CSV, JSON Lines, the addresses: each file is saved, and holds the report."""
    await _open(p)
    total = await p.js("allFindings.length")
    await p.click("#v2-download-btn")
    await p.shot("menu")
    await p.covered(_MENU)
    name, body = await _save(p, "export.json")
    data = json.loads(body)
    p.check(name.endswith(".json") and data.get("domain") == "acme-industries.example", f"{name}: the JSON names the domain")
    name, body = await _save(p, "export.csv")
    rows = list(csv.reader(io.StringIO(body.decode("utf-8-sig"))))
    p.check(len(rows) - 1 >= total * .95, f"{name}: {len(rows) - 1} lines for {total} values")
    p.check(len({len(r) for r in rows}) == 1, f"{name}: every line has the same columns")
    name, body = await _save(p, "export.jsonl")
    lines = [json.loads(line) for line in body.decode().splitlines() if line]
    p.check(len(lines) >= total * .95, f"{name}: {len(lines)} lines for {total} values")
    name, body = await _save(p, "urls.csv")
    p.check(len(list(csv.reader(io.StringIO(body.decode("utf-8-sig"))))) > 10, f"{name} lists the addresses")
    name, body = await _save(p, "urls.txt")
    p.check(all(re.match(r"https?://", line) for line in body.decode().split()), f"{name} has an address a line")
    name, body = await _save(p, "export.html")
    p.check(b"__WAYTRACE_PRELOAD__" in body and body.lstrip().lower().startswith(b"<!doctype html"), f"{name} is the report")


@journey(langs=("en", "fr"))
async def exports_with_the_case_file(p):
    """With a case file, its states and notes go with the export."""
    await _open(p, "?cat=api_keys")
    await p.open_row()
    await p.click("#fd-case [data-fk='case:kept']")
    await p.click("#fd-case [data-fk='case:note']")
    await p.write("Ask the client, =1+1")
    await p.pause(700e-3)
    if p.phone:
        await p.click("#finding-drawer .tl-close-btn")
    await p.click("#v2-download-btn")
    await p.see("#v2-exp-case")
    for link in ("export.json", "export.csv", "export.jsonl", "export.html"):
        name, body = await _save(p, link)
        p.check(b"Ask the client" in body, f"{name} has the note")
    await p.click("#v2-download-btn")
    await p.click("#v2-exp-case-on")
    name, body = await _save(p, "export.json")
    p.check(b"Ask the client" not in body, f"{name}: without its box, the case file stays here")


@journey(langs=("en", "fr"))
async def exports_of_the_drawer(p):
    """The drawer: what the list shows, in three formats, copied or saved."""
    await _open(p, "?cat=emails")
    n = await p.js("report2State && document.querySelectorAll('#r2-main .r2-row').length")
    await p.run("() => document.activeElement.blur()")
    await p.press("e", keeps_place=False)
    await p.see("#export-drawer.open")
    await p.pause(120e-3)
    p.check(await p.js("document.activeElement.name") == "exp-format", "the drawer has the focus")
    await p.covered("#export-drawer")
    await p.click("#exp-format-group label:has(input[value=json])")
    name, body = await p.download(p.click("#export-drawer .exp-footer .btn-primary"))
    p.check(name.endswith(".json") and len(json.loads(body)) == n, f"{name} has the {n} values of the list")
    await p.click("#exp-format-group label:has(input[value=csv])")
    name, body = await p.download(p.click("#export-drawer .exp-footer .btn-primary"))
    rows = list(csv.reader(io.StringIO(body.decode())))
    p.check(name.endswith(".csv") and len(rows) == n + 1, f"{name} has the {n} values of the list")
    await p.click("#exp-format-group label:has(input[value=markdown])")
    name, body = await p.download(p.click("#export-drawer .exp-footer .btn-primary"))
    p.check(name.endswith(".md") and body.startswith(b"# acme-industries.example"), f"{name} says what it is about")
    await p.click("#export-drawer .exp-footer .btn", nth=0)
    p.check((await p.clipboard()).strip() == body.decode().strip(), "Copy copies the same text")
    await p.click("#exp-cat-list input")
    await p.click("#export-drawer .exp-footer .btn", nth=0)
    await p.click("#export-drawer .tl-close-btn")
    p.check(not await p.count("#export-drawer.open"), "the drawer closes")


@journey(essential=True, langs=("en", "fr"))
async def offline_copy(p):
    """The HTML export, opened from the disk: no server, no request, and it works."""
    await _open(p)
    name, body = await _save(p, "export.html")
    file = p.tab.firefox.downloads / name
    await p.tab.goto(file.as_uri())
    p.steps.append("open the saved file")
    await p.tab.settle()
    p.tab.requests.clear()
    await p.look()
    await p.see("#view-results.active #r2-main .r2-row")
    p.check(await p.text("#res-domain") == "acme-industries.example", "it is the report")
    p.check(await p.js("document.documentElement.lang") == p.lang, "in the language of the reader")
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
    await p.click("#exp-format-group label:has(input[value=json])")
    name, body = await p.download(p.click("#export-drawer .exp-footer .btn-primary"))
    p.check(json.loads(body), "the drawer still saves a file")
    p.check(not [r for r in p.tab.requests if r["url"].startswith("http")], f"nothing was asked for: {[r['url'] for r in p.tab.requests][:3]}")
