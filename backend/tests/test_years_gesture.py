"""Choosing years on the bars: a click, a drag, the keyboard, a finger.

years.js hears its events on the root of the drawing and is told nothing of
the page; it runs here on a stand-in for that root, with the events a browser
sends.
"""
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

YEARS = Path(__file__).resolve().parents[2] / "frontend" / "years.js"


def _node():
    for cand in (os.environ.get("WT_NODE"), shutil.which("node")):
        if not cand:
            continue
        try:
            if subprocess.run([cand, "-e", "0"], capture_output=True, timeout=20).returncode == 0:
                return cand
        except (OSError, subprocess.SubprocessError):
            continue
    return None


pytestmark = pytest.mark.skipif(not _node(), reason="no node binary (set WT_NODE to run the page's own code)")

STAND = """
const Years = require(%s);
const on = {}, doc = {};
const cls = () => { const s = new Set(); return { s, toggle: (c, f) => (f ? s.add(c) : s.delete(c)), add: c => s.add(c), remove: c => s.delete(c) }; };
const bars = [2010, 2011, 2012, 2013, 2014].map(y => ({ dataset: { y: String(y) }, tabIndex: -1, classList: cls(), focused: 0,
  closest(sel) { return sel === '.yr' ? this : null; }, focus() { this.focused += 1; root.at = y; }, matches: () => true,
  getBoundingClientRect: () => ({ left: 0, width: 10 }) }));
const root = { at: null, contains: b => bars.includes(b), addEventListener: (k, f) => { on[k] = f; }, querySelectorAll: () => bars,
  querySelector: sel => { const m = /data-y="(\\d+)"/.exec(sel); return m ? bars.find(b => b.dataset.y === m[1]) || null : null; } };
global.document = { addEventListener: (k, f) => { doc[k] = f; } };
const picks = [];
Years.bind(root, { onPick: (a, b) => picks.push(a + '-' + b) });
const bar = y => bars.find(b => b.dataset.y === String(y));
const ev = (y, x) => Object.assign({ target: y ? bar(y) : { closest: () => null }, button: 0, pointerType: 'mouse', detail: 1, preventDefault() {} }, x);
const click = (y, x) => { on.pointerdown(ev(y, x)); doc.pointerup(ev(y, x)); on.click(ev(y, x)); };
const drag = (a, b, x) => { on.pointerdown(ev(a, x)); on.pointermove(ev(b, x)); doc.pointerup(ev(b, x)); on.click(ev(null, x)); };
const key = (y, k, x) => on.keydown(ev(y, { key: k, detail: 0, ...x }));
const out = {};
"""


def _run(body: str) -> dict:
    out = subprocess.run([_node(), "-e", STAND % json.dumps(str(YEARS)) + body + "\nconsole.log(JSON.stringify(out));"],
                         capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr[-2000:]
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_a_click_takes_one_year_and_a_drag_a_range_either_way():
    out = _run("""
click(2012); drag(2011, 2013); drag(2014, 2010); out.picks = picks;
""")
    # Once each: the click that follows a drag is not a second choice.
    assert out["picks"] == ["2012-2012", "2011-2013", "2010-2014"]


def test_a_drag_shows_its_range_before_it_is_let_go():
    out = _run("""
on.pointerdown(ev(2011)); on.pointermove(ev(2013));
out.faded = bars.filter(b => b.classList.s.has('is-out')).map(b => b.dataset.y); out.picks = picks.slice();
""")
    assert out == {"faded": ["2010", "2014"], "picks": []}


def test_shift_extends_from_the_last_year_taken():
    out = _run("click(2011); click(2014, { shiftKey: true }); out.picks = picks;")
    assert out["picks"] == ["2011-2011", "2011-2014"]


def test_a_finger_scrolls_and_a_tap_takes_a_year():
    out = _run("""
drag(2010, 2013, { pointerType: 'touch' }); out.drag = picks.slice();
click(2012, { pointerType: 'touch' }); out.tap = picks.slice();
""")
    assert out == {"drag": [], "tap": ["2012-2012"]}


def test_the_keyboard_moves_takes_and_extends_and_keeps_its_place():
    out = _run("""
key(2010, 'ArrowRight'); out.at = root.at; out.moved = picks.length;
on.click(ev(2011, { detail: 0 })); out.took = picks.slice(); out.stays = root.at;
key(2011, 'ArrowRight', { shiftKey: true }); key(2012, 'ArrowRight', { shiftKey: true }); out.extended = picks.slice(1); out.end = root.at;
key(2013, 'Home'); out.home = root.at; key(2010, 'ArrowLeft'); out.stop = root.at;
""")
    assert out["at"] == 2011 and out["moved"] == 0
    assert out["took"] == ["2011-2011"] and out["stays"] == 2011
    assert out["extended"] == ["2011-2012", "2011-2013"] and out["end"] == 2013
    assert out["home"] == 2010 and out["stop"] == 2010


def test_the_right_button_and_a_release_outside_are_harmless():
    out = _run("""
on.pointerdown(ev(2011, { button: 2 })); doc.pointerup(ev(2013, { button: 2 })); out.right = picks.slice();
on.pointerdown(ev(2012)); on.pointermove(ev(2014)); doc.pointerup(ev(null)); out.outside = picks.slice();
""")
    assert out["right"] == []
    # Let go off the bars, the drag keeps the year it reached last.
    assert out["outside"] == ["2012-2014"]
