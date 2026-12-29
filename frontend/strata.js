'use strict';
/* ===== STRATA =====
   The section of a site: one layer per year (or quarter, or month, on a short
   history), made of the values first seen that year; its thickness, month by
   month, is how many of them were still on record. A redesign shows as a step,
   a clean-up as a drop, without reading a number.

   This file only computes and draws. It knows nothing of a report, of the
   interface's language or of its state: the caller gives rows of months and
   the words to print, and is told what was pointed at. It is loaded before
   app.js and inlined with it in the exported report.

     const m = Strata.compute([{ a, b, n }, ...]);   months, as year * 12 + 0..11
     el.innerHTML = Strata.html(m, { pins, aria, tail, period });
     Strata.bind(el, m, { tip, onPick });
     Strata.morph(el, m, next, ms);   the same drawing, moved to new data */
const Strata = (() => {
  const W = 1000, H = 1000;            // the drawing's own units, stretched to its box
  const MAX_POINTS = 200;              // columns kept on a long history
  const NOMINAL = { w: 1376, h: 230 }; // the box the pins are laid out for

  // How a history is cut in layers: years, unless it is too short for them.
  function _unit(lo, hi) {
    const years = Math.floor(hi / 12) - Math.floor(lo / 12) + 1;
    if (years >= 4) return 12;
    return hi - lo >= 9 ? 3 : 1;
  }

  /* rows: { a, b, n } first and last month of a value, b optional; n when the
     row stands for several values. Rows with no first month are not dated and
     are left out. null when nothing is dated or when everything fits in one
     month: there is no history to draw. bounds { lo, hi }, months, widen the
     axis beyond the rows: a period known before its values are, or the
     whole of a report when only some of its rows are drawn, which then keep
     its axis and its colours. */
  function compute(rows, bounds) {
    let lo = Infinity, hi = -Infinity, count = 0;
    if (bounds && Number.isFinite(bounds.lo) && Number.isFinite(bounds.hi)) { lo = bounds.lo; hi = bounds.hi; }
    const list = [];
    for (const r of rows || []) {
      if (!r || !Number.isFinite(r.a)) continue;
      const b = Number.isFinite(r.b) && r.b >= r.a ? r.b : r.a, w = r.n > 0 ? r.n : 1;
      list.push([r.a, b, w]); count += w;
      if (r.a < lo) lo = r.a;
      if (b > hi) hi = b;
    }
    if ((!list.length && !bounds) || !(hi > lo)) return null;
    const unit = _unit(lo, hi), first = Math.floor(lo / unit), n = hi - lo + 1;
    const nL = Math.floor(hi / unit) - first + 1;
    const diff = Array.from({ length: nL }, () => new Float64Array(n + 1));
    const size = new Array(nL).fill(0), up = new Float64Array(n);
    for (const [a, b, w] of list) {
      const k = Math.floor(a / unit) - first;
      diff[k][a - lo] += w; diff[k][b - lo + 1] -= w;
      size[k] += w; up[a - lo] += w;
    }
    // alive[k][i]: values of layer k on record in month i; total[i]: of all.
    const alive = diff.map(d => { let s = 0; const o = new Float64Array(n); for (let i = 0; i < n; i++) { s += d[i]; o[i] = s; } return o; });
    const total = new Float64Array(n);
    for (const a of alive) for (let i = 0; i < n; i++) total[i] += a[i];
    // The outline is a mean over three months: one capture more or less is
    // sampling, not history. The figures read under the pointer are exact.
    const soft = (a) => { const o = new Float64Array(n); for (let i = 0; i < n; i++) { let s = 0, c = 0; for (let d = -1; d <= 1; d++) if (i + d >= 0 && i + d < n) { s += a[i + d]; c++; } o[i] = s / c; } return o; };
    const smooth = alive.map(soft), surface = soft(total);
    // The peak is named where the drawing has it, with the exact figure of that
    // month: the busiest month of few values can stand beside the summit.
    let max = 0, peak = 0;
    for (let i = 0; i < n; i++) {
      if (surface[i] > max) max = surface[i];
      if (surface[i] > surface[peak] || (surface[i] === surface[peak] && total[i] > total[peak])) peak = i;
    }
    max = max || 1;
    const layers = [];
    for (let k = 0; k < nL; k++) if (size[k]) layers.push({ k, from: (first + k) * unit, to: (first + k) * unit + unit - 1, size: size[k] });
    return { lo, hi, n, unit, nL, first, layers, alive, smooth, total, surface, up, max, count,
      peak: { month: lo + peak, n: total[peak] } };
  }

  const x01 = (m, i) => i / (m.n - 1);
  const pct = (v) => (v * 100).toFixed(2) + '%';

  /* The layers as SVG paths. Each one is drawn from its top edge down to the
     ground and the older ones over it, so an edge is stored once. */
  function _paths(m) {
    const step = Math.max(1, Math.ceil(m.n / MAX_POINTS));
    const cols = [];
    for (let i = 0; i < m.n; i += step) cols.push(i);
    if (cols[cols.length - 1] !== m.n - 1) cols.push(m.n - 1);
    const top = new Float64Array(m.n), out = [];
    for (const l of m.layers) {
      const a = m.smooth[l.k];
      let d = '', px = null, py = null, held = false;
      for (let i = 0; i < m.n; i++) top[i] += a[i];
      for (const i of cols) {
        const x = Math.round(x01(m, i) * W), y = Math.round(H - top[i] / m.max * H);
        // A run of equal heights keeps its two ends.
        if (py === y) { px = x; held = true; continue; }
        if (held) d += `L${px} ${py}`;
        d += `${d ? 'L' : 'M'}${x} ${y}`; px = x; py = y; held = false;
      }
      if (held) d += `L${px} ${py}`;
      out.push({ l, d: d + `V${H}H0Z` });
    }
    return out.reverse();
  }

  // The colour of the k-th of n years, on the scale of the stylesheet: the
  // last one alone takes --st-4, the crest; the others go from --st-0 to
  // --st-3. Green and orange are never mixed: the years before the last
  // came out mustard and olive. A year has the same colour in every drawing
  // of a page: its layer, its bar.
  function hue(k, n) {
    if (k >= n - 1) return 'var(--st-4)';
    const x = n > 2 ? k / (n - 2) * 3 : 0, i = Math.min(2, Math.floor(x)), w = Math.round((x - i) * 100);
    return w === 0 ? `var(--st-${i})` : w === 100 ? `var(--st-${i + 1})` : `color-mix(in oklab, var(--st-${i}), var(--st-${i + 1}) ${w}%)`;
  }
  const shade = (m, k) => hue(k, m.nL);

  /* Where each pin's label goes: beside its line, on the side with room, as
     low as the surface and the labels already placed allow. Worked out for a
     wide box; a narrow one shows fewer pins (styles.css). */
  function placePins(m, pins) {
    const { w, h } = NOMINAL, placed = [];
    const surf = (x0, x1) => {
      const i0 = Math.max(0, Math.floor(x0 / w * (m.n - 1))), i1 = Math.min(m.n - 1, Math.ceil(x1 / w * (m.n - 1)));
      let s = 0; for (let i = i0; i <= i1; i++) if (m.surface[i] > s) s = m.surface[i];
      return s / m.max * h;
    };
    return (pins || []).map((p, rank) => ({ p, rank })).filter(({ p }) => p.m >= m.lo && p.m <= m.hi).map(({ p, rank }) => {
      const x = x01(m, p.m - m.lo) * w, i = Math.round(p.m - m.lo), s = m.surface[i] / m.max * h;
      const lw = Math.max(String(p.label || '').length * 7.2, String(p.sub || '').length * 6.6) + 18;
      const sides = x - lw < 0 ? ['start'] : x + lw > w ? ['end'] : ['end', 'start'];
      let best = null;
      for (const side of sides) {
        const x0 = side === 'end' ? x - lw : x, x1 = side === 'end' ? x : x + lw;
        let y = Math.max(s + 26, surf(x0, x1) + 40);
        for (let turn = 0; turn < 12; turn++) {
          const hit = placed.find(b => x0 < b.x1 + 8 && x1 > b.x0 - 8 && y - 34 < b.y + 4 && y > b.y - 38);
          if (!hit) break;
          y = hit.y + 42;
        }
        // The line of a pin already placed must not cross the label.
        const crossed = placed.some(b => b.x > x0 && b.x < x1 && b.y > y - 34);
        const cost = y + (crossed ? 60 : 0);
        if (!best || cost < best.cost) best = { side, x0, x1, y, cost };
      }
      placed.push({ x, x0: best.x0, x1: best.x1, y: best.y });
      return { ...p, rank, side: best.side, x: x01(m, p.m - m.lo), s: m.surface[i] / m.max, o: Math.round(best.y - s) };
    });
  }

  // Years under the drawing, few enough to breathe, always the first and last.
  // Those two stand against the edges, whatever their place on the axis: a year
  // near one of them is left out, and "late" ones only in a narrow box, where
  // the same label covers more of the width (styles.css).
  function axis(m) {
    const y0 = Math.floor(m.lo / 12), y1 = Math.floor(m.hi / 12), out = [];
    if (m.unit === 1 || y1 === y0) {
      const lab = (i) => `${Math.floor(i / 12)}-${String(i % 12 + 1).padStart(2, '0')}`;
      return [{ x: 0, t: lab(m.lo), end: 'l' }, { x: 1, t: lab(m.hi), end: 'r' }];
    }
    const step = [1, 2, 3, 4, 5, 10].find(s => (y1 - y0) / s <= 9) || 20;
    for (let y = y0; y <= y1; y++) {
      const i = Math.max(0, y * 12 - m.lo), x = x01(m, i);
      if (y === y0) out.push({ x: 0, t: y, end: 'l' });
      else if (y === y1) out.push({ x: 1, t: y, end: 'r' });
      else if ((y - y0) % step === 0 && x < 0.89 && x > 0.11) out.push({ x, t: y, end: '', minor: ((y - y0) / step) % 2 === 1, late: x > 0.8 || x < 0.2 });
    }
    return out;
  }

  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  const _figs = (m, paths) => paths.map(({ l, d }) => `<path class="st-l" data-k="${l.k}" d="${d}" style="--f:${shade(m, l.k)}"/>`).join('');

  /* opts.pins    [{ m, label, sub, tone: 'leak' | 'mark' }], most telling first
     opts.aria    the drawing said in words
     opts.tail    months at the right end drawn fainter: too recent to tell a
                  value that left from one not captured again yet
     opts.period  { from, to } years in force: the rest is veiled
     opts.lane    [{ m, n, title }] marks under the drawing, one per month:
                  where the values of one kind first appeared; opts.laneTitle
                  names them all, opts.laneName in a word written before
                  them. One stop of the Tab key, the arrows from mark to mark
     opts.eras    [{ from, to, names, title, on }] stretches of months to name
                  under the drawing, each marked where it begins
     opts.enter   true to lay the layers down from left to right, once
     opts.still   the pins are marks to read, not buttons to press
     opts.mini    the drawing alone: no axis, no pins */
  function html(m, opts) {
    if (!m) return '';
    const o = opts || {};
    const figs = _figs(m, _paths(m));
    const tail = Math.min(0.5, Math.max(0, (o.tail || 0) / (m.n - 1)));
    const svg = `<svg class="st-fig" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" aria-hidden="true" focusable="false">${figs}</svg>`;
    if (o.mini) return `<div class="strata strata-mini" role="img" aria-label="${esc(o.aria)}">${svg}</div>`;
    const [open, shut] = o.still ? ['<span', '</span>'] : ['<button type="button"', '</button>'];
    const pins = placePins(m, o.pins).map(p =>
      `${open} class="st-pin is-${p.tone === 'leak' ? 'leak' : 'mark'} is-${p.side}${p.rank > 1 ? ' is-extra' : ''}" data-pin="${p.rank}"`
      + ` style="--x:${pct(p.x)};--s:${pct(p.s)};--o:${p.o}px"><span class="st-pin-l"><b>${esc(p.label)}</b>${p.sub ? `<small>${esc(p.sub)}</small>` : ''}</span>${shut}`).join('');
    let veil = '';
    if (o.period) {
      const a = Math.max(0, x01(m, o.period.from * 12 - m.lo)), b = Math.min(1, x01(m, o.period.to * 12 + 12 - m.lo));
      veil = `<i class="st-veil" style="left:0;width:${pct(Math.max(0, a))}"></i><i class="st-veil" style="left:${pct(b)};right:0"></i>`;
    }
    const most = Math.max(1, ...(o.lane || []).map(k => k.n));
    const lane = !o.lane ? '' : `<div class="st-lane" role="group" aria-label="${esc(o.laneTitle)}">`
      + (o.laneName ? `<span class="st-lane-h" aria-hidden="true">${esc(o.laneName)}</span>` : '') + o.lane.filter(k => k.m >= m.lo && k.m <= m.hi).map((k, i) =>
      `<button type="button" class="st-mark" data-m="${Number(k.m)}" data-fk="st-m:${Number(k.m)}" tabindex="${i ? -1 : 0}" style="--x:${pct(x01(m, k.m - m.lo))};--n:${(0.35 + 0.65 * k.n / most).toFixed(2)}" aria-label="${esc(k.title)}" title="${esc(k.title)}"></button>`).join('') + `</div>`;
    const eras = (o.eras || []).filter(e => e.to >= m.lo && e.from <= m.hi).map((e, i, l) => {
      const a = Math.max(0, x01(m, e.from - m.lo)), b = l[i + 1] ? Math.min(1, x01(m, l[i + 1].from - m.lo)) : 1, [first, ...more] = e.names;
      return { a, html: `<button type="button" class="st-era${i ? '' : ' is-first'}${e.on ? ' on' : ''}" data-era="${i}" data-fk="st-e:${i}" aria-pressed="${!!e.on}" style="--x:${pct(a)};--w:${pct(b - a)}" title="${esc(e.title)}" aria-label="${esc(e.title)}">`
        + `<span>${esc(first)}${more.length ? `<span class="st-era-x">, ${esc(more.join(', '))}</span>` : ''}</span></button>` };
    });
    const ax = axis(m).map(t => `<span class="${t.end ? 'is-' + t.end : t.minor ? 'is-minor' : t.late ? 'is-late' : ''}" style="--x:${pct(t.x)}">${esc(t.t)}</span>`).join('');
    return `<div class="strata${o.enter ? ' is-new' : ''}">`
      + `<div class="st-plot" role="img" aria-label="${esc(o.aria)}">${svg}`
      + (tail ? `<i class="st-tail" style="width:${pct(tail)}"></i>` : '')
      + veil + eras.map(e => (e.a > 0 ? `<i class="st-cut" style="left:${pct(e.a)}"></i>` : '')).join('') + `<i class="st-cur" hidden></i></div>`
      + pins + lane + (eras.length ? `<div class="st-eras">${eras.map(e => e.html).join('')}</div>` : '') + `<div class="st-axis" aria-hidden="true">${ax}</div><div class="st-tip" hidden></div></div>`;
  }

  /* The drawing of root moved from one state of its data to the next: each
     layer slides to its new thickness, a new one grows out of the ground, and
     nothing is drawn again. Both models must cover the same months; when they
     do not, or when ms is 0, the new state is simply put in place. */
  const _moving = new WeakMap();
  function morph(root, from, to, ms) {
    const svg = root && root.querySelector('.st-fig');
    if (!svg || !to) return;
    cancelAnimationFrame(_moving.get(svg));
    const put = (m) => {
      const paths = _paths(m), old = svg.querySelectorAll('.st-l');
      const same = old.length === paths.length && paths.every((p, i) => old[i].dataset.k === String(p.l.k));
      if (!same) { svg.innerHTML = _figs(m, paths); return; }
      paths.forEach((p, i) => old[i].setAttribute('d', p.d));
    };
    if (!(ms > 0) || !from || from.lo !== to.lo || from.hi !== to.hi || from.unit !== to.unit) { put(to); return; }
    const mix = (a, b, f) => a + (b - a) * f;
    let t0 = null;
    const step = (now) => {
      if (t0 == null) t0 = now;
      const x = Math.min(1, (now - t0) / ms), f = 1 - Math.pow(1 - x, 3);
      put(x === 1 ? to : { ...to, max: mix(from.max, to.max, f),
        smooth: to.smooth.map((a, k) => a.map((v, i) => mix(from.smooth[k][i], v, f))) });
      if (x < 1 && svg.isConnected) _moving.set(svg, requestAnimationFrame(step));
    };
    _moving.set(svg, requestAnimationFrame(step));
  }

  // What is under a point of the drawing: the month, its year, and the layer.
  function at(m, fx, fy) {
    const i = Math.max(0, Math.min(m.n - 1, Math.round(fx * (m.n - 1))));
    const v = (1 - fy) * m.max;
    let sum = 0, layer = null;
    if (v >= 0) for (const l of m.layers) { sum += m.smooth[l.k][i]; if (v <= sum) { layer = l; break; } }
    const month = m.lo + i, year = Math.floor(month / 12);
    let up = 0;
    for (let j = Math.max(m.lo, year * 12); j <= Math.min(m.hi, year * 12 + 11); j++) up += m.up[j - m.lo];
    return { month, year, onRecord: m.total[i], appeared: up,
      layer: layer ? { from: layer.from, to: layer.to, size: layer.size, left: m.alive[layer.k][i], k: layer.k } : null };
  }

  /* opts.tip(point)      the words of the tooltip, as HTML the caller escaped
     opts.onPick(from,to) years chosen: a click gives one, a drag a range
     opts.onPin(rank)     a pin pressed, by its rank in opts.pins
     opts.onMark(month)   a mark of the lane pressed
     opts.onEra(rank)     the name of an era pressed, by its rank in opts.eras */
  function bind(root, m, opts) {
    const box = root && root.querySelector('.strata'), plot = box && box.querySelector('.st-plot');
    if (!plot || !m) return;
    const cur = plot.querySelector('.st-cur'), tip = box.querySelector('.st-tip'), o = opts || {};
    let from = null, lit = null;
    const pos = (ev) => { const r = plot.getBoundingClientRect(); return { fx: Math.max(0, Math.min(1, (ev.clientX - r.left) / r.width)), fy: (ev.clientY - r.top) / r.height, r }; };
    const light = (k) => {
      if (k === lit) return;
      lit = k;
      box.classList.toggle('is-lit', k != null);
      plot.querySelectorAll('.st-l.on').forEach(e => e.classList.remove('on'));
      if (k != null) plot.querySelector(`.st-l[data-k="${k}"]`)?.classList.add('on');
    };
    const leave = () => { cur.hidden = true; tip.hidden = true; from = null; light(null); };
    plot.addEventListener('pointermove', (ev) => {
      const p = pos(ev), a = at(m, p.fx, p.fy);
      cur.hidden = false;
      const x0 = from == null ? p.fx : Math.min(from, p.fx);
      cur.style.left = pct(x0); cur.style.width = from == null ? '' : pct(Math.abs(p.fx - from));
      light(from == null && a.layer ? a.layer.k : null);
      if (!o.tip) return;
      tip.innerHTML = o.tip(a);
      tip.hidden = false;
      tip.classList.toggle('is-left', p.fx > 0.7);
      tip.style.left = pct(p.fx);
    });
    plot.addEventListener('pointerleave', leave);
    if (o.onPick) {
      // A finger scrolls the page; only a mouse or a pen draws a range.
      // It is followed past the edges: "until the end" is let go outside.
      plot.addEventListener('pointerdown', (ev) => {
        if (ev.button !== 0 || ev.pointerType === 'touch') return;
        from = pos(ev).fx;
        if (plot.setPointerCapture) plot.setPointerCapture(ev.pointerId);
        ev.preventDefault();
      });
      plot.addEventListener('pointercancel', leave);
      plot.addEventListener('pointerup', (ev) => {
        // The other button, or a press that began elsewhere, chooses nothing.
        if (ev.button !== 0 || (from == null && ev.pointerType !== 'touch')) return;
        const p = pos(ev), s = from == null ? p.fx : from;
        from = null;
        const y = (f) => at(m, f, 1).year;
        o.onPick(y(Math.min(s, p.fx)), y(Math.max(s, p.fx)));
      });
    }
    if (o.onMark) box.querySelectorAll('.st-mark').forEach(b => b.addEventListener('click', () => o.onMark(Number(b.dataset.m))));
    const lane = o.onMark && box.querySelector('.st-lane');
    if (lane) {
      const marks = [...lane.querySelectorAll('.st-mark')];
      const stop = (b) => marks.forEach(x => { x.tabIndex = x === b ? 0 : -1; });
      lane.addEventListener('focusin', (ev) => stop(ev.target));
      lane.addEventListener('keydown', (ev) => {
        const i = marks.indexOf(ev.target), to = { ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: marks.length - 1 }[ev.key];
        if (to === undefined || !marks[to]) return;
        ev.preventDefault();
        marks[to].focus();
      });
    }
    if (o.onEra) box.querySelectorAll('.st-era').forEach(b => b.addEventListener('click', () => o.onEra(Number(b.dataset.era))));
    if (o.onPin) box.querySelectorAll('.st-pin').forEach(b => b.addEventListener('click', () => o.onPin(Number(b.dataset.pin))));
  }

  return { compute, html, bind, morph, at, axis, placePins, shade, hue };
})();
if (typeof module !== 'undefined') module.exports = Strata;
