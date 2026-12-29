'use strict';
/* ===== HINTS =====
   What a report says of itself where somebody stops: what its states mean,
   what to type in its search field, which filter leaves nothing, what the page
   text search is for. Each one is text in its place, worked out from the
   report on screen; none opens by itself.

   Loaded before app.js, whose helpers are called once a report is shown. */
const Hints = (() => {
  /* ---- The states ---- */
  // The lines of the states of the rail, folded under one line that says
  // none is chosen, then what they mean, folded too. Each stays as it was
  // left from one report to the next; a state chosen opens the first.
  let open = false, listed = false;
  function states(lines) {
    const chosen = report2State.presence !== 'all';
    const line = (k) => `<dt><span class="glyph glyph-${R2_STATE[k].cls}" aria-hidden="true"></span>${esc(t(R2_STATE[k].label))}</dt><dd>${esc(t(R2_STATE[k].tip))}</dd>`;
    return `<details class="r2-rgroup r2-states"${listed || chosen ? ' open' : ''} ontoggle="Hints.keep(this.open, true)">`
      + `<summary class="r2-rfold" data-fk="states">${icon('chevron-right', 'ic-sm')}<span class="r2-rname">${esc(t('rp.st.title'))}</span>${chosen ? '' : `<span class="r2-c">${esc(t('rp.st.any'))}</span>`}</summary>`
      + lines
      + `<details class="r2-means"${open ? ' open' : ''} ontoggle="Hints.keep(this.open)"><summary data-fk="means">${esc(t('hint.states'))}</summary><dl>`
      + Object.keys(R2_STATE).filter(k => _r2.states.has(k)).map(line).join('') + `</dl></details></details>`;
  }
  // The lines of the states closed by hand over the one that held the stop
  // of Tab: the stop goes where the keyboard is, or to a line in sight.
  function keep(on, list) {
    if (!list) { open = !!on; return; }
    listed = !!on;
    const rail = document.getElementById('r2-rail');
    if (rail) _r2RailRove(rail);
  }
  // Over the list, once one is chosen.
  function state() {
    const p = report2State.presence;
    return p === 'all' || !R2_STATE[p] ? '' : `<p class="r2-ddesc">${esc(t(R2_STATE[p].label))}${LANG === 'fr' ? ' : ' : ': '}${esc(t(R2_STATE[p].tip))}</p>`;
  }

  /* ---- What to type ---- */
  const WORDS = {
    en: { leak: 'level:leak', gone: 'state:removed', host: 'host', id: 'id', first: 'new' },
    fr: { leak: 'niveau:fuite', gone: 'etat:retiree', host: 'hote', id: 'id', first: 'nouveau' },
  };
  const BUDGET = 150;            // ms, for all the counts of a menu or of a list
  const _top = (counts) => [...counts].sort((a, b) => b[1] - a[1] || (a[0] < b[0] ? -1 : 1)).map(x => x[0])[0];
  // Searches made from this report, each with what it means.
  function searches() {
    const w = WORDS[LANG === 'fr' ? 'fr' : 'en'], hosts = new Map(), years = new Map(), own = String((_r2.job && _r2.job.domain) || '').toLowerCase();
    const add = (m, k) => m.set(k, (m.get(k) || 0) + 1);
    for (const f of _r2.findings) {
      if (_r2RowTier(f) !== 'LEAK') continue;
      for (const h of _r2Read.hosts(f)) if (h && h !== own) add(hosts, h);
      if (/^\d{4}/.test(f.first_seen || '')) add(years, f.first_seen.slice(0, 4));
    }
    const host = _top(hosts), year = _top(years), id = _r2Crossings()[0], out = [];
    const give = (q, key, v) => out.push({ q, say: t(key).replace('{v}', () => v || '') });
    give(w.leak + ' ' + w.gone, 'hint.q.gone');
    if (id) give(Query.term(w.id, Pivots.named(id.key), true), 'hint.q.id');
    if (host) give(Query.term(w.host, host, true), 'hint.q.host', host);
    if (year) give(w.leak + ' ' + w.first + ':' + year, 'hint.q.year', year);
    return out;
  }
  function count(q) {
    const fits = Query.matcher(Query.parse(q, _r2Known()), _r2Read);
    return _r2.findings.reduce((k, f) => k + (fits(f) ? 1 : 0), 0);
  }
  let tried = { of: null, lang: '', list: [] };
  function examples() {
    const box = document.getElementById('r2-qtry');
    if (!box) return;
    // Counted once for a report: opening the menu again costs nothing.
    if (tried.of !== _r2.findings || tried.lang !== LANG) {
      const t0 = performance.now(), found = [];
      for (const x of searches()) {
        if (performance.now() - t0 > BUDGET) break;
        const n = count(x.q);
        if (n) found.push({ ...x, n });
      }
      tried = { of: _r2.findings, lang: LANG, list: found };
    }
    const list = tried.list;
    box.innerHTML = list.length ? `<h3>${esc(t('hint.try'))}</h3><table><tbody>` + list.map(x =>
      `<tr><td><button type="button" class="btn-link" onclick="Hints.run(${jsArg(x.q)})"><code>${esc(x.q)}</code></button></td><td>${esc(x.say)}</td><td class="t-num">${nfmt(x.n)}</td></tr>`).join('') + `</tbody></table>` : '';
  }
  function run(q) {
    const d = document.getElementById('r2-qmenu');
    if (d) d.open = false;
    report2AddQuery(q, true);
    // The item that had the focus went with the menu: on to the field, as
    // report2StartField does.
    document.getElementById('r2-filter')?.focus();
  }

  /* ---- A list with nothing in it ----
     The words searched in the text of the pages first: a name the extractor
     did not keep, or was not asked to, may stand there. Then each filter in
     force, with what the list would hold without it. */
  let offers = [];
  function _with(change) {
    const s = report2State, had = {}, q = _r2Q;
    for (const k of Object.keys(change)) had[k] = s[k];
    Object.assign(s, change);
    // The list being drawn is still the empty one: its matches are put back.
    try { return _r2List().rows.length; } finally { Object.assign(s, had); _r2Q = q; }
  }
  function loosen() {
    const s = report2State, on = _r2InForce(), t0 = performance.now(), tries = [];
    const words = _r2Query() ? Query.split(s.filter) : [];
    if (words.length > 1) words.forEach((raw, i) => tries.push({ said: raw, code: true, change: { filter: words.filter((_, k) => k !== i).join(' ') } }));
    else if (words.length) tries.push({ said: words[0], code: true, change: { filter: '' } });
    if (s.presence !== 'all') tries.push({ said: t(R2_STATE[s.presence].label), change: { presence: 'all' } });
    if (s.period) tries.push({ said: s.period.from === s.period.to ? String(s.period.from) : s.period.from + '–' + s.period.to, change: { period: null } });
    if (on.cat) tries.push({ said: catLabel(on.cat), change: { filterCat: null, openCat: '__all__' } });
    if (on.tier) tries.push({ said: _tierName(on.tier), change: { filterTier: null, tier: null } });
    if (on.pick) tries.push({ said: t('rp.tok.pick'), change: { pick: null } });
    offers = [];
    // One filter: the button beside clears it.
    for (const x of tries.length > 1 ? tries.slice(0, 8) : []) {
      if (performance.now() - t0 > BUDGET) break;
      const n = _with(x.change);
      if (n) offers.push({ ...x, n });
    }
    // The words of this query: _r2Q is of the last one counted, and outlives
    // a field emptied.
    if (words.length) _r2Matcher();
    const said = !IS_EXPORT && words.length && _r2Q.words.length ? _r2Q.words.join(' ') : '';
    const text = said ? `<li><button type="button" class="btn btn-sm" data-fk="loosen:text" onclick="report2SearchPages(${jsArg(said)})">${esc(t('hint.text_q').replace('{q}', () => said))}</button></li>` : '';
    // A word is said as a word, a field or an exclusion as it is written.
    const line = (x, i) => {
      const word = x.code && !/^-|^\/|^[\p{L}_][\p{L}\p{N}_.-]{1,40}:/u.test(x.said);
      const [a, b] = t(word ? 'hint.without_w' : 'hint.without').split('{f}');
      const said = x.code && !word ? `<code>${esc(x.said)}</code>` : esc(word ? x.said.replace(/^"(.*)"$/, '$1') : x.said);
      return `<li><button type="button" class="btn-link" data-fk="loosen:${i}" onclick="Hints.drop(${i})">${esc(a)}${said}${esc(b || '')}</button>${LANG === 'fr' ? ' :' : ':'} ${nfmt(x.n)}</li>`;
    };
    return text || offers.length ? `<ul class="r2-loosen">${text}${offers.map(line).join('')}</ul>` : '';
  }
  function drop(i) {
    const x = offers[i];
    if (!x) return;
    Object.assign(report2State, x.change, { rows: {} });
    report2Render();
    _r2SyncUrl(true);
    _r2Refocus(null, '#r2-main .r2-name');
  }

  /* ---- The text of the pages ---- */
  function pageText() {
    const m = (_r2.info && _r2.info.scanMeta) || {}, n = m.pages_indexed;
    return `<div class="ps-say"><p>${esc(n ? _plural(t('hint.text_n').replace('{n}', nfmt(n))) : t('hint.text'))}</p></div>`;
  }

  return { states, keep, state, searches, count, examples, run, loosen, drop, pageText };
})();
