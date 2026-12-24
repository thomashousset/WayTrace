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
   is given. Nothing it is handed is ever run: an expression that could take
   exponential time is refused, since a query also arrives by address. */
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

  // A quantifier applied to a group that already holds one: (a+)+, (a|b*)*.
  const EXPLOSIVE = /\((?:[^()\\]|\\.)*[+*}](?:[^()\\]|\\.)*\)\s*[+*{]|\([^()]*\|[^()]*\)\s*[+*]/;
  function _regex(src) {
    if (!src || src.length > 200 || EXPLOSIVE.test(src) || /\\[1-9]/.test(src)) return null;
    try { return new RegExp(src, 'iu'); } catch (_) { try { return new RegExp(src, 'i'); } catch (_e) { return null; } }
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
        const re = _regex(k.value);
        if (re) terms.push({ ...k, re }); else errors.push(k.raw);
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
        case 're': return (f) => t.re.test(read.raw(f).slice(0, 2000));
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

  return { parse, matcher, term, toggle, fold, FIELDS };
})();
if (typeof module !== 'undefined') module.exports = Query;
