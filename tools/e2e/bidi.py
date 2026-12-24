"""A small Firefox driver over WebDriver BiDi, on aiohttp alone.

Firefox speaks the protocol itself when started with --remote-debugging-port,
so there is no geckodriver, no browser to download and no package to add.
Firefox here is one process; a Tab is one window of it with its own cookies
and storage, which is what makes a journey start as a first visit does.

What a person does goes through input.performActions: the browser gets a mouse
that moves, keys that go down and up, a finger on the glass. Reading the page
goes through scripts. The throw-away profile and the proxy that refuses
everything but loopback are those of tools/capture.
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

import aiohttp

# The code points the protocol gives the keys that write no character.
KEYS = {
    "Backspace": "\ue003", "Tab": "\ue004", "Enter": "\ue007", "Shift": "\ue008", "Control": "\ue009", "Alt": "\ue00a",
    "Escape": "\ue00c", "Space": " ", "PageUp": "\ue00e", "PageDown": "\ue00f", "End": "\ue010", "Home": "\ue011",
    "ArrowLeft": "\ue012", "ArrowUp": "\ue013", "ArrowRight": "\ue014", "ArrowDown": "\ue015", "Delete": "\ue017",
}

# Runs in every page before its own scripts: writes down what a page does not
# say to its user, and offers the few questions the driver keeps asking.
PRELOAD = r"""() => {
  if (window.__bench) return;
  const said = [];
  let last = performance.now();
  const touch = () => { last = performance.now(); };
  addEventListener('error', e => {
    if (e.message) said.push('script error: ' + e.message + (e.filename ? ' @ ' + e.filename.replace(location.origin, '') + ':' + e.lineno : ''));
    else if (e.target && e.target !== window) said.push('resource failed: ' + (e.target.src || e.target.href || e.target.tagName));
  }, true);
  addEventListener('unhandledrejection', e => said.push('unhandled rejection: ' + String(e.reason && (e.reason.stack || e.reason.message) || e.reason).slice(0, 400)));
  addEventListener('securitypolicyviolation', e => said.push('blocked by the CSP: ' + e.violatedDirective + ' ' + (e.blockedURI || '') + ' ' + (e.sourceFile || '') + ':' + e.lineNumber), true);
  new MutationObserver(touch).observe(document, { subtree: true, childList: true, attributes: true, characterData: true });
  addEventListener('input', touch, true); addEventListener('scroll', touch, true); addEventListener('focusin', touch, true);

  const shown = el => {
    if (!el || !el.isConnected || !el.checkVisibility({ visibilityProperty: true })) return false;
    // Kept for a screen reader alone: a table head on a phone, a label.
    const read = el.closest('thead, .sr-only');
    if (read && getComputedStyle(read).clipPath === 'inset(50%)') return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  const words = el => (el.innerText || el.value || el.getAttribute('aria-label') || '').replace(/\s+/g, ' ').trim();
  const name = el => {
    if (!el) return 'nothing';
    const id = el.id ? '#' + el.id : '', cls = typeof el.className === 'string' && el.className ? '.' + el.className.trim().split(/\s+/).slice(0, 6).join('.') : '';
    const say = words(el).slice(0, 40);
    return el.tagName.toLowerCase() + id + cls + (say ? ' "' + say + '"' : '');
  };
  // Same control: the element, what is in it, what holds it, its label.
  const same = (el, hit) => !!hit && (el === hit || el.contains(hit) || hit.contains(el) && getComputedStyle(hit).position !== 'fixed'
    || !!hit.closest('label') && hit.closest('label').control === el || !!el.closest('label') && el.closest('label').contains(hit));
  // A point of the element that a finger or a mouse would reach.
  const reach = el => {
    const W = innerWidth, H = innerHeight;
    for (const r of el.getClientRects()) {
      for (const [fx, fy] of [[.5, .5], [.25, .5], [.75, .5], [.5, .25], [.5, .75], [.1, .5], [.9, .5]]) {
        const x = r.left + r.width * fx, y = r.top + r.height * fy;
        if (x < 0 || y < 0 || x >= W || y >= H) continue;
        const hit = document.elementFromPoint(x, y);
        if (hit && (el === hit || el.contains(hit))) return [x, y];
      }
    }
    return null;
  };
  const over = el => {
    const r = el.getBoundingClientRect();
    return document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
  };
  const find = (css, text, all) => {
    const list = [...document.querySelectorAll(css)].filter(e => all || shown(e));
    if (text == null) return list;
    const whole = text.startsWith('='), t = (whole ? text.slice(1) : text).toLowerCase();
    return list.filter(e => { const w = words(e).toLowerCase(); return whole ? w === t : w.includes(t); });
  };
  window.__bench = {
    said, shown, words, name, same, reach, over, find,
    drain: () => said.splice(0),
    mark: touch,
    idle: () => {
      const moving = document.getAnimations ? document.getAnimations().filter(a => {
        const t = a.effect && a.effect.getComputedTiming(), on = a.effect && a.effect.target;
        // What a closed <details> holds is not painted: its transitions wait, and nobody waits for them.
        return a.playState === 'running' && t && isFinite(t.endTime) && t.endTime < 3000 && on && on.checkVisibility({ contentVisibilityAuto: true });
      }).length : 0;
      return document.readyState === 'complete' && !moving && !document.activeViewTransition ? performance.now() - last : 0;
    },
  };
}"""


class BiDiError(RuntimeError):
    pass


def _plain(value):
    """A value of the protocol as Python writes it."""
    if not isinstance(value, dict):
        return value
    kind = value.get("type")
    if kind in ("undefined", "null"):
        return None
    if kind == "array":
        return [_plain(v) for v in value.get("value", [])]
    if kind == "object":
        return {k if isinstance(k, str) else _plain(k): _plain(v) for k, v in value.get("value", [])}
    return value.get("value")


def _local(value) -> dict:
    """A Python value as the protocol takes it."""
    if value is None:
        return {"type": "null"}
    if isinstance(value, bool):
        return {"type": "boolean", "value": value}
    if isinstance(value, (int, float)):
        return {"type": "number", "value": value}
    if isinstance(value, str):
        return {"type": "string", "value": value}
    if isinstance(value, (list, tuple)):
        return {"type": "array", "value": [_local(v) for v in value]}
    return {"type": "object", "value": [[k, _local(v)] for k, v in value.items()]}


class Firefox:
    """One headless Firefox. ``touch`` makes it a phone for the page: a coarse
    pointer, no hover, touch events."""

    _EVENTS = ("log.entryAdded", "network.beforeRequestSent", "network.responseCompleted", "network.fetchError",
               "browsingContext.contextCreated", "browsingContext.contextDestroyed", "browsingContext.userPromptOpened")

    def __init__(self, capture, binary: str, scratch: Path, *, touch: bool = False, own_sandbox: bool = True) -> None:
        self.capture, self.binary, self.touch = capture, binary, touch
        self.home = Path(tempfile.mkdtemp(prefix="firefox-", dir=scratch))
        self.downloads = self.home / "downloads"
        self.downloads.mkdir()
        self.sink = capture.Sink()
        self.env = {k: v for k, v in os.environ.items() if k not in capture.Firefox._DROP}
        self.env.update({"MOZ_HEADLESS": "1", "MOZ_REMOTE_SETTINGS_DEVTOOLS": "1"})
        if not own_sandbox:
            self.env.update({name: "1" for name in capture.Firefox._NO_SANDBOX})
        self.process: subprocess.Popen | None = None
        self.tabs: dict[str, Tab] = {}
        self._next = 0
        self._waiting: dict[int, asyncio.Future] = {}
        self._reader: asyncio.Task | None = None

    async def __aenter__(self) -> "Firefox":
        try:
            await self._start()
        except BaseException:
            await self.close()
            raise
        return self

    async def __aexit__(self, *_exc) -> None:
        await self.close()

    async def _start(self) -> None:
        profile = self.home / "profile"
        profile.mkdir()
        prefs = self.capture._prefs(self.sink.port, "dark", "en", self.touch)
        prefs.update({
            "browser.download.folderList": 2, "browser.download.dir": str(self.downloads),
            "browser.download.useDownloadDir": True, "browser.download.always_ask_before_handling_new_types": False,
            "browser.download.manager.addToRecentDocs": False, "browser.download.alwaysOpenPanel": False,
            "browser.helperApps.neverAsk.saveToDisk": "text/html,text/csv,text/markdown,text/plain,application/json,"
                                                      "application/x-ndjson,application/octet-stream",
            # The language is set per tab; this is only what is left without it.
            "dom.disable_open_during_load": True, "browser.tabs.warnOnClose": False,
        })
        with open(profile / "user.js", "w", encoding="utf-8") as fh:
            for key, value in prefs.items():
                fh.write(f"user_pref({json.dumps(key)}, {self.capture._pref_js(value)});\n")
        self._log = open(self.home / "firefox.log", "w+", encoding="utf-8", errors="replace")
        self.process = subprocess.Popen(
            [self.binary, "--headless", "--no-remote", "--profile", str(profile), "--remote-debugging-port=0", "about:blank"],
            env=self.env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=self._log, start_new_session=True)
        address = await self._address()
        self.http = aiohttp.ClientSession()
        self.ws = await self.http.ws_connect(address + "/session", max_msg_size=0)
        self._reader = asyncio.create_task(self._read())
        answer = await self.send("session.new", {"capabilities": {}})
        self.version = answer["capabilities"].get("browserVersion", "?")
        await self.send("session.subscribe", {"events": list(self._EVENTS)})
        await self.send("script.addPreloadScript", {"functionDeclaration": PRELOAD})

    async def _address(self, seconds: float = 60) -> str:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            found = re.search(r"WebDriver BiDi listening on (ws://\S+)", (self.home / "firefox.log").read_text("utf-8", "replace"))
            if found:
                return found.group(1)
            if self.process.poll() is not None:
                break
            await asyncio.sleep(0.05)
        tail = (self.home / "firefox.log").read_text("utf-8", "replace")[-600:]
        raise BiDiError(f"Firefox did not open its debugging port. {tail}")

    async def close(self) -> None:
        if self._reader:
            try:
                await self.send("session.end", {}, timeout=5)
            except Exception:  # noqa: BLE001  (closing regardless)
                pass
            self._reader.cancel()
            await self.ws.close()
            await self.http.close()
        if self.process:
            # The whole session: Firefox starts content and helper processes.
            try:
                os.killpg(self.process.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            self.process.wait()
            self._log.close()
        self.sink.shutdown()
        self.sink.server_close()
        shutil.rmtree(self.home, ignore_errors=True)

    # -- the wire -----------------------------------------------------------

    async def _read(self) -> None:
        async for message in self.ws:
            data = json.loads(message.data)
            if data.get("type") == "event":
                self._event(data["method"], data["params"])
                continue
            future = self._waiting.pop(data.get("id"), None)
            if future is None or future.done():
                continue
            if data.get("type") == "error":
                future.set_exception(BiDiError(f"{data.get('error')}: {str(data.get('message'))[:600]}"))
            else:
                future.set_result(data.get("result") or {})
        for future in self._waiting.values():
            if not future.done():
                future.set_exception(BiDiError("Firefox closed the connection"))

    async def send(self, method: str, params: dict, timeout: float = 60) -> dict:
        self._next += 1
        number, future = self._next, asyncio.get_running_loop().create_future()
        self._waiting[number] = future
        await self.ws.send_str(json.dumps({"id": number, "method": method, "params": params}))
        try:
            return await asyncio.wait_for(future, timeout)
        except asyncio.TimeoutError:
            self._waiting.pop(number, None)
            raise BiDiError(f"{method} did not answer within {timeout:.0f} s") from None

    def _event(self, method: str, params: dict) -> None:
        context = params.get("context") or (params.get("source") or {}).get("context")
        if method == "browsingContext.contextCreated":
            opener = self.tabs.get(params.get("originalOpener") or "")
            if opener and not params.get("parent"):
                opener.opened.append({"context": context, "url": params.get("url")})
            return
        if method == "browsingContext.contextDestroyed":
            return
        tab = self.tabs.get(context)
        if tab:
            tab._event(method, params)
            return
        if method == "network.beforeRequestSent":
            # A window the page opened: what it asks for first is its address.
            for other in self.tabs.values():
                for window in other.opened:
                    if window["context"] == context and window["url"] in (None, "about:blank"):
                        window["url"] = params["request"]["url"]

    async def tab(self, origin: str, *, size: tuple[int, int], lang: str, storage: dict | None = None,
                  cookies: dict | None = None, share: "Tab | None" = None) -> "Tab":
        """A window. ``share`` opens it beside another one, with its storage."""
        user = share.user if share else (await self.send("browser.createUserContext", {}))["userContext"]
        context = (await self.send("browsingContext.create", {"type": "tab", "userContext": user}))["context"]
        tab = Tab(self, context, user, origin, size)
        self.tabs[context] = tab
        await self.send("browsingContext.setViewport", {"context": context, "viewport": {"width": size[0], "height": size[1]}})
        try:
            await self.send("emulation.setLocaleOverride", {"locale": "fr-FR" if lang == "fr" else "en-US", "contexts": [context]})
        except BiDiError:
            pass     # an older Firefox: the language stored below does it
        host = urlsplit(origin).hostname
        for name, value in (cookies or {}).items():
            await self.send("storage.setCookie", {
                "cookie": {"name": name, "value": {"type": "string", "value": value}, "domain": host, "path": "/", "httpOnly": True},
                "partition": {"type": "storageKey", "userContext": user}})
        if storage:
            # On a page of the origin that runs nothing, before the first visit.
            await self.send("browsingContext.navigate", {"context": context, "url": origin + "/robots.txt", "wait": "complete"})
            await tab.run("(entries) => { for (const [k, v] of Object.entries(entries)) localStorage.setItem(k, v); }", storage)
        tab.quiet_start()
        return tab


class Tab:
    """One window: what a person does in it, and what can be read from it."""

    def __init__(self, firefox: Firefox, context: str, user: str, origin: str, size: tuple[int, int]) -> None:
        self.firefox, self.context, self.user, self.origin, self.size = firefox, context, user, origin, size
        self.opened: list[dict] = []        # windows this one opened: {"context", "url"}
        self.prompts: list[str] = []        # alert(), confirm() and the like
        self.quiet_start()
        self._pointer = (0.0, 0.0)

    def quiet_start(self) -> None:
        self.troubles: list[str] = []       # what went wrong and nobody was told
        self.requests: list[dict] = []      # every request, in order
        self._flying: dict[str, float] = {}

    # -- what the browser says of it ----------------------------------------

    def _event(self, method: str, params: dict) -> None:
        if method == "log.entryAdded":
            level, text = params.get("level"), (params.get("text") or "")[:500]
            if level in ("error", "warn"):
                frames = (params.get("stackTrace") or {}).get("callFrames") or [{}]
                at = f" @ {frames[0].get('url', '').replace(self.origin, '')}:{frames[0].get('lineNumber', '')}" if frames[0].get("url") else ""
                self.troubles.append(f"console {level}: {text}{at}")
            return
        if method == "browsingContext.userPromptOpened":
            self.prompts.append(params.get("message") or params.get("type") or "")
            asyncio.ensure_future(self._dismiss())
            return
        request = params.get("request") or {}
        key, url = request.get("request"), request.get("url", "")
        if method == "network.beforeRequestSent":
            self.requests.append({"method": request.get("method"), "url": url, "status": None})
            self._flying[key] = time.monotonic()
            if not url.startswith((self.origin + "/", "data:", "blob:", "about:", "file:")):
                self.troubles.append(f"asked for another host: {url}")
        else:
            self._flying.pop(key, None)
            status = (params.get("response") or {}).get("status")
            for entry in reversed(self.requests):
                if entry["url"] == url and entry["status"] is None:
                    entry["status"] = status if method == "network.responseCompleted" else "failed"
                    break
            if method == "network.fetchError":
                if params.get("errorText") not in ("NS_BINDING_ABORTED",):
                    self.troubles.append(f"request failed: {request.get('method')} {url.replace(self.origin, '')} ({params.get('errorText')})")
            elif status and status >= 400:
                self.troubles.append(f"HTTP {status}: {request.get('method')} {url.replace(self.origin, '')}")

    async def _dismiss(self) -> None:
        try:
            await self.firefox.send("browsingContext.handleUserPrompt", {"context": self.context, "accept": False})
        except BiDiError:
            pass

    async def close(self) -> None:
        for window in self.opened:
            try:
                await self.firefox.send("browsingContext.close", {"context": window["context"]})
            except BiDiError:
                pass
        self.firefox.tabs.pop(self.context, None)
        try:
            await self.firefox.send("browsingContext.close", {"context": self.context})
        except BiDiError:
            pass

    async def forget(self) -> None:
        """Close every window of this visitor and drop what they stored."""
        self.firefox.tabs = {k: t for k, t in self.firefox.tabs.items() if t.user != self.user}
        try:
            await self.firefox.send("browser.removeUserContext", {"userContext": self.user})
        except BiDiError:
            pass

    # -- reading ------------------------------------------------------------

    async def run(self, function: str, *args, timeout: float = 30):
        """Call a JavaScript function in the page and return what it returns."""
        answer = await self.firefox.send("script.callFunction", {
            "functionDeclaration": function, "arguments": [_local(a) for a in args], "awaitPromise": True,
            "target": {"context": self.context}, "serializationOptions": {"maxDomDepth": 0}}, timeout=timeout)
        if answer.get("type") == "exception":
            raise BiDiError("in the page: " + str((answer.get("exceptionDetails") or {}).get("text"))[:500])
        return _plain(answer.get("result"))

    async def js(self, expression: str):
        return await self.run(f"() => ({expression})")

    async def settle(self, budget: float = 8.0, quiet: float = 90) -> bool:
        """Wait until the page has nothing on its way and has stopped moving."""
        deadline = time.monotonic() + budget
        try:
            await self.js("window.__bench && __bench.mark()")     # what an act starts may start a moment after it
        except BiDiError:
            pass
        while True:
            now = time.monotonic()
            busy = any(now - since < 10 for since in self._flying.values())
            if not busy:
                try:
                    if (await self.js("window.__bench ? __bench.idle() : (document.readyState === 'complete' ? 1e9 : 0)")) >= quiet:
                        return True
                except BiDiError:
                    pass        # between two documents
            if now > deadline:
                return False
            await asyncio.sleep(0.03)

    async def png(self, path: Path) -> None:
        answer = await self.firefox.send("browsingContext.captureScreenshot", {"context": self.context})
        path.write_bytes(base64.b64decode(answer["data"]))

    # -- moving about -------------------------------------------------------

    async def goto(self, url: str) -> None:
        self._flying.clear()        # what the page left had asked for is dropped with it, without a word
        await self.firefox.send("browsingContext.navigate", {"context": self.context, "url": url, "wait": "complete"})

    async def reload(self) -> None:
        self._flying.clear()
        await self.firefox.send("browsingContext.reload", {"context": self.context, "wait": "complete"})

    async def travel(self, delta: int) -> None:
        await self.firefox.send("browsingContext.traverseHistory", {"context": self.context, "delta": delta})

    async def activate(self) -> None:
        await self.firefox.send("browsingContext.activate", {"context": self.context})

    # -- the hands ----------------------------------------------------------

    async def _act(self, *sources: dict) -> None:
        await self.firefox.send("input.performActions", {"context": self.context, "actions": list(sources)})

    async def pointer(self, points: list[tuple[float, float]], *, press: bool = True, hold_ms: int = 30) -> None:
        """Go to the first point, press, pass by the others, let go. A mouse,
        or a finger where the browser is a phone."""
        kind = "touch" if self.firefox.touch else "mouse"
        at = [(round(x), round(y)) for x, y in points]
        steps = [{"type": "pointerMove", "x": at[0][0], "y": at[0][1], "duration": 0}]
        if press:
            steps.append({"type": "pointerDown", "button": 0})
            steps += [{"type": "pointerMove", "x": x, "y": y, "duration": 40} for x, y in at[1:]]
            steps += [{"type": "pause", "duration": hold_ms}, {"type": "pointerUp", "button": 0}]
        self._pointer = at[-1]
        await self._act({"type": "pointer", "id": f"{kind}1", "parameters": {"pointerType": kind}, "actions": steps})

    async def wheel(self, dy: int, x: int | None = None, y: int | None = None) -> None:
        await self._act({"type": "wheel", "id": "wheel1", "actions": [
            {"type": "scroll", "x": x if x is not None else self.size[0] // 2, "y": y if y is not None else self.size[1] // 2,
             "deltaX": 0, "deltaY": dy}]})

    async def keys(self, *names: str) -> None:
        """Press keys one after the other. "Control+a" holds the first."""
        steps = []
        for name in names:
            chord = name.split("+") if len(name) > 1 and "+" in name else [name]
            codes = [KEYS.get(part, part) for part in chord]
            steps += [{"type": "keyDown", "value": c} for c in codes]
            steps += [{"type": "keyUp", "value": c} for c in reversed(codes)]
        await self._act({"type": "key", "id": "keyboard1", "actions": steps})
