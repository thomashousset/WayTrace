"""The strata (frontend/strata.js): the counts behind the drawing, what a
pointer reads on it, and how it stands degenerate scans."""
import re

from tests.node_page import module, needs_node

# months: year * 12 + month
ROWS = """const y = (a, m) => a * 12 + m - 1;
  const rows = [ {a: y(2004,1), b: y(2010,12)}, {a: y(2004,6), b: y(2004,6)}, {a: y(2008,3), b: y(2020,1)}, {a: y(2012,9)}, {b: y(2012,1)}, null ];
"""


@needs_node
def test_a_layer_is_a_year_of_appearance_and_its_height_what_is_left():
    out = module("strata.js", ROWS + """const m = M.compute(rows);
      out = { n: m.count, layers: m.layers.map(l => [l.from / 12, l.size]), start: m.total[0], june: m.total[5], y2009: m.total[y(2009,1) - m.lo], end: m.total[m.n - 1],
              peak: [Math.floor(m.peak.month / 12), m.peak.n] };""")
    # Rows with no first month are not dated and are left out.
    assert out["n"] == 4
    assert out["layers"] == [[2004, 2], [2008, 1], [2012, 1]]
    assert (out["start"], out["june"], out["y2009"], out["end"]) == (1, 2, 2, 1)
    # Two values in June 2004 too, for that month alone: the drawing, a mean
    # over three months, has its summit where two last. It is the one named.
    assert out["peak"] == [2008, 2]


@needs_node
def test_a_filtered_set_keeps_the_axis_and_the_colours_of_the_whole():
    out = module("strata.js", ROWS + """const all = M.compute(rows), one = M.compute([rows[2]], { lo: all.lo, hi: all.hi });
      const p = (m) => /data-k="(\\d+)"[^>]*--f:([^"]+)"/.exec(M.html(m, {}).match(/<path[^>]*data-k="4"[^>]*>/)[0]).slice(1);
      out = { same: String(p(all)) === String(p(one)), n: [all.n, one.n], none: M.compute([], { lo: all.lo, hi: all.hi }).layers.length };""")
    assert out["same"] is True and out["n"][0] == out["n"][1]
    assert out["none"] == 0


@needs_node
def test_no_history_draws_nothing():
    out = module("strata.js", """out = [M.compute([]), M.compute(null), M.compute([{a: 24000, b: 24000}]), M.html(null, {}),
      M.compute([{a: 24000, b: 24003}]).unit, M.compute([{a: 24000, b: 24020}]).unit, M.compute([{a: 24000, b: 24120}]).unit];""")
    assert out == [None, None, None, "", 1, 3, 12]


@needs_node
def test_the_pointer_reads_the_month_the_year_and_the_layer():
    out = module("strata.js", ROWS + """const m = M.compute(rows);
      const x = (y(2009,1) - m.lo) / (m.n - 1);
      out = { low: M.at(m, x, 0.99), high: M.at(m, x, 0.4), sky: M.at(m, 1, 0.01), out: M.at(m, 5, -3) };""")
    assert out["low"]["year"] == 2009 and out["low"]["onRecord"] == 2
    assert out["low"]["layer"]["from"] == 2004 * 12 and out["low"]["layer"]["left"] == 1
    assert out["high"]["layer"]["from"] == 2008 * 12
    assert out["sky"]["layer"] is None
    assert out["out"]["year"] == 2020


@needs_node
def test_labels_are_escaped_and_the_period_veils_the_rest():
    out = module("strata.js", ROWS + """const m = M.compute(rows);
      out = M.html(m, { aria: '"><script>', pins: [{ m: y(2008,3), label: '<b>x</b>', sub: '&' }], lane: [{ m: y(2012,9), n: 1, title: '"q"' }], period: { from: 2008, to: 2010 } });""")
    assert "<script>" not in out and "<b>x</b>" not in out and "&lt;b&gt;x" in out
    assert 'title="&quot;q&quot;"' in out
    assert len(re.findall(r'class="st-veil"', out)) == 2


@needs_node
def test_a_click_gives_a_year_and_a_drag_a_range():
    out = module("strata.js", ROWS + """const m = M.compute(rows);
      const el = () => ({ style: {}, hidden: true, classList: { toggle() {}, add() {}, remove() {} }, on: {}, addEventListener(k, f) { this.on[k] = f; },
        querySelectorAll: () => [], getBoundingClientRect: () => ({ left: 0, top: 0, width: 1000, height: 100 }) });
      const cur = el(), tip = el(), plot = Object.assign(el(), { querySelector: (s) => s === '.st-cur' ? cur : null });
      const box = Object.assign(el(), { querySelector: (s) => s === '.st-plot' ? plot : tip });
      out = [];
      M.bind({ querySelector: () => box }, m, { onPick: (a, b) => out.push([a, b]), tip: () => 'x' });
      const at = (x, t) => ({ clientX: x, clientY: 50, button: 0, pointerType: t || 'mouse', preventDefault() {} });
      plot.on.pointerdown(at(300)); plot.on.pointerup(at(300));
      plot.on.pointerdown(at(700)); plot.on.pointermove(at(400)); plot.on.pointerup(at(400));
      plot.on.pointerdown(at(10, 'touch')); plot.on.pointerup(at(500, 'touch'));""")
    assert out[0][0] == out[0][1] == 2008
    assert out[1] == [2010, 2015]
    # A finger scrolls the page: where it leaves is one year, never a range.
    assert out[2][0] == out[2][1]


BOUND = """const m = M.compute(rows);
  const el = (x) => Object.assign({ style: {}, hidden: true, on: {}, tabIndex: -1, dataset: {}, classList: { toggle() {}, add() {}, remove() {} }, addEventListener(k, f) { this.on[k] = f; },
    querySelectorAll: () => [], getBoundingClientRect: () => ({ left: 0, top: 0, width: 1000, height: 100 }) }, x);
  const cur = el(), tip = el(), marks = [1, 2, 3].map(i => el({ dataset: { m: String(i) }, focus() { lane.on.focusin({ target: this }); at = i; } }));
  let at = null, held = null;
  const plot = el({ querySelector: (s) => s === '.st-cur' ? cur : null, setPointerCapture: (id) => { held = id; } });
  const lane = el({ querySelectorAll: () => marks });
  const box = el({ querySelector: (s) => s === '.st-plot' ? plot : s === '.st-lane' ? lane : tip });
  const picks = [];
  M.bind({ querySelector: () => box }, m, { onPick: (a, b) => picks.push([a, b]), onMark() {} });
  const ev = (x, o) => ({ clientX: x, clientY: 50, button: 0, pointerId: 7, pointerType: 'mouse', preventDefault() {}, ...o });
"""


@needs_node
def test_only_a_press_that_began_on_the_drawing_chooses_years():
    out = module("strata.js", ROWS + BOUND + """
      plot.on.pointerdown(ev(300, { button: 2 })); plot.on.pointerup(ev(300, { button: 2 }));
      plot.on.pointerup(ev(500)); const none = picks.length;
      plot.on.pointerdown(ev(600)); plot.on.pointermove(ev(1400)); plot.on.pointerup(ev(1400));
      out = { none, held, last: picks[0] };""")
    # The menu of the right button, a selection of text let go over the drawing.
    assert out["none"] == 0
    # A drag past the right edge goes to the last year instead of being lost.
    assert out["held"] == 7 and out["last"][1] == module("strata.js", ROWS + "const m = M.compute(rows); out = Math.floor(m.hi / 12);")


@needs_node
def test_the_marks_are_one_stop_of_the_keyboard():
    """A report with a leak in two hundred months had two hundred stops before
    its search field."""
    out = module("strata.js", ROWS + BOUND + """
      const html = M.html(m, { lane: [{ m: m.lo, n: 1, title: 'a' }, { m: m.lo + 5, n: 2, title: 'b' }, { m: m.lo + 9, n: 2, title: 'c' }], laneTitle: 'Leaks "x"' });
      const key = (i, k) => lane.on.keydown({ target: marks[i], key: k, preventDefault() {} });
      key(0, 'ArrowRight'); const right = at; key(1, 'End'); const end = at; key(2, 'ArrowRight'); key(2, 'Tab');
      out = { stops: [...html.matchAll(/class="st-mark"[^>]*tabindex="(-?\\d)"/g)].map(x => x[1]), group: html.includes('role="group" aria-label="Leaks &quot;x&quot;"'),
              right, end, left: at, tab: marks.map(b => b.tabIndex) };""")
    assert out == {"stops": ["0", "-1", "-1"], "group": True, "right": 2, "end": 3, "left": 3, "tab": [-1, -1, 0]}


@needs_node
def test_only_the_last_year_is_orange_and_no_year_mixes_it_with_green():
    """A mix of --st-3 and --st-4 tinted the years before the last mustard
    and olive: in the bars of the period, of the addresses and in the layers."""
    out = module("strata.js", "out = { many: Array.from({ length: 22 }, (_, k) => M.hue(k, 22)), two: [M.hue(0, 2), M.hue(1, 2)], one: M.hue(0, 1) };")
    many = out["many"]
    assert many[-1] == "var(--st-4)" and not any("st-4" in h for h in many[:-1])
    assert many[0] == "var(--st-0)" and many[-2] == "var(--st-3)"
    # Neighbours still differ: the layers are told apart.
    assert len(set(many)) == len(many)
    assert out["two"] == ["var(--st-0)", "var(--st-4)"] and out["one"] == "var(--st-4)"


@needs_node
def test_the_marks_are_named_in_a_word_before_them():
    """Red strokes under the drawing said nothing without a pointer over them."""
    out = module("strata.js", ROWS + """const m = M.compute(rows);
      out = [M.html(m, { lane: [{ m: m.lo, n: 1, title: 'a' }], laneTitle: 'Leaks, by month', laneName: '<Leaks>' }), M.html(m, { lane: [{ m: m.lo, n: 1, title: 'a' }] })];""")
    lane = re.search(r'<div class="st-lane"[^>]*>(.*?)</div>', out[0]).group(1)
    assert lane.startswith('<span class="st-lane-h" aria-hidden="true">&lt;Leaks&gt;</span><button')
    assert "st-lane-h" not in out[1]
