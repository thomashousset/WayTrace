'use strict';
/* ===== QUERY =====
   The language of the report's search field. A plain word is looked for in a
   value and in everything the extractor noted beside it; the rest narrows.

     staging  "john doe"        contains the word, the phrase
     jdoe|jsmith                contains one or the other
     -gmail                     leaves out, before a field too
     /adm(in|inistration)/      the value matches the expression, case ignored
     cat:email,phone            in one of these categories (key or name)
     state:removed level:leak   etat:retiree niveau:fuite
     host:intranet page:/contact   seen on that host, on that page    hote:
     before:2012 after:2012-06  first seen before, last seen after    avant: apres:
     in:2012 new:2012 gone:2016 on record, first seen, last seen then en: nouveau: fin:
     captures:>10               on more than ten captures
     with:"jane doe"            seen on a capture that shows it too   avec:
     id:acme_app                carries that identifier, wherever it stands
     shape:/docs/report-#.pdf   that value, whatever its numbers      forme:
     ext:sql  site:cdn.example  folder:/backup/                       repertoire:
     review:kept                what the reader decided of it         classement:
     scan:*  scan:acme.example  also in another scan, in that one
     term:*  term:"jane doe"    holds a watched term, that one or one of that case   terme:
     form_action:formmail       that text in a field the extractor noted
     version:*                  the field is there

   A date is a year or a month, or a range of them: 2010..2014, >2019. A field
   takes several values separated by commas, an expression between slashes,
   and "=" for the whole value: property:=generator. Words and fields all have
   to hold. Both languages work in either interface, so a query can be sent to
   somebody who reads the other one.

   This file parses and matches; it knows findings only through the reader it
   is given. Nothing it is handed is ever run: a query also arrives by
   address, so its expressions go through the engine below, whose time grows
   with the text and never with the number of ways to match it. */
const Query = (() => {
  const FIELDS = {
    cat: ['cat', 'category', 'categorie'],
    state: ['state', 'etat', 'presence'],
    level: ['level', 'niveau', 'tier'],
    host: ['host', 'hote', 'subdomain', 'sousdomaine', 'sous-domaine'],
    page: ['page', 'url'],
    before: ['before', 'avant'],
    after: ['after', 'apres'],
    in: ['in', 'en', 'year', 'annee'],
    new: ['new', 'nouveau', 'appeared', 'apparu', 'debut'],
    gone: ['gone', 'fin', 'last', 'disparu'],
    captures: ['captures', 'capture', 'occ'],
    with: ['with', 'avec'],
    has: ['has', 'champ'],
    val: ['val', 'value', 'valeur'],
    id: ['id', 'identifiant'],
    shape: ['shape', 'forme'],
    ext: ['ext', 'extension'],
    folder: ['folder', 'repertoire'],
    site: ['site'],
    net: ['net', 'reseau'],
    range: ['range', 'tranche'],
    review: ['review', 'classement', 'dossier', 'statut'],
    scan: ['scan', 'scans'],
    term: ['term', 'terme', 'terms', 'termes'],
  };
  const ALIAS = {};
  for (const [k, names] of Object.entries(FIELDS)) for (const n of names) ALIAS[n] = k;
  const DATES = new Set(['before', 'after', 'in', 'new', 'gone']);
  const ADDRESSED = new Set(['host', 'page', 'site', 'id']);

  // Lower case, without accents: "retirée" and "retiree" are the same word.
  const fold = (s) => String(s == null ? '' : s).toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, '');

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
    let steps = 0;
    const add = (s) => { if (st.length >= STATES_MAX) throw new Refused('big'); st.push(s); return st.length - 1; };
    const make = (n, next) => {
      // "()" is no place at all: repeated, and that repeated, it would be
      // counted a million million times without ever reaching STATES_MAX.
      if (++steps > 100 * STATES_MAX) throw new Refused('big');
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

  /* ---- Dates and numbers ---- */
  // "2012" -> [January, December], "2012-06" -> that month twice; else null.
  function _months(v) {
    const m = /^(\d{4})(?:-(\d{1,2}))?$/.exec(v);
    if (!m) return null;
    const y = Number(m[1]) * 12;
    if (m[2] === undefined) return [y, y + 11];
    const mo = Number(m[2]);
    return mo >= 1 && mo <= 12 ? [y + mo - 1, y + mo - 1] : null;
  }
  // The same, and "2010..2014", "..2009", ">2019", "<=2015-06".
  function _span(v) {
    let m = /^([^.]*)\.\.([^.]*)$/.exec(v);
    if (m && (m[1] || m[2])) {
      const a = m[1] ? _months(m[1]) : [-Infinity], b = m[2] ? _months(m[2]) : [0, Infinity];
      return a && b && a[0] <= b[1] ? [a[0], b[1]] : null;
    }
    m = /^([<>])(=?)(.+)$/.exec(v);
    const p = _months(m ? m[3] : v);
    if (!m || !p) return p;
    return m[1] === '>' ? [m[2] ? p[0] : p[1] + 1, Infinity] : [-Infinity, m[2] ? p[1] : p[0] - 1];
  }
  function _number(v) {
    let m = /^(\d{0,7})\.\.(\d{0,7})$/.exec(v);
    if (m && (m[1] || m[2])) return [m[1] ? Number(m[1]) : 0, m[2] ? Number(m[2]) : Infinity];
    m = /^(>=|<=|>|<|=)?(\d{1,7})$/.exec(v);
    if (!m) return null;
    const n = Number(m[2]);
    return { '>': [n + 1, Infinity], '>=': [n, Infinity], '<': [0, n - 1], '<=': [0, n] }[m[1]] || [n, n];
  }

  /* ---- Reading the field ---- */
  // Where "/…/" opened at i closes, when it is an expression: at the end of a
  // word, around a sign that means something. "/wp-admin/" is a path.
  function _slashes(s, i) {
    let j = i + 1;
    while (j < s.length && s[j] !== '/') j += s[j] === '\\' ? 2 : 1;
    return j < s.length && j > i + 1 && (j + 1 === s.length || /\s/.test(s[j + 1])) && /[\\^$.|?*+()[\]{}]/.test(s.slice(i + 1, j)) ? j : -1;
  }
  const NAMED = /^([\p{L}_][\p{L}\p{N}_.-]{1,40}):/u;
  // The words of the field: quotes hold spaces, a slash opens an expression.
  function _tokens(text) {
    const out = [], s = String(text || '');
    let i = 0;
    while (i < s.length) {
      if (/\s/.test(s[i])) { i++; continue; }
      const start = i, k = { neg: false, name: null, value: '', exact: false, parts: [] };
      if (s[i] === '-' && i + 1 < s.length && !/\s/.test(s[i + 1])) { k.neg = true; i++; }
      const f = NAMED.exec(s.slice(i, i + 50));
      let from = i;
      // "https://…" is a word.
      if (f && !s.startsWith('//', i + f[0].length)) { k.name = f[1]; from = i += f[0].length; }
      if (k.name && s[i] === '=') { k.exact = true; i++; }
      const close = s[i] === '/' ? _slashes(s, i) : -1;
      if (close > 0) { k.re = s.slice(i + 1, close); i = close + 1; }
      else {
        let v = '';
        const cut = () => { if (v) k.parts.push(v); v = ''; };
        while (i < s.length && !/\s/.test(s[i])) {
          if (s[i] === '"') {
            i++;
            while (i < s.length && s[i] !== '"') { if (s[i] === '\\' && (s[i + 1] === '"' || s[i + 1] === '\\')) i++; v += s[i++]; }
            i++;
          } else if (s[i] === '|' || (s[i] === ',' && k.name)) { cut(); i++; } else v += s[i++];
        }
        cut();
      }
      i = Math.min(i, s.length);
      k.raw = s.slice(start, i);
      k.value = s.slice(from, i);
      if (k.parts.length || k.re !== undefined || k.name) out.push(k);
    }
    return out;
  }

  // Whether a word means one of these names: the name, its singular, its start.
  const _named = (list, v) => list.some(n => n === v || n === v + 's' || (v.length >= 3 && n.startsWith(v)));
  // A noted field by its name, or by either end of it: "role" for "claims.role".
  // A report has some eighty names and reads them once per finding: folded once.
  const _names = new Map();
  const _noted = (key, name) => {
    let k = _names.get(key);
    if (k === undefined) { if (_names.size > 2000) _names.clear(); _names.set(key, k = fold(key)); }
    return k === name || k.startsWith(name + '.') || k.endsWith('.' + name);
  };
  // The categories a word means: by the exact name, else by its start, else by
  // the start of one of its words.
  function _cats(cats, v) {
    const by = (fn) => Object.keys(cats).filter(key => cats[key].some(fn));
    let hit = by(n => n === v || n === v + 's');
    if (!hit.length && v.length >= 3) hit = by(n => n.startsWith(v));
    if (!hit.length && v.length >= 3) hit = by(n => n.split(/[^\p{L}\p{N}]+/u).some(w => w.startsWith(v)));
    return hit;
  }

  /* -> { terms, errors }. A term that means nothing (a date that is not one, a
     field that nothing in the report has) is an error the page shows,
     { raw, why, name }; it holds back nothing. ctx says what the report
     knows, and everything in it is optional: { noted: [field names],
     cats: { key: [names] }, states: [names], levels: [names], reviews: [names],
     scans: [the domains that share a value with it], or false where the other
     scans cannot be asked, terms: [the watched terms and the names of their
     cases], or false where there is no list,
     holds(text): whether some value has that text }. */
  function parse(text, ctx) {
    const terms = [], errors = [], c = ctx || {};
    for (const k of _tokens(text)) {
      const bad = (why, name) => errors.push({ raw: k.raw, why, name: name || '' });
      const any = k.parts.map(fold).filter(Boolean);
      const re = k.re === undefined ? null : expression(k.re);
      if (re && re.why) { bad(re.why); continue; }
      const t = { kind: 'field', field: null, neg: k.neg, raw: k.raw, exact: k.exact, any, re };
      if (!k.name) {
        if (re) terms.push({ ...t, kind: 're' });
        else if (any.length) terms.push({ ...t, kind: 'word', said: k.parts });
        continue;
      }
      if (!k.value || k.value === '=') continue;                 // "cat:", still being typed
      let name = fold(k.name), field = ALIAS[name];
      // "m.host:" is the field noted under that name, not the one above.
      if (/^(m|note)\../.test(name)) { name = name.slice(name.indexOf('.') + 1); field = null; }
      // "tier" is a level, and also the nature the extractor gives a key.
      else if (name === 'tier' && (c.noted || []).includes('tier') && !any.every(v => _named(c.levels || [], v))) field = null;
      if (!field) {
        if (c.noted && c.noted.some(n => _noted(n, name))) { terms.push({ ...t, field: 'note', name, there: k.value === '*' }); continue; }
        // "intercom:acme" is a value of this report, not a field of it.
        const whole = fold(k.raw.slice(k.neg ? 1 : 0).replace(/"/g, ''));
        if (!c.holds || c.holds(whole)) terms.push({ ...t, kind: 'word', any: [whole], said: [whole], re: null });
        else bad('field', k.name);
        continue;
      }
      t.field = field;
      // An address pasted from a browser: pages, hosts and identifiers are
      // kept without the scheme and the "www." the address bar shows.
      if (ADDRESSED.has(field)) t.any = any.map(v => { const a = v.replace(/^[a-z][a-z0-9+.-]*:\/\//, '').replace(/^www\./, ''); return field === 'host' ? a.split('/')[0] : a; }).filter(Boolean);
      const unknown = (list) => list && !re ? any.find(v => !_named(list, v)) : undefined;
      if (DATES.has(field)) {
        const months = (field === 'before' || field === 'after') ? _months(k.value) : _span(k.value);
        if (months) terms.push({ ...t, months }); else bad('date');
      } else if (field === 'captures') {
        const n = _number(k.value);
        if (n) terms.push({ ...t, n }); else bad('number');
      } else if (field === 'has') {
        const miss = c.noted && any.find(v => !c.noted.some(n => _noted(n, v)));
        if (miss) bad('field', miss); else terms.push(t);
      } else if (field === 'cat' && c.cats && !re) {
        const miss = any.find(v => !_cats(c.cats, v).length);
        if (miss) bad('cat', miss); else terms.push({ ...t, keys: new Set(any.flatMap(v => _cats(c.cats, v))) });
      } else if (field === 'state' && unknown(c.states)) bad('state', unknown(c.states));
      else if (field === 'level' && unknown(c.levels)) bad('level', unknown(c.levels));
      else if (field === 'review' && k.value !== '*' && unknown(c.reviews)) bad('review', unknown(c.reviews));
      else if (field === 'scan' && c.scans === false) bad('scan');
      else if (field === 'scan' && c.scans && !re && any[0] !== '*' && !any.some(v => c.scans.some(d => (k.exact ? d === v : d.includes(v))))) bad('scan_name');
      else if (field === 'term' && c.terms === false) bad('term');
      else if (field === 'term' && c.terms && !re && any[0] !== '*' && !any.some(v => c.terms.some(d => (k.exact ? fold(d) === v : fold(d).includes(v))))) bad('term_name');
      else terms.push(t);
    }
    return { terms, errors };
  }

  /* read: how to read a finding. value(f) the value, text(f) the folded text
     to search, notes(f) what was noted beside it as [name, text, [parts]],
     cat(f) state(f) level(f) review(f) the folded names each answers to, the
     key first, scans(f) the domains whose scan has it too, terms(f) the watched
     terms it holds and their cases, pages(f) hosts(f) the folded addresses and hosts it was seen on, first(f) last(f)
     its months or null, captures(f) their number, numbers(f) the captures it
     was seen on, facet(f, name) what is worked out from the value (id, shape,
     ext, folder, site, net, range), sharing(words, whole, re) the set of
     the captures that show a value holding one of these words, being one of
     them when whole, or matching the expression re.

     The function it returns answers null, or, for a finding that fits, the
     fields that brought it when its value alone does not say why:
     [{ name, text, word }]. */
  function matcher(q, read) {
    const holds = (t, s) => t.any.some(v => (t.exact ? s === v : s.includes(v)));
    const among = (t, list) => list.some(s => (t.re ? t.re.test(s) : holds(t, fold(s))));
    const word = (t) => (f, why) => {
      if (!t.any.some(v => read.text(f).includes(v))) return false;
      const own = fold(read.value(f));
      if (t.any.some(v => own.includes(v))) return true;
      for (const [name, text] of read.notes(f)) {
        const low = fold(text), hit = t.any.find(v => low.includes(v));
        if (hit) { why.push({ name, text, word: hit }); break; }
      }
      return true;
    };
    const note = (t) => (f, why) => {
      for (const [name, text, parts] of read.notes(f)) {
        if (!_noted(name, t.name)) continue;
        const list = parts || [text], hit = t.there ? list[0] : list.find(s => among(t, [s]));
        if (hit === undefined) continue;
        const low = fold(hit);
        if (!t.there && !t.any.includes(low) && low !== fold(read.value(f))) why.push({ name, text: hit, word: t.any.find(v => low.includes(v)) || '' });
        return true;
      }
      return false;
    };
    const host = (t, h) => (t.re ? t.re.test(h) : t.any.some(v => h === v || (!t.exact && (h.split('.').includes(v) || (v.includes('.') && h.endsWith('.' + v))))));
    const one = (t) => {
      switch (t.kind === 'field' ? t.field : t.kind) {
        case 'word': return word(t);
        case 're': return (f) => t.re.test(read.value(f));
        case 'note': return note(t);
        case 'val': return (f) => among(t, [read.value(f)]);
        case 'cat': return (f) => (t.keys ? t.keys.has(read.cat(f)[0]) : t.any.some(v => _named(read.cat(f), v)));
        // "*": sorted, whatever the state; the first name of one that is not is "none".
        case 'review': if (t.any[0] === '*') return (f) => read.review(f)[0] !== 'none'; // falls through
        case 'state': case 'level': return (f) => t.any.some(v => _named(read[t.field](f), v));
        // "*": another scan has it, whichever.
        case 'scan': return (f) => (t.any[0] === '*' ? read.scans(f).length > 0 : among(t, read.scans(f)));
        case 'term': return (f) => (t.any[0] === '*' ? read.terms(f).length > 0 : among(t, read.terms(f)));
        case 'host': return (f) => read.hosts(f).some(h => host(t, h));
        case 'page': return (f) => among(t, read.pages(f));
        case 'id': case 'shape': case 'ext': case 'folder': case 'site': case 'net': case 'range': return (f) => among(t, read.facet(f, t.field));
        case 'with': { const on = read.sharing(t.any, t.exact, t.re); return (f) => read.numbers(f).some(n => on.has(n)); }
        case 'has': return (f) => t.any.every(v => read.notes(f).some(n => _noted(n[0], v)));
        case 'before': return (f) => { const a = read.first(f); return a != null && a < t.months[0]; };
        case 'after': return (f) => { const b = read.last(f); return b != null && b > t.months[1]; };
        case 'in': return (f) => { const a = read.first(f), b = read.last(f); return a != null && a <= t.months[1] && (b == null ? a : b) >= t.months[0]; };
        case 'new': return (f) => { const a = read.first(f); return a != null && a >= t.months[0] && a <= t.months[1]; };
        case 'gone': return (f) => { const b = read.last(f), z = b == null ? read.first(f) : b; return z != null && z >= t.months[0] && z <= t.months[1]; };
        case 'captures': return (f) => { const n = read.captures(f); return n >= t.n[0] && n <= t.n[1]; };
        default: return () => true;
      }
    };
    // An expression reads only what the other terms leave.
    const tests = q.terms.slice().sort((a, b) => (a.re ? 1 : 0) - (b.re ? 1 : 0)).map(t => ({ neg: t.neg, fits: one(t) }));
    return (f) => {
      const why = [];
      for (const t of tests) if (t.fits(f, t.neg ? [] : why) === t.neg) return null;
      return why;
    };
  }

  // A field and a value written back as the user would type them; exact: the
  // whole value, not a part of it.
  function term(field, value, exact) {
    const v = String(value);
    const plain = !/[\s",|]/.test(v) && !(field ? /^=|^\/.*\/$/ : /^[-/]|:/).test(v);
    return (field ? field + ':' + (exact ? '=' : '') : '')
      + (plain ? v : '"' + v.replace(/\\(?=[\\"]|$)/g, '\\\\').replace(/"/g, '\\"') + '"');
  }
  // A term whatever the language of its field: "hote:x" is "host:x"; and of
  // its value, with the words of the values ({ level: { LEAK: ['leak',
  // 'fuite'] } }): "niveau:fuite" is "level:leak".
  const _same = (k, words) => {
    const field = k.name && ALIAS[fold(k.name)];
    if (!field) return k.raw;
    const by = words && words[field], value = by && k.re === undefined ? (k.exact ? '=' : '') + k.parts.map(v => Object.keys(by).find(key => by[key].includes(fold(v))) || v).join(',') : k.raw.slice(k.raw.indexOf(':') + 1);
    return (k.neg ? '-' : '') + field + ':' + value;
  };
  // The query with the terms of a piece added, or without them when it has
  // them all already.
  function toggle(text, piece, words) {
    const same = (k) => _same(k, words), had = _tokens(text), own = had.map(same), want = _tokens(piece);
    if (want.length && want.every(k => own.includes(same(k)))) return had.filter(k => !want.some(w => same(w) === same(k))).map(k => k.raw).join(' ');
    return [String(text || '').trim(), ...want.filter(k => !own.includes(same(k))).map(k => k.raw)].filter(Boolean).join(' ');
  }

  // Whether the query has all the terms of a piece.
  function has(text, piece, words) {
    const own = _tokens(text).map(k => _same(k, words));
    return _tokens(piece).every(k => own.includes(_same(k, words)));
  }
  // The query without what it says of a field, "*" excepted, which names nothing.
  function without(text, field) {
    const all = _tokens(text), left = all.filter(k => !(k.name && ALIAS[fold(k.name)] === field && k.value !== '*'));
    return left.length === all.length ? String(text || '') : left.map(k => k.raw).join(' ');
  }

  // The terms of a query, as they were typed.
  const split = (text) => _tokens(text).map(k => k.raw);

  return { parse, matcher, term, toggle, has, without, split, fold, expression, FIELDS };
})();
if (typeof module !== 'undefined') module.exports = Query;
