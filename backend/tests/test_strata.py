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
    assert out["peak"] == [2004, 2]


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
