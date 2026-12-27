'use strict';
/* ===== THE VIEW "CARDS" =====
   What cards.js brings together, on screen. Two screens in one, told by the
   address of the report:

     view=cards&ct=TYPE&cf=WORDS     the cards, or (ct=like) the pairs of names
                                     that look alike
     view=cards&card=FINGERPRINT     one card: what is on it and why, the names
                                     that look like its own, the cards it is
                                     linked to, its pages

   A card is named in the address by the fingerprint of a finding, never by
   its value. What the reader puts together or takes apart is kept in the case
   file (casefile.js), in this browser; an exported report shows it and does
   not change it. Everything comes from the report: nothing is asked of the
   server. The values are those of archived pages: only written through esc().

   Loaded before app.js, whose helpers (t, esc, nfmt, _r2...) are called once a
   report is shown. */
const CardView = (() => {
  const TYPES = ['', 'person', 'org', 'infra', 'like'];
  const SORTS = ['ids', 'name', 'first', 'last', 'captures', 'like'];
  const ROWS = 200, PART = 20, CHOICES = 8;      // cards drawn at once; lines of a card before "show all"; cards offered to be put together
  const at = { card: '', type: '', words: '', sort: 'ids', dir: 'desc' };
  let limit = ROWS, whole = new Set(), refused = false, words = '';

  /* ---- The address ---- */
  function read(p) {
    at.card = /^[a-z0-9]{1,12}$/.test(p.get('card') || '') ? p.get('card') : '';
    at.type = TYPES.includes(p.get('ct')) ? p.get('ct') : '';
    at.words = (p.get('cf') || '').slice(0, 200);
    const s = /^(-?)([a-z]{3,8})$/.exec(p.get('co') || '');
    at.sort = s && SORTS.includes(s[2]) ? s[2] : 'ids';
    at.dir = s && !s[1] && at.sort !== 'ids' ? 'asc' : 'desc';
    limit = ROWS; whole = new Set(); refused = false; words = '';
  }
  function write(p) {
    if (at.card) p.set('card', at.card);
    if (at.type) p.set('ct', at.type);
    if (at.words.trim()) p.set('cf', at.words.trim());
    if (at.sort !== 'ids') p.set('co', (at.dir === 'desc' ? '-' : '') + at.sort);
  }
  function toList() { at.card = ''; whole = new Set(); refused = false; words = ''; }

  /* ---- The cards of the report on screen ---- */
  // Its fingerprints in the case file; a decision is written under the first.
  const _prints = (i) => { const f = _r2.findings[i]; return f._fp || (f._fp = CaseFile.prints(f.category, f.value)); };
  const _print = (i) => _prints(i)[0];
  const _links = () => (_r2.case ? _r2.case.links() : []);
  function _cards() {
    const links = _links(), key = JSON.stringify(links);
    if (!_r2.cards || _r2.cards.key !== key) _r2.cards = Object.assign(Cards.build(_r2.findings, _r2Links(), { notes: _r2Notes, domain: _r2PivotCtx().domain, links, print: _print, prints: _prints }), { key });
    return _r2.cards;
  }
  // The card a fingerprint names: that of the finding, whatever it became the
  // anchor of since.
  function _open() {
    if (!at.card) return null;
    const r = _cards();
    for (const [i, c] of r.of) if (_prints(i).includes(at.card)) return c;
    return null;
  }
  const _f = (i) => _r2.findings[i];
  const _value = (i) => String(_f(i).value);
  const _editable = () => !!(_r2.case && !_r2.case.readOnly);

  /* ---- Words ---- */
  const _say = (key, map) => Object.entries(map || {}).reduce((s, [k, v]) => s.replace('{' + k + '}', () => v), t(key));
  const _n = (key, n) => _plural(t(key).replace('{n}', nfmt(n)));
  const _title = (c) => _r2Short(c.title, 90);
  const _name = (c) => `<button type="button" class="cd-name" onclick="CardView.open(${jsArg(_print(c.anchor))})">${esc(_title(c))}</button>`;
  // An account is said with the service it is on.
  function _kind(c) {
    const f = _f(c.anchor), m = f.metadata || {};
    if (c.kind === 'account' && f.category === 'emails') return t('cd.k.mail');
    if (c.kind === 'account' && (f.category === 'usernames' || f.category === 'server_paths')) return t('cd.k.login');
    if (c.kind !== 'account' && c.kind !== 'tag') return t('cd.k.' + c.kind);
    const on = f.category === 'github_repos' ? 'GitHub' : String(m.label || m.vendor || m.platform || m.processor || m.provider || m.network || m.type || '').replace(/_/g, ' ');
    return t('cd.k.' + c.kind) + (on ? ` (${_r2Short(on, 30)})` : '');
  }
  const _day = (ts) => (/^\d{8}/.test(ts) ? `${ts.slice(0, 4)}-${ts.slice(4, 6)}-${ts.slice(6, 8)}` : '');
  const _dated = () => Array.isArray(_r2.job && _r2.job.pages);
  function _capture(p) {
    const label = _day(p.ts) || t('rp.src.page');
    return _safeHref(p.href) ? `<a class="u-cap" href="${_safeHref(p.href)}" target="_blank" rel="noopener noreferrer" title="${escAttr(t('ph.open'))}">${esc(label)}</a>` : esc(label);
  }
  // The first and the last capture of a card, to the day when they are known.
  function _span(c) {
    const l = _dated() ? c.runs : [];
    const a = l.length && _r2.job.pages[l[0][0] - 1], b = l.length && _r2.job.pages[l[l.length - 1][1] - 1];
    return [(a && _day(String(a[0]))) || c.first, (b && _day(String(b[0]))) || c.last];
  }
  function _pagesOf(c) {
    if (c.pages) return c.pages;
    const by = new Map(), seen = new Set();
    for (const m of c.members.concat(c.leaves)) for (const p of _r2PagesOf(_f(m.i))) {
      const k = p.n || p.href;
      if (seen.has(k)) continue;
      seen.add(k);
      const a = String(p.url).replace(/^[a-z]+:\/\//i, '').replace(/^www\./i, '').replace(/^([^/?#]+):\d+/, '$1');
      const e = by.get(a) || { address: a, n: 0, first: p, last: p };
      by.set(a, e);
      e.n += 1;
      if (p.ts < e.first.ts) e.first = p;
      if (p.ts > e.last.ts) e.last = p;
    }
    return (c.pages = [...by.values()].sort((x, y) => y.n - x.n || (x.address < y.address ? -1 : 1)));
  }
  const _runsOf = (c) => c.own || (c.own = Cards.merge(c.members.map(m => Cards.runs((_f(m.i).metadata || {}).pages))));
  const _both = (a, b) => Cards.common(a, b);

  /* ---- The list ---- */
  function _inPeriod(c) {
    const p = report2State.period, a = _r2Month(c.first), b = _r2Month(c.last);
    return !p || (a != null && a <= p.to * 12 + 11 && (b == null ? a : b) >= p.from * 12);
  }
  const _text = (c) => c.text || (c.text = Query.fold([c.title, ...c.names, ...c.members.map(m => _value(m.i))].join('\n')));
  function _fits(c, said) { const w = Query.fold(said).split(/\s+/).filter(Boolean), s = w.length ? _text(c) : ''; return w.every(x => s.includes(x)); }
  const _by = {
    ids: c => c.members.length + c.leaves.length, name: c => Query.fold(c.title), first: c => _span(c)[0], last: c => _span(c)[1],
    captures: c => c.captures, like: c => c.like.length,
  };
  function _rows() {
    const k = _by[at.sort], dir = at.dir === 'desc' ? -1 : 1;
    const cards = _cards().list.filter(c => (!at.type || at.type === 'like' || c.type === at.type) && _inPeriod(c) && _fits(c, at.words));
    return cards.map(c => [k(c), c]).sort(([a, x], [b, y]) => (a < b ? -1 : a > b ? 1 : 0) * dir || y.captures - x.captures || x.id - y.id).map(x => x[1]);
  }
  // Each pair once, the ones seen together most often first.
  function _pairs() {
    const on = new Set(_rows()), out = [];
    for (const c of _cards().list) for (const k of c.like) if (c.id < k.card.id && (on.has(c) || on.has(k.card))) {
      // The one that has a name first.
      const [a, b] = c.kind !== 'person' && k.card.kind === 'person' ? [k.card, c] : [c, k.card];
      out.push({ a, b, k, n: Cards.count(_both(_runsOf(a), _runsOf(b))) });
    }
    return out.sort((x, y) => y.n - x.n || x.a.id - y.a.id);
  }
  function _periodHTML() {
    const p = report2State.period;
    return p ? `<span class="cd-years">${esc(p.from === p.to ? String(p.from) : p.from + '–' + p.to)} <button type="button" class="btn-link" data-fk="cdperiod" onclick="report2SetPeriod()">${esc(t('rp.period.reset'))}</button></span>` : '';
  }
  function _listHTML() {
    const all = _cards().list;
    const head = `<section class="cd" aria-labelledby="cd-h"><div class="r2-dhead"><h2 class="r2-name" id="cd-h">${esc(t('cd.h'))}</h2><span class="r2-cnt" id="cd-n"></span></div>`;
    if (!all.length) return head + `<p class="cd-state">${esc(t('cd.none'))}</p></section>`;
    const n = { '': all.length, like: all.reduce((k, c) => k + c.like.length, 0) / 2 };
    for (const c of all) n[c.type] = (n[c.type] || 0) + 1;
    const kinds = TYPES.filter(v => !v || n[v]).map(v => `<option value="${v}"${at.type === v ? ' selected' : ''}>${esc(t(v ? 'cd.t.' + v : 'cd.all'))} (${nfmt(n[v])})</option>`).join('');
    const sorts = SORTS.map(v => `<option value="${v}"${at.sort === v ? ' selected' : ''}>${esc(t('cd.sort.' + v))}</option>`).join('');
    return head + `<p class="r2-ddesc">${esc(t('cd.desc'))}</p><div class="u-row2 cd-tools">`
      + `<label class="u-sel">${esc(t('cd.show'))}<select class="input" data-fk="cdtype" onchange="CardView.setType(this.value)">${kinds}</select></label>`
      + `<label class="cd-find"><span class="sr-only">${esc(t('cd.find'))}</span><input class="input" type="search" data-fk="cdfind" autocomplete="off" autocapitalize="off" spellcheck="false" placeholder="${escAttr(t('cd.find_ph'))}" value="${escAttr(at.words)}" oninput="CardView.find(this.value)"></label>`
      + _periodHTML() + (at.type === 'like' ? '' : `<label class="u-sel u-sort">${esc(t('Sort'))}<select class="input" data-fk="cdsort" onchange="CardView.sortTo(this.value)">${sorts}</select></label>`)
      + `</div><div id="cd-list">${at.type === 'like' ? _pairsHTML() : _tableHTML()}</div></section>`;
  }
  const _more = (shown, total) => (shown < total ? `<p class="cd-more"><span>${esc(_r2MoreText(shown, total))}</span> <button type="button" class="btn btn-sm" data-fk="cdmore" onclick="CardView.more()">${esc(t('cd.next').replace('{n}', nfmt(Math.min(ROWS, total - shown))))}</button></p>` : '');
  let _total = 0;
  function _tableHTML() {
    const rows = _rows();
    _total = rows.length;
    if (!rows.length) return `<p class="cd-state">${esc(t('cd.none_f'))}</p>`;
    const th = (col, label, cls, tip) => {
      const on = at.sort === col;
      return `<th scope="col" class="${cls}"${tip ? ` title="${escAttr(tip)}"` : ''} aria-sort="${on ? (at.dir === 'desc' ? 'descending' : 'ascending') : 'none'}"><button type="button" class="th-sort" data-fk="cdth:${col}" onclick="CardView.sort(${jsArg(col)})">${esc(label)}${icon('arrow-up', 'ic-sm')}</button></th>`;
    };
    const plain = (label, cls) => `<th scope="col" class="${cls}">${esc(label)}</th>`;
    return `<table class="dt cd-dt cd-all"><caption class="sr-only">${esc(t('cd.h'))}</caption><thead><tr>`
      + th('name', t('cd.c.card'), 'cd-c-name') + plain(t('cd.c.kind'), 'cd-c-kind') + th('ids', t('cd.c.ids'), 'cd-c-ids') + th('first', t('cd.c.first'), 'cd-c-date') + th('last', t('cd.c.last'), 'cd-c-date')
      + plain(t('cd.c.pages'), 't-right cd-c-num') + th('captures', t('cd.c.captures'), 't-right cd-c-num') + th('like', t('cd.c.like'), 't-right cd-c-like', t('cd.c.like_t'))
      + `</tr></thead><tbody>${rows.slice(0, limit).map(_rowHTML).join('')}</tbody></table>` + _more(Math.min(limit, rows.length), rows.length);
  }
  function _rowHTML(c) {
    // What else is on it: the identifiers, then what cites one of them.
    const rest = c.members.map(m => m.i).concat(c.leaves.map(m => m.i)).filter(i => _value(i) !== c.title), some = rest.slice(0, 1), [a, b] = _span(c), lbl = (k) => `<span class="cd-lbl">${esc(t(k))} </span>`;
    return `<tr class="cd-row"><td class="cd-c-name">${_name(c)}</td><td class="cd-c-kind">${esc(_kind(c))}</td>`
      + `<td class="cd-c-ids"${rest.length ? '' : ' data-zero'}>${rest.length ? `<span class="cd-ids"><span>${nfmt(rest.length)}</span>${some.map(i => `<code>${esc(_r2Short(_value(i).replace(/\s+/g, ' '), 60))}</code>`).join('')}</span>` : '0'}</td>`
      + `<td class="t-date cd-c-date">${lbl('cd.c.first')}${esc(a)}</td><td class="t-date cd-c-date">${lbl('cd.c.last')}${esc(b)}</td>`
      + `<td class="t-num cd-c-num">${lbl('cd.c.pages')}${nfmt(_pagesOf(c).length)}</td><td class="t-num cd-c-num">${lbl('cd.c.captures')}${nfmt(_captures(c))}</td>`
      + `<td class="t-num cd-c-like"${c.like.length ? '' : ' data-zero'}>${lbl('cd.c.like')}${nfmt(c.like.length)}</td></tr>`;
  }
  const _captures = (c) => c.captures || _pagesOf(c).reduce((n, p) => n + p.n, 0);

  /* ---- Two names that look alike: the reader decides ---- */
  function _alike(k, both) {
    const others = k.others.length ? `<span class="cd-sub">${esc(_say('cd.l.others', { v: k.others.slice(0, 4).map(_title).join(', ') }))}</span>` : '';
    return `<td class="cd-c-how">${esc(_say('cd.l.' + k.why, { v: k.say }))}${others}</td><td class="t-num cd-c-num"><span class="cd-lbl">${esc(t('cd.l.both'))} </span>${_dated() ? nfmt(both) : '·'}</td>`;
  }
  function _decide(a, b) {
    if (!_editable()) return '';
    const x = _print(a.anchor), y = _print(b.anchor), said = { a: _title(a), b: _title(b) };
    return `<td class="cd-c-act"><button type="button" class="btn btn-sm" data-fk="cdu:${x}-${y}" onclick="CardView.unite(${jsArg(x)}, ${jsArg(y)})" aria-label="${escAttr(_say('cd.unite_t', said))}">${esc(t('cd.unite'))}</button>`
      + `<button type="button" class="btn btn-ghost btn-sm" data-fk="cdn:${x}-${y}" onclick="CardView.apart(${jsArg(x)}, ${jsArg(y)})" aria-label="${escAttr(_say('cd.not_t', said))}">${esc(t('cd.not'))}</button></td>`;
  }
  const _refusedHTML = () => (refused ? `<p class="u-note" role="alert">${esc(_caseRefusal())}</p>` : '');
  function _pairsHTML() {
    const rows = _pairs(), act = _editable();
    _total = rows.length;
    if (!rows.length) return _refusedHTML() + `<p class="cd-state">${esc(t('cd.none_l'))}</p>`;
    return _refusedHTML() + `<p class="cd-note">${esc(t('cd.l.d'))}${act ? ' ' + esc(t('cd.where')) : ''}</p><table class="dt cd-dt cd-pairs"><caption class="sr-only">${esc(t('cd.t.like'))}</caption><thead><tr>`
      + `<th scope="col" class="cd-c-name">${esc(t('cd.c.card'))}</th><th scope="col" class="cd-c-name">${esc(t('cd.l.card'))}</th><th scope="col" class="cd-c-how">${esc(t('cd.l.how'))}</th><th scope="col" class="t-right cd-c-num">${esc(t('cd.l.both'))}</th>${act ? `<th scope="col" class="cd-c-act">${esc(t('cd.m.act'))}</th>` : ''}</tr></thead><tbody>`
      + rows.slice(0, limit).map(({ a, b, k, n }) => `<tr class="cd-row"><td class="cd-c-name">${_name(a)}<span class="cd-sub">${esc(_kind(a))}</span></td><td class="cd-c-name">${_name(b)}<span class="cd-sub">${esc(_kind(b))}</span></td>${_alike(k, n)}${_decide(a, b)}</tr>`).join('')
      + `</tbody></table>` + _more(Math.min(limit, rows.length), rows.length);
  }

  /* ---- One card ---- */
  function _cardHTML() {
    const c = _open();
    const back = `<p class="cd-back"><button type="button" class="btn-link" data-fk="cdback" onclick="CardView.open('')">${icon('chevron-left', 'ic-sm')}${esc(t('cd.back'))}</button></p>`;
    const head = (name) => `<section class="cd" aria-labelledby="cd-h">${back}<div class="r2-dhead"><h2 class="r2-name cd-title" id="cd-h">${esc(name)}</h2></div>`;
    if (!c) return head(t('cd.h')) + `<p class="cd-state">${esc(t('cd.gone'))}</p></section>`;
    return head(c.title.length > 300 ? _r2Short(c.title, 300) : c.title) + `<p class="cd-facts">${esc(_facts(c))}</p>` + _refusedHTML()
      + _membersHTML(c) + _likeHTML(c) + _linkedHTML(c) + _apartHTML(c) + _pagesHTML(c) + _uniteHTML() + `</section>`;
  }
  function _facts(c) {
    const [a, b] = _span(c), k = _kind(c), out = [];
    out.push(!a ? _say('cd.f.undated', { k }) : !_dated() ? _say('cd.f.dated', { k, a, b }) : _plural(_say('cd.f.seen', { a, b, p: nfmt(_pagesOf(c).length), c: nfmt(_captures(c)) })).replace('{k}', () => k));
    if (c.jobs.length) out.push(_say('cd.f.job', { v: c.jobs.slice(0, 3).map(j => _r2Short(j, 80)).join(', ') }));
    if (c.kind === 'person' && c.addresses > 1) out.push(_say('cd.f.homonym', { n: nfmt(c.addresses) }));
    if (c.names.length > 1) out.push(_say('cd.f.names', { v: c.names.map(x => _r2Short(x, 60)).join(', ') }));
    for (const w of c.wide.slice(0, 3)) out.push(_say('cd.f.wide', { v: _r2Short(w.say, 80), n: nfmt(w.n) }));
    for (const w of c.many.slice(0, 2)) out.push(_say('cd.f.many', { v: _r2Short(w.say, 60), n: nfmt(w.n) }));
    return out.join(' ');
  }
  // The first lines of a list, and a button for the others.
  function _part(key, rows, draw) {
    const some = whole.has(key) ? rows : rows.slice(0, PART);
    return [some.map(draw).join(''), some.length < rows.length ? `<button type="button" class="btn btn-sm cd-rest" data-fk="cdall:${key}" onclick="CardView.showAll(${jsArg(key)})">${esc(t('fd.all').replace('{n}', nfmt(rows.length)))}</button>` : ''];
  }
  const _h3 = (key, n) => `<h3 class="cd-h3">${esc(t(key))}${n ? ` <span class="fd-n">${nfmt(n)}</span>` : ''}</h3>`;
  const _th = (key, cls) => `<th scope="col" class="${cls}">${esc(t(key))}</th>`;
  // Up to 3.0, a scan counted the occurrences of a value, not its captures (_r2OccWord in app.js).
  const _capturesKey = () => { const j = _r2.job, m = (j && j.meta) || {}; return j && !Array.isArray(j.pages) && !m.last_read ? 'rp.col.occs' : 'cd.c.captures'; };

  function _why(c, m) {
    if (!m.how) return `<span class="cd-how">${esc(t('cd.m.anchor'))}</span>`;
    let say = _say('cd.w.' + m.why, { v: _r2Short(m.say || '', 80), n: _r2Short(_value(m.from), 60) });
    // A page said it: the first capture that shows the two, to go and read it.
    let both = '';
    if (m.how === 'declared' && _dated()) {
      const l = _both(Cards.runs((_f(m.i).metadata || {}).pages), Cards.runs((_f(m.from).metadata || {}).pages)), n = Cards.count(l);
      both = `<span class="cd-sub">${n ? _capture(_r2PageAt(l[0][0])) + ', ' : ''}${esc(n ? _n('cd.both', n) : t('cd.both_none'))}</span>`;
    }
    const also = _cards().on(m.i).filter(x => x !== c);
    return `<span class="cd-how">${esc(t('cd.how.' + m.how))}</span>${esc(t('cd.colon'))}${esc(say)}${both}`
      + (also.length ? `<span class="cd-sub">${esc(t('cd.also'))}${also.slice(0, 4).map(_name).join(', ')}${also.length > 4 ? ' ' + esc(_n('cd.more', also.length - 4)) : ''}</span>` : '');
  }
  function _membersHTML(c) {
    const act = _editable(), rows = c.members.concat(c.leaves);
    const [html, rest] = _part('m', rows, (m) => {
      const f = _f(m.i), pages = _r2PagesOf(f), v = _r2Short(_value(m.i), 200), a = pages[0], b = pages[pages.length - 1];
      const cap = (p, month) => (p && _dated() ? _capture(p) : esc(month || ''));
      return `<tr class="cd-row"><td class="cd-m-val"><button type="button" class="cd-f" data-fk="cdf:${Number(m.i)}" onclick="openFindingDrawer(${Number(f.id)})"><code>${esc(v)}</code></button><span class="cd-sub">${esc(catLabel(f.category))}</span></td>`
        + `<td class="cd-m-why">${_why(c, m)}</td><td class="t-date cd-c-date"><span class="cd-lbl">${esc(t('cd.c.first'))} </span>${cap(a, f.first_seen)}</td><td class="t-date cd-c-date"><span class="cd-lbl">${esc(t('cd.c.last'))} </span>${cap(b, f.last_seen)}</td>`
        + `<td class="t-num cd-c-num"><span class="cd-lbl">${esc(t(_capturesKey()))} </span>${nfmt(_r2Captures(f))}</td>`
        + (act ? `<td class="cd-c-act">${m.i === c.anchor ? '' : `<button type="button" class="btn btn-ghost btn-sm" data-fk="cds:${Number(m.i)}" onclick="CardView.takeOut(${Number(m.i)})" aria-label="${escAttr(_say('cd.sep_t', { v: _r2Short(v, 60) }))}">${esc(t('cd.sep'))}</button>`}</td>` : '') + `</tr>`;
    });
    return _h3('cd.m.h', rows.length) + `<table class="dt cd-dt cd-mem"><caption class="sr-only">${esc(t('cd.m.h'))}</caption><thead><tr>${_th('cd.m.value', 'cd-m-val')}${_th('cd.m.why', 'cd-m-why')}${_th('cd.c.first', 'cd-c-date')}${_th('cd.c.last', 'cd-c-date')}${_th(_capturesKey(), 't-right cd-c-num')}${act ? _th('cd.m.act', 'cd-c-act') : ''}</tr></thead><tbody>${html}</tbody></table>` + rest;
  }
  function _likeHTML(c) {
    if (!c.like.length) return '';
    const act = _editable();
    const [html, rest] = _part('l', c.like, k => `<tr class="cd-row"><td class="cd-c-name">${_name(k.card)}<span class="cd-sub">${esc(_kind(k.card))}</span></td>${_alike(k, Cards.count(_both(_runsOf(c), _runsOf(k.card))))}${_decide(c, k.card)}</tr>`);
    return _h3('cd.l.h', c.like.length) + `<p class="cd-note">${esc(t('cd.l.d'))}</p><table class="dt cd-dt cd-pairs"><caption class="sr-only">${esc(t('cd.l.h'))}</caption><thead><tr>${_th('cd.l.card', 'cd-c-name')}${_th('cd.l.how', 'cd-c-how')}${_th('cd.l.both', 't-right cd-c-num')}${act ? _th('cd.m.act', 'cd-c-act') : ''}</tr></thead><tbody>${html}</tbody></table>` + rest;
  }
  function _linkedHTML(c) {
    if (!c.links.length) return '';
    const why = (k) => _say(['org', 'several', 'mailbox', 'site', 'at'].includes(k.why) ? 'cd.r.' + k.why : 'cd.r.other', { v: _r2Short(k.say || '', 100) });
    const [html, rest] = _part('r', c.links, k => `<tr class="cd-row"><td class="cd-c-name">${_name(k.card)}<span class="cd-sub">${esc(_kind(k.card))}</span></td><td class="cd-c-how"><span class="cd-how">${esc(t('cd.how.' + k.how))}</span>${esc(t('cd.colon'))}${esc(why(k))}</td></tr>`);
    return _h3('cd.r.h', c.links.length) + `<p class="cd-note">${esc(t('cd.r.d'))}</p><table class="dt cd-dt cd-rel"><caption class="sr-only">${esc(t('cd.r.h'))}</caption><thead><tr>${_th('cd.l.card', 'cd-c-name')}${_th('cd.r.how', 'cd-c-how')}</tr></thead><tbody>${html}</tbody></table>` + rest;
  }
  function _apartHTML(c) {
    if (!c.apart.length) return '';
    const act = _editable();
    return _h3('cd.a.h', c.apart.length) + `<ul class="cd-apart">` + c.apart.map(({ i, from }) => `<li><button type="button" class="cd-f" onclick="openFindingDrawer(${Number(_f(i).id)})"><code>${esc(_r2Short(_value(i), 120))}</code></button> <span class="cd-sub">${esc(catLabel(_f(i).category))}</span>`
      + (act ? ` <button type="button" class="btn-link" data-fk="cda:${Number(i)}" onclick="CardView.undo(${Number(from)}, ${Number(i)})" aria-label="${escAttr(_say('cd.a.undo_t', { v: _r2Short(_value(i), 60) }))}">${esc(t('cd.a.undo'))}</button>` : '') + `</li>`).join('') + `</ul>`;
  }
  function _pagesHTML(c) {
    const pages = _pagesOf(c);
    if (!pages.length) return '';
    const own = _r2.job && _r2.job.domain;
    const [html, rest] = _part('p', pages, p => {
      const cut = p.address.search(/[/?#]/), host = cut > 0 ? p.address.slice(0, cut) : '';
      const name = `${host ? `<span class="u-host${host === own ? ' is-own' : ''}">${esc(host)}</span>` : ''}${esc(p.address.slice(host.length))}`;
      return `<tr class="cd-row"><td class="cd-p-page">${IS_EXPORT || !_dated() ? name : `<a href="${_safeHref(PageHistory.href(p.address))}" title="${escAttr(t('ph.u_t'))}">${name}</a>`}</td>`
        + `<td class="t-date cd-c-date"><span class="cd-lbl">${esc(t('cd.c.first'))} </span>${_capture(p.first)}</td><td class="t-date cd-c-date"><span class="cd-lbl">${esc(t('cd.c.last'))} </span>${_capture(p.last)}</td><td class="t-num cd-c-num"><span class="cd-lbl">${esc(t('cd.c.captures'))} </span>${nfmt(p.n)}</td></tr>`;
    });
    return _h3('cd.p.h', pages.length) + `<p class="cd-note">${esc(t(_dated() ? 'cd.p.d' : 'cd.p.old'))}</p><table class="dt cd-dt cd-pg"><caption class="sr-only">${esc(t('cd.p.h'))}</caption><thead><tr>${_th('cd.p.page', 'cd-p-page')}${_th('cd.c.first', 'cd-c-date')}${_th('cd.c.last', 'cd-c-date')}${_th('cd.c.captures', 't-right cd-c-num')}</tr></thead><tbody>${html}</tbody></table>` + rest;
  }
  // Any other card, by its name: the reader may know what no page says.
  function _uniteHTML() {
    if (!_editable()) return `<p class="cd-note cd-where">${esc(t('cf.given'))}</p>`;
    return _h3('cd.u.h') + `<div class="cd-unite"><label class="cd-note" for="cd-u">${esc(t('cd.u.l'))}</label><input class="input" id="cd-u" type="search" autocomplete="off" autocapitalize="off" spellcheck="false" value="${escAttr(words)}" oninput="CardView.offer(this.value)"><div id="cd-offer" aria-live="polite">${_offerHTML()}</div></div>`
      + `<p class="cd-note cd-where">${esc(t('cd.where'))}</p>`;
  }
  function _offerHTML() {
    const c = _open();
    if (!c || words.trim().length < 2) return '';
    const list = _cards().list.filter(x => x !== c && _fits(x, words)), a = _print(c.anchor);
    if (!list.length) return `<p class="cd-note">${esc(t('cd.u.none'))}</p>`;
    return `<ul class="cd-offers">` + list.slice(0, CHOICES).map(x => `<li><span>${esc(_title(x))} <span class="cd-sub">${esc(_kind(x))}</span></span> <button type="button" class="btn btn-sm" onclick="CardView.unite(${jsArg(a)}, ${jsArg(_print(x.anchor))})" aria-label="${escAttr(_say('cd.unite_t', { a: _title(c), b: _title(x) }))}">${esc(t('cd.unite'))}</button></li>`).join('') + `</ul>`
      + (list.length > CHOICES ? `<p class="cd-note">${esc(_n('cd.more', list.length - CHOICES))}</p>` : '');
  }

  /* ---- Drawing and moving ---- */
  function render() {
    const main = document.getElementById('r2-main');
    if (!main || !_r2.job) return;
    const fk = _r2FocusKey();
    main.innerHTML = at.card ? _cardHTML() : _listHTML();
    _counted();
    _r2Refocus(fk);
  }
  function _counted() { const n = document.getElementById('cd-n'); if (n) n.textContent = nfmt(_total); }
  // The list alone: the field that is being typed in stays as it is.
  function _again() {
    const box = document.getElementById('cd-list'), fk = _r2FocusKey();
    if (!box) return;
    box.innerHTML = at.type === 'like' ? _pairsHTML() : _tableHTML();
    _counted();
    _r2Refocus(fk);
  }
  function open(print) {
    toList();
    at.card = /^[a-z0-9]{1,12}$/.test(print) ? print : '';
    report2State.view = 'cards';
    report2Render();
    _r2SyncUrl(true);
    const box = document.getElementById('report2');
    if (box && box.getBoundingClientRect().top < 0) box.scrollIntoView({ block: 'start' });
    _r2Refocus(null, '#cd-h');
  }
  function setType(v) { at.type = TYPES.includes(v) ? v : ''; limit = ROWS; render(); _r2SyncUrl(true); }
  function sortTo(v) { at.sort = SORTS.includes(v) ? v : 'ids'; at.dir = v === 'name' || v === 'first' ? 'asc' : 'desc'; render(); _r2SyncUrl(true); }
  function sort(col) { if (at.sort === col) { at.dir = at.dir === 'desc' ? 'asc' : 'desc'; render(); _r2SyncUrl(true); } else sortTo(col); }
  let _timer = null;
  function find(v) {
    at.words = String(v).slice(0, 200); limit = ROWS;
    clearTimeout(_timer);
    _timer = setTimeout(() => { if (at.card || report2State.view !== 'cards') return; _again(); _r2SyncUrl(false); _r2Announce(`${t('cd.h')}: ${nfmt(_total)}`); }, 200);
  }
  function more() {
    const from = limit;
    limit += ROWS;
    _again();
    const row = document.querySelectorAll('#cd-list .cd-row')[from];
    if (row) _r2Refocus(null, row.querySelector('button'));
  }
  function showAll(key) { whole.add(key); render(); _r2Refocus(null, '#cd-h'); }
  function offer(v) { words = String(v).slice(0, 200); const box = document.getElementById('cd-offer'); if (box) box.innerHTML = _offerHTML(); }

  /* ---- What the reader decides ---- */
  function _keep(changes, said) {
    if (!_editable()) return;
    refused = !_r2.case.link(changes);
    if (!refused) words = '';
    render();
    _caseExportLine();
    if (!refused) _r2Announce(said);
    // The button pressed went with its line.
    _r2Refocus(null, '#cd-h');
  }
  function _pair(a, b) {
    const r = _cards(), at_ = (p) => { for (const [i, c] of r.of) if (_print(i) === p) return c; return null; };
    return [at_(a), at_(b)];
  }
  function unite(a, b) {
    const [x, y] = _pair(a, b);
    if (x && y && x !== y) _keep(Cards.unite(x, y, _links(), _prints), _say('cd.said.unite', { a: _title(x), b: _title(y) }));
  }
  function apart(a, b) {
    const [x, y] = _pair(a, b);
    if (x && y && x !== y) _keep([[a, b, -1]], _say('cd.said.apart', { a: _title(x), b: _title(y) }));
  }
  function takeOut(i) {
    const c = _open();
    if (c && c.anchor !== i && _f(i)) _keep(Cards.separate(c, i, _links(), _prints), _say('cd.said.apart', { a: _title(c), b: _r2Short(_value(i), 60) }));
  }
  // Under whichever fingerprints of the two it was decided.
  function undo(from, i) { if (_f(from) && _f(i)) _keep(_prints(from).flatMap(a => _prints(i).map(b => [a, b, 0])), t('cd.said.undo')); }

  /* ---- From the detail of a finding ---- */
  function linkOf(f) {
    const on = _cards().on(_r2.idx.get(f));
    return on.slice(0, 6).map(c => `<button type="button" class="btn-link cd-of" onclick="CardView.openFrom(${jsArg(_print(c.anchor))})">${esc(_r2Short(c.title, 60))}</button>`).join('') + (on.length > 6 ? ` ${esc(_n('cd.more', on.length - 6))}` : '');
  }
  function openFrom(print) { if (!_fdDocked()) closeFindingDrawer(); open(print); }

  return { read, write, toList, render, open, openFrom, setType, sort, sortTo, find, more, showAll, offer, unite, apart, takeOut, undo, linkOf };
})();
if (typeof module !== 'undefined') module.exports = CardView;
