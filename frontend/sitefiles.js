'use strict';
/* ===== FILES OF THE SITE =====
   The scripts, robots.txt, sitemaps, security.txt and ads.txt the archive
   kept, read in place of some pages when the reader asks for it on the scope
   page. How many, and what it takes from the pages, is the server's to say
   (POST /api/scan/files): it makes the choice the scan will make, from the
   index it already holds, and asks the archive for nothing. Then, in a
   report, which values a file gave.

   Loaded before app.js, whose state and helpers (t, esc, nfmt, scopeDomain…)
   are read once a page is shown. */
const SiteFiles = (() => {
  const KINDS = ['script', 'robots', 'sitemap', 'security', 'ads'];
  const WAIT = 350;            // ms without a change of the selection before it is counted
  let on = false, timer = null;
  let key = '';                // the selection last asked about
  let plan = null;             // its answer; { failed: true } when there is none

  const box = (id) => document.getElementById(id);
  const offered = () => scopeSource === 'wayback';
  const count = (k, n) => t('sf.' + k + (n === 1 ? '1' : 's')).replace('{n}', nfmt(n));
  const kinds = (by) => KINDS.filter(k => (by || {})[k]).map(k => count(k, by[k])).join(', ');

  function reset() {
    clearTimeout(timer);
    on = false; key = ''; plan = null;
    if (box('scope-files-on')) box('scope-files-on').checked = false;
    draw();
  }
  function toggle(v) {
    on = !!v; key = ''; plan = null;
    updateScopeEstimate();
  }

  /* What the request says of it, launch and count alike. The words left out
     hold for the files; the server knows the other choices by the captures it
     is handed. */
  function into(body) {
    if (!on || !offered()) return body;
    body.config = body.config || {};
    body.config.site_files = true;
    if (scopeExcludeKeywords.length) body.config.exclude_keywords = scopeExcludeKeywords;
    return body;
  }

  // Called with the selection each time the page counts it, null when there is
  // none to count.
  function sync(picked) {
    const row = box('scope-set-files');
    if (row) row.style.display = offered() ? '' : 'none';
    if (on && offered() && picked && picked.length) {
      let h = 0;
      for (const p of picked) { const s = p.timestamp + p.url; for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) | 0; }
      const now = [scopeDomain, picked.length, h, scopeExcludeKeywords.join('\n')].join('|');
      if (now !== key) {
        key = now; plan = null;
        clearTimeout(timer);
        timer = setTimeout(() => ask(now, scopeDomain, picked), WAIT);
      }
    } else { clearTimeout(timer); key = ''; plan = null; }
    draw();
  }
  async function ask(asked, domain, picked) {
    let d = null;
    try {
      const r = await fetch(API + '/api/scan/files', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(into({ domain, selected_snapshots: picked.map(p => ({ timestamp: p.timestamp, url: p.url })) })) });
      if (r.ok) d = await r.json();
    } catch (_) {}
    if (asked !== key) return;      // the selection has changed since
    plan = d || { failed: true };
    draw();
  }

  const REASONS = ['none', 'few_pages', 'old_index', 'no_index', 'error', 'commoncrawl'];
  const why = (p) => t('sf.why.' + (REASONS.includes(p.reason) ? p.reason : 'error'));
  // "Reads 14 files in place of 14 pages": the line of the setting.
  function said() {
    if (!on) return t('sf.off');
    if (scopeFallback) return t('sf.on');
    if (!plan) return key ? t('sf.counting') : t('sf.on');
    if (plan.failed) return t('sf.failed');
    return plan.files ? t(plan.files === 1 ? 'sf.val1' : 'sf.val').replace(/\{n\}/g, nfmt(plan.files)) : t('sf.zero');
  }
  // Under the count of the launch bar.
  function line() {
    if (!on || !offered() || scopeFallback) return '';
    if (!plan || plan.failed || !plan.files) return said() + '.';
    return t('sf.sum').replace('{t}', nfmt(plan.requests)).replace('{n}', nfmt(plan.files)).replace('{p}', nfmt(plan.pages));
  }
  function detail() {
    if (!on) return '';
    if (scopeFallback) return `<p>${esc(t('sf.unknown'))}</p>`;
    if (!plan) return '';
    if (plan.failed) return `<p>${esc(t('sf.failed_d'))}</p>`;
    const left = Object.entries(plan.left_out || {}).filter(([k, n]) => n && ['library', 'vendor', 'same_content'].includes(k))
      .map(([k, n]) => count('left.' + k, n));
    let out = plan.files
      ? `<p>${esc(t('sf.plan').replace('{k}', kinds(plan.by_kind)).replace('{c}', nfmt(plan.candidates)).replace('{p}', nfmt(plan.pages_left_out)))}</p>`
      : `<p>${esc(why(plan))}</p>`;
    if (left.length) out += `<p>${esc(t('sf.left').replace('{l}', left.join(', ')))}</p>`;
    // An index kept from before a kind was listed: its files are not asked for.
    const unlisted = (plan.unlisted || []).filter(k => KINDS.includes(k));
    if (unlisted.length) out += `<p>${esc(t('sf.unlisted').replace('{k}', unlisted.map(kind).join(', ')))}</p>`;
    if (plan.files) {
      out += `<div class="sc-scroll" tabindex="0" role="region" aria-label="${escAttr(t('sf.list'))}"><table class="dt sc-dt sc-files"><thead><tr>`
        + `<th scope="col">${esc(t('sf.col.file'))}</th><th scope="col">${esc(t('note.kind'))}</th><th scope="col" class="c-d">${esc(t('sf.col.date'))}</th></tr></thead><tbody>`
        + plan.chosen.map(f => `<tr><td class="mono">${esc(String(f.url).replace(/^https?:\/\//i, ''))}</td><td>${esc(kind(f.kind))}</td>`
          + `<td class="c-d t-num">${esc(String(f.timestamp).slice(0, 4) + '-' + String(f.timestamp).slice(4, 6) + '-' + String(f.timestamp).slice(6, 8))}</td></tr>`).join('')
        + `</tbody></table></div>`;
      if (plan.listed < plan.files) out += `<p>${esc(t('sf.more').replace('{n}', nfmt(plan.files - plan.listed)))}</p>`;
    }
    return out;
  }
  function draw() {
    if (box('scope-val-files')) box('scope-val-files').textContent = said();
    if (box('scope-files-plan')) box('scope-files-plan').innerHTML = detail();
    const s = box('scope-files-sum'), l = line();
    if (s) { s.textContent = l; s.hidden = !l; }
  }

  /* ---- In a report ---- */
  // One kind, as a word: what the scan noted of a value (read_in).
  const kind = (k) => (k === 'page' || KINDS.includes(k) ? t('sf.kind.' + k) : String(k));
  // Beside a value that no page showed: what did.
  function mark(f) {
    const by = f.metadata && f.metadata.read_in;
    if (!Array.isArray(by) || !by.length || by.includes('page')) return '';
    return ` <span class="r2-rev r2-infile">${esc(t(by.length === 1 && KINDS.includes(by[0]) ? 'sf.mark.' + by[0] : 'sf.mark.files'))}</span>`;
  }
  // Of a scan: what was read, and in place of how many pages.
  function row(meta) {
    const s = meta && meta.site_files;
    if (!s) return null;
    const n = KINDS.reduce((a, k) => a + (Number((s.read || {})[k]) || 0), 0);
    return [t('sf.row'), !s.files ? why(s) : t('sf.row_v').replace('{k}', n ? kinds(s.read) : t('sf.row_none')).replace('{p}', nfmt(s.pages_left_out))];
  }
  return { reset, toggle, sync, into, mark, kind, row };
})();
