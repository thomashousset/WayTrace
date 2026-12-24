"""The step before a scan: how deep, which years, which pages."""
from bench import journey

ACME = "acme-industries.example"
_ESTIMATE = "#scope-estimate"


async def _sent(p):
    """What the page asked the server to scan, read on the wire's own copy."""
    return await p.run("() => window.__asked || null")


async def _listen(p):
    # The body of the launch, kept aside on its way out; the request goes on.
    await p.run("""() => { const real = window.fetch; window.fetch = (u, o) => {
        if (String(u).endsWith('/api/scan')) window.__asked = JSON.parse(o.body); return real(u, o); }; }""")


async def _open_all(p):
    await p.open("/scope/" + ACME)
    await p.see("#scope-adv")
    if await p.attr("#scope-custom-toggle", "aria-expanded") != "true":
        await p.click("#scope-custom-toggle")


@journey(essential=True, langs=("en", "fr"))
async def scope_choices(p):
    """Every setting of the page, one after the other, then the launch."""
    await _open_all(p)
    await _listen(p)
    whole = await p.text(_ESTIMATE)
    p.check(await p.js("document.querySelector('#scope-depth-rows input:checked').value") == "4", "the page opens on the standard depth")
    # Depths.
    n = await p.count("#scope-depth-rows tr")
    p.need(n >= 2, "the depths are listed")
    said = set()
    for i in range(n):
        await p.click("#scope-depth-rows tr", nth=i)
        on = await p.run("() => [...document.querySelectorAll('#scope-depth-rows tr')].findIndex(r => r.classList.contains('is-on'))")
        p.check(on == i, f"the depth pressed (no. {i + 1}) is the one chosen (no. {on + 1})")
        said.add(await p.text(_ESTIMATE))
    p.check(len(said) == n, f"each depth has its own estimate: {said}")
    # Subdomains.
    await p.click("#scope-card-subs .btn", p.say("Select none", "Tout désélectionner"))
    p.check(await p.js("document.getElementById('scope-launch-btn').disabled"), "no subdomain: the launch is off")
    p.check(await p.text(_ESTIMATE), "no subdomain: the page says why")
    await p.click("#scope-list input", nth=1)
    p.check(not await p.js("document.getElementById('scope-launch-btn').disabled"), "one subdomain: the launch is on")
    await p.fill("#scope-sub-filter", "zzz")
    p.check(await p.count("#scope-list tr") <= 1, "the filter of the subdomains leaves none")
    await p.fill("#scope-sub-filter", "www")
    p.check(await p.count("#scope-list input") >= 1, "the filter of the subdomains finds www")
    await p.fill("#scope-sub-filter", " ")
    await p.click("#scope-card-subs .btn", p.say("Select all", "Tout sélectionner"))
    # Pages left out.
    before = await p.text(_ESTIMATE)
    await p.fill("#scope-excl-input", "blog")
    await p.press("Enter")
    p.check(await p.count("#scope-excl-chips *"), "the word left out is listed")
    await p.fill("#scope-excl-input", "news")
    await p.click("#scope-excl-presets button, .scope-excl-row .btn", nth=0)
    await p.click("#scope-paths-list input", nth=0)
    p.check(await p.text(_ESTIMATE) != before, "leaving pages out changes the estimate")
    await p.click("#scope-paths-list input", nth=0)
    while await p.count("#scope-excl-chips button"):
        await p.click("#scope-excl-chips button")
    # Categories.
    if not await p.count("#scope-cats"):
        await p.click("#scope-cats-head")
    await p.click("#scope-cats [data-catnone]")
    p.check(await p.js("document.getElementById('scope-launch-btn').disabled"), "no category: the launch is off")
    await p.click("#scope-cats [data-catall]")
    p.check(not await p.js("document.getElementById('scope-launch-btn').disabled"), "every category: the launch is on")
    await p.shot("open")
    await p.covered("#view-scope")
    # Years.
    await p.click("#scope-histogram .yr", nth=5)
    p.check(await p.count("#scope-histogram .yr.is-out"), "a year chosen on the bars puts the others aside")
    year = await p.value("#scope-y0")
    p.check(year == await p.value("#scope-y1"), "both lists name that year")
    p.check(await p.text(_ESTIMATE) != whole, "the estimate follows")
    await p.click("#scope-launch-btn")
    asked = await _sent(p)
    await p.see("#view-results.active #r2-main", seconds=60)
    stamps = {s["timestamp"][:4] for s in (asked or {}).get("selected_snapshots", [])}
    p.check(stamps == {year}, f"only {year} is asked for: {sorted(stamps)}")


@journey(langs=("en", "fr"))
async def scope_period(p):
    """The period: dragged over the bars, taken in the lists, picked to the day."""
    await _open_all(p)
    if not p.phone:
        await p.drag("#scope-histogram", (0.3, 0.6), (0.6, 0.6))
        a, b = await p.value("#scope-y0"), await p.value("#scope-y1")
        p.check(a < b, f"a drag takes several years ({a} to {b})")
        p.check(await p.count("#scope-all-years"), "a way back to every year is offered")
        await p.click("#scope-all-years")
        p.check(not await p.count("#scope-histogram .yr.is-out"), "every year is back")
    years = await p.run("() => [...document.querySelectorAll('#scope-y0 option')].map(o => o.value)")
    await p.choose("#scope-y0", years[4])
    await p.choose("#scope-y1", years[7])
    p.check(await p.value("#scope-y0") == years[4] and await p.value("#scope-y1") == years[7], "the lists keep the years chosen")
    # From after To: the page must not end up with a period that holds nothing.
    await p.choose("#scope-y0", years[9])
    a, b = await p.value("#scope-y0"), await p.value("#scope-y1")
    p.check(a <= b, f"the period stays in order ({a} to {b})")
    await p.click("#scope-all-years")
    # Exact dates.
    await p.click("#scal-field")
    await p.see("#scal-pop")
    await p.covered("#scal-pop")
    days = "#scal-pop button:not([disabled])"
    p.need(await p.count(days) > 3, "the calendar has days to choose")
    await p.shot("calendar")
    await p.press("Escape")
    p.check(not await p.count("#scal-pop"), "Escape closes the calendar")
    p.check("scal-field" in await p.focus(), "the focus is back on its button")


@journey(langs=("en", "fr"))
async def scope_no_archive(p):
    """Domains the archive has nothing of, refuses, or does not answer for."""
    p.allow(r"HTTP 502: POST /api/scan/preflight", r"console error: .*")
    await p.open("/scope/never-archived.example")
    await p.see("#scope-empty")
    await p.shot("nothing")
    await p.click(".scope-empty-btn")
    p.check(await p.view() == "view-home", "the way out leads home")
    await p.open("/scope/walled-garden.example")
    await p.see("#scope-empty .scope-empty-refused")
    await p.open("/scope/slow-index.example")
    await p.see("#scope-fallback-actions")
    p.check(await p.count("#scope-fallback-actions button, #scope-fallback-actions a"), "another try is offered")
    # A page that failed must not leave its mark on the next one.
    await p.open("/scope/" + ACME)
    await p.see("#scope-depth-rows tr")
    p.check(await p.count("#scope-set-period") and await p.count("#scope-card-subs"), "the settings are all back")
    p.check(not await p.count("#scope-fallback-actions"), "nothing is left of the failure")


@journey(own=True, langs=("en", "fr"))
async def scope_archive_pauses(p):
    """The archive asks for a pause: the page counts down, then launches alone."""
    p.allow(r"HTTP 503: POST /api/scan")
    await _open_all(p)
    await p.instance.order("pause", seconds=3)
    await p.click("#scope-launch-btn")
    await p.see("#scope-wait")
    p.check(await p.js("document.getElementById('scope-launch-btn').disabled"), "the launch is off while it waits")
    await p.shot("waiting")
    await p.click("#scope-wait button")
    p.check(not await p.count("#scope-wait"), "Cancel ends the countdown")
    p.check(not await p.js("document.getElementById('scope-launch-btn').disabled"), "the launch is on again")
    await p.instance.order("pause", seconds=3)
    await p.click("#scope-launch-btn")
    await p.see("#scope-wait")
    # Going away stops it: nothing is launched behind the reader's back.
    await p.open("/legal")
    asked = len([r for r in p.tab.requests if r["url"].endswith("/api/scan")])
    await p.instance.order("pause", seconds=0)
    await p.pause(1500e-3)
    p.check(asked == len([r for r in p.tab.requests if r["url"].endswith("/api/scan")]), "no scan starts from another page")


@journey(state="commoncrawl")
async def scope_two_archives(p):
    """An instance that offers Common Crawl: the choice, and the report made of both."""
    await p.open("/scope/" + ACME)
    await p.see("#scope-src .seg-opt")
    for source in ("both", "commoncrawl", "wayback"):
        await p.click(f"#scope-src .seg-opt[data-src={source}]")
        await p.see("#scope-launch-btn")
    await p.covered("#view-scope")
    await p.open("/s/{merged}")
    await p.see("#r2-main .src-b")
    await p.open_row()
    await p.see("#finding-drawer.open .fd-val")
    await p.covered("#finding-drawer")


@journey(langs=("en", "fr"))
async def scope_language_keeps_choices(p):
    """The language and the theme changed in the middle of the choices: none is lost."""
    await _open_all(p)
    await p.click("#scope-depth-rows tr", nth=0)
    await p.click("#scope-list input", nth=1)
    await p.fill("#scope-excl-input", "news")
    await p.press("Enter")
    await p.click("#scope-histogram .yr", nth=6)
    if not await p.count("#scope-cats"):
        await p.click("#scope-cats-head")
    await p.click("#scope-cats input[type=checkbox]", nth=3)
    chosen = """[document.querySelector('#scope-depth-rows input:checked').value, document.getElementById('scope-y0').value, document.getElementById('scope-y1').value,
        [...document.querySelectorAll('#view-scope input[type=checkbox]')].map(i => Number(i.checked)).join(''), document.querySelectorAll('#scope-excl-chips button').length,
        document.getElementById('scope-launch-btn').disabled].join(' ')"""
    before = await p.js(chosen)
    await p.click("#lang-btn")
    p.check(await p.js(chosen) == before, "every choice is there in the other language")
    await p.click("#mode-btn")
    await p.click("#lang-btn")
    p.check(await p.js(chosen) == before, "and back in the first one")
    # Going to look at something else and coming back asks the archive nothing new; a reload starts afresh.
    await p.reload()
    await p.see("#scope-depth-rows tr")
    p.check(await p.js("document.querySelector('#scope-depth-rows input:checked').value") == "4", "a reload opens on the standard depth again")
