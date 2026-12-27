'use strict';
/* ===== CASE FILE =====
   What the reader decided of each finding: a state (to check, kept, set
   aside) and a note. It stays in this browser, one entry of its storage per
   domain, so a value set aside is still aside in the next scan of the site.
   Nothing of it is ever sent.

   The storage holds no value: a finding is known there by a fingerprint of
   its category and of the writing it is known by (known()). Only a note says
   what its author wrote in it.

     const c = CaseFile.open('acme.example', localStorage);
     c.set(category, value, { state: 'kept', note: '…' });   false: refused, and
         c.full() when the limit of entries or links is the cause
     c.get(category, value);                                 { s, n, t } or null
     c.link([[a, b, 1]]);                                    two findings, by their
         fingerprints: 1 the reader says they are one (cards.js), -1 they are
         not (b taken out of the card of a), 0 forgets it
     c.links();                                              [[a, b, 1 or -1]]
     c.lost(findings);                                       [{ s, n, t }] of none of them
     c.damaged();                                            what was stored could not be read
     CaseFile.annotate(text, 'csv', c, findings);            an export with it */
const CaseFile = (() => {
  const STATES = ['check', 'kept', 'aside'];
  const NOTE_MAX = 2000, ENTRIES_MAX = 5000, LINKS_MAX = 2000;

  // 53 bits (cyrb53), at once and without crypto.subtle, which an instance
  // opened over plain http does not have.
  function fingerprint(category, value) {
    const s = category + '\u0001' + value;
    let a = 0xdeadbeef, b = 0x41c6ce57;
    for (let i = 0; i < s.length; i++) { const c = s.charCodeAt(i); a = Math.imul(a ^ c, 2654435761); b = Math.imul(b ^ c, 1597334677); }
    a = Math.imul(a ^ (a >>> 16), 2246822507) ^ Math.imul(b ^ (b >>> 13), 3266489909);
    b = Math.imul(b ^ (b >>> 16), 2246822507) ^ Math.imul(a ^ (a >>> 13), 3266489909);
    return (4294967296 * (2097151 & b) + (a >>> 0)).toString(36);
  }
  /* The writing a value is known by from one scan to the next, which may read
     it otherwise: "DUPONT Jean", "02 98…" for "+33 2 98…", http for https.
     The rules of the server (scan_compare._known_by), the case of a path
     kept: short.example/3aBcD is not short.example/3abcd. */
  const ADDRESSES = new Set(['linked_documents', 'outgoing_links', 'iframe_sources', 'js_urls', 'rss_feeds', 'meta_info']);
  const fold = (s) => s.normalize('NFKD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
  function known(category, value) {
    const v = String(value);
    if (category === 'phones') {
      const d = v.replace(/\D/g, '');
      return d.length === 11 && d.startsWith('33') ? d : d.length === 13 && d.startsWith('0033') ? d.slice(2) : /^0[1-79]\d{8}$/.test(d) ? '33' + d.slice(1) : d || v;
    }
    if (category === 'persons') {
      // The family name first only when its capitals say so: "Martin Pierre" stays.
      let words = v.replace(/’/g, "'").split(/\s+/).filter(Boolean);
      const caps = words.map(w => { const x = /^d'/i.test(w) ? w.slice(2) : w; return w.length > 1 && x === x.toUpperCase() && x !== x.toLowerCase(); });
      const n = Math.max(caps.indexOf(false), 0);
      if (n && !caps.slice(n).some(Boolean)) words = words.slice(n).concat(words.slice(0, n));
      return fold(words.join(' '));
    }
    if (ADDRESSES.has(category)) {
      const cut = v.indexOf('://');
      if (cut < 1 || !/^[a-z0-9]+$/i.test(v.slice(0, cut))) return v;
      const rest = v.slice(cut + 3).split('#')[0], end = rest.search(/[/?]/), at = end < 0 ? rest.length : end;
      const host = rest.slice(0, at).toLowerCase().replace(/:(?:80|443)$/, '').replace(/^www\./, ''), path = rest.slice(at);
      return host + (path.startsWith('/') ? path : '/' + path);
    }
    return v;
  }
  // The fingerprints of a finding: that of the writing it is known by, then,
  // when it differs, that of its own writing, under which up to 3.2.1 kept it.
  function prints(category, value) {
    const v = String(value), k = known(category, v), a = fingerprint(category, k);
    return k === v ? [a] : [a, fingerprint(category, v)];
  }
  // Whatever was stored, only entries of the right shape are read.
  function _clean(o) {
    const out = {};
    if (o && o.v === 1 && o.e && typeof o.e === 'object') for (const [k, x] of Object.entries(o.e).slice(0, ENTRIES_MAX)) {
      if (!x || typeof x !== 'object' || !/^[a-z0-9]{1,12}$/.test(k)) continue;
      const y = {};
      if (STATES.includes(x.s)) y.s = x.s;
      if (typeof x.n === 'string' && x.n) y.n = x.n.slice(0, NOTE_MAX);
      if (y.s || y.n) { if (typeof x.t === 'string') y.t = x.t.slice(0, 30); out[k] = y; }
    }
    return out;
  }
  const _PAIR = /^([a-z0-9]{1,12})\.([a-z0-9]{1,12})$/;
  function _cleanLinks(o) {
    const out = {};
    if (o && o.v === 1 && o.l && typeof o.l === 'object') for (const [k, x] of Object.entries(o.l).slice(0, LINKS_MAX)) {
      if ((x === 1 || x === -1) && _PAIR.test(k)) out[k] = x;
    }
    return out;
  }

  /* given: the case file an exported report carries; it is then read only. */
  function open(domain, storage, given) {
    const key = 'wt_case:' + String(domain || '').toLowerCase();
    let e = {}, l = {}, damaged = '', full = false;
    const read = () => {
      if (given) { e = _clean(given); l = _cleanLinks(given); return; }
      let o = null, raw = null;
      try { raw = storage.getItem(key); o = JSON.parse(raw || 'null'); } catch (_) {}
      // Unreadable, or written by another version: kept as it is (write()).
      damaged = raw && !(o && o.v === 1) ? String(raw) : '';
      e = _clean(o); l = _cleanLinks(o);
    };
    const data = () => (Object.keys(l).length ? { v: 1, e, l } : { v: 1, e });
    // false when the browser refuses (a private window, no room left): the
    // page says so rather than pretend.
    const write = () => {
      try {
        // What could not be read is copied first, out of the keys of the case files.
        if (damaged) storage.setItem('wt_case_damaged:' + key.slice(8), damaged);
        if (Object.keys(e).length || Object.keys(l).length) storage.setItem(key, JSON.stringify(data())); else storage.removeItem(key);
        damaged = '';
        return true;
      } catch (_) { return false; }
    };
    // Under the fingerprint of the writing it is known by, what was kept under
    // that of its own writing included.
    const put = ([k, old], change) => {
      const was = e[k] || (old && e[old]), x = { ...(was || {}) };
      if (change.state !== undefined) { if (STATES.includes(change.state)) x.s = change.state; else delete x.s; }
      if (change.note !== undefined) { const n = String(change.note || '').slice(0, NOTE_MAX).trim(); if (n) x.n = n; else delete x.n; }
      if (old) delete e[old];
      if (!x.s && !x.n) { delete e[k]; return true; }
      if (!was && Object.keys(e).length >= ENTRIES_MAX) { full = true; return false; }
      x.t = new Date().toISOString();
      e[k] = x;
      return true;
    };
    read();
    return {
      key, readOnly: !!given, reload: read,
      get: (category, value) => { const [k, old] = prints(category, value); return e[k] || (old && e[old]) || null; },
      // Several at once: [{ category, value }], one change for all of them.
      set: (category, value, change) => setAll([{ category, value }], change),
      setAll: (list, change) => setAll(list, change),
      size: () => Object.keys(e).length,
      whole: () => Object.keys(e).length + Object.keys(l).length,      // with what was decided of the cards
      // What was decided of values none of these findings has: another scan,
      // or another writing of a value.
      lost: (findings) => { const mine = new Set(findings.flatMap(f => prints(f.category, f.value))); return Object.entries(e).filter(([k]) => !mine.has(k)).map(([, x]) => x); },
      damaged: () => !!damaged,
      full: () => full,
      data,
      links: () => Object.entries(l).map(([k, x]) => [...k.split('.'), x]),
      link,
      // What another case file holds (an archive that is opened): how many
      // entries and links were added, or false when the browser refused. What
      // is here stays.
      merge(other) {
        if (given) return false;
        read();
        const before = [e, l];
        e = { ...e }; l = { ...l };
        let n = 0;
        const add = (mine, theirs, max) => { let left = max - Object.keys(mine).length; for (const [k, x] of Object.entries(theirs)) if (left > 0 && !Object.hasOwn(mine, k)) { mine[k] = x; n++; left--; } };
        add(e, _clean(other), ENTRIES_MAX);
        add(l, _cleanLinks(other), LINKS_MAX);
        if (n && !write()) { [e, l] = before; return false; }
        return n;
      },
    };
    // All of them or none, as setAll.
    function link(list) {
      if (given) return false;
      read();
      full = false;
      const before = JSON.stringify(l);
      for (const [a, b, x] of list) {
        // Two kept apart stay in their order: the second was taken out of
        // the card of the first (cards.js), whichever is the older next time.
        const k = x === -1 || a < b ? a + '.' + b : b + '.' + a;
        if (a === b || !_PAIR.test(k)) continue;
        delete l[a + '.' + b]; delete l[b + '.' + a];
        if (x === 1 || x === -1) l[k] = x;
      }
      full = Object.keys(l).length > LINKS_MAX;
      const ok = !full && write();
      if (!ok) l = JSON.parse(before);
      return ok;
    }
    function setAll(list, change) {
      if (given) return false;
      const before = JSON.stringify(e);
      read();                          // another tab may have written since
      full = false;
      const ok = list.every(f => put(prints(f.category, f.value), change)) && write();
      if (!ok) e = JSON.parse(before);
      return ok;
    }
  }

  /* ---- An export of the server, with the case file written in it ----
     The server knows nothing of it: the page downloads the export and adds
     the state and the note of each finding that has one. */
  const _FORMULA = /^[=+\-@\t\r\uff1d\uff0b\uff0d\uff20]/, _SIGN = /^[=+\-@\uff1d\uff0b\uff0d\uff20]/, _SEP = /[;\t\n\r]/;
  /* A cell that a separator splits off: ";" for a spreadsheet in French, a
     tab, a line break once the quotes of the cell are lost. What it opens
     with gets the apostrophe of a formula too (_csv_safe in
     routers/public.py), and loses it again in splitBack. Read run by run,
     which no value can make slow. */
  const splitFormulas = (s) => s.replace(/[; \t\n\v\f\r]+/g, (run, at, all) => (_SEP.test(run) && _SIGN.test(all.charAt(at + run.length)) ? run + "'" : run));
  const splitBack = (s) => s.replace(/[; \t\n\v\f\r]+'?/g, (run, at, all) => (run.endsWith("'") && _SEP.test(run) && _SIGN.test(all.charAt(at + run.length)) ? run.slice(0, -1) : run));
  const _cell = (v) => { let s = splitFormulas(String(v == null ? '' : v)); if (_FORMULA.test(s)) s = "'" + s; return /[",\r\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s; };
  function rows(text) {                // a quoted cell may hold line breaks
    const out = [];
    let row = [], c = '', quoted = false;
    for (let i = 0; i < text.length; i++) {
      const ch = text[i];
      if (quoted) { if (ch !== '"') c += ch; else if (text[i + 1] === '"') { c += '"'; i++; } else quoted = false; }
      else if (ch === '"') quoted = true;
      else if (ch === ',') { row.push(c); c = ''; }
      else if (ch === '\n') { row.push(c.replace(/\r$/, '')); out.push(row); row = []; c = ''; }
      else c += ch;
    }
    if (c || row.length) { row.push(c); out.push(row); }
    return out;
  }
  function annotate(text, format, file, findings) {
    // The server ends a value that is cut with "…", which the page's has not.
    const of = (category, value) => file.get(category, value) || (value.endsWith('…') ? file.get(category, value.slice(0, -1)) : null);
    if (format === 'jsonl') {
      return text.split('\n').map(l => {
        if (!l) return l;
        const o = JSON.parse(l), x = o.record === 'finding' ? of(o.category, String(o.value)) : null;
        if (!x) return l;
        if (x.s) o.review = x.s;
        if (x.n) o.review_note = x.n;
        return JSON.stringify(o);
      }).join('\n');
    }
    if (format === 'json') {
      const o = JSON.parse(text);
      o.review = findings.map(f => [f, file.get(f.category, f.value)]).filter(p => p[1])
        .map(([f, x]) => ({ category: f.category, value: f.value, review: x.s || null, note: x.n || null, at: x.t || null }));
      return JSON.stringify(o, null, 2);
    }
    if (format === 'csv') {
      const [head, ...body] = rows(text);
      // A cell the server neutralised is the value behind its apostrophes.
      const own = (v) => splitBack(v[0] === "'" && _FORMULA.test(v.slice(1)) ? v.slice(1) : v);
      return [[...head, 'review', 'review_note'], ...body.map(r => { const x = of(r[0], own(r[1] || '')) || {}; return [...r, x.s || '', x.n || '']; })]
        .map(r => r.map(_cell).join(',')).join('\r\n') + '\r\n';
    }
    if (format === 'html') {
      const at = text.indexOf('<script>window.__WAYTRACE_PRELOAD__ = ');
      const data = JSON.stringify(file.data()).replace(/</g, '\\u003c').replace(/>/g, '\\u003e').replace(/&/g, '\\u0026').replace(/\u2028/g, '\\u2028').replace(/\u2029/g, '\\u2029');
      return at < 0 ? text : text.slice(0, at) + `<script>window.__WAYTRACE_CASE__ = ${data};</script>` + text.slice(at);
    }
    return text;
  }

  return { open, annotate, fingerprint, known, prints, rows, splitFormulas, count: (o) => Object.keys(_clean(o)).length + Object.keys(_cleanLinks(o)).length, STATES, NOTE_MAX, ENTRIES_MAX, LINKS_MAX };
})();
if (typeof module !== 'undefined') module.exports = CaseFile;
