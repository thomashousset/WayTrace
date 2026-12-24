'use strict';
/* ===== CASE FILE =====
   What the reader decided of each finding: a state (to check, kept, set
   aside) and a note. It stays in this browser, one entry of its storage per
   domain, so a value set aside is still aside in the next scan of the site.
   Nothing of it is ever sent.

   The storage holds no value: a finding is known there by a fingerprint of
   its category and value. Only a note says what its author wrote in it.

     const c = CaseFile.open('acme.example', localStorage);
     c.set(category, value, { state: 'kept', note: '…' });   false: refused
     c.get(category, value);                                 { s, n, t } or null
     c.link([[a, b, 1]]);                                    two findings, by their
         fingerprints: 1 the reader says they are one (cards.js), -1 they are
         not, 0 forgets it
     c.links();                                              [[a, b, 1 or -1]]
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
    let e = {}, l = {};
    const read = () => {
      if (given) { e = _clean(given); l = _cleanLinks(given); return; }
      let o = null;
      try { o = JSON.parse(storage.getItem(key) || 'null'); } catch (_) {}
      e = _clean(o); l = _cleanLinks(o);
    };
    const data = () => (Object.keys(l).length ? { v: 1, e, l } : { v: 1, e });
    // false when the browser refuses (a private window, no room left): the
    // page says so rather than pretend.
    const write = () => {
      try {
        if (Object.keys(e).length || Object.keys(l).length) storage.setItem(key, JSON.stringify(data())); else storage.removeItem(key);
        return true;
      } catch (_) { return false; }
    };
    const put = (k, change) => {
      const x = { ...(e[k] || {}) };
      if (change.state !== undefined) { if (STATES.includes(change.state)) x.s = change.state; else delete x.s; }
      if (change.note !== undefined) { const n = String(change.note || '').slice(0, NOTE_MAX).trim(); if (n) x.n = n; else delete x.n; }
      if (!x.s && !x.n) { delete e[k]; return true; }
      if (!e[k] && Object.keys(e).length >= ENTRIES_MAX) return false;
      x.t = new Date().toISOString();
      e[k] = x;
      return true;
    };
    read();
    return {
      key, readOnly: !!given, reload: read,
      get: (category, value) => e[fingerprint(category, value)] || null,
      // Several at once: [{ category, value }], one change for all of them.
      set: (category, value, change) => setAll([{ category, value }], change),
      setAll: (list, change) => setAll(list, change),
      size: () => Object.keys(e).length,
      whole: () => Object.keys(e).length + Object.keys(l).length,      // with what was decided of the cards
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
      const before = JSON.stringify(l);
      for (const [a, b, x] of list) {
        const k = a < b ? a + '.' + b : b + '.' + a;
        if (a === b || !_PAIR.test(k)) continue;
        if (x === 1 || x === -1) l[k] = x; else delete l[k];
      }
      const ok = Object.keys(l).length <= LINKS_MAX && write();
      if (!ok) l = JSON.parse(before);
      return ok;
    }
    function setAll(list, change) {
      if (given) return false;
      const before = JSON.stringify(e);
      read();                          // another tab may have written since
      const ok = list.every(f => put(fingerprint(f.category, f.value), change)) && write();
      if (!ok) e = JSON.parse(before);
      return ok;
    }
  }

  /* ---- An export of the server, with the case file written in it ----
     The server knows nothing of it: the page downloads the export and adds
     the state and the note of each finding that has one. */
  const _FORMULA = /^[=+\-@\t\r\uff1d\uff0b\uff0d\uff20]/;
  const _cell = (v) => { let s = String(v == null ? '' : v); if (_FORMULA.test(s)) s = "'" + s; return /[",\r\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s; };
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
      // A cell the server neutralised is the value behind one apostrophe.
      const own = (v) => (v[0] === "'" && _FORMULA.test(v.slice(1)) ? v.slice(1) : v);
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

  return { open, annotate, fingerprint, rows, count: (o) => Object.keys(_clean(o)).length + Object.keys(_cleanLinks(o)).length, STATES, NOTE_MAX };
})();
if (typeof module !== 'undefined') module.exports = CaseFile;
