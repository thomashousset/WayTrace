#!/usr/bin/env python3
"""Walk the WayTrace interface in a real Firefox, offline, and say what breaks.

    <venv python> tools/e2e/bench.py [--only <pattern>] [--out <dir>]
        [--root <another tree>] [--essential] [--list]

Starts the application against the synthetic archive of tools/capture, then
plays the journeys of tools/e2e/journeys with a real mouse, a real keyboard
and, at phone size, a finger. README.md says what is watched and how to add a
journey.
"""
from __future__ import annotations

import argparse
import asyncio
import fnmatch
import importlib
import importlib.util
import inspect
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

SIZES = {"desktop": (1440, 900), "phone": (390, 844)}
STATES = ("fresh", "empty", "seeded", "related", "files", "commoncrawl", "starting", "live", "imported", "held")


# What every journey may meet without a word.
EXPECTED = ()


# ---------------------------------------------------------------------------
# Journeys
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Journey:
    name: str
    walk: object                    # async function taking a Page
    state: str = "seeded"           # what the instance holds (offline.STATES)
    sizes: tuple = ("desktop", "phone")
    langs: tuple = ("en",)          # the languages it is played in
    theme: str = "dark"
    own: bool = False               # changes the instance: played on a copy of its own
    essential: bool = False         # part of the short run (continuous integration)
    storage: dict = field(default_factory=dict)
    allow: tuple = ()               # troubles that are what the journey is about (regular expressions)


JOURNEYS: list[Journey] = []


def journey(name: str | None = None, **options):
    """Declare a journey: one function, one thing a person comes to do."""
    def keep(walk):
        JOURNEYS.append(Journey(name or walk.__name__.replace("_", "-"), walk, **options))
        return walk
    return keep


class Broken(Exception):
    """The journey cannot go on."""


# ---------------------------------------------------------------------------
# What a journey is given
# ---------------------------------------------------------------------------

class Page:
    """A visitor in front of a window. Every act waits for the page to settle,
    then looks at what the page did not say: errors, refused requests, a page
    wider than its window, a focus that fell on nothing."""

    def __init__(self, tab, instance: "Instance", journey: Journey, lang: str, size: str) -> None:
        self.tab, self.instance, self.journey, self.lang, self.size = tab, instance, journey, lang, size
        self.steps: list[str] = []
        self.problems: list[str] = []
        self.allowed = [re.compile(p) for p in (*EXPECTED, *journey.allow)]
        self.shots: list[Path] = []
        self.out: Path | None = None

    # -- facts --------------------------------------------------------------

    @property
    def phone(self) -> bool:
        return self.size == "phone"

    @property
    def fr(self) -> bool:
        return self.lang == "fr"

    @property
    def ids(self) -> dict:
        return self.instance.ids

    def say(self, en: str, fr: str) -> str:
        return fr if self.fr else en

    async def js(self, expression: str):
        return await self.tab.js(expression)

    async def run(self, function: str, *args):
        return await self.tab.run(function, *args)

    async def count(self, css: str, text: str | None = None) -> int:
        return await self.run("(c, t) => __bench.find(c, t).length", css, text)

    async def text(self, css: str) -> str:
        """The words on screen of the first such element, "" when there is none."""
        return await self.run("c => { const e = __bench.find(c, null)[0]; return e ? __bench.words(e) : ''; }", css)

    async def texts(self, css: str) -> list[str]:
        return await self.run("c => __bench.find(c, null).map(__bench.words)", css)

    async def value(self, css: str) -> str:
        return await self.run("c => { const e = document.querySelector(c); return e ? e.value : null; }", css)

    async def attr(self, css: str, name: str) -> str | None:
        return await self.run("(c, n) => { const e = document.querySelector(c); return e ? e.getAttribute(n) : null; }", css, name)

    async def hash(self) -> str:
        return await self.js("location.hash")

    async def view(self) -> str:
        return await self.js("(document.querySelector('.view.active') || {}).id || ''")

    async def focus(self) -> str:
        return await self.js("document.activeElement === document.body ? '' : __bench.name(document.activeElement)")

    # -- verdicts -----------------------------------------------------------

    def problem(self, what: str) -> None:
        at = self.steps[-1] if self.steps else "before the first step"
        line = f"{what}  [after: {at}]"
        if line not in self.problems:
            self.problems.append(line)

    def check(self, true, what: str) -> bool:
        """Note a problem and go on."""
        if not true:
            self.problem(what)
        return bool(true)

    def need(self, true, what: str) -> None:
        """Stop here: what follows would make no sense."""
        if not true:
            raise Broken(what)

    def allow(self, *patterns: str) -> None:
        self.allowed += [re.compile(p) for p in patterns]

    async def look(self, keyboard_from: str | None = None) -> None:
        """What the page did not tell its reader."""
        try:
            said = await self.js("window.__bench ? __bench.drain() : []") or []
            wide = await self.js("[document.documentElement.scrollWidth, innerWidth]")
        except Exception as exc:  # noqa: BLE001
            self.problem(f"the page does not answer: {exc}")
            return
        for trouble in self.tab.troubles + said:
            if not any(p.search(trouble) for p in self.allowed):
                self.problem(trouble)
        self.tab.troubles.clear()
        for prompt in self.tab.prompts:
            self.problem(f"a browser dialog opened: {prompt}")
        self.tab.prompts.clear()
        if wide[0] > wide[1] + 1:
            who = await self.run("""() => { const w = innerWidth; const out = [];
                for (const e of document.querySelectorAll('body *')) { const r = e.getBoundingClientRect();
                  if (r.right > w + 1 && __bench.shown(e) && ![...e.children].some(c => c.getBoundingClientRect().right > w + 1)) out.push(__bench.name(e)); }
                return out.slice(0, 3); }""")
            self.problem(f"the page is {wide[0]} px wide in a window of {wide[1]}: {', '.join(who)}")
        if keyboard_from:
            on = await self.focus()
            if not on:
                self.problem(f"the keyboard lost its place: it was on {keyboard_from}, it is on nothing")

    async def _done(self, step: str, *, look: bool = True, keyboard_from: str | None = None, budget: float = 8.0) -> None:
        self.steps.append(step)
        if not await self.tab.settle(budget):
            self.problem(f"the page was still moving after {budget:.0f} s")
        if look:
            await self.look(keyboard_from)

    # -- going places -------------------------------------------------------

    async def open(self, route: str) -> None:
        """Open an address of the application: "/history", "/s/{report}?cat=emails"."""
        route = re.sub(r"\{(\w+)\}", lambda m: self.ids[m.group(1)], route)
        target = f"{self.tab.origin}/#{route}"
        same = (await self.js("location.origin")) == self.tab.origin and await self.js("!!document.getElementById('wt-main')")
        await self.tab.goto(target)
        await self._done(f"open {route}" + (" (same document)" if same else ""))

    async def type_address(self, route: str) -> None:
        """A new visit: the document is loaded again, whatever was open."""
        await self.tab.goto("about:blank")
        await self.open(route)

    async def reload(self) -> None:
        await self.tab.reload()
        await self._done("reload")

    async def back(self) -> None:
        await self.tab.travel(-1)
        await asyncio.sleep(0.05)
        await self._done("Back")

    async def forward(self) -> None:
        await self.tab.travel(1)
        await asyncio.sleep(0.05)
        await self._done("Forward")

    async def second_tab(self, route: str) -> "Page":
        """Another tab of the same browser: same storage, same visitor."""
        tab = await self.tab.firefox.tab(self.tab.origin, size=self.tab.size, lang=self.lang, share=self.tab)
        page = Page(tab, self.instance, self.journey, self.lang, self.size)
        page.steps, page.problems, page.allowed, page.out = self.steps, self.problems, self.allowed, self.out
        await page.open(route)
        return page

    # -- the hands ----------------------------------------------------------

    async def _aim(self, css: str, text: str | None, nth: int) -> tuple[float, float]:
        """Bring the control where a person could press it, and say where."""
        what = css + (f' "{text}"' if text else "") + (f" (no. {nth + 1})" if nth else "")
        deadline = time.monotonic() + 6
        while True:
            n = await self.count(css, text)
            if n > nth:
                break
            if time.monotonic() > deadline:
                raise Broken(f"not on screen: {what}")
            await asyncio.sleep(0.05)
        for block in ("nearest", "center", "start", "end"):
            spot = await self.run("""async (c, t, n, block) => {
                const el = __bench.find(c, t)[n]; if (!el) return null;
                if (block !== 'nearest' || !__bench.reach(el)) el.scrollIntoView({ block, inline: 'nearest', behavior: 'instant' });
                await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
                return __bench.reach(el);
            }""", css, text, nth, block)
            if spot:
                return spot[0], spot[1]
        over = await self.run("(c, t, n) => { const el = __bench.find(c, t)[n]; return el ? __bench.name(__bench.over(el)) : 'nothing'; }", css, text, nth)
        raise Broken(f"{what} cannot be pressed: {over} is over it")

    async def click(self, css: str, text: str | None = None, nth: int = 0, *, look: bool = True, budget: float = 8.0) -> None:
        """Press a control with the mouse, or with a finger on a phone."""
        x, y = await self._aim(css, text, nth)
        await self.tab.pointer([(x, y)])
        await self._done(("tap " if self.phone else "click ") + css + (f' "{text}"' if text else "") + (f" [{nth}]" if nth else ""), look=look, budget=budget)

    async def open_row(self, nth: int = 0) -> None:
        """Open the detail of a line of the report, by the line itself: its
        arrow is there for the keyboard alone."""
        await self.click("#r2-main .r2-row .r2-val-text", nth=nth)

    async def pause(self, seconds: float) -> None:
        """Let time pass, for what the page does by itself."""
        await asyncio.sleep(seconds)

    async def hover(self, css: str, text: str | None = None, nth: int = 0) -> None:
        x, y = await self._aim(css, text, nth)
        await self.tab.pointer([(x, y)], press=False)
        await self._done(f"hover {css}")

    async def drag(self, css: str, start: tuple[float, float], end: tuple[float, float]) -> None:
        """Press at one fraction of the element, let go at another."""
        await self._aim(css, None, 0)
        box = await self.run("c => { const r = __bench.find(c, null)[0].getBoundingClientRect(); return [r.left, r.top, r.width, r.height]; }", css)
        a, b = ((box[0] + box[2] * fx, box[1] + box[3] * fy) for fx, fy in (start, end))
        middle = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        await self.tab.pointer([a, middle, b])
        await self._done(f"drag over {css}")

    async def press(self, *names: str, keeps_place: bool = True, look: bool = True) -> None:
        """Press keys. The keyboard must still be somewhere afterwards."""
        before = await self.focus()
        await self.tab.keys(*names)
        await self._done("press " + " ".join(names), look=look, keyboard_from=before if keeps_place and before else None)

    async def write(self, text: str, *, look: bool = True) -> None:
        await self.tab.keys(*["Space" if c == " " else c for c in text])
        await self._done(f"type “{text}”", look=look)

    async def fill(self, css: str, text: str) -> None:
        """Click in a field, empty it, type."""
        await self.click(css, look=False)
        await self.tab.keys("Control+a", "Backspace")
        if text:
            await self.write(text)
        else:
            await self._done(f"empty {css}")

    async def choose(self, css: str, value: str) -> None:
        """Pick an option of a list with the keyboard, as a person can."""
        await self.run("c => { const e = __bench.find(c, null)[0]; e.scrollIntoView({ block: 'center' }); e.focus(); }", css)
        moves = await self.run("""(c, v) => { const e = __bench.find(c, null)[0]; const at = [...e.options].findIndex(o => o.value === v || o.text === v);
            return at < 0 ? null : at - e.selectedIndex; }""", css, value)
        self.need(moves is not None, f"{css} does not offer {value}")
        await self.tab.keys(*(["ArrowDown" if moves > 0 else "ArrowUp"] * abs(moves) or ["Shift"]))
        await self._done(f"choose {value} in {css}")

    # -- waiting and expecting ----------------------------------------------

    async def see(self, css: str, text: str | None = None, seconds: float = 8) -> None:
        deadline = time.monotonic() + seconds
        while not await self._count_or_none(css, text):
            if time.monotonic() > deadline:
                raise Broken(f"expected on screen: {css}" + (f' "{text}"' if text else ""))
            await asyncio.sleep(0.05)

    async def _count_or_none(self, css: str, text: str | None) -> int:
        try:
            return await self.count(css, text)
        except Exception:  # noqa: BLE001  (between two documents)
            return 0

    async def gone(self, css: str, text: str | None = None, seconds: float = 8) -> None:
        deadline = time.monotonic() + seconds
        while await self.count(css, text):
            if time.monotonic() > deadline:
                raise Broken(f"should have gone: {css}" + (f' "{text}"' if text else ""))
            await asyncio.sleep(0.05)

    async def until(self, expression: str, what: str, seconds: float = 10) -> None:
        deadline = time.monotonic() + seconds
        while True:
            try:
                if await self.js(f"!!({expression})"):
                    return
            except Exception:  # noqa: BLE001  (between two documents)
                pass
            if time.monotonic() > deadline:
                raise Broken(f"never came: {what}")
            await asyncio.sleep(0.05)

    async def clipboard(self) -> str:
        """What was copied, read by pasting it in an empty page."""
        tab = await self.tab.firefox.tab(self.tab.origin, size=(600, 400), lang=self.lang, share=self.tab)
        try:
            await tab.goto(self.tab.origin + "/robots.txt")
            await tab.run("() => { document.body.textContent = ''; const a = document.createElement('textarea'); document.body.append(a); a.focus(); }")
            await tab.activate()
            await tab.keys("Control+v")
            return await tab.run("() => document.querySelector('textarea').value")
        finally:
            await tab.close()
            await self.tab.activate()

    async def download(self, act) -> tuple[str, bytes]:
        """Do something that saves a file; its name and what is in it."""
        folder = self.tab.firefox.downloads
        before = set(folder.iterdir())
        await act
        deadline = time.monotonic() + 10
        while True:
            new = [f for f in folder.iterdir() if f not in before and f.suffix != ".part"]
            if new and not any(f.suffix == ".part" for f in folder.iterdir()):
                size = -1
                while size != new[0].stat().st_size:      # still being written
                    size = new[0].stat().st_size
                    await asyncio.sleep(0.05)
                if size:
                    return new[0].name, new[0].read_bytes()
            if time.monotonic() > deadline:
                raise Broken("no file was saved")
            await asyncio.sleep(0.05)

    async def give_file(self, css: str, path: Path) -> None:
        """Choose a file in a field: the window of the system is outside of
        the page, and cannot be driven."""
        found = await self.tab.firefox.send("browsingContext.locateNodes", {
            "context": self.tab.context, "locator": {"type": "css", "value": css}})
        self.need(found.get("nodes"), f"no field {css}")
        await self.tab.firefox.send("input.setFiles", {
            "context": self.tab.context, "element": {"sharedId": found["nodes"][0]["sharedId"]}, "files": [str(path)]})
        await self._done(f"choose {path.name} in {css}")

    async def covered(self, within: str = "body") -> None:
        """Every control on screen can be pressed once scrolled to."""
        found = await self.run("""async (within) => {
            const out = [], keep = scrollY, seen = new Set();
            const root = document.querySelector(within);
            for (const el of root.querySelectorAll('a[href], button, input, select, textarea, summary, [role=button], [role=tab], [onclick]')) {
              if (!__bench.shown(el) || el.disabled || el.closest('[inert], [aria-hidden=true]') || el.classList.contains('skip-link')) continue;
              const kind = el.matches('.st-mark') ? 'pin' : el.tagName + '|' + el.className + '|' + (el.closest('tr, li') ? 'row' : __bench.words(el).slice(0, 30));
              if (seen.has(kind)) continue; seen.add(kind);
              if (!el.checkVisibility({ opacityProperty: true, visibilityProperty: true })) continue;
              const small = el.matches('input') && el.getBoundingClientRect().width < 3;   // drawn by its label
              let ok = small;
              for (const block of ['nearest', 'center', 'end']) {
                if (ok) break;
                el.scrollIntoView({ block, inline: 'nearest', behavior: 'instant' });
                await new Promise(r => requestAnimationFrame(r));
                ok = !!__bench.reach(el) || __bench.same(el, __bench.over(el));
              }
              if (!ok) out.push(__bench.name(el) + ' under ' + __bench.name(__bench.over(el)));
            }
            scrollTo({ top: keep, behavior: 'instant' });
            return out;
        }""", within)
        self.steps.append(f"look at every control of {within}")
        for line in found:
            self.problem(f"covered: {line}")
        await self.tab.settle()

    async def shot(self, name: str) -> None:
        if self.out:
            path = self.out / f"{self.journey.name}--{self.size}--{self.lang}--{name}.png"
            await self.tab.png(path)
            self.shots.append(path)


# ---------------------------------------------------------------------------
# The instance
# ---------------------------------------------------------------------------

class Instance:
    """The application under test, in a process of its own (server.py)."""

    def __init__(self, options, scratch: Path) -> None:
        self.options, self.scratch = options, scratch
        self.process: asyncio.subprocess.Process | None = None
        self.port, self.base, self.state = 0, "", None
        self.ids: dict = {}
        self.cookie, self.sessions = None, {}
        self.blocked: list[str] = []

    async def start(self, *, resume: bool = False) -> "Instance":
        command = [sys.executable, str(HERE / "server.py"), "--root", str(self.options.root), "--scratch", str(self.scratch),
                   "--port", str(self.port), "--server", self.options.server] + (["--resume"] if resume else [])
        self.log = open(self.scratch.with_suffix(".log"), "ab")
        self.process = await asyncio.create_subprocess_exec(
            *command, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=self.log,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}, start_new_session=True, limit=2 ** 22)
        await self._answer()
        return self

    async def _answer(self) -> None:
        line = await asyncio.wait_for(self.process.stdout.readline(), 240)
        if not line:
            tail = self.scratch.with_suffix(".log").read_text("utf-8", "replace")[-1500:]
            raise RuntimeError(f"the instance stopped.\n{tail}")
        said = json.loads(line)
        if "error" in said:
            raise RuntimeError(f"the instance refused: {said['error']}")
        self.base, self.state, self.ids = said["base"], said["state"], said["ids"]
        self.port = int(self.base.rsplit(":", 1)[1])
        self.cookie, self.sessions, self.blocked = said["cookie"], said["sessions"], said["blocked"]

    async def order(self, do: str, **more) -> None:
        self.process.stdin.write((json.dumps({"do": do, **more}) + "\n").encode())
        await self.process.stdin.drain()
        await self._answer()

    async def reach(self, state: str) -> None:
        if STATES.index(self.state) < STATES.index(state):
            await self.order("advance", state=state)

    async def cut(self) -> None:
        """The server dies, as a machine that is switched off."""
        await self.order("save")
        self.process.kill()
        await self.process.wait()

    async def again(self) -> None:
        """It comes back at the same address, with what it had kept."""
        await self.start(resume=True)

    async def stop(self) -> None:
        if self.process and self.process.returncode is None:
            try:
                self.process.stdin.write(b'{"do": "stop"}\n')
                await asyncio.wait_for(self.process.wait(), 20)
            except (asyncio.TimeoutError, ConnectionError):
                self.process.kill()
                await self.process.wait()


async def seed(options, folder: Path) -> Path:
    """One instance filled once; the others start on a copy of its files."""
    model = folder / "model"
    instance = await Instance(options, model).start()
    await instance.reach("seeded")
    await instance.order("save")
    await instance.stop()
    if instance.blocked:
        raise RuntimeError("the instance tried to leave the machine: " + "; ".join(instance.blocked))
    return model


# ---------------------------------------------------------------------------
# The run
# ---------------------------------------------------------------------------

@dataclass
class Turn:
    journey: Journey
    size: str
    lang: str
    seconds: float = 0.0
    problems: list = field(default_factory=list)
    steps: list = field(default_factory=list)

    @property
    def name(self) -> str:
        return f"{self.journey.name}--{self.size}--{self.lang}"


class Lane:
    """One browser and its instances: every turn of one size."""

    def __init__(self, options, folder: Path, model: Path, size: str, capture) -> None:
        self.options, self.folder, self.model, self.size, self.capture = options, folder, model, size, capture
        self.shared: Instance | None = None
        self.count = 0

    async def instance(self, journey: Journey) -> Instance:
        if journey.own or journey.state in ("fresh", "empty", "commoncrawl", "starting"):
            self.count += 1
            scratch = self.folder / f"{self.size}-{self.count}"
            if journey.state in ("fresh", "empty"):
                one = await Instance(self.options, scratch).start()
            else:
                shutil.copytree(self.model, scratch)
                one = await Instance(self.options, scratch).start(resume=True)
            await one.reach(journey.state)
            return one
        if self.shared is None:
            scratch = self.folder / f"{self.size}-shared"
            shutil.copytree(self.model, scratch)
            self.shared = await Instance(self.options, scratch).start(resume=True)
        await self.shared.reach(journey.state)
        return self.shared

    async def play(self, turns: list[Turn], report) -> None:
        from bidi import Firefox
        binary = self.capture.find_firefox(self.options.firefox)
        async with Firefox(self.capture, binary, self.folder, touch=self.size == "phone",
                           own_sandbox=not self.options.no_browser_sandbox) as firefox:
            try:
                for turn in sorted(turns, key=lambda t: STATES.index(t.journey.state)):
                    await self._one(firefox, turn)
                    report(turn)
            finally:
                if self.shared:
                    await self.shared.stop()
        hosts = firefox.sink.page_hosts()
        self.hosts = hosts

    async def _one(self, firefox, turn: Turn) -> None:
        started, one, page, tab = time.monotonic(), None, None, None
        journey = turn.journey
        try:
            one = await self.instance(journey)
            session = one.sessions.get(self.options.visitor)      # none before the instance has accounts
            cookies = {one.cookie: session} if session else {}
            tab = await firefox.tab(one.base, size=SIZES[self.size], lang=turn.lang, cookies=cookies,
                                    storage={"wt_theme": journey.theme, "wt_lang": turn.lang, **journey.storage})
            page = Page(tab, one, journey, turn.lang, self.size)
            page.out = self.options.out
            await asyncio.wait_for(journey.walk(page), self.options.timeout)
            await page.look()
        except Broken as exc:
            page.problem(f"STOPPED: {exc}")
        except asyncio.TimeoutError:
            turn.problems.append(f"STOPPED: longer than {self.options.timeout:.0f} s")
        except Exception as exc:  # noqa: BLE001  (a defect of the page or of the journey: both are reported)
            where = traceback.extract_tb(exc.__traceback__)
            line = next((f"{Path(f.filename).name}:{f.lineno}" for f in reversed(where) if "journeys" in f.filename), "")
            turn.problems.append(f"STOPPED: {type(exc).__name__}: {exc} {line}")
        finally:
            if page:
                turn.steps, turn.problems = page.steps, page.problems + turn.problems
                if turn.problems and self.options.out:
                    try:
                        await tab.png(self.options.out / f"{turn.name}.png")
                    except Exception:  # noqa: BLE001  (the picture is a help, not the verdict)
                        pass
            if tab:
                await tab.forget()
            if one:
                if one.blocked:
                    turn.problems.append("the instance tried to leave the machine: " + "; ".join(sorted(set(one.blocked))))
                if one is not self.shared:
                    await one.stop()
                    shutil.rmtree(one.scratch, ignore_errors=True)
                elif one.process.returncode is not None:
                    turn.problems.append("the shared instance stopped")
                    self.shared = None
            turn.seconds = time.monotonic() - started


def gather(root: Path) -> None:
    """The journeys kept beside this file, then those the tree under test adds."""
    # A journey does "from bench import journey": it must be this module.
    sys.modules.setdefault("bench", sys.modules[__name__])
    folders = [HERE / "journeys"]
    if (root / "tools" / "e2e" / "journeys").resolve() != folders[0]:
        folders.append(root / "tools" / "e2e" / "journeys")
    for folder in folders:
        for path in sorted(folder.glob("*.py")):
            spec = importlib.util.spec_from_file_location(f"journeys_{abs(hash(folder))}_{path.stem}", path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
    names = [j.name for j in JOURNEYS]
    twice = {n for n in names if names.count(n) > 1}
    if twice:
        raise SystemExit(f"bench: two journeys have the same name: {', '.join(sorted(twice))}")
    for one in JOURNEYS:
        assert inspect.iscoroutinefunction(one.walk), one.name


def plan(options) -> list[Turn]:
    patterns = [p.strip() for p in (options.only or "").split(",") if p.strip()]
    wanted, refused = [p for p in patterns if p[0] != "!"], [p[1:] for p in patterns if p[0] == "!"]
    named = lambda one, some: any(fnmatch.fnmatch(one.name, p) or p in one.name for p in some)  # noqa: E731
    turns = []
    for one in JOURNEYS:
        if wanted and not named(one, wanted) or named(one, refused):
            continue
        if options.essential and not one.essential:
            continue
        for size in one.sizes:
            # The short run plays each once: the desktop in the first language, the phone in the last.
            langs = one.langs if not options.essential else one.langs[-1:] if size == "phone" else one.langs[:1]
            for lang in langs:
                if options.viewport in (size, "both") and options.lang in (lang, "all"):
                    turns.append(Turn(one, size, lang))
    return turns


async def walk(options, turns: list[Turn], folder: Path) -> list[str]:
    sys.path.insert(0, str(REPO / "tools" / "capture"))
    capture = importlib.import_module("capture")     # the catalogue is not used: the browser's profile and proxy are
    model = await seed(options, folder)
    done = 0

    def report(turn: Turn) -> None:
        nonlocal done
        done += 1
        print(f"  {'FAILED' if turn.problems else 'ok    '} {turn.name} ({turn.seconds:.1f} s, {len(turn.steps)} steps)", flush=True)
        for line in turn.problems:
            print(f"           {line}", flush=True)

    lanes = []
    for size in SIZES:
        mine = [t for t in turns if t.size == size]
        if mine:
            lanes.append((Lane(options, folder, model, size, capture), mine))
    if options.jobs > 1:
        await asyncio.gather(*(lane.play(mine, report) for lane, mine in lanes))
    else:
        for lane, mine in lanes:
            await lane.play(mine, report)
    return sorted({h for lane, _ in lanes for h in getattr(lane, "hosts", [])})


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bench.py", description="Walk the WayTrace interface in a real Firefox, offline.")
    parser.add_argument("--only", help="journeys to play: a name, a part of one, or a pattern; several separated by commas; "
                                       "!name leaves one out")
    parser.add_argument("--essential", action="store_true", help="the short run: the journeys marked essential, once a size, "
                                                                   "the desktop in English and the phone in French")
    parser.add_argument("--viewport", choices=(*SIZES, "both"), default="both")
    parser.add_argument("--lang", choices=("en", "fr", "all"), default="all")
    parser.add_argument("--root", type=Path, default=REPO, help="the tree whose application is tested (default: this one)")
    parser.add_argument("--server", default="offline:CaptureServer", help="MODULE:CLASS in <root>/tools/capture that makes the instance")
    parser.add_argument("--as", dest="visitor", help="who visits, for an instance with sessions of its own")
    parser.add_argument("--out", type=Path, help="where the pictures of what failed and results.json go")
    parser.add_argument("--jobs", type=int, default=2, help="1: the desktop then the phone; 2: both at once (default)")
    parser.add_argument("--timeout", type=float, default=900, help="seconds one journey may take (default 900)")
    parser.add_argument("--firefox", help="Firefox executable (default: the one on PATH)")
    parser.add_argument("--no-browser-sandbox", action="store_true", help="switch off Firefox's own process sandbox")
    parser.add_argument("--list", action="store_true", help="print the journeys and exit")
    options = parser.parse_args(argv)
    options.root = options.root.resolve()
    gather(options.root)
    if options.list:
        for one in JOURNEYS:
            about = (inspect.getdoc(one.walk) or "").split("\n")[0]
            print(f"{one.name:34} {one.state:11} {','.join(one.sizes):14} {','.join(one.langs):6}{' essential' if one.essential else ''}  {about}")
        return 0
    turns = plan(options)
    if not turns:
        print("bench: no journey matches", file=sys.stderr)
        return 2
    if options.out:
        options.out = options.out.resolve()
        options.out.mkdir(parents=True, exist_ok=True)

    def stopped(_signum, _frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, stopped)

    started = time.monotonic()
    folder = Path(tempfile.mkdtemp(prefix="waytrace-e2e-"))
    print(f"bench: {len(turns)} turns of {len({t.journey.name for t in turns})} journeys", flush=True)
    try:
        hosts = asyncio.run(walk(options, turns, folder))
    except KeyboardInterrupt:
        print("bench: interrupted", file=sys.stderr)
        return 130
    except RuntimeError as exc:
        print(f"bench: {exc}", file=sys.stderr)
        return 2
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    failed = [t for t in turns if t.problems]
    seconds = time.monotonic() - started
    if options.out:
        (options.out / "results.json").write_text(json.dumps({
            "seconds": round(seconds, 1), "refused_hosts": hosts,
            "turns": [{"name": t.name, "seconds": round(t.seconds, 1), "problems": t.problems, "steps": t.steps} for t in turns]}, indent=1), "utf-8")
    print(f"\nbench: {len(turns) - len(failed)} of {len(turns)} turns passed, {seconds:.0f} s")
    for turn in failed:
        print(f"  FAILED {turn.name}: {len(turn.problems)} problem(s)")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
