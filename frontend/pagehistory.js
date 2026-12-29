'use strict';
/* ===== PAGE HISTORY =====
   What changed on a page from one capture to the next: the view "Page changes"
   of a report. Three screens in one, told by the address of the report:

     view=changes                    every page whose text changed, those
                                     whose address holds the words of the
                                     field of the bar (q=)
     view=changes&page=ADDRESS       the captures of one page, oldest first
     ...&va=CAPTURE&vb=CAPTURE       two of them side by side

   The server compares (backend/services/page_history.py); this asks, draws and
   moves from change to change. Every step is a link, so Back works and any
   screen can be sent. The text comes from archived pages: it is only ever
   written through esc(). An exported report has no server to ask and no tab
   for this view.

   Loaded before app.js, whose helpers (t, esc, nfmt, _r2...) are called once a
   report is shown. */
const PageHistory = (() => {
  const ID = /^\d{4,14}(-\d{1,3})?$/;
  const SORTS = ['most', 'page', 'when', 'removed', 'added', 'values', 'changes', 'captures'];
  const CONTEXT = 3;             // lines left open around a change
  const FINDINGS = 12;           // findings listed before "show all"
  const at = { page: '', a: '', b: '', sort: 'most', dir: 'desc', all: false };
  // What the server answered, for the report on screen only.
  let kept = { of: null, list: null, pages: new Map(), diffs: new Map() };
  let seq = 0, shown = '', stop = -1, opened = new Set(), allValues = new Set();

  /* ---- The address ---- */
  function read(p) {
    at.page = (p.get('page') || '').slice(0, 2100);
    at.a = ID.test(p.get('va') || '') ? p.get('va') : '';
    at.b = ID.test(p.get('vb') || '') ? p.get('vb') : '';
    if (!at.page || !at.a || !at.b) at.a = at.b = '';
    const s = /^(-?)([a-z]{4,8})$/.exec(p.get('cs') || '');
    at.sort = s && SORTS.includes(s[2]) ? s[2] : 'most';
    at.dir = s && !s[1] && at.sort !== 'most' ? 'asc' : 'desc';
    at.all = p.get('ca') === '1';
  }
  function write(p) {
    if (at.page) p.set('page', at.page);
    if (at.a && at.b) { p.set('va', at.a); p.set('vb', at.b); }
    if (at.sort !== 'most') p.set('cs', (at.dir === 'desc' ? '-' : '') + at.sort);
    if (at.all) p.set('ca', '1');
  }
  // The tab opens on the list, whatever page was read before.
  function toList() { at.page = at.a = at.b = ''; }
  function href(page, a, b) {
    const p = new URLSearchParams({ view: 'changes' });
    if (page) p.set('page', page);
    if (a && b) { p.set('va', a); p.set('vb', b); }
    return '#/s/' + encodeURIComponent(publicScanUrlId || '') + '?' + p.toString();
  }

  /* ---- Asking ---- */
  function _kept() {
    const id = _r2.job && _r2.job.url_id;
    if (kept.of !== id) kept = { of: id, list: null, pages: new Map(), diffs: new Map() };
    return kept;
  }
  async function _ask(path) {
    const r = await fetch(API + '/api/s/' + encodeURIComponent(_r2.job.url_id) + '/changes' + path);
    const d = await r.json().catch(() => null);
    if (r.ok && d) return d;
    // A link to a capture this scan did not read: the page is still shown.
    if (d && d.detail && d.detail.error === 'no_capture') return { refused: t('api.no_capture') };
    throw new Error(String(r.status));
  }
  const _pageKey = () => '/page?address=' + encodeURIComponent(at.page);
  const _diffKey = () => '/diff?address=' + encodeURIComponent(at.page) + '&from=' + at.a + '&to=' + at.b;

  // Draws what is known, asks for the rest, draws again.
  async function render() {
    const main = document.getElementById('r2-main');
    if (!main || !_r2.job) return;
    const mine = ++seq, k = _kept(), key = [at.page, at.a, at.b].join('|');
    if (shown !== key) { stop = -1; opened = new Set(); allValues = new Set(); }
    const moved = shown !== key && !!shown;
    shown = key;
    const draw = (failed) => {
      if (mine !== seq || report2State.view !== 'changes') return;
      const fk = _r2FocusKey();
      main.innerHTML = failed ? `<p class="ph-state" role="alert">${esc(t('ph.err'))}</p>` : at.page ? _pageHTML() : _listHTML();
      _r2Refocus(fk);
    };
    const needs = at.page ? [[k.pages, _pageKey()], ...(at.a ? [[k.diffs, _diffKey()]] : [])].filter(([m, q]) => !m.has(q)) : k.list ? [] : [[null, '']];
    draw();
    if (moved) _toTop();
    if (!needs.length) return;
    try {
      const got = await Promise.all(needs.map(([, q]) => _ask(q)));
      got.forEach((d, i) => { if (needs[i][0]) needs[i][0].set(needs[i][1], d); else k.list = d; });
      draw();
      // A scan about to end is asked again the next time.
      got.forEach((d, i) => { if (d.reason !== 'not_completed') return; if (needs[i][0]) needs[i][0].delete(needs[i][1]); else k.list = null; });
    } catch (_) { draw(true); }
  }
  // A long list was left for a short page: its heading comes back into view.
  function _toTop() {
    const box = document.getElementById('report2');
    if (box && box.getBoundingClientRect().top < 0) box.scrollIntoView({ block: 'start' });
  }

  /* ---- Words ---- */
  const _n = (key, n) => _plural(t(key).replace('{n}', nfmt(n)));
  const _say = (key, map) => Object.entries(map).reduce((s, [k, v]) => s.replace('{' + k + '}', () => v), t(key));
  // An address as the other tables write it: the site's own host steps back.
  function _addr(address) {
    const cut = address.indexOf('/'), host = cut > 0 ? address.slice(0, cut) : '';
    const own = _r2.job && host === _r2.job.domain;
    return `<span class="r2-val-text">${host ? `<span class="u-host${own ? ' is-own' : ''}">${esc(host)}</span>` : ''}${esc(address.slice(host.length))}</span>`;
  }
  // "3 lines removed, 4 added"
  function _counts(c) {
    const out = [];
    if (c.removed) out.push(_n('ph.removed', c.removed));
    if (c.added) out.push(_n(c.removed ? 'ph.added_too' : 'ph.added', c.added));
    return out.join(', ');
  }
  // What was set aside, reason by reason.
  function _aside(c) {
    const s = c.set_aside || {}, out = ['dates', 'counters', 'elsewhere', 'past_end'].filter(k => s[k]).map(k => _n('ph.aside.' + k, s[k]));
    if (s.order) out.push(t('ph.aside.order'));
    return out.join(', ');
  }
  function _capture(c, label) {
    if (!_safeHref(c.capture_url)) return esc(label || c.date);
    return `<a class="u-cap" href="${_safeHref(c.capture_url)}" target="_blank" rel="noopener noreferrer" title="${escAttr(Demo.say('ph.open'))}">${esc(label || c.date)}</a>`;
  }

  /* ---- Every page that changed ---- */
  // The largest change of a page, among those of the years chosen.
  function _best(page) {
    const p = report2State.period, y = (d) => Number(d.slice(0, 4));
    const steps = page.steps.filter(s => !p || (y(s.from_date) <= p.to && y(s.to_date) >= p.from));
    if (!steps.length) return null;
    const own = (s) => s.removed + s.added, all = (s) => own(s) + s.shared.removed + s.shared.added;
    const step = steps.reduce((x, s) => (own(s) > own(x) || (own(s) === own(x) && all(s) > all(x)) ? s : x));
    return { page, step, n: steps.filter(s => s.status === 'changed').length, real: steps.some(s => s.status === 'changed') };
  }
  const _by = {
    page: r => r.page.address, when: r => r.step.to_date, removed: r => r.step.removed, added: r => r.step.added,
    values: r => (r.step.values ? r.step.values.gone : -1), changes: r => r.n, captures: r => r.page.captures,
  };
  function _rows(d) {
    const words = Query.fold(_r2Words()).split(/\s+/).filter(Boolean), has = (r) => { const a = Query.fold(r.page.address); return words.every(w => a.includes(w)); };
    const rows = d.pages.map(_best).filter(r => r && (r.real || at.all) && has(r));
    if (_by[at.sort]) {
      const k = _by[at.sort], dir = at.dir === 'desc' ? -1 : 1;
      rows.sort((x, y) => { const a = k(x), b = k(y); return (a < b ? -1 : a > b ? 1 : 0) * dir; });
    } else rows.sort((x, y) => (y.step.removed + y.step.added) - (x.step.removed + x.step.added) || (y.step.shared.removed + y.step.shared.added) - (x.step.shared.removed + x.step.shared.added));
    return rows;
  }
  function sort(col) {
    if (!SORTS.includes(col)) return;
    if (at.sort === col) at.dir = at.dir === 'desc' ? 'asc' : 'desc';
    else { at.sort = col; at.dir = col === 'page' ? 'asc' : 'desc'; }
    _again();
  }
  function sortTo(v) { at.sort = SORTS.includes(v) ? v : 'most'; at.dir = v === 'page' ? 'asc' : 'desc'; _again(); }
  function setAll(on) { at.all = !!on; _again(); }
  function _again() { render(); _r2SyncUrl(true); }

  function _listHTML() {
    const d = kept.list;
    const head = (n) => `<section class="ph" aria-labelledby="ph-h"><div class="r2-dhead"><h2 class="r2-name" id="ph-h">${esc(t('ph.h'))}</h2><span class="r2-cnt">${n == null ? '' : nfmt(n)}</span></div>`;
    if (!d) return head() + `<p class="ph-state">${esc(t('ph.loading'))}</p></section>`;
    if (!d.available) return head() + `<p class="ph-state">${esc(t(d.reason === 'not_completed' ? 'ph.none.not_completed' : 'ph.none.no_text'))}</p></section>`;
    const c = d.counts, rows = _rows(d), p = report2State.period;
    const th = (col, label, cls, tip) => {
      const on = at.sort === col;
      return `<th scope="col" class="${cls || ''}"${tip ? ` title="${escAttr(tip)}"` : ''} aria-sort="${on ? (at.dir === 'desc' ? 'descending' : 'ascending') : 'none'}"><button type="button" class="th-sort" data-fk="phth:${col}" onclick="PageHistory.sort(${jsArg(col)})">${esc(label)}${icon('arrow-up', 'ic-sm')}</button></th>`;
    };
    const num = (n, sign, cls, label) => `<td class="t-num ${cls}"${n ? '' : ' data-zero'}><span class="ph-lbl">${esc(label)} </span>${n ? sign + nfmt(n) : '0'}</td>`;
    const row = ({ page, step, n }) => {
      const shared = step.shared.removed + step.shared.added;
      return `<tr class="ph-row"><td class="ph-c-page"><a href="${_safeHref(href(page.address, step.from, step.to))}">${_addr(page.address)}</a></td>`
        + `<td class="ph-c-when t-date">${esc(step.from_date)} → ${esc(step.to_date)}</td>`
        + num(step.removed, '−', 'ph-c-del', t('ph.c.removed')) + num(step.added, '+', 'ph-c-add', t('ph.c.added'))
        + num(shared, '', 'ph-c-shared', t('ph.c.shared'))
        + (step.values ? num(step.values.gone, '', 'ph-c-val', t('ph.c.values')) : '<td class="t-num ph-c-val" data-zero>·</td>')
        + num(n, '', 'ph-c-n', t('ph.c.changes'))
        + `<td class="t-num ph-c-caps"><span class="ph-lbl">${esc(t('ph.c.captures'))} </span>${nfmt(page.captures)}</td></tr>`;
    };
    // Where the rest of the pages went, so that the list is not taken for all
    // of them.
    const rest = [c.same && _n('ph.rest.same', c.same), c.once && _n('ph.rest.once', c.once), c.never && _n('ph.rest.never', c.never),
      c.not_compared && _n('ph.rest.not_compared', c.not_compared)].filter(Boolean).join(', ');
    const opt = (v) => `<option value="${v}"${at.sort === v ? ' selected' : ''}>${esc(t('ph.sort.' + v))}</option>`;
    return head(rows.length) + `<p class="r2-ddesc">${esc(t('ph.desc'))}</p>`
      + (d.lines ? '' : `<p class="u-note" role="note">${esc(t('ph.old'))}</p>`)
      + (d.partial ? `<p class="u-note" role="note">${esc(t('ph.partial'))}</p>` : '')
      + `<div class="u-row2 ph-tools">`
      + (c.set_aside ? `<label class="ph-tick"><input type="checkbox" data-fk="phall"${at.all ? ' checked' : ''} onchange="PageHistory.setAll(this.checked)"> <span>${esc(_n('ph.also', c.set_aside))}</span></label>` : '')
      + `<label class="u-sel u-sort">${esc(t('Sort'))}<select class="input" data-fk="phsort" onchange="PageHistory.sortTo(this.value)">${SORTS.map(opt).join('')}</select></label></div>`
      + (rows.length ? `<table class="dt ph-dt"><caption class="sr-only">${esc(t('ph.h'))}</caption><thead><tr>`
        + th('page', t('ph.c.page'), 'ph-c-page') + th('when', t('ph.c.when'), 'ph-c-when', t('ph.c.when_t')) + th('removed', t('ph.c.removed'), 't-right ph-c-del', t('ph.c.removed_t'))
        + th('added', t('ph.c.added'), 't-right ph-c-add', t('ph.c.added_t')) + `<th scope="col" class="t-right ph-c-shared" title="${escAttr(t('ph.c.shared_t'))}">${esc(t('ph.c.shared'))}</th>`
        + th('values', t('ph.c.values'), 't-right ph-c-val', t('ph.c.values_t')) + th('changes', t('ph.c.changes'), 't-right ph-c-n', t('ph.c.changes_t')) + th('captures', t('ph.c.captures'), 't-right ph-c-caps', t('ph.c.captures_t'))
        + `</tr></thead><tbody>${rows.map(row).join('')}</tbody></table>`
        : `<p class="ph-state">${esc(t(_r2Words() ? 'ph.none.words' : p ? 'ph.none.period' : 'ph.none.changed'))}</p>`)
      + (rest ? `<p class="u-note ph-rest">${esc(_say('ph.rest', { l: rest }))}${c.without_text ? ' ' + esc(_n('ph.rest.captures', c.without_text)) : ''}</p>` : '')
      + `</section>`;
  }

  /* ---- The captures of a page ---- */
  function _pageHTML() {
    const d = kept.pages.get(_pageKey());
    const back = `<p class="ph-back"><a href="${_safeHref(href())}">${icon('chevron-left', 'ic-sm')}${esc(t('ph.back'))}</a></p>`;
    const head = (name) => `<section class="ph" aria-labelledby="ph-h">${back}<div class="r2-dhead"><h2 class="r2-name ph-name" id="ph-h">${esc(name)}</h2></div>`;
    if (!d) return head(at.page) + `<p class="ph-state">${esc(t('ph.loading'))}</p></section>`;
    if (!d.available) return head(at.page) + `<p class="ph-state">${esc(t('ph.none.not_completed'))}</p></section>`;
    const caps = d.captures;
    if (!caps.length) return head(d.address) + `<p class="ph-state">${esc(t('ph.none.page'))}</p></section>`;
    return head(d.address) + `<p class="r2-ddesc">${_facts(d)}</p>`
      + (d.lines ? '' : `<p class="u-note" role="note">${esc(t('ph.old'))}</p>`)
      + (d.partial ? `<p class="u-note" role="note">${esc(t('ph.partial'))}</p>` : '')
      + (at.a ? _diffHTML(d) : '') + _capsHTML(d) + `</section>`;
  }
  function _facts(d) {
    const a = d.archive, out = [esc(_n('ph.f.read', d.captures.length))];
    if (a && a.captures > d.captures.length) out[0] = esc(_plural(_say('ph.f.of', { n: nfmt(d.captures.length), m: nfmt(a.captures) })));
    if (a && a.gone) {
      const say = _say(a.removed_by === 'redirect' ? 'ph.f.redirect' : 'ph.f.gone', { s: String(a.gone.status), d: '\u0001' });
      out.push(esc(say).replace('\u0001', () => _capture({ capture_url: a.gone.capture_url, date: a.gone.date })));
    } else if (a && a.last_ok) out.push(esc(_say('ph.f.last', { d: a.last_ok })));
    return out.join(' ');
  }
  // The runs of captures between two changes: one line each, opened on demand.
  function _capsHTML(d) {
    const out = [], p = report2State.period, year = (c) => Number(c.date.slice(0, 4));
    const caps = d.captures.filter(c => !p || (year(c) >= p.from && year(c) <= p.to));
    let run = [];
    const flush = () => { if (run.length) out.push(_runHTML(run)); run = []; };
    const host = new Map(d.captures.map(c => [c.id, (/^[a-z]+:\/\/([^/?#]+)/i.exec(c.url) || ['', ''])[1].toLowerCase().replace(/:(80|443)$/, '')]));
    caps.forEach((c) => {
      const s = c.change && c.change.status;
      if (s === 'changed' || s === 'set_aside' || s === 'first') { flush(); out.push(_capHTML(c, host)); } else run.push(c);
    });
    flush();
    return `<h3 class="ph-h3" id="ph-caps">${esc(t('ph.caps.h'))}</h3><p class="ph-note">${esc(Demo.say('ph.caps.d'))}</p>`
      + `<table class="dt ph-caps"><caption class="sr-only">${esc(t('ph.caps.h'))}</caption><thead><tr><th scope="col" class="ph-k-date">${esc(t('ph.k.date'))}</th><th scope="col" class="ph-k-text">${esc(t('ph.k.text'))}</th>`
      + `<th scope="col" class="ph-k-del">${esc(t('ph.c.removed'))}</th><th scope="col" class="ph-k-add">${esc(t('ph.c.added'))}</th><th scope="col" class="ph-k-val">${esc(t('ph.k.values'))}</th></tr></thead><tbody>${out.join('')}</tbody></table>`;
  }
  function _quotes(list, total, sign, cls) {
    if (!list || !list.length) return '';
    const more = total - list.length;
    return list.map(q => `<span class="ph-q ${cls}"><span class="ph-s" aria-hidden="true">${sign}</span>${esc(q)}</span>`).join('') + (more > 0 ? `<span class="ph-more">${esc(_n('ph.others', more))}</span>` : '');
  }
  function _capHTML(c, host) {
    const s = c.change, on = at.b === c.id && at.a === s.from;
    // The same address with www. or without it: said when it changes.
    const from = s.from ? host.get(s.from) : '', here = host.get(c.id);
    const other = from && from !== here ? `<span class="ph-sub">${esc(_say('ph.host', { h: here, g: from }))}</span>` : '';
    const say = s.status === 'first' ? esc(t('ph.t.first')) + (new Set(host.values()).size > 1 ? `<span class="ph-sub">${esc(here)}</span>` : '')
      : `<a href="${_safeHref(href(at.page, s.from, c.id))}"${on ? ' aria-current="true"' : ''}>${esc(s.status === 'changed' ? _counts(s) : _aside(s))}</a>`
        + (s.passed_over ? `<span class="ph-sub">${esc(_n('ph.passed', s.passed_over))}</span>` : '') + (s.status === 'set_aside' ? `<span class="ph-sub">${esc(t('ph.t.aside'))}</span>` : '') + other;
    const v = s.values;
    return `<tr class="ph-cap${on ? ' is-selected' : ''}"><td class="ph-k-date t-date">${_capture(c)}</td><td class="ph-k-text">${say}</td>`
      + `<td class="ph-k-del">${_quotes(s.gone, s.removed, '−', 'is-del')}</td><td class="ph-k-add">${_quotes(s.new, s.added, '+', 'is-add')}</td>`
      + `<td class="ph-k-val">${v && (v.gone || v.new) ? `<span class="ph-lbl">${esc(t('ph.k.values'))} </span>` + esc(_plural(_say('ph.values', { a: nfmt(v.gone), b: nfmt(v.new) }))) : ''}</td></tr>`;
  }
  function _runHTML(run) {
    const why = new Map();
    let same = 0;
    for (const c of run) if (c.text) same += 1; else why.set(c.why || 'not_recorded', (why.get(c.why || 'not_recorded') || 0) + 1);
    const said = (same ? [_n('ph.run.same', same)] : []).concat([...why].map(([k, n]) => _n('ph.run.' + k, n))).join('; ');
    const id = run[0].id, open = opened.has('r' + id), one = run.length === 1;
    const dates = one ? _capture(run[0]) : `${esc(run[0].date)} → ${esc(run[run.length - 1].date)}`;
    return `<tr class="ph-run"><td class="ph-k-date t-date">${dates}</td><td class="ph-k-text" colspan="4">${esc(said)}`
      + (one ? '' : ` <button type="button" class="btn-link" data-fk="phrun:${escAttr(id)}" aria-expanded="${open}" onclick="PageHistory.toggle(${jsArg('r' + id)})">${esc(t(open ? 'ph.run.hide' : 'ph.run.show'))}</button>`
        + (open ? `<span class="ph-dates">${run.map(c => `<span>${_capture(c)}${c.text ? '' : ` <span class="ph-sub">${esc(t('ph.why.' + (c.why || 'not_recorded')))}</span>`}</span>`).join('')}</span>` : '')) + `</td></tr>`;
  }
  // Something opened or closed in place, the scroll left where it is.
  function toggle(id) { if (opened.has(id)) opened.delete(id); else opened.add(id); _redraw(); }
  function showAll(id) { allValues.add(id); _redraw(); }
  function _redraw() {
    const main = document.getElementById('r2-main'), fk = _r2FocusKey();
    if (!main || !at.page) return;
    main.innerHTML = _pageHTML();
    _r2Refocus(fk, '#ph-diff .ph-lines');
    if (stop >= 0) _mark(false);
  }

  /* ---- Two captures side by side ---- */
  function choose(which, id) {
    if (!ID.test(id)) return;
    const d = kept.pages.get(_pageKey()), order = d ? d.captures.map(c => c.id) : [];
    if (which === 'a') at.a = id; else at.b = id;
    // Whichever was moved, the earlier one stays first.
    if (order.indexOf(at.a) > order.indexOf(at.b)) [at.a, at.b] = [at.b, at.a];
    _again();
  }
  function _select(which, d, id) {
    const seen = new Map();
    for (const c of d.captures) seen.set(c.date, (seen.get(c.date) || 0) + 1);
    const label = (c) => c.date + (seen.get(c.date) > 1 ? ` ${c.id.slice(8, 10)}:${c.id.slice(10, 12)}` : '') + (c.text ? '' : ', ' + t('ph.why.' + (c.why || 'not_recorded')));
    return `<label class="u-sel">${esc(t(which === 'a' ? 'ph.d.from' : 'ph.d.to'))}<select class="input" data-fk="phsel:${which}" onchange="PageHistory.choose(${jsArg(which)}, this.value)">`
      + d.captures.map(c => `<option value="${escAttr(c.id)}"${c.id === id ? ' selected' : ''}${c.text || c.id === id ? '' : ' disabled'}>${esc(label(c))}</option>`).join('') + `</select></label>`;
  }
  function _diffHTML(d) {
    const x = kept.diffs.get(_diffKey());
    const caps = new Map(d.captures.map(c => [c.id, c])), a = caps.get(at.a), b = caps.get(at.b);
    const open = (c) => (c && _safeHref(c.capture_url) ? `<a class="ph-open" href="${_safeHref(c.capture_url)}" target="_blank" rel="noopener noreferrer" title="${escAttr(Demo.say('ph.open'))}">${esc(t('ph.d.open'))}</a>` : '');
    const bar = `<div class="ph-bar"><span class="ph-pick">${_select('a', d, at.a)}${open(a)}</span><span class="ph-pick">${_select('b', d, at.b)}${open(b)}</span>`;
    const wrap = (html) => `<div class="ph-diff" id="ph-diff">${html}</div>`;
    if (!x) return wrap(bar + `</div><p class="ph-state">${esc(t('ph.loading'))}</p>`);
    if (x.refused) return wrap(bar + `</div><p class="u-note" role="note">${esc(x.refused)}</p>`);
    if (!x.available) {
      const which = [x.from, x.to].filter(c => !c.text).map(c => _say('ph.d.no_text', { d: c.date, w: t('ph.why.' + (c.why || 'not_recorded')) })).join(' ');
      return wrap(bar + `</div><p class="u-note" role="note">${esc(which)} ${esc(t('ph.d.nothing'))}</p>`);
    }
    const c = x.change, stops = _stops(x), aside = _aside(c);
    const nav = stops.length > 1 ? `<span class="ph-nav"><button type="button" class="btn btn-sm" data-fk="phprev" onclick="PageHistory.step(-1)" aria-label="${escAttr(t('ph.d.prev'))}">${esc(t('ph.d.prev_s'))}</button><span id="ph-at" class="t-num">${esc(_place(stops))}</span><button type="button" class="btn btn-sm" data-fk="phnext" onclick="PageHistory.step(1)" aria-label="${escAttr(t('ph.d.next'))}">${esc(t('ph.d.next_s'))}</button></span>` : '';
    const notes = [aside && _say('ph.d.aside', { l: aside }), (x.from.cut || x.to.cut) && t('ph.d.cut')].filter(Boolean);
    const title = c.status === 'same' ? t('ph.d.same') : c.status === 'changed' ? _counts(c) : t('ph.t.aside');
    return wrap(bar + nav + `</div><h3 class="ph-h3">${esc(title)}</h3>` + notes.map(n => `<p class="ph-note">${esc(n)}</p>`).join('')
      + `<div class="ph-two">${_linesHTML(x)}${_valuesHTML(x)}</div>`);
  }
  // The changes one goes through: the real ones, or all of them when every
  // one is set aside.
  function _stops(x) {
    const all = x.blocks.map((b, i) => ({ b, i })).filter(o => o.b.op === 'change'), real = all.filter(o => o.b.real);
    return (real.length ? real : all).map(o => o.i);
  }
  const _place = (stops) => (stop < 0 ? _n('ph.d.places', stops.length) : _say('ph.d.place', { i: nfmt(stop + 1), n: nfmt(stops.length) }));

  function _linesHTML(x) {
    const line = (r) => {
      const del = r.op === 'removed', aside = r.set_aside, tag = del ? 'del' : 'ins';
      const text = r.parts ? r.parts.map(([d, s]) => (d ? `<${tag}>${esc(CaseExport.visible(s))}</${tag}>` : esc(CaseExport.visible(s)))).join('') : esc(CaseExport.visible(r.text));
      return `<div class="ph-l ${aside ? 'is-aside' : del ? 'is-del' : 'is-add'}"><span class="ph-s" aria-hidden="true">${del ? '−' : '+'}</span><span class="sr-only">${esc(t(del ? 'ph.sr.removed' : 'ph.sr.added'))} </span>`
        + `<span class="ph-t">${text}</span>${aside ? `<span class="ph-why">${esc(t('ph.l.' + aside))}</span>` : ''}</div>`;
    };
    const plain = (s) => `<div class="ph-l"><span class="ph-s" aria-hidden="true"></span><span class="ph-t">${esc(s)}</span></div>`;
    const last = x.blocks.length - 1;
    const html = x.blocks.map((b, i) => {
      if (b.op === 'change') return `<div class="ph-ch${b.real ? '' : ' is-aside'}" id="ph-b${i}" tabindex="-1">${b.rows.map(line).join('')}</div>`;
      // Some lines before the next change and after the last one: the rest
      // is folded, and says how long it is.
      const head = i === 0 ? 0 : CONTEXT, tail = i === last ? 0 : CONTEXT, n = b.lines.length - head - tail;
      if (n < 4 || opened.has('b' + i)) return b.lines.map(plain).join('');
      return b.lines.slice(0, head).map(plain).join('')
        + `<button type="button" class="ph-fold" data-fk="phfold:${i}" onclick="PageHistory.toggle(${jsArg('b' + i)})">${esc(_n('ph.d.fold', n))}</button>`
        + (tail ? b.lines.slice(-tail).map(plain).join('') : '');
    }).join('');
    return `<div class="ph-lines" role="group" aria-label="${escAttr(t('ph.d.lines'))}">${html}</div>`;
  }

  // The findings one capture shows and the other does not, the most serious
  // first; each opens its detail.
  function _valuesHTML(x) {
    if (x.from.n == null || x.to.n == null || !Array.isArray(_r2.job.pages)) return `<div class="ph-vals"><p class="ph-note">${esc(t('ph.v.unknown'))}</p></div>`;
    const a = x.from.n, b = x.to.n, was = _r2OnPage().get(a) || [], is = _r2OnPage().get(b) || [];
    const before = new Set(was), after = new Set(is), on = (f) => _r2PagesOf(f);
    const gone = was.filter(f => !after.has(f)).map(f => ({ f, later: on(f)[on(f).length - 1].n > b }));
    const came = is.filter(f => !before.has(f)).map(f => ({ f, later: on(f)[0].n < a }));
    const list = (rows, key, other) => {
      if (!rows.length) return '';
      rows.sort((p, q) => _r2Rank(p.f) - _r2Rank(q.f) || p.f.category.localeCompare(q.f.category));
      const some = allValues.has(key) ? rows : rows.slice(0, FINDINGS);
      return `<h4 class="ph-h4">${esc(t(key))} <span class="fd-n">${nfmt(rows.length)}</span></h4><ul class="ph-fs">`
        + some.map(({ f, later }) => `<li><button type="button" class="ph-f" onclick="openFindingDrawer(${Number(f.id)})"><code>${esc(_r2Short(f.value, 90))}</code></button><span class="ph-sub">${esc(catLabel(f.category))}${later ? ', ' + esc(t(other)) : ''}</span></li>`).join('') + `</ul>`
        + (some.length < rows.length ? `<button type="button" class="btn btn-sm" onclick="PageHistory.showAll(${jsArg(key)})">${esc(t('fd.all').replace('{n}', nfmt(rows.length)))}</button>` : '');
    };
    const html = list(gone, 'ph.v.gone', 'ph.v.later') + list(came, 'ph.v.came', 'ph.v.before');
    return `<div class="ph-vals">${html || `<p class="ph-note">${esc(t('ph.v.none'))}</p>`}</div>`;
  }

  // To the next or the previous change, from the buttons and from j and k.
  function step(by) {
    const x = at.a && kept.diffs.get(_diffKey());
    if (!x || !x.available) return false;
    const stops = _stops(x);
    if (!stops.length) return false;
    stop = stop < 0 ? (by > 0 ? 0 : stops.length - 1) : Math.max(0, Math.min(stops.length - 1, stop + by));
    _mark(true);
    return true;
  }
  function _mark(go) {
    const x = kept.diffs.get(_diffKey()), stops = _stops(x), el = document.getElementById('ph-b' + stops[stop]);
    document.querySelectorAll('.ph-ch.is-at').forEach(e => e.classList.remove('is-at'));
    const place = document.getElementById('ph-at');
    if (place) place.textContent = _place(stops);
    if (!el) return;
    el.classList.add('is-at');
    if (!go) return;
    el.scrollIntoView({ block: 'center' });
    _r2Announce(_place(stops) + '. ' + x.blocks[stops[stop]].rows.slice(0, 4).map(r => t(r.op === 'removed' ? 'ph.sr.removed' : 'ph.sr.added') + ' ' + _r2Short(r.text, 120)).join('. '));
  }

  /* ---- From elsewhere in the report ---- */
  // The history of the page a finding was last seen on, opened on the change
  // that took it away when the scan has the proof of it.
  function ofFinding(f) {
    const table = _r2.job && _r2.job.pages, pages = _r2PagesOf(f);
    if (IS_EXPORT || !pages.length) return '';
    const last = pages[pages.length - 1], m = f.metadata || {};
    let a = '', b = '';
    if (m.presence === 'removed' && typeof m.proof === 'number' && Array.isArray(table) && table[m.proof - 1]) {
      const proof = _r2PageAt(m.proof), place = (u) => String(u).replace(/^https?:\/\/(www\.)?/i, '').replace(/^([^/?#]+):(80|443)(?=[/?#]|$)/, '$1').toLowerCase();
      const before = pages.filter(p => p.n < m.proof && place(p.url) === place(proof.url)).pop();
      if (before) { a = before.ts; b = proof.ts; }
    }
    const page = String(b ? _r2PageAt(m.proof).url : last.url);
    return { href: href(page, a, b), page, change: !!a };
  }
  function linkOf(f) {
    const l = ofFinding(f);
    if (!l) return '';
    return `<a href="${_safeHref(l.href)}" onclick="PageHistory.leave(event)">${esc(t(l.change ? 'ph.fd.change' : 'ph.fd.history'))}</a>`;
  }
  // The detail stays beside the comparison, unless it covers it. Over the
  // page of a phone, the link is followed once the step back that takes the
  // detail out of the history is over, or that step would undo it.
  function leave(ev) {
    if (!_fdDocked()) closeFindingDrawer();
    if (!_r2Layer.back) { _r2KeepY(); return; }
    const was = _r2Layer.after, to = ev.currentTarget.getAttribute('href');
    ev.preventDefault();
    _r2Layer.after = () => { if (was) was(); _r2KeepY(); location.hash = to; };
  }

  return { read, write, toList, href, render, sort, sortTo, setAll, choose, toggle, showAll, step, linkOf, ofFinding, leave };
})();
if (typeof module !== 'undefined') module.exports = PageHistory;
