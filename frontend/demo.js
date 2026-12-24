'use strict';
/* ===== SAMPLE REPORT =====
   What the page does differently with the sample report (backend/services/
   demo.py), a report whose site, people, keys and captures are invented:
   it says so, wherever it is read, and its captures open on this instance,
   which shows the text the sample keeps of them, instead of an archive that
   never had them. Everything else is the report of a real scan.

   Loaded before app.js, whose helpers are called once a page is shown. */
const Demo = (() => {
  const ID = 'demo', EARLIER = 'demo-2022', WEB = '/s/demo/web/', ARCHIVE = 'https://web.archive.org/web/';
  const on = (job) => !!(job && job.meta && job.meta.demo === true);
  const here = () => on(_r2.job);

  // Where a capture opens: its date and its address come after.
  const web = (job) => (on(job) ? WEB : ARCHIVE);
  const isCapture = (u) => String(u || '').startsWith(WEB);
  /* The same in a file, which has no instance to be relative to: with the
     address of this one, or nothing in a file opened from a disk, where there
     is none. */
  function inFile(job) {
    if (!on(job)) return (href) => href;
    const origin = !IS_EXPORT && /^https?:/.test(location.origin || '') ? location.origin : '';
    return (href) => (isCapture(href) ? (origin ? origin + href : '') : href);
  }

  // As the server names the files it sends (routers/public._invented).
  const fileName = (name) => (here() ? 'sample-invented-data-' : '') + name;

  // The words that name the archive, for a report that is in none.
  const say = (key) => t(here() ? 'demo.' + key : key);

  // Under the name of the site, over every view of the report.
  function note(job) {
    if (!on(job)) return '';
    return `<p class="demo-note">${esc(t('demo.note'))}`
      + (IS_EXPORT ? '' : ` <a href="#/guide">${esc(t('demo.follow'))}</a>`) + `</p>`;
  }
  // Two scans side by side.
  const compared = (id) => (id === ID || id === EARLIER ? `<p class="demo-note">${esc(t('demo.note'))}</p>` : '');

  /* The way in from the home page. The operator may have named a report of
     their own (EXAMPLE_SCAN_DOMAIN): the link then opens that one, and is not
     said to be invented. */
  function link(answer) {
    const to = answer && answer.url_id ? '#/s/' + encodeURIComponent(answer.url_id) : '';
    const a = document.getElementById('home-try-link'), said = document.getElementById('home-try-say');
    if (a) { a.hidden = !to; if (to) a.href = to; }
    if (said) said.hidden = !(answer && answer.invented);
  }

  return { ID, on, here, web, isCapture, inFile, fileName, say, note, compared, link };
})();
