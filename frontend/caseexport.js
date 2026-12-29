'use strict';
/* ===== THE WORK, TAKEN ELSEWHERE =====
   What the reader chose, written for a report (Markdown, or a sheet to print)
   or for the two formats threat intelligence is exchanged in: a STIX 2.1
   bundle, a MISP event. The same facts in all of them: what a value is, when
   it was first and last read, in how many captures, what became of it, the
   captures that show it.

   Built here and nowhere else: these files carry the notes of the case file,
   which never leave the browser, and a report saved as one HTML file has no
   server to ask. docs/SCHEMA.md says what each kind of value becomes.

   A value read in an archived page is an observation, not a sign of
   compromise: no indicator, no malicious-activity, to_ids is false.

     const made = await CaseExport.build('stix', x);
     new Blob(made.parts)
     CaseExport.cite(findings, x)       // the proof of each one, as plain text

   x: { scan, list, total, pick, by, tlp, notes, review(f), value(f), label(cat),
        state(f), word(f), say(f), proof(f), cats, skipped, aside, failed,
        noted(f), t, plural, num, lang, version, now, pause } (_exportInput in app.js) */
const CaseExport = (() => {
  const LINE_BREAKS = /[\r\n\v\f\u0085\u2028\u2029]+/g;
  const MASKED = /\*{4}/;          // a secret the scan masked: no address, no account

  // Text any reader of JSON accepts: a NUL and half of a character, which many
  // refuse, become the mark of what could not be written.
  const _whole = (v) => String(v == null ? '' : v).replace(/[\ud800-\udfff]/gu, '\ufffd');
  const clean = (v) => _whole(v).replace(/\u0000/g, '\ufffd');
  // What a page can hold and nobody would see: controls, and the marks that
  // turn the direction of a line.
  const visible = (v) => _whole(v).replace(/[\u0000-\u0008\u000e-\u001f\u007f-\u0084\u0086-\u009f\u200e\u200f\u202a-\u202e\u2066-\u2069]/g, c => `[U+${c.charCodeAt(0).toString(16).toUpperCase().padStart(4, '0')}]`);
  const say = (x, key, vars) => x.plural(x.t(key).replace(/\{(\w+)\}/g, (m, k) => (vars && k in vars ? vars[k] : m)));

  /* ---- Identifiers ----
     UUIDv5 (RFC 4122): SHA-1 of a namespace and a name. Worked out here, for
     crypto.subtle is missing from an instance opened over plain http. */
  function utf8(s) {
    const out = [];
    for (const ch of s) {
      const c = ch.codePointAt(0);
      if (c < 0x80) out.push(c);
      else if (c < 0x800) out.push(0xc0 | c >> 6, 0x80 | c & 63);
      else if (c < 0x10000) out.push(0xe0 | c >> 12, 0x80 | c >> 6 & 63, 0x80 | c & 63);
      else out.push(0xf0 | c >> 18, 0x80 | c >> 12 & 63, 0x80 | c >> 6 & 63, 0x80 | c & 63);
    }
    return out;
  }
  function sha1(bytes) {
    const n = bytes.length, words = new Int32Array(((n + 8 >> 6) + 1) * 16), w = new Int32Array(80);
    for (let i = 0; i < n; i++) words[i >> 2] |= bytes[i] << 24 - (i & 3) * 8;
    words[n >> 2] |= 0x80 << 24 - (n & 3) * 8;
    words[words.length - 1] = n * 8;
    const h = [0x67452301, 0xefcdab89 | 0, 0x98badcfe | 0, 0x10325476, 0xc3d2e1f0 | 0];
    for (let at = 0; at < words.length; at += 16) {
      let [a, b, c, d, e] = h;
      for (let i = 0; i < 80; i++) {
        if (i < 16) w[i] = words[at + i];
        else { const x = w[i - 3] ^ w[i - 8] ^ w[i - 14] ^ w[i - 16]; w[i] = x << 1 | x >>> 31; }
        const f = i < 20 ? (b & c | ~b & d) + 0x5a827999 : i < 40 ? (b ^ c ^ d) + 0x6ed9eba1
          : i < 60 ? (b & c | b & d | c & d) + 0x8f1bbcdc : (b ^ c ^ d) + 0xca62c1d6;
        const next = (a << 5 | a >>> 27) + f + e + w[i] | 0;
        e = d; d = c; c = b << 30 | b >>> 2; b = a; a = next;
      }
      [a, b, c, d, e].forEach((v, i) => { h[i] = h[i] + v | 0; });
    }
    return h.map(v => (v >>> 0).toString(16).padStart(8, '0')).join('');
  }
  const _ns = new Map();
  function uuid5(namespace, name) {
    if (!_ns.has(namespace)) _ns.set(namespace, namespace.replace(/-/g, '').match(/../g).map(p => parseInt(p, 16)));
    const h = sha1(_ns.get(namespace).concat(utf8(name)));
    return `${h.slice(0, 8)}-${h.slice(8, 12)}-5${h.slice(13, 16)}-${(parseInt(h[16], 16) & 3 | 8).toString(16)}${h.slice(17, 20)}-${h.slice(20, 32)}`;
  }
  // The namespace STIX 2.1 sets for its observables, and WayTrace's own for
  // everything else: the standard forbids the first one there.
  const OBSERVABLE_NS = '00abedb4-aa42-466c-9c01-fed23315a9b7', OWN_NS = 'f277ccc9-c88b-420b-93d5-88891f197f43';
  // The canonical JSON the standard hashes (RFC 8785): keys sorted, no space.
  const canonical = (v) => (v && typeof v === 'object' && !Array.isArray(v)
    ? '{' + Object.keys(v).sort().map(k => JSON.stringify(k) + ':' + canonical(v[k])).join(',') + '}' : JSON.stringify(v));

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
    return r ? { at: instant(r[0]), url: String(r[1]), href: link(x, r[2] || (x.invented ? '/s/demo/web/' : 'https://web.archive.org/web/') + r[0] + '/' + r[1]) } : null;
  };
  // The captures of the sample report open on the instance (Demo.inFile).
  const link = (x, href) => (x.link ? x.link(href) : href);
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
      out.first = out.last = { at: instant(w[1]), url: w[2] || '', href: link(x, m.source_url) };
    }
    return out;
  }
  // The captures to open: the first, the last, the one that settles the state.
  function captures(f, x, s) {
    const out = [], day = (c) => c.at.slice(0, 10), add = (role, d, href, at) => { if (!out.some(c => c.href === href)) out.push({ role, day: d, href, at: at || '' }); };
    if (s.first) add(!s.whole ? 'dated' : s.n > 1 ? 'first' : 'only', day(s.first), s.first.href, s.first.at);
    if (s.whole) add('last', day(s.last), s.last.href, s.last.at);
    const proof = link(x, x.proof(f)), st = x.state(f);
    if (proof) add(['removed', 'page_gone', 'unread'].includes(st) ? st : 'proof', (f.metadata && f.metadata.presence_at) || '', proof);
    return out.filter(c => (x.invented ? !!c.href : LINKED.test(c.href)));
  }
  function seenSay(f, x, s) {
    const a = String(f.first_seen || ''), b = String(f.last_seen || '');
    if (s.whole) return s.n === 1 ? say(x, 'ce.seen1', { a: readable(s.first.at) }) : say(x, 'ce.seen', { a: readable(s.first.at), b: readable(s.last.at), n: x.num(s.n) });
    if (!a) return x.t('ce.undated');
    // Up to 3.0, a scan counted occurrences: no number of captures to give.
    if (!Array.isArray(x.scan.pages) && !(x.scan.meta || {}).last_read) return say(x, b && b !== a ? 'ce.seen_mo' : 'ce.seen_m1o', { a, b });
    return say(x, b && b !== a ? 'ce.seen_m' : 'ce.seen_m1', { a, b, n: x.num(s.n) });
  }
  // Between which two days it came: the last capture of its page read without
  // it, and the first with it. Each day a link to its capture, an archive's.
  function appeared(f, x) {
    const n = (f.metadata || {}).appeared_after, without = Number.isInteger(n) && f.metadata.appeared === 'proved' && Array.isArray(x.scan.pages) ? _capture(x, n) : null;
    const s = without && seen(f, x);
    if (!without || !without.at || !s.whole || without.at >= s.first.at) return null;
    const day = (c) => (x.invented ? c.href : LINKED.test(c.href)) ? { a: c.href, s: c.at.slice(0, 10) } : c.at.slice(0, 10);
    return x.t('ce.appeared').split(/(\{[ab]\})/).map(p => (p === '{a}' ? day(without) : p === '{b}' ? day(s.first) : p)).filter(p => p !== '');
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
  const _HOST = /^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?=[a-z0-9-]*[a-z])[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/;
  function host(v) {
    let h = clean(v).trim().toLowerCase().replace(/\.$/, '');
    if (/[^\x00-\x7f]/.test(h)) try { h = new URL('http://' + h).hostname; } catch (_) { return ''; }
    return _HOST.test(h) ? h : '';
  }
  function url(v) {
    const m = /^([a-z][a-z0-9+.-]*:\/\/)([^/?#\s]+)([^\s]*)$/i.exec(clean(v).trim());
    if (!m || MASKED.test(v)) return '';
    let at = m[2];
    try { const u = new URL(m[0]); if (/[^\x00-\x7f]/.test(at)) at = u.host; if (!u.host) return ''; } catch (_) { return ''; }
    if (/[^A-Za-z0-9\-._~:@!$&'()*+,;=%[\]]/.test(at)) return '';
    const k = m[3].indexOf('#'), rest = k < 0 ? m[3] : m[3].slice(0, k + 1) + m[3].slice(k + 1).replace(/#/g, '%23');
    return m[1].toLowerCase() + at + encoded(rest);
  }
  function email(v) {
    const m = /^([A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+)*)@(.+)$/.exec(clean(v).trim());
    return m && !MASKED.test(v) && host(m[2]) ? m[1] + '@' + m[2] : '';
  }
  const _V4 = /^(?:(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(?:\.(?!$)|$)){4}$/;
  function ip(v) {
    const a = clean(v).trim();
    if (_V4.test(a)) return { k: 'ipv4', v: a };
    if (/^[0-9a-f:.]+$/i.test(a) && a.includes(':')) try { new URL('http://[' + a + ']/'); return { k: 'ipv6', v: a.toLowerCase() }; } catch (_) {}
    return null;
  }

  /* ---- What a finding is ----
     The things it names that both standards have a word for. Nothing for most
     categories: a tag id, a comment, a key, a path without its host are text.
     Nothing either where the thing would be a guess: the login "admin" of one
     site is not the "admin" of another, and an address WayTrace built to look
     something up was not read on the page. */
  const _address = {
    outgoing_links: (f) => f.value, iframe_sources: (f) => f.value, js_urls: (f) => f.value, rss_feeds: (f) => f.value,
    sitemaps_and_robots: (f) => f.value, social_profiles: (f) => f.value, favicons: (f) => f.value,
    github_repos: (f, m) => m.raw_url || f.value,
    // A path is an address once its page, or the index, says on which host.
    linked_documents: (f, m, s) => original(m.copy_url) || m.address || (/^\/(?!\/)/.test(f.value) && s.whole ? _origin(s.first.url) + f.value : f.value),
    sensitive_paths: (f, m) => original(m.copy_url),
  };
  const original = (archived) => (/^https:\/\/web\.archive\.org\/web\/\d+[a-z_]*\/(.+)$/.exec(archived || '') || [])[1] || '';
  const _origin = (u) => { try { return new URL(/^[a-z]+:\/\//i.test(u) ? u : 'http://' + u).origin; } catch (_) { return ''; } };
  function things(f, x, s) {
    const m = f.metadata || {}, v = String(f.value || ''), out = [];
    const add = (k, value, more) => { if (value) out.push({ k, v: value, ...more }); };
    if (MASKED.test(v)) return out;
    switch (f.category) {
      case 'emails': add('email', email(v)); break;
      case 'subdomains': add('host', host(v)); break;
      case 'darknet_addresses': if (/\.(?:onion|i2p)$/i.test(v)) add('host', host(v)); break;
      case 'external_resources': add('host', host(m.host)); break;
      // A policy allows a host, whatever the scheme and the port beside it.
      case 'csp_sources':
        if (m.kind === 'host') add('host', host(String(m.source || '').replace(/^[a-z][a-z0-9+.-]*:\/\//i, '').split(/[/:]/)[0]));
        else if (m.kind === 'report_endpoint') add('url', url(m.source));
        break;
      case 'related_domains': add('host', host(m.domain), { own: true, said: m.strength === 'declared' ? m.relation : '' }); break;
      // The bucket is in the host, or the host says nothing of whose it is.
      case 'cloud_buckets': { const h = host(v.split('/')[0]), name = String(m.bucket || '').split(':').pop().toLowerCase(); if (h && name && (h.startsWith(name + '.') || name.startsWith(h))) add('host', h); break; }
      // Under the domain of its network, as value_keys.py has it: "srv-files01" alone is in many offices.
      case 'internal_hosts': if (m.kind === 'suffix' && v.split('.').length > 2) add('host', host(v)); break;
      case 'internal_ips': { const a = ip(v); if (a) out.push(a); break; }
      case 'technologies': add('software', clean(m.technology || v), { version: clean(m.version || '') }); break;
      case 'js_libraries': add('software', clean(m.library), { version: clean(m.version || '') }); break;
      case 'cms_components': add('software', clean(m.slug), { version: clean(m.version || '') }); break;
      case 'messaging_handles': add('account', clean(m.handle), { on: clean(m.platform) }); break;
      default: if (_address[f.category]) add('url', url(_address[f.category](f, m, s)));
    }
    if (f.category === 'social_profiles' && out.length && m.handle && m.platform) {
      // The address of an account and nothing more: not a company page, not an invitation.
      const p = /^[a-z]+:\/\/[^/]+\/@?([^/?#]+)\/?$/i.exec(v);
      if (p && p[1] === m.handle && !['discord', 'youtube'].includes(m.platform)) add('account', clean(m.handle), { on: m.platform === 'x' ? 'twitter' : clean(m.platform) });
    }
    if (f.category === 'favicons' && /^[0-9a-f]{32}$/i.test(m.md5 || '') && /^[0-9a-f]{64}$/i.test(m.sha256 || '')) out.push({ k: 'file', md5: m.md5.toLowerCase(), sha256: m.sha256.toLowerCase() });
    return out;
  }

  /* ---- The scan: what was read, and what was not ----
     Lists of lines, a line being text and pieces: { c } is written as code,
     { a, s } a link. */
  const _day = (iso) => String(iso || '').slice(0, 10);
  function scope(x) {
    const s = x.scan, m = s.meta || {}, out = [], pages = Array.isArray(s.pages) ? s.pages : null;
    const done = moment(s.completed_at || s.created_at), src = m.sources || [m.source === 'commoncrawl' ? 'commoncrawl' : 'wayback'];
    out.push([x.t('ce.domain') + ' ', { c: s.domain }]);
    if (done) out.push([say(x, 'ce.scan', { d: readable(done) })]);
    if (m.imported) out.push([say(x, 'ce.imported', { d: _day(m.imported.at), s: clean(m.imported.sha256) })]);
    out.push([x.t(src.length > 1 ? 'ce.src.both' : src[0] === 'commoncrawl' ? 'ce.src.commoncrawl' : 'ce.src.wayback')]);
    out.push(...reading(x));
    out.push([say(x, 'ce.pick.' + x.pick, { n: x.num(x.list.length), m: x.num(x.total) })]);
    if (x.aside) out.push([say(x, 'ce.aside', { n: x.num(x.aside) })]);
    if ((x.skipped || []).length) out.push([say(x, 'ce.skipped', { c: x.skipped.map(x.label).join(', ') })]);
    return out;
  }
  // What was read, in the same words here and in the details of the scan on
  // screen (x needs only scan, t, plural and num).
  function reading(x) {
    const s = x.scan, m = s.meta || {}, out = [], pages = Array.isArray(s.pages) ? s.pages : null;
    const read = _read(x), files = _files(m), apart = files && (m.site_files || {}).captures != null;
    if (read != null) out.push([m.total_snapshots_found && _pagesOnly(x) ? say(x, 'ce.read_of', { a: x.num(read), b: x.num(m.total_snapshots_found) }) : say(x, 'ce.read_n', { a: x.num(read) })]);
    // Counted apart, the captures of the files are no longer "among them".
    if (files) out.push([apart ? say(x, 'ce.read_files_c', { n: x.num(m.site_files.captures) }) : say(x, 'ce.read_files', { n: x.num(files) })]);
    if (pages && m.pages_same_content) out.push([say(x, apart ? (m.pages_same_content === 1 ? 'ce.read_same_n1' : 'ce.read_same_n') : 'ce.read_same', { n: x.num(m.pages_same_content) })]);
    const a = pages && pages.length ? _day(instant(pages[0][0])) : m.date_first_seen, b = pages && pages.length ? _day(instant(pages[pages.length - 1][0])) : m.last_read || m.date_last_seen;
    if (a && b) out.push([say(x, 'ce.span', { a, b })]);
    return out;
  }
  const _files = (m) => Object.values((m.site_files || {}).read || {}).reduce((k, v) => k + (Number(v) || 0), 0);
  // The table of the captures read holds those of the files of the site too
  // (meta.site_files.captures), which the total of the index does not count.
  function _read(x) {
    const m = x.scan.meta || {};
    if (Array.isArray(x.scan.pages)) return x.scan.pages.length - (Number((m.site_files || {}).captures) || 0);
    return m.pages_scraped != null ? m.pages_scraped - (m.pages_unextracted || 0) : null;
  }
  // Whether that is the captures of pages alone: not when files were read and
  // the scan does not say how many captures they took.
  const _pagesOnly = (x) => { const m = x.scan.meta || {}; return !_files(m) || (m.site_files || {}).captures != null; };
  // x.said: the lines the head of the report on screen says already, in its
  // own words (renderResultsHeader); its details leave them out, a file says all.
  function unread(x) {
    const m = x.scan.meta || {}, e = m.extraction || {}, out = [], said = x.said || [];
    const add = (n, key) => { if (n > 0 && !said.includes(key)) out.push([say(x, key, { n: x.num(n) })]); };
    const sum = (o) => Object.values(o || {}).reduce((k, v) => k + (Number(v) || 0), 0);
    const chosen = m.snapshots_analyzed || 0, asked = m.pages_attempted != null ? m.pages_attempted : chosen;
    if (m.total_snapshots_found && _pagesOnly(x)) add(m.total_snapshots_found - (_read(x) || 0), 'ce.un.index');
    // Of the rest, those the archive answered it does not have (meta.pages_missing,
    // absent from older scans) apart from an error or a timeout of the download.
    const own = (m.pages_failed || 0) - (m.pages_blocked || 0) - (m.pages_abandoned || 0), gaps = m.pages_missing != null ? Math.min(m.pages_missing, own) : own;
    add(gaps, 'ce.un.gaps');
    add(own - gaps, 'ce.un.failed');
    add(m.pages_blocked, 'ce.un.blocked');
    add(m.pages_abandoned, 'ce.un.abandoned');
    add(chosen - asked, 'ce.un.time');
    add(m.pages_unextracted, 'ce.un.extract');
    add(sum(m.pages_inconclusive), 'ce.un.shown');
    add(m.pages_truncated, 'rp.cut.download');
    add(e.pages_truncated, 'rp.cut.truncated');
    add(e.pages_partial, 'rp.cut.partial');
    add(sum(e.dropped_values), 'rp.cut.dropped');
    if (m.narrow_sample && !said.includes('ce.un.narrow')) out.push([x.t('ce.un.narrow')]);
    if (m.index_stale && !said.includes('rp.stale_noage')) out.push([x.t('rp.stale_noage')]);
    if (x.failed) out.push([x.failed]);
    if (Array.isArray(m.categories_searched)) {
      const on = new Set(m.categories_searched), left = x.cats.filter(c => !on.has(c));
      if (left.length) out.push([say(x, 'ce.un.cats', { c: left.map(x.label).join(', ') })]);
    }
    return out;
  }
  const plain = (line) => line.map(p => (typeof p === 'string' ? p : p.c != null ? p.c : `${p.s}: ${p.a}`)).join('');
  // Among the events of a platform, the title is all one sees of it.
  const titled = (x, key, when) => (x.invented ? x.t('demo.tag') + ' ' : '') + say(x, key, { d: x.scan.domain, s: _day(when) });
  // What was not read under its own title, as in the report: else its first
  // line reads as one more of what was.
  const scopeText = (x) => { const not = unread(x).map(plain);
    return [...(x.invented ? [x.t('demo.note')] : []), x.t('ce.what'), ...scope(x).map(plain), ...(not.length ? [x.t('ce.h.unread'), ...not] : [])].join('\n'); };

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
    if (x.invented) yield ['text', [x.t('demo.note')]];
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
    lines.push([seenSay(f, x, s)]);
    const came = appeared(f, x);
    if (came) lines.push(came);
    lines.push([stateSay(f, x)]);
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

  /* ===== Markings =====
     The names of TLP 2.0. STIX 2.1 has four TLP markings of its own, from TLP
     1.0, and says that no other may be made: they are used for the four levels
     they cover (CLEAR was called WHITE). AMBER+STRICT came later: it is the
     object OASIS published with its TLP 2.0 extension. */
  const _tlp1 = (color, id) => ({ type: 'marking-definition', spec_version: '2.1', id: 'marking-definition--' + id, created: '2017-01-20T00:00:00.000Z',
    definition_type: 'tlp', name: 'TLP:' + color.toUpperCase(), definition: { tlp: color } });
  const TLP = {
    clear: { name: 'TLP:CLEAR', stix: _tlp1('white', '613f2e26-407d-48c7-9eca-b8e91df99dc9') },
    green: { name: 'TLP:GREEN', stix: _tlp1('green', '34098fce-860f-48ae-8e50-ebd3cc5e41da') },
    amber: { name: 'TLP:AMBER', stix: _tlp1('amber', 'f88d31f6-486f-44da-b317-01333bde0b82') },
    'amber+strict': { name: 'TLP:AMBER+STRICT', stix: { type: 'marking-definition', spec_version: '2.1', id: 'marking-definition--939a9414-2ddd-4d32-a0cd-375ea402b003',
      created: '2022-10-01T00:00:00.000Z', name: 'TLP:AMBER+STRICT',
      extensions: { 'extension-definition--60a3c5c5-0d10-413e-aab3-9e08dde9e88d': { extension_type: 'property-extension', tlp_2_0: 'amber+strict' } } } },
    red: { name: 'TLP:RED', stix: _tlp1('red', '5e57c739-391a-4eb3-b6be-7d15ca92d5ed') },
  };

  /* ===== STIX 2.1 =====
     A value the standard has an observable for is one, inside an observed-data
     that says when the archive saw it and how many times. Any other is a note
     on the scanned domain. A note of the reader is a note on what it is about.
     A grouping holds them together with what the scan read and did not.

     Observables have the identifier the standard computes from their value.
     The others are named after their whole content: the same export twice gives
     the same objects, and no identifier ever stands for two contents. */
  const _observable = {
    email: (g) => ['email-addr', { value: g.v }],
    host: (g) => ['domain-name', { value: g.v }],
    url: (g) => ['url', { value: g.v }],
    ipv4: (g) => ['ipv4-addr', { value: g.v }],
    ipv6: (g) => ['ipv6-addr', { value: g.v }],
    software: (g) => ['software', g.version ? { name: g.v, version: g.version } : { name: g.v }],
    account: (g) => ['user-account', { user_id: g.v, account_login: g.v, account_type: g.on }],
    // One hash names the file: the standard takes MD5 first.
    file: (g) => ['file', { hashes: { MD5: g.md5, 'SHA-256': g.sha256 } }, { hashes: { MD5: g.md5 } }],
  };
  function* stix(x) {
    const made = new Set(), mark = TLP[x.tlp], fresh = [], by = clean(x.by).trim();
    const when = moment(x.scan.completed_at || x.scan.created_at) || moment(x.now);
    const marks = mark ? { object_marking_refs: [mark.stix.id] } : {};
    const put = (o) => { if (!made.has(o.id)) { made.add(o.id); fresh.push(JSON.stringify(o)); } return o.id; };
    const sco = (type, props, named) => put({ type, spec_version: '2.1', id: `${type}--${uuid5(OBSERVABLE_NS, canonical(named || props))}`, ...props, ...marks });
    let author = null;
    const sdo = (type, props, created) => {
      const o = { created: created || when, modified: created || when, ...(author ? { created_by_ref: author } : {}), ...props, lang: x.lang, ...marks };
      return put({ type, spec_version: '2.1', id: `${type}--${uuid5(OWN_NS, type + canonical(o))}`, ...o });
    };
    const flush = () => fresh.splice(0).map(t => ',\n' + t).join('');
    if (mark) put(mark.stix);
    // The author has no date of its own: one that never moves, so that every
    // export of the same organisation has the same object.
    if (by) author = sdo('identity', { name: by, identity_class: 'organization' }, '2026-12-24T00:00:00.000Z');
    const site = sco('domain-name', { value: x.scan.domain }), kept = made.size;
    yield flush().slice(2);
    for (const f of x.list) {
      const s = seen(f, x), list = things(f, x, s), refs = list.map(g => sco(..._observable[g.k](g)));
      const links = captures(f, x, s).map(c => ({ source_name: x.invented ? x.t('demo.source') : c.href.startsWith('https://index.commoncrawl.org/') ? 'Common Crawl' : 'Wayback Machine',
        description: say(x, 'ce.c.' + c.role) + (c.at || c.day ? ', ' + (c.at ? readable(c.at) : c.day) : ''), url: encoded(c.href) }));
      const about = { labels: ['waytrace:' + f.category, 'waytrace:' + x.state(f)], ...(links.length ? { external_references: links } : {}) };
      const also = noted(f, x), text = [`${x.label(f.category)}: ${clean(x.value(f))}`, seenSay(f, x, s), stateSay(f, x), ...(also ? [plain(also)] : [])];
      const g = list.find(q => q.own), one = !!(s.first && s.first.at);
      let subject;
      if (g && g.said && refs[0] !== site) {
        // The one relation the pages state themselves, and for as long as they did.
        const until = s.whole && s.last.at > s.first.at ? { stop_time: s.last.at } : {};
        refs.push(sdo('relationship', { relationship_type: 'related-to', source_ref: site, target_ref: refs[0],
          description: say(x, 'ce.stix.rel', { d: x.scan.domain, r: clean(g.said) }), ...(one ? { start_time: s.first.at, ...until } : {}) }));
      }
      // Dated to the second, or not an observation: a month is not an instant.
      if (refs.length && one) subject = sdo('observed-data', { first_observed: s.first.at, last_observed: s.whole ? s.last.at : s.first.at, number_observed: s.whole ? s.n : 1, object_refs: refs, ...about });
      else subject = sdo('note', { content: text.join('\n'), object_refs: refs.length ? refs : [site], ...about });
      const r = x.notes && x.review(f);
      if (r && r.n) {
        sdo('note', { abstract: text[0].replace(LINE_BREAKS, ' ').slice(0, 200).replace(/[\ud800-\udbff]$/, ''), content: clean(r.n), ...(by ? { authors: [by] } : {}), object_refs: [subject, ...(refs.length ? refs : [site])],
          ...(r.s ? { labels: ['waytrace:review-' + r.s] } : {}) }, moment(r.t));
      }
      yield flush();
    }
    const all = [...made].filter(id => id !== author && !(mark && id === mark.stix.id));
    if (made.size > kept) sdo('grouping', { name: titled(x, 'ce.stix.name', when), description: scopeText(x), context: 'unspecified', object_refs: all });
    yield flush();
    return { head: `{"type":"bundle","id":"bundle--${uuid5(OWN_NS, [...made].join())}","objects":[\n`, tail: '\n]}\n' };
  }

  /* ===== MISP =====
     One event, one attribute a value, none for detection. MISP takes a value
     once per event: the findings that give the same one share its attribute. */
  const _attribute = {
    email: (g) => ['email', 'Social network', g.v],
    host: (g) => [g.own ? 'domain' : 'hostname', 'Network activity', g.v],
    url: (g) => ['url', 'Network activity', g.v],
    ipv4: (g) => ['ip-dst', 'Network activity', g.v],
    ipv6: (g) => ['ip-dst', 'Network activity', g.v],
    software: (g) => ['text', 'Other', g.version ? `${g.v} ${g.version}` : g.v],
    account: (g) => [{ twitter: 'twitter-id', xmpp: 'jabber-id' }[g.on] || 'text', 'Social network', g.v],
    file: (g) => ['sha256', 'External analysis', g.sha256],
  };
  // What MISP has a type for and STIX has not.
  const _typed = {
    phones: (f, m) => ['phone-number', 'Other', m.value || f.value],
    persons: (f) => ['full-name', 'Person', f.value],
    crypto_addresses: (f, m) => (['btc', 'xmr', 'dash'].includes(m.type) ? [m.type, 'Financial fraud', f.value] : null),
    bank_details: (f, m) => (['iban', 'bic'].includes(m.kind) ? [m.kind, 'Financial fraud', f.value] : null),
  };
  function* misp(x) {
    const kept = new Map(), mark = TLP[x.tlp], at = moment(x.now), stamp = String(Math.floor(new Date(at) / 1000));
    const when = moment(x.scan.completed_at || x.scan.created_at) || at;
    const put = (type, category, value, comment, s, more) => {
      const v = clean(value).trim(), key = [category, type, v].join('\n'), had = kept.get(key);
      if (!v) return;
      if (!had) { kept.set(key, { type, category, value: v, comments: [comment], first: s && s.whole ? s.first.at : '', last: s && s.whole ? s.last.at : '', ...more }); return; }
      had.comments.push(comment);
      if (s && s.whole) { if (!had.first || s.first.at < had.first) had.first = s.first.at; if (s.last.at > had.last) had.last = s.last.at; }
    };
    put('domain', 'Network activity', x.scan.domain, x.t('ce.misp.site'));
    put('comment', 'Other', scopeText(x), '');
    for (const f of x.list) {
      const s = seen(f, x), m = f.metadata || {}, list = things(f, x, s), typed = !list.length && _typed[f.category] && _typed[f.category](f, m);
      const r = x.notes && x.review(f), also = noted(f, x);
      const comment = [`${x.label(f.category)}. ${seenSay(f, x, s)}`, stateSay(f, x), ...(also ? [plain(also)] : []),
        ...captures(f, x, s).map(c => `${x.t('ce.c.' + c.role)}${c.day ? ', ' + c.day : ''}: ${encoded(c.href)}`),
        ...(r && r.n ? [`${x.t('ce.note')} ${clean(r.n)}`] : [])].join('\n');
      if (typed) put(...typed, comment, s);
      else if (!list.length) put('text', 'Other', x.value(f), comment, s);
      // A private address is on every network: MISP would link this event to all of them.
      for (const g of list) put(..._attribute[g.k](g), comment, s, g.k === 'ipv4' || g.k === 'ipv6' ? { alone: true } : null);
      yield '';
    }
    const event = { info: titled(x, 'ce.misp.info', when), date: _day(when), threat_level_id: '4', analysis: '0', distribution: '0', published: false,
      ...(mark ? { Tag: [{ name: mark.name.toLowerCase() }] } : {}) };
    // The event is named after what it holds: another choice of findings is
    // another event, the same choice the same one.
    let sum = canonical(event);
    const attributes = [];
    for (const a of kept.values()) {
      const o = { type: a.type, category: a.category, value: a.value, comment: a.comments.join('\n\n'), to_ids: false, distribution: '5', disable_correlation: !!a.alone, deleted: false,
        ...(a.first ? { first_seen: a.first.replace('.000Z', '.000000+00:00'), last_seen: a.last.replace('.000Z', '.000000+00:00') } : {}) };
      sum = sha1(utf8(sum + canonical(o)));
      attributes.push(o);
      yield '';
    }
    const uuid = uuid5(OWN_NS, 'event' + sum);
    for (let i = 0; i < attributes.length; i++) {
      const o = attributes[i];
      yield (i ? ',\n' : '') + JSON.stringify({ uuid: uuid5(OWN_NS, [uuid, o.category, o.type, o.value].join('\n')), timestamp: stamp, ...o });
    }
    return { head: `{"Event":${JSON.stringify({ uuid, timestamp: stamp, ...event }).slice(0, -1)},"Attribute":[\n`, tail: '\n]}}\n' };
  }

  /* ===== A proof, as plain text =====
     For a note or a ticket: each value whole, what it is and on which domain,
     when the archive showed it, what became of it, the captures to open, and
     what wrote it down. One value a block, a blank line between two, in the
     words of the report. */
  const _CITED = ['first', 'last', 'only', 'dated'];   // any other role settles the state
  function cite(list, x) {
    const done = moment(x.scan.completed_at || x.scan.created_at);
    const by = say(x, done ? 'cp.by_scan' : 'cp.by', { v: x.version ? 'WayTrace ' + x.version : 'WayTrace', d: _day(moment(x.now)), s: done ? readable(done) : '' });
    const blocks = list.map((f) => {
      const s = seen(f, x), state = stateSay(f, x);
      const lines = [visible(x.value(f)), x.t('cp.cat') + ' ' + x.label(f.category), x.t('ce.domain') + ' ' + x.scan.domain, seenSay(f, x, s), ...(state ? [state] : [])];
      for (const c of captures(f, x, s)) lines.push(x.t('cp.c.' + (_CITED.includes(c.role) ? c.role : 'state')) + ' ' + encoded(c.href));
      return lines.concat(by).join('\n');
    });
    return (x.invented ? x.t('demo.tag') + '\n\n' : '') + blocks.join('\n\n') + '\n';
  }

  /* ---- Building a file ----
     A few milliseconds at a time: twenty thousand values take a second or two,
     and the tab answers meanwhile. */
  const FORMATS = {
    report: { make: written(MARKDOWN, '\n\n'), ext: 'md', mime: 'text/markdown' },
    sheet: { make: written(HTML, '\n'), ext: 'html', mime: 'text/html' },
    stix: { make: stix, ext: 'json', mime: 'application/json' },
    misp: { make: misp, ext: 'json', mime: 'application/json' },
  };
  const SLICE_MS = 12;
  async function build(format, x) {
    const steps = FORMATS[format].make(x), body = [], clock = () => (typeof performance !== 'undefined' ? performance.now() : Date.now());
    let t0 = clock();
    for (;;) {
      const r = steps.next();
      if (r.done) return { parts: r.value ? [r.value.head].concat(body, r.value.tail) : body, ext: FORMATS[format].ext, mime: FORMATS[format].mime };
      if (r.value) body.push(r.value);
      if (clock() - t0 > SLICE_MS) { await x.pause(); t0 = clock(); }
    }
  }

  // The captures read, as the report counts them, and whether that is out of
  // the usable captures of the index: the header of the report on screen says it.
  const read = (scan) => ({ n: _read({ scan }), of: !!((scan.meta || {}).total_snapshots_found && _pagesOnly({ scan })) });
  return { build, cite, mdCode, mdText, uuid5, canonical, things, seen, visible, TLP, FORMATS, OBSERVABLE_NS, OWN_NS, reading, unread, plain, read };
})();
if (typeof module !== 'undefined') module.exports = CaseExport;
