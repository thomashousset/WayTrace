"""Press every control of every page, one by one.

Nobody lists the controls: they are read from the page, one of each kind, and
each is pressed on a page opened anew. A control that raises an error is a
defect, and so is one that changes nothing at all.
"""
from bench import Broken, journey

# What there is to press. Two controls of one kind (the rows of a table) are
# told apart by nothing: the first one stands for the others.
_CONTROLS = """(mark) => {
  const out = [], seen = new Set();
  const all = document.querySelectorAll('a[href], button, summary, select, input:not([type=color]), [role=button], [role=tab], [onclick]');
  for (const el of all) {
    if (!__bench.shown(el) || el.disabled || el.closest('[inert], [aria-hidden=true]') || el.classList.contains('skip-link')) continue;
    if (el.matches('.fd-backdrop, .kb-overlay')) continue;
    if (!el.checkVisibility({ opacityProperty: true, visibilityProperty: true })) continue;
    const r = el.getBoundingClientRect(); if (r.width < 3 || r.height < 3) continue;
    const row = el.closest('tr, li, .r2-lane, .r2-ev, .hist-row');
    const own = [...el.attributes].filter(a => /^(data-|name$|type$)/.test(a.name) && !(row && /^data-(k|fk|v|id|key|y)$/.test(a.name))).map(a => a.name + '=' + a.value).join(',');
    const cls = String(el.className && el.className.baseVal !== undefined ? el.className.baseVal : el.className).replace(/\\b(on|active|is-\\S+)\\b/g, '').trim();
    // The pins of the drawing stand a few pixels apart: one of them is enough.
    const kind = el.matches('.st-mark') ? 'pin' : [el.tagName, el.id, cls, row ? row.className.split(' ')[0] : __bench.words(el).slice(0, 24), row ? '' : own].join('|');
    if (seen.has(kind)) continue;
    seen.add(kind);
    if (mark === kind) { document.querySelectorAll('[data-bench]').forEach(e => e.removeAttribute('data-bench')); el.setAttribute('data-bench', ''); return []; }
    out.push({ kind, name: __bench.name(el) });
  }
  return out;
}"""

# Everything a press can change, in one string.
_FIELD = """() => { const at = document.activeElement; return at && at.matches('input, textarea, select') ? at.id + '.' + at.className : ''; }"""
_STATE = """() => {
  const form = [...document.querySelectorAll('input, select, textarea')].map(e => e.type === 'checkbox' || e.type === 'radio' ? e.checked : e.value).join('|');
  const open = [...document.querySelectorAll('details')].map(d => d.open).join('');
  const kept = []; for (let i = 0; i < localStorage.length; i++) { const k = localStorage.key(i); kept.push(k + '=' + localStorage.getItem(k)); }
  const root = [...document.documentElement.attributes].map(a => a.name + '=' + a.value).join();
  const body = document.body.cloneNode(true);
  body.querySelectorAll('#home-sample-rows, .scope-elapsed').forEach(e => e.remove());      // they change by themselves
  return [root, location.hash, Math.round(scrollY), form, open, kept.sort().join('&'), body.innerHTML].join('\\n');
}"""

# Pressing these on the page they lead to, or in the state they set, rightly
# changes nothing.
_STILL = ('.nav-brand', '[aria-current=page]', '.active', '.on', '[aria-selected=true]', '[aria-pressed=true]', ':checked',
          'input:not([type=checkbox], [type=radio])', 'select', 'a[href^="mailto:"]',
          '[data-fk=tm-imp]')      # opens the window of the system, which the page does not see


async def explore(p, route, prepare=None, within=None, seen=None):
    """Press every control of a page, on the page as it opens (or as
    ``prepare`` leaves it). ``within`` keeps to one part of it, ``seen`` holds
    the kinds already pressed elsewhere."""
    p.allow(r"HTTP 50[23]: POST /api/scan/preflight",      # the domains the synthetic archive refuses
            r"HTTP (404|410): GET /api/s/")                # the scans that are no more
    seen = set() if seen is None else seen
    start = {"wt_theme": p.journey.theme, "wt_lang": p.lang, **p.journey.storage}

    async def arrive():
        # As the visitor was at the start: the last control may have changed
        # the language, the theme, the display.
        await p.run("""(kept) => { if (location.protocol !== 'http:') return;
            localStorage.clear(); for (const [k, v] of Object.entries(kept)) localStorage.setItem(k, v); }""", start)
        await p.type_address(route)
        if prepare:
            await prepare(p)

    await arrive()
    controls = [c for c in await p.run(_CONTROLS, None) if c["kind"] not in seen]
    seen.update(c["kind"] for c in controls)
    aim, first = "[data-bench]", True
    for control in controls:
        if not first:
            await arrive()
        first = False
        await p.run(_CONTROLS, control["kind"])
        inside = await p.run("w => { const e = document.querySelector('[data-bench]'); return !!e && (!w || !!e.closest(w)); }", within)
        if not inside:
            continue
        still = await p.run("s => s.some(x => document.querySelector('[data-bench]').matches(x))", list(_STILL))
        files, requests = set(p.tab.firefox.downloads.iterdir()), len(p.tab.requests)
        before, field = await p.run(_STATE), await p.run(_FIELD)
        p.tab.opened.clear()
        try:
            await p.click(aim)
        except Broken as exc:
            p.steps.append(f"press {control['name']} on {route}")
            p.problem(str(exc))
            continue
        p.steps[-1] = f"press {control['name']} on {route}"
        try:
            after, landed = await p.run(_STATE), await p.run(_FIELD)
        except Exception:  # noqa: BLE001  (the page went elsewhere: that is a change)
            continue
        changed = (after != before or landed not in ("", field) or p.tab.opened or len(p.tab.requests) > requests
                   or set(p.tab.firefox.downloads.iterdir()) != files)
        if not changed and not still:
            p.problem("nothing happens")
        for window in p.tab.opened:
            await p.tab.firefox.send("browsingContext.close", {"context": window["context"]})
        p.tab.opened.clear()


_PLACES = {
    "home": ("/", "seeded"), "history": ("/history", "live"), "settings": ("/config", "seeded"), "themes": ("/themes", "seeded"),
    "changelog": ("/changelog", "seeded"), "legal": ("/legal", "seeded"), "notfound": ("/no-such-page", "seeded"),
    "setup": ("/setup", "seeded"), "scope": ("/scope/acme-industries.example", "seeded"), "compare": ("/compare/{report}/{report2}", "seeded"),
    "running": ("/s/{running}", "live"), "queued": ("/s/{queued}", "live"), "failed": ("/s/{failed}", "seeded"),
    "refused": ("/s/{refused}", "seeded"), "expired": ("/s/{expired}", "seeded"), "missing": ("/s/{missing}", "seeded"),
    "report": ("/s/{report}", "seeded"), "sparse": ("/s/{sparse}", "seeded"), "nopage": ("/s/{nopage}", "seeded"),
    "timeline": ("/s/{report}?view=activity", "seeded"), "urls": ("/s/{report}?view=urls", "seeded"),
    "cards": ("/s/{report}?view=cards", "seeded"), "alike": ("/s/{report}?view=cards&ct=like", "seeded"), "terms": ("/terms", "seeded"),
    "guide": ("/guide", "seeded"), "sample": ("/s/demo", "seeded"), "imported": ("/s/{imported}", "imported"),
    "text": ("/s/{report}?view=text", "seeded"), "marks": ("/s/{report}?view=marks", "seeded"),
}


def _place(name, route, state):
    async def walk(p):
        await explore(p, route)
    walk.__doc__ = f"Every control of {route}, one by one."
    journey(f"explore-{name}", state=state, own=True)(walk)


for _name, (_route, _state) in _PLACES.items():
    _place(_name, _route, _state)
