# The interface, walked in a browser

`bench.py` starts WayTrace on loopback with the synthetic archive of
`tools/capture`, opens a headless Firefox on it and does what a person does:
moves the mouse, types, tabs, and at phone size presses with a finger. It
fails when the page breaks, or when it breaks something without saying so.

```bash
# from the repository root, with the Python of the backend's virtualenv
backend/.venv/bin/python tools/e2e/bench.py --out /tmp/walk          # everything
backend/.venv/bin/python tools/e2e/bench.py --essential              # the short run, the one of the CI
backend/.venv/bin/python tools/e2e/bench.py --only scope,history     # some journeys
```

It needs a Firefox on the PATH (or `--firefox`) and nothing that the backend
does not already install: Firefox speaks WebDriver BiDi itself, and `aiohttp`
speaks WebSocket (`bidi.py`). Nothing reaches the network, by the same three
means as the captures (see `tools/capture/README.md`).

| Option | |
| --- | --- |
| `--only NAMES` | names, parts of names or patterns, separated by commas; `!name` leaves one out |
| `--essential` | the journeys marked `essential`, once a size: the desktop in English, the phone in French |
| `--viewport desktop\|phone`, `--lang en\|fr` | one size, one language |
| `--out DIR` | a picture of each turn that failed, those a journey takes, and `results.json` with every step |
| `--jobs 1` | one Firefox at a time instead of one per size |
| `--root TREE` | test the application of another tree, with the journeys of this one and those it adds |
| `--server MODULE:CLASS`, `--as NAME` | for a tree whose `tools/capture` makes an instance of its own: the class to start, and which of its `sessions` visits |
| `--list` | the journeys, what they are played on, what they do |

The exit code is 0 only if every journey passed.

## What is watched

After every single act, whatever the journey is about:

- a script error, a rejected promise, an error or a warning of the console;
- a request that fails or is answered 400 or more, and one to another host;
- something the content security policy blocked;
- a dialog of the browser;
- a page wider than its window;
- a page that never settles;
- the keyboard: a key pressed must leave the focus somewhere.

A control is pressed where it is on screen, after scrolling to it as a person
would. If something is over it, the journey stops and names what. `covered()`
asks the same of every control of a part of the page without pressing them.

What a journey is *about* is not a defect: `allow` names it
(`allow=(r"HTTP 404: GET /api/s/",)`).

## Adding a journey

One function in a file of `journeys/`, found by itself:

```python
from bench import journey

@journey(langs=("en", "fr"), essential=True)
async def history_filter(p):
    """What it does, in one line: --list prints it."""
    await p.open("/history")                      # {report}, {running}... are the seeded scans
    await p.fill("#ms-q", "acme")                 # a click in the field, then the keys
    await p.see("#my-scans .hist-row")            # wait for it, or stop here
    p.check(await p.count("#my-scans .hist-row") == 3, "the three scans of the domain")
```

`check` notes a problem and goes on, `need` and `see` stop. The options:

| | |
| --- | --- |
| `sizes` | `("desktop", "phone")` unless said otherwise |
| `langs` | `("en",)` unless said otherwise |
| `state` | what the instance holds, one of `offline.STATES`: `seeded` by default, `live` for a scan in progress, `fresh` for a first run |
| `own` | the journey changes the instance (a scan launched or deleted, a setting, a server cut): it gets a copy of its own |
| `storage` | what the browser remembers beforehand |

`p.instance` is the server: `order("pace", seconds=.05)` slows the archive
down, `order("pause", seconds=60)` makes it ask for a pause, `cut()` kills the
process and `again()` starts it on what it had kept. `p.second_tab(route)` is
another tab of the same visitor, `p.download(...)` gives the file an act
saves, `p.give_file("#field", path)` chooses one, `p.clipboard()` is what was
copied.

`explore.py` lists no control: it reads those of each page and presses them
one by one, on a page opened anew. A control that changes nothing is reported.
A new page is a line of its `_PLACES`.

## What it does not see

- Firefox only, at density 1, and a phone that is a small touch window: no
  Safari, no on-screen keyboard, no pinch.
- Whether a page is beautiful: that is what the captures are for.
- The real archive: its delays and refusals are played, not met.
- The colour field of the browser and its print dialog are outside the page
  and cannot be driven. The printed rules are read on the screen instead.
