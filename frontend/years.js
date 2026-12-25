'use strict';
/* ===== YEARS =====
   What an archive holds, one bar a year, and the choice of a period made on
   the bars themselves: a click takes a year, a drag a range, the same years
   again lift the choice. The gesture is the one of the strata (strata.js),
   on counts that add up instead of values that last.

   Each bar is a button, so the choice needs no mouse: one stop in the Tab
   order, the arrows to move, Enter to take a year, Shift to extend from it.
   On a touch screen a finger takes a year and scrolls the page; the caller
   gives two lists of years for a range.

   Like strata.js this file only draws: the caller hands it the counts and
   the words, and is told which years were chosen. Loaded after strata.js, before app.js, and
   inlined with it in the exported report.

     el.innerHTML = Years.html([{ y, n, part }], { from, to, aria, say });
     Years.bind(el, { tip, onPick }); */
const Years = (() => {
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  // Every year from the first to the last, the empty ones at zero: a hole in
  // an archive is a fact, and an axis that skips it hides it.
  function fill(rows) {
    const by = new Map();
    for (const r of rows || []) if (r && Number.isFinite(r.y)) by.set(r.y, r);
    if (!by.size) return [];
    const ys = [...by.keys()], out = [];
    for (let y = Math.min(...ys); y <= Math.max(...ys); y++) out.push(by.get(y) || { y, n: 0 });
    return out;
  }

  // Which years are written under the bars: few enough to breathe, the first
  // and the last always; every other one goes on a narrow screen (styles.css),
  // and so does the one the last label would run into there.
  function axis(rows) {
    const n = rows.length, step = [1, 2, 3, 4, 5, 10].find(s => n / s <= 12) || 20;
    return rows.map((r, i) => {
      const last = i === n - 1;
      if (!last && (i % step || n - 1 - i < step * 0.75)) return null;
      return { y: r.y, i, minor: !last && ((i / step) % 2 === 1 || (i > 0 && n - 1 - i <= step * 1.5)) };
    }).filter(Boolean);
  }

  /* rows: { y, n, part }, part being the share of n drawn in full colour,
     the colour of its year (Strata.hue).
     opts.from, opts.to  the years in force, both null for all of them
     opts.aria           what the bars count
     opts.say(row)       the name of a bar
     opts.lane           [{ y, n, title }] marks under the bars; onMark(y)
     opts.still          the bars alone, nothing to press (an offline copy) */
  function html(rows, opts) {
    const o = opts || {}, list = fill(rows);
    if (!list.length) return '';
    const max = Math.max(1, ...list.map(r => r.n || 0));
    const chosen = o.from != null || o.to != null;
    const inside = (y) => (o.from == null || y >= o.from) && (o.to == null || y <= o.to);
    const tag = o.still ? 'span' : 'button', kind = o.still ? ' role="img"' : ' type="button"';
    const stop = chosen ? (list.find(r => inside(r.y)) || list[0]).y : list[0].y;
    const h = (v) => (v ? Math.max(2, v / max * 100).toFixed(1) : 0) + '%';
    const bars = list.map((r, i) =>
      `<${tag}${kind} class="yr${inside(r.y) ? '' : ' is-out'}${r.n ? '' : ' is-gap'}" data-y="${Number(r.y)}" style="--f:${Strata.hue(i, list.length)}"`
      + (o.still ? '' : ` tabindex="${r.y === stop ? 0 : -1}" aria-pressed="${chosen && inside(r.y)}"`) + ` aria-label="${esc(o.say ? o.say(r) : r.y + ': ' + (r.n || 0))}">`
      + `<i class="yr-n" style="height:${h(r.n)}"></i>${r.part ? `<i class="yr-p" style="height:${h(r.part)}"></i>` : ''}</${tag}>`).join('');
    const at = (i) => ((i + 0.5) / list.length * 100).toFixed(2) + '%';
    const most = Math.max(1, ...(o.lane || []).map(k => k.n));
    const lane = !o.lane || !o.lane.length ? '' : `<div class="yrs-lane">` + o.lane.filter(k => k.y >= list[0].y && k.y <= list[list.length - 1].y).map(k =>
      `<${tag}${kind} class="yr-mark" data-mark="${Number(k.y)}" style="left:${at(k.y - list[0].y)};--n:${(0.4 + 0.6 * k.n / most).toFixed(2)}" title="${esc(k.title)}" aria-label="${esc(k.title)}"></${tag}>`).join('') + `</div>`;
    return `<div class="yrs" style="--years:${list.length}">`
      + `<div class="yrs-plot" role="group" aria-label="${esc(o.aria)}">${bars}</div>${lane}`
      + `<div class="yrs-axis" aria-hidden="true">` + axis(list).map(a =>
        `<span class="${a.minor ? 'is-minor' : ''}" style="left:${at(a.i)}">${a.y}</span>`).join('') + `</div>`
      + `<div class="st-tip" hidden></div></div>`;
  }

  /* opts.tip(year)       the words of the tooltip, as HTML the caller escaped
     opts.onPick(from,to) years chosen
     opts.onMark(year)    a mark of the lane pressed
     The listeners sit on the root, once: the bars under it are drawn again
     by every choice. */
  function bind(root, opts) {
    if (!root) return;
    const fresh = !root._years;
    root._years = opts || {};
    if (!fresh) return;
    const bar = (ev) => { const b = ev.target.closest && ev.target.closest('.yr'); return b && root.contains(b) ? b : null; };
    const year = (b) => Number(b.dataset.y);
    let from = null, last = null, anchor = null;

    // Drawn again by the caller: the focus goes back to the year it was on.
    const pick = (a, b, stay) => {
      const o = root._years;
      if (o.onPick) o.onPick(Math.min(a, b), Math.max(a, b));
      const el = stay != null && root.querySelector(`.yr[data-y="${stay}"]`);
      if (el) { root.querySelectorAll('.yr').forEach(x => { x.tabIndex = -1; }); el.tabIndex = 0; el.focus({ preventScroll: true }); }
    };
    const mark = (a, b) => root.querySelectorAll('.yr').forEach(x => {
      const y = year(x), on = y >= Math.min(a, b) && y <= Math.max(a, b);
      x.classList.toggle('is-out', !on);
    });
    const hide = () => { const t = root.querySelector('.st-tip'); if (t) t.hidden = true; };
    const show = (b) => {
      const o = root._years, t = root.querySelector('.st-tip');
      if (!o.tip || !t || !b) return hide();
      const box = t.parentNode.getBoundingClientRect(), r = b.getBoundingClientRect();
      const x = r.left + r.width / 2 - box.left;
      t.innerHTML = o.tip(year(b));
      t.hidden = false;
      t.classList.toggle('is-left', x > box.width * 0.7);
      t.style.left = x + 'px';
    };

    root.addEventListener('pointerdown', (ev) => {
      const b = bar(ev);
      // A finger scrolls the page; only a mouse or a pen draws a range.
      if (!b || ev.button !== 0 || ev.pointerType === 'touch' || ev.shiftKey) return;
      from = last = year(b);
    });
    root.addEventListener('pointermove', (ev) => {
      if (ev.pointerType === 'touch') return;
      const b = bar(ev);
      show(b);
      if (from != null && b && year(b) !== last) { last = year(b); mark(from, last); }
    });
    root.addEventListener('pointerleave', hide);
    // Released anywhere, over a bar or not, the drag is over.
    document.addEventListener('pointerup', (ev) => {
      if (from == null) return;
      const a = from, b = bar(ev), z = b ? year(b) : last;
      from = null;
      // On the bar it started from, it was a click, and the click takes it.
      if (!b || z !== a) { anchor = a; pick(a, z); }
    });
    root.addEventListener('click', (ev) => {
      const m = ev.target.closest && ev.target.closest('.yr-mark');
      if (m) { if (root._years.onMark) root._years.onMark(Number(m.dataset.mark)); return; }
      const b = bar(ev);
      if (!b) return;
      const y = year(b), keyed = ev.detail === 0;
      if (ev.shiftKey && anchor != null) { pick(anchor, y, keyed ? y : null); return; }
      anchor = y;
      pick(y, y, keyed ? y : null);
    });
    root.addEventListener('keydown', (ev) => {
      const b = bar(ev);
      if (!b) return;
      const all = [...root.querySelectorAll('.yr')], i = all.indexOf(b);
      const to = { ArrowRight: i + 1, ArrowUp: i + 1, ArrowLeft: i - 1, ArrowDown: i - 1, Home: 0, End: all.length - 1 }[ev.key];
      if (to === undefined || to < 0 || to >= all.length) return;
      ev.preventDefault();
      if (ev.shiftKey) {
        if (anchor == null) anchor = year(b);
        pick(anchor, year(all[to]), year(all[to]));
      } else {
        b.tabIndex = -1; all[to].tabIndex = 0; all[to].focus();
      }
      show(root.querySelector('.yr:focus'));
    });
    root.addEventListener('focusin', (ev) => { const b = bar(ev); if (b && b.matches(':focus-visible')) show(b); });
    root.addEventListener('focusout', hide);
  }

  return { fill, axis, html, bind };
})();
if (typeof module !== 'undefined') module.exports = Years;
