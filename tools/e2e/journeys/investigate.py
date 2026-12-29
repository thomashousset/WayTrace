"""What ties scans together, what changed on a page, what an investigation leaves with."""
import json

from bench import journey

_TEAM = "/s/{report}?view=changes&page=acme-industries.example%2Fteam"


@journey(essential=True, langs=("en", "fr"))
async def pages_that_changed(p):
    """The list of the pages that changed, one of them, two of its captures, and Back through all of it."""
    await p.open("/s/{report}?view=changes")
    await p.see("#r2-main .ph-dt .ph-row")
    await p.covered("#r2-main .ph-dt")
    # A page found by its address, in the field of the bar.
    every = await p.count("#r2-main .ph-row")
    await p.fill("#r2-filter", "team")
    await p.until(f"document.querySelectorAll('#r2-main .ph-row').length < {every}", "the pages whose address has the word")
    pages = await p.texts("#r2-main .ph-row .ph-c-page")
    p.check(pages and all("team" in a for a in pages), f"each page listed has it in its address: {pages[:3]}")
    await p.click("#r2-filterx")
    await p.until(f"document.querySelectorAll('#r2-main .ph-row').length === {every}", "every page again")
    await p.click("#r2-main .ph-row a", nth=1)
    await p.see("#ph-diff .ph-l.is-del, #ph-diff .ph-l.is-add")
    p.check(await p.count("#ph-diff .ph-l") > 0, "the two captures are shown line by line")
    await p.click("[data-fk='phnext']")
    await p.shot("compared")
    await p.click(".ph-back a")
    await p.see("#r2-main .ph-dt .ph-row")
    await p.back()
    await p.see("#ph-diff")


@journey()
async def the_captures_of_a_page(p):
    """The captures of one page by its address, kept by a reload."""
    await p.open(_TEAM)
    await p.see("#r2-main .ph-caps")
    before = await p.text("#ph-h")
    await p.reload()
    await p.see("#r2-main .ph-caps")
    p.check(await p.text("#ph-h") == before and "/team" in before, "the same page after a reload")


@journey(state="related", essential=True, langs=("en", "fr"))
async def a_value_of_another_scan(p):
    """From a value to the other scan that has it, and back."""
    await p.open("/s/{report}?q=scan%3A*")
    await p.see("#r2-main .r2-across")
    await p.open_row()
    await p.see("#finding-drawer.open .fd-across tbody tr")
    said = await p.texts("#finding-drawer .fd-across tbody tr:first-child td:first-child .fd-why")
    p.check(said and said[0].startswith(p.say("scan of ", "scan du ")) and any(c.isdigit() for c in said[0]), f"the line says which scan of the domain: {said}")
    await p.run("() => document.querySelector('#finding-drawer .fd-across').scrollIntoView({ block: 'center' })")
    await p.shot("other-scans")
    before = await p.text("#res-domain")
    await p.click("#finding-drawer .fd-across tbody a")
    await p.until(f"document.querySelector('#res-domain').textContent.trim() !== {json.dumps(before.strip())}", "the other report")
    await p.see("#finding-drawer.open .fd-across tbody tr")


@journey(state="related", langs=("en", "fr"))
async def a_value_in_every_scan(p):
    """The search of the history: a name, then one nobody has."""
    await p.open("/history")
    await p.fill("#ms-q", "lefebvre")
    await p.see("#ms-found .find-row")
    p.check(await p.count("#ms-found .find-row") > 1, "the scans that have it")
    await p.fill("#ms-q", "nobody@nowhere.example")
    await p.gone("#ms-found .find-row")
    await p.see("#ms-found .hist-none")
    await p.fill("#ms-q", "lefebvre")
    await p.click("#ms-found .find-row a")
    await p.see("#finding-drawer.open")


@journey(state="related", langs=("en", "fr"))
async def watched_terms_in_my_scans(p):
    """The terms of two cases looked for in my scans, without a mouse: the keyboard stays on the page."""
    await p.open("/terms")
    for case, term in (("Forges", "p.lefebvre@acme-industries.example"), ("Other", "nobody@nowhere.example")):
        await p.fill("#tm-in", term)
        await p.fill("#tm-g", case)
        await p.click(".tm-form button[type=submit]")
        await p.see("#tm-body .tm-list tbody tr", term)
    for k in (0, 1):
        await p.run(f"() => document.querySelector(\"[data-fk='tm-mine:{k}']\").focus()")
        await p.press("Enter")
        await p.see(f"#tm-body section.tm-group:nth-of-type({k + 1}) .find-note")
    await p.see("#tm-body .tm-mine li a", "acme-industries.example")


@journey(essential=True, langs=("en", "fr"))
async def exports_of_an_investigation(p):
    """The written report, STIX and MISP: each file is saved, and holds what was kept."""
    await p.open("/s/{report}?cat=api_keys")
    await p.open_row()
    await p.click("#fd-case [data-fk='case:kept']")
    await p.click("#finding-drawer .tl-close-btn")
    await p.click("#v2-download-btn")
    await p.see("#export-drawer.open")
    await p.pause(0.4)      # it slides in
    await p.click("#exp-picks label:has(input[value=kept])")
    await p.shot("drawer")
    for value, holds in (("report", b"acme-industries.example"), ("stix", b'"type":"bundle"'), ("misp", b'"Event"')):
        await p.click(f"#export-drawer label:has(input[value='{value}'])")
        name, body = await p.download(p.click("#export-drawer .exp-footer .btn-primary"))
        p.check(holds in body.replace(b": ", b":"), f"{name} is a {value} file")
        if value != "report":
            json.loads(body)
