"""The watch itself: each kind of trouble, caused on purpose, is noticed."""
from bench import journey

_TROUBLES = {
    "script error": "() => { setTimeout(() => { throw new Error('on purpose'); }, 0); }",
    "unhandled rejection": "() => { Promise.reject(new Error('on purpose')); }",
    "console error": "() => { console.error('on purpose'); }",
    "console warn": "() => { console.warn('on purpose'); }",
    "HTTP 404": "() => { fetch('/no-such-file.js'); }",
    # The policy of the page refuses another host before anything is asked of it.
    "blocked by the CSP": "() => { const s = document.createElement('script'); s.src = 'https://elsewhere.example/x.js'; document.head.append(s); }",
    "a browser dialog opened": "() => { setTimeout(() => confirm('on purpose'), 0); }",
    "px wide in a window": "() => { const d = document.createElement('div'); d.style.cssText = 'width: 3000px; height: 10px'; document.getElementById('view-legal').append(d); document.documentElement.style.overflow = document.body.style.overflow = 'visible'; }",
}


@journey(essential=True)
async def watch_notices(p):
    """A page made to fail in every way the bench looks for."""
    unseen = []
    for sign, cause in _TROUBLES.items():
        await p.type_address("/legal")
        kept = list(p.problems)
        await p.run(cause)
        await p.pause(.25)
        await p.look()
        if not any(sign in line for line in p.problems[len(kept):]):
            unseen.append(f"{sign}: {p.problems[len(kept):]}")
        p.problems[:] = kept
    # A control under another one, and a keyboard left nowhere.
    await p.type_address("/legal")
    await p.run("() => { const d = document.createElement('div'); d.style.cssText = 'position: fixed; inset: 0; z-index: 9999'; document.body.append(d); }")
    kept = list(p.problems)
    await p.covered(".navbar")
    if not any("covered:" in line for line in p.problems[len(kept):]):
        unseen.append("a control under another one")
    p.problems[:] = kept
    await p.type_address("/legal")
    await p.run("() => { const b = document.createElement('button'); b.textContent = 'x'; b.onclick = () => b.remove(); document.getElementById('view-legal').prepend(b); b.focus(); }")
    await p.press("Enter")
    if not any("lost its place" in line for line in p.problems[len(kept):]):
        unseen.append("a keyboard left nowhere")
    p.problems[:] = kept
    p.check(not unseen, f"not noticed: {unseen}")
