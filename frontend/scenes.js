'use strict';
/* ===== SCENES =====
   The strata outside a report: the example of the home page, a scan under
   way, and the outline of a scan in a table. Each one only prepares rows for
   Strata (strata.js), which does all the drawing. Loaded before app.js, whose
   helpers (t, esc, nfmt, _monthName, _strataTip, _motionOk) are called once a
   page is shown.

   A summary, as the server sends it (backend/services/strata.py):
     { from: 'YYYY-MM', to: 'YYYY-MM', step, rows: [[first, last, n], ...] }
   first and last count cells of `step` months from the one `from` is in. */
const Scenes = (() => {
  const month = (s) => { const m = /^(\d{4})-(\d{2})/.exec(String(s || '')); return m ? Number(m[1]) * 12 + Number(m[2]) - 1 : NaN; };

  // The months a summary covers, null when it says none.
  function span(s) {
    const lo = month(s && s.from), hi = month(s && s.to);
    return hi >= lo ? { lo, hi } : null;
  }

  // Its rows, in months, never past the period it covers.
  function rows(s) {
    const p = span(s);
    if (!p || !Array.isArray(s.rows)) return [];
    const step = [1, 3, 6, 12].includes(s.step) ? s.step : 1, base = Math.floor(p.lo / step);
    return s.rows.filter(r => Array.isArray(r) && r.length > 2 && r.every(Number.isFinite) && r[2] > 0 && r[0] >= 0).map(([a, b, n]) => ({
      a: Math.min(p.hi, Math.max(p.lo, (base + a) * step)),
      b: Math.min(p.hi, (base + b) * step + step - 1), n,
    }));
  }

  /* ---- The example of the home page ----
     A site that does not exist, so that the drawing says what WayTrace shows
     before anyone has scanned anything. Same drawing every time: the values
     are laid out from a fixed seed. They come the way a real site publishes
     them: a start, two redesigns that throw most of the old pages away and
     bring many new ones at once, a steady trickle in between with a busier
     season now and then, and a section that was public for years until it was
     closed in one go. */
  const ym = (y, m) => y * 12 + m - 1;
  const SITE = {
    seed: 2003, from: ym(2003, 4), to: ym(2025, 10),
    eras: [
      { at: ym(2003, 4), burst: 46, rate: 1.4, keep: 0.42 },
      { at: ym(2010, 3), burst: 150, rate: 2.1, keep: 0.34 },
      { at: ym(2017, 5), burst: 215, rate: 1.9, keep: 1 },
    ],
    intranet: { from: ym(2012, 9), to: ym(2016, 6), gone: ym(2020, 9), n: 120 },
    leak: ym(2015, 6),
  };
  function siteRows() {
    let x = SITE.seed;
    const r = () => { x ^= x << 13; x ^= x >>> 17; x ^= x << 5; return (x >>> 0) / 4294967296; };
    const out = [], add = (a, b) => out.push({ a, b: Math.min(SITE.to, Math.max(a, b)) });
    SITE.eras.forEach((era, i) => {
      const next = SITE.eras[i + 1], end = next ? next.at : SITE.to;
      // How long a value of this era stays: some outlive it, most go with it
      // at the latest, and a few pages are taken down along the way.
      const until = (a) => {
        if (r() < era.keep) return a + 60 + Math.round(r() * 260);
        return Math.min(end + (next ? Math.round(r() * 2) : 0), a + 14 + Math.round(-Math.log(1 - r()) * 70));
      };
      for (let k = 0; k < era.burst; k++) { const a = era.at + Math.floor(r() * r() * 5); add(a, until(a)); }
      for (let m = era.at + 6; m < end; m++) {
        const season = m % 12 >= 8 && m % 12 <= 10 ? 1.8 : 0.8;
        for (let left = era.rate * season; left > 0; left -= 1) if (r() < left) add(m, until(m));
      }
    });
    const w = SITE.intranet;
    for (let k = 0; k < w.n; k++) add(w.from + Math.floor(r() * (w.to - w.from)), w.gone - (r() < 0.9 ? 0 : 1));
    return out;
  }
  let _home = { lang: null, m: null };
  function home(box) {
    if (!box || _home.lang === LANG) return;
    const m = _home.m || Strata.compute(siteRows());
    _home = { lang: LANG, m };
    const at = (i) => _monthName(firstMonthStr(i));
    box.innerHTML = Strata.html(m, {
      still: true,
      pins: [
        { m: SITE.leak, tone: 'leak', label: t('home.ex.leak'), sub: at(SITE.leak) },
        { m: SITE.eras[1].at, tone: 'mark', label: t('home.ex.redesign'), sub: at(SITE.eras[1].at) },
        { m: SITE.intranet.gone, tone: 'mark', label: t('home.ex.gone'), sub: at(SITE.intranet.gone) },
      ],
      aria: t('home.ex.aria').replace('{a}', at(m.lo)).replace('{b}', at(m.hi)),
    });
    Strata.bind(box, m, { tip: _strataTip });
  }

  /* ---- A scan under way ----
     Drawn from what the scan has read so far and from nothing else: before
     the first page there is the ground, its years once the pages are chosen,
     and a line that says what is coming. The page asks for the state of the
     scan every second; the drawing only moves when it holds something new,
     and then its layers slide to their new thickness (Strata.morph).

     The pages are downloaded spread over the whole period, so the outline is
     there early and thickens everywhere at once. Its height follows the share
     of the pages read: a scan at a third is not drawn as if it were over. */
  const MORPH_MS = 900;
  let _live = { id: null, key: '', m: null, drawn: false };
  // Whether anything has been read yet: the caller says so under the drawing.
  function live(box, job, share) {
    if (!box) return false;
    const h = job.live_history, bounds = span(h);
    const key = bounds ? JSON.stringify([LANG, h.from, h.to, h.step, h.rows]) : 'none' + LANG;
    if (_live.id === job.url_id && _live.key === key && box.firstElementChild) return _live.drawn;
    const list = rows(h), next = bounds ? Strata.compute(list, bounds) : null;
    if (next) next.max /= 0.5 + 0.5 * Math.max(0, Math.min(1, share || 0));
    const aria = next && list.length
      ? t('run.st.aria').replace('{n}', nfmt(next.count)).replace('{a}', _monthName(h.from)).replace('{b}', _monthName(h.to))
      : t('run.st.wait');
    const was = _live.id === job.url_id ? _live.m : null;
    const same = was && next && was.lo === next.lo && was.hi === next.hi && box.querySelector('.st-plot');
    if (same) {
      const before = { ...was };
      Strata.morph(box, before, next, _motionOk() ? MORPH_MS : 0);
      Object.assign(was, next);          // the tooltip reads this one
      box.querySelector('.st-plot').setAttribute('aria-label', aria);
    } else {
      box.innerHTML = next ? Strata.html(next, { aria })
        : `<div class="strata"><div class="st-plot" role="img" aria-label="${escAttr(aria)}"></div><div class="st-axis"></div></div>`;
      if (next) Strata.bind(box, next, { tip: _strataTip });
    }
    box.classList.toggle('is-bare', !list.length);
    _live = { id: job.url_id, key, m: same ? was : next, drawn: list.length > 0 };
    return _live.drawn;
  }

  /* ---- The outline of a scan, in a table ----
     All on the same axis, the years of the whole table, so that two periods
     compare by eye; each at its own height, the count beside it says the
     rest. Whole years: a value seen once would be a hairline. */
  function years(list) {
    let lo = Infinity, hi = -Infinity;
    for (const s of list) { const p = span(s); if (p) { lo = Math.min(lo, p.lo); hi = Math.max(hi, p.hi); } }
    return hi >= lo ? { lo: Math.floor(lo / 12) * 12, hi: Math.floor(hi / 12) * 12 + 11 } : null;
  }
  function outline(s, axis, aria) {
    const list = rows(s).map(r => ({ a: Math.floor(r.a / 12) * 12, b: Math.floor(r.b / 12) * 12 + 11, n: r.n }));
    return list.length ? Strata.html(Strata.compute(list, axis), { mini: true, aria }) : '';
  }

  return { home, live, outline, years, siteRows };
})();
