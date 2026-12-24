'use strict';
/* ===== QUERY =====
   The language of the report's search field. A plain word is looked for in a
   value and in everything the extractor noted beside it; the rest narrows.

     staging                    contains "staging"
     "john doe"                 contains the phrase
     -gmail                     does not contain it
     /adm(in|inistration)/      matches the regular expression, case ignored
     cat:email,phone            in one of these categories (key or name)
     state:removed              etat:retiree
     level:leak                 niveau:fuite
     host:intranet              seen on a page of that host        hote:
     page:/contact              seen on a page whose address has it
     before:2012 after:2012-06  first seen before, last seen after avant: apres:
     in:2012  new:2012          on record that year, first seen    en: nouveau:
     captures:>10               on more than ten captures
     with:"jane doe"            seen on a capture that shows it too   avec:
     has:version                the extractor noted that field     champ:

   Words and fields all have to hold; a comma inside a field is an "or"; a
   minus before a field turns it around. Both languages work in either
   interface, so a query can be sent to somebody who reads the other one.

   This file parses and matches; it knows findings only through the reader it
   is given. Nothing it is handed is ever run: a query also arrives by
   address, so its expressions go through the engine below, whose time grows
   with the text and never with the number of ways to match it. */
const Query = (() => {
  const FIELDS = {
    cat: ['cat', 'category', 'categorie', 'catégorie'],
    state: ['state', 'etat', 'état', 'presence', 'présence'],
    level: ['level', 'niveau', 'tier'],
    host: ['host', 'hote', 'hôte', 'subdomain', 'sousdomaine', 'sous-domaine'],
    page: ['page', 'url'],
    before: ['before', 'avant'],
    after: ['after', 'apres', 'après'],
    in: ['in', 'en', 'year', 'annee', 'année'],
    new: ['new', 'nouveau', 'appeared', 'apparu'],
    captures: ['captures', 'capture', 'occ'],
    with: ['with', 'avec'],
    has: ['has', 'champ'],
  };
  const ALIAS = {};
  for (const [k, names] of Object.entries(FIELDS)) for (const n of names) ALIAS[n] = k;

  // Lower case, without accents: "retirée" and "retiree" are the same word.
  const fold = (s) => String(s == null ? '' : s).toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, '');

  // "2012" -> [January, December], "2012-06" -> that month twice; else null.
  function _months(v) {
    const m = /^(\d{4})(?:-(\d{1,2}))?$/.exec(v);
    if (!m) return null;
    const y = Number(m[1]) * 12;
    if (m[2] === undefined) return [y, y + 11];
    const mo = Number(m[2]);
    return mo >= 1 && mo <= 12 ? [y + mo - 1, y + mo - 1] : null;
  }

  /* ---- Expressions ----
     Not the browser's own: it goes back over a text once per way to match
     it, and "\w+a\w+a\w+a\w+!" on five hundred letters holds the tab for
     minutes. A list of patterns to refuse always misses some. This one
     follows every way at once, a step per character, whatever the pattern:
     classes, groups, alternatives, repetitions, ^ $ \b. What it does not know
     (a back-reference, a look-around) is refused and said. */
  const RE_MAX = 120;          // characters of an expression
  const STATES_MAX = 400;      // places it can be in at once, repetitions unrolled
  const TEXT_MAX = 2000;       // characters of a value it reads
  const DIGIT = [[48, 57]], WORD = [[48, 57], [65, 90], [95, 95], [97, 122]], BREAK = [[10, 10], [13, 13], [0x2028, 0x2029]];
  const SPACE = [[9, 13], [32, 32], [160, 160], [0x1680, 0x1680], [0x2000, 0x200a], [0x2028, 0x2029], [0x202f, 0x202f], [0x205f, 0x205f], [0x3000, 0x3000], [0xfeff, 0xfeff]];
  class Refused extends Error { constructor(why) { super(why); this.why = why; } }

  function _outside(ranges) {
    const out = [];
    let at = 0;
    for (const [a, b] of ranges) { if (a > at) out.push([at, a - 1]); at = b + 1; }
    if (at <= 0xffff) out.push([at, 0xffff]);
    return out;
  }
  // The characters of a set, case ignored, as a function of their code.
  function _set(ranges, neg) {
    const raw = (c) => ranges.some(r => c >= r[0] && c <= r[1]);
    const has = (c) => {
      const ch = String.fromCharCode(c), l = ch.toLowerCase(), u = ch.toUpperCase();
      return (raw(c) || (l.length === 1 && raw(l.charCodeAt(0))) || (u.length === 1 && raw(u.charCodeAt(0)))) !== !!neg;
    };
    const low = new Uint8Array(256);
    for (let c = 0; c < 256; c++) low[c] = has(c) ? 1 : 0;
    return (c) => (c < 256 ? low[c] === 1 : has(c));
  }

  function _tree(src) {
    let i = 0;
    const alt = () => {
      const list = [seq()];
      while (src[i] === '|') { i++; list.push(seq()); }
      return list.length > 1 ? { t: 'alt', list } : list[0];
    };
    const seq = () => { const list = []; while (i < src.length && src[i] !== '|' && src[i] !== ')') list.push(piece()); return { t: 'seq', list }; };
    // What follows a backslash: a set, one character, or an assertion.
    const escaped = (inSet) => {
      const c = src[i++];
      if (c === undefined) throw new Refused('bad');
      const set = { d: DIGIT, w: WORD, s: SPACE }[c.toLowerCase()];
      if (set) return { ranges: c === c.toLowerCase() ? set : _outside(set) };
      if (!inSet && (c === 'b' || c === 'B')) return { at: c };
      if (/[1-9k]/.test(c)) throw new Refused('back');
      if (c === 'x' || c === 'u') {
        const m = (c === 'x' ? /^[0-9a-f]{2}/i : /^[0-9a-f]{4}/i).exec(src.slice(i));
        if (!m) throw new Refused('bad');
        i += m[0].length;
        return { code: parseInt(m[0], 16) };
      }
      const sign = { t: 9, n: 10, r: 13, f: 12, v: 11, b: 8, 0: 0 }[c];
      if (sign === undefined && /[a-z]/i.test(c)) throw new Refused('bad');
      return { code: sign === undefined ? c.charCodeAt(0) : sign };
    };
    const set = () => {
      const ranges = [], neg = src[i] === '^';
      if (neg) i++;
      const one = () => { if (src[i] !== '\\') return { code: src.charCodeAt(i++) }; i++; return escaped(true); };
      while (src[i] !== ']') {
        if (i >= src.length) throw new Refused('bad');
        const a = one();
        if (a.ranges) { ranges.push(...a.ranges); continue; }
        if (src[i] !== '-' || i + 1 >= src.length || src[i + 1] === ']') { ranges.push([a.code, a.code]); continue; }
        i++;
        const b = one();
        if (b.ranges) ranges.push([a.code, a.code], [45, 45], ...b.ranges);
        else if (b.code < a.code) throw new Refused('bad');
        else ranges.push([a.code, b.code]);
      }
      i++;
      return { t: 'set', has: _set(ranges, neg) };
    };
    const piece = () => {
      const c = src[i++];
      let node;
      if (c === '(') {
        if (src[i] === '?') { if (src[i + 1] !== ':') throw new Refused('look'); i += 2; }
        node = alt();
        if (src[i++] !== ')') throw new Refused('bad');
      } else if (c === '[') node = set();
      else if (c === '.') node = { t: 'set', has: _set(BREAK, true) };
      else if (c === '^' || c === '$') node = { t: 'at', at: c };
      else if (c === '\\') { const e = escaped(false); node = e.at ? { t: 'at', at: e.at } : { t: 'set', has: _set(e.ranges || [[e.code, e.code]]) }; }
      else if (c === '*' || c === '+' || c === '?') throw new Refused('bad');
      else node = { t: 'set', has: _set([[c.charCodeAt(0), c.charCodeAt(0)]]) };
      const q = /^(?:([*+?])|\{(\d{1,4})(?:(,)(\d{0,4}))?\})\??/.exec(src.slice(i));
      if (!q) return node;
      i += q[0].length;
      if (/^(?:[*+?]|\{\d)/.test(src.slice(i))) throw new Refused('bad');
      const min = q[1] ? (q[1] === '+' ? 1 : 0) : Number(q[2]);
      const max = q[1] ? (q[1] === '?' ? 1 : Infinity) : !q[3] ? min : q[4] ? Number(q[4]) : Infinity;
      if (max < min) throw new Refused('bad');
      return { t: 'rep', node, min, max };
    };
    const out = alt();
    if (i < src.length) throw new Refused('bad');       // a ")" too many
    return out;
  }
  // The places an expression can be in, built from its end: each piece is
  // given the place that follows it.
  function _places(tree) {
    const st = [];
    const add = (s) => { if (st.length >= STATES_MAX) throw new Refused('big'); st.push(s); return st.length - 1; };
    const make = (n, next) => {
      if (n.t === 'set') return add({ has: n.has, next });
      if (n.t === 'at') return add({ at: n.at, next });
      if (n.t === 'seq') return n.list.reduceRight((k, x) => make(x, k), next);
      if (n.t === 'alt') return n.list.map(x => make(x, next)).reduceRight((b, a) => add({ a, b }));
      let k = next;
      if (n.max === Infinity) { k = add({ a: -1, b: next }); st[k].a = make(n.node, k); }
      else for (let j = n.min; j < n.max; j++) k = add({ a: make(n.node, k), b: next });
      for (let j = 0; j < n.min; j++) k = make(n.node, k);
      return k;
    };
    const end = add({ end: true });
    return { st, start: make(tree, end) };
  }
  // -> { test(text) }, or { why }: 'long', 'big', 'back', 'look' or 'bad'.
  function expression(src) {
    if (src.length > RE_MAX) return { why: 'long' };
    let st, start;
    try { ({ st, start } = _places(_tree(src))); } catch (e) { if (e instanceof Refused) return { why: e.why }; throw e; }
    const seen = new Int32Array(st.length), stack = [];
    const isWord = (s, i) => i >= 0 && i < s.length && /\w/.test(s[i]);
    const test = (text) => {
      const s = String(text).slice(0, TEXT_MAX);
      let now = [], next = [], done = false;
      seen.fill(-1);
      // Every place reached from one without reading a character.
      const enter = (first, i, list) => {
        stack.push(first);
        while (stack.length) {
          const k = stack.pop(), x = st[k];
          if (seen[k] === i) continue;
          seen[k] = i;
          if (x.end) { done = true; stack.length = 0; return; }
          if (x.has) list.push(k);
          else if (!x.at) stack.push(x.b, x.a);
          else if (x.at === '^' ? i === 0 : x.at === '$' ? i === s.length : (isWord(s, i - 1) !== isWord(s, i)) === (x.at === 'b')) stack.push(x.next);
        }
      };
      for (let i = 0; ; i++) {
        enter(start, i, now);
        if (done || i === s.length) return done;
        const c = s.charCodeAt(i);
        next = [];
        for (const k of now) if (st[k].has(c)) enter(st[k].next, i + 1, next);
        if (done) return true;
        now = next;
      }
    };
    return { test };
  }

  // The words of the field: quotes hold spaces, a slash opens an expression.
  function _tokens(text) {
    const out = [], s = String(text || '');
    let i = 0;
    while (i < s.length) {
      if (/\s/.test(s[i])) { i++; continue; }
      const start = i;
      let neg = false;
      if (s[i] === '-' && i + 1 < s.length && !/\s/.test(s[i + 1])) { neg = true; i++; }
      if (s[i] === '/') {
        let j = i + 1;
        while (j < s.length && (s[j] !== '/' || s[j - 1] === '\\')) j++;
        // "/" closes it, and only at the end of a word: "/wp-admin/x" is a path.
        if (j < s.length && j > i + 1 && (j + 1 === s.length || /\s/.test(s[j + 1])) && /[\\^$.|?*+()[\]{}]/.test(s.slice(i + 1, j))) {
          out.push({ neg, kind: 're', raw: s.slice(start, j + 1), value: s.slice(i + 1, j) }); i = j + 1; continue;
        }
      }
      let field = null;
      const f = /^([\p{L}-]{2,14}):(?=\S)/u.exec(s.slice(i));
      if (f && ALIAS[f[1].toLowerCase()]) { field = ALIAS[f[1].toLowerCase()]; i += f[0].length; }
      let value = '', quoted = false;
      while (i < s.length && !/\s/.test(s[i])) {
        if (s[i] === '"') {
          const e = s.indexOf('"', i + 1);
          value += s.slice(i + 1, e < 0 ? s.length : e); quoted = true;
          i = e < 0 ? s.length : e + 1;
        } else value += s[i++];
      }
      if (value) out.push({ neg, kind: field ? 'field' : 'word', field, value, quoted, raw: s.slice(start, i) });
    }
    return out;
  }

  /* -> { terms, errors }. A term that means nothing (a date that is not one,
     an unknown state) is an error the page shows, and holds back nothing. */
  function parse(text) {
    const terms = [], errors = [];
    for (const k of _tokens(text)) {
      if (k.kind === 're') {
        const re = expression(k.value);
        if (re.why) errors.push(k.raw); else terms.push({ ...k, re });
      } else if (k.kind === 'word') terms.push({ ...k, needle: fold(k.value) });
      else if (k.field === 'before' || k.field === 'after' || k.field === 'in' || k.field === 'new') {
        const m = _months(k.value);
        if (m) terms.push({ ...k, months: m }); else errors.push(k.raw);
      } else if (k.field === 'captures') {
        const m = /^(>=|<=|>|<|=)?(\d{1,7})$/.exec(k.value);
        if (m) terms.push({ ...k, op: m[1] || '=', n: Number(m[2]) }); else errors.push(k.raw);
      } else terms.push({ ...k, any: k.value.split(',').map(fold).filter(Boolean) });
    }
    return { terms, errors };
  }

  const CMP = { '>': (a, b) => a > b, '<': (a, b) => a < b, '>=': (a, b) => a >= b, '<=': (a, b) => a <= b, '=': (a, b) => a === b };

  /* read: how to read a finding. text(f) the folded text to search, cat(f)
     state(f) level(f) the folded names each answers to, pages(f) the folded
     addresses it was seen on, first(f) last(f) its months or null, captures(f)
     their number, raw(f) the value as it is, fields(f) the fields noted,
     numbers(f) the captures it was seen on, sharing(words) the set of the
     captures that show a value holding all of one of these words. */
  function matcher(q, read) {
    const names = (list, any) => any.some(v => list.some(n => n === v || (v.length >= 3 && n.startsWith(v))));
    const one = (t) => {
      switch (t.kind === 'field' ? t.field : t.kind) {
        case 'word': return (f) => read.text(f).includes(t.needle);
        case 're': return (f) => t.re.test(read.raw(f));
        case 'cat': return (f) => names(read.cat(f), t.any);
        case 'state': return (f) => names(read.state(f), t.any);
        case 'level': return (f) => names(read.level(f), t.any);
        case 'host': return (f) => read.pages(f).some(u => { const h = u.split('/')[0]; return t.any.some(v => h === v || h.split('.').includes(v) || (v.includes('.') && h.endsWith('.' + v))); });
        case 'page': return (f) => read.pages(f).some(u => t.any.some(v => u.includes(v)));
        case 'with': { const on = read.sharing(t.any); return (f) => read.numbers(f).some(n => on.has(n)); }
        case 'has': return (f) => t.any.every(v => read.fields(f).includes(v));
        case 'before': return (f) => { const a = read.first(f); return a != null && a < t.months[0]; };
        case 'after': return (f) => { const b = read.last(f); return b != null && b > t.months[1]; };
        case 'in': return (f) => { const a = read.first(f), b = read.last(f); return a != null && a <= t.months[1] && (b == null ? a : b) >= t.months[0]; };
        case 'new': return (f) => { const a = read.first(f); return a != null && a >= t.months[0] && a <= t.months[1]; };
        case 'captures': return (f) => CMP[t.op](read.captures(f), t.n);
        default: return () => true;
      }
    };
    const tests = q.terms.map(t => { const fn = one(t); return t.neg ? (f) => !fn(f) : fn; });
    return (f) => tests.every(fn => fn(f));
  }

  // A field and a value written back as the user would type them.
  function term(field, value, neg) {
    const v = String(value);
    return (neg ? '-' : '') + (field ? field + ':' : '') + (/[\s"]/.test(v) || (!field && /^[-/]|:/.test(v)) ? '"' + v.replace(/"/g, '') + '"' : v);
  }
  // The query with a term added, or without it when it is already there.
  function toggle(text, piece) {
    const had = _tokens(text), at = had.findIndex(k => k.raw === piece);
    if (at >= 0) return had.filter((_, i) => i !== at).map(k => k.raw).join(' ');
    return (String(text || '').trim() + ' ' + piece).trim();
  }

  return { parse, matcher, term, toggle, fold, expression, FIELDS };
})();
if (typeof module !== 'undefined') module.exports = Query;
