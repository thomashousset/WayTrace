'use strict';
/* ===== WATCHED TERMS =====
   The names, e-mails, phone numbers, domains and identifiers somebody follows,
   kept by case, and the searches they make again. What is on that list says
   what is being investigated: it stays in the storage of this browser, and
   nothing in this file, nor in watch.js that shows it, sends any of it.

   This file only computes: it reads a list, stores it, and finds its terms in
   the findings and in the text of the pages.

     const box = Terms.open(localStorage);     { damaged, list(), save(list) }
     const set = Terms.compile(list.groups);   the terms, ready to be looked for
     set.scan(text, (i, from, to) => …);       term i stands there
     set.keyed(kind, norm)                     the terms that are that key

   Two writings of one value are the same by the rules of the server
   (backend/services/value_keys.py). It gives the keys of the findings; those
   of a term are worked out here, by the same rules, and
   backend/tests/test_terms.py holds the two to one another.

   A term stands for whole words: "ann" is not in "annual". One pass over a
   text finds them all, whatever their number: each word is looked up, never
   each term. */
const Terms = (() => {
  const KEY = 'wt_terms';
  const TERM_MAX = 200, NAME_MAX = 80, QUERY_MAX = 500;
  const TERMS_MAX = 5000, GROUPS_MAX = 200, SEARCHES_MAX = 200;

  /* ---- Normal forms, as value_keys.py has them ---- */
  const ASCII = /^[\x00-\x7f]*$/;
  const plain = (s) => (ASCII.test(s) ? s : s.normalize('NFKD').replace(/\p{M}/gu, '')).toLowerCase();
  const fold = (s) => plain(String(s == null ? '' : s)).split(/\s+/).filter(Boolean).join(' ');
  const address = (s) => String(s).trim().replace(/^[a-z][a-z0-9+.\-]{0,20}:\/\//i, '').replace(/^\/+/, '').toLowerCase().replace(/^www\./, '').replace(/\/+$/, '');
  // "+33 (0)1 …": the zero is the one dialled inside the country. The server
  // keeps it: such a finding is found by its text.
  const TRUNK = /((?:\+|\b00)\d{1,3}[\s.\-]{0,2})\(0\)/g;
  // A national number keeps its zero, as on the server; "+33 0 4 78…" loses
  // the one written after the code.
  function phone(raw) {
    let d = String(raw).replace(TRUNK, '$1').replace(/\D/g, '');
    if (d.length > 10 && d.startsWith('00')) d = d.slice(2);
    return /^330[1-9]\d{8}$/.test(d) ? '33' + d.slice(3) : d;
  }
  // The same number read as a French one, written the way France dials it.
  const french = (d) => (d.length === 10 && /^0[1-79]/.test(d) ? '33' + d.slice(1) : d);
  const NUMBER = /^[\d\s().+\-/]+$/;
  const numeric = (raw) => NUMBER.test(raw) && raw.replace(/\D/g, '').length >= 6;
  const LEGAL = /(?:^|\s)(?:s\.?a\.?s\.?u?|s\.?a\.?r\.?l|s\.?a|e\.?u\.?r\.?l|s\.?c\.?i|s\.?n\.?c|ltd|limited|llc|inc|corp|gmbh|ag|bv|b\.v|nv|spa|srl|plc|co)\.?(?=\s|$)/g;
  // The networks whose address may start with a language (fr.linkedin.com).
  const NETWORK = /(?:^|\.)(twitter|x|linkedin|facebook|instagram|github|youtube|tiktok|pinterest|snapchat)\.com$/;
  // The keys a term may have among those of the findings: [kind, norm].
  function keys(text) {
    const raw = String(text).trim().slice(0, 500), norm = fold(raw), out = [], digits = raw.replace(/\D/g, '');
    if (numeric(raw)) {
      out.push(['phone', phone(raw)]);
      if (french(phone(raw)) !== phone(raw)) out.push(['phone', french(phone(raw))]);
      if (digits.length === 9 || digits.length === 14) out.push(['company', digits.slice(0, 9)]);
    }
    const vat = /^fr\s?[a-z0-9]{2}\s?((?:\d\s?){9})$/.exec(norm);
    if (vat) out.push(['company', vat[1].replace(/\D/g, '')]);
    const ua = /^(ua-\d+)-\d+$/.exec(norm);
    if (ua) out.push(['account', ua[1]]);
    const pub = /^(?:ca-)?(pub-\d{8,})$/.exec(norm);
    if (pub) out.push(['account', pub[1]]);
    if (!numeric(raw) && (digits.length === 9 || digits.length === 14) && /\br\.?c\.?s\b|\bsiren\b|\bsiret\b/.test(norm)) out.push(['company', digits.slice(0, 9)]);
    const hexa = norm.replace(/ /g, '').replace(/^0x/, '');
    if (/^[0-9a-f]{16,40}$/.test(hexa)) out.push(['pgp', hexa.slice(-16)]);
    if (raw.includes('://') || /^[a-z0-9.\-]{1,253}\.[a-z]{2,24}\//.test(norm)) {
      const path = address(raw).split(/[?#]/)[0].split('/').filter(Boolean);
      if (path.length > 1) {
        const known = NETWORK.exec(path[0]), first = known ? known[1] : path[0].split('.')[0], site = first === 'x' ? 'twitter' : first;
        for (const ident of [path.slice(1).join('/'), path[path.length - 1].replace(/^@+/, '')]) out.push(['account', site + ':' + ident]);
        if (path[0] === 'github.com') out.push(['account', 'github:' + path[1]]);
      }
    } else if (/^[a-z]{2}\d{2}[a-z0-9 ]{11,40}$/.test(norm)) out.push(['bank', norm.replace(/ /g, '')]);
    else if (/ /.test(norm) && !numeric(raw)) {
      const words = norm.replace(/[^\p{L}\p{N}@.+\-]+/gu, ' ').split(' ').map(w => w.replace(/^[.-]+|[.-]+$/g, '')).filter(Boolean).join(' ');
      const org = words.replace(LEGAL, ' ').split(' ').filter(Boolean).join(' ');
      if (org) out.push(['organization', org]);
      const street = /^(.*?\d.*?) (\d{5})(?: |$)/.exec(words);
      if (street) out.push(['address', street[1] + ' ' + street[2]]);
    }
    return out;
  }

  /* ---- The words of a text ----
     Letters and digits; everything else stands between two words. Where a
     script writes no space, each character is a word. */
  const OUT = 0, WORD = 1, DIGIT = 2, ALONE = 3;
  const kinds = new Uint8Array(65536).fill(255);
  function kindOf(c) {
    if (kinds[c] !== 255) return kinds[c];
    const ch = String.fromCharCode(c);
    return (kinds[c] = c >= 48 && c <= 57 ? DIGIT
      : /[\p{sc=Han}\p{sc=Hiragana}\p{sc=Katakana}\p{sc=Thai}\p{sc=Lao}\p{sc=Khmer}\p{sc=Myanmar}]/u.test(ch) ? ALONE
      : /[\p{L}\p{N}\p{M}]/u.test(ch) ? WORD : OUT);
  }
  // { words, from, to, digits, n }: the arrays are used again by the next text.
  const _tok = { words: [], from: [], to: [], digits: [], n: 0 };
  function words(s, tok = _tok) {
    let n = 0, i = 0;
    const len = s.length;
    while (i < len) {
      const c = s.charCodeAt(i), k = kindOf(c);
      if (k === OUT) { i++; continue; }
      const at = i;
      let digits = k === DIGIT, ascii = c < 128;
      i++;
      if (k !== ALONE) for (; i < len; i++) {
        const d = s.charCodeAt(i), q = kindOf(d);
        if (q === OUT || q === ALONE) break;
        if (q !== DIGIT) digits = false;
        if (d > 127) ascii = false;
      }
      const w = s.slice(at, i);
      tok.words[n] = digits ? w : ascii ? w.toLowerCase() : plain(w);
      tok.from[n] = at; tok.to[n] = i; tok.digits[n] = digits;
      n++;
    }
    tok.n = n;
    return tok;
  }

  /* ---- What a term is ----
     Told by its form, and said on the page that lists them: it decides how
     strictly it is compared. */
  const MAIL = /^[^\s@]+@[^\s@]+\.[^\s@.]{2,}$/, HOST = /^(?:[\p{L}\p{N}](?:[\p{L}\p{N}-]{0,61}[\p{L}\p{N}])?\.)+(?:\p{L}{2,63}|xn--[a-z0-9-]{1,59})$/iu;
  // "jean.dupont" and "dump.sql" have the form of a domain too: only the
  // endings that are in use say one.
  const TOP = /\.(?!(?:php|sql|htm|pdf|zip|css|xml|txt|bak|doc|xls|csv|log|jpg|png|gif|exe|ini|env|cfg|tar|rar|key|pem|asp|jsp|js|gz|sh|py)$)(?:[a-z]{2,3}|\p{L}*[^\x00-\x7f]\p{L}*|xn--[a-z0-9-]+|info|name|mobi|asia|jobs|aero|coop|arpa|example|test|local|onion|online|shop|store|site|tech|agency|email|cloud|world|group|club|blog|news|expert|consulting|solutions|services|company|digital|media|design|studio|travel|space|website|press|paris|corsica|alsace|swiss|berlin|london)$/iu;
  const domain = (s) => HOST.test(s) && TOP.test(s);
  function kind(text) {
    const s = String(text).trim();
    if (MAIL.test(s)) return 'email';
    if (/^\d{1,3}(?:\.\d{1,3}){3}$/.test(s)) return 'id';
    if (numeric(s)) return 'number';
    if (!/\s/.test(s) && (s.includes('://') || /^[^/\s]+\.[a-z]{2,24}\/./i.test(s))) return address(s).includes('/') ? 'url' : domain(address(s)) ? 'domain' : 'id';
    if (domain(s)) return 'domain';
    if (/\s/.test(s)) { const w = s.split(/[\s,;]+/).filter(Boolean); return w.length <= 5 && w.every(x => /^[\p{L}\p{M}.'’-]+$/u.test(x)) ? 'name' : 'phrase'; }
    return /[\d_@.:/-]/.test(s) ? 'id' : 'word';
  }
  // Too little to mean anything: found on every page.
  function short(text) {
    const s = fold(text).replace(/[^\p{L}\p{N}]/gu, '');
    return s.length < (/[\p{sc=Han}\p{sc=Hiragana}\p{sc=Katakana}\p{sc=Hangul}]/u.test(s) ? 2 : 3);
  }

  const straight = (s) => s.replace(/’/g, "'");
  const GAP = 3;               // signs between two words of a name
  const ALNUM = /[\p{L}\p{N}]/u;
  /* groups: [{ name, on, terms }]. Those that are off are left out. */
  function compile(groups) {
    const terms = [], one = new Map(), two = new Map(), nums = new Map(), byKey = new Map(), at = new Map();
    let most = 0;
    const put = (map, k, v) => { const l = map.get(k); if (l) l.push(v); else map.set(k, [v]); };
    // The first two words lead to the term: one look per word of the text.
    const add = (p, first, second) => {
      if (second === undefined) { put(one, first, p); return; }
      let m = two.get(first);
      if (!m) two.set(first, m = new Map());
      put(m, second, p);
    };
    const sequence = (i, text, how) => {
      const s = String(text).trim(), k = words(s, { words: [], from: [], to: [], digits: [] });
      if (!k.n) return;
      const p = { i, how, n: k.n, words: k.words, norm: how === 'strict' ? s.slice(k.from[0], k.to[k.n - 1]).toLowerCase() : straight(fold(s.slice(k.from[0], k.to[k.n - 1]))) };
      if (how === 'any') {
        p.sorted = k.words.slice().sort().join(' ');
        k.words.forEach((a, x) => k.words.forEach((b, y) => { if (x !== y && !(two.get(a) && (two.get(a).get(b) || []).includes(p))) add(p, a, b); }));
      } else add(p, k.words[0], k.words[1]);
    };
    for (const g of groups || []) {
      if (g.on === false) continue;
      for (const text of g.terms) {
        const same = fold(text), had = at.get(same);
        if (had !== undefined) { if (!terms[had].groups.includes(g.name)) terms[had].groups.push(g.name); continue; }
        const i = terms.length, what = kind(text);
        at.set(same, i);
        terms.push({ text, kind: what, groups: [g.name] });
        for (const [k, norm] of keys(text)) put(byKey, k + '\u0001' + norm, i);
        if (what === 'number') {
          for (const d of new Set([text.replace(/\D/g, ''), phone(text), french(phone(text))])) { put(nums, d, i); most = Math.max(most, d.length); }
        } else if (what === 'email') sequence(i, text, 'strict');
        else if (what === 'domain' || what === 'url') {
          const a = address(text);
          sequence(i, a, what === 'domain' ? 'strict' : 'exact');
          // "société.example" is also written xn--….
          if (!ASCII.test(a)) try { const h = new URL('http://' + a).hostname; if (h !== a && what === 'domain') sequence(i, h, 'strict'); } catch (_) {}
        } else if (what === 'name') sequence(i, text, 'any');
        else if (what === 'phrase') {
          sequence(i, text, 'phrase');
          const bank = fold(text).replace(/ /g, '');
          if (/^[a-z]{2}\d{2}[a-z0-9]{11,30}$/.test(bank)) { sequence(i, bank, 'exact'); sequence(i, bank.replace(/(.{4})(?=.)/g, '$1 '), 'phrase'); }
        } else {
          const ua = /^(ua-\d+)-\d+$/i.exec(text.trim());
          sequence(i, ua ? ua[1] : text, 'exact');
          if (/^[a-z]{2}\d{2}[a-z0-9]{11,30}$/i.test(text.trim())) sequence(i, text.trim().replace(/(.{4})(?=.)/g, '$1 '), 'phrase');
        }
      }
    }

    // The signs between words a and b let a name, or a number, go on.
    const near = (s, tok, a, b) => { for (let k = a; k < b; k++) if (tok.from[k + 1] - tok.to[k] > GAP) return false; return true; };
    // Another letter, or the rest of a longer address, against the match.
    const edged = (s, from, to) => {
      const b = s[from - 1], a = s[to];
      if (b && (b === '-' || b === '_' || b === '+') && ALNUM.test(s[from - 2] || '')) return false;
      return !(a && (a === '.' || a === '-') && ALNUM.test(s[to + 1] || ''));
    };
    function fits(p, s, tok, k) {
      const z = k + p.n - 1;
      if (z >= tok.n) return false;
      if (p.how === 'any') return near(s, tok, k, z) && (p.n === 2 || tok.words.slice(k, z + 1).sort().join(' ') === p.sorted);
      for (let j = 2; j < p.n; j++) if (tok.words[k + j] !== p.words[j]) return false;
      if (p.how === 'phrase') return near(s, tok, k, z);
      const from = tok.from[k], to = tok.to[z], own = s.slice(from, to);
      if (p.how === 'exact') return p.n === 1 || straight(plain(own)) === p.norm;
      // "jane@acme.example" is not in "x.jane@acme.example"; a domain is in
      // the address of its subdomains.
      return own.toLowerCase() === p.norm && edged(s, from, to) && !(p.norm.includes('@') && s[from - 1] === '.' && ALNUM.test(s[from - 2] || ''));
    }
    // A number written in groups: every run of them is looked up whole.
    const BETWEEN = /^[^\S\r\n]?[().\-/+]?[^\S\r\n]?\(?$/;
    function numbers(s, tok, k, found) {
      const prev = s[tok.from[k] - 1], start = tok.from[k] - (prev === '+' || prev === '(' ? 1 : 0);
      let d = '';
      for (let z = k; z < tok.n && z < k + 10 && tok.digits[z]; z++) {
        if (z > k) {
          const gap = s.slice(tok.to[z - 1], tok.from[z]);
          if (gap.length > 4 || !(BETWEEN.test(gap) || gap === ') ')) return;
          // The "(0)" of an international number is not dialled with it.
          if (tok.words[z] === '0' && s[tok.from[z] - 1] === '(' && s[tok.to[z]] === ')' && (prev === '+' || d.startsWith('00'))) continue;
        }
        d += tok.words[z];
        if (d.length > most + 3) return;
        if (d.length < 6) continue;
        const own = nums.get(d), other = french(phone(d)), more = other !== d ? nums.get(other) : null;
        for (const i of own || []) found(i, start, tok.to[z]);
        for (const i of more || []) if (!own || !own.includes(i)) found(i, start, tok.to[z]);
      }
    }
    // tell(i, from, to): term i is written between these two places.
    function scan(text, tell) {
      if (!terms.length || !text) return;
      const s = String(text), tok = words(s), past = new Map();
      // "Jeanne Martin Jeanne" is that name once.
      const found = (i, from, to) => { if ((past.get(i) || 0) <= from) { past.set(i, to); tell(i, from, to); } };
      for (let k = 0; k < tok.n; k++) {
        const w = tok.words[k], a = one.get(w), m = two.get(w), b = m && k + 1 < tok.n ? m.get(tok.words[k + 1]) : undefined;
        if (a) for (const p of a) if (fits(p, s, tok, k)) found(p.i, tok.from[k], tok.to[k]);
        if (b) for (const p of b) if (fits(p, s, tok, k)) found(p.i, tok.from[k], tok.to[k + p.n - 1]);
        if (most && tok.digits[k]) numbers(s, tok, k, found);
      }
    }
    return { terms, scan, keyed: (k, norm) => byKey.get(k + '\u0001' + norm) || [] };
  }

  /* ---- Lists ---- */
  const cut = (s, n) => String(s).replace(/[\u0000-\u001f\u007f\u2028\u2029]+/g, ' ').replace(/\s+/g, ' ').trim().slice(0, n);
  const blank = () => ({ groups: [], searches: [] });
  const count = (list) => list.groups.reduce((n, g) => n + g.terms.length, 0);
  /* Terms added to a case, in place. -> { added, had, short, long, full }: how
     many were taken, were there already, were refused and why. */
  function add(list, name, terms) {
    const said = { added: 0, had: 0, short: 0, long: 0, full: 0 }, own = cut(name, NAME_MAX);
    let g = list.groups.find(x => x.name === own), room = TERMS_MAX - count(list);
    const has = new Set(g ? g.terms.map(fold) : []);
    for (const t of terms) {
      const text = cut(t, TERM_MAX + 1), k = fold(text);
      if (!text) continue;
      if (text.length > TERM_MAX) { said.long++; continue; }
      if (short(text)) { said.short++; continue; }
      if (has.has(k)) { said.had++; continue; }
      if (room < 1 || (!g && list.groups.length >= GROUPS_MAX)) { said.full++; continue; }
      if (!g) list.groups.push(g = { name: own, on: true, terms: [] });
      g.terms.push(text); has.add(k); room--; said.added++;
    }
    return said;
  }
  // A search under a name; the same name again replaces it. false: no room.
  function keepSearch(list, name, q) {
    const n = cut(name, NAME_MAX), query = cut(q, QUERY_MAX);
    if (!n || !query) return false;
    const had = list.searches.find(x => fold(x.name) === fold(n));
    if (had) { had.name = n; had.q = query; return true; }
    if (list.searches.length >= SEARCHES_MAX) return false;
    list.searches.push({ name: n, q: query });
    return true;
  }
  // The name of another case: the two become one.
  function rename(list, from, name) {
    const to = cut(name, NAME_MAX), own = list.groups.find(x => x.name === from), other = list.groups.find(x => x !== own && x.name === to);
    if (!own || to === from) return;
    if (!other) { own.name = to; return; }
    list.groups = list.groups.filter(x => x !== own);
    add(list, to, own.terms);
  }
  // Whatever was stored or imported, only what has the right shape is read.
  function clean(o) {
    const list = blank(), arr = (x) => (Array.isArray(x) ? x : []);
    const said = { added: 0, had: 0, short: 0, long: 0, full: 0, searches: 0 };
    if (!o || typeof o !== 'object') return { list, said };
    for (const g of arr(o.groups)) {
      if (!g || typeof g !== 'object') continue;
      const s = add(list, typeof g.name === 'string' ? g.name : '', arr(g.terms).filter(t => typeof t === 'string'));
      for (const k of Object.keys(s)) said[k] += s[k];
      const own = list.groups.find(x => x.name === cut(typeof g.name === 'string' ? g.name : '', NAME_MAX));
      if (own && g.on === false) own.on = false;
    }
    for (const q of arr(o.searches)) if (q && typeof q.name === 'string' && typeof q.q === 'string' && keepSearch(list, q.name, q.q)) said.searches++;
    return { list, said };
  }
  /* What was typed or pasted: a term per line, or between semicolons and tabs.
     Not commas, which "Martin, Jeanne" has. A line "# Name" opens a case.
     -> [{ name, terms }], name null before the first of these lines. */
  function parse(text) {
    const out = [{ name: null, terms: [] }];
    for (const line of String(text || '').replace(/^\ufeff/, '').split(/[\r\n\u2028\u2029]+/)) {
      const h = /^\s*#\s+(.+)$/.exec(line);
      if (h) { out.push({ name: cut(h[1], NAME_MAX), terms: [] }); continue; }
      out[out.length - 1].terms.push(...line.split(/[;\t]/).map(t => t.trim().replace(/^"(.*)"$/, '$1')).filter(Boolean));
    }
    return out.filter(g => g.terms.length);
  }
  const write = (list) => JSON.stringify({ format: 'waytrace-terms', v: 1, groups: list.groups, searches: list.searches }, null, 2) + '\n';
  /* A file read into a list, in place: one written here, or lines of text.
     null when it is neither. */
  function read(list, text, name) {
    const raw = String(text || '').replace(/^\ufeff/, ''), said = { added: 0, had: 0, short: 0, long: 0, full: 0, searches: 0 };
    let o = null;
    if (/^\s*[{[]/.test(raw)) {
      try { o = JSON.parse(raw); } catch (_) { return null; }
      if (!o || o.format !== 'waytrace-terms') return null;
    } else if (raw.includes('\u0000')) return null;
    const groups = o ? (Array.isArray(o.groups) ? o.groups : []).filter(g => g && typeof g === 'object').map(g => ({ name: typeof g.name === 'string' ? g.name : '', on: g.on, terms: (Array.isArray(g.terms) ? g.terms : []).filter(t => typeof t === 'string') })) : parse(raw);
    for (const g of groups) {
      const own = cut(g.name === null ? name || '' : g.name, NAME_MAX), fresh = !list.groups.some(x => x.name === own);
      const s = add(list, own, g.terms);
      for (const k of Object.keys(s)) said[k] += s[k];
      const now = list.groups.find(x => x.name === own);
      if (fresh && now && g.on === false) now.on = false;
    }
    if (o) for (const q of Array.isArray(o.searches) ? o.searches : []) if (q && typeof q.name === 'string' && typeof q.q === 'string' && keepSearch(list, q.name, q.q)) said.searches++;
    return said;
  }

  /* ---- The storage ----
     Read again before each change: another tab may have written. damaged:
     something is there that cannot be read; it is left until the next save. */
  function open(storage) {
    const box = { key: KEY, damaged: false, list, save, clear };
    function list() {
      let raw = null, o = null;
      box.damaged = false;
      try { raw = storage.getItem(KEY); } catch (_) {}
      if (!raw) return blank();
      try { o = JSON.parse(raw); } catch (_) {}
      box.damaged = !o || typeof o !== 'object' || o.v !== 1 || !Array.isArray(o.groups);
      return clean(o).list;
    }
    // false when the browser refuses (a private window, no room left).
    function save(l) {
      try {
        if (l.groups.length || l.searches.length) storage.setItem(KEY, JSON.stringify({ v: 1, groups: l.groups, searches: l.searches }));
        else storage.removeItem(KEY);
        return true;
      } catch (_) { return false; }
    }
    function clear() { try { storage.removeItem(KEY); return storage.getItem(KEY) === null; } catch (_) { return false; } }
    list();
    return box;
  }

  return { open, compile, keys, phone, fold, kind, short, parse, add, rename, keepSearch, read, write, clean, count, blank, KEY, TERM_MAX, NAME_MAX, TERMS_MAX };
})();
if (typeof module !== 'undefined') module.exports = Terms;
