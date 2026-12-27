"""What goes wrong around the page: another tab, a scan deleted, a server that goes away."""
import asyncio

from bench import journey

_CUT = (r"request failed: ", r"console error: .*NetworkError", r"HTTP 502", r"HTTP 404: GET /api/s/", r"HTTP 410: GET /api/s/")


@journey(essential=True, own=True, langs=("en", "fr"), allow=_CUT)
async def deleted_elsewhere(p):
    """A report open in one tab, deleted from another: what still works, what says so."""
    await p.open("/s/{sparse}")
    await p.see("#view-results.active #r2-main .r2-row")
    other = await p.second_tab("/history")
    await other.see("#my-scans .hist-row")
    row = await other.run("id => [...document.querySelectorAll('#my-scans .hist-row')].findIndex(r => r.innerHTML.includes(id))", p.ids["sparse"])
    p.need(row >= 0, "the scan is in the list")
    await other.click("#my-scans .hist-row .myscans-del", nth=row)
    await other.click(".myscans-del-yes")
    await other.gone(f"#my-scans .hist-row a[href*='{p.ids['sparse']}']")
    await p.tab.activate()
    # What is on screen stays readable.
    await p.open_row()
    await p.see("#finding-drawer.open .fd-val")
    if p.phone:
        await p.click("#finding-drawer .tl-close-btn")
    # What needs the server says that it could not.
    await p.click("#r2-vbtn-text")
    await p.fill("#pagesearch-input", "welcome")
    await p.press("Enter")
    p.check(await p.text("#pagesearch-results"), "the search of the pages answers something")
    await p.click("#r2-vbtn-urls")
    p.check(len(await p.text("#r2-main")) > 10, "the addresses say something")
    await p.reload()
    await p.see(".pub-end")
    p.check(len(await p.text(".pub-end p")) > 20, "a reload says that the scan is gone")


@journey(essential=True, own=True, state="live", langs=("en", "fr"), allow=_CUT)
async def server_cut(p):
    """The server stops while a scan is on screen, then comes back: so does the page."""
    await p.open("/s/{running}")
    await p.see(".pub-run-live")
    await p.instance.cut()
    await p.pause(1500e-3)
    p.check(await p.view() == "view-scan-public" and await p.count(".pub-run-live"), "the page keeps what it was showing")
    # Pressing things while nothing answers.
    await p.click(".pub-stop-btn")
    await p.click(".pub-stop-yes")
    p.check(await p.count(".pub-stop-btn"), "a stop that did not go through can be asked again")
    p.check(await p.view() == "view-scan-public", "and the page does not pretend")
    await p.click("#history-btn")
    await p.see("#my-scans .hist-empty button")
    await p.shot("history")
    await p.open("/scope/acme-industries.example")
    await p.see("#scope-fallback-actions button")
    await p.shot("scope")
    await p.open("/config")
    p.check(len(await p.text("#view-config")) > 60, "the settings say something")
    await p.open("/s/{report}")
    await p.pause(600e-3)
    p.check(await p.view() == "view-scan-public", "a report asked for meanwhile waits")
    await p.instance.again()
    await p.see("#view-results.active #r2-main", seconds=15)
    await p.click("#history-btn")
    await p.see("#my-scans .hist-row")
    await p.open("/s/{running}")
    await p.see(".pub-run-live, .pub-state-num, .pub-end, #view-results.active", seconds=15)


@journey(own=True, langs=("en", "fr"), allow=_CUT)
async def server_cut_under_a_report(p):
    """The server stops under an open report: what is in the page goes on, the rest says so."""
    await p.open("/s/{report}")
    await p.see("#view-results.active #r2-main .r2-row")
    await p.instance.cut()
    await p.fill("#r2-filter", "cat:emails")
    await p.pause(0.25)     # the report is drawn again once the typing pauses
    p.check(await p.count("#r2-main .r2-row"), "the search needs no server")
    await p.click("#r2-vbtn-activity")
    await p.see("#r2-main .r2-tl")
    await p.click("#r2-vbtn-urls")
    await p.pause(500e-3)
    p.check(len(await p.text("#r2-main")) > 20, "the addresses say that they could not be read")
    await p.shot("urls")
    await p.click("#r2-vbtn-text")
    await p.fill("#pagesearch-input", "contact")
    await p.press("Enter")
    p.check(await p.text("#pagesearch-results"), "the search of the pages says that it could not")
    await p.click("#v2-compare-btn")
    await p.click("#v2-compare-pop a")
    await p.see(".cmp-err")
    await p.back()
    await asyncio.sleep(.3)
    await p.look()
    await p.open("/")
    p.check(await p.count(".home-search-input"), "the home page is still there")
    await p.instance.again()
    await p.open("/s/{report}")
    await p.see("#view-results.active #r2-main .r2-row", seconds=15)


@journey(own=True)
async def two_tabs(p):
    """The same visitor in two tabs: the theme and the display chosen in one do not break the other."""
    await p.open("/s/{report}")
    other = await p.second_tab(f"/s/{p.ids['report2']}")
    await other.see("#r2-main .r2-row")
    await other.click("#r2-display > summary")
    await other.click("#r2-display input[data-dsp=view][value=compact]")
    await other.press("Escape")
    await p.tab.activate()
    await p.until("document.documentElement.dataset.view === 'compact'", "the display chosen in the other tab")
    await p.look()
    await p.open_row()
    await p.see("#finding-drawer.open")
    if p.phone:
        await p.click("#finding-drawer .tl-close-btn")
    # A scan launched in one tab is seen running in the other, then finished.
    await p.instance.order("pace", seconds=.04)
    await other.tab.activate()
    await other.open("/scope/lumen-press.example")
    await other.see("#scope-adv")
    await other.click("#scope-launch-btn")
    await other.see("#view-results.active #r2-main", seconds=60)
    await p.tab.activate()
    await p.open("/history")
    await p.see("#my-scans .hist-row .row-link", "lumen-press.example")


@journey(own=True)
async def scan_ends_in_another_tab(p):
    """A scan that ends while its tab is behind another one says so in its title."""
    await p.instance.order("pace", seconds=.05)
    await p.open("/scope/lumen-press.example")
    await p.see("#scope-adv")
    await p.click("#scope-launch-btn")
    other = await p.second_tab("/legal")
    await other.see("#view-legal.active")
    await asyncio.sleep(1)
    for _ in range(120):
        if await p.view() == "view-results":
            break
        await asyncio.sleep(.25)
    p.check(await p.view() == "view-results", "the report is ready behind the other tab")
    await p.tab.activate()
    await p.look()
    await p.see("#r2-main .r2-row")
