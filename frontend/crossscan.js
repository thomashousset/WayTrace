'use strict';
/* ===== ACROSS SCANS =====
   A value of this report that the scan of another domain has too: an address,
   an account, a company number, the fingerprint of a password. The server
   says which (services/value_index.py) once the report is on screen; here is
   where it is shown: beside the value, in its detail, in the filters, in the
   search (scan:), in the groups. Nothing is shown when nothing is shared.
   And the search of a value in every scan, on the page that lists them.

   Loaded before app.js, whose state and helpers (_r2, report2State, t, esc,
   nfmt…) are read once a page is shown. An exported report has no server to
   ask and must not name the other domains to whoever it is given to: nothing
   is loaded there, and the search says why scan: finds nothing. */
const Crossscan = (() => {
  // What the server says became of a value, in the states of a report.
  const STATE = { present: 'live', in_last_capture: 'live', quiet: 'quiet', removed: 'removed', page_gone: 'page_gone', unread: 'unread' };
  const state = (presence) => STATE[presence] || 'gone';

  /* The answer of /elsewhere on the findings it is about. It names each by its
     category and its place in it: two findings may be written the same.
     -> { by: Map(finding -> { n, scans }), domains: [{ domain, values }] } */
  function read(answer, results, findings) {
    const own = new Map(), by = new Map();
    for (const f of findings) if (f.metadata) own.set(f.metadata, f);
    for (const v of (answer && answer.values) || []) {
      const items = (results || {})[v.category], f = Array.isArray(items) && own.get(items[v.at]);
      if (f && Array.isArray(v.scans) && v.scans.length) by.set(f, { n: v.domains || v.scans.length, scans: v.scans });
    }
    return { by, domains: by.size ? answer.domains || [] : [] };
  }
  // "2009-03 – 2014-06", or the one month.
  function period(s) {
    const a = String(s.first_seen || '').slice(0, 7), b = String(s.last_seen || '').slice(0, 7);
    return !a || a === b ? a || b : !b ? a : a + ' – ' + b;
  }
  /* Where the period of the value there stands against its period here, by
     the month: both at once, from when to when ('both'), in one month only
     ('month'), there after it was last seen here ('after'), there before it
     was first seen here ('before'). Of two periods that do not meet, the
     bound here: the one there is written beside it. Bounds only, never a
     move from one site to the other. null when one is missing: a scan saved
     before they were. -> [key, month, month] */
  function relation(f, s) {
    const month = (v) => { const m = String(v || '').slice(0, 7); return /^\d{4}-\d{2}$/.test(m) ? m : ''; };
    const a = month(f.first_seen), b = month(f.last_seen), c = month(s.first_seen), d = month(s.last_seen);
    if (!a || !b || !c || !d || a > b || c > d) return null;
    if (c > b) return ['after', b];
    if (d < a) return ['before', a];
    const from = a > c ? a : c, to = b < d ? b : d;
    return from === to ? ['month', from] : ['both', from, to];
  }
  const relationSay = (f, s) => { const r = relation(f, s); return r ? t('xs.rel.' + r[0]).replace('{a}', () => r[1]).replace('{b}', () => r[2] || '') : ''; };
  // The other report, opened on the value: its category and its place there.
  const link = (s) => `#/s/${encodeURIComponent(s.url_id)}?at=${encodeURIComponent(s.category + '.' + s.at)}`;

  /* ---- In a report ---- */
  // null until the server has answered, false where there is none to ask.
  const data = () => (IS_EXPORT ? false : (_r2 && _r2.across) || null);
  const of = (f) => { const d = data(); return (d && d.by.get(f)) || null; };
  const domains = (f) => { const x = of(f); return x ? x.scans.map(s => s.domain) : []; };
  // The domains the search field may be asked for.
  const known = () => { const d = data(); return d ? d.domains.map(x => x.domain) : d; };
  const any = () => !!(data() && data().by.size);

  // A scan that has just ended is on screen a moment before it is indexed, and
  // one saved by an earlier version may wait its turn: asked again, twice.
  const AGAIN = [2000, 12000];
  async function load(job, turn = 0) {
    if (IS_EXPORT || !job || !job.url_id || Demo.on(job)) return;
    const here = () => _r2.job === job;
    let d = null;
    try {
      const r = await fetch(API + '/api/s/' + encodeURIComponent(job.url_id) + '/elsewhere');
      if (r.ok) d = await r.json();
    } catch (_) {}
    if (!here()) return;
    if (!d || !d.available) {
      if (turn < AGAIN.length) setTimeout(() => { if (here()) load(job, turn + 1); }, AGAIN[turn]);
      return;
    }
    _r2.across = read(d, job.results, _r2.findings);
    // The fields and the matches worked out before the answer came.
    const asked = /(?:^|\s)-?scans?:/i.test(report2State.filter || '') || report2State.group === 'scan';
    if (!any() && !asked) return;
    _r2.known = null;
    _r2Q.text = null;
    report2Render();
    if (_r2.openIdx != null && document.body.classList.contains('fd-open')) renderFindingDrawer(_r2.findings[_r2.openIdx]);
  }

  // Beside the value: where else, or in how many places. Not under a heading
  // that already says it.
  function mark(f) {
    const x = report2State.group === 'scan' ? null : of(f);
    if (!x) return '';
    return ` <span class="r2-rev r2-across">${esc(x.n === 1 ? t('xs.mark1').replace('{d}', () => _r2Short(x.scans[0].domain, 48)) : t('xs.mark').replace('{n}', nfmt(x.n)))}</span>`;
  }

  // In the detail: a line per scan, its day, its period, its state, and the
  // filter that lists all this report and that scan have in common.
  const SHOWN = 12;
  function section(f, all) {
    const x = of(f);
    if (!x) return '';
    const list = all ? x.scans : x.scans.slice(0, SHOWN);
    const row = (s) => { const k = R2_STATE[state(s.presence)], piece = Query.term('scan', s.domain, true), say = t('xs.common').replace('{d}', () => s.domain), when = relationSay(f, s), day = _r2Day(s.completed_at);
      return `<tr><td><a href="${escAttr(link(s))}" title="${escAttr(t('xs.open').replace('{d}', () => s.domain))}">${esc(s.domain)}</a>${day ? `<span class="fd-why">${esc(t('scan of'))} ${esc(day)}</span>` : ''}`
        + `${s.imported ? `<span class="fd-why">${esc(t('arc.imported_l'))}</span>` : ''}${s.category !== f.category ? `<span class="fd-why">${esc(catLabel(s.category))}</span>` : ''}</td>`
        + `<td class="t-date">${esc(period(s) || '·')}${when ? `<span class="fd-why">${esc(when)}</span>` : ''}</td><td><span class="st-word is-${k.cls}"><span class="glyph glyph-${k.cls}" aria-hidden="true"></span>${esc(t(k.label))}</span></td>`
        + `<td><button type="button" class="btn-link" onclick="report2AddQuery(${jsArg(piece)}, true)" title="${escAttr(say)}" aria-label="${escAttr(say)}">${esc(t('pv.filter'))}</button></td></tr>`; };
    // Domain and filter on a line, period and state under them: a domain is
    // long, and cut in a narrow column it reads as another.
    return `<section><h3>${esc(t('xs.title'))}${x.n > 1 ? ` <span class="fd-n">${nfmt(x.n)}</span>` : ''}</h3>`
      + `<table class="fd-out fd-across"><thead><tr><th scope="col">${esc(t('tb.domain'))}</th><th scope="col">${esc(t('xs.seen'))}</th><th scope="col">${esc(t('tb.state'))}</th><th scope="col"><span class="sr-only">${esc(t('xs.common_h'))}</span></th></tr></thead><tbody>${list.map(row).join('')}</tbody></table>`
      + (list.length < x.scans.length ? `<button type="button" class="btn btn-sm" onclick="report2NearAll('xs')">${esc(t('fd.all').replace('{n}', nfmt(x.scans.length)))}</button>` : '')
      + (x.scans.length < x.n ? `<p class="fd-note">${esc(t('xs.more').replace('{n}', nfmt(x.n - x.scans.length)))}</p>` : '') + `</section>`;
  }

  // In the filters: any other scan, then each domain, with what is shared.
  const RAIL = 6;
  let railAll = false;
  function rail(kept) {
    if (!any()) return '';
    const n = new Map();
    let all = 0;
    for (const rows of kept.values()) for (const f of rows) { const l = domains(f); if (l.length) all += 1; for (const d of l) n.set(d, (n.get(d) || 0) + 1); }
    const has = (report2State.filter || '').trim().split(/\s+/), list = data().domains;
    const line = (piece, label, k, key) => { const on = has.includes(piece);
      return `<button type="button" class="r2-rlink${on ? ' on' : ''}${k ? '' : ' scrub-empty'}" data-fk="scan:${key}" aria-pressed="${on}" title="${escAttr(label)}" onclick="report2AddQuery(${jsArg(piece)})"><span class="r2-rname">${esc(label)}</span><span class="r2-c">${nfmt(k)}</span></button>`; };
    return `<div class="r2-rgroup r2-rscan" role="group" aria-label="${escAttr(t('xs.title'))}"><div class="r2-rgt">${esc(t('xs.title'))}</div>`
      + (list.length > 1 ? line('scan:*', t('xs.any'), all, 'any') : '')
      + (railAll ? list : list.slice(0, RAIL)).map((d, i) => line(Query.term('scan', d.domain, true), d.domain, n.get(d.domain) || 0, i)).join('')
      + (!railAll && list.length > RAIL ? `<button type="button" class="r2-rlink" data-fk="scan:more" onclick="Crossscan.railMore()"><span class="r2-rname">${esc(t('fd.all').replace('{n}', nfmt(list.length)))}</span></button>` : '')
      + `</div>`;
  }
  function railMore() { railAll = true; report2RenderRail(); _r2Refocus('scan:' + RAIL); }

  // The table gathered by the domain that has the value too.
  function groups(f) {
    const l = domains(f);
    return l.length ? l.map(d => ({ key: d, label: d, query: ['scan', d, true] })) : [{ key: '~', label: t('xs.none'), last: true }];
  }

  /* A report opened on one of its values (?at=emails.3): that value alone in
     the table, and its detail. The address then says so in the words of the
     search, except for a secret, which stays out of it: its category is
     opened instead. */
  const SECRET = new Set(['api_keys', 'assigned_secrets', 'url_credentials', 'jwt_tokens', 'html_comments', 'hidden_fields', 'connection_strings']);
  function openAt() {
    const m = /^([a-z0-9_]{1,40})\.(\d{1,6})$/.exec(report2State.at || '');
    report2State.at = null;
    if (!m || !_r2.job) return;
    const it = ((_r2.job.results || {})[m[1]] || [])[Number(m[2])], f = it && _r2.findings.find(x => x.metadata === it);
    if (!f || !_r2CatOk(f.category)) return;
    const v = String(f.value);
    if (SECRET.has(f.category) || v.length > 200 || /[\r\n]/.test(v)) report2State.openCat = f.category;
    else { report2State.filter = Query.term('val', v, true); report2State.filterCat = f.category; }
    report2Render();
    openFindingDrawer(f.id);
    document.querySelector(`#r2-main .r2-row[data-i="${Number(_r2.openIdx)}"]`)?.scrollIntoView({ block: 'nearest' });
    _r2SyncUrl(false);
  }

  /* ---- In every scan ----
     On the page of the scans, the field that filters them by domain also looks
     for its text among the values of all of them. What is typed goes in the
     body of the request: in an address it would stay in a log. */
  const LEAST = 3;
  let asked = { q: '', seq: 0, d: null, error: false };
  async function find(text) {
    const q = String(text || '').trim();
    asked = { q, seq: asked.seq + 1, d: null, error: false };
    if (q.length < LEAST) { draw(); return; }
    const mine = asked.seq;
    let d = null;
    try {
      const r = await fetch(API + '/api/search', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ q }) });
      if (r.ok) d = await r.json();
    } catch (_) {}
    if (mine !== asked.seq) return;
    asked.d = d;
    asked.error = !d;
    draw();
  }
  function draw() {
    const box = document.getElementById('ms-found');
    if (!box) return;
    box.innerHTML = html(asked.q, asked.d, asked.error);
    box.hidden = !box.innerHTML;
    document.getElementById('my-scans')?.classList.toggle('is-finding', !!(asked.d && asked.d.values.length));
  }
  function html(q, d, error) {
    if (q.length < LEAST || (!d && !error)) return '';
    const head = `<h2 class="sec-h">${esc(t('xs.found_h'))}</h2>`;
    if (error) return head + `<p class="hist-none" role="alert">${esc(t('xs.failed'))}</p>`;
    const plural = (k, n) => t(n === 1 || (LANG === 'fr' && n === 0) ? k + '1' : k).replace('{n}', nfmt(n));
    const notes = [d.truncated ? t('xs.truncated').replace('{n}', nfmt(d.count)) : '', d.waiting ? plural('xs.waiting', d.waiting) : '', d.cut ? plural('xs.cut', d.cut) : ''].filter(Boolean).map(s => `<p class="find-note">${esc(s)}</p>`).join('');
    if (!d.values.length) return head + `<p class="hist-none">${esc(plural('xs.nothing', d.searched).replace('{q}', () => _r2Short(q, 80)))}</p><p class="find-note">${esc(t('xs.what'))}</p>` + notes;
    const th = (k, cls) => `<th role="columnheader" scope="col" class="${cls}">${esc(t(k))}</th>`, words = q.split(/\s+/);
    // Two scans of a site are often of one day: the hour tells them apart.
    const hour = (at) => { const w = new Date(/Z$|[+-]\d\d:?\d\d$/.test(at) ? at : at + 'Z'); return isNaN(w) ? '' : w.toLocaleTimeString(LANG === 'fr' ? 'fr-FR' : 'en-GB', { hour: '2-digit', minute: '2-digit' }); };
    const row = (v, s, i) => { const k = R2_STATE[state(s.presence)], at = String(s.completed_at || '');
      return `<tr role="row" class="find-row${i ? ' is-again' : ''}"><td role="cell" class="c-val">${i ? `<span class="sr-only">${esc(v.value)}</span>` : `<code>${_r2MarkIn(v.value, words)}</code>`}</td>`
        + `<td role="cell" class="c-cat">${i && s.category === v.scans[i - 1].category ? '' : esc(catLabel(s.category))}</td>`
        + `<td role="cell" class="c-dom"><a class="row-link" href="${escAttr(link(s))}">${esc(s.domain)}</a>${s.imported ? ` (${esc(t('arc.imported_l'))})` : ''}</td><td role="cell" class="c-period">${esc(period(s))}</td>`
        + `<td role="cell" class="c-state"><span class="st-word is-${k.cls}"><span class="glyph glyph-${k.cls}" aria-hidden="true"></span>${esc(t(k.label))}</span></td>`
        + `<td role="cell" class="c-when"><span class="find-u">${esc(t('xs.scanned'))} </span>${esc(_r2Day(at))} <span class="hist-h">${esc(hour(at))}</span></td></tr>`; };
    return head + `<table role="table" class="tbl find-t"><thead role="rowgroup"><tr role="row">${th('tb.value', 'c-val')}${th('tb.cat', 'c-cat')}${th('tb.domain', 'c-dom')}${th('xs.seen', 'c-period')}${th('tb.state', 'c-state')}${th('tb.date', 'c-when')}</tr></thead>`
      + `<tbody role="rowgroup">${d.values.map(v => v.scans.map((s, i) => row(v, s, i)).join('')).join('')}</tbody></table>` + notes;
  }

  return { read, state, period, relation, link, load, of, domains, known, any, mark, section, rail, railMore, groups, openAt, find, html };
})();
if (typeof module !== 'undefined') module.exports = Crossscan;
