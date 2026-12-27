'use strict';
/* ===== PIVOTS =====
   From one finding to the others, and out of the report.

   Inside: what two findings share. First the same identifier, wherever it
   stands: an address in a comment and in a connection string, an account in
   a file name and in an error. Then what TABLE says is worth comparing for
   its category: the same form, the same network, the same shape of file.
   Outside: where a value can be looked up, and what the service asked learns.

   This file only computes. It asks nothing of anyone, knows nothing of the
   page, of its language or of its state, and gives keys the caller puts words
   on. A finding is { category, value, first_seen, last_seen, metadata }.

     const ix = Pivots.index(findings, { notes, domain });
     Pivots.inside(i, findings, ix, { notes, pages, hosts, domain });
     Pivots.outside(f, { domain, org, page, secrets });

   Everything in a finding was written by a page of someone else's site: the
   expressions below start at the edge of a word and never go back over it,
   and the text they read is bounded. */
const Pivots = (() => {
  const text = (v) => (v == null ? '' : String(v));

  /* ---- What was noted ----
     Every field kept beside a value, by name: [name, text, [parts]]. An
     object gives one per field ("claims.role"), a list one with its parts.
     quiet: the names to leave out. */
  function notes(item, quiet) {
    const by = new Map();
    const put = (k, v, depth) => {
      if (v == null || v === '' || v === false || depth > 3) return;
      if (Array.isArray(v)) { v.slice(0, 500).forEach(x => put(k, x, depth + 1)); return; }
      if (typeof v === 'object') { for (const [a, b] of Object.entries(v).slice(0, 100)) put(k + '.' + a, b, depth + 1); return; }
      if (!by.has(k)) by.set(k, []);
      by.get(k).push(String(v));
    };
    if (item && typeof item === 'object') for (const [k, v] of Object.entries(item)) if (!quiet || !quiet.has(k)) put(k, v, 1);
    return [...by].map(([k, parts]) => [k, parts.join(', '), parts]);
  }

  // Lower case, letters and digits only: "Acme.Industries" is acmeindustries.
  const norm = (s) => text(s).normalize('NFKD').replace(/[̀-ͯ]/g, '').toLowerCase().replace(/[^a-z0-9]/g, '');
  // The host an address names, without "www.".
  function hostOf(s) {
    const m = /^(?:[a-z][a-z0-9+.-]{0,20}:)?\/\/(?:[^/@\s]{0,200}@)?([^/:?#\s@]{1,253})/i.exec(text(s));
    return m ? m[1].toLowerCase().replace(/^www\./, '').replace(/\.$/, '') : '';
  }
  // The path of a value that has one: "/backup/x.sql" of an address, of a
  // path, or of "bucket.example/backup/x.sql".
  function pathOf(f) {
    const v = text(f.value).split(/[?#]/)[0];
    if (/\s/.test(v)) return '';
    if (/^\/(?!\/)/.test(v)) return v;
    const at = v.replace(/^[a-z][a-z0-9+.-]{0,20}:\/\//i, '').replace(/^\/\//, ''), cut = at.indexOf('/');
    return cut > 0 ? at.slice(cut) : '';
  }

  /* ---- What a value says of itself ---- */
  const FACETS = {
    shape: (f) => [text(f.value).replace(/\d+/g, '#')],
    ext: (f) => { const m = /\.((?:tar\.)?(?:[a-z][a-z0-9]{0,4}|7z)(?:\.gz)?)$/i.exec(pathOf(f)); return m ? [m[1].toLowerCase()] : []; },
    folder: (f) => { const p = pathOf(f); return p ? [p.replace(/[^/]*$/, '')] : []; },
    site: (f) => {
      const m = f.metadata || {}, v = text(f.value);
      if (f.category === 'emails') return v.includes('@') ? [v.split('@').pop().toLowerCase()] : [];
      const h = [m.host, m.domain, hostOf(m.url), hostOf(v), hostOf(m.sample_url)].map(x => text(x).toLowerCase().replace(/^www\./, '')).filter(Boolean);
      return [...new Set(f.category === 'subdomains' ? [v.toLowerCase().replace(/^www\./, ''), ...h] : h)];
    },
    net: (f) => { const m = /^(\d{1,3}\.\d{1,3}\.\d{1,3})\.\d{1,3}$/.exec(text(f.value)); return m ? [m[1]] : []; },
    range: (f) => (f.category === 'phones' ? [text((f.metadata || {}).normalized || (f.metadata || {}).value || f.value).replace(/[^\d+]/g, '').slice(0, 6)] : []),
  };
  const facet = (f, name) => (FACETS[name] ? FACETS[name](f) : []);

  /* ---- Identifiers ---- */
  const KINDS = [
    ['ip', /(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])/g],
    ['email', /(?<![a-z0-9._%+-])[a-z0-9._%+-]{1,80}@(?:[a-z0-9-]{1,63}\.){1,8}[a-z]{2,24}/gi],
    // Not the beginning of an address: "ines.fontaine" of ines.fontaine@...
    ['host', /(?<![\w@.-])(?<!(?<!\/)\/)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.){1,8}[a-z]{2,24}(?![\w-]|[\w.%+-]{0,80}@)/gi],
    ['ident', /(?<![\w-])(?=[\w-]*\d)(?=[\w-]*[a-z])[a-z0-9][\w-]{5,}(?![\w-])/gi],
    // A name in snake_case is a variable, a field or a cookie of whoever built
    // the site: an identifier, not an account.
    ['ident', /(?<![\w-])[a-z][a-z0-9]*(?:_[a-z0-9]+)+(?![\w-])/gi],
    ['number', /(?<![\w.-])\d{8,}(?![\w.-])/g],
    ['file', /(?<![\w.-])[\w.-]+\.(?:sql|gz|zip|bak|xlsx?|docx?|csv|pdf|php|env|log|pem|key|tar|pptx?|exe|apk)(?!\w)/gi],
  ];
  // Fields that say nothing of the value: where it was seen, how it was read.
  const ASIDE = new Set(['first_seen', 'last_seen', 'occurrences', 'presence', 'presence_at', 'proof', 'unread', 'pages', 'source_url', 'source_page_id', 'sources',
    'index_answer', 'copy_url', 'copy_at', 'pivot_url', 'image', 'sizes', 'signal', 'source', 'validation_method', 'tier', 'md5', 'secret_sha8', 'property', 'server_type', 'feed_type', 'rendering',
    // The extractor's own vocabulary: rows gather by it, it links nothing.
    'type', 'kind', 'platform', 'vendor', 'service', 'provider', 'label', 'extension', 'header', 'directive', 'relation', 'os', 'panel', 'cms', 'language', 'alg', 'algo', 'network', 'sensitive_claims', 'doc_type', 'processor', 'store']);
  const REGION = /^(?:eu|us|ap|sa|ca|me|af|il)-(?:[a-z]+-)?[a-z]+-\d$/;
  const COMMON = new Set(['public_html', 'google_analytics', 'x_powered_by', 'index.php', 'robots.txt', 'favicon.ico', 'utf-8', 'x-ua-compatible', 'user_agent', 'http_user_agent', 'remote_host',
    'utm_source', 'utm_medium', 'utm_campaign', 'utm_term', 'utm_content']);
  // A font weight in the address of a stylesheet: "100italic".
  const WEIGHT = /^\d{3}italic$/;
  const FILENAME = /\.(?:php|js|css|png|jpe?g|gif|svg|ico|html?|xml|json|txt|pdf|gz|sql|bak|zip|csv|xlsx?|docx?|webp|woff2?|ttf)$/;
  // A short word is an account only where the extractor says it is one.
  const ACCOUNTS = new Set(['db_user', 'user', 'os_user', 'handle', 'tenant', 'slug', 'owner', 'workspace', 'account_id', 'tenant_id', 'merchant_id', 'claims.sub', 'bucket']);
  const READ_MAX = 2000, FIND_MAX = 80;       // characters read in a field, identifiers kept of a finding
  // The SIREN inside a French business number, SIRET and VAT number included.
  function sirenOf(f) {
    const m = f.metadata || {}, d = text(f.value).replace(/\D/g, '');
    return text(m.siren) || (d.length === 14 ? d.slice(0, 9) : d.length >= 9 ? d.slice(-9) : '');
  }
  /* What an identifier says of the project, the organisation, the workspace
     or the bot it belongs to: the Google project before an OAuth client id,
     in a Firebase app id and as its sender id; the organisation of a Sentry
     DSN; the workspace of a Slack webhook; the bot of a Telegram token. The
     rules of derived() in services/value_keys.py, which gives the same keys
     (tests/derived_vectors.json): [kind, key, its name, as written]. */
  const DERIVED = new Map([
    ['Google_OAuth_Client', ['cloud', 'gcp_project:', 'gcp_project', /^([0-9]{8,14})-[a-z0-9]{32}\.apps\.googleusercontent\.com$/]],
    ['firebase_app_id', ['cloud', 'gcp_project:', 'gcp_project', /^1:([0-9]{8,14}):(?:web|android|ios):[0-9a-f]{10,40}$/]],
    ['firebase_sender', ['cloud', 'gcp_project:', 'gcp_project', /^([0-9]{8,14})$/]],
    ['Sentry_DSN', ['account', 'sentry:', 'sentry_org', /^https?:\/\/[0-9a-f]{32}(?::[0-9a-f]{32})?@(o[0-9]{1,12})\.ingest(?:\.[a-z]{2})?\.sentry\.io\/[0-9]{1,20}$/i]],
    ['Slack_Webhook', ['account', 'slack:', 'slack_team', /^(?:https:\/\/)?hooks\.slack\.com\/services\/(T[A-Z0-9]{8,12})\/B[A-Z0-9]{8,12}\/[A-Za-z0-9]{20,40}$/]],
    ['Telegram_Bot', ['account', 'telegram_bot:', 'telegram_bot', /^([0-9]{8,10}):[A-Za-z0-9_-]{35}$/]],
  ]);
  const DERIVED_NAMES = new Set([...DERIVED.values()].map(r => r[2]));
  // 123456789012, T00000000: what a manual writes in place of a number.
  const COUNTED = '0123456789'.repeat(3), DOWN = [...COUNTED].reverse().join('');
  // The sender id of the push of Firebase and of OneSignal: every site has it.
  const SENDERS = new Set(['103953800507', '482941778795']);
  // The first of these fields that holds a text, as value_keys._said() reads it.
  const said = (m, ...ks) => ks.map(k => m[k]).find(v => typeof v === 'string' && v) || '';
  function derived(f) {
    const m = f.metadata || {};
    if (f.category !== 'api_keys' && f.category !== 'baas_configs') return [];
    const rule = DERIVED.get(said(m, 'type', 'service')), hit = rule && rule[3].exec(said(m, 'resource_id', 'value'));
    if (!hit) return [];
    const id = hit[1].toLowerCase(), body = /^[a-z]/.test(id) ? id.slice(1) : id;
    if (!body || SENDERS.has(id) || new Set(body).size === 1 || COUNTED.includes(body) || DOWN.includes(body)) return [];
    return [[rule[0], rule[1] + id, rule[2], hit[1]]];
  }
  // The identifiers of a finding: key -> { kind, say }, say as it is written.
  // A key that starts with "~" is a name without its spaces and dots.
  function idsOf(f, ctx) {
    // A header is read by its value: "x_cache: HIT" names the header first.
    const m0 = f.metadata || {}, out = new Map(), v = text(f.category === 'http_headers' && m0.value != null ? m0.value : f.value);
    const put = (k, kind, say) => { if (out.size < FIND_MAX && !out.has(k)) out.set(k, { kind, say: say || k.replace(/^~/, '') }); };
    // The owner it names, under its number or id alone: another finding may hold it bare.
    for (const [, , name, say] of derived(f)) put(say.toLowerCase(), name, say);
    if (f.category === 'french_business_ids') { const s = sirenOf(f); if (s) put(s, 'siren'); }
    { const m = /^(ua-\d+)-\d+$/i.exec(v); if (m) put(m[1].toLowerCase(), 'account', m[1]); }
    const fields = [['', v, [v]], ...ctx.notes(f).filter(([k]) => !ASIDE.has(k))];
    for (const [name, , parts] of fields) for (const part of parts) {
      if (name && part === v) continue;
      // "%2Fjean.dupont" is "/jean.dupont", a path, and "%2C100italic" no word.
      const s = part.slice(0, READ_MAX).replace(/(?:%[0-9a-f]{2})+/gi, (x) => { try { return decodeURIComponent(x); } catch (_) { return ' '; } });
      for (const [kind, re] of KINDS) for (const m of s.matchAll(re)) {
        const k = m[0].toLowerCase().replace(/^www\./, '');
        if (k === ctx.domain || COMMON.has(k) || REGION.test(k) || WEIGHT.test(k) || (kind === 'host' && FILENAME.test(k))) continue;
        put(k, kind, m[0]);
      }
      // The slug of a theme or a plugin names a product, not who uses it.
      if (ACCOUNTS.has(name) && !(name === 'slug' && f.category === 'cms_components')) { const n = norm(s); if (n.length >= 5) put('~' + n, 'account', s.slice(0, 80)); }
    }
    if (f.category === 'persons') {
      const [first, ...rest] = v.slice(0, 200).split(/[\s-]+/).map(norm).filter(Boolean), last = rest.join('');
      if (last.length >= 3) [first[0] + last, first + last, last + first].forEach(k => put('~' + k, 'person'));
    }
    if (f.category === 'emails') put('~' + norm(v.split('@')[0]), 'person');
    if (f.category === 'html_comments') for (const m of v.slice(0, READ_MAX).matchAll(/\b[a-z]{5,20}\b/g)) put('~' + m[0], 'person');
    return out;
  }
  /* Which findings carry which identifier. One that more than RARE of them
     carry is the template of the site and links nothing.
     -> { by: Map(key -> { key, kind, say, idx, cats }), of: [groups of each finding],
          wide: Map(key -> how many carry it, past RARE) } */
  const RARE = 30;
  function index(all, ctx) {
    const by = new Map();
    all.forEach((f, i) => {
      for (const [k, { kind, say }] of idsOf(f, ctx)) {
        let g = by.get(k);
        if (!g) by.set(k, g = { key: k, kind, say, idx: [] });
        // A number is named by the project or the account it is found to be.
        else if (DERIVED_NAMES.has(kind) && !DERIVED_NAMES.has(g.kind)) Object.assign(g, { kind, say });
        g.idx.push(i);
      }
    });
    const wide = new Map();
    for (const [k, g] of by) {
      if (g.idx.length > RARE) wide.set(k, g.idx.length);
      if (g.idx.length < 2 || g.idx.length > RARE) { by.delete(k); continue; }
      g.cats = [...new Set(g.idx.map(i => all[i].category))];
      // A word of a comment links only when it names a person or an account of
      // the server: "jmartin" does, "sales" does not.
      if (k[0] === '~' && g.cats.includes('html_comments') && !g.cats.includes('persons') && !g.cats.includes('server_paths')) {
        g.idx = g.idx.filter(i => all[i].category !== 'html_comments');
        g.cats = g.cats.filter(c => c !== 'html_comments');
        if (g.idx.length < 2) by.delete(k);
      }
    }
    const of = all.map(() => []);
    for (const g of by.values()) for (const i of g.idx) of[i].push(g);
    // The most transversal first, then the rarest; of two that link the same
    // findings, the project or the account an identifier belongs to.
    const owner = (g) => (DERIVED_NAMES.has(g.kind) ? 1 : 0);
    for (const l of of) l.sort((a, b) => b.cats.length - a.cats.length || a.idx.length - b.idx.length || owner(b) - owner(a) || (a.key < b.key ? -1 : 1));
    return { by, of, wide };
  }
  // An identifier as it is read and searched, without the mark of a name.
  const named = (key) => key.replace(/^~/, '');

  /* The identifiers that say something nobody asked: seen in two families of
     categories at least, the most transversal first. A category that repeats
     another (a file as a link, a document, a path) does not count, nor do two
     that only hold the content of the site. */
  const FAMILIES = [
    ['endpoints', 'assets', 'linked_documents', 'sensitive_paths', 'sitemaps_and_robots', 'js_urls', 'favicons', 'meta_info', 'rss_feeds', 'iframe_sources'],
    ['analytics_trackers', 'analytics_ids', 'adsense_ids'], ['outgoing_links', 'social_profiles', 'github_repos', 'external_resources'],
    ['cms_components', 'js_libraries', 'technologies'], ['subdomains', 'status_pages'], ['error_messages', 'source_code_leaks'],
  ];
  const CONTENT = new Set(['endpoints', 'assets', 'linked_documents', 'sitemaps_and_robots', 'js_urls', 'favicons', 'meta_info', 'html_titles', 'rss_feeds', 'iframe_sources', 'outgoing_links', 'external_resources']);
  const PUBLIC_HOST = /^(?:github|twitter|x|facebook|linkedin|youtube|instagram|apple|google|hackerone|bugcrowd|greenhouse|lever|jsdelivr|googleapis|slack|okta)\.(?:com|io|co|net)$/;
  const families = (cats) => new Set(cats.map(c => { const i = FAMILIES.findIndex(l => l.includes(c)); return i < 0 ? c : '#' + i; })).size;
  function crossings(ix) {
    const out = new Map();
    const list = [...ix.by.values()].map(g => ({ ...g, families: families(g.cats) }))
      .filter(g => g.families >= 2 && !g.cats.every(c => CONTENT.has(c)) && !(g.kind === 'host' && PUBLIC_HOST.test(g.key.split('.').slice(-2).join('.'))))
      .sort((a, b) => b.families - a.families || a.idx.length - b.idx.length || (a.key < b.key ? -1 : 1));
    // The same findings under several identifiers: one line, with their names.
    for (const g of list) { const s = g.idx.join(); if (out.has(s)) out.get(s).also.push(g.say); else out.set(s, { ...g, also: [] }); }
    return [...out.values()];
  }

  /* ---- Inside: the table ----
     For each category, after the identifiers it carries, what is worth
     comparing, in order: page, a noted field ("form_action"), or one of
     shape    the value, whatever its numbers        folder   the same folder
     site     the host an address names              net      the same /24
     range    the same numbers of a phone            mail     a mail domain
     pages    what the pages of a subdomain show
     arrived  what the site was built with, first seen the same month; left: last seen
     Then where to look outside: [service, address, condition], {x} filled by
     facts(). none: why nothing is offered, as a key. */
  const SERVICES = {                          // name, what it learns, and who it is: a third party, the archive, the target
    wayback: ['Wayback Machine', 'address', 'archive'], crtsh: ['crt.sh', 'domain'], urlscan: ['urlscan.io', 'search_noscan'],
    shodan: ['Shodan', 'search_account'], virustotal: ['VirusTotal', 'domain'], securitytrails: ['SecurityTrails', 'domain_account'],
    publicwww: ['PublicWWW', 'string'], builtwith: ['BuiltWith', 'domain'], dnslytics: ['DNSlytics', 'ident'],
    ghcode: ['GitHub, code', 'string_account'], ghcommits: ['GitHub, commits', 'email_account'], github: ['GitHub', 'repo'],
    web: ['DuckDuckGo', 'string'], openpgp: ['keys.openpgp.org', 'pgp'], ubuntu: ['keyserver.ubuntu.com', 'pgp'], intelx: ['Intelligence X', 'string'],
    entreprises: ['Annuaire des entreprises', 'company_state'], annuaire_nom: ['Annuaire des entreprises', 'name_state'],
    annuaire_lieu: ['Annuaire des entreprises', 'place_state'], inpi: ['INPI', 'company'], opencorporates: ['OpenCorporates', 'name'], opensanctions: ['OpenSanctions', 'name'],
    linkedin: ['LinkedIn', 'name_account'], osm: ['OpenStreetMap', 'place'], profile: ['', 'profile'], whatsmyname: ['WhatsMyName', 'handle'], ghuser: ['GitHub', 'profile'],
    mempool: ['mempool.space', 'wallet'], etherscan: ['Etherscan', 'wallet'], buckets: ['GrayhatWarfare', 'bucket'], osv: ['OSV', 'package'],
    wporg: ['WordPress.org', 'package'], wpscan: ['WPScan', 'package'], nvd: ['NVD', 'product'], store: ['', 'visit'], gravatar: ['Gravatar', 'ident'],
    entra: ['Microsoft', 'tenant'], ahmia: ['Ahmia', 'address'], target: ['', 'target', 'target'],
  };
  const PW = (s) => `https://publicwww.com/websites/%22${s}%22/`;
  const WB = (s) => `https://web.archive.org/web/*/${s}`;
  const GH = (s) => `https://github.com/search?type=code&q=%22${s}%22`;
  const DDG = (s) => `https://duckduckgo.com/?q=%22${s}%22`;
  const AE = 'https://annuaire-entreprises.data.gouv.fr/';
  const DOMAIN = (c) => [['crtsh', `https://crt.sh/?q={${c}}`], ['urlscan', `https://urlscan.io/domain/{${c}}`],
    ['virustotal', `https://www.virustotal.com/gui/domain/{${c}}/relations`], ['wayback', WB(`{${c}}/*`)]];
  const TABLE = {
    // --- leaks
    api_keys: { inside: ['page', 'type'], outside: [['publicwww', PW('{v}'), 'public'], ['ghcode', GH('{v}'), 'public']], none: 'secret' },
    jwt_tokens: { inside: ['page'], outside: [], none: 'token' },
    assigned_secrets: { inside: ['page', 'secret_sha8', 'name'], outside: [], none: 'secret' },
    connection_strings: { inside: ['page', 'type'], outside: [], none: 'internal' },
    url_credentials: { inside: ['page', 'host'], outside: [['wayback', WB('{site}/*')]], none: 'secret' },
    source_code_leaks: { inside: ['page', 'language'], outside: [], none: 'code' },
    error_messages: { inside: ['page', 'file'], outside: [['web', DDG('{base}')]], none: 'local' },
    server_paths: { inside: ['page', 'os_user'], outside: [], none: 'local' },
    sensitive_paths: { inside: ['page', 'kind'], outside: [['wayback', WB('{url}')], ['target', '{url}']] },
    directory_listings: { inside: ['page'], outside: [['wayback', WB('{url}*')], ['target', '{url}']] },
    internal_hosts: { inside: ['page', 'kind'], outside: [], none: 'host' },
    internal_ips: { inside: ['net', 'page'], outside: [], none: 'private' },
    // A comment is a note left by whoever built the site: a password or an
    // account in it has no word to tell it by, and a search would hand it over.
    html_comments: { inside: ['page'], outside: [], none: 'comment' },
    hidden_fields: { inside: ['form_action', 'page', 'name'], outside: [], none: 'local' },
    bank_details: { inside: ['page'], outside: [], none: 'bank' },
    // --- people
    emails: { inside: ['mail', 'page'], outside: [['ghcommits', 'https://github.com/search?type=commits&q=author-email%3A{v}'],
      ['openpgp', 'https://keys.openpgp.org/search?q={v}'], ['intelx', 'https://intelx.io/?s={v}'], ['web', DDG('{v}')]] },
    persons: { inside: ['page', 'context'], outside: [['linkedin', 'https://www.linkedin.com/search/results/people/?keywords=%22{v}%22%20{org}'],
      ['annuaire_nom', AE + 'rechercher?terme={v}'], ['web', DDG('{v}') + '%20%22{org}%22']] },
    phones: { inside: ['range', 'page'], outside: [['web', DDG('{raw}') + '%20OR%20%22{e164}%22'], ['publicwww', PW('{raw}')]] },
    usernames: { inside: ['page'], outside: [['whatsmyname', 'https://whatsmyname.app/?q={v}'], ['ghuser', 'https://github.com/{v}']] },
    organizations: { inside: ['page'], outside: [['entreprises', AE + 'rechercher?terme={v}'], ['opencorporates', 'https://opencorporates.com/companies?q={v}'],
      ['opensanctions', 'https://www.opensanctions.org/search/?q={v}']] },
    addresses: { inside: ['postal_code', 'page'], outside: [['osm', 'https://www.openstreetmap.org/search?query={v}'], ['annuaire_lieu', AE + 'rechercher?terme={street}&cp_dep={postal_code}']] },
    company_registrations: { inside: ['page'], outside: [['opencorporates', 'https://opencorporates.com/companies?q={v}'], ['web', DDG('{v}')]] },
    french_business_ids: { inside: ['page'], outside: [['entreprises', AE + 'entreprise/{siren}'], ['inpi', 'https://data.inpi.fr/entreprises/{siren}'], ['publicwww', PW('{raw}')]] },
    social_profiles: { inside: ['page'], outside: [['profile', '{url}'], ['wayback', WB('{url}')], ['whatsmyname', 'https://whatsmyname.app/?q={handle}']] },
    // A number or an address is no account name.
    messaging_handles: { inside: ['page'], outside: [['whatsmyname', 'https://whatsmyname.app/?q={handle}', 'username'], ['web', DDG('{handle}')]] },
    gravatar_hashes: { inside: ['page'], outside: [['gravatar', 'https://gravatar.com/{v}']] },
    pgp_keys: { inside: ['page'], outside: [['openpgp', 'https://keys.openpgp.org/search?q={fpr}'], ['ubuntu', 'https://keyserver.ubuntu.com/pks/lookup?op=index&search=0x{fpr}']], none: 'local' },
    github_repos: { inside: ['owner', 'page'], outside: [['github', 'https://github.com/{owner}/{repo}'], ['wayback', WB('github.com/{owner}/{repo}*')]] },
    crypto_addresses: { inside: ['page'], outside: [['mempool', 'https://mempool.space/address/{v}', 'btc'], ['etherscan', 'https://etherscan.io/address/{v}', 'eth'], ['publicwww', PW('{v}')]] },
    // --- accounts: the same identifier on another site is the same operator
    analytics_trackers: { inside: ['arrived', 'page'], outside: [['publicwww', PW('{account}'), 'distinctive'],
      ['dnslytics', 'https://dnslytics.com/reverse-analytics/{account}', 'ua'], ['urlscan', 'https://urlscan.io/search/#%22{v}%22', 'distinctive'], ['builtwith', 'https://builtwith.com/relationships/{domain}']] },
    analytics_ids: { inside: [], outside: [], none: 'local' },
    adsense_ids: { inside: ['page'], outside: [['publicwww', PW('{v}'), 'publisher'], ['dnslytics', 'https://dnslytics.com/reverse-adsense/{v}', 'publisher']], none: 'local' },
    verification_tags: { inside: ['arrived'], outside: [['publicwww', PW('{v}')]] },
    captcha_providers: { inside: ['page'], outside: [['publicwww', PW('{sitekey}')]], none: 'local' },
    cookie_consent: { inside: ['arrived'], outside: [['publicwww', PW('{account_id}')]], none: 'local' },
    support_chat: { inside: ['page'], outside: [['publicwww', PW('{tenant_id}')]], none: 'local' },
    email_marketing: { inside: ['page'], outside: [['publicwww', PW('{account_id}')]], none: 'local' },
    payment_processors: { inside: ['page'], outside: [['publicwww', PW('{merchant_id}')]], none: 'local' },
    cdn_accounts: { inside: [], outside: [['publicwww', PW('{account_id}')]], none: 'local' },
    affiliate_ids: { inside: ['network'], outside: [['publicwww', PW('{affiliate_id}')]], none: 'local' },
    job_boards: { inside: ['page'], outside: [['wayback', WB('{pivot_url}*')], ['target', '{pivot_url}']] },
    bug_bounty_programs: { inside: ['page'], outside: [['profile', '{pivot_url}'], ['wayback', WB('{pivot_url}*')]] },
    // The host the page linked to: a tenant's own name differs by provider and region.
    auth_providers: { inside: ['page'], outside: [['wayback', WB('{host}/*')]], none: 'console' },
    microsoft365_tenants: { inside: ['page'], outside: [['entra', 'https://login.microsoftonline.com/{tenant_id}/v2.0/.well-known/openid-configuration']] },
    status_pages: { inside: ['page'], outside: [['wayback', WB('{pivot_url}*')], ['target', '{pivot_url}']] },
    mobile_apps: { inside: ['page'], outside: [['store', '{pivot_url}'], ['web', DDG('{app_id}')]] },
    baas_configs: { inside: ['page'], outside: [['ghcode', GH('{resource_id}')]], none: 'console' },
    cloud_resource_ids: { inside: ['page'], outside: [['ghcode', GH('{resource_id}')]], none: 'local' },
    cloud_buckets: { inside: ['bucket', 'page'], outside: [['buckets', 'https://buckets.grayhatwarfare.com/files?keywords={seau}'], ['ghcode', GH('{seau}')], ['target', 'https://{v}']] },
    invite_links: { inside: ['page'], outside: [['wayback', WB('{invitation}*')]], none: 'invite' },
    shared_documents: { inside: ['page'], outside: [], none: 'document' },
    // A public paste can be looked up; the identifier of a file drop or a share opens it.
    paste_and_file_hosting: { inside: ['page'], outside: [['web', DDG('{id}'), 'paste']], none: 'document' },
    darknet_addresses: { inside: ['page'], outside: [['ahmia', 'https://ahmia.fi/search/?q={v}']] },
    // --- surface
    subdomains: { inside: ['pages', 'arrived'], outside: [...DOMAIN('v'), ['shodan', 'https://www.shodan.io/search?query=hostname%3A{v}'],
      ['securitytrails', 'https://securitytrails.com/domain/{v}/dns'], ['target', 'https://{v}/']] },
    endpoints: { inside: ['folder', 'page', 'shape'], outside: [['wayback', WB('{url}')], ['target', '{url}']] },
    assets: { inside: ['folder', 'page', 'shape'], outside: [['wayback', WB('{url}')], ['publicwww', PW('{base}')], ['target', '{url}']] },
    linked_documents: { inside: ['shape', 'folder', 'page'], outside: [['wayback', WB('{url}')], ['web', DDG('{base}')],
      ['web', 'https://duckduckgo.com/?q=site%3A{domain}%20filetype%3A{extension}'], ['target', '{url}']] },
    js_urls: { inside: ['site', 'page'], outside: [['wayback', WB('{url}')], ['urlscan', 'https://urlscan.io/search/#domain%3A{site}']] },
    sitemaps_and_robots: { inside: ['site', 'kind'], outside: [['wayback', WB('{url}')], ['target', '{url}']] },
    rss_feeds: { inside: ['site', 'page'], outside: [['wayback', WB('{url}')], ['target', '{url}']] },
    iframe_sources: { inside: ['site', 'page'], outside: [['wayback', WB('{url}')], ['publicwww', PW('{v}')]] },
    outgoing_links: { inside: ['site', 'page'], outside: DOMAIN('site') },
    external_resources: { inside: ['site', 'arrived'], outside: [['urlscan', 'https://urlscan.io/domain/{site}'], ['wayback', WB('{sample_url}')]] },
    related_domains: { inside: ['relation', 'page'], outside: [...DOMAIN('site'), ['builtwith', 'https://builtwith.com/relationships/{site}']] },
    csp_sources: { inside: ['site', 'directive'], outside: DOMAIN('site') },
    // --- technology
    technologies: { inside: ['arrived', 'left', 'page'], outside: [['nvd', 'https://nvd.nist.gov/vuln/search/results?query={v}']] },
    cms_components: { inside: ['slug', 'arrived', 'page'], outside: [['publicwww', PW('%2Fwp-content%2Fthemes%2F{slug}%2F'), 'wp_theme'],
      ['wporg', 'https://wordpress.org/plugins/{slug}/', 'wp_plugin'], ['wpscan', 'https://wpscan.com/plugin/{slug}/', 'wp_plugin']], none: 'local' },
    js_libraries: { inside: ['library', 'arrived', 'page'], outside: [['osv', 'https://osv.dev/list?ecosystem=npm&q={library}']] },
    hosting: { inside: ['arrived', 'left'], outside: [['securitytrails', 'https://securitytrails.com/domain/{domain}/history/a']] },
    http_headers: { inside: ['type', 'arrived', 'page'], outside: [['shodan', 'https://www.shodan.io/search?query=%22{header}%3A%20{value}%22', 'rare_header'],
      ['nvd', 'https://nvd.nist.gov/vuln/search/results?query={product}', 'versioned']], none: 'ordinary' },
    favicons: { inside: ['sha256', 'arrived'], outside: [['shodan', 'https://www.shodan.io/search?query=http.favicon.hash%3A{shodan}'],
      ['urlscan', 'https://urlscan.io/search/#hash%3A{sha256}'], ['wayback', WB('{url}')]] },
    meta_info: { inside: ['property', 'page'], outside: [['web', DDG('{v}'), 'sentence']], none: 'ordinary' },
    html_titles: { inside: ['shape', 'page'], outside: [['shodan', 'https://www.shodan.io/search?query=http.title%3A%22{v}%22'], ['web', DDG('{v}')]] },
  };
  // What a site is built with: the categories whose months are compared.
  const BRICKS = ['technologies', 'hosting', 'http_headers', 'analytics_trackers', 'cms_components', 'js_libraries', 'verification_tags', 'support_chat',
    'email_marketing', 'cookie_consent', 'external_resources', 'subdomains'];
  // Fields compared across every category; the others within one.
  const ACROSS = new Set(['bucket', 'host', 'sha256']);
  // The field that tells the rows of a category apart: its column in the table.
  const COLUMN = { hidden_fields: 'form_action', meta_info: 'property', internal_ips: 'context', persons: 'context', cms_components: 'version', technologies: 'version',
    js_libraries: 'version', external_resources: 'sample_url', http_headers: 'header', api_keys: 'type', connection_strings: 'type', assigned_secrets: 'kind', analytics_trackers: 'type', assets: 'type',
    linked_documents: 'extension', outgoing_links: 'category', social_profiles: 'platform', subdomains: 'source', directory_listings: 'entries', error_messages: 'file',
    sensitive_paths: 'kind', server_paths: 'os_user', jwt_tokens: 'claims', js_urls: 'context', sitemaps_and_robots: 'kind', html_titles: 'property', favicons: 'type',
    hosting: 'signal', github_repos: 'owner', support_chat: 'vendor', email_marketing: 'platform', cookie_consent: 'platform', related_domains: 'relation',
    csp_sources: 'directive', mobile_apps: 'store', french_business_ids: 'type', company_registrations: 'country', internal_hosts: 'kind', phones: 'raw', verification_tags: 'service', pgp_keys: 'kind' };

  /* What a finding shares with the others, group by group: first the
     identifiers it carries, then what TABLE says. A group is { kind: 'id' or
     the entry of TABLE, sort (the kind of an identifier), name (a noted
     field), key, idx: the others, wide: too many to be read, query: the terms
     that list it with the finding itself, [field, value, whole] }. */
  const WIDE = 40;
  function inside(i, all, ix, ctx) {
    const f = all[i], out = [], seen = new Set();
    const give = (g, idx) => {
      const l = idx.filter(x => x !== i), s = l.join();
      if (!l.length || seen.has(s)) return;             // the same group under another name says nothing more
      seen.add(s);
      out.push({ ...g, idx: l, wide: l.length > WIDE });
    };
    const where = (fn) => { const l = []; all.forEach((x, k) => { if (fn(x)) l.push(k); }); return l; };
    for (const g of ix.of[i]) give({ kind: 'id', sort: g.kind, key: g.say, query: [['id', named(g.key), true]] }, g.idx);
    const cat = ['cat', f.category, false], mine = (x) => x.category === f.category, brick = (x) => BRICKS.includes(x.category);
    for (const q of (TABLE[f.category] || { inside: ['page'] }).inside) {
      if (q === 'page') { for (const u of ctx.pages(f).slice(0, 3)) give({ kind: 'page', key: u, query: [['page', u, true]] }, where(x => ctx.pages(x).includes(u))); continue; }
      if (q === 'pages') { const h = text(f.value).toLowerCase(); give({ kind: q, key: h, query: [['host', h, true]] }, where(x => ctx.hosts(x).includes(h))); continue; }
      if (q === 'arrived' || q === 'left') {
        const at = q === 'left' ? 'last_seen' : 'first_seen', m = text(f[at]).slice(0, 7);
        if (/^\d{4}-\d{2}$/.test(m)) give({ kind: q, key: m, query: [['cat', 'bricks', false], [q === 'left' ? 'gone' : 'new', m, false]] }, where(x => brick(x) && text(x[at]).slice(0, 7) === m));
        continue;
      }
      if (q === 'mail') { const d = facet(f, 'site')[0]; if (d && d !== ctx.domain) give({ kind: q, key: d, query: [cat, ['site', d, true]] }, where(x => mine(x) && facet(x, 'site').includes(d))); continue; }
      if (FACETS[q]) {
        const k = facet(f, q)[0], free = q === 'site';
        // A shape without a number is the value itself.
        if (k && (q !== 'shape' || k.includes('#'))) give({ kind: q, key: k, query: [...(free ? [] : [cat]), [q, k, true]] }, where(x => (free || mine(x)) && facet(x, q).includes(k)));
        continue;
      }
      const value = (x) => { const n = ctx.notes(x).find(e => e[0] === q); return n ? n[2] : []; };
      const k = value(f)[0];
      if (k !== undefined) give({ kind: 'field', name: q, key: k, query: [...(ACROSS.has(q) ? [] : [cat]), ['m.' + q, k, true]] }, where(x => (ACROSS.has(q) || mine(x)) && value(x).includes(k)));
    }
    return out;
  }

  /* ---- Outside ----
     What never leaves: a secret, wherever it stands. */
  const SECRET = /AKIA[0-9A-Z]{12}|[sr]k_(?:live|test)_|gh[pousr]_[A-Za-z0-9]{10}|xox[abeprs]-|\bSG\.[\w-]{10}|eyJ[\w-]{8,}\.|-----BEGIN|hooks\.slack\.com\/services|\/\/[^/\s@]{1,200}:[^/\s@]{1,200}@/;
  const SECRET_FIELD = /[?&;#][\w.-]*(?:pass|pwd|mdp|token|secret|api_?key|access_?key|signature|auth|session|jwt|credential)[\w.-]*=[^&\s]|[?&;#](?:key|sig|sid)=[^&\s]/i;
  // Set the same way on most servers, or written anew for each answer.
  const ORDINARY = ['server', 'x_powered_by', 'hsts', 'cf_ray', 'aws_cf_id', 'via', 'pingback', 'x_content_type', 'x_xss', 'referrer', 'x_cache', 'cf_cache',
    'github_req', 'vercel_id', 'vercel_cache', 'netlify_id', 'runtime', 'drupal_cache', 'drupal_dynamic'];
  const CONDITIONS = {
    public: (d) => d.tier === 'public', paste: (d) => ['pastebin', 'gist', 'jsfiddle', 'codepen'].includes(d.service), username: (d) => d.kind === 'username', btc: (d) => d.type === 'btc', eth: (d) => d.type === 'eth', ua: (d) => /^UA-/i.test(d.v),
    publisher: (d) => d.type === 'adsense_publisher', wp_theme: (d) => d.cms === 'wordpress' && d.kind === 'theme', wp_plugin: (d) => d.cms === 'wordpress' && d.kind === 'plugin',
    // "7" or "1234567" designates nobody.
    distinctive: (d) => d.v !== d.domain && (/[a-z]/i.test(d.v) || d.v.length >= 9),
    sentence: (d) => /description|title|author|copyright|site_name/.test(d.property || '') && d.v.length >= 12,
    // "ALLOW-FROM https://..." names a host; SAMEORIGIN and DENY are everywhere.
    rare_header: (d) => !ORDINARY.includes(d.type) && !(d.type === 'x_frame' && /^\s*(?:sameorigin|deny)\s*$/i.test(d.value)), versioned: (d) => ['server', 'x_powered_by'].includes(d.type) && /\d/.test(d.value),
  };
  function facts(f, ctx) {
    const m = f.metadata || {}, v = text(f.value), page = ctx.page || null, d = Object.create(null);
    for (const [k, x] of Object.entries(m)) if (typeof x === 'string' || typeof x === 'number') d[k] = String(x);
    let url = /^https?:/i.test(text(m.url)) ? text(m.url) : (/^https?:\/\//i.test(v) ? v : '');
    if (!url && /^\/(?!\/)/.test(v) && (page || m.host)) url = `http://${m.host || page.host}${v}`;
    // Off the main host, a path is written after its host: "intranet.example/backup/db.sql".
    if (!url && m.host && v.startsWith(m.host + '/')) url = 'http://' + v;
    return Object.assign(d, {
      v, url, domain: ctx.domain || '', org: ctx.org || ctx.domain || '', site: facet(f, 'site')[0] || '',
      base: text(m.file || url.split(/[?#]/)[0]).split('/').filter(Boolean).pop() || '',
      e164: f.category === 'phones' ? text(m.normalized || m.value) : '', value: text(m.value),
      account: v.replace(/^(UA-\d+)-\d+$/i, '$1'), seau: text(m.bucket).split(':').pop(), siren: f.category === 'french_business_ids' ? sirenOf(f) : '',
      fpr: /^[0-9A-F]{16,40}$/i.test(text(m.identifier)) ? m.identifier : text(m.key_id),
      // "PHP/7.0.33-0+deb9u1" is PHP 7.0.33 to NVD: a packager's suffix matches nothing.
      product: text(m.value).split(/[\s(]/)[0].replace('/', ' ').replace(/( \d[\w.]*)[-+~].*$/, '$1'),
      invitation: f.category === 'invite_links' && m.platform === 'slack' && m.code ? `join.slack.com/t/${m.code}` : '',
    });
  }
  /* -> [{ service, name, learns, nature, url }]. nature 'target': the address
     is the target's or its space at a provider, whose logs keep the visit; it
     is given to be copied, never opened. ctx: domain, org, page ({ host } of
     the page it was read on), secrets (strings that must not leave). */
  function outside(f, ctx) {
    const t = TABLE[f.category];
    if (!t) return [];
    const d = facts(f, ctx), out = [], domain = text(ctx.domain).toLowerCase();
    for (const [service, form, cond] of t.outside) {
      if (cond && !CONDITIONS[cond](d)) continue;
      let lacks = false;
      // An address stays an address; a word goes in a parameter.
      const path = /^(?:https:\/\/)?\{(?:url|pivot_url|v)\}/.test(form) || form.includes('web.archive.org/web/*/');
      const url = form.replace(/\{(\w+)\}/g, (_, k) => {
        const x = d[k];
        if (!x) { lacks = true; return ''; }
        // "%20" in an address is a space already written: left as it is. "#"
        // belongs to it, except inside the address of the archive.
        try { return !path ? encodeURIComponent(x) : encodeURI(x).replace(/%25(?=[0-9a-f]{2})/gi, '%').replace(/#/g, form[0] === '{' ? '#' : '%23'); } catch (_e) { lacks = true; return ''; }
      });
      if (lacks || !/^https?:\/\/[^/]/i.test(url)) continue;
      const [name, learns, nature] = SERVICES[service], h = hostOf(url), mine = !!domain && (h === domain || h.endsWith('.' + domain));
      const end = nature === 'target' || mine ? 'target' : nature || 'third';
      if (end !== 'target' && leaks(url, ctx.secrets)) continue;
      if (!out.some(x => x.url === url)) out.push({ service: end === 'target' ? 'target' : service, name, learns: end === 'target' ? 'target' : learns, nature: end, url });
    }
    return out;
  }
  // Whether an address carries something that must not be given to anyone.
  // An address given to a service can hold another one, written once more.
  function leaks(url, secrets) {
    let s = url;
    for (let turn = 0; turn < 4; turn++) {
      if (SECRET.test(s) || SECRET_FIELD.test(s.replace(/^[^?]*\?(?:q|query|s|keywords)=/, '&'))) return true;
      for (const x of secrets || []) if (x.length >= 8 && s.includes(x)) return true;
      let next = s;
      try { next = decodeURIComponent(s); } catch (_) {}
      if (next === s) return false;
      s = next;
    }
    return false;
  }
  // The strings of a report that never leave it.
  function secretsOf(all) {
    const out = new Set();
    for (const f of all) {
      const m = f.metadata || {};
      if ((f.category === 'api_keys' && m.tier !== 'public') || f.category === 'jwt_tokens') { out.add(text(f.value)); if (m.token) out.add(text(m.token)); }
    }
    return out;
  }
  const why = (category) => (TABLE[category] || {}).none || '';

  return { notes, index, crossings, inside, outside, facet, hostOf, named, secretsOf, why, idsOf, derived, TABLE, SERVICES, COLUMN, BRICKS, RARE, WIDE };
})();
if (typeof module !== 'undefined') module.exports = Pivots;
