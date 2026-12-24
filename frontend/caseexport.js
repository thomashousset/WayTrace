'use strict';
/* ===== THE WORK, TAKEN ELSEWHERE =====
   What the reader chose, written for a report: Markdown, or a sheet to print.
   What a value is, when it was first and last read, in how many captures, what
   became of it, the captures that show it, and the reader's own note.

   Built here and nowhere else: the file carries the notes of the case file,
   which never leave the browser, and a report saved as one HTML file has no
   server to ask.

     const made = await CaseExport.build('report', x);
     new Blob(made.parts)

   x: { scan, list, total, pick, by, tlp, notes, review(f), value(f), label(cat),
        state(f), word(f), say(f), proof(f), cats, skipped, aside, failed,
        noted(f), t, plural, num, lang, version, now, pause } (_exportInput in app.js) */
const CaseExport = (() => {
  const LINE_BREAKS = /[\r\n\v\f\u0085\u2028\u2029]+/g;

  // Text any reader of JSON accepts: a NUL and half of a character, which many
  // refuse, become the mark of what could not be written.
  const _whole = (v) => String(v == null ? '' : v).replace(/[\ud800-\udfff]/gu, '\ufffd');
  const clean = (v) => _whole(v).replace(/\u0000/g, '\ufffd');
  // What a page can hold and nobody would see: controls, and the marks that
  // turn the direction of a line.
  const visible = (v) => _whole(v).replace(/[\u0000-\u0008\u000e-\u001f\u007f-\u0084\u0086-\u009f\u200e\u200f\u202a-\u202e\u2066-\u2069]/g, c => `[U+${c.charCodeAt(0).toString(16).toUpperCase().padStart(4, '0')}]`);
  const say = (x, key, vars) => x.plural(x.t(key).replace(/\{(\w+)\}/g, (m, k) => (vars && k in vars ? vars[k] : m)));

  /* ---- Dates ---- */
  // "20120823001148" as an instant, or '' when it is not one.
  function instant(ts) {
    const m = /^(\d{4})(\d\d)(\d\d)(\d\d)(\d\d)(\d\d)$/.exec(String(ts || ''));
    if (!m) return '';
    const iso = `${m[1]}-${m[2]}-${m[3]}T${m[4]}:${m[5]}:${m[6]}.000Z`, d = new Date(iso);
    return !isNaN(d) && d.toISOString() === iso ? iso : '';
  }
  function moment(v) {              // an ISO date of the scan or of the browser
    const s = String(v || ''), d = new Date(/Z$|[+-]\d\d:?\d\d$/.test(s) ? s : s + 'Z');
    return s && !isNaN(d) ? d.toISOString() : '';
  }
  const readable = (iso) => iso.slice(0, 10) + ' ' + iso.slice(11, 19) + ' UTC';

  /* ---- What is known of a finding ----
     first and last are captures, { at, url, href }. whole: every capture that
     shows the value is known, so the two bound them all and n counts them.
     A report from before that list has one dated capture, and months. */
  const _capture = (x, n) => {
    const r = x.scan.pages[n - 1];
    return r ? { at: instant(r[0]), url: String(r[1]), href: r[2] || `https://web.archive.org/web/${r[0]}/${r[1]}` } : null;
  };
  function seen(f, x) {
    const m = f.metadata || {}, out = { first: null, last: null, n: Number(f.occurrences) || 1, whole: false };
    if (Array.isArray(x.scan.pages) && typeof m.pages === 'string' && m.pages) {
      const runs = m.pages.split(',').map(r => r.split('-').map(Number)), end = runs[runs.length - 1];
      out.first = _capture(x, runs[0][0]); out.last = _capture(x, end[end.length - 1]);
      out.n = runs.reduce((k, r) => k + r[r.length - 1] - r[0] + 1, 0);
      out.whole = !!(out.first && out.last && out.first.at && out.last.at && out.first.at <= out.last.at);
    }
    if (!out.first && m.source_url) {
      const w = /\/web\/(\d{14})[a-z_]*\/(.+)$/.exec(m.source_url) || /[?&]from=(\d{14})(?:&|$)/.exec(m.source_url) || [];
      out.first = out.last = { at: instant(w[1]), url: w[2] || '', href: m.source_url };
    }
    return out;
  }
  // The captures to open: the first, the last, the one that settles the state.
  function captures(f, x, s) {
    const out = [], day = (c) => c.at.slice(0, 10), add = (role, d, href, at) => { if (!out.some(c => c.href === href)) out.push({ role, day: d, href, at: at || '' }); };
    if (s.first) add(!s.whole ? 'dated' : s.n > 1 ? 'first' : 'only', day(s.first), s.first.href, s.first.at);
    if (s.whole) add('last', day(s.last), s.last.href, s.last.at);
    const proof = x.proof(f), st = x.state(f);
    if (proof) add(['removed', 'page_gone', 'unread'].includes(st) ? st : 'proof', (f.metadata && f.metadata.presence_at) || '', proof);
    return out.filter(c => LINKED.test(c.href));
  }
  function seenSay(f, x, s) {
    const a = String(f.first_seen || ''), b = String(f.last_seen || '');
    if (s.whole) return s.n === 1 ? say(x, 'ce.seen1', { a: readable(s.first.at) }) : say(x, 'ce.seen', { a: readable(s.first.at), b: readable(s.last.at), n: x.num(s.n) });
    if (!a) return x.t('ce.undated');
    return say(x, b && b !== a ? 'ce.seen_m' : 'ce.seen_m1', { a, b, n: x.num(s.n) });
  }
  // The page's own sentence, after its word where the sentence does not say it.
  function stateSay(f, x) {
    const st = x.state(f);
    return st === 'unknown' ? x.t('ce.unknown') : (st === 'present' || st === 'quiet' ? '' : x.word(f) + '. ') + x.say(f);
  }
  // What the scan noted beside the value: a type, an account, a hash.
  const NOTED_PARTS = 5, NOTED_CHARS = 160;
  const _cutAt = (v, n) => { const flat = visible(v).replace(LINE_BREAKS, ' '); return flat.length > n ? flat.slice(0, n).replace(/[\ud800-\udbff]$/, '') + '\u2026' : flat; };
  function noted(f, x) {
    const list = x.noted(f);
    return list.length ? [x.t('ce.noted') + ' ', ...list.flatMap(([name, parts], i) => [(i ? (x.lang === 'fr' ? '\u00a0; ' : '; ') : '') + name + (parts.length ? ' ' : ''),
      ...parts.slice(0, NOTED_PARTS).flatMap((p, k) => [k ? ', ' : '', { c: _cutAt(p, NOTED_CHARS) }]), parts.length > NOTED_PARTS ? ` (+${x.num(parts.length - NOTED_PARTS)})` : ''])] : null;
  }

  /* ---- Addresses ---- */
  // The only addresses that become links: the archives', never the target's.
  const LINKED = /^https:\/\/(?:web\.archive\.org|index\.commoncrawl\.org)\//;
  // As RFC 3986 writes them: what a page left raw is percent-encoded.
  const encoded = (u) => clean(u).replace(/%(?![0-9a-f]{2})/gi, '%25').replace(/[^A-Za-z0-9\-._~:/?#@!$&'()*+,;=%]/gu, c => encodeURIComponent(c));

  /* ---- The scan: what was read, and what was not ----
     Lists of lines, a line being text and pieces: { c } is written as code,
     { a, s } a link. */
  const _day = (iso) => String(iso || '').slice(0, 10);
  function scope(x) {
    const s = x.scan, m = s.meta || {}, out = [], pages = Array.isArray(s.pages) ? s.pages : null;
    const done = moment(s.completed_at || s.created_at), src = m.sources || [m.source === 'commoncrawl' ? 'commoncrawl' : 'wayback'];
    out.push([x.t('ce.domain') + ' ', { c: s.domain }]);
    if (done) out.push([say(x, 'ce.scan', { d: readable(done) })]);
    out.push([x.t(src.length > 1 ? 'ce.src.both' : src[0] === 'commoncrawl' ? 'ce.src.commoncrawl' : 'ce.src.wayback')]);
    const read = _read(x);
    if (read != null) out.push([m.total_snapshots_found ? say(x, 'ce.read_of', { a: x.num(read), b: x.num(m.total_snapshots_found) }) : say(x, 'ce.read_n', { a: x.num(read) })]);
    if (pages && m.pages_same_content) out.push([say(x, 'ce.read_same', { n: x.num(m.pages_same_content) })]);
    const a = pages && pages.length ? _day(instant(pages[0][0])) : m.date_first_seen, b = pages && pages.length ? _day(instant(pages[pages.length - 1][0])) : m.last_read || m.date_last_seen;
    if (a && b) out.push([say(x, 'ce.span', { a, b })]);
    out.push([say(x, 'ce.pick.' + x.pick, { n: x.num(x.list.length), m: x.num(x.total) })]);
    if (x.aside) out.push([say(x, 'ce.aside', { n: x.num(x.aside) })]);
    if ((x.skipped || []).length) out.push([say(x, 'ce.skipped', { c: x.skipped.map(x.label).join(', ') })]);
    return out;
  }
  function _read(x) {
    const m = x.scan.meta || {};
    if (Array.isArray(x.scan.pages)) return x.scan.pages.length;
    return m.pages_scraped != null ? m.pages_scraped - (m.pages_unextracted || 0) : null;
  }
  function unread(x) {
    const m = x.scan.meta || {}, e = m.extraction || {}, out = [];
    const add = (n, key) => { if (n > 0) out.push([say(x, key, { n: x.num(n) })]); };
    const sum = (o) => Object.values(o || {}).reduce((k, v) => k + (Number(v) || 0), 0);
    const chosen = m.snapshots_analyzed || 0, asked = m.pages_attempted != null ? m.pages_attempted : chosen;
    if (m.total_snapshots_found) add(m.total_snapshots_found - (_read(x) || 0), 'ce.un.index');
    add((m.pages_failed || 0) - (m.pages_blocked || 0) - (m.pages_abandoned || 0), 'ce.un.gaps');
    add(m.pages_blocked, 'ce.un.blocked');
    add(m.pages_abandoned, 'ce.un.abandoned');
    add(chosen - asked, 'ce.un.time');
    add(m.pages_unextracted, 'ce.un.extract');
    add(sum(m.pages_inconclusive), 'ce.un.shown');
    add(m.pages_truncated, 'rp.cut.download');
    add(e.pages_truncated, 'rp.cut.truncated');
    add(e.pages_partial, 'rp.cut.partial');
    add(sum(e.dropped_values), 'rp.cut.dropped');
    if (m.narrow_sample) out.push([x.t('ce.un.narrow')]);
    if (m.index_stale) out.push([x.t('rp.stale_noage')]);
    if (x.failed) out.push([x.failed]);
    if (Array.isArray(m.categories_searched)) {
      const on = new Set(m.categories_searched), left = x.cats.filter(c => !on.has(c));
      if (left.length) out.push([say(x, 'ce.un.cats', { c: left.map(x.label).join(', ') })]);
    }
    return out;
  }

  /* ===== The report =====
     Blocks: [heading, level, line], [list, lines], [text, line], [value, text]
     and [quote, lines], written as Markdown or as HTML. */
  const HEADING_MAX = 80;
  // A note is the reader's, and often quotes the target: an address in it is
  // written as code, so that no Markdown reader turns it into a link.
  function prose(text) {
    const out = [];
    for (const part of visible(text).split(/(\s+)/)) {
      const m = /:\/\/|@|www\.|[\p{L}\d]\.[\p{L}]{2}/iu.test(part) && /^([("'«]*)(.*?)([)"'».,;:!?]*)$/u.exec(part);
      if (m && m[2]) out.push(m[1], { c: m[2] }, m[3]); else out.push(part);
    }
    return out.filter(p => p !== '');
  }
  function* report(x) {
    const s = x.scan, made = moment(x.now), mark = TLP[x.tlp], by = clean(x.by).trim();
    yield ['heading', 1, [x.t('ce.title') + ' ', { c: s.domain }]];
    yield ['list', [mark ? [say(x, 'ce.mark', { m: mark.name })] : null, by ? [x.t('ce.by') + ' ', ...prose(by)] : null,
      [say(x, 'ce.made', { d: _day(made), v: x.version ? 'WayTrace ' + x.version : 'WayTrace' })]].filter(Boolean)];
    yield ['heading', 2, [x.t('ce.h.read')]];
    yield ['list', scope(x)];
    const not = unread(x);
    if (not.length) { yield ['heading', 2, [x.t('ce.h.unread')]]; yield ['list', not]; }
    yield ['heading', 2, [x.t('ce.h.found')]];
    if (!x.list.length) yield ['text', [x.t('ce.nothing')]];
    // By category, in the order the list has them: the reader's own sort.
    const groups = new Map();
    for (const f of x.list) { if (!groups.has(f.category)) groups.set(f.category, []); groups.get(f.category).push(f); }
    let k = 0;
    for (const [cat, list] of groups) {
      yield ['heading', 3, [x.label(cat)]];
      for (const f of list) yield* finding(f, x, ++k);
    }
    yield ['heading', 2, [x.t('ce.h.limits')]];
    yield ['list', [1, 2, 3, 4, 5, 6, 7].map(n => [x.t('ce.limit' + n)])];
  }
  function* finding(f, x, k) {
    const v = visible(x.value(f)), s = seen(f, x), lines = [], r = x.review(f), had = captures(f, x, s);
    // A value that fits is the heading. A long one, one of several lines, and
    // one that starts as a formula some Markdown readers run ("= …", "$= …")
    // stand in a block of their own, whole.
    const own = v.length > HEADING_MAX || v.search(LINE_BREAKS) >= 0 || /^\s*\$?=/.test(v);
    const short = v.replace(LINE_BREAKS, ' ').replace(/^[\s$=]+/, '').slice(0, HEADING_MAX - 20).replace(/[\ud800-\udbff]$/, '').trim() + '…';
    yield ['heading', 4, [`${k}. `, { c: own ? short : v }]];
    if (own) yield ['value', v];
    lines.push([seenSay(f, x, s)], [stateSay(f, x)]);
    if (s.first && s.first.url) {
      const more = s.whole && s.last.url !== s.first.url;
      lines.push([x.t('ce.on') + ' ', { c: visible(s.first.url) }, ...(more ? [x.t('ce.on_last') + ' ', { c: visible(s.last.url) }] : [])]);
    }
    const also = noted(f, x);
    if (also) lines.push(also);
    if (had.length) lines.push([x.t('ce.caps') + ' ', ...had.flatMap((c, i) => [i ? ', ' : '', { a: c.href, s: x.t('ce.c.' + c.role) + (c.day ? ', ' + c.day : '') }])]);
    if (r && r.s && r.s !== x.pick) lines.push([say(x, 'ce.case', { s: x.t('cf.' + r.s).toLowerCase() })]);
    yield ['list', lines];
    if (r && r.n && x.notes) yield ['quote', [[x.t('ce.note')], ...clean(r.n).split(/\r\n|[\r\n\u2028\u2029]/).map(prose)]];
  }

  /* ---- Markdown ---- */
  // A value as inline code: nothing in it is markup, and a fence longer than
  // its longest run of backticks cannot be closed by it.
  function mdCode(value) {
    const text = String(value == null ? '' : value).replace(LINE_BREAKS, ' ');
    const longest = (text.match(/`+/g) || []).reduce((n, run) => Math.max(n, run.length), 0);
    const fence = '`'.repeat(longest + 1);
    // A code span drops one space on each side when it has one on both: that
    // is what keeps a value's own first or last backtick apart from the fence,
    // and it must not eat the spaces of a value that has them.
    const pad = (text === '' || text[0] === '`' || text.endsWith('`')
      || (text[0] === ' ' && text.endsWith(' '))) ? ' ' : '';
    return fence + pad + text + pad + fence;
  }
  // A label, or a sentence, kept as text and on one line: what Markdown, HTML
  // and Obsidian act on is escaped (==marks==, %%comments%%, $formulas$).
  function mdText(value) {
    return String(value == null ? '' : value)
      .replace(LINE_BREAKS, ' ')
      .replace(/[\\`*_{}\[\]<>|~&!#$^]/g, '\\$&')
      .replace(/==|%%/g, m => '\\' + m[0] + '\\' + m[1]);
  }
  const _mdLink = (href) => encoded(href).replace(/[()*_~$'!]/g, c => '%' + c.charCodeAt(0).toString(16).toUpperCase());
  const _mdLine = (line) => line.map(p => (typeof p === 'string' ? mdText(p) : p.c != null ? mdCode(p.c) : `[${mdText(p.s)}](${_mdLink(p.a)})`)).join('');
  const MARKDOWN = {
    heading: (level, line) => '#'.repeat(level) + ' ' + _mdLine(line),
    text: (line) => _mdLine(line),
    list: (lines) => lines.map(l => '- ' + _mdLine(l)).join('\n'),
    quote: (lines) => lines.map((l, i) => ('> ' + _mdLine(l).replace(/^(\s*)([-+=])/, '$1\\$2') + (i < lines.length - 1 ? '  ' : '')).replace(/^>\s+$/, '>')).join('\n'),
    value: (text) => { const fence = '`'.repeat((text.match(/`+/g) || []).reduce((n, run) => Math.max(n, run.length), 2) + 1); return `${fence}text\n${text.replace(/\r\n|[\r\v\f\u0085\u2028\u2029]/g, '\n')}\n${fence}`; },
  };
  /* ---- HTML, for the sheet that is printed ---- */
  const _esc = (v) => String(v).replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
  const _htmlLine = (line) => line.map(p => (typeof p === 'string' ? _esc(p) : p.c != null ? `<code>${_esc(p.c)}</code>` : `<a href="${_esc(encoded(p.a))}">${_esc(p.s)}</a>`)).join('');
  const HTML = {
    heading: (level, line) => `<h${level}>${_htmlLine(line)}</h${level}>`,
    text: (line) => `<p>${_htmlLine(line)}</p>`,
    list: (lines) => `<ul>${lines.map(l => `<li>${_htmlLine(l)}</li>`).join('')}</ul>`,
    quote: (lines) => `<blockquote>${lines.map(l => `<p>${_htmlLine(l)}</p>`).join('')}</blockquote>`,
    value: (text) => `<pre>${_esc(text)}</pre>`,
  };
  const written = (as, end) => function* (x) { for (const [kind, ...rest] of report(x)) yield as[kind](...rest) + end; };

  // The markings of TLP 2.0.
  const TLP = Object.fromEntries(['clear', 'green', 'amber', 'amber+strict', 'red'].map(k => [k, { name: 'TLP:' + k.toUpperCase() }]));

  /* ---- Building a file ----
     A few milliseconds at a time: twenty thousand values take a second or two,
     and the tab answers meanwhile. */
  const FORMATS = {
    report: { make: written(MARKDOWN, '\n\n'), ext: 'md', mime: 'text/markdown' },
    sheet: { make: written(HTML, '\n'), ext: 'html', mime: 'text/html' },
  };
  const SLICE_MS = 12;
  async function build(format, x) {
    const steps = FORMATS[format].make(x), body = [], clock = () => (typeof performance !== 'undefined' ? performance.now() : Date.now());
    let t0 = clock();
    for (;;) {
      const r = steps.next();
      if (r.done) return { parts: body, ext: FORMATS[format].ext, mime: FORMATS[format].mime };
      if (r.value) body.push(r.value);
      if (clock() - t0 > SLICE_MS) { await x.pause(); t0 = clock(); }
    }
  }

  return { build, mdCode, mdText, FORMATS };
})();
if (typeof module !== 'undefined') module.exports = CaseExport;
