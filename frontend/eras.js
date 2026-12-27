'use strict';
/* ===== ERAS =====
   Where the ground of a site changed: another engine, another server, another
   front page at the same time. The history is cut there, and each part named
   by what it ran on ("WordPress, PHP 5.4").

   What a page says of its making is gathered by family (engine, server, host,
   front page, audience, tools), and only what a good share of the pages of its
   time carry is kept. A cut needs two families replaced within some six
   months, one of them of the ground: a tool added, or PHP brought up to date,
   never makes one.

   This file only computes, on the findings of a report:

     Eras.of(findings, { domain, meta, page })   page(f): "host/path" it was read on
       -> [{ from, to, name, names }]            months, as year * 12 + 0..11

   Fewer than two eras is a history without a cut, and gives none. */
const Eras = (() => {
  const VERSION = /[\s/@]*v?\d[\w.\-+~]*.*$/;
  const ENGINE = new RegExp('^(wordpress|drupal|joomla|magento|prestashop|shopify|typo3|spip|wix|squarespace|webflow|framer|ghost|hugo|jekyll|gatsby'
    + '|next\\.js|nuxt|remix|astro|microsoft frontpage|frontpage|dreamweaver|dotclear|blogger|weebly|woocommerce|umbraco|sitecore'
    + '|adobe experience manager|hubspot cms|contao|concrete5|plone|mediawiki|discourse|vbulletin|phpbb)', 'i');
  const WEIGHT = { engine: 3, server: 2, host: 2, front: 2, audience: 1, tool: 1 };
  const GROUND = new Set(['engine', 'server', 'host', 'front']);
  const CMS = { wordpress: 'WordPress', magento: 'Magento', drupal: 'Drupal', joomla: 'Joomla', prestashop: 'PrestaShop' };
  const TOOLS = { support_chat: 'vendor', email_marketing: 'platform', cookie_consent: 'platform', payment_processors: 'processor' };
  const SIGNALS_MAX = 400;     // a page can name any number of engines: the most seen are kept

  const month = (s) => { const m = /^(\d{4})-(\d{2})/.exec(s || ''); return m ? Number(m[1]) * 12 + Number(m[2]) - 1 : null; };
  const str = (v) => (v == null ? '' : String(v)).slice(0, 200);
  function place(url) {                       // an address -> [host without www., path]
    const m = /^(?:[a-z][a-z0-9+.-]{0,20}:)?\/\/(?:[^/@\s]*@)?([^/:?#\s]+)(?::\d+)?([^?#]*)/i.exec(str(url));
    return m ? [m[1].toLowerCase().replace(/^www\./, ''), m[2] || '/'] : ['', ''];
  }

  // One line per signal: family, name, months, captures. The versions of one
  // engine are one signal.
  function signals(findings, ctx) {
    const out = new Map(), by = new Map(), domain = str(ctx.domain).toLowerCase();
    for (const f of findings) { if (!by.has(f.category)) by.set(f.category, []); by.get(f.category).push(f); }
    const each = (cat, fn) => { for (const f of by.get(cat) || []) fn(f, f.metadata || {}); };
    const add = (family, name, f, front) => {
      const a = month(f.first_seen), z = month(f.last_seen), b = z == null ? a : z;
      if (a == null || !name) return;
      const key = family + '|' + name.toLowerCase() + '|' + (front || '');
      let s = out.get(key);
      if (!s) out.set(key, s = { family, name, front, a, b, occ: 0 });
      s.a = Math.min(s.a, a); s.b = Math.max(s.b, b); s.occ += Number(f.occurrences) || 1;
    };
    const named = () => new Set([...out.values()].map(s => s.name.toLowerCase()));
    each('meta_info', (f, m) => {
      if (str(m.property).toLowerCase() !== 'generator') return;
      const name = str(m.content || m.value || f.value).replace(VERSION, '').trim();
      if (ENGINE.test(name)) add('engine', name, f);
    });
    let had = named();
    each('cms_components', (f, m) => { const c = CMS[m.cms] || str(m.cms); if (!had.has(c.toLowerCase())) add('engine', c, f); });
    had = named();
    each('technologies', (f, m) => { const n = str(m.technology || f.value); if (ENGINE.test(n) && !had.has(n.toLowerCase())) add('engine', n, f); });
    each('http_headers', (f, m) => {
      if (m.type !== 'server' && m.type !== 'x_powered_by') return;
      const v = /^([A-Za-z][\w.-]*)(?:\/(\d+(?:\.\d+)?))?/.exec(str(m.value));
      if (v && !(m.type === 'x_powered_by' && ENGINE.test(v[1]))) add('server', v[1] + (v[2] ? ' ' + v[2] : ''), f);
    });
    each('hosting', (f, m) => add('host', str(m.provider), f));
    each('analytics_trackers', (f, m) => add('audience', (str(m.type).replace(/_/g, ' ') + ' ' + str(m.id)).trim(), f));
    for (const [cat, k] of Object.entries(TOOLS)) each(cat, (f, m) => add('tool', str(m.label || m[k]), f));
    // The front page: its title, and the icon of the site itself, not of its subdomains.
    each('html_titles', (f, m) => {
      if (m.property && m.property !== 'title') return;
      const at = str(ctx.page ? ctx.page(f) : ''), cut = at.indexOf('/');
      if (cut > 0 && at.slice(0, cut) === domain && /^\/(?:index\.\w+)?$/.test(at.slice(cut).split(/[?#]/)[0])) add('front', str(m.content || f.value).slice(0, 80), f, 'title');
    });
    each('favicons', (f, m) => { const [h, path] = place(m.url); if (['favicon', 'icon', 'shortcut icon'].includes(m.type) && h === domain) add('front', path, f, 'icon'); });
    return [...out.values()];
  }

  function of(findings, ctx) {
    let lo = Infinity, hi = -Infinity;
    for (const f of findings) { const a = month(f.first_seen), b = month(f.last_seen); if (a != null) { lo = Math.min(lo, a); hi = Math.max(hi, a); } if (b != null) hi = Math.max(hi, b); }
    if (!(hi > lo)) return [];
    const meta = ctx.meta || {}, pages = Number(meta.pages_scraped) || 0, span = hi - lo + 1;
    const years = new Map(((meta.urls || {}).years || []).map(y => [Number(y.year), Number(y.captures) || 0]));
    let total = 0;
    for (const n of years.values()) total += n;
    // Pages read that one expects over some months: as the archive holds them
    // year by year, or evenly when that is not known.
    const expected = (a, b) => {
      if (!total) return Math.max(1, pages * (b - a + 1) / span);
      let n = 0;
      for (let m = a; m <= b; m++) n += (years.get(Math.floor(m / 12)) || 0) / 12;
      return Math.max(1, pages * Math.min(1, n / total));
    };
    // What the site carried, not one page of it.
    const all = signals(findings, ctx).filter(s => s.family === 'front' || (Math.min(1, s.occ / expected(s.a, s.b)) >= 0.25 && s.occ >= (pages >= 40 ? 3 : 2)))
      .sort((x, y) => y.occ - x.occ).slice(0, SIGNALS_MAX);
    // With a page read every k months, what begins is seen up to k months late.
    const slack = Math.max(3, Math.min(12, Math.round(2 * span / Math.max(1, pages)))), window = Math.max(6, slack);
    // How long before a month its predecessor may have left: longer when the
    // archive is empty between the two.
    const reach = (m) => {
      let n = 2 * slack;
      for (let y = Math.floor(m / 12) - 1; total && y > Math.floor(lo / 12) && !years.get(y); y--) n += 12;
      return n + (n > 2 * slack ? 22 : 0);
    };
    // A server keeps its version in its name: "nginx 1.18" after "nginx 1.14"
    // is the same server brought up to date, and replaces nothing.
    const same = (x, s) => s.family === 'server' && x.name.split(' ')[0].toLowerCase() === s.name.split(' ')[0].toLowerCase();
    const pairs = [];                         // a signal that arrives as another of its family leaves
    for (const s of all) {
      if (s.a <= lo + 5) continue;
      const back = s.a - reach(s.a), left = all.filter(x => x !== s && x.family === s.family && !same(x, s) && x.a < s.a - 2 && x.b < hi - 5 && x.b >= back && x.b <= s.a + 2);
      if (left.length) pairs.push({ m: s.a, family: s.family, left });
    }
    const found = [];
    for (const m of new Set(pairs.map(p => p.m))) {
      const here = pairs.filter(p => p.m >= m && p.m <= m + window), replaced = new Set(here.map(p => p.family));
      const score = [...replaced].reduce((n, k) => n + WEIGHT[k] + 2, 0);
      if (replaced.size < 2 || score < 6 || ![...replaced].some(k => GROUND.has(k))) continue;
      const left = new Set(here.flatMap(p => p.left));
      found.push({ m, score, n: all.filter(s => s.a >= m && s.a <= m + window).length + left.size, left: [...left] });
    }
    found.sort((x, y) => y.score - x.score || y.n - x.n || x.m - y.m);
    const cuts = [];
    for (const c of found) {
      if (hi - c.m < 3 || cuts.some(x => Math.abs(c.m - x.m) < Math.max(12, 2 * slack))) continue;
      cuts.push({ m: c.m, before: Math.max(-Infinity, ...c.left.filter(x => x.b < c.m).map(x => x.b)) });
    }
    if (!cuts.length) return [];
    cuts.sort((x, y) => x.m - y.m);
    const starts = [lo, ...cuts.map(c => c.m)];
    const eras = starts.map((from, i) => {
      const cut = cuts[i], to = !cut ? hi : Number.isFinite(cut.before) && cut.before > from ? cut.before : cut.m - 1, long = to - from + 1;
      const shared = (s) => Math.min(to, s.b) - Math.max(from, s.a) + 1;
      const fit = (s) => { const c = Math.max(0, shared(s)); return c / long * c / (s.b - s.a + 1); };
      const best = (family, front) => all.filter(s => s.family === family && (!front || s.front === front) && shared(s) / long >= 0.5)
        .sort((x, y) => fit(y) - fit(x) || y.occ - x.occ || (x.name < y.name ? -1 : 1))[0];
      const title = best('front', 'title'), names = [best('engine'), best('host') || best('server')].filter(Boolean).map(s => s.name);
      return { from, to, names: names.length ? names : title ? [title.name] : [], title: title ? title.name : '' };
    });
    // Two neighbours of the same name (a domain bought by somebody else, still
    // on WordPress) are told apart by the title of their front page.
    const name = eras.map(e => e.names.join(', '));
    eras.forEach((e, i) => { if (e.title && name[i] && (name[i] === name[i - 1] || name[i] === name[i + 1]) && !e.names.includes(e.title)) e.names = [e.title, ...e.names]; });
    return eras.map(e => ({ from: e.from, to: e.to, name: e.names.join(', '), names: e.names }));
  }

  return { of };
})();
if (typeof module !== 'undefined') module.exports = Eras;
