'use strict';
/* ===== CARDS =====
   One card per person or account, per organisation, per piece of
   infrastructure (an advertising account, a bucket, a host): the findings
   that are identifiers of the same one, brought together, each with the
   reason it is there and how strong that reason is.

     same      the identifier is the same, character for character
     declared  a page gives one as the other's: the data of a person, the text
               of a mail link, the address an organisation gives as its own
     reader    the reader said so (casefile.js)
     name      only the names look alike. It never brings anything together:
               it is written on both cards, for the reader to decide.

   What keeps a card from swallowing the others:
     - a card holds one name at most, unless the reader puts two together;
     - what several names are given (a shared mailbox, a switchboard, the page
       of the company) is nobody's: it links their cards, and no more;
     - info@, contact@ and their like belong to a mail domain, not to a person;
     - a card never takes in a card of another kind: the agency, the host or
       the tag manager of a whole site is a card beside the others;
     - a finding that cites two identifiers (a comment, a form) stands on both
       cards and joins neither;
     - an identifier more than Pivots.RARE findings carry brings none of them.

   This file only computes, from the findings of the report and the index of
   pivots.js. It knows nothing of the page nor of its language.

     const r = Cards.build(findings, ix, { notes, domain, links, print });
     r.list                 the cards
     r.of.get(i)            the card a finding is an identifier of
     r.on(i)                every card it stands on
     Cards.unite(a, b, …), Cards.separate(card, i, …)   for CaseFile.link

   A finding is { category, value, first_seen, last_seen, metadata }; links are
   those of the case file, print(i) the fingerprint of a finding. */
const Cards = (() => {
  const Piv = typeof Pivots !== 'undefined' ? Pivots : require('./pivots.js');
  const low = (v) => String(v == null ? '' : v).trim().toLowerCase();
  const plain = (s) => String(s == null ? '' : s).normalize('NFKD').replace(/[̀-ͯ]/g, '').toLowerCase();
  const letters = (s) => plain(s).replace(/[^a-z0-9]/g, '');
  const put = (map, k, x) => { if (!map.has(k)) map.set(k, []); map.get(k).push(x); };

  /* ---- What designates nobody ----
     The mailboxes and the webmails are those of the server
     (extractor/highlights.py): a test holds the two together. */
  const SHARED = new Set(('info infos contact contacts support hello bonjour team equipe office marketing press presse sales vente ventes commercial rgpd dpo careers '
    + 'jobs emploi recrutement recruiting handicap accessibilite hr rh accueil direction compta comptabilite facturation billing sav service-client serviceclient webmaster '
    + 'admin administrateur administration secretariat communication newsletter abuse postmaster help aide boutique shop commande commandes reservation reservations devis '
    + 'partenariats juridique legal privacy security securite technique tech it formation evenements events mairie noreply no-reply ne-pas-repondre service clients client '
    + 'general mail email partners partner investors investisseurs qualite quality export achat achats purchasing logistique hosting hostmaster web dev root test demo '
    + 'feedback enquiries enquiry inquiries orders order customerservice customercare helpdesk media recruitment job hiring donotreply notifications notification alerts '
    + 'alert reporting backup deploy bot api ops vae scolarite inscription inscriptions admission admissions candidature candidatures redaction alternance bibliotheque '
    + 'campus hotline stage stages news').split(' '));
  const WEBMAIL = new Set(('gmail.com googlemail.com yahoo.com yahoo.fr hotmail.com hotmail.fr outlook.com outlook.fr live.com live.fr msn.com orange.fr wanadoo.fr free.fr laposte.net '
    + 'sfr.fr neuf.fr icloud.com me.com gmx.com gmx.fr gmx.de proton.me protonmail.com aol.com yandex.ru mail.ru club-internet.fr aliceadsl.fr bbox.fr numericable.fr web.de libero.it').split(' '));
  const isRole = (w) => SHARED.has(w);
  // "sales-emea@", "contact.presse@", "support2@": a function and what
  // narrows it. "it.rossi@" is somebody: a short word does not decide.
  function sharedMailbox(local) {
    const s = plain(local).split('+')[0].replace(/\d+$/, '');
    if (isRole(s)) return true;
    const w = s.split(/[._-]+/).filter(Boolean);
    return w.length > 1 && ((w[0].length > 3 && isRole(w[0])) || w.every(isRole));
  }
  const NO_LOGIN = new Set(('admin administrator administrateur root www www-data wwwrun apache httpd nginx nobody user users guest test demo ftp ftpuser git svn cvs deploy ubuntu debian '
    + 'centos ec2-user vagrant docker mysql postgres postgresql oracle wordpress wp joomla drupal webmaster web site home public default system daemon mail backup dev staging prod '
    + 'production app author editor owner sa dbo').split(' '));
  const NO_HOST = /^(?:localhost|127\.|0\.0\.0\.0$|255\.|::1$)|(?:^|\.)(?:example\.(?:com|org|net)|localhost|localdomain)$/;

  /* ---- What a finding is ----
     { type, keys, name: that of a person or of an organisation, dom: the mail
     domain of a shared mailbox, words: what a name is compared by }, or null
     when it is no identifier. Two findings with a key in common are the same. */
  const PLATFORM = { x: 'twitter' };
  function acct(platform, handle) {
    const p = low(platform), h = low(handle).replace(/^@/, '');
    return p && h ? 'acct:' + (PLATFORM[p] || p) + ':' + h : '';
  }
  const dbHost = (v) => { const m = /@([^/:?#\s,@]{1,253})/.exec(String(v).slice(0, 1000)); return m ? low(m[1]) : ''; };
  // The account of a service, by the field that holds it.
  const VENDORS = { support_chat: 'tenant_id', email_marketing: 'account_id', payment_processors: 'merchant_id', cookie_consent: 'account_id', cdn_accounts: 'account_id',
    affiliate_ids: 'affiliate_id', baas_configs: 'resource_id', cloud_resource_ids: 'resource_id', microsoft365_tenants: 'tenant_id', captcha_providers: 'sitekey' };
  const strings = (x) => (Array.isArray(x) ? x.filter(v => typeof v === 'string') : []);
  function seedOf(f, domain) {
    const m = f.metadata || {}, v = String(f.value == null ? '' : f.value);
    const login = (s) => [[letters(s), 'login']];
    const person = (keys, words) => ({ type: 'person', keys: keys.filter(Boolean), words });
    const infra = (key) => (key ? { type: 'infra', keys: [key] } : null);
    const host = (h) => { const x = low(h).replace(/\.$/, ''); return x && x !== domain && x !== 'www.' + domain && !NO_HOST.test(x) ? infra('host:' + x) : null; };
    switch (f.category) {
      case 'persons': return { type: 'person', keys: [], name: v, words: nameWords(v) };
      case 'emails': {
        const [local, at] = low(v).split('@');
        if (!local || !at) return null;
        if (!sharedMailbox(local)) return person(['email:' + low(v)], login(local));
        return WEBMAIL.has(at) ? { type: 'org', keys: ['email:' + low(v)] } : { type: 'org', keys: ['email:' + low(v)], dom: at };
      }
      case 'usernames': return NO_LOGIN.has(low(v)) ? null : person(['login:' + low(v)], login(v));
      case 'server_paths': return m.os_user && !NO_LOGIN.has(low(m.os_user)) ? person(['login:' + low(m.os_user)], login(m.os_user)) : null;
      case 'social_profiles': {
        const key = acct(m.platform, m.handle), company = /linkedin\.com\/(?:company|school|showcase)\/|viadeo\.com\/(?:[a-z]{2}\/)?company\/|xing\.com\/companies\//i.test(m.url || v);
        return key ? { type: company ? 'org' : 'person', keys: [company ? 'page:' + key.slice(5) : key], words: login(m.handle) } : null;
      }
      case 'messaging_handles': {
        const key = acct(m.platform, m.handle), local = String(m.handle || '').split('@')[0];
        return key ? person([key, /@./.test(String(m.handle).slice(1)) ? 'email:' + low(m.handle) : ''], login(local)) : null;
      }
      case 'github_repos': return m.owner ? person([acct('github', m.owner)], login(m.owner)) : null;
      case 'organizations': return { type: 'org', keys: [], name: v, words: orgWords(v) };
      case 'french_business_ids': {
        const d = v.replace(/\D/g, ''), s = String(m.siren || (d.length === 14 ? d.slice(0, 9) : d.length >= 9 ? d.slice(-9) : ''));
        return s ? { type: 'org', keys: ['siren:' + s] } : null;
      }
      case 'company_registrations': return v ? { type: 'org', keys: ['reg:' + low(v)] } : null;     // the register is in the value
      case 'analytics_trackers': return low(v) === domain ? null : infra(tagKey(v, m.type));     // Plausible's account is the name of the site
      case 'adsense_ids':   // one only an ads.txt names may be that of the network selling the site's space
        if (Array.isArray(m.read_in) && m.read_in.length === 1 && m.read_in[0] === 'ads') return null;
        return m.type === 'adsense_publisher' || /pub-\d+$/i.test(v) ? infra(tagKey(v, '')) : null;
      case 'cloud_buckets': return infra(m.bucket || v ? 'bucket:' + low(m.bucket || v) : '');
      case 'internal_ips': case 'subdomains': case 'internal_hosts': return host(v);
      case 'related_domains': return host(m.domain);
      case 'connection_strings': return host(dbHost(v));
      case 'url_credentials': return host(m.host || dbHost(v));
      default: {
        const id = VENDORS[f.category] && low(m[VENDORS[f.category]]);
        return id ? infra(`vendor:${f.category}:${low(m.vendor || m.platform || m.processor || m.provider || m.network)}:${id}`) : null;
      }
    }
  }
  // "UA-1234-2" is the second site of the account UA-1234; "ca-pub-1" and
  // "pub-1" are the same publisher. The site 7 of a Matomo is not the site 7 of
  // another service: any other number goes with the name of its own.
  function tagKey(v, type) {
    const s = low(v), ua = /^(ua-\d+)-\d+$/.exec(s), pub = /(pub-\d+)$/.exec(s);
    return s ? (ua ? 'tag:' + ua[1] : pub ? 'tag:' + pub[1] : `tag:${low(type)} ${s}`) : '';
  }
  /* The forms a name is written in as a login: [word, how close]. 'full' has
     all of it, 'initial' only the first letter of one part. */
  const WORD_MIN = 5;
  function nameWords(name) {
    const w = String(name).slice(0, 200).split(/[\s.-]+/).map(letters).filter(Boolean), out = [];
    if (w.length < 2) return w.map(x => [x, 'full']);
    const add = (k, how) => { if (!out.some(o => o[0] === k)) out.push([k, how]); };
    for (const cut of new Set([1, w.length - 1])) {
      const a = w.slice(0, cut).join(''), b = w.slice(cut).join('');
      add(a + b, 'full'); add(b + a, 'full');
      if (b.length >= 3) { add(a[0] + b, 'initial'); add(b + a[0], 'initial'); }
    }
    return out;
  }
  const LEGAL = new Set(('sa sas sasu sarl eurl sci snc scop ltd limited llc llp plc inc incorporated corp corporation co company gmbh ag kg bv nv spa srl ab oy the le la les').split(' '));
  function orgWords(name) {
    const w = String(name).slice(0, 200).split(/[\s.,&-]+/).map(letters).filter(Boolean), own = w.filter(x => !LEGAL.has(x));
    return [[(own.length ? own : w).join(''), 'full']];
  }
  // A social address without its scheme, its "www." and its last slash.
  const address = (u) => low(u).replace(/^https?:\/\//, '').replace(/^www\./, '').replace(/^x\.com\//, 'twitter.com/').split(/[?#]/)[0].replace(/\/+$/, '');
  const AUTHOR = /\/(?:author|auteur|autor|autore|users?|members?|profil(?:e|es)?|people)\/([A-Za-z0-9][\w.-]{1,58})\/?$/;

  /* ---- Captures ----
     "1-4,9" as [[1, 4], [9, 9]]: a value on a thousand pages is one pair. */
  function runs(s) {
    const out = [];
    if (typeof s === 'string') for (const r of s.split(',')) { const m = /^(\d+)(?:-(\d+))?$/.exec(r); if (m) out.push([Number(m[1]), Number(m[2] || m[1])]); }
    return out;
  }
  function merge(lists) {
    const all = lists.flat().sort((a, b) => a[0] - b[0]), out = [];
    for (const [a, b] of all) { const last = out[out.length - 1]; if (last && a <= last[1] + 1) last[1] = Math.max(last[1], b); else out.push([a, b]); }
    return out;
  }
  function common(a, b) {
    const out = [];
    for (let i = 0, j = 0; i < a.length && j < b.length;) {
      const lo = Math.max(a[i][0], b[j][0]), hi = Math.min(a[i][1], b[j][1]);
      if (lo <= hi) out.push([lo, hi]);
      if (a[i][1] < b[j][1]) i += 1; else j += 1;
    }
    return out;
  }
  const count = (l) => l.reduce((n, [a, b]) => n + b - a + 1, 0);

  const RANK = ['persons', 'organizations', 'emails', 'usernames', 'social_profiles', 'messaging_handles', 'github_repos', 'french_business_ids', 'company_registrations', 'subdomains', 'internal_ips', 'internal_hosts',
    'analytics_trackers', 'adsense_ids', 'cloud_buckets'];
  const rank = (c) => { const i = RANK.indexOf(c); return i < 0 ? RANK.length : i; };
  const LIKE_MAX = 12;             // cards of one name written on each other; past it, only their number

  function build(all, ix, ctx) {
    const domain = low(ctx.domain), seeds = all.map(f => seedOf(f, domain)), meta = (i) => all[i].metadata || {}, val = (i) => String(all[i].value == null ? '' : all[i].value);
    const each = {}, byKey = new Map(), byDom = new Map(), byUrl = new Map();
    all.forEach((f, i) => { (each[f.category] || (each[f.category] = [])).push(i); });
    const of_ = (cat) => each[cat] || [];
    seeds.forEach((s, i) => { if (s) { for (const k of s.keys) put(byKey, k, i); if (s.dom) put(byDom, s.dom, i); } });
    for (const i of of_('social_profiles')) if (seeds[i]) put(byUrl, address(meta(i).url || val(i)), i);

    /* ---- The reader's word ---- */
    const at = new Map(), apart = new Map(), said = [], taken = [];
    // A finding by each of its fingerprints: a decision of 3.2.1 is under its own writing.
    if (ctx.links && ctx.links.length) all.forEach((_, i) => { for (const p of ctx.prints ? ctx.prints(i) : [ctx.print(i)]) at.set(p, i); });
    for (const [a, b, x] of ctx.links || []) {
      const i = at.get(a), j = at.get(b);
      if (i === undefined || j === undefined) continue;
      if (x === -1) { put(apart, i, j); put(apart, j, i); taken.push([i, j]); } else if (seeds[i] && seeds[j]) said.push({ a: i, b: j, how: 'reader', why: 'reader' });
    }
    // Of two kept apart, the one taken out: the second, the first being the
    // card it was taken out of (CaseFile.link keeps their order). Not the
    // later of the two: a deeper scan may see it first.
    const gone = new Set(taken.filter(([i, j]) => seeds[i] && seeds[j]).map(([, j]) => j));

    /* ---- What brings two identifiers together ----
       edges join two cards; links are only written on both. */
    const edges = [], links = [];
    for (const [k, l] of byKey) {
      const hub = l.find(i => !gone.has(i)) ?? l[0];
      for (const i of l) if (i !== hub) edges.push({ a: hub, b: i, how: 'same', why: k.split(':')[0], say: k.slice(k.indexOf(':') + 1) });
    }
    const names = new Map(), orgs = new Map(), mail = new Map(), phone = new Map(), alias = new Map();
    for (const i of of_('persons')) names.set(low(val(i)), i);
    for (const i of of_('organizations')) orgs.set(low(val(i)), i);
    for (const i of of_('emails')) if (seeds[i]) mail.set(low(val(i)), i);       // an imported scan may hold one without its "@"
    for (const i of of_('phones')) put(phone, letters(meta(i).value || val(i)), i);
    // What the pages give to a name, with every name it was given to.
    const given = new Map();
    const give = (key, name, to, why, say) => { const g = given.get(key) || { to, why, say, by: [] }; given.set(key, g); if (!g.by.includes(name)) g.by.push(name); };
    for (const i of of_('persons')) {
      const d = meta(i).declared;
      if (!d || typeof d !== 'object') continue;
      for (const e of strings(d.email)) if (mail.has(low(e))) give('email:' + low(e), i, [mail.get(low(e))], 'data', e);
      for (const p of strings(d.phone)) if (phone.has(letters(p))) give('phone:' + letters(p), i, phone.get(letters(p)), 'data', p);
      for (const u of strings(d.url)) {
        const h = Piv.hostOf(u), m = (h === domain || h.endsWith('.' + domain)) && AUTHOR.exec(u.slice(0, 500)), login = m && 'login:' + low(m[1]);
        if (byUrl.has(address(u))) give('url:' + address(u), i, byUrl.get(address(u)), 'data', u);
        else if (login && byKey.has(login)) give(login, i, byKey.get(login), 'data', m[1]);
      }
      for (const o of strings(d.org)) if (orgs.has(low(o))) links.push({ a: i, b: orgs.get(low(o)), how: 'declared', why: 'org', say: o });
    }
    // The names on the links of an address: a person of the report, or a name
    // nothing else in the report has.
    for (const i of of_('emails')) for (const n of seeds[i] ? strings(meta(i).named) : []) {
      if (names.has(low(n))) give('email:' + low(val(i)), names.get(low(n)), [i], 'link', val(i)); else put(alias, i, n);
    }
    const numbers = [];                    // a number is no card of its own: it goes on that of the one name it is given to
    for (const [key, g] of given) {
      const tel = key.startsWith('phone:'), nobody = !tel && g.to.every(i => seeds[i].type !== 'person');
      if (g.by.length === 1 && tel) numbers.push([g.by[0], g.to, g.say]);
      else if (g.by.length === 1 && !nobody) edges.push({ a: g.by[0], b: g.to[0], how: 'declared', why: g.why, say: g.say });
      else {
        if (!tel) for (const i of g.by) links.push({ a: i, b: g.to[0], how: 'declared', why: nobody ? 'mailbox' : 'several', say: g.say });
        const by = nobody ? [] : g.by.slice(0, LIKE_MAX);
        by.forEach((x, k) => by.slice(k + 1).forEach(y => links.push({ a: x, b: y, how: 'declared', why: 'several', say: g.say })));
      }
    }
    // The mailboxes of a domain are those of the organisation that gives this
    // domain as its own, when only one does.
    const site = new Map();
    for (const i of of_('organizations')) { const h = Piv.hostOf(meta(i).url); if (h) put(site, h, i); }
    for (const [d, l] of byDom) {
      const own = site.get(d) || [], one = own.length === 1, hub = one ? own[0] : l.find(i => !apart.has(i)) ?? l[0];
      for (const i of l) if (i !== hub) edges.push({ a: hub, b: i, how: one ? 'declared' : 'same', why: one ? 'site' : 'dom', say: d });
      if (own.length > 1) for (const i of own) links.push({ a: i, b: hub, how: 'declared', why: 'site', say: d });
    }

    /* ---- The cards ---- */
    const root = new Map(), box = new Map(), kept = new Map();
    seeds.forEach((s, i) => { if (s) { root.set(i, i); box.set(i, { m: [i], names: s.name ? 1 : 0 }); } });
    const find = (i) => { while (root.get(i) !== i) { root.set(i, root.get(root.get(i))); i = root.get(i); } return i; };
    const join = (e) => {
      const x = find(e.a), y = find(e.b);
      if (x === y) return;
      const [big, small] = box.get(x).m.length >= box.get(y).m.length ? [x, y] : [y, x], b = box.get(big), s = box.get(small);
      if (e.how !== 'reader' && (seeds[e.a].type !== seeds[e.b].type || b.names + s.names > 1)) { links.push(e); return; }
      if (apart.size && s.m.some(i => (apart.get(i) || []).some(j => root.has(j) && find(j) === big))) return;
      for (const i of s.m) b.m.push(i);
      b.names += s.names;
      root.set(small, big); box.delete(small);
      put(kept, e.a, { ...e, to: e.b }); put(kept, e.b, { ...e, to: e.a });
    };
    // What was taken out of a card is looked at last: the rest is by then
    // together without it, the anchor it was taken from included.
    const free = (e) => !gone.has(e.a) && !gone.has(e.b);
    said.concat(edges.filter(free), edges.filter(e => !free(e))).forEach(join);

    const before = (i, j) => (seeds[j].name ? 1 : 0) - (seeds[i].name ? 1 : 0) || rank(all[i].category) - rank(all[j].category)
      || low(all[i].first_seen).localeCompare(low(all[j].first_seen)) || (val(i) < val(j) ? -1 : 1);
    const list = [], of = new Map();
    for (const b of box.values()) {
      const anchor = b.m.reduce((x, i) => (i !== x && before(i, x) < 0 ? i : x)), s = seeds[anchor];
      const c = { id: list.length, anchor, type: s.type, members: [{ i: anchor, how: '', why: '' }], leaves: [], links: [], like: [], many: [], wide: [], apart: [] };
      // The reason of each is the link by which it is reached from the anchor.
      const seen = new Set([anchor]), line = [anchor];
      for (let k = 0; k < line.length; k++) for (const e of kept.get(line[k]) || []) if (!seen.has(e.to)) { seen.add(e.to); line.push(e.to); c.members.push({ i: e.to, how: e.how, why: e.why, say: e.say, from: line[k] }); }
      c.names = [...new Set(b.m.flatMap(i => alias.get(i) || []))].slice(0, 5);
      const kind = s.keys.length ? s.keys[0].slice(0, s.keys[0].indexOf(':')) : '';
      c.title = s.name || (c.type === 'person' && c.names.length === 1 ? c.names[0] : s.dom || (kind === 'host' || kind === 'login' ? s.keys[0].slice(kind.length + 1) : val(anchor)));
      c.kind = c.type === 'person' ? (s.name || c.names.length === 1 ? 'person' : 'account') : c.type === 'org' ? (s.dom ? 'dom' : kind === 'siren' || kind === 'reg' ? 'company' : 'org') : kind === 'host' || kind === 'bucket' ? kind : 'tag';
      for (const i of b.m) of.set(i, c);
      list.push(c);
    }

    /* ---- What cites an identifier ----
       A comment, a form, a file: on the card, and never a bridge to another. */
    const leafOn = new Map();
    const leaf = (c, i, how, why, say, from) => {
      if (of.get(i) === c || (leafOn.get(i) || []).includes(c)) return;
      if ((apart.get(i) || []).some(j => of.get(j) === c)) return;
      c.leaves.push({ i, how, why, say, from });
      put(leafOn, i, c);
    };
    for (const c of list) for (const { i } of c.members) for (const [kind, id, say] of cited(seeds[i])) {
      const wide = ix.wide && ix.wide.get(id), g = ix.by.get(id);
      if (wide && !c.wide.some(w => w.say === say)) c.wide.push({ say, n: wide });
      if (g) for (const j of g.idx) if (j !== i && (kind !== 'login' || writes(all[j], say, ctx.notes))) leaf(c, j, 'same', kind, say, i);
    }
    for (const [i, to, say] of numbers) for (const j of to) leaf(of.get(i), j, 'declared', 'data', say, i);
    for (const j of of_('gravatar_hashes')) { const i = mail.get(low(meta(j).matched_email)); if (i !== undefined) leaf(of.get(i), j, 'same', 'gravatar', val(i), i); }
    for (const j of of_('meta_info')) if (/^twitter:(?:site|creator)$/.test(meta(j).property || '')) { const l = byKey.get(acct('twitter', val(j))); if (l) leaf(of.get(l[0]), j, 'same', 'acct', val(j), l[0]); }

    /* ---- Links that stay links ---- */
    const drawn = new Set();
    const link = (e) => {
      const x = of.get(e.a), y = of.get(e.b);
      if (!x || !y || x === y) return;
      const k = Math.min(x.id, y.id) + ',' + Math.max(x.id, y.id) + ',' + e.why + ',' + low(e.say);
      if (drawn.has(k)) return;
      drawn.add(k);
      x.links.push({ card: y, how: e.how, why: e.why, say: e.say });
      y.links.push({ card: x, how: e.how, why: e.why, say: e.say, back: true });
    };
    links.forEach(link);
    // An address stands at a mail domain: said, and proof of nothing more.
    for (const i of of_('emails')) {
      const d = low(val(i)).split('@')[1], l = byDom.get(d) || ((site.get(d) || []).length === 1 ? site.get(d) : null);
      if (l && seeds[i] && seeds[i].type === 'person' && !WEBMAIL.has(d)) link({ a: i, b: l[0], how: 'same', why: 'at', say: d });
    }

    /* ---- Names that look alike ---- */
    const words = new Map(), named = (c) => all[c.anchor].category === 'persons';
    for (const c of list) {
      const mine = new Map();
      for (const { i } of c.members) for (const [w, how] of (seeds[i].words || []).concat((alias.get(i) || []).flatMap(nameWords))) if (w.length >= WORD_MIN && (!mine.has(w) || how === 'full')) mine.set(w, how);
      for (const [w, how] of mine) put(words, w, { c, how });
    }
    for (const [w, l] of words) {
      // Two people with the same initial and surname do not look alike for it.
      if (l.length < 2 || l.every(x => x.how === 'initial')) continue;
      if (l.length > LIKE_MAX) { for (const x of l) x.c.many.push({ say: w, n: l.length - 1 }); continue; }
      l.forEach((x, k) => l.slice(k + 1).forEach(y => {
        if ((x.how === 'initial' && y.how === 'initial') || x.c.like.some(o => o.card === y.c)) return;
        if (apart.size && x.c.members.some(m => (apart.get(m.i) || []).some(j => of.get(j) === y.c))) return;
        const why = x.how === 'initial' || y.how === 'initial' ? 'initial' : 'full';
        x.c.like.push({ card: y.c, why, say: w }); y.c.like.push({ card: x.c, why, say: w });
      }));
    }
    // "j.martin@" is Jeanne's or Jean's: each of the two is told of the other.
    for (const c of list) for (const k of c.like) k.others = named(c) === named(k.card) ? [] : (named(c) ? k.card : c).like.map(o => o.card).filter(o => named(o) && o !== c && o !== k.card);

    for (const [i, j] of taken) for (const [a, b] of [[i, j], [j, i]]) { const c = of.get(a); if (c && of.get(b) !== c && c.anchor === a) c.apart.push({ i: b, from: a }); }
    for (const c of list) {
      const idx = c.members.concat(c.leaves).map(m => m.i);
      c.runs = merge(idx.map(i => runs(meta(i).pages)));
      c.captures = count(c.runs);
      c.first = c.last = '';
      for (const i of idx) {
        const a = String(all[i].first_seen || ''), b = String(all[i].last_seen || a);
        if (a && (!c.first || a < c.first)) c.first = a;
        if (b > c.last) c.last = b;
      }
      c.addresses = c.members.filter(m => all[m.i].category === 'emails' && seeds[m.i].type === 'person').length;
      c.jobs = strings((meta(c.anchor).declared || {}).job);
    }
    return { list, of, on: (i) => (of.has(i) ? [of.get(i)] : []).concat(leafOn.get(i) || []) };
  }

  // Where the index of pivots.js keeps what cites an identifier: [kind, key, as written].
  function cited(s) {
    const out = [];
    for (const k of s.keys) {
      const cut = k.indexOf(':'), kind = k.slice(0, cut), id = k.slice(cut + 1);
      if (kind === 'login') { if (letters(id).length >= WORD_MIN) out.push([kind, '~' + letters(id), id]); }
      else if (kind === 'email' || kind === 'host' || kind === 'siren' || kind === 'reg') out.push([kind, id, id]);
      else if (kind === 'tag') { const own = id.split(' ').pop(); out.push([kind, own, own]); }
      else if (kind === 'bucket') { const name = id.split(':').pop().split('/')[0]; if (name.length >= WORD_MIN) out.push([kind, name, name]); }
    }
    return out;
  }
  // Whether a finding writes this login, and not a name that resembles it.
  function writes(f, login, notes) {
    if (f.category === 'html_comments') {
      const s = low(String(f.value).slice(0, 2000));
      for (let k = s.indexOf(login); k >= 0; k = s.indexOf(login, k + 1)) if (!/[\w.-]/.test(s[k - 1] || '') && !/[\w-]/.test(s[k + login.length] || '')) return true;
      return false;
    }
    return !['persons', 'emails', 'usernames'].includes(f.category) && notes(f).some(([name, , parts]) => /^(?:db_user|user|os_user)$/.test(name) && parts.some(p => low(p) === login));
  }

  /* ---- What the reader decides ----
     Changes for CaseFile.link. Uniting forgets what kept the two apart;
     taking one out forgets what the reader had joined it by. */
  // print(i) may give every fingerprint of a finding, that of 3.2.1 with it:
  // what was decided under any of them is changed; a new link takes the first.
  const fps = (print, i) => [].concat(print(i));
  const prints = (c, print) => new Set(c.members.concat(c.leaves).flatMap(m => fps(print, m.i)));
  const between = (a, b) => ([p, q]) => (a.has(p) && b.has(q)) || (a.has(q) && b.has(p));
  function unite(x, y, links, print) {
    return links.filter(l => l[2] === -1).filter(between(prints(x, print), prints(y, print))).map(([p, q]) => [p, q, 0]).concat([[fps(print, x.anchor)[0], fps(print, y.anchor)[0], 1]]);
  }
  function separate(c, i, links, print) {
    const rest = prints(c, print), mine = new Set(fps(print, i));
    for (const p of mine) rest.delete(p);
    return links.filter(l => l[2] === 1).filter(between(mine, rest)).map(([p, q]) => [p, q, 0]).concat([[fps(print, c.anchor)[0], fps(print, i)[0], -1]]);
  }

  return { build, unite, separate, seedOf, sharedMailbox, nameWords, orgWords, runs, merge, common, count, SHARED, WEBMAIL, LIKE_MAX, TYPES: ['person', 'org', 'infra'] };
})();
if (typeof module !== 'undefined') module.exports = Cards;
