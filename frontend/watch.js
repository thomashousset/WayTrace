'use strict';
/* ===== WHERE THE WATCHED TERMS ARE =====
   The page that keeps the list (#/terms), and the terms of that list found in
   a report: beside the values, in the detail, in the filters, in the search
   (term:), in the groups, and in the text of the archived pages.

   No term leaves this browser. The server gives what they are compared with,
   the normal form of the findings and, when asked by a button, the text of the
   pages or the keys of the reader's latest scans; terms.js compares here. A
   term put in the search field is left out of the address of the report,
   which gets copied and sent.

   An exported report has none of it: it is made to be given to somebody, whom
   the list does not concern.

   Loaded before app.js, whose state and helpers (_r2, report2State, t, esc,
   nfmt...) are read once a page is shown. */
const Watch = (() => {
  const SLICE_MS = 12;           // work done at once between two frames
  const NOTED_MAX = 20000;       // characters read of a field noted beside a value
  const pause = () => new Promise(r => setTimeout(r, 0));
  const plural = (k, n) => t(n === 1 || (LANG === 'fr' && n === 0) ? k + '1' : k).replace('{n}', nfmt(n));

  /* ---- The list ---- */
  let _box = null, _list = null, _set = null;
  function box() {
    if (_box) return _box;
    let s = null;
    try { s = window.localStorage; } catch (_) {}
    return (_box = Terms.open(s || { getItem: () => null, setItem: () => { throw new Error('no storage'); }, removeItem: () => {} }));
  }
  const list = () => _list || (_list = IS_EXPORT ? Terms.blank() : box().list());
  const set = () => _set || (_set = Terms.compile(list().groups));
  /* A change made to the list as it is stored now: another tab may have
     written since. Gives what the work gave, or true; null, and nothing is
     written, when the work gave null; false when the browser refuses. */
  function change(work) {
    const l = box().list(), out = work(l);
    if (out === null) return null;
    if (!box().save(l)) { said = { text: t('tm.refused'), bad: true }; return false; }
    _list = l; _set = null;
    return out === undefined ? true : out;
  }
  function reload() {
    _list = null; _set = null;
    if (document.getElementById('view-terms')?.classList.contains('active')) draw();
    if (_r2.job && document.getElementById('view-results')?.classList.contains('active')) { load(_r2.job); drawTexts(); menu(); }
  }
  // key null: the whole storage was emptied.
  window.addEventListener('storage', (ev) => { if (ev.key === Terms.KEY || ev.key === null) reload(); });

  /* ---- In the findings ---- */
  let seq = 0;
  // null until the comparison is done, false where there is no list.
  const data = () => (IS_EXPORT ? false : (_r2 && _r2.watch) || null);
  const of = (f) => { const d = data(); return (d && d.hits.get(f)) || null; };
  // The words term: is compared with: the term, and its cases.
  const words = (x) => [x.text, ...x.groups.filter(Boolean)];
  const names = (f) => { const h = of(f), d = data(); return h ? h.flatMap(x => words(d.set.terms[x.i])) : []; };
  const known = () => { const d = data(); return d ? d.set.terms.flatMap(words) : d; };
  const any = () => !!(data() && data().hits.size);

  // The terms in one finding: term -> the fields that hold it, '' for the value.
  function look(f, c) {
    const by = new Map(), put = (i, where) => { const w = by.get(i); if (!w) by.set(i, [where]); else if (!w.includes(where)) w.push(where); };
    const own = String(f.value);
    c.scan(own.slice(0, NOTED_MAX), (i) => put(i, ''));
    for (const [name, text] of _r2Notes(f)) if (text !== own) c.scan(text.slice(0, NOTED_MAX), (i) => put(i, name));
    return by;
  }
  async function load(job) {
    if (IS_EXPORT || !job || !job.url_id) return;
    const mine = ++seq, c = set(), had = any(), here = () => mine === seq && _r2.job === job;
    if (!c.terms.length) { if (_r2.watch || asked()) finish({ set: c, hits: new Map(), whole: true }, had); return; }
    // The findings by their normal form: a company number written another way,
    // the account behind the address of a profile.
    const keys = fetch(API + '/api/s/' + encodeURIComponent(job.url_id) + '/keys')
      .then(r => (r.ok ? r.json() : null)).then(d => (d && d.available ? d.keys : null)).catch(() => null);
    const findings = _r2.findings, by = new Map(), own = new Map();
    let t0 = performance.now();
    for (const f of findings) {
      if (f.metadata) own.set(f.metadata, f);
      const h = look(f, c);
      if (h.size) by.set(f, h);
      if (performance.now() - t0 > SLICE_MS) { await pause(); if (!here()) return; t0 = performance.now(); }
    }
    const given = await keys;
    if (!here()) return;
    for (const [category, at, kind, norm] of Array.isArray(given) ? given : []) {
      const is = c.keyed(kind, norm);
      if (!is.length) continue;
      const items = (job.results || {})[category], f = Array.isArray(items) && own.get(items[at]);
      if (!f) continue;
      if (!by.has(f)) by.set(f, new Map());
      for (const i of is) if (!by.get(f).has(i)) by.get(f).set(i, ['~']);
    }
    const hits = new Map();
    for (const [f, h] of by) hits.set(f, [...h].map(([i, where]) => ({ i, where })).sort((a, b) => a.i - b.i));
    finish({ set: c, hits, whole: !!given }, had);
  }
  const asked = () => /(?:^|\s)-?(?:terms?|termes?):/i.test(report2State.filter || '') || report2State.group === 'term';
  function finish(d, had) {
    _r2.watch = d;
    _r2.known = null;
    if (!d.hits.size && !had && !asked()) { report2RenderRail(); return; }
    _r2Q.text = null;
    report2Render();
    if (_r2.openIdx != null && document.body.classList.contains('fd-open')) renderFindingDrawer(_r2.findings[_r2.openIdx]);
  }

  // Beside the value: the term it holds, unless the value is the term, and the
  // field it stands in when that is not the value.
  function mark(f) {
    const h = report2State.group === 'term' ? null : of(f);
    if (!h) return '';
    const c = data().set, first = c.terms[h[0].i].text, at = h[0].where[0];
    const what = h.length > 1 ? t('tm.markn').replace('{t}', () => _r2Short(first, 40)).replace('{n}', nfmt(h.length - 1))
      : Terms.fold(first) === Terms.fold(f.value) ? t('tm.mark_own') : at && at !== '~' ? t('tm.mark_in').replace('{t}', () => _r2Short(first, 48)).replace('{w}', () => _noteName(at)) : t('tm.mark').replace('{t}', () => _r2Short(first, 48));
    return ` <span class="r2-rev r2-watch" title="${escAttr(_r2Short(h.map(x => c.terms[x.i].text).join(', '), 300))}">${esc(what)}</span>`;
  }
  const whereSaid = (w) => (w === '' ? t('tm.in_value') : w === '~' ? t('tm.in_key') : _noteName(w));
  const piece = (text) => Query.term('term', text, true);
  function section(f, all) {
    const h = of(f);
    if (!h) return '';
    const c = data().set, some = all ? h : h.slice(0, 12);
    const row = (x) => { const k = c.terms[x.i], g = k.groups.filter(Boolean).join(', '), say = escAttr(t('tm.only').replace('{t}', () => k.text));
      return `<tr><td>${esc(k.text)}${g ? `<span class="fd-why">${esc(g)}</span>` : ''}</td><td>${esc(x.where.map(whereSaid).join(', '))}</td>`
        + `<td><button type="button" class="btn-link" onclick="report2AddQuery(${jsArg(piece(k.text))}, true)" title="${say}" aria-label="${say}">${esc(t('pv.filter'))}</button></td></tr>`; };
    return `<section class="fd-watch"><h3>${esc(t('tm.title'))}</h3><table class="fd-out"><thead><tr><th scope="col">${esc(t('tm.term'))}</th><th scope="col">${esc(t('tm.where'))}</th><th scope="col"><span class="sr-only">${esc(t('pv.filter'))}</span></th></tr></thead><tbody>${some.map(row).join('')}</tbody></table>`
      + (some.length < h.length ? `<button type="button" class="btn btn-sm" onclick="report2NearAll('watch')">${esc(t('fd.all').replace('{n}', nfmt(h.length)))}</button>` : '') + `</section>`;
  }
  // In the detail, a value becomes a term. Not a leak: the storage of a
  // browser is no place for a password.
  function button(f) {
    const v = String(f.value), k = Terms.fold(v);
    if (IS_EXPORT || _r2RowTier(f) === 'LEAK' || v.length > Terms.TERM_MAX || /[\r\n]/.test(v) || Terms.short(v)) return '';
    if (list().groups.some(g => g.terms.some(x => Terms.fold(x) === k))) return '';
    return `<button type="button" class="btn btn-sm" data-fk="tm-follow" onclick="Watch.follow()" title="${escAttr(t('tm.follow_d'))}">${esc(t('tm.follow'))}</button>`;
  }
  function follow() {
    const f = _r2.findings[_r2.openIdx];
    if (!f) return;
    const g = list().groups, name = g.length ? g[g.length - 1].name : '';
    const s = change(l => Terms.add(l, name, [String(f.value)]));
    showToast(!s ? t('tm.refused') : s.full ? t('tm.full').replace('{n}', nfmt(Terms.TERMS_MAX)) : name ? t('tm.followed_in').replace('{g}', () => name) : t('tm.followed'));
    if (!s || !s.added) return;
    renderFindingDrawer(f);
    _r2Refocus(null, '#fd-body .fd-val .btn');
    load(_r2.job);
    drawTexts();
  }

  // In the filters: any term, then each one found, under its case.
  const RAIL = 8;
  let railAll = false;
  function rail(kept) {
    const d = data();
    if (!d || !d.set.terms.length) return '';
    const n = new Map(), per = new Map(), found = new Set();
    let all = 0;
    for (const rows of kept.values()) for (const f of rows) {
      const h = d.hits.get(f);
      if (!h) continue;
      all += 1;
      const g = new Set();
      for (const x of h) { n.set(x.i, (n.get(x.i) || 0) + 1); d.set.terms[x.i].groups.forEach(v => g.add(v)); }
      for (const v of g) per.set(v, (per.get(v) || 0) + 1);
    }
    for (const h of d.hits.values()) for (const x of h) found.add(x.i);
    const line = (q, label, k, key, sub) => { const on = Query.has(report2State.filter, q);
      return `<button type="button" class="r2-rlink${sub ? ' r2-rsub' : ''}${on ? ' on' : ''}${k ? '' : ' scrub-empty'}" data-fk="tm:${key}" aria-pressed="${on}" title="${escAttr(label)}" onclick="report2AddQuery(${jsArg(q)})"><span class="r2-rname">${esc(label)}</span><span class="r2-c">${nfmt(k)}</span></button>`; };
    const groups = list().groups.filter(g => g.on !== false)
      .map(g => ({ name: g.name, is: [...found].filter(i => d.set.terms[i].groups.includes(g.name)).sort((a, b) => a - b) })).filter(g => g.is.length);
    const named = groups.some(g => g.name), total = groups.reduce((s, g) => s + g.is.length, 0);
    let left = railAll ? total : RAIL, out = '', key = 0;
    for (const g of groups) {
      if (left <= 0) break;
      if (named) out += g.name ? line(piece(g.name), g.name, per.get(g.name) || 0, 'g' + key++) : `<div class="tm-nog">${esc(t('tm.nogroup'))}</div>`;
      for (const i of g.is.slice(0, left)) out += line(piece(d.set.terms[i].text), d.set.terms[i].text, n.get(i) || 0, key++, named);
      left -= g.is.length;
    }
    const m = d.set.terms.length;
    return `<div class="r2-rgroup r2-rwatch" role="group" aria-label="${escAttr(t('tm.title'))}"><div class="r2-rgt">${esc(t('tm.title'))}</div>`
      + (found.size > 1 ? line('term:*', t('tm.any'), all, 'any') : '') + out
      + (total > RAIL && !railAll ? `<button type="button" class="r2-rlink" data-fk="tm:more" onclick="Watch.railMore()"><span class="r2-rname">${esc(t('fd.all').replace('{n}', nfmt(total)))}</span></button>` : '')
      + `<p class="tm-rnote">${esc(found.size ? plural('tm.rail', m).replace('{k}', nfmt(found.size)) : plural('tm.rail0', m))}${d.whole ? '' : ' ' + esc(t('tm.nokeys'))}</p>`
      + `<button type="button" class="r2-rlink" data-fk="tm:text" onclick="Watch.toTexts()"><span class="r2-rname">${esc(t('tm.to_text'))}</span></button>`
      + `<a class="r2-rlink" data-fk="tm:list" href="#/terms"><span class="r2-rname">${esc(t('tm.edit'))}</span></a></div>`;
  }
  function railMore() { railAll = true; report2RenderRail(); _r2Refocus('tm:any'); }
  function toTexts() { report2Sheet(false); report2SetView('text'); _r2Refocus('tm-read', '#r2-filter'); document.getElementById('watch-texts')?.scrollIntoView({ block: 'nearest' }); }
  function groups(f) {
    const h = of(f), d = data();
    return h ? h.map(x => { const v = d.set.terms[x.i].text; return { key: v, label: v, query: ['term', v, true] }; }) : [{ key: '~', label: t('tm.none'), last: true }];
  }

  /* ---- In the text of the pages ----
     On a button: it brings every text the scan kept, some twenty megabytes at
     most. What is found is gathered by address, a page being captured many
     times. */
  const ROWS = 5, TERMS_SHOWN = 40, PLACES_MAX = 20000;
  let txt = { url_id: null, phase: '' };
  const none = () => { txt = { url_id: null, phase: '' }; };
  const bare = (u) => String(u || '').replace(/^https?:\/\/(?:www\.)?/i, '').replace(/^([^/?#]+):\d+/, '$1');
  async function readTexts() {
    const job = _r2.job, c = set();
    if (IS_EXPORT || !job || !c.terms.length) return;
    const me = txt = { url_id: job.url_id, phase: 'run', read: 0, total: 0, set: c, seen: new Set(), by: new Map(), places: 0, cut: false, rows: new Set(), all: false, about: {} };
    drawTexts();
    try {
      let t0 = performance.now();
      for (let after = 0; after != null;) {
        const r = await fetch(API + '/api/s/' + encodeURIComponent(job.url_id) + '/texts?after=' + after);
        if (!r.ok) throw new Error(String(r.status));
        const d = await r.json();
        if (txt !== me) return;
        me.total = d.total;
        me.about = { partial: d.partial, scraped: d.pages_scraped };
        for (const p of d.pages) {
          onePage(me, p);
          if (performance.now() - t0 > SLICE_MS) { await pause(); if (txt !== me) return; t0 = performance.now(); }
        }
        me.read = after + d.pages.length;
        after = d.next > after ? d.next : null;
        progress();
      }
      me.phase = 'done';
    } catch (_) { if (txt !== me) return; me.phase = 'error'; }
    drawTexts();
    if (me.phase === 'done') _r2Announce(plural('tm.t_found', me.seen.size));
  }
  function onePage(me, p) {
    const first = new Map(), text = String(p.text || ''), ts = String(p.timestamp || ''), addr = bare(p.url);
    me.set.scan(text, (i, a, b) => { if (!first.has(i)) first.set(i, [a, b]); });
    for (const [i, [a, b]] of first) {
      me.seen.add(i);
      let at = me.by.get(i), x = at && at.get(addr);
      if (!x) {
        if (me.places >= PLACES_MAX) { me.cut = true; continue; }
        me.places += 1;
        if (!at) me.by.set(i, at = new Map());
        at.set(addr, x = { n: 0, first: ts, last: '' });
      }
      x.n += 1;
      if (ts < x.first) x.first = ts;
      if (ts < x.last) continue;
      x.last = ts; x.url = String(p.url || '');
      const from = Math.max(0, a - 70), flat = (s) => s.replace(/\s+/g, ' ');
      // Whole words at both ends.
      const before = flat(text.slice(from, a)), after = flat(text.slice(b, b + 110)), more = b + 110 < text.length;
      // Written out and read back: a piece of a string can hold on to the
      // whole page it was cut from.
      x.said = JSON.parse(JSON.stringify([from ? '… ' + before.replace(/^\S{1,30} /, '') : before, flat(text.slice(a, b)), more ? after.replace(/ \S{1,30}$/, '') + ' …' : after]));
    }
  }
  function stopTexts() { none(); drawTexts(); _r2Refocus('tm-read'); }
  function progress() {
    const p = document.getElementById('tm-prog');
    if (p && txt.phase === 'run') p.textContent = txt.total ? t('tm.t_run').replace('{n}', nfmt(txt.read)).replace('{m}', nfmt(txt.total)) : t('Searching…');
  }
  function drawTexts() {
    const host = document.getElementById('watch-texts');
    if (!host) return;
    if (IS_EXPORT || !_r2.job) { host.innerHTML = ''; return; }
    const fk = _r2FocusKey(), c = set(), n = c.terms.length;
    // What was found in another report, or with another list, is not shown.
    if (txt.phase && (txt.url_id !== _r2.job.url_id || txt.set !== c)) none();
    let out = `<h2 class="sec-h">${esc(t('tm.title'))}</h2>`;
    if (!n) out += `<p class="find-note">${esc(t('tm.t_empty'))} <a class="btn-link" href="#/terms">${esc(t('tm.make'))}</a></p>`;
    else if (txt.phase === 'run') out += `<p class="find-note" id="tm-prog"></p><button type="button" class="btn" data-fk="tm-read" onclick="Watch.stopTexts()">${esc(t('tm.t_stop'))}</button>`;
    else if (txt.phase === 'done') out += found();
    else out += (txt.phase ? `<p class="find-note" role="alert">${esc(t('tm.t_failed'))}</p>` : '') + `<p class="find-note">${esc(t('tm.t_what'))}</p><button type="button" class="btn" data-fk="tm-read" onclick="Watch.readTexts()">${esc(plural('tm.t_go', n))}</button>`;
    host.innerHTML = out;
    progress();
    _r2Refocus(fk);
  }
  function found() {
    const c = txt.set, month = (ts) => (/^\d{6}/.test(ts) ? ts.slice(0, 4) + '-' + ts.slice(4, 6) : ts);
    if (!txt.total) return `<p class="find-note">${esc(t('tm.t_none_kept'))}</p>`;
    const is = [...txt.by.keys()].sort((a, b) => a - b), some = txt.all ? is : is.slice(0, TERMS_SHOWN), not = c.terms.filter((_, i) => !txt.seen.has(i)).map(x => x.text);
    const row = ([addr, x]) => { const href = Demo.web(_r2.job) + encodeURIComponent(x.last) + '/' + x.url, a = month(x.first), b = month(x.last), say = _r2OwnPath(addr);
      return `<tr role="row"><td role="cell" class="c-dom">${_safeHref(href) ? `<a href="${_safeHref(href)}" target="_blank" rel="noopener noreferrer" title="${escAttr(t('tm.t_open'))}">${esc(say)}</a>` : esc(say)}</td>`
        + `<td role="cell" class="c-num"><span class="tm-u">${esc(t('rp.col.occ'))} </span>${nfmt(x.n)}</td><td role="cell" class="c-period">${esc(a === b ? b : a + ' – ' + b)}</td>`
        + `<td role="cell" class="tm-ex">${esc(x.said[0])}<mark>${esc(x.said[1])}</mark>${esc(x.said[2])}</td></tr>`; };
    const block = (i) => { const k = c.terms[i], at = [...txt.by.get(i)].sort((a, b) => b[1].n - a[1].n || (a[0] < b[0] ? -1 : 1)), all = txt.rows.has(i) || at.length <= ROWS, g = k.groups.filter(Boolean).join(', ');
      return `<tbody role="rowgroup"><tr role="row" class="tm-head"><th role="rowheader" scope="rowgroup"><span>${esc(k.text)}</span>${g ? `<span class="tm-g">${esc(g)}</span>` : ''}<span class="tm-g">${esc(plural('tm.t_pages', at.length))}</span></th></tr>`
        + (all ? at : at.slice(0, ROWS)).map(row).join('')
        + (all ? '' : `<tr role="row" class="tm-more"><td role="cell"><button type="button" class="btn-link" onclick="Watch.textRows(${Number(i)})">${esc(t('fd.all').replace('{n}', nfmt(at.length)))}</button></td></tr>`) + `</tbody>`; };
    const th = (k, cls) => `<th role="columnheader" scope="col" class="${cls}">${esc(t(k))}</th>`;
    return `<p class="find-note">${esc(plural('tm.t_found', txt.seen.size))} ${esc(plural('tm.t_read', txt.total))}`
      + (txt.about.partial && txt.about.scraped ? ' ' + esc(t('Search covers {n} of the {m} pages fetched, spread over the whole period.').replace('{n}', nfmt(txt.total)).replace('{m}', nfmt(txt.about.scraped))) : '')
      + (txt.cut ? ' ' + esc(t('tm.t_cut').replace('{n}', nfmt(PLACES_MAX))) : '') + `</p>`
      + (is.length ? `<table role="table" class="tbl tm-t"><thead role="rowgroup"><tr role="row">${th('rp.col.page', 'c-dom')}${th('rp.col.occ', 'c-num')}${th('xs.seen', 'c-period')}</tr></thead>${some.map(block).join('')}</table>` : '')
      + (some.length < is.length ? `<button type="button" class="btn btn-sm" onclick="Watch.textAll()">${esc(plural('tm.t_all', is.length))}</button>` : '')
      + (not.length ? `<details class="tm-none"><summary>${esc(plural('tm.t_not', not.length))}</summary><p>${esc(not.join(', '))}</p></details>` : '');
  }
  function textRows(i) { txt.rows.add(i); drawTexts(); _r2Refocus(null, '#watch-texts .sec-h'); }
  function textAll() { txt.all = true; drawTexts(); _r2Refocus(null, '#watch-texts .sec-h'); }

  /* ---- The searches made again ----
     In the Searches menu of the query bar: those kept, the one in the field
     to keep once there is one, and the way to the watched terms. */
  function menu() {
    const host = document.getElementById('r2-saved-pop');
    if (!host || IS_EXPORT) return;
    const s = list().searches, q = (report2State.filter || '').trim();
    host.innerHTML = (s.length ? `<h3>${esc(t('tm.s'))}</h3>` : '')
      + s.map((x, i) => `<button type="button" class="wt-menu-b" data-fk="tm-run:${i}" onclick="Watch.run(${Number(i)})"><b>${esc(x.name)}</b><span>${esc(_r2Short(x.q, 120))}</span></button>`).join('')
      + (q ? `<form class="tm-keep" onsubmit="Watch.keep(event)"><label class="label" for="tm-keep-n">${esc(t('tm.s_keep_l'))}</label><code>${esc(_r2Short(q, 160))}</code><span class="tm-row"><input class="input" id="tm-keep-n" type="text" maxlength="${Terms.NAME_MAX}" autocomplete="off" placeholder="${escAttr(t('tm.s_name'))}"><button type="submit" class="btn">${esc(t('tm.s_keep'))}</button></span></form>` : '')
      + `<a href="#/terms"><b>${esc(t('tm.title'))}</b><span>${esc(t('tm.menu_d'))}</span></a>`;
  }
  function closeMenu() {
    const d = document.getElementById('r2-qmenu');
    if (!d) return;
    d.open = false;
    d.querySelector('summary')?.focus();
  }
  // As it was typed, on the whole report.
  function run(i) {
    const x = list().searches[i];
    if (!x) return;
    closeMenu();
    report2AddQuery(x.q, true);
  }
  function keep(ev) {
    ev.preventDefault();
    const el = document.getElementById('tm-keep-n'), name = ((el && el.value) || '').trim();
    if (!name) { el?.focus(); return; }
    const ok = change(l => Terms.keepSearch(l, name, report2State.filter) || null);
    showToast(ok ? t('tm.s_kept').replace('{s}', () => name) : t(ok === null ? 'tm.s_full' : 'tm.refused'));
    if (ok) closeMenu();
  }

  /* ---- In my scans ----
     On the button of a case: the keys of the latest scans of whoever asks,
     brought once for as long as the page is open (/api/my/keys, which takes
     nothing), and compared here with the terms of the case as a report
     compares them with its findings: a term is the key, or stands in it. */
  const LINES = 10;              // domains listed under a term
  const fresh = () => ({ asked: new Set(), d: null, run: null, failed: false, by: new Map() });
  let mine = fresh();
  async function lookMine(k) {
    const g = list().groups[k], me = mine;
    if (!g) return;
    me.asked.add(g.name);
    me.failed = false;
    if (!me.d && !me.run) me.run = fetch(API + '/api/my/keys').then(r => (r.ok ? r.json() : null)).catch(() => null);
    draw();
    if (!me.d) {
      const d = await me.run;
      if (mine !== me) return;
      if (!me.d) { me.run = null; if (d && Array.isArray(d.scans)) me.d = places(d); else me.failed = true; }
      draw();
    }
    // The button gave its place to the answer: what was compared is read first.
    _r2Refocus('tm-mine:' + k, `#tm-body section.tm-group:nth-of-type(${Number(k) + 1}) .find-note`);
  }
  // The keys once each, with the scans that have them, the newest first.
  function places(d) {
    const at = new Map();
    d.scans.forEach((s, n) => { for (const k of Array.isArray(s.keys) ? s.keys : []) {
      const id = k[0] + '\u0001' + k[1], l = at.get(id);
      if (l) l.push({ s, k, n }); else at.set(id, [{ s, k, n }]);
    } });
    return { at, scans: d.scans.length, truncated: !!d.truncated };
  }
  /* folded term -> a line per domain whose scans have it: its latest scan made
     here, before one read from a file. Worked out again when the case changes.
     A key has no accent: the terms are looked for folded too, "josé@société.example"
     in "jose@societe.example", and as written, for the "xn--" of a domain. */
  function inMine(g) {
    if (!mine.d || !mine.asked.has(g.name)) return null;
    const sig = g.terms.join('\n'), had = mine.by.get(g.name);
    if (had && had.sig === sig) return had.hits;
    const sets = [Terms.compile([{ ...g, on: true }]), Terms.compile([{ ...g, on: true, terms: g.terms.map(Terms.fold) }])];
    const by = new Map(), rank = (p) => (p.s.imported ? 1e6 : 0) + p.n;
    for (const l of mine.d.at.values()) {
      const [kind, norm] = l[0].k, is = new Set();
      for (const c of sets) { const put = (i) => is.add(Terms.fold(c.terms[i].text)); c.keyed(kind, norm).forEach(put); c.scan(norm, put); }
      for (const v of is) {
        let m = by.get(v);
        if (!m) by.set(v, m = new Map());
        for (const p of l) { const x = m.get(p.s.domain); if (!x || rank(p) < rank(x)) m.set(p.s.domain, p); }
      }
    }
    const hits = new Map([...by].map(([text, m]) => [text, [...m.values()].sort((a, b) => String(a.k[4] || '9999').localeCompare(String(b.k[4] || '9999')) || (a.s.domain < b.s.domain ? -1 : 1))]));
    mine.by.set(g.name, { sig, hits });
    return hits;
  }
  // Under a term: the domain, which opens that report on the value, the
  // category, the period and the state.
  function underTerm(hits, v) {
    const at = hits.get(Terms.fold(v));
    if (!at) return `<span class="tm-mine">${esc(t('tm.mine.none'))}</span>`;
    const line = ({ s, k }) => { const x = { url_id: s.url_id, category: k[2], at: k[3], first_seen: k[4], last_seen: k[5] }, st = R2_STATE[Crossscan.state(k[6])];
      return `<li><a href="${_safeHref(Crossscan.link(x))}" title="${escAttr(t('xs.open').replace('{d}', () => s.domain))}">${esc(s.domain)}</a>${s.imported ? ` (${esc(t('arc.imported_l'))})` : ''}`
        + `<span>${esc(catLabel(x.category))}</span><span class="c-period">${esc(Crossscan.period(x) || '·')}</span><span class="st-word is-${st.cls}"><span class="glyph glyph-${st.cls}" aria-hidden="true"></span>${esc(t(st.label))}</span></li>`; };
    return `<ul class="tm-mine">${at.slice(0, LINES).map(line).join('')}</ul>`
      + (at.length > LINES ? `<span class="tm-mine">${esc(t('xs.more').replace('{n}', nfmt(at.length - LINES)))}</span>` : '');
  }
  // Beside the name of the case, and under it: what was compared.
  function mineHead(g, k, hits) {
    if (hits) return mine.d.scans ? `<span class="tm-g">${esc(plural('tm.mine.n', g.terms.filter(v => hits.has(Terms.fold(v))).length))}</span>` : '';
    const say = escAttr(t('tm.mine.go_d'));
    return `<button type="button" class="btn btn-ghost btn-sm" data-fk="tm-mine:${k}" onclick="Watch.lookMine(${Number(k)})" title="${say}">${esc(mine.run && mine.asked.has(g.name) ? t('Searching…') : t('tm.mine.go'))}</button>`;
  }
  function mineNote(g) {
    if (!mine.asked.has(g.name)) return '';
    const d = mine.d, say = mine.failed ? t('tm.mine.failed') : !d ? '' : !d.scans ? t('tm.mine.empty')
      : d.truncated ? t('tm.mine.cut').replace('{n}', nfmt(d.scans)) : plural('tm.mine.of', d.scans);
    return say ? `<p class="find-note"${mine.failed ? ' role="alert"' : ''}>${esc(say)}</p>` : '';
  }

  /* ---- The page of the list ---- */
  const SHOWN = 100;
  let said = null, asking = '', open = new Set(), renaming = null;
  function page() {
    said = null; asking = ''; open = new Set(); renaming = null; mine = fresh();
    _list = null; _set = null;
    draw(true);
  }
  function addSaid(s) {
    const out = [plural('tm.added', s.added)];
    if (s.searches) out.push(plural('tm.added_s', s.searches));
    for (const k of ['had', 'short', 'long']) if (s[k]) out.push(plural('tm.' + k, s[k]).replace('{m}', nfmt(Terms.TERM_MAX)));
    if (s.full) out.push(t('tm.full').replace('{n}', nfmt(Terms.TERMS_MAX)));
    return { text: out.join(' '), bad: !s.added && !s.had && !s.searches };
  }
  // The question takes the place of the button; yes() does what it asked.
  const askHTML = (key, label, q, strong) => (asking === key
    ? `<span class="tm-ask"><span>${esc(q)}</span> <button type="button" class="btn btn-danger btn-sm" data-fk="tm-yes" onclick="Watch.yes()">${esc(label)}</button> <button type="button" class="btn btn-ghost btn-sm" data-fk="tm-no" onclick="Watch.ask('')">${esc(t('Keep'))}</button></span>`
    : `<button type="button" class="btn btn-sm${strong ? '' : ' btn-ghost'}" data-fk="tm-ask:${key}" onclick="Watch.ask(${jsArg(key)})">${esc(label)}</button>`);
  const headHTML = (a, b) => `<thead role="rowgroup"><tr role="row"><th role="columnheader" scope="col">${esc(t(a))}</th><th role="columnheader" scope="col">${esc(t(b))}</th><th role="columnheader" scope="col"><span class="sr-only">${esc(t('Delete'))}</span></th></tr></thead>`;
  // The line i of the case k, or of the searches when k is -1.
  function dropHTML(name, k, i) {
    const say = escAttr(t('tm.del').replace('{t}', () => name));
    return `<td role="cell" class="tm-x"><button type="button" class="btn btn-ghost btn-icon btn-sm" data-fk="tm-x:${k}:${i}" onclick="Watch.drop(${Number(k)}, ${Number(i)})" aria-label="${say}" title="${say}">${icon('x', 'ic-sm')}</button></td>`;
  }
  function groupHTML(g, k) {
    const some = open.has(g.name) ? g.terms : g.terms.slice(0, SHOWN), name = g.name || t('tm.nogroup'), now = renaming === g.name, hits = inMine(g), under = hits && mine.d.scans;
    return `<section class="tm-group" aria-label="${escAttr(name)}"><div class="tm-gh">`
      + (now ? `<form class="tm-row" onsubmit="Watch.rename(event, ${Number(k)})"><label class="sr-only" for="tm-ren">${esc(t('tm.group'))}</label><input class="input" id="tm-ren" type="text" maxlength="${Terms.NAME_MAX}" value="${escAttr(g.name)}" autocomplete="off"><button type="submit" class="btn btn-sm">${esc(t('tm.rename_ok'))}</button></form>`
        : `<h3>${esc(name)}</h3><span class="tm-g">${esc(plural('tm.n', g.terms.length))}</span>`)
      + mineHead(g, k, hits)
      + `<label class="ph-tick"><input type="checkbox" data-fk="tm-on:${k}"${g.on === false ? '' : ' checked'} onchange="Watch.use(${Number(k)}, this.checked)"> <span>${esc(t('tm.on'))}</span></label>`
      + (now ? '' : `<button type="button" class="btn btn-ghost btn-sm" data-fk="tm-ren:${k}" onclick="Watch.renameAsk(${Number(k)})">${esc(t('tm.rename'))}</button>`)
      + askHTML('g' + k, t('Delete'), plural('tm.del_g', g.terms.length).replace('{g}', () => name)) + `</div>` + mineNote(g)
      + `<table role="table" class="tbl tm-list">${headHTML('tm.term', 'tm.kind')}<tbody role="rowgroup">`
      + some.map((v, i) => `<tr role="row"><td role="cell" class="tm-v">${esc(v)}${under ? underTerm(hits, v) : ''}</td><td role="cell">${esc(t('tm.k.' + Terms.kind(v)))}</td>${dropHTML(v, k, i)}</tr>`).join('') + `</tbody></table>`
      + (some.length < g.terms.length ? `<button type="button" class="btn btn-sm" onclick="Watch.showAll(${Number(k)})">${esc(t('fd.all').replace('{n}', nfmt(g.terms.length)))}</button>` : '') + `</section>`;
  }
  function draw(whole) {
    const host = document.getElementById('watch-page');
    if (!host) return;
    const fk = _r2FocusKey(), l = list(), n = Terms.count(l), some = n + l.searches.length > 0;
    // The list first, which is what one comes back to; the form under it, of
    // two lines that grow with what is typed. The form is drawn once: what is
    // being typed is not lost to a list that changes over it.
    if (whole || !document.getElementById('tm-body')) {
      host.innerHTML = `<p class="page-lead">${esc(t('tm.lead'))}</p><p class="page-lead">${esc(t('tm.kept'))}</p><div id="tm-body"></div>`
        + `<form class="tm-form" onsubmit="Watch.add(event)"><label class="label" for="tm-in">${esc(t('tm.in'))}</label><textarea class="input" id="tm-in" rows="2" spellcheck="false" autocapitalize="off" autocomplete="off" aria-describedby="tm-in-d" oninput="Watch.grow(this)"></textarea><p class="tm-hint" id="tm-in-d">${esc(t('tm.in_d'))}</p>`
        + `<label class="label" for="tm-g">${esc(t('tm.group'))}</label><span class="tm-row"><input class="input" id="tm-g" type="text" list="tm-gs" maxlength="${Terms.NAME_MAX}" autocomplete="off" placeholder="${escAttr(t('tm.group_ph'))}"><button type="submit" class="btn btn-primary">${esc(t('tm.add'))}</button></span></form>`
        + `<p class="tm-said" id="tm-said" role="status"></p><div id="tm-more"></div>`;
    }
    const say = document.getElementById('tm-said'), body = document.getElementById('tm-body'), more = document.getElementById('tm-more');
    if (say) { say.textContent = said ? said.text : ''; say.classList.toggle('is-bad', !!(said && said.bad)); }
    if (!body || !more) return;
    body.innerHTML = (box().damaged ? `<p class="tm-said is-bad" role="alert">${esc(t('tm.damaged'))}</p>` : '')
      + `<datalist id="tm-gs">${l.groups.filter(g => g.name).map(g => `<option value="${escAttr(g.name)}"></option>`).join('')}</datalist>`
      + `<h2 class="sec-h">${esc(t('tm.list'))}</h2>` + (n ? l.groups.map(groupHTML).join('') : `<p class="find-note">${esc(t('tm.empty'))}</p>`);
    more.innerHTML = `<h2 class="sec-h">${esc(t('tm.s'))}</h2>`
      + (l.searches.length ? `<table role="table" class="tbl tm-list">${headHTML('tm.s_name', 'tm.s_q')}<tbody role="rowgroup">`
        + l.searches.map((v, i) => `<tr role="row"><td role="cell" class="tm-v">${esc(v.name)}</td><td role="cell" class="tm-v"><code>${esc(v.q)}</code></td>${dropHTML(v.name, -1, i)}</tr>`).join('') + `</tbody></table>` : '')
      + `<p class="find-note">${esc(t('tm.s_how'))}</p>`
      + `<h2 class="sec-h">${esc(t('tm.file'))}</h2><p class="find-note">${esc(t('tm.file_d'))}</p><div class="tm-row tm-files">`
      + `<button type="button" class="btn btn-sm" data-fk="tm-exp" onclick="Watch.save()"${some ? '' : ' disabled'}>${esc(t('tm.export'))}</button>`
      + `<button type="button" class="btn btn-sm" data-fk="tm-imp" onclick="document.getElementById('tm-file').click()">${esc(t('tm.import'))}</button><input type="file" id="tm-file" accept=".json,.txt,.csv,application/json,text/plain" aria-label="${escAttr(t('tm.import'))}" onchange="Watch.importFile(this)" hidden>`
      + (some || box().damaged ? askHTML('all', t('tm.clear'), t('tm.clear_q'), true) : '') + `</div>`
      + `<details class="tm-none"><summary>${esc(t('tm.how'))}</summary>${t('tm.how_h')}</details>`;
    _r2Refocus(fk);
  }
  const done = (s) => { said = s; asking = ''; draw(); };
  // The field takes the height of what is in it, from two lines up.
  function grow(el) { el.style.height = ''; if (el.value) el.style.height = el.scrollHeight + 2 + 'px'; }
  function add(ev) {
    ev.preventDefault();
    const el = document.getElementById('tm-in'), g = document.getElementById('tm-g');
    if (!el || !el.value.trim()) { el?.focus(); return; }
    const s = change(l => Terms.read(l, el.value, g ? g.value : ''));
    // Refused by the browser, or not understood: what was typed stays.
    if (s && (s.added || s.had || s.searches)) { el.value = ''; grow(el); }
    done(s ? addSaid(s) : s === null ? { text: t('tm.imp_bad'), bad: true } : said);
    el.focus();
  }
  function ask(key) {
    const from = asking;
    asking = key;
    draw();
    _r2Focus(_r2FkEl(key ? 'tm-no' : 'tm-ask:' + from));
  }
  function yes() { const m = /^g(\d+)$/.exec(asking); if (m) dropGroup(Number(m[1])); else if (asking === 'all') clear(); }
  // After a deletion the button is gone: its neighbour takes the focus.
  function drop(k, i) {
    if (k < 0) { dropSearch(i); return; }
    const g = list().groups[k], text = g && g.terms[i];
    if (text === undefined) return;
    const ok = change(l => { const x = l.groups.find(y => y.name === g.name); if (x) x.terms = x.terms.filter(v => v !== text); l.groups = l.groups.filter(y => y.terms.length); });
    done(ok ? { text: t('tm.gone').replace('{t}', () => text) } : said);
    _r2Refocus(`tm-x:${k}:${i}`);
    _r2Refocus(`tm-x:${k}:${i - 1}`, '#tm-in');
  }
  function dropGroup(k) {
    const g = list().groups[k];
    if (!g) return;
    const ok = change(l => { l.groups = l.groups.filter(x => x.name !== g.name); });
    done(ok ? { text: t('tm.gone').replace('{t}', () => g.name || t('tm.nogroup')) } : said);
    _r2Refocus(null, '#tm-in');
  }
  function dropSearch(i) {
    const s = list().searches[i];
    if (!s) return;
    const ok = change(l => { l.searches = l.searches.filter(x => x.name !== s.name); });
    done(ok ? { text: t('tm.gone').replace('{t}', () => s.name) } : said);
    _r2Refocus(`tm-x:-1:${i}`);
    _r2Refocus(`tm-x:-1:${i - 1}`, '#tm-in');
  }
  function use(k, on) {
    const g = list().groups[k];
    if (g) done(change(l => { const x = l.groups.find(y => y.name === g.name); if (x) x.on = !!on; }) ? null : said);
  }
  function renameAsk(k) {
    const g = list().groups[k];
    if (!g) return;
    renaming = g.name;
    draw();
    const el = document.getElementById('tm-ren');
    if (el) { el.focus(); el.select(); }
  }
  function rename(ev, k) {
    ev.preventDefault();
    const g = list().groups[k], el = document.getElementById('tm-ren'), to = el ? el.value : '';
    renaming = null;
    done(!g || change(l => Terms.rename(l, g.name, to)) ? null : said);
    _r2Refocus(`tm-ren:${k}`, '#tm-in');
  }
  function showAll(k) { const g = list().groups[k]; if (g) { open.add(g.name); draw(); _r2Refocus(`tm-x:${k}:${SHOWN}`); } }
  function save() {
    const url = URL.createObjectURL(new Blob([Terms.write(box().list())], { type: 'application/json' })), a = document.createElement('a');
    a.href = url; a.download = 'waytrace-terms.json';
    document.body.appendChild(a); a.click(); document.body.removeChild(a);
    setTimeout(() => URL.revokeObjectURL(url), 10000);
  }
  const FILE_MAX = 4 * 1024 * 1024;
  async function importFile(el) {
    const file = el.files && el.files[0], g = document.getElementById('tm-g');
    if (!file) return;
    let text = null;
    if (file.size <= FILE_MAX) try { text = await file.text(); } catch (_) {}
    el.value = '';
    const s = text === null ? null : change(l => Terms.read(l, text, g ? g.value : ''));
    done(s ? addSaid(s) : s === null ? { text: t('tm.imp_bad'), bad: true } : said);
  }
  function clear() {
    const ok = box().clear();
    _list = null; _set = null; none();
    if (ok && _r2) { _r2.watch = null; report2State.filter = Query.without(report2State.filter, 'term'); }
    done(ok ? { text: t('tm.cleared') } : { text: t('tm.refused'), bad: true });
    _r2Refocus(null, '#tm-in');
  }

  return { load, of, names, known, any, mark, section, button, follow, rail, railMore, toTexts, groups, drawTexts, readTexts, stopTexts, textRows, textAll, lookMine,
    menu, run, keep, page, add, grow, ask, yes, drop, use, renameAsk, rename, showAll, save, importFile };
})();
if (typeof module !== 'undefined') module.exports = Watch;
