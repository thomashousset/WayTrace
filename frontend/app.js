/* ===== STATE ===== */
const API = '';
let currentDomainId = null;

/* ===== v2 PUBLIC STATE ===== */
let publicScanUrlId = null;
let _lastScanPayload = null;   // the scan the results view is showing
let publicScanPollTimer = null;
// Bumped by every stop. A poll remembers the value it started with and drops
// its response if it changed meanwhile (see pollPublicScan).
let publicScanPollGen = 0;
let publicScanLastStatus = null;
let v2PublicMode = false;  // set true when a public scan is rendered into view-results

// Results state
let allFindings = [];
let filteredFindings = [];
let sortCol = 'occurrences';
let sortDir = 'desc';
let findingsPage = 0;
let activeCategory = null;


/* ===== HELPERS ===== */
const $ = id => document.getElementById(id);
// Escapes the quotes too, not only & < >: esc() output also lands inside
// quoted attributes (value="…", title="…"), where a bare " ended the
// attribute and let a value add its own onmouseover. In text the entities
// render exactly like the characters.
const esc = s => { const d = document.createElement('div'); d.textContent = s; return d.innerHTML.replace(/"/g, '&quot;').replace(/'/g, '&#39;'); };
const escAttr = esc;
// A value passed as an argument inside an inline handler (onclick="f(…)").
// esc() is not enough there: the HTML parser decodes &#39; back to ' before
// the JavaScript runs, so '${esc(x)}' let an archived URL path or an account
// email close the string and run code. JSON.stringify makes a real JS string
// literal (quotes, backslashes, newlines), and escAttr keeps its double
// quotes from ending the attribute. Use it bare: onclick="f(${jsArg(x)})".
const jsArg = s => escAttr(JSON.stringify(String(s ?? '')));
// The one way an address built from data goes into an href: http:, https:
// or relative, escaped for the attribute; '' when refused. The addresses of
// a report come from the server (source_url, the capture links of the
// inventory) and none of them is chosen by a page today, but the policy
// allows inline script: a javascript: or data: address let through by one
// change on the server would run in the report's origin. A browser drops
// tabs and line breaks anywhere in a URL, and spaces and controls at its
// ends ("java\nscript:" is javascript:), so the scheme is read without them.
function _safeHref(u) {
  const s = String(u ?? '');
  // A capture of the sample opens on the instance: a file on a disk has none.
  if (IS_EXPORT && Demo.isCapture(s)) return '';
  const scheme = /^([a-z][a-z0-9+.-]*):/i.exec(s.replace(/[\u0000-\u0020\u007f]/g, ''));
  return scheme && !/^https?$/i.test(scheme[1]) ? '' : escAttr(s);
}

// Long enough to be read: a long message went in two seconds, and the timer
// of a previous one cut the next one short.
function showToast(msg) {
  const el = $('toast');
  el.textContent = msg;
  el.classList.add('show');
  clearTimeout(el._t);
  el._t = setTimeout(() => el.classList.remove('show'), Math.max(2000, String(msg).length * 60));
}

// Global safety net: an uncaught JS error or rejected promise used to leave a
// half-rendered screen with no feedback. Surface a friendly, throttled toast
// (and keep logging to the console for debugging) instead.
let _lastErrToast = 0;
function _reportClientError(detail) {
  try { console.error('WayTrace client error:', detail); } catch (_) {}
  const now = Date.now();
  if (now - _lastErrToast < 5000) return;   // throttle
  _lastErrToast = now;
  try { showToast(t('Something went wrong. Please try again.')); } catch (_) {}
}
window.addEventListener('error', (e) => _reportClientError(e.error || e.message));
window.addEventListener('unhandledrejection', (e) => _reportClientError(e.reason));

// Poll the unified service status and surface a single banner with priority:
// maintenance > high traffic > admin notice.
// A run of genuine
// NETWORK failures (the API unreachable, fetch throws) flips to a maintenance
// notice; a mere non-200 (429/502/503 blip under launch load) does NOT, so a
// busy moment never masquerades as an outage.
//
// The banner no longer reports on archive.org's health. It used to show "slow"
// or "paused" from archive_health, and two failed CDX attempts inside two
// minutes were enough to light it, which is exactly what a failing scan
// produces. So a scan that failed lit a banner blaming archive.org, next to a
// failure message blaming archive.org, for what was measured on 2026-09-06 to
// be our own deadline running out. The breaker itself is untouched and still
// protects the server: when it is open, POST /api/scan answers 503 with the
// reason, at the moment the person acts, which is where that belongs.
let _statusNetFailStreak = 0;
let _lastSvc = null;          // last /api/service-status service object
let _lastArc = null;
let _lastCc = null;           // Common Crawl's state, when the instance offers it          // and its archive object, to redraw the status line on a language switch
let _setupRedirected = false; // one-shot guard for the first-run wizard gate
async function checkServiceStatus() {
  const el = $('archive-banner');
  if (!el) return;
  let r;
  try {
    r = await fetch(API + '/api/service-status');
  } catch (_) {
    // True network error: the server is unreachable, not just busy.
    _statusNetFailStreak += 1;
    if (_statusNetFailStreak >= 3) {
      _showStatusBanner('maintenance', t('The server does not answer. Check your connection; this page tries again every minute.'));
    }
    return;
  }
  _statusNetFailStreak = 0;
  if (!r.ok) {
    // Transient HTTP error (rate limit / proxy hiccup): leave the current
    // banner as-is rather than declaring an outage.
    return;
  }
  let d;
  try { d = await r.json(); } catch (_) { return; }
  const svc = (d && d.service) || {};
  const arc = (d && d.archive) || {};
  _lastSvc = svc;
  _lastArc = arc;
  _lastCc = (d && d.commoncrawl) || null;
  _ccSync();
  const opener = $('hist-import');
  if (opener) opener.hidden = !svc.scan_import;
  // First-run gate (self-host only): a fresh instance with the config panel on
  // and setup not yet completed lands the operator in the wizard once. The
  // guard makes this a one-shot so a later manual navigation never bounces.
  if (svc.config_panel && svc.setup_completed === false && !_setupRedirected) {
    _setupRedirected = true;
    const h = location.hash || '#/';
    if (h !== '#/setup' && h.indexOf('#/s/') !== 0) { location.hash = '#/setup'; return; }
  }
  renderHomeStatus(svc, arc);
  if (svc.state === 'maintenance') {
    _showStatusBanner('maintenance', svc.maintenance_message ||
      t('Maintenance in progress. Scanning may be unavailable for a short while.'));
  } else if (svc.state === 'busy') {
    _showStatusBanner('busy',
      t('{n} scans are waiting. A new scan starts in its turn.').replace('{n}', nfmt(svc.waiting)));
  } else if (svc.notice) {
    // Admin-set informational banner: the service is fully available, this
    // only sets expectations (e.g. slower scans under high traffic).
    _showStatusBanner('notice', svc.notice);
  } else {
    el.hidden = true;
  }
}

function _showStatusBanner(kind, msg) {
  const el = $('archive-banner');
  if (!el) return;
  el.className = 'archive-banner ' + kind;
  el.textContent = msg;
  el.hidden = false;
}

// _archiveStatusMessage was removed with the archive.org banner. The breaker
// still answers at the point of action: a scan asked for while it is open
// waits in the queue and its page says until when (job.held), and a failed
// scan carries a cause and a sentence of its own. Nothing needs a standing
// diagnostic on a third party's health.

// Show the clean 404 view for unknown routes (and for routes a viewer cannot
// access, without revealing whether they exist).
function showNotFound() {
  document.querySelectorAll('.view').forEach(v => v.classList.remove('active'));
  const nf = $('view-notfound'); if (nf) nf.classList.add('active');
}

// What a request that failed says. A network failure, or an answer cut short,
// comes in the browser's own words, English and different in each browser: it
// is said in the page's. A refusal of the server keeps its sentence.
function _netErrorText(e) {
  return e instanceof TypeError || e instanceof SyntaxError || !(e && e.message) ? t('Network error. Try again.') : e.message;
}

function showError(elId, msg) {
  const el = $(elId);
  el.textContent = msg;
  el.classList.add('visible');
  clearTimeout(el._t);
  el._t = setTimeout(() => el.classList.remove('visible'), 8000);
}


/* ===== THEME TOGGLE ===== */
/* The old button label had to mean both the state and the action: "Light"
   could be read as "you are in light" or "click for light". The menu states
   both modes and ticks the one in use, so there is nothing to interpret. */
/* Mode, palette and language are three different things and now have three
   buttons. They shared one paintbrush that opened a menu, which meant changing
   the language required guessing that a paintbrush also held languages.

   The mode button is a toggle again, which was ambiguous the first time: an
   icon alone can be read as "you are here" or as "click for this". The icon
   states the mode you are in and the label states what the click does, so
   neither has to be guessed. */
// An icon of the sprite that opens index.html: icon('copy'), icon('x', 'ic-sm').
function icon(name, cls) {
  return '<svg class="ic' + (cls ? ' ' + cls : '') + '" aria-hidden="true"><use href="#i-' + name + '"/></svg>';
}
const _MOON = icon('moon');
const _SUN = icon('sun');

function applyThemeLabel() {
  const btn = $('mode-btn');
  if (!btn) return;
  const dark = document.documentElement.getAttribute('data-theme') !== 'light';
  btn.innerHTML = dark ? _MOON : _SUN;
  // This runs once at module scope, above where LANG is declared, so t()
  // reads a let binding in its temporal dead zone. `typeof` does not help
  // there, it throws like any other read, and an uncaught throw here aborts
  // the rest of app.js: LANG then never initialises at all and every later
  // call fails the same way. The markup ships the English label and applyI18n
  // paints it again once the dictionary exists, so swallowing this is not
  // hiding a problem, it is the boot order working as intended.
  try {
    const label = dark ? t('Switch to light') : t('Switch to dark');
    btn.setAttribute('aria-label', label);
    btn.title = label;
  } catch (_) { /* pre-i18n boot, markup default stands */ }
}

function toggleLang() { setLang(LANG === 'fr' ? 'en' : 'fr'); }

function toggleTheme() {
  const next = document.documentElement.getAttribute('data-theme') === 'light' ? 'dark' : 'light';
  if (next === 'light') document.documentElement.setAttribute('data-theme', 'light');
  else document.documentElement.removeAttribute('data-theme');
  try { localStorage.setItem('wt_theme', next); } catch (_) {}
  applyThemeLabel();
  // Re-emit the palette for the new mode and persist the preference.
  applyThemeVars();
  const p = currentThemePref();
  if (p) { p.mode = next; setThemePref(p); }
}
applyThemeLabel();

/* ===== THEMES (presets + custom palette) =====
   A theme is {preset, mode, custom?}. Preset seeds hold only a background HSL
   and an accent hex per mode; every other color (surfaces, borders, accent
   ramp) is derived so any seed yields a coherent UI. The computed variables
   are cached in localStorage (wt_theme_vars_v2) so the boot script can
   restore them before first paint. */

// Every token a theme writes. The three coloured tiers, the "present" state
// and the status colours are not here on purpose: they mean the same thing
// under every theme. The neutral tier and the two neutral states follow the
// text ramp, which is what they are made of.
const THEME_MANAGED_VARS = [
  '--bg', '--surface', '--surface2', '--surface3',
  '--border-subtle', '--border', '--border-hover', '--border-strong',
  '--text', '--text-dim', '--text-faint', '--text-bright', '--text-disabled',
  '--accent', '--accent-fill', '--accent-fill-hover', '--accent-fill-active', '--accent-fg',
  '--accent-soft', '--accent-line', '--focus', '--accent-text', '--accent-dim',
  '--tier-background', '--tier-background-soft', '--state-absent', '--state-removed',
  '--st-0', '--st-1', '--st-2', '--st-3', '--st-4', '--trace', '--mark',
];

// The default theme, Échelle, is the stylesheet itself: with no preference
// stored, no variable is written and styles.css applies as it is. The values
// here repeat a few of its tokens, to draw its card on the themes page and to
// give every other theme a text ramp to start from. A test keeps them equal
// to the stylesheet's.
const THEME_DEFAULT = {
  name: 'Échelle',
  dark: {'--bg': '#101113', '--surface2': '#202225', '--accent-fill': '#ECEDEF',
         '--text': '#ECEDEF', '--text-dim': '#B9BDC2', '--text-faint': '#969BA1',
         '--st-0': '#4B3B78', '--st-1': '#3A5C95', '--st-2': '#2C868B', '--st-3': '#6BAA68', '--st-4': '#FFA95C'},
  light: {'--bg': '#FBFBFA', '--surface2': '#F1F2F2', '--accent-fill': '#16191C',
         '--text': '#16191C', '--text-dim': '#454B50', '--text-faint': '#5E6469',
         '--st-0': '#57467F', '--st-1': '#3F699F', '--st-2': '#2F868A', '--st-3': '#62A05B', '--st-4': '#F59A42'},
};

// Seeds: d/l = dark/light, bg = [h,s,l], ac = accent hex, x = extra overrides.
// Several themes retint the text ramp too, so switching really changes the
// whole mood of the app, not just the accent. Names stay accent-free. st = the
// five colours of the strata, oldest first, for the few themes that bring their
// own; the others shade them from their ground to their accent.
const THEME_PRESETS = [
  {id: 'ambre',     name: 'Ambre',     d: {bg: [225, 13, 5.9], ac: '#F68C36'}, l: {bg: [240, 17, 97.6], ac: '#F58028'}},
  {id: 'cyanotype', name: 'Cyanotype', d: {bg: [204, 14, 6.9], ac: '#7CC0EA', st: ['#1B3A50', '#24587C', '#3380AE', '#62ABD6', '#BFE3F7']}, l: {bg: [210, 25, 98], ac: '#0B4F7D', st: ['#0B3A5B', '#1E6494', '#4A92BF', '#86B9D8', '#BBD8EA']}},
  {id: 'microfilm', name: 'Microfilm', d: {bg: [0, 0, 6.7], ac: '#E6E6E6'}, l: {bg: [60, 8, 98.4], ac: '#262626'}},
  {id: 'truffe',   name: 'Truffe',   d: {bg: [24, 12, 7.5],  ac: '#E87A48', x: {'--text': '#F0EBDE', '--text-dim': '#B8B1A0', '--text-faint': '#9E978A', '--text-bright': '#FFFDF6'}}, l: {bg: [220, 12, 95.5], ac: '#C7541F', x: {'--text': '#1B1A17', '--text-dim': '#5A564C', '--text-faint': '#655F4F', '--text-bright': '#0E0D0B'}}},
  {id: 'encre',    name: 'Encre',    d: {bg: [222, 18, 8],   ac: '#5B9DF0'}, l: {bg: [220, 24, 94.5], ac: '#2360C0'}},
  {id: 'fjord',    name: 'Fjord',    d: {bg: [220, 16, 13],  ac: '#88C0D0', x: {'--text': '#E5E9F0', '--text-dim': '#AEB6C3', '--text-faint': '#939CAB', '--text-bright': '#ECEFF4'}}, l: {bg: [219, 28, 95],  ac: '#46698E'}},
  {id: 'retro',    name: 'Retro',    d: {bg: [0, 0, 13],     ac: '#FE8019', x: {'--text': '#EBDBB2', '--text-dim': '#BDAE93', '--text-faint': '#A89984', '--text-bright': '#FBF1C7'}}, l: {bg: [48, 70, 89],   ac: '#AF3A03', x: {'--text': '#3C3836', '--text-dim': '#665C54', '--text-faint': '#7C6F64', '--text-bright': '#282828'}}},
  {id: 'vampire',  name: 'Vampire',  d: {bg: [231, 15, 12],  ac: '#BD93F9', x: {'--text': '#F8F8F2', '--text-dim': '#B6B9C7', '--text-faint': '#9A9DB0', '--text-bright': '#FFFFFF'}}, l: {bg: [232, 24, 95],  ac: '#6E3BC4'}},
  {id: 'tokyo',    name: 'Tokyo',    d: {bg: [235, 19, 11],  ac: '#7AA2F7', x: {'--text': '#C0CAF5', '--text-dim': '#8A94C4', '--text-faint': '#767FA8', '--text-bright': '#E4EAFF'}}, l: {bg: [230, 30, 94.5], ac: '#34548A'}},
  {id: 'pastel',   name: 'Pastel',   d: {bg: [240, 21, 13],  ac: '#CBA6F7', x: {'--text': '#CDD6F4', '--text-dim': '#9AA3C7', '--text-faint': '#8188AB', '--text-bright': '#E6ECFF'}}, l: {bg: [220, 23, 95],  ac: '#7A2EC4'}},
  {id: 'mousse',   name: 'Mousse',   d: {bg: [160, 10, 11],  ac: '#A7C080', x: {'--text': '#D3C6AA', '--text-dim': '#A29B84', '--text-faint': '#8C866F', '--text-bright': '#E8DFC5'}}, l: {bg: [90, 20, 93],   ac: '#4A7A46'}},
  {id: 'estampe',  name: 'Estampe',  d: {bg: [240, 13, 12],  ac: '#7FB4CA', x: {'--text': '#DCD7BA', '--text-dim': '#A8A48D', '--text-faint': '#918D77', '--text-bright': '#EFEAD2'}}, l: {bg: [43, 30, 92],   ac: '#2D5F7A'}},
  {id: 'solaire',  name: 'Solaire',  d: {bg: [192, 80, 10],  ac: '#CB4B16', x: {'--text': '#B9C4C4', '--text-dim': '#8CA0A0', '--text-faint': '#7A9090', '--text-bright': '#EEE8D5'}}, l: {bg: [44, 70, 94],   ac: '#1E6FA8'}},
  {id: 'horizon',  name: 'Horizon',  d: {bg: [345, 14, 10],  ac: '#E95678', x: {'--text': '#EDE3E6', '--text-dim': '#BBA8AE', '--text-faint': '#A08D93', '--text-bright': '#FBF3F5'}}, l: {bg: [20, 55, 94],   ac: '#C4304E'}},
  {id: 'sakura',   name: 'Sakura',   d: {bg: [340, 12, 8.5], ac: '#F08AAE'}, l: {bg: [345, 38, 95],   ac: '#B83A64'}},
  {id: 'miel',     name: 'Miel',     d: {bg: [40, 18, 8.5],  ac: '#E8B420'}, l: {bg: [44, 52, 92.5],  ac: '#8A6410'}},
  {id: 'terminal', name: 'Terminal', d: {bg: [145, 10, 6],   ac: '#4ADE80', x: {'--text': '#D8F0DC', '--text-dim': '#8FB89A', '--text-faint': '#78A183', '--text-bright': '#F0FFF4'}}, l: {bg: [140, 10, 95.5], ac: '#15803D'}},
  {id: 'neon',     name: 'Neon',     d: {bg: [0, 0, 7],      ac: '#FF5C8A'}, l: {bg: [340, 8, 95.5],  ac: '#C42360'}},
  {id: 'lagon',    name: 'Lagon',    d: {bg: [187, 28, 8.5], ac: '#4BC8BE'}, l: {bg: [180, 35, 94],   ac: '#0A7A70'}},
  {id: 'rouille',  name: 'Rouille',  d: {bg: [204, 12, 9],   ac: '#DE7A44'}, l: {bg: [210, 14, 94.5], ac: '#B0521C'}},
  {id: 'bordeaux', name: 'Bordeaux', d: {bg: [350, 16, 8.5], ac: '#E07A8A'}, l: {bg: [8, 28, 94.5],   ac: '#A03048'}},
  {id: 'brume',    name: 'Brume',    d: {bg: [220, 3, 10.5], ac: '#C2C8D0'}, l: {bg: [220, 5, 95],    ac: '#3E4650'}},
  {id: 'galerie',  name: 'Galerie',  d: {bg: [40, 5, 8],     ac: '#E8E2D2'}, l: {bg: [40, 12, 95.5],  ac: '#26221C'}},
];

function _hslHex(h, s, l) {
  s = Math.max(0, Math.min(100, s)) / 100; l = Math.max(0, Math.min(100, l)) / 100;
  const k = n => (n + ((h % 360) + 360) % 360 / 30) % 12;
  const a = s * Math.min(l, 1 - l);
  const f = n => Math.round(255 * (l - a * Math.max(-1, Math.min(k(n) - 3, Math.min(9 - k(n), 1)))));
  const to2 = v => v.toString(16).padStart(2, '0').toUpperCase();
  return '#' + to2(f(0)) + to2(f(8)) + to2(f(4));
}
function _hexHsl(hex) {
  const n = parseInt(hex.slice(1), 16);
  const r = ((n >> 16) & 255) / 255, g = ((n >> 8) & 255) / 255, b = (n & 255) / 255;
  const mx = Math.max(r, g, b), mn = Math.min(r, g, b), l = (mx + mn) / 2;
  if (mx === mn) return [0, 0, l * 100];
  const d = mx - mn;
  const s = l > 0.5 ? d / (2 - mx - mn) : d / (mx + mn);
  let h;
  if (mx === r) h = ((g - b) / d + (g < b ? 6 : 0)) * 60;
  else if (mx === g) h = ((b - r) / d + 2) * 60;
  else h = ((r - g) / d + 4) * 60;
  return [h, s * 100, l * 100];
}
function _hexRgb(hex) {
  const n = parseInt(hex.slice(1), 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}

function _lum(hex) {
  const c = _hexRgb(hex).map(v => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); });
  return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
}
function _contrast(a, b) {
  const la = _lum(a), lb = _lum(b);
  return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05);
}
// The colour itself when it already reaches `ratio` on every one of
// `grounds`; otherwise the nearest shade of it that does, lighter on a dark
// ground and darker on a light one. This is what keeps a preset, or a palette
// built with the two pickers, from shipping text that cannot be read: 17 of
// the 40 faces did.
function _legible(hex, grounds, ratio) {
  const up = _lum(grounds[0]) < 0.18;
  let [h, s, l] = _hexHsl(hex), out = hex;
  while (l > 0 && l < 100 && grounds.some(g => _contrast(out, g) < ratio)) {
    l += up ? 1 : -1;
    out = _hslHex(h, s, l);
  }
  return out;
}

// Borders are set by their contrast with the ground, not by a fixed step of
// lightness, so they weigh the same from a pale theme to a black one, and
// none of them is a surface colour any more. The strongest outlines the
// fields and reaches 3:1.
function _darkRamp(bg) {
  const [h, s, l] = bg, n = Math.min(s + 3.5, 28);
  const g = [_hslHex(h, s, l), _hslHex(h, s + 1, l + 2.5)];
  const line = r => _legible(_hslHex(h, n, l), g, r);
  return {
    '--bg': g[0], '--surface': g[1],
    '--surface2': _hslHex(h, s + 2, l + 6), '--surface3': _hslHex(h, s + 3.5, l + 10),
    '--border-subtle': line(1.17), '--border': line(1.43), '--border-hover': line(2.2),
    '--border-strong': line(3.2), '--text-disabled': line(3.2),
  };
}
function _lightRamp(bg) {
  const [h, s, l] = bg, n = Math.min(s + 6, 28);
  const g = [_hslHex(h, s, l), _hslHex(h, s, Math.min(l + 2.5, 97))];
  const line = r => _legible(_hslHex(h, n, l), g, r);
  return {
    '--bg': g[0], '--surface': g[1],
    '--surface2': _hslHex(h, s + 6, l - 5.5), '--surface3': _hslHex(h, s + 8, l - 12),
    '--border-subtle': line(1.19), '--border': line(1.42), '--border-hover': line(2.17),
    '--border-strong': line(3.5), '--text-disabled': line(2.9),
  };
}
// One accent is picked per face and two are needed. The fill of the main
// button is the colour as picked, with whichever of ink and white reads best
// on it. Set as text, as a line or as the focus ring, the same colour has to
// read on every surface and on its own tint, so that one is adjusted.
const _INK = '#14110E';
function _accentVars(ac, mode, grounds) {
  const dark = mode === 'dark';
  const [h, s] = _hexHsl(ac), bgL = _hexHsl(grounds[0])[2];
  const fg = _contrast('#FFFFFF', ac) > _contrast(_INK, ac) ? '#FFFFFF' : _INK;
  const fill = _legible(ac, [fg], 4.5);
  const [fh, fs, fl] = _hexHsl(fill);
  const soft = dark ? _hslHex(h, Math.min(s, 54), bgL + 8) : _hslHex(h, s, bgL - 5);
  const text = _legible(ac, grounds.concat(soft), 4.5);
  const [th, ts, tl] = _hexHsl(text);
  return {
    '--accent': text, '--focus': text,
    '--accent-fill': fill, '--accent-fg': fg,
    '--accent-fill-hover': _legible(_hslHex(fh, fs, fl + (dark ? 5 : -5)), [fg], 4.5),
    '--accent-fill-active': _legible(_hslHex(fh, fs, fl + (dark ? -6 : -10)), [fg], 4.5),
    '--accent-soft': soft,
    '--accent-line': dark ? _hslHex(h, Math.min(s, 66), bgL + 22) : _hslHex(h, Math.min(s, 78), bgL - 25),
    // Markup from before the redesign fills a button with --accent itself.
    '--accent-text': _contrast('#FFFFFF', text) > _contrast(_INK, text) ? '#FFFFFF' : _INK,
    '--accent-dim': _hslHex(th, ts, tl - 8),
  };
}
// One face of a theme: its surfaces and borders, a text ramp (the default
// one unless the preset brings its own) held to 4.5:1, and its accent.
function _themeFace(mode, bg, ac, x) {
  const v = mode === 'dark' ? _darkRamp(bg) : _lightRamp(bg);
  const grounds = [v['--bg'], v['--surface'], v['--surface2']];
  const accent = _accentVars(ac, mode, grounds);
  const d = THEME_DEFAULT[mode];
  const own = Object.assign({'--text': d['--text'], '--text-dim': d['--text-dim'],
    '--text-faint': d['--text-faint'], '--text-bright': d['--text']}, x || {});
  // The secondary text is read on the third surface too, and on the tint of
  // the accent: the dates of a line ticked or open, the labels of the
  // filters in force. Two themes put it under 4.5:1 there.
  const dim = grounds.concat(v['--surface3'], accent['--accent-soft']);
  for (const k in own) v[k] = k.indexOf('--text') === 0 ? _legible(own[k], k === '--text-dim' ? dim : grounds, 4.5) : own[k];
  v['--tier-background'] = v['--state-absent'] = v['--text-faint'];
  v['--tier-background-soft'] = v['--surface3'];
  v['--state-removed'] = v['--text'];
  return Object.assign(v, accent);
}

// -> {dark: {...}, light: {...}} or null when the pref is empty/unknown.
function computeThemeVars(pref) {
  if (!pref) return null;
  if (pref.preset === 'custom' && pref.custom) {
    const c = pref.custom;
    if (!c.darkBg || !c.darkAccent || !c.lightBg || !c.lightAccent) return null;
    return {
      dark: _strataVars(_themeFace('dark', _hexHsl(c.darkBg), c.darkAccent)),
      light: _strataVars(_themeFace('light', _hexHsl(c.lightBg), c.lightAccent)),
    };
  }
  const p = THEME_PRESETS.find(x => x.id === pref.preset);
  if (!p) return null;
  return {
    dark: _strataVars(_themeFace('dark', p.d.bg, p.d.ac, p.d.x), p.d.st),
    light: _strataVars(_themeFace('light', p.l.bg, p.l.ac, p.l.x), p.l.st),
  };
}
// The scale of the strata under a theme: its own when it brings one, else five
// steps from its ground to its accent. The trace is the fourth of them, and a
// word found by a search is marked with the tint of the accent.
function _strataVars(face, st) {
  const a = _hexRgb(face['--bg']), b = _hexRgb(face['--accent-fill']), out = {};
  [.2, .4, .6, .8, 1].forEach((w, i) => {
    out['--st-' + i] = st ? st[i] : '#' + a.map((v, k) => Math.round(v + (b[k] - v) * w).toString(16).padStart(2, '0').toUpperCase()).join('');
  });
  out['--trace'] = out['--st-3'];
  out['--mark'] = face['--accent-soft'];
  return Object.assign(face, out);
}

function currentThemePref() {
  try { return JSON.parse(localStorage.getItem('wt_theme_pref') || 'null'); } catch (_) { return null; }
}

function applyThemeVars() {
  const root = document.documentElement;
  THEME_MANAGED_VARS.forEach(v => root.style.removeProperty(v));
  // Precedence: a saved localStorage choice wins; otherwise the instance
  // default theme injected by the server (self-host) applies transiently so it
  // survives light/dark toggles without ever becoming a persisted user choice.
  let pref = currentThemePref();
  const saved = !!pref;
  if (!pref) {
    const d = (typeof window.__WT_DEFAULTS__ === 'object' && window.__WT_DEFAULTS__) || null;
    if (d && d.theme) pref = {preset: d.theme};
  }
  const vars = computeThemeVars(pref);
  // What the boot script restores before first paint is rewritten on every
  // load, from the preference and not from an earlier copy of itself: the
  // copy a previous version left (wt_theme_vars) holds another set of tokens
  // and would paint half the page in the old palette.
  try {
    localStorage.removeItem('wt_theme_vars');
    if (saved && vars) localStorage.setItem('wt_theme_vars_v2', JSON.stringify(vars));
  } catch (_) {}
  if (vars) {
    const mode = root.getAttribute('data-theme') === 'light' ? 'light' : 'dark';
    const set = vars[mode];
    for (const k in set) root.style.setProperty(k, set[k]);
  }
  syncThemeColor();
}

/* The browser paints its own chrome (the Android address bar, the iOS status
   bar, a PWA splash) with whatever <meta name="theme-color"> says. That tag
   held #1C1B18, a colour the palette stopped using, so the bar sat a shade
   off the page it framed. It cannot be a static value either: the mode
   toggles and the themes page swaps whole palettes. Read the ground the page
   is actually painted on and follow it. */
function syncThemeColor() {
  const bg = getComputedStyle(document.documentElement)
    .getPropertyValue('--bg').trim();
  if (!bg) return;
  let m = document.querySelector('meta[name="theme-color"]');
  if (!m) {
    m = document.createElement('meta');
    m.setAttribute('name', 'theme-color');
    document.head.appendChild(m);
  }
  m.setAttribute('content', bg);
}

// Persist locally (pref + precomputed vars for the boot script), apply, and
// persist the chosen theme. `pref === null` resets to the default.
function setThemePref(pref, opts) {
  try {
    if (pref) {
      localStorage.setItem('wt_theme_pref', JSON.stringify(pref));
      const vars = computeThemeVars(pref);
      if (vars) localStorage.setItem('wt_theme_vars_v2', JSON.stringify(vars));
      else localStorage.removeItem('wt_theme_vars_v2');
    } else {
      localStorage.removeItem('wt_theme_pref');
      localStorage.removeItem('wt_theme_vars_v2');
    }
  } catch (_) {}
  applyThemeVars();
  _markActiveThemeCard();
  if (!(opts && opts.localOnly) && typeof _syncThemeToServer === 'function') _syncThemeToServer(pref);
}

/* --- Instance defaults (self-host) ---
   The server injects window.__WT_DEFAULTS__ = {theme, name} before paint when
   an instance name / default theme is set. The theme is handled by the boot
   script (mode) + applyThemeVars() (full vars); here we apply the name and
   expose small helpers reused by the setup wizard. */
function _defaultTitle() {
  try {
    const d = (typeof window.__WT_DEFAULTS__ === 'object' && window.__WT_DEFAULTS__) || null;
    const name = (d && (d.name || '').trim()) || '';
    // A page names itself before the instance: eight pages had the one title,
    // in the tabs and in the browser's history. The home page keeps the line.
    const view = document.querySelector('.view.active');
    let page = '';
    if (view && view.id === 'view-scope') {
      try { page = _scanHost(decodeURIComponent((location.hash.split('?')[0].split('/')[2]) || '')); } catch (_) {}
    } else if (view && view.id !== 'view-home') page = (view.querySelector('h1')?.textContent || '').trim();
    document.title = page ? page + ' · ' + (name || 'WayTrace')
      : name || t('WayTrace · OSINT recon through the Wayback Machine');
  } catch (_) {}
}

// A scan takes minutes and people switch tabs: the tab itself says where it
// is ("42% · example.com"), and goes back to normal once it ends.
function _scanTabTitle(prefix, domain) {
  document.title = prefix + ' · ' + (domain || '') + ' · WayTrace';
}

// The tab of an open report names its domain. Five reports used to be five
// tabs all called "WayTrace · OSINT recon…", and as many identical lines in
// the browser history. The scan id never goes in: it is the key to the scan.
// A scan that ended while the tab was in the background carries a mark until
// the reader comes back, since the toast announcing it lasted two seconds on
// a page nobody was looking at.
let _scanEndedUnseen = false;
function _reportTabTitle() {
  const job = _r2.job;
  if (!job || !job.domain) return;
  const n = _r2.findings.length;
  const s = report2State;
  const where = s.view === 'activity' ? t('Timeline') : s.view === 'urls' ? t('urls.tab') : s.view === 'changes' ? t('ph.tab') : s.view === 'cards' ? t('cd.tab')
    : s.view === 'text' ? t('rp.v.text') : s.view === 'marks' ? t('rp.highlights')
    : (s.openCat && s.openCat !== '__all__' ? catLabel(s.openCat) : '');
  const parts = [(_scanEndedUnseen ? '✓ ' : '') + job.domain, nfmt(n) + ' ' + t(n === 1 ? 'finding' : 'findings')];
  if (where) parts.push(where);
  parts.push('WayTrace');
  document.title = parts.join(' · ');
}
document.addEventListener('visibilitychange', () => {
  if (document.hidden || !_scanEndedUnseen) return;
  _scanEndedUnseen = false;
  if (document.getElementById('view-results')?.classList.contains('active')) _reportTabTitle();
});

function setInstanceName(name) {
  const brand = document.querySelector('.nav-brand .brand-name');
  const n = (name || '').trim();
  if (!n) return;
  if (brand) brand.textContent = n;
  document.title = n;
}

// Apply a preset's full palette right now WITHOUT persisting it, so it stays a
// preview / default and any later explicit user choice still wins.
function _applyPresetTransient(pref) {
  const root = document.documentElement;
  const vars = computeThemeVars(pref);
  THEME_MANAGED_VARS.forEach(v => root.style.removeProperty(v));
  if (!vars) return;
  const mode = root.getAttribute('data-theme') === 'light' ? 'light' : 'dark';
  const set = vars[mode];
  for (const k in set) root.style.setProperty(k, set[k]);
}

// Read the running version from the footer string so the UA preview stays in
// sync with the shipped version without a second hardcoded constant.
let WT_VERSION = '';   // filled from /api/health at boot, single source

function _instanceVersion() { return WT_VERSION; }

// Apply the injected instance defaults on load. Theme vars are already handled
// by applyThemeVars()'s __WT_DEFAULTS__ fallback; here we only set the name.
function applyInstanceDefaults() {
  const d = (typeof window.__WT_DEFAULTS__ === 'object' && window.__WT_DEFAULTS__) || null;
  if (d && d.name) setInstanceName(d.name);
}

/* --- Themes page --- */
function _themeSeedHexes(p) {
  return {
    darkBg: _hslHex(p.d.bg[0], p.d.bg[1], p.d.bg[2]), darkAccent: p.d.ac,
    lightBg: _hslHex(p.l.bg[0], p.l.bg[1], p.l.bg[2]), lightAccent: p.l.ac,
  };
}

// The choices of the two theme grids: the default first, under an empty id
// (it is the absence of a preset, and the server knows it as ""), then the
// presets.
function _themeChoices() {
  return [{id: '', name: THEME_DEFAULT.name, v: THEME_DEFAULT}]
    .concat(THEME_PRESETS.map(p => ({id: p.id, name: p.name, v: computeThemeVars({preset: p.id})})));
}

function _markActiveThemeCard() {
  const grid = $('themes-grid');
  if (!grid) return;
  const pref = currentThemePref();
  const active = pref ? (pref.preset || '') : '';
  grid.querySelectorAll('.theme-card').forEach(c =>
    c.classList.toggle('active', c.dataset.theme === active));
  const cc = $('theme-custom-card');
  if (cc) cc.classList.toggle('active', active === 'custom');
}

// A theme on its card: its button, and the scale of its strata.
function _themeScale(v) {
  return `<span class="theme-prev-dot" style="background:${v['--accent-fill']}"></span>`
    + `<span class="theme-prev-st">${[0, 1, 2, 3, 4].map(i => `<i style="background:${v['--st-' + i]}"></i>`).join('')}</span>`;
}
function renderThemesPage() {
  const grid = $('themes-grid');
  if (!grid) return;
  grid.innerHTML = _themeChoices().map(p => {
    const d = p.v.dark, l = p.v.light;
    return `<button type="button" class="theme-card" data-theme="${p.id}" onclick="pickThemePreset(${jsArg(p.id)})">
      <span class="theme-prev">
        <span class="theme-prev-half" style="background:${d['--bg']}">${_themeScale(d)}</span>
        <span class="theme-prev-half" style="background:${l['--bg']}">${_themeScale(l)}</span>
      </span>
      <span class="theme-card-name">${p.name}</span>
    </button>`;
  }).join('');
  const layout = $('themes-display');
  if (layout) { layout.innerHTML = Display.form(t); Display.bind(layout); }
  _initCustomEditor();
  _markActiveThemeCard();
}

function pickThemePreset(id) {
  if (!id) { resetThemePref(); return; }
  const mode = document.documentElement.getAttribute('data-theme') === 'light' ? 'light' : 'dark';
  setThemePref({preset: id, mode});
  _fillCustomInputsFromCurrent();
}

function _fillCustomInputsFromCurrent() {
  const pref = currentThemePref();
  let seeds;
  if (pref && pref.preset === 'custom' && pref.custom) seeds = pref.custom;
  else {
    const p = THEME_PRESETS.find(x => x.id === (pref && pref.preset));
    const d = THEME_DEFAULT;
    seeds = p ? _themeSeedHexes(p) : {
      darkBg: d.dark['--bg'], darkAccent: d.dark['--accent-fill'],
      lightBg: d.light['--bg'], lightAccent: d.light['--accent-fill'],
    };
  }
  [['cust-dark-bg', 'darkBg'], ['cust-dark-ac', 'darkAccent'],
   ['cust-light-bg', 'lightBg'], ['cust-light-ac', 'lightAccent']].forEach(([id, k]) => {
    const el = $(id); if (el && seeds[k]) el.value = seeds[k];
  });
}

function _readCustomInputs() {
  return {
    darkBg: $('cust-dark-bg').value, darkAccent: $('cust-dark-ac').value,
    lightBg: $('cust-light-bg').value, lightAccent: $('cust-light-ac').value,
  };
}

function _initCustomEditor() {
  _fillCustomInputsFromCurrent();
  ['cust-dark-bg', 'cust-dark-ac', 'cust-light-bg', 'cust-light-ac'].forEach(id => {
    const el = $(id);
    if (!el || el._themeWired) return;
    el._themeWired = true;
    const mode = () => document.documentElement.getAttribute('data-theme') === 'light' ? 'light' : 'dark';
    // Live preview while dragging the picker; persist (and sync) on release.
    el.addEventListener('input', () => setThemePref({preset: 'custom', mode: mode(), custom: _readCustomInputs()}, {localOnly: true}));
    el.addEventListener('change', () => setThemePref({preset: 'custom', mode: mode(), custom: _readCustomInputs()}));
  });
}

function resetThemePref() {
  setThemePref(null);
  _fillCustomInputsFromCurrent();
}

applyThemeVars();

/* ===== i18n (FR / EN) =====
   EN is the literal text in the HTML; only FR overrides live in the dict.
   On first apply each annotated node's English original is cached so the
   toggle can restore it. Static surfaces (nav, home, legal) are covered;
   JS-built strings use t(). */
// A downloaded export is a file on someone's disk with no server under it.
// The preload script the exporter injects into <head> runs before this file,
// so the flag is already true by the time anything reads it.
const IS_EXPORT = typeof window !== 'undefined' && !!window.__WAYTRACE_PRELOAD__;

let LANG = 'en';
/* Most keys in this file ARE their English text, so t() can return the key
   itself. Keys written as identifiers cannot: they have no English anywhere,
   and t() shipped "adm.scans_per_day" to screen for anyone reading in English.
   This map is the English side of those. */
const I18N_EN = {
  'adm.tab.features': "Ideas",
  'adm.features': "Suggested features",
  'adm.no_features': "no suggestions yet",
  'adm.load_failed': "Could not load.",
  'adm.confirm_delete_feature': "Delete this suggestion?",
  'cfg.default': '(default)',
  'cfg.warn': "Aggressive for archive.org.",
  'cfg.nolimit': "No limit",
  'cfg.cats': "Choose the categories",
  'cfg.col.name': "Setting",
  'cfg.col.value': "Value",
  'cfg.col.rec': "Recommended",
  'cfg.find': "find a setting…",
  'cfg.none': "No setting matches these words.",
  'ver.v': "Version",
  'legal.back': "Back to the home page",
  'nav.ph': "Scan a domain",
  'nav.find': "Scan a domain",
  'nav.close': "Close",
  // Auth sentences that carry a number, rebuilt from a key.
  // Refusals the API returns, keyed by its machine code.
    'api.per_user_limit':
      "You already have a scan in flight. Track it in My scans; a new one can start once it finishes.",
    'api.no_capture': "This scan read no such capture of this page. The captures it read are listed below.",
    'api.per_ip_limit':
      "You already have the maximum number of scans in flight from this connection.",
    'api.archive_busy_local':
      "Another WayTrace process on this machine is using archive.org, most likely a command-line scan. Try again once it has finished.",
    'api.cross_origin':
      "This address is not allowed to change this instance. Whoever runs it has to add the address to ALLOWED_HOSTS (or to CORS_ORIGINS for another site or port).",
    'api.service_full':
      "Service is full. Try again in a few minutes.",
    'api.archive_paused':
      "Scanning is paused for a moment so archive.org is not overloaded. Try again shortly.",
    'api.restart_unavailable':
      "This server was started with --reload or --workers and cannot restart itself. Stop it where it was started, and start it again.",
    'api.unexpected':
      "That request did not go through. Try again in a moment.",
  // Failure causes, keyed by the code the backend records.
    'err.archive_paused':
      "Scanning is paused so this server does not get blocked by archive.org. Try again in a few minutes.",
    'err.cdx_malformed':
      "Archive.org returned a capture index for this domain that could not be read.",
    'err.cdx_timeout':
      "The capture index of archive.org did not answer in time for this domain. Try again later: the speed of that index varies from one hour to the next, whatever the size of the site.",
    'err.cdx_error':
      "Archive.org refused the capture index request. That is temporary on their side: try again in a few minutes.",
    'err.tls_untrusted':
      "This machine does not trust the certificate it received for archive.org, so the connection was not opened. Either its root certificates are missing (set SSL_CERT_FILE), or something on the network intercepts the connection.",
    'err.network_unreachable':
      "archive.org could not be reached: its name was not resolved, or there is no network. Check the network connection and the DNS of the machine WayTrace runs on.",
    'err.cdx_refused':
      "Archive.org refuses access to the archives of this domain. Trying again will not change that.",
    'err.scan_timeout':
      "The scan ran past the time limit and was stopped.",
    'err.unexpected':
      "The scan failed for a reason we have not identified yet. The details are recorded on our side.",
    'err.restart_loop':
      "The scan was interrupted by a server restart several times in a row, so it was not started again. Run it again.",
    'legal.contents': 'Contents',
    'ms.all': 'All',
    'ms.completed': 'Completed',
    'ms.failed': 'Failed',
    'ms.failed.word': 'failed',
    'ms.findings': 'findings',
    'ms.pages': 'pages',
  // 2.4 quality-of-life pass.
  'pres.live_t': "In the last capture of its page listed with a 200 answer.",
  'pres.gone_t': "Nothing this scan knows settles what became of it.",
  'pres.removed_t': "Its page was read again later without it.",
  'feed.more': 'Show the {n} earlier events',
  'cut.t': 'Full value: {v}',
  'scope.customise': 'Open every line',
  'scope.fold': 'Fold every line',
  'est.range': '{a} to {b} min',
  'est.queue': '{n} scans ahead of yours.',
  'est.queue1': '1 scan ahead of yours.',
  'filter.all': '{n} results for “{q}”',
  'fd.title': 'Finding',
  'out.mode': 'Show outgoing links',
  'out.links': 'Links',
  'out.domains': 'Unique domains',
  'out.domain_col': 'Domain',
  'out.n_link': '1 link',
  'out.n_links': '{n} links',
  'star.ask': 'Enjoying WayTrace? <a href="https://github.com/thomashousset/WayTrace" target="_blank" rel="noopener noreferrer">★ Star it on GitHub</a>',
  'home.hint_touch': 'Tap <b>Scan</b> to choose subdomains, dates and density before launching.',
  'ver.current': "installed",
  'ver.all': 'All changes',
  'ver.more_n': '{n} more change(s)',
  'ver.new_in': 'New in v{v}',
  'wait.p': 'Your scan will start by itself when the countdown ends, with every choice on this page. Keep this tab open.',
  'wait.full_h': 'Every scan slot is taken right now.',
  'wait.paused_h': 'Requests to archive.org are paused for now.',
  'fab.bug_d': 'A fault, or a wrong result in a report',
  'fab.idea_d': 'Something missing from your investigations',
  'fab.tst_d': 'Tell us what WayTrace helped you find',
  'fab.feedback': 'Feedback',
  'guide.anyway': 'Scan it anyway',
  'guide.mail_h': '{d} is a webmail.',
  'guide.mail': 'Its archive holds no mailbox.',
  'guide.social_h': '{d} is a social network.',
  'guide.social': 'Its archive says nothing about a given account.',
  'guide.chat_h': '{d} is a messaging app.',
  'guide.chat': 'Conversations are not archived.',
  'guide.giant_h': '{d} is too large.',
  'guide.giant': 'A scan would read only a tiny part of it.',
  'guide.host_h': '{d} hosts other sites.',
  'guide.host': 'Scan the site itself instead, for example name.{d}.',
  'guide.short_h': '{d} is a link shortener.',
  'guide.short': 'Scan the site the link redirects to instead.',
  'guide.archive_h': '{d} is an archive.',
  'guide.archive': 'Enter the domain you are looking for directly.',
  'guide.handle': 'WayTrace scans a domain name, for example example.com.',
  'guide.handle_h': 'That looks like a name or a username.',
  'guide.bad_h': '{d} is not a valid domain name.',
  'guide.ip_h': 'IP addresses are not supported.',
  'guide.scan_d': 'Scan {d} instead',
  'guide.webmail': 'No site of its own to scan.',
  'guide.email': 'WayTrace scans a website, not a mailbox.',
  'guide.email_h': 'That is an email address.',
  'export.csv_d': 'One row per finding, for a spreadsheet',
  'export.json_d': 'Every finding, for your own tools',
  'export.jsonl_d': 'One line per finding, with its level, for a pipeline',
  'export.html_d': 'Readable report, opens offline',
  'more.shown': '{n} of {m} displayed',
  'more.next': 'Show {n} more',
  'more.all': 'Show all ({n})',
  'more.fav': 'Show the {n} other favicons',
  'fav.open': 'Open the archived icon on web.archive.org',
  'fav.notkept': 'This scan kept no copy of this icon. Open it on web.archive.org',
  'fav.notkept_nolink': 'This scan kept no copy of this icon',
  'fd.fav': 'Icon',
  'urls.exp.offline': 'This offline copy holds {n} of the {m} addresses: those the archive shows removed, the most recent first, then those with a sensitive name. The whole inventory, with its filters, is on the instance that ran the scan.',
  'urls.exp.offline_none': 'The list of addresses is not in this offline copy. The whole inventory, with its filters, is on the instance that ran the scan.',
  'fd.fav.kept': 'The copy this scan downloaded to hash the icon, shown from this instance.',
  'filter.in': '{n} results for “{q}” in {c}',
  'filter.only': 'In {c} only.',
  'filter.widen': 'Search every category',
  'filter.clear': 'Clear the filter',
  'cfg.saved': 'Saved.',
  'cfg.refused': 'The server refused this value.',
  'cfg.net': 'The server could not be reached. Nothing was changed.',
  'cfg.range': 'Enter a number between {a} and {b}.',
  'scan.stop': 'Stop this scan',
  'scan.stop_q': 'Stop and delete what was fetched?',
  'scan.stop_yes': 'Stop and delete',
  'scan.stop_no': 'Keep scanning',
  'scan.stopped': 'Scan stopped.',
  'scan.stop_failed': 'The scan could not be stopped. Try again.',
  'scope.need_sub': 'Tick at least one subdomain.',
  'scope.need_cat': 'Tick at least one category.',
  'cap.self_over': 'This selection asks for {raw} pages, above the {cap} this instance scans per scan. Pick a lighter depth, narrow the period, or untick subdomains. {d} fits.',
  'cap.self_near': "This instance scans up to {cap} pages per scan.",
  'cap.self_settings': 'Change it in Settings.',
  'cap.self_api': 'That is the most one scan can list, whatever the setting.',
  // The report's own labels (summary, query bar, table, timeline, detail).
  'rp.table': "Findings",
  'rp.st.live': "Still there",
  'rp.st.gone': "No proof",
  'rp.shown': "{n} of {m} findings",
  'rp.remove_filter': "Remove the filter {f}",
  'rp.tok.cat': "Category",
  'rp.tok.tier': "Level",
  'rp.tok.pick': "Highlight",
  'rp.tok.state': "State",
  'rp.tok.period': "Period",
  'rp.clear_all': "Clear the filters",
  'rp.close': "Close",
  'rp.period': "Period",
  'rp.period.h': "Values seen at some point between",
  'rp.period.from': "From",
  'rp.period.to': "To",
  'rp.period.reset': "Whole span",
  'rp.pages_read': "{a} of {b} archived pages read",
  'rp.pages_read_n': "{a} pages read",
  'rp.pages_read_sel': "{a} of {b} chosen pages read",
  'rp.partial.h': "Partial scan: {a} of the {b} chosen pages read.",
  'rp.partial.slow': "archive.org slowed down ({p} min of pauses out of {m}), and a scan stops after {m} min.",
  'rp.partial.time': "A scan stops after {m} min.",
  'rp.partial.more': "Pages not read: {c}. \"Scan again\" starts a new scan: a shorter period gives it fewer pages to read.",
  'rp.highlights': "Highlights",
  'rp.highlights.none': "Nothing in this scan matched a highlight rule.",
  'rp.chip.test': "test key",
  'rp.chip.developer': "developer",
  'rp.rail.at': "{k} of the {n} rows are at {l}",
  'rp.all': "All findings",
  'rp.matches': "Matches",
  'rp.tier.leak': "What the owner did not mean to publish: keys, credentials, internal addresses.",
  'rp.tier.pivot': "Leads to other entities: people, accounts, hosts, identifiers.",
  'rp.tier.context': "Background that helps understand the target.",
  'rp.tier.background': "Listed for completeness, never highlighted.",
  'rp.empty.nopage': "This scan read no archived page, so there was nothing to search in.",
  'rp.empty.partial': "This scan stopped before it could read all its pages, so the report may be incomplete.",
  'rp.col.cat': "Category",
  'rp.col.state': "State",
  'rp.col.trace': "Presence",
  'rp.col.first': "First seen",
  'rp.col.last': "Last seen",
  'rp.col.actions': "Actions",
  'rp.col.occ': "Captures",
  'rp.col.value': "Value",
  'rp.sel.all': "Select every row of this list",
  'rp.sel.v': 'Select: {v}',
  'rp.sel.n1': "value selected",
  'rp.sel.n': "values selected",
  'rp.sel.follow': "Follow in the timeline",
  'rp.sel.clear': "Clear the selection",
  'rp.src.page': "archive",
  'rp.detail.open': "Details",
  'rp.fd.open': "Open the archived page",
  'rp.tl.empty': "Nothing to place in time",
  'rp.tl.empty_p': "None of the values listed carries a date.",
  'rp.tl.first_capture': "first capture that shows it",
  'rp.tl.undated': "{n} without a date left out",
  'rp.tl.no_removal': "No value of this list was proved removed.",
  'rp.tl.bycat': "Categories, values on record each year",
  'rp.tl.cmp': "Compared categories",
  'rp.tl.cmp_hint': "One box a year: the fuller it is, the more of the category's values were on record. Press one to list them; tick categories to set them side by side.",
  'rp.tl.up': "Appeared",
  'rp.tl.down': "Removed",
  'rp.tl.up1': "Appeared",
  'rp.tl.both': "All events",
  'rp.tl.event': "Event",
  'rp.tl.date': "Date",
  'rp.tl.last_capture': "last capture that shows it",
  'rp.tl.gone_capture': "first capture read without it",
  'rp.tl.no_event': "No event of this kind in these years.",
  'rp.tl.cmp_box': "Compare {c}",
  'rp.tl.cmp_clear': "Clear the comparison",
  'rp.tl.followed': "Followed values",
  'rp.tl.follow_hint': "Tick values in the findings to follow them here, side by side.",
  'rp.tl.log': "Log",
  'rp.scanned': "Scanned {d}",
  'rp.cats_of': "{c} of {t} categories",
  'note.armor': "Block",
  'note.sample': "Sample",
  'note.logo': "Logo",
  'note.token': "Token",
  'note.variants_left_out': "Not listed",
  'note.full_length': "Full length",
  'note.index_codes': "Answers",
  'note.copy_kind': "Served as",
  'note.copy_url': "Archived copy",
  'note.copy_at': "Last copy",
  'note.index.never': "never answered 200",
  'note.index.copy': "the archive holds a copy",
  'note.index_answer': "In the index",
  'note.ip': "Address",
  'note.address': "Full address",
  'note.comment': "Comment",
  'note.form_actions': "Form destinations",
  'note.contexts': "Contexts",
  'rp.cut.icons': "{n} icon(s) without a hash: only the 16 most recent are downloaded",
  'rp.cut.variants': "{n} further context(s) not listed",
  'rp.cut.shortened': "{n} long text(s) cut",
  'fd.proof': "See the capture that shows it",
  'pres.say.gone': "Nothing this scan knows settles what became of it.",
  'pres.say.unread_missing': "Last seen in {l}, missing on {d}, when its page was last read. {n} later capture(s) not read.",
  'pres.say.unread': "On its page on {d}, when it was last read. {n} later capture(s) not read.",
  'pres.say.page_gone': "Last seen in {l}. Its page has answered 404 or 410 since {d}.",
  'pres.say.page_gone_old': "Last seen in {l}. Its page has answered 404, 410 or a redirect since {d}.",
  'pres.say.removed': "Last seen in {l}, missing on {d}.",
  'pres.say.live': "Still there on {d}, the last capture of its page listed with a 200 answer.",
  'pres.unread_t': "Later captures of its page exist, this scan did not read them.",
  'pres.page_gone_t': "Its page has answered 404 or 410 since.",
  'pres.page_gone_old_t': "Its page has answered 404, 410 or a redirect since.",
  'rp.st.unread': "Not read again",
  'rp.st.page_gone': "Page gone",
  'rp.st.quiet': "Not captured since",
  'themes.reports': "How a report is laid out",
  'pres.quiet_t': "In the last capture of its page listed with a 200 answer; that capture is old, or a redirection was listed after it.",
  'pres.say.quiet': "There on {d}, the last capture of its page listed with a 200 answer.",
  'pres.say.quiet_pages': "{q} older page(s) still showed it in their last capture listed with a 200 answer.",
  'note.form_action': "Form destination",
  'note.property': "Property",
  'note.name': "Name",
  'note.entries': "Files listed",
  'note.sensitive_entries': "Sensitive files",
  'note.sample_url': "Full address",
  'note.raw_url': "Address as written",
  'note.owner': "Owner",
  'note.repo': "Repository",
  'note.os_user': "System account",
  'note.library': "Library",
  'note.category': "Category",
  'note.domain': "Domain",
  'note.host': "Host",
  'note.cdn_host': "CDN host",
  'note.header': "Header",
  'note.extension': "Extension",
  'note.language': "Language",
  'note.file': "File",
  'note.line': "Line",
  'note.message': "Message",
  'note.snippet': "Excerpt",
  'note.included_files': "Files included",
  'note.db_host': "Database host",
  'note.db_user': "Database account",
  'note.user': "Account",
  'note.handle': "Account",
  'note.account_id': "Account number",
  'note.tenant': "Tenant",
  'note.tenant_id': "Tenant number",
  'note.merchant_id': "Merchant number",
  'note.app_id': "App identifier",
  'note.doc_id': "Document identifier",
  'note.doc_type': "Document type",
  'note.key_id': "Key number",
  'note.identifier': "Identifier",
  'note.id': "Identifier",
  'note.verification_id': "Identifier",
  'note.sitekey': "Site key",
  'note.raw': "As written",
  'note.normalized': "Digits",
  'note.validated': "Checksum valid",
  'note.bucket': "Bucket",
  'note.has_credentials': "Holds a password",
  'note.insecure': "Loaded without TLS",
  'note.postal_code': "Postal code",
  'note.city': "City",
  'note.street': "Street",
  'note.country': "Country",
  'note.siren': "SIREN",
  'note.os': "System",
  'note.panel': "Control panel",
  'note.cms': "CMS",
  'note.vendor': "Vendor",
  'note.label': "Displayed name",
  'note.title': "Title",
  'note.alg': "Algorithm",
  'note.sensitive_claims': "Personal claims",
  'note.claims': "Claims",
  'note.technology': "Technology",
  'note.processor': "Processor",
  'note.store': "Store",
  'note.workspace': "Workspace",
  'note.code': "Code",
  'note.param': "Parameter",
  'note.scheme': "Scheme",
  'note.secret_sha8': "SHA-256 of the password, start",
  'note.server_type': "Server",
  'note.feed_type': "Feed type",
  'note.hreflang': "Language of the page",
  'note.directive': "Directive",
  'note.relation': "Relation",
  'note.network': "Network",
  'note.validation_method': "Checked by",
  'note.rendering': "Rendering",
  'note.sri': "Integrity checked",
  'note.known_cdn': "Known CDN",
  'note.content': "Content",
  'note.path': "Path",
  'note.value': "Value",
  'note.provider_id': "Provider number",
  'note.sizes': "Sizes",
  'note.yes': "yes",
  'cf.title': "Case file",
  'cf.check': "To check",
  'cf.kept': "Kept",
  'cf.aside': "Set aside",
  'cf.none': "Not sorted",
  'cf.noted': "With a note",
  'cf.but_aside': "All but those set aside",
  'cf.note': "Note",
  'cf.note_l': "Note on this finding",
  'cf.where': "Kept in this browser only, for this domain. Nothing is sent, and a shared link does not carry it.",
  'cf.given': "Written in this file when it was exported.",
  'cf.refused': "This browser refused to keep it: private window, or no room left.",
  'cf.sel': "Mark as",
  'cf.sel_none': "not sorted",
  'cf.said': "{v}: {s}",
  'cf.export': "Add my case file ({n})",
  'cf.export_d': "The state and the note of each finding, added in this browser. What you decided of the cards goes in the HTML report only.",
  'cf.export_err': "The export could not be downloaded.",
  'rp.g.review': "case file",
  // What the other scans have too (crossscan.js).
  'sf.title': "Files of the site",
  'sf.box': "Also read the scripts, robots.txt, sitemaps, security.txt and ads.txt of the site",
  'sf.help': "API routes, internal hosts and keys are often written there, a security contact and advertising accounts too. These files take the place of pages, one in five at most: archive.org gets no more requests. The list comes from the index already read, without another request.",
  'sf.off': "Not read",
  'sf.on': "Read",
  'sf.counting': "Counting\u2026",
  'sf.failed': "Read, number not known",
  'sf.failed_d': "The server did not say how many. The scan will still read some, in place of as many pages.",
  'sf.zero': "None to read",
  'sf.val1': "1 file, 1 page fewer",
  'sf.val': "{n} files, {n} pages fewer",
  'sf.sum': "Files of the site: {n} of these {t}; pages: {p}.",
  'sf.unknown': "The index of this domain has not been read: how many files there are is not known before the scan.",
  'sf.plan': "{k}, out of {c} worth reading. Pages left out to make room: {p}.",
  'sf.left': "Not read: {l}.",
  'sf.list': "Files this scan will read",
  'sf.col.file': "File",
  'sf.col.date': "Captured",
  'sf.more': "And {n} more.",
  'sf.why.none': "The index lists no file of the site to read here. All the pages are kept.",
  'sf.why.few_pages': "Under five pages, none gives up its place: no file is read.",
  'sf.why.old_index': "The index kept on this server was read before the files were listed with it. It is not asked again for that: no file is read until it is renewed, after six hours.",
  'sf.why.no_index': "This server holds no index of this domain, and does not ask for one for that: no file is read.",
  'sf.why.error': "The files could not be chosen: none is read.",
  'sf.why.commoncrawl': "Files are only read from the Wayback Machine.",
  'sf.script1': "{n} script",
  'sf.scripts': "{n} scripts",
  'sf.robots1': "{n} robots.txt",
  'sf.robotss': "{n} robots.txt",
  'sf.sitemap1': "{n} sitemap",
  'sf.sitemaps': "{n} sitemaps",
  'sf.left.library1': "{n} known library",
  'sf.left.librarys': "{n} known libraries",
  'sf.left.vendor1': "{n} third-party package",
  'sf.left.vendors': "{n} third-party packages",
  'sf.left.same_content1': "{n} copy of a content already counted",
  'sf.left.same_contents': "{n} copies of a content already counted",
  'sf.kind.page': "page",
  'sf.kind.script': "script",
  'sf.kind.robots': "robots.txt",
  'sf.kind.sitemap': "sitemap",
  'sf.mark.script': "in a script",
  'sf.mark.robots': "in robots.txt",
  'sf.mark.sitemap': "in a sitemap",
  'sf.mark.files': "in files of the site",
  'sf.row': "Files of the site",
  'sf.row_v': "{k} read, in place of {p} pages",
  'sf.row_none': "none could be",
  'note.read_in': "Read in",
  'ph.why.file': "a script or a sitemap: its text is not kept",
  'xs.title': "In your other scans",
  'xs.any': "Any of them",
  'xs.none': "In no other scan",
  'xs.mark1': "also on {d}",
  'xs.mark': "also on {n} other sites",
  'xs.seen': "Seen",
  'xs.open': "Open the report of {d} on this value",
  'xs.common': "List all this report has in common with {d}",
  'xs.common_h': "Values in common",
  'xs.more': "And {n} more domains.",
  'rp.g.scan': "other scan that has it",
  'qe.scan': "a saved copy cannot see your other scans",
  'qe.scan_name': "no other scan with that name has a value in common with this one",
  'xs.field': "A domain, or a value found in any scan",
  'xs.field_ph': "e-mail, phone, account, identifier, domain…",
  'xs.found_h': "Values",
  'xs.scanned': "scanned",
  'xs.failed': "The values could not be searched. Check that the server is running, then type again.",
  'xs.nothing': "No value has \u201c{q}\u201d in {n} scans.",
  'xs.nothing1': "No value has \u201c{q}\u201d in {n} scan.",
  'xs.what': "Searched: what names someone or something, such as e-mails, phone numbers, people, companies, accounts, identifiers and icons. A secret is found by its fingerprint, when pasted whole. Paths, titles and libraries are not searched.",
  'xs.truncated': "The first {n} lines. Type more of the value to see the others.",
  'xs.waiting': "{n} older scans are still being read and are not searched yet.",
  'xs.waiting1': "{n} older scan is still being read and is not searched yet.",
  'xs.cut': "{n} scans have more values than are kept for this search: some may be missing.",
  'xs.cut1': "{n} scan has more values than are kept for this search: some may be missing.",
  // The watched terms and the saved searches (terms.js, watch.js).
  'tm.title': "Watched terms",
  'tm.lead': "Names, e-mails, phone numbers, domains, identifiers. Each report shows which of them its findings contain and, on request, which appear in the text of its pages.",
  'tm.kept': "The list is stored in this browser and never sent to the server. Anyone who uses this browser can read it; clearing the site data deletes it.",
  'tm.in': "Terms to add, one per line",
  'tm.in_d': "Semicolons and tabs separate terms too. A line that starts with “# ” names the case of the lines after it.",
  'tm.group': "Case",
  'tm.group_ph': "optional",
  'tm.add': "Add",
  'tm.added': "{n} terms added.",
  'tm.added1': "{n} term added.",
  'tm.added_s': "{n} searches added.",
  'tm.added_s1': "{n} search added.",
  'tm.had': "{n} were already there.",
  'tm.had1': "{n} was already there.",
  'tm.short': "{n} left out: under three letters or digits, a term is found everywhere.",
  'tm.short1': "{n} left out: under three letters or digits, a term is found everywhere.",
  'tm.long': "{n} left out: over {m} characters.",
  'tm.long1': "{n} left out: over {m} characters.",
  'tm.full': "The list is full: {n} terms and 200 cases at most.",
  'tm.refused': "This browser refused to keep the change: private window, or no room left. Nothing was changed.",
  'tm.damaged': "What this browser had stored could not be read, in whole or in part. It stays as it is until you add, change or erase something here.",
  'tm.list': "The list",
  'tm.empty': "No term yet.",
  'tm.nogroup': "No case",
  'tm.n': "{n} terms",
  'tm.n1': "{n} term",
  'tm.on': "Compare with the reports",
  'tm.rename': "Rename",
  'tm.rename_ok': "Save the name",
  'tm.del': "Delete {t}",
  'tm.del_g': "Delete “{g}” and its {n} terms?",
  'tm.del_g1': "Delete “{g}” and its term?",
  'tm.gone': "Deleted: {t}",
  'tm.term': "Term",
  'tm.kind': "Compared as",
  'tm.k.email': "e-mail",
  'tm.k.domain': "domain",
  'tm.k.url': "address",
  'tm.k.number': "number",
  'tm.k.name': "name",
  'tm.k.phrase': "phrase",
  'tm.k.id': "identifier",
  'tm.k.word': "word",
  'tm.s': "Saved searches",
  'tm.s_btn': "Searches",
  'tm.s_name': "Name",
  'tm.s_q': "Search",
  'tm.s_how': "In a report, the Searches menu beside the search field runs them, and keeps the one in the field under a name. The same name again replaces it.",
  'tm.s_keep_l': "Keep this search under a name",
  'tm.s_keep': "Keep",
  'tm.s_none': "Type a search in the field to keep it here under a name.",
  'tm.s_kept': "Search kept: {s}",
  'tm.s_full': "200 searches at most: delete one first.",
  'tm.menu_d': "The list, the saved searches, import and export",
  'tm.file': "File",
  'tm.file_d': "The exported file holds the terms, the cases and the searches in clear. Importing adds to what is here: a file exported from this page, or a text with a term per line.",
  'tm.export': "Export",
  'tm.import': "Import",
  'tm.imp_bad': "This is neither a list exported from this page nor a text file under 4 MB.",
  'tm.clear': "Erase everything",
  'tm.clear_q': "Erase every term, case and saved search from this browser?",
  'tm.cleared': "Everything was erased from this browser.",
  'tm.how': "How terms are compared",
  'tm.how_h': "<ul><li>Case and accents are ignored, except the accents of a domain or an e-mail.</li><li>A term stands for whole words: “ann” is not found in “annual”.</li><li>A name of two to five words is found in any order, with a comma, a hyphen or a line break between them.</li><li>A phone number is found however it is grouped. The French form 01… and the international form +33 1… are the same; for other countries, add both.</li><li>A domain is found in its subdomains and e-mails, not in a longer domain that starts with it.</li><li>The addresses of the pages are not compared, only the findings and the texts.</li></ul>",
  'tm.any': "Any of them",
  'tm.none': "No watched term",
  'tm.mark': "watched: {t}",
  'tm.markn': "watched: {t} and {n} more",
  'tm.mark_in': "watched: {t}, in {w}",
  'tm.mark_own': "watched term",
  'tm.where': "Where",
  'tm.in_value': "in the value",
  'tm.in_key': "same identifier, written another way",
  'tm.only': "List the findings that hold {t}",
  'tm.rail': "{k} of your {n} terms are in the findings.",
  'tm.rail1': "Your term is in the findings.",
  'tm.rail0': "None of your {n} terms is in the findings.",
  'tm.rail01': "Your term is not in the findings.",
  'tm.nokeys': "Identifiers written another way could not be compared: the server did not answer.",
  'tm.to_text': "Look in the page texts",
  'tm.edit': "Edit the list",
  'tm.make': "Make the list",
  'tm.follow': "Watch",
  'tm.follow_d': "Add this value to your watched terms, in this browser",
  'tm.followed': "Added to your watched terms",
  'tm.followed_in': "Added to your watched terms, in “{g}”",
  'tm.t_empty': "Your list of names, e-mails, numbers and domains can be looked for in all these texts at once.",
  'tm.t_what': "The text kept of the pages is brought from the server to this browser, which looks for the terms in it. The terms are not sent.",
  'tm.t_go': "Look for my {n} terms",
  'tm.t_go1': "Look for my term",
  'tm.t_stop': "Stop",
  'tm.t_run': "{n} pages read of {m}",
  'tm.t_failed': "The texts could not all be read. Check that the server is running, then try again.",
  'tm.t_none_kept': "This scan kept no text of its pages.",
  'tm.t_found': "{n} terms found.",
  'tm.t_found1': "{n} term found.",
  'tm.t_read': "The texts of {n} captures were read.",
  'tm.t_read1': "The text of {n} capture was read.",
  'tm.t_cut': "The first {n} places are listed, there are more.",
  'tm.t_pages': "{n} pages",
  'tm.t_pages1': "{n} page",
  'tm.t_all': "Show the {n} terms",
  'tm.t_all1': "Show the term",
  'tm.t_not': "{n} terms are not in these texts",
  'tm.t_not1': "{n} term is not in these texts",
  'tm.t_open': "Open the latest capture that has it, on web.archive.org",
  'rp.g.term': "watched term",
  'qe.term': "a saved copy does not hold your watched terms",
  'qe.term_name': "no watched term or case has that name",
  'qe.review': "to check, kept, set aside, none or note is expected",
  'kb.review': "To check, keep, set aside: the open finding or the selection",
  'kb.c': "Write a note on the open finding",
  'note.note': "My note",
  'dsp.title': "Display",
  'dsp.view': "Kind of list",
  'dsp.view.table': "Table",
  'dsp.view.table_d': "aligned columns, to compare",
  'dsp.view.compact': "Compact",
  'dsp.view.compact_d': "one line per value, cut when it is long",
  'dsp.view.list': "List",
  'dsp.view.list_d': "the whole value across, the rest under it",
  'dsp.view.values': "Values only",
  'dsp.view.values_d': "one per line, to select and copy",
  'dsp.cols': "Columns",
  'dsp.col.cat': "Category",
  'dsp.col.note': "Field of the category",
  'dsp.col.page': "Page",
  'dsp.col.first': "First seen",
  'dsp.col.last': "Last seen",
  'dsp.col.trace': "Presence",
  'dsp.col.state': "State",
  'dsp.col.occ': "Captures",
  'dsp.text': "Text size",
  'dsp.text.normal': "Normal",
  'dsp.text.large': "Large",
  'dsp.strata': "Strata",
  'dsp.strata.full': "Shown",
  'dsp.strata.small': "Reduced",
  'dsp.strata.off': "Hidden",
  'dsp.rail': "Filters",
  'dsp.rail.on': "In a column",
  'dsp.rail.off': "Behind a button",
  'dsp.detail': "Detail",
  'dsp.detail.right': "On the right",
  'dsp.detail.bottom': "At the bottom",
  'dsp.detail.over': "Over the page",
  'dsp.reset': "Back to the defaults",
  'rp.sort': "Sort by",
  'rp.sort.asc': "Ascending",
  'rp.sort.desc': "Descending",
  'note.slug': "Identifier",
  'note.url': "Address",
  'note.pivot_url': "Pivot",
  'note.signal': "Signal",
  'note.service': "Service",
  'note.provider': "Provider",
  'note.platform': "Platform",
  'note.version': "Version",
  'note.context': "Context",
  'note.source': "Found in",
  'note.kind': "Kind",
  'note.tier': "Nature",
  'note.type': "Type",
  'rp.col.last_s': "Last",
  'rp.col.first_s': "First",
  'kb.slash': "Focus the search field",
  'kb.t': "Switch to the timeline",
  'kb.e': "Open / close Export drawer",
  'kb.help': "Show this help overlay",
  'kb.j': "Next or previous finding, or change of a page",
  'fd.caps.one': "This scan only kept the first one.",
  'fd.caps': "Captures that show it",
  'fd.all': "Show all {n}",
  'fd.near.t': "on {k} of the {n} captures of this value",
  'fd.near': "Seen with it",
  'pv.id': "Same identifier",
  'pv.other': "Other things in common",
  'pv.out': "Look elsewhere",
  'pv.out.note': "Opened by a click only. Each service also sees your IP address.",
  'pv.out.service': "Service",
  'pv.out.learns': "What it learns",
  'pv.filter': "filter",
  'pv.filter.t': "List them in the table: {q}",
  'pv.back': "Back to {v}",
  'pv.copy': "Copy the address",
  'pv.near.note': "On the same captures: neighbours, not proof of a link.",
  'pv.near.on': "Captures",
  'pv.k.ip': "IP address",
  'pv.k.email': "E-mail",
  'pv.k.host': "Host",
  'pv.k.ident': "Identifier",
  'pv.k.account': "Account",
  'pv.k.number': "Number",
  'pv.k.file': "File",
  'pv.k.person': "Person",
  'pv.k.siren': "SIREN",
  'pv.g.page': "Same page",
  'pv.g.pages': "On its pages",
  'pv.g.host': "Seen on this host",
  'pv.g.month': "First seen the same month",
  'pv.g.field': "Same {n}",
  'pv.g.shape': "Same but the numbers",
  'pv.g.folder': "Same folder",
  'pv.g.site': "Same site",
  'pv.g.net': "Same /24 network",
  'pv.g.range': "Same number range",
  'pv.g.mail': "Same mail domain",
  'pv.g.arrived': "Set up the same month",
  'pv.g.left': "Last seen the same month",
  'pv.l.address': "the address looked up",
  'pv.l.domain': "the domain looked up",
  'pv.l.domain_account': "the domain looked up, and your account",
  'pv.l.search_noscan': "the search; no scan is started",
  'pv.l.search_account': "the search, and your account",
  'pv.l.string': "the text searched",
  'pv.l.string_account': "the text searched, and your account",
  'pv.l.email_account': "the e-mail address, and your account",
  'pv.l.ident': "the identifier searched",
  'pv.l.repo': "the repository opened; its owner sees totals only",
  'pv.l.pgp': "the address or key searched",
  'pv.l.company': "the company looked up",
  'pv.l.company_state': "the company looked up; a service of the French State",
  'pv.l.name': "the name searched",
  'pv.l.name_account': "the name and the organisation or domain searched, and who you are",
  'pv.l.place': "the place searched",
  'pv.l.profile': "your visit, and your account if you are signed in",
  'pv.l.handle': "the account name searched",
  'pv.l.wallet': "the wallet looked up",
  'pv.l.bucket': "the bucket searched",
  'pv.l.package': "the package looked up",
  'pv.l.product': "the product searched",
  'pv.l.visit': "your visit",
  'pv.l.tenant': "the tenant looked up; the organisation sees nothing",
  'pv.l.target': "at the target: opening it writes your visit in its logs",
  'pv.s.profile': "Public profile",
  'pv.s.store': "App store",
  'pv.s.entra': "Microsoft, public settings",
  'pv.none.secret': "No external lookup: a secret looked up elsewhere is handed over.",
  'pv.none.token': "No external lookup: an online decoder would keep the token. Its claims are read above.",
  'pv.none.internal': "No external lookup: it names an account and a server of the target.",
  'pv.none.code': "No external lookup: code often quotes a secret.",
  'pv.none.local': "No external lookup: it means something in this report only.",
  // Where a name was read, and the other words the extractor notes.
  'kw.persons.text:civility': "a title before it (Mr, Mrs, Dr)",
  'kw.persons.text:role': "a role beside it",
  'kw.persons.text:table': "a table of people",
  'kw.persons.text:card': "a team page",
  'kw.persons.text:comment': "signature of a comment",
  'kw.persons.text:author': "link to an author's page",
  'kw.persons.text:data': "the page's data",
  'kw.persons.text:sender': "sender of a message",
  'kw.persons.text:mailbox': "spelt by an address of the page",
  'kw.persons.json-ld:Person': "structured data",
  'kw.persons.json-ld:author-str': "author in the structured data",
  'kw.persons.meta:author': "author meta tag",
  'kw.persons.html:class': "byline",
  'kw.internal_hosts.suffix': "internal domain",
  'kw.internal_hosts.url': "link",
  'kw.internal_hosts.share': "network share",
  'kw.company_registrations.register': "register",
  'kw.company_registrations.vat': "VAT",
  'kw.company_registrations.tax_id': "tax number",
  'pv.none.host': "No external lookup: this name only exists inside the network of the target.",
  'pv.none.private': "No external lookup: a private address does not exist outside.",
  'pv.none.comment': "No external lookup: this comment may hold an identifier.",
  'pv.none.bank': "No external lookup: a bank account is not given to a third party.",
  'pv.none.console': "No external lookup: its console belongs to the target, and opening it would be a visit.",
  'pv.none.invite': "No external lookup: opening the invitation would make you known to its group.",
  'pv.none.document': "No external lookup: the owner of a shared document may see who opens it.",
  'pv.none.ordinary': "No external lookup: too common to tell anything.",
  'fd.next': "Next",
  'fd.prev': "Previous",
  'exp.fmt.report': "Report",
  'exp.fmt.report_d': "Markdown: each finding with its dates, its captures and your note",
  'exp.fmt.stix_d': "JSON bundle for a threat intelligence platform",
  'exp.fmt.misp_d': "JSON event to import, nothing flagged for detection",
  'exp.fmt.markdown': "Markdown list",
  'exp.fmt.markdown_d': "One line per finding, to paste",
  'exp.what': "Findings",
  'exp.pick.kept': "Kept in the case file",
  'exp.pick.ticked': "Selected in the table",
  'exp.pick.listed': "Listed with the current filters",
  'exp.pick.all': "All",
  'exp.opts': "Also in the document",
  'exp.no_aside': "Leave out {n} finding(s) set aside",
  'exp.notes': "Add my notes ({n})",
  'exp.tlp': "Marking",
  'exp.tlp.none': "None",
  'exp.org': "Your organisation",
  'exp.org_p': "Not given",
  'exp.say.stix': "A domain, an address (email, IP, URL), an account, a piece of software or an icon becomes a dated observation; any other value, a note on the domain. No indicator is made: having been on an archived page is not a sign of compromise.",
  'exp.say.misp': "One attribute per value, with its dates, and its captures in the comment. None is flagged for detection (to_ids), and the event is limited to your organisation until you publish it.",
  'exp.print': "Print",
  'exp.busy': "Preparing…",
  'exp.failed': "The file could not be made.",
  'exp.print_max': "{n} findings are too many to print, {m} at most. Download the file instead.",
  'Downloaded {n} findings': "Downloaded {n} finding(s)",
  'ce.title': "Investigation report:",
  'ce.mark': "Marking: {m}",
  'ce.by': "Author:",
  'ce.made': "Written on {d} with {v}",
  'ce.h.read': "What was read",
  'ce.h.unread': "What was not read",
  'ce.h.found': "Findings",
  'ce.h.limits': "Limits of the method",
  'ce.domain': "Domain scanned:",
  'ce.scan': "Scan finished on {d}",
  'ce.src.wayback': "Source: the Wayback Machine (web.archive.org)",
  'ce.src.commoncrawl': "Source: Common Crawl",
  'ce.src.both': "Sources: the Wayback Machine (web.archive.org) and Common Crawl",
  'ce.read_of': "Captures read: {a} of {b} usable in the index",
  'ce.read_n': "Captures read: {a}",
  'ce.read_files': "Among them, the captures of {n} file(s) of the site read besides the pages: scripts, robots.txt, sitemaps",
  'ce.read_same': "Not downloaded, the index giving them the content of one that was read: {n}",
  'ce.span': "First capture read: {a}; last: {b}",
  'ce.pick.kept': "This document: the findings kept in the case file, {n} of {m}",
  'ce.pick.ticked': "This document: the findings selected in the report, {n} of {m}",
  'ce.pick.listed': "This document: the findings listed by the search and filters of the report, {n} of {m}",
  'ce.pick.all': "This document: {n} finding(s) out of {m}",
  'ce.aside': "Findings set aside in the case file, left out: {n}",
  'ce.skipped': "Categories left out: {c}",
  'ce.un.index': "In all, {n} usable capture(s) of the index",
  'ce.un.gaps': "{n} capture(s) chosen for the scan that the archive did not serve",
  'ce.un.blocked': "{n} capture(s) refused by archive.org",
  'ce.un.abandoned': "{n} capture(s) not requested after archive.org cut the connection",
  'ce.un.time': "{n} capture(s) chosen that the scan had no time to request",
  'ce.un.extract': "{n} page(s) downloaded but not analysed for lack of time",
  'ce.un.shown': "{n} capture(s) showing a bot-check screen, an outage or an empty application instead of the page",
  'ce.un.narrow': "The index of this domain is far larger than what could be read: this is a narrow sample",
  'ce.un.cats': "Categories this scan did not look for: {c}",
  'ce.nothing': "No finding.",
  'ce.undated': "No date.",
  'ce.seen1': "Seen on {a}, in one capture",
  'ce.seen': "First seen on {a}, last seen on {b}, in {n} captures",
  'ce.seen_m': "First seen in {a}, last seen in {b}, in {n} capture(s)",
  'ce.seen_m1': "Seen in {a}, in {n} capture(s)",
  'ce.unknown': "Nothing establishes what became of it",
  'ce.on': "Found at",
  'ce.on_last': ", last at",
  'ce.caps': "Proof:",
  'ce.noted': "Recorded with it:",
  'ce.c.first': "first capture",
  'ce.c.last': "last capture",
  'ce.c.dated': "dated capture",
  'ce.c.only': "only capture",
  'ce.c.proof': "last capture of its page",
  'ce.c.removed': "capture without it",
  'ce.c.page_gone': "capture where its page is gone",
  'ce.c.unread': "last reading of its page",
  'ce.case': "Case file: {s}",
  'ce.note': "Note:",
  'ce.limit1': "An archive is not the site. It holds what was captured on certain days: what was published in between, or on a page never captured, is not in it.",
  'ce.limit2': "The dates of first and last sighting are those of captures this scan read, not those of publication or removal.",
  'ce.limit3': "Removed means that the pages where the value was read were read again later without it. It may still be on another page, or elsewhere.",
  'ce.limit4': "Values are picked out of the pages by automatic rules. One may be wrong, an example, or someone else's: open the capture before relying on it.",
  'ce.limit5': "The presence of a value on a page does not show that it was in use, or that it is still valid. This scan sent no request to the site and tested no credential.",
  'ce.limit6': "Four asterisks stand for a password the scan masked. Other keys are written as found: protect this document accordingly.",
  'ce.limit7': "The links open the archive, which may withdraw a capture at any time: keep a copy of those you rely on.",
  'ce.what': "Values read in archived pages. That a value is here does not make it an indicator of compromise.",
  'ce.stix.name': "{d}: findings in archived pages, scan of {s}",
  'ce.stix.rel': "The pages of {d} name this domain as their own ({r}).",
  'ce.misp.info': "{d}: findings in archived pages, scan of {s}",
  'ce.misp.site': "Domain scanned.",
  'st.lane': "Leaks, by the month they first appear",
  'st.leaks': "{n} leaks first seen in {m}",
  'st.leak1': "1 leak first seen in {m}",
  'st.peak': "at most {n}, in {m}",
  'st.era': "{n}: from {a} to {b}",
  'st.era_f': "Show only what was on record then",
  'st.how': "One layer per year of appearance. Click a year, or drag over several, to filter.",
  'st.tap': "One layer per year of appearance. Tap a year to filter.",
  'filter.bad': "Left out of the search:",
  'qe.date': "a date is expected, such as 2012, 2012-09 or 2010..2014",
  'qe.month': "a year or a month is expected, such as 2012 or 2012-09",
  'qe.number': "a number is expected, such as 1, >10 or 2..5",
  'qe.field': "no finding of this report has a field of that name",
  'qe.field_near': "no finding of this report has a field of that name; there is {n}",
  'qe.cat': "no category has that name",
  'qe.state': "no state has that name",
  'qe.level': "no level has that name",
  'qe.bad': "the expression is not complete",
  'qe.long': "the expression is too long (120 characters at most)",
  'qe.big': "the expression repeats too much",
  'qe.back': "an expression cannot refer back to a group (\\1)",
  'qe.look': "an expression cannot look around, as (?!…) does; use a minus before another term",
  'filter.why': "found in {k}:",
  'rp.q.fields': "Fields noted in this report",
  'rp.q.hint': "Words and fields. The Syntax button lists them.",
  'filter.late': "This search takes too long: it stopped after {n} of the {m} findings. Make it more precise.",
  'filter.pages': "Search the text of the pages",
  'rp.hl.others': "and {n} more",
  'rp.hl.values': "Values",
  'rp.hl.next': "Next check",
  'rp.src.last': "Open the last capture that shows it",
  'rp.g.id': "shared identifier",
  'rp.g.id_d': "Identifiers that findings of different kinds carry. A value stands under each of its own.",
  'rp.g.noid': "No identifier shared with another kind of finding",
  'rp.g.gone': "year last seen",
  'rp.g.shape': "form of the value",
  'rp.g.ext': "file extension",
  'rp.g.noext': "No extension",
  'rp.g.site': "site named in the value",
  'rp.g.nosite': "No site named",
  'rp.g.fields': "Noted field",
  'rp.g.nofield': "Without this field",
  'rp.col.page': "Page",
  'rp.g.n_of': "{n} of its {m} values",
  'rp.g.only': "only these",
  'rp.g.n1': "1 value",
  'rp.g.n': "{n} values",
  'rp.g.nopage': "No page known",
  'rp.g.undated': "No date",
  'rp.g.state': "state",
  'rp.g.new': "year of appearance",
  'rp.g.host': "host",
  'rp.g.page': "page",
  'rp.g.cat': "category",
  'rp.g.none': "nothing",
  'rp.g': "Group by",
  'rp.rail.of': "of",
  'rp.filters': "Filters",
  'rp.text.label': "Any word of the archived pages, extracted or not",
  'rp.text.n1': "1 page",
  'rp.text.n': "{n} pages",
  'rp.q.help_h': "<table><tbody><tr><td><code>staging</code></td><td>contains the word, in the value or in what was noted beside it</td></tr><tr><td><code>\"jane doe\"</code> <code>jdoe|jsmith</code></td><td>the exact phrase, one word or the other</td></tr><tr><td><code>-gmail</code> <code>-cat:assets</code></td><td>leaves out, a word or a field</td></tr><tr><td><code>/\\.(sql|bak)(\\.gz)?$/</code></td><td>regular expression, on the value</td></tr><tr><td><code>cat:email,phone</code></td><td>one of these categories</td></tr><tr><td><code>level:leak</code> <code>state:removed</code></td><td>level, state</td></tr><tr><td><code>host:intranet</code> <code>page:/contact</code></td><td>seen on that host, on that page</td></tr><tr><td><code>before:2012</code> <code>after:2015-06</code></td><td>first seen before, last seen after</td></tr><tr><td><code>in:2012</code> <code>new:2012</code> <code>gone:2016</code></td><td>on record then, first seen then, last seen then</td></tr><tr><td><code>new:2010..2014</code> <code>gone:&gt;2019</code></td><td>from one date to another, after a date</td></tr><tr><td><code>captures:&gt;10</code> <code>captures:2..5</code></td><td>number of captures</td></tr><tr><td><code>with:\"jane doe\"</code></td><td>on a capture that shows this value too</td></tr><tr><td><code>id:10.12.4.17</code></td><td>carries an identifier other findings carry</td></tr><tr><td><code>ext:sql</code> <code>site:cdn.example</code> <code>shape:/docs/report-#.pdf</code></td><td>file extension, host in the value, same value but its numbers</td></tr><tr><td><code>form_action:formmail</code></td><td>that text in a field noted beside the value</td></tr><tr><td><code>property:=generator</code> <code>version:*</code></td><td>the whole field, any value in it</td></tr><tr><td><code>review:kept</code> <code>note:client</code></td><td>your case file: check, kept, aside, none; your notes</td></tr><tr class='q-scan'><td><code>scan:*</code> <code>scan:acme.example</code></td><td>also found in another of your scans, in the scan of that domain</td></tr><tr class='q-scan'><td><code>term:*</code> <code>term:\"jane doe\"</code></td><td>holds one of your watched terms, that one or one of the case of that name</td></tr></tbody></table>",
  'rp.q.help': "Syntax",
  'rp.q.ph': "a word, cat:email, host:staging, before:2012, -excluded",
  'rp.v.text': "Page text",
  'kb.hint': "Keyboard shortcuts",
  'rp.st.removed': "Removed",
  'lvl.background': "Background",
  'lvl.context': "Context",
  'lvl.pivot': "Leads",
  'lvl.leak': "Leaks",
  'rp.span': "{a} to {b}",
  'st.title': "Values on record over time",
  'st.aria': "From {a} to {b}, {n} dated values, one layer per year of first appearance. The thickness of a layer is how many of its values were still on record.",
  'st.tip.alive': "{n} values on record",
  'st.tip.up': "{n} new in {y}",
  'st.tip.layer': "Layer of {y}: {a} left of {b}",
  'rp.complete': "Completed",
  'rp.partial': "Partial",
  'rp.cut.lead': "What the extraction had to cut:",
  'rp.cut.download': "{n} page(s) arrived incomplete",
  'rp.cut.truncated': "{n} pages read only in part, over the size limit",
  'rp.cut.partial': "{n} pages stopped before every category was read",
  'rp.cut.dropped': "{n} value(s) left out by the per-page ceiling",
  'rp.cut.note': "A value last seen on such a page is not proof that it was removed.",
  'rp.stale': "Archive.org's capture index did not answer, so this scan read a copy of it kept {a} ago. Captures made since then are not in this report.",
  'rp.stale_noage': "Archive.org's capture index did not answer, so this scan read a kept copy of it. Captures made since then are not in this report.",
  'rp.ago.min': "{n} min",
  'rp.ago.h': "{n} h",
  'rp.ago.d': "{n} days",
  'rp.dur.s': "{n} s",
  'rp.dur.m': "{m} min {s} s",
  'rp.dur.h': "{h} h {m} min",
  'rp.details': "Scan details",
  'rp.d.requests': "Requests to archive.org",
  'rp.d.connections': "Connections opened",
  'rp.d.kept': "Pages read from this server's disk, not asked for again",
  'rp.d.rate': "Average rate",
  'rp.d.per_min': "{n} requests a minute",
  'rp.d.refusals': "Refusals",
  'rp.d.pauses': "Requests paused",
  'rp.d.pauses_v': "{n}, {s} in all",
  'rp.d.incidents': "Incidents",
  'rp.d.queued': "Waiting in the queue",
  'rp.d.index': "Reading the index",
  'rp.d.download': "Downloading pages",
  'rp.d.extraction': "Reading pages",
  'rp.d.finalize': "Cross-checking",
  'rp.d.search': "Indexing the text",
  'rp.d.total': "Duration of the scan",
  'rp.d.indexed': "Pages searchable",
  'rp.d.indexed_partial': "(spread over the period, not all)",
  // The scope page: depths, the lines of what will be analysed, the summary.
  'scope.fb.or': "or launch the scan anyway",
  'scope.cats.title': "Categories",
  'scope.depth.quick': "Quick",
  'scope.depth.standard': "Standard",
  'scope.depth.full': "Full",
  'scope.depth.quick_d': "At most 12 captures a year, evenly spread. Enough to see the shape of the site.",
  'scope.depth.standard_d': "At most 50 captures a year, evenly spread. A value can still come and go between two of them.",
  'scope.depth.full_d': "Every page in the index, at most one capture per page per month.",
  'scope.depth.reco': "recommended",
  'scope.depth.over': "Above the ceiling of {cap} pages",
  'scope.set.left': "Pages left out",
  'scope.set.change': "Change",
  'scope.excl.label': "Leave out pages whose address contains",
  'scope.sum.h': "Scan summary",
  'scope.sum.depth': "Depth",
  'scope.n_of_m': "{n} of {m}",
  'scope.none': "None",
  'scope.empty.none': "The Wayback Machine holds no HTML page of it, so there is nothing to scan. Check the spelling, or try the domain without its subdomain.",
  'scope.empty.other': "Scan another domain",
  'scope.years.h': "Archived pages per year",
  'scope.years.how': "Click a year, or drag over several, to read only those.",
  'scope.years.tap': "Tap a year to read only that one.",
  'scope.years.all': "All years",
  'scope.to': "to",
  'scope.key.part': "read by this scan",
  'scope.key.all': "archived",
  'scope.year.say': "{y}: {n} archived pages, {p} read by this scan",
  'scope.tip.all': "{n} archived",
  'scope.tip.part': "{n} read by this scan",
  'scope.col.time': "Expected time",
  'scope.col.what': "What you get",
  'scope.col.sub': "Subdomain",
  'scope.col.path': "Path",
  'scope.col.share': "Share",
  'scope.h.pages_c': "Archived pages",
  'scope.h.span': "{a} to {b}",
  'scope.sum.read': "{n} pages to read",
  'scope.sum.read1': "1 page to read",
  'scope.sum.over': "{n} pages: too many for one scan.",
  'scope.kept': "Less time if an earlier scan left some of these pages on this server's disk.",
  'scope.left.path1': "1 section",
  'scope.left.paths': "{n} sections",
  'scope.left.words': "containing {w}",
  'scope.thin': "With so few pages the report will be thin. Widen the period or pick a deeper level.",
  'scope.now': "It starts right away.",
  'scope.busy': "It starts when the running scan ends.",
  'scope.paused': "It starts when archive.org's pause ends.",
  'scope.same': "{n} more captures are identical to one of these: not downloaded again, counted at their date.",
  'scope.same1': "One more capture is identical to one of these: not downloaded again, counted at its date.",
  'scope.h.page1': "archived page",
  'scope.h.pages': "archived pages",
  'scope.h.sub1': "subdomain",
  'scope.h.subs': "subdomains",
  'scope.prev.h': "You scanned this domain {a} ago",
  'scope.prev.h0': "You already scanned this domain",
  'scope.prev.open': "Open that report",
  'scope.paths.meta': "{k} of {n} paths kept, most archived first.",
  'scope.paths.more': "Showing {s}: filter to see the others.",
  'scope.common': "Common:",
  'est.span': "{a} to {b}",
  'est.h': "{h} h {m}",
  // A running scan: steps, figures, findings so far, pauses.
  'run.ph.index': "Reading the index",
  'run.ph.choose': "Choosing pages",
  'run.ph.download': "Downloading pages",
  'run.ph.analyse': "Analysing",
  'run.progress': "Progress",
  'run.bar': "Pages downloaded",
  'run.count': "{done} of {total} pages",
  'run.rate': "{n} pages a minute",
  'run.meta': "Running for {d}, launched at {t}.",
  'run.f.index': "{n} captures listed",
  'run.f.choose': "{n} pages, {a} to {b}",
  'run.first': "Waiting for the first pages.",
  'run.st.title': "The site so far, year by year",
  'run.st.wait': "The site appears here, one layer per year, once the first pages are read.",
  'run.st.note': "One layer per year, from the pages read so far. It thickens as the scan goes on.",
  'run.st.aria': "Drawing under way: {n} values read so far, on pages from {a} to {b}.",
  'run.close': "You can close this tab: the scan continues on the server, and this address brings you back to it.",
  'run.live.label': "Findings so far",
  'run.live.h': "{n} values found so far, in {c} categories",
  'run.live.h1': "{n} values found so far, in one category",
  'run.arc.h': "Requests to archive.org paused",
  'run.arc.p': "The scan waits about {d}, then goes on by itself. Nothing read so far is lost.",
  'run.arc.p0': "The scan waits, then goes on by itself. Nothing read so far is lost.",
  // Short lines while archive.org answers (patienceStart): what is going on
  // and why it takes time. Facts only, nothing to act on.
  'wait.long': "A large domain can take a minute or two to list.",
  'run.q.cancel': "Cancel this scan",
  'run.q.no': "Keep waiting",
  'run.q.pos': "Position in the queue",
  'run.q.of': "{p} of {n}",
  'run.q.wait': "Estimated wait",
  // Home: the promise, what it does, the preview, the scans.
  'home.promise': "What a domain published, then removed.",
  'home.sub2': "WayTrace reads the pages the <a href=\"https://web.archive.org\" target=\"_blank\" rel=\"noopener\">Wayback Machine</a> kept of a domain and lists what they exposed: emails, accounts, subdomains, keys and internal addresses, each with its dates. No request ever reaches the domain.",
  'home.field': "Domain to scan",
  'home.sample.h': "Examples of findings",
  'home.ex.h': "Example: a site that does not exist",
  'home.ex.p': "One layer per year: what the site published that year, and how much of it was left afterwards.",
  'home.ex.aria': "Example, a site that does not exist, from {a} to {b}. Two redesigns, in 2010 and 2017, each remove most of the older values and bring many new ones. An AWS key is published in 2015. An intranet is taken down in 2020.",
  'home.ex.redesign': "Site redesign",
  'home.ex.leak': "AWS key published",
  'home.ex.gone': "Intranet taken down",
  'home.st.live': "Still there",
  'home.st.removed': "Removed",
  // The level of one value, for a reader who does not see its shape.
  'tier1.LEAK': "Leak",
  'tier1.PIVOT': "Lead",
  'tier1.CONTEXT': "Context",
  'tier1.BACKGROUND': "Background",
  // The columns of the tables of home, of a running scan and of My scans.
  'tb.cat': "Category",
  'tb.value': "Value",
  'tb.first': "First seen",
  'tb.last': "Last seen",
  'tb.state': "State",
  'tb.domain': "Domain",
  'tb.outline': "By year",
  'tb.period': "Period",
  'tb.values': "Values",
  'tb.pages': "Pages",
  'tb.status': "Status",
  'tb.date': "Scanned",
  'tb.some': "First values",
  'tb.acts': "Actions on the scan",
  'tb.outline_a': "Values on record each year, {a} to {b}",
  'tb.u_values': "values",
  'tb.u_pages': "pages",
  'home.sample.open': "Open the sample report",
  'home.scans.h': "My scans",
  'home.scans.all': "Show all",
  'home.ago': "{a} ago",
  // My scans: older scans, a failure to load.
  'hist.older': "Show older scans",
  'hist.empty': "Every scan you run is listed here, with its report and its exports.",
  'hist.error': "The list of scans could not be loaded.",
  'hist.error_p': "The scans themselves are not affected. Check that the server is running, then try again.",
  // URL inventory and comparison of two scans.
  'cd.colon': ": ",
  'cd.tab': "Cards",
  'cd.h': "Cards",
  'cd.desc': "Two findings go on one card when they share an identifier, or when a page states that they belong together. Names that look alike never do: they are only listed. One name makes one card, even if two people share it.",
  'cd.all': "All",
  'cd.t.person': "People and accounts",
  'cd.t.org': "Organisations",
  'cd.t.infra': "Infrastructure",
  'cd.t.like': "Names to compare",
  'cd.show': "Show",
  'cd.k.person': "Person",
  'cd.k.account': "Account",
  'cd.k.mail': "E-mail address",
  'cd.k.login': "Login",
  'cd.k.org': "Organisation",
  'cd.k.dom': "Mail domain",
  'cd.k.company': "Company number",
  'cd.k.host': "Host",
  'cd.k.bucket': "Bucket",
  'cd.k.tag': "Service account",
  'cd.find': "Find a card",
  'cd.find_ph': "a name, an address, a login",
  'cd.none': "This scan found nothing a card can be made of: no person, account, organisation, host or service account.",
  'cd.none_f': "No card fits these choices.",
  'cd.none_l': "No two names look alike among these cards.",
  'cd.c.card': "Card",
  'cd.c.kind': "Kind",
  'cd.c.ids': "Also on it",
  'cd.c.first': "First seen",
  'cd.c.last': "Last seen",
  'cd.c.pages': "Pages",
  'cd.c.captures': "Captures",
  'cd.c.like': "To compare",
  'cd.c.like_t': "Cards whose name looks like this one",
  'cd.sort.ids': "Most findings",
  'cd.sort.name': "Name",
  'cd.sort.first': "First seen",
  'cd.sort.last': "Last seen",
  'cd.sort.captures': "Most captures",
  'cd.sort.like': "Most names to compare",
  'cd.more': "and {n} more",
  'cd.next': "Show {n} more",
  'cd.back': "All cards",
  'cd.gone': "This card is not in this report. It may come from another scan of the site.",
  'cd.f.seen': "{k}. From {a} to {b}, on {p} page(s) and {c} capture(s).",
  'cd.f.dated': "{k}. From {a} to {b}.",
  'cd.f.undated': "{k}. No date is known.",
  'cd.f.job': "The structured data of a page gives as role: {v}.",
  'cd.f.homonym': "The pages give this name {n} personal addresses: one person, or several with the same name.",
  'cd.f.names': "The links to this address give several names: {v}.",
  'cd.f.wide': "{v} is written in {n} findings of this report: as part of the site itself, it links nothing here.",
  'cd.f.many': "{n} other cards have the name {v}: too many for a resemblance to mean anything.",
  'cd.m.h': "On this card",
  'cd.m.value': "Identifier",
  'cd.m.why': "Why it is there",
  'cd.m.act': "Decision",
  'cd.m.anchor': "Starting point of the card",
  'cd.how.same': "Identical",
  'cd.how.declared': "Said by a page",
  'cd.how.reader': "Your decision",
  'cd.how.name': "Resemblance",
  'cd.w.acct': "the account {v}, on the same service",
  'cd.w.page': "the page {v}, on the same service",
  'cd.w.login': "the login {v}, letter for letter",
  'cd.w.email': "it has the address {v}",
  'cd.w.host': "it has the host {v}",
  'cd.w.tag': "the account {v}",
  'cd.w.bucket': "the bucket {v}",
  'cd.w.siren': "the company number {v}",
  'cd.w.reg': "the company number {v}",
  'cd.w.vendor': "the same account, on the same service",
  'cd.w.dom': "a shared mailbox at {v}",
  'cd.w.gravatar': "this hash is that of {v}",
  'cd.w.data': "the structured data of a page gives it to {n}",
  'cd.w.link': "a link to this address has the name {n}",
  'cd.w.site': "{n} gives {v} as its site, and this is a shared mailbox there",
  'cd.w.reader': "you put it on this card",
  'cd.both': "{n} capture(s) in common",
  'cd.both_none': "no capture in common",
  'cd.also': "also on: ",
  'cd.sep': "Take out",
  'cd.sep_t': "Take {v} out of this card",
  'cd.l.h': "Names that look alike",
  'cd.l.d': "Nothing but the name links these cards. The number of captures that show both helps to judge; it proves nothing.",
  'cd.l.card': "Other card",
  'cd.l.how': "What looks alike",
  'cd.l.both': "Captures with both",
  'cd.l.full': "the same letters: {v}",
  'cd.l.initial': "an initial and the name: {v}",
  'cd.l.others': "it could also be {v}",
  'cd.unite': "Merge",
  'cd.unite_t': "Merge {a} and {b} into one card",
  'cd.not': "Keep separate",
  'cd.not_t': "Keep {a} and {b} on separate cards",
  'cd.r.h': "Linked cards",
  'cd.r.d': "Linked, but distinct: each keeps its own card.",
  'cd.r.how': "Link",
  'cd.r.org': "the structured data of a page names {v} as the employer",
  'cd.r.several': "the pages give {v} to several names",
  'cd.r.mailbox': "the pages give it {v}, which is not a person's own",
  'cd.r.site': "several organisations give {v} as their site",
  'cd.r.at': "an address at {v}",
  'cd.r.other': "{v} is common to both, which bear two names",
  'cd.a.h': "Kept apart by you",
  'cd.a.undo': "Undo",
  'cd.a.undo_t': "Let {v} be on this card again",
  'cd.p.h': "Pages",
  'cd.p.d': "The pages that show at least one of its findings. The dates open the captures on web.archive.org.",
  'cd.p.page': "Page",
  'cd.p.old': "This scan is from before WayTrace kept the captures of each finding: only one page is known for each.",
  'cd.u.h': "Merge with another card",
  'cd.u.l': "Its name or one of its identifiers",
  'cd.u.none': "No other card has these words.",
  'cd.where': "Kept in this browser only, in the case file of this domain. Nothing is sent, and a shared link does not carry it.",
  'cd.said.unite': "{a} and {b} are on one card",
  'cd.said.apart': "{a} and {b} are kept apart",
  'cd.said.undo': "Decision undone",
  'cd.fd': "Its card",
  'cd.fd_on': "On the cards",
  'note.named': "Name on its links",
  'note.declared': "Said by its structured data",
  'ph.added': "{n} line(s) added",
  'ph.added_too': "{n} added",
  'ph.also': "Also show {n} page(s) where only dates, counters or the order differ",
  'ph.aside.counters': "{n} line(s) with another count",
  'ph.aside.dates': "{n} line(s) with another date",
  'ph.aside.elsewhere': "{n} line(s) that moved",
  'ph.aside.order': "the same lines in another order",
  'ph.aside.past_end': "{n} line(s) past the end of a text that was cut",
  'ph.back': "Every page that changed",
  'ph.c.added': "Added",
  'ph.c.added_t': "Lines added in that change",
  'ph.c.captures': "Captures",
  'ph.c.captures_t': "Captures of the page that could be compared",
  'ph.c.changes': "Changes",
  'ph.c.changes_t': "How many times the text changed from one capture to the next",
  'ph.c.page': "Page",
  'ph.c.removed': "Removed",
  'ph.c.removed_t': "Lines removed in that change",
  'ph.c.shared': "On many pages",
  'ph.c.shared_t': "Lines of that change that many pages carry, such as a menu or a footer: counted apart",
  'ph.c.values': "Findings gone",
  'ph.c.values_t': "Findings the page showed before that change and no longer after",
  'ph.c.when': "Largest change",
  'ph.c.when_t': "The two captures between which the text changed most",
  'ph.caps.d': "Oldest first, each compared with the one before it. A date opens the capture on web.archive.org.",
  'ph.caps.h': "Captures read",
  'ph.d.aside': "Not counted as changes, shown on a plain background: {l}.",
  'ph.d.cut': "The text kept of one of these captures stops before the end of the page. What comes after is not said to be removed or added.",
  'ph.d.fold': "{n} unchanged line(s)",
  'ph.d.from': "From",
  'ph.d.lines': "The two texts, line by line",
  'ph.d.next': "Next change",
  'ph.d.next_s': "Next",
  'ph.d.no_text': "Capture of {d}: {w}.",
  'ph.d.nothing': "Nothing can be said of what was removed or added.",
  'ph.d.open': "Open the capture",
  'ph.d.place': "Change {i} of {n}",
  'ph.d.places': "{n} place(s)",
  'ph.d.prev': "Previous change",
  'ph.d.prev_s': "Previous",
  'ph.d.same': "The same text",
  'ph.d.to': "to",
  'ph.desc': "The text of each page, compared from one capture this scan read to the next. A line is not counted when it only moved, or when only its date or its counter differs: the comparison still shows it, and says why.",
  'ph.err': "The comparison could not be read. Reload the page to try again.",
  'ph.f.gone': "The address has answered {s} since {d}.",
  'ph.f.last': "Last capture listed with a 200 answer: {d}.",
  'ph.f.of': "This scan read {n} of the {m} captures the archive lists for this page.",
  'ph.f.read': "This scan read {n} capture(s) of this page.",
  'ph.f.redirect': "The address has answered with a redirection since {d}.",
  'ph.fd.change': "What changed when it was removed",
  'ph.fd.history': "What changed on it, capture by capture",
  'ph.fd.page': "Its page",
  'ph.h': "Pages whose text changed",
  'ph.host': "Read at {h}, the other at {g}",
  'ph.k.date': "Capture",
  'ph.k.text': "Text",
  'ph.k.values': "Findings",
  'ph.l.counters': "count only",
  'ph.l.dates': "date only",
  'ph.l.elsewhere': "moved",
  'ph.l.past_end': "past what was kept",
  'ph.loading': "Comparing the captures…",
  'ph.none.changed': "No page changed between the captures this scan read.",
  'ph.none.no_text': "This scan kept no text of its pages: there is nothing to compare.",
  'ph.none.not_completed': "The pages can be compared once the scan is finished.",
  'ph.none.page': "This scan read no capture of this page.",
  'ph.none.period': "No page changed over these years.",
  'ph.old': "This scan was made before WayTrace kept the lines of a page. Its texts are compared sentence by sentence.",
  'ph.open': "Opens this capture on web.archive.org",
  // The sample report, the hints of a report.
  'demo.note': "Sample report. The company, the people, the keys and the captures are invented, and no archive was asked for anything.",
  'demo.source': "WayTrace sample report",
  'demo.tag': "[INVENTED DATA]",
  'demo.out': "The values of this report are invented: a search finds nothing, or somebody else.",
  'demo.fav.open': "Open the date of this icon in the sample",
  'demo.fav.notkept': "The sample keeps no copy of this icon",
  'demo.ph.open': "Opens the text the sample keeps of this capture",
  'demo.ph.caps.d': "Oldest first, each compared with the one before it. A date opens the text the sample keeps of the capture.",
  'home.try.say': "A fictitious company, twenty years of invented pages. Nothing to scan, no account.",
  'hint.states': "What these states mean",
  'hint.try': "Searches on this report",
  'hint.q.gone': "leaks that were taken off their page",
  'hint.q.id': "everything that carries the same identifier",
  'hint.q.host': "what was seen on {v}",
  'hint.q.year': "leaks that appeared in {v}",
  'hint.without': "Without {f}:",
  'hint.text': "The filter over the findings searches what was extracted. This one reads the whole text of the pages: a name, a project, a sentence, anything no category lists.",
  'hint.text_n': "{n} page(s) can be searched.",
  'hint.case': "Sort the findings as you read them, with a note if you wish. It stays in this browser, and the exports can carry it.",
  'hint.case_keys': "Keys: v, r, x, and c for the note.",
  'ph.others': "and {n} more",
  'ph.partial': "The comparison took too long and was stopped: what is below is incomplete.",
  'ph.passed': "{n} capture(s) in between, not comparable",
  'ph.removed': "{n} line(s) removed",
  'ph.rest': "Not listed: {l}.",
  'ph.rest.captures': "{n} capture(s) without a text to compare, passed over.",
  'ph.rest.never': "{n} without a text to compare",
  'ph.rest.not_compared': "{n} not compared for lack of time",
  'ph.rest.once': "{n} page(s) read only once",
  'ph.rest.same': "{n} page(s) with the same text every time",
  'ph.run.challenge': "{n} bot-check screen(s) in place of the page",
  'ph.run.file': "{n} capture(s) of a script or a sitemap, whose text is not kept",
  'ph.run.empty': "{n} capture(s) without visible text",
  'ph.run.hide': "Hide",
  'ph.run.limit': "{n} capture(s) whose text was not kept, past the limit of pages",
  'ph.run.not_recorded': "{n} capture(s) whose text was not kept",
  'ph.run.other_archive': "{n} capture(s) of Common Crawl, whose text is not kept",
  'ph.run.outage': "{n} outage page(s) in place of the page",
  'ph.run.same': "{n} capture(s) with the same text",
  'ph.run.shell': "{n} empty application page(s)",
  'ph.run.show': "Show the dates",
  'ph.sort.added': "Most lines added",
  'ph.sort.captures': "Most captures",
  'ph.sort.changes': "Most changes",
  'ph.sort.most': "Largest change",
  'ph.sort.page': "Address",
  'ph.sort.removed': "Most lines removed",
  'ph.sort.values': "Most findings gone",
  'ph.sort.when': "Latest change",
  'ph.sr.added': "Added:",
  'ph.sr.removed': "Removed:",
  'ph.t.aside': "Not counted as a change",
  'ph.t.first': "First capture read",
  // A scan kept in one file (scanarchive.js).
  'arc.name': "WayTrace archive",
  'arc.name_d': "The whole scan, to keep it or open it in another WayTrace",
  'arc.save_h': "Save the whole scan",
  'arc.save_p': "One file with the findings, the captures, the addresses, the text of the pages and the icons. Opened in a WayTrace, this one or another, it gives this report back with every view, and asks archive.org for nothing.",
  'arc.save_clear': "The file is not encrypted. The secrets and the personal data this scan found are in it as they were read, and so is the text of the pages. Give it only to people who may read them.",
  'arc.case': "Add my case file ({n})",
  'arc.case_d': "Your states, your notes and what you decided of the cards on this domain, those of its other scans included. Anyone who has the file can read them. They are added in this browser and not sent to the server.",
  'arc.saved': "The file is saved.",
  'arc.saved_case': "The file is saved, with your case file.",
  'arc.sum': "SHA-256 checksum, to pass on by another channel. It also appears in the details of the imported scan:",
  'arc.import': "Open a file",
  'arc.open_h': "Open a saved scan",
  'arc.open_p': "A .waytrace file, saved by this instance or another. It is sent to this server, which checks it and stores it as a new scan, kept as long as the others. Archive.org is asked for nothing.",
  'arc.open_trust': "Nothing proves the content of such a file: its author could have put anything in it. The report will show that it was imported.",
  'arc.file': "File",
  'arc.open': "Open",
  'arc.take': "Add its case file to mine ({n})",
  'arc.take_d': "States, notes and decisions about the cards. They stay in this browser and are not sent to the server. Yours are not replaced.",
  'arc.lost': "This file also carries a case file, which could not be read. The scan can still be opened.",
  'arc.case_added': "{n} addition(s) to your case file",
  'arc.checking': "Checking the file…",
  'arc.unread': "This browser could not read the file.",
  'arc.failed': "The server did not answer. Nothing was imported.",
  'arc.at': "In the file: {w}",
  'arc.imported': "Imported",
  'arc.imported_l': "imported",
  'arc.n.from': "Imported on {d} from a file that says it was written by WayTrace {v} on {e}. Nothing proves its content, findings included.",
  'arc.n.again': "The scan it was written from was itself imported.",
  'arc.n.left': "{n} value(s) of the scan could not be written in the file.",
  'arc.n.off': "Left out, because this instance does not collect these personal data: {c}.",
  'arc.n.sum': "Checksum of the file",
  'ce.imported': "Read from a file imported on {d}, not from the archive: nothing proves what it says. Checksum of the file: {s}",
  'api.not_archivable': "This scan cannot be saved as an archive.",
  'api.import_busy': "Another file is being opened on this server. Try again in a moment.",
  'api.upload_timeout': "The file took too long to arrive. Nothing was imported.",
  'api.not_allowed': "Sign in to open a saved scan.",
  'api.not_an_archive': "This is not a WayTrace archive. The files that open here end in .waytrace; a JSON or HTML export does not.",
  'api.older_format': "This archive has an old format this version no longer reads.",
  'api.newer_format': "This archive was written by a newer version of WayTrace. Update this instance to open it.",
  'api.damaged': "This archive is damaged or cut short. Ask for it again. Nothing was imported.",
  'api.too_large': "This file is larger than this instance accepts.",
  'api.unknown_category': "This archive holds a category of findings this version does not know: it was written by another version of WayTrace. Nothing was imported.",
  'api.invalid': "This archive contains data that no scan produces. Nothing was imported.",
  'ph.tab': "Page changes",
  'ph.u': "versions",
  'ph.u_t': "What changed on this page, capture by capture",
  'ph.v.before': "seen before",
  'ph.v.came': "Findings that appeared",
  'ph.v.gone': "Findings the page no longer shows",
  'ph.v.later': "seen again later",
  'ph.v.none': "No finding came or went with this change.",
  'ph.v.unknown': "This scan did not record which captures show each finding.",
  'ph.values': "{a} gone, {b} new",
  'ph.why.challenge': "a bot-check screen, not the page",
  'ph.why.empty': "no visible text",
  'ph.why.limit': "text not kept, past the limit of pages",
  'ph.why.not_recorded': "text not kept",
  'ph.why.other_archive': "text not kept, read from Common Crawl",
  'ph.why.outage': "an outage page, not the page",
  'ph.why.shell': "an empty application page",
  'urls.tab': "URLs",
  'urls.h': "Addresses",
  'urls.desc': "Every address of the domain the capture index lists, with what the server answered over time.",
  'urls.addresses': "addresses",
  'urls.sensitive': "Sensitive names",
  'urls.downloaded': "Read by this scan",
  'urls.downloaded_t': "Addresses whose page this scan downloaded and read",
  'urls.sampling.h': "Removals cannot be seen in this inventory",
  'urls.sampling.p': "The index could only give one capture per address, so no later answer shows an address went away.",
  'urls.dropped': "{n} addresses left out past the ceiling; {k} kept, the most telling first.",
  'urls.cached': "Built from a copy of the index kept {a} ago: captures made since are not in it.",
  'urls.filters': "Filters of the inventory",
  'urls.q': "part of an address…",
  'urls.status': "Answer",
  'urls.any': "any code",
  'urls.sort.first_seen': "First capture, oldest",
  'urls.sort.r_first_seen': "First capture, newest",
  'urls.sort.last_seen': "Last capture, oldest",
  'urls.sort.r_last_seen': "Last capture, newest",
  'urls.sort.r_captures': "Most captured",
  'urls.sort.address': "Address",
  'urls.col.addr': "Address",
  'urls.col.answers': "Answers over time",
  'urls.col.caps': "Captures",
  'urls.proof': "Proof",
  'urls.proof.ok': "Last captured answering 200:",
  'urls.proof.gone': "Then captured answering {s}:",
  'urls.proof.redirect': "Then captured redirecting from this very address:",
  'urls.proof.open': "Open the capture",
  'urls.read': "read",
  'urls.read_t': "Downloaded and read by this scan, last on {d}",
  'urls.sens_t': "The name of the path matches this rule; nothing was downloaded for it. A sensitive name served as a page is most often an error page.",
  'urls.st.removed': "Removed",
  'urls.st.removed_t': "Answered 200, then captured again answering 404 or 410.",
  'urls.st.redirect': "Redirected",
  'urls.st.redirect_t': "Answered 200, then captured again redirecting from this very address.",
  'urls.st.live': "Answers",
  'urls.st.live_t': "Last answered 200 within the twelve months that end with the latest capture of the domain.",
  'urls.st.quiet': "Not captured since {d}",
  'urls.st.quiet_s': "Not captured lately",
  'urls.all': "All addresses",
  'urls.col.kind': "Type",
  'urls.first_t': "Open the first capture",
  'urls.last_t': "Open the last capture",
  'urls.key.redir': "redirect",
  'urls.key.err': "error",
  'urls.y.h': "Captures per year",
  'urls.y.how': "Click a year, or drag over several, to list the addresses captured then.",
  'urls.y.tap': "Tap a year to list the addresses captured then.",
  'urls.y.say': "{y}: {n} captures",
  'urls.y.n': "{n} captures",
  'urls.y.gone': "{n} addresses removed",
  'urls.y.gone1': "1 address removed",
  'urls.y.quiet1': "1 answered 200 for the last time",
  'urls.st.quiet_t': "The last answer 200 is older than a year before the latest capture of the domain. The archive does not say it went away.",
  'urls.st.never': "Never answered 200",
  'urls.st.never_t': "Every capture of this address answered something else than 200.",
  'urls.s.removed': "Removed",
  'urls.s.live': "Still answer",
  'urls.s.gone_quiet': "Not captured lately",
  'urls.s.never_ok': "Never 200",
  'urls.k.page': "Page",
  'urls.k.document': "Document",
  'urls.k.archive': "Archive",
  'urls.k.script': "Script",
  'urls.k.stylesheet': "Style sheet",
  'urls.k.image': "Image",
  'urls.k.data': "Data",
  'urls.k.other': "Other",
  'urls.sens.vcs': "version control",
  'urls.sens.env': "environment file",
  'urls.sens.key_material': "key material",
  'urls.sens.db_dump': "database dump",
  'urls.sens.backup_archive': "backup archive",
  'urls.sens.config_backup': "config backup",
  'urls.sens.backup_file': "backup file",
  'urls.sens.config_file': "config file",
  'urls.sens.logs': "logs",
  'urls.sens.export': "export",
  'urls.sens.info_page': "info page",
  'urls.sens.info_pages': "info page",
  'urls.sens.admin_tools': "admin tool",
  'urls.sens.os_artifacts': "OS artifact",
  'urls.sens.editor_artifacts': "editor copy",
  'urls.sens.manifests': "package list",
  'urls.sens.version_files': "version file",
  'urls.sens.os_artifact': "OS artifact",
  'urls.y.quiet': "{n} answered 200 for the last time",
  'urls.loading': "Reading the inventory…",
  'urls.nomatch': "No address matches these filters.",
  'urls.count': "{n} of {m} shown",
  'urls.more': "Show more addresses",
  'urls.err': "The inventory could not be read.",
  'urls.err.filter': "The server refused these filters.",
  'urls.none': "No URL inventory for this scan",
  'urls.none.disabled': "This instance keeps no inventory (URL_INVENTORY_MAX is 0).",
  'urls.none.no_index': "Scan run on a list of captures; the server no longer holds an index of the domain.",
  'urls.none.old_index': "The cached index dates from before inventories. A new scan of the domain builds one.",
  'urls.none.error': "The inventory could not be built for this scan.",
  'urls.none.not_completed': "The inventory comes with the finished scan.",
  'urls.none.not_recorded': "This scan dates from before URL inventories.",
  'urls.exp.csv': "URLs (CSV)",
  'urls.exp.csv_d': "The inventory, one address per row",
  'urls.exp.txt': "URLs (text)",
  'urls.exp.txt_d': "One archived URL per line, for another tool",
  'urls.exp.filtered': "with the filters in force",
  'cmp.with': "Compare",
  'cmp.pick': "Other scans of this domain",
  'cmp.title': "Comparison of two scans",
  'cmp.loading': "Comparing the two scans…",
  'cmp.before': "Earlier scan",
  'cmp.after': "Later scan",
  'cmp.pages': "Pages read",
  'cmp.scan': "Scan",
  'cmp.date': "Run on",
  'cmp.addr': "Addresses read",
  'cmp.alone': "By this scan only",
  'cmp.every': "All categories",
  'cmp.sort': "Sort by: {k}",
  'cmp.col.diff': "Difference",
  'cmp.col.seen': "Seen",
  'cmp.col.why': "What is known",
  'cmp.one.appeared': "Appeared",
  'cmp.one.disappeared': "Absent",
  'cmp.one.changed': "Changed",
  'cmp.silent': "Show {n} values whose page only one scan read: their absence says nothing.",
  'cmp.silent_x': "Show {n} values that a difference between two versions of WayTrace may explain, and not the site.",
  'cmp.silent_u': "Show {n} addresses only one index lists: their absence says nothing.",
  'cmp.span': "Period of the pages",
  'cmp.index_last': "Latest capture",
  'cmp.noreads': "This scan dates from before the pages each scan read were recorded: absences cannot be told apart.",
  'cmp.cov.unknown': "Which pages each scan read is not known for these two scans.",
  'cmp.note': "The two scans may not have read the same pages, and the later one may see captures made since. A value missing from one of them is never called deleted: its line says what is known of it.",
  'cmp.older.before': "The earlier scan was made with an older version of WayTrace, which dated and counted values differently. A value is called changed only when a capture that scan could not yet see says so. Some values may appear only because the newer version recognises them.",
  'cmp.extractor': "These two scans were made by two versions of WayTrace that do not recognise the same values. A value only one of them has, on a page both read, may come from that and not from the site: these are folded at the end of each list. A value is called changed only when a capture the earlier scan could not yet see says so.",
  'cmp.older.after': "The later scan was made with an older version of WayTrace, which dated and counted values differently. A value is called changed only when a capture the earlier scan could not yet see says so. Some values may be absent only because the older version does not recognise them.",
  'cmp.appeared': "Appeared",
  'cmp.disappeared': "Absent",
  'cmp.changed': "Changed",
  'cmp.unchanged': "Unchanged",
  'cmp.same': "No finding differs between the two scans.",
  'cmp.same_in': "No finding differs in the categories both scans searched.",
  'cmp.nocommon': "The two scans searched no category in common.",
  'cmp.ns.h': "Categories not searched",
  'cmp.ns.note': "Their values are neither compared nor counted above.",
  'cmp.ns.before': "By the earlier scan",
  'cmp.ns.after': "By the later scan",
  'cmp.ns.both': "By either scan",
  'cmp.truncated': "This list is cut at the limit.",
  'cmp.others': "Show {n} more",
  'cmp.all': "Show up to 1,000",
  'cmp.abs.newer_than_scan': "newer than the earlier scan",
  'cmp.abs.newer_than_scan_t': "First seen after the latest capture the earlier scan could see: it could not have found it.",
  'cmp.abs.not_reread': "page not read again",
  'cmp.abs.not_reread_t': "The other scan did not read the page this value was found on. Its absence says nothing.",
  'cmp.abs.reread_before': "page read, older captures only",
  'cmp.abs.reread_before_t': "The other scan read that page, but only at captures older than this value's sightings.",
  'cmp.abs.reread_after': "page read again without the value",
  'cmp.abs.reread_after_t': "The other scan read that page at a capture as late as this value's last sighting, or later, and did not find it there.",
  'cmp.abs.maybe_not_searched': "perhaps not searched",
  'cmp.abs.maybe_not_searched_t': "The other scan found nothing in this category and did not record whether it searched it, or it did not search another category that also fills this one.",
  'cmp.abs.other_extractor': "other version of WayTrace",
  'cmp.abs.other_extractor_t': "The other scan read that page with another version of WayTrace, which may not recognise this value, or no longer take it for one. It is no proof of a change on the site.",
  'cmp.abs.unknown': "cannot tell",
  'cmp.abs.unknown_t': "No source page, or a scan from before the pages read were recorded.",
  'cmp.abs.not_listed': "not listed by the other index",
  'cmp.abs.not_listed_t': "The other scan's index does not list this address: most often outside its window or past its ceiling. The archive seldom deletes captures.",
  'cmp.f.first_seen': "first seen",
  'cmp.f.last_seen': "last seen",
  'cmp.f.occurrences': "captures",
  'cmp.f.met': "occurrences",
  'cmp.f.presence': "presence",
  'cmp.f.state': "state",
  'cmp.f.captures': "captures",
  'cmp.f.last_ok': "last 200",
  'cmp.urls.none.before': "The earlier scan has no URL inventory.",
  'cmp.urls.none.after': "The later scan has no URL inventory.",
  'cmp.urls.none.both': "Neither scan has a URL inventory.",
  'cmp.err.h': "These two scans cannot be compared",
  'cmp.err.same_scan': "A scan compared with itself shows no change.",
  'cmp.err.different_domains': "Only two scans of the same domain can be compared.",
  'cmp.err.not_completed': "Only finished scans can be compared.",
  'cmp.err.not_found': "One of the two scans does not exist, or no longer exists.",
  'cmp.err.expired': "One of the two scans has expired.",
  'cmp.err.error': "The comparison could not be read.",
  'cmp.back': "Back to the report",
  // Common Crawl, a second archive.
  'cc.src.h': "Archive",
  'cc.src.wayback': "Wayback Machine",
  'cc.src.commoncrawl': "Common Crawl",
  'cc.src.both': "Both",
  'cc.srcs.h': "What each archive holds",
  'cc.f.pages': "Pages",
  'cc.f.paths': "Addresses",
  'cc.f.span': "Period",
  'cc.crawls': "{n} crawls read",
  'cc.crawl': "Crawl",
  'cc.read': "Index pages read",
  'cc.read_v': "{a} of {b}",
  'cc.usable': "Usable captures",
  'cc.partial': "Part of Common Crawl's index was left unread ({r}). The scan reads the rest.",
  'cc.stopped.cc_deadline': "time allowed for the reading",
  'cc.stopped.cc_budget': "request budget of the scan",
  'cc.stopped.commoncrawl_paused': "Common Crawl asked for a pause",
  'cc.stopped.blocked': "Common Crawl refused this server",
  'cc.mode.p': "With another archive than the Wayback Machine, the server picks the captures itself: every distinct one up to the ceiling of this instance for the Wayback Machine, and up to a lower number of its own for Common Crawl. The depths do not apply; words left out and categories still do.",
  'cc.sum.p': "Up to {n} archived pages to choose from; the server picks them.",
  'cc.by_archive': "Seen by each archive",
  'cc.caps1': "1 capture",
  'cc.caps': "{n} captures",
  'cc.record': "Common Crawl record",
  'cc.record.open': "Open the Common Crawl record (an index lookup: Common Crawl has no page replay)",
  'cc.d.read': "Archives read",
  'cc.d.pages': "Common Crawl pages read",
  'cc.d.failed': "Common Crawl pages not read",
  'cc.d.dups': "Common Crawl captures left out as already in the Wayback selection",
  'cc.d.requests': "Requests to Common Crawl",
  'cc.d.budget': "Request budget",
  'cc.d.nobudget': "none",
  'cc.d.spent': "reached",
  'cc.d.partial': "Common Crawl's index read in part",
  'cc.failed': "{a} could not be read ({why}); the report comes from the other archive.",
  'cc.search': "The text search does not cover the Common Crawl pages of this scan.",
  'cc.run.paused_h': "Common Crawl asked for a pause",
  'cc.run.paused': "This scan waits about {d}, then goes on by itself.",
  'cc.run.paused0': "This scan waits, then goes on by itself.",
  'cc.run.slow_h': "Common Crawl answers slowly",
  'cc.run.slow': "This scan takes longer.",
  'api.commoncrawl_disabled': "Common Crawl is switched off on this instance: a scan reads the Wayback Machine.",
  'api.selection_unsupported': "A list of chosen captures only works with the Wayback Machine.",
  'err.commoncrawl_paused': "Common Crawl asked this server to slow down and its requests were paused. Try again a little later.",
  'err.commoncrawl_blocked': "Common Crawl refused this server's connections.",
  'err.commoncrawl_unreachable': "Common Crawl's index answered with an error, or not in time.",
  'err.commoncrawl_disabled': "This scan asked for Common Crawl, which was switched off on this instance before it ran.",
  'legal.p7cc': "When this instance offers Common Crawl, a scan can also read the pages its public crawls stored: WayTrace reads Common Crawl's index and the stored records, and still sends no request to the site being analysed. Common Crawl then sees the domain and the address of this server. That data is subject to <a href=\"https://commoncrawl.org/terms-of-use\" target=\"_blank\" rel=\"noopener\">Common Crawl's terms of use</a>.",
  // Words of highlight titles written from their params.
  'hl.ch.appeared': "appeared",
  'hl.ch.removed_between': "{t} removed between {month} and {by}",
  'hl.ch.seen_until': "{t} seen until {month}",
  // The report on screen.
  'rp.cat.unsearched': "This scan did not search this category.",
  'rp.cat.none_read': "Nothing found in this category on the pages read.",
  'rp.cat.none': "Nothing found in this category.",
  'rp.empty.cats': "WayTrace searched {c} categories across {n} archived page(s) and found nothing to extract.",
  'rp.empty.cat1': "WayTrace searched one category across {n} archived page(s) and found nothing to extract.",
  'rp.empty.any': "WayTrace found nothing to extract across {n} archived page(s).",
  'rp.empty_cats': "empty categories",
  'rp.empty_cat1': "empty category",
  'rp.empty_cat1_s': "empty category (searched)",
  'rp.unread.blocked': "{n} of the {m} chosen pages were not read: archive.org was refusing requests.",
  'rp.unread.blocked1': "{n} of the {m} chosen pages was not read: archive.org was refusing requests.",
  'rp.unread.cut': "{n} of the {m} chosen pages were not read: archive.org kept cutting the connection.",
  'rp.unread.cut1': "{n} of the {m} chosen pages was not read: archive.org kept cutting the connection.",
  'rp.index_partial': "The index of this domain was read only in part: addresses and subdomains may be missing.",
  // A first capture read is not an appearance: "Appeared" only where it is proved.
  'rp.tl.firsts': "First seen",
  'pres.say.live_elsewhere': "Still on one of its pages on {d}, the last capture of that page listed with a 200 answer.",
  'rp.col.occs': "Occurrences",
  'rp.index_only': "seen in the index",
  'rp.index_only.say': "Seen in the capture index only: no page read shows it, and nothing says what became of it.",
  'pres.say.unread_elsewhere': "Seen elsewhere until {l}, missing from one of its pages on {d}, when that page was last read. {n} later capture(s) not read.",
  // Exports, the case file, the cards and the links out of the report.
  'pv.l.name_state': "the name searched; a service of the French State",
  'pv.l.place_state': "the place searched; a service of the French State",
  'ce.seen_mo': "First seen in {a}, last seen in {b}",
  'ce.seen_m1o': "Seen in {a}",
  'cf.lost': "{n} decision(s) on values this scan does not have",
  'cf.full': "Not kept: this browser keeps at most {e} decisions and {l} links between cards for a domain.",
  'cf.damaged': "What this browser had stored for this domain could not be read. A copy of it is set aside before anything new is written.",
  'ce.read_files_c': "Besides them, {n} capture(s) of files of the site: scripts, robots.txt, sitemaps",
  'ce.read_same_n': "{n} capture(s) were not downloaded: the index gives them the same content as one that was",
  'ce.read_same_n1': "{n} capture was not downloaded: the index gives it the same content as one that was",
  // The way to a first report: home, scope, a running scan, the history.
  'scan.older_reading': "Already scanned, with an earlier version of WayTrace. Scan more reads it again with this one.",
  'poll.missed': "The server does not answer. This page tries again every 3 seconds.",
  // 3.3, lot 1: between which two captures a value appeared.
  'fd.first.absent': "missing on {d}",
  'fd.first.page': "first reading of this page",
  'ce.appeared': "Appeared between {a} (capture without it) and {b} (capture with it)",
  // Lot 2: the proof, the table and whole values, copied.
  'cp.proof': "Copy proof",
  'cp.proof.short': "Proof",
  'cp.proofs': "Copy proofs",
  'cp.proofs.short': "Proofs",
  'cp.proof.ok': "Proof copied",
  'cp.proofs.ok': "{n} proofs copied",
  'cp.cat': "Category:",
  'cp.c.first': "First capture:",
  'cp.c.last': "Last capture:",
  'cp.c.only': "Only capture:",
  'cp.c.dated': "Dated capture:",
  'cp.c.state': "Proof of the state:",
  'cp.by': "Recorded by {v} on {d}",
  'cp.by_scan': "Recorded by {v} on {d}, from the scan of {s}",
  'cp.table': "Copy table",
  'cp.table.ok': "Table copied: {n} row(s)",
  'cp.col.capture': "Last capture",
  // Lot 3 (3.3): the owner an identifier names, and the other scan in time.
  'pv.k.gcp_project': "Google project",
  'pv.k.sentry_org': "Sentry organisation",
  'pv.k.slack_team': "Slack workspace",
  'pv.k.telegram_bot': "Telegram bot",
  'xs.rel.both': "at the same time: {a} to {b}",
  'xs.rel.month': "the same month: {a}",
  'xs.rel.after': "here until {a}",
  'xs.rel.before': "here from {a}",
  // Lot 4: the watched terms looked for in the reader's scans (watch.js).
  'tm.mine.go': "Look in my scans",
  'tm.mine.go_d': "Compares the terms of this case with the e-mails, phone numbers, people, companies, accounts and identifiers of your latest scans. These values are brought to this browser; the terms are not sent.",
  'tm.mine.n': "{n} in your scans",
  'tm.mine.n1': "{n} in your scans",
  'tm.mine.none': "Not among the values compared",
  'tm.mine.of': "Compared with the e-mails, phone numbers, people, companies, accounts and identifiers of your {n} scans.",
  'tm.mine.of1': "Compared with the e-mails, phone numbers, people, companies, accounts and identifiers of your scan.",
  'tm.mine.cut': "Compared with the e-mails, phone numbers, people, companies, accounts and identifiers of your {n} latest scans, not of the older ones.",
  'tm.mine.empty': "You have no scan to compare with.",
  'tm.mine.failed': "Your scans could not be read. Check that the server is running, then try again.",
  // 3.3, lot 5: the log by capture, page gone counted under its own name.
  'tl.ev.first': "First reading",
  'tl.ev.n': "Values",
  'tl.ev.cats': "Categories",
  // Lot 6 (3.3): the search of the text of the pages, by address.
  'rp.text.a1': "1 address",
  'rp.text.a': "{n} addresses",
  // Lot 10: the details of a scan count its own requests; the pauses are the server's.
  'rp.d.refusals_server': "Refusals met by the server during this scan",
  'rp.d.pauses_server': "Pauses of all the server's requests during this scan",
  // Lot 11: a scan kept in the queue while archive.org is paused.
  'run.held.h': "Waiting for archive.org",
  'run.held.at': "Resumes at {t} at the earliest ({why})",
  'run.held.alone': "This scan will start on its own.",
  'run.held.asked': "pause asked for by archive.org",
  'run.held.own': "pause decided by WayTrace after failures",
  'run.held.block': "archive.org refuses this server's connections",
  // Lot 7 (3.3): security.txt and ads.txt among the files of the site.
  'sf.security1': "{n} security.txt",
  'sf.securitys': "{n} security.txt",
  'sf.ads1': "{n} ads.txt",
  'sf.adss': "{n} ads.txt",
  'sf.kind.security': "security.txt",
  'sf.kind.ads': "ads.txt",
  'sf.mark.security': "in security.txt",
  'sf.mark.ads': "in ads.txt",
  'sf.unlisted': "The index kept on this server was read before {k} were listed with it. It is not asked again for that: none is read until it is renewed, after six hours.",
  'kw.sitemaps_and_robots.security': "security.txt",
  'kw.sitemaps_and_robots.ads': "ads.txt",
  'kw.pgp_keys.url': "address of the key",
  'kw.pgp_keys.fingerprint': "fingerprint",
  'kw.pgp_keys.keyserver': "keyserver",
  'note.relationship': "Relationship",
  'note.expires': "Expires",
  'note.sellers': "Sellers",
  'note.cited': "Cited",
  // Lot 12: the rail during a filter, the order of the table.
  'rp.rail.unmatched': "{n} without a match",
  'rp.rail.empty1': "empty category (searched)",
  'rp.sort.level': "Tier, then captures",
  'rp.sort.level_cat': "Tier, then category",
  // The order of a list read from ?sort=src, which no column shows.
  'rp.col.src': "Source",
};

const I18N = {
  fr: {
    // 2.4 quality-of-life pass.
    'Seen in {m}': 'Vu en {m}',
    'Not seen in {m}': 'Pas vu en {m}',
    'Removed': 'Retiré',
    'removed': 'retiré',
    'No value removed.': 'Aucune valeur retirée.',
    'Nothing in this tab.': 'Rien dans cet onglet.',
    'pres.live_t': "Dans la dernière capture de sa page listée en réponse 200.",
    'pres.gone_t': "Rien dans ce scan n'établit ce qu'elle est devenue.",
    'pres.removed_t': "Sa page a été relue plus tard sans elle.",
    'feed.more': 'Afficher les {n} événements plus anciens',
    'cut.t': 'Valeur complète : {v}',
    'scope.customise': 'Tout déplier',
    'scope.fold': 'Tout replier',
    'est.range': '{a} à {b} min',
    'est.queue': '{n} scans en attente avant le vôtre.',
    'est.queue1': '1 scan en attente avant le vôtre.',
    'filter.all': '{n} trouvailles pour « {q} »',
    'fd.title': 'Trouvaille',
    'out.mode': 'Afficher les liens sortants',
    'out.links': 'Liens',
    'out.domains': 'Domaines uniques',
    'out.domain_col': 'Domaine',
    'out.n_link': '1 lien',
    'out.n_links': '{n} liens',
    'star.ask': 'Vous aimez WayTrace ? <a href="https://github.com/thomashousset/WayTrace" target="_blank" rel="noopener noreferrer">★ Mettez une étoile sur GitHub</a>',
    'home.hint_touch': 'Touchez <b>Analyser</b> pour choisir les sous-domaines, les dates et la densité avant de lancer.',
    'home.foot.changelog': 'Nouveautés',
    'ver.page_sub': "Les changements de chaque version, de la plus récente à la plus ancienne.",
    'ver.page_h': "Nouveautés",
    'ver.pop': 'Nouveautés',
    'ver.more_n': '{n} autre(s) nouveauté(s)',
    'ver.badge': 'Nouveautés',
    'ver.current': "installée",
    'ver.all': 'Toutes les nouveautés',
    'ver.new_in': 'Nouveautés de la v{v}',
    'wait.p': 'Votre scan démarrera tout seul à la fin du compte à rebours, avec tous les choix de cette page. Gardez cet onglet ouvert.',
    'wait.full_h': "Toutes les places de scan sont prises pour l'instant.",
    'wait.paused_h': "Les requêtes à archive.org sont en pause pour l'instant.",
    'fab.bug_d': 'Un défaut, ou un résultat faux dans un rapport',
    'fab.idea_d': 'Ce qui manque à vos enquêtes',
    'fab.tst_d': 'Racontez ce que WayTrace vous a aidé à trouver',
    'fab.feedback': 'Votre avis',
    'guide.anyway': "L'analyser quand même",
    'guide.mail_h': '{d} est une messagerie.',
    'guide.mail': 'Son archive ne contient aucune boîte e-mail.',
    'guide.social_h': '{d} est un réseau social.',
    'guide.social': 'Son archive ne dit rien sur un compte en particulier.',
    'guide.chat_h': '{d} est une messagerie instantanée.',
    'guide.chat': 'Les conversations ne sont pas archivées.',
    'guide.giant_h': '{d} est un site trop vaste.',
    'guide.giant': "Un scan n'en lirait qu'une infime partie.",
    'guide.host_h': "{d} héberge d'autres sites.",
    'guide.host': "Analysez plutôt l'adresse du site visé, par exemple nom.{d}.",
    'guide.short_h': '{d} est un raccourcisseur de liens.',
    'guide.short': 'Analysez plutôt le site vers lequel le lien redirige.',
    'guide.archive_h': '{d} est une archive.',
    'guide.archive': 'Saisissez directement le domaine recherché.',
    'guide.handle': 'WayTrace analyse un nom de domaine, par exemple example.com.',
    'guide.handle_h': 'On dirait un nom ou un pseudo.',
    'guide.bad_h': "{d} n'est pas un nom de domaine valide.",
    'guide.ip_h': 'Les adresses IP ne sont pas prises en charge.',
    'guide.scan_d': 'Analyser {d} à la place',
    'guide.webmail': 'Pas de site propre à analyser.',
    'guide.email': 'WayTrace analyse un site, pas une boîte mail.',
    'guide.email_h': "C'est une adresse e-mail.",
    'same page': 'même page',
    'export.csv_d': 'Une ligne par trouvaille, pour un tableur',
    'export.json_d': 'Toutes les trouvailles, pour vos outils',
    'export.jsonl_d': 'Une ligne par trouvaille, avec son niveau, pour une chaîne de traitement',
    'export.html_d': "Rapport lisible, s'ouvre hors ligne",
    'Kept until {d}': "Conservé jusqu'au {d}",
    'adm.tab.features': "Idées",
    'adm.features': "Idées proposées",
    'adm.no_features': "aucune idée pour l'instant",
    'adm.load_failed': "Chargement impossible.",
    'adm.confirm_delete_feature': "Supprimer cette idée ?",
    'nav.history': 'Mes scans',
    'nav.settings': 'Réglages',
    // --- 404, export drawer, scope intro (added i18n pass) ---
    'notfound.title': 'Page introuvable',
    'notfound.sub': "Cette page n'existe pas ou a été déplacée.",
    'exp.format': 'Format',
    'Markdown': 'Markdown', 'JSON': 'JSON', 'CSV': 'CSV', 'pages': 'pages',
    // --- messages d'échec de scan, rédigés côté serveur (routers/scan.py) ---
    // La clé est la phrase anglaise exacte que renvoie classify_failure. Si
    // elle change là-bas sans être changée ici, t() renvoie l'anglais, ce qui
    // dégrade sans casser.
    "Archive.org's snapshot index for this domain did not answer within the time we allow. This is not about the size of the site, that index varies in speed from one hour to the next. Try again a little later.":
      "L'index des captures d'archive.org n'a pas répondu à temps pour ce domaine. Réessayez plus tard : la vitesse de cet index varie d'une heure à l'autre, quelle que soit la taille du site.",
    'Archive.org refused the snapshot index request. That is temporary on their side, try again in a few minutes.':
      "Archive.org a refusé la requête vers l'index des captures. C'est temporaire de leur côté : réessayez dans quelques minutes.",
    'Archive.org returned a snapshot index for this domain that we could not read.':
      "Archive.org a renvoyé pour ce domaine un index des captures illisible.",
    'Scanning is paused so this server does not get blocked by archive.org. Try again in a few minutes.':
      'Nos requêtes vers archive.org sont en pause pour éviter un blocage de notre serveur. Réessayez dans quelques minutes.',
    'The scan failed for a reason we have not identified yet. The details are recorded on our side.':
      "Le scan a échoué pour une raison que nous n'avons pas encore identifiée. Le détail est enregistré de notre côté.",
    // Le nombre suit settings.scan_timeout_seconds. S'il change côté serveur,
    // cette clé ne correspond plus et la phrase reste en anglais.
    'The scan passed 60 minutes and was stopped.':
      'Le scan a dépassé 60 minutes et a été arrêté.',
    'distinct addresses': 'adresses distinctes',
    'distinct address': 'adresse distincte',
    'Scan failed': 'Échec du scan',
    'Scan cancelled': 'Scan annulé',
    'Back to homepage': "Retour à l'accueil",
    // --- préflight qui n'a pas pu lire l'index ---
    'We could not read the archive index for this domain.':
      "L'index d'archive.org n'a pas pu être lu pour ce domaine.",
    'Try again later: the speed of that index varies through the day. A scan started now would most likely fail the same way.':
      "Réessayez plus tard : la vitesse de cet index varie au fil de la journée. Un scan lancé maintenant échouerait très probablement de la même façon.",
    'Try reading the index again': "Réessayer de lire l'index",
    'Try again in {n} s': 'Réessayer dans {n} s',
    'Archive.org refuses access to this domain': "Archive.org refuse l'accès à ce domaine",
    'Its archives cannot be read, so there is nothing to scan. Trying again will not change that.':
      "Ses archives ne sont pas consultables, il n'y a donc rien à analyser. Réessayer n'y changera rien.",
    // --- toasts / confirms / errors that were hardcoded in JS ---
    'Copy failed': 'Échec de la copie',
    'Copy failed. URL: ': 'Échec de la copie. URL : ',
    'Scan deleted': 'Scan supprimé',
    'Deleted': 'Supprimé',
    'Secret copied': 'Secret copié',
    'URI copied': 'URI copiée',
    'Type a domain first.': "Saisissez d'abord un domaine.",
    'Error: ': 'Erreur : ',
    'Network error: ': 'Erreur réseau : ',
    'No screenshot': 'Aucune capture',
    'Cancel this scan?': 'Annuler ce scan ?',
    'Delete this scan permanently?': 'Supprimer définitivement ce scan ?',
    'themes.title': 'Thèmes',
    'themes.sub': "Chaque thème a une version sombre et une version claire ; le bouton soleil ou lune de la barre passe de l'une à l'autre. Votre choix reste dans ce navigateur.",
    'themes.custom': 'Palette personnalisée',
    'themes.customsub': "Un fond et un accent pour chaque version ; les surfaces, les bordures et les surlignages en sont tirés.",
    'themes.darkface': "Version sombre",
    'themes.lightface': "Version claire",
    'themes.bg': 'Fond',
    'themes.bg2': 'Fond',
    'themes.accent': 'Accent',
    'themes.accent2': 'Accent',
    'themes.reset': 'Revenir au thème par défaut',
    'config.title': 'Réglages',
    'config.sub': "Ce qui se change pendant que le serveur tourne ; le reste se règle dans .env. Un changement s'enregistre ligne par ligne et s'applique aux scans suivants. Au-delà des valeurs conseillées, archive.org peut bloquer votre adresse IP : la ligne le dit.",
    'config.disabled': "Le panneau de réglages est désactivé sur cette instance.",
    'config.safe': 'Revenir aux valeurs sûres',
    'config.runsetup': 'Relancer la configuration',
    // First-run setup wizard
    'setup.title': 'Configurez votre instance WayTrace',
    'setup.lead': "Quelques choix facultatifs. Tout se modifie plus tard dans les Réglages.",
    'setup.skip': 'Passer pour l\'instant',
    'setup.name.title': 'Nom de l\'instance',
    'setup.name.desc': "Affiché dans la barre de navigation et l'onglet du navigateur. Laissez vide pour garder WayTrace tel quel.",
    'setup.name.ph': 'WayTrace',
    'setup.name.preview': 'Aperçu',
    'setup.theme.title': 'Apparence',
    'setup.theme.desc': "Le thème que verront les nouveaux visiteurs. Chacun a une version claire et une version sombre.",
    'setup.theme.dark': 'Sombre',
    'setup.theme.light': 'Clair',
    'setup.identity.title': 'Identité archive.org',
    'setup.identity.desc': "Chaque requête envoyée à archive.org porte un identifiant propre à cette instance, pour que votre trafic ne soit pas confondu avec celui d'une autre installation. Il ne change jamais.",
    'setup.identity.id': 'ID d\'instance',
    'setup.identity.contact': 'Contact de l\'opérateur (facultatif)',
    'setup.identity.contact.ph': 'vous@example.com',
    'setup.identity.contact.hint': "Fortement recommandé. Sans contact, la seule chose qu'archive.org puisse faire de votre trafic est le bloquer ; avec, ils peuvent d'abord vous demander de ralentir. Cette instance le publie aussi, dans /.well-known/security.txt. Laissez vide pour utiliser l'URL du projet.",
    'setup.identity.ua': 'User-Agent',
    'setup.cats.title': 'Catégories par défaut',
    'setup.cats.desc': "Les catégories que WayTrace extrait par défaut. Toutes sont activées au départ ; vous pouvez aussi les restreindre pour un scan précis.",
    'setup.back': 'Retour',
    'setup.save': 'Enregistrer et démarrer',
    // Category picker (shared)
    'setup.cat.all': 'Tout sélectionner',
    'setup.cat.none': 'Tout désélectionner',
    'setup.grp.sensitive': 'Expositions sensibles',
    'setup.grp.identity': 'Identité et pivots',
    'setup.grp.tech': 'Technique et infrastructure',
    'setup.grp.analytics': 'Analytics et traqueurs',
    'setup.grp.content': 'Contenu et métadonnées',
    'setup.grp.other': 'Autres',
    '{n} of {m}': '{n} sur {m}',
    'generated on first scan': 'généré au premier scan',
    'Could not save your settings.': "Impossible d'enregistrer vos réglages.",
    // Per-scan category control (advanced scan step)
    'scope.cats.title': 'Catégories',
    // Config panel: instance group title + tunable descriptions
    'Instance & identity': 'Instance et identité',
    'Display name for this instance, shown in the header and page title. Empty uses plain WayTrace.': "Nom affiché de cette instance, dans l'en-tête et le titre de la page. Vide : WayTrace.",
    'Optional email or URL sent to archive.org in the User-Agent so they can reach you, and published in /.well-known/security.txt. Empty uses the project URL.': "E-mail ou URL facultatif envoyé à archive.org dans le User-Agent pour qu'ils puissent vous joindre, et publié dans /.well-known/security.txt. Vide : l'URL du projet.",
    'Theme applied on first visit when the browser has no saved choice. Empty uses the default dark theme.': "Thème appliqué à la première visite quand le navigateur n'a pas de choix enregistré. Vide : le thème sombre par défaut.",
    'Extraction categories run by default. Empty runs all of them; a subset makes this instance a focused scanner.': "Catégories d'extraction exécutées par défaut. Vide : toutes ; une partie seulement fait de cette instance un scanner ciblé.",
    'Save': 'Enregistrer',
    'Some changed settings need a restart to take effect.': 'Certains réglages modifiés nécessitent un redémarrage pour prendre effet.',
    'Restart now': 'Redémarrer maintenant',
    'Restarting…': 'Redémarrage…',
    'Restart is taking longer than expected. Reload the page manually.': 'Le redémarrage prend plus de temps que prévu. Rechargez la page manuellement.',
    'Archive.org politeness': "Rythme demandé à archive.org",
    'Snapshot selection': "Pages par scan",
    'Scans & queue': "Scans et file d'attente",
    'Advanced': 'Avancé',
    'reset': "Réinitialiser",
    'restart required': "Demande un redémarrage",
    'days': 'jours',
    'bytes': 'octets',
    'MB': 'Mo',
    "Keep the pages read from archive.org on this server's disk, so that scanning a domain again does not ask for them twice. They can hold secrets and personal data: each one is deleted with the last scan that read it.": "Garder sur le disque de ce serveur les pages lues chez archive.org, pour qu'un nouveau scan du même domaine ne les redemande pas. Elles peuvent contenir des secrets et des données personnelles : chacune est supprimée avec le dernier scan qui l'a lue.",
    "Accept scans from a WayTrace archive, a file written by this instance or another. Its findings cannot be verified: the report says it was imported.": "Accepter les scans d'une archive WayTrace, un fichier écrit par cette instance ou une autre. Ses trouvailles ne peuvent pas être vérifiées : le rapport dit qu'il a été importé.",
    'Most disk space the kept pages may take; past it the oldest are deleted.': "Place maximale des pages gardées sur le disque ; au-delà, les plus anciennes sont supprimées.",
    'Real risk that archive.org blocks your IP.': "Risque réel qu'archive.org bloque votre IP.",
    'Requests per minute to archive.org at the start; WayTrace then adjusts the rate to the answers.': 'Requêtes par minute vers archive.org au départ ; WayTrace ajuste ensuite le débit selon les réponses.',
    'Lowest rate WayTrace may slow down to.': 'Débit le plus bas auquel WayTrace peut ralentir.',
    'Highest rate WayTrace may speed up to.': 'Débit le plus haut auquel WayTrace peut accélérer.',
    'Rate added after a period without refusal.': 'Débit ajouté après une période sans refus.',
    'Time without refusal before the rate goes up.': 'Durée sans refus avant une hausse du débit.',
    'Factor the rate is multiplied by after a refusal.': 'Facteur appliqué au débit après un refus.',
    'Requests that may leave at once, before the rate applies.': "Requêtes qui peuvent partir d'un coup, avant que le débit s'applique.",
    'Simultaneous archive.org connections, all scans combined.': 'Connexions archive.org simultanées, tous scans confondus.',
    'Parallel downloads within a single scan.': "Téléchargements parallèles au sein d'un même scan.",
    'Shortest random wait between two requests.': 'Attente aléatoire la plus courte entre deux requêtes.',
    'Longest random wait between two requests.': 'Attente aléatoire la plus longue entre deux requêtes.',
    'Timeout of a single archive.org request.': "Délai maximal d'une requête archive.org.",
    'Retries after a failed request to the capture index.': "Nouvelles tentatives après l'échec d'une requête à l'index des captures.",
    'Retries on a failed page download.': 'Nouvelles tentatives après un échec de téléchargement.',
    'First pause after archive.org refuses connections.': 'Première pause quand archive.org refuse les connexions.',
    'Longest pause after refusals; the pause grows with each one.': "Pause la plus longue après des refus ; elle s'allonge à chaque refus.",
    'Time without refusal after which the pause is back to its first length.': 'Durée sans refus après laquelle la pause revient à sa première durée.',
    'Most captures a scan reads. 0 removes the cap and scans the domain in full.': 'Nombre maximal de captures lues par scan. 0 retire le plafond et scanne le domaine en entier.',
    'Scans running at the same time; the rest wait in queue.': "Scans exécutés en même temps ; les autres patientent en file.",
    'Hard cap on running plus waiting scans.': 'Plafond dur des scans en cours et en attente.',
    'Longest time a scan may run.': "Durée maximale d'un scan.",
    'Longest time for downloading; past it the scan analyses what it already has. 0 removes the limit.': "Durée maximale du téléchargement ; au-delà, le scan analyse ce qu'il a déjà. 0 retire la limite.",
    'How long finished scans are kept and reused. 0 keeps them forever.': 'Durée de conservation et de réutilisation des scans terminés. 0 les conserve indéfiniment.',
    'Pause between expired-scan cleanup passes.': 'Pause entre deux passes de nettoyage des scans expirés.',
    'Verbosity of the server logs.': 'Verbosité des journaux du serveur.',
    'nav.scan': 'Analyser',
    'Operational': 'Opérationnel',
    'Maintenance': 'Maintenance',
    'Scanning paused': 'Scans en pause',
    'Slower than usual': 'Plus lent que d\'habitude',
    'scan running': 'scan en cours',
    'scans running': 'scans en cours',
    'queued': 'en file',
    'last scan': 'dernier scan',
    'just now': "à l'instant",
    '{n} min ago': 'il y a {n} min',
    '{n}h ago': 'il y a {n} h',
    '{n}d ago': 'il y a {n} j',
    'home.foot.legal': 'Mentions l\u00e9gales',
    'home.foot.source': 'Code source',
    'home.foot.themes': 'Th\u00e8mes',
    'home.sub': "Outil d'OSINT pour chercheurs et professionnels. Révélez ce qu'un domaine a exposé au fil du temps (e-mails, sous-domaines, technos, fuites) depuis les archives de la <a href=\"https://web.archive.org\" target=\"_blank\" rel=\"noopener\">Wayback Machine</a>.",
    'home.scan': 'Analyser',
    'home.hint': 'Appuyez sur <kbd>Entrée</kbd> pour choisir les sous-domaines, les dates et la densité avant de lancer.',
    'Pages analysed from': 'Pages analysées depuis',
    'Extracting & cross-referencing': 'Extraction & recoupement',
    'Extracting & cross-referencing…': 'Extraction & recoupement…',
    'findings so far': 'trouvailles jusqu\'ici',
    // Report 2.0
    'Found': 'Trouvées',
    'Show all': 'Tout afficher',
    'empty categories (searched)': 'catégories vides (cherchées)',
    'Views': 'Vues',
    'tick': 'coche',
    'Loading your scans…': 'Chargement de vos scans…',
    'public': 'public',
    'No findings': 'Aucune trouvaille',
    'Filter by presence': 'Filtrer par présence',
    'All': 'Tout',
    'No value still there.': 'Aucune valeur encore là.',
    'Nothing matches the filter.': 'Rien ne correspond au filtre.',
    'WayTrace searched all {c} categories across {n} archived pages and found nothing to extract.': 'WayTrace a cherché dans les {c} catégories sur {n} pages archivées et n\'a rien trouvé à extraire.',
    'value': 'valeur',
    'seen': 'vu de → à',
    'source': 'source',
    'shown': "à l'écran",
    'Copy column': 'Copier la colonne',
    'values': 'valeurs',
    'Searched across every capture, found nothing in this category.': 'Cherché sur toutes les captures, rien trouvé dans cette catégorie.',
    'Showing first': 'Affiche les',
    'categories': 'catégories',
    'pivots': 'pivots',
    'appeared': 'apparu',
    'disappeared': 'disparu',
    'last capture': 'dernière capture',
    'Favicon over time': 'Favicon dans le temps',
    'Copy': 'Copier',
    'Retry': 'Réessayer',
    'Scan complete': 'Scan terminé',
    'Copied': 'Copié',
    // Legal page
    'scope.terms': "En lan\u00e7ant un scan, vous acceptez les <a href=\"#/legal\">conditions d'utilisation</a>, y compris ce qui est conserv\u00e9 au sujet du scan.",
    'legal.title': "Mentions légales et conditions d'utilisation",
    'legal.updated': "Mise à jour : décembre 2026",
    'legal.note': "WayTrace est un outil de recherche en sources ouvertes (OSINT). Il lit uniquement des pages déjà archivées publiquement par l'<a href=\"https://web.archive.org\" target=\"_blank\" rel=\"noopener\">Internet Archive</a> et n'envoie aucune requête au site analysé. En utilisant WayTrace, vous acceptez les présentes conditions ainsi que les <a href=\"https://archive.org/about/terms.php\" target=\"_blank\" rel=\"noopener\">conditions d'utilisation de l'Internet Archive</a>.",
    'legal.h1': '1. Le service',
    'legal.p1': "WayTrace reconstitue l'historique public d'un domaine à partir des captures conservées par archive.org et en extrait des informations (technologies, adresses, liens, identifiants) avec leurs dates d'apparition. WayTrace est un projet indépendant, sans lien avec l'Internet Archive.",
    'legal.h2': '2. Usages autorisés',
    'legal.p2': 'WayTrace doit être utilisé dans un cadre légal, par exemple pour :',
    'legal.p2.li1': "l'apprentissage et l'enseignement de l'OSINT ;",
    'legal.p2.li2': 'la recherche en sécurité sur vos propres systèmes, ou avec autorisation ;',
    'legal.p2.li3': 'le journalisme et les enquêtes que vous êtes en droit de mener ;',
    'legal.p2.li4': 'la recherche historique ou universitaire sur le web.',
    'legal.h3': '3. Usages interdits',
    'legal.p3': "Il est interdit d'utiliser WayTrace pour :",
    'legal.p3.li1': 'traquer, harceler, menacer ou exposer une personne ;',
    'legal.p3.li2': 'accéder sans autorisation à un système ou contourner une authentification ;',
    'legal.p3.li3': 'enfreindre la réglementation sur la vie privée, la protection des données ou la sécurité informatique ;',
    'legal.p3.li4': 'surveiller ou profiler une personne en violation de ses droits ;',
    'legal.p3.li5': 'toute autre activité illégale.',
    'legal.p3b': "En cas d'abus, l'accès peut être bloqué et les faits signalés aux autorités compétentes.",
    'legal.h4': "4. Responsabilité de l'utilisateur",
    'legal.p4': "Vous choisissez les domaines analysés et l'usage que vous faites des résultats, sous votre seule responsabilité. Vous devez respecter le droit applicable, y compris celui du pays concerné par vos recherches. Si les résultats contiennent des données personnelles, vous êtes responsable de leur traitement ultérieur.",
    'legal.h5': '5. Données personnelles (RGPD)',
    'legal.p5': "Les pages archivées peuvent contenir des données personnelles, comme des noms ou des adresses e-mail. WayTrace ne traite que ce qui était déjà archivé publiquement et n'interroge aucune autre source à ce sujet, mais il réunit, avec leurs dates, des valeurs dispersées sur de nombreuses pages. Ce traitement repose sur l'intérêt légitime (recherche en sécurité et transparence du web). Toute personne dont les données figurent dans un scan peut en demander la suppression à la personne qui exploite cette instance.",
    'legal.h6': "6. Ce qui est envoyé, ce qui est conservé",
    'legal.p6': "Le domaine que vous tapez est envoyé à ce serveur dès que vous cliquez sur Analyser, avant même qu'un scan soit lancé ; les choix du scan aussi. Le serveur demande à l'Internet Archive la liste des captures de ce domaine, puis les pages choisies, ou des fichiers du site (scripts, robots.txt, sitemaps) à leur place si vous le demandez, et quelques icônes. L'Internet Archive voit le domaine, l'adresse de ce serveur et une signature qui nomme WayTrace et cette instance. Elle ne voit votre propre adresse que si WayTrace tourne sur votre connexion, ou quand vous ouvrez vous-même une page archivée.",
    'legal.p6b': "Avec chaque scan, sur ce serveur : le domaine, la date, les choix faits, l'adresse IP d'où il a été demandé, les trouvailles, les adresses du site, le texte des pages lues (600 au plus), leurs icônes, et un index des valeurs qui désignent quelqu'un ou quelque chose (e-mails, téléphones, comptes, numéros d'entreprise), qui sert à retrouver ce que plusieurs scans ont en commun ; un secret n'y figure que par son empreinte. Supprimés à la date d'expiration indiquée sur le rapport, ou tout de suite si vous supprimez le scan. Le lien du rapport cesse alors de fonctionner.",
    'legal.p6k': "Ce qui est conservé, et où :",
    'legal.p6index': "Pour chaque domaine consulté, même sans scan, sur ce serveur : la liste de ses captures, 14 jours au plus, pour ne pas interroger deux fois l'Internet Archive. Supprimer le dernier scan d'un domaine la supprime aussi.",
    'legal.p6log': "Le journal de ce serveur, qui nomme les domaines consultés : aussi longtemps que les scans. Supprimer un scan n'en retire pas les lignes. Les refus et les erreurs de l'Internet Archive sont gardés 90 jours, sans le domaine une fois les scans de cette période supprimés.",
    'legal.p6pages': "Seulement si la personne qui exploite cette instance l'a activé, sur ce serveur : les pages archivées elles-mêmes, entières, pour qu'un nouveau scan ne les redemande pas à l'Internet Archive. Elles disparaissent avec le dernier scan qui les a lues.",
    'legal.p6keep': "La personne qui exploite cette instance décide de la durée de conservation des scans : 14 jours, sauf changement. Ils peuvent être gardés sans limite, et le journal l'est alors aussi.",
    // These labels serve the self-hosted version too: kept outside the server
    // blocks, or its interface goes back to English.
    'menu.myscans': 'Mes scans',
    'Cancelled': 'Annul\u00e9',
    // Why a scan failed. The backend records a short code; the sentence
    // belongs here, with the rest of the user-facing copy.
    'err.archive_paused':
      "Les scans sont en pause pour que ce serveur ne se fasse pas bloquer par archive.org. Réessayez dans quelques minutes.",
    'err.cdx_malformed':
      "Archive.org a renvoyé pour ce domaine un index des captures illisible.",
    'err.cdx_timeout':
      "L'index des captures d'archive.org n'a pas répondu à temps pour ce domaine. Réessayez plus tard : la vitesse de cet index varie d'une heure à l'autre, quelle que soit la taille du site.",
    'err.cdx_error':
      "Archive.org a refusé la requête vers l'index des captures. C'est temporaire de leur côté : réessayez dans quelques minutes.",
    'err.tls_untrusted':
      "Cette machine ne reconnaît pas le certificat reçu pour archive.org : la connexion n'a pas été ouverte. Soit ses certificats racines manquent (réglez SSL_CERT_FILE), soit quelque chose sur le réseau intercepte la connexion.",
    'err.network_unreachable':
      "archive.org n'a pas pu être joint : son nom n'a pas été résolu, ou il n'y a pas de réseau. Vérifiez la connexion réseau et le DNS de la machine où tourne WayTrace.",
    'err.cdx_refused':
      "Archive.org refuse l'accès aux archives de ce domaine. Réessayer n'y changera rien.",
    'err.scan_timeout':
      "Le scan a dépassé la durée maximale autorisée et a été arrêté.",
    'err.unexpected':
      "Le scan a échoué pour une raison que nous n'avons pas encore identifiée. Les détails sont enregistrés de notre côté.",
    'err.restart_loop':
      "Le scan a été interrompu par un redémarrage du serveur plusieurs fois de suite, il n'a donc pas été relancé. Relancez-le.",
    'Try again': 'R\u00e9essayer',
    'archive.org did not answer the index in time': "archive.org n'a pas r\u00e9pondu \u00e0 l'index \u00e0 temps",
    'kb.hint': 'Raccourcis clavier',
    'kb.title': 'Raccourcis clavier',
    'kb.t': "Passer à la chronologie",
    'kb.e': "Ouvrir ou fermer le tiroir d'export",
    'kb.slash': 'Placer le curseur dans la recherche',
    'kb.h': "Aller \u00e0 l'historique des scans",
    'kb.n': 'Nouveau scan (accueil)',
    'kb.esc': 'Fermer tout tiroir ou calque ouvert',
    'kb.help': 'Afficher cette aide',
    'kb.foot': "Les raccourcis sont ignor\u00e9s pendant la saisie dans un champ.",
    'Mode': 'Mode',
    'Language': 'Langue',
    'snapshot': 'capture',
    'selected': 's\u00e9lectionn\u00e9s',
    'Download': 'T\u00e9l\u00e9charger',
    'Report a bug': 'Signaler un bug',
    // Balisage statique : sans data-i18n, rien ne les voyait.
    'Cancel': 'Annuler',
    'Attach screenshot':
      "Joindre une capture",
    'Send report':
      "Envoyer",
    'Screenshot file':
      "Fichier de capture",
    'WayTrace · OSINT recon through the Wayback Machine':
      "WayTrace · reconnaissance OSINT via la Wayback Machine",
    'skip.main': 'Aller au contenu principal',
    'legal.p6browser': "Dans votre navigateur : le thème, la langue, vos choix d'affichage, votre dossier (les statuts et les notes que vous donnez aux trouvailles, les fiches que vous réunissez ou séparez, rangés sous le nom du domaine), vos termes suivis et vos recherches enregistrées. Pour chercher ces termes, votre navigateur reçoit du serveur le texte des pages et compare lui-même. Rien de tout cela n'est envoyé au serveur, y compris quand vous joignez votre dossier à un fichier que vous enregistrez.",
    'legal.p6file': "Si vous ouvrez un scan enregistré dans un fichier, ce que contient le fichier est gardé sur ce serveur comme tout autre scan, et supprimé de même. Un fichier que vous enregistrez vous-même reste où vous le mettez : le supprimer vous revient.",
    'cfg.default': '(par défaut)',
    'cfg.warn': "Agressif pour archive.org.",
    'cfg.nolimit': "Sans limite",
    'cfg.cats': "Choisir les catégories",
    'cfg.col.name': "Réglage",
    'cfg.col.value': "Valeur",
    'cfg.col.rec': "Conseillé",
    'cfg.find': "chercher un réglage…",
    'cfg.none': "Aucun réglage ne correspond à ces mots.",
    'ver.v': "Version",
    'legal.back': "Retour à l'accueil",
    'nav.ph': "Analyser un domaine",
    'nav.find': "Analyser un domaine",
    'nav.close': "Fermer",
    'Offline copy.': 'Copie hors ligne.',
    // Sign-in and account errors: the auth router answers with a sentence,
    // not a code, so these are keyed by the sentence itself.
    'about {n} minutes':
      "environ {n} minutes",
    '{n}s':
      "{n} s",
    // Refusals the API returns, keyed by its machine code.
    'api.per_user_limit':
      "Vous avez déjà un scan en cours. Suivez-le dans Mes scans, un nouveau pourra démarrer dès qu'il sera terminé.",
    'api.no_capture': "Ce scan n'a pas lu cette capture de la page. Celles qu'il a lues sont listées ci-dessous.",
    'api.per_ip_limit':
      "Vous avez déjà le nombre maximum de scans en cours depuis cette connexion.",
    'api.archive_busy_local':
      "Un autre processus WayTrace utilise archive.org sur cette machine, sans doute un scan en ligne de commande. Réessayez quand il aura fini.",
    'api.cross_origin':
      "Cette adresse n'est pas autorisée à modifier cette instance. La personne qui l'exploite doit ajouter l'adresse à ALLOWED_HOSTS (ou à CORS_ORIGINS pour un autre site ou un autre port).",
    'api.service_full':
      "Le service est saturé. Réessayez dans quelques minutes.",
    'api.archive_paused':
      "Les scans sont en pause un moment pour ne pas surcharger archive.org. Réessayez dans un instant.",
    'api.restart_unavailable':
      "Ce serveur a été lancé avec --reload ou --workers et ne peut pas redémarrer de lui-même. Arrêtez-le là où il a été lancé, puis relancez-le.",
    'api.unexpected':
      "La requête n'a pas abouti. Réessayez dans un instant.",
    'category': 'catégorie',
    'scan of': 'scan du',
    'Downloaded {n} findings': '{n} trouvaille(s) téléchargée(s)',
    'This scan was taken on {d} and nothing in this file updates.':
      'Ce scan date du {d}, rien dans ce fichier ne se met à jour.',
    'Nothing in this file updates.': 'Rien dans ce fichier ne se met à jour.',
    'you@email.com': 'vous@email.com',
    'Scan not found': 'Scan introuvable',
    'The URL is incorrect or the scan has already expired.':
      "L'adresse est incorrecte, ou le scan a déjà expiré.",
    'This scan has expired': 'Ce scan a expiré',
    'A finished scan is kept for a limited time, then deleted with everything it contained. If you downloaded the HTML report, you can still open it.':
      "Un scan terminé est conservé un temps limité, puis supprimé avec tout ce qu'il contenait. Si vous avez téléchargé le rapport HTML, vous pouvez toujours l'ouvrir.",
    'Run a new scan': 'Lancer un nouveau scan',
    'Your share link': 'Votre lien de partage',
    'secret key': 'cl\u00e9 secr\u00e8te',
    'public key': 'cl\u00e9 publique',
    'Sort': 'Trier',
    'kept': 'conserv\u00e9s',
    'ms.failed.word': 'en \u00e9chec',
    'next to expire': 'prochain \u00e0 expirer',
    'notfound.note': "Vous cherchiez un rapport ? Les rapports sont conserv\u00e9s un temps limit\u00e9 puis supprim\u00e9s avec tout ce qu'ils contenaient, un ancien lien cesse donc de fonctionner.",
    'too many for one scan': 'trop pour un seul scan',
    'Choose a depth that fits': 'Choisir une profondeur qui tient',
    'expired': 'expir\u00e9',
    'in {n} min': 'dans {n} min',
    'in {n}h': 'dans {n} h',
    'in {n}d': 'dans {n} j',
    'ms.completed': 'Termin\u00e9s',
    'ms.failed': '\u00c9checs',
    'ms.all': 'Tous',
    'Most recent': 'Les plus r\u00e9cents',
    'Most findings': 'Le plus de trouvailles',
    'No scan matches that filter.': 'Aucun scan ne correspond \u00e0 ce filtre.',
    'Today': "Aujourd'hui",
    'Yesterday': 'Hier',
    'Earlier': 'Avant',
    'today': "aujourd'hui",
    'in 1 day': 'dans 1 jour',
    'in {n} days': 'dans {n} jours',
    'ms.findings': 'trouvailles',
    'ms.pages': 'pages',
    'no reason recorded': 'aucune cause enregistr\u00e9e',
    'Re-run': 'Relancer',
    'Link copied': 'Lien copi\u00e9',
    'legal.contents': 'Sommaire',
    'legal.h7': '7. Données sources',
    'legal.p7': "Les captures proviennent de l'Internet Archive. WayTrace ne les héberge pas, n'en garde que ce que liste la section 6, et ne garantit ni leur disponibilité, ni leur exactitude, ni leur exhaustivité : les résultats peuvent être incomplets. L'utilisation de ces données est également soumise aux <a href=\"https://archive.org/about/terms.php\" target=\"_blank\" rel=\"noopener\">conditions d'utilisation de l'Internet Archive</a>. Pour faire retirer une page de l'archive, contactez directement l'Internet Archive.",
    'legal.h8': '8. Licence',
    'legal.p8': "WayTrace est un logiciel libre sous licence MIT. Il peut être installé sur votre propre serveur, où vous réglez le nombre de pages qu'un scan peut lire. Il est fourni « en l'état », sans garantie (voir le fichier LICENSE).",
    'legal.h9': '9. Limitation de responsabilité',
    'legal.p9': "WayTrace est fourni comme outil d'aide à la recherche, « en l'état » et sans garantie. Dans les limites permises par la loi, l'auteur et l'exploitant déclinent toute responsabilité pour les dommages liés à l'utilisation de l'outil ou de ses résultats, ainsi que pour le contenu des pages archivées.",
    // --- Scope / scan journey (static labels) ---
    'filter subdomains…': 'filtrer les sous-domaines…',
    'All / none': 'Tout / rien',
    'Pages': 'Pages',
    'filter pages…': 'filtrer les pages…',
    'Pick exact dates': 'Choisir des dates précises',
    'all archived days': 'tous les jours archivés',
    'Done': 'Terminé',
    'Previous month': "Mois précédent",
    'Next month': "Mois suivant",
    'Mo': 'Lu', 'Tu': 'Ma', 'We': 'Me', 'Th': 'Je', 'Fr': 'Ve', 'Sa': 'Sa', 'Su': 'Di',
    'January': 'Janvier', 'February': 'Février', 'March': 'Mars', 'April': 'Avril',
    'May': 'Mai', 'June': 'Juin', 'July': 'Juillet', 'August': 'Août',
    'September': 'Septembre', 'October': 'Octobre', 'November': 'Novembre', 'December': 'Décembre',
    'snapshots': 'captures', 'est.': 'est.',
    // --- History rows + results meta ---
    'No scans yet.': 'Aucun scan pour le moment.',
    'Run a scan': 'Lancer un scan',
    'Public': 'Public',
    'completed': 'terminé', 'running': 'en cours', 'failed': 'échec',
    'cancelled': 'annulé', 'pending': 'en attente',
    'distinct': 'distincts',
    'Download HTML': 'Télécharger HTML',
    'Scan again': 'Relancer un scan',
    'In queue': 'En file d\'attente',
    'Starting shortly…': 'Démarrage imminent…',
    'Scanning': 'Analyse en cours',
    'Preparing scan…': 'Préparation du scan…',
    // Progress steps, written by the backend and shown verbatim on the one
    // screen people sit and watch.
    'Starting scan...': 'Démarrage du scan…',
    'Fetching snapshots from CDX API...': 'Interrogation de l\'index des captures d\'archive.org…',
    'Selecting diverse snapshots...': 'Sélection de captures variées…',
    'Using selected snapshots...': 'Utilisation des captures choisies…',
    'Scraping {n} archived pages…': 'Récupération de {n} pages archivées…',
    'No HTML snapshots found': 'Aucune capture HTML trouvée',
    'estimating…': 'estimation…',
    'Scraped {done} / {total} archived pages': '{done} / {total} pages archivées récupérées',
    '~{s}s left': '~{s}s restantes',
    '~{m} min left': '~{m} min restantes',
    'Copy link': 'Copier le lien',
    'Private': 'Privé',
    'archived': 'archivés',
    'density': 'densité',
    'more': 'de plus',
    'of': 'sur',
    'pages scraped': 'pages récupérées',
    'snapshots analysed': 'captures analysées',
    'That address rejected our previous emails, so no sign-in link can be sent to it. Write to us to have it restored.':
      "Cette adresse a rejeté nos messages précédents : aucun lien de connexion ne peut plus lui être envoyé. Écrivez-nous pour la rétablir.",
    'Maintenance in progress. Scanning may be unavailable for a short while.': 'Maintenance en cours. Le scan peut être indisponible quelques instants.',
    'The server does not answer. Check your connection; this page tries again every minute.': "Le serveur ne répond pas. Vérifiez votre connexion ; la page réessaie chaque minute.",
    '{n} scans are waiting. A new scan starts in its turn.': '{n} scans en attente. Un nouveau scan démarre à son tour.',
    'This domain is being scanned right now. Attaching you to the live scan.': 'Ce domaine est déjà en cours de scan. Vous rejoignez le scan en direct.',
    'Already scanned recently. Scans are kept {n} days, so the results open instantly. Use Scan again for a fresh scan.': "Déjà scanné récemment. Les scans sont conservés {n} jours, les résultats s'ouvrent donc instantanément. Utilisez « Relancer un scan » pour un nouveau scan.",
    'Already scanned: this is the report kept. Use Scan again for a fresh scan.': "Déjà scanné : voici le rapport conservé. Utilisez « Relancer un scan » pour un nouveau scan.",
    'You already have a scan in flight. Find it in My scans.': 'Vous avez déjà un scan en cours. Retrouvez-le dans Mes scans.',
    'Running': 'En cours',

    'position {n}': 'position {n}',
    'starts in about {eta}': 'démarre dans environ {eta}',
    'Cancel scan': 'Annuler le scan',
    'Search': 'Rechercher',
    'Searching…': 'Recherche…',
    'Search failed.': 'La recherche a échoué.',
    'No pages matched.': 'Aucune page ne correspond.',
    'Search covers {n} of the {m} pages fetched, spread over the whole period.': 'La recherche porte sur {n} des {m} pages téléchargées, réparties sur toute la période.',
    'Search covers only part of the pages of this scan.': 'La recherche ne porte que sur une partie des pages de ce scan.',
    'pivot': 'pivot',
    'Scan this domain again, with other choices': "Scanner de nouveau ce domaine, avec d'autres choix",
    'Something went wrong. Please try again.': 'Une erreur est survenue. Réessayez.',
    'expires': 'expire',
    'Copied ✓': 'Copié ✓',
    'Density': 'Densité',
    'type a word, press Enter, e.g. blog': 'tapez un mot, Entrée, ex. blog',
    'Add': 'Ajouter',
    'Launch scan': 'Lancer le scan',
    'Asking archive.org what it kept of this domain…': 'Archive.org cherche ce qu\'il a gardé de ce domaine…',
    'Delete scan': 'Supprimer le scan',
    'Delete?': 'Supprimer ?', 'Delete': 'Supprimer', 'Keep': 'Conserver', 'took': 'a pris',
    // --- Scope dynamic (density labels/hints) ---
    'Light': 'Léger', 'Fast': 'Rapide', 'Balanced': 'Équilibré', 'Dense': 'Dense', 'Deep': 'Profond', 'Max': 'Max',
    '~2 snapshots/year, quick skim': '~2 captures/an, survol rapide',
    '~6/year, fast overview': '~6/an, aperçu rapide',
    '~12/year, recommended': '~12/an, recommandé',
    '~24/year, thorough': '~24/an, approfondi',
    '~50/year, heavy': '~50/an, lourd',
    'every archived capture in scope': 'toutes les captures archiv\u00e9es du p\u00e9rim\u00e8tre',
    // --- Results + history chrome ---
    'Timeline': 'Chronologie',
    'Export': 'Exporter',
    'Categories': 'Catégories',
    'Activity': 'Activité',
    'Pivots': 'Pivots',
    'Leak': 'Fuite', 'Context': 'Contexte', 'Background': 'Arrière-plan',
    'My scans': 'Mes scans',
    'New scan': 'Nouveau scan',
    'Failed': 'Échec',
    // --- Empty-state banner + fallback (dynamic) ---
    'No archived pages for this domain': "Aucune page archivée pour ce domaine",
    // --- Category labels (English value used as key) ---
    // --- Findings count + generic description ---
    'finding': 'trouvaille', 'findings': 'trouvailles',
    // --- Category descriptions ---
    // --- Finding drawer + tab empty states ---
    'No other findings share this source page.': "Aucune autre trouvaille ne partage cette page source.",
    'No source page recorded for this finding (mined from the archive index, or an older scan).': "Aucune page source enregistrée pour cette trouvaille (tirée de l'index d'archive, ou ancien scan).",
    'Hashes': 'Empreintes',
    'more.shown': '{n} sur {m} affichées',
    'more.next': 'Afficher {n} de plus',
    'more.all': 'Tout afficher ({n})',
    'more.fav': 'Afficher les {n} autres favicons',
    'fav.open': "Ouvrir l'icône archivée sur web.archive.org",
    'fav.notkept': "Ce scan n'a pas gardé de copie de cette icône. L'ouvrir sur web.archive.org",
    'fav.notkept_nolink': "Ce scan n'a pas gardé de copie de cette icône",
    'fd.fav': 'Icône',
    'urls.exp.offline': "Cette copie hors ligne contient {n} des {m} adresses : celles que l'archive montre retirées, les plus récentes d'abord, puis celles dont le nom est sensible. L'inventaire complet, avec ses filtres, est sur l'instance qui a fait le scan.",
    'urls.exp.offline_none': "La liste des adresses n'est pas dans cette copie hors ligne. L'inventaire complet, avec ses filtres, est sur l'instance qui a fait le scan.",
    'fd.fav.kept': "La copie que ce scan a téléchargée pour hacher l'icône, affichée depuis cette instance.",
    'filter.in': '{n} trouvailles pour « {q} » dans {c}',
    'filter.only': 'Dans {c} seulement.',
    'filter.widen': 'Chercher dans toutes les catégories',
    'filter.clear': 'Effacer le filtre',
    'cfg.saved': 'Enregistré.',
    'cfg.refused': 'Le serveur a refusé cette valeur.',
    'cfg.net': "Le serveur n'a pas pu être joint. Rien n'a été modifié.",
    'cfg.noanswer': "Les réglages n'ont pas pu être lus : le serveur ne répond pas. Rechargez la page dans un instant.",
    'cfg.range': 'Saisissez un nombre entre {a} et {b}.',
    'scan.stop': 'Arrêter ce scan',
    'scan.stop_q': 'Arrêter et supprimer ce qui a été récupéré ?',
    'scan.stop_yes': 'Arrêter et supprimer',
    'scan.stop_no': 'Continuer le scan',
    'scan.stopped': 'Scan arrêté.',
    'scan.stop_failed': "Le scan n'a pas pu être arrêté. Réessayez.",
    'scope.need_sub': 'Cochez au moins un sous-domaine.',
    'scope.need_cat': 'Cochez au moins une catégorie.',
    'cap.self_over': 'Cette sélection demande {raw} pages, au-dessus des {cap} que cette instance analyse par scan. Choisissez une profondeur plus légère, resserrez la période ou décochez des sous-domaines. {d} passe.',
    'cap.self_near': "Cette instance analyse jusqu'à {cap} pages par scan.",
    'cap.self_settings': 'Modifiable dans les Réglages.',
    'cap.self_api': "C'est le maximum qu'un scan peut lister, quel que soit le réglage.",
    'config.exposed': "Cette page n'a pas de mot de passe. Toute personne qui atteint cette adresse peut modifier ces réglages et redémarrer le serveur. Gardez l'instance sur un réseau de confiance.",
    // The report's own labels (summary, query bar, table, timeline, detail).
    'rp.table': "Trouvailles",
    'rp.st.live': "Encore là",
    'rp.st.gone': "Sans preuve",
    'rp.shown': "{n} trouvailles sur {m}",
    'rp.remove_filter': "Retirer le filtre {f}",
    'rp.tok.cat': "Catégorie",
    'rp.tok.tier': "Niveau",
    'rp.tok.pick': "Fait saillant",
    'rp.tok.state': "État",
    'rp.tok.period': "Période",
    'rp.clear_all': "Retirer les filtres",
    'rp.close': "Fermer",
    'rp.period': "Période",
    'rp.period.h': "Valeurs vues à un moment entre",
    'rp.period.from': "De",
    'rp.period.to': "À",
    'rp.period.reset': "Toute la période",
    'rp.pages_read': "{a} pages lues sur {b} archivées",
    'rp.pages_read_n': "{a} pages lues",
    'rp.pages_read_sel': "{a} pages lues sur {b} choisies",
    'rp.partial.h': "Scan partiel : {a} pages lues sur les {b} choisies.",
    'rp.partial.slow': "archive.org a ralenti ({p} min de pause sur {m}), et un scan s'arrête au bout de {m} min.",
    'rp.partial.time': "Un scan s'arrête au bout de {m} min.",
    'rp.partial.more': "Pages non lues : {c}. « Relancer un scan » lance un nouveau scan : une période plus courte lui donne moins de pages à lire.",
    'rp.highlights': "Faits saillants",
    'rp.highlights.none': "Rien dans ce scan ne correspond à une règle de fait saillant.",
    'rp.chip.test': "clé de test",
    'rp.chip.developer': "éditeur",
    'rp.rail.at': "{k} des {n} lignes sont au niveau {l}",
    'rp.all': "Toutes les trouvailles",
    'rp.matches': "Correspondances",
    'rp.tier.leak': "Ce que le propriétaire n'a pas voulu publier : clés, identifiants, adresses internes.",
    'rp.tier.pivot': "Des pistes vers d'autres entités : personnes, comptes, hôtes, identifiants.",
    'rp.tier.context': "Du contexte pour comprendre la cible.",
    'rp.tier.background': "Listé pour être complet, jamais mis en avant.",
    'rp.empty.nopage': "Ce scan n'a lu aucune page archivée : il n'y avait rien où chercher.",
    'rp.empty.partial': "Ce scan s'est arrêté avant d'avoir lu toutes ses pages : le rapport peut être incomplet.",
    'rp.col.cat': "Catégorie",
    'rp.col.state': "État",
    'rp.col.trace': "Présence",
    'rp.col.first': "Première vue",
    'rp.col.last': "Dernière vue",
    'rp.col.actions': "Actions",
    'rp.col.occ': "Captures",
    'rp.col.value': "Valeur",
    'rp.sel.all': "Sélectionner toutes les lignes de cette liste",
    'rp.sel.v': 'Sélectionner : {v}',
    'Switch to light': 'Passer au thème clair',
    'Switch to dark': 'Passer au thème sombre',
    'filter by domain…': 'filtrer par domaine…',
    'rp.sel.n1': "valeur sélectionnée",
    'rp.sel.n': "valeurs sélectionnées",
    'rp.sel.follow': "Suivre dans la chronologie",
    'rp.sel.clear': "Tout désélectionner",
    'rp.src.page': "archive",
    'rp.detail.open': "Détails",
    'rp.fd.open': "Ouvrir la page archivée",
    'rp.tl.empty': "Rien à placer dans le temps",
    'rp.tl.empty_p': "Aucune des valeurs listées n'est datée.",
    'rp.tl.first_capture': "première capture qui la montre",
    'rp.tl.undated': "{n} sans date écartées",
    'rp.tl.no_removal': "Aucune valeur de cette liste n'a de retrait prouvé.",
    'rp.tl.bycat': "Catégories, valeurs relevées chaque année",
    'rp.tl.cmp': "Catégories comparées",
    'rp.tl.cmp_hint': "Une case par année : plus elle est pleine, plus la catégorie comptait de valeurs. Cliquez une case pour les lister ; cochez des catégories pour les mettre côte à côte.",
    'rp.tl.up': "Apparues",
    'rp.tl.down': "Retirées",
    'rp.tl.up1': "Apparue",
    'rp.tl.both': "Tous les événements",
    'rp.tl.event': "Événement",
    'rp.tl.date': "Date",
    'rp.tl.last_capture': "dernière capture qui la montre",
    'rp.tl.gone_capture': "première capture lue sans elle",
    'rp.tl.no_event': "Aucun événement de ce genre sur ces années.",
    'rp.tl.cmp_box': "Comparer {c}",
    'rp.tl.cmp_clear': "Effacer la comparaison",
    'rp.tl.followed': "Valeurs suivies",
    'rp.tl.follow_hint': "Cochez des valeurs dans les trouvailles pour les suivre ici, côte à côte.",
    'rp.tl.log': "Journal",
    'rp.scanned': "Scanné le {d}",
    'rp.cats_of': "{c} catégories sur {t}",
    'note.armor': "Bloc",
    'note.sample': "Échantillon",
    'note.logo': "Logo",
    'note.token': "Jeton",
    'note.variants_left_out': "Non listés",
    'note.full_length': "Longueur entière",
    'note.index_codes': "Réponses",
    'note.copy_kind': "Servie comme",
    'note.copy_url': "Copie archivée",
    'note.copy_at': "Dernière copie",
    'note.index.never': "jamais servie en 200",
    'note.index.copy': "l'archive en garde une copie",
    'note.index_answer': "Dans l'index",
    'note.ip': "Adresse",
    'note.address': "Adresse complète",
    'note.comment': "Commentaire",
    'note.form_actions': "Destinations du formulaire",
    'note.contexts': "Contextes",
    'rp.cut.icons': "{n} icône(s) sans empreinte : seules les 16 plus récentes sont demandées",
    'rp.cut.variants': "{n} autre(s) contexte(s) non listé(s)",
    'rp.cut.shortened': "{n} long(s) texte(s) coupé(s)",
    'fd.proof': "Voir la capture qui le montre",
    'pres.say.gone': "Rien dans ce scan n'établit ce qu'elle est devenue.",
    'pres.say.unread_missing': "Vue pour la dernière fois en {l}, absente le {d}, à la dernière lecture de sa page. {n} capture(s) plus récente(s) non lue(s).",
    'pres.say.unread': "Sur sa page le {d}, à la dernière lecture. {n} capture(s) plus récente(s) non lue(s).",
    'pres.say.page_gone': "Vue pour la dernière fois en {l}. Sa page répond 404 ou 410 depuis le {d}.",
    'pres.say.page_gone_old': "Vue pour la dernière fois en {l}. Sa page répond 404 ou 410, ou redirige, depuis le {d}.",
    'pres.say.removed': "Vue pour la dernière fois en {l}, absente le {d}.",
    'pres.say.live': "Encore là le {d}, dernière capture de sa page listée en réponse 200.",
    'pres.unread_t': "Des captures plus récentes de sa page existent, ce scan ne les a pas lues.",
    'pres.page_gone_t': "Sa page répond depuis par une erreur 404 ou 410.",
    'pres.page_gone_old_t': "Sa page répond depuis par une erreur 404 ou 410, ou par une redirection.",
    'rp.st.unread': "Non relue",
    'rp.st.page_gone': "Page disparue",
    'rp.st.quiet': "Pas recapturée",
    'themes.reports': "Affichage des rapports",
    'pres.quiet_t': "Dans la dernière capture de sa page listée en réponse 200 ; cette capture est ancienne, ou une redirection a été listée après elle.",
    'pres.say.quiet': "Là le {d}, dernière capture de sa page listée en réponse 200.",
    'pres.say.quiet_pages': "Encore visible sur {q} page(s) plus ancienne(s), à leur dernière capture listée en réponse 200.",
    'note.form_action': "Destination du formulaire",
    'note.property': "Propriété",
    'note.name': "Nom",
    'note.entries': "Fichiers listés",
    'note.sensitive_entries': "Fichiers sensibles",
    'note.sample_url': "Adresse complète",
    'note.raw_url': "Adresse telle qu'écrite",
    'note.owner': "Propriétaire",
    'note.repo': "Dépôt",
    'note.os_user': "Compte système",
    'note.library': "Bibliothèque",
    'note.category': "Catégorie",
    'note.domain': "Domaine",
    'note.host': "Hôte",
    'note.cdn_host': "Hôte du CDN",
    'note.header': "En-tête",
    'note.extension': "Extension",
    'note.language': "Langage",
    'note.file': "Fichier",
    'note.line': "Ligne",
    'note.message': "Message",
    'note.snippet': "Extrait",
    'note.included_files': "Fichiers inclus",
    'note.db_host': "Hôte de la base",
    'note.db_user': "Compte de la base",
    'note.user': "Compte",
    'note.handle': "Compte",
    'note.account_id': "Numéro de compte",
    'note.tenant': "Locataire",
    'note.tenant_id': "Numéro de locataire",
    'note.merchant_id': "Numéro de marchand",
    'note.app_id': "Identifiant de l'application",
    'note.doc_id': "Identifiant du document",
    'note.doc_type': "Type de document",
    'note.key_id': "Numéro de la clé",
    'note.identifier': "Identifiant",
    'note.id': "Identifiant",
    'note.verification_id': "Identifiant",
    'note.sitekey': "Clé du site",
    'note.raw': "Tel qu'écrit",
    'note.normalized': "Chiffres",
    'note.validated': "Clé de contrôle juste",
    'note.bucket': "Seau",
    'note.has_credentials': "Contient un mot de passe",
    'note.insecure': "Chargée sans TLS",
    'note.postal_code': "Code postal",
    'note.city': "Ville",
    'note.street': "Rue",
    'note.country': "Pays",
    'note.siren': "SIREN",
    'note.os': "Système",
    'note.panel': "Panneau d'hébergement",
    'note.cms': "CMS",
    'note.vendor': "Éditeur",
    'note.label': "Nom affiché",
    'note.title': "Titre",
    'note.alg': "Algorithme",
    'note.sensitive_claims': "Revendications personnelles",
    'note.claims': "Revendications",
    'note.technology': "Technologie",
    'note.processor': "Prestataire",
    'note.store': "Magasin",
    'note.workspace': "Espace",
    'note.code': "Code",
    'note.param': "Paramètre",
    'note.scheme': "Schéma",
    'note.secret_sha8': "SHA-256 du mot de passe, début",
    'note.server_type': "Serveur",
    'note.feed_type': "Type de flux",
    'note.hreflang': "Langue de la page",
    'note.directive': "Directive",
    'note.relation': "Relation",
    'note.network': "Réseau",
    'note.validation_method': "Vérifiée par",
    'note.rendering': "Affichage",
    'note.sri': "Intégrité vérifiée",
    'note.known_cdn': "CDN connu",
    'note.content': "Contenu",
    'note.path': "Chemin",
    'note.value': "Valeur",
    'note.provider_id': "Numéro du fournisseur",
    'note.sizes': "Tailles",
    'note.yes': "oui",
    'cf.title': "Dossier",
    'cf.check': "À vérifier",
    'cf.kept': "Retenue",
    'cf.aside': "Écartée",
    'cf.none': "Non triée",
    'cf.noted': "Avec une note",
    'cf.but_aside': "Toutes sauf les écartées",
    'cf.note': "Note",
    'cf.note_l': "Note sur cette trouvaille",
    'cf.where': "Gardé dans ce navigateur seulement, pour ce domaine. Rien n'est envoyé, et un lien partagé ne l'emporte pas.",
    'cf.given': "Inscrit dans ce fichier au moment de l'export.",
    'cf.refused': "Ce navigateur a refusé de le garder : fenêtre privée, ou plus de place.",
    'cf.sel': "Classer",
    'cf.sel_none': "non triée",
    'cf.said': "{v} : {s}",
    'cf.export': "Y joindre mon dossier ({n})",
    'cf.export_d': "Le statut et la note de chaque trouvaille, ajoutés dans ce navigateur. Vos décisions sur les fiches ne vont que dans le rapport HTML.",
    'cf.export_err': "L'export n'a pas pu être téléchargé.",
    'rp.g.review': "dossier",
    // What the other scans have too (crossscan.js).
    'sf.title': "Fichiers du site",
    'sf.box': "Lire aussi les scripts, robots.txt, sitemaps, security.txt et ads.txt du site",
    'sf.help': "On y trouve souvent des routes d'API, des hôtes internes et des clés, un contact sécurité et des comptes publicitaires aussi. Ces fichiers prennent la place de pages, une sur cinq au plus : archive.org ne reçoit pas une requête de plus. La liste vient de l'index déjà lu, sans autre requête.",
    'sf.off': "Non lus",
    'sf.on': "Lus",
    'sf.counting': "Calcul en cours\u2026",
    'sf.failed': "Lus, nombre inconnu",
    'sf.failed_d': "Le serveur n'a pas dit combien. Le scan en lira quand même, à la place d'autant de pages.",
    'sf.zero': "Aucun à lire",
    'sf.val1': "1 fichier, 1 page de moins",
    'sf.val': "{n} fichiers, {n} pages de moins",
    'sf.sum': "Fichiers du site : {n} sur ces {t} ; pages : {p}.",
    'sf.unknown': "L'index de ce domaine n'a pas été lu : le nombre de fichiers n'est pas connu avant le scan.",
    'sf.plan': "{k}, sur {c} qui valent d'être lus. Pages laissées de côté pour leur faire place : {p}.",
    'sf.left': "Non lus : {l}.",
    'sf.list': "Fichiers que ce scan lira",
    'sf.col.file': "Fichier",
    'sf.col.date': "Capturé le",
    'sf.more': "Et {n} autres.",
    'sf.why.none': "L'index ne liste ici aucun fichier du site à lire. Toutes les pages sont gardées.",
    'sf.why.few_pages': "À moins de cinq pages, aucune ne cède sa place : aucun fichier n'est lu.",
    'sf.why.old_index': "L'index gardé sur ce serveur a été lu avant que les fichiers y soient listés. Il n'est pas redemandé pour cela : aucun fichier n'est lu avant son renouvellement, au bout de six heures.",
    'sf.why.no_index': "Ce serveur n'a pas l'index de ce domaine, et ne le demande pas pour cela : aucun fichier n'est lu.",
    'sf.why.error': "Les fichiers n'ont pas pu être choisis : aucun n'est lu.",
    'sf.why.commoncrawl': "Les fichiers ne sont lus que dans la Wayback Machine.",
    'sf.script1': "{n} script",
    'sf.scripts': "{n} scripts",
    'sf.robots1': "{n} robots.txt",
    'sf.robotss': "{n} robots.txt",
    'sf.sitemap1': "{n} sitemap",
    'sf.sitemaps': "{n} sitemaps",
    'sf.left.library1': "{n} bibliothèque connue",
    'sf.left.librarys': "{n} bibliothèques connues",
    'sf.left.vendor1': "{n} paquet de tiers",
    'sf.left.vendors': "{n} paquets de tiers",
    'sf.left.same_content1': "{n} copie d'un contenu déjà compté",
    'sf.left.same_contents': "{n} copies d'un contenu déjà compté",
    'sf.kind.page': "page",
    'sf.kind.script': "script",
    'sf.kind.robots': "robots.txt",
    'sf.kind.sitemap': "sitemap",
    'sf.mark.script': "dans un script",
    'sf.mark.robots': "dans robots.txt",
    'sf.mark.sitemap': "dans un sitemap",
    'sf.mark.files': "dans des fichiers du site",
    'sf.row': "Fichiers du site",
    'sf.row_v': "{k} lus, à la place de {p} pages",
    'sf.row_none': "aucun n'a pu être",
    'note.read_in': "Lue dans",
    'ph.why.file': "un script ou un sitemap : son texte n'est pas gardé",
    'xs.title': "Dans vos autres scans",
    'xs.any': "N'importe lequel",
    'xs.none': "Dans aucun autre scan",
    'xs.mark1': "aussi sur {d}",
    'xs.mark': "aussi sur {n} autres sites",
    'xs.seen': "Vue",
    'xs.open': "Ouvrir le rapport de {d} sur cette valeur",
    'xs.common': "Lister tout ce que ce rapport a en commun avec {d}",
    'xs.common_h': "Valeurs communes",
    'xs.more': "Et {n} autres domaines.",
    'rp.g.scan': "autre scan qui l'a",
    'qe.scan': "une copie enregistrée ne connaît pas vos autres scans",
    'qe.scan_name': "aucun autre scan de ce nom n'a de valeur en commun avec celui-ci",
    'xs.field': "Un domaine, ou une valeur trouvée dans n'importe quel scan",
    'xs.field_ph': "e-mail, téléphone, compte, identifiant, domaine…",
    'xs.found_h': "Valeurs",
    'xs.scanned': "scanné",
    'xs.failed': "Les valeurs n'ont pas pu être cherchées. Vérifiez que le serveur tourne, puis retapez.",
    'xs.nothing': "Aucune valeur ne contient « {q} » dans {n} scans.",
    'xs.nothing1': "Aucune valeur ne contient « {q} » dans {n} scan.",
    'xs.what': "Sont cherchés : ce qui désigne quelqu'un ou quelque chose, comme les e-mails, téléphones, personnes, entreprises, comptes, identifiants et icônes. Un secret se retrouve par son empreinte, quand il est collé en entier. Les chemins, les titres et les bibliothèques ne sont pas cherchés.",
    'xs.truncated': "Les {n} premières lignes. Précisez la valeur pour voir les autres.",
    'xs.waiting': "{n} scans plus anciens sont encore en cours de lecture et ne sont pas cherchés.",
    'xs.waiting1': "{n} scan plus ancien est encore en cours de lecture et n'est pas cherché.",
    'xs.cut': "{n} scans ont plus de valeurs que cette recherche n'en garde : il peut en manquer.",
    'xs.cut1': "{n} scan a plus de valeurs que cette recherche n'en garde : il peut en manquer.",
    'No scan of a domain with that name.': "Aucun scan d'un domaine de ce nom.",
    // Les termes suivis et les recherches enregistrées (terms.js, watch.js).
    'tm.title': "Termes suivis",
    'tm.lead': "Noms, e-mails, téléphones, domaines, identifiants. Chaque rapport dit lesquels figurent dans ses trouvailles et, à votre demande, dans le texte de ses pages.",
    'tm.kept': "Liste enregistrée dans ce navigateur, jamais envoyée au serveur. Toute personne qui utilise ce navigateur peut la lire ; effacer les données du site la supprime.",
    'tm.in': "Termes à ajouter, un par ligne",
    'tm.in_d': "Le point-virgule et la tabulation séparent aussi les termes. Une ligne qui commence par « # » suivi d'un espace nomme l'affaire des lignes suivantes.",
    'tm.group': "Affaire",
    'tm.group_ph': "facultatif",
    'tm.add': "Ajouter",
    'tm.added': "{n} termes ajoutés.",
    'tm.added1': "{n} terme ajouté.",
    'tm.added_s': "{n} recherches ajoutées.",
    'tm.added_s1': "{n} recherche ajoutée.",
    'tm.had': "{n} y étaient déjà.",
    'tm.had1': "{n} y était déjà.",
    'tm.short': "{n} écartés : sous trois lettres ou chiffres, un terme se trouve partout.",
    'tm.short1': "{n} écarté : sous trois lettres ou chiffres, un terme se trouve partout.",
    'tm.long': "{n} écartés : plus de {m} caractères.",
    'tm.long1': "{n} écarté : plus de {m} caractères.",
    'tm.full': "La liste est pleine : {n} termes et 200 affaires au plus.",
    'tm.refused': "Ce navigateur a refusé de garder la modification : fenêtre privée, ou plus de place. Rien n'a été modifié.",
    'tm.damaged': "Ce que ce navigateur avait enregistré n'a pas pu être lu, en tout ou en partie. Rien n'y est touché tant que vous n'ajoutez, ne modifiez ou n'effacez rien ici.",
    'tm.list': "La liste",
    'tm.empty': "Aucun terme pour l'instant.",
    'tm.nogroup': "Sans affaire",
    'tm.n': "{n} termes",
    'tm.n1': "{n} terme",
    'tm.on': "Comparer aux rapports",
    'tm.rename': "Renommer",
    'tm.rename_ok': "Garder ce nom",
    'tm.del': "Supprimer {t}",
    'tm.del_g': "Supprimer « {g} » et ses {n} termes ?",
    'tm.del_g1': "Supprimer « {g} » et son terme ?",
    'tm.gone': "Supprimé : {t}",
    'tm.term': "Terme",
    'tm.kind': "Comparé comme",
    'tm.k.email': "e-mail",
    'tm.k.domain': "domaine",
    'tm.k.url': "adresse",
    'tm.k.number': "numéro",
    'tm.k.name': "nom",
    'tm.k.phrase': "expression",
    'tm.k.id': "identifiant",
    'tm.k.word': "mot",
    'tm.s': "Recherches enregistrées",
    'tm.s_btn': "Recherches",
    'tm.s_name': "Nom",
    'tm.s_q': "Recherche",
    'tm.s_how': "Dans un rapport, le menu Recherches, à côté du champ, les relance et garde sous un nom celle qui est dans le champ. Le même nom la remplace.",
    'tm.s_keep_l': "Garder cette recherche sous un nom",
    'tm.s_keep': "Garder",
    'tm.s_none': "Tapez une recherche dans le champ pour la garder ici sous un nom.",
    'tm.s_kept': "Recherche gardée : {s}",
    'tm.s_full': "200 recherches au plus : supprimez-en une d'abord.",
    'tm.menu_d': "La liste, les recherches enregistrées, l'import et l'export",
    'tm.file': "Fichier",
    'tm.file_d': "Le fichier exporté contient en clair les termes, les affaires et les recherches. L'import s'ajoute à ce qui est ici : un fichier exporté de cette page, ou un texte avec un terme par ligne.",
    'tm.export': "Exporter",
    'tm.import': "Importer",
    'tm.imp_bad': "Ce n'est ni une liste exportée de cette page, ni un fichier texte de moins de 4 Mo.",
    'tm.clear': "Tout effacer",
    'tm.clear_q': "Effacer de ce navigateur tous les termes, affaires et recherches enregistrées ?",
    'tm.cleared': "Tout a été effacé de ce navigateur.",
    'tm.how': "Comment les termes sont comparés",
    'tm.how_h': "<ul><li>Majuscules et accents ne comptent pas, sauf les accents d'un domaine ou d'un e-mail.</li><li>Un terme désigne des mots entiers : « ann » n'est pas trouvé dans « annuel ».</li><li>Un nom de deux à cinq mots est trouvé dans n'importe quel ordre, avec une virgule, un tiret ou un retour à la ligne entre eux.</li><li>Un numéro de téléphone est trouvé quel que soit son découpage. La forme française 01… et la forme internationale +33 1… sont la même ; pour les autres pays, ajoutez les deux.</li><li>Un domaine est trouvé dans ses sous-domaines et ses e-mails, pas dans un domaine plus long qui commence comme lui.</li><li>Les adresses des pages ne sont pas comparées, seulement les trouvailles et les textes.</li></ul>",
    'tm.any': "L'un d'eux",
    'tm.none': "Aucun terme suivi",
    'tm.mark': "suivi : {t}",
    'tm.markn': "suivi : {t} et {n} de plus",
    'tm.mark_in': "suivi : {t}, dans {w}",
    'tm.mark_own': "terme suivi",
    'tm.where': "Où",
    'tm.in_value': "dans la valeur",
    'tm.in_key': "même identifiant, écrit autrement",
    'tm.only': "Lister les trouvailles qui contiennent {t}",
    'tm.rail': "{k} de vos {n} termes sont dans les trouvailles.",
    'tm.rail1': "Votre terme est dans les trouvailles.",
    'tm.rail0': "Aucun de vos {n} termes n'est dans les trouvailles.",
    'tm.rail01': "Votre terme n'est pas dans les trouvailles.",
    'tm.nokeys': "Les identifiants écrits autrement n'ont pas pu être comparés : le serveur n'a pas répondu.",
    'tm.to_text': "Chercher dans les pages",
    'tm.edit': "Modifier la liste",
    'tm.make': "Dresser la liste",
    'tm.follow': "Suivre",
    'tm.follow_d': "Ajouter cette valeur à vos termes suivis, dans ce navigateur",
    'tm.followed': "Ajouté à vos termes suivis",
    'tm.followed_in': "Ajouté à vos termes suivis, dans « {g} »",
    'tm.t_empty': "Votre liste de noms, d'e-mails, de numéros et de domaines peut être cherchée d'un coup dans tous ces textes.",
    'tm.t_what': "Le texte gardé des pages est apporté du serveur à ce navigateur, qui y cherche les termes. Les termes ne sont pas envoyés.",
    'tm.t_go': "Chercher mes {n} termes",
    'tm.t_go1': "Chercher mon terme",
    'tm.t_stop': "Arrêter",
    'tm.t_run': "{n} pages lues sur {m}",
    'tm.t_failed': "Les textes n'ont pas tous pu être lus. Vérifiez que le serveur tourne, puis recommencez.",
    'tm.t_none_kept': "Ce scan n'a gardé aucun texte de ses pages.",
    'tm.t_found': "{n} termes trouvés.",
    'tm.t_found1': "{n} terme trouvé.",
    'tm.t_read': "Les textes de {n} captures ont été lus.",
    'tm.t_read1': "Le texte de {n} capture a été lu.",
    'tm.t_cut': "Les {n} premiers emplacements sont listés, il y en a d'autres.",
    'tm.t_pages': "{n} pages",
    'tm.t_pages1': "{n} page",
    'tm.t_all': "Afficher les {n} termes",
    'tm.t_all1': "Afficher le terme",
    'tm.t_not': "{n} termes ne sont pas dans ces textes",
    'tm.t_not1': "{n} terme n'est pas dans ces textes",
    'tm.t_open': "Ouvrir la dernière capture qui le contient, sur web.archive.org",
    'rp.g.term': "terme suivi",
    'qe.term': "une copie enregistrée ne contient pas vos termes suivis",
    'qe.term_name': "aucun terme suivi ni aucune affaire de ce nom",
    'qe.review': "verifier, retenue, ecartee, sans ou note est attendu",
    'kb.review': "À vérifier, retenir, écarter : la trouvaille ouverte ou la sélection",
    'kb.c': "Écrire une note sur la trouvaille ouverte",
    'note.note': "Ma note",
    'dsp.title': "Affichage",
    'dsp.view': "Type d'affichage",
    'dsp.view.table': "Tableau",
    'dsp.view.table_d': "des colonnes alignées, pour comparer",
    'dsp.view.compact': "Compact",
    'dsp.view.compact_d': "une ligne par valeur, coupée si elle est longue",
    'dsp.view.list': "Liste",
    'dsp.view.list_d': "la valeur entière sur la largeur, le reste dessous",
    'dsp.view.values': "Valeurs seules",
    'dsp.view.values_d': "une par ligne, à sélectionner et copier",
    'dsp.cols': "Colonnes",
    'dsp.col.cat': "Catégorie",
    'dsp.col.note': "Champ de la catégorie",
    'dsp.col.page': "Page",
    'dsp.col.first': "Première vue",
    'dsp.col.last': "Dernière vue",
    'dsp.col.trace': "Présence",
    'dsp.col.state': "État",
    'dsp.col.occ': "Captures",
    'dsp.text': "Taille du texte",
    'dsp.text.normal': "Normale",
    'dsp.text.large': "Grande",
    'dsp.strata': "Coupe",
    'dsp.strata.full': "Affichée",
    'dsp.strata.small': "Réduite",
    'dsp.strata.off': "Masquée",
    'dsp.rail': "Filtres",
    'dsp.rail.on': "En colonne",
    'dsp.rail.off': "Derrière un bouton",
    'dsp.detail': "Détail",
    'dsp.detail.right': "À droite",
    'dsp.detail.bottom': "En bas",
    'dsp.detail.over': "Par-dessus",
    'dsp.reset': "Remettre par défaut",
    'rp.sort': "Trier par",
    'rp.sort.asc': "Croissant",
    'rp.sort.desc': "Décroissant",
    'note.slug': "Identifiant",
    'note.url': "Adresse",
    'note.pivot_url': "Pivot",
    'note.signal': "Indice",
    'note.service': "Service",
    'note.provider': "Fournisseur",
    'note.platform': "Plateforme",
    'note.version': "Version",
    'note.context': "Contexte",
    'note.source': "Trouvée dans",
    'note.kind': "Genre",
    'note.tier': "Nature",
    'note.type': "Type",
    'rp.col.last_s': "Dernière",
    'rp.col.first_s': "Première",
    'kb.j': "Trouvaille, ou changement d'une page, suivant ou précédent",
    'fd.caps.one': "Ce scan n'a gardé que la première.",
    'fd.caps': "Captures qui la montrent",
    'fd.all': "Tout afficher ({n})",
    'fd.near.t': "sur {k} des {n} captures de cette valeur",
    'fd.near': "Vues avec elle",
    'pv.id': "Même identifiant",
    'pv.other': "Autres points communs",
    'pv.out': "Chercher ailleurs",
    'pv.out.note': "Rien ne s'ouvre sans un clic. Chaque service voit aussi votre adresse IP.",
    'pv.out.service': "Service",
    'pv.out.learns': "Ce qu'il apprend",
    'pv.filter': "filtrer",
    'pv.filter.t': "Les lister dans le tableau : {q}",
    'pv.back': "Retour à {v}",
    'pv.copy': "Copier l'adresse",
    'pv.near.note': "Sur les mêmes captures : un voisinage, pas la preuve d'un lien.",
    'pv.near.on': "Captures",
    'pv.k.ip': "Adresse IP",
    'pv.k.email': "E-mail",
    'pv.k.host': "Hôte",
    'pv.k.ident': "Identifiant",
    'pv.k.account': "Compte",
    'pv.k.number': "Numéro",
    'pv.k.file': "Fichier",
    'pv.k.person': "Personne",
    'pv.k.siren': "SIREN",
    'pv.g.page': "Même page",
    'pv.g.pages': "Sur ses pages",
    'pv.g.host': "Vues sur cet hôte",
    'pv.g.month': "Apparues ce mois-là",
    'pv.g.field': "Même {n}",
    'pv.g.shape': "Mêmes, aux chiffres près",
    'pv.g.folder': "Même dossier",
    'pv.g.site': "Même site",
    'pv.g.net': "Même réseau /24",
    'pv.g.range': "Même tranche de numéros",
    'pv.g.mail': "Même domaine d'e-mail",
    'pv.g.arrived': "Installées le même mois",
    'pv.g.left': "Parties le même mois",
    'pv.l.address': "l'adresse consultée",
    'pv.l.domain': "le domaine cherché",
    'pv.l.domain_account': "le domaine cherché et votre compte",
    'pv.l.search_noscan': "la recherche ; aucun scan n'est lancé",
    'pv.l.search_account': "la recherche et votre compte",
    'pv.l.string': "le texte cherché",
    'pv.l.string_account': "le texte cherché et votre compte",
    'pv.l.email_account': "l'adresse e-mail et votre compte",
    'pv.l.ident': "l'identifiant cherché",
    'pv.l.repo': "le dépôt consulté ; son propriétaire ne voit que des totaux",
    'pv.l.pgp': "l'adresse ou la clé cherchée",
    'pv.l.company': "l'entreprise consultée",
    'pv.l.company_state': "l'entreprise consultée ; un service de l'État",
    'pv.l.name': "le nom cherché",
    'pv.l.name_account': "le nom et l'organisation ou le domaine cherchés, et votre identité",
    'pv.l.place': "le lieu cherché",
    'pv.l.profile': "votre visite, et votre compte si vous êtes connecté",
    'pv.l.handle': "le nom de compte cherché",
    'pv.l.wallet': "le portefeuille consulté",
    'pv.l.bucket': "le bucket cherché",
    'pv.l.package': "le paquet consulté",
    'pv.l.product': "le produit cherché",
    'pv.l.visit': "votre visite",
    'pv.l.tenant': "le locataire consulté ; l'organisation n'en voit rien",
    'pv.l.target': "chez la cible : l'ouvrir inscrirait votre visite dans ses journaux",
    'pv.s.profile': "Profil public",
    'pv.s.store': "Magasin d'applications",
    'pv.s.entra': "Microsoft, configuration publique",
    'pv.none.secret': "Aucun service proposé : chercher un secret ailleurs le transmet.",
    'pv.none.token': "Aucun service proposé : un décodeur en ligne garderait le jeton. Ses revendications sont lues plus haut.",
    'pv.none.internal': "Aucun service proposé : elle nomme un compte et un serveur de la cible.",
    'pv.none.code': "Aucun service proposé : du code cite souvent un secret.",
    'pv.none.local': "Aucun service proposé : cela n'a de sens que dans ce rapport.",
    'kw.persons.text:civility': "une civilité devant (M., Mme, Dr)",
    'kw.persons.text:role': "une fonction à côté",
    'kw.persons.text:table': "un tableau de personnes",
    'kw.persons.text:card': "une page d'équipe",
    'kw.persons.text:comment': "signature d'un commentaire",
    'kw.persons.text:author': "lien vers une page d'auteur",
    'kw.persons.text:data': "les données de la page",
    'kw.persons.text:sender': "expéditeur d'un message",
    'kw.persons.text:mailbox': "épelé par une adresse de la page",
    'kw.persons.json-ld:Person': "données structurées",
    'kw.persons.json-ld:author-str': "auteur dans les données structurées",
    'kw.persons.meta:author': "balise meta author",
    'kw.persons.html:class': "signature d'article",
    'kw.internal_hosts.suffix': "domaine interne",
    'kw.internal_hosts.url': "lien",
    'kw.internal_hosts.share': "partage réseau",
    'kw.company_registrations.register': "registre",
    'kw.company_registrations.vat': "TVA",
    'kw.company_registrations.tax_id': "numéro fiscal",
    'pv.none.host': "Aucun service proposé : ce nom n'existe qu'à l'intérieur du réseau de la cible.",
    'pv.none.private': "Aucun service proposé : une adresse privée n'existe pas à l'extérieur.",
    'pv.none.comment': "Aucun service proposé : ce commentaire contient peut-être un identifiant.",
    'pv.none.bank': "Aucun service proposé : un compte bancaire ne se confie pas à un tiers.",
    'pv.none.console': "Aucun service proposé : sa console appartient à la cible, l'ouvrir serait une visite.",
    'pv.none.invite': "Aucun service proposé : ouvrir l'invitation vous ferait connaître de son groupe.",
    'pv.none.document': "Aucun service proposé : le propriétaire d'un document partagé peut voir qui l'ouvre.",
    'pv.none.ordinary': "Aucun service proposé : valeur trop courante pour apprendre quelque chose.",
    'fd.next': "Suivante",
    'fd.prev': "Précédente",
    'exp.fmt.report': "Rapport",
    'exp.fmt.report_d': "Markdown : chaque trouvaille avec ses dates, ses captures et votre note",
    'exp.fmt.stix_d': "Paquet JSON pour une plateforme de renseignement sur la menace",
    'exp.fmt.misp_d': "Événement JSON à importer, rien n'est signalé pour la détection",
    'exp.fmt.markdown': "Liste Markdown",
    'exp.fmt.markdown_d': "Une ligne par trouvaille, à coller",
    'exp.what': "Trouvailles",
    'exp.pick.kept': "Retenues dans le dossier",
    'exp.pick.ticked': "Sélectionnées dans le tableau",
    'exp.pick.listed': "Listées avec les filtres en cours",
    'exp.pick.all': "Toutes",
    'exp.opts': "Aussi dans le document",
    'exp.no_aside': "Laisser de côté {n} trouvaille(s) écartée(s)",
    'exp.notes': "Joindre mes notes ({n})",
    'exp.tlp': "Marquage",
    'exp.tlp.none': "Aucun",
    'exp.org': "Votre organisation",
    'exp.org_p': "Non précisée",
    'exp.say.stix': "Un domaine, une adresse (e-mail, IP, URL), un compte, un logiciel ou une icône devient une observation datée ; toute autre valeur, une note sur le domaine. Aucun indicateur n'est créé : avoir été sur une page archivée n'est pas un signe de compromission.",
    'exp.say.misp': "Un attribut par valeur, avec ses dates, et ses captures dans le commentaire. Aucun n'est signalé pour la détection (to_ids), et l'événement reste limité à votre organisation tant que vous ne le publiez pas.",
    'exp.print': "Imprimer",
    'exp.busy': "Préparation…",
    'exp.failed': "Le fichier n'a pas pu être fabriqué.",
    'exp.print_max': "{n} trouvailles, c'est trop pour une impression ({m} au plus). Téléchargez plutôt le fichier.",
    'ce.title': "Rapport d'enquête :",
    'ce.mark': "Marquage : {m}",
    'ce.by': "Auteur :",
    'ce.made': "Établi le {d} avec {v}",
    'ce.h.read': "Ce qui a été lu",
    'ce.h.unread': "Ce qui n'a pas été lu",
    'ce.h.found': "Trouvailles",
    'ce.h.limits': "Limites de la méthode",
    'ce.domain': "Domaine scanné :",
    'ce.scan': "Scan terminé le {d}",
    'ce.src.wayback': "Source : la Wayback Machine (web.archive.org)",
    'ce.src.commoncrawl': "Source : Common Crawl",
    'ce.src.both': "Sources : la Wayback Machine (web.archive.org) et Common Crawl",
    'ce.read_of': "Captures lues : {a} sur les {b} utilisables de l'index",
    'ce.read_n': "Captures lues : {a}",
    'ce.read_files': "Parmi elles, les captures de {n} fichier(s) du site lu(s) en plus des pages : scripts, robots.txt, sitemaps",
    'ce.read_same': "Non téléchargées, l'index leur donnant le contenu d'une autre capture lue : {n}",
    'ce.span': "Première capture lue : {a} ; dernière : {b}",
    'ce.pick.kept': "Ce document : les trouvailles retenues dans le dossier, {n} sur {m}",
    'ce.pick.ticked': "Ce document : les trouvailles sélectionnées dans le rapport, {n} sur {m}",
    'ce.pick.listed': "Ce document : les trouvailles listées par la recherche et les filtres du rapport, {n} sur {m}",
    'ce.pick.all': "Ce document : {n} trouvaille(s) sur {m}",
    'ce.aside': "Trouvailles écartées dans le dossier, laissées de côté : {n}",
    'ce.skipped': "Catégories laissées de côté : {c}",
    'ce.un.index': "{n} des captures utilisables de l'index, en tout",
    'ce.un.gaps': "{n} capture(s) choisie(s) pour le scan, que l'archive n'a pas donnée(s)",
    'ce.un.blocked': "{n} capture(s) refusée(s) par archive.org",
    'ce.un.abandoned': "{n} capture(s) non demandée(s), archive.org ayant coupé la connexion",
    'ce.un.time': "{n} capture(s) choisie(s), que le scan n'a pas eu le temps de demander",
    'ce.un.extract': "{n} page(s) téléchargée(s), mais non analysée(s) faute de temps",
    'ce.un.shown': "{n} capture(s) montrant un écran anti-robot, une panne ou une application vide au lieu de la page",
    'ce.un.narrow': "L'index de ce domaine est bien plus grand que la partie qui a pu en être lue : ceci est un échantillon étroit",
    'ce.un.cats': "Catégories que ce scan n'a pas cherchées : {c}",
    'ce.nothing': "Aucune trouvaille.",
    'ce.undated': "Sans date.",
    'ce.seen1': "Vue le {a}, dans une capture",
    'ce.seen': "Vue la première fois le {a}, la dernière le {b}, dans {n} captures",
    'ce.seen_m': "Vue la première fois en {a}, la dernière en {b}, dans {n} capture(s)",
    'ce.seen_m1': "Vue en {a}, dans {n} capture(s)",
    'ce.unknown': "Ce qu'elle est devenue n'est pas établi",
    'ce.on': "Lue sur",
    'ce.on_last': ", et la dernière fois sur",
    'ce.caps': "Preuves :",
    'ce.noted': "Relevé avec elle :",
    'ce.c.first': "première capture",
    'ce.c.last': "dernière capture",
    'ce.c.dated': "capture datée",
    'ce.c.only': "seule capture",
    'ce.c.proof': "dernière capture de sa page",
    'ce.c.removed': "capture sans elle",
    'ce.c.page_gone': "capture où sa page a disparu",
    'ce.c.unread': "dernière lecture de sa page",
    'ce.case': "Dossier : {s}",
    'ce.note': "Note :",
    'ce.limit1': "Une archive n'est pas le site. Elle garde ce qui a été capturé certains jours : ce qui a été publié entre deux captures, ou sur une page que personne n'a capturée, n'apparaît pas ici.",
    'ce.limit2': "Les dates de première et de dernière vue sont celles de captures lues par ce scan, pas celles de la publication ou du retrait.",
    'ce.limit3': "Retirée veut dire que les pages où la valeur a été lue ont été relues plus tard sans elle. Elle peut se trouver sur une autre page, ou ailleurs.",
    'ce.limit4': "Les valeurs sont repérées dans les pages par des règles automatiques. Il peut y en avoir une fausse, un exemple, ou celle d'un tiers : ouvrez la capture avant de vous appuyer dessus.",
    'ce.limit5': "Qu'une valeur ait figuré sur une page ne montre ni qu'elle servait, ni qu'elle est encore valable. Ce scan n'a envoyé aucune requête au site et n'a essayé aucun identifiant.",
    'ce.limit6': "Quatre astérisques remplacent un mot de passe que le scan a masqué. Les autres clés sont écrites telles qu'elles ont été trouvées : protégez ce document en conséquence.",
    'ce.limit7': "Les liens ouvrent l'archive, qui peut retirer une capture à tout moment : gardez une copie de celles sur lesquelles vous vous appuyez.",
    'ce.what': "Valeurs lues dans des pages archivées. Qu'une valeur figure ici n'en fait pas un indicateur de compromission.",
    'ce.stix.name': "{d} : trouvailles dans les pages archivées, scan du {s}",
    'ce.stix.rel': "Les pages de {d} donnent ce domaine pour le leur ({r}).",
    'ce.misp.info': "{d} : trouvailles dans les pages archivées, scan du {s}",
    'ce.misp.site': "Domaine scanné.",
    'Source on GitHub': "Code source sur GitHub",
    'Light or dark': "Clair ou sombre",
    'Report view': "Vues du rapport",
    'Filter extracted results': "Filtrer les trouvailles",
    'Selection': "Sélection",
    'Export findings': "Exporter les trouvailles",
    'Finding details': "Détail de la trouvaille",
    'st.lane': "Fuites, au mois où elles apparaissent",
    'st.leaks': "{n} fuites vues pour la première fois en {m}",
    'st.leak1': "1 fuite vue pour la première fois en {m}",
    'st.peak': "au plus {n}, en {m}",
    'st.era': "{n} : de {a} à {b}",
    'st.era_f': "N'afficher que ce qui était relevé alors",
    'st.how': "Une couche par année d'apparition. Cliquez une année, ou glissez sur plusieurs, pour filtrer.",
    'st.tap': "Une couche par année d'apparition. Touchez une année pour filtrer.",
    'filter.bad': "Laissé hors de la recherche :",
    'qe.date': "une date est attendue, comme 2012, 2012-09 ou 2010..2014",
    'qe.month': "une année ou un mois est attendu, comme 2012 ou 2012-09",
    'qe.number': "un nombre est attendu, comme 1, >10 ou 2..5",
    'qe.field': "aucune trouvaille de ce rapport n'a de champ de ce nom",
    'qe.field_near': "aucune trouvaille de ce rapport n'a de champ de ce nom ; il y a {n}",
    'qe.cat': "aucune catégorie de ce nom",
    'qe.state': "aucun état de ce nom",
    'qe.level': "aucun niveau de ce nom",
    'qe.bad': "l'expression est incomplète",
    'qe.long': "l'expression est trop longue (120 caractères au plus)",
    'qe.big': "l'expression répète trop de choses",
    'qe.back': "une expression ne peut pas renvoyer à un groupe (\\1)",
    'qe.look': "une expression ne peut pas regarder autour, comme (?!…) ; mettez un moins devant un autre terme",
    'filter.why': "trouvé dans {k} :",
    'rp.q.fields': "Champs notés dans ce rapport",
    'rp.q.hint': "Des mots et des champs. Le bouton Syntaxe les liste.",
    'filter.late': "Cette recherche est trop longue : elle s'est arrêtée après {n} trouvailles sur {m}. Précisez-la.",
    'filter.pages': "Chercher dans le texte des pages",
    'rp.hl.others': "et {n} de plus",
    'rp.hl.values': "Valeurs",
    'rp.hl.next': "Vérification suivante",
    'rp.src.last': "Ouvrir la dernière capture qui la montre",
    'rp.g.id': "identifiant partagé",
    'rp.g.id_d': "Les identifiants que portent des trouvailles de natures différentes. Une valeur paraît sous chacun des siens.",
    'rp.g.noid': "Aucun identifiant partagé avec une autre sorte de trouvaille",
    'rp.g.gone': "année de dernière vue",
    'rp.g.shape': "forme de la valeur",
    'rp.g.ext': "extension de fichier",
    'rp.g.noext': "Sans extension",
    'rp.g.site': "site cité dans la valeur",
    'rp.g.nosite': "Aucun site cité",
    'rp.g.fields': "Champ noté",
    'rp.g.nofield': "Sans ce champ",
    'rp.col.page': "Page",
    'rp.g.n_of': "{n} de ses {m} valeurs",
    'rp.g.only': "seulement celles-ci",
    'rp.g.n1': "1 valeur",
    'rp.g.n': "{n} valeurs",
    'rp.g.nopage': "Page inconnue",
    'rp.g.undated': "Sans date",
    'rp.g.state': "état",
    'rp.g.new': "année d'apparition",
    'rp.g.host': "hôte",
    'rp.g.page': "page",
    'rp.g.cat': "catégorie",
    'rp.g.none': "rien",
    'rp.g': "Regrouper par",
    'rp.rail.of': "sur",
    'rp.filters': "Filtres",
    'rp.text.label': "N'importe quel mot des pages archivées, extrait ou non",
    'rp.text.n1': "1 page",
    'rp.text.n': "{n} pages",
    'rp.q.help_h': "<table><tbody><tr><td><code>staging</code></td><td>contient le mot, dans la valeur ou dans ce qui a été noté à côté</td></tr><tr><td><code>\"jane doe\"</code> <code>jdoe|jsmith</code></td><td>l'expression exacte, un mot ou l'autre</td></tr><tr><td><code>-gmail</code> <code>-cat:assets</code></td><td>exclut un mot ou un champ</td></tr><tr><td><code>/\\.(sql|bak)(\\.gz)?$/</code></td><td>expression régulière, sur la valeur</td></tr><tr><td><code>cat:email,telephone</code></td><td>une de ces catégories</td></tr><tr><td><code>niveau:fuite</code> <code>etat:retiree</code></td><td>niveau, état</td></tr><tr><td><code>hote:intranet</code> <code>page:/contact</code></td><td>vue sur cet hôte, sur cette page</td></tr><tr><td><code>avant:2012</code> <code>apres:2015-06</code></td><td>première vue avant, dernière vue après</td></tr><tr><td><code>en:2012</code> <code>nouveau:2012</code> <code>fin:2016</code></td><td>relevée, apparue, vue pour la dernière fois à cette date</td></tr><tr><td><code>nouveau:2010..2014</code> <code>fin:&gt;2019</code></td><td>d'une date à une autre, après une date</td></tr><tr><td><code>captures:&gt;10</code> <code>captures:2..5</code></td><td>nombre de captures</td></tr><tr><td><code>avec:\"jane doe\"</code></td><td>sur une capture qui montre aussi cette valeur</td></tr><tr><td><code>id:10.12.4.17</code></td><td>porte un identifiant que d'autres trouvailles portent</td></tr><tr><td><code>ext:sql</code> <code>site:cdn.example</code> <code>forme:/docs/rapport-#.pdf</code></td><td>extension, hôte dans la valeur, même valeur aux chiffres près</td></tr><tr><td><code>form_action:formmail</code></td><td>ce texte dans un champ noté à côté de la valeur</td></tr><tr><td><code>property:=generator</code> <code>version:*</code></td><td>le champ entier, n'importe quelle valeur</td></tr><tr><td><code>dossier:retenue</code> <code>note:client</code></td><td>votre dossier : verifier, retenue, ecartee, sans ; vos notes</td></tr><tr class='q-scan'><td><code>scan:*</code> <code>scan:acme.example</code></td><td>trouvée aussi dans un autre de vos scans, dans le scan de ce domaine</td></tr><tr class='q-scan'><td><code>terme:*</code> <code>terme:\"jane doe\"</code></td><td>contient un de vos termes suivis, celui-ci ou un terme de l'affaire de ce nom</td></tr></tbody></table>",
    'rp.q.help': "Syntaxe",
    'rp.q.ph': "un mot, cat:email, avant:2012",
    'rp.v.text': "Texte des pages",
    'rp.st.removed': "Retirée",
    'lvl.background': "Décor",
    'lvl.context': "Contexte",
    'lvl.pivot': "Pistes",
    'lvl.leak': "Fuites",
    'rp.span': "{a} à {b}",
    'st.title': "Valeurs relevées au fil du temps",
    'st.aria': "De {a} à {b}, {n} valeurs datées, une couche par année d'apparition. L'épaisseur d'une couche est le nombre de ses valeurs encore relevées.",
    'st.tip.alive': "{n} valeurs relevées",
    'st.tip.up': "{n} nouvelles en {y}",
    'st.tip.layer': "Couche {y} : il en reste {a} sur {b}",
    'rp.complete': "Terminé",
    'rp.partial': "Partiel",
    'rp.cut.lead': "Ce que l'extraction a dû couper :",
    'rp.cut.download': "{n} page(s) arrivée(s) incomplète(s)",
    'rp.cut.truncated': "{n} pages lues en partie, au-delà de la taille maximale",
    'rp.cut.partial': "{n} pages interrompues avant la fin des catégories",
    'rp.cut.dropped': "{n} valeur(s) écartée(s) par le plafond par page",
    'rp.cut.note': "Une valeur vue pour la dernière fois sur une telle page n'est pas une preuve de retrait.",
    'rp.stale': "L'index des captures d'archive.org n'a pas répondu : ce scan en a lu une copie conservée il y a {a}. Les captures faites depuis ne figurent pas dans ce rapport.",
    'rp.stale_noage': "L'index des captures d'archive.org n'a pas répondu : ce scan en a lu une copie conservée. Les captures faites depuis ne figurent pas dans ce rapport.",
    'rp.ago.min': "{n} min",
    'rp.ago.h': "{n} h",
    'rp.ago.d': "{n} jours",
    'rp.dur.s': "{n} s",
    'rp.dur.m': "{m} min {s} s",
    'rp.dur.h': "{h} h {m} min",
    'rp.details': "Détails du scan",
    'rp.d.requests': "Requêtes à archive.org",
    'rp.d.connections': "Connexions ouvertes",
    'rp.d.kept': "Pages lues sur le disque de ce serveur, sans les redemander",
    'rp.d.rate': "Débit moyen",
    'rp.d.per_min': "{n} requêtes par minute",
    'rp.d.refusals': "Refus",
    'rp.d.pauses': "Requêtes mises en pause",
    'rp.d.pauses_v': "{n}, {s} au total",
    'rp.d.incidents': "Incidents",
    'rp.d.queued': "Attente dans la file",
    'rp.d.index': "Lecture de l'index",
    'rp.d.download': "Téléchargement des pages",
    'rp.d.extraction': "Lecture des pages",
    'rp.d.finalize': "Recoupement",
    'rp.d.search': "Indexation du texte",
    'rp.d.total': "Durée du scan",
    'rp.d.indexed': "Pages consultables",
    'rp.d.indexed_partial': "(réparties sur la période, pas toutes)",
    // The scope page: depths, the lines of what will be analysed, the summary.
    'scope.fb.or': "ou lancez quand même le scan",
    'scope.depth.quick': "Rapide",
    'scope.depth.standard': "Standard",
    'scope.depth.full': "Complet",
    'scope.depth.quick_d': "Au plus 12 captures par an, réparties régulièrement. Assez pour voir la forme du site.",
    'scope.depth.standard_d': "Au plus 50 captures par an, réparties régulièrement. Une valeur peut encore passer entre deux d'entre elles.",
    'scope.depth.full_d': "Toutes les pages de l'index, au plus une capture par page et par mois.",
    'scope.depth.reco': "conseillée",
    'scope.depth.over': "Au-delà du plafond de {cap} pages",
    'scope.set.left': "Pages écartées",
    'scope.set.change': "Modifier",
    'scope.excl.label': "Écarter les pages dont l'adresse contient",
    'scope.sum.h': "Résumé du scan",
    'scope.sum.depth': "Profondeur",
    'scope.n_of_m': "{n} sur {m}",
    'scope.none': "Aucune",
    'scope.empty.none': "La Wayback Machine ne garde aucune page HTML de ce domaine : il n'y a rien à analyser. Vérifiez l'orthographe, ou essayez le domaine sans son sous-domaine.",
    'scope.empty.other': "Analyser un autre domaine",
    'scope.years.h': "Pages archivées par année",
    'scope.years.how': "Cliquez une année, ou glissez sur plusieurs, pour ne lire que celles-là.",
    'scope.years.tap': "Touchez une année pour ne lire que celle-là.",
    'scope.years.all': "Toutes les années",
    'scope.to': "à",
    'scope.key.part': "lues par ce scan",
    'scope.key.all': "archivées",
    'scope.year.say': "{y} : {n} pages archivées, {p} lues par ce scan",
    'scope.tip.all': "{n} archivées",
    'scope.tip.part': "{n} lues par ce scan",
    'scope.col.time': "Durée estimée",
    'scope.col.what': "Ce que vous obtenez",
    'scope.col.sub': "Sous-domaine",
    'scope.col.path': "Chemin",
    'scope.col.share': "Part",
    'scope.h.pages_c': "Pages archivées",
    'scope.h.span': "{a} à {b}",
    'scope.sum.read': "{n} pages à lire",
    'scope.sum.read1': "1 page à lire",
    'scope.sum.over': "{n} pages : trop pour un seul scan.",
    'scope.kept': "Moins de temps si un scan précédent a laissé une partie de ces pages sur le disque de ce serveur.",
    'scope.left.path1': "1 rubrique",
    'scope.left.paths': "{n} rubriques",
    'scope.left.words': "contenant {w}",
    'scope.thin': "Avec si peu de pages, le rapport sera maigre. Élargissez la période ou choisissez une profondeur plus grande.",
    'scope.now': "Il démarre tout de suite.",
    'scope.busy': "Il démarre à la fin du scan en cours.",
    'scope.paused': "Il démarre à la fin de la pause demandée par archive.org.",
    'scope.same': "{n} autres captures sont identiques à l'une d'elles : non retéléchargées, comptées à leur date.",
    'scope.same1': "Une autre capture est identique à l'une d'elles : non retéléchargée, comptée à sa date.",
    'scope.h.page1': "page archivée",
    'scope.h.pages': "pages archivées",
    'scope.h.sub1': "sous-domaine",
    'scope.h.subs': "sous-domaines",
    'scope.prev.h': "Vous avez analysé ce domaine il y a {a}",
    'scope.prev.h0': "Vous avez déjà analysé ce domaine",
    'scope.prev.open': "Ouvrir ce rapport",
    'scope.paths.meta': "{k} chemins gardés sur {n}, les plus archivés d'abord.",
    'scope.paths.more': "{s} affichés : filtrez pour voir les autres.",
    'scope.common': "Courants :",
    'est.span': "{a} à {b}",
    'est.h': "{h} h {m}",
    // A running scan: steps, figures, findings so far, pauses.
    'run.ph.index': "Lecture de l'index",
    'run.ph.choose': "Choix des pages",
    'run.ph.download': "Téléchargement des pages",
    'run.ph.analyse': "Analyse",
    'run.progress': "Avancement",
    'run.bar': "Pages téléchargées",
    'run.count': "{done} pages sur {total}",
    'run.rate': "{n} pages par minute",
    'run.meta': "En cours depuis {d}, lancé à {t}.",
    'run.f.index': "{n} captures listées",
    'run.f.choose': "{n} pages, {a} à {b}",
    'run.first': "En attente des premières pages.",
    'run.st.title': "Le site jusqu'ici, année par année",
    'run.st.wait': "Le site s'affiche ici, une couche par année, dès les premières pages lues.",
    'run.st.note': "Une couche par année, d'après les pages déjà lues. Elle s'épaissit à mesure que le scan avance.",
    'run.st.aria': "Dessin en cours : {n} valeurs lues jusqu'ici. Période : {a} à {b}.",
    'run.close': "Vous pouvez fermer cet onglet : le scan continue sur le serveur, et cette adresse vous y ramène.",
    'run.live.label': "Trouvailles jusqu'ici",
    'run.live.h': "{n} valeurs trouvées jusqu'ici, dans {c} catégories",
    'run.live.h1': "{n} valeurs trouvées jusqu'ici, dans une catégorie",
    'run.arc.h': "Requêtes à archive.org en pause",
    'run.arc.p': "Le scan attend environ {d}, puis reprend tout seul. Rien de ce qui a été lu n'est perdu.",
    'run.arc.p0': "Le scan attend, puis reprend tout seul. Rien de ce qui a été lu n'est perdu.",
    'wait.long': "Un grand domaine peut demander une minute ou deux.",
    'run.q.cancel': "Annuler ce scan",
    'run.q.no': "Continuer d'attendre",
    'run.q.pos': "Position dans la file",
    'run.q.of': "{p} sur {n}",
    'run.q.wait': "Attente estimée",
    // Home: the promise, what it does, the preview, the scans.
    'home.promise': "Ce qu'un domaine a publié, puis retiré.",
    'home.sub2': "WayTrace lit les pages que la <a href=\"https://web.archive.org\" target=\"_blank\" rel=\"noopener\">Wayback Machine</a> a gardées d'un domaine et liste ce qu'elles exposaient : e-mails, comptes, sous-domaines, clés et adresses internes, avec leurs dates. Aucune requête n'atteint le domaine.",
    'home.field': "Domaine à analyser",
    'home.sample.h': "Exemples de trouvailles",
    'home.ex.h': "Exemple : un site fictif",
    'home.ex.p': "Une couche par année : ce que le site a publié cette année-là, et ce qu'il en restait ensuite.",
    'home.ex.aria': "Exemple, un site fictif. Période : {a} à {b}. Deux refontes, en 2010 et en 2017, retirent chacune la plupart des anciennes valeurs et en apportent beaucoup de nouvelles. Une clé AWS est publiée en 2015. Un intranet est retiré en 2020.",
    'home.ex.redesign': "Refonte du site",
    'home.ex.leak': "Clé AWS publiée",
    'home.ex.gone': "Intranet retiré",
    'home.st.live': "Encore là",
    'home.st.removed': "Retirée",
    'tier1.LEAK': "Fuite",
    'tier1.PIVOT': "Piste",
    'tier1.CONTEXT': "Contexte",
    'tier1.BACKGROUND': "Décor",
    'tb.cat': "Catégorie",
    'tb.value': "Valeur",
    'tb.first': "Première vue",
    'tb.last': "Dernière vue",
    'tb.state': "État",
    'tb.domain': "Domaine",
    'tb.outline': "Par année",
    'tb.period': "Période",
    'tb.values': "Valeurs",
    'tb.pages': "Pages",
    'tb.status': "État",
    'tb.date': "Scanné",
    'tb.some': "Premières valeurs",
    'tb.acts': "Actions sur le scan",
    'tb.outline_a': "Valeurs relevées chaque année, de {a} à {b}",
    'tb.u_values': "valeurs",
    'tb.u_pages': "pages",
    'home.sample.open': "Ouvrir le rapport d'exemple",
    'home.scans.h': "Mes scans",
    'home.scans.all': "Tout afficher",
    'home.ago': "il y a {a}",
    // My scans: older scans, a failure to load.
    'hist.older': "Afficher les scans plus anciens",
    'hist.empty': "Chaque scan que vous lancez est rangé ici, avec son rapport et ses exports.",
    'hist.error': "La liste des scans n'a pas pu être chargée.",
    'hist.error_p': "Les scans eux-mêmes ne sont pas touchés. Vérifiez que le serveur tourne, puis réessayez.",
    // URL inventory and comparison of two scans.
    'cd.colon': " : ",
    'cd.tab': "Fiches",
    'cd.h': "Fiches",
    'cd.desc': "Deux trouvailles vont sur une même fiche quand elles ont un identifiant commun, ou quand une page dit qu'elles vont ensemble. Des noms qui se ressemblent, jamais : ils sont seulement montrés. Un nom fait une seule fiche, même porté par deux personnes.",
    'cd.all': "Toutes",
    'cd.t.person': "Personnes et comptes",
    'cd.t.org': "Organisations",
    'cd.t.infra': "Infrastructure",
    'cd.t.like': "Noms à comparer",
    'cd.show': "Afficher",
    'cd.k.person': "Personne",
    'cd.k.account': "Compte",
    'cd.k.mail': "Adresse e-mail",
    'cd.k.login': "Identifiant",
    'cd.k.org': "Organisation",
    'cd.k.dom': "Domaine de messagerie",
    'cd.k.company': "Numéro d'entreprise",
    'cd.k.host': "Hôte",
    'cd.k.bucket': "Bucket",
    'cd.k.tag': "Compte de service",
    'cd.find': "Chercher une fiche",
    'cd.find_ph': "un nom, une adresse, un identifiant",
    'cd.none': "Ce scan n'a rien trouvé dont faire une fiche : ni personne, ni compte, ni organisation, ni hôte, ni compte de service.",
    'cd.none_f': "Aucune fiche ne correspond à ces choix.",
    'cd.none_l': "Aucun nom ne se ressemble parmi ces fiches.",
    'cd.c.card': "Fiche",
    'cd.c.kind': "Nature",
    'cd.c.ids': "Aussi dessus",
    'cd.c.first': "Vue dès",
    'cd.c.last': "Vue jusqu'à",
    'cd.c.pages': "Pages",
    'cd.c.captures': "Captures",
    'cd.c.like': "À comparer",
    'cd.c.like_t': "Fiches dont le nom ressemble à celui-ci",
    'cd.sort.ids': "Le plus de trouvailles",
    'cd.sort.name': "Nom",
    'cd.sort.first': "Première apparition",
    'cd.sort.last': "Dernière apparition",
    'cd.sort.captures': "Le plus de captures",
    'cd.sort.like': "Le plus de noms à comparer",
    'cd.more': "et {n} autre(s)",
    'cd.next': "En montrer {n} de plus",
    'cd.back': "Toutes les fiches",
    'cd.gone': "Cette fiche n'est pas dans ce rapport. Elle vient peut-être d'un autre scan du site.",
    'cd.f.seen': "{k}. Du {a} au {b}, sur {p} page(s) et {c} capture(s).",
    'cd.f.dated': "{k}. De {a} à {b}.",
    'cd.f.undated': "{k}. Aucune date connue.",
    'cd.f.job': "Les données structurées d'une page donnent pour fonction : {v}.",
    'cd.f.homonym': "Les pages donnent à ce nom {n} adresses personnelles : une personne, ou plusieurs du même nom.",
    'cd.f.names': "Les liens vers cette adresse donnent plusieurs noms : {v}.",
    'cd.f.wide': "{v} est écrit dans {n} trouvailles de ce rapport : il fait partie du site lui-même, et ne relie rien ici.",
    'cd.f.many': "{n} autres fiches portent le nom {v} : trop pour qu'une ressemblance dise quelque chose.",
    'cd.m.h': "Sur cette fiche",
    'cd.m.value': "Identifiant",
    'cd.m.why': "Raison",
    'cd.m.act': "Décision",
    'cd.m.anchor': "Point de départ de la fiche",
    'cd.how.same': "Identique",
    'cd.how.declared': "Dit par une page",
    'cd.how.reader': "Votre décision",
    'cd.how.name': "Ressemblance",
    'cd.w.acct': "le compte {v}, sur le même service",
    'cd.w.page': "la page {v}, sur le même service",
    'cd.w.login': "l'identifiant {v}, à la lettre près",
    'cd.w.email': "elle porte l'adresse {v}",
    'cd.w.host': "elle porte l'hôte {v}",
    'cd.w.tag': "le compte {v}",
    'cd.w.bucket': "le bucket {v}",
    'cd.w.siren': "le numéro d'entreprise {v}",
    'cd.w.reg': "le numéro d'entreprise {v}",
    'cd.w.vendor': "le même compte, sur le même service",
    'cd.w.dom': "une boîte partagée de {v}",
    'cd.w.gravatar': "cette empreinte est celle de {v}",
    'cd.w.data': "les données structurées d'une page la donnent à {n}",
    'cd.w.link': "un lien vers cette adresse porte le nom {n}",
    'cd.w.site': "{n} donne {v} comme son site, et c'en est une boîte partagée",
    'cd.w.reader': "vous l'avez mise sur cette fiche",
    'cd.both': "{n} capture(s) en commun",
    'cd.both_none': "aucune capture en commun",
    'cd.also': "aussi sur : ",
    'cd.sep': "Retirer",
    'cd.sep_t': "Retirer {v} de cette fiche",
    'cd.l.h': "Noms qui se ressemblent",
    'cd.l.d': "Rien d'autre que le nom ne relie ces fiches. Le nombre de captures qui montrent les deux aide à juger ; il ne prouve rien.",
    'cd.l.card': "Autre fiche",
    'cd.l.how': "Ce qui se ressemble",
    'cd.l.both': "Captures communes",
    'cd.l.full': "les mêmes lettres : {v}",
    'cd.l.initial': "une initiale et le nom : {v}",
    'cd.l.others': "ce pourrait aussi être {v}",
    'cd.unite': "Réunir",
    'cd.unite_t': "Réunir {a} et {b} sur une fiche",
    'cd.not': "Séparer",
    'cd.not_t': "Garder {a} et {b} sur des fiches séparées",
    'cd.r.h': "Fiches liées",
    'cd.r.d': "Liées, mais distinctes : chacune garde sa fiche.",
    'cd.r.how': "Lien",
    'cd.r.org': "les données structurées d'une page donnent {v} pour employeur",
    'cd.r.several': "les pages donnent {v} à plusieurs noms",
    'cd.r.mailbox': "les pages lui donnent {v}, qui n'appartient pas à une personne",
    'cd.r.site': "plusieurs organisations donnent {v} comme leur site",
    'cd.r.at': "une adresse chez {v}",
    'cd.r.other': "{v} est commun aux deux, qui portent deux noms",
    'cd.a.h': "Séparées par vous",
    'cd.a.undo': "Annuler",
    'cd.a.undo_t': "Laisser {v} revenir sur cette fiche",
    'cd.p.h': "Pages",
    'cd.p.d': "Les pages qui montrent au moins une de ses trouvailles. Les dates ouvrent les captures sur web.archive.org.",
    'cd.p.page': "Page",
    'cd.p.old': "Ce scan date d'avant que WayTrace garde les captures de chaque trouvaille : une seule page est connue pour chacune.",
    'cd.u.h': "Réunir avec une autre fiche",
    'cd.u.l': "Son nom ou l'un de ses identifiants",
    'cd.u.none': "Aucune autre fiche n'a ces mots.",
    'cd.where': "Gardé dans ce navigateur seulement, dans le dossier de ce domaine. Rien n'est envoyé, et un lien partagé ne l'emporte pas.",
    'cd.said.unite': "{a} et {b} sont sur une même fiche",
    'cd.said.apart': "{a} et {b} sont séparées",
    'cd.said.undo': "Décision annulée",
    'cd.fd': "Sa fiche",
    'cd.fd_on': "Sur les fiches",
    'note.named': "Nom sur ses liens",
    'note.declared': "Dit par ses données structurées",
    'ph.added': "{n} ligne(s) ajoutée(s)",
    'ph.added_too': "{n} ajoutée(s)",
    'ph.also': "Montrer aussi {n} page(s) où seuls des dates, des compteurs ou l'ordre diffèrent",
    'ph.aside.counters': "{n} ligne(s) au compteur différent",
    'ph.aside.dates': "{n} ligne(s) à la date différente",
    'ph.aside.elsewhere': "{n} ligne(s) déplacée(s)",
    'ph.aside.order': "les mêmes lignes dans un autre ordre",
    'ph.aside.past_end': "{n} ligne(s) au-delà de la fin d'un texte coupé",
    'ph.back': "Toutes les pages modifiées",
    'ph.c.added': "Ajoutées",
    'ph.c.added_t': "Lignes ajoutées dans ce changement",
    'ph.c.captures': "Captures",
    'ph.c.captures_t': "Captures de la page qui ont pu être comparées",
    'ph.c.changes': "Changements",
    'ph.c.changes_t': "Combien de fois le texte a changé d'une capture à la suivante",
    'ph.c.page': "Page",
    'ph.c.removed': "Retirées",
    'ph.c.removed_t': "Lignes retirées dans ce changement",
    'ph.c.shared': "Communes",
    'ph.c.shared_t': "Lignes de ce changement que beaucoup de pages portent, comme un menu ou un pied de page : comptées à part",
    'ph.c.values': "Trouvailles parties",
    'ph.c.values_t': "Trouvailles que la page montrait avant ce changement et plus après",
    'ph.c.when': "Plus grand changement",
    'ph.c.when_t': "Les deux captures entre lesquelles le texte a le plus changé",
    'ph.caps.d': "De la plus ancienne à la plus récente, chacune comparée à la précédente. Une date ouvre la capture sur web.archive.org.",
    'ph.caps.h': "Captures lues",
    'ph.d.aside': "Pas compté comme un changement, montré sur fond neutre : {l}.",
    'ph.d.cut': "Le texte gardé d'une de ces captures s'arrête avant la fin de la page. Ce qui vient après n'est dit ni retiré ni ajouté.",
    'ph.d.fold': "{n} ligne(s) inchangée(s)",
    'ph.d.from': "Du",
    'ph.d.lines': "Les deux textes, ligne par ligne",
    'ph.d.next': "Changement suivant",
    'ph.d.next_s': "Suivant",
    'ph.d.no_text': "Capture du {d} : {w}.",
    'ph.d.nothing': "Rien ne peut être dit de ce qui a été retiré ou ajouté.",
    'ph.d.open': "Ouvrir la capture",
    'ph.d.place': "Changement {i} sur {n}",
    'ph.d.places': "{n} endroit(s)",
    'ph.d.prev': "Changement précédent",
    'ph.d.prev_s': "Précédent",
    'ph.d.same': "Le même texte",
    'ph.d.to': "au",
    'ph.desc': "Le texte de chaque page, comparé d'une capture lue par ce scan à la suivante. Une ligne n'est pas comptée si elle a seulement changé de place, ou si seuls sa date ou son compteur diffèrent : la comparaison la montre quand même, et dit pourquoi.",
    'ph.err': "La comparaison n'a pas pu être lue. Rechargez la page pour réessayer.",
    'ph.f.gone': "L'adresse répond {s} depuis le {d}.",
    'ph.f.last': "Dernière capture listée en réponse 200 : le {d}.",
    'ph.f.of': "Ce scan a lu {n} des {m} captures que l'archive liste pour cette page.",
    'ph.f.read': "Ce scan a lu {n} capture(s) de cette page.",
    'ph.f.redirect': "L'adresse répond par une redirection depuis le {d}.",
    'ph.fd.change': "Ce qui a changé quand elle a été retirée",
    'ph.fd.history': "Ce qui y a changé, capture par capture",
    'ph.fd.page': "Sa page",
    'ph.h': "Pages dont le texte a changé",
    'ph.host': "Lue sur {h}, l'autre sur {g}",
    'ph.k.date': "Capture",
    'ph.k.text': "Texte",
    'ph.k.values': "Trouvailles",
    'ph.l.counters': "compteur seul",
    'ph.l.dates': "date seule",
    'ph.l.elsewhere': "déplacée",
    'ph.l.past_end': "au-delà de ce qui est gardé",
    'ph.loading': "Comparaison des captures…",
    'ph.none.changed': "Aucune page n'a changé entre les captures lues par ce scan.",
    'ph.none.no_text': "Ce scan n'a gardé aucun texte de ses pages : il n'y a rien à comparer.",
    'ph.none.not_completed': "Les pages pourront être comparées une fois le scan terminé.",
    'ph.none.page': "Ce scan n'a lu aucune capture de cette page.",
    'ph.none.period': "Aucune page n'a changé sur ces années.",
    'ph.old': "Ce scan date d'avant que WayTrace garde les lignes d'une page. Ses textes sont comparés phrase par phrase.",
    'ph.open': "Ouvre cette capture sur web.archive.org",
    // Le rapport d'exemple, les indications d'un rapport.
    'demo.note': "Rapport d'exemple. L'entreprise, les personnes, les clés et les captures sont inventées, et rien n'a été demandé à une archive.",
    'demo.source': "Rapport d'exemple de WayTrace",
    'demo.tag': "[DONNÉES INVENTÉES]",
    'demo.out': "Les valeurs de ce rapport sont inventées : une recherche ne trouve rien, ou quelqu'un d'autre.",
    'demo.fav.open': "Ouvrir la date de cette icône dans l'exemple",
    'demo.fav.notkept': "L'exemple ne garde pas de copie de cette icône",
    'demo.ph.open': "Ouvre le texte que l'exemple garde de cette capture",
    'demo.ph.caps.d': "De la plus ancienne à la plus récente, chacune comparée à la précédente. Une date ouvre le texte que l'exemple garde de la capture.",
    'home.try.say': "Une entreprise fictive, vingt ans de pages inventées. Rien à scanner, pas de compte.",
    'hint.states': "Ce que ces états veulent dire",
    'hint.try': "Des recherches sur ce rapport",
    'hint.q.gone': "fuites retirées de leur page",
    'hint.q.id': "tout ce qui porte le même identifiant",
    'hint.q.host': "ce qui a été vu sur {v}",
    'hint.q.year': "fuites apparues en {v}",
    'hint.without': "Sans {f} :",
    'hint.text': "Le filtre des trouvailles cherche dans ce qui a été extrait. Celui-ci lit tout le texte des pages : un nom, un projet, une phrase, tout ce qu'aucune catégorie ne liste.",
    'hint.text_n': "{n} page(s) où chercher.",
    'hint.case': "Triez les trouvailles au fil de la lecture, avec une note si besoin. Tout reste dans ce navigateur, et les exports peuvent le reprendre.",
    'hint.case_keys': "Touches : v, r, x, et c pour la note.",
    'ph.others': "et {n} autre(s)",
    'ph.partial': "La comparaison prenait trop de temps et a été arrêtée : ce qui suit est incomplet.",
    'ph.passed': "{n} capture(s) entre les deux, impossible(s) à comparer",
    'ph.removed': "{n} ligne(s) retirée(s)",
    'ph.rest': "Pas dans la liste : {l}.",
    'ph.rest.captures': "{n} capture(s) sans texte à comparer, sautée(s).",
    'ph.rest.never': "{n} sans texte à comparer",
    'ph.rest.not_compared': "{n} non comparée(s) faute de temps",
    'ph.rest.once': "{n} page(s) lue(s) une seule fois",
    'ph.rest.same': "{n} page(s) au texte toujours identique",
    'ph.run.challenge': "{n} écran(s) anti-robot à la place de la page",
    'ph.run.file': "{n} capture(s) d'un script ou d'un sitemap, au texte non gardé",
    'ph.run.empty': "{n} capture(s) sans texte visible",
    'ph.run.hide': "Masquer",
    'ph.run.limit': "{n} capture(s) au texte non gardé, au-delà de la limite de pages",
    'ph.run.not_recorded': "{n} capture(s) au texte non gardé",
    'ph.run.other_archive': "{n} capture(s) de Common Crawl, au texte non gardé",
    'ph.run.outage': "{n} page(s) de panne à la place de la page",
    'ph.run.same': "{n} capture(s) au même texte",
    'ph.run.shell': "{n} page(s) d'application vide(s)",
    'ph.run.show': "Voir les dates",
    'ph.sort.added': "Le plus de lignes ajoutées",
    'ph.sort.captures': "Le plus de captures",
    'ph.sort.changes': "Le plus de changements",
    'ph.sort.most': "Plus grand changement",
    'ph.sort.page': "Adresse",
    'ph.sort.removed': "Le plus de lignes retirées",
    'ph.sort.values': "Le plus de trouvailles parties",
    'ph.sort.when': "Changement le plus récent",
    'ph.sr.added': "Ajoutée :",
    'ph.sr.removed': "Retirée :",
    'ph.t.aside': "Pas compté comme un changement",
    'ph.t.first': "Première capture lue",
    // A scan kept in one file (scanarchive.js).
    'arc.name': "Archive WayTrace",
    'arc.name_d': "Le scan entier, pour le garder ou l'ouvrir dans un autre WayTrace",
    'arc.save_h': "Enregistrer le scan entier",
    'arc.save_p': "Un seul fichier avec les trouvailles, les captures, les adresses, le texte des pages et les icônes. Ouvert dans un WayTrace, celui-ci ou un autre, il redonne ce rapport avec toutes ses vues, sans rien demander à archive.org.",
    'arc.save_clear': "Le fichier n'est pas chiffré. Les secrets et les données personnelles trouvés par ce scan y sont tels qu'ils ont été lus, et le texte des pages aussi. Ne le donnez qu'à des personnes qui ont le droit de les lire.",
    'arc.case': "Y joindre mon dossier ({n})",
    'arc.case_d': "Vos statuts, vos notes et vos décisions sur les fiches de ce domaine, ceux de ses autres scans compris. Toute personne qui a le fichier peut les lire. Ils sont ajoutés dans ce navigateur, pas envoyés au serveur.",
    'arc.saved': "Le fichier est enregistré.",
    'arc.saved_case': "Le fichier est enregistré, avec votre dossier.",
    'arc.sum': "Somme de contrôle SHA-256, à transmettre par un autre canal. Elle figure aussi dans les détails du scan importé :",
    'arc.import': "Ouvrir un fichier",
    'arc.open_h': "Ouvrir un scan enregistré",
    'arc.open_p': "Un fichier .waytrace, enregistré par cette instance ou une autre. Il est envoyé à ce serveur, qui le vérifie et le range comme un nouveau scan, gardé aussi longtemps que les autres. Rien n'est demandé à archive.org.",
    'arc.open_trust': "Rien ne prouve le contenu d'un tel fichier : son auteur a pu y mettre n'importe quoi. Le rapport indiquera qu'il a été importé.",
    'arc.file': "Fichier",
    'arc.open': "Ouvrir",
    'arc.take': "Ajouter son dossier au mien ({n})",
    'arc.take_d': "Statuts, notes et décisions sur les fiches. Ils restent dans ce navigateur et ne sont pas envoyés au serveur. Les vôtres ne sont pas remplacés.",
    'arc.lost': "Ce fichier porte aussi un dossier, qui n'a pas pu être lu. Le scan peut quand même être ouvert.",
    'arc.case_added': "{n} ajout(s) à votre dossier",
    'arc.checking': "Vérification du fichier…",
    'arc.unread': "Ce navigateur n'a pas pu lire le fichier.",
    'arc.failed': "Le serveur n'a pas répondu. Rien n'a été importé.",
    'arc.at': "Dans le fichier : {w}",
    'arc.imported': "Importé",
    'arc.imported_l': "importé",
    'arc.n.from': "Importé le {d} d'un fichier qui dit avoir été écrit par WayTrace {v} le {e}. Rien ne prouve son contenu, trouvailles comprises.",
    'arc.n.again': "Le scan dont il est tiré était lui-même importé.",
    'arc.n.left': "Valeurs du scan qui n'ont pas pu être écrites dans le fichier : {n}.",
    'arc.n.off': "Laissées de côté, parce que cette instance ne collecte pas ces données personnelles : {c}.",
    'arc.n.sum': "Somme de contrôle du fichier",
    'ce.imported': "Lu dans un fichier importé le {d}, et non dans l'archive : rien ne prouve ce qu'il dit. Somme de contrôle du fichier : {s}",
    'api.not_archivable': "Ce scan ne peut pas être enregistré comme archive.",
    'api.import_busy': "Un autre fichier est en cours d'ouverture sur ce serveur. Réessayez dans un instant.",
    'api.upload_timeout': "Le fichier a mis trop de temps à arriver. Rien n'a été importé.",
    'api.not_allowed': "Connectez-vous pour ouvrir un scan enregistré.",
    'api.not_an_archive': "Ce n'est pas une archive WayTrace. Les fichiers qui s'ouvrent ici finissent par .waytrace ; un export JSON ou HTML ne s'ouvre pas.",
    'api.older_format': "Cette archive a un format ancien que cette version ne lit plus.",
    'api.newer_format': "Cette archive a été écrite par une version plus récente de WayTrace. Mettez cette instance à jour pour l'ouvrir.",
    'api.damaged': "Cette archive est abîmée ou incomplète. Redemandez-la. Rien n'a été importé.",
    'api.too_large': "Ce fichier est plus gros que ce que cette instance accepte.",
    'api.unknown_category': "Cette archive contient une catégorie de trouvailles que cette version ne connaît pas : elle a été écrite par une autre version de WayTrace. Rien n'a été importé.",
    'api.invalid': "Cette archive contient des données qu'aucun scan ne produit. Rien n'a été importé.",
    'ph.tab': "Pages modifiées",
    'ph.u': "versions",
    'ph.u_t': "Ce qui a changé sur cette page, capture par capture",
    'ph.v.before': "déjà vue avant",
    'ph.v.came': "Trouvailles apparues",
    'ph.v.gone': "Trouvailles que la page ne montre plus",
    'ph.v.later': "revue plus tard",
    'ph.v.none': "Aucune trouvaille n'est apparue ni partie avec ce changement.",
    'ph.v.unknown': "Ce scan n'a pas noté quelles captures montrent chaque trouvaille.",
    'ph.values': "{a} partie(s), {b} nouvelle(s)",
    'ph.why.challenge': "un écran anti-robot, pas la page",
    'ph.why.empty': "aucun texte visible",
    'ph.why.limit': "texte non gardé, au-delà de la limite de pages",
    'ph.why.not_recorded': "texte non gardé",
    'ph.why.other_archive': "texte non gardé, lue dans Common Crawl",
    'ph.why.outage': "une page de panne, pas la page",
    'ph.why.shell': "une page d'application vide",
    'urls.tab': "URL",
    'urls.h': "Adresses",
    'urls.desc': "Toutes les adresses du domaine que l'index des captures répertorie, avec ce que le serveur a répondu au fil du temps.",
    'urls.addresses': "adresses",
    'urls.sensitive': "Noms sensibles",
    'urls.downloaded': "Lues par ce scan",
    'urls.downloaded_t': "Adresses dont ce scan a téléchargé et lu une page",
    'urls.sampling.h': "Les retraits ne sont pas visibles dans cet inventaire",
    'urls.sampling.p': "L'index n'a pu donner qu'une capture par adresse : aucune réponse ultérieure ne peut montrer qu'une adresse a disparu.",
    'urls.dropped': "{n} adresses écartées au-delà du plafond ; {k} gardées, les plus parlantes d'abord.",
    'urls.cached': "Construit à partir d'une copie de l'index conservée il y a {a} : les captures faites depuis n'y sont pas.",
    'urls.filters': "Filtres de l'inventaire",
    'urls.q': "partie d'une adresse…",
    'urls.status': "Réponse",
    'urls.any': "tout code",
    'urls.sort.first_seen': "Première capture, la plus ancienne",
    'urls.sort.r_first_seen': "Première capture, la plus récente",
    'urls.sort.last_seen': "Dernière capture, la plus ancienne",
    'urls.sort.r_last_seen': "Dernière capture, la plus récente",
    'urls.sort.r_captures': "Les plus capturées",
    'urls.sort.address': "Adresse",
    'urls.col.addr': "Adresse",
    'urls.col.answers': "Réponses au fil du temps",
    'urls.col.caps': "Captures",
    'urls.proof': "Preuve",
    'urls.proof.ok': "Dernière capture en réponse 200 :",
    'urls.proof.gone': "Puis une capture en réponse {s} :",
    'urls.proof.redirect': "Puis une capture qui redirige depuis cette même adresse :",
    'urls.proof.open': "Ouvrir la capture",
    'urls.read': "lue",
    'urls.read_t': "Téléchargée et lue par ce scan, la dernière fois le {d}",
    'urls.sens_t': "Le nom du chemin correspond à cette règle ; rien n'a été téléchargé pour cela. Un nom sensible servi comme une page est le plus souvent une page d'erreur.",
    'urls.st.removed': "Retirée",
    'urls.st.removed_t': "A répondu 200, puis a été capturée de nouveau avec la réponse 404 ou 410.",
    'urls.st.redirect': "Redirigée",
    'urls.st.redirect_t': "A répondu 200, puis a été capturée de nouveau en redirigeant depuis cette même adresse.",
    'urls.st.live': "Répond encore",
    'urls.st.live_t': "Dernière réponse 200 dans les douze mois qui finissent à la dernière capture du domaine.",
    'urls.st.quiet': "Sans capture depuis le {d}",
    'urls.st.quiet_s': "Sans capture récente",
    'urls.all': "Toutes les adresses",
    'urls.col.kind': "Type",
    'urls.first_t': "Ouvrir la première capture",
    'urls.last_t': "Ouvrir la dernière capture",
    'urls.key.redir': "redirection",
    'urls.key.err': "erreur",
    'urls.y.h': "Captures par année",
    'urls.y.how': "Cliquez une année, ou glissez sur plusieurs, pour lister les adresses capturées alors.",
    'urls.y.tap': "Touchez une année pour lister les adresses capturées alors.",
    'urls.y.say': "{y} : {n} captures",
    'urls.y.n': "{n} captures",
    'urls.y.gone': "{n} adresses retirées",
    'urls.y.gone1': "1 adresse retirée",
    'urls.y.quiet1': "1 a répondu 200 pour la dernière fois",
    'urls.st.quiet_t': "La dernière réponse 200 date de plus d'un an avant la dernière capture du domaine. L'archive ne dit pas qu'elle a disparu.",
    'urls.st.never': "Jamais en 200",
    'urls.st.never_t': "Chaque capture de cette adresse a répondu autre chose que 200.",
    'urls.s.removed': "Retirées",
    'urls.s.live': "Répondent encore",
    'urls.s.gone_quiet': "Sans capture récente",
    'urls.s.never_ok': "Jamais en 200",
    'urls.k.page': "Page",
    'urls.k.document': "Document",
    'urls.k.archive': "Archive",
    'urls.k.script': "Script",
    'urls.k.stylesheet': "Feuille de style",
    'urls.k.image': "Image",
    'urls.k.data': "Données",
    'urls.k.other': "Autre",
    'urls.sens.vcs': "gestion de versions",
    'urls.sens.env': "fichier d'environnement",
    'urls.sens.key_material': "clé",
    'urls.sens.db_dump': "export de base",
    'urls.sens.backup_archive': "archive de sauvegarde",
    'urls.sens.config_backup': "sauvegarde de config",
    'urls.sens.backup_file': "fichier de sauvegarde",
    'urls.sens.config_file': "fichier de config",
    'urls.sens.logs': "journaux",
    'urls.sens.export': "export",
    'urls.sens.info_page': "page d'informations",
    'urls.sens.info_pages': "page d'informations",
    'urls.sens.admin_tools': "outil d'administration",
    'urls.sens.os_artifacts': "fichier système",
    'urls.sens.editor_artifacts': "copie d'éditeur",
    'urls.sens.manifests': "liste de paquets",
    'urls.sens.version_files': "fichier de version",
    'urls.sens.os_artifact': "fichier système",
    'urls.y.quiet': "{n} ont répondu 200 pour la dernière fois",
    'urls.loading': "Lecture de l'inventaire…",
    'urls.nomatch': "Aucune adresse ne correspond à ces filtres.",
    'urls.count': "{n} sur {m} affichées",
    'urls.more': "Afficher plus d'adresses",
    'urls.err': "L'inventaire n'a pas pu être lu.",
    'urls.err.filter': "Le serveur a refusé ces filtres.",
    'urls.none': "Pas d'inventaire d'URL pour ce scan",
    'urls.none.disabled': "Cette instance ne garde aucun inventaire (URL_INVENTORY_MAX vaut 0).",
    'urls.none.no_index': "Scan lancé sur une liste de captures ; le serveur n'a plus d'index du domaine.",
    'urls.none.old_index': "L'index en cache date d'avant les inventaires. Un nouveau scan du domaine en construit un.",
    'urls.none.error': "L'inventaire n'a pas pu être construit pour ce scan.",
    'urls.none.not_completed': "L'inventaire arrive avec le scan terminé.",
    'urls.none.not_recorded': "Ce scan date d'avant les inventaires d'URL.",
    'urls.exp.csv': "URL (CSV)",
    'urls.exp.csv_d': "L'inventaire, une adresse par ligne",
    'urls.exp.txt': "URL (texte)",
    'urls.exp.txt_d': "Une URL archivée par ligne, pour un autre outil",
    'urls.exp.filtered': "avec les filtres en cours",
    'cmp.with': "Comparer",
    'cmp.pick': "Autres scans de ce domaine",
    'cmp.title': "Comparaison de deux scans",
    'cmp.loading': "Comparaison des deux scans…",
    'cmp.before': "Scan le plus ancien",
    'cmp.after': "Scan le plus récent",
    'cmp.pages': "Pages lues",
    'cmp.scan': "Scan",
    'cmp.date': "Fait le",
    'cmp.addr': "Adresses lues",
    'cmp.alone': "Par ce scan seulement",
    'cmp.every': "Toutes les catégories",
    'cmp.sort': "Trier par : {k}",
    'cmp.col.diff': "Différence",
    'cmp.col.seen': "Vue",
    'cmp.col.why': "Ce qui est connu",
    'cmp.one.appeared': "Apparue",
    'cmp.one.disappeared': "Absente",
    'cmp.one.changed': "Changée",
    'cmp.silent': "Afficher {n} valeurs dont un seul scan a lu la page : leur absence ne dit rien.",
    'cmp.silent_x': "Afficher {n} valeurs qu'une différence entre deux versions de WayTrace peut expliquer, et non le site.",
    'cmp.silent_u': "Afficher {n} adresses qu'un seul index répertorie : leur absence ne dit rien.",
    'cmp.span': "Période des pages",
    'cmp.index_last': "Dernière capture",
    'cmp.noreads': "Ce scan date d'avant l'enregistrement des pages lues : les absences ne peuvent pas être distinguées.",
    'cmp.cov.unknown': "On ne sait pas quelles pages chaque scan a lues, pour ces deux scans.",
    'cmp.note': "Les deux scans n'ont pas forcément lu les mêmes pages, et le plus récent peut voir des captures faites depuis. Une valeur absente de l'un n'est jamais dite supprimée : sa ligne dit ce qui en est connu.",
    'cmp.older.before': "Le scan le plus ancien a été fait avec une version antérieure de WayTrace, qui datait et comptait les valeurs autrement. Une valeur n'est dite changée que si une capture que ce scan ne pouvait pas encore voir le montre. Certaines valeurs peuvent n'apparaître que parce que la nouvelle version les reconnaît.",
    'cmp.extractor': "Ces deux scans ont été faits par deux versions de WayTrace qui ne reconnaissent pas les mêmes valeurs. Une valeur qu'un seul des deux possède, sur une page que les deux ont lue, peut venir de là et non du site : elles sont repliées à la fin de chaque liste. Une valeur n'est dite changée que si une capture que le scan le plus ancien ne pouvait pas encore voir le montre.",
    'cmp.older.after': "Le scan le plus récent a été fait avec une version antérieure de WayTrace, qui datait et comptait les valeurs autrement. Une valeur n'est dite changée que si une capture que le scan le plus ancien ne pouvait pas encore voir le montre. Certaines valeurs peuvent n'être absentes que parce que la version antérieure ne les reconnaît pas.",
    'cmp.appeared': "Apparues",
    'cmp.disappeared': "Absentes",
    'cmp.changed': "Changées",
    'cmp.unchanged': "Inchangées",
    'cmp.same': "Aucune trouvaille ne diffère entre les deux scans.",
    'cmp.same_in': "Aucune trouvaille ne diffère dans les catégories cherchées par les deux scans.",
    'cmp.nocommon': "Les deux scans n'ont cherché aucune catégorie en commun.",
    'cmp.ns.h': "Catégories non cherchées",
    'cmp.ns.note': "Leurs valeurs ne sont ni comparées ni comptées ci-dessus.",
    'cmp.ns.before': "Par le scan le plus ancien",
    'cmp.ns.after': "Par le scan le plus récent",
    'cmp.ns.both': "Par aucun des deux",
    'cmp.truncated': "Cette liste est coupée à la limite.",
    'cmp.others': "En afficher {n} de plus",
    'cmp.all': "Afficher jusqu'à 1 000",
    'cmp.abs.newer_than_scan': "postérieure à l'autre scan",
    'cmp.abs.newer_than_scan_t': "Vue pour la première fois après la dernière capture que l'autre scan pouvait voir : il ne pouvait pas la trouver.",
    'cmp.abs.not_reread': "page non relue",
    'cmp.abs.not_reread_t': "L'autre scan n'a pas lu la page où cette valeur a été trouvée. Son absence ne dit rien.",
    'cmp.abs.reread_before': "page relue, captures plus anciennes seulement",
    'cmp.abs.reread_before_t': "L'autre scan a lu cette page, mais seulement à des captures plus anciennes que celles où la valeur apparaît.",
    'cmp.abs.reread_after': "page relue sans la valeur",
    'cmp.abs.reread_after_t': "L'autre scan a lu cette page à une capture aussi récente que la dernière où la valeur apparaît, ou plus tard, et ne l'y a pas trouvée.",
    'cmp.abs.maybe_not_searched': "peut-être pas cherchée",
    'cmp.abs.maybe_not_searched_t': "L'autre scan n'a rien trouvé dans cette catégorie et n'a pas enregistré s'il l'a cherchée, ou il n'a pas cherché une autre catégorie qui la remplit aussi.",
    'cmp.abs.other_extractor': "autre version de WayTrace",
    'cmp.abs.other_extractor_t': "L'autre scan a lu cette page avec une autre version de WayTrace, qui ne reconnaît peut-être pas cette valeur, ou ne la retient plus. Ce n'est pas la preuve d'un changement du site.",
    'cmp.abs.unknown': "impossible à dire",
    'cmp.abs.unknown_t': "Pas de page source, ou un scan d'avant l'enregistrement des pages lues.",
    'cmp.abs.not_listed': "absente de l'autre index",
    'cmp.abs.not_listed_t': "L'index de l'autre scan ne répertorie pas cette adresse : le plus souvent hors de sa fenêtre ou au-delà de son plafond. L'archive supprime rarement des captures.",
    'cmp.f.first_seen': "première vue",
    'cmp.f.last_seen': "dernière vue",
    'cmp.f.occurrences': "captures",
    'cmp.f.met': "occurrences",
    'cmp.f.presence': "présence",
    'cmp.f.state': "état",
    'cmp.f.captures': "captures",
    'cmp.f.last_ok': "dernier 200",
    'cmp.urls.none.before': "Le scan le plus ancien n'a pas d'inventaire d'URL.",
    'cmp.urls.none.after': "Le scan le plus récent n'a pas d'inventaire d'URL.",
    'cmp.urls.none.both': "Aucun des deux scans n'a d'inventaire d'URL.",
    'cmp.err.h': "Ces deux scans ne peuvent pas être comparés",
    'cmp.err.same_scan': "Un scan comparé à lui-même ne montre aucun changement.",
    'cmp.err.different_domains': "Seuls deux scans du même domaine peuvent être comparés.",
    'cmp.err.not_completed': "Seuls des scans terminés peuvent être comparés.",
    'cmp.err.not_found': "L'un des deux scans n'existe pas, ou plus.",
    'cmp.err.expired': "L'un des deux scans a expiré.",
    'cmp.err.error': "La comparaison n'a pas pu être lue.",
    'cmp.back': "Retour au rapport",
    // Common Crawl, a second archive, and its settings.
    'cc.src.h': "Archive",
    'cc.src.wayback': "Wayback Machine",
    'cc.src.commoncrawl': "Common Crawl",
    'cc.src.both': "Les deux",
    'cc.srcs.h': "Ce que chaque archive contient",
    'cc.f.pages': "Pages",
    'cc.f.paths': "Adresses",
    'cc.f.span': "Période",
    'cc.crawls': "{n} collectes lues",
    'cc.crawl': "Collecte",
    'cc.read': "Pages d'index lues",
    'cc.read_v': "{a} sur {b}",
    'cc.usable': "Captures utilisables",
    'cc.partial': "Une partie de l'index de Common Crawl n'a pas été lue ({r}). Le scan lit le reste.",
    'cc.stopped.cc_deadline': "temps alloué à la lecture",
    'cc.stopped.cc_budget': "budget de requêtes du scan",
    'cc.stopped.commoncrawl_paused': "Common Crawl a demandé une pause",
    'cc.stopped.blocked': "Common Crawl a refusé ce serveur",
    'cc.mode.p': "Avec une autre archive que la Wayback Machine, le serveur choisit lui-même les captures : toutes celles qui diffèrent, jusqu'au plafond de cette instance, pour la Wayback Machine, et un nombre plus bas pour Common Crawl. Les profondeurs ne s'appliquent pas ; les mots écartés et les catégories comptent toujours.",
    'cc.sum.p': "Jusqu'à {n} pages archivées parmi lesquelles choisir ; le serveur les sélectionne.",
    'cc.by_archive': "Vue par chaque archive",
    'cc.caps1': "1 capture",
    'cc.caps': "{n} captures",
    'cc.record': "enregistrement Common Crawl",
    'cc.record.open': "Ouvrir l'enregistrement Common Crawl (une recherche dans l'index : Common Crawl ne rejoue pas les pages)",
    'cc.d.read': "Archives lues",
    'cc.d.pages': "Pages Common Crawl lues",
    'cc.d.failed': "Pages Common Crawl non lues",
    'cc.d.dups': "Captures Common Crawl écartées, déjà dans la sélection Wayback",
    'cc.d.requests': "Requêtes à Common Crawl",
    'cc.d.budget': "Budget de requêtes",
    'cc.d.nobudget': "aucun",
    'cc.d.spent': "atteint",
    'cc.d.partial': "Index de Common Crawl lu en partie",
    'cc.failed': "{a} n'a pas pu être lu ({why}) ; le rapport vient de l'autre archive.",
    'cc.search': "La recherche plein texte ne couvre pas les pages Common Crawl de ce scan.",
    'cc.run.paused_h': "Common Crawl a demandé une pause",
    'cc.run.paused': "Ce scan attend environ {d}, puis reprend tout seul.",
    'cc.run.paused0': "Ce scan attend, puis reprend tout seul.",
    'cc.run.slow_h': "Common Crawl répond lentement",
    'cc.run.slow': "Ce scan prend plus de temps.",
    'api.commoncrawl_disabled': "Common Crawl est désactivé sur cette instance : un scan lit la Wayback Machine.",
    'api.selection_unsupported': "Une liste de captures choisies ne fonctionne qu'avec la Wayback Machine.",
    'err.commoncrawl_paused': "Common Crawl a demandé à ce serveur de ralentir et ses requêtes ont été suspendues. Réessayez un peu plus tard.",
    'err.commoncrawl_blocked': "Common Crawl a refusé les connexions de ce serveur.",
    'err.commoncrawl_unreachable': "L'index de Common Crawl a répondu par une erreur, ou trop tard.",
    'err.commoncrawl_disabled': "Ce scan demandait Common Crawl, désactivé sur cette instance avant son lancement.",
    'legal.p7cc': "Quand cette instance propose Common Crawl, un scan peut aussi lire les pages que ses collectes publiques ont conservées : WayTrace lit l'index de Common Crawl et les enregistrements conservés, et n'envoie toujours aucune requête au site analysé. Common Crawl voit alors le domaine et l'adresse de ce serveur. Ces données relèvent des <a href=\"https://commoncrawl.org/terms-of-use\" target=\"_blank\" rel=\"noopener\">conditions d'utilisation de Common Crawl</a>.",
    "Common Crawl: starting request rate towards its index server.": "Common Crawl : débit de départ vers son serveur d'index.",
    "Common Crawl: ceiling of the index request rate.": "Common Crawl : plafond du débit vers l'index.",
    "Common Crawl: starting rate of record downloads.": "Common Crawl : débit de départ des téléchargements d'enregistrements.",
    "Common Crawl: ceiling of the record download rate.": "Common Crawl : plafond du débit des téléchargements d'enregistrements.",
    "Common Crawl: simultaneous record downloads, all scans combined.": "Common Crawl : téléchargements d'enregistrements simultanés, tous scans confondus.",
    "Common Crawl: requests one scan may send, index and records. 0 removes the bound.": "Common Crawl : requêtes qu'un scan peut envoyer, index et enregistrements. 0 retire la limite.",
    "Common Crawl: records downloaded per scan, chosen year by year.": "Common Crawl : enregistrements téléchargés par scan, choisis année par année.",
    "Common Crawl: crawls read per scan, the newest of each year.": "Common Crawl : collectes lues par scan, la plus récente de chaque année.",
    "Common Crawl: index pages read per crawl (about 3000 captures each).": "Common Crawl : pages d'index lues par collecte (environ 3000 captures chacune).",
    "Common Crawl: longest index reading for the scope page; the scan reads the rest.": "Common Crawl : plus longue lecture de l'index pour la page de cadrage ; le scan lit le reste.",
    "Common Crawl: longest index reading within a scan.": "Common Crawl : plus longue lecture de l'index pendant un scan.",
    "Offer Common Crawl as a second archive a scan may read, alone or with the Wayback Machine. Off, nothing is ever asked of Common Crawl.": "Proposer Common Crawl comme seconde archive qu'un scan peut lire, seule ou avec la Wayback Machine. Désactivé, rien n'est jamais demandé à Common Crawl.",
    // Highlights, by the key of their rule: title templates and tips.
    'hl.ch.appeared': "apparu",
    'hl.ch.removed_between': "{t} retiré entre {month} et {by}",
    'hl.ch.seen_until': "{t} vu jusqu'en {month}",
    'hl.leak.api_keys.secret': "{count} clé(s) d'API secrète(s) ({types})",
    'hl.leak.api_keys.secret.tip': "Relevez la période d'exposition et le service qu'elle ouvre ; l'essai est réservé à son propriétaire ou à un audit autorisé. Changez-la si elle est à vous",
    'hl.pivot.api_keys.public': "{count} clé(s) d'API publique(s) ({types})",
    'hl.pivot.api_keys.public.tip': "Les identifiants de SDK frontend et de clients OAuth regroupent les sites d'un même compte",
    'hl.pivot.api_keys.test': "{count} clé(s) d'API de test ({types})",
    'hl.pivot.api_keys.test.tip': "Une clé de test ne lit que les données de test du compte ; le compte auquel elle appartient est la piste",
    'hl.leak.cloud_buckets.sensitive': "{count} fichier(s) cloud sensible(s) ou lien(s) signé(s)",
    'hl.leak.cloud_buckets.sensitive.tip': "Lisez la copie archivée si l'archive en garde une ; une URL signée donnait accès à quiconque l'avait, jusqu'à son expiration",
    'hl.pivot.cloud_buckets.referenced': "{count} espace(s) de stockage cloud",
    'hl.pivot.cloud_buckets.referenced.tip': "Son nom et les objets que les pages lient disent ce qu'il contient ; ses droits ne se vérifient que dans un audit autorisé",
    'hl.leak.connection_strings.credentials': "{count} chaîne(s) de connexion avec mot de passe ({types})",
    'hl.leak.connection_strings.credentials.tip': "Les identifiants étaient dans le HTML archivé : considérez-les compromis, changez-les",
    'hl.pivot.connection_strings.local': "{count} chaîne(s) de connexion au serveur lui-même (localhost), avec mot de passe",
    'hl.pivot.connection_strings.local.tip': "Elle n'ouvre rien de l'extérieur ; le même utilisateur ou mot de passe peut servir ailleurs sur le site",
    'hl.context.connection_strings.examples': "{count} chaîne(s) de connexion d'une documentation (hôte ou mot de passe d'exemple)",
    'hl.context.connection_strings.examples.tip': "Écrites pour être lues : la piste est le logiciel documenté, pas l'identifiant",
    'hl.leak.assigned_secrets': "{count} mot(s) de passe ou secret(s) lisible(s) dans les pages",
    'hl.leak.assigned_secrets.tip': "Lisez la valeur dans la copie archivée : considérez qu'elle a été vue, changez-la partout où elle sert encore",
    'hl.leak.directory_listings': "{count} dossier(s) dont le contenu était listé",
    'hl.leak.directory_listings.tip': "La liste nomme les fichiers du dossier à cette date : cherchez leurs copies archivées",
    'hl.leak.jwt_tokens.sensitive_claims': "{count} jeton(s) JWT contenant des données sensibles",
    'hl.leak.jwt_tokens.sensitive_claims.tip': "Décodez les revendications : utilisateur, rôle, émetteur, expiration. S'en servir est réservé à son propriétaire ou à un audit autorisé",
    'hl.leak.internal_ips': "{count} adresse(s) IP interne(s)",
    'hl.leak.internal_ips.tip': "Des adresses privées écrites dans les pages : elles esquissent le réseau interne à cette date",
    'hl.pivot.subdomains': "{count} sous-domaine(s)",
    'hl.pivot.subdomains.tip': "Cherchez-les dans les journaux de certificats (crt.sh) et sur Shodan ; ce que l'archive liste n'est pas ce qui répond aujourd'hui",
    'hl.pivot.emails.named': "{count} adresse(s) nominative(s) @{domain}",
    'hl.pivot.emails.named.tip': "Recoupez avec HIBP, LinkedIn, les commits GitHub. Le schéma de nommage du personnel permet de deviner les collègues",
    'hl.pivot.emails.personal': "{count} adresse(s) e-mail personnelle(s)",
    'hl.pivot.emails.personal.tip': "Une adresse personnelle publiée par le site : celle de son auteur, ou d'un visiteur (livre d'or, forum, commentaire). Vérifiez sur la capture",
    'hl.leak.endpoints.sensitive_paths': "{count} fichier(s) sensible(s) lié(s)",
    'hl.leak.endpoints.sensitive_paths.tip': "Configuration, dumps et sauvegardes : vérifiez si l'archive garde une copie de chacun",
    'hl.leak.assets.sensitive_paths': "{count} fichier(s) sensible(s) lié(s)",
    'hl.leak.assets.sensitive_paths.tip': "Configuration, dumps et sauvegardes : vérifiez si l'archive garde une copie de chacun",
    'hl.pivot.endpoints.telling_names': "{count} chemin(s) au nom évocateur, à vérifier",
    'hl.pivot.endpoints.telling_names.tip': "Seul le nom le dit : ouvrez la copie archivée pour savoir ce que c'est",
    'hl.pivot.assets.telling_names': "{count} archive(s) au nom évocateur, à vérifier",
    'hl.pivot.assets.telling_names.tip': "Seul le nom le dit : ouvrez la copie archivée pour savoir ce que c'est",
    'hl.pivot.endpoints.routes': "{count} page(s) d'administration, d'API ou de connexion",
    'hl.pivot.endpoints.routes.tip': "Cherchez-les dans l'onglet URL : il donne les réponses archivées de ceux que l'index répertorie",
    'hl.pivot.analytics_trackers': "{count} identifiant(s) de mesure d'audience ({types})",
    'hl.pivot.analytics_trackers.tip': "Le même identifiant sur deux sites est un même compte, sauf identifiant posé par l'hébergeur ou l'outil de création sur tous ses sites ; PublicWWW et BuiltWith trouvent les autres",
    'hl.pivot.persons': "{count} personne(s) nommée(s)",
    'hl.pivot.persons.tip': "À passer dans LinkedIn ou Intelligence X ; confirmez le rôle avec les captures",
    'hl.pivot.technologies.changes': "{count} changement(s) de technologie ({changes})",
    'hl.pivot.technologies.changes.tip': "Datez la migration avec les captures ; cherchez l'ancienne version dans les avis de sécurité publiés",
    'hl.pivot.jwt_tokens': "{count} jeton(s) JWT ({algs})",
    'hl.pivot.jwt_tokens.tip': "Décodez les revendications pour des indices d'utilisateur ou de rôle ; archive.org garde souvent des jetons de débogage",
    'hl.pivot.favicons.changes': "{count} changement(s) d'icône du site",
    'hl.pivot.favicons.changes.tip': "Son empreinte Shodan, si elle a été calculée, est dans le détail de l'icône : cherchez-la sur Shodan (http.favicon.hash) et Censys",
    'hl.pivot.crypto_addresses': "{count} adresse(s) de cryptomonnaie ({types})",
    'hl.pivot.crypto_addresses.tip': "Suivez-la dans un explorateur de blockchain ; même adresse sur plusieurs domaines ⇒ même opérateur",
    'hl.pivot.verification_tags': "{count} code(s) de vérification de domaine ({services})",
    'hl.pivot.verification_tags.tip': "Certains services (google-site-verification) remontent au compte du déclarant",
    'hl.pivot.adsense_ids.publishers': "{count} identifiant(s) AdSense",
    'hl.pivot.adsense_ids.publishers.tip': "Un identifiant d'éditeur regroupe les sites d'un même compte (spyonweb, publicwww), sauf identifiant posé par l'hébergeur ou l'outil de création sur tous ses sites",
    'hl.pivot.hidden_fields': "{count} champ(s) caché(s) de formulaire",
    'hl.pivot.hidden_fields.tip': "Cherchez les jetons CSRF, les états de workflow, les identifiants internes",
    'hl.pivot.js_urls.routes': "{count} adresse(s) sensible(s) dans le JavaScript",
    'hl.pivot.js_urls.routes.tip': "archive.org garde des bundles non minifiés : cherchez-y des routes et la forme de l'API",
    'hl.pivot.github_repos': "{count} dépôt(s) GitHub",
    'hl.pivot.github_repos.tip': "Parcourez les commits et les contributeurs. Le même propriétaire sur deux sites est une piste : regardez à qui les pages attribuent le dépôt",
    'hl.leak.pgp_keys.private': "{count} clé(s) PGP privée(s) publiée(s)",
    'hl.leak.pgp_keys.private.tip': "La clé doit être considérée compromise : révoquez-la. Les messages et fichiers chiffrés pour elle peuvent être lus",
    'hl.pivot.pgp_keys': "{count} référence(s) PGP ({kinds})",
    'hl.pivot.pgp_keys.tip': "Cherchez l'empreinte sur keys.openpgp.org ou Keybase : elle peut nommer son propriétaire",
    'hl.pivot.support_chat': "{count} identifiant(s) de chat ou de support",
    'hl.pivot.support_chat.tip': "Même app_id Intercom, id Crisp ou sous-domaine Zendesk sur plusieurs sites ⇒ même opérateur",
    'hl.pivot.email_marketing': "{count} identifiant(s) d'outil d'e-mailing",
    'hl.pivot.email_marketing.tip': "Un portail HubSpot, une audience Mailchimp, un munchkin Marketo regroupent les sites d'un même compte",
    'hl.pivot.payment_processors': "{count} identifiant(s) de compte de paiement",
    'hl.pivot.payment_processors.tip': "Un numéro de boutique Shopify, un bouton PayPal, un vendeur Paddle réutilisés ailleurs ⇒ même vendeur",
    'hl.pivot.cdn_accounts': "{count} compte(s) d'hébergement de médias",
    'hl.pivot.cdn_accounts.tip': "Un cloud Cloudinary, un espace Contentful, une app Algolia sont propres à un compte ⇒ même opérateur",
    'hl.pivot.mobile_apps': "{count} application(s) mobile(s)",
    'hl.pivot.mobile_apps.tip': "La fiche App Store ou Play donne l'éditeur, les avis et l'historique des versions",
    'hl.pivot.sitemaps_and_robots.disclosures': "{count} fichier(s) security.txt ou ads.txt ({kinds})",
    'hl.pivot.sitemaps_and_robots.disclosures.tip': "security.txt donne le contact pour signaler une faille ; ads.txt les régies autorisées à vendre les espaces du site",
    'hl.pivot.phones': "{count} numéro(s) de téléphone",
    'hl.pivot.phones.tip': "Cherchez le numéro en annuaire inversé ; le même numéro sur deux sites est une piste : regardez à qui les pages l'attribuent",
    'hl.pivot.french_business_ids': "{count} identifiant(s) d'entreprise (SIREN, SIRET, TVA, RCS)",
    'hl.pivot.french_business_ids.tip': "Cherchez l'entreprise dans le registre national (annuaire-entreprises.data.gouv.fr) : dirigeants, adresse, historique",
    'hl.pivot.external_resources.parking': "Domaine en vente ou parqué, de {from} à {to}",
    'hl.pivot.external_resources.parking.tip': "Les pages qui chargent le script d'un service de parking sont celles du vendeur : leurs identifiants, scripts et liens ne sont pas ceux du site",
    'hl.pivot.organizations': "{count} organisation(s) déclarée(s)",
    'hl.pivot.organizations.tip': "Ce que le site déclare lui-même de qui l'exploite et d'où",
    'hl.pivot.addresses': "{count} adresse(s) postale(s)",
    'hl.pivot.addresses.tip': "Ce que le site déclare lui-même de qui l'exploite et d'où",
    'hl.pivot.auth_providers': "{count} compte(s) chez un fournisseur d'identité",
    'hl.pivot.auth_providers.tip': "Le locataire nomme la plateforme d'identité de l'organisation ; sa page de connexion est une piste",
    'hl.pivot.job_boards': "{count} compte(s) sur un site d'emploi",
    'hl.pivot.job_boards.tip': "Les offres nomment des équipes, des outils et parfois des personnes",
    'hl.pivot.bug_bounty_programs': "{count} programme(s) de signalement de failles",
    'hl.pivot.bug_bounty_programs.tip': "Le périmètre du programme liste les actifs que le propriétaire revendique",
    'hl.pivot.captcha_providers.sitekeys': "{count} clé(s) de captcha",
    'hl.pivot.captcha_providers.sitekeys.tip': "Une clé de site est propre à un compte : la même clé sur un autre site, le même propriétaire",
    'hl.pivot.social_profiles': "{count} profil(s) social(aux)",
    'hl.pivot.social_profiles.tip': "Les comptes vers lesquels le site renvoie ; le même sur deux sites est une piste : regardez à qui les pages l'attribuent",
    'hl.leak.html_comments.credentials': "{count} commentaire(s) HTML avec des identifiants de connexion",
    'hl.leak.html_comments.credentials.tip': "Laissé dans le source de la page : considérez l'identifiant vu, et changez-le s'il est à vous",
    'hl.pivot.html_comments.notes': "{count} commentaire(s) laissé(s) par les développeurs",
    'hl.pivot.html_comments.notes.tip': "Les notes de développeur nomment des environnements, des chemins et des comptes que la page ne montre pas",
    'hl.leak.linked_documents.sensitive': "{count} document(s) sensible(s)",
    'hl.leak.linked_documents.sensitive.tip': "Listes de mots de passe, exports de clients, fichiers confidentiels : lisez la copie archivée",
    'hl.pivot.linked_documents.telling_names': "{count} document(s) au nom évocateur, à vérifier",
    'hl.pivot.linked_documents.telling_names.tip': "Seul le nom le dit : ouvrez la copie archivée pour savoir ce que c'est",
    'hl.context.emails.generic': "{count} adresse(s) générique(s) @{domain}",
    'hl.context.emails.generic.tip': "Des boîtes fonctionnelles : les services que le site expose",
    'hl.context.linked_documents': "{count} document(s) en lien",
    'hl.context.linked_documents.tip': "Les métadonnées des documents (auteur, logiciel, dates) nomment souvent des personnes",
    'hl.context.status_pages': "{count} page(s) de statut",
    'hl.context.status_pages.tip': "L'historique des incidents date les pannes et les migrations",
    'hl.context.http_headers': "{count} en-tête(s) HTTP",
    'hl.context.http_headers.tip': "Versions du serveur et du framework au moment de la capture",
    'hl.context.iframe_sources': "{count} contenu(s) intégré(s) (iframe)",
    'hl.context.iframe_sources.tip': "Les services intégrés dont le site dépendait",
    'hl.context.html_titles': "{count} titre(s) de page",
    'hl.context.html_titles.tip': "Les titres datent les changements de nom et de vocation du site",
    'hl.context.internal_ips.loopback': "{count} adresse(s) locale(s) (127.0.0.1, localhost)",
    'hl.context.internal_ips.loopback.tip': "Le plus souvent un tutoriel ou une URL de développement restée dans la page ; le port et le chemin disent lequel",
    'hl.context.internal_ips.defaults': "{count} adresse(s) par défaut ou donnée(s) en exemple",
    'hl.context.internal_ips.defaults.tip': "Réglages d'usine et exemples : la page explique un réseau, elle ne décrit pas celui du propriétaire",
    'hl.context.hosting': "Hébergement : {providers}",
    'hl.context.hosting.tip': "Identifie le fournisseur d'infrastructure ; oriente la suite",
    'hl.context.cookie_consent': "Bandeau cookies : {platforms}",
    'hl.context.cookie_consent.tip': "L'identifiant de compte (quand il est présent) regroupe les sites d'un même opérateur",
    'hl.context.rss_feeds': "{count} flux RSS",
    'hl.context.rss_feeds.tip': "Les flux donnent le rythme de publication et les auteurs ; recoupez avec les personnes",
    'hl.context.sitemaps_and_robots': "{count} fichier(s) sitemap, robots.txt ou humans.txt ({kinds})",
    'hl.context.sitemaps_and_robots.tip': "Les sitemaps énumèrent la structure du site ; humans.txt expose parfois l'équipe",
    // Older scans only: the rule is gone, their reports keep the line.
    'hl.background.outreach': "Sur le web : {profiles} profil(s) social(aux), {links} lien(s) externe(s)",
    'hl.background.outreach.tip': "Utile pour confirmer un profil et dater des contenus",
    'hl.leak.source_code_leaks': "{count} extrait(s) de code serveur visible(s)",
    'hl.leak.source_code_leaks.tip': "Le serveur a envoyé son code au lieu de l'exécuter : la copie archivée montre ses identifiants, ses chemins et ses sources de données",
    'hl.pivot.source_code_leaks.includes': "{count} inclusion(s) serveur non exécutée(s)",
    'hl.pivot.source_code_leaks.includes.tip': "Chacune nomme un fichier du serveur ; son chemin montre l'organisation du site",
    'hl.leak.url_credentials': "{count} mot(s) de passe ou jeton(s) écrit(s) dans une adresse web",
    'hl.leak.url_credentials.tip': "Quiconque a lu la page pouvait se connecter : relevez l'hôte et la période, et changez l'accès s'il est à vous",
    'hl.leak.error_messages': "{count} message(s) d'erreur affiché(s) par le site",
    'hl.leak.error_messages.tip': "Le message nomme des fichiers, des comptes et des versions du serveur à cette date",
    'hl.context.error_messages.quoted': "{count} message(s) d'erreur cité(s) dans une page",
    'hl.context.error_messages.quoted.tip': "Cité dans un article ou une documentation : il concerne le logiciel, pas forcément ce serveur",
    'hl.leak.server_paths.accounts': "{count} chemin(s) serveur avec un nom de compte",
    'hl.leak.server_paths.accounts.tip': "Le nom de compte d'un hébergement ou de la machine d'un développeur : cherchez-le avec le nom d'hôte, dans les fuites et l'historique de code",
    'hl.leak.internal_hosts': "{count} nom(s) de machine interne",
    'hl.leak.internal_hosts.tip': "Le nom d'une machine que personne ne joint de l'extérieur : son rôle, et le domaine interne, que des certificats et d'autres fuites peuvent montrer aussi",
    'hl.pivot.company_registrations': "{count} numéro(s) d'entreprise dans un registre européen",
    'hl.pivot.company_registrations.tip': "Cherchez l'entreprise dans le registre de son pays : dirigeants, adresse, anciens noms",
    'hl.pivot.server_paths': "{count} chemin(s) serveur",
    'hl.pivot.server_paths.tip': "L'organisation du serveur : son panneau, sa racine web, l'emplacement de ses fichiers",
    'hl.leak.sensitive_paths': "{count} lien(s) vers un fichier secret ou une sauvegarde",
    'hl.leak.sensitive_paths.tip': "Vérifiez si l'archive garde une copie du fichier lui-même",
    'hl.pivot.sensitive_paths': "{count} lien(s) vers un journal, un fichier oublié ou une page d'administration",
    'hl.pivot.sensitive_paths.tip': "Journaux, restes d'éditeur, phpinfo et outils d'admin décrivent le serveur aux dates des captures",
    'hl.context.sensitive_paths': "{count} lien(s) vers un fichier de version",
    'hl.context.sensitive_paths.tip': "Les manifestes de dépendances et les changelogs donnent des versions ; datez-les avec les captures",
    'hl.pivot.cms_components': "{count} version(s) de modules de CMS",
    'hl.pivot.cms_components.tip': "Cherchez chaque version dans le changelog de l'éditeur et dans les avis de sécurité publiés : les dates disent combien de temps elle a été exposée",
    'hl.context.cms_components': "{count} module(s) de CMS sans version",
    'hl.context.cms_components.tip': "Les extensions et thèmes du site : les dates disent quand chacun est arrivé et parti",
    'hl.context.js_libraries': "{count} version(s) de bibliothèques JavaScript",
    'hl.context.js_libraries.tip': "Les dates de chaque version datent les refontes du site ; cherchez les anciennes dans les avis de sécurité publiés",
    'hl.pivot.external_resources.scripts': "{count} site(s) tiers d'où viennent des scripts",
    'hl.pivot.external_resources.scripts.tip': "Un script s'exécute avec les droits de la page : vérifiez que chaque hôte appartient toujours au fournisseur (un domaine expiré peut être racheté), et quand chacun est arrivé et parti",
    'hl.context.external_resources': "{count} site(s) tiers d'où viennent images, styles ou médias",
    'hl.context.external_resources.tip': "Les fournisseurs dont le site dépendait : polices, images, lecteurs",
    'hl.pivot.csp_sources': "{count} site(s) autorisé(s) par la politique de sécurité (CSP)",
    'hl.pivot.csp_sources.tip': "La politique nomme des API, des sites intégrés, des fournisseurs de paiement et de connexion qu'aucune page ne montre ; un point de rapport nomme un compte",
    'hl.context.csp_sources': "{count} règle(s) générale(s) de la politique de sécurité (CSP)",
    'hl.context.csp_sources.tip': "« unsafe-inline » et les jokers disent à quel point la politique était stricte",
    'hl.pivot.related_domains': "{count} autre(s) domaine(s) que le site déclare comme sien(s)",
    'hl.pivot.related_domains.tip': "Ses autres noms, ses sites par pays, la marque vers laquelle il a migré : analysez-les aussi",
    'hl.context.related_domains.redirects': "{count} domaine(s) de redirection",
    'hl.context.related_domains.redirects.tip': "Une redirection dans un script peut être conditionnelle (bouton de partage, campagne) : confirmez avec les captures",
    'hl.context.related_domains.cited': "{count} domaine(s) cité(s) ou autorisé(s) par le site",
    'hl.context.related_domains.cited.tip': "Cité, pas revendiqué : annuaire, fédération ou fournisseur autorisé par le site, parfois un site frère. Confirmez avec les captures",
    'hl.pivot.microsoft365_tenants': "{count} compte(s) Microsoft 365",
    'hl.pivot.microsoft365_tenants.tip': "Le nom et l'id du locataire ouvrent le Microsoft 365 de l'organisation : domaine de connexion, SharePoint, Teams",
    'hl.pivot.baas_configs': "{count} projet(s) Firebase, Supabase ou équivalent",
    'hl.pivot.baas_configs.tip': "Un audit autorisé vérifie les règles d'accès de la base et du stockage du projet ; le même id sur un autre site est le même propriétaire",
    'hl.leak.cloud_resource_ids': "{count} numéro(s) de compte AWS ou tunnel(s) de développement",
    'hl.leak.cloud_resource_ids.tip': "Un numéro de compte délimite toutes les ressources AWS du propriétaire ; un tunnel pointait vers la machine d'un développeur",
    'hl.pivot.cloud_resource_ids': "{count} identifiant(s) de ressource cloud",
    'hl.pivot.cloud_resource_ids.tip': "La ressource exacte et sa région ; le même id sur un autre site est le même compte",
    'hl.pivot.affiliate_ids': "{count} identifiant(s) d'affiliation",
    'hl.pivot.affiliate_ids.tip': "Cherchez l'id sur d'autres sites (PublicWWW, archives) : les sites qui le partagent partagent un bénéficiaire",
    'hl.pivot.gravatar_hashes.matched': "{count} avatar(s) lié(s) à une adresse du scan",
    'hl.pivot.gravatar_hashes.matched.tip': "L'avatar est celui de cette adresse : son profil Gravatar peut nommer la personne et ses autres sites",
    'hl.context.gravatar_hashes': "{count} avatar(s) Gravatar",
    'hl.context.gravatar_hashes.tip': "Opaque tant qu'aucune adresse trouvée ne donne cette empreinte",
    'hl.pivot.usernames': "{count} nom(s) d'utilisateur",
    'hl.pivot.usernames.tip': "Un identifiant n'est pas un nom affiché : le même sur un autre site, dans une fuite ou dans un historique de commits les relie à une personne",
    'hl.pivot.bank_details': "{count} coordonnée(s) bancaire(s) (IBAN, BIC)",
    'hl.pivot.bank_details.tip': "Le même compte ailleurs est le même bénéficiaire ; le code banque nomme la banque",
    'hl.pivot.invite_links': "{count} lien(s) d'invitation (groupe, espace, réunion)",
    'hl.pivot.invite_links.tip': "Une invitation permanente peut encore ouvrir l'espace : ses membres et son historique sont la piste (vérification autorisée seulement)",
    'hl.pivot.messaging_handles': "{count} compte(s) de messagerie",
    'hl.pivot.messaging_handles.tip': "Les anciens identifiants ressortent dans les fuites et les forums de l'époque ; un numéro est aussi un téléphone",
    'hl.pivot.shared_documents': "{count} document(s) partagé(s) par lien",
    'hl.pivot.shared_documents.tip': "La page a disparu, le document souvent pas : vérifiez si le lien l'ouvre encore (vérification autorisée seulement)",
    'hl.pivot.paste_and_file_hosting': "{count} lien(s) vers un site de partage de texte ou de fichiers",
    'hl.pivot.paste_and_file_hosting.tip': "Ce qui n'est pas allé sur le site est allé là : l'archive peut garder le paste ou la page de dépôt",
    'hl.pivot.darknet_addresses.declared': "{count} service(s) .onion du site",
    'hl.pivot.darknet_addresses.declared.tip': "Le site déclare ce service caché comme le sien : même opérateur, autre public",
    'hl.pivot.darknet_addresses': "{count} adresse(s) .onion ou identifiant(s) de contenu",
    'hl.pivot.darknet_addresses.tip': "Les liens onion et I2P, les ids IPFS et les empreintes magnet survivent à la page : cherchez-les",
    // Lot 3 (3.3): the owner an identifier names, and the other scan in time.
    'pv.k.gcp_project': "Projet Google",
    'pv.k.sentry_org': "Organisation Sentry",
    'pv.k.slack_team': "Espace Slack",
    'pv.k.telegram_bot': "Bot Telegram",
    'xs.rel.both': "en même temps : {a} à {b}",
    'xs.rel.month': "le même mois : {a}",
    'xs.rel.after': "ici jusqu'en {a}",
    'xs.rel.before': "ici à partir de {a}",
    // The report on screen.
    'rp.cat.unsearched': "Ce scan n'a pas cherché cette catégorie.",
    'rp.cat.none_read': "Rien trouvé dans cette catégorie sur les pages lues.",
    'rp.cat.none': "Rien trouvé dans cette catégorie.",
    'rp.empty.cats': "WayTrace a cherché dans {c} catégories sur {n} page(s) archivée(s) et n'a rien trouvé à extraire.",
    'rp.empty.cat1': "WayTrace a cherché dans une catégorie sur {n} page(s) archivée(s) et n'a rien trouvé à extraire.",
    'rp.empty.any': "WayTrace n'a rien trouvé à extraire sur {n} page(s) archivée(s).",
    'rp.empty_cats': "catégories vides",
    'rp.empty_cat1': "catégorie vide",
    'rp.empty_cat1_s': "catégorie vide (cherchée)",
    'rp.unread.blocked': "{n} des {m} pages choisies n'ont pas été lues : archive.org refusait les requêtes.",
    'rp.unread.blocked1': "{n} des {m} pages choisies n'a pas été lue : archive.org refusait les requêtes.",
    'rp.unread.cut': "{n} des {m} pages choisies n'ont pas été lues : archive.org coupait la connexion.",
    'rp.unread.cut1': "{n} des {m} pages choisies n'a pas été lue : archive.org coupait la connexion.",
    'rp.index_partial': "L'index de ce domaine n'a été lu qu'en partie : des adresses et des sous-domaines peuvent manquer.",
    'rp.tl.firsts': "Premières vues",
    'pres.say.live_elsewhere': "Encore sur l'une de ses pages le {d}, dernière capture de celle-ci listée en réponse 200.",
    'rp.col.occs': "Occurrences",
    'rp.index_only': "vu dans l'index",
    'rp.index_only.say': "Vu seulement dans l'index des captures : aucune page lue ne le montre, et rien ne dit ce qu'il est devenu.",
    'pres.say.unread_elsewhere': "Vue ailleurs jusqu'en {l}, absente de l'une de ses pages le {d}, à la dernière lecture de celle-ci. {n} capture(s) plus récente(s) non lue(s).",
    // Exports, the case file, the cards and the links out of the report.
    'pv.l.name_state': "le nom cherché ; un service de l'État",
    'pv.l.place_state': "le lieu cherché ; un service de l'État",
    'ce.seen_mo': "Vue la première fois en {a}, la dernière en {b}",
    'ce.seen_m1o': "Vue en {a}",
    'cf.lost': "{n} décision(s) sur des valeurs que ce scan n'a pas",
    'cf.full': "Non gardé : ce navigateur garde au plus {e} décisions et {l} liens entre fiches par domaine.",
    'cf.damaged': "Ce que ce navigateur avait enregistré pour ce domaine n'a pas pu être lu. Une copie en est mise de côté avant que rien de neuf n'y soit écrit.",
    'ce.read_files_c': "En plus, {n} capture(s) de fichiers du site : scripts, robots.txt, sitemaps",
    'ce.read_same_n': "{n} capture(s) n'ont pas été téléchargées : l'index leur donne le même contenu qu'à une autre, qui l'a été",
    'ce.read_same_n1': "{n} capture n'a pas été téléchargée : l'index lui donne le même contenu qu'à une autre, qui l'a été",
    // The way to a first report: home, scope, a running scan, the history.
    'scan.older_reading': "Déjà scanné, avec une version antérieure de WayTrace. « Scanner plus » le relit avec celle-ci.",
    'poll.missed': "Le serveur ne répond pas. Cette page réessaie toutes les 3 secondes.",
    // Said by every build when a request fails (_netErrorText).
    'Network error. Try again.': 'Erreur réseau. Réessayez.',
    // 3.3, lot 1: between which two captures a value appeared.
    'fd.first.absent': "absente le {d}",
    'fd.first.page': "première lecture de cette page",
    'ce.appeared': "Apparue entre le {a} (capture sans) et le {b} (capture avec)",
    // Lot 2: the proof, the table and whole values, copied.
    'cp.proof': "Copier la preuve",
    'cp.proof.short': "Preuve",
    'cp.proofs': "Copier les preuves",
    'cp.proofs.short': "Preuves",
    'cp.proof.ok': "Preuve copiée",
    'cp.proofs.ok': "{n} preuves copiées",
    'cp.cat': "Catégorie :",
    'cp.c.first': "Première capture :",
    'cp.c.last': "Dernière capture :",
    'cp.c.only': "Seule capture :",
    'cp.c.dated': "Capture datée :",
    'cp.c.state': "Preuve de l'état :",
    'cp.by': "Relevé par {v} le {d}",
    'cp.by_scan': "Relevé par {v} le {d}, scan du {s}",
    'cp.table': "Copier le tableau",
    'cp.table.ok': "Tableau copié : {n} ligne(s)",
    'cp.col.capture': "Dernière capture",
    // Lot 4: the watched terms looked for in the reader's scans (watch.js).
    'tm.mine.go': "Chercher dans mes scans",
    'tm.mine.go_d': "Compare les termes de cette affaire aux e-mails, téléphones, personnes, sociétés, comptes et identifiants de vos derniers scans. Ces valeurs sont apportées dans ce navigateur ; les termes ne sont pas envoyés.",
    'tm.mine.n': "{n} dans vos scans",
    'tm.mine.n1': "{n} dans vos scans",
    'tm.mine.none': "Absent des valeurs comparées",
    'tm.mine.of': "Comparé aux e-mails, téléphones, personnes, sociétés, comptes et identifiants de vos {n} scans.",
    'tm.mine.of1': "Comparé aux e-mails, téléphones, personnes, sociétés, comptes et identifiants de votre scan.",
    'tm.mine.cut': "Comparé aux e-mails, téléphones, personnes, sociétés, comptes et identifiants de vos {n} derniers scans, pas à ceux des plus anciens.",
    'tm.mine.empty': "Vous n'avez aucun scan à comparer.",
    'tm.mine.failed': "Vos scans n'ont pas pu être lus. Vérifiez que le serveur tourne, puis recommencez.",
    // 3.3, lot 5: the log by capture, page gone counted under its own name.
    'tl.ev.first': "Première lecture",
    'tl.ev.n': "Valeurs",
    'tl.ev.cats': "Catégories",
    // Lot 6 (3.3): the search of the text of the pages, by address.
    'rp.text.a1': "1 adresse",
    'rp.text.a': "{n} adresses",
    // Lot 10: the details of a scan count its own requests; the pauses are the server's.
    'rp.d.refusals_server': "Refus reçus par le serveur pendant ce scan",
    'rp.d.pauses_server': "Pauses de toutes les requêtes du serveur pendant ce scan",
    // Lot 11: a scan kept in the queue while archive.org is paused.
    'run.held.h': "En attente d'archive.org",
    'run.held.at': "Reprise vers {t} au plus tôt ({why})",
    'run.held.alone': "Ce scan partira seul.",
    'run.held.asked': "pause demandée par archive.org",
    'run.held.own': "pause décidée par WayTrace après des échecs",
    'run.held.block': "archive.org refuse les connexions de ce serveur",
    // Lot 7 (3.3): security.txt and ads.txt among the files of the site.
    'sf.security1': "{n} security.txt",
    'sf.securitys': "{n} security.txt",
    'sf.ads1': "{n} ads.txt",
    'sf.adss': "{n} ads.txt",
    'sf.kind.security': "security.txt",
    'sf.kind.ads': "ads.txt",
    'sf.mark.security': "dans security.txt",
    'sf.mark.ads': "dans ads.txt",
    'sf.unlisted': "L'index gardé sur ce serveur a été lu avant que {k} y soient listés. Il n'est pas redemandé pour cela : aucun n'est lu avant son renouvellement, au bout de six heures.",
    'kw.sitemaps_and_robots.security': "security.txt",
    'kw.sitemaps_and_robots.ads': "ads.txt",
    'kw.pgp_keys.url': "adresse de la clé",
    'kw.pgp_keys.fingerprint': "empreinte",
    'kw.pgp_keys.keyserver': "serveur de clés",
    'note.relationship': "Relation",
    'note.expires': "Expire le",
    'note.sellers': "Vendeurs",
    'note.cited': "Citée",
    'hl.pivot.sitemaps_and_robots.security': "security.txt : contact {contacts}",
    'hl.pivot.sitemaps_and_robots.security.tip': "Ce que le site donnait pour signaler une faille à ces dates ; la clé et les autres adresses du fichier sont dans leurs catégories",
    'hl.pivot.sitemaps_and_robots.ads': "ads.txt : {count} vendeur(s) autorisé(s)",
    'hl.pivot.sitemaps_and_robots.ads.tip': "Un compte AdSense n'est celui du site que si ses pages le montrent aussi ; les autres peuvent être ceux de sa régie",
    // Lot 12: the rail during a filter, the order of the table.
    'rp.rail.unmatched': "{n} sans correspondance",
    'rp.rail.empty1': "catégorie vide (cherchée)",
    'rp.sort.level': "Niveau, puis captures",
    'rp.sort.level_cat': "Niveau, puis catégorie",
    'rp.col.src': "Source",
  },
};

function t(key) {
  if (LANG === 'fr' && I18N.fr[key] !== undefined) return I18N.fr[key];
  if (I18N_EN[key] !== undefined) return I18N_EN[key];
  return key;  // most keys are their own English text
}

function _i18nApplyAttr(attr, prop) {
  document.querySelectorAll('[' + attr + ']').forEach(el => {
    const k = el.getAttribute(attr);
    const cacheKey = 'i18nOrig_' + attr.replace(/[^a-z]/gi, '');
    if (el.dataset[cacheKey] === undefined) {
      el.dataset[cacheKey] = prop === 'innerHTML' ? el.innerHTML
        : (prop === 'textContent' ? el.textContent : (el.getAttribute(prop) || ''));
    }
    const fr = LANG === 'fr' ? I18N.fr[k] : undefined;
    const val = fr !== undefined ? fr : el.dataset[cacheKey];
    if (prop === 'innerHTML') el.innerHTML = val;
    else if (prop === 'textContent') el.textContent = val;
    else el.setAttribute(prop, val);
  });
}

function applyI18n() {
  try { applyThemeLabel(); } catch (_) {}
  _i18nApplyAttr('data-i18n', 'textContent');
  _i18nApplyAttr('data-i18n-html', 'innerHTML');
  _i18nApplyAttr('data-i18n-ph', 'placeholder');
  _i18nApplyAttr('data-i18n-title', 'title');
  _i18nApplyAttr('data-i18n-aria', 'aria-label');
  // A waiting line (patienceStart): data-i18n would take its English from the
  // text it held first, French on a page opened in French.
  document.querySelectorAll('[data-wait]').forEach(el => { el.textContent = t(el.dataset.wait); });
  // The contents rail copies the heading text, so it has to be rebuilt after a
  // language switch or it keeps the previous language.
  if (document.getElementById('view-changelog')?.classList.contains('active')) renderChangelogPage();
  // The status line under the home page is written by renderHomeStatus, not by
  // a data-i18n attribute, so it kept the previous language until the next poll.
  if (_lastSvc) { try { renderHomeStatus(_lastSvc, _lastArc || {}); } catch (_) {} }
  // On a touch screen there is no Enter key to press.
  const _hh = document.querySelector('.home-hint');
  if (_hh && window.matchMedia && matchMedia('(hover: none) and (pointer: coarse)').matches) _hh.innerHTML = t('home.hint_touch');
  if (document.getElementById('view-home')?.classList.contains('active')) { _homeExtrasAt = 0; renderHomeExtras(); }
  const _hv = document.getElementById('home-ver');
  if (_hv && !_hv.hidden) _renderVerPop((_hv.querySelector('.home-ver-n').textContent || '').replace(/^v/, ''));
}

function setLang(l) {
  LANG = (l === 'fr') ? 'fr' : 'en';
  try { localStorage.setItem('wt_lang', LANG); } catch (_) {}
  document.documentElement.lang = LANG;
  applyI18n();
  document.documentElement.classList.remove('i18n-wait');   // see the <head> of index.html
  // The language lived behind a palette icon, so changing it meant guessing
  // that a paintbrush also held languages. The code shows on the button now,
  // which costs no extra control in a bar that was deliberately thinned out.
  // A code, not a flag: a flag is a country, and French is not only France.
  try {
    const lb = document.getElementById('pref-lang');
    if (lb) lb.textContent = LANG.toUpperCase();
    const pb = document.getElementById('lang-btn');
    if (pb) {
      // The code on the button says where you are, the label says where the
      // click takes you. Written in the target language, because someone who
      // cannot read the current one still has to understand the way out.
      const name = LANG === 'fr' ? 'Switch to English' : 'Passer en français';
      pb.setAttribute('aria-label', name);
      pb.setAttribute('title', name);
    }
  } catch (_) {}
  // The browser tab kept its English title in a French interface. An instance
  // that set its own name owns the title, so only touch the default one.
  _defaultTitle();
  // Re-render the few dynamic strings that JS sets directly.
  try {
    const adv = document.getElementById('scope-adv');
    if (adv && adv.style.display !== 'none' && typeof _scopeRelabel === 'function') {
      _scopeRelabel();         // depth cards, lists, summary, toggle
    }
  } catch (_) {}
  // Category pickers carry JS-built labels + count summaries: refresh them so
  // a language switch relabels the categories and the "N of M" counts.
  try {
    const setupView = document.getElementById('view-setup');
    if (setupView && setupView.classList.contains('active') && _setupState.choices) {
      renderCatPicker($('setup-cats'), _setupState.catsSet, _setupState.choices, function () {});
      setupOnContact();
    }
    if (_scopeCatState && $('scope-cats')) {
      renderCatPicker($('scope-cats'), _scopeCatState.set, _scopeCatState.choices, _updateScopeCatSummary);
      _updateScopeCatSummary();
    }
  } catch (_) {}
  try { relocalizeActiveView(); } catch (_) {}
}
/* applyI18n only repaints elements carrying data-i18n, so a view that builds
   its strings in JS keeps whatever language it was first rendered in. The
   list above grew one entry per view somebody happened to notice, and the two
   largest, the report and the history, were never on it: switching to English
   on a report left every category label, every description and every tab in
   French. Re-render whatever is on screen instead of naming widgets one by
   one. The scope form is deliberately not in here, rebuilding it would throw
   away a configuration the person is in the middle of. */
function relocalizeActiveView() {
  const active = document.querySelector('.view.active');
  if (!active) return;
  // A scan lands in view-results when it completed and in view-scan-public
  // while it is queued, running, cancelled or failed. Both are renderPublicScan.
  if (active.id === 'view-scan-public' && !_lastScanPayload) {
    // Nothing behind this view but the "no such scan" copy, which is built in
    // JS like the rest and so kept the language it first rendered in. Or
    // nothing yet: a scan still loading is not one that does not exist.
    if (_noScanShown) _noScanShown();
    return;
  }
  if ((active.id === 'view-results' || active.id === 'view-scan-public')
      && _lastScanPayload) {
    // The running scaffold is deliberately built once and kept alive so the
    // spinner and the bar do not restart on every poll. That also means its
    // phase chips and its Wayback credit keep the language they were built
    // in, so a switch has to drop it and let renderPublicScan rebuild. A
    // one-off stutter on an explicit language change is a fair price.
    const runLive = document.querySelector('#public-scan-body .pub-run-live, #public-scan-body .pub-queue');
    if (runLive) runLive.remove();
    // Put the reader back exactly where they were: same open category, same
    // filter, same presence tab. A relabel must not also lose their place.
    const keep = Object.assign({}, report2State), detail = _r2.job && document.body.classList.contains('fd-open') ? _r2.openIdx : null;
    renderPublicScan(_lastScanPayload);
    if (_r2 && _r2.job) {
      Object.assign(report2State, keep);
      renderReport2(_r2.info, _r2.findings, _r2.job);
      // The detail beside the list too: it closes with the report drawn again.
      if (detail != null && _r2.findings[detail]) { openFindingDrawer(_r2.findings[detail].id); _lastFocusBeforeDrawer = null; }
    }
    return;
  }
  if (active.id === 'view-history' && typeof renderMyScans === 'function') {
    renderMyScans();
  }
  // Drawn by JS, and never on this list: they kept their first language.
  if (active.id === 'view-themes') { const l = $('themes-display'); if (l) l.innerHTML = Display.form(t); }
  if (active.id === 'view-compare') { if (_cmp.data) _cmpShow(); else if (_cmp.a) loadCompare(_cmp.a, _cmp.b); }
  if (active.id === 'view-config' && _cfgData) _cfgRedraw();
  if (active.id === 'view-terms') Watch.page();
}

function toggleLang() { setLang(LANG === 'fr' ? 'en' : 'fr'); }
function initLang() {
  let l = null;
  try { l = localStorage.getItem('wt_lang'); } catch (_) {}
  if (!l) l = (navigator.language || '').toLowerCase().startsWith('fr') ? 'fr' : 'en';
  setLang(l);
}

/* ===== SELF-HOST CONFIG PANEL ===== */
/* The panel edits live Settings through /api/config. Nothing is applied until
   the user clicks the per-field Save button that appears when a value changes,
   so an edit is never committed by accident. */
let _cfgData = null;
let _cfgFlat = {};            // key -> spec (original server value)
let _cfgRestartPending = false;

function _cfgRiskLevel(spec, val) {
  if (!spec.risk || typeof val !== 'number' || !isFinite(val)) return 'ok';
  const above = spec.risk.direction === 'above';
  if (above ? val > spec.risk.red : val < spec.risk.red) return 'down';
  if (above ? val > spec.risk.orange : val < spec.risk.orange) return 'warn';
  return 'ok';
}

// Human, translated rendering of a value (∞ for the infinite sentinel).
function _cfgFmtValue(spec, val) {
  if (spec.infinite_at != null && val === spec.infinite_at) return '∞';
  return typeof val === 'number' ? nfmt(val) : String(val);
}
// What a value does to archive.org, in words: nothing while it is at ease.
function _cfgRiskText(level) {
  return level === 'down' ? t('Real risk that archive.org blocks your IP.') : level === 'warn' ? t('cfg.warn') : '';
}

function _cfgInput(s) {
  const id = 'cfg-' + s.key;
  if (s.type === 'bool') {
    return `<input type="checkbox" id="${id}" ${s.value ? 'checked' : ''}>`;
  }
  if (s.type === 'choice') {
    // An empty choice means "leave it to the built-in default", and it used to
    // render as an option with no text: the control looked unpopulated, which
    // on a settings page reads as broken rather than as a deliberate blank.
    // The values themselves stay exactly as they are typed in .env, because
    // that is the whole point of naming the env key above them.
    return `<select id="${id}" class="config-select">` +
      s.choices.map(c => `<option value="${esc(c)}" ${c === s.value ? 'selected' : ''}>`
        + (c === '' ? esc(t('cfg.default')) : esc(c)) + `</option>`).join('') +
      `</select>`;
  }
  if (s.type === 'str') {
    return `<input type="text" id="${id}" class="config-text" value="${escAttr(String(s.value))}">`;
  }
  if (s.type === 'multichoice') {
    // Populated by renderConfigPage() via renderCatPicker once in the DOM.
    return `<div id="${id}" class="catpick config-multichoice"></div>`;
  }
  const step = s.step != null ? s.step : (s.type === 'float' ? 0.1 : 1);
  return `<input type="number" id="${id}" class="config-num" value="${s.value}"` +
    ` min="${s.min}" max="${s.max}" step="${step}">`;
}

function _cfgRow(s) {
  const risk = _cfgRiskText(_cfgRiskLevel(s, s.value)), wide = s.type === 'multichoice';
  const infBtn = (s.infinite_at != null)
    ? `<button class="btn config-inf" type="button" data-key="${s.key}">${esc(t('cfg.nolimit'))}</button>` : '';
  const rec = s.recommended != null && s.type !== 'bool' && !wide
    ? _cfgFmtValue(s, s.recommended) + (s.unit && s.recommended !== s.infinite_at ? ' ' + t(s.unit) : '') : '';
  const said = `<small class="config-warn"${risk ? '' : ' hidden'}>${esc(risk)}</small>`
    + `<small class="config-err" role="alert" hidden></small>`;
  const acts = `<button class="btn btn-primary config-save" type="button" data-key="${s.key}" hidden>${esc(t('Save'))}</button>`
    + infBtn + `<button class="btn btn-ghost config-reset" type="button" data-key="${s.key}" ${s.overridden ? '' : 'hidden'}>${esc(t('reset'))}</button>`;
  const id = 'cfg-' + s.key;
  const info = `<label class="config-desc"${wide ? '' : ` for="${id}"`}>${esc(t(s.desc))}</label><code class="config-key">${esc(s.key.toUpperCase())}</code>`
    + (s.restart ? `<small class="config-restart">${esc(t('restart required'))}</small>` : '');
  // The categories: a line that says how many are on, the list folded under it.
  if (wide) {
    return `<tr class="config-row config-row-block" data-key="${s.key}"><td colspan="4"><div class="config-info">${info}</div>
        <details class="config-fold"><summary><span class="btn-link">${esc(t('cfg.cats'))}</span></summary>${_cfgInput(s)}</details>
        ${said}<div class="config-acts">${acts}</div></td></tr>`;
  }
  return `<tr class="config-row" data-key="${s.key}">
      <td class="config-info"><div class="config-id">${info}</div>${said}</td>
      <td class="config-ctl"><span class="config-ctl-line">${_cfgInput(s)}<span class="config-unit">${s.unit ? esc(t(s.unit)) : ''}</span></span></td>
      <td class="config-rec" data-l="${escAttr(t('cfg.col.rec'))}">${esc(rec)}</td>
      <td class="config-acts">${acts}</td>
    </tr>`;
}

function _cfgReadInput(spec, el) {
  if (spec.type === 'bool') return el.checked;
  if (spec.type === 'int') return parseInt(el.value, 10);
  if (spec.type === 'float') return parseFloat(el.value);
  if (spec.type === 'multichoice') return _cfgReadMulti(spec, el);
  return el.value;
}

// The multichoice control (categories) stores its Set on the container. Empty
// == all == canonical [] so the saved value keeps "all, future-proof" meaning.
function _cfgReadMulti(spec, container) {
  const sel = (container && container._catSelected) || new Set();
  return _catsToSend(sel, (container && container._catChoices) || spec.choices || [], spec.choices || []);
}

// The stored value, read as the boxes would give it back: a list that covers
// every box is "all", whatever it leaves out that no box shows.
function _normCats(v, shown, all) {
  const arr = Array.isArray(v) ? v : [];
  return arr.length ? _catsToSend(new Set(arr), shown, all) : [];
}

// The row's editable control, by type (multichoice uses a container, not <input>).
function _cfgControlEl(row, spec) {
  if (spec && spec.type === 'multichoice') return row.querySelector('.config-multichoice');
  return row.querySelector('input, select');
}

// A row is dirty when its input differs from the server value. Toggles the
// per-field Save button and refreshes the live risk dot.
function _cfgRefreshRow(row) {
  const key = row.dataset.key;
  const spec = _cfgFlat[key];
  const el = _cfgControlEl(row, spec);
  const save = row.querySelector('.config-save');
  const val = _cfgReadInput(spec, el);
  let dirty;
  // A number the server would refuse used to show no Save button and no
  // reason (not a number), or a Save button the server then answered with an
  // error that vanished in two seconds (out of range). The bounds are said
  // under the field instead, and the value stays as typed.
  let problem = '';
  if (spec.type === 'multichoice') {
    dirty = JSON.stringify(val) !== JSON.stringify(_normCats(spec.value, el._catChoices || spec.choices || [], spec.choices || []));
  } else {
    const isNum = spec.type === 'int' || spec.type === 'float';
    const numBad = isNum && (!isFinite(val)
      || (spec.min != null && val < spec.min) || (spec.max != null && val > spec.max));
    if (numBad && spec.min != null && spec.max != null) {
      problem = t('cfg.range').replace('{a}', spec.min).replace('{b}', spec.max);
    }
    dirty = !numBad && val !== spec.value;
  }
  _cfgRowError(row, problem);
  if (save) save.hidden = !dirty;
  row.classList.toggle('dirty', dirty);
  const warn = row.querySelector('.config-warn'), risk = _cfgRiskText(_cfgRiskLevel(spec, val));
  if (warn) { warn.hidden = !risk; warn.textContent = risk; }
}

async function renderConfigPage() {
  const groupsEl = $('config-groups');
  const disabledEl = $('config-disabled');
  if (!groupsEl) return;
  // The panel has no password. Served on anything but this machine, say so,
  // now that a link in the bar makes the page easy to find.
  const exposedEl = $('config-exposed');
  if (exposedEl) exposedEl.hidden = true;
  let answer = null;
  try {
    answer = await fetch(API + '/api/config');
    if (!answer.ok) throw new Error();
    _cfgData = await answer.json();
  } catch (_) {
    // Refused, the panel is switched off. No answer, or an error of the
    // server, says nothing of the panel.
    const off = !!answer && (answer.status === 403 || answer.status === 404);
    groupsEl.innerHTML = '';
    disabledEl.hidden = !off;
    $('config-noanswer').hidden = off;
    return;
  }
  disabledEl.hidden = true;
  $('config-noanswer').hidden = true;
  if (exposedEl) exposedEl.hidden = ['localhost', '127.0.0.1', '[::1]', '::1'].includes(location.hostname);
  _cfgFlat = {};
  _cfgData.groups.forEach(g => g.settings.forEach(s => { _cfgFlat[s.key] = s; }));
  _cfgDraw();
}
// The page in another language: drawn again from what was read, with what is
// typed in its fields and not saved.
function _cfgRedraw() {
  const rows = () => [...document.querySelectorAll('#config-groups .config-row')];
  const typed = new Map(rows().map(r => { const el = _cfgControlEl(r, _cfgFlat[r.dataset.key]);
    return [r.dataset.key, { on: el.checked, text: el.value, cats: el._catSelected && [...el._catSelected], open: !!r.querySelector('details')?.open }]; }));
  _cfgDraw();
  rows().forEach(r => {
    const el = _cfgControlEl(r, _cfgFlat[r.dataset.key]), was = typed.get(r.dataset.key);
    if (!was) return;
    if (was.open) r.querySelector('details').open = true;
    // Only what was changed: a line nobody touched is not judged.
    if (was.cats ? was.cats.slice().sort().join() === [...el._catSelected].sort().join() : el.checked === was.on && el.value === was.text) return;
    if (was.cats) { el._catSelected.clear(); was.cats.forEach(c => el._catSelected.add(c)); _catPickerSync(el); }
    else if (el.type === 'checkbox') el.checked = was.on; else el.value = was.text;
    _cfgRefreshRow(r);
  });
}
function _cfgDraw() {
  const groupsEl = $('config-groups');
  const th = (cls, key) => `<th scope="col" class="${cls}">${esc(t(key))}</th>`;
  groupsEl.innerHTML = _cfgOrder(_cfgData.groups).map(g => `
    <section class="config-group">
      <h2>${esc(t(g.title))}</h2>
      <table class="dt config-dt"><thead><tr>${th('config-info', 'cfg.col.name')}${th('config-ctl', 'cfg.col.value')}${th('config-rec', 'cfg.col.rec')}<th scope="col" class="config-acts"><span class="sr-only">${esc(t('rp.col.actions'))}</span></th></tr></thead>
      <tbody>${g.settings.map(_cfgRow).join('')}</tbody></table>
    </section>`).join('');
  configFind($('config-find')?.value || '');
  groupsEl.querySelectorAll('.config-row').forEach(row => {
    const spec = _cfgFlat[row.dataset.key];
    if (spec && spec.type === 'multichoice') {
      // Grouped checklist; empty stored value means "all", so seed accordingly.
      const cont = _cfgControlEl(row, spec);
      const personal = _cfgFlat.personal_data_categories;
      const choices = _catChoicesShown(spec.choices || [], !!(personal && personal.value === true));
      const kept = Array.isArray(spec.value) ? spec.value.filter(c => choices.includes(c)) : [];
      const seed = kept.length ? kept : choices;
      renderCatPicker(cont, new Set(seed), choices, () => _cfgRefreshRow(row));
      return;
    }
    const el = row.querySelector('input, select');
    if (el) el.addEventListener('input', () => _cfgRefreshRow(row));
    if (el) el.addEventListener('change', () => _cfgRefreshRow(row));
  });
  groupsEl.querySelectorAll('.config-save').forEach(btn => btn.addEventListener('click', () => {
    const key = btn.dataset.key;
    const row = btn.closest('.config-row');
    const val = _cfgReadInput(_cfgFlat[key], _cfgControlEl(row, _cfgFlat[key]));
    _cfgSave({ [key]: val });
  }));
  groupsEl.querySelectorAll('.config-inf').forEach(btn => btn.addEventListener('click', () => {
    const key = btn.dataset.key;
    _cfgSave({ [key]: _cfgFlat[key].infinite_at });
  }));
  groupsEl.querySelectorAll('.config-reset').forEach(btn => btn.addEventListener('click', async () => {
    const key = btn.dataset.key;
    let ok = false;
    try {
      const r = await fetch(API + '/api/config/reset', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({ keys: [key] }),
      });
      ok = r.ok;
    } catch (_) {}
    if (!ok) { _cfgRowError(btn.closest('.config-row'), t('cfg.net')); return; }
    _cfgFlat[key].overridden = false;
    await _cfgSyncRows([key], { [key]: _cfgFlat[key].default });
  }));
  _cfgRenderRestartBar();
}

// The pace asked of archive.org and the limits of a scan first: what most
// people come to change. The identity of the instance follows.
const CFG_FIRST = ['Archive.org politeness', 'Snapshot selection', 'Scans & queue'];
function _cfgOrder(groups) {
  const at = (g) => { const k = CFG_FIRST.indexOf(g.title); return k < 0 ? CFG_FIRST.length : k; };
  return groups.map((g, i) => [g, i]).sort((x, y) => at(x[0]) - at(y[0]) || x[1] - y[1]).map(x => x[0]);
}
// Narrows the page to the settings whose text or key holds the words typed.
// A setting changed and not saved stays in view, whatever is typed.
function configFind(text) {
  const q = Query.fold(text).trim();
  document.querySelectorAll('#config-groups .config-group').forEach(g => {
    let n = 0;
    g.querySelectorAll('.config-row').forEach(r => {
      const on = !q || r.classList.contains('dirty') || Query.fold(r.querySelector('.config-info').textContent).includes(q);
      r.hidden = !on;
      if (on) n += 1;
    });
    g.hidden = !n;
  });
  const none = $('config-none');
  if (none) none.hidden = !q || !!document.querySelector('#config-groups .config-group:not([hidden])');
}

// The message under a field: a refusal by the server, or the bounds of a
// number. Empty text hides it.
function _cfgRowError(row, msg) {
  const err = row && row.querySelector('.config-err');
  if (!err) return;
  err.textContent = msg || '';
  err.hidden = !msg;
}

// Put a server value back into the control of a row.
function _cfgWriteControl(row, spec) {
  const el = _cfgControlEl(row, spec);
  if (!el) return;
  if (spec.type === 'multichoice') {
    // The boxes shown, as _cfgDraw seeds them: the categories no box shows
    // (merged, personal) counted too, and the line read "73 of 69".
    const choices = el._catChoices || spec.choices || [];
    const sel = el._catSelected;
    if (!sel) return;
    const kept = (Array.isArray(spec.value) ? spec.value : []).filter(c => choices.includes(c));
    sel.clear();
    (kept.length ? kept : choices).forEach(c => sel.add(c));
    _catPickerSync(el);
  } else if (spec.type === 'bool') {
    el.checked = !!spec.value;
  } else {
    el.value = String(spec.value);
  }
}

/* After a save or a reset, only the rows concerned take their new value from
   the server. The whole page used to be fetched and rebuilt, which put every
   other field back to its server value: someone who had edited three settings
   and saved the first lost the other two without a word. */
async function _cfgSyncRows(keys, sent) {
  const fresh = {};
  try {
    const r = await fetch(API + '/api/config');
    if (r.ok) (await r.json()).groups.forEach(g => g.settings.forEach(s => { fresh[s.key] = s; }));
  } catch (_) {}
  keys.forEach(key => {
    const spec = _cfgFlat[key];
    const row = document.querySelector('#config-groups .config-row[data-key="' + key + '"]');
    if (!spec || !row) return;
    if (fresh[key]) {
      spec.value = fresh[key].value;
      spec.overridden = fresh[key].overridden;
    } else if (sent && key in sent) {
      // The save went through but the page could not be read back: show what
      // was sent rather than an old value.
      spec.value = sent[key];
    }
    _cfgWriteControl(row, spec);
    _cfgRefreshRow(row);
    const reset = row.querySelector('.config-reset');
    if (reset) reset.hidden = !spec.overridden;
    // The button pressed is gone once it has done its work: the keyboard goes
    // to the setting it was about.
    const at = document.activeElement;
    if (at && at.hidden && row.contains(at)) (spec.type === 'multichoice' ? row.querySelector('summary') : _cfgControlEl(row, spec))?.focus();
  });
}

async function _cfgSave(values) {
  const keys = Object.keys(values);
  const rowOf = (key) => document.querySelector('#config-groups .config-row[data-key="' + key + '"]');
  let ok = false, why = '';
  try {
    const r = await fetch(API + '/api/config', {
      method: 'PUT', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(values),
    });
    if (r.ok) {
      ok = true;
      const d = await r.json();
      if (d.restart_required && d.restart_required.length) _cfgRestartPending = true;
    } else {
      const d = await r.json().catch(() => ({}));
      why = t('cfg.refused') + (typeof d.detail === 'string' && d.detail ? ' ' + d.detail : '');
    }
  } catch (_) {
    // The request never reached the server. This used to be swallowed: the
    // page reloaded and the value typed was gone, with no message at all.
    why = t('cfg.net');
  }
  if (!ok) {
    // Said under the field, which keeps what was typed in it.
    keys.forEach(key => _cfgRowError(rowOf(key), why));
    return false;
  }
  keys.forEach(key => { if (_cfgFlat[key]) _cfgFlat[key].overridden = true; });
  await _cfgSyncRows(keys, values);
  _cfgRenderRestartBar();
  showToast(t('cfg.saved'));
  return true;
}

// Restart affordance: shown only once a saved setting needs a restart. The
// server re-execs itself; we poll health and reload when it is back.
function _cfgRenderRestartBar() {
  const bar = $('config-restart-note');
  if (!bar) return;
  bar.hidden = !_cfgRestartPending;
  bar.innerHTML = _cfgRestartPending
    ? `<span>${esc(t('Some changed settings need a restart to take effect.'))}</span>`
      + `<button class="btn btn-sm btn-primary" type="button" id="config-restart-btn">${esc(t('Restart now'))}</button>`
    : '';
  const btn = $('config-restart-btn');
  if (btn) btn.addEventListener('click', _cfgRestartNow);
}

async function _cfgRestartNow() {
  const bar = $('config-restart-note');
  if (bar) bar.innerHTML = `<span>${esc(t('Restarting…'))}</span>`;
  try {
    const r = await fetch(API + '/api/config/restart', { method: 'POST' });
    if (!r.ok) {
      const d = await r.json().catch(() => ({}));
      if (bar) bar.innerHTML = `<span>${esc(_apiErrorText(d.detail))}</span>`;
      return;
    }
  } catch (_) {}
  // The server is re-execing; wait for it to answer health again, then reload.
  let tries = 0;
  const poll = async () => {
    tries += 1;
    try {
      const r = await fetch(API + '/api/health', { cache: 'no-store' });
      if (r.ok) { location.reload(); return; }
    } catch (_) {}
    if (tries < 40) setTimeout(poll, 500);
    else if (bar) bar.innerHTML = `<span>${esc(t('Restart is taking longer than expected. Reload the page manually.'))}</span>`;
  };
  setTimeout(poll, 1200);
}

async function configSafeValues() {
  if (!_cfgData) return;
  const safe = {};
  _cfgData.groups.forEach(g => g.settings.forEach(s => {
    if (s.recommended != null && s.value !== s.recommended) safe[s.key] = s.recommended;
  }));
  if (Object.keys(safe).length) await _cfgSave(safe);
}

/* ===== FIRST-RUN SETUP WIZARD (self-host) ===== */
let _setupState = {choices: null, catsSet: null, instanceId: '', theme: ''};

async function renderSetupWizard() {
  let cfg = null;
  try {
    const r = await fetch(API + '/api/config');
    if (r.ok) cfg = await r.json();
  } catch (_) {}
  // Hosted (panel off) never routes here; if a user lands on #/setup anyway and
  // the config endpoint is unavailable, fall back to sensible client defaults.
  const flat = {};
  if (cfg && cfg.groups) cfg.groups.forEach(g => g.settings.forEach(s => { flat[s.key] = s; }));

  const all = (flat.default_categories && flat.default_categories.choices) || REPORT2_SCOPE.slice();
  const choices = _catChoicesShown(all,
    !!(flat.personal_data_categories && flat.personal_data_categories.value === true));
  const curCats = ((flat.default_categories && flat.default_categories.value) || []).filter(c => choices.includes(c));
  const selected = new Set(curCats.length ? curCats : choices); // all on by default
  _setupState.choices = choices;
  _setupState.all = all;
  _setupState.catsSet = selected;
  _setupState.instanceId = (cfg && cfg.instance_id) || '';

  const nameInput = $('setup-name');
  if (nameInput) nameInput.value = (flat.instance_name && flat.instance_name.value) || '';
  const contactInput = $('setup-contact');
  if (contactInput) contactInput.value = (flat.operator_contact && flat.operator_contact.value) || '';

  const curPref = currentThemePref();
  _setupState.theme = (flat.default_theme && flat.default_theme.value)
    || (curPref && curPref.preset) || '';

  const idEl = $('setup-instance-id');
  if (idEl) idEl.textContent = _setupState.instanceId || t('generated on first scan');

  _setupRenderThemes();
  _setupSyncModeButtons();
  renderCatPicker($('setup-cats'), selected, choices, function () {});
  setupOnName();
  setupOnContact();
  applyI18n();
}

function _setupRenderThemes() {
  const grid = $('setup-themes');
  if (!grid) return;
  grid.innerHTML = _themeChoices().map(p => {
    const d = p.v.dark, l = p.v.light;
    return `<button type="button" class="theme-card" data-theme="${p.id}" onclick="setupPickTheme(${jsArg(p.id)})">
      <span class="theme-prev">
        <span class="theme-prev-half" style="background:${d['--bg']}">${_themeScale(d)}</span>
        <span class="theme-prev-half" style="background:${l['--bg']}">${_themeScale(l)}</span>
      </span>
      <span class="theme-card-name">${p.name}</span>
    </button>`;
  }).join('');
  _setupMarkTheme();
}

function _setupMarkTheme() {
  const grid = $('setup-themes');
  if (!grid) return;
  grid.querySelectorAll('.theme-card').forEach(c =>
    c.classList.toggle('active', c.dataset.theme === _setupState.theme));
}

function setupPickTheme(id) {
  _setupState.theme = id;
  const mode = document.documentElement.getAttribute('data-theme') === 'light' ? 'light' : 'dark';
  _applyPresetTransient({preset: id, mode});   // live preview, not persisted until Save
  _setupMarkTheme();
}

function setupSetMode(mode) {
  if (mode === 'light') document.documentElement.setAttribute('data-theme', 'light');
  else document.documentElement.removeAttribute('data-theme');
  try { localStorage.setItem('wt_theme', mode); } catch (_) {}
  applyThemeLabel();
  if (_setupState.theme) _applyPresetTransient({preset: _setupState.theme, mode});
  else applyThemeVars();
  _setupSyncModeButtons();
}

function _setupSyncModeButtons() {
  const light = document.documentElement.getAttribute('data-theme') === 'light';
  document.querySelectorAll('#view-setup .setup-mode-btn').forEach(b =>
    b.classList.toggle('active', b.dataset.mode === (light ? 'light' : 'dark')));
}

function setupOnName() {
  const el = $('setup-name');
  const v = (el && el.value || '').trim();
  const prev = $('setup-brand-preview');
  const word = prev && prev.querySelector('.brand-name');
  if (word) word.textContent = v || 'WayTrace';
}

function _buildUAPreview(contact, id) {
  const ver = _instanceVersion();
  const idPart = id || 'xxxxxx';
  const contactPart = contact ? '+' + contact : '+https://github.com/thomashousset/WayTrace';
  return 'WayTrace/' + ver + ' (' + contactPart + '; id:' + idPart + ')';
}

function setupOnContact() {
  const el = $('setup-contact');
  const c = (el && el.value || '').trim();
  const ua = $('setup-ua-preview');
  if (ua) ua.textContent = _buildUAPreview(c, _setupState.instanceId);
}

async function _setupCompleteAndGoHome() {
  try { await fetch(API + '/api/config/complete-setup', {method: 'POST'}); } catch (_) {}
  _setupRedirected = true;
  location.hash = '#/';
}

async function setupSave() {
  const name = ($('setup-name') && $('setup-name').value || '').trim();
  const contact = ($('setup-contact') && $('setup-contact').value || '').trim();
  const choices = _setupState.choices || [];
  const selected = _setupState.catsSet || new Set();
  const catsPayload = _catsToSend(selected, choices, _setupState.all || choices);
  const payload = {
    instance_name: name,
    operator_contact: contact,
    default_theme: _setupState.theme || '',
    default_categories: catsPayload,
  };
  try {
    const r = await fetch(API + '/api/config', {
      method: 'PUT', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(payload),
    });
    if (!r.ok) {
      const d = await r.json().catch(() => ({}));
      showToast((d && d.detail) || t('Could not save your settings.'));
      return;
    }
  } catch (_) {
    showToast(t('Could not save your settings.'));
    return;
  }
  // Apply live for this browser: persist the picked theme locally (an explicit
  // choice now) and set the name immediately.
  if (_setupState.theme) {
    const mode = document.documentElement.getAttribute('data-theme') === 'light' ? 'light' : 'dark';
    setThemePref({preset: _setupState.theme, mode}, {localOnly: true});
  } else if (currentThemePref()) {
    // The default theme was picked over one this browser had saved.
    setThemePref(null, {localOnly: true});
  }
  if (name) setInstanceName(name);
  await _setupCompleteAndGoHome();
}

async function setupSkip() {
  await _setupCompleteAndGoHome();
}

/* ===== ROUTER ===== */
// The field a domain is typed in. On the home page that is the one in the
// middle of the page: the bar's own is hidden there, and focus used to go to
// it all the same, so the first letters typed appeared nowhere.
/* On a phone the domain field does not fit beside the controls: a button puts
   it over the bar, Escape, its cross or the launch takes it away. */
function navFind(open) {
  const bar = document.querySelector('.navbar'), btn = $('nav-find');
  if (!bar || !btn) return;
  const was = bar.classList.contains('is-finding');
  bar.classList.toggle('is-finding', !!open);
  btn.setAttribute('aria-expanded', String(!!open));
  if (open) $('domain-input')?.focus();
  else if (was && document.activeElement && bar.contains(document.activeElement)) btn.focus();
}
document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && document.querySelector('.navbar.is-finding')) navFind(false); });
function focusDomainField() {
  // No focus by script on a touch screen: it raises the keyboard over a page
  // the visitor has not asked to type in yet.
  if (window.matchMedia && matchMedia('(hover: none) and (pointer: coarse)').matches) return;
  const onHome = document.getElementById('view-home')?.classList.contains('active');
  const el = (onHome && document.querySelector('.home-search-input')) || $('domain-input');
  if (el) el.focus();
}

// The skip link names #wt-main, and the router read that as a route: the
// first Tab then Enter of a keyboard visitor landed on "Page not found". The
// jump is done here, without touching the address, so a report keeps its URL.
function skipToMain(ev) {
  if (ev) ev.preventDefault();
  const main = document.getElementById('wt-main');
  if (!main) return;
  main.focus();
  main.scrollIntoView();
}

// A route starts with "#/". Anything else in the hash is an anchor inside the
// page (or nothing at all) and must never be answered with the 404 view.
function _isRoute(hash) { return !hash || hash === '#' || hash.indexOf('#/') === 0; }

function navigate(hash) {
  if (!_isRoute(hash)) hash = '#/';
  // What follows "?" is the state of the page (see _r2UrlQuery), not a route.
  const parts = (hash || '#/').replace('#/', '').split('?')[0].split('/').filter(Boolean);
  // v2 public scan route: #/s/{url_id}
  let view = parts[0] === 's' ? 'scan-public' : (parts[0] || 'home');
  const valid = new Set(['home', 'scope', 'history', 'scan-public', 'legal', 'themes', 'config', 'setup', 'changelog', 'compare', 'terms']);
  if (!valid.has(view)) view = 'notfound';
  // An address cut before what it was about (a link copied by half): these
  // pages had nothing to draw, and stayed blank or waiting for good.
  if ((view === 'scan-public' || view === 'scope') && !parts[1] || view === 'compare' && !(parts[1] && parts[2])) view = 'notfound';
  // An address with a broken escape ("#/s/%E0%A4%A") is an address this
  // page does not know: decodeURIComponent threw in the middle of the view
  // change, which showed "Something went wrong" over the previous view.
  let ids = null;
  try { ids = parts.map(p => decodeURIComponent(p)); } catch (_) { view = 'notfound'; }
  // 'results' stays here (not in `valid`): the public flow reuses view-results,
  // so navigate() must still deactivate it when leaving, even though there is no
  // longer a /#/results route.
  const views = ['home', 'scope', 'results', 'history', 'scan-public', 'legal', 'themes', 'config', 'setup', 'changelog', 'compare', 'terms', 'notfound'];

  views.forEach(v => {
    const el = $('view-' + v);
    if (el) el.classList.toggle('active', v === view);
  });
  // The control that had the keyboard went with the page it stood in, and the
  // next Tab started again from the top of the document: it goes on from the
  // new page.
  if (document.activeElement?.closest('.view:not(.active)')) $('wt-main')?.focus({ preventScroll: true });

  [['history-btn', 'history'], ['settings-btn', 'config'], ['theme-btn', 'themes']].forEach(([id, v]) => {
    const b = $(id);
    if (!b) return;
    b.classList.toggle('active', view === v);
    if (view === v) b.setAttribute('aria-current', 'page'); else b.removeAttribute('aria-current');
  });
  navFind(false);
  stopPublicScanPolling();
  // Clear v2 public mode when navigating away from /s/{url_id}.
  if (view !== 'scan-public') v2PublicMode = false;
  // The tab kept "42% · example.com" or the name of a report on every page
  // opened after it.
  if (view !== 'scan-public') { _scanEndedUnseen = false; _defaultTitle(); }

  if (view === 'home') {
    // Not while a dialog is open over the page: the sign-in wall sends people
    // home and opens at the same time, and this focus landed after the
    // dialog's, so the first letters of an email went into the search box
    // behind it.
    // Every dialog registers itself here, whatever its markup.
    if (!_dialogStack.length) focusDomainField();
    checkServiceStatus();   // refresh the status strip on every return home
    renderHomeExtras();
  } else if (view === 'scan-public' && parts[1]) {
    const newUrlId = ids[1];
    if (newUrlId !== publicScanUrlId) pageSearchReset();
    publicScanUrlId = newUrlId;
    publicScanLastStatus = null;
    // The figures of the scan left: its percentage, never allowed to go
    // down, was shown over a scan that had just begun.
    _runStats = null;
    // Nor is the scan left, or its absence, what a change of language
    // draws again while this one loads.
    _noScanShown = null; _lastScanPayload = null; _pollMissed = 0;
    showScanSkeleton();
    pollPublicScan();
  } else if (view === 'scope' && parts[1]) {
    loadScope(ids[1]);
  } else if (view === 'compare' && parts[1] && parts[2]) {
    loadCompare(ids[1], ids[2]);
  } else if (view === 'history') {
    loadHistory();
  } else if (view === 'terms') {
    Watch.page();
  } else if (view === 'themes') {
    renderThemesPage();
  } else if (view === 'changelog') {
    renderChangelogPage();
  } else if (view === 'config') {
    renderConfigPage();
  } else if (view === 'setup') {
    renderSetupWizard();
  }
}

// Carried from the homepage pre-filters into the scope step (loadScope reads it).
let _pendingScopePrefill = null;

/* Homepage Scan: every scan now goes through the scope step (preflight ->
   subdomains + density + dates) instead of launching blind. The homepage
   pre-filters (exclude keywords + date range) are carried over as defaults. */
/* What people type that is not a website: a mail provider, a social network,
   an email address or a handle, when the visitor wants to look up a person.
   Say what WayTrace does before they spend a scan on it, and offer the domain
   when there is one to offer. */
const _HOME_PLATFORMS = {
  // Public mailboxes: their archive is a login page, never a mailbox.
  mail: ['gmail.com', 'googlemail.com', 'mail.google.com', 'mail.yahoo.com', 'outlook.live.com', 'yahoo.com', 'yahoo.fr', 'ymail.com', 'hotmail.com', 'hotmail.fr',
    'outlook.com', 'outlook.fr', 'live.com', 'live.fr', 'msn.com', 'icloud.com', 'me.com', 'mac.com', 'aol.com',
    'proton.me', 'protonmail.com', 'pm.me', 'tutanota.com', 'tuta.io', 'gmx.com', 'gmx.de', 'gmx.fr', 'gmx.net',
    'web.de', 'mail.com', 'mail.ru', 'yandex.ru', 'yandex.com', 'zoho.com', 'orange.fr', 'wanadoo.fr', 'free.fr',
    'sfr.fr', 'laposte.net', 'bbox.fr', 'neuf.fr', 'qq.com', '163.com', '126.com', 'naver.com', 'rambler.ru',
    'seznam.cz', 'libero.it', 'virgilio.it', 'interia.pl', 'wp.pl', 'o2.pl', 'onet.pl', 't-online.de'],
  // Social networks and video platforms: one account is a speck in their archive.
  social: ['facebook.com', 'fb.com', 'instagram.com', 'twitter.com', 'x.com', 'tiktok.com', 'linkedin.com',
    'snapchat.com', 'pinterest.com', 'pinterest.fr', 'reddit.com', 'vk.com', 'ok.ru', 'threads.net',
    'bsky.app', 'mastodon.social', 'quora.com', 'weibo.com', 'twitch.tv', 'youtube.com', 'youtu.be', 'vimeo.com',
    'dailymotion.com', 'flickr.com', 'onlyfans.com', 'patreon.com', 'soundcloud.com', 'spotify.com', 'deviantart.com',
    'tinder.com', 'badoo.com', 'meetup.com', 'strava.com', 'goodreads.com', 'letterboxd.com', '9gag.com'],
  // Chat apps: conversations never reach the archived web.
  chat: ['t.me', 'telegram.org', 'telegram.me', 'whatsapp.com', 'wa.me', 'discord.com', 'discord.gg', 'signal.org',
    'messenger.com', 'skype.com', 'slack.com', 'viber.com', 'line.me', 'wechat.com', 'kik.com', 'element.io'],
  // Sites too large for a scan to say anything: a sample of a few thousand pages out of millions.
  giant: ['google.com', 'google.fr', 'bing.com', 'duckduckgo.com', 'baidu.com', 'yahoo.co.jp', 'amazon.com',
    'amazon.fr', 'amazon.de', 'amazon.co.uk', 'ebay.com', 'ebay.fr', 'aliexpress.com', 'alibaba.com', 'apple.com',
    'microsoft.com', 'wikipedia.org', 'wikimedia.org', 'wikidata.org', 'netflix.com', 'paypal.com', 'cloudflare.com',
    'leboncoin.fr', 'craigslist.org', 'booking.com', 'airbnb.com', 'tripadvisor.com', 'imdb.com', 'nytimes.com',
    'bbc.co.uk', 'bbc.com', 'cnn.com', 'lemonde.fr', 'gouv.fr', 'service-public.fr', 'europa.eu', 'un.org'],
  // Hosts of other people's sites: the site to scan is a subdomain of them, so
  // only the bare platform is caught and name.github.io still goes through.
  host: ['github.com', 'github.io', 'gitlab.com', 'gitlab.io', 'bitbucket.org', 'blogspot.com', 'blogger.com',
    'wordpress.com', 'wix.com', 'wixsite.com', 'squarespace.com', 'weebly.com', 'jimdo.com', 'webflow.io',
    'netlify.app', 'vercel.app', 'pages.dev', 'herokuapp.com', 'medium.com', 'substack.com', 'over-blog.com',
    'canalblog.com', 'tumblr.com', 'sites.google.com', 'carrd.co', 'notion.site', 'linktr.ee', 'about.me', 'dropbox.com',
    'drive.google.com', 'docs.google.com', 'pastebin.com', 'scribd.com', 'issuu.com'],
  // Link shorteners: the real site is behind the redirect.
  short: ['bit.ly', 'tinyurl.com', 't.co', 'goo.gl', 'ow.ly', 'buff.ly', 'is.gd', 'cutt.ly', 'rebrand.ly',
    'shorturl.at', 'tiny.cc', 'lnkd.in', 'fb.me', 'amzn.to', 'rb.gy', 'bl.ink'],
  // Archives themselves: WayTrace already reads them.
  archive: ['web.archive.org', 'archive.org', 'archive.ph', 'archive.today', 'archive.is', 'archive.li',
    'webcache.googleusercontent.com', 'cachedview.nl', 'arquivo.pt'],
};
const _PLATFORM_KIND = new Map(Object.entries(_HOME_PLATFORMS).flatMap(([k, list]) => list.map(d => [d, k])));
// Kinds whose subdomains are still the platform (m.facebook.com, fr.linkedin.com,
// t.me's mirrors). Everywhere else a subdomain can be a real site in its own
// right: impots.gouv.fr is not gouv.fr, monsite.free.fr is somebody's pages,
// name.github.io is somebody's project. Those only match exactly.
const _PLATFORM_SUFFIX_KINDS = new Set(['social', 'chat', 'short', 'archive']);
// The kind of platform a typed domain is, or null for an ordinary site.
function _platformKind(d) {
  if (_PLATFORM_KIND.has(d)) return _PLATFORM_KIND.get(d);
  const parts = d.split('.');
  for (let i = 1; i < parts.length - 1; i++) {
    const k = _PLATFORM_KIND.get(parts.slice(i).join('.'));
    if (k && _PLATFORM_SUFFIX_KINDS.has(k)) return k;
  }
  return null;
}

// The host part of whatever was typed or pasted, in the form the server
// checks: scheme, path, port and www. dropped, and an internationalised name
// (café.fr) turned into punycode by the browser's own URL parser.
function _scanHost(input) {
  let h = String(input || '').trim().toLowerCase()
    .replace(/^[a-z][a-z0-9+.-]*:\/\//, '')
    .split('/')[0].split('?')[0].split('#')[0].split(':')[0]
    .replace(/^www\./, '').replace(/\.+$/, '');
  if (h && !/^[\x00-\x7f]*$/.test(h)) {
    try { h = new URL('http://' + h).hostname.replace(/^www\./, ''); } catch (_) {}
  }
  return h;
}

// The rule of models.DOMAIN_RE. A name the server would refuse is explained
// here, before the sign-in wall and the preflight, instead of surfacing after
// both as an archive.org failure.
const _DOMAIN_OK = /^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?:[a-z]{2,63}|xn--[a-z0-9-]{1,59})$/;
function _domainProblem(h) {
  if (/^\d{1,3}(?:\.\d{1,3}){3}$/.test(h)) return 'ip';
  return h.length > 255 || !_DOMAIN_OK.test(h) ? 'bad' : '';
}

// Something that is not a website to scan (an address, a name, a platform),
// typed into either search box from any page: the explanation lives on the
// home page, so the visitor is taken there and it is shown. True when handled.
function _guideFromAnywhere(raw) {
  if (_homeGuideAck === raw) return false;
  if (!(raw.includes('@') || !raw.includes('.') || /\s/.test(raw) || _domainProblem(raw) || _platformKind(raw))) return false;
  if (document.getElementById('view-home')?.classList.contains('active')) return homeGuide(raw);
  location.hash = '#/';
  setTimeout(() => {
    const inp = document.querySelector('.home-search-input');
    if (inp) inp.value = raw;
    homeGuide(raw);
  }, 60);
  return true;
}
let _homeGuideAck = '';   // a platform the visitor chose to scan anyway

function homeGuideClear() {
  const g = document.getElementById('home-guide');
  if (g && !g.hidden) { g.hidden = true; g.innerHTML = ''; }
}

function homeGuide(raw) {
  const g = document.getElementById('home-guide');
  if (!g) return false;
  const say = (html) => { g.innerHTML = html; g.hidden = false; return true; };
  const go = (d, label) => `<button type="button" class="btn btn-sm home-guide-btn" onclick="homeGuideUse(${jsArg(d)})">${esc(label)}</button>`;
  if (raw.includes('@')) {
    const dom = raw.split('@').pop().replace(/[^a-z0-9.-]/g, '');
    const own = dom.includes('.') && !_platformKind(dom);
    return say(`<b>${esc(t('guide.email_h'))}</b> ${esc(t('guide.email'))}`
      + (own ? ' ' + go(dom, t('guide.scan_d').replace('{d}', () => dom)) : ` ${esc(t('guide.webmail'))}`));
  }
  if (!raw.includes('.') || /\s/.test(raw)) {
    return say(`<b>${esc(t('guide.handle_h'))}</b> ${esc(t('guide.handle'))}`);
  }
  const bad = _domainProblem(raw);
  if (bad) return say(`<b>${esc(t('guide.' + bad + '_h').replace('{d}', () => raw))}</b> ${esc(t('guide.handle'))}`);
  const kind = _platformKind(raw);
  if (kind && _homeGuideAck !== raw) {
    return say(`<b>${esc(t('guide.' + kind + '_h').replace('{d}', () => raw))}</b> ${esc(t('guide.' + kind).replace(/\{d\}/g, () => raw))} `
      + `<button type="button" class="btn-link home-guide-link" onclick="homeGuideAnyway(${jsArg(raw)})">${esc(t('guide.anyway'))}</button>`);
  }
  return false;
}

function homeGuideUse(d) {
  const inp = document.querySelector('.home-search-input');
  if (inp) inp.value = d;
  homeGuideClear();
  startAdvancedScan();
}

function homeGuideAnyway(d) { _homeGuideAck = d; homeGuideUse(d); }

function startAdvancedScan() {
  const raw = _scanHost(document.querySelector('.home-search-input')?.value
            || document.getElementById('domain-input')?.value);
  if (!raw) {
    showToast(t('Type a domain first.'));
    document.querySelector('.home-search-input')?.focus();
    return;
  }
  if (_guideFromAnywhere(raw)) return;
  // Minimalist homepage: no pre-filters here. Subdomains, pages, exact dates
  // and density are all set on the next (scope) step, which keeps its own
  // defaults.
  _pendingScopePrefill = null;
  _forceRescan = '';   // a fresh homepage scan honours the guardrail
  location.hash = '#/scope/' + encodeURIComponent(raw);
}

// Close the scope-step month calendar on outside click / Escape.
document.addEventListener('click', (e) => {
  const scalWrap = document.getElementById('scal-field')?.closest('.scal-wrap');
  const scalPop = document.getElementById('scal-pop');
  if (scalWrap && scalPop && !scalPop.hasAttribute('hidden') && !scalWrap.contains(e.target)) scalClose();
});
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') {
    const scalPop = document.getElementById('scal-pop');
    if (scalPop && !scalPop.hasAttribute('hidden')) scalClose();
  }
});

/* ===== v2 PUBLIC FLOW ===== */

function stopPublicScanPolling() {
  publicScanPollGen++;
  if (publicScanPollTimer) {
    clearTimeout(publicScanPollTimer);
    publicScanPollTimer = null;
  }
}

async function pollPublicScan() {
  if (!publicScanUrlId) return;
  // Clearing the timer cannot stop a request already in flight. Its answer
  // used to land after the person had left: leaving a running scan for
  // #/legal switched the page back to the results once the scan finished,
  // and going from scan A to scan B left A's chain running, so A's data
  // could render under B's address. Any answer from an older generation, or
  // for another scan than the one on screen, is now dropped.
  const gen = publicScanPollGen;
  const urlId = publicScanUrlId;
  const stale = () => gen !== publicScanPollGen || urlId !== publicScanUrlId;
  try {
    const resp = await fetch(API + '/api/s/' + encodeURIComponent(urlId));
    if (stale()) return;
    if (resp.status === 404) { renderPublicScanNotFound(); return; }
    if (resp.status === 410) { renderPublicScanExpired(); return; }
    if (!resp.ok) {
      // Transient backend hiccup (502/503/429 from the proxy under load, etc.).
      // A long scan keeps running server-side; if we stop polling here the
      // view freezes on the last % forever even though the scan completes.
      // Keep polling so the page advances to results on its own.
      _pollAgain();
      return;
    }
    const job = await resp.json();
    if (stale()) return;
    _pollMissed = 0;
    renderPublicScan(job);
    const next = (job.status === 'queued') ? 2000 : (job.status === 'running' ? 1000 : null);
    if (next) {
      publicScanPollTimer = setTimeout(pollPublicScan, next);
      return;
    }
  } catch (e) {
    if (stale()) return;
    // Network blip (lost wifi, sleep/resume, archive.org-driven backend stall).
    // Do not kill the loop: a finished scan would otherwise never show up.
    _pollAgain();
  }
}
// Three answers missed in a row, before any came: the page said nothing over
// its grey blocks. It says what is going on, and keeps trying.
let _pollMissed = 0;
function _pollAgain() {
  _pollMissed += 1;
  const meta = $('public-scan-meta');
  if (_pollMissed >= 3 && publicScanLastStatus === null && meta) meta.textContent = t('poll.missed');
  publicScanPollTimer = setTimeout(pollPublicScan, 3000);
}

// Placeholder shown the instant a scan link opens, so a deep-link never flashes
// a blank card while the first /api/s fetch is in flight. Replaced by the real
// render on the first response.
function showScanSkeleton() {
  const dom = $('public-scan-domain'); if (dom) dom.innerHTML = '<span class="skel skel-title"></span>';
  // Announced until the first answer: what it may say then is _pollAgain's.
  const meta = $('public-scan-meta'); if (meta) { meta.innerHTML = '<span class="skel skel-line"></span>'; meta.setAttribute('role', 'status'); }
  const actions = $('public-scan-actions'); if (actions) actions.style.display = 'none';
  const body = $('public-scan-body');
  if (body) {
    body.innerHTML = '<div class="skel-wrap" aria-hidden="true"><span class="skel skel-row"></span>'
      + '<div class="skel-grid">' + '<span class="skel skel-tile"></span>'.repeat(8) + '</div></div>';
  }
}

// Live progress state for the running scan: drives a monotonic percentage and
// an ETA derived from the REAL page-completion rate (not a hardcoded guess).
let _runStats = null;

function _fmtEtaSecs(secs) {
  if (secs < 60) return t('~{s}s left').replace('{s}', secs);
  return t('~{m} min left').replace('{m}', Math.max(1, Math.round(secs / 60)));
}

// The four honest phases of a scan, mapped from the backend's `step` string.
// One verb a step (UX-39), the same words as the report's scan details.
const SCAN_PHASES = ['run.ph.index', 'run.ph.choose', 'run.ph.download', 'run.ph.analyse'];
/* The backend writes its progress steps as English prose, and this line used
   to print them verbatim. The frontend rewrites the two phases it recognises
   by shape, the extraction and the N/M scrape, so what leaked through was the
   whole opening stretch of a scan: starting, querying the CDX index, choosing
   snapshots. On a large domain that is minutes of watching an English
   sentence in a French interface. Translating by the string itself means a
   step this build has never seen still reads as the English the server sent,
   never as a key. */
function _stepText(step) {
  if (!step) return '';
  const m = step.match(/^Scraping (\d+) archived pages/);
  if (m) return t('Scraping {n} archived pages…').replace('{n}', m[1]);
  return t(step);
}

/* Every refusal the API returns carries both a machine code and an English
   sentence. The code is the stable thing, so the sentence belongs here where
   it can be translated; the server's own wording stays as the fallback, which
   means a refusal this build has never heard of still reads as prose rather
   than as a key. */
/* The auth router answers with a bare English sentence rather than a code,
   two dozen of them, and that is the first screen anyone new meets. Matching
   on the sentence keeps the server untouched and cannot regress: an unknown
   one falls through t() back to itself, which is exactly today's behaviour.
   The three rate-limit sentences carry a duration the server already
   formatted, so it is lifted out, translated, and put back. */
const _WAIT_PATTERNS = [
  [/^about (\d+) minutes?$/, 'about {n} minutes'],
  [/^(\d+)s$/, '{n}s'],
];

function _waitText(raw) {
  for (const [re, key] of _WAIT_PATTERNS) {
    const m = String(raw || '').match(re);
    if (m) return t(key).replace('{n}', m[1]);
  }
  return raw;
}

const _SENTENCE_PATTERNS = [
];

function _sentenceText(raw) {
  for (const [re, key] of _SENTENCE_PATTERNS) {
    const m = raw.match(re);
    if (m) {
      const txt = t(key);
      if (txt === key) return raw;
      const n = /^\d+$/.test(m[1]) ? m[1] : _waitText(m[1]);
      return txt.replace('{n}', n);
    }
  }
  return t(raw);
}

function _apiErrorText(detail, fallback) {
  const code = detail && detail.error;
  if (code) {
    const key = 'api.' + code;
    const txt = t(key);
    if (txt !== key) return txt;
  }
  if (typeof detail === 'string') return _sentenceText(detail);
  // FastAPI's 422 is a list of refused fields. Read it, or a refused domain
  // reads as "try again in a moment", which no retry will fix.
  if (Array.isArray(detail)) {
    const it = detail.find(e => e && e.msg) || {};
    if ((it.loc || []).includes('domain')) {
      if (/IP address/.test(it.msg)) return t('guide.ip_h');
      return t('guide.bad_h').replace('{d}', () => String(it.input || '').trim() || '?');
    }
    if (it.msg) return String(it.msg).replace(/^Value error, /, '');
  }
  return (detail && detail.message) || fallback || t('api.unexpected');
}


/* ===== DIALOGS =====
   Three overlays declare role="dialog" aria-modal="true", which tells
   assistive technology the rest of the page is inert. None of them kept that
   promise: Tab walked straight out into the content the overlay was covering,
   Escape closed only the shortcuts panel although the shortcuts panel itself
   documents "Esc closes any open drawer or overlay", and none handed focus
   back to whatever opened it.

   One implementation, registered by whoever opens a dialog, so a fourth
   overlay added later cannot get it wrong on its own. Visibility stays with
   the existing open/close functions; this owns focus only. */
const _dialogStack = [];

function _focusables(root) {
  return [...root.querySelectorAll(
    'a[href], button:not([disabled]), input:not([disabled]), textarea:not([disabled]),' +
    ' select:not([disabled]), [tabindex]:not([tabindex="-1"])')]
    .filter(e => e.offsetWidth || e.offsetHeight || e.getClientRects().length);
}

function wtDialogOpened(el, close, firstFocusSel) {
  if (!el || _dialogStack.some(d => d.el === el)) return;
  _dialogStack.push({ el, close, opener: document.activeElement });
  const first = (firstFocusSel && el.querySelector(firstFocusSel)) || _focusables(el)[0];
  if (first) { first.focus(); return; }
  // A dialog with nothing focusable in it, the shortcuts panel is one, still
  // has to hold focus: otherwise Tab walks straight into the page behind it.
  el.tabIndex = -1;
  el.focus();
}

function wtDialogClosed(el) {
  const i = _dialogStack.findIndex(d => d.el === el);
  if (i === -1) return;
  const [d] = _dialogStack.splice(i, 1);
  // Hand focus back, but only if it is still somewhere sensible to put it.
  try {
    if (d.opener && document.contains(d.opener)) d.opener.focus();
  } catch (_) {}
}

document.addEventListener('keydown', (e) => {
  const top = _dialogStack[_dialogStack.length - 1];
  if (!top) return;
  if (e.key === 'Escape') {
    e.preventDefault();
    e.stopPropagation();
    try { top.close && top.close(); } catch (_) {}
    return;
  }
  if (e.key !== 'Tab') return;
  const items = _focusables(top.el);
  if (!items.length) { e.preventDefault(); top.el.focus(); return; }
  const first = items[0], last = items[items.length - 1];
  const here = document.activeElement;
  if (!top.el.contains(here)) { e.preventDefault(); first.focus(); return; }
  if (e.shiftKey && here === first) { e.preventDefault(); last.focus(); }
  else if (!e.shiftKey && here === last) { e.preventDefault(); first.focus(); }
}, true);


/* The version, on the wordmark, permanently, and the way into what changed.

   It reads like the splash line of an old game title screen: tilted, warm,
   breathing slowly, so a new version is noticed without a banner. Hovering it
   (or a tap, on a phone) opens the notes of that version, and the changelog
   page holds the rest. The number comes from the API rather than a constant,
   so it cannot drift from what is deployed; the notes below are written for
   the people using the site, the technical CHANGELOG.md stays for the code. */
function showVersionMark(version) {
  const el = document.getElementById('home-ver');
  if (!el || !version) return;
  const short = version.split('.').slice(0, 2).join('.');
  el.querySelector('.home-ver-n').textContent = 'v' + short;
  el.hidden = false;
  _renderVerPop(short);
}

// User-facing release notes, newest first. `hosted` notes concern the hosted
// service only (accounts, testimonials) and are cut from the self-hosted build.
const CHANGELOG_NOTES = [
  { v: '3.3', date: '2026-12', fr: [
      "Une valeur dont l'apparition est prouvée dit entre quelles captures elle est arrivée : la dernière lecture de sa page sans elle, la première avec elle, chacune avec son lien.",
      "« Copier la preuve » donne une trouvaille entière, avec ses dates, son état et ses captures ; « Copier le tableau » donne les lignes affichées, prêtes pour un tableur.",
      "Des identifiants calculés sans rien demander à personne (projet OAuth, organisation Sentry, espace Slack, bot Telegram) rejoignent « Même identifiant » et la recherche entre scans.",
      "Les termes suivis se cherchent dans tous vos scans, sans que la liste quitte votre navigateur.",
      "La chronologie regroupe ce qui part ou arrive avec une même capture, pages disparues comprises.",
      "La recherche dans le texte des pages donne le compte exact, et chaque adresse avec ses dates.",
      "Lus en plus : security.txt, ads.txt et app-ads.txt de l'archive, neuf réseaux disparus ou récents, et la mesure d'audience d'avant 2015 (Xiti, StatCounter, Chartbeat, Quantcast, AddThis, Disqus).",
      "Environ deux cents résultats corrigés après une revue complète de l'outil : téléphones, numéros d'entreprise, versions, hébergeurs, comptes seulement cités, fausses « Retirée ».",
    ], en: [
      "A value whose appearance is proved says between which captures it came: the last reading of its page without it, the first with it, each with its link.",
      "“Copy the proof” gives a finding whole, with its dates, its state and its captures; “Copy the table” gives the rows on screen, ready for a spreadsheet.",
      "Identifiers worked out without asking anyone (an OAuth project, a Sentry organisation, a Slack workspace, a Telegram bot) join “Same identifier” and the search across scans.",
      "Watched terms can be looked for in every scan you kept, without the list leaving your browser.",
      "The timeline groups what left or came with the same capture, pages gone included.",
      "A search in the text of the pages gives the exact count, and each address with its dates.",
      "Also read: security.txt, ads.txt and app-ads.txt from the archive, nine networks gone or recent, and audience tools from before 2015 (Xiti, StatCounter, Chartbeat, Quantcast, AddThis, Disqus).",
      "Some two hundred results corrected after a review of the whole tool: phone numbers, company numbers, versions, hosts, accounts only cited, false “Removed”.",
    ] },
  { v: '3.2', date: '2026-12', fr: [
      "Nouvelle vue Fiches : les trouvailles qui concernent une même personne, organisation ou machine sont réunies sur une fiche, et chaque ligne dit pourquoi elle y est. Les noms qui se ressemblent sont listés à part : vous décidez de les réunir ou non.",
      "Termes suivis : une liste de noms, d'e-mails, de numéros et de domaines, gardée dans votre navigateur. Chaque rapport marque les trouvailles qui en contiennent un, et peut les chercher dans le texte de ses pages. Une recherche se garde aussi sous un nom.",
      "Un scan peut aussi lire les scripts, robots.txt et sitemaps du site, à la place de quelques pages et sans une requête de plus.",
      "Un scan entier s'enregistre dans un fichier .waytrace et s'ouvre dans un autre WayTrace. Le fichier n'est pas chiffré ; un scan importé est signalé comme tel dans tout le rapport.",
      "Plus de personnes, d'adresses, de numéros et de comptes sont reconnus, avec moins de faux positifs. Deux nouvelles catégories : les noms de machines internes et les numéros d'entreprise européens.",
      "Face à un scan fait avant la 3.2, une valeur peut paraître nouvelle parce que WayTrace la reconnaît maintenant, et non parce que le site a changé. La comparaison le dit, et replie ces valeurs.",
      "Un rapport d'exemple s'ouvre depuis l'accueil, sans scan.",
      "Un rapport explique ses états, propose des recherches tirées de ses propres données et, quand une liste est vide, indique le filtre en cause.",
    ], en: [
      "A new view, Cards: the findings about one person, organisation or machine are gathered on one card, and each line says why it is there. Names that look alike are listed apart: you decide whether to merge them.",
      "Watched terms: a list of names, e-mails, numbers and domains, kept in your browser. Each report marks the findings that hold one, and can look for them in the text of its pages. A search can be kept under a name too.",
      "A scan can also read the scripts, robots.txt and sitemaps of the site, in place of a few pages and without one more request.",
      "A whole scan is saved in a .waytrace file and opens in another WayTrace. The file is not encrypted; an imported scan is marked as such throughout the report.",
      "More people, addresses, numbers and accounts are recognised, with fewer false positives. Two new categories: internal host names and European company numbers.",
      "Against a scan made before 3.2, a value can look new because WayTrace now recognises it, and not because the site changed. The comparison says so, and folds these values.",
      "A sample report opens from the home page, without a scan.",
      "A report explains its states, offers searches made from its own data, and names the filter that leaves a list empty.",
    ] },
  { v: '3.1', date: '2026-12', fr: [
      "Le rapport s'ouvre sur ses trouvailles : un tableau, une recherche par champs, des regroupements, et depuis chaque valeur celles qui partagent le même identifiant.",
      "Une valeur présente aussi dans un autre de vos scans est signalée, avec un lien vers l'autre rapport ; Mes scans cherche une valeur dans tous les scans.",
      "Le site se dessine année par année ; cliquer une année filtre tout le rapport.",
      "Chaque valeur dit ce qu'elle est devenue, avec le jour et la capture qui le montrent. «\u00a0Encore là\u00a0» n'est dit que d'une page capturée récemment\u00a0; les autres sont «\u00a0Pas recapturée\u00a0», «\u00a0Page disparue\u00a0», «\u00a0Non relue\u00a0» ou «\u00a0Retirée\u00a0».",
      "Nouvelle vue Pages modifiées : ce qui a été retiré ou ajouté sur une page d'une capture à la suivante, avec les dates et les trouvailles parties en même temps.",
      "Un dossier par domaine, gardé dans votre navigateur : à vérifier, retenue, écartée, et une note.",
      "Les trouvailles retenues sortent en rapport Markdown ou imprimé, avec leurs captures et vos notes, ou en fichier STIX 2.1 ou MISP.",
      "Menu Affichage : tableau, liste, valeurs seules, colonnes, taille du texte. Nouveau thème par défaut ; l'ancien s'appelle Ambre.",
      "Moins de requêtes vers archive.org : une page identique n'est téléchargée qu'une fois, et un scan s'arrête quand l'accès est refusé.",
      "Une page qui bloque la lecture ne fait plus échouer le scan, et un scan qui atteint sa limite de durée garde ce qu'il a lu.",
      "Nouvelle catégorie : les mots de passe et secrets écrits à côté de leur nom. Les fichiers sensibles que l'archive garde sans qu'aucune page y mène sont listés aussi.",
      "Face à un scan plus ancien, les jetons JWT et certains liens paraissent nouveaux sans l'être : ils sont écrits ou reconnus autrement.",
      "Les mentions légales disent ce qui est envoyé, à qui, ce qui est conservé et combien de temps. Elles disaient à tort que le domaine saisi n'était jamais envoyé au serveur.",
    ], en: [
      "The report opens on its findings: a table, a search by fields, groups, and from each value the ones that share the same identifier.",
      "A value that another of your scans also holds is marked, with a link to the other report; My scans looks a value up in every scan.",
      "The site is drawn year by year; clicking a year filters the whole report.",
      "Each value says what became of it, with the day and the capture that show it. \u201cStill there\u201d is said only of a page captured lately; the others are \u201cNot captured since\u201d, \u201cPage gone\u201d, \u201cNot read again\u201d or \u201cRemoved\u201d.",
      "A new view, Page changes: what was removed from a page or added to it from one capture to the next, with the dates and the findings that went at the same time.",
      "A case file per domain, kept in your browser: to check, kept, set aside, and a note.",
      "The findings you kept go out as a report, in Markdown or on paper, with their captures and your notes, or as a STIX 2.1 or MISP file.",
      "A Display menu: table, list, values only, columns, size of the text. A new default theme; the former one is called Ambre.",
      "Fewer requests to archive.org: an identical page is downloaded once, and a scan stops when access is refused.",
      "A page that blocks the reading no longer makes the scan fail, and a scan that reaches its time limit keeps what it has read.",
      "A new category: passwords and secrets written next to their name. Sensitive files the archive holds and no page leads to are listed too.",
      "Against an older scan, JWT tokens and some links look new without being so: they are written or recognised another way.",
      "The legal page says what is sent, to whom, what is kept and for how long. It wrongly said that the domain typed was never sent to the server.",
    ] },
  { v: '3.0', date: '2026-12', fr: [
      "Nouvelle interface : un rapport qui s'ouvre sur une synthèse, des trouvailles groupées par niveau, un tableau triable et une chronologie, en français jusque dans les faits saillants.",
      "Choisir un scan : trois profondeurs exprimées en pages et en minutes, Standard par défaut.",
      "22 nouveaux types de trouvailles : code serveur publié, identifiants dans les URL, pages d'erreur, liens vers des fichiers secrets, versions des extensions et des bibliothèques…",
      "Inventaire daté de chaque adresse archivée, avec la preuve de ce qui a été supprimé, et comparaison de deux scans d'un même domaine.",
      "Liens sortants : les domaines uniques ont leur ligne dans la liste des catégories, et « Copier la colonne » copie les domaines.",
      "Les pages archivées sont lues en entier et dans leur encodage, et une pause demandée par archive.org arrête toutes les requêtes, même après un redémarrage.",
      "Moins de fausses fuites, et des fuites jusqu'ici invisibles : clés privées, identifiants de base de données, sauvegardes.",
      "Ligne de commande (python -m waytrace scan) et export JSON Lines.",
      "Common Crawl en seconde archive, désactivé par défaut.",
      "Une instance locale ne peut plus être pilotée depuis une page web, et l'export HTML s'ouvre hors ligne sans contacter personne.",
    ], en: [
      "A new interface: a report that opens on a summary, findings grouped by level, a sortable table and a timeline, in French down to the highlights.",
      "Choosing a scan: three depths in pages and minutes, Standard by default.",
      "22 new kinds of findings: server code served as text, logins in URLs, error pages, links to secret files, plugin and library versions…",
      "A dated inventory of every archived address, with the proof of what was removed, and two scans of a domain compared.",
      "Outgoing links: unique domains have their own line in the list of categories, and \u201cCopy column\u201d copies the domains.",
      "Archived pages are read in full and in their own encoding, and a pause asked by archive.org stops every request, even after a restart.",
      "Fewer false leaks, and leaks nothing used to catch: private keys, database credentials, backups.",
      "A command line (python -m waytrace scan) and a JSON Lines export.",
      "Common Crawl as a second archive, off by default.",
      "A web page can no longer drive a local instance, and the HTML export opens offline without contacting anyone.",
    ] },
  { v: '2.4', date: '2026-11', fr: [
      "Un scan se lance en un clic avec les réglages recommandés, et la durée estimée est donnée sous forme de fourchette.",
      "Si archive.org demande de ralentir, le scan patiente puis repart tout seul.",
      "Le filtre du rapport cherche dans toutes les catégories.",
      "Mes scans : export, lien et « Réessayer » sur chaque ligne.",
      "Rapport : menu Exporter et date de conservation affichée.",
      "Si vous saisissez un e-mail, un pseudo ou un site comme gmail.com, WayTrace explique ce qu'il peut analyser.",
      "Liens sortants : nouvelle vue regroupée par domaine.",
      "Les catégories chat, marketing, paiement, applications et CDN affichent maintenant leur valeur.",
      "Rapport : les onglets indiquent si un résultat est encore présent ou s'il a été retiré du site.",
      "Un seul bouton « Votre avis » pour proposer une idée ou signaler un bug.",
      "Nouvelle page Nouveautés.",
    ], en: [
      "A scan starts in one click with the recommended settings, and the estimated duration is shown as a range.",
      "When archive.org asks to slow down, the scan waits and resumes by itself.",
      "The report filter searches every category.",
      "My scans: export, link and Try again on every row.",
      "Report: Export menu and retention date shown.",
      "If you type an email, a handle or a site like gmail.com, WayTrace explains what it can scan.",
      "Outgoing links: new view grouped by domain.",
      "The chat, marketing, payment, app and CDN categories now show their value.",
      "Report: the tabs show whether a finding is still present or was removed from the site.",
      "A single Feedback button to suggest an idea or report a bug.",
      "New changelog page.",
    ] },
  { v: '2.2', date: '2026-10', fr: [
      "Un scan qui atteint sa limite de temps conserve les pages déjà récupérées.",
      "Extraction plus précise : moins de faux résultats, et des résultats retrouvés (sous-domaines, IP internes, Joomla, Drupal).",
      "Annuler un scan arrête vraiment son téléchargement, et un scan supprimé ne réapparaît plus.",
      "La recherche dans les pages archivées couvre toute la période et indique quand elle est partielle.",
      "Sécurité renforcée, notamment sur l'affichage des pages archivées.",
    ], en: [
      "A scan that reaches its time limit keeps the pages already fetched.",
      "More accurate extraction: fewer false findings, and recovered ones (subdomains, internal IPs, Joomla, Drupal).",
      "Cancelling a scan really stops its download, and a deleted scan no longer reappears.",
      "Search in the archived pages covers the whole period and says when it is partial.",
      "Security hardening, notably in how archived pages are displayed.",
    ] },
  { v: '2.1', date: '2026-10', fr: [
      "Les points clés d'un rapport indiquent précisément ce qu'ils ont trouvé.",
      "Thème, palette et langue ont chacun leur bouton.",
      "Le numéro de version s'affiche à côté du logo.",
    ], en: [
      "A report's highlights say exactly what they found.",
      "Mode, palette and language each have their own button.",
      "The version number shows next to the logo.",
    ] },
  { v: '2.0', date: '2026-09', fr: [
      "Nouveau rapport : catégories, activité dans le temps et curseur de période.",
      "Export HTML lisible hors ligne.",
      "Interface entièrement en français et en anglais.",
      "Possibilité de suggérer une idée, en plus de signaler un bug.",
    ], en: [
      "New report: categories, activity over time and a period slider.",
      "HTML export readable offline.",
      "Full interface in French and English.",
      "Suggest an idea, in addition to reporting a bug.",
    ] },
];

function _verNotes(n) { return LANG === 'fr' ? (n.fr || []).map(_frSpaces) : n.en || []; }

// A version shows its first few notes; the rest wait behind "See more", so
// the page reads as a list of versions rather than one long wall of text.
const CL_SHOWN = 3;

function _renderVerPop(short) {
  const pop = document.getElementById('home-ver-pop');
  if (!pop) return;
  const cur = CHANGELOG_NOTES.find(n => n.v === short) || CHANGELOG_NOTES[0];
  const notes = _verNotes(cur), more = notes.length - CL_SHOWN;
  pop.innerHTML = `<p class="hv-k">${esc(t('ver.new_in').replace('{v}', cur.v))}</p>`
    + `<ul>${notes.slice(0, CL_SHOWN).map(x => `<li>${esc(x)}</li>`).join('')}</ul>`
    + `<a class="hv-all" href="#/changelog">${esc(more > 0 ? _plural(t('ver.more_n').replace('{n}', more)) : t('ver.all'))} <span aria-hidden="true">→</span></a>`;
}

// A mouse over the badge opens it. A finger is not one: its press comes with a
// "mouse over" of its own, which opened the notes just before the press closed
// them. For the same reason a press never closes what the mouse has opened.
let _verHover = false;
function _verPopShow(on) {
  const el = document.getElementById('home-ver');
  if (!el) return;
  el.classList.toggle('open', on);
  el.querySelector('.home-ver-btn').setAttribute('aria-expanded', String(on));
}
function verPopHover(ev, on) {
  if (ev.pointerType !== 'mouse') return;
  _verHover = on;
  _verPopShow(on);
}
function toggleVerPop(ev) {
  const el = document.getElementById('home-ver');
  if (!el) return;
  ev && ev.stopPropagation();
  _verPopShow(_verHover || !el.classList.contains('open'));
}
document.addEventListener('click', (e) => {
  const el = document.getElementById('home-ver');
  if (el && el.classList.contains('open') && !el.contains(e.target)) _verPopShow(false);
});
document.addEventListener('keydown', (e) => {
  const el = document.getElementById('home-ver');
  if (e.key !== 'Escape' || !el || !el.classList.contains('open')) return;
  const inside = el.contains(document.activeElement);
  _verPopShow(false);
  if (inside) el.querySelector('.home-ver-btn').focus();
});

function renderChangelogPage() {
  const host = document.getElementById('changelog-list');
  if (!host) return;
  host.innerHTML = CHANGELOG_NOTES.map((n, i) => `
    <section class="cl-ver">
      <h2>${esc(`${t('ver.v')} ${n.v}, ${_monthName(n.date)}`)}${i === 0 ? ` (${esc(t('ver.current'))})` : ''}</h2>
      <ul class="cl-notes">${_verNotes(n).map(x => `<li>${esc(x)}</li>`).join('')}</ul>
    </section>`).join('');
}


// A line that changes every few seconds while archive.org answers, so a wait
// of a minute or two does not look like a frozen page. Decorative: the
// element is aria-hidden, the step itself is announced once. It stops on its
// own once `whileFn` says the wait is over or the element left the page.
// One line that informs: the others came in turn and said nothing of the
// wait, two of them anecdotes.
const PATIENCE_LINES = {
  scope: ['wait.long'],
  run: ['wait.long'],
};
const PATIENCE_MS = 6000;
const _patienceTimers = new WeakMap();
function patienceStart(el, set, whileFn) {
  if (!el) return;
  patienceStop(el);
  const keys = PATIENCE_LINES[set] || [];
  if (!keys.length) return;
  let i = 0;
  const show = () => {
    if (!el.isConnected || (whileFn && !whileFn())) { patienceStop(el); return; }
    // Its key stays on it: drawn once, it is applyI18n that puts it in
    // another language.
    el.dataset.wait = keys[i++ % keys.length];
    el.textContent = t(el.dataset.wait);
    // Restart the fade-in on each new line.
    el.classList.remove('is-in'); void el.offsetWidth; el.classList.add('is-in');
  };
  el.hidden = false;
  show();
  // A single line stays: drawn again, it faded in again every few seconds.
  _patienceTimers.set(el, keys.length > 1 ? setInterval(show, PATIENCE_MS) : 0);
}
function patienceStop(el) {
  if (!el) return;
  clearInterval(_patienceTimers.get(el));
  _patienceTimers.delete(el);
  el.hidden = true;
  el.textContent = '';
  delete el.dataset.wait;
}

/* Whether the "archive.org asked for a pause" callout shows. A pause of a
   few seconds is the ordinary pace of a scan: shown, the callout came and
   went every two seconds. It now shows for a pause of ARC_SHOW_S or more,
   and once shown stays until the pause has been over for ARC_TAIL_MS. */
const ARC_SHOW_S = 15;
const ARC_TAIL_MS = 4000;
let _arcShown = false, _arcUntil = 0;
function _arcBanner(anyPause, seconds, now = Date.now()) {
  if (seconds >= ARC_SHOW_S) _arcShown = true;
  if (_arcShown && anyPause) _arcUntil = now + ARC_TAIL_MS;
  if (_arcShown && now >= _arcUntil) _arcShown = false;
  return _arcShown;
}
function _scanPhaseIndex(step) {
  const s = (step || '').toLowerCase();
  if (s.includes('extract')) return 3;
  if (s.includes('scrap'))   return 2;
  if (s.includes('select'))  return 1;
  return 0;   // starting / fetching CDX / using selected snapshots
}
// The steps of a scan, top to bottom: done (a check), under way (the ring
// and the figures), to come (its number).
function _phasesHTML() {
  return SCAN_PHASES.map((p, i) =>
    `<li class="step pub-phase" data-i="${i}"><span class="step-mark">${icon('check')}<span class="step-n">${i + 1}</span></span>`
    + `<span class="step-name">${esc(t(p))}</span><div class="step-body"><span class="step-fact"></span></div><span class="step-time"></span></li>`).join('');
}
// What the first two steps came to, beside their name: how many captures the
// index listed, which pages were chosen among them (job.live_history).
function _stepFacts(root, h) {
  const put = (i, txt) => { const el = root.querySelector(`.pub-phase[data-i="${i}"] .step-fact`); if (el) el.textContent = txt; };
  put(0, h && h.captures ? t('run.f.index').replace('{n}', nfmt(h.captures)) : '');
  put(1, h && h.pages && h.from && h.to
    ? t('run.f.choose').replace('{n}', nfmt(h.pages)).replace('{a}', _monthName(h.from)).replace('{b}', _monthName(h.to)) : '');
}
// The seconds of each step, from the scan's own record (job.timings): a
// step over says how long it took. Choosing pages has no record of its own:
// it is part of reading the index.
const SCAN_STEP_TIMINGS = [['index_seconds'], [], ['download_seconds'], ['extraction_seconds', 'finalize_seconds']];
function _updatePhases(root, idx, timings) {
  root.querySelectorAll('.pub-phase').forEach(el => {
    const i = +el.dataset.i;
    el.classList.toggle('done', i < idx);
    el.classList.toggle('now', i === idx);
    if (i === idx) el.setAttribute('aria-current', 'step'); else el.removeAttribute('aria-current');
    const keys = SCAN_STEP_TIMINGS[i] || [];
    const secs = keys.reduce((a, k) => a + (Number((timings || {})[k]) || 0), 0);
    const tm = el.querySelector('.step-time');
    if (tm) tm.textContent = i < idx && keys.length && secs > 0 ? _r2Dur(secs) : '';
  });
  // The figures of the step under way sit under its name and the ring in its
  // mark: moved, not rebuilt, so the bar keeps its transition.
  const cur = root.querySelector(`.pub-phase[data-i="${idx}"]`);
  if (!cur) return;
  const box = root.querySelector('.step-live'), ring = root.querySelector('.pub-run-spinner');
  const body = cur.querySelector('.step-body'), mark = cur.querySelector('.step-mark');
  if (box && box.parentNode !== body) body.appendChild(box);
  if (ring && ring.parentNode !== mark) mark.appendChild(ring);
  // Reading the index and choosing pages show no figures: say what happens.
  let pt = root.querySelector('.pub-patience');
  if (idx < 2) {
    if (!pt) {
      pt = document.createElement('p');
      pt.className = 'patience pub-patience';
      pt.setAttribute('aria-hidden', 'true');
    }
    if (pt.parentNode !== body) body.appendChild(pt);
    if (!_patienceTimers.has(pt)) patienceStart(pt, 'run');
  } else if (pt) {
    patienceStop(pt);
    pt.remove();
  }
  // A screen reader hears the change of step, not every page (UX-46).
  const sr = root.querySelector('.pub-run-sr');
  if (sr && root.dataset.phase !== String(idx)) { root.dataset.phase = String(idx); sr.textContent = t(SCAN_PHASES[idx]); }
}

/* What a running scan has found so far: a line per category, its count and
   its first values (job.live_preview), a few per category. The server
   computes those as the report will: masked and filtered. Keys, passwords and
   the like come first, then the largest, an order one can see. No level is
   shown: levels come from the highlights, made at the end of the scan, so
   they are not guessed here. A value not shown at the previous poll fades in. */
const LIVE_PV_COLS = 3;
let _livePvSeen = { id: null, keys: new Set() };
function _liveSecret(c) { const m = CAT_META[c] || {}; return m.group === 'sensitive' && m.level === 'LEAK' ? 1 : 0; }
function _liveFindingsHTML(counts, id, preview) {
  if (!counts || typeof counts !== 'object') return '';
  const entries = Object.entries(counts).filter(([, n]) => n > 0)
    .sort((a, b) => _liveSecret(b[0]) - _liveSecret(a[0]) || b[1] - a[1]);
  if (!entries.length) return '';
  if (_livePvSeen.id !== id) _livePvSeen = { id, keys: new Set() };
  const seen = _livePvSeen.keys, first = !seen.size;
  const rows = entries.map(([c, n]) =>
    `<tr role="row" class="live-row"><td role="cell" class="c-cat">${esc(catLabel(c))}</td><td role="cell" class="c-num">${nfmt(n)}</td>`
    + `<td role="cell" class="c-some">${_livePreviewHTML(preview && preview[c], c, seen, first)}</td></tr>`).join('');
  const total = entries.reduce((s, [, n]) => s + n, 0), nc = entries.length;
  return `<h2 class="sec-h">${esc(t(nc === 1 ? 'run.live.h1' : 'run.live.h').replace('{n}', nfmt(total)).replace('{c}', nc))}</h2>`
    + `<table role="table" class="tbl live-t"><thead role="rowgroup"><tr role="row"><th role="columnheader" scope="col">${esc(t('tb.cat'))}</th><th role="columnheader" scope="col" class="c-num">${esc(t('tb.values'))}</th>`
    + `<th role="columnheader" scope="col" class="c-some">${esc(t('tb.some'))}</th></tr></thead><tbody role="rowgroup">${rows}</tbody></table>`;
}
function _livePreviewHTML(pv, c, seen, first) {
  if (!pv || !Array.isArray(pv.top)) return '';
  return pv.top.slice(0, LIVE_PV_COLS).map(it => {
    const v = it ? String(_v2ItemValue(c, it) || '').trim() : '';
    if (!v) return '';
    const key = c + '\u0000' + v, fresh = !first && !seen.has(key);
    seen.add(key);
    return `<code class="live-pv-val${fresh ? ' is-in' : ''}" title="${escAttr(v)}">${esc(v)}</code>`;
  }).join('');
}

// The line under the domain of a running scan: for how long it has run and
// when it was launched (UX-38).
function _runMetaHTML(job) {
  const at = job.created_at ? new Date(/Z$|[+-]\d\d:?\d\d$/.test(job.created_at) ? job.created_at : job.created_at + 'Z') : null;
  if (!at || isNaN(at)) return esc(t('Running'));
  // created_at is when the scan was asked for: the time in the queue is not
  // time it has run.
  at.setTime(at.getTime() + 1000 * (Number((job.timings || {}).queued_seconds) || 0));
  const mins = Math.max(1, Math.round((Date.now() - at.getTime()) / 60000));
  const d = mins < 60 ? t('rp.ago.min').replace('{n}', mins)
    : t('est.h').replace('{h}', Math.floor(mins / 60)).replace('{m}', String(mins % 60).padStart(2, '0'));
  return esc(t('run.meta').replace('{d}', d)
    .replace('{t}', at.toLocaleTimeString(LANG === 'fr' ? 'fr-FR' : 'en-GB', { hour: '2-digit', minute: '2-digit' })));
}

// A scan kept in the queue by a pause of archive.org (job.held, worked out by
// the server at each answer): the time it may start at the earliest, and who
// asked for the pause.
function _heldText(held) {
  const at = new Date(Date.now() + (Number(held.seconds) || 0) * 1000)
    .toLocaleTimeString(LANG === 'fr' ? 'fr-FR' : 'en-GB', { hour: '2-digit', minute: '2-digit' });
  const why = held.by === 'block' || held.by === 'asked' ? held.by : 'own';
  return t('run.held.at').replace('{t}', at).replace('{why}', t('run.held.' + why));
}

/* classify_failure writes three or four careful sentences per failure and
   _failure_meta stores only the code beside them, so the page used to render
   the code itself: a scan that timed out told you "cdx_timeout" and nothing
   more. The sentences live in the i18n maps now, keyed by that code, which is
   also what makes them translatable. A code this build has never heard of
   falls back to whatever the server said, then to the generic line, never to
   the token. */
function _failureText(code, step) {
  if (code) {
    const key = 'err.' + code;
    const txt = t(key);
    if (txt !== key) return txt;
  }
  return step || t('err.unexpected');
}

function renderPublicScan(job) {
  _lastScanPayload = job;      // so a language switch can rebuild this view
  $('public-scan-domain').textContent = job.domain || '';
  const meta = $('public-scan-meta');
  meta.removeAttribute('role');   // its running figures are not to be read out every minute
  const status = job.status;
  const prevStatus = publicScanLastStatus;   // to detect the running -> completed moment
  publicScanLastStatus = status;
  const body = $('public-scan-body');
  const actions = $('public-scan-actions');
  if (status !== 'running') _runStats = null;   // reset between phases / scans
  if (status === 'queued') _scanTabTitle(t('In queue'), job.domain);
  // A scan that ends while the tab is in the background says how in its
  // title. The report sets its own (see _reportTabTitle).
  else if (status === 'failed' || status === 'cancelled') _scanTabTitle(t(status === 'failed' ? 'Failed' : 'Cancelled'), job.domain);
  else if (status !== 'running') _defaultTitle();

  if (status === 'queued') {
    actions.style.display = 'none';
    const pos = Math.max(job.position || 1, 1);
    // The pause that holds the queue first, then the scans ahead.
    const eta = (job.eta_seconds || 0) + (job.held ? Number(job.held.seconds) || 0 : 0);
    const total = Math.max(job.total_in_queue || pos, pos);
    meta.textContent = t('In queue');
    // Built once, like the running page below: this answer comes every two
    // seconds, and drawing the whole block again took the focus off its button
    // and would take away the question asked before giving the scan up.
    let queue = body.querySelector('.pub-queue');
    if (!queue) {
      body.innerHTML = `
      <div class="pub-queue">
        <dl class="pub-facts">
          <div><dt>${esc(t('run.q.pos'))}</dt><dd class="pub-state-num"></dd></div>
          <div><dt>${esc(t('run.q.wait'))}</dt><dd class="pub-state-eta"></dd></div>
          <div class="pub-held" hidden><dt>${esc(t('run.held.h'))}</dt><dd class="pub-held-say"></dd></div>
        </dl>
        <div class="pub-run-stop">${_stopScanHTML(false)}</div>
        <p class="pub-run-note">${esc(t('run.close'))}</p>
        ${typeof _closeTabLine === 'function' ? _closeTabLine() : ''}
      </div>
      ${typeof renderPrivacyCard === 'function' ? renderPrivacyCard(job) : ''}
    `;
      if (typeof wireCopyShareLink === 'function') wireCopyShareLink();
      queue = body.querySelector('.pub-queue');
    }
    queue.querySelector('.pub-state-num').textContent = t('run.q.of').replace('{p}', nfmt(pos)).replace('{n}', nfmt(total));
    queue.querySelector('.pub-state-eta').textContent = eta ? formatEta(eta) : t('Starting shortly…');
    // archive.org is left alone for now: the scan waits for it here, and
    // starts by itself once the pause is over.
    const held = queue.querySelector('.pub-held');
    held.hidden = !job.held;
    queue.querySelector('.pub-held-say').textContent = job.held ? _heldText(job.held) + '. ' + t('run.held.alone') : '';
  } else if (status === 'running') {
    actions.style.display = 'none';
    // Percentage from REAL work: pages scraped X/N (the scrape phase is nearly
    // all the wall-clock time). No arbitrary phase floor. Kept monotonic.
    // One figure per phase, and it is the one the sentence above it states:
    // the page used to read "Scraped 132 / 400 archived pages" over a large
    // "24%", the page count squeezed into the first 74% of an overall bar.
    // Where the scan is overall is said by the row of phases.
    const phaseIdx = _scanPhaseIndex(job.step);
    const now = Date.now();
    let stepTxt, pctTxt = '', etaTxt = '', fillPct = null;   // fillPct null => indeterminate
    let done = 0, total = 0;
    if (phaseIdx === 3) {
      // Extraction phase: findings stream in live via job.live_counts. The
      // server has no measure of how far this last pass is, only a fixed
      // "94", which followed "100%" of the pages and read as going backwards:
      // no figure here, and a bar that says "working" rather than "how much".
      // Check this BEFORE the "X/N" match because the step reads "Extracting X/N" too.
      stepTxt = t('Extracting & cross-referencing…');
      _runStats = null;   // the page-rate ETA no longer applies
    } else {
      const m = (job.step || '').match(/(\d+)\s*\/\s*(\d+)/);
      if (m) {
        done = +m[1]; total = Math.max(+m[2], 1);
        let p = Math.round((done / total) * 100);          // the share of the pages, as the sentence says it
        // Pages from this server's disk come all at once: the pace that counts
        // for the pages left is that of those asked of archive.org.
        const asked = done - (Number(job.pages_from_cache) || 0);
        if (!_runStats) _runStats = { pct: 0, rate: 0, lastDone: asked, lastTime: now };
        // Captures asked for again come with a total of their own: the bar
        // stayed at 100% over "1 of 12".
        if (_runStats.total !== total) { _runStats.total = total; _runStats.pct = 0; }
        p = Math.min(100, Math.max(_runStats.pct, p));     // never regress
        _runStats.pct = p;
        // Observed page rate (EMA) -> honest ETA.
        const dt = (now - _runStats.lastTime) / 1000;
        if (asked > _runStats.lastDone && dt > 0.25) {
          const inst = (asked - _runStats.lastDone) / dt;
          _runStats.rate = _runStats.rate ? _runStats.rate * 0.6 + inst * 0.4 : inst;
          _runStats.lastDone = asked; _runStats.lastTime = now;
        }
        const remaining = Math.max(0, total - done);
        stepTxt = t('run.count').replace('{done}', nfmt(done)).replace('{total}', nfmt(total));
        pctTxt = p + (LANG === 'fr' ? '\u00a0%' : '%');
        etaTxt = (_runStats.rate > 0 && remaining > 0)
          ? _fmtEtaSecs(Math.round(remaining / _runStats.rate)) : t('estimating…');
        if (_runStats.rate > 0 && remaining > 0) etaTxt += ' · ' + t('run.rate').replace('{n}', nfmt(Math.max(1, Math.round(_runStats.rate * 60))));
        fillPct = p;
      } else {
        // Setup phase (querying archive.org, selecting): honest indeterminate bar.
        // The pages are chosen and none has come yet: how many they are is said
        // one line above.
        stepTxt = phaseIdx === 2 ? t('run.first') : _stepText(job.step) || t('Preparing scan…');
      }
    }
    meta.innerHTML = _runMetaHTML(job);
    // Build the running scaffold ONCE, then patch only the dynamic text/width on
    // every poll. Rebuilding innerHTML each tick recreated the spinner node (its
    // rotation restarted from 0deg -> the visible stutter) and reset the bar's
    // width transition. Keeping the nodes alive lets both animate smoothly.
    let live = body.querySelector('.pub-run-live');
    if (!live) {
      // One column: the site as it is being read, the steps with their figures,
      // then the values as they come. A pause asked by archive.org is said
      // with the steps, as a pause and not as a stall.
      body.innerHTML = `
        <div class="pub-run pub-run-live">
          <section class="run-strata" aria-label="${escAttr(t('run.st.title'))}">
            <div class="run-fig"></div>
            <p class="run-say"></p>
          </section>
          <section class="pub-run-card" aria-labelledby="pub-run-h">
            <h2 class="sr-only" id="pub-run-h">${esc(t('run.progress'))}</h2>
            <p class="sr-only pub-run-sr" aria-live="polite"></p>
            <div class="callout callout-warn pub-arc" role="status" hidden></div>
            <div class="callout callout-warn pub-cc" role="status" hidden></div>
            <ol class="steps pub-phases">${_phasesHTML()}</ol>
            <div class="pub-run-spinner" aria-hidden="true"></div>
            <div class="step-live">
              <div class="step-count"><span class="pub-run-step"></span><span class="pub-run-pct"></span></div>
              <div class="pub-run-bar" role="progressbar" aria-label="${escAttr(t('run.bar'))}"><div class="pub-run-bar-fill"></div></div>
              <div class="pub-run-eta"></div>
            </div>
            <div class="pub-run-stop">${_stopScanHTML(false)}</div>
            <p class="pub-run-note">${esc(t('run.close'))}</p>
          </section>
          <section class="pub-live" aria-label="${escAttr(t('run.live.label'))}" hidden></section>
          <p class="pub-run-wb"><span>${esc(t('Pages analysed from'))}</span> <img class="wb-logo" src="/icons/wayback.svg" alt="Wayback Machine"></p>
        </div>
        ${typeof renderPrivacyCard === 'function' ? renderPrivacyCard(job) : ''}
      `;
      if (typeof wireCopyShareLink === 'function') wireCopyShareLink();
      live = body.querySelector('.pub-run-live');
    }
    const stepEl = live.querySelector('.pub-run-step');
    const pctEl  = live.querySelector('.pub-run-pct');
    const barEl  = live.querySelector('.pub-run-bar');
    const fillEl = live.querySelector('.pub-run-bar-fill');
    const etaEl  = live.querySelector('.pub-run-eta');
    _updatePhases(live, phaseIdx, job.timings);
    _stepFacts(live, job.live_history);
    stepEl.textContent = stepTxt;
    // The site as it is being read. Before the first page there is nothing to
    // draw, and the line under it says so.
    const fig = live.querySelector('.run-fig'), say = live.querySelector('.run-say');
    const drawn = Scenes.live(fig, job, phaseIdx === 3 ? 1 : total ? done / total : 0);
    if (say) say.textContent = t(drawn ? 'run.st.note' : 'run.st.wait');
    // Common Crawl, when the instance offers it: its own state, apart from
    // archive.org's. A scan that reads it waits a pause out.
    const ccEl = live.querySelector('.pub-cc');
    if (ccEl) {
      const reads = job.source === 'commoncrawl' || job.source === 'both';
      const st = reads && _ccOn() && _lastCc ? _lastCc.state : 'ok';
      ccEl.hidden = !st || st === 'ok';
      if (!ccEl.hidden) {
        const left = Math.max(0, parseInt(_lastCc.cooldown_remaining, 10) || 0);
        ccEl.innerHTML = icon('clock') + `<div class="callout-body"><span class="callout-title">${esc(t(st === 'paused' ? 'cc.run.paused_h' : 'cc.run.slow_h'))}</span>`
          + esc(st === 'paused' && left ? t('cc.run.paused').replace('{d}', _r2Dur(left)) : t(st === 'paused' ? 'cc.run.paused0' : 'cc.run.slow')) + `</div>`;
      }
    }
    // archive.org asked every client to slow down: the scan waits, then goes
    // on by itself. Said by the scan itself (job.archive_pause), else by the
    // service status the page polls.
    const arcEl = live.querySelector('.pub-arc');
    if (arcEl) {
      const ap = job.archive_pause && job.archive_pause.seconds > 0 ? job.archive_pause : null;
      const svcLeft = _lastArc && _lastArc.state === 'paused' ? Math.max(0, parseInt(_lastArc.cooldown_remaining, 10) || 0) : 0;
      const paused = _arcBanner(!!ap || !!(_lastArc && _lastArc.state === 'paused'), Math.max(ap ? ap.seconds : 0, svcLeft));
      arcEl.hidden = !paused;
      if (paused) {
        const left = ap ? ap.seconds : svcLeft;
        arcEl.innerHTML = icon('clock') + `<div class="callout-body"><span class="callout-title">${esc(t('run.arc.h'))}</span>`
          + esc(left ? t('run.arc.p').replace('{d}', _r2Dur(left)) : t('run.arc.p0')) + `</div>`;
      }
    }
    _scanTabTitle(pctTxt || t('Running'), job.domain);
    pctEl.textContent = pctTxt;  pctEl.style.display = pctTxt ? '' : 'none';
    etaEl.textContent = etaTxt;  etaEl.style.display = etaTxt ? '' : 'none';
    // Drawn again only when it changed: a value someone is selecting to copy
    // must not be taken away every second.
    const liveEl = live.querySelector('.pub-live');
    const liveKey = JSON.stringify([LANG, job.live_counts, job.live_preview]);
    if (liveEl && liveEl.dataset.key !== liveKey) {
      liveEl.dataset.key = liveKey;
      liveEl.innerHTML = _liveFindingsHTML(job.live_counts, job.url_id, job.live_preview);
      liveEl.hidden = !liveEl.innerHTML;
    }
    if (fillPct === null) {
      barEl.classList.add('indeterminate');
      fillEl.style.width = '';
      barEl.removeAttribute('aria-valuenow');
      barEl.removeAttribute('aria-valuetext');
    } else {
      barEl.classList.remove('indeterminate');
      fillEl.style.width = fillPct + '%';
      barEl.setAttribute('aria-valuemin', '0');
      barEl.setAttribute('aria-valuemax', String(total));
      barEl.setAttribute('aria-valuenow', String(done));
      barEl.setAttribute('aria-valuetext', stepTxt);
    }
  } else if (status === 'completed') {
    // Clear the loading skeleton (this view is about to be hidden) and switch
    // to the rich results view via the adapter.
    if (body) body.innerHTML = '';
    if (meta) meta.innerHTML = '';
    _scanEndedUnseen = (prevStatus === 'running' || prevStatus === 'queued') && document.hidden === true;
    renderV2InLegacyView(job);
    // Completion moment: if this scan was running in this session, a brief,
    // neutral toast on arrival ("Scan complete · N findings, M categories").
    if (prevStatus === 'running' || prevStatus === 'queued') {
      try {
        const res = job.results || {};
        let nf = 0, nc = 0;
        for (const k in res) {
          if (k === 'highlights' || !Array.isArray(res[k])) continue;
          if (res[k].length) { nf += res[k].length; nc += 1; }
        }
        showToast(`${t('Scan complete')} · ${nf} ${t('findings')} · ${nc} ${t('categories')}`);
      } catch (_) {}
    }
    return;
  } else if (status === 'failed' || status === 'cancelled') {
    actions.style.display = 'none';
    meta.textContent = '';
    const why = (job.meta && job.meta.error) || '';
    body.innerHTML = `
      <div class="pub-end">
        <h2 class="sec-h">${status === 'cancelled' ? t('Scan cancelled') : t('Scan failed')}</h2>
        <p>${esc(_failureText(why, job.step))}</p>
        <div class="pub-end-acts">
          ${why === 'cdx_refused' ? '' : `<a href="#/scope/${encodeURIComponent(job.domain || '')}" class="btn btn-primary">${t('Try again')}</a>`}
          <a href="#/" class="btn">${t('Back to homepage')}</a>
        </div>
      </div>
    `;
  }
}

// BEGIN GENERATED: category labels (python -m services.extractor --write, from backend/; edit the registry, not this block)
const CAT_LABELS = {
  emails: 'Emails',
  subdomains: 'Subdomains',
  api_keys: 'API keys',
  cloud_buckets: 'Cloud buckets',
  analytics_trackers: 'Analytics & trackers',
  endpoints: 'Endpoints',
  assets: 'Asset files',
  social_profiles: 'Social profiles',
  technologies: 'Tech stack',
  persons: 'Named persons',
  phones: 'Phone numbers',
  organizations: 'Organizations',
  addresses: 'Postal addresses',
  linked_documents: 'Linked documents (PDF, etc.)',
  html_comments: 'HTML comments',
  meta_info: 'Meta tags',
  html_titles: 'HTML titles',
  jwt_tokens: 'JWT tokens',
  directory_listings: 'Directory listings',
  hidden_fields: 'Hidden form fields',
  internal_ips: 'Internal IPs',
  adsense_ids: 'Ad IDs',
  verification_tags: 'Verification tags',
  iframe_sources: 'Iframe sources',
  js_urls: 'JavaScript URLs',
  connection_strings: 'Connection strings',
  crypto_addresses: 'Crypto wallets',
  favicons: 'Favicons',
  outgoing_links: 'Outgoing links',
  hosting: 'Hosting providers',
  http_headers: 'HTTP headers',
  french_business_ids: 'French business IDs',
  analytics_ids: 'Analytics IDs',
  cookie_consent: 'Cookie consent',
  rss_feeds: 'RSS feeds',
  github_repos: 'GitHub repositories',
  sitemaps_and_robots: 'Sitemaps & robots',
  pgp_keys: 'PGP keys',
  bug_bounty_programs: 'Bug bounty programs',
  captcha_providers: 'Captcha providers',
  status_pages: 'Status pages',
  job_boards: 'Job boards',
  auth_providers: 'Auth providers',
  support_chat: 'Chat & support widgets',
  email_marketing: 'Marketing & CRM',
  payment_processors: 'Payment & commerce',
  mobile_apps: 'Mobile apps',
  cdn_accounts: 'Media & content CDNs',
  source_code_leaks: 'Unprocessed server code',
  url_credentials: 'Credentials in URLs',
  assigned_secrets: 'Passwords and secrets',
  error_messages: 'Error messages',
  server_paths: 'Server paths',
  sensitive_paths: 'Sensitive files',
  internal_hosts: 'Internal host names',
  cms_components: 'CMS components',
  js_libraries: 'JavaScript libraries',
  external_resources: 'Third-party resources',
  csp_sources: 'Content security policy',
  related_domains: 'Related domains',
  microsoft365_tenants: 'Microsoft 365 tenants',
  baas_configs: 'Backend-as-a-service projects',
  cloud_resource_ids: 'Cloud resources',
  affiliate_ids: 'Affiliate IDs',
  gravatar_hashes: 'Gravatar hashes',
  usernames: 'Account names',
  bank_details: 'Bank details',
  company_registrations: 'Company numbers (Europe)',
  invite_links: 'Invitation links',
  messaging_handles: 'Messaging handles',
  shared_documents: 'Shared documents',
  paste_and_file_hosting: 'Pastes and file drops',
  darknet_addresses: 'Darknet addresses',
  // Keys of scans saved before a category was renamed.
  jwt: 'JWT tokens',
  bug_bounty: 'Bug bounty programs',
  jsonld_structured: 'JSON-LD structured data',
  crypto: 'Crypto wallets',
  dirlist: 'Directory listings',
};
// Highest level a finding of the category can be given, its picker group,
// and whether it collects personal data (empty unless the instance turns
// on PERSONAL_DATA_CATEGORIES).
const CAT_META = {
  emails: {level: 'PIVOT', group: 'identity', personal: false},
  subdomains: {level: 'PIVOT', group: 'identity', personal: false},
  api_keys: {level: 'LEAK', group: 'sensitive', personal: false},
  cloud_buckets: {level: 'LEAK', group: 'sensitive', personal: false},
  analytics_trackers: {level: 'PIVOT', group: 'analytics', personal: false},
  endpoints: {level: 'LEAK', group: 'identity', personal: false},
  assets: {level: 'LEAK', group: 'tech', personal: false},
  social_profiles: {level: 'PIVOT', group: 'identity', personal: false},
  technologies: {level: 'PIVOT', group: 'tech', personal: false},
  persons: {level: 'PIVOT', group: 'identity', personal: false},
  phones: {level: 'PIVOT', group: 'identity', personal: false},
  organizations: {level: 'PIVOT', group: 'identity', personal: false},
  addresses: {level: 'PIVOT', group: 'identity', personal: false},
  linked_documents: {level: 'LEAK', group: 'content', personal: false},
  html_comments: {level: 'LEAK', group: 'content', personal: false},
  meta_info: {level: 'BACKGROUND', group: 'content', personal: false},
  html_titles: {level: 'CONTEXT', group: 'content', personal: false},
  jwt_tokens: {level: 'LEAK', group: 'sensitive', personal: false},
  directory_listings: {level: 'LEAK', group: 'sensitive', personal: false},
  hidden_fields: {level: 'PIVOT', group: 'sensitive', personal: false},
  internal_ips: {level: 'LEAK', group: 'sensitive', personal: false},
  adsense_ids: {level: 'PIVOT', group: 'analytics', personal: false},
  verification_tags: {level: 'PIVOT', group: 'analytics', personal: false},
  iframe_sources: {level: 'CONTEXT', group: 'tech', personal: false},
  js_urls: {level: 'PIVOT', group: 'tech', personal: false},
  connection_strings: {level: 'LEAK', group: 'sensitive', personal: false},
  crypto_addresses: {level: 'PIVOT', group: 'sensitive', personal: false},
  favicons: {level: 'PIVOT', group: 'tech', personal: false},
  outgoing_links: {level: 'BACKGROUND', group: 'content', personal: false},
  hosting: {level: 'CONTEXT', group: 'tech', personal: false},
  http_headers: {level: 'CONTEXT', group: 'tech', personal: false},
  french_business_ids: {level: 'PIVOT', group: 'identity', personal: false},
  analytics_ids: {level: 'BACKGROUND', group: 'analytics', personal: false},
  cookie_consent: {level: 'CONTEXT', group: 'analytics', personal: false},
  rss_feeds: {level: 'CONTEXT', group: 'content', personal: false},
  github_repos: {level: 'PIVOT', group: 'identity', personal: false},
  sitemaps_and_robots: {level: 'PIVOT', group: 'content', personal: false},
  pgp_keys: {level: 'LEAK', group: 'sensitive', personal: false},
  bug_bounty_programs: {level: 'PIVOT', group: 'content', personal: false},
  captcha_providers: {level: 'PIVOT', group: 'tech', personal: false},
  status_pages: {level: 'CONTEXT', group: 'tech', personal: false},
  job_boards: {level: 'PIVOT', group: 'content', personal: false},
  auth_providers: {level: 'PIVOT', group: 'identity', personal: false},
  support_chat: {level: 'PIVOT', group: 'analytics', personal: false},
  email_marketing: {level: 'PIVOT', group: 'analytics', personal: false},
  payment_processors: {level: 'PIVOT', group: 'tech', personal: false},
  mobile_apps: {level: 'PIVOT', group: 'identity', personal: false},
  cdn_accounts: {level: 'PIVOT', group: 'tech', personal: false},
  source_code_leaks: {level: 'LEAK', group: 'sensitive', personal: false},
  url_credentials: {level: 'LEAK', group: 'sensitive', personal: false},
  assigned_secrets: {level: 'LEAK', group: 'sensitive', personal: false},
  error_messages: {level: 'LEAK', group: 'sensitive', personal: false},
  server_paths: {level: 'LEAK', group: 'sensitive', personal: false},
  sensitive_paths: {level: 'LEAK', group: 'sensitive', personal: false},
  internal_hosts: {level: 'LEAK', group: 'sensitive', personal: false},
  cms_components: {level: 'PIVOT', group: 'tech', personal: false},
  js_libraries: {level: 'CONTEXT', group: 'tech', personal: false},
  external_resources: {level: 'PIVOT', group: 'tech', personal: false},
  csp_sources: {level: 'PIVOT', group: 'tech', personal: false},
  related_domains: {level: 'PIVOT', group: 'identity', personal: false},
  microsoft365_tenants: {level: 'PIVOT', group: 'identity', personal: false},
  baas_configs: {level: 'PIVOT', group: 'tech', personal: false},
  cloud_resource_ids: {level: 'LEAK', group: 'tech', personal: false},
  affiliate_ids: {level: 'PIVOT', group: 'analytics', personal: false},
  gravatar_hashes: {level: 'PIVOT', group: 'identity', personal: false},
  usernames: {level: 'PIVOT', group: 'identity', personal: true},
  bank_details: {level: 'PIVOT', group: 'identity', personal: true},
  company_registrations: {level: 'PIVOT', group: 'identity', personal: false},
  invite_links: {level: 'PIVOT', group: 'content', personal: false},
  messaging_handles: {level: 'PIVOT', group: 'identity', personal: true},
  shared_documents: {level: 'PIVOT', group: 'content', personal: false},
  paste_and_file_hosting: {level: 'PIVOT', group: 'content', personal: false},
  darknet_addresses: {level: 'PIVOT', group: 'content', personal: false},
};
// French names and descriptions of the categories, added to the dictionary.
const CAT_I18N_FR = {
  'Emails': 'E-mails',
  'E-mail addresses found in the pages. A personal mailbox (jane.doe@) tells more than a generic one (info@, contact@).': 'Adresses e-mail trouvées dans les pages. Une boîte nominative (jean.dupont@) en dit plus qu\'une boîte générique (info@, contact@).',
  'Subdomains': 'Sous-domaines',
  'Subdomains seen in links, scripts and content: the extent of the site, and how its machines are named.': 'Sous-domaines vus dans les liens, les scripts et le contenu : l\'étendue du site, et la façon dont ses machines sont nommées.',
  'API keys': 'Clés API',
  'API keys and secret tokens written in the pages (AWS, Stripe, Google, GitHub, Slack, OpenAI…).': 'Clés d\'API et jetons secrets écrits dans les pages (AWS, Stripe, Google, GitHub, Slack, OpenAI…).',
  'Cloud buckets': 'Stockage cloud',
  'Cloud storage buckets (S3, GCS, Azure, DigitalOcean Spaces): they may expose files, and name the owner of the infrastructure.': 'Espaces de stockage cloud (S3, GCS, Azure, DigitalOcean Spaces) : ils peuvent exposer des fichiers, et nommer le propriétaire de l\'infrastructure.',
  'Analytics & trackers': 'Mesure d\'audience et traceurs',
  'Analytics, advertising and measurement IDs (GA4, UA, GTM, Meta Pixel, Hotjar, Matomo, Segment…) and advertising pixels (TikTok, LinkedIn, Pinterest, Bing, Snap, Criteo, Clarity…). The same ID on several domains points to the same operator.': 'ID d\'analyse d\'audience, de publicité et de mesure (GA4, UA, GTM, Meta Pixel, Hotjar, Matomo, Segment…) et pixels publicitaires (TikTok, LinkedIn, Pinterest, Bing, Snap, Criteo, Clarity…). Un même ID sur plusieurs domaines désigne le même opérateur.',
  'Endpoints': 'Routes et API',
  'Paths of the site (/api, /admin, /login…): the extent of the application, and its sensitive routes.': 'Chemins du site (/api, /admin, /login…) : l\'étendue de l\'application, et ses routes sensibles.',
  'Asset files': 'Fichiers du site',
  'Static files (JS, CSS, images) the site refers to.': 'Fichiers statiques (JS, CSS, images) cités par le site.',
  'Social profiles': 'Profils sociaux',
  'Linked social-media profiles.': 'Profils de réseaux sociaux liés.',
  'Tech stack': 'Technologies',
  'CMS, frameworks and libraries detected, and how they changed over time.': 'CMS, frameworks et bibliothèques détectés, et leur évolution dans le temps.',
  'Named persons': 'Personnes nommées',
  'People named in the pages: bylines, JSON-LD, legal notices, team pages, tables, signatures.': 'Personnes nommées dans les pages : signatures, JSON-LD, mentions légales, pages d\'équipe, tableaux.',
  'Phone numbers': 'Numéros de téléphone',
  'Phone numbers found across the archived pages.': 'Numéros de téléphone trouvés dans les pages archivées.',
  'Organizations': 'Organisations',
  'Organisations declared in JSON-LD, and companies named with their legal form in a legal notice.': 'Organisations déclarées en JSON-LD, et sociétés nommées avec leur forme juridique dans des mentions légales.',
  'Postal addresses': 'Adresses postales',
  'Postal addresses declared in JSON-LD or written in the page: a street, a postcode, a town.': 'Adresses postales déclarées en JSON-LD ou écrites dans la page : une rue, un code postal, une ville.',
  'Linked documents (PDF, etc.)': 'Documents liés',
  'Linked documents (PDF, DOCX, XLSX…), often carrying metadata and internal information.': 'Documents liés (PDF, DOCX, XLSX…), portant souvent des métadonnées et des informations internes.',
  'HTML comments': 'Commentaires HTML',
  'HTML comments in source. Often leak tooling, TODOs and internal notes.': 'Commentaires HTML dans le source. Révèlent souvent l\'outillage, des TODO et des notes internes.',
  'Meta tags': 'Balises meta',
  'Meta tags: description, author, generator, robots and Open Graph.': 'Méta-tags : description, auteur, generator, robots et Open Graph.',
  'HTML titles': 'Titres HTML',
  'Text of the HTML <title> over time: how the title of the pages changed from one capture to the next (a new name, owner or activity).': 'Texte de la balise HTML <title> dans le temps : l\'évolution du titre des pages d\'une capture à l\'autre (un nouveau nom, propriétaire ou domaine d\'activité).',
  'JWT tokens': 'Jetons JWT',
  'JSON Web Tokens in cookies, storage or markup. Their claims often name the user, the role and the issuer.': 'Jetons JWT dans les cookies, le stockage ou le code. Leurs revendications nomment souvent l\'utilisateur, le rôle et l\'émetteur.',
  'Directory listings': 'Dossiers listés',
  'Open directory listings (auto-index pages) that enumerate files served on the host.': 'Listings de répertoires ouverts (pages d\'auto-index) qui énumèrent les fichiers servis par l\'hôte.',
  'Hidden form fields': 'Champs de formulaire cachés',
  'Hidden form inputs (CSRF tokens, workflow state, internal IDs) left in markup.': 'Champs de formulaire cachés (jetons CSRF, état de workflow, ID internes) laissés dans le code.',
  'Internal IPs': 'IP internes',
  'Private IP addresses (RFC 1918, link-local, CGNAT) left in the code: hints of the internal network.': 'Adresses IP privées (RFC 1918, link-local, CGNAT) laissées dans le code : des indices sur le réseau interne.',
  'Ad IDs': 'ID publicitaires',
  'AdSense publisher IDs. The same ID on several domains points to the same operator.': 'ID d\'éditeur AdSense. Un même ID sur plusieurs domaines désigne le même opérateur.',
  'Verification tags': 'Balises de vérification',
  'Domain verification tokens (Google, Microsoft, Facebook…). They tie the domain to the accounts that verified it.': 'Jetons de vérification de domaine (Google, Microsoft, Facebook…). Ils relient le domaine aux comptes qui l\'ont vérifié.',
  'Iframe sources': 'Contenus intégrés (iframe)',
  'Embedded iframe sources: third-party widgets and embedded apps.': 'Sources d\'iframe intégrées : widgets tiers et applications embarquées.',
  'JavaScript URLs': 'URL JavaScript',
  'URLs written in JavaScript (API bases, internal, staging and debug paths).': 'URL écrites dans le JavaScript (bases d\'API, chemins internes, de préproduction et de débogage).',
  'Connection strings': 'Chaînes de connexion',
  'Connection strings with credentials in them (mysql://, postgres://, mongodb://, redis://, ADO.NET…).': 'Chaînes de connexion contenant des identifiants (mysql://, postgres://, mongodb://, redis://, ADO.NET…).',
  'Crypto wallets': 'Portefeuilles crypto',
  'Crypto wallet addresses (BTC, ETH, XMR, LTC…). On most chains (not Monero) their transactions are public, and the same address on several domains points to the same operator.': 'Adresses de portefeuilles crypto (BTC, ETH, XMR, LTC…). Sur la plupart des chaînes (pas Monero), leurs transactions sont publiques, et une même adresse sur plusieurs domaines désigne le même opérateur.',
  'Favicons': 'Icônes du site',
  'Addresses and hashes of the icons: the same icon on other hosts can be searched with Shodan or Censys.': 'Adresses et empreintes des icônes : la même icône sur d\'autres hôtes se cherche avec Shodan ou Censys.',
  'Outgoing links': 'Liens sortants',
  'External domains the site links to: its relations.': 'Domaines externes vers lesquels le site renvoie : ses relations.',
  'Hosting providers': 'Hébergeurs',
  'Hosting, CDN and infrastructure providers, inferred from the headers and the static files.': 'Hébergeur, CDN et fournisseurs d\'infrastructure, déduits des en-têtes et des fichiers statiques.',
  'HTTP headers': 'En-têtes HTTP',
  'Original HTTP response headers kept by the Wayback Machine (Server, X-Powered-By, CSP, names of Set-Cookie…).': 'En-têtes de réponse HTTP d\'origine conservés par la Wayback Machine (Server, X-Powered-By, CSP, noms des Set-Cookie…).',
  'French business IDs': 'Identifiants d\'entreprise (FR)',
  'French business IDs (SIREN, SIRET, VAT, RCS, RNCP). They tie the site to a legal entity.': 'Identifiants d\'entreprise français (SIREN, SIRET, TVA, RCS, RNCP). Ils relient le site à une entité juridique.',
  'Analytics IDs': 'Identifiants d\'audience',
  'Measurement IDs (GA4, UA, Hotjar, Matomo, Segment…). The same ID on several domains points to the same operator.': 'ID de mesure (GA4, UA, Hotjar, Matomo, Segment…). Un même ID sur plusieurs domaines désigne le même opérateur.',
  'Cookie consent': 'Bandeau cookies',
  'Account IDs of consent platforms (Cookiebot, OneTrust…). The same ID on several domains points to the same operator.': 'ID de compte des plateformes de consentement (Cookiebot, OneTrust…). Un même ID sur plusieurs domaines désigne le même opérateur.',
  'RSS feeds': 'Flux RSS',
  'RSS and Atom feeds: the pace of publication, and the authors.': 'Flux RSS et Atom : le rythme de publication, et les auteurs.',
  'GitHub repositories': 'Dépôts GitHub',
  'GitHub repositories and users referenced in the pages.': 'Dépôts et utilisateurs GitHub cités dans les pages.',
  'Sitemaps & robots': 'Sitemap et robots.txt',
  'sitemap.xml, robots.txt and .well-known files: the structure of the site, and paths no link shows.': 'Fichiers sitemap.xml, robots.txt et .well-known : la structure du site, et des chemins qu\'aucun lien ne montre.',
  'PGP keys': 'Clés PGP',
  'PGP public keys, fingerprints, key IDs and Keybase names.': 'Clés publiques PGP, empreintes, ID de clé et noms Keybase.',
  'Bug bounty programs': 'Signalement de failles',
  'Bug bounty and disclosure programs (HackerOne, Bugcrowd, security.txt): the security contacts of the site.': 'Programmes de bug bounty et de divulgation (HackerOne, Bugcrowd, security.txt) : les contacts sécurité du site.',
  'Captcha providers': 'Fournisseurs de captcha',
  'CAPTCHA providers and site keys (reCAPTCHA, hCaptcha, Turnstile, Arkose/FunCaptcha, GeeTest, AWS WAF, Friendly Captcha).': 'Fournisseurs de CAPTCHA et clés de site (reCAPTCHA, hCaptcha, Turnstile, Arkose/FunCaptcha, GeeTest, AWS WAF, Friendly Captcha).',
  'Status pages': 'Pages de statut',
  'Hosted status pages (statuspage.io, instatus…): the infrastructure, and the history of incidents.': 'Pages de statut hébergées (statuspage.io, instatus…) : l\'infrastructure, et l\'historique des incidents.',
  'Job boards': 'Sites d\'emploi',
  'Recruitment platforms (Greenhouse, Lever, Ashby…), with the name the company has in their addresses.': 'Plateformes de recrutement (Greenhouse, Lever, Ashby…), avec le nom de l\'entreprise dans leurs adresses.',
  'Auth providers': 'Fournisseurs d\'authentification',
  'Identity providers (Auth0, Okta, Cognito, Keycloak…), with the name of the customer account in their addresses.': 'Fournisseurs d\'identité (Auth0, Okta, Cognito, Keycloak…), avec le nom du compte client dans leurs adresses.',
  'Chat & support widgets': 'Chat et support',
  'Live chat and helpdesk widgets (Intercom, Crisp, Tawk.to, Drift, Zendesk…) and their account ID. The same ID on several domains points to the same operator.': 'Widgets de chat et d\'assistance (Intercom, Crisp, Tawk.to, Drift, Zendesk…) et leur ID de compte. Un même ID sur plusieurs domaines désigne le même opérateur.',
  'Marketing & CRM': 'Marketing et CRM',
  'Marketing automation and CRM embeds (Mailchimp, HubSpot, Marketo, Klaviyo, Pardot…) and their account ID. The same ID on several domains points to the same account.': 'Intégrations de marketing automatisé et de CRM (Mailchimp, HubSpot, Marketo, Klaviyo, Pardot…) et leur ID de compte. Un même ID sur plusieurs domaines désigne le même compte.',
  'Payment & commerce': 'Paiement et commerce',
  'Payment solutions and merchant IDs (Shopify store, PayPal button, Paddle vendor, Gumroad, Snipcart…). The same ID elsewhere points to the same seller.': 'Solutions de paiement et ID marchands (boutique Shopify, bouton PayPal, vendeur Paddle, Gumroad, Snipcart…). Le même ID ailleurs désigne le même vendeur.',
  'Mobile apps': 'Applications mobiles',
  'iOS and Android apps linked by app banners, App Links tags and store links.': 'Applications iOS et Android liées par les bannières d\'application, les balises App Links et les liens vers les magasins.',
  'Media & content CDNs': 'Hébergement de médias',
  'Account IDs of media, content and search services in the addresses of resources (Cloudinary cloud, Contentful space, Sanity project, Algolia app, imgix…). The same ID on several domains points to the same operator.': 'ID de comptes de services de médias, de contenu et de recherche dans les adresses des ressources (cloud Cloudinary, espace Contentful, projet Sanity, application Algolia, imgix…). Un même ID sur plusieurs domaines désigne le même opérateur.',
  'Unprocessed server code': 'Code serveur non exécuté',
  'Server code the archived page shows instead of running it (PHP, ASP, JSP, ColdFusion, server-side includes): database credentials, include paths, data sources. Passwords assigned in the code are masked.': 'Code serveur que la page archivée affiche au lieu de l\'exécuter (PHP, ASP, JSP, ColdFusion, inclusions côté serveur) : identifiants de base, chemins d\'inclusion, sources de données. Les mots de passe affectés dans le code sont masqués.',
  'Credentials in URLs': 'Identifiants dans une URL',
  'Logins written in URLs (https://user:password@host) and secrets passed as URL parameters (access_token=, api_key=, client_secret=). The password is masked here and in every other category; its fingerprint tells when the same one comes back.': 'Identifiants écrits dans des URL (https://utilisateur:motdepasse@hôte) et secrets passés en paramètre (access_token=, api_key=, client_secret=). Le mot de passe est masqué ici et dans toutes les autres catégories ; son empreinte montre quand le même revient.',
  'Passwords and secrets': 'Mots de passe et secrets',
  'Passwords and secrets the page gives next to their name: in a script (clientSecret, JWT_SECRET), in a configuration file or the variables a debug page prints (DB_PASSWORD), in a sentence (Password: …), in a stack trace, in an Authorization: Basic header. The value is masked; its fingerprint tells when the same one comes back.': 'Mots de passe et secrets que la page donne à côté de leur nom : dans un script (clientSecret, JWT_SECRET), dans un fichier de configuration ou les variables qu\'imprime une page de débogage (DB_PASSWORD), dans une phrase (Mot de passe : …), dans une trace d\'erreur, dans un en-tête Authorization: Basic. La valeur est masquée ; son empreinte montre quand la même revient.',
  'Error messages': 'Messages d\'erreur',
  'Error pages and stack traces archived as the server showed them (PHP, SQL engines, Java, .NET, Python, Rails, Node, Tomcat…): file paths, database users and hosts, software versions.': 'Pages d\'erreur et traces de pile archivées telles que le serveur les affichait (PHP, moteurs SQL, Java, .NET, Python, Rails, Node, Tomcat…) : chemins de fichiers, utilisateurs et hôtes de base de données, versions des logiciels.',
  'Server paths': 'Chemins serveur',
  'Absolute filesystem paths left in pages (/home/<account>/public_html, /var/www, C:\\inetpub, /Users/<name>, \\\\server\\share, file:///): the hosting panel, the stack, often an account name.': 'Chemins absolus du système de fichiers laissés dans les pages (/home/<compte>/public_html, /var/www, C:\\inetpub, /Users/<nom>, \\\\serveur\\partage, file:///) : le panneau d\'hébergement, la pile, souvent un nom de compte.',
  'Sensitive files': 'Fichiers sensibles',
  'Links of the site to files nobody publishes on purpose: version control (/.git/), environment files (.env), configuration backups, database dumps, keys, logs, info pages, admin tools.': 'Liens du site vers des fichiers que personne ne publie exprès : gestion de versions (/.git/), fichiers d\'environnement (.env), copies de configuration, sauvegardes de base, clés, journaux, pages d\'information, outils d\'administration.',
  'Internal host names': 'Noms de machines internes',
  'Names of machines that only exist inside a network (srv-files01, sql01.corp.acme.local, http://print02:631/, \\\\server\\share), left in links, errors, comments and configurations: what each machine does, how servers are named, the Active Directory domain.': 'Noms de machines qui n\'existent qu\'à l\'intérieur d\'un réseau (srv-files01, sql01.corp.acme.local, http://print02:631/, \\\\serveur\\partage), laissés dans des liens, des erreurs, des commentaires et des configurations : le rôle de chaque machine, la façon de nommer les serveurs, le domaine Active Directory.',
  'CMS components': 'Composants de CMS',
  'Plugins, themes and modules of the CMS (WordPress, Joomla, Drupal, TYPO3, Magento, SPIP) with their version: each version has its own period online, the window in which it was exposed.': 'Extensions, thèmes et modules du CMS (WordPress, Joomla, Drupal, TYPO3, Magento, SPIP) avec leur version : chaque version a sa propre période en ligne, la fenêtre pendant laquelle elle était exposée.',
  'JavaScript libraries': 'Bibliothèques JavaScript',
  'JavaScript libraries and their version (jQuery, Bootstrap, Angular, Vue, React, Lodash…), from CDN paths, file names, version parameters, banners and ng-version: every upgrade with its date.': 'Bibliothèques JavaScript et leur version (jQuery, Bootstrap, Angular, Vue, React, Lodash…), lues dans les chemins de CDN, les noms de fichiers, les paramètres de version, les bannières et ng-version : chaque montée de version avec sa date.',
  'Third-party resources': 'Ressources tierces',
  'Other hosts the pages load scripts, styles, images and media from: the site\'s supply chain over time, whether a script came with an integrity hash, whether it was loaded over plain http.': 'Autres hôtes dont les pages chargent scripts, feuilles de style, images et médias : la chaîne d\'approvisionnement du site au fil du temps, avec ou sans empreinte d\'intégrité, en http simple ou non.',
  'Content security policy': 'Politique de sécurité du contenu',
  'Each source the content security policy allowed, by directive (script-src, connect-src, frame-ancestors, form-action…), and its report endpoint: the third parties the operator trusted, dated.': 'Chaque source autorisée par la politique de sécurité du contenu, par directive (script-src, connect-src, frame-ancestors, form-action…), et son point de rapport : les tiers auxquels l\'opérateur faisait confiance, datés.',
  'Related domains': 'Domaines liés',
  'Other domains the site states are its own, with the kind of statement: canonical, hreflang, meta refresh and redirects, frames, JSON-LD organisations, allowed origins, cookie domains.': 'Autres domaines que le site déclare comme siens, avec la nature de la déclaration : canonical, hreflang, meta refresh et redirections, cadres, organisations JSON-LD, origines autorisées, domaines des cookies.',
  'Microsoft 365 tenants': 'Comptes Microsoft 365',
  'Microsoft 365 / Entra ID tenants: the onmicrosoft.com name, the tenant ID (sign-in URLs, Teams invitations, public Power BI reports), SharePoint, B2C and Bookings names.': 'Locataires Microsoft 365 / Entra ID : le nom onmicrosoft.com, l\'identifiant de locataire (URL de connexion, invitations Teams, rapports Power BI publics), les noms SharePoint, B2C et Bookings.',
  'Backend-as-a-service projects': 'Projets Firebase, Supabase et équivalents',
  'The project a backend-as-a-service config names (Firebase project, app and sender IDs, Supabase reference, Cognito pools, Algolia, Parse, Pusher, PubNub, OneSignal): the same project elsewhere points to the same operator.': 'Le projet que nomme une configuration de backend en service (projet, application et expéditeur Firebase, référence Supabase, pools Cognito, Algolia, Parse, Pusher, PubNub, OneSignal) : le même projet ailleurs désigne le même opérateur.',
  'Cloud resources': 'Ressources cloud',
  'Identifiers of cloud resources (API Gateway, CloudFront, AWS account numbers, Azure apps, GCP projects, Heroku apps, Cloudflare workers) and developers\' tunnels (ngrok, localtunnel) left in pages.': 'Identifiants de ressources cloud (API Gateway, CloudFront, numéros de compte AWS, applications Azure, projets GCP, applications Heroku, workers Cloudflare) et tunnels de développeurs (ngrok, localtunnel) laissés dans les pages.',
  'Affiliate IDs': 'Identifiants d\'affiliation',
  'Affiliate IDs in links (Amazon tag, AWIN, CJ, Rakuten, ShareASale, Impact, ClickBank, Booking, eBay, Skimlinks…): who earns the commission. The same ID on another domain points to the same beneficiary.': 'ID d\'affiliation dans les liens (tag Amazon, AWIN, CJ, Rakuten, ShareASale, Impact, ClickBank, Booking, eBay, Skimlinks…) : qui touche la commission. Le même ID sur un autre domaine désigne le même bénéficiaire.',
  'Gravatar hashes': 'Avatars Gravatar',
  'Avatar hashes (Gravatar, Libravatar) and, when one is the hash of an address the scan extracted, that address: an exact match computed offline, never a guess.': 'Empreintes d\'avatars (Gravatar, Libravatar) et, quand l\'une est l\'empreinte d\'une adresse extraite par le scan, cette adresse : une correspondance exacte calculée hors ligne, jamais une supposition.',
  'Account names': 'Identifiants de comptes',
  'Login names of the site\'s own accounts: WordPress author slugs, ~user home directories, member paths, version-control keywords ($Id$, $Author$). Off unless this instance collects personal data.': 'Identifiants de connexion des comptes du site : identifiants d\'auteur WordPress, répertoires personnels ~utilisateur, chemins de membres, mots-clés de gestion de versions ($Id$, $Author$). Désactivée, sauf si cette instance collecte les données personnelles.',
  'Bank details': 'Coordonnées bancaires',
  'Bank account numbers published on pages: IBANs with a valid check digit, BICs written after BIC or SWIFT. The same account on two domains points to the same beneficiary. Off unless this instance collects personal data.': 'Numéros de comptes bancaires publiés dans les pages : IBAN dont la clé de contrôle est valide, BIC écrits après BIC ou SWIFT. Le même compte sur deux domaines désigne le même bénéficiaire. Désactivée, sauf si cette instance collecte les données personnelles.',
  'Company numbers (Europe)': 'Numéros d\'entreprise (Europe)',
  'Company numbers of European countries other than France: German registers (HRB and its court), Spanish CIF, VAT numbers, UK company numbers, Swiss UID. The public register gives the directors and the address.': 'Numéros d\'entreprise des pays européens autres que la France : registres allemands (HRB et son tribunal), CIF espagnol, numéros de TVA, numéros britanniques, IDE suisse. Le registre public donne les dirigeants et l\'adresse.',
  'Invitation links': 'Liens d\'invitation',
  'Invitations to a workspace, a group or a meeting: Slack, private Telegram and WhatsApp groups, Zoom (and whether its password was in the link), Teams (with its tenant), Meet, Webex, Signal, Matrix, Facebook groups, Discord servers.': 'Invitations à un espace de travail, un groupe ou une réunion : Slack, groupes Telegram et WhatsApp privés, Zoom (et si son mot de passe était dans le lien), Teams (avec son locataire), Meet, Webex, Signal, Matrix, groupes Facebook, serveurs Discord.',
  'Messaging handles': 'Identifiants de messagerie',
  'Instant-messaging accounts linked from pages or given in words: WhatsApp, Skype, Viber, Line, Threema, SIP, Messenger, and those of older archives (AIM, Yahoo, MSN, ICQ, QQ, XMPP). Off unless this instance collects personal data.': 'Comptes de messagerie instantanée liés depuis les pages ou écrits en toutes lettres : WhatsApp, Skype, Viber, Line, Threema, SIP, Messenger, et ceux des archives anciennes (AIM, Yahoo, MSN, ICQ, QQ, XMPP). Désactivée, sauf si cette instance collecte les données personnelles.',
  'Shared documents': 'Documents partagés',
  'Documents and workspaces shared by link: Google Docs, Sheets and Drive, SharePoint and OneDrive, Dropbox, Box, Notion, Trello, Airtable, Miro, Figma, Loom, public Power BI reports.': 'Documents et espaces partagés par lien : Google Docs, Sheets et Drive, SharePoint et OneDrive, Dropbox, Box, Notion, Trello, Airtable, Miro, Figma, Loom, rapports Power BI publics.',
  'Pastes and file drops': 'Partage de texte et de fichiers',
  'Pastes and file drops linked from pages: Pastebin, Gist, JSFiddle, CodePen, Mega (whether its key was in the link, never the key), WeTransfer, MediaFire, dl.free.fr, Nextcloud and ownCloud shares.': 'Collages de texte et dépôts de fichiers liés depuis les pages : Pastebin, Gist, JSFiddle, CodePen, Mega (si sa clé était dans le lien, jamais la clé), WeTransfer, MediaFire, dl.free.fr, partages Nextcloud et ownCloud.',
  'Darknet addresses': 'Adresses .onion',
  'Onion services (v3 addresses checked), I2P sites, IPFS content IDs and magnet links; an Onion-Location header or meta tag is the site\'s own statement of its hidden service.': 'Services onion (adresses v3 vérifiées), sites I2P, identifiants de contenu IPFS et liens magnet ; un en-tête ou une balise Onion-Location est la déclaration, par le site, de son service caché.',
  'JSON-LD structured data': 'Données structurées JSON-LD',
  'Run the categories that collect personal data (local account names, messaging handles, bank details). Off by default: a scan then leaves them empty.': 'Exécuter les catégories qui collectent des données personnelles (identifiants de comptes locaux, identifiants de messagerie, coordonnées bancaires). Désactivé par défaut : un scan les laisse alors vides.',
};
Object.assign(I18N.fr, CAT_I18N_FR);
// END GENERATED: category labels
/* In French the marks : ; ? ! % and the inside of « » take a space where no
   line may break: on a narrow screen a line would start with the mark. So do
   the groups of a number (1 000) and a size (50 Mo). Set here once, so that
   the strings above stay plain to write. */
function _frSpaces(text) {
  return String(text).replace(/ (?=[:;?!»%])/g, '\u00a0').replace(/« /g, '«\u00a0')
    .replace(/(\d) (?=\d{3}(?!\d)|[kKMG]?o\b)/g, '$1\u00a0');
}
for (const k of Object.keys(I18N.fr)) if (typeof I18N.fr[k] === 'string') I18N.fr[k] = _frSpaces(I18N.fr[k]);

function catLabel(key) {
  return t(CAT_LABELS[key] || key.replace(/_/g, ' ').replace(/\b\w/g, c => c.toUpperCase()));
}

/* ===== SHARED CATEGORY PICKER =====
   A grouped, checkable list of the extraction categories, reused by the setup
   wizard, the per-scan advanced step, and the config panel's multichoice row.
   Groups are thematic; any category the backend reports that is not mapped here
   falls into "Other" so the picker always covers the full choice set. */
// BEGIN GENERATED: category groups (python -m services.extractor --write, from backend/; edit the registry, not this block)
const CAT_GROUPS = [
  {key: 'setup.grp.sensitive', en: 'Sensitive exposure', cats: ['api_keys', 'cloud_buckets', 'jwt_tokens', 'directory_listings', 'hidden_fields', 'internal_ips', 'connection_strings', 'crypto_addresses', 'pgp_keys', 'source_code_leaks', 'url_credentials', 'assigned_secrets', 'error_messages', 'server_paths', 'sensitive_paths', 'internal_hosts']},
  {key: 'setup.grp.identity', en: 'Identity & pivots', cats: ['emails', 'subdomains', 'endpoints', 'social_profiles', 'persons', 'phones', 'organizations', 'addresses', 'french_business_ids', 'github_repos', 'auth_providers', 'mobile_apps', 'related_domains', 'microsoft365_tenants', 'gravatar_hashes', 'usernames', 'bank_details', 'company_registrations', 'messaging_handles']},
  {key: 'setup.grp.tech', en: 'Tech & infrastructure', cats: ['assets', 'technologies', 'iframe_sources', 'js_urls', 'favicons', 'hosting', 'http_headers', 'captcha_providers', 'status_pages', 'payment_processors', 'cdn_accounts', 'cms_components', 'js_libraries', 'external_resources', 'csp_sources', 'baas_configs', 'cloud_resource_ids']},
  {key: 'setup.grp.analytics', en: 'Analytics & tracking', cats: ['analytics_trackers', 'adsense_ids', 'verification_tags', 'analytics_ids', 'cookie_consent', 'support_chat', 'email_marketing', 'affiliate_ids']},
  {key: 'setup.grp.content', en: 'Content & metadata', cats: ['linked_documents', 'html_comments', 'meta_info', 'html_titles', 'outgoing_links', 'rss_feeds', 'sitemaps_and_robots', 'bug_bounty_programs', 'job_boards', 'invite_links', 'shared_documents', 'paste_and_file_hosting', 'darknet_addresses']},
];
// END GENERATED: category groups

// Group the given choices, preserving CAT_GROUPS order and dropping any group
// with no available category. Unmapped categories collapse into "Other".
function _catGroupsFor(choices) {
  const set = new Set(choices);
  const used = new Set();
  const groups = [];
  CAT_GROUPS.forEach(g => {
    const cats = g.cats.filter(c => set.has(c));
    cats.forEach(c => used.add(c));
    if (cats.length) groups.push({key: g.key, en: g.en, cats});
  });
  const other = choices.filter(c => !used.has(c));
  if (other.length) groups.push({key: 'setup.grp.other', en: 'Other', cats: other});
  return groups;
}

// Render the picker into `container`, driving the `selected` Set. `onChange` is
// called after any change so callers can refresh their own summaries.
function renderCatPicker(container, selected, choices, onChange) {
  if (!container) return;
  container._catSelected = selected;
  container._catChoices = choices;
  container._catOnChange = onChange || null;
  const groups = _catGroupsFor(choices);
  const head = `<div class="catpick-bar">
      <span class="catpick-count" data-catcount></span>
      <span class="catpick-tools">
        <button type="button" class="btn" data-catall data-i18n="setup.cat.all">Select all</button>
        <button type="button" class="btn" data-catnone data-i18n="setup.cat.none">Select none</button>
      </span>
    </div>`;
  const body = groups.map(g => {
    const rows = g.cats.map(c => `<label class="catpick-item">
        <input type="checkbox" data-cat="${escAttr(c)}" ${selected.has(c) ? 'checked' : ''}>
        <span>${esc(catLabel(c))}</span>
      </label>`).join('');
    return `<div class="catpick-group">
        <div class="catpick-group-head">
          <label class="catpick-grouptoggle"><input type="checkbox" data-catgroup="${escAttr(g.key)}"><span data-i18n="${escAttr(g.key)}">${esc(g.en)}</span></label>
          <span class="catpick-group-count" data-groupcount="${escAttr(g.key)}"></span>
        </div>
        <div class="catpick-items">${rows}</div>
      </div>`;
  }).join('');
  container.innerHTML = head + `<div class="catpick-groups">${body}</div>`;

  container.querySelectorAll('input[data-cat]').forEach(cb => cb.addEventListener('change', () => {
    if (cb.checked) selected.add(cb.dataset.cat); else selected.delete(cb.dataset.cat);
    _catPickerRefresh(container);
  }));
  const allBtn = container.querySelector('[data-catall]');
  if (allBtn) allBtn.addEventListener('click', () => { choices.forEach(c => selected.add(c)); _catPickerSync(container); });
  const noneBtn = container.querySelector('[data-catnone]');
  if (noneBtn) noneBtn.addEventListener('click', () => { selected.clear(); _catPickerSync(container); });
  container.querySelectorAll('input[data-catgroup]').forEach(cb => cb.addEventListener('change', () => {
    const g = _catGroupsFor(choices).find(x => x.key === cb.dataset.catgroup);
    if (!g) return;
    if (cb.checked) g.cats.forEach(c => selected.add(c)); else g.cats.forEach(c => selected.delete(c));
    _catPickerSync(container);
  }));
  applyI18n();
  _catPickerRefresh(container);
}

// Re-sync every checkbox from the Set (after select-all / none / group toggle).
function _catPickerSync(container) {
  const selected = container._catSelected;
  container.querySelectorAll('input[data-cat]').forEach(cb => { cb.checked = selected.has(cb.dataset.cat); });
  _catPickerRefresh(container);
}

// Refresh the count summary and every group toggle's checked/indeterminate
// state, then notify the caller.
function _catPickerRefresh(container) {
  const selected = container._catSelected;
  const choices = container._catChoices;
  const countEl = container.querySelector('[data-catcount]');
  if (countEl) countEl.textContent = t('{n} of {m}').replace('{n}', selected.size).replace('{m}', choices.length);
  _catGroupsFor(choices).forEach(g => {
    const on = g.cats.filter(c => selected.has(c)).length;
    const gc = container.querySelector('[data-groupcount="' + g.key + '"]');
    if (gc) gc.textContent = t('scope.n_of_m').replace('{n}', nfmt(on)).replace('{m}', nfmt(g.cats.length));
    const gt = container.querySelector('input[data-catgroup="' + g.key + '"]');
    if (gt) { gt.checked = on === g.cats.length; gt.indeterminate = on > 0 && on < g.cats.length; }
  });
  if (container._catOnChange) container._catOnChange();
}



// Categories folded into another at scan time. Hidden from the category grid so
// they don't show up as duplicate/empty tiles. analytics_ids -> analytics_trackers.
const MERGED_AWAY_CATS = new Set(['analytics_ids']);


let _noScanShown = null;       // which of the two is on screen, for a language switch
function renderPublicScanNotFound() {
  _noScanShown = renderPublicScanNotFound;
  _noScan('Scan not found', 'The URL is incorrect or the scan has already expired.', 'Back to homepage');
}

function renderPublicScanExpired() {
  _noScanShown = renderPublicScanExpired;
  _noScan('This scan has expired', 'A finished scan is kept for a limited time, then deleted with everything it contained. If you downloaded the HTML report, you can still open it.', 'Run a new scan');
}
// An address with no scan behind it: there is no domain to name, so the page
// is headed by what is the case.
function _noScan(title, why, action) {
  _lastScanPayload = null;     // nor is there one to come back to
  $('public-scan-domain').textContent = t(title);
  $('public-scan-meta').textContent = '';
  $('public-scan-actions').style.display = 'none';
  $('public-scan-body').innerHTML = `
    <div class="pub-end">
      <p>${esc(t(why))}</p>
      <div class="pub-end-acts"><a href="#/" class="btn btn-primary">${esc(t(action))}</a></div>
    </div>
  `;
}

/* A running scan had no way to be stopped from its own page: the only way out
   was the history, and a cross there that does not say it cancels. The server
   has known how to stop a download for a while (DELETE /api/s/{id} cancels
   the scan, frees its slot and deletes what it had fetched), so this is that
   call behind a button. The question is asked in place, like the deletion of
   a row in My scans: a scan is minutes of someone's time and of archive.org's,
   one stray click must not throw it away. A scan that waits its turn has
   nothing to delete yet: the same buttons, with their own words. */
function _stopScanHTML(asking) {
  const waits = publicScanLastStatus === 'queued';
  if (!asking) {
    return `<button type="button" class="btn pub-stop-btn" onclick="askStopScan(true)">${waits ? esc(t('run.q.cancel')) : icon('stop') + esc(t('scan.stop'))}</button>`;
  }
  return `<span class="pub-stop-q">${esc(t(waits ? 'Cancel this scan?' : 'scan.stop_q'))}</span>`
    + `<button type="button" class="btn btn-danger pub-stop-yes" onclick="confirmStopScan(this)">${esc(t(waits ? 'run.q.cancel' : 'scan.stop_yes'))}</button>`
    + `<button type="button" class="btn btn-ghost pub-stop-no" onclick="askStopScan(false)">${esc(t(waits ? 'run.q.no' : 'scan.stop_no'))}</button>`;
}
function askStopScan(asking) {
  const box = document.querySelector('#public-scan-body .pub-run-stop');
  if (!box) return;
  box.innerHTML = _stopScanHTML(asking);
  box.classList.toggle('confirming', !!asking);
  // The control that had focus was just replaced: hand focus to the careful
  // choice when asking, back to the stop button otherwise.
  box.querySelector(asking ? '.pub-stop-no' : '.pub-stop-btn')?.focus();
}
async function confirmStopScan(btn) {
  const urlId = publicScanUrlId;
  if (!urlId) return;
  if (btn) btn.disabled = true;
  let ok = false;
  try {
    const r = await fetch(API + '/api/s/' + encodeURIComponent(urlId), { method: 'DELETE' });
    ok = r.ok || r.status === 404;   // already gone is as stopped as it gets
  } catch (_) {}
  if (!ok) {
    showToast(t('scan.stop_failed'));
    askStopScan(false);
    return;
  }
  if (publicScanUrlId !== urlId) return;   // the reader moved to another scan meanwhile
  stopPublicScanPolling();
  showToast(t(publicScanLastStatus === 'queued' ? 'Scan cancelled' : 'scan.stopped'));
  location.hash = '#/';
}

// Homepage status strip. It replaced the "latest scans" feed: most scans stay
// private, so the feed read as dead even on busy days, while live numbers
// cannot look stale. Data rides the existing /api/service-status poll.
//
// The last metric used to be "N scans this week", with a floor of 52 added here
// so the strip never opened at zero. A number we inflate is not a measurement,
// and a weekly total does not say whether the service just served somebody.
// "Last scan 5 min ago" cannot be flattered and answers the one question a
// visitor actually has in front of an unfamiliar tool: is this still alive.

// Age of the last scan, translated. The API sends a timestamp, not an age, so
// this stays correct however long the server-side response sat in its cache.
function lastScanAge(iso) {
  if (!iso) return '';
  const ts = new Date(iso.endsWith('Z') ? iso : iso + 'Z').getTime();
  if (!isFinite(ts)) return '';
  const diff = (Date.now() - ts) / 1000;
  // A clock skew between browser and server must not print "in -3 min".
  // The key IS the English string (see t()): it is returned as-is when the
  // language is English, so a key like 'ago.min' would print literally.
  if (diff < 60) return t('just now');
  if (diff < 3600) return t('{n} min ago').replace('{n}', Math.floor(diff / 60));
  if (diff < 86400) return t('{n}h ago').replace('{n}', Math.floor(diff / 3600));
  return t('{n}d ago').replace('{n}', Math.floor(diff / 86400));
}

/* ---- Home: the example, findings, and the scans to go back to ----
   The example site is drawn by Scenes.home. Under it, a table of
   illustrative findings with the columns of a report; the link beside it
   opens the instance's real sample report when /api/example-scan names one.
   The scans come from /api/local-scans, which the hosted build refuses: the
   block then stays hidden. */
// What a scan brings back, drawn on the fly from templates: about two hundred
// illustrative findings over fictional companies, so the preview can turn
// for minutes without showing the same line twice. Reserved names only
// (.example), masked secrets, private addresses, phone numbers from the
// ranges kept for fiction (FR 01 99 00, UK 020 7946 0, US 555-01).
// HOME_SHOWN are on screen; one gives way every HOME_ROTATE_MS.
const HOME_SHOWN = 5;
const HOME_ROTATE_MS = 2600;
function _homeRand(seed) {
  let x = seed >>> 0 || 1;
  return () => { x ^= x << 13; x ^= x >>> 17; x ^= x << 5; return ((x >>> 0) % 1e9) / 1e9; };
}
function _homePool(seed) {
  const r = _homeRand(seed);
  const pick = a => a[Math.floor(r() * a.length)];
  const cap = w => w[0].toUpperCase() + w.slice(1);
  const hex = n => Array.from({ length: n }, () => '0123456789abcdef'[Math.floor(r() * 16)]).join('');
  const up = n => Array.from({ length: n }, () => 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'[Math.floor(r() * 32)]).join('');
  const orgs = ['northwind', 'brightlake', 'veloria', 'kestrel-labs', 'orbitline', 'maplegrove', 'nordvik', 'heliopay',
    'quartzmed', 'lumentransit', 'cobaltbay', 'redfern', 'tidewater', 'ashgrove', 'solvane'];
  const first = ['jane', 'marc', 'sofia', 'lucas', 'emma', 'noah', 'lea', 'hugo', 'nina', 'adam', 'chloe', 'omar', 'ines', 'theo', 'sara'];
  const last = ['martin', 'durand', 'rossi', 'keller', 'silva', 'novak', 'dubois', 'moreau', 'lindqvist', 'okafor'];
  const roles = ['Head of IT', 'DevOps lead', 'CTO', 'Security officer', 'HR manager', 'Sysadmin', 'Data protection officer', 'Network engineer'];
  const subs = ['vpn', 'jira', 'git', 'staging', 'dev', 'intranet', 'backup', 'grafana', 'jenkins', 'admin', 'sso', 'crm', 'legacy', 'ftp', 'owa', 'citrix', 'mail', 'beta'];
  const tech = ['WordPress 4.7.2', 'Drupal 7.54', 'Joomla 3.4.1', 'Apache 2.2.15', 'nginx 1.10.3', 'PHP 5.4.45', 'Magento 1.9.2', 'IIS 7.5', 'Tomcat 7.0.42', 'Confluence 5.8'];
  const files = ['/backup/db-2018.sql.gz', '/.git/config', '/phpinfo.php', '/old/index.php.bak', '/.env', '/config.inc.php~', '/dump/users.csv', '/wp-config.php.old'];
  const disk = ['/home/acmeweb/public_html/inc/db.php', '/var/www/html/config.php', 'C:\\inetpub\\wwwroot\\web.config', '/srv/www/releases/current', '/home/www/logs/error.log'];
  const paths = ['/admin/login.php', '/api/v1/users', '/wp-admin/', '/intranet/', '/jenkins/login', '/api/internal/export', '/cgi-bin/status'];
  const docs = ['annual-report-2016.pdf', 'org-chart.pdf', 'network-diagram.pdf', 'price-list-2019.xlsx', 'onboarding-guide.docx', 'tender-2017.pdf'];
  const keys = () => pick([`AKIA••••••••${up(4)}`, `AIza••••••••${hex(4)}`, `sk_live_••••••${hex(4)}`, `ghp_••••••••${up(4)}`, `xoxb-••••-••••-${hex(4)}`]);
  const ip = () => pick([`10.${Math.floor(r() * 40)}.${Math.floor(r() * 255)}.${1 + Math.floor(r() * 250)}`,
    `192.168.${Math.floor(r() * 20)}.${1 + Math.floor(r() * 250)}`, `172.${16 + Math.floor(r() * 16)}.${Math.floor(r() * 255)}.${1 + Math.floor(r() * 250)}`]);
  const phone = () => pick([`+33 1 99 00 ${String(10 + Math.floor(r() * 89))} ${String(10 + Math.floor(r() * 89))}`,
    `+44 20 7946 0${String(100 + Math.floor(r() * 899))}`, `+1 555-01${String(10 + Math.floor(r() * 89))}`]);
  const make = {
    api_keys: () => keys(),
    internal_ips: () => ip(),
    jwt_tokens: () => `eyJhbGciOi…${hex(6)}`,
    connection_strings: o => `mysql://app:••••@${ip()}/${o.replace(/-/g, '_')}`,
    cloud_buckets: o => pick([`s3://${o}-backups`, `s3://${o}-exports`, `gs://${o}-media`]),
    sensitive_paths: () => pick(files),
    server_paths: () => pick(disk),
    endpoints: () => pick(paths),
    emails: o => `${pick(first)}.${pick(last)}@${o}.example`,
    persons: () => `${cap(pick(first))} ${cap(pick(last))}, ${pick(roles)}`,
    phones: () => phone(),
    subdomains: o => `${pick(subs)}.${o}.example`,
    social_profiles: o => pick([`x.com/${o.replace(/-/g, '_')}_it`, `linkedin.com/company/${o}`, `youtube.com/@${o}`]),
    github_repos: o => `github.com/${o}-dev/${pick(['intranet', 'infra', 'deploy-scripts', 'website', 'mobile-app'])}`,
    microsoft365_tenants: o => `${o.replace(/-/g, '')}.onmicrosoft.com`,
    related_domains: o => `${o}-${pick(['shop', 'group', 'careers', 'support'])}.example`,
    analytics_ids: () => pick([`UA-${10000000 + Math.floor(r() * 89999999)}-1`, `G-${up(10)}`, `GTM-${up(6)}`]),
    technologies: () => pick(tech),
    linked_documents: o => `${o}.example/docs/${pick(docs)}`,
    html_comments: () => pick(['<!-- TODO remove test account -->', '<!-- old admin: /panel2 -->', '<!-- db host moved to 10.0.4.12 -->', '<!-- staging build -->']),
  };
  const cats = Object.keys(make).filter(c => CAT_META[c] && CAT_LABELS[c]);
  const out = [];
  for (let i = 0; i < 220; i++) {
    const cat = cats[i % cats.length], o = pick(orgs);
    const y = 2004 + Math.floor(r() * 20), m = 1 + Math.floor(r() * 12);
    const span = 2 + Math.floor(r() * 90);
    let ly = y + Math.floor((m - 1 + span) / 12), lm = ((m - 1 + span) % 12) + 1;
    const live = ly >= 2025 || r() < 0.18;
    if (live) { ly = 2025; lm = 11; }
    const ym = (yy, mm) => `${yy}-${String(mm).padStart(2, '0')}`;
    out.push({ cat, v: make[cat](o), first: ym(y, m), last: ym(ly, lm), st: live ? 'live' : 'removed' });
  }
  // Shuffled, so neighbours differ in kind.
  for (let i = out.length - 1; i > 0; i--) { const j = Math.floor(r() * (i + 1)); [out[i], out[j]] = [out[j], out[i]]; }
  return out;
}
let HOME_SAMPLE = null;
function _homeSample() {
  if (!HOME_SAMPLE) {
    HOME_SAMPLE = _homePool(Date.now() % 100000 + 7);
    // Open on a leak: the first line is the one that says what a scan is worth.
    const k = HOME_SAMPLE.findIndex(x => (CAT_META[x.cat] || {}).level === 'LEAK');
    if (k > 0) HOME_SAMPLE.unshift(HOME_SAMPLE.splice(k, 1)[0]);
  }
  return HOME_SAMPLE;
}
const HOME_STATE = { live: ['is-present', 'home.st.live'], removed: ['is-removed', 'home.st.removed'] };
// A category with the shape of its level, whose name is there for whoever
// does not see the shape.
function _catShapeHTML(cat) {
  const lvl = (CAT_META[cat] || {}).level || 'CONTEXT';
  return `<span class="home-chip tier-${lvl.toLowerCase()}"><span class="shape" title="${escAttr(t('tier1.' + lvl))}"></span>`
    + `<span class="sr-only">${esc(t('tier1.' + lvl))}, </span><span class="lvl-w">${esc(catLabel(cat))}</span></span>`;
}
function _homeRowHTML(r, i, fresh) {
  const st = HOME_STATE[r.st];
  return `<tr role="row" class="home-srow${fresh ? ' is-in' : ''}" data-i="${Number(i)}">`
    + `<td role="cell" class="c-cat">${_catShapeHTML(r.cat)}</td>`
    + `<td role="cell" class="c-val"><code class="home-sval">${esc(r.v)}</code></td>`
    + `<td role="cell" class="c-date c-first">${esc(r.first)}</td><td role="cell" class="c-date c-last">${esc(r.last)}</td>`
    + `<td role="cell" class="c-state ${st[0]}"><span class="glyph" aria-hidden="true"></span>${esc(t(st[1]))}</td></tr>`;
}
function _homeSampleHTML() {
  return _homeSample().slice(0, HOME_SHOWN).map((r, i) => _homeRowHTML(r, i, false)).join('');
}
/* Every few seconds one line of the preview gives way to the next finding
   of the pool, so the page shows far more of what a scan finds than five
   lines can. Not under reduced motion, not in a hidden tab, not while the
   pointer or the focus is on the preview, and only while home is shown. */
let _homeRotateTimer = null, _homeNext = HOME_SHOWN, _homeLastSlot = -1;
function _homeRotateStart() {
  if (_homeRotateTimer || !_motionOk()) return;
  _homeRotateTimer = setInterval(_homeRotate, HOME_ROTATE_MS);
}
function _homeRotate() {
  const box = $('home-sample-rows');
  const home = $('view-home');
  if (!box || !home || !home.classList.contains('active')) { clearInterval(_homeRotateTimer); _homeRotateTimer = null; return; }
  if (document.hidden || box.matches(':hover') || box.contains(document.activeElement)) return;
  const rows = [...box.querySelectorAll('.home-srow[data-i]')];
  if (!rows.length) return;
  const pool = _homeSample();
  // Never the same slot twice in a row: the eye should see the list move.
  let slot = Math.floor(Math.random() * rows.length);
  if (slot === _homeLastSlot) slot = (slot + 1) % rows.length;
  _homeLastSlot = slot;
  const out = rows[slot];
  const next = _homeNext % pool.length;
  _homeNext += 1;
  out.classList.add('is-out');
  setTimeout(() => {
    if (!out.isConnected) return;
    out.insertAdjacentHTML('afterend', _homeRowHTML(pool[next], next, true));
    out.remove();
  }, 260);
}
function _homeScanRow(s) {
  const at = s.completed_at || s.created_at || '';
  const when = new Date(/Z$|[+-]\d\d:?\d\d$/.test(at) ? at : at + 'Z');
  const ago = (Date.now() - when.getTime()) / 1000;
  return `<tr role="row" class="home-scan">`
    + `<td role="cell" class="c-dom"><a class="row-link" href="#/s/${encodeURIComponent(s.url_id)}" title="${escAttr(s.domain || '')}">${esc(s.domain || '')}</a></td>`
    + `<td role="cell" class="c-num">${s.findings != null ? nfmt(s.findings) : ''}</td>`
    + `<td role="cell" class="c-status">${_scanStatusHTML(s.status, s.imported)}</td>`
    + `<td role="cell" class="c-when">${isFinite(ago) && ago >= 0 ? esc(t('home.ago').replace('{a}', _r2Ago(ago))) : ''}</td></tr>`;
}
// The state of a scan in a table: a word. Only the one that is running moves.
function _scanStatusHTML(status, imported) {
  // Opened from a file: finished, elsewhere, and nobody here saw it done.
  if (imported) return esc(t('arc.imported'));
  const key = { running: 'Running', queued: 'In queue', completed: 'rp.complete', failed: 'Failed', cancelled: 'Cancelled' }[status];
  return (status === 'running' ? '<span class="ring" aria-hidden="true"></span>' : '') + esc(key ? t(key) : status || '');
}
let _homeExtrasAt = 0;
async function renderHomeExtras() {
  Scenes.home($('home-strata'));
  const rows = $('home-sample-rows');
  if (rows) { rows.innerHTML = _homeSampleHTML(); _homeRotateStart(); }
  // The sample once a minute at most: home is reached often, and it changes
  // slowly. One's own scans do not wait: one just launched, ended or deleted
  // is what one comes for, and the list kept a deleted one for a minute.
  if (Date.now() - _homeExtrasAt >= 60000) {
    _homeExtrasAt = Date.now();
    fetch(API + '/api/example-scan')
      .then(async r => { if (r.ok || r.status === 404) Demo.link(r.ok ? await r.json() : null); })
      .catch(() => {});
  }
  try {
    const r = await fetch(API + '/api/local-scans?limit=5');
    const box = $('home-scans'), list = $('home-scan-list');
    if (!r.ok || !box || !list) return;
    const d = await r.json();
    const scans = d.scans || [];
    // Running and queued first: those are the ones to go back to.
    const live = (x) => (x.status === 'running' || x.status === 'queued') ? 0 : 1;
    scans.sort((a, b) => live(a) - live(b));
    list.innerHTML = scans.map(_homeScanRow).join('');
    box.hidden = !scans.length;
  } catch (_) {}
}

function renderHomeStatus(svc, arc) {
  // Settings is a page like the others, so it lives in the account menu. The
  // build that exposes it is the one without accounts, which has no menu: for
  // a long time the entry was simply absent there and the page could only be
  // reached by typing its address.
  const menuSettings = $('account-menu-settings');
  if (menuSettings) menuSettings.hidden = !svc.config_panel;
  // Where there is no account menu to hold it, the bar and the home footer
  // carry the entry, shown only when the instance exposes the panel.
  ['settings-btn', 'home-foot-settings'].forEach(id => {
    const el = $(id);
    if (el) el.hidden = !svc.config_panel || !!menuSettings;
  });
  const line = $('home-status-line');
  if (!line) return;

  // Silent while normal. The dot plus the last-scan age is the whole message;
  // a label saying "Operational" next to a green dot repeats the dot, and the
  // old "0 scans running" advertised emptiness on every quiet hour.
  let dot = 'ok', label = '';
  if (svc.state === 'maintenance') { dot = 'down'; label = t('Maintenance'); }
  else if (arc.state === 'paused') { dot = 'down'; label = t('Scanning paused'); }
  else if (svc.state === 'busy') { dot = 'warn'; label = t('Slower than usual'); }

  // Counts are server ints, but coerce defensively: this string goes to innerHTML.
  const running = Math.max(0, parseInt(svc.active, 10) || 0);
  const queued = Math.max(0, parseInt(svc.waiting, 10) || 0);
  const age = lastScanAge(svc.last_scan_at);
  const sep = '<span class="sep" aria-hidden="true">·</span>';

  const parts = [];
  if (label) parts.push(esc(label));
  if (running > 0) {
    parts.push(`${running} ${esc(running === 1 ? t('scan running') : t('scans running'))}`);
  }
  if (queued > 0) parts.push(`${queued} ${esc(t('queued'))}`);
  // Freshness last, and only when nothing louder is being said and no scan is
  // running: "1 scan running" already proves the service is alive.
  if (!parts.length && age) parts.push(`${esc(t('last scan'))} ${esc(age)}`);

  line.innerHTML =
    `<span class="hs-state ${dot}"><span class="hs-dot ${dot}"></span></span>` +
    (parts.length ? ' ' + parts.join(' ' + sep + ' ') : '');
}

function formatEta(seconds) {
  if (!seconds || seconds < 1) return '<1s';
  if (seconds < 60) return Math.round(seconds) + 's';
  if (seconds < 3600) return Math.round(seconds / 60) + ' min';
  return Math.round(seconds / 3600) + 'h';
}

// Wall-clock a scan took, from its start and completion ISO timestamps.
function fmtScanDuration(startIso, endIso) {
  if (!startIso || !endIso) return '';
  const a = new Date(startIso.endsWith('Z') ? startIso : startIso + 'Z').getTime();
  const b = new Date(endIso.endsWith('Z') ? endIso : endIso + 'Z').getTime();
  let s = Math.round((b - a) / 1000);
  if (!isFinite(s) || s < 0) return '';
  if (s < 60) return s + 's';
  if (s < 3600) return `${Math.floor(s / 60)}m ${s % 60}s`;
  return `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`;
}

function relativeFutureTime(iso) {
  if (!iso) return '';
  const ts = new Date(iso.endsWith('Z') ? iso : iso + 'Z').getTime();
  const diff = (ts - Date.now()) / 1000;
  if (diff < 0) return t('expired');
  if (diff < 3600) return t('in {n} min').replace('{n}', Math.floor(diff / 60));
  if (diff < 86400) return t('in {n}h').replace('{n}', Math.floor(diff / 3600));
  return t('in {n}d').replace('{n}', Math.floor(diff / 86400));
}

/* DEMO 2.0 (A). The View Transitions API animates between two DOM states the
   browser has captured itself, so a shared element can travel across a route
   change instead of one view fading out while another fades in. Wrapped in a
   capability check: where it is unsupported navigate() simply runs as before. */
/* A report renders after its data arrives, so navigate() returns while the
   page is still empty. The transition snapshots at that moment, finds nothing
   carrying the travelling name, and degrades to a plain cross-fade: the shared
   element had no destination. startViewTransition waits on a promise, so the
   callback holds until the element it lands on actually exists. */
function _waitForEl(sel, ready, budgetMs) {
  return new Promise(resolve => {
    const t0 = performance.now();
    const tick = () => {
      const el = document.querySelector(sel);
      if (el && ready(el)) return resolve(true);
      if (performance.now() - t0 > budgetMs) return resolve(false);
      setTimeout(tick, 16);
    };
    tick();
  });
}

/* Set from the console to preview the effect without touching an OS setting:
   window.__wtForceMotion = true */
function _motionOk() {
  if (window.__wtForceMotion) return true;
  return !matchMedia('(prefers-reduced-motion: reduce)').matches;
}

function _go(hash) {
  // A tab in the background has nothing to animate, and the browser skips
  // the transition there by rejecting it: change the page without one.
  // A new page opens at its top: the scroll of the previous one used to be
  // kept, and on a phone the footer links opened the next page halfway down.
  if (!document.startViewTransition || document.hidden) { navigate(hash); window.scrollTo({ top: 0, behavior: 'instant' }); return; }
  // Reduced motion keeps the cross-fade and drops the travel: fading is not
  // motion, and an abrupt swap is not an accommodation.
  document.documentElement.classList.toggle('vt-calm', !_motionOk());
  const vt = document.startViewTransition(async () => {
    navigate(hash);
    window.scrollTo({ top: 0, behavior: 'instant' });
    // Budgeted: past this the old page would sit frozen, which is worse than
    // losing the effect, so it gives up and lets the plain fade happen.
    if (/^#\/s\//.test(hash)) await _waitForEl('#res-domain', el => el.textContent.trim(), 700);
  });
  // A second route before this one finished skips its animation, and the
  // browser rejects `ready` with an AbortError: the page still changed, so it
  // is not an error. Anything else still reaches the global handler.
  // A tab sent to the background meanwhile skips it too (InvalidStateError).
  vt.ready.catch(e => { if (e?.name !== 'AbortError' && e?.name !== 'InvalidStateError') throw e; });
}
// What was open over the page left goes with it: the detail of a value stayed
// over the history once Back had led there, on a phone over the whole screen.
// Between two states of one report, a detail beside the list stays.
function _closeOverPage(hash) {
  const open = (id, c) => !!document.getElementById(id)?.classList.contains(c || 'open');
  const same = _scanRoute(hash), docked = same && _r2.job && same.id === _r2.job.url_id && open('view-results', 'active') && _fdDocked();
  if (open('kb-overlay', 'visible')) closeKbHelp();
  if (_r2SheetOpen()) report2Sheet(false);
  if (open('export-drawer')) closeExportDrawer();
  if (open('finding-drawer') && !docked) closeFindingDrawer();
  document.querySelectorAll('details.wt-menu[open]').forEach(d => { d.open = false; });
}
window.addEventListener('hashchange', () => {
  if (!_isRoute(location.hash)) return;
  _closeOverPage(location.hash);
  // Back or Forward between two states of the report on screen: apply the
  // state, do not fetch and rebuild the scan.
  if (_r2RestoreFromUrl()) return;
  _go(location.hash);
});

window.addEventListener('DOMContentLoaded', () => {
  // Standalone HTML hydration: when this page is opened from a downloaded
  // export file, window.__WAYTRACE_PRELOAD__ is set by the injected script
  // tag. Render the scan directly without hitting any API.
  if (window.__WAYTRACE_PRELOAD__) {
    document.querySelectorAll('.view').forEach(el => el.classList.remove('active'));
    const scanView = document.getElementById('view-scan-public');
    if (scanView) scanView.classList.add('active');
    document.body.classList.add('wt-export');
    initLang();          // the branch used to return before this, so every
                         // downloaded report opened in English
    publicScanUrlId = window.__WAYTRACE_PRELOAD__.url_id;
    renderPublicScan(window.__WAYTRACE_PRELOAD__);
    return;
  }
  // Promote /s/{url_id} path-only landings (pasted / email-stripped links)
  // into the hash router. The backend serves index.html for these paths;
  // the JS then converts the pathname so navigate() picks it up.
  if (!location.hash && /^\/s\/[A-Za-z0-9_-]+\/?$/.test(location.pathname)) {
    const cleaned = location.pathname.replace(/\/$/, '');
    history.replaceState(null, '', '/#' + cleaned + location.search);
  } else if (!location.hash && location.pathname !== '/') {
    // Any other address: the server answered it with this page and a 404.
    history.replaceState(null, '', '/#/notfound');
  }
  initLang();
  applyInstanceDefaults();
  navigate(location.hash || '#/');
  checkServiceStatus();
  setInterval(checkServiceStatus, 60000);
});

/* ===== SCAN ===== */
$('domain-input').addEventListener('keydown', e => {
  if (e.key === 'Enter') startScan();
});

let scopeDomain = '';
let scopeSubdomains = [];
let _scopePathGroups = [];   // raw path_groups from preflight, used to assemble selected_snapshots
let scopeCheckedSubs = new Set();   // subdomain hostnames currently selected
let scopeExcludedPaths = new Set(); // normalized paths the user unticked in step 2
let scopeExcludeKeywords = [];      // URL substrings to drop (lowercase)
let scopeFallback = false;          // preflight failed: backend will crawl on its own
const SCOPE_CAP = 5000;             // the most snapshots one scan request may list (models.JobCreate.selected_snapshots)
// What this instance scans per scan. It was SCOPE_CAP for everyone, written
// here, while the server applies its own ceiling (3,000 by default, set by the
// operator): between the two the page announced a number of pages and a
// duration, and the server quietly scanned fewer. Read from the server by
// _loadScopeCap; stays at the request bound when the server does not say.
let _scopeCap = SCOPE_CAP;
let _scopeCeiling = null;           // the server's own figure: 0 = no ceiling, null = not known
const SCOPE_YEAR_FLOOR = 3;         // keep at least this many per archived year when capping
const SCOPE_EXCL_PRESETS = ['blog', 'tag', 'category', 'author', 'page/', 'feed', 'comment', 'wp-json'];

async function startScan() {
  // The navbar / home scan button routes through the interactive preflight
  // (subdomain + timeline picker) so every scan can be tuned before launch.
  // Accept whatever people paste from the address bar: keep only the host.
  const raw = _scanHost($('domain-input')?.value);
  if (!raw) { showToast(t('Type a domain first.')); return; }
  if (_guideFromAnywhere(raw)) return;
  location.hash = '#/scope/' + encodeURIComponent(raw);
}

// --- Density: a finer ladder. 'Max' fills the cap proportionally per year
// (not "newest first"), so every archived year stays represented. ---
const SCOPE_DENSITY = [
  { label: 'Light', perYear: 2,  hint: '~2 snapshots/year, quick skim' },
  { label: 'Fast', perYear: 6,  hint: '~6/year, fast overview' },
  { label: 'Balanced', perYear: 12, hint: '~12/year, recommended' },
  { label: 'Dense', perYear: 24, hint: '~24/year, thorough' },
  { label: 'Deep', perYear: 50, hint: '~50/year, heavy' },
  { label: 'Max', perYear: Infinity, hint: 'every archived capture in scope' },
];
/* The three depths the scope page offers, as steps of that ladder. The six
   steps stay underneath (the selection and its tests are unchanged); the page
   shows three, each measured on the domain in pages and minutes. Standard is
   the default (UX-18): the strongest step that fitted under the ceiling used
   to be, which on most domains meant every capture, up to about an hour,
   behind a button that said "recommended". */
const SCOPE_DEPTHS = [
  { key: 'quick', idx: 2 },
  { key: 'standard', idx: 4 },
  { key: 'full', idx: 5 },
];
const SCOPE_STANDARD = 4;
let scopeRangeFrom = null;   // inclusive year; both null = all years (timeline highlight)
let scopeRangeTo = null;
// Month-precise range ("YYYY-MM" | null), the source of truth for selection.
// A choice of years sets it to their 01..12; the homepage calendar can set
// exact months. Kept in sync with scopeRangeFrom/To (years) for the histogram.
let scopeMonthFrom = null;
let scopeMonthTo = null;
// Day-precise range (compact "YYYYMMDD" | null), the real filter source of
// truth. The day calendar sets it; year-bar clicks and the homepage month
// prefill widen to whole years/months. Month/year vars stay derived for the
// histogram + estimate text.
let scopeDayFrom = null;
let scopeDayTo = null;
let scopeDensityIdx = SCOPE_STANDARD;   // until the selection is measured (_applyBestDensity)

/* ===== PER-SCAN CATEGORY PICKER (advanced scan step) =====
   Seeded from the instance default (fetched from /api/config when the config
   panel is on; otherwise all categories). The user can narrow it for a single
   scan; when the selection matches the seed we omit `categories` from the
   payload so the backend applies its instance default. */
let _scopeCatState = null;

async function _initScopeCats() {
  const card = $('scope-card-cats');
  if (!card) return;
  let choices = REPORT2_SCOPE.filter(c => !MERGED_AWAY_CATS.has(c));
  let seed = null;   // instance default (empty/null => all)
  let personalOn = false;   // PERSONAL_DATA_CATEGORIES, read from /api/config
  if (_lastSvc && _lastSvc.config_panel) {
    try {
      const r = await fetch(API + '/api/config');
      if (r.ok) {
        const cfg = await r.json();
        const flat = {};
        (cfg.groups || []).forEach(g => g.settings.forEach(s => { flat[s.key] = s; }));
        if (flat.default_categories) {
          choices = flat.default_categories.choices || choices;
          seed = flat.default_categories.value || [];
        }
        personalOn = !!(flat.personal_data_categories && flat.personal_data_categories.value === true);
      }
    } catch (_) {}
  }
  choices = _catChoicesShown(choices, personalOn);
  if (seed) seed = seed.filter(c => choices.includes(c));
  const seedSet = new Set((seed && seed.length) ? seed : choices);
  _scopeCatState = {choices, seedSet, set: new Set(seedSet)};
  const body = $('scope-cats');
  if (body) { body.hidden = true; }
  const head = $('scope-cats-head');
  if (head) head.setAttribute('aria-expanded', 'false');
  renderCatPicker(body, _scopeCatState.set, choices, _updateScopeCatSummary);
  _updateScopeCatSummary();
}

function _updateScopeCatSummary() {
  const el = $('scope-cats-summary');
  if (!el || !_scopeCatState) return;
  const n = _scopeCatState.set.size, m = _scopeCatState.choices.length;
  el.textContent = t('scope.n_of_m').replace('{n}', nfmt(n)).replace('{m}', nfmt(m));
  // Unticking the last category blocks the launch (see _scopeNothingTicked).
  updateScopeEstimate();
}

function toggleScopeCats() {
  const body = $('scope-cats');
  const head = $('scope-cats-head');
  if (!body) return;
  const open = body.hidden;
  body.hidden = !open;
  // The chevron of the heading turns with this attribute (styles.css).
  if (head) head.setAttribute('aria-expanded', String(open));
}

// The categories to send with a scan: null when the selection still matches the
// instance-default seed (backend fills it in), otherwise the explicit list.
function _scopeSelectedCategories() {
  if (!_scopeCatState) return null;
  const {choices, set, seedSet} = _scopeCatState;
  const sel = choices.filter(c => set.has(c));
  if (!sel.length) return null;   // guard: empty selection => use default, not "extract nothing"
  const merged = Object.keys(MERGED_INTO).filter(c => sel.includes(MERGED_INTO[c]));
  const seed = choices.filter(c => seedSet.has(c));
  const unchanged = sel.length === seed.length && sel.every((c, i) => c === seed[i]);
  return unchanged ? null : sel.concat(merged);
}

/* ---- Common Crawl, a second archive, off unless the instance turns it on ----
   Everything below stays out of sight while /api/service-status does not
   list "commoncrawl" in service.sources. Common Crawl keeps crawls, not
   replays: a scan reads its index and the stored records, and asks nothing
   of the site itself. */
function _ccOn() { return !!(_lastSvc && Array.isArray(_lastSvc.sources) && _lastSvc.sources.includes('commoncrawl')); }
function _ccSync() {
  const on = _ccOn();
  const legal = document.getElementById('legal-cc');
  if (legal) legal.hidden = !on;
  const src = document.getElementById('scope-src');
  if (src && !on) src.hidden = true;
}
const SCOPE_SOURCES = ['wayback', 'commoncrawl', 'both'];
let scopeSource = 'wayback';
let _scopeSrcDomain = null;
let _scopeSources = null;
function _renderScopeSource() {
  const box = document.getElementById('scope-src');
  if (!box) return;
  if (!_ccOn() || scopeFallback) { box.hidden = true; return; }
  box.innerHTML = `<span id="scope-src-h">${esc(t('cc.src.h'))}</span>`
    + `<div class="seg" role="radiogroup" aria-labelledby="scope-src-h">`
    + SCOPE_SOURCES.map(s => `<button type="button" class="seg-opt${s === scopeSource ? ' active' : ''}" role="radio" aria-checked="${s === scopeSource}"`
      + ` data-src="${s}" onclick="scopeSetSource(${jsArg(s)})">${esc(t('cc.src.' + s))}</button>`).join('')
    + `</div>`;
  box.hidden = false;
}
// Another archive asks the index again: the preflight answers for the source
// chosen, and the page is drawn from that answer.
function scopeSetSource(s) {
  if (!SCOPE_SOURCES.includes(s) || s === scopeSource || !_ccOn()) return;
  scopeSource = s;
  loadScope(scopeDomain);
}
// What each archive holds, side by side, and how far Common Crawl's index
// was read. A reading cut short is a note, never a failure.
function _ccStoppedText(code) {
  const v = t('cc.stopped.' + code);
  return v === 'cc.stopped.' + code ? String(code || '') : v;
}
function _scopeSourcesHTML(src) {
  if (!src) return '';
  const wb = src.wayback || {}, cc = src.commoncrawl || {};
  const span = (d) => d && d.first ? `${d.first} → ${d.last || ''}` : '·';
  // The names of the columns go with the cells: a phone has no room for heads.
  const td = (key, v, cls) => `<td class="${cls}" data-l="${escAttr(t(key))}">${v}</td>`;
  const row = (name, o) => `<tr><th scope="row">${esc(name)}</th>` + td('cc.f.pages', nfmt(o.html_snapshots || 0), 't-num')
    + td('cc.f.paths', nfmt(o.unique_paths || 0), 't-num') + td('Subdomains', nfmt(o.hosts || 0), 't-num') + td('cc.f.span', esc(span(o.date_range)), 't-date') + `</tr>`;
  const crawls = Array.isArray(cc.crawls) ? cc.crawls : [];
  return `<section class="sc-sec" aria-labelledby="scope-srcs-h"><div class="sc-h"><h2 id="scope-srcs-h">${esc(t('cc.srcs.h'))}</h2></div>`
    + `<div class="sc-wide"><table class="dt src-dt dt-stack"><thead><tr><th scope="col">${esc(t('cc.src.h'))}</th><th scope="col" class="t-right">${esc(t('cc.f.pages'))}</th>`
    + `<th scope="col" class="t-right">${esc(t('cc.f.paths'))}</th><th scope="col" class="t-right">${esc(t('Subdomains'))}</th><th scope="col">${esc(t('cc.f.span'))}</th></tr></thead><tbody>`
    + row(t('cc.src.wayback'), wb)
    + (cc.available === false
      ? `<tr><th scope="row">${esc(t('cc.src.commoncrawl'))}</th><td colspan="4" data-l="">${esc(_failureText(cc.error))}</td></tr>`
      : row(t('cc.src.commoncrawl'), cc))
    + `</tbody></table></div>`
    + (cc.available !== false && cc.partial ? `<p class="sc-note">${esc(t('cc.partial').replace('{r}', _ccStoppedText(cc.stopped)))}</p>` : '')
    + (cc.available !== false && crawls.length ? `<details class="src-crawls"><summary>${esc(t('cc.crawls').replace('{n}', nfmt(crawls.length)))}</summary>`
      + `<div class="sc-wide"><table class="dt src-dt dt-stack"><thead><tr><th scope="col">${esc(t('cc.crawl'))}</th><th scope="col">${esc(t('cc.f.span'))}</th>`
      + `<th scope="col" class="t-right">${esc(t('cc.read'))}</th><th scope="col" class="t-right">${esc(t('cc.usable'))}</th><th scope="col">${esc(t('rp.col.state'))}</th></tr></thead><tbody>`
      + crawls.map(c => `<tr><th scope="row">${esc(c.id || '')}</th>` + td('cc.f.span', esc((c.from || '') + ' → ' + (c.to || '')), 't-date')
        + td('cc.read', esc(t('cc.read_v').replace('{a}', nfmt(c.pages_read || 0)).replace('{b}', nfmt(c.pages_total || 0))), 't-num')
        + td('cc.usable', nfmt(c.usable || 0), 't-num') + td('rp.col.state', c.error ? esc(_ccStoppedText(c.error)) : '', '') + `</tr>`).join('')
      + `</tbody></table></div></details>` : '')
    + `</section>`;
}
// A source other than the Wayback Machine has no selection of captures here:
// the server picks those of each archive. The settings that make one are
// put away, and the summary says what will be read.
function _scopeSourceMode() {
  const other = scopeSource !== 'wayback';
  ['scope-depth', 'scope-set-period', 'scope-card-subs', 'scope-card-paths'].forEach(id => {
    const e = document.getElementById(id);
    if (e && other) e.style.display = 'none';
  });
  const note = document.getElementById('scope-src-note');
  if (note) {
    note.hidden = !other;
    if (other) note.textContent = t('cc.mode.p');
  }
  const panel = document.getElementById('scope-sources');
  if (panel) { panel.innerHTML = _scopeSourcesHTML(_scopeSources); panel.hidden = !_scopeSources; }
}
function _scopeOtherSummary() {
  const src = _scopeSources || {};
  const n = scopeSource === 'commoncrawl' ? ((src.commoncrawl || {}).html_snapshots || 0)
    : ((src.wayback || {}).html_snapshots || 0) + ((src.commoncrawl || {}).html_snapshots || 0);
  return `<p class="sum-line">${esc(t('cc.sum.p').replace('{n}', nfmt(n)))}</p>`;
}

/* While archive.org lists the captures: the shape of the page to come,
   drawn as placeholders, a moving bar, and the seconds spent so far, so a
   wait of a minute does not look like a frozen page. */
let _scopeWaitTimer = null;
function _scopeWaitStart(domain) {
  const skel = $('scope-skel'), sec = $('scope-elapsed');
  const t0 = Date.now();
  if (skel) skel.hidden = false;
  if (sec) sec.textContent = '';
  clearInterval(_scopeWaitTimer);
  _scopeWaitTimer = setInterval(() => {
    if (scopeDomain !== domain || $('scope-loading').style.display === 'none') { _scopeLoadingOff(); return; }
    const n = Math.round((Date.now() - t0) / 1000);
    if (sec && n >= 3) sec.textContent = t('{n} s').replace('{n}', n);
  }, 500);
}
function _scopeLoadingOff() {
  patienceStop($('scope-patience'));   // or its sentence stays on the page it waited for
  $('scope-loading').style.display = 'none';
  clearInterval(_scopeWaitTimer);
  _scopeWaitTimer = null;
  const skel = $('scope-skel'); if (skel) skel.hidden = true;
  const sec = $('scope-elapsed'); if (sec) sec.textContent = '';
}
async function loadScope(domain) {
  // A deep link or a stored domain can carry a name the server refuses.
  domain = _scanHost(domain);
  if (_domainProblem(domain) && _guideFromAnywhere(domain)) return;
  if (_scopeSrcDomain !== domain || !_ccOn()) scopeSource = 'wayback';
  _scopeSrcDomain = domain;
  _scopeSources = null;
  scopeDomain = domain;
  scopeSubdomains = [];
  scopeCheckedSubs = new Set();
  scopeExcludedPaths = new Set();
  scopeExcludeKeywords = [];
  scopeFallback = false;
  // The filters of the lists too: those of the domain before emptied them
  // here, without a word.
  ['scope-sub-filter', 'scope-path-filter'].forEach(id => { if ($(id)) $(id).value = ''; });
  SiteFiles.reset();
  scopeRangeFrom = null; scopeRangeTo = null; scopeDensityIdx = SCOPE_STANDARD;
  scopeMonthFrom = null; scopeMonthTo = null;
  scopeDayFrom = null; scopeDayTo = null;
  $('scope-domain').textContent = domain;
  // Always re-enable the launch button when entering the scope view. It is a
  // static element, so a disabled state left over from a previous successful
  // launch would otherwise persist and make the button inert on the next scan.
  $('scope-launch-btn').disabled = false;
  $('scope-launch-btn').classList.remove('is-blocked');
  $('scope-sub').textContent = '';
  { const fb = $('scope-fallback-actions'); if (fb) { fb.hidden = true; fb.innerHTML = ''; } }
  // A fallback page hid what needs the index; a retry that reads it shows
  // those again.
  ['scope-depth', 'scope-set-period', 'scope-card-subs'].forEach(id => { const e = $(id); if (e) e.style.display = ''; });
  { const o = $('scope-output'); if (o) o.classList.remove('is-fallback'); }
  { const e = $('scope-estimate'); if (e) e.style.display = ''; }
  $('scope-launch-btn').classList.add('btn-primary');
  { const p = $('scope-prev'); if (p) { p.hidden = true; p.innerHTML = ''; } }
  { const c = $('scope-depth-rows'); if (c) c.innerHTML = ''; }
  { const p = $('scope-sources'); if (p) { p.hidden = true; p.innerHTML = ''; } }
  { const n = $('scope-src-note'); if (n) n.hidden = true; }
  _scopeHeadArgs = null;
  $('scope-loading').style.display = '';
  $('scope-loading').textContent = t('Asking archive.org what it kept of this domain…');
  patienceStart($('scope-patience'), 'scope',
    () => scopeDomain === domain && $('scope-loading').style.display !== 'none');
  _scopeWaitStart(domain);
  { const e = $('scope-empty'); if (e) e.hidden = true; }
  $('scope-adv').style.display = 'none';
  renderScopePresets();
  renderScopeChips();

  try {
    const asked = scopeSource;
    const resp = await fetch(API + '/api/scan/preflight', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(asked !== 'wayback' ? {domain, config: {source: asked}} : {domain})
    });
    // The answer can take close to a minute. If the reader has opened another
    // domain meanwhile, this one must not be drawn under its name: the launch
    // button would then send that domain with these snapshots.
    if (scopeDomain !== domain) return;
    if (resp.status === 422) {
      // The server refused the domain itself: archive.org was never asked,
      // so the archive fallback below would blame the wrong party.
      const d = await resp.json().catch(() => ({}));
      // Or the other archive was switched off meanwhile: back to the Wayback
      // Machine, with the reason.
      const why = d.detail && d.detail.error;
      if (why === 'commoncrawl_disabled' || why === 'selection_unsupported') {
        scopeSource = 'wayback';
        showError('error-scope', _apiErrorText(d.detail));
        loadScope(domain);
        return;
      }
      const msg = _apiErrorText(d.detail);
      location.hash = '#/';
      setTimeout(() => {
        const inp = document.querySelector('.home-search-input');
        if (inp) inp.value = domain;
        const g = document.getElementById('home-guide');
        if (g) { g.innerHTML = `<b>${esc(msg)}</b> ${esc(t('guide.handle'))}`; g.hidden = false; }
      }, 60);
      return;
    }
    if (!resp.ok) {
      const d = await resp.json().catch(() => ({}));
      const code = (d.detail && d.detail.error) || '';
      // The Wayback Machine does not serve this domain (x.com, reddit.com):
      // nothing to scan, and no retry changes that.
      if (code === 'cdx_refused') { showScopeEmpty(true); return; }
      // An index failure is exactly what the fallback text explains, so its
      // own sentence would only repeat it.
      showFallbackScopeUI(domain, /^cdx_/.test(code) ? '' : _apiErrorText(d.detail), Number(d.detail && d.detail.retry_after) || 0);
      return;
    }
    const data = await resp.json();
    _scopeSources = data.sources || null;
    const subs = data.subdomain_groups || [];
    scopeSubdomains = subs;
    _scopePathGroups = data.path_groups || [];

    if (subs.length === 0) {
      showScopeEmpty();
      return;
    }

    scopeCheckedSubs = new Set(subs.map(s => s.subdomain));
    // Before any count is shown: the estimate and the default density are
    // both measured against the ceiling.
    await _loadScopeCap();
    if (scopeDomain !== domain) return;
    setScopeCustom(_scopeCustomPref(), false);
    _scopeHead(data.html_snapshots, subs);
    _scopeLoadingOff();
    $('scope-adv').style.display = '';

    _applyScopePrefill();
    renderScopeSubList();
    renderScopePaths();
    if ($('scope-card-timeline')) $('scope-card-timeline').style.display = '';
    renderScopeChips();
    renderScopeTimeline();
    // Now that the selection is known, open on the strongest density that fits
    // under the cap. Opening on Max meant every large domain started already
    // sampled, which is the one state this page exists to let you avoid.
    _applyBestDensity();
    _initScopeCats();
    _scopePrevious(domain);
    _renderScopeSource();
    _scopeSourceMode();
  } catch (e) {
    if (scopeDomain === domain) showFallbackScopeUI(domain, _netErrorText(e));
  }
}

// The line under the domain: what the index holds, with real plurals and the
// span of the captures, which the preflight knew and the page never said.
let _scopeHeadArgs = null;
function _scopeHead(n, subs) {
  _scopeHeadArgs = [n, subs];
  n = Number(n) || 0;
  const firsts = subs.map(s => s.first).filter(Boolean).sort();
  const lasts = subs.map(s => s.last).filter(Boolean).sort();
  const span = firsts.length && lasts.length
    ? t('scope.h.span').replace('{a}', _monthName(firsts[0])).replace('{b}', _monthName(lasts[lasts.length - 1])) : '';
  const k = subs.length;
  $('scope-sub').innerHTML = `<p class="scope-meta"><span>${nfmt(n)} ${esc(t(n === 1 ? 'scope.h.page1' : 'scope.h.pages'))}</span>`
    + `<span>${nfmt(k)} ${esc(t(k === 1 ? 'scope.h.sub1' : 'scope.h.subs'))}</span>`
    + (span ? `<span>${esc(span)}</span>` : '') + `</p>`;
}

/* A report of this domain already kept here (UX-34): said before the choice,
   with the way to it, so a second scan is a decision and not an accident. The
   hosted build refuses this route, and then nothing is shown. */
let _scopePrev = null;      // the scan the line is about, for a change of language
function _scopePreviousShow() {
  const box = $('scope-prev'), s = _scopePrev;
  if (!box || !s) return;
  const at = s.completed_at || s.created_at || '';
  const when = new Date(/Z$|[+-]\d\d:?\d\d$/.test(at) ? at : at + 'Z');
  const ago = (Date.now() - when.getTime()) / 1000;
  const head = isFinite(ago) && ago >= 0 ? t('scope.prev.h').replace('{a}', _r2Ago(ago)) : t('scope.prev.h0');
  box.innerHTML = `${esc(head)}. <a href="#/s/${encodeURIComponent(s.url_id)}">${esc(t('scope.prev.open'))}</a>`;
  box.hidden = false;
}
async function _scopePrevious(domain) {
  _scopePrev = null;
  try {
    const r = await fetch(API + '/api/local-scans?limit=5&q=' + encodeURIComponent(domain));
    if (!r.ok || scopeDomain !== domain) return;
    const d = await r.json();
    const s = (d.scans || []).find(x => x.domain === domain && x.status === 'completed');
    if (!s || scopeDomain !== domain) return;
    _scopePrev = s;
    _scopePreviousShow();
  } catch (_) {}
}

// Carry the homepage pre-filters (exclude keywords, date range) into the
// scope step as defaults the user can still change.
function _applyScopePrefill() {
  const p = _pendingScopePrefill;
  _pendingScopePrefill = null;
  if (!p) return;
  if (Array.isArray(p.exclude_keywords) && p.exclude_keywords.length) {
    scopeExcludeKeywords = p.exclude_keywords.slice(0, 50);
  }
  if (p.date_from || p.date_to) {
    scopeMonthFrom = p.date_from || null;
    scopeMonthTo = p.date_to || null;
    scopeRangeFrom = scopeMonthFrom ? parseInt(scopeMonthFrom.slice(0, 4), 10) : null;
    scopeRangeTo = scopeMonthTo ? parseInt(scopeMonthTo.slice(0, 4), 10) : null;
    // Bridge the homepage month pre-filter to the day-precise range.
    if (scopeMonthFrom) scopeDayFrom = scopeMonthFrom.replace('-', '') + '01';
    if (scopeMonthTo) scopeDayTo = scopeMonthTo.replace('-', '') + '31';
  }
}

// Preflight succeeded but archive.org has zero HTML captures for this domain:
// there is genuinely nothing to scan. The old code only swapped the spinner's
// text and returned, so the infinite CSS spinner kept turning and the user was
// dead-ended with no way out. Kill the spinner, hide the tuner, and show a clear
// empty state with a one-click way back to a new scan.
function showScopeEmpty(refused) {
  _scopeLoadingOff();
  $('scope-adv').style.display = 'none';
  const sub = $('scope-sub'); if (sub) sub.textContent = '';
  const el = $('scope-empty');
  if (!el) return;
  // Same dead end when archive.org refuses the domain, with its own words.
  el.querySelector('.scope-empty-none').hidden = !!refused;
  el.querySelector('.scope-empty-refused').hidden = !refused;
  el.hidden = false;
}

// The server does not ask archive.org again for a minute or two after a
// failure, and answers at once with the same one: a click meanwhile looked
// like an index that fails every time.
function _retryCountdown(btn, seconds) {
  if (!(seconds > 0)) return;
  const label = btn.textContent, until = Date.now() + seconds * 1000;
  btn.disabled = true;
  const tick = () => {
    const left = Math.ceil((until - Date.now()) / 1000);
    if (left > 0) { btn.textContent = t('Try again in {n} s').replace('{n}', left); return; }
    clearInterval(timer);
    btn.disabled = false;
    btn.textContent = btn.dataset?.label || label;
  };
  const timer = setInterval(() => { if (btn.isConnected) tick(); else clearInterval(timer); }, 1000);
  tick();
}
// The words of the fallback page, written again on a change of language:
// they stayed in the first one in the middle of a page in the other.
let _scopeFallbackWhy = null;   // [the server's sentence, our own ration's wait]
function _scopeFallbackText() {
  const [detailMsg, rateWait] = _scopeFallbackWhy || ['', 0];
  let html = '<h2 class="sc-lead">' + esc(t('We could not read the archive index for this domain.')) + '</h2><p>'
    + esc(t('Try again later: the speed of that index varies through the day. A scan started now would most likely fail the same way.')) + '</p>'
    + (detailMsg ? '<p>' + esc(String(detailMsg)) + '</p>' : '');
  $('scope-sub').innerHTML = html;
  const retry = $('scope-retry-preflight'), hint = $('scope-fallback-actions')?.querySelector('.scope-fb-hint');
  // A countdown on the button writes its own words, then these.
  if (retry) { retry.dataset.label = t('Try reading the index again'); if (!retry.disabled) retry.textContent = retry.dataset.label; }
  if (hint) hint.textContent = t('scope.fb.or');
}
function showFallbackScopeUI(domain, detailMsg, waitSeconds) {
  // The preflight could not read the index for this domain.
  //
  // This used to be presented as a soft fallback: hide the pickers, say the
  // scan would "pick its own depth from the live archive", leave the launch
  // button looking like the normal next step. It is not. The preflight sends
  // the SAME CDX query as the scan, with the same deadline
  // (_fetch_index in routers/scan.py serves both), so a
  // scan launched right after a failed preflight repeats the request that just
  // failed and, two minutes later, fails too. That is where most failures
  // came from, and the person had no way to know.
  //
  // Launching stays possible on purpose: archive.org is erratic, a retry does
  // sometimes go through, and refusing outright would take a real option away.
  // What changes is that it is no longer dressed up as the normal path, and
  // that retrying is offered first.
  scopeFallback = true;
  scopeSubdomains = [];
  _scopePathGroups = [];
  setScopeCustom(_scopeCustomPref(), false);
  _scopeLoadingOff();
  $('scope-adv').style.display = '';
  if ($('scope-card-subs')) $('scope-card-subs').style.display = 'none';
  if ($('scope-card-paths')) $('scope-card-paths').style.display = 'none';
  if ($('scope-card-timeline')) $('scope-card-timeline').style.display = 'none';
  if ($('scope-estimate')) $('scope-estimate').style.display = 'none';
  // Depth and period are measured on the index, which could not be read.
  if ($('scope-depth')) $('scope-depth').style.display = 'none';
  if ($('scope-set-period')) $('scope-set-period').style.display = 'none';
  { const o = $('scope-output'); if (o) o.classList.add('is-fallback'); }
  _scopeFallbackWhy = [detailMsg, 0];
  _scopeFallbackText();

  // Retry first, launch anyway second. The retry replays the preflight, which
  // is one request, against a scan that costs thousands and holds the queue.
  const actions = $('scope-fallback-actions');
  if (actions) {
    actions.innerHTML =
      '<button type="button" class="btn btn-primary" id="scope-retry-preflight">'
      + esc(t('Try reading the index again')) + '</button>'
      + '<span class="scope-fb-hint">' + esc(t('scope.fb.or')) + '</span>';
    actions.hidden = false;
    // One main action on the page, and here it is the retry.
    $('scope-launch-btn').classList.remove('btn-primary');
    const retry = $('scope-retry-preflight');
    if (retry) {
      retry.addEventListener('click', () => { actions.hidden = true; loadScope(domain); });
      _retryCountdown(retry, waitSeconds);
    }
  }
  _applyScopePrefill();
  renderScopeChips();
  _initScopeCats();
}

// Subdomains sorted as a hierarchy (sub-subdomains nested under their parent),
// each indented by depth so deep hosts are visible "dans le detail".
function _scopeSubDepth(host) {
  const base = (scopeDomain || '').split('.').length;
  return Math.max(0, Math.min(3, host.split('.').length - base));
}
function _scopeSubSorted() {
  return [...scopeSubdomains].sort((a, b) =>
    a.subdomain.split('.').reverse().join('.').localeCompare(
      b.subdomain.split('.').reverse().join('.')));
}

function renderScopeSubList() {
  const list = $('scope-list');
  if (!list) return;
  const q = ($('scope-sub-filter')?.value || '').trim().toLowerCase();
  const rows = _scopeSubSorted().filter(s => !q || s.subdomain.toLowerCase().includes(q));
  const a = document.activeElement, at = a && list.contains(a) ? a.dataset.sub : null;
  list.innerHTML = rows.map(s => {
    const on = scopeCheckedSubs.has(s.subdomain);
    return `<tr class="scope-item${on ? ' checked' : ''}"><td class="c-name"><label style="--in:${_scopeSubDepth(s.subdomain)}">`
      + `<input type="checkbox" data-sub="${escAttr(s.subdomain)}"${on ? ' checked' : ''} onchange="onScopeSubToggle(${jsArg(s.subdomain)}, this.checked)">`
      + `<span class="scope-item-name">${esc(s.subdomain)}</span></label></td>`
      + `<td class="t-num c-n" data-u="${escAttr(t('ms.pages'))}">${nfmt(s.snapshot_count)}</td><td class="t-date c-d">${esc(s.first || '·')}</td><td class="t-date c-d">${esc(s.last || '·')}</td></tr>`;
  }).join('');
  // Drawn again by the box that was ticked: it keeps the focus.
  if (at != null) [...list.querySelectorAll('input')].find(i => i.dataset.sub === at)?.focus();
  const meta = $('scope-sub-meta');
  if (meta) meta.textContent = t('scope.n_of_m').replace('{n}', nfmt(scopeCheckedSubs.size)).replace('{m}', nfmt(scopeSubdomains.length));
}

function onScopeSubToggle(name, checked) {
  if (checked) scopeCheckedSubs.add(name); else scopeCheckedSubs.delete(name);
  renderScopeSubList();
  renderScopeTimeline();
}

// Two buttons that each say what they do, like the category list further
// down the page, instead of one whose effect depended on the current state.
function setAllScopes(on) {
  scopeCheckedSubs = on ? new Set(scopeSubdomains.map(s => s.subdomain)) : new Set();
  renderScopeSubList();
  renderScopeTimeline();
}

/* Nothing ticked used to mean everything: with no subdomain selected the
   counter read "0/6 selected" and the scan took all six, and with no category
   selected it ran all of them under "0 of 48 categories". An empty selection
   is now what it says, and the launch is refused with the reason. Returns
   that reason, or '' when there is something to scan. */
function _scopeNothingTicked() {
  if (!scopeFallback && scopeSubdomains.length && scopeCheckedSubs.size === 0) return t('scope.need_sub');
  if (_scopeCatState && _scopeCatState.set.size === 0) return t('scope.need_cat');
  return '';
}

// The snapshot ceiling of this instance, from the server. /api/service-status
// carries it when the server publishes it; an instance with the settings
// panel also lists it in /api/config. Never above SCOPE_CAP: the scan request
// refuses a longer list whatever the ceiling says.
async function _loadScopeCap() {
  let ceiling = null;
  // A page opened straight on #/scope/… can get here before the first status.
  if (!_lastSvc) { try { await checkServiceStatus(); } catch (_) {} }
  const svc = _lastSvc || {};
  if (typeof svc.snapshot_ceiling === 'number') ceiling = svc.snapshot_ceiling;
  else if (svc.config_panel) {
    try {
      const r = await fetch(API + '/api/config');
      if (r.ok) {
        const cfg = await r.json();
        (cfg.groups || []).forEach(g => (g.settings || []).forEach(s => {
          if (s.key === 'hosted_snapshot_ceiling' && typeof s.value === 'number') ceiling = s.value;
        }));
      }
    } catch (_) {}
  }
  const bound = (typeof svc.max_selected_snapshots === 'number' && svc.max_selected_snapshots > 0)
    ? Math.min(SCOPE_CAP, svc.max_selected_snapshots) : SCOPE_CAP;
  _scopeCeiling = ceiling;
  _scopeCap = (ceiling != null && ceiling > 0) ? Math.min(ceiling, bound) : bound;
}

// --- Pages / paths: the most archived paths with their share of the whole,
// each with a box to leave it out. ---
function renderScopePaths() {
  const card = $('scope-card-paths'), list = $('scope-paths-list');
  if (!list) return;
  const groups = _scopePathGroups.filter(pg => pg.path);
  if (!groups.length) { if (card) card.style.display = 'none'; return; }
  if (card) card.style.display = '';
  const total = groups.reduce((a, pg) => a + (pg.count || 0), 0) || 1;
  const q = ($('scope-path-filter')?.value || '').trim().toLowerCase();
  const sorted = groups.slice().sort((a, b) => (b.count || 0) - (a.count || 0));
  const filtered = sorted.filter(pg => !q || pg.path.toLowerCase().includes(q));
  const shown = filtered.slice(0, 60);
  const a = document.activeElement, at = a && list.contains(a) ? a.dataset.path : null;
  list.innerHTML = shown.map(pg => {
    const off = scopeExcludedPaths.has(pg.path);
    return `<tr class="scope-path${off ? ' excluded' : ''}"><td class="c-name"><label>`
      + `<input type="checkbox" data-path="${escAttr(pg.path)}"${off ? '' : ' checked'} onchange="onScopePathToggle(${jsArg(pg.path)}, this.checked)">`
      + `<span class="scope-path-name">${esc(pg.path)}</span></label></td>`
      + `<td class="t-num c-n">${nfmt(pg.count || 0)}</td><td class="t-num c-pc">${esc(_pct((pg.count || 0) / total))}</td></tr>`;
  }).join('');
  if (at != null) [...list.querySelectorAll('input')].find(i => i.dataset.path === at)?.focus();
  const meta = $('scope-paths-meta');
  if (meta) {
    // The list stops at 60 paths: said, with the way to the others (UX-25).
    const kept = groups.length - scopeExcludedPaths.size;
    meta.textContent = t('scope.paths.meta').replace('{k}', nfmt(kept)).replace('{n}', nfmt(groups.length))
      + (filtered.length > shown.length ? ' ' + t('scope.paths.more').replace('{s}', nfmt(shown.length)) : '');
  }
}
// A share as each language writes it: "3.9%", "3,9 %".
function _pct(x) {
  const d = x < 0.0995 ? 1 : 0;
  return x.toLocaleString(LANG === 'fr' ? 'fr-FR' : 'en-US', { style: 'percent', minimumFractionDigits: d, maximumFractionDigits: d });
}

function onScopePathToggle(path, checked) {
  if (checked) scopeExcludedPaths.delete(path); else scopeExcludedPaths.add(path);
  renderScopePaths();
  renderScopeTimeline();   // re-renders histogram + estimate from the new scope
}

// --- Keyword blacklist (exclude URLs containing a substring) ---
function addScopeKeyword(word) {
  // Keep only characters that legitimately appear in a URL path/host so the
  // value is safe to drop into the inline chip handlers and matches sensibly.
  const w = (word || '').trim().toLowerCase().replace(/[^a-z0-9._/\-]/g, '');
  if (!w || scopeExcludeKeywords.includes(w) || scopeExcludeKeywords.length >= 50) return;
  scopeExcludeKeywords.push(w);
  renderScopeChips();
  renderScopePresets();
  renderScopeTimeline();
}
function removeScopeKeyword(word) {
  scopeExcludeKeywords = scopeExcludeKeywords.filter(k => k !== word);
  renderScopeChips();
  renderScopePresets();
  renderScopeTimeline();
}
function renderScopeChips() {
  const el = $('scope-excl-chips');
  if (!el) return;
  el.innerHTML = scopeExcludeKeywords.map(k =>
    `<span class="scope-chip">${esc(k)}<button type="button" aria-label="${escAttr(t('rp.remove_filter').replace('{f}', () => k))}" onclick="removeScopeKeyword(${jsArg(k)})">${icon('x')}</button></span>`
  ).join('');
}
function renderScopePresets() {
  const el = $('scope-excl-presets');
  if (!el) return;
  const avail = SCOPE_EXCL_PRESETS.filter(p => !scopeExcludeKeywords.includes(p));
  el.innerHTML = avail.length
    ? esc(t('scope.common')) + ' ' + avail.map(p => `<button type="button" class="btn btn-ghost" onclick="addScopeKeyword(${jsArg(p)})">${esc(p)}</button>`).join('')
    : '';
}

function _scopeSnaps() {
  // Flatten preflight path_groups into {ts, url, host, year}. The preflight
  // already shipped every snapshot, so the whole picker is client-side.
  // The score of its page goes with each: the server's, for what it may say.
  const out = [];
  for (const pg of _scopePathGroups) {
    for (const s of (pg.snapshots || [])) {
      let host = '';
      try { host = new URL(s.url).hostname; } catch (_) { host = ''; }
      const year = parseInt((s.timestamp || '').slice(0, 4), 10);
      const month = (s.timestamp || '').slice(0, 4) + '-' + (s.timestamp || '').slice(4, 6);
      if (host && year) out.push({ ts: s.timestamp, url: s.url, host, year, month, path: pg.path, score: Number(pg.score) || 0, content: s.content });
    }
  }
  return out;
}

function _scopeCheckedHosts() {
  return new Set(scopeCheckedSubs);
}

function _scopeEvenlySpaced(items, n) {
  const k = items.length;
  if (n >= k) return items.slice();
  if (n <= 0) return [];
  if (n === 1) return [items[Math.floor(k / 2)]];
  const step = (k - 1) / (n - 1);
  const seen = new Set();
  const out = [];
  for (let i = 0; i < n; i++) {
    let idx = Math.round(i * step);
    while (seen.has(idx) && idx < k) idx++;
    if (idx < k) { seen.add(idx); out.push(items[idx]); }
  }
  return out;
}
/* The captures chosen by date alone (*ref*), each changed for one of its year
   in scope (*all*) that lies nearer to it than to the ones chosen before and
   after it: the page read least so far, in the same month if one is, then
   the best scored, then the capture nearest its date. By date alone, the home
   page, archived the most, took most of them, and the legal notice was
   observed never read. As many captures, over the same months, and no more
   requests: the copies of a content are asked for once (_scopeAsked), so a
   capture of a content the date alone did not ask for is taken only while
   the whole asks for no more contents than it did. The first and the last
   capture of the scope come in when they cost nothing, as with the server's
   _with_both_ends. Returned in date order. */
function _scopeSpread(ref, all) {
  if (!ref.length) return [];
  const key = (s) => (s.content != null ? s.content : s);   // no content: a request of its own
  const byTs = (a, b) => (a.ts < b.ts ? -1 : a.ts > b.ts ? 1 : a.url < b.url ? -1 : a.url > b.url ? 1 : 0);
  const less = (a, b) => { for (let x = 0; x < a.length; x++) if (a[x] !== b[x]) return a[x] < b[x]; return false; };
  const years = {};
  for (const s of all) (years[s.year] = years[s.year] || { all: [], ref: [] }).all.push(s);
  for (const s of ref) years[s.year].ref.push(s);
  // The contents the date alone has still to ask for, and how many times.
  const left = new Map();
  for (const s of ref) left.set(key(s), (left.get(key(s)) || 0) + 1);
  const room = left.size, seen = new Set(), taken = new Map(), out = [];
  let held = room;                 // the contents of seen and left together, never over room
  let first = all[0], last = all[0];
  for (const s of all) { if (byTs(s, first) < 0) first = s; if (byTs(s, last) > 0) last = s; }
  const ends = new Set([first, last]);
  for (const y of Object.keys(years).sort()) {
    const items = years[y].all.sort(byTs), r = years[y].ref.sort(byTs);
    const at = new Map(items.map((s, j) => [s, j])), idx = r.map(s => at.get(s));
    for (let i = 0; i < r.length; i++) {
      const c0 = key(r[i]);
      left.set(c0, left.get(c0) - 1);
      if (!left.get(c0)) { left.delete(c0); if (!seen.has(c0)) held--; }
      // r[i] itself always is: its content is in left, or counted no more.
      const free = (s) => seen.has(key(s)) || left.has(key(s)) || held < room;
      const rank = (j) => [ends.has(items[j]) ? 0 : 1, taken.get(items[j].path) || 0, items[j].month === r[i].month ? 0 : 1,
        -items[j].score, Math.abs(j - idx[i])];
      const lo = i ? ((idx[i - 1] + idx[i]) >> 1) + 1 : 0;
      const hi = i < r.length - 1 ? ((idx[i] + idx[i + 1]) >> 1) + 1 : items.length;
      let best = idx[i], br = rank(best);
      for (let j = lo; j < hi; j++) {
        if (!free(items[j])) continue;
        const jr = rank(j);
        if (less(jr, br)) { best = j; br = jr; }
      }
      const s = items[best], c = key(s);
      if (!seen.has(c)) { seen.add(c); if (!left.has(c)) held++; }
      taken.set(s.path, (taken.get(s.path) || 0) + 1);
      out.push(s);
    }
  }
  return out;
}

// Snapshots passing the host / range / keyword filters, before density + cap.
function _scopeInScope() {
  const hosts = _scopeCheckedHosts();
  const kws = scopeExcludeKeywords;
  // Day-precise range is the real filter (compact YYYYMMDD compare on the full
  // timestamp). The day calendar / year bars keep it set.
  return _scopeSnaps().filter(s => {
    const day = s.ts.slice(0, 8);
    return hosts.has(s.host) &&
      !scopeExcludedPaths.has(s.path) &&
      (scopeDayFrom == null || day >= scopeDayFrom) &&
      (scopeDayTo == null || day <= scopeDayTo) &&
      !kws.some(kw => s.url.toLowerCase().includes(kw));
  });
}

// Year-proportional + floor selection, the shares of services/filters.py
// _allocate_budget_by_year. Inside a year the date decides, and _scopeSpread
// then changes pages: the choice is not the server's, what the page shows is
// what it sends. Items carry {ts, year, url}; returns a subset of at most `cap`.
function _scopeProportionalByYear(items, cap, floor) {
  if (items.length <= cap) return items.slice();
  const byYear = {};
  for (const s of items) (byYear[s.year] = byYear[s.year] || []).push(s);
  const years = Object.keys(byYear).sort();
  if (years.length <= 1) {
    return items.slice().sort((a, b) => a.ts.localeCompare(b.ts)).slice(0, cap);
  }
  const counts = {}, alloc = {};
  for (const y of years) { counts[y] = byYear[y].length; alloc[y] = 0; }
  // Pass 1: floor per year (oldest first).
  let budget = cap;
  for (const y of years) {
    const give = Math.min(counts[y], floor, budget);
    alloc[y] = give; budget -= give;
    if (budget <= 0) break;
  }
  // Pass 2: distribute the rest proportional to remaining headroom.
  if (budget > 0) {
    const headroom = {}; let totalHr = 0;
    for (const y of years) { headroom[y] = counts[y] - alloc[y]; totalHr += headroom[y]; }
    if (totalHr > 0) {
      const ideal = {};
      for (const y of years) {
        ideal[y] = budget * headroom[y] / totalHr;
        const base = Math.min(headroom[y], Math.floor(ideal[y]));
        alloc[y] += base; budget -= base;
      }
      if (budget > 0) {
        const fr = years.filter(y => alloc[y] < counts[y])
          .sort((a, b) => (ideal[b] - Math.floor(ideal[b])) - (ideal[a] - Math.floor(ideal[a])));
        for (const y of fr) { if (budget <= 0) break; alloc[y]++; budget--; }
      }
    }
  }
  const picked = [];
  for (const y of years) {
    if (alloc[y] > 0) {
      const arr = byYear[y].slice().sort((a, b) => a.ts.localeCompare(b.ts));
      picked.push(..._scopeEvenlySpaced(arr, alloc[y]));
    }
  }
  return picked;
}

/* What the current density asks for, before the cap re-balances it. The
   selection algorithm itself is unchanged and stays under its own tests; this
   only lets the page tell the difference between "this fits" and "this was
   quietly cut down to fit". */
function _scopeRawCount(idx) {
  const dens = SCOPE_DENSITY[idx == null ? scopeDensityIdx : idx];
  if (!dens) return 0;
  // Max asks for every snapshot in scope. It used to mean "as many as the cap
  // allows, sampled", which is the one outcome this page should never produce
  // without saying so, so it is counted honestly and refused like any other.
  if (!isFinite(dens.perYear)) return _scopeInScope().length;
  const byYear = {};
  for (const s of _scopeInScope()) (byYear[s.year] = byYear[s.year] || []).push(s);
  let n = 0;
  for (const y of Object.keys(byYear)) {
    n += Math.min(byYear[y].length, dens.perYear);
  }
  return n;
}

/* The strongest density whose own promise fits under the cap. Starting on Max
   meant every large domain opened already sampled, which is the one state the
   page exists to let you avoid. */
function _bestFittingDensity() {
  for (let i = SCOPE_DENSITY.length - 1; i >= 0; i--) {
    if (_scopeRawCount(i) <= _scopeCap) return i;
  }
  return 0;
}

/* The depth a scan opens on, and the one "Fit it for me" picks: Standard when
   it fits under the ceiling, else Quick, else the strongest step of the ladder
   that fits. It used to be the strongest step that fitted, which on most
   domains was every capture (UX-18). */
function _scopeFitIdx(raw) {
  const fit = SCOPE_DEPTHS.filter(d => d.idx <= SCOPE_STANDARD && raw[d.idx] <= _scopeCap);
  return fit.length ? fit[fit.length - 1].idx : _bestFittingDensity();
}
function _applyBestDensity() {
  scopeDensityIdx = _scopeFitIdx(_scopeStats().raw);
  updateScopeEstimate();
}

/* How many pages of a selection archive.org is asked for. The server reads
   the captures of one page that are identical once, and counts the others at
   their date (services/same_content.py); `content` is the number the preflight
   gives each content, none when it cannot tell. */
function _scopeAsked(picked) {
  const seen = new Set();
  let n = 0;
  for (const s of picked) {
    if (s.content != null) { if (seen.has(s.content)) continue; seen.add(s.content); }
    n++;
  }
  return n;
}

/* The captures the scan is handed, with `asked`: how many of them it will
   ask archive.org for. */
function _scopeAssembleSelected(idx = scopeDensityIdx, inScope = _scopeInScope()) {
  const dens = SCOPE_DENSITY[idx];
  let picked;
  if (!isFinite(dens.perYear)) {
    // Max: fill the cap proportionally to each year's volume, with a floor,
    // mirroring the backend so the timeline isn't biased toward recent years.
    picked = _scopeProportionalByYear(inScope, _scopeCap, SCOPE_YEAR_FLOOR);
  } else {
    const byYear = {};
    for (const s of inScope) (byYear[s.year] = byYear[s.year] || []).push(s);
    picked = [];
    for (const y of Object.keys(byYear)) {
      const arr = byYear[y].sort((a, b) => a.ts.localeCompare(b.ts));
      picked.push(..._scopeEvenlySpaced(arr, dens.perYear));
    }
    if (picked.length > _scopeCap) {
      // Over the cap even after sampling: re-balance proportionally per year.
      picked = _scopeProportionalByYear(picked, _scopeCap, SCOPE_YEAR_FLOOR);
    }
  }
  picked = _scopeSpread(picked, inScope);
  const out = picked.map(s => ({ timestamp: s.ts, url: s.url }));
  out.asked = _scopeAsked(picked);
  return out;
}

/* The archive, a bar a year: what it holds of the parts kept, and in the
   accent what this scan will read of it. The period is chosen on the bars, as
   on the strata of a report: a click takes a year, a drag a range, the same
   years again lift the choice. */
function renderScopeTimeline() {
  updateScopeEstimate();
  if ($('scal-pop') && !$('scal-pop').hidden) scalRender();
}
function _scopeDrawYears(picked) {
  const host = $('scope-histogram'), card = $('scope-card-timeline');
  if (!host) return;
  const all = new Map(), read = new Map();
  for (const s of _scalScoped()) all.set(s.year, (all.get(s.year) || 0) + 1);
  for (const p of picked || []) { const y = Number(p.timestamp.slice(0, 4)); read.set(y, (read.get(y) || 0) + 1); }
  const rows = Years.fill([...all].map(([y, n]) => ({ y, n, part: read.get(y) || 0 })));
  if (card) card.style.display = rows.length ? '' : 'none';
  if (!rows.length) return;
  const by = new Map(rows.map(r => [r.y, r]));
  host.innerHTML = Years.html(rows, { from: scopeRangeFrom, to: scopeRangeTo, aria: t('scope.years.h'),
    say: (r) => t('scope.year.say').replace('{y}', r.y).replace('{n}', nfmt(r.n)).replace('{p}', nfmt(r.part || 0)) });
  Years.bind(host, {
    tip: (y) => { const r = by.get(y) || { n: 0 };
      return `<span class="st-tip-h">${Number(y)}</span><span>${esc(t('scope.tip.all').replace('{n}', nfmt(r.n)))}</span><span>${esc(t('scope.tip.part').replace('{n}', nfmt(r.part || 0)))}</span>`; },
    onPick: (a, b) => { if (scopeRangeFrom === a && scopeRangeTo === b) resetScopeRange(); else scopePickYears(a, b); },
  });
  const lo = rows[0].y, hi = rows[rows.length - 1].y;
  const opts = (sel) => rows.map(r => `<option value="${r.y}"${r.y === sel ? ' selected' : ''}>${r.y}</option>`).join('');
  const clamp = (y, or) => (y == null ? or : Math.min(hi, Math.max(lo, y)));
  $('scope-y0').innerHTML = opts(clamp(scopeRangeFrom, lo));
  $('scope-y1').innerHTML = opts(clamp(scopeRangeTo, hi));
  const some = scopeDayFrom != null || scopeDayTo != null;
  $('scope-all-years').hidden = !some;
  // Exact dates only: whole years are already in the two lists.
  const whole = !some || ((!scopeDayFrom || scopeDayFrom.endsWith('0101')) && (!scopeDayTo || scopeDayTo.endsWith('1231')));
  $('scope-val-period').textContent = whole ? '' : `${_fmtDay(scopeDayFrom)} → ${_fmtDay(scopeDayTo || scopeDayFrom)}`;
}

// Whole years, from the bars or the lists; the day and month ranges widen to
// match, so the filter and the calendar stay consistent.
function scopePickYears(a, b) {
  scopeRangeFrom = Math.min(a, b); scopeRangeTo = Math.max(a, b);
  scopeMonthFrom = scopeRangeFrom + '-01';
  scopeMonthTo = scopeRangeTo + '-12';
  scopeDayFrom = '' + scopeRangeFrom + '0101';
  scopeDayTo = '' + scopeRangeTo + '1231';
  renderScopeTimeline();
}
function scopePeriodFromLists() {
  const a = $('scope-y0'), y0 = Number(a.value), y1 = Number($('scope-y1').value);
  const first = Number(a.options[0].value), last = Number(a.options[a.options.length - 1].value);
  if (y0 === first && y1 === last) resetScopeRange(); else scopePickYears(y0, y1);
}

function resetScopeRange() {
  const had = document.activeElement === $('scope-all-years');
  scopeRangeFrom = null; scopeRangeTo = null;
  scopeMonthFrom = null; scopeMonthTo = null;
  scopeDayFrom = null; scopeDayTo = null;
  renderScopeTimeline();
  if (had) $('scope-y0').focus();   // the button goes with the choice it lifts
}

// --- Precise day-by-day calendar (step 3): a popup showing per-day archive
// density that lets the user pick an exact date range, bound to the scope
// selection (scopeDayFrom/scopeDayTo). ---
// Day-by-day calendar. scalAnchor/scalHover/the selection are compact
// "YYYYMMDD" day keys; the grid navigates one month at a time and tints each
// day by how many snapshots fall on it.
let scalAnchor = null, scalHover = null, scalViewY = null, scalViewM = null;

function _scalScoped() {
  // Snapshots in scope by host / path / keyword (NOT date), for density+bounds.
  const hosts = _scopeCheckedHosts();
  const kws = scopeExcludeKeywords;
  return _scopeSnaps().filter(s =>
    hosts.has(s.host) &&
    !scopeExcludedPaths.has(s.path) &&
    !kws.some(kw => s.url.toLowerCase().includes(kw)));
}

// Per-day snapshot counts (key "YYYYMMDD") + min/max day present, from scope.
function _scalDayData() {
  const counts = {};
  let minD = null, maxD = null;
  for (const s of _scalScoped()) {
    const d = s.ts.slice(0, 8);
    counts[d] = (counts[d] || 0) + 1;
    if (minD == null || d < minD) minD = d;
    if (maxD == null || d > maxD) maxD = d;
  }
  return { counts, minD, maxD };
}

function scalToggle() {
  const pop = $('scal-pop');
  if (!pop) return;
  const open = pop.hidden;
  pop.hidden = !open;
  $('scal-field').setAttribute('aria-expanded', String(open));
  if (open) {
    scalAnchor = null; scalHover = null;
    // Open on the month of the current selection, else the latest archived day.
    const dd = _scalDayData();
    const focus = scopeDayTo || scopeDayFrom || dd.maxD || (new Date().getUTCFullYear() + '0101');
    scalViewY = parseInt(focus.slice(0, 4), 10);
    scalViewM = parseInt(focus.slice(4, 6), 10) - 1;  // 0-based
    scalRender();
  }
}
function scalClose() {
  const pop = $('scal-pop');
  const inside = pop && pop.contains(document.activeElement);
  if (pop) pop.hidden = true;
  if ($('scal-field')) $('scal-field').setAttribute('aria-expanded', 'false');
  if (inside) $('scal-field')?.focus();   // not to the top of the page
}
function scalNudgeMonth(delta) {
  scalViewM += delta;
  while (scalViewM < 0) { scalViewM += 12; scalViewY--; }
  while (scalViewM > 11) { scalViewM -= 12; scalViewY++; }
  scalRender();
}

function _scalPreview() {
  // Returns [loDay, hiDay] (YYYYMMDD) currently selected or being dragged.
  if (scalAnchor && scalHover) return scalAnchor <= scalHover ? [scalAnchor, scalHover] : [scalHover, scalAnchor];
  if (scalAnchor) return [scalAnchor, scalAnchor];
  if (scopeDayFrom && scopeDayTo) return [scopeDayFrom, scopeDayTo];
  if (scopeDayFrom) return [scopeDayFrom, scopeDayFrom];
  return null;
}

function _fmtDay(d) { return d ? `${d.slice(0, 4)}-${d.slice(4, 6)}-${d.slice(6, 8)}` : '…'; }

function scalRender() {
  const pop = $('scal-pop');
  if (!pop || pop.hidden) return;
  const { counts, minD, maxD } = _scalDayData();
  let maxC = 0;
  for (const k in counts) if (counts[k] > maxC) maxC = counts[k];
  const wd = ['Mo', 'Tu', 'We', 'Th', 'Fr', 'Sa', 'Su'].map(d => `<span class="scal-wd">${t(d) || d}</span>`).join('');
  const monthNames = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
  const first = new Date(Date.UTC(scalViewY, scalViewM, 1));
  const lead = (first.getUTCDay() + 6) % 7;  // Monday-first offset
  const daysInMonth = new Date(Date.UTC(scalViewY, scalViewM + 1, 0)).getUTCDate();
  const bounds = _scalPreview();
  let cells = '';
  for (let i = 0; i < lead; i++) cells += '<span class="scal-day scal-blank"></span>';
  for (let d = 1; d <= daysInMonth; d++) {
    const key = '' + scalViewY + String(scalViewM + 1).padStart(2, '0') + String(d).padStart(2, '0');
    const c = counts[key] || 0;
    const out = (minD && key < minD) || (maxD && key > maxD);
    let cls = 'scal-day';
    if (out) cls += ' scal-out';
    if (bounds) {
      if (key === bounds[0] || key === bounds[1]) cls += ' scal-end';
      else if (key > bounds[0] && key < bounds[1]) cls += ' scal-inrange';
    }
    if (c > 0) cls += ' scal-has';
    const intensity = maxC && c ? (0.25 + 0.75 * c / maxC).toFixed(2) : 0;
    const dot = c > 0 ? `<span class="scal-dot" style="opacity:${intensity}"></span>` : '';
    cells += `<button type="button" class="${cls}" onclick="scalPick(${jsArg(key)})" onmouseenter="scalHoverDay(${jsArg(key)})"`
      + ` title="${escAttr(`${_fmtDay(key)}: ${nfmt(c)} ${t(c === 1 ? 'scope.h.page1' : 'scope.h.pages')}`)}">${d}${dot}</button>`;
  }
  const sel = (scopeDayFrom || scopeDayTo)
    ? `${_fmtDay(scopeDayFrom)} → ${_fmtDay(scopeDayTo || scopeDayFrom)}`
    : (t('all archived days') || 'all archived days');
  pop.innerHTML = `
    <div class="mrp-cal-head">
      <button type="button" class="btn btn-ghost btn-icon btn-sm" onclick="scalNudgeMonth(-1)" aria-label="${escAttr(t('Previous month'))}">${icon('chevron-left')}</button>
      <span class="mrp-cal-year">${t(monthNames[scalViewM]) || monthNames[scalViewM]} ${scalViewY}</span>
      <button type="button" class="btn btn-ghost btn-icon btn-sm" onclick="scalNudgeMonth(1)" aria-label="${escAttr(t('Next month'))}">${icon('chevron-right')}</button>
    </div>
    <div class="scal-wdrow">${wd}</div>
    <div class="scal-daygrid" onmouseleave="scalHoverDay(null)">${cells}</div>
    <p class="scal-legend">${esc(sel)}</p>
    <div class="mrp-manual">
      <button type="button" class="btn btn-ghost" onclick="scalResetRange()">${esc(t('scope.years.all'))}</button>
      <button type="button" class="btn scal-done" onclick="scalClose()">${esc(t('Done'))}</button>
    </div>`;
}

function scalHoverDay(key) {
  if (scalAnchor && key) { scalHover = key; scalRender(); }
  else if (key == null && scalAnchor) { scalHover = null; scalRender(); }
}

function scalPick(key) {
  if (!scalAnchor) {
    scalAnchor = key; scalHover = key;
  } else {
    const lo = key < scalAnchor ? key : scalAnchor;
    const hi = key < scalAnchor ? scalAnchor : key;
    scopeDayFrom = lo; scopeDayTo = hi;
    scalAnchor = null; scalHover = null;
    // Keep month + year (histogram) in sync with the day-precise selection.
    scopeMonthFrom = lo.slice(0, 4) + '-' + lo.slice(4, 6);
    scopeMonthTo = hi.slice(0, 4) + '-' + hi.slice(4, 6);
    scopeRangeFrom = parseInt(lo.slice(0, 4), 10);
    scopeRangeTo = parseInt(hi.slice(0, 4), 10);
    renderScopeTimeline();
  }
  scalRender();
}

function scalResetRange() {
  scopeDayFrom = null; scopeDayTo = null;
  scopeMonthFrom = null; scopeMonthTo = null;
  scopeRangeFrom = null; scopeRangeTo = null;
  scalAnchor = null; scalHover = null;
  renderScopeTimeline();
  scalRender();
}

// One of the three depths, picked on its line.
function scopePickDepth(idx) {
  scopeDensityIdx = idx;
  updateScopeEstimate();
}

/* One pass over the selection for what the page measures at once: the count
   each step of the ladder asks for (what _scopeRawCount gives, one step at a
   time), the pages each depth has archive.org send, and the years the
   selection spans. */
function _scopeStats() {
  const inScope = _scopeInScope();
  const byYear = {};
  for (const s of inScope) byYear[s.year] = (byYear[s.year] || 0) + 1;
  const counts = Object.values(byYear);
  const raw = SCOPE_DENSITY.map(d => isFinite(d.perYear)
    ? counts.reduce((a, c) => a + Math.min(c, d.perYear), 0) : inScope.length);
  const asked = {};
  for (const d of SCOPE_DEPTHS) asked[d.idx] = _scopeAssembleSelected(d.idx, inScope).asked;
  const years = Object.keys(byYear).map(Number);
  return { raw, asked, y0: years.length ? Math.min(...years) : null, y1: years.length ? Math.max(...years) : null };
}

/* A duration as a range, not a figure: archive.org's speed swings through the
   day, and a "~2 min" that turned into twenty was a promise broken in the
   first scan. One request a page, at the rate this instance keeps to at the
   moment (75 a minute unless archive.org slowed it down), plus the fixed cost
   of the index and the extraction. */
function _scopeEta(n) {
  const rate = Number((_lastArc || {}).rate_per_minute) || 75;
  const secs = Math.round(n * 60 / rate + 15);
  const lo = Math.max(1, Math.round(secs / 60)), hi = Math.max(lo + 2, Math.round(secs * 2.5 / 60));
  if (hi < 60) return t('est.range').replace('{a}', lo).replace('{b}', hi);
  const hm = (m) => m < 60 ? t('rp.ago.min').replace('{n}', m)
    : t('est.h').replace('{h}', Math.floor(m / 60)).replace('{m}', String(m % 60).padStart(2, '0'));
  return t('est.span').replace('{a}', hm(lo)).replace('{b}', hm(hi));
}

function _scopeDepthName(idx) {
  const d = SCOPE_DEPTHS.find(x => x.idx === idx);
  return d ? t('scope.depth.' + d.key) : t(SCOPE_DENSITY[idx].label);
}

/* The three depths, a line each, measured on the current selection. Built
   once, then updated in place, so a radio that has the focus keeps it while
   the counts change around it. A depth over the ceiling cannot be picked, and
   says why. */
function _renderScopeDepths(st) {
  const host = $('scope-depth-rows');
  if (!host) return;
  if (host.children.length !== SCOPE_DEPTHS.length) {
    host.innerHTML = SCOPE_DEPTHS.map(d => `<tr class="depth-row" onclick="scopeDepthRow(event, ${Number(d.idx)})">`
      + `<td class="d-name"><label><input type="radio" name="scope-depth" value="${d.idx}" aria-describedby="depth-d-${d.key}" onchange="scopePickDepth(${Number(d.idx)})">`
      + `<span>${esc(t('scope.depth.' + d.key))}</span></label>${d.idx === SCOPE_STANDARD ? ` <span class="d-reco">${esc(t('scope.depth.reco'))}</span>` : ''}</td>`
      + `<td class="d-pages t-num" data-u="${escAttr(t('ms.pages'))}"></td><td class="d-time"></td>`
      + `<td class="d-desc" id="depth-d-${d.key}">${esc(t('scope.depth.' + d.key + '_d'))}</td></tr>`).join('');
  }
  SCOPE_DEPTHS.forEach((d, i) => {
    const row = host.children[i];
    let n = st.raw[d.idx];
    const over = n > _scopeCap;
    if (!over) n = st.asked[d.idx];
    const inp = row.querySelector('input');
    inp.checked = scopeDensityIdx === d.idx;
    inp.disabled = over && !inp.checked;
    row.classList.toggle('is-over', over);
    row.classList.toggle('is-on', inp.checked);
    row.querySelector('.d-pages').textContent = nfmt(n);
    row.querySelector('.d-time').textContent = over
      ? t('scope.depth.over').replace('{cap}', nfmt(_scopeCap)) : _scopeEta(n);
  });
}
// The whole line picks its depth, not only the box and the name.
function scopeDepthRow(ev, idx) {
  if (ev.target.closest('label, input')) return;
  const inp = ev.currentTarget.querySelector('input');
  if (!inp || inp.disabled) return;
  inp.checked = true;
  inp.focus({ preventScroll: true });
  scopePickDepth(idx);
}

// What is left out, on its line of the settings.
function _scopeWhat() {
  const left = [];
  if (scopeExcludedPaths.size) {
    left.push(t(scopeExcludedPaths.size === 1 ? 'scope.left.path1' : 'scope.left.paths').replace('{n}', nfmt(scopeExcludedPaths.size)));
  }
  if (scopeExcludeKeywords.length) left.push(t('scope.left.words').replace('{w}', () => scopeExcludeKeywords.join(', ')));
  const lv = $('scope-val-paths');
  if (lv) lv.textContent = left.length ? left.join(', ') : t('scope.none');
}

/* "Open every line" folds and unfolds the lines of settings at once (the
   categories keep their own fold). Someone who opened them once finds them
   open next time. */
function _scopeSets() { return Array.from(document.querySelectorAll('#scope-custom details.set')); }
function _scopeCustomOpen() { return _scopeSets().some(d => d.open && d.style.display !== 'none'); }
function _scopeSyncToggle() {
  const tg = $('scope-custom-toggle');
  if (!tg) return;
  const open = _scopeCustomOpen();
  tg.setAttribute('aria-expanded', String(open));
  tg.textContent = open ? t('scope.fold') : t('scope.customise');
}
function setScopeCustom(open, remember) {
  if (!$('scope-custom')) return;
  _scopeSets().forEach(d => { d.open = !!open; });
  _scopeSyncToggle();
  _scopeLaunchLabel();
  if (remember) { try { localStorage.setItem('wt_scope_custom', open ? '1' : '0'); } catch (_) {} }
}
function toggleScopeCustom() { setScopeCustom(!_scopeCustomOpen(), true); }
function _scopeLaunchLabel() {
  // One name for one button: the depth and every setting are written beside it.
  const b = $('scope-launch-btn');
  if (b) b.textContent = t('Launch scan');
}
// A language switch redraws what the page wrote itself. No choice is lost:
// every list is drawn from the state.
function _scopeRelabel() {
  const c = $('scope-depth-rows'); if (c) c.innerHTML = '';
  if (scopeFallback) _scopeFallbackText();
  else if (_scopeHeadArgs) _scopeHead(_scopeHeadArgs[0], _scopeHeadArgs[1]);
  renderScopeSubList();
  renderScopePaths();
  renderScopePresets();
  renderScopeTimeline();
  _scopeSyncToggle();
  _scopeLaunchLabel();
  if (!$('scope-prev')?.hidden) _scopePreviousShow();
}
function _scopeCustomPref() { try { return localStorage.getItem('wt_scope_custom') === '1'; } catch (_) { return false; } }

function updateScopeEstimate() {
  const el = $('scope-estimate');
  if (!el) return;
  _scopeWhat();
  // On a phone, under the depths it speaks of: the bar keeps to one line.
  const thin = $('scope-thin');
  if (thin) thin.hidden = true;
  if (scopeFallback) { SiteFiles.sync(null); return; }
  const b = $('scope-launch-btn'), note = $('scope-cap-note');
  const block = (on) => { if (b) { b.disabled = on; b.classList.toggle('is-blocked', on); } };
  const noNote = () => { if (note) { note.hidden = true; note.innerHTML = ''; } };
  if (scopeSource !== 'wayback') {
    SiteFiles.sync(null);
    const nothing = _scopeCatState && _scopeCatState.set.size === 0 ? t('scope.need_cat') : '';
    el.innerHTML = nothing ? `<p class="sum-line is-warn">${esc(nothing)}</p>` : _scopeOtherSummary();
    block(!!nothing);
    noNote();
    return;
  }
  const st = _scopeStats();
  _renderScopeDepths(st);
  const picked = _scopeAssembleSelected(), n = picked.asked, same = picked.length - n;
  _scopeDrawYears(picked);
  const nothing = _scopeNothingTicked();
  // How many of them are files, once the server has counted.
  SiteFiles.sync(nothing || st.raw[scopeDensityIdx] > _scopeCap ? null : picked);
  if (nothing) {
    // Said where the count would be, next to the button it disables.
    el.innerHTML = `<p class="sum-line is-warn">${esc(nothing)}</p>`;
    block(true);
    if (!_scopeCustomOpen()) setScopeCustom(true, false);   // the boxes to tick are in the lines
    noNote();
    return;
  }
  // When it starts: after the scans ahead of it, after the one running when
  // there is a single slot (UX-27), after a pause archive.org asked for.
  const svc = _lastSvc || {};
  const waiting = Math.max(0, parseInt(svc.waiting, 10) || 0);
  const busy = !waiting && Number(svc.max_active) > 0 && Number(svc.active) >= Number(svc.max_active);
  const paused = !!(_lastArc && _lastArc.state === 'paused');
  const queueTxt = waiting ? t(waiting === 1 ? 'est.queue1' : 'est.queue').replace('{n}', waiting)
    : (paused ? t('scope.paused') : (busy ? t('scope.busy') : (_lastSvc ? t('scope.now') : '')));
  // Three states, not two. A finite density is a promise ("~24 a year"); if it
  // cannot be kept the page says so and refuses, instead of quietly cutting the
  // selection down and calling it a scan. Max is the one level that asks to be
  // sampled to the cap, so it is never refused.
  const raw = st.raw[scopeDensityIdx];
  const over = raw > _scopeCap;
  // On a phone it is read under the depths: the bar keeps to one line there.
  const sameTxt = same ? t(same === 1 ? 'scope.same1' : 'scope.same').replace('{n}', nfmt(same)) : '';
  if ($('scope-same')) { $('scope-same').textContent = sameTxt; $('scope-same').hidden = !same || over; }
  if (thin) thin.hidden = over || n >= 25;
  el.innerHTML = over
    ? `<p class="sum-line is-warn"><span class="scope-est-n">${esc(t('scope.sum.over').replace('{n}', nfmt(raw)))}</span></p>`
    : `<p class="sum-line"><span class="scope-est-n">${esc(t(n === 1 ? 'scope.sum.read1' : 'scope.sum.read').replace('{n}', nfmt(n)))}</span>, <span class="scope-est-t">${esc(_scopeEta(n))}</span>.`
      + (queueTxt ? ` <span class="sum-queue">${esc(queueTxt)}</span>` : '') + `</p>`
      + (svc.page_cache ? `<p class="sum-same">${esc(t('scope.kept'))}</p>` : '')
      + (same ? `<p class="sum-same">${esc(sameTxt)}</p>` : '')
      // One line under the count, only when there is something to say (UX-28).
      + (n < 25 ? `<p class="sum-warn">${esc(t('scope.thin'))}</p>` : '');
  // The launch button is the honest place to refuse: greyed out, with the two
  // levers named and one of them a single click away.
  block(over);
  // Over the ceiling, a lighter depth is the first way out, on its line. When
  // even the lightest is over, the way out is in the settings: open them.
  if (over && st.raw[SCOPE_DEPTHS[0].idx] > _scopeCap && !_scopeCustomOpen()) setScopeCustom(true, false);
  if (!note) return;
  const repo = '<a href="https://github.com/thomashousset/WayTrace" target="_blank" rel="noopener noreferrer">github.com/thomashousset/WayTrace</a>';
  const best = _scopeDepthName(_scopeFitIdx(st.raw));
  const fitBtn = ` <button type="button" class="btn btn-sm scope-fit-btn" onclick="_applyBestDensity()">${esc(t('Choose a depth that fits'))}</button>`;
  // Somebody running their own instance was told to "run WayTrace locally".
  // They are told what their instance does and where to change it instead.
  const own = !!_lastSvc && (_lastSvc.hosted === false || !!_lastSvc.config_panel);
  // The operator's ceiling is what binds, or the size of one scan request.
  const ownTail = (_scopeCeiling != null && _scopeCeiling > 0 && _scopeCeiling <= _scopeCap)
    ? (_lastSvc && _lastSvc.config_panel ? ` <a href="#/config">${esc(t('cap.self_settings'))}</a>` : '')
    : ' ' + esc(t('cap.self_api'));
  const near = !over && raw > _scopeCap * 0.7;
  let said = '';
  if (own) {
    said = over
      ? esc(t('cap.self_over').replace('{raw}', nfmt(raw)).replace('{cap}', nfmt(_scopeCap)).replace('{d}', best)) + ownTail + fitBtn
      : (near ? esc(t('cap.self_near').replace('{cap}', nfmt(_scopeCap))) + ownTail : '');
  } else if (over) {
    said = (LANG === 'fr'
      ? `Cette sélection demande ${nfmt(raw)} pages, au-dessus des ${nfmt(_scopeCap)} qu'un scan peut lire ici. Choisissez une profondeur plus légère, resserrez la période ou décochez des sous-domaines. ${esc(best)} passe. Pour lire davantage, lancez WayTrace sur votre machine, où vous réglez ce plafond : ${repo}.`
      : `This selection asks for ${nfmt(raw)} pages, above the ${nfmt(_scopeCap)} a scan may read here. Pick a lighter depth, narrow the period, or untick subdomains. ${esc(best)} fits. To read more, run WayTrace on your own machine, where you set that ceiling: ${repo}.`)
      + fitBtn;
  } else if (near) {
    said = LANG === 'fr'
      ? `Un scan lit ici jusqu'à ${nfmt(_scopeCap)} pages. Pour lire davantage, lancez WayTrace sur votre machine, où vous réglez ce plafond : ${repo}.`
      : `A scan reads up to ${nfmt(_scopeCap)} pages here. To read more, run WayTrace on your own machine, where you set that ceiling: ${repo}.`;
  }
  note.innerHTML = said;
  note.hidden = !said;
  note.classList.toggle('is-capped', over);
}

async function launchScopedScan() {
  // Belt and braces: the button is disabled while the selection overflows, but
  // a stale click or a keyboard activation must not slip a sampled scan through.
  if (!scopeFallback && scopeSource === 'wayback' && _scopeRawCount() > _scopeCap) {
    showToast(t('too many for one scan'));
    updateScopeEstimate();
    return;
  }
  { const nothing = _scopeNothingTicked();
    if (nothing) { showToast(nothing); updateScopeEstimate(); return; } }
  $('scope-launch-btn').disabled = true;
  resetSessionState();
  try {
    // Assemble the explicit snapshot list from the picker. In fallback mode
    // (no preflight data) it is empty and the backend crawls on its own.
    // Another archive than the Wayback Machine: the server picks the
    // captures of each one, and a list of them would be refused.
    const other = scopeSource !== 'wayback' && _ccOn();
    const selected = (scopeFallback || other) ? [] : _scopeAssembleSelected();
    const body = { domain: scopeDomain };
    // "Scan more" (or an explicit re-scan) bypasses the already-scanned guardrail.
    // Kept until an answer is read: the relaunch after an archive.org pause
    // went without it, and opened the old report.
    if (_forceRescan && _forceRescan === scopeDomain) body.force = true;
    if (selected.length > 0) {
      body.selected_snapshots = selected;
    } else {
      // Fallback crawl (no preflight data): hand the blacklist + month range to
      // the backend filter so the user's choices still apply server-side.
      const cfg = {};
      if (scopeExcludeKeywords.length) cfg.exclude_keywords = scopeExcludeKeywords;
      if (scopeMonthFrom) cfg.date_from = scopeMonthFrom;
      if (scopeMonthTo) cfg.date_to = scopeMonthTo;
      if (other) cfg.source = scopeSource;
      if (Object.keys(cfg).length) body.config = cfg;
    }

    // Per-scan category override (null when it still matches the instance
    // default). Categories live on the ScanConfig, and JobCreate forbids extra
    // top-level keys, so it MUST go under body.config, not at the top level.
    const cats = _scopeSelectedCategories();
    if (cats) { body.config = body.config || {}; body.config.categories = cats; }
    SiteFiles.into(body);

    let resp = await fetch(API + '/api/scan', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(body),
    });
    if (resp.status === 429) {
      const d = await resp.json().catch(() => ({}));
      if (d.detail?.error === 'per_user_limit') {
        showToast(t('You already have a scan in flight. Find it in My scans.'));
        location.hash = '#/history';
        return;
      }
      throw new Error(_apiErrorText(d.detail));
    }
    if (resp.status === 503) {
      const d = await resp.json().catch(() => ({}));
      // Every slot is taken, or archive.org is paused for a look at the
      // domain asked for before the launch, or for the launch itself where
      // _PAUSED_SCANS_WAIT_IN_QUEUE (routers/scan.py) is off; by default a
      // scan asked for during a pause waits in the queue instead. Wait,
      // visibly, and launch on our own when it ends, as long as they stay
      // on this page.
      if (d.detail && (d.detail.error === 'archive_paused' || d.detail.error === 'service_full')) {
        const wait = Math.max(15, Math.min(1800, Number(d.detail.retry_after || d.detail.eta_seconds) || 60));
        scopeWaitStart(wait, d.detail.error);
        return;
      }
      throw new Error(_apiErrorText(d.detail));
    }
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({}));
      throw new Error(_apiErrorText(err.detail, t('Scan failed')));
    }
    const data = await resp.json();
    _forceRescan = '';
    // Guardrail: the server returned an existing scan for this domain instead
    // of re-scanning it. Tell the user why they landed on results.
    if (data.reused && data.live) {
      showToast(t('This domain is being scanned right now. Attaching you to the live scan.'));
    } else if (data.reused && data.older_reading) {
      // Read by an earlier version: what was fixed since is still in it.
      showToast(t('scan.older_reading'));
    } else if (data.reused) {
      showToast(t(data.retention_days > 0 ? 'Already scanned recently. Scans are kept {n} days, so the results open instantly. Use Scan again for a fresh scan.'
        : 'Already scanned: this is the report kept. Use Scan again for a fresh scan.').replace('{n}', data.retention_days));
    }
    location.hash = '#/s/' + encodeURIComponent(data.url_id);
  } catch (e) {
    showError('error-scope', _netErrorText(e));
  } finally {
    // Guarantee the button is usable again on every exit path (success
    // navigates away, errors stay on the scope view for a retry), but for a
    // pause being waited out: the countdown launches by itself.
    $('scope-launch-btn').disabled = _scopeWait !== null;
  }
}

/* Waiting out an archive.org pause on the scope page: a countdown, then the
   same launch again. The domain and every choice made on the page are still
   in place, so the relaunch sends exactly what the person asked for. Leaving
   the page or pressing Cancel stops it. */
let _scopeWait = null;
function scopeWaitStart(seconds, why) {
  scopeWaitStop();
  const el = $('scope-wait');
  if (!el) return;
  const until = Date.now() + seconds * 1000;
  const domain = scopeDomain;
  const tick = () => {
    if (!document.getElementById('view-scope')?.classList.contains('active') || scopeDomain !== domain) {
      scopeWaitStop(); return;
    }
    const left = Math.max(0, Math.round((until - Date.now()) / 1000));
    const mm = Math.floor(left / 60), ss = String(left % 60).padStart(2, '0');
    el.querySelector('.scope-wait-t').textContent = mm + ':' + ss;
    el.querySelector('.scope-wait-bar i').style.width = (100 - (left / seconds) * 100).toFixed(1) + '%';
    if (left <= 0) { scopeWaitStop(); launchScopedScan(); }
  };
  el.querySelector('.scope-wait-h').textContent = t(why === 'service_full' ? 'wait.full_h' : 'wait.paused_h');
  el.hidden = false;
  $('scope-launch-btn').disabled = true;
  _scopeWait = setInterval(tick, 1000);
  tick();
}
function scopeWaitStop() {
  if (_scopeWait) { clearInterval(_scopeWait); _scopeWait = null; }
  const el = $('scope-wait');
  if (el) el.hidden = true;
  const b = $('scope-launch-btn');
  if (b) b.disabled = false;
}

// Hard reset of every cross-scan piece of state. Called when the user
// launches a new scan so the next progress page / results page starts
// from a clean slate. Without this, polling timers + cached findings
// from the previous domain leak into the new run.
function resetSessionState() {
  allFindings = [];
  filteredFindings = [];
  activeCategory = null;
  findingsPage = 0;
}

/* ===== RESULTS ===== */

// Re-poll handle for the "analysis pending" state. When the user lands on
// #/results/{id} between collection-done and analyze-done, the findings
// endpoint returns []. We re-fetch every 3s and re-render once findings
// appear, so the user never sees a permanently-empty results page.



/* ---- What the header says about the scan itself ---- */
// "2004-03" as a reader says it: "mars 2004", "March 2004".
function _monthName(ym) {
  const mi = _r2Month(ym);
  if (mi == null) return String(ym || '');
  return new Date(Date.UTC(Math.floor(mi / 12), mi % 12, 1)).toLocaleDateString(LANG === 'fr' ? 'fr-FR' : 'en-GB', { month: 'long', year: 'numeric', timeZone: 'UTC' });
}
function _r2Day(iso) {
  if (!iso) return '';
  const d = new Date(/Z$|[+-]\d\d:?\d\d$/.test(iso) ? iso : iso + 'Z');
  if (isNaN(d)) return '';
  return d.toLocaleDateString(LANG === 'fr' ? 'fr-FR' : 'en-GB', { day: 'numeric', month: 'short', year: 'numeric' });
}
function _r2Ago(sec) {
  const s = Math.max(0, Number(sec) || 0);
  if (s < 3600) return t('rp.ago.min').replace('{n}', Math.max(1, Math.round(s / 60)));
  if (s < 86400) return t('rp.ago.h').replace('{n}', Math.round(s / 3600));
  return t('rp.ago.d').replace('{n}', Math.round(s / 86400));
}
function _r2Dur(sec) {
  const s = Math.round(Number(sec) || 0);
  if (s < 60) return t('rp.dur.s').replace('{n}', s);
  if (s < 3600) return t('rp.dur.m').replace('{m}', Math.floor(s / 60)).replace('{s}', s % 60);
  return t('rp.dur.h').replace('{h}', Math.floor(s / 3600)).replace('{m}', Math.floor((s % 3600) / 60));
}
// What the extraction had to cut, in one quiet line (meta.extraction): pages
// that arrived or were read only in part, pages stopped before every
// category, values left out by the per-page ceiling. Nothing is wrong with
// the report; a reader only needs to know that a value last seen on such a
// page is not proof that it was taken down.
function _r2CutNote(m) {
  const x = (m && m.extraction) || {};
  const parts = [];
  const add = (v, key) => { if (v) parts.push(_plural(t(key).replace('{n}', nfmt(v)))); };
  add(m.pages_truncated, 'rp.cut.download');
  add(x.pages_truncated, 'rp.cut.truncated');
  add(x.pages_partial, 'rp.cut.partial');
  const sum = (o) => Object.values(o || {}).reduce((a, b) => a + (Number(b) || 0), 0);
  add(sum(x.dropped_values), 'rp.cut.dropped');
  return parts.length ? `<div class="rm-explain rm-cut">${esc(t('rp.cut.lead'))} ${esc(parts.join(', '))}. ${esc(t('rp.cut.note'))}</div>` : '';
}
// What a finding shows less of than there was: nothing found is missing.
function _r2ShortNote(m) {
  const x = (m && m.extraction) || {}, parts = [];
  const sum = (o) => Object.values(o || {}).reduce((a, b) => a + (Number(b) || 0), 0);
  for (const [v, key] of [[sum(x.shortened), 'rp.cut.shortened'], [sum(x.variants_left_out), 'rp.cut.variants'], [x.favicons_not_hashed, 'rp.cut.icons']]) {
    if (v) parts.push(t(key).replace('{n}', nfmt(v)));
  }
  return parts.length ? esc(_plural(parts.join(', '))) + '.' : '';
}
// The capture index came from the cache because archive.org did not answer
// (meta.index_stale): the report then lacks what was archived since.
function _r2StaleNote(m) {
  if (!m || !m.index_stale) return '';
  const age = m.index_age_seconds;
  return `<div class="rm-explain rm-stale">${esc(age ? t('rp.stale').replace('{a}', _r2Ago(age)) : t('rp.stale_noage'))}</div>`;
}
// The categories of a report and how many findings each has, from its header.
function _r2SummaryCats(info) {
  return new Map(Object.entries(info.findings_summary || {}).map(([c, k]) => [c, { length: k }]));
}
/* The facts of the header that come second: how many addresses, how many
   categories, when, until when. A phone keeps in view what the report stands
   on, the pages read and the years they cover, and leaves these to the scan
   details (styles.css). */
function _r2SecondFacts(info, paths) {
  const day = _r2Day(info.scannedAt);
  const cats = Object.keys(info.findings_summary || {}).length;
  // The categories of THIS report: the header is drawn before renderReport2
  // replaces _r2, which then still held the previous report (66 of 68 after
  // a report without personal data, or too many the other way round).
  const scope = _r2ScopeCats(_r2SummaryCats(info), info);
  return (paths !== null ? `<span class="rm-2">${esc(nfmt(paths))} ${esc(t(paths === 1 ? 'distinct address' : 'distinct addresses'))}</span>` : '')
    + `<span class="rm-2">${esc(_plural(t('rp.cats_of').replace('{c}', nfmt(cats)).replace('{t}', nfmt(scope.length))))}</span>`
    + (day ? `<span class="rm-2">${esc(t('rp.scanned').replace('{d}', day))}</span>` : '')
    + (info.kept || '');
}
// Folded: what the scan cost archive.org (meta.archive) and where its time
// went (meta.timings). Of use to whoever runs the instance, after a slow scan
// or a block, and to nobody reading the findings.
// `fold` is what the header says beside it on a wide screen and leaves to
// these details on a phone.
// `left`, the categories a limited scan did not look for; `short`, what the
// findings show less of than there was (_r2ShortNote).
function _r2ScanDetails(m, explain, fold, left, short) {
  const a = (m && m.archive) || {}, tm = (m && m.timings) || {};
  const rows = [];
  const req = a.requests || {};
  const total = Object.values(req).reduce((k, v) => k + (Number(v) || 0), 0);
  if (total) rows.push([t('rp.d.requests'), nfmt(total)
    + (Object.keys(req).length > 1 ? ' (' + Object.entries(req).map(([k, v]) => k + ' ' + nfmt(v)).join(', ') + ')' : '')]);
  if (m.connections_opened != null) rows.push([t('rp.d.connections'), nfmt(m.connections_opened)]);
  if (m.pages_from_cache != null) rows.push([t('rp.d.kept'), nfmt(m.pages_from_cache)]);
  if (SiteFiles.row(m)) rows.push(SiteFiles.row(m));
  if (a.rate_avg_per_minute) rows.push([t('rp.d.rate'), t('rp.d.per_min').replace('{n}', a.rate_avg_per_minute)]);
  const inc = Object.entries(a.incidents || {});
  if (inc.length) rows.push([t('rp.d.incidents'), inc.map(([k, v]) => k + ' ' + nfmt(v)).join(', ')]);
  // The requests and incidents above are the scan's own; a cut of the rate
  // and a pause hold every request of the server, whoever's answer asked.
  if (a.refusals) rows.push([t('rp.d.refusals_server'), nfmt(a.refusals)]);
  if (a.pauses) rows.push([t('rp.d.pauses_server'), t('rp.d.pauses_v').replace('{n}', nfmt(a.pauses)).replace('{s}', _r2Dur(a.paused_seconds))]);
  for (const [k, label] of [['queued_seconds', 'rp.d.queued'], ['index_seconds', 'rp.d.index'],
    ['download_seconds', 'rp.d.download'], ['extraction_seconds', 'rp.d.extraction'],
    ['finalize_seconds', 'rp.d.finalize'], ['search_index_seconds', 'rp.d.search']]) {
    if (Math.round(tm[k]) > 0) rows.push([t(label), _r2Dur(tm[k])]);   // a step under half a second says nothing
  }
  if (m.scan_duration_seconds != null) rows.push([t('rp.d.total'), _r2Dur(m.scan_duration_seconds)]);
  if (m.pages_indexed != null) rows.push([t('rp.d.indexed'), nfmt(m.pages_indexed) + (m.search_partial ? ' ' + t('rp.d.indexed_partial') : '')]);
  if (ScanArchive.sum(m)) rows.push([t('arc.n.sum'), ScanArchive.sum(m)]);
  // Common Crawl, kept apart from the archive.org figures above.
  rows.push(..._r2CcDetails(m));
  const failed = _r2SourcesFailed(m);
  return `<details class="r2-scandetails"><summary>${esc(t('rp.details'))}</summary>`
    + (fold ? `<div class="rm-fold">${fold}</div>` : '')
    + `<div class="rm-explain">${explain}</div>`
    + (short ? `<p class="rm-explain">${short}</p>` : '')
    + (failed ? `<p class="rm-explain">${esc(failed)}</p>` : '')
    + (left && left.length ? `<p class="rm-explain">${esc(t('ce.un.cats').replace('{c}', () => left.map(catLabel).join(', ')))}</p>` : '')
    + (m.commoncrawl && m.commoncrawl.searchable === false ? `<p class="rm-explain">${esc(t('cc.search'))}</p>` : '')
    + (rows.length ? `<dl class="r2-facts">${rows.map(([k, v]) => `<div><dt>${esc(k)}</dt><dd>${esc(v)}</dd></div>`).join('')}</dl>` : '')
    + `</details>`;
}

// A scan that did not read its whole selection: cut by its time limit, or
// stopped by archive.org refusing its requests or cutting the connection.
// The pages it never asked for count among those attempted, so `truncated`
// alone called it complete.
function _scanPartial(m) { return !!(m && (m.truncated || m.pages_blocked || m.pages_abandoned)); }
// The pages of the selection left unread because of archive.org, in view:
// one quiet line each, the report then lacks what they held.
function _r2UnreadNote(m) {
  const all = Number(m.snapshots_analyzed) || 0;
  return [['pages_blocked', 'rp.unread.blocked'], ['pages_abandoned', 'rp.unread.cut']].map(([k, key]) => {
    const v = Number(m[k]) || 0;
    return v ? `<div class="rm-explain rm-unread">${esc(t(v === 1 ? key + '1' : key).replace('{n}', nfmt(v)).replace('{m}', nfmt(Math.max(all, v))))}</div>` : '';
  }).join('');
}
// The capture index of this domain was read only in part (meta.index_partial).
function _r2IndexNote(m) {
  return m && m.index_partial ? `<div class="rm-explain rm-stale">${esc(t('rp.index_partial'))}</div>` : '';
}

let _r2HeaderJob = null;       // the header is drawn before _r2 holds the report
function renderResultsHeader(info) {
  $('res-domain').textContent = info.name;
  const st = $('res-status');
  if (st) {
    const part = _scanPartial(info.scanMeta);
    // A finished scan is the normal case and says nothing; a partial one does.
    st.className = 'results-domain-tag';
    st.textContent = part ? t('rp.partial') : '';
  }
  // Same name as the row that was clicked, so the browser matches the two and
  // moves one into the other rather than crossfading them.
  if (_motionOk()) $('res-domain').style.viewTransitionName = 'wt-domain';
  const el = $('res-meta');
  const m = info.scanMeta;
  const n = (v) => Number(v || 0).toLocaleString(LANG === 'fr' ? 'fr-FR' : 'en-US');
  if (m && (m.snapshots_analyzed || m.pages_scraped || info.total_findings)) {
    const found = m.total_snapshots_found, ana = m.snapshots_analyzed,
          failed = m.pages_failed || 0, dedup = m.pages_deduped || 0,
          fnd = info.total_findings || 0;
    // A written 0 is a fact, the no-HTML-snapshots path records exactly that.
    // A missing key is not zero, and Number(v || 0) turned one into the other:
    // a scan whose meta carried no page count announced "0 pages were
    // retrieved and analysed" under a headline saying thousands of snapshots
    // were analysed, with the findings from those pages listed below it.
    const scr = (m.pages_scraped != null) ? m.pages_scraped
              : (ana != null ? ana : null);
    // Pages archive.org refused (IP block) are NOT archive gaps - separate them
    // so the sentence stays honest and a block gets its own clear warning.
    const blocked = m.pages_blocked || 0;
    // Pages the scan stopped asking for because archive.org cut the
    // connection on nearly every request: not archive gaps either.
    const abandoned = m.pages_abandoned || 0;
    // Of the rest, only those archive.org answered it does not have
    // (meta.pages_missing) are archive gaps. An error, a timeout or an
    // unreadable answer says nothing of the archive: that capture may well
    // open in the Wayback Machine. A report without the field has none.
    const gaps = Math.max(0, Math.min(Number(m.pages_missing) || 0, failed - blocked - abandoned));
    const unfetched = Math.max(0, failed - blocked - abandoned - gaps);
    const range = (m.date_first_seen && m.date_last_seen)
      ? `${m.date_first_seen} → ${m.date_last_seen}` : '';
    // Calm, non-redundant sentence: the headline counts already live in the
    // stat row above. "Not available from the archive" is said of a capture
    // archive.org can no longer serve, a failed download is said as such.
    const explain = (LANG === 'fr')
      ? `Sur ${found ? `<b>${n(found)}</b> capture${found > 1 ? 's' : ''} archivée${found > 1 ? 's' : ''}` : 'les captures archivées'}, `
        + (scr == null ? 'les pages ont été récupérées et analysées'
                       : `<b>${n(scr)}</b> page${scr > 1 ? 's' : ''} ${scr > 1 ? 'ont' : 'a'} été récupérée${scr > 1 ? 's' : ''} et analysée${scr > 1 ? 's' : ''}`)
        + (gaps ? `, <b>${n(gaps)}</b> n'${gaps > 1 ? 'étaient plus disponibles' : 'était plus disponible'} côté archive (lacune${gaps > 1 ? 's' : ''} d'archive)` : '')
        + (unfetched ? `, <b>${n(unfetched)}</b> page${unfetched > 1 ? 's' : ''} n'${unfetched > 1 ? 'ont' : 'a'} pas pu être téléchargée${unfetched > 1 ? 's' : ''} (erreur ou délai)` : '')
        + (dedup ? `, <b>${n(dedup)}</b> doublon${dedup > 1 ? 's' : ''} ignoré${dedup > 1 ? 's' : ''}` : '')
        + (blocked ? `, <b>${n(blocked)}</b> page${blocked > 1 ? 's' : ''} non récupérée${blocked > 1 ? 's' : ''} (archive.org limitait le débit)` : '')
        + (abandoned ? `, <b>${n(abandoned)}</b> page${abandoned > 1 ? 's' : ''} abandonnée${abandoned > 1 ? 's' : ''} (archive.org coupait la connexion)` : '')
        + `${range ? `, couvrant ${esc(range)}` : ''}.`
      : `Of ${found ? `<b>${n(found)}</b> archived snapshot${found > 1 ? 's' : ''}` : 'the archived snapshots'}, `
        + (scr == null ? 'the pages were retrieved and analysed'
                       : `<b>${n(scr)}</b> page${scr > 1 ? 's' : ''} ${scr > 1 ? 'were' : 'was'} retrieved and analysed`)
        + (gaps ? `, <b>${n(gaps)}</b> ${gaps > 1 ? 'were' : 'was'} no longer available from the archive (archive gap${gaps > 1 ? 's' : ''})` : '')
        + (unfetched ? `, <b>${n(unfetched)}</b> page${unfetched > 1 ? 's' : ''} could not be downloaded (error or timeout)` : '')
        + (dedup ? `, <b>${n(dedup)}</b> duplicate${dedup > 1 ? 's' : ''} skipped` : '')
        + (blocked ? `, <b>${n(blocked)}</b> page${blocked > 1 ? 's' : ''} archive.org rate-limited this run` : '')
        + (abandoned ? `, <b>${n(abandoned)}</b> page${abandoned > 1 ? 's' : ''} skipped (archive.org kept dropping the connection)` : '')
        + `${range ? `, spanning ${esc(range)}` : ''}.`;
    /* Coverage. "snapshots analysed" was the SELECTED count, so a run that hit
       the download budget read as complete while covering a fraction of its own
       selection. Show the ratio instead, and say so in one calm line when the
       selection was not exhausted. A partial scan is a normal outcome on a big
       domain, not a failure, so it gets a statistic and not a warning. */
    const attempted = (typeof m.pages_attempted === 'number') ? m.pages_attempted : ana;
    const partial = !!m.truncated && ana > 0 && attempted < ana;
    const pct = (ana > 0) ? Math.round((attempted / ana) * 100) : 100;
    /* How WIDE the report is, next to how deep. On a very large domain the cap came
       out at 100 because only 8 distinct addresses were visible in the index window,
       so "100 of 100 processed" would have read as full coverage of a domain
       barely seen. When the sample is that narrow a percentage is a tautology,
       so the breadth sentence replaces it instead of sitting next to it. */
    const paths = (typeof m.unique_paths === 'number') ? m.unique_paths : null;
    const narrow = !!m.narrow_sample && paths !== null;
    let coverage = '';
    if (narrow) {
      coverage = (LANG === 'fr'
        ? `Ce scan couvre <b>${n(paths)}</b> adresse${paths > 1 ? 's' : ''} distincte${paths > 1 ? 's' : ''}. `
          + `L'index d'archive.org pour ce domaine est bien plus large que la fenêtre que nous avons pu en lire, `
          + `donc ce rapport est un échantillon étroit et non une vue du domaine.`
        : `This scan covers <b>${n(paths)}</b> distinct address${paths > 1 ? 'es' : ''}. `
          + `Archive.org's index for this domain is far wider than the window we could read of it, `
          + `so this report is a narrow sample and not a view of the domain.`)
        + (partial ? ' ' + _partialScanText(m) : '');
    } else if (partial) {
      coverage = _partialScanText(m);
    }
    /* Pages that were downloaded and never analysed: the scan reached its time
       limit during the extraction and saved what it had instead of losing
       everything (meta.pages_unextracted, truncation_reason "extract_budget").
       The sentence above counts them among the pages retrieved, and nothing
       on the page said their content was missing. One plain line, like the
       partial coverage: an outcome to know about, not an alarm. */
    const unread = m.pages_unextracted || 0;
    const got = Math.max(scr || 0, unread);
    const unreadNote = !unread ? '' : (LANG === 'fr'
      ? `Rapport partiel : le scan a atteint sa limite de durée avant d'avoir analysé `
        + `<b>${n(unread)}</b> des <b>${n(got)}</b> pages récupérées. `
        + `Rien de ${unread > 1 ? 'ces pages' : 'cette page'} ne figure dans ce rapport. `
        + `Une sélection plus petite (densité plus faible ou plage de dates plus courte) laisse le temps d'analyser chaque page.`
      : `Partial report: the scan reached its time limit before it could analyse `
        + `<b>${n(unread)}</b> of the <b>${n(got)}</b> pages it retrieved. `
        + `Nothing from ${unread > 1 ? 'those pages' : 'that page'} is in this report. `
        + `A smaller selection (lower density or a shorter date range) leaves time for every page.`);
    /* One band of facts: when, how much of the archive was read, over which
       years, how much was found. The sentence that used to follow it says
       the same in more words and went into the scan details; what the reader
       must know before trusting the report (a partial selection, pages left
       unread, cuts, a stale index) stays in view, one quiet line each. */
    const second = _r2SecondFacts(info, paths);
    // What a finding shows less of than there was, in the scan details only:
    // nothing found is missing, and it took a line of the header.
    const short = _r2ShortNote(m);
    // The categories a limited scan did not look for.
    const has = _r2SummaryCats(info), scope = new Set(_r2ScopeCats(has, info));
    const left = _r2AllCats(has).filter(c => !scope.has(c));
    // Of the pages chosen, as soon as some of them were not read.
    const ofChosen = partial || (_scanPartial(m) && ana > 0);
    el.innerHTML = Demo.note(_r2HeaderJob)
      + `<div class="meta-list rm-line">`
      + (scr != null ? `<span>${esc((ofChosen ? t('rp.pages_read_sel').replace('{b}', n(ana)) : found ? t('rp.pages_read').replace('{b}', n(found)) : t('rp.pages_read_n')).replace('{a}', n(scr)))}</span>` : '')
      + (range ? `<span class="rm-range">${esc(m.date_first_seen === m.date_last_seen ? _monthName(m.date_first_seen) : t('rp.span').replace('{a}', _monthName(m.date_first_seen)).replace('{b}', _monthName(m.date_last_seen)))}</span>` : '')
      + second
      + `</div>`
      + ScanArchive.note(m)
      + (coverage ? `<div class="rm-explain">${coverage}</div>` : '')
      + (unreadNote ? `<div class="rm-explain">${unreadNote}</div>` : '')
      + _r2UnreadNote(m)
      + _r2CutNote(m) + _r2StaleNote(m) + _r2IndexNote(m)
      + _r2ScanDetails(m, explain, second, left, short);

  } else {
    const crawl = info.crawl || {};
    const parts = [];
    if (crawl.total_snapshots) parts.push(crawl.total_snapshots + ' snapshots');
    if (crawl.pages_downloaded) parts.push(crawl.pages_downloaded + ' pages');
    if (info.total_findings) parts.push(info.total_findings + ' findings');
    el.innerHTML = esc(parts.join('  .  ')) + (info.kept || '') + ScanArchive.note(m, true);
  }
}

// Old severity → new OSINT taxonomy (keep old scans in DB readable).
const OSINT_VALUE_LEGACY = {
  CRITICAL: 'LEAK',
  HIGH: 'PIVOT',
  MEDIUM: 'CONTEXT',
  LOW: 'BACKGROUND',
};
function osintValue(f) {
  const raw = (f && f.severity) || '';
  return OSINT_VALUE_LEGACY[raw] || raw;
}

// Investigator-facing description per category: what it captures and what
// pivot it offers. Shown in the description banner under the category grid.
// BEGIN GENERATED: category descriptions (python -m services.extractor --write, from backend/; edit the registry, not this block)
const CAT_DESCRIPTIONS = {
  emails: 'E-mail addresses found in the pages. A personal mailbox (jane.doe@) tells more than a generic one (info@, contact@).',
  subdomains: 'Subdomains seen in links, scripts and content: the extent of the site, and how its machines are named.',
  api_keys: 'API keys and secret tokens written in the pages (AWS, Stripe, Google, GitHub, Slack, OpenAI…).',
  cloud_buckets: 'Cloud storage buckets (S3, GCS, Azure, DigitalOcean Spaces): they may expose files, and name the owner of the infrastructure.',
  analytics_trackers: 'Analytics, advertising and measurement IDs (GA4, UA, GTM, Meta Pixel, Hotjar, Matomo, Segment…) and advertising pixels (TikTok, LinkedIn, Pinterest, Bing, Snap, Criteo, Clarity…). The same ID on several domains points to the same operator.',
  endpoints: 'Paths of the site (/api, /admin, /login…): the extent of the application, and its sensitive routes.',
  assets: 'Static files (JS, CSS, images) the site refers to.',
  social_profiles: 'Linked social-media profiles.',
  technologies: 'CMS, frameworks and libraries detected, and how they changed over time.',
  persons: 'People named in the pages: bylines, JSON-LD, legal notices, team pages, tables, signatures.',
  phones: 'Phone numbers found across the archived pages.',
  organizations: 'Organisations declared in JSON-LD, and companies named with their legal form in a legal notice.',
  addresses: 'Postal addresses declared in JSON-LD or written in the page: a street, a postcode, a town.',
  linked_documents: 'Linked documents (PDF, DOCX, XLSX…), often carrying metadata and internal information.',
  html_comments: 'HTML comments in source. Often leak tooling, TODOs and internal notes.',
  meta_info: 'Meta tags: description, author, generator, robots and Open Graph.',
  html_titles: 'Text of the HTML <title> over time: how the title of the pages changed from one capture to the next (a new name, owner or activity).',
  jwt_tokens: 'JSON Web Tokens in cookies, storage or markup. Their claims often name the user, the role and the issuer.',
  directory_listings: 'Open directory listings (auto-index pages) that enumerate files served on the host.',
  hidden_fields: 'Hidden form inputs (CSRF tokens, workflow state, internal IDs) left in markup.',
  internal_ips: 'Private IP addresses (RFC 1918, link-local, CGNAT) left in the code: hints of the internal network.',
  adsense_ids: 'AdSense publisher IDs. The same ID on several domains points to the same operator.',
  verification_tags: 'Domain verification tokens (Google, Microsoft, Facebook…). They tie the domain to the accounts that verified it.',
  iframe_sources: 'Embedded iframe sources: third-party widgets and embedded apps.',
  js_urls: 'URLs written in JavaScript (API bases, internal, staging and debug paths).',
  connection_strings: 'Connection strings with credentials in them (mysql://, postgres://, mongodb://, redis://, ADO.NET…).',
  crypto_addresses: 'Crypto wallet addresses (BTC, ETH, XMR, LTC…). On most chains (not Monero) their transactions are public, and the same address on several domains points to the same operator.',
  favicons: 'Addresses and hashes of the icons: the same icon on other hosts can be searched with Shodan or Censys.',
  outgoing_links: 'External domains the site links to: its relations.',
  hosting: 'Hosting, CDN and infrastructure providers, inferred from the headers and the static files.',
  http_headers: 'Original HTTP response headers kept by the Wayback Machine (Server, X-Powered-By, CSP, names of Set-Cookie…).',
  french_business_ids: 'French business IDs (SIREN, SIRET, VAT, RCS, RNCP). They tie the site to a legal entity.',
  analytics_ids: 'Measurement IDs (GA4, UA, Hotjar, Matomo, Segment…). The same ID on several domains points to the same operator.',
  cookie_consent: 'Account IDs of consent platforms (Cookiebot, OneTrust…). The same ID on several domains points to the same operator.',
  rss_feeds: 'RSS and Atom feeds: the pace of publication, and the authors.',
  github_repos: 'GitHub repositories and users referenced in the pages.',
  sitemaps_and_robots: 'sitemap.xml, robots.txt and .well-known files: the structure of the site, and paths no link shows.',
  pgp_keys: 'PGP public keys, fingerprints, key IDs and Keybase names.',
  bug_bounty_programs: 'Bug bounty and disclosure programs (HackerOne, Bugcrowd, security.txt): the security contacts of the site.',
  captcha_providers: 'CAPTCHA providers and site keys (reCAPTCHA, hCaptcha, Turnstile, Arkose/FunCaptcha, GeeTest, AWS WAF, Friendly Captcha).',
  status_pages: 'Hosted status pages (statuspage.io, instatus…): the infrastructure, and the history of incidents.',
  job_boards: 'Recruitment platforms (Greenhouse, Lever, Ashby…), with the name the company has in their addresses.',
  auth_providers: 'Identity providers (Auth0, Okta, Cognito, Keycloak…), with the name of the customer account in their addresses.',
  support_chat: 'Live chat and helpdesk widgets (Intercom, Crisp, Tawk.to, Drift, Zendesk…) and their account ID. The same ID on several domains points to the same operator.',
  email_marketing: 'Marketing automation and CRM embeds (Mailchimp, HubSpot, Marketo, Klaviyo, Pardot…) and their account ID. The same ID on several domains points to the same account.',
  payment_processors: 'Payment solutions and merchant IDs (Shopify store, PayPal button, Paddle vendor, Gumroad, Snipcart…). The same ID elsewhere points to the same seller.',
  mobile_apps: 'iOS and Android apps linked by app banners, App Links tags and store links.',
  cdn_accounts: 'Account IDs of media, content and search services in the addresses of resources (Cloudinary cloud, Contentful space, Sanity project, Algolia app, imgix…). The same ID on several domains points to the same operator.',
  source_code_leaks: 'Server code the archived page shows instead of running it (PHP, ASP, JSP, ColdFusion, server-side includes): database credentials, include paths, data sources. Passwords assigned in the code are masked.',
  url_credentials: 'Logins written in URLs (https://user:password@host) and secrets passed as URL parameters (access_token=, api_key=, client_secret=). The password is masked here and in every other category; its fingerprint tells when the same one comes back.',
  assigned_secrets: 'Passwords and secrets the page gives next to their name: in a script (clientSecret, JWT_SECRET), in a configuration file or the variables a debug page prints (DB_PASSWORD), in a sentence (Password: …), in a stack trace, in an Authorization: Basic header. The value is masked; its fingerprint tells when the same one comes back.',
  error_messages: 'Error pages and stack traces archived as the server showed them (PHP, SQL engines, Java, .NET, Python, Rails, Node, Tomcat…): file paths, database users and hosts, software versions.',
  server_paths: 'Absolute filesystem paths left in pages (/home/<account>/public_html, /var/www, C:\\inetpub, /Users/<name>, \\\\server\\share, file:///): the hosting panel, the stack, often an account name.',
  sensitive_paths: 'Links of the site to files nobody publishes on purpose: version control (/.git/), environment files (.env), configuration backups, database dumps, keys, logs, info pages, admin tools.',
  internal_hosts: 'Names of machines that only exist inside a network (srv-files01, sql01.corp.acme.local, http://print02:631/, \\\\server\\share), left in links, errors, comments and configurations: what each machine does, how servers are named, the Active Directory domain.',
  cms_components: 'Plugins, themes and modules of the CMS (WordPress, Joomla, Drupal, TYPO3, Magento, SPIP) with their version: each version has its own period online, the window in which it was exposed.',
  js_libraries: 'JavaScript libraries and their version (jQuery, Bootstrap, Angular, Vue, React, Lodash…), from CDN paths, file names, version parameters, banners and ng-version: every upgrade with its date.',
  external_resources: 'Other hosts the pages load scripts, styles, images and media from: the site\'s supply chain over time, whether a script came with an integrity hash, whether it was loaded over plain http.',
  csp_sources: 'Each source the content security policy allowed, by directive (script-src, connect-src, frame-ancestors, form-action…), and its report endpoint: the third parties the operator trusted, dated.',
  related_domains: 'Other domains the site states are its own, with the kind of statement: canonical, hreflang, meta refresh and redirects, frames, JSON-LD organisations, allowed origins, cookie domains.',
  microsoft365_tenants: 'Microsoft 365 / Entra ID tenants: the onmicrosoft.com name, the tenant ID (sign-in URLs, Teams invitations, public Power BI reports), SharePoint, B2C and Bookings names.',
  baas_configs: 'The project a backend-as-a-service config names (Firebase project, app and sender IDs, Supabase reference, Cognito pools, Algolia, Parse, Pusher, PubNub, OneSignal): the same project elsewhere points to the same operator.',
  cloud_resource_ids: 'Identifiers of cloud resources (API Gateway, CloudFront, AWS account numbers, Azure apps, GCP projects, Heroku apps, Cloudflare workers) and developers\' tunnels (ngrok, localtunnel) left in pages.',
  affiliate_ids: 'Affiliate IDs in links (Amazon tag, AWIN, CJ, Rakuten, ShareASale, Impact, ClickBank, Booking, eBay, Skimlinks…): who earns the commission. The same ID on another domain points to the same beneficiary.',
  gravatar_hashes: 'Avatar hashes (Gravatar, Libravatar) and, when one is the hash of an address the scan extracted, that address: an exact match computed offline, never a guess.',
  usernames: 'Login names of the site\'s own accounts: WordPress author slugs, ~user home directories, member paths, version-control keywords ($Id$, $Author$). Off unless this instance collects personal data.',
  bank_details: 'Bank account numbers published on pages: IBANs with a valid check digit, BICs written after BIC or SWIFT. The same account on two domains points to the same beneficiary. Off unless this instance collects personal data.',
  company_registrations: 'Company numbers of European countries other than France: German registers (HRB and its court), Spanish CIF, VAT numbers, UK company numbers, Swiss UID. The public register gives the directors and the address.',
  invite_links: 'Invitations to a workspace, a group or a meeting: Slack, private Telegram and WhatsApp groups, Zoom (and whether its password was in the link), Teams (with its tenant), Meet, Webex, Signal, Matrix, Facebook groups, Discord servers.',
  messaging_handles: 'Instant-messaging accounts linked from pages or given in words: WhatsApp, Skype, Viber, Line, Threema, SIP, Messenger, and those of older archives (AIM, Yahoo, MSN, ICQ, QQ, XMPP). Off unless this instance collects personal data.',
  shared_documents: 'Documents and workspaces shared by link: Google Docs, Sheets and Drive, SharePoint and OneDrive, Dropbox, Box, Notion, Trello, Airtable, Miro, Figma, Loom, public Power BI reports.',
  paste_and_file_hosting: 'Pastes and file drops linked from pages: Pastebin, Gist, JSFiddle, CodePen, Mega (whether its key was in the link, never the key), WeTransfer, MediaFire, dl.free.fr, Nextcloud and ownCloud shares.',
  darknet_addresses: 'Onion services (v3 addresses checked), I2P sites, IPFS content IDs and magnet links; an Onion-Location header or meta tag is the site\'s own statement of its hidden service.',
};
// Where _v2ItemValue reads the value of a finding of the categories it has
// no case for: the first term that gives something, a field or a template
// whose fields are all set (item_value() on the server, the same terms).
const CAT_VALUE_TERMS = {
  source_code_leaks: ['value'],
  url_credentials: ['value'],
  assigned_secrets: ['value'],
  error_messages: ['value'],
  server_paths: ['value'],
  sensitive_paths: ['value'],
  internal_hosts: ['value'],
  cms_components: ['value'],
  js_libraries: ['value'],
  external_resources: ['value'],
  csp_sources: ['value'],
  related_domains: ['value'],
  microsoft365_tenants: ['value'],
  baas_configs: ['value'],
  cloud_resource_ids: ['value'],
  affiliate_ids: ['value'],
  gravatar_hashes: ['value'],
  usernames: ['value'],
  bank_details: ['value'],
  company_registrations: ['value'],
  invite_links: ['value'],
  messaging_handles: ['value'],
  shared_documents: ['value'],
  paste_and_file_hosting: ['value'],
  darknet_addresses: ['value'],
};
// END GENERATED: category descriptions

let _v2DomainInfoCache = null;

/* Mirror of backend's _item_value() (routers/analyze.py). Different categories
   store their canonical value under different keys (path, url, provider, id,
   etc.); without this mapping ~half the findings render as empty rows. */
function _v2ItemValue(cat, it) {
  if (it == null || typeof it !== 'object') return '';
  const v = it.value;
  switch (cat) {
    // A route linked on another host than the site's is that host's.
    case 'endpoints':              return it.host && it.path ? it.host + it.path : (it.path || v || '');
    case 'assets':                 return it.path || v || '';
    case 'analytics_trackers':     return it.id || v || '';
    case 'analytics_ids':          {
      const plat = it.platform || ''; const idv = it.id_value || '';
      if (plat && idv) return plat + ':' + idv;
      return idv || v || '';
    }
    case 'social_profiles':        return it.url || it.handle || v || '';
    case 'technologies':           return it.technology || v || '';
    case 'persons':                return it.name || v || '';
    case 'phones':                 return it.normalized || it.raw || v || '';
    case 'jwt_tokens':             return it.token || v || '';
    case 'directory_listings':     return it.path || it.url || v || '';
    case 'organizations':          return it.name || v || '';
    // The address of the document, its host with it: the same /robots.txt
    // of ten hosts is ten documents.
    case 'linked_documents':       return it.address || it.url || v || '';
    case 'html_comments':          return (it.comment || '').slice(0, 200);
    case 'meta_info':              return (it.content || '').slice(0, 200);
    case 'html_titles':            return (it.content || '').slice(0, 200);
    case 'hidden_fields':          return (it.name || '') + ':' + String(it.value || '').slice(0, 40);
    case 'internal_ips':           return it.ip || v || '';
    case 'adsense_ids':            return it.id || v || '';
    case 'verification_tags':      return it.verification_id || v || '';
    case 'iframe_sources':         return it.url || v || '';
    case 'js_urls':                return it.url || v || '';
    case 'crypto_addresses':       return it.address || v || '';
    case 'favicons':               return it.url || v || '';
    case 'outgoing_links':         return it.url || v || '';
    case 'hosting':                return it.provider || v || '';
    case 'http_headers':           {
      const t = it.type || ''; const hv = it.value || '';
      return t ? (t + ': ' + hv) : hv;
    }
    case 'bug_bounty_programs':    return it.pivot_url || ((it.platform || '') + '/' + (it.handle || ''));
    case 'captcha_providers':      {
      const sk = it.sitekey || '';
      return sk ? ((it.provider || '?') + ':' + sk) : (it.provider || '');
    }
    case 'status_pages':           return it.pivot_url || it.slug || v || '';
    case 'job_boards':             return it.pivot_url || ((it.platform || '') + '/' + (it.slug || ''));
    // The account the page names, not a console address made from it.
    case 'auth_providers':         return it.platform ? it.platform + (it.tenant ? '/' + it.tenant : '') : (v || '');
    case 'cookie_consent':         {
      const plat = it.platform || ''; const acct = it.account_id || '';
      if (plat && acct) return plat + ':' + acct;
      return plat || v || '';
    }
    case 'rss_feeds':              return it.url || v || '';
    case 'github_repos':           {
      if (it.pivot_url) return it.pivot_url;
      const o = it.owner || ''; const r = it.repo || '';
      if (o && r) return o + '/' + r;
      return v || '';
    }
    case 'sitemaps_and_robots':    return it.url || v || '';
    case 'pgp_keys':               return it.identifier || it.pivot_url || v || '';
    // The five SaaS-tenant categories keep their pivot under an id field and
    // carry no `value`, so the default below rendered them as empty rows.
    // Same shape as item_value() on the server.
    case 'support_chat':           return it.tenant_id ? (it.vendor || '') + ':' + it.tenant_id : (it.vendor || v || '');
    case 'email_marketing':        return it.account_id ? (it.platform || '') + ':' + it.account_id : (it.platform || v || '');
    case 'payment_processors':     return it.merchant_id ? (it.processor || '') + ':' + it.merchant_id : (it.processor || v || '');
    case 'mobile_apps':            return it.pivot_url || ((it.store || '') + ':' + (it.app_id || ''));
    case 'cdn_accounts':           return it.account_id ? (it.vendor || '') + ':' + it.account_id : (it.vendor || v || '');
    default:                       return _catValueFromTerms(cat, it) || v || it.url || it.name || it.provider || '';
  }
}

// The value of a finding of a category declared with value terms
// (CAT_VALUE_TERMS): the first field set, or the first template whose fields
// are all set, as item_value() reads it on the server.
function _catValueFromTerms(cat, it) {
  for (const term of (CAT_VALUE_TERMS[cat] || [])) {
    if (term.indexOf('{') !== -1) {
      const names = (term.match(/\{[a-z_]+\}/g) || []).map(n => n.slice(1, -1));
      if (names.every(n => it[n])) return term.replace(/\{([a-z_]+)\}/g, (_, n) => String(it[n]));
      continue;
    }
    if (it[term]) return String(it[term]);
  }
  return '';
}

// The categories whose value is the beginning of a longer text, and how much
// of it (_v2ItemValue, item_values.py on the server). The value as a reader
// sees, copies or exports it: "…" ends one that is cut; the detail has the rest.
const VALUE_BEGINNINGS = { html_comments: ['comment', 200], meta_info: ['content', 200], html_titles: ['content', 200], hidden_fields: ['value', 40] };
function _writtenValue(f) {
  const v = String(f.value == null ? '' : f.value), [field, length] = VALUE_BEGINNINGS[f.category] || [];
  return field && String((f.metadata || {})[field] || '').length > length && !v.endsWith('…') ? v + '…' : v;
}

// The value these categories had before, which the highlights of a report
// saved then still name: its rows keep their level, and the highlight its rows.
function _v2ValueBefore(cat, it) {
  const v = cat === 'endpoints' ? it.path : cat === 'linked_documents' ? it.url : cat === 'auth_providers' ? it.pivot_url : null;
  return v && v !== _v2ItemValue(cat, it) ? String(v) : null;
}

/* ===== v2 → legacy view-results adapter ===== */
function v2BuildLegacyFindings(job) {
  const results = job.results || {};
  // Synthesize per-finding severity by looking up the (category, value) pair
  // in the highlights list. Items absent from highlights stay severity=null
  // (they default to "BACKGROUND" via osintValue() returning '').
  _r2RawHighlights = results.highlights || [];
  /* A highlight that lists `values` covers exactly those; one that lists none
     covers its whole category. The old code applied the FIRST highlight's
     severity to every finding in the category, so a public-by-design Google
     key inherited LEAK from the Stripe secret key beside it. Where two
     highlights disagree about a category and neither narrows itself, nothing
     is asserted: a wrong severity is worse than none. */
  const sevByCatValue = new Map();
  const blanket = new Map();        // category -> severity, or null if disputed
  for (const h of (results.highlights || [])) {
    if (!h || !h.category) continue;
    const sev = h.severity || null;
    const cat = h.category.replace(/_public$/, '');
    if (Array.isArray(h.values) && h.values.length) {
      for (const v of h.values) sevByCatValue.set(cat + '::' + v, sev);
      continue;                     // narrowed, so it claims nothing wider
    }
    if (h.value) { sevByCatValue.set(cat + '::' + h.value, sev); continue; }
    if (blanket.has(cat) && blanket.get(cat) !== sev) blanket.set(cat, null);
    else if (!blanket.has(cat)) blanket.set(cat, sev);
  }
  const sevByCategory = blanket;
  const out = [];
  let synthId = 1;
  for (const [cat, items] of Object.entries(results)) {
    if (cat === 'highlights') continue;
    if (!Array.isArray(items)) continue;
    for (const it of items) {
      if (it == null) continue;
      const isStr = typeof it === 'string';
      const value = isStr ? it : _v2ItemValue(cat, it);
      const key = cat + '::' + value, was = isStr ? null : _v2ValueBefore(cat, it);
      const sev = sevByCatValue.get(key) || (was != null && sevByCatValue.get(cat + '::' + was)) || sevByCategory.get(cat) || null;
      const f = {
        id: synthId++,  // synthesised so row click handlers can look it up
        category: cat,
        value: String(value),
        first_seen: isStr ? null : it.first_seen,
        last_seen: isStr ? null : it.last_seen,
        occurrences: isStr ? 1 : (it.occurrences || 1),
        severity: sev,
        // Pass extras through so finding-row chips can show them
        metadata: isStr ? null : it,
      };
      out.push(f);
    }
  }
  return out;
}

function v2BuildLegacyDomainInfo(job, findings) {
  const meta = job.meta || {};
  const summary = {};
  for (const f of findings) {
    summary[f.category] = (summary[f.category] || 0) + 1;
  }
  return {
    id: job.url_id,  // string; legacy normally expects int but we never re-fetch
    name: job.domain,
    scannedAt: job.completed_at || job.created_at || '',
    total_findings: findings.length,
    findings_summary: summary,
    scanMeta: meta,
    // The categories its results hold a list for (_r2Searched).
    known: job.results ? Object.keys(job.results).filter(c => c !== 'highlights') : null,
    crawl: {
      status: 'done',
      total_snapshots: meta.snapshots_analyzed || 0,
      pages_downloaded: meta.pages_scraped || 0,
    },
    coverage: {
      truncated: false,
    },
  };
}

// "Scan more": reopen the scope tuner for the same domain so the user can pick
// a higher density/cap and relaunch. The recent CDX result is cached (~6h) so
// preflight is instant and the enumeration is not redone from zero.
// Deliberate re-scan: bypass the "already scanned" guardrail so a denser/fresh
// scan actually runs even though a scan of this domain already exists.
// The domain it was asked for, in the form loadScope gives scopeDomain: a
// scan of another domain is not forced.
let _forceRescan = '';
function scanMore(domain) {
  if (!domain) return;
  _forceRescan = _scanHost(domain);
  location.hash = '#/scope/' + encodeURIComponent(domain);
}

/* ============================================================================
   REPORT 2.0  —  two-view master-detail results page
   Default "Categories" view: a rail of every category (found first, empty
   collapsed), one open at a time, its findings + its own activity together.
   "Activity" view: checkable categories + pivots compose a shared-axis timeline,
   plus the favicon evolution gallery and a dated change feed. Neutral: provenance
   (first/last-seen, occurrences, archived source) is the evidence, no severity.
   ========================================================================== */

const REPORT2_SCOPE = Object.keys(CAT_DESCRIPTIONS); // the canonical category list
// The categories a report can show, in the order of the registry:
// analytics_ids is always empty once merged into analytics_trackers, and a
// category that collects personal data only counts when this report has
// findings in it (the instance runs them only with PERSONAL_DATA_CATEGORIES).
function _r2AllCats(byCat) {
  const has = byCat || (_r2 && _r2.byCat) || new Map();
  return REPORT2_SCOPE.filter(c => !MERGED_AWAY_CATS.has(c)
    && !(CAT_META[c] && CAT_META[c].personal && !(has.get(c) || []).length));
}
// Those this scan searched (meta.categories_searched); a scan saved before it
// was recorded, those its results hold a list for. A category with findings
// was searched, and all of them are when nothing says. An empty one that was
// not searched is no proof that the site had none.
function _r2Searched(info) {
  const i = info || (_r2 && _r2.info) || {}, m = i.scanMeta || {};
  return Array.isArray(m.categories_searched) ? m.categories_searched : (Array.isArray(i.known) ? i.known : null);
}
function _r2ScopeCats(byCat, info) {
  const all = _r2AllCats(byCat), known = _r2Searched(info);
  if (!known) return all;
  const has = byCat || (_r2 && _r2.byCat) || new Map(), on = new Set(known);
  return all.filter(c => on.has(c) || (has.get(c) || []).length);
}
// The categories that collect personal data stay out of every picker while
// the instance does not run them.
function _catChoicesShown(choices, personalOn) {
  return choices.filter(c => !MERGED_AWAY_CATS.has(c) && (personalOn || !(CAT_META[c] && CAT_META[c].personal)));
}
// The list to send for the boxes ticked among those shown: none for all of
// them (the instance then runs what a later version adds too). A category
// merged into another at display goes with the one it is shown in.
const MERGED_INTO = { analytics_ids: 'analytics_trackers' };
function _catsToSend(selected, shown, all) {
  if (shown.every(c => selected.has(c))) return [];
  return all.filter(c => (shown.includes(c) && selected.has(c)) || (MERGED_INTO[c] && selected.has(MERGED_INTO[c])));
}
let _r2RawHighlights = [];   // kept so the rail can order by consequence

let report2State = {
  view: 'cats',        // 'cats' (the table) | 'activity' (the timeline)
  openCat: null,       // category key, or '__all__' for every category
  tier: null,          // with openCat '__all__': the one tier listed, or null
  filter: '',          // value filter, over the whole report
  filterCat: null,     // while the filter holds text: the one category it is restricted to, or null for all
  filterTier: null,    // the same, for the one tier chosen since
  showEmpty: false,    // rail: reveal the empty categories
  showUnmatched: false, // rail: during a filter, reveal the categories without a match
  presence: 'all',     // 'all', or a key of R2_STATE
  period: null,        // {from, to} in years, or null for the whole span
  sort: { col: 'level', dir: 'asc' },
  selected: null,      // Set of finding positions ticked in the table
  pick: null,          // a highlight's values: {title, cat, values}
  hlAll: false,        // summary: every highlight instead of the first few
  group: '',           // how the table gathers its rows (R2_GROUPS)
  feedAll: false,      // timeline log: every event instead of the newest
  log: null,           // timeline log: { kind, year } of the events listed, empty for all
  tlCmp: [],           // timeline: categories ticked to be compared on one scale, in the order ticked
  rows: {},            // list -> rows asked for beyond the first page ('lanes:__tl__' for the timeline)
  favAll: false,       // favicon strip: every era instead of the first few
  outByDomain: false,  // outgoing links: one row per linked site instead of per URL
};
let _r2 = { findings: [], info: null, byCat: new Map(), found: [], empty: [], job: null, lo: 0, hi: 0 };

// A scan saved before the captures of a value were recorded (no table of
// pages, no meta.last_read) counted its occurrences on the pages read, up to
// several times the pages: its column says what it counted.
function _r2OccWord() {
  const job = _r2.job, m = (job && job.meta) || {};
  return t(job && !Array.isArray(job.pages) && !m.last_read ? 'rp.col.occs' : 'rp.col.occ');
}
function _r2Chip(f) {
  const m = f.metadata, col = _r2.noteCol;
  if (!m || typeof m !== 'object') return '';
  // Nature, never verdict: "secret key" is what the extractor determined and
  // anyone can check it against the prefix. "Leak" would be an inference about
  // what the owner intended, which is the reader's call, not the tool's.
  // Said when it is public or a test one; a secret key already sits among the
  // leaks, and its detail names it.
  if (m.tier === 'secret' || m.tier === 'public' || m.tier === 'test') {
    return (m.type && col !== 'type' ? ` <span class="r2-chip">${esc(_r2Short(String(m.type).replace(/_/g, ' '), 28))}</span>` : '')
      + (m.tier === 'secret' ? '' : ` <span class="r2-chip">${esc(t(m.tier === 'test' ? 'rp.chip.test' : 'public key'))}</span>`);
  }
  const c = m.version || m.type || m.platform || m.provider || m.service || m.kind;
  if (!c || (col && String(c) === _r2NoteText(f, col))) return '';
  // A word of the extractor's own vocabulary is translated; a vendor name is not.
  const word = (c === m.kind && c === 'developer') ? t('rp.chip.developer') : c === m.version ? String(c) : _r2KindWord(f.category, c);
  return ` <span class="r2-chip">${esc(_r2Short(word, 28))}</span>`;
}
// What a sensitive file is, in the words the list of addresses has for it.
function _r2KindWord(cat, k) { return (_r2Word(cat, 'kind', k) || String(k)).replace(/_/g, ' '); }
// The extractor's own word for a noted field, in the reader's language; ''
// where what is noted was read on a page, or is a name.
function _r2Word(cat, field, v) {
  if (field === 'read_in') return SiteFiles.kind(v);
  if (field !== (cat === 'persons' ? 'context' : 'kind')) return '';
  if (cat === 'sensitive_paths') return _urlSensLabel(v);
  const key = `kw.${cat}.${v}`, w = t(key);
  return w === key ? '' : w;
}

function _r2Month(s) {                      // "YYYY-MM" -> month index, or null
  if (!s || typeof s !== 'string') return null;
  const m = s.match(/^(\d{4})-(\d{2})/);
  return m ? (parseInt(m[1], 10) * 12 + (parseInt(m[2], 10) - 1)) : null;
}
function _r2Bounds() {
  let lo = Infinity, hi = -Infinity;
  for (const f of _r2.findings) {
    const a = _r2Month(f.first_seen), b = _r2Month(f.last_seen);
    if (a != null) { lo = Math.min(lo, a); hi = Math.max(hi, b != null ? b : a); }
    if (b != null) hi = Math.max(hi, b);
  }
  if (!isFinite(lo)) { lo = 0; hi = 0; }
  _r2.lo = lo; _r2.hi = hi;
  // The span of the whole scan: the axis of every trace, and the month a
  // value must reach to count as present.
  _r2.globalHi = hi;
  _r2.globalLo = lo;
}


/* Outgoing links grouped by the site they point to: a user asked for it, and a
   list of every URL hides that forty of them go to the same two partners. The
   grouping is by host without "www.", which is what a reader means by a site. */
function _r2OutHost(f) {
  const m = f.metadata || {};
  let h = m.domain || '';
  if (!h) { try { h = new URL(f.value).hostname; } catch (_) { h = ''; } }
  return h.toLowerCase().replace(/^www\./, '');
}
function _r2OutDomains(list) {
  const by = new Map();
  for (const f of list) {
    const h = _r2OutHost(f);
    if (!h) continue;
    const g = by.get(h) || { host: h, links: 0, occ: 0, on: new Set(), states: new Set(), first: null, last: null };
    g.links += 1;
    // A capture that shows two of its links is one capture; a report from
    // before the index of captures can only add the counts up.
    if (f.metadata && f.metadata.pages) for (const p of _r2PagesOf(f)) g.on.add(p.n); else g.occ += Number(f.occurrences) || 1;
    g.states.add(_r2State(f));
    if (f.first_seen && (!g.first || f.first_seen < g.first)) g.first = f.first_seen;
    if (f.last_seen && (!g.last || f.last_seen > g.last)) g.last = f.last_seen;
    by.set(h, g);
  }
  return [...by.values()].sort((a, b) => b.links - a.links || (b.on.size + b.occ) - (a.on.size + a.occ) || a.host.localeCompare(b.host));
}
// One line per site, in the table of every other list: drawn with the old
// grid of the 2.x report, the view lost its columns when the table changed.
// A site has the state of its link that is the most there: still there with
// one of them, removed only when every link to it is. Its span runs from its
// first link to its last.
const R2_OUT_STATES = ['live', 'quiet', 'unread', 'gone', 'page_gone', 'removed'];
function _r2DomainRows(list) {
  const groups = _r2OutDomains(list);
  const said = Object.fromEntries(Object.entries(R2_PRESENCE).map(([k, v]) => [v, k]));
  const head = `<thead><tr>`
    + `<th scope="col" class="c-val">${esc(t('out.domain_col'))}</th>`
    + `<th scope="col" class="c-state">${esc(t('rp.col.state'))}</th>`
    + `<th scope="col" class="c-trace">${_r2Axis()}<span class="sr-only">${esc(t('rp.col.trace'))}</span></th>`
    + `<th scope="col" class="c-first">${esc(t('rp.col.first_s'))}</th>`
    + `<th scope="col" class="c-last">${esc(t('rp.col.last_s'))}</th>`
    + `<th scope="col" class="c-occ t-right">${esc(_r2OccWord())}</th>`
    + `<th scope="col" class="c-links">${esc(t('out.links'))}</th>`
    + `<th scope="col" class="c-copy"><span class="sr-only">${esc(t('rp.col.actions'))}</span></th>`
    + `</tr></thead>`;
  const rows = groups.map(g => {
    const f = { first_seen: g.first, last_seen: g.last, metadata: { presence: said[R2_OUT_STATES.find(k => g.states.has(k))] || null } };
    return `<tr class="r2-row r2-domrow" data-host="${escAttr(g.host)}">`
      + `<td class="c-val"><div class="r2-val"><span class="r2-val-text">${esc(g.host)}</span></div></td>`
      + `<td class="c-state">${_r2StateTag(f)}</td>`
      + `<td class="c-trace">${_r2Trace(f)}</td>`
      + `<td class="c-first t-date">${esc(g.first || '·')}</td>`
      + `<td class="c-last t-date">${esc(g.last || '·')}</td>`
      + `<td class="c-occ t-num">${nfmt(g.on.size + g.occ)}</td>`
      + `<td class="c-links"><button type="button" class="btn-link r2-outlinks" onclick="report2OutShow(this.closest('tr').dataset.host)">${esc(t(g.links === 1 ? 'out.n_link' : 'out.n_links').replace('{n}', g.links))}</button></td>`
      + `<td class="c-copy"><button class="r2-copy" title="${escAttr(t('Copy') + ': ' + g.host)}" onclick="report2Copy(event)" aria-label="${escAttr(t('Copy'))}">${icon('copy', 'ic-sm')}</button></td>`
      + `</tr>`;
  }).join('');
  return `<div class="dt-wrap"><table class="dt findings is-onecat r2-domtable">${head}<tbody>${rows}</tbody></table></div>`;
}
function report2OutByDomain(on) {
  report2State.outByDomain = !!on; report2State.rows = {};
  report2RenderMain(); report2RenderRail();
  _r2SyncUrl(true);
}
// From a domain back to its links: the per-link view, filtered on that site.
// Its name alone would also find "fox.example" for "x.example".
function report2OutShow(host) {
  const words = Query.term('site', host, true);
  report2State.outByDomain = false;
  report2State.filter = words;
  report2State.filterCat = 'outgoing_links';
  report2State.filterTier = null;
  report2State.rows = {};
  const fi = document.getElementById('r2-filter');
  if (fi) fi.value = words;
  report2Render();
  _r2SyncUrl(true);
  _r2Refocus(null, '#r2-filter');
}


/* ---- entry point, called from renderV2InLegacyView ---- */
function renderReport2(info, findings, job) {
  const byCat = new Map();
  for (const f of findings) {
    if (!byCat.has(f.category)) byCat.set(f.category, []);
    byCat.get(f.category).push(f);
  }
  for (const arr of byCat.values()) arr.sort((a, b) => (b.occurrences || 0) - (a.occurrences || 0));
  // The tiers come from this report's highlights, before anything is sorted by them.
  const highlights = (info.scanResults && info.scanResults.highlights) || _r2RawHighlights || [];
  _r2SetTiers(highlights);
  _r2TierBy = _r2GroupCats(byCat, highlights.length > 0);
  // Categories with findings, the most sensitive group first; within a group,
  // the one with the most rows at that level, then the largest.
  const atTier = (c) => byCat.get(c).filter(_r2RowAtGroup).length;
  // Among the leaks, what opens a door comes before what names a file: a list
  // sorted by size put twelve spreadsheets in front of the keys.
  const FIRST = ['api_keys', 'assigned_secrets', 'connection_strings', 'url_credentials', 'source_code_leaks', 'jwt_tokens', 'pgp_keys', 'error_messages', 'sensitive_paths', 'cloud_buckets', 'directory_listings', 'internal_hosts', 'internal_ips', 'server_paths'];
  const first = (c) => { const k = _r2Tier(c) === 'LEAK' ? FIRST.indexOf(c) : -1; return k < 0 ? FIRST.length : k; };
  const found = [...byCat.keys()].filter(c => byCat.get(c).length && !MERGED_AWAY_CATS.has(c))
    .sort((a, b) => _r2TierRank(a) - _r2TierRank(b) || first(a) - first(b) || atTier(b) - atTier(a) || byCat.get(b).length - byCat.get(a).length
      || REPORT2_SCOPE.indexOf(a) - REPORT2_SCOPE.indexOf(b));
  const empty = _r2ScopeCats(byCat, info).filter(c => !byCat.has(c) || !byCat.get(c).length);
  // Co-occurrence: group findings by the archived page that introduced them, so a
  // row can reveal what else was seen on the same page (source_page_id).
  const byPage = new Map();
  for (const f of findings) {
    const pid = f.metadata && f.metadata.source_page_id;
    if (pid == null) continue;
    if (!byPage.has(pid)) byPage.set(pid, []);
    byPage.get(pid).push(f);
  }
  // Position of each finding in the scan, so a row can name its finding
  // (data-i) without a value ever being written into a handler.
  const idx = new Map();
  findings.forEach((f, i) => idx.set(f, i));
  _r2 = { findings, info, byCat, found, empty, job, lo: 0, hi: 0, byPage, idx, highlights, openIdx: null, multi: false };
  // Whether this report dates its states: without it they are told by date.
  _r2.dated = findings.some(f => f.metadata && f.metadata.presence_at);
  _r2.cc = _r2CcScan(info && info.scanMeta);
  _r2.case = _caseOpen(job && job.domain);
  _r2Bounds();
  _r2.states = new Set(findings.map(_r2State));

  if (!_r2CatOk(report2State.openCat)) report2State.openCat = '__all__';
  _r2PickFromUrl();
  // A field named in the address that nothing in this report has.
  if (report2State.group.startsWith('f:') && !_r2Known().noted.includes(report2State.group.slice(2))) report2State.group = '';
  if (!report2State.selected) report2State.selected = new Set();
  _r2SetHeaderFavicon(info && info.name);
  report2Render();
}

/* Show the site's own (archived) favicon next to the scan name: the most
   recent one the scan kept, served by this instance. Just the name when it
   kept none, or when the image does not load. */
function _r2SetHeaderFavicon(domain) {
  const el = document.getElementById('res-domain');
  if (!el) return;
  const favs = (_r2.byCat.get('favicons') || []).filter(f => _r2FavSrc(f));
  favs.sort((a, b) => String(b.last_seen || '').localeCompare(String(a.last_seen || '')));
  if (favs.length) {
    el.innerHTML = `<img class="res-fav" src="${escAttr(_r2FavSrc(favs[0]))}" alt="" onerror="this.remove()">${esc(domain || '')}`;
  } else {
    el.textContent = domain || '';
  }
}

/* ---- Tiers of the categories ----
   The rail groups the categories of a report by tier, read from the report
   itself: the strongest level its highlights give the category, by the rule
   that gives each finding its level (v2BuildLegacyFindings here,
   finding_levels in export_formats.py), and BACKGROUND for a category no
   highlight names ("listed, never highlighted"). It used to be a copy of the
   server's rules written here, which went stale the day seven categories
   changed level. Older scans use another vocabulary, read as the same four.
   A grouping of categories, never a verdict on one value: the per-row
   severity removed in v1.6.0 stays removed. */
const TIERS = ['LEAK', 'PIVOT', 'CONTEXT', 'BACKGROUND'];
const LEGACY_TIER = { CRITICAL: 'LEAK', HIGH: 'PIVOT', MEDIUM: 'CONTEXT', LOW: 'BACKGROUND' };
function _r2Level(sev) { const l = LEGACY_TIER[sev] || sev; return TIERS.includes(l) ? l : null; }
let _r2CatTier = {};
function _r2SetTiers(highlights) {
  const best = {};
  for (const h of highlights || []) {
    const lvl = h && h.category ? _r2Level(h.severity) : null;
    if (!lvl) continue;
    const c = String(h.category).replace(/_public$/, '');
    // "outreach" is a display grouping of two categories, not one of its own.
    for (const k of (c === 'outreach' ? ['social_profiles', 'outgoing_links'] : [c])) {
      if (!best[k] || TIERS.indexOf(lvl) < TIERS.indexOf(best[k])) best[k] = lvl;
    }
  }
  _r2CatTier = best;
}
// The level of a category is the registry's (CAT_META, generated from it):
// the highest a finding of it can be given. A category the registry does not
// name (a report from another version) takes what its highlights give it.
function _r2Tier(c) {
  const g = _r2TierBy[c];
  return g ? g.tier : ((CAT_META[c] && CAT_META[c].level) || _r2CatTier[c] || 'BACKGROUND');
}
/* ---- The group of a category, in this report ----
   A category sits under the most serious level one of its rows reaches in
   this report (each row's own level, from the highlights): a category of
   471 asset files with 3 sensitive paths is under LEAK for those 3, and the
   LEAK group counts 3 rows, not 471. The highest level the registry allows
   a category (CAT_META) says what it could be, not what this report holds,
   and no longer groups it. A category none of whose rows is classified,
   in a report that carries highlights, is BACKGROUND: listed, never
   highlighted. Only a report with no highlights at all (an old scan) falls
   back on the registry's level, its rows then all counted at it. */
let _r2TierBy = {};
function _r2RowTier(f) { return _r2Level(f.severity) || 'BACKGROUND'; }
function _r2GroupCats(byCat, hasHighlights) {
  const out = {};
  for (const [c, rows] of byCat) {
    let best = null;
    for (const f of rows) {
      const lvl = _r2Level(f.severity);
      if (lvl && (best == null || TIERS.indexOf(lvl) < TIERS.indexOf(best))) best = lvl;
    }
    out[c] = best ? { tier: best, fromRows: true }
      : { tier: hasHighlights ? 'BACKGROUND' : ((CAT_META[c] && CAT_META[c].level) || _r2CatTier[c] || 'BACKGROUND'), fromRows: !!hasHighlights };
  }
  return out;
}
// Whether a row counts at the level of its category's group.
function _r2RowAtGroup(f) {
  const g = _r2TierBy[f.category];
  return !g || !g.fromRows || _r2RowTier(f) === g.tier;
}
function _r2TierRank(c) { return TIERS.indexOf(_r2Tier(c)); }
// The shape of a tier (square, diamond, disc, ring), drawn by the stylesheet
// from the tier-* class of its parent. Read before the tint.
function _r2TierTag(tier) {
  return `<span class="lvl tier-${tier.toLowerCase()}"><span class="shape" aria-hidden="true"></span>${esc(_tierName(tier))}</span>`;
}

// Keyboard nav in the category rail: Enter/Space opens, Up/Down move focus to the
// adjacent category link (keeps the rail operable without a mouse).
function report2RailKey(ev, cat) {
  if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); report2OpenCat(cat, true); return; }
  if (ev.key === 'ArrowDown' || ev.key === 'ArrowUp') {
    ev.preventDefault();
    const links = Array.from(document.querySelectorAll('#r2-rail .r2-rlink'));
    const i = links.indexOf(ev.currentTarget);
    const next = links[i + (ev.key === 'ArrowDown' ? 1 : -1)];
    if (next) next.focus();
  }
}
// Make a div-based control keyboard-operable: Enter/Space fire its click.
function report2KeyActivate(ev) {
  if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); ev.currentTarget.click(); }
}
function report2SetView(v) {
  if (v === 'changes') PageHistory.toList();
  if (v === 'cards') CardView.toList();
  report2State.view = v; report2State.rows = {}; report2Render(); _r2SyncUrl(true);
  // From the selection bar ("follow in the timeline"), gone in that view.
  _r2Refocus(null, document.querySelector('#r2-query .r2-views [aria-selected="true"]'));
}
// A category that this scan can show: one with findings, one that was
// searched and came back empty, or the flat list of everything.
function _r2CatOk(c) { return !!c && (c === '__all__' || _r2.byCat.has(c) || REPORT2_SCOPE.includes(c)); }
function report2OpenCat(c, fromRail, outDomains) {
  // While the filter holds text, the rail counts the matches of each category,
  // which invites a click on one of them. That click used to empty the filter.
  // It now narrows the search to the category; a second click, or "All
  // findings", widens it again.
  // The domain view of outgoing links is a place of its own in the rail: a
  // click on it narrows the search to the category, never widens it again.
  const toDomains = !!outDomains && c === 'outgoing_links';
  if (_r2Query()) report2State.filterCat = toDomains ? c : ((c === '__all__' || report2State.filterCat === c) ? null : c);
  report2State.filterTier = null;
  if (c === 'outgoing_links') report2State.outByDomain = toDomains;
  if (c !== '__all__' || !_r2Query()) report2State.openCat = c;
  // "All findings" is all of them: the tier that was open goes too. During a
  // search it only lifts what narrows the matches.
  if (c !== '__all__' || !_r2Query()) report2State.tier = null;
  report2State.pick = null;
  const fromSheet = _r2SheetOpen();
  report2State.rows = {}; report2Sheet(false); report2Render();
  _r2SyncUrl(true);
  // The rail is rebuilt on every render; without this the keyboard user who
  // just chose a category landed back at the top of the page. From the sheet
  // of a phone, the rail is hidden again: the sheet gave the focus back to
  // its button.
  if (fromRail && !fromSheet) document.querySelector('#r2-rail .r2-rlink.on, #r2-rail .r2-rall.on')?.focus();
}
// A tier heading of the rail: every category of that tier in one table.
function report2OpenTier(tier) {
  if (!TIERS.includes(tier)) return;
  // During a search it narrows the matches, and what was open stays put aside.
  if (_r2Query()) report2State.filterTier = report2State.filterTier === tier ? null : tier;
  else { report2State.tier = report2State.tier === tier ? null : tier; report2State.openCat = '__all__'; }
  report2State.filterCat = null;
  report2State.pick = null;
  report2State.rows = {}; report2Sheet(false); report2Render();
  _r2SyncUrl(true);
}
function report2ToggleEmpty() { report2State.showEmpty = !report2State.showEmpty; report2RenderRail(); }
function report2ToggleUnmatched() { report2State.showUnmatched = !report2State.showUnmatched; report2RenderRail(); }
function report2Filter(v) {
  report2State.filter = v || '';
  if (!_r2Query()) report2State.filterCat = null;
  if (!_r2Query()) report2State.filterTier = null;
  _r2FilterClearShown();
  report2State.rows = {};
  const fi = document.getElementById('r2-filter');
  if (fi && fi.value !== report2State.filter) fi.value = report2State.filter;
  report2RenderSummary(); report2RenderTokens(); report2RenderMain(); report2RenderRail();
  _r2FromTop();
  _r2StrataSoon();
  _r2SyncUrlSoon();
}
// The strata follow the search too, once the typing pauses.
const _r2StrataSoon = _debounce(() => report2RenderStrata(), 200);
// Typed in the field: the state at once, the report drawn again once the
// typing pauses, not at every letter. Drawn from the state then, not from
// the letter typed: a clear or a term added meanwhile is not undone.
const _r2FilterLater = _debounce(() => report2Filter(report2State.filter), 120);
function report2FilterSoon(v) { report2State.filter = v || ''; _r2FilterLater(); }
// The fields noted in this report, under the syntax: a click starts one.
function report2QueryFields() {
  const box = document.getElementById('r2-qfields');
  if (!box) return;
  // Written here and not by applyI18n, which leaves an element as it is in the
  // page in English: the table was then empty.
  const help = document.getElementById('r2-qhelp');
  if (help) help.innerHTML = t('rp.q.help_h');
  Hints.examples();
  const list = [..._r2Known().counts].sort((a, b) => b[1] - a[1] || (a[0] < b[0] ? -1 : 1));
  box.innerHTML = list.length ? `<h3>${esc(t('rp.q.fields'))}</h3><div class="r2-qfs">`
    + list.map(([k, n]) => `<button type="button" onclick="report2StartField(${jsArg(k)})"><code>${esc(k)}</code> ${nfmt(n)}</button>`).join('') + `</div>` : '';
}
function report2StartField(name) {
  const d = document.getElementById('r2-qmenu'), fi = document.getElementById('r2-filter');
  if (d) d.open = false;
  // A field the language has under the same name: the noted one is meant.
  const own = Object.values(Query.FIELDS).some(l => l.includes(Query.fold(name)));
  const text = ((report2State.filter || '').trim() + ' ' + (own ? 'm.' : '') + name + ':').trim();
  if (!fi) return;
  fi.value = text; report2State.filter = text;
  fi.focus();
}
// The cross of the field, where the "/" was, once there is something to clear.
function _r2FilterClearShown() {
  const b = document.getElementById('r2-filterx');
  if (b) b.hidden = !_r2Query();
}
function report2FilterClear() { report2Filter(''); document.getElementById('r2-filter')?.focus(); }

/* The state of the report lives in its address:
   #/s/{id}?cat=…&hl=…&tier=…&q=…&in=…&p=…&from=…&to=…&sort=…&view=…
   Nothing survived a reload before, a colleague could not be sent "look at
   the removed subdomains", and Back left the report instead of returning to
   the previous category. Only what differs from a freshly opened report is
   written, so a plain link stays plain. The fragment is never sent to the
   server; it does enter the browser history, filter text included. A report
   opens on all its findings, the most sensitive tiers first (it opened on
   the first category of the rail, which looked like the whole report). */
function _r2UrlQuery() {
  const s = report2State, p = new URLSearchParams();
  if (s.view === 'activity' || s.view === 'text' || s.view === 'marks') p.set('view', s.view);
  if (s.group && s.view === 'cats') p.set('g', s.group);
  if (s.view === 'urls') { p.set('view', 'urls'); _urlsWriteParams(p); }
  if (s.view === 'changes') { p.set('view', 'changes'); PageHistory.write(p); }
  if (s.view === 'cards') { p.set('view', 'cards'); CardView.write(p); }
  if (s.openCat && s.openCat !== '__all__') p.set('cat', s.openCat);
  if (s.openCat === 'outgoing_links' && s.outByDomain) p.set('out', 'domains');
  if (s.view === 'activity' && s.tlCmp.length) p.set('cmp', s.tlCmp.join(','));
  const on = _r2InForce();
  if (on.tier) p.set('tier', on.tier);
  if (on.pick) p.set('hl', String(on.pick.i));
  // A watched term is not written in an address, which gets copied and sent.
  const q = Query.without(s.filter, 'term').trim();
  if (q) p.set('q', q);
  if (q && s.filterCat) p.set('in', s.filterCat);
  if (s.presence !== 'all') p.set('p', s.presence);
  if (s.period) { p.set('from', String(s.period.from)); p.set('to', String(s.period.to)); }
  if (s.sort && !(s.sort.col === 'level' && s.sort.dir === 'asc')) p.set('sort', (s.sort.dir === 'desc' ? '-' : '') + s.sort.col);
  return p.toString();
}
// "#/s/{id}?…" -> { id, query }, or null for any other address.
function _scanRoute(hash) {
  const m = /^#\/s\/([^/?]+)\/?(?:\?(.*))?$/.exec(hash || '');
  if (!m) return null;
  try { return { id: decodeURIComponent(m[1]), query: m[2] || '' }; } catch (_) { return null; }
}
/* Another list than the one on screen is read from its first line. It takes
   the place of the other one, and from the end of a long category the next
   one opened on its own end, its title and its most serious values above. */
function _r2FromTop() {
  const main = document.getElementById('r2-main'), q = document.getElementById('r2-query');
  if (!main || !q) return;
  const over = getComputedStyle(q).position === 'sticky' ? q : document.querySelector('.navbar');
  const by = main.getBoundingClientRect().top - over.getBoundingClientRect().bottom;
  if (by < -1) window.scrollTo({ top: window.scrollY + by, behavior: 'instant' });
}
// The sheet or the detail over the page on a phone (_r2LayerOpened): the step
// back that takes its entry out of the history, and what waits for it.
const _r2Layer = { back: false, after: null };
// push: a new entry (category, view, tab), so Back returns to the previous
// one. Otherwise the current entry is rewritten (typing in the filter).
function _r2SyncUrl(push) {
  // The step back over a layer just closed comes first (_r2LayerClosed).
  if (_r2Layer.back) { _r2Layer.after = () => _r2SyncUrl(push); return; }
  if (push) _r2FromTop();
  if (IS_EXPORT || !_r2.job || !publicScanUrlId || _r2.job.url_id !== publicScanUrlId) return;
  const here = _scanRoute(location.hash);
  if (!here || here.id !== publicScanUrlId) return;
  const q = _r2UrlQuery();
  if (q === here.query) return;
  try {
    history[push ? 'pushState' : 'replaceState'](null, '', '#/s/' + encodeURIComponent(publicScanUrlId) + (q ? '?' + q : ''));
  } catch (_) {}
}
const _r2SyncUrlSoon = _debounce(() => _r2SyncUrl(false), 300);
const R2_GROUPS = ['', 'cat', 'id', 'scan', 'term', 'page', 'host', 'new', 'gone', 'state', 'site', 'shape', 'ext', 'review'];
const R2_SORTS = ['level', 'occ', 'value', 'cat', 'note', 'page', 'state', 'first', 'last', 'src'];
// Reads the state out of a query. Everything is checked before it is kept:
// the address is typed by anyone, and a category name ends up in handlers.
function _r2ReadUrlState(query) {
  const p = new URLSearchParams(query || '');
  const name = (v) => (/^[a-z0-9_]{1,40}$/.test(v || '') ? v : null);
  const s = report2State;
  s.view = R2_VIEWS.some(v => v[1] === p.get('view')) ? p.get('view') : 'cats';
  s.group = _r2GroupOk(p.get('g')) ? p.get('g') : '';
  s.urls = _urlsReadParams(p);
  PageHistory.read(p);
  CardView.read(p);
  s.openCat = name(p.get('cat'));
  s.outByDomain = s.openCat === 'outgoing_links' && p.get('out') === 'domains';
  s.tlCmp = (p.get('cmp') || '').split(',').map(name).filter(Boolean).filter((c, i, a) => a.indexOf(c) === i).slice(0, R2_CMP_MAX);
  s.tier = TIERS.includes(p.get('tier')) ? p.get('tier') : null;
  s.filter = (p.get('q') || '').slice(0, 500);
  s.filterCat = s.filter.trim() ? name(p.get('in')) : null;
  s.filterTier = s.filter.trim() && !s.filterCat ? s.tier : null;
  // A highlight by its place in the report, looked up once the report is there.
  s.pick = null;
  s.hl = /^\d{1,4}$/.test(p.get('hl') || '') ? Number(p.get('hl')) : null;
  // One value, by its category and its place in it: how another report links
  // to it (Crossscan.openAt).
  s.at = p.get('at');
  // "gone" is the undetermined state: not seen at the last capture, and no
  // proof of removal either.
  s.presence = Object.keys(R2_STATE).includes(p.get('p')) ? p.get('p') : 'all';
  const y = (v) => (/^\d{4}$/.test(v || '') ? parseInt(v, 10) : null);
  const from = y(p.get('from')), to = y(p.get('to'));
  s.period = (from != null && to != null && from <= to) ? { from, to } : null;
  const so = /^(-?)([a-z]{2,6})$/.exec(p.get('sort') || '');
  s.sort = so && R2_SORTS.includes(so[2]) ? { col: so[2], dir: so[1] ? 'desc' : 'asc' } : { col: 'level', dir: 'asc' };
  s.rows = {};
}
function _r2RestoreFromUrl() {
  const r = _scanRoute(location.hash);
  if (!r || IS_EXPORT || r.id !== publicScanUrlId || !_r2.job || _r2.job.url_id !== r.id) return false;
  if (!document.getElementById('view-results')?.classList.contains('active')) return false;
  _r2ReadUrlState(r.query);
  if (!_r2CatOk(report2State.openCat)) report2State.openCat = '__all__';
  _r2PickFromUrl();
  report2Render();
  // The inventory's filters came back with the address: its exports too.
  _urlsExportLinks();
  _r2OpenAt();
  return true;
}
function _r2Query() { return (report2State.filter || '').trim().toLowerCase(); }
/* The search field speaks a small language (query.js). A finding answers to
   its category by key and by both names, to its state and level by the words
   of both languages, and to a plain word by its value and by whatever the
   extractor noted beside it: a role, a version, the context of a name. */
const _QUIET_FIELDS = new Set(['quiet_pages', 'first_seen', 'last_seen', 'occurrences', 'source_url', 'source_page_id', 'pages', 'proof', 'presence', 'presence_at', 'unread', 'appeared', 'appeared_after', 'sources']);
const R2_STATE_WORDS = { removed: ['removed', 'retiree', 'retire'], quiet: ['quiet', 'not-captured-since', 'pas-recapturee', 'ancienne'],
  live: ['present', 'live', 'there', 'la', 'presente', 'encore-la'], page_gone: ['page_gone', 'page-gone', 'page-disparue', 'disparue'],
  unread: ['unread', 'not-read-again', 'non-relue'], gone: ['gone', 'undetermined', 'unknown', 'indetermine', 'sans-preuve', 'no-proof'] };
const R2_LEVEL_WORDS = { LEAK: ['leak', 'leaks', 'fuite', 'fuites'], PIVOT: ['pivot', 'lead', 'leads', 'piste', 'pistes'], CONTEXT: ['context', 'contexte'], BACKGROUND: ['background', 'decor'] };
// What the extractor noted beside a value: [name, text, [parts]], the fields
// of an object included ("claims.role").
function _r2Notes(f) { return f._nt || (f._nt = Pivots.notes(f.metadata, _QUIET_FIELDS)); }
// The words a category answers to: its key, its names in both languages, and
// "bricks" for what the site was built with.
function _r2CatNames(c) {
  return _r2CatWords[c] || (_r2CatWords[c] = [c, c.replace(/_/g, '-'), ...[CAT_LABELS[c], I18N.fr[CAT_LABELS[c]]].map(n => Query.fold(n).replace(/\s+/g, '-')),
    ...(Pivots.BRICKS.includes(c) ? ['bricks', 'briques'] : [])].filter(Boolean));
}
const _r2Read = {
  value: (f) => String(f.value || ''),
  text: (f) => f._txt != null ? f._txt : (f._txt = Query.fold(f.value + '\n' + _r2Read.notes(f).map(x => x[1]).join('\n'))),
  // The reader's own note is searched like the rest.
  notes: (f) => { const x = _caseOf(f); return x && x.n ? _r2Notes(f).concat([['note', x.n, [x.n]]]) : _r2Notes(f); },
  review: (f) => _caseWords(f),
  scans: (f) => Crossscan.domains(f),
  terms: (f) => Watch.names(f),
  cat: (f) => _r2CatNames(f.category),
  state: (f) => R2_STATE_WORDS[_r2State(f)],
  level: (f) => R2_LEVEL_WORDS[_r2RowTier(f)],
  pages: (f) => f._addr || (f._addr = [...new Set(_r2PagesOf(f).map(p => p.addr || (p.addr = Query.fold(String(p.url).replace(/^[a-z]+:\/\//i, '').replace(/^www\./i, '').replace(/^([^/?#]+):\d+/, '$1')))))]),
  hosts: (f) => f._hosts || (f._hosts = [...new Set(_r2Read.pages(f).map(u => u.split('/')[0]))]),
  first: (f) => _r2Month(f.first_seen), last: (f) => _r2Month(f.last_seen),
  captures: (f) => _r2Captures(f),
  numbers: (f) => _r2PagesOf(f).map(p => p.n),
  // The identifiers it shares, the one its category notes; else what its value says.
  facet: (f, name) => (name === 'id'
    ? _r2Links().of[_r2.idx.get(f)].map(g => Pivots.named(g.key)).concat(f.metadata && f.metadata.id ? [String(f.metadata.id)] : [])
    : Pivots.facet(f, name)),
  // "with:=v" is seen beside the value v, not beside every value holding it.
  sharing: (words, whole, re) => {
    const on = new Set(), is = re ? (v) => re.test(v) : (v) => { const s = Query.fold(v); return words.some(w => (whole ? s === w : s.includes(w))); };
    for (const f of _r2.findings) if (is(f.value)) for (const p of _r2PagesOf(f)) on.add(p.n);
    return on;
  },
};
let _r2CatWords = {};
// What links the findings to one another, worked out once, when first asked for.
function _r2Links() { return _r2.links || (_r2.links = Pivots.index(_r2.findings, _r2PivotCtx())); }
function _r2PivotCtx() { return { notes: _r2Notes, pages: _r2Read.pages, hosts: _r2Read.hosts, domain: String((_r2.job && _r2.job.domain) || '').toLowerCase() }; }
// What this report knows, for the search field to say what it does not.
function _r2Known() {
  if (_r2.known) return _r2.known;
  const noted = new Map();
  for (const f of _r2.findings) for (const [k] of _r2Read.notes(f)) noted.set(k, (noted.get(k) || 0) + 1);
  const cats = {};
  for (const c of new Set([...REPORT2_SCOPE, ..._r2.byCat.keys()])) cats[c] = _r2CatNames(c);
  return (_r2.known = { counts: noted, noted: [...noted.keys()], cats, states: Object.values(R2_STATE_WORDS).flat(), levels: Object.values(R2_LEVEL_WORDS).flat(), reviews: Object.values(CASE_WORDS).flat(), scans: Crossscan.known(), terms: Watch.known(),
    holds: (text) => _r2.findings.some(f => _r2Read.text(f).includes(text)) });
}
/* What the search keeps, worked out once per query and read by every count,
   list and group: a render asks for it a dozen times. A search that takes
   too long stops there and says how far it went. */
const R2_SEARCH_MS = 250;
let _r2Q = { text: null, of: null, hits: new Map(), errors: [], words: [], read: 0 };
function _r2Matcher() {
  const text = (report2State.filter || '').trim();
  if (_r2Q.text !== text || _r2Q.of !== _r2.findings) {
    const q = Query.parse(text, _r2Known()), fits = Query.matcher(q, _r2Read), hits = new Map();
    // What is worked out once for a report is not counted against the search.
    _r2.findings.forEach((f, i) => { _r2Read.text(f); if (!i) fits(f); });
    const t0 = performance.now();
    let read = 0;
    for (const f of _r2.findings) {
      if (performance.now() - t0 > R2_SEARCH_MS) break;
      const why = fits(f);
      if (why) hits.set(f, why);
      read += 1;
    }
    _r2Q = { text, of: _r2.findings, hits, errors: q.errors, words: q.terms.filter(k => k.kind === 'word' && !k.neg).flatMap(k => k.said), read };
  }
  return (f) => _r2Q.hits.has(f);
}
/* The captures a value was seen on. job.pages is the table of the captures
   read, oldest first, and a finding's "pages" the runs of its numbers in it
   ("1-4,9"). A report from before that index knows one page per value, the
   first that showed it. */
function _r2PagesOf(f) {
  if (f._pg) return f._pg;
  const table = _r2.job && _r2.job.pages, m = f.metadata || {};
  let out = [];
  if (Array.isArray(table) && typeof m.pages === 'string') {
    for (const run of m.pages.split(',')) {
      const k = run.split('-').map(Number), a = k[0], b = k.length > 1 ? k[1] : k[0];
      for (let i = a; i <= b && i <= table.length; i++) if (table[i - 1]) out.push(_r2PageAt(i));
    }
  } else if (m.source_url) {
    const w = /\/web\/(\d{4,14})[a-z_]*\/(.+)$/.exec(m.source_url);
    out = [{ n: Number(m.source_page_id) || 0, ts: w ? w[1] : '', url: w ? w[2] : m.source_url, href: m.source_url }];
  }
  return (f._pg = out);
}
// One object per capture, whatever the number of values it shows.
function _r2PageAt(n) {
  const all = _r2.captures || (_r2.captures = []);
  if (all[n]) return all[n];
  const r = _r2.job.pages[n - 1];
  return all[n] = { n, ts: String(r[0]), url: String(r[1]), href: r[2] || Demo.web(_r2.job) + r[0] + '/' + r[1] };
}
function _r2Captures(f) { return f.metadata && f.metadata.pages ? _r2PagesOf(f).length : (f.occurrences || 1); }

/* ---- What became of a value ----
   The server's word (metadata.presence), each with its date and the capture
   that shows it (presence_at, proof):
     live       seen in the last known capture of one of its pages, a recent one
     quiet      the same, but nobody captured that page for long
     removed    its pages were read again later without it
     page_gone  its pages have answered 404 or a redirection since
     unread     later captures of its pages exist, this scan did not read them
     gone       nothing can be said
   A report from before these answers only said "removed"; the rest is then
   told by date, as it was: live when it reaches the last month of the scan. */
const R2_PRESENCE = { present: 'live', quiet: 'quiet', removed: 'removed', page_gone: 'page_gone', unread: 'unread' };
function _r2IsRemoved(f) { return !!(f.metadata && f.metadata.presence === 'removed'); }
// A value the capture index lists and no page read shows (index_only, a
// subdomain): nothing is known of it but that.
const _r2IndexOnly = (f) => !!(f.metadata && f.metadata.index_only === true);
function _r2State(f) {
  if (_r2IndexOnly(f)) return 'gone';
  const said = f.metadata && f.metadata.presence;
  if (said && R2_PRESENCE[said]) return R2_PRESENCE[said];
  if (_r2.dated) return 'gone';
  const b = _r2Month(f.last_seen);
  return b != null && b >= _r2.globalHi ? 'live' : 'gone';
}
// The month a value left, read again without it or its page gone: that of
// the proof, not of its last sight, which can be years before.
function _r2LeftMonth(f) { return _r2IsRemoved(f) || _r2State(f) === 'page_gone' ? _r2Month((f.metadata && f.metadata.presence_at) || f.last_seen) : null; }
// The capture that settles the state, as a link: one of those read, or an
// address of the archive this scan did not read.
function _r2Proof(f) {
  const p = f.metadata && f.metadata.proof;
  if (typeof p === 'number') { const c = _r2.job && _r2.job.pages && _r2.job.pages[p - 1] ? _r2PageAt(p) : null; return c ? c.href : ''; }
  return typeof p === 'string' ? p : '';
}
// The state in a sentence, with its dates.
function _r2StateSay(f) {
  if (_r2IndexOnly(f)) return t('rp.index_only.say');
  const m = f.metadata || {}, st = _r2State(f), at = m.presence_at || '';
  if (!at) return t(R2_STATE[st].tip);
  // Read again without the value, but not to the end of what the archive
  // holds: missing then, and nothing is proved of since.
  const seen = _r2PagesOf(f).reduce((k, p) => (p.ts > k ? p.ts : k), ''), on = at.replace(/-/g, ''), last = seen.slice(0, 8);
  let key = st;
  // The capture of the proof shows the value when its number is among the
  // value's pages; without one, a reading later than every sighting does not.
  // A value on several pages can be seen on another after that date.
  if (st === 'unread' && !(typeof m.proof === 'number' ? _r2PagesOf(f).some(p => p.n === m.proof) : !(seen && on > last))) key = seen && on < last ? 'unread_elsewhere' : 'unread_missing';
  else if (st === 'live' && seen && last > on) key = 'live_elsewhere';
  else if (st === 'page_gone' && _r2GoneOld()) key = 'page_gone_old';
  const say = t('pres.say.' + key) + (m.quiet_pages ? ' ' + t('pres.say.quiet_pages').replace('{q}', nfmt(m.quiet_pages)) : '');
  return _plural(say.replace('{l}', f.last_seen || '').replace('{d}', at).replace('{n}', nfmt(m.unread || 0)));
}
function _r2ApplyPresence(list) {
  const p = report2State.presence;
  return p === 'all' ? list : list.filter(f => _r2State(f) === p);
}
// Up to extractor 2 (extractor/version.py), a redirect from its own address
// also made a page gone: a report made then, reopened or imported, says so.
const R2_GONE_BY_ERROR_SINCE = 3;
function _r2GoneOld() { return !(((_r2.info && _r2.info.scanMeta) || {}).extractor >= R2_GONE_BY_ERROR_SINCE); }
// A level by its word in the reader's language; the key stays LEAK, PIVOT...
function _tierName(tier) { return t('lvl.' + String(tier).toLowerCase()); }
// Every state a value can be in, in the order of the rail: its shape, its word,
// what it means, its rank in a sort. R2_STATE_WORDS holds the words the search
// takes for each; _r2State() decides which one a value is in.
const R2_STATE = {
  live: { cls: 'present', label: 'rp.st.live', tip: 'pres.live_t', rank: 4 },
  quiet: { cls: 'quiet', label: 'rp.st.quiet', tip: 'pres.quiet_t', rank: 2 },
  removed: { cls: 'removed', label: 'rp.st.removed', tip: 'pres.removed_t', rank: 0 },
  page_gone: { cls: 'pagegone', label: 'rp.st.page_gone', get tip() { return _r2GoneOld() ? 'pres.page_gone_old_t' : 'pres.page_gone_t'; }, rank: 1 },
  unread: { cls: 'unread', label: 'rp.st.unread', tip: 'pres.unread_t', rank: 3 },
  gone: { cls: 'undet', label: 'rp.st.gone', tip: 'pres.gone_t', rank: 5 },
};
function _r2StateTag(f) {
  const s = R2_STATE[_r2State(f)];
  return `<span class="st-word is-${s.cls}" title="${escAttr(_r2StateSay(f))}"><span class="glyph glyph-${s.cls}" aria-hidden="true"></span>${esc(t(s.label))}</span>`;
}

/* The period filters, it does not dim: a value stays when the span it was seen
   over meets the chosen years. The old time scrubber only faded rows, so a
   copy, an export and the counts still carried every value. A value without
   dates is left out while a period is set: nothing says when it was there. */
function _r2InPeriod(f) {
  const p = report2State.period;
  if (!p) return true;
  const a = _r2Month(f.first_seen), b = _r2Month(f.last_seen);
  if (a == null) return false;
  return a <= p.to * 12 + 11 && (b == null ? a : b) >= p.from * 12;
}
function report2SetPeriod(from, to) {
  const lo = Math.floor(_r2.globalLo / 12), hi = Math.floor(_r2.globalHi / 12);
  from = parseInt(from, 10); to = parseInt(to, 10);
  if (!isFinite(from) || !isFinite(to)) report2State.period = null;
  else {
    if (from > to) [from, to] = [to, from];
    report2State.period = (from <= lo && to >= hi) ? null : { from, to };
  }
  report2State.rows = {};
  report2Render();
  _r2SyncUrl(true);
}
function report2PeriodFromMenu() {
  const a = document.getElementById('r2-period-from'), b = document.getElementById('r2-period-to');
  if (a && b) report2SetPeriod(a.value, b.value);
}

// The values a highlight names, by its place in the report; null when it
// names none, and then covers its whole category.
function _r2PickOf(i) {
  const h = (_r2.highlights || [])[i], cat = h ? _r2HighlightCat(h) : null;
  return cat && _r2.byCat.has(cat) && Array.isArray(h.values) && h.values.length
    ? { i, title: h.title || '', key: h.key, params: h.params, cat, values: new Set(h.values.map(String)) } : null;
}
function _r2PickFromUrl() {
  const s = report2State;
  if (s.hl == null) return;
  const pick = _r2PickOf(s.hl);
  s.pick = pick && pick.cat === s.openCat ? pick : null;
  s.hl = null;
}
// A highlight shown in the table: exactly the values it names.
function report2Pick(i) {
  const h = (_r2.highlights || [])[i];
  if (!h) return;
  const cat = _r2HighlightCat(h);
  if (!cat || !_r2.byCat.has(cat)) return;
  report2State.openCat = cat;
  report2State.tier = null;
  report2State.filter = ''; report2State.filterCat = null; report2State.filterTier = null;
  report2State.pick = _r2PickOf(i);
  report2State.view = 'cats';
  report2State.rows = {};
  report2Render();
  _r2SyncUrl(true);
  document.getElementById('r2-query')?.scrollIntoView({ block: 'start' });
  // The summary was drawn again: the table it opened on takes the focus.
  _r2Refocus(null, '#r2-main .r2-name');
}

/* What narrows the report at this moment, for the list, the tokens, the rail
   and the address to say the same thing. While the filter holds text it
   searches the whole report: the category, the tier or the highlight that was
   open is put aside until the text is gone, and only what was chosen since
   (filterCat, filterTier) narrows the matches. */
function _r2InForce() {
  const s = report2State, q = !!_r2Query();
  const cat = q ? (s.filterCat && _r2CatOk(s.filterCat) ? s.filterCat : null) : (s.openCat && s.openCat !== '__all__' ? s.openCat : null);
  return { cat, tier: cat ? null : (q ? s.filterTier : s.tier) || null, pick: q ? null : s.pick };
}
// The one list every count, copy, export and table reads: presence, then
// period, then a highlight's values, then the text filter, sorted.
function _r2CatList(cat) { return _r2Sort(_r2CatRows(cat)); }
function _r2CatRows(cat) {
  const all = _r2ApplyPresence(_r2.byCat.get(cat) || []);
  const ok = _r2Query() ? _r2Matcher() : null;
  const on = _r2InForce().pick, pick = on && on.cat === cat ? on.values : null;
  return all.filter(f => _r2InPeriod(f)
    && (!pick || pick.has(f.value) || (f.metadata && typeof f.metadata === 'object' && pick.has(_v2ValueBefore(cat, f.metadata))))
    && (!ok || ok(f)));
}
// The categories the current view lists, and their rows in order.
function _r2List() {
  const s = report2State, { cat, tier } = _r2InForce();
  const cats = cat ? [cat] : tier ? _r2.found.filter(c => _r2Tier(c) === tier) : _r2.found;
  let rows = [];
  for (const c of cats) rows = rows.concat(cats.length > 1 && s.sort.col !== 'level' ? _r2CatRows(c) : _r2CatList(c));
  // A group opened lists the rows at its level: what the LEAK heading counts.
  if (tier) rows = rows.filter(_r2RowAtGroup);
  // Several categories: sorted as one list when a column is chosen. By level,
  // the values a highlight points at come first, and within a level category
  // after category (each already in its own order).
  if (cats.length > 1) {
    if (s.sort.col !== 'level') rows = _r2Sort(rows);
    else {
      const at = new Map(cats.map((c, i) => [c, i]));
      const dir = s.sort.dir === 'desc' ? -1 : 1;
      rows = rows.slice().sort((a, b) => (_r2Rank(a) - _r2Rank(b)) * dir || at.get(a.category) - at.get(b.category));
    }
  }
  return { cats, rows, single: cats.length === 1 ? cats[0] : null };
}
// What a row of the table is sorted by.
function _r2SortKey(f, col) {
  switch (col) {
    case 'value': return f.value.toLowerCase();
    case 'cat': return _r2TierRank(f.category) * 100 + _r2.found.indexOf(f.category);
    case 'state': return R2_STATE[_r2State(f)].rank;
    case 'first': return f.first_seen || '';
    case 'last': return f.last_seen || '';
    case 'src': return _r2SrcDate(f) || '';
    case 'note': { const k = _r2NoteCol(f.category); return k ? _r2NoteText(f, k).toLowerCase() : ''; }
    case 'page': return _r2Read.pages(f)[0] || '';
    default: return _r2Captures(f);   // the number the column shows
  }
}
/* By level, the default order and the one no column shows: the values a highlight points at first, by their level
   (each finding's own, from the highlights), then the most frequent. A
   category's tier is the strongest of its values, so a category of 471 asset
   files sits under LEAK for two sensitive paths: those two come first in it.
   The level orders the rows; it is still not written on them. */
function _r2Rank(f) { return TIERS.indexOf(_r2Level(f.severity) || 'BACKGROUND'); }
function _r2Sort(list) {
  const s = report2State.sort || { col: 'level', dir: 'asc' };
  const dir = s.dir === 'desc' ? -1 : 1;
  if (s.col === 'level') return list.slice().sort((a, b) => (_r2Rank(a) - _r2Rank(b)) * dir || (b.occurrences || 1) - (a.occurrences || 1));
  return list.slice().sort((a, b) => {
    const x = _r2SortKey(a, s.col), y = _r2SortKey(b, s.col);
    // A value without the date sorted on goes last, whichever the direction.
    if (x === '' && y !== '') return 1;
    if (y === '' && x !== '') return -1;
    return (x < y ? -1 : x > y ? 1 : 0) * dir || (b.occurrences || 1) - (a.occurrences || 1);
  });
}
function report2Sort(col) {
  if (!R2_SORTS.includes(col)) return;
  const s = report2State.sort;
  // A first click sorts the way a reader expects of that column: text and
  // dates from the start, counts from the most.
  const first = col === 'occ' ? 'desc' : 'asc';
  report2State.sort = s.col === col ? { col, dir: s.dir === 'asc' ? 'desc' : 'asc' } : { col, dir: first };
  report2State.rows = {};
  report2RenderMain();
  _r2SyncUrl(true);
  const th = document.querySelector(`#r2-main th[data-col="${col}"] .th-sort`);
  if (_r2FocusLost()) (th && th.offsetParent && getComputedStyle(th.closest('thead')).position !== 'absolute' ? th : document.getElementById('r2-sort'))?.focus();
}

// The archive date of the capture a value was read on, "YYYY-MM-DD".
/* ---- Common Crawl in a report ----
   A scan that read Common Crawl says, value by value, which archive saw it
   (finding.sources): a small W or CC beside the value, the detail by archive
   in the panel. */
function _r2CcScan(m) {
  m = m || (_r2.info && _r2.info.scanMeta) || {};
  return (Array.isArray(m.sources) && m.sources.includes('commoncrawl')) || m.source === 'commoncrawl' || m.source === 'both';
}
const CC_ARCHIVES = [['wayback', 'W', 'cc.src.wayback'], ['commoncrawl', 'CC', 'cc.src.commoncrawl']];
function _r2SrcBadges(f) {
  if (!_r2.cc) return '';
  const by = (f.metadata && f.metadata.sources) || {};
  return CC_ARCHIVES.filter(([k]) => by[k]).map(([k, abbr, label]) => {
    const s = by[k];
    const said = `${t(label)}: ${s.first_seen || '…'} → ${s.last_seen || '…'}, ${t(s.occurrences === 1 ? 'cc.caps1' : 'cc.caps').replace('{n}', nfmt(s.occurrences || 0))}`;
    return `<span class="src-b src-b-${k}" title="${escAttr(said)}" aria-label="${escAttr(said)}">${abbr}</span>`;
  }).join('');
}
function _r2SrcDetail(f) {
  if (!_r2.cc) return '';
  const by = (f.metadata && f.metadata.sources) || {};
  const rows = CC_ARCHIVES.filter(([k]) => by[k]).map(([k, abbr, label]) => {
    const s = by[k];
    return `<div><dt><span class="src-b src-b-${k}" aria-hidden="true">${abbr}</span> ${esc(t(label))}</dt>`
      + `<dd>${esc((s.first_seen || '…') + ' → ' + (s.last_seen || '…'))}, ${esc(t(s.occurrences === 1 ? 'cc.caps1' : 'cc.caps').replace('{n}', nfmt(s.occurrences || 0)))}</dd></div>`;
  }).join('');
  return rows ? `<h3 class="fd-srcs">${esc(t('cc.by_archive'))}</h3><dl class="r2-facts fd-facts">${rows}</dl>` : '';
}
// The scan details of a scan that read Common Crawl.
function _r2CcDetails(m) {
  const cc = (m && m.commoncrawl) || null;
  if (!cc) return [];
  const rows = [];
  if (Array.isArray(m.sources)) rows.push([t('cc.d.read'), m.sources.map(s => t('cc.src.' + s)).join(', ')]);
  if (cc.pages_scraped != null) rows.push([t('cc.d.pages'), nfmt(cc.pages_scraped) + (cc.selected != null ? ' / ' + nfmt(cc.selected) : '')]);
  if (cc.pages_failed) {
    const why = Object.entries(cc.failures || {}).map(([k, v]) => k + ' ' + nfmt(v)).join(', ');
    rows.push([t('cc.d.failed'), nfmt(cc.pages_failed) + (why ? ' (' + why + ')' : '')]);
  }
  if (cc.dropped_as_duplicate) rows.push([t('cc.d.dups'), nfmt(cc.dropped_as_duplicate)]);
  const req = Object.fromEntries(Object.entries(cc.requests || {}).filter(([, v]) => Number(v) > 0));
  if (Object.keys(req).length) rows.push([t('cc.d.requests'), Object.entries(req).map(([k, v]) => k + ' ' + nfmt(v)).join(', ')]);
  if (cc.request_budget != null) rows.push([t('cc.d.budget'), (cc.request_budget ? nfmt(cc.request_budget) : t('cc.d.nobudget')) + (cc.budget_exhausted ? ' · ' + t('cc.d.spent') : '')]);
  if (cc.partial) rows.push([t('cc.d.partial'), _ccStoppedText(cc.stopped)]);
  return rows;
}
// An archive of a scan of both that could not be read, and what made the report.
function _r2SourcesFailed(m) {
  const f = (m && m.sources_failed) || {};
  return Object.entries(f).map(([k, code]) => t('cc.failed').replace('{a}', t('cc.src.' + k)).replace('{why}', _failureText(code))).join(' ');
}
function _ccSearchNote() {
  const m = (_r2.info && _r2.info.scanMeta) || {};
  return m.commoncrawl && m.commoncrawl.searchable === false ? `<div class="ps-note">${esc(t('cc.search'))}</div>` : '';
}

function _r2SrcDate(f) {
  const u = f.metadata && f.metadata.source_url;
  const m = u && /\/web\/(\d{4})(\d{2})(\d{2})/.exec(u);
  return m ? `${m[1]}-${m[2]}-${m[3]}` : null;
}

// Compact counts over the table + the presence filter.
function report2RenderSummary() {
  const el = document.getElementById('r2-summary');
  if (!el) return;
  const fk = _r2FocusKey();
  const nf = _r2.findings.length;
  const shown = _r2List().rows.length;
  const said = t('rp.shown').replace('{n}', nfmt(shown)).replace('{m}', nfmt(nf));
  el.textContent = said;
  _r2Announce(said);
  _r2Refocus(fk);
}
/* Said by the one live region of the report (#r2-live), a node that lives
   as long as the page: a status region drawn together with its text, as
   the count and the line of the filter were, is in general not announced.
   Only a change is said, and nothing while a report is being opened. */
let _r2Said = '';
let _r2Quiet = false;
function _r2Announce(text) {
  const live = document.getElementById('r2-live');
  if (!live || text === _r2Said) return;
  _r2Said = text;
  live.textContent = _r2Quiet ? '' : text;
}
// An open menu (<details class="wt-menu">) closes on Escape, on an outside
// click and once one of its items is chosen. The focus that was in it goes
// back to its button: it went with the item, to the top of the page.
function wtMenuDismiss(ev) {
  document.querySelectorAll('details.wt-menu[open]').forEach(d => {
    if (ev.type === 'keydown' ? ev.key === 'Escape' : (!d.contains(ev.target) || ev.target.closest('.wt-menu-pop :is(a, .wt-menu-b)'))) {
      const inside = d.contains(document.activeElement);
      d.open = false;
      if (ev.type === 'keydown' || inside) d.querySelector('summary')?.focus();
    }
  });
}
document.addEventListener('click', wtMenuDismiss);
document.addEventListener('keydown', wtMenuDismiss);
// And when the keyboard leaves it: open, it covered the list Tab went on in.
// A choice that draws the menu again gives the focus back inside it.
document.addEventListener('focusin', (e) => {
  document.querySelectorAll('details.wt-menu[open]').forEach(d => { if (!d.contains(e.target)) d.open = false; });
});

function report2SetPresence(v) { report2State.presence = v === report2State.presence ? 'all' : v; report2State.rows = {}; report2Render(); _r2SyncUrl(true); }

/* The filters in force, each one a token that removes it, and a way to drop
   them all. They were spread over a field, four tabs and a slider, and
   nothing showed them together. */
function report2RenderTokens() {
  const box = document.getElementById('r2-tokens');
  if (!box) return;
  const fk = _r2FocusKey();
  const s = report2State, out = [];
  const tok = (k, v, kind) => out.push(`<button type="button" class="token" data-fk="tok:${kind}" onclick="report2DropToken(${jsArg(kind)})" aria-label="${escAttr(t('rp.remove_filter').replace('{f}', () => k + ' ' + v))}"><span class="token-k">${esc(k)}</span>${esc(v)}${icon('x')}</button>`);
  const on = _r2InForce();
  if (on.cat) tok(t('rp.tok.cat'), catLabel(on.cat), 'cat');
  if (on.tier) tok(t('rp.tok.tier'), _tierName(on.tier), 'tier');
  if (on.pick) tok(t('rp.tok.pick'), _r2Short(_r2HlText(on.pick, 'title'), 60), 'pick');
  if (s.presence !== 'all') tok(t('rp.tok.state'), t(R2_STATE[s.presence].label), 'state');
  if (s.period) tok(t('rp.tok.period'), s.period.from === s.period.to ? String(s.period.from) : s.period.from + '–' + s.period.to, 'period');
  box.hidden = !out.length;
  box.innerHTML = out.join('') + (out.length > 1 ? `<button type="button" class="btn btn-ghost btn-sm" data-fk="tok:all" onclick="report2DropToken('all')">${esc(t('rp.clear_all'))}</button>` : '');
  _r2Refocus(fk);
}
// A token removes its filter. The token is gone with it: the focus moves to
// the token now in its place, or to the filter field when none is left.
function report2DropToken(kind) {
  const box = document.getElementById('r2-tokens');
  const was = box ? [...box.querySelectorAll('.token')].findIndex(b => b.dataset.fk === 'tok:' + kind) : -1;
  const s = report2State;
  if (kind === 'cat') report2OpenCat('__all__');
  else if (kind === 'tier') report2OpenTier(_r2InForce().tier);
  else if (kind === 'pick') report2ClearPick();
  else if (kind === 'state') report2SetPresence('all');
  else if (kind === 'period') report2SetPeriod();
  else if (kind === 'all') report2ClearAll();
  else return;
  if (!_r2FocusLost()) return;
  const left = box ? box.querySelectorAll('.token') : [];
  _r2Refocus(null, left.length ? left[Math.min(Math.max(was, 0), left.length - 1)] : '#r2-filter');
}
function report2ClearPick() { report2State.pick = null; report2State.rows = {}; report2Render(); _r2SyncUrl(true); }
function report2ClearAll() {
  const s = report2State;
  s.openCat = '__all__'; s.tier = null; s.pick = null; s.filter = ''; s.filterCat = null; s.filterTier = null;
  s.presence = 'all'; s.period = null; s.rows = {};
  report2Render();
  _r2SyncUrl(true);
  _r2Refocus(null, '#r2-filter');
}

// The period menu: two years, the span of the report by default.
function report2RenderPeriod() {
  const host = document.getElementById('r2-period');
  if (!host) return;
  const lo = Math.floor(_r2.globalLo / 12), hi = Math.floor(_r2.globalHi / 12);
  const dated = _r2.findings.some(f => _r2Month(f.first_seen) != null);
  host.hidden = !dated;
  if (!dated) return;
  const p = report2State.period;
  const fk = _r2FocusKey();
  const label = p ? (p.from === p.to ? String(p.from) : p.from + '–' + p.to) : '';
  const opts = (sel) => { let o = ''; for (let y = lo; y <= hi; y++) o += `<option value="${y}"${y === sel ? ' selected' : ''}>${y}</option>`; return o; };
  host.querySelector('summary').innerHTML = `${icon('calendar')} ${label ? `<span class="sr-only">${esc(t('rp.period'))}</span> ${esc(label)}` : esc(t('rp.period'))} ${icon('chevron-down', 'ic-sm wt-menu-caret')}`;
  host.querySelector('.wt-menu-pop').innerHTML =
    `<p class="r2-period-h">${esc(t('rp.period.h'))}</p>`
    + `<div class="r2-period-row"><label class="label">${esc(t('rp.period.from'))}<select id="r2-period-from" class="input" onchange="report2PeriodFromMenu()">${opts(p ? p.from : lo)}</select></label>`
    + `<label class="label">${esc(t('rp.period.to'))}<select id="r2-period-to" class="input" onchange="report2PeriodFromMenu()">${opts(p ? p.to : hi)}</select></label></div>`
    + (p ? `<button type="button" class="btn btn-sm" onclick="report2PeriodReset()">${esc(t('rp.period.reset'))}</button>` : '');
  _r2Refocus(fk);
}
// The reset button is gone once it has done its work: the first list of the
// menu takes the focus.
function report2PeriodReset() {
  report2SetPeriod();
  _r2Refocus(null, '#r2-period-from');
}

/* ---- The reader's display (display.js) ----
   The stylesheet reads the choices on <html>; only the rows are drawn again,
   for their columns. The menu stays open: one tries, looks, tries again. */
function report2DisplayForm() {
  const box = document.getElementById('r2-dsp');
  if (!box) return;
  box.innerHTML = Display.form(t);
  Display.bind(box);
}
Display.onChange(() => {
  if (!_r2.job || !document.getElementById('view-results')?.classList.contains('active')) return;
  if (report2State.view === 'cats') report2RenderMain();
  // An open detail that no longer covers the page lets go of the keyboard.
  const drawer = document.getElementById('finding-drawer');
  if (drawer && drawer.classList.contains('open')) { _releaseFocusTrap(drawer); document.getElementById('fd-backdrop')?.classList.remove('open'); }
  _r2MeasureQuery();
});

const R2_VIEWS = [['r2-vbtn-cats', 'cats'], ['r2-vbtn-cards', 'cards'], ['r2-vbtn-activity', 'activity'], ['r2-vbtn-urls', 'urls'], ['r2-vbtn-text', 'text'], ['r2-vbtn-changes', 'changes'], ['r2-vbtn-marks', 'marks']];
// The views that need the server: an offline copy has no tab for them (styles.css).
const R2_ONLINE = ['text', 'changes'];
function report2Render() {
  const fk = _r2FocusKey();
  // Sync the view toggle buttons: one tab in the Tab order, the selected
  // one, the others reached with the arrows (report2ViewKey).
  R2_VIEWS.forEach(([id, v]) => {
    const b = document.getElementById(id);
    if (!b) return;
    const on = report2State.view === v;
    b.classList.toggle('active', on); b.setAttribute('aria-selected', String(on));
    b.tabIndex = on ? 0 : -1;
    if (on) document.getElementById('r2-main')?.setAttribute('aria-labelledby', id);
  });
  // The inventory is a list of its own: the search, the period and the tokens
  // of the findings step aside while it is open, and the rail holds its own
  // filters. An offline copy has no list to filter.
  document.getElementById('report2')?.classList.toggle('is-urls', report2State.view === 'urls');
  document.getElementById('report2')?.classList.toggle('is-norail', report2State.view === 'urls' && (IS_EXPORT || !(_urlsMeta() || {}).available));
  document.getElementById('report2')?.classList.toggle('is-alone', ['text', 'marks', 'changes', 'cards'].includes(report2State.view));
  const ps = document.getElementById('r2-pagesearch');
  if (ps) ps.hidden = report2State.view !== 'text';
  if (ps && !ps.hidden && !(document.getElementById('pagesearch-input').value || '').trim()) document.getElementById('pagesearch-results').innerHTML = Hints.pageText();
  const nMarks = document.getElementById('r2-nmarks');
  if (nMarks) nMarks.textContent = (_r2.highlights || []).filter(h => h && h.title).length || '';
  const fi = document.getElementById('r2-filter');
  if (fi && fi.value !== report2State.filter) fi.value = report2State.filter;
  _r2FilterClearShown();
  report2RenderStrata();
  report2RenderSummary();
  report2RenderTokens();
  report2RenderPeriod();
  report2RenderRail();
  report2RenderMain();
  report2RenderSelbar();
  _r2MeasureQuery();
  _reportTabTitle();
  _r2Refocus(fk);
}
// The arrows, Home and End move between the three views, as in any tab list.
function report2ViewKey(ev) {
  const keys = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 };
  if (!(ev.key in keys) && ev.key !== 'Home' && ev.key !== 'End') return;
  ev.preventDefault();
  const views = R2_VIEWS.filter(([, v]) => !(IS_EXPORT && R2_ONLINE.includes(v)));
  const i = views.findIndex(([, v]) => v === report2State.view);
  const n = views.length;
  const j = ev.key === 'Home' ? 0 : ev.key === 'End' ? n - 1 : (i + keys[ev.key] + n) % n;
  report2SetView(views[j][1]);
  document.getElementById(views[j][0])?.focus();
}

/* ---- Where the keyboard was ----
   Most controls of the report are drawn again, through innerHTML, by the
   action they start: a filter chip, a presence tab, a period list, the
   button of the summary. The browser then sends the focus back to <body>
   and the next Tab starts again from the top of the page (WCAG 2.4.3).
   Each such control carries a stable key (data-fk) or an id; a render notes
   the key of the focused control before it draws, and gives the focus back
   to the control of the same key after, if the focus was lost meanwhile.
   A control that is gone after its own action (a "show all" button) says
   where the focus goes instead, where it is handled. */
function _r2FocusKey() {
  const a = document.activeElement;
  if (!a || a === document.body || !a.closest) return null;
  const k = a.closest('[data-fk]');
  if (k) return k.getAttribute('data-fk');
  return a.id ? '#' + a.id : null;
}
function _r2FocusLost() {
  const a = document.activeElement;
  return !a || a === document.body || !a.isConnected;
}
function _r2Focus(el) {
  if (!el) return false;
  try { el.focus({ preventScroll: true }); } catch (_) { try { el.focus(); } catch (_e) { return false; } }
  return document.activeElement === el;
}
// Keys are written by this file only ([a-z0-9:_-], see data-fk below).
function _r2FkEl(key) {
  if (!key) return null;
  if (key[0] === '#') return document.getElementById(key.slice(1));
  return /^[A-Za-z0-9:_-]+$/.test(key) ? document.querySelector(`[data-fk="${key}"]`) : null;
}
function _r2Refocus(key, fallback) {
  if (!_r2FocusLost()) return;
  const el = _r2FkEl(key);
  if (el && !el.disabled && _r2Focus(el)) return;
  if (!fallback) return;
  const alt = typeof fallback === 'string' ? document.querySelector(fallback) : fallback;
  if (alt && alt.tabIndex < 0 && !alt.matches('a[href], button, input, select, textarea, summary')) alt.tabIndex = -1;
  _r2Focus(alt);
}
// The query bar is sticky and its height changes with its tokens: the rail
// and the head of the table stick just under it.
function _r2MeasureQuery() {
  const q = document.getElementById('r2-query'), r = document.getElementById('report2');
  if (q && r && q.offsetHeight) document.documentElement.style.setProperty('--q-h', q.offsetHeight + 'px');
  _r2ViewsEdge(true);
}
/* On a phone the views run past the edge of the screen: the side that holds
   more of them fades out (styles.css). `show` brings the open one into view,
   after a render; a finger scrolling them is left alone. */
function _r2ViewsEdge(show) {
  const box = document.querySelector('#r2-query .r2-views');
  if (!box || !box.clientWidth) return;
  const on = show && box.querySelector('.r2-vbtn.active');
  if (on) {
    const a = on.offsetLeft - box.offsetLeft, b = a + on.offsetWidth;
    if (a < box.scrollLeft + 40 || b > box.scrollLeft + box.clientWidth - 40) box.scrollLeft = Math.max(0, a - (box.clientWidth - on.offsetWidth) / 2);
  }
  box.classList.toggle('more-l', box.scrollLeft > 2);
  box.classList.toggle('more-r', box.scrollLeft + box.clientWidth < box.scrollWidth - 2);
}
// Whatever changes the height of the bar: a report just shown, a window made
// narrower, the detail opened beside it.
if (typeof ResizeObserver === 'function' && document.getElementById('r2-query')) {
  new ResizeObserver(_r2MeasureQuery).observe(document.getElementById('r2-query'));
  document.querySelector('#r2-query .r2-views')?.addEventListener('scroll', () => _r2ViewsEdge(), { passive: true });
  // The words take another width once their font is there.
  document.fonts?.ready.then(() => _r2ViewsEdge(true));
}
window.addEventListener('resize', _debounce(_r2MeasureQuery, 150));

function _r2HighlightCat(h) {
  const c = String(h.category || '').replace(/_public$/, '');
  if (c === 'outreach') return _r2.byCat.has('social_profiles') ? 'social_profiles' : 'outgoing_links';
  return c;
}
/* ---- The strata: the site over time, and the control of the period ----
   Drawn from the rows the filters leave (all but the period, which is
   veiled), on the axis and with the colours of the whole scan. Under it, a
   mark for each month where a leak first appears among those rows. */
let _r2Strata = { of: null, key: null };
// The last months of a scan are thin by construction: a value counts as on
// record until the last capture that shows it, and most pages have not been
// captured again yet. Drawn fainter.
function _strataTail(m) { return Math.min(12, Math.round(m.n * 0.06)); }
function _strataTip(a) {
  const l = a.layer;
  const span = !l ? '' : l.to - l.from >= 11 ? String(Math.floor(l.from / 12)) : firstMonthStr(l.from) + (l.to > l.from ? ' → ' + firstMonthStr(l.to) : '');
  return `<span class="st-tip-h">${esc(_monthName(firstMonthStr(a.month)))}</span>`
    + `<span>${esc(t('st.tip.alive').replace('{n}', nfmt(a.onRecord)))}</span>`
    + `<span>${esc(t('st.tip.up').replace('{n}', nfmt(a.appeared)).replace('{y}', a.year))}</span>`
    + (l ? `<span>${esc(t('st.tip.layer').replace('{y}', span).replace('{a}', nfmt(l.left)).replace('{b}', nfmt(l.size)))}</span>` : '');
}
function _r2StrataRows() {
  const s = report2State, p = s.period;
  s.period = null;
  try { return _r2List().rows; } finally { s.period = p; }
}
function report2RenderStrata() {
  const box = document.getElementById('r2-strata');
  if (!box) return;
  if (report2State.view === 'urls') { _urlsYears(box); return; }
  const rows = _r2StrataRows();
  const p = report2State.period;
  // Drawn again only when what it shows changed: a sort, a tick or a scroll
  // must not touch it.
  const key = [rows.length, rows.length ? _r2.idx.get(rows[0]) : -1, _r2UrlQuery().replace(/(^|&)sort=[^&]*/, ''), p && p.from, p && p.to, LANG].join('|');
  if (_r2Strata.of === _r2.findings && _r2Strata.key === key) return;
  const fresh = _r2Strata.of !== _r2.findings;
  _r2Strata = { of: _r2.findings, key };
  const m = _r2.globalHi > _r2.globalLo
    ? Strata.compute(rows.map(f => ({ a: _r2Month(f.first_seen), b: _r2Month(f.last_seen) })), { lo: _r2.globalLo, hi: _r2.globalHi }) : null;
  box.hidden = !m;
  if (!m) { box.innerHTML = ''; return; }
  const by = new Map();
  for (const f of rows) if (_r2RowTier(f) === 'LEAK') { const a = _r2Month(f.first_seen); if (a != null) by.set(a, (by.get(a) || 0) + 1); }
  // A mark lists by a search, which a highlight open does not narrow: under
  // one, it would count rows it does not list. No marks then.
  const lane = _r2InForce().pick ? null : [...by].sort((x, y) => x[0] - y[0]).map(([mi, n]) => ({ m: mi, n,
    title: t(n === 1 ? 'st.leak1' : 'st.leaks').replace('{n}', nfmt(n)).replace('{m}', _monthName(firstMonthStr(mi))) }));
  // What the site ran on, when it changed: named under the drawing, each name
  // a filter on its years. A history without a cut says nothing.
  const eras = _r2Eras().map(e => {
    const y0 = Math.floor(e.from / 12), y1 = Math.floor(e.to / 12);
    return { ...e, y0, y1, on: !!p && p.from === y0 && p.to === y1,
      title: t('st.era').replace('{n}', () => e.name).replace('{a}', _monthName(firstMonthStr(e.from))).replace('{b}', _monthName(firstMonthStr(e.to))) + '. ' + t('st.era_f') };
  });
  // The highest month, said once: the scale of the drawing.
  const peak = m.peak.n ? `<span class="st-peak">${esc(t('st.peak').replace('{n}', nfmt(m.peak.n)).replace('{m}', _monthName(firstMonthStr(m.peak.month))))}</span>` : '';
  box.innerHTML = `<div class="st-head"><h2>${esc(t('st.title'))}</h2>${peak}<p><span class="if-mouse">${esc(t('st.how'))}</span><span class="if-touch">${esc(t('st.tap'))}</span></p></div>`
    + Strata.html(m, {
      lane, laneTitle: t('st.lane'), eras, tail: _strataTail(m), period: p, enter: fresh && _motionOk(),
      aria: t('st.aria').replace('{a}', _monthName(firstMonthStr(m.lo))).replace('{b}', _monthName(firstMonthStr(m.hi))).replace('{n}', nfmt(m.count)),
    });
  const pick = (y0, y1) => { const q = report2State.period; if (q && q.from === y0 && q.to === y1) report2SetPeriod(); else report2SetPeriod(y0, y1); };
  Strata.bind(box, m, { tip: _strataTip,
    onMark: _r2LeakMark,
    // The same years again lift the choice.
    onEra: (k) => { const e = eras[k]; if (e) pick(e.y0, e.y1); }, onPick: pick });
}
// A mark under the strata pressed: the leaks first seen that month, among
// the rows it counted. The year of the mark kept every leak on record then.
function _r2LeakMark(mi) {
  _r2KeepOpen();
  report2State.period = null; report2State.view = 'cats';
  report2AddQuery('level:leak new:' + firstMonthStr(mi));
}
// The parts of the history of the site (eras.js), worked out once.
function _r2Eras() {
  return _r2.eras || (_r2.eras = Eras.of(_r2.findings, { domain: _r2PivotCtx().domain, meta: _r2.info && _r2.info.scanMeta, page: (f) => _r2Read.pages(f)[0] || '' }).filter(e => e.names.length));
}
// Values on record per year: how many of the report's values were seen at
// some point of each year. The archive's own captures per year are not in a
// report (an addition to the server, A5 in the audit), so this is what the
// card can honestly draw: a year without a single value is hatched. A value
// whose page is gone is counted apart from one read again without it.
function _r2YearCounts(rows) {
  const lo = Math.floor(_r2.globalLo / 12), hi = Math.floor(_r2.globalHi / 12);
  const n = Math.max(1, hi - lo + 1);
  const alive = new Array(n).fill(0), up = new Array(n).fill(0), down = new Array(n).fill(0), gone = new Array(n).fill(0);
  for (const f of rows) {
    const a = _r2Month(f.first_seen);
    if (a == null) continue;
    const b = _r2Month(f.last_seen);
    const ya = Math.floor(a / 12) - lo, yb = Math.floor((b == null ? a : b) / 12) - lo;
    for (let y = Math.max(0, ya); y <= Math.min(n - 1, yb); y++) alive[y] += 1;
    if (ya >= 0 && ya < n) up[ya] += 1;
    const left = _r2LeftMonth(f), yd = left == null ? -1 : Math.floor(left / 12) - lo;
    if (yd >= 0 && yd < n) (_r2IsRemoved(f) ? down : gone)[yd] += 1;
  }
  return { lo, hi, n, alive, up, down, gone };
}
/* A scan cut short by its download time: how many of the chosen pages it
   read, why it stopped, and what reads the rest, in plain words. The
   selection is what the reader chose, not everything archived: "187 of 514
   archived pages" read as if the archive held 514. The reason comes from
   the scan's own record of archive.org (meta.archive.paused_seconds). */
function _partialScanText(m) {
  const ana = m.snapshots_analyzed || 0;
  const read = (typeof m.pages_attempted === 'number') ? m.pages_attempted : (m.pages_scraped || 0);
  if (!m.truncated || !ana || read >= ana || m.truncation_reason === 'extract_budget') return '';
  const n = x => `<b>${esc(nfmt(x))}</b>`;
  const budget = Math.round(((m.timings || {}).download_seconds || 0) / 60);
  const paused = Math.round(((m.archive || {}).paused_seconds || 0) / 60);
  const slowed = budget > 0 && paused >= Math.max(1, budget * 0.3);
  const left = ana - read;
  return t('rp.partial.h').replace('{a}', n(read)).replace('{b}', n(ana))
    + ' ' + (slowed
      ? t('rp.partial.slow').replace('{p}', esc(String(paused))).replace(/\{m\}/g, esc(String(budget)))
      : (budget ? t('rp.partial.time').replace(/\{m\}/g, esc(String(budget))) : ''))
    + ' ' + t('rp.partial.more').replace('{c}', n(left));
}
/* A highlight in the reader's language. Each one carries the key of the rule
   that gave it and the params of its title (count, a domain, lists of
   types...): another language writes the title from its own template of
   that key, and the tip of that key. A key this build does not know, or a
   scan from before keys, keeps the server's English. The detail is a few
   values, shown as they are. */
function _r2HlChange(c) {
  // A technology removed was last seen in `month`, and its page read without
  // it in `by`: "removed 2015-06" said it went the month it was last there.
  if (c.change === 'removed') {
    return t(c.by ? 'hl.ch.removed_between' : 'hl.ch.seen_until').replace('{t}', c.technology || '')
      .replace('{month}', c.month || '').replace('{by}', c.by || '').trim();
  }
  return `${c.technology || ''} ${t('hl.ch.appeared')} ${c.month || ''}`.trim();
}
function _r2HlFill(tpl, params) {
  return tpl.replace(/\{(\w+)\}/g, (m, name) => {
    const v = (params || {})[name];
    if (v == null) return m;
    if (typeof v === 'number') return nfmt(v);
    if (Array.isArray(v)) return v.map(x => (x && typeof x === 'object') ? _r2HlChange(x) : String(x).replace(/_/g, ' ')).join(', ');
    return String(v);
  });
}
function _r2HlText(h, part) {
  const english = part === 'tip' ? h.pivot_tip : h.title;
  // "Slack_Webhook" in the server's list of types: a name, not an identifier.
  if (LANG === 'en' || !h.key) return _plural((english || '').replace(/\b([A-Z][A-Za-z]+)_([A-Z][A-Za-z]+)\b/g, '$1 $2'));
  const k = 'hl.' + h.key + (part === 'tip' ? '.tip' : '');
  const tpl = t(k);
  if (tpl === k) return _plural(english);
  return _plural(part === 'tip' ? tpl : _r2HlFill(tpl, h.params));
}
/* "5 secret API key(s) exposed", "1 clé(s) d'API secrète(s)": the titles
   of the highlights wrote every plural both ways. Each word(s), word(es)
   and social(aux) now agrees with the nearest number before it: singular
   after 1 (or 0 in French), plural otherwise or when no number precedes. */
function _plural(text) {
  if (!text || typeof text !== 'string' || !/\((s|es|aux)\)/.test(text)) return text || '';
  let n = null;
  return text.replace(/(\d[\d,.\u00a0\u202f ]*\d|\d)|([\p{L}]+?)(al)?\((s|es|aux)\)/gu, (m, num, stem, al, suf) => {
    if (num) { n = parseInt(num.replace(/[^\d]/g, ''), 10); return m; }
    const one = n === 1 || (LANG === 'fr' && n === 0);
    if (suf === 'aux') return stem + (one ? 'al' : 'aux');
    return stem + (al || '') + (one ? '' : suf);
  });
}
/* Every highlight of the report, one line each: its level, what it says, the
   values it names, and where to go from there. A list to read through, not
   a selection made for the reader; opening one shows its rows in the table. */
function report2MarksHTML() {
  const lv = (h) => TIERS.indexOf(_r2Level(h.severity) || 'BACKGROUND');
  const hs = (_r2.highlights || []).map((h, i) => ({ h, i })).filter(x => x.h && x.h.title).sort((a, b) => lv(a.h) - lv(b.h));
  if (!hs.length) return `<p class="r2-emptystate">${esc(t('rp.highlights.none'))}</p>`;
  const row = ({ h, i }) => {
    const tier = _r2Level(h.severity) || 'BACKGROUND', cat = _r2HighlightCat(h);
    const vals = (Array.isArray(h.values) ? h.values : []).map(String);
    const say = esc(_r2HlText(h, 'title'));
    return `<tr><td class="c-lvl">${_r2TierTag(tier)}</td>`
      + `<td class="mk-t">${cat && _r2.byCat.has(cat) ? `<button type="button" class="mk-go" data-fk="hl:${Number(i)}" onclick="report2Pick(${Number(i)})">${say}</button>` : say}</td>`
      + `<td class="mk-v">${vals.length ? vals.slice(0, 3).map(v => `<code>${esc(_r2Short(v, 70))}</code>`).join('') + (vals.length > 3 ? `<span class="mk-n">${esc(_plural(t('rp.hl.others').replace('{n}', nfmt(vals.length - 3))))}</span>` : '') : esc(h.detail || '')}</td>`
      + `<td class="mk-d">${esc(_r2HlText(h, 'tip'))}</td></tr>`;
  };
  return `<div class="dt-wrap"><table class="dt mk"><thead><tr><th scope="col">${esc(t('rp.tok.tier'))}</th><th scope="col">${esc(t('rp.tok.pick'))}</th><th scope="col">${esc(t('rp.hl.values'))}</th><th scope="col">${esc(t('rp.hl.next'))}</th></tr></thead><tbody>${hs.map(row).join('')}</tbody></table></div>`;
}

// "12 empty categories": "searched" only where the scan recorded what it searched.
function _r2EmptyCatsText() {
  const n = _r2.empty.length, searched = Array.isArray(((_r2.info || {}).scanMeta || {}).categories_searched);
  return _plural(n + ' ' + t(searched ? (n === 1 ? 'rp.empty_cat1_s' : 'empty categories (searched)') : (n === 1 ? 'rp.empty_cat1' : 'rp.empty_cats')));
}

/* ---- The rail, grouped by tier ----
   One line per category with findings, under the heading of its tier; the
   heading opens every category of the tier. Counts follow the filters in
   force, so the rail says where the matches are: during a filter, the
   categories without a match leave their tier for one folded line at the
   end, and a tier left with none keeps its heading at 0. */
function report2RenderRail() {
  const rail = document.getElementById('r2-rail');
  if (!rail) return;
  const fk = _r2FocusKey();
  const s = report2State;
  if (s.view === 'urls') { _urlsRail(rail); _r2Refocus(fk); return; }
  const force = _r2InForce();
  const filtering = !!(_r2Query() || s.presence !== 'all' || s.period || force.pick);
  const kept = new Map(_r2.found.map(c => [c, filtering ? _r2CatRows(c) : _r2.byCat.get(c)]));
  const count = (c) => kept.get(c).length;
  // The rows of a category at its group's level, beside its total when only
  // part of them reach it ("3 / 471").
  const atLevel = (c) => kept.get(c).filter(_r2RowAtGroup).length;
  // The category the search is narrowed to stays in its place, even at 0.
  const off = new Set(filtering ? _r2.found.filter(c => !count(c) && force.cat !== c) : []);
  const link = (c) => {
    const n = count(c);
    const k = atLevel(c);
    // While the filter holds text it searches every category, so a click
    // narrows it to one; the line of the category it is narrowed to is on.
    const here = force.cat === c;
    const outSub = c === 'outgoing_links';
    const on = here && !(outSub && s.outByDomain);
    return `<div class="r2-rlink${on ? ' on' : ''}${filtering && !n ? ' scrub-empty' : ''}" role="button" tabindex="0" data-fk="cat:${escAttr(c)}"${on ? ' aria-current="true"' : ''} onclick="report2OpenCat(${jsArg(c)}, true)" onkeydown="report2RailKey(event,${jsArg(c)})">`
      + `<span class="r2-rname">${esc(catLabel(c))}</span>`
      + `<span class="r2-c">${k < n ? `<b title="${escAttr(t('rp.rail.at').replace('{k}', nfmt(k)).replace('{n}', nfmt(n)).replace('{l}', _tierName(_r2Tier(c))))}">${nfmt(k)}</b> ${esc(t('rp.rail.of'))} ` : ''}${nfmt(n)}</span></div>`
      + (outSub ? outDomainsLink(c, here && s.outByDomain) : '');
  };
  // Outgoing links grouped by site, named in the rail under its category: a
  // toggle inside the category was not found by the people who asked for it.
  const outDomainsLink = (c, on) => {
    const d = _r2OutDomains(kept.get(c)).length;
    return `<div class="r2-rlink r2-rsub${on ? ' on' : ''}${filtering && !d ? ' scrub-empty' : ''}" role="button" tabindex="0" data-fk="cat:${escAttr(c)}:domains"${on ? ' aria-current="true"' : ''} onclick="report2OpenCat(${jsArg(c)}, true, true)" onkeydown="report2KeyActivate(event)">`
      + `<span class="r2-rname">${esc(t('out.domains'))}</span><span class="r2-c">${nfmt(d)}</span></div>`;
  };
  const emptyLink = (c) => `<div class="r2-rlink zero${force.cat === c ? ' on' : ''}" role="button" tabindex="0" data-fk="cat:${escAttr(c)}" onclick="report2OpenCat(${jsArg(c)}, true)" onkeydown="report2RailKey(event,${jsArg(c)})">
      <span class="r2-rname">${esc(catLabel(c))}</span><span class="r2-c">0</span></div>`;
  // The states, with what each would show given the other filters.
  const by = Object.fromEntries(Object.keys(R2_STATE).map(k => [k, 0]));
  { const p = s.presence; s.presence = 'all';
    try { for (const f of _r2List().rows) by[_r2State(f)] += 1; } finally { s.presence = p; } }
  const state = (key) => `<button type="button" class="r2-rlink${s.presence === key ? ' on' : ''}${by[key] ? '' : ' scrub-empty'}" data-fk="pres:${key}" aria-pressed="${s.presence === key}" title="${escAttr(t(R2_STATE[key].tip))}" onclick="report2SetPresence(${jsArg(key)})">`
    + `<span class="glyph glyph-${R2_STATE[key].cls}" aria-hidden="true"></span><span class="r2-rname">${esc(t(R2_STATE[key].label))}</span><span class="r2-c">${nfmt(by[key])}</span></button>`;
  const allOn = !force.cat && !force.tier;
  const total = filtering ? _r2.found.reduce((k, c) => k + count(c), 0) : _r2.findings.length;
  const groups = TIERS.map(tier => {
    const cats = _r2.found.filter(c => _r2Tier(c) === tier);
    if (!cats.length) return '';
    const n = cats.reduce((k, c) => k + atLevel(c), 0);
    const on = force.tier === tier;
    return `<div class="r2-rgroup tier-${tier.toLowerCase()}">`
      + `<div class="r2-rgh${on ? ' on' : ''}" role="button" tabindex="0" data-fk="tier:${tier}" aria-pressed="${on}" onclick="report2OpenTier(${jsArg(tier)})" onkeydown="report2KeyActivate(event)">`
      + `<span class="shape" aria-hidden="true"></span><span class="r2-rgw">${esc(_tierName(tier))}</span>`
      + `<span class="r2-rgn">${nfmt(n)}</span></div>`
      + cats.filter(c => !off.has(c)).map(link).join('') + `</div>`;
  }).join('');
  // Words that hold on one line of the rail, the last it shows at 1440x900:
  // among the categories, the number is theirs.
  const unmatched = off.size ? `<div role="button" tabindex="0" data-fk="rail-unmatched" onkeydown="report2KeyActivate(event)" class="r2-emptytoggle" aria-expanded="${!!s.showUnmatched}" onclick="report2ToggleUnmatched()">${icon(s.showUnmatched ? 'chevron-down' : 'chevron-right', 'ic-sm')} ${esc(t('rp.rail.unmatched').replace('{n}', nfmt(off.size)))}</div>`
    + (s.showUnmatched ? `<div class="r2-emptylist">${[...off].map(link).join('')}</div>` : '') : '';
  rail.innerHTML =
    `<div class="r2-sheet-h"><h2 id="r2-sheet-title">${esc(t('rp.filters'))}</h2><button type="button" class="btn btn-ghost btn-icon" data-fk="sheet-close" onclick="report2Sheet(false)" aria-label="${escAttr(t('rp.close'))}">${icon('x')}</button></div>`
    + `<div role="button" tabindex="0" data-fk="rail-all" onkeydown="report2KeyActivate(event)" class="r2-rall${allOn ? ' on' : ''}" onclick="report2OpenCat('__all__', true)"><span class="r2-rname">${esc(t('rp.all'))}</span><span class="r2-c">${nfmt(total)}</span></div>`
    + (_r2.states.size ? `<div class="r2-rgroup" role="group" aria-label="${escAttr(t('Filter by presence'))}"><div class="r2-rgt">${esc(t('rp.col.state'))}</div>${Object.keys(R2_STATE).filter(k => _r2.states.has(k)).map(state).join('')}${Hints.states()}</div>` : '')
    + Watch.rail(kept)
    + Crossscan.rail(kept)
    + _caseRail(kept)
    + groups
    + unmatched
    + (_r2.empty.length && !_r2NothingRead() ? `<div role="button" tabindex="0" data-fk="rail-empty" onkeydown="report2KeyActivate(event)" class="r2-emptytoggle" aria-expanded="${!!s.showEmpty}" onclick="report2ToggleEmpty()">${icon(s.showEmpty ? 'chevron-down' : 'chevron-right', 'ic-sm')} ${esc(_r2EmptyCatsText())}</div>` : '')
    + (s.showEmpty ? `<div class="r2-emptylist">${_r2.empty.map(emptyLink).join('')}</div>` : '');
  // The button that opens the rail as a sheet on a phone names where one is.
  const btn = document.getElementById('r2-catbtn');
  if (btn) {
    const where = force.cat ? catLabel(force.cat) : (force.tier ? _tierName(force.tier) : t('rp.filters'));
    btn.innerHTML = `${icon('table', 'ic-sm')}<span>${esc(where)}</span><span class="r2-c">${nfmt(_r2List().rows.length)}</span>${icon('chevron-down', 'ic-sm')}`;
  }
  // A line that went into the fold leaves the focus on the fold.
  const folded = /^cat:/.test(fk || '') && off.has(fk.slice(4).replace(/:domains$/, ''));
  _r2Refocus(fk, folded ? '[data-fk="rail-unmatched"]' : null);
}
// The case file in the rail, once there is one: each line is a term of the
// search, added or taken back.
function _caseRail(kept) {
  if (!_caseUsed()) return '';
  const n = { check: 0, kept: 0, aside: 0, note: 0, all: 0 };
  for (const rows of kept.values()) for (const f of rows) { const x = _caseOf(f); n.all += 1; if (x && x.s) n[x.s] += 1; if (x && x.n) n.note += 1; }
  const has = (report2State.filter || '').trim().split(/\s+/);
  const line = (piece, label, k) => { const on = has.includes(piece);
    return `<button type="button" class="r2-rlink${on ? ' on' : ''}${k ? '' : ' scrub-empty'}" data-fk="case-r:${piece.replace(/[^a-z]/g, '-')}" aria-pressed="${on}" onclick="report2AddQuery(${jsArg(piece)})"><span class="r2-rname">${esc(t(label))}</span><span class="r2-c">${nfmt(k)}</span></button>`; };
  const w = LANG === 'fr' ? { f: 'dossier:', check: 'verifier', kept: 'retenue', aside: 'ecartee' } : { f: 'review:', check: 'check', kept: 'kept', aside: 'aside' };
  // What was decided of values this scan does not have: another writing of
  // them, or a scan that read other pages. Said, never put on another value.
  // Not in a saved report: its reader is not the one who decided.
  const lost = _r2.case.readOnly ? [] : _r2.caseLost || (_r2.caseLost = _r2.case.lost(_r2.findings));
  const said = (x) => [x.s ? t('cf.' + x.s) : '', String(x.t || '').slice(0, 10), x.n ? _r2Short(x.n, 200) : ''].filter(Boolean).join(' · ');
  return `<div class="r2-rgroup" role="group" aria-label="${escAttr(t('cf.title'))}"><div class="r2-rgt" title="${escAttr(t('cf.where'))}">${esc(t('cf.title'))}</div>`
    + CaseFile.STATES.map(s => line(w.f + w[s], 'cf.' + s, n[s])).join('') + (n.note ? line(w.f + 'note', 'cf.noted', n.note) : '')
    + (n.aside ? line('-' + w.f + w.aside, 'cf.but_aside', n.all - n.aside) : '')
    + (lost.length ? `<details class="r2-lost"><summary>${esc(_plural(t('cf.lost').replace('{n}', nfmt(lost.length))))}</summary><ul>${lost.slice(0, 100).map(x => `<li>${esc(said(x))}</li>`).join('')}</ul></details>` : '') + `</div>`;
}
/* On a phone the rail is a sheet over the page, opened from the query bar.
   A dialog while it is open: Escape closes it, Tab stays inside it (the page
   under it is covered), and the focus goes back to the button that opened
   it (wtDialogOpened, as for the keyboard help). */
function report2Sheet(open) {
  const rail = document.getElementById('r2-rail');
  if (!rail) return;
  const was = rail.classList.contains('is-open');
  rail.classList.toggle('is-open', !!open);
  document.getElementById('r2-catbtn')?.setAttribute('aria-expanded', String(!!open));
  if (open && !was) {
    rail.setAttribute('role', 'dialog');
    rail.setAttribute('aria-modal', 'true');
    rail.setAttribute('aria-labelledby', 'r2-sheet-title');
    wtDialogOpened(rail, () => report2Sheet(false), '.r2-rlink.on, .r2-rall.on');
    _r2LayerOpened();
  } else if (!open && was) {
    rail.removeAttribute('role');
    rail.removeAttribute('aria-modal');
    rail.removeAttribute('aria-labelledby');
    wtDialogClosed(rail);
    // Opened another way than from its button (a shortcut): the button.
    if (_r2FocusLost()) _r2Focus(document.getElementById('r2-catbtn'));
    _r2LayerClosed();
  }
}
function _r2SheetOpen() { return !!document.getElementById('r2-rail')?.classList.contains('is-open'); }

/* On a phone the sheet of the rail and the detail of a value cover the
   report: Back closes them before it leaves it, a second Back goes back.
   Opening one adds an entry of the same address to the history, which a
   close of another kind (its button, Escape, a choice) takes back. What the
   report pushes meanwhile waits for that step back, or the step would undo
   it. */
const _r2FdCovers = () => !!document.getElementById('finding-drawer')?.classList.contains('open') && !_fdDocked();
function _r2LayerOpened() {
  // A phone only: a wider window keeps the report in view beside or under them.
  if (IS_EXPORT || _r2Layer.off || !window.matchMedia('(max-width: 639px)').matches) return;
  // Opened again before the step back over the last one: after it.
  if (_r2Layer.back) { const a = _r2Layer.after; _r2Layer.after = () => { if (a) a(); if (_r2SheetOpen() || _r2FdCovers()) _r2LayerOpened(); }; return; }
  if (history.state && history.state.wtOver) return;
  try { history.pushState({ wtOver: 1 }, '', location.href); } catch (_) {}
}
// Also the entry of a layer that is no longer there: reached by Back from
// another address, by Forward, or kept by a reload. Nothing to close there,
// or the next Back would close nothing: one step back.
function _r2LayerClosed() {
  if (_r2Layer.back || !(history.state && history.state.wtOver) || _r2SheetOpen() || _r2FdCovers()) return;
  _r2Layer.back = true;
  history.back();
}
window.addEventListener('popstate', () => {
  if (_r2Layer.back) { const after = _r2Layer.after; _r2Layer.back = false; _r2Layer.after = null; if (after) after(); return; }
  if (history.state && history.state.wtOver) { _r2LayerClosed(); return; }
  if (_r2SheetOpen()) report2Sheet(false);
  if (_r2FdCovers()) closeFindingDrawer();
});
// A report opened on one of its values (?at=) is that address itself, not
// a layer over it: Back leaves it.
function _r2OpenAt() {
  _r2Layer.off = true;
  try { Crossscan.openAt(); } finally { _r2Layer.off = false; }
}

/* ---- URL inventory: the addresses the capture index lists ----
   Read from the scan's meta.urls (counts, years) and from GET /urls (the
   rows, a page at a time, filtered and sorted by the server). The words
   follow what the archive can prove: an address is "removed" only when a
   later capture of it answered 404 or 410, or redirected from that very URL
   (said as a redirect); one whose last 200 is old is "not captured since",
   never deleted. Links open the archived captures in a new tab; the page
   itself never asks archive.org for anything. */
const URL_STATES = ['removed', 'live', 'gone_quiet', 'never_ok'];
const URL_KINDS = ['page', 'document', 'archive', 'script', 'stylesheet', 'image', 'data', 'other'];
const URL_SORTS = ['first_seen', 'last_seen', 'captures', 'address'];
const URL_STATUS = ['', '2xx', '3xx', '4xx', '404', '410', '5xx'];
function _urlsBlank() { return { state: [], kind: [], status: '', q: '', from: '', to: '', sensitive: '', downloaded: '', sort: 'first_seen' }; }
let _urls = { key: null, items: [], next: null, total: 0, seq: 0, timer: null, open: new Set(), error: '' };
function _urlsMeta() {
  const m = (_r2.job && _r2.job.meta) || (_r2.info && _r2.info.scanMeta) || {};
  return m.urls || null;
}
// The filters of the inventory as the API and the address both write them.
function _urlsParams() {
  const f = report2State.urls || _urlsBlank(), p = new URLSearchParams();
  if (f.state.length) p.set('state', f.state.join(','));
  if (f.kind.length) p.set('kind', f.kind.join(','));
  if (f.status) p.set('status', f.status);
  if (f.q.trim()) p.set('q', f.q.trim());
  if (f.from) p.set('from', f.from);
  if (f.to) p.set('to', f.to);
  if (f.sensitive) p.set('sensitive', f.sensitive);
  if (f.downloaded) p.set('downloaded', f.downloaded);
  if (f.sort && f.sort !== 'first_seen') p.set('sort', f.sort);
  return p;
}
function _urlsReadParams(p) {
  const f = _urlsBlank();
  const list = (v, ok) => String(v || '').split(',').filter(x => ok.includes(x));
  f.state = list(p.get('us'), URL_STATES);
  f.kind = list(p.get('uk'), URL_KINDS);
  f.status = URL_STATUS.includes(p.get('ust') || '') ? (p.get('ust') || '') : '';
  f.q = (p.get('uq') || '').slice(0, 200);
  const day = (v) => (/^\d{4}(-\d{2}(-\d{2})?)?$/.test(v || '') ? v : '');
  f.from = day(p.get('uf')); f.to = day(p.get('ut'));
  f.sensitive = ['true', 'false'].includes(p.get('usn')) ? p.get('usn') : '';
  f.downloaded = ['true', 'false'].includes(p.get('ur')) ? p.get('ur') : '';
  const so = /^(-?)([a-z_]{4,10})$/.exec(p.get('uso') || '');
  f.sort = so && URL_SORTS.includes(so[2]) ? so[1] + so[2] : 'first_seen';
  return f;
}
function _urlsWriteParams(p) {
  const f = report2State.urls || _urlsBlank();
  if (f.state.length) p.set('us', f.state.join(','));
  if (f.kind.length) p.set('uk', f.kind.join(','));
  if (f.status) p.set('ust', f.status);
  if (f.q.trim()) p.set('uq', f.q.trim());
  if (f.from) p.set('uf', f.from);
  if (f.to) p.set('ut', f.to);
  if (f.sensitive) p.set('usn', f.sensitive);
  if (f.downloaded) p.set('ur', f.downloaded);
  if (f.sort && f.sort !== 'first_seen') p.set('uso', f.sort);
}
// The export links of the inventory carry the filters in force.
function _urlsExportLinks() {
  const m = _urlsMeta(), ok = !!(m && m.available) && !!_r2.job;
  const uid = _r2.job ? encodeURIComponent(_r2.job.url_id) : '';
  const qs = _urlsParams().toString();
  [['v2-exp-urlscsv', 'urls.csv'], ['v2-exp-urlstxt', 'urls.txt']].forEach(([id, file]) => {
    const a = document.getElementById(id);
    if (!a) return;
    a.hidden = !ok;
    if (ok) a.href = `/api/s/${uid}/${file}` + (qs ? '?' + qs : '');
  });
  // An order is not a filter: the file holds every address all the same.
  const filt = document.getElementById('v2-exp-urls-filtered');
  if (filt) filt.hidden = !ok || !qs.replace(/(^|&)sort=[^&]*/, '');
}

function _urlDay(d) { return d ? String(d).slice(0, 10) : '…'; }
// The state of an address in words that claim no more than the archive shows.
function _urlStateTag(u) {
  const redirect = u.removed_by === 'redirect';
  const [cls, word, tip] = u.state === 'removed' ? ['removed', redirect ? 'urls.st.redirect' : 'urls.st.removed', t(redirect ? 'urls.st.redirect_t' : 'urls.st.removed_t')]
    : u.state === 'live' ? ['present', 'urls.st.live', t('urls.st.live_t')]
    : u.state === 'gone_quiet' ? ['undet', 'urls.st.quiet_s', t('urls.st.quiet').replace('{d}', () => _urlDay(u.last_ok)) + '. ' + t('urls.st.quiet_t')]
    : ['never', 'urls.st.never', t('urls.st.never_t')];
  return `<span class="st-word" title="${escAttr(tip)}"><span class="glyph glyph-${cls}" aria-hidden="true"></span>${esc(t(word))}</span>`;
}
// The answers of an address over time, on the axis of the whole index.
function _urlMonths(d) { const m = /^(\d{4})-(\d{2})/.exec(d || ''); return m ? (+m[1]) * 12 + (+m[2] - 1) : null; }
function _urlFrieze(u, lo, hi) {
  const runs = Array.isArray(u.statuses) ? u.statuses : [];
  if (!runs.length || lo == null || hi == null) return '<span class="dim">·</span>';
  const span = Math.max(1, hi - lo), at = (m) => Math.max(0, Math.min(100, (m - lo) / span * 100));
  const cls = (s) => s == null ? 'sf-none' : (s < 300 ? 'sf-ok' : (s < 400 ? 'sf-redir' : (s < 500 ? 'sf-gone' : 'sf-err')));
  const said = runs.map(r => `${r.status == null ? '?' : r.status} ${_urlDay(r.from)} → ${_urlDay(r.to)} (${r.captures})`).join(', ');
  return `<span class="trace sfz" role="img" aria-label="${escAttr(said)}" title="${escAttr(said)}"><span class="trace-in">` + runs.map(r => {
    const a = _urlMonths(r.from), b = _urlMonths(r.to);
    if (a == null) return '';
    return `<i class="${cls(r.status)}" style="left:${at(a).toFixed(1)}%;width:${Math.max(0, at(b == null ? a : b) - at(a)).toFixed(1)}%"></i>`;
  }).join('') + `</span></span>`;
}
// The rule a sensitive name matched, in words when this build knows it.
function _urlSensLabel(k) { const v = t('urls.sens.' + k); return v === 'urls.sens.' + k ? String(k) : v; }
function _urlLink(href, label, title) {
  return _safeHref(href) ? `<a class="u-cap" href="${_safeHref(href)}" target="_blank" rel="noopener noreferrer"${title ? ` title="${escAttr(title)}"` : ''}>${esc(label)}</a>` : esc(label);
}
function _urlRow(u, i, lo, hi) {
  const open = _urls.open.has(u.address), proof = u.state === 'removed';
  const kind = URL_KINDS.includes(u.kind) ? t('urls.k.' + u.kind) : (u.kind || '');
  // The host steps back: it is the same on most lines, the path is not.
  const addr = String(u.address || u.url || ''), cut = addr.indexOf('/'), host = cut > 0 ? addr.slice(0, cut) : '';
  const own = _r2.job && host === _r2.job.domain;
  const readAt = t('urls.read_t').replace('{d}', () => _urlDay(u.read_last));
  const note = (cls, text, tip) => `<span class="u-note-w ${cls}" title="${escAttr(tip)}">${esc(text)}</span>`;
  return `<tr class="u-row${open ? ' is-open' : ''}">`
    + `<td class="u-addr"><span class="r2-val-text">${host ? `<span class="u-host${own ? ' is-own' : ''}">${esc(host)}</span>` : ''}${esc(addr.slice(host.length))}</span>`
    + (u.sensitive ? note('u-sens', _urlSensLabel(u.sensitive), t('urls.sens_t')) : '')
    + (!u.downloaded ? '' : IS_EXPORT ? note('u-read', t('urls.read'), readAt)
      // Its captures were read: what changed from one to the next.
      : `<a class="u-note-w u-ph" href="${_safeHref(PageHistory.href(addr))}" title="${escAttr(readAt + '. ' + t('ph.u_t'))}">${esc(t('ph.u'))}</a>`) + `</td>`
    + `<td class="u-kind">${esc(kind)}</td>`
    + `<td class="u-state">${_urlStateTag(u)}`
    + (proof ? ` <button type="button" class="btn-link u-proofbtn" data-fk="uproof:${Number(i)}" aria-expanded="${open}" onclick="urlsToggleProof(${Number(i)})">${esc(t('urls.proof'))}</button>` : '') + `</td>`
    + `<td class="u-first t-date">${_urlLink(u.first_capture_url, _urlDay(u.first_seen), t('urls.first_t'))}</td>`
    + `<td class="u-last t-date">${_urlLink(u.last_capture_url, _urlDay(u.last_seen), t('urls.last_t'))}</td>`
    + `<td class="u-frieze">${_urlFrieze(u, lo, hi)}</td>`
    + `<td class="u-caps t-num">${nfmt(u.captures || 0)}</td></tr>`
    + (proof && open ? `<tr class="u-proofrow"><td colspan="7">`
      + `<p>${esc(t('urls.proof.ok'))} ${_urlLink(u.last_ok_capture_url, _urlDay(u.last_ok), t('urls.proof.open'))}</p>`
      + `<p>${esc(u.removed_by === 'redirect' ? t('urls.proof.redirect') : t('urls.proof.gone').replace('{s}', () => String((u.gone && u.gone.status) || '')))} `
      + `${_urlLink(u.gone && u.gone.capture_url, _urlDay(u.gone && u.gone.date), t('urls.proof.open'))}</p></td></tr>` : '');
}
function urlsToggleProof(i) {
  const u = _urls.items[i];
  if (!u) return;
  if (_urls.open.has(u.address)) _urls.open.delete(u.address); else _urls.open.add(u.address);
  _urlsDrawList();
}
// Why there is no inventory, in the words of meta.urls.reason.
function _urlsNone(reason) {
  const key = ['disabled', 'no_index', 'old_index', 'error', 'not_completed', 'not_recorded'].includes(reason) ? reason : 'error';
  return `<div class="empty r2-noresults"><h2 class="r2-noresults-title">${esc(t('urls.none'))}</h2>`
    + `<p class="r2-noresults-sub">${esc(t('urls.none.' + key))}</p></div>`;
}
function _urlsChips(name, values, counts) {
  const f = report2State.urls;
  const shape = { removed: 'removed', live: 'present', gone_quiet: 'undet', never_ok: 'never' };
  return values.filter(v => !counts || counts[v]).map(v => {
    const on = f[name].includes(v);
    return `<button type="button" class="r2-rlink${on ? ' on' : ''}" data-fk="uchip:${name}:${v}" aria-pressed="${on}" onclick="urlsToggle(${jsArg(name)},${jsArg(v)})">`
      + (name === 'state' ? `<span class="glyph glyph-${shape[v]}" aria-hidden="true"></span>` : '')
      + `<span class="r2-rname">${esc(t((name === 'state' ? 'urls.s.' : 'urls.k.') + v))}</span>` + (counts ? `<span class="r2-c">${nfmt(counts[v] || 0)}</span>` : '') + `</button>`;
  }).join('');
}
// The rail while the inventory is open: its states, its kinds of files and
// the names worth a look, each with its count. Several may be on at once.
function _urlsRail(rail) {
  const m = _urlsMeta(), btn = document.getElementById('r2-catbtn');
  if (!m || !m.available) { rail.innerHTML = ''; return; }
  const f = report2State.urls || (report2State.urls = _urlsBlank());
  const n = f.state.length + f.kind.length + (f.sensitive ? 1 : 0) + (f.downloaded ? 1 : 0);
  const flag = (name, label, count, tip) => !count ? '' : `<button type="button" class="r2-rlink${f[name] === 'true' ? ' on' : ''}" data-fk="uchip:${name}" aria-pressed="${f[name] === 'true'}" title="${escAttr(tip)}" onclick="urlsSet(${jsArg(name)}, ${jsArg(f[name] === 'true' ? '' : 'true')})">`
    + `<span class="r2-rname">${esc(label)}</span><span class="r2-c">${nfmt(count)}</span></button>`;
  const group = (name, html) => html ? `<div class="r2-rgroup" role="group" aria-label="${escAttr(name)}"><div class="r2-rgt">${esc(name)}</div>${html}</div>` : '';
  rail.innerHTML = `<div class="r2-sheet-h"><h2 id="r2-sheet-title">${esc(t('rp.filters'))}</h2><button type="button" class="btn btn-ghost btn-icon" data-fk="sheet-close" onclick="report2Sheet(false)" aria-label="${escAttr(t('rp.close'))}">${icon('x')}</button></div>`
    + `<button type="button" class="r2-rall${n ? '' : ' on'}" data-fk="uchip:all" aria-pressed="${!n}" onclick="urlsAll()"><span class="r2-rname">${esc(t('urls.all'))}</span><span class="r2-c">${nfmt(m.addresses || 0)}</span></button>`
    + flag('sensitive', t('urls.sensitive'), m.sensitive, t('urls.sens_t')) + flag('downloaded', t('urls.downloaded'), m.downloaded, t('urls.downloaded_t'))
    + group(t('rp.col.state'), _urlsChips('state', URL_STATES, m.by_state || {}))
    + group(t('urls.col.kind'), _urlsChips('kind', URL_KINDS, m.by_kind || {}));
  if (btn) btn.innerHTML = `${icon('table', 'ic-sm')}<span>${esc(t('rp.filters'))}</span><span class="r2-c">${n ? nfmt(n) : ''}</span>${icon('chevron-down', 'ic-sm')}`;
}
function urlsAll() {
  const f = report2State.urls || (report2State.urls = _urlsBlank());
  f.state = []; f.kind = []; f.sensitive = ''; f.downloaded = '';
  _urlsChanged(false);
}
/* The captures of the index, a bar a year, where the strata of the findings
   are: the inventory has its own time, and the same gesture chooses in it.
   Under the bars, a ring for each year in which addresses were proved gone. */
function _urlsYears(box) {
  const m = _urlsMeta(), ys = m && m.available && Array.isArray(m.years) ? m.years : [];
  const rows = Years.fill(ys.map(y => ({ y: Number(y.year), n: y.captures || 0, part: y.captures || 0, gone: y.removed || 0, quiet: y.went_quiet || 0 })));
  _r2Strata = { of: _r2.findings, key: null };   // the strata are drawn again on the way back
  box.hidden = !rows.length;
  if (!rows.length) { box.innerHTML = ''; return; }
  const fk = document.activeElement && box.contains(document.activeElement) ? document.activeElement.dataset.y : null;
  const f = report2State.urls || (report2State.urls = _urlsBlank());
  const yr = (v) => (v ? Number(String(v).slice(0, 4)) : null), by = new Map(rows.map(r => [r.y, r]));
  const gone = (r) => t(r.gone === 1 ? 'urls.y.gone1' : 'urls.y.gone').replace('{n}', nfmt(r.gone));
  box.innerHTML = `<div class="st-head"><h2>${esc(t('urls.y.h'))}</h2>${IS_EXPORT ? '' : `<p><span class="if-mouse">${esc(t('urls.y.how'))}</span><span class="if-touch">${esc(t('urls.y.tap'))}</span></p>`}</div>`
    + `<div class="u-years">` + Years.html(rows, { from: yr(f.from), to: yr(f.to), still: IS_EXPORT, aria: t('urls.y.h'),
      say: (r) => t('urls.y.say').replace('{y}', r.y).replace('{n}', nfmt(r.n)) + (r.gone ? ', ' + gone(r) : ''),
      lane: rows.filter(r => r.gone).map(r => ({ y: r.y, n: r.gone, title: `${r.y}: ${gone(r)}` })) }) + `</div>`;
  Years.bind(box, {
    tip: (y) => { const r = by.get(y); return !r ? '' : `<span class="st-tip-h">${Number(y)}</span><span>${esc(t('urls.y.n').replace('{n}', nfmt(r.n)))}</span>`
      + (r.gone ? `<span>${esc(gone(r))}</span>` : '') + (r.quiet ? `<span>${esc(t(r.quiet === 1 ? 'urls.y.quiet1' : 'urls.y.quiet').replace('{n}', nfmt(r.quiet)))}</span>` : ''); },
    onPick: IS_EXPORT ? null : (a, b) => urlsYears(a, b),
    onMark: IS_EXPORT ? null : (y) => { f.state = ['removed']; urlsYears(y, y, true); },
  });
  if (fk) box.querySelector(`.yr[data-y="${Number(fk)}"]`)?.focus({ preventScroll: true });
}
// The addresses captured in these years; the same years again lift the choice.
function urlsYears(a, b, keep) {
  const f = report2State.urls || (report2State.urls = _urlsBlank());
  const same = !keep && f.from === String(a) && f.to === String(b);
  f.from = same ? '' : String(a); f.to = same ? '' : String(b);
  _urlsChanged(false);
}
function report2UrlsHTML() {
  const m = _urlsMeta();
  if (!m) return _urlsNone('not_recorded');
  if (!m.available) return _urlsNone(m.reason);
  if (!report2State.urls) report2State.urls = _urlsBlank();
  const f = report2State.urls;
  const y0 = (m.index_first || '').slice(0, 4), y1 = (m.index_last || '').slice(0, 4);
  const years = [];
  for (let y = parseInt(y0, 10); y && y <= parseInt(y1, 10); y++) years.push(String(y));
  const opt = (v, cur, label) => `<option value="${escAttr(v)}"${v === cur ? ' selected' : ''}>${esc(label)}</option>`;
  const notes = []
    .concat(m.sampling === 'one_per_address' ? [t('urls.sampling.h') + '. ' + t('urls.sampling.p')] : [])
    .concat(m.dropped ? [t('urls.dropped').replace('{n}', nfmt(m.dropped)).replace('{k}', nfmt(m.kept || 0))] : [])
    .concat(m.index_age_seconds ? [t('urls.cached').replace('{a}', _r2Ago(m.index_age_seconds))] : []);
  const key = `<span class="u-key">${[['sf-ok', '200'], ['sf-redir', t('urls.key.redir')], ['sf-gone', '404, 410'], ['sf-err', t('urls.key.err')]].map(([c, w]) => `<span><i class="${c}"></i>${esc(w)}</span>`).join('')}</span>`;
  const head = `<section class="u-view" aria-labelledby="u-h">`
    + `<div class="r2-dhead"><h2 class="r2-name" id="u-h">${esc(t('urls.h'))}</h2><span class="r2-cnt" id="u-total"></span><span class="r2-filtered" id="u-count"></span></div>`
    + `<p class="r2-ddesc">${esc(t('urls.desc'))}</p>`
    + notes.map(x => `<p class="u-note" role="note">${esc(x)}</p>`).join('');
  // An offline copy cannot ask for the list (its policy forbids every
  // request): it shows what the export embedded, the removed addresses and
  // those with a sensitive name, and says that the rest is on the instance.
  if (IS_EXPORT) {
    const x = _urlsExcerpt();
    const note = x
      ? t('urls.exp.offline').replace('{n}', () => nfmt(x.items.length)).replace('{m}', () => nfmt(m.addresses || 0))
      : t('urls.exp.offline_none');
    return head + `<p class="u-note" role="note">${esc(note)}</p>` + (x && x.items.length ? key + _urlsTable() : '') + `</section>`;
  }
  return head
    + `<div class="u-row2" role="group" aria-label="${escAttr(t('urls.filters'))}">`
    + `<label class="r2-search u-q"><span class="sr-only">${esc(t('urls.q'))}</span><span class="field">${icon('search')}<input class="input" id="u-q" type="search" spellcheck="false" autocomplete="off" placeholder="${escAttr(t('urls.q'))}" value="${escAttr(f.q)}" oninput="urlsSet('q', this.value, true)"></span></label>`
    + `<label class="u-sel">${esc(t('urls.status'))}<select class="input" data-fk="usel:status" onchange="urlsSet('status', this.value)">${URL_STATUS.map(v => opt(v, f.status, v || t('urls.any'))).join('')}</select></label>`
    + `<span class="u-span"><label class="u-sel">${esc(t('rp.period.from'))}<select class="input" data-fk="usel:from" onchange="urlsSet('from', this.value)">${opt('', f.from, '…')}${years.map(y => opt(y, f.from, y)).join('')}</select></label>`
    + `<label class="u-sel">${esc(t('scope.to'))}<select class="input" data-fk="usel:to" onchange="urlsSet('to', this.value)">${opt('', f.to, '…')}${years.map(y => opt(y, f.to, y)).join('')}</select></label></span>`
    // The heads of the columns sort; a narrow screen has none and gets the list.
    + `<label class="u-sel u-sort">${esc(t('Sort'))}<select class="input" data-fk="usel:sort" onchange="urlsSet('sort', this.value)">`
    + ['first_seen', '-first_seen', 'last_seen', '-last_seen', '-captures', 'address'].map(v => opt(v, f.sort, t('urls.sort.' + v.replace('-', 'r_')))).join('')
    + `</select></label>`
    + (_urlsParams().toString().replace(/(^|&)sort=[^&]*/, '') ? `<button type="button" class="btn btn-ghost" data-fk="uclear" onclick="urlsClear()">${esc(t('rp.clear_all'))}</button>` : '')
    + key + `</div>`
    + _urlsTable()
    + `<div class="u-more" id="u-more"></div>`
    + `</section>`;
}
// The head of a column that sorts: the list is asked again in that order,
// dates and counts from the greatest first.
function _urlTh(col, label, cls) {
  const s = (report2State.urls || _urlsBlank()).sort, on = s.replace('-', '') === col;
  const sort = on ? (s[0] === '-' ? 'descending' : 'ascending') : 'none';
  const next = on ? (s[0] === '-' ? col : '-' + col) : (col === 'address' ? col : '-' + col);
  return IS_EXPORT ? `<th scope="col" class="${cls}">${esc(label)}</th>`
    : `<th scope="col" class="${cls}" aria-sort="${sort}"><button type="button" class="th-sort" data-fk="uth:${col}" onclick="urlsSet('sort', ${jsArg(next)})">${esc(label)}${icon('arrow-up', 'ic-sm')}</button></th>`;
}
function _urlsTable() {
  const m = _urlsMeta() || {}, lo = _urlMonths(m.index_first), hi = _urlMonths(m.index_last);
  const y0 = String(m.index_first || '').slice(0, 4), y1 = String(m.index_last || '').slice(0, 4);
  const mid = lo != null && hi - lo >= 48 ? Math.round((Number(y0) + Number(y1)) / 2) : 0;
  const axis = `<span class="axis" aria-hidden="true"><span class="axis-in"><i class="ax-l" style="--x:0%">${esc(y0)}</i>`
    + (mid ? `<i style="--x:${((mid * 12 - lo) / Math.max(1, hi - lo) * 100).toFixed(1)}%">${mid}</i>` : '') + `<i class="ax-r" style="--x:100%">${esc(y1)}</i></span></span>`;
  return `<table class="dt u-dt"><caption class="sr-only">${esc(t('urls.h'))}</caption><thead><tr>`
    + _urlTh('address', t('urls.col.addr'), 'u-addr') + `<th scope="col" class="u-kind">${esc(t('urls.col.kind'))}</th><th scope="col" class="u-state">${esc(t('rp.col.state'))}</th>`
    + _urlTh('first_seen', t('rp.col.first_s'), 'u-first') + _urlTh('last_seen', t('rp.col.last_s'), 'u-last')
    + `<th scope="col" class="u-frieze">${axis}<span class="sr-only">${esc(t('urls.col.answers'))}</span></th>`
    + _urlTh('captures', t('urls.col.caps'), 'u-caps t-right')
    + `</tr></thead><tbody id="u-list"></tbody></table>`;
}
// The addresses an HTML export embedded (routers/public._export_urls).
function _urlsExcerpt() {
  const x = _r2.job && _r2.job.urls_excerpt;
  return x && Array.isArray(x.items) ? x : null;
}
function _urlsDrawList() {
  const body = document.getElementById('u-list'), more = document.getElementById('u-more'), count = document.getElementById('u-count');
  if (!body) return;
  const fk = _r2FocusKey();
  const m = _urlsMeta() || {};
  const lo = _urlMonths(m.index_first), hi = _urlMonths(m.index_last);
  if (_urls.error) {
    body.innerHTML = `<tr><td colspan="7" class="u-empty">${esc(_urls.error)}</td></tr>`;
  } else if (_urls.key === null) {
    body.innerHTML = `<tr><td colspan="7" class="u-empty">${esc(t('urls.loading'))}</td></tr>`;
  } else {
    body.innerHTML = _urls.items.length ? _urls.items.map((u, i) => _urlRow(u, i, lo, hi)).join('')
      : `<tr><td colspan="7" class="u-empty">${esc(t('urls.nomatch'))}</td></tr>`;
  }
  const said = _urls.key === null || IS_EXPORT ? '' : (_urls.error || t('urls.count').replace('{n}', nfmt(_urls.items.length)).replace('{m}', nfmt(_urls.total)));
  const total = document.getElementById('u-total');
  if (total) total.textContent = _urls.error || _urls.key === null ? '' : nfmt(_urls.total);
  if (count) count.textContent = _urls.error || _urls.items.length >= _urls.total ? '' : t('urls.count').replace('{n}', nfmt(_urls.items.length)).replace('{m}', nfmt(_urls.total));
  if (said) _r2Announce(said);
  if (more) more.innerHTML = _urls.next && !_urls.error
    ? `<button type="button" class="btn" data-fk="umore" onclick="urlsMore(this)">${esc(t('urls.more'))}</button>` : '';
  _r2Refocus(fk);
}
async function _urlsFetch(more) {
  if (!_r2.job) return;
  if (IS_EXPORT) {
    const x = _urlsExcerpt();
    _urls.key = 'export'; _urls.items = x ? x.items : []; _urls.next = null;
    _urls.total = _urls.items.length; _urls.error = '';
    _urlsDrawList();
    return;
  }
  const params = _urlsParams();
  params.set('limit', '100');
  const key = params.toString();
  if (!more && key === _urls.key) { _urlsDrawList(); return; }
  if (more && _urls.next) params.set('cursor', _urls.next);
  const seq = ++_urls.seq;
  if (!more) { _urls.key = null; _urls.items = []; _urls.next = null; _urls.error = ''; _urlsDrawList(); }
  try {
    const r = await fetch(API + '/api/s/' + encodeURIComponent(_r2.job.url_id) + '/urls?' + params.toString());
    if (seq !== _urls.seq) return;
    const d = await r.json().catch(() => ({}));
    // A refusal of the next page leaves the addresses loaded and their
    // button. Of the first, it is not kept as the answer to those filters:
    // asked again, they are fetched again. A filter the server rejects is.
    if (!r.ok && more) { showToast(t('urls.err')); _urlsDrawList(); return; }
    if (!r.ok) { _urls.error = t(r.status === 422 ? 'urls.err.filter' : 'urls.err'); _urls.key = r.status === 422 ? key : ''; _urlsDrawList(); return; }
    _urls.key = key;
    _urls.items = more ? _urls.items.concat(d.items || []) : (d.items || []);
    _urls.next = d.next_cursor || null;
    _urls.total = d.total || _urls.items.length;
    _urls.error = '';
  } catch (_) {
    if (seq !== _urls.seq) return;
    if (more) showToast(t('urls.err'));
    else { _urls.error = t('urls.err'); _urls.key = ''; }
  }
  _urlsDrawList();
}
// Not disabled while it loads (a disabled button loses the focus): marked
// busy, and a second press does nothing. Once all is shown, the focus moves
// to the first address it brought.
async function urlsMore(btn) {
  if (btn && btn.getAttribute('aria-disabled') === 'true') return;
  if (btn) btn.setAttribute('aria-disabled', 'true');
  const had = _urls.items.length;
  await _urlsFetch(true);
  const row = document.querySelectorAll('#u-list > tr.u-row')[had];
  _r2Refocus(null, row ? (row.querySelector('a[href], button') || row) : null);
}
function urlsToggle(name, v) {
  const f = report2State.urls || (report2State.urls = _urlsBlank());
  const at = f[name].indexOf(v);
  if (at >= 0) f[name].splice(at, 1); else f[name].push(v);
  _urlsChanged(false);
}
function urlsSet(name, v, typing) {
  const f = report2State.urls || (report2State.urls = _urlsBlank());
  f[name] = String(v || '');
  _urlsChanged(!!typing);
}
function urlsClear() {
  report2State.urls = _urlsBlank();
  _urlsChanged(false);
  // The button goes with the filters it clears.
  _r2Refocus(null, '#u-q');
}
// A filter changed: the list is asked for again, the address and the export
// links follow. Typing keeps the field (and its focus): only the list moves.
function _urlsChanged(typing) {
  _urls.open = new Set();
  clearTimeout(_urls.timer);
  const go = () => { _r2SyncUrl(!typing); _urlsExportLinks(); _urlsFetch(false); };
  if (typing) { _urls.timer = setTimeout(go, 250); return; }
  report2RenderStrata();
  report2RenderRail();
  report2RenderMain();
  _r2SyncUrl(true);
  _urlsExportLinks();
}

/* ---- Comparing two scans of a domain ----
   "Compare with…" in the report header lists the other scans of the domain
   this one can be set against (/comparable), and is hidden when there are
   none. The comparison has its own address, #/compare/{a}/{b}, which can be
   sent as it is. Two scans did not read the same pages: a value one of them
   lacks is never called deleted, each carries what can be told about why
   (absence), written in words. */
async function _r2LoadComparable(job) {
  const menu = document.getElementById('v2-compare-menu'), pop = document.getElementById('v2-compare-pop');
  if (!menu || !pop || !job || !job.url_id) return;
  menu.hidden = true;
  try {
    const r = await fetch(API + '/api/s/' + encodeURIComponent(job.url_id) + '/comparable');
    if (!r.ok || !_r2.job || _r2.job.url_id !== job.url_id) return;
    const d = await r.json();
    const scans = (d.scans || []).filter(s => s && s.url_id);
    if (!scans.length) return;
    const me = encodeURIComponent(job.url_id);
    pop.innerHTML = `<p class="cmp-pop-h">${esc(t('cmp.pick'))}</p>` + scans.map(s => {
      const facts = [s.imported ? t('arc.imported_l') : '', s.pages_scraped != null ? nfmt(s.pages_scraped) + ' ' + t('ms.pages') : '',
        s.total_findings != null ? nfmt(s.total_findings) + ' ' + t('ms.findings') : '',
        s.addresses != null ? nfmt(s.addresses) + ' ' + t('urls.addresses') : ''].filter(Boolean).join(' · ');
      return `<a href="#/compare/${me}/${encodeURIComponent(s.url_id)}"><b>${esc(_cmpWhen(s.completed_at || s.created_at))}</b><span>${esc(facts)}</span></a>`;
    }).join('');
    menu.hidden = false;
  } catch (_) {}
}

// A scan's date with its time: two scans of a domain are often of one day.
function _cmpWhen(iso) {
  if (!iso) return '';
  const d = new Date(/Z$|[+-]\d\d:?\d\d$/.test(iso) ? iso : iso + 'Z');
  if (isNaN(d)) return '';
  return d.toLocaleString(LANG === 'fr' ? 'fr-FR' : 'en-GB', { day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' });
}
const CMP_ABSENCE = ['newer_than_scan', 'not_reread', 'reread_before', 'reread_after', 'maybe_not_searched', 'other_extractor', 'unknown', 'not_listed'];
function _cmpAbsence(a) {
  const k = CMP_ABSENCE.includes(a) ? a : 'unknown';
  return `<span class="cmp-abs" title="${escAttr(t('cmp.abs.' + k + '_t'))}">${esc(t('cmp.abs.' + k))}</span>`;
}
let _cmp = { a: null, b: null, data: null, seq: 0, sort: 'level' };
function _cmpShow() {
  document.title = (_cmp.data.domain || '') + ' · ' + t('cmp.title') + ' · WayTrace';
  document.getElementById('cmp-body').innerHTML = _cmpHTML(_cmp.data);
}
async function loadCompare(a, b) {
  const host = document.getElementById('cmp-body');
  if (!host) return;
  const seq = ++_cmp.seq;
  _cmp = { a, b, data: null, seq, sort: 'level' };
  host.innerHTML = `<p class="cmp-note" role="status">${esc(t('cmp.loading'))}</p>`;
  document.title = t('cmp.title') + ' · WayTrace';
  try {
    const r = await fetch(API + '/api/s/' + encodeURIComponent(a) + '/compare?with=' + encodeURIComponent(b));
    const d = await r.json().catch(() => ({}));
    if (seq !== _cmp.seq) return;
    if (!r.ok) {
      const code = (d.detail && d.detail.error) || (r.status === 404 ? 'not_found' : (r.status === 410 ? 'expired' : 'error'));
      const key = ['same_scan', 'different_domains', 'not_completed', 'not_found', 'expired'].includes(code) ? code : 'error';
      host.innerHTML = `<div class="cmp-err"><h1 class="page-title">${esc(t('cmp.err.h'))}</h1><p class="cmp-note">${esc(t('cmp.err.' + key))}</p>`
        + `<a class="btn" href="#/s/${encodeURIComponent(a)}">${esc(t('cmp.back'))}</a></div>`;
      return;
    }
    _cmp.data = d;
    _cmpShow();
  } catch (_) {
    if (seq === _cmp.seq) host.innerHTML = `<div class="cmp-err"><h1 class="page-title">${esc(t('cmp.err.h'))}</h1><p class="cmp-note">${esc(t('cmp.err.error'))}</p></div>`;
  }
}
// The two scans, a line each: when, and how far they read the same pages.
function _cmpScans(d) {
  const c = d.coverage || {}, known = !!c.known, both = c.read_by_both || 0;
  // The names of the columns go with the cells: a phone has no room for heads.
  const td = (key, v, cls) => `<td${cls ? ` class="${cls}"` : ''} data-l="${escAttr(t(key))}">${v}</td>`;
  const row = (s, which, alone) => `<tr><th scope="row">${esc(t('cmp.' + which))}</th>`
    + td('cmp.date', `<a href="#/s/${encodeURIComponent(s.url_id)}">${esc(_cmpWhen(s.completed_at || s.created_at) || s.url_id)}</a>${s.imported ? ` (${esc(t('arc.imported_l'))})` : ''}`)
    + td('cmp.pages', s.pages_scraped != null ? nfmt(s.pages_scraped) : '·', 't-num')
    + (known ? td('cmp.addr', nfmt(both + alone), 't-num') + td('cmp.alone', nfmt(alone), 't-num') : '')
    + td('cmp.span', esc(s.date_first_seen ? `${s.date_first_seen} → ${s.date_last_seen || ''}` : '·'), 't-date') + td('cmp.index_last', esc(s.index_last || '·'), 't-date') + `</tr>`;
  const b = d.before || {}, a = d.after || {};
  return `<div class="sc-wide"><table class="dt src-dt dt-stack cmp-scans"><thead><tr><th scope="col">${esc(t('cmp.scan'))}</th><th scope="col">${esc(t('cmp.date'))}</th><th scope="col" class="t-right">${esc(t('cmp.pages'))}</th>`
    + (known ? `<th scope="col" class="t-right">${esc(t('cmp.addr'))}</th><th scope="col" class="t-right">${esc(t('cmp.alone'))}</th>` : '')
    + `<th scope="col">${esc(t('cmp.span'))}</th><th scope="col">${esc(t('cmp.index_last'))}</th></tr></thead><tbody>`
    + row(b, 'before', c.read_only_before || 0) + row(a, 'after', c.read_only_after || 0) + `</tbody></table></div>`
    + (known ? '' : `<p class="cmp-note">${esc(t(b.reads_recorded === false || a.reads_recorded === false ? 'cmp.noreads' : 'cmp.cov.unknown'))}</p>`);
}
// A value, which opens the report that holds it with the search set on it.
function _cmpVal(v, uid, urls) {
  const s = String(v == null ? '' : v), shown = `<code class="cmp-v">${esc(CaseExport.visible(s.slice(0, 300)))}</code>`;
  if (!uid || !s || s.length > 200 || s.includes('"')) return shown;
  const q = urls ? 'view=urls&uq=' + encodeURIComponent(s) : 'q=' + encodeURIComponent('"' + s + '"');
  return `<a href="#/s/${encodeURIComponent(uid)}?${q}">${shown}</a>`;
}
// A value counts the captures that show it, as in the report. Up to 3.0 it
// counted the times it was met, several to a page: two such scans say that.
function _cmpChange(ch) {
  const met = !!_cmp.data && (_cmp.data.before || {}).captures_recorded === false;
  const lab = (k) => { if (k === 'occurrences' && met) k = 'met'; const v = t('cmp.f.' + k); return v === 'cmp.f.' + k ? k : v; };
  // The presence of a value in the words of the report, not of its file.
  const st = (v) => R2_STATE[R2_PRESENCE[v]];
  const val = (k, v) => v == null || v === '' ? '–' : k === 'state' ? t('urls.s.' + v) : k === 'presence' && st(v) ? t(st(v).label) : String(v);
  return Object.entries(ch || {}).map(([k, pair]) => `<span class="cmp-ch">${esc(`${lab(k)} ${val(k, pair[0])}\u00a0→ ${val(k, pair[1])}`)}</span>`).join(', ');
}
// Ten rows a group at first; the others are one click away, already loaded.
const CMP_FIRST = 10;
let _cmpGroup = 0;
function cmpExpand(btn) {
  const g = btn.dataset.g, body = btn.closest('tbody');
  if (!/^g\d+$/.test(g || '') || !body) return;
  const shown = [...body.querySelectorAll(`tr[data-g="${g}"][hidden]`)];
  shown.forEach(r => { r.hidden = false; });
  btn.closest('tr').remove();
  // The button is gone with its row: the first line it brought takes the focus.
  _r2Refocus(null, shown[0]);
}
// Absent because the other scan never read the page, or its index never
// listed the address: that says how the scans differ, not the site.
// Nor does the absence of what another version of the extraction read there.
const CMP_SILENT = new Set(['not_reread', 'not_listed', 'other_extractor']);
function _cmpRows(kind, list, urls, silent) {
  if (!list || !list.length) return '';
  const g = 'g' + (++_cmpGroup), first = silent ? 0 : CMP_FIRST, rest = list.length - first;
  const uid = kind === 'disappeared' ? _cmp.data && _cmp.data.before && _cmp.data.before.url_id : _cmp.data && _cmp.data.after && _cmp.data.after.url_id;
  return list.map((x, i) => `<tr data-g="${g}"${i >= first ? ' hidden' : ''}><td class="cmp-c-v">${_cmpVal(urls ? x.address : x.value, uid, urls)}`
      + (urls && x.state ? ` <span class="u-note-w">${esc(t('urls.s.' + x.state))}</span>` : '') + `</td>`
      + `<td class="cmp-c-k">${esc(t('cmp.one.' + kind))}</td>`
      + `<td class="cmp-c-d t-date">${kind === 'changed' ? '' : esc((x.first_seen || '…') + ' → ' + (x.last_seen || '…'))}</td>`
      + `<td class="cmp-c-a">${kind === 'changed' ? _cmpChange(x.changes) : (x.absence ? _cmpAbsence(x.absence) : '')}</td></tr>`).join('')
    + (rest > 0 ? `<tr class="cmp-morerow"><td colspan="4"><button type="button" class="btn-link" data-g="${g}" onclick="cmpExpand(this)">${esc(_plural(t(silent ? (urls ? 'cmp.silent_u' : list[0].absence === 'other_extractor' ? 'cmp.silent_x' : 'cmp.silent') : 'cmp.others').replace('{n}', nfmt(rest))))}</button></td></tr>` : '');
}
// What appeared, what is absent with the reasons that say something first,
// what changed, then in one folded line what the scans did not both read.
function _cmpTable(c, urls) {
  const rank = (x) => CMP_ABSENCE.indexOf(x.absence) === CMP_ABSENCE.indexOf('reread_after') ? 0 : 1;
  const heard = (l) => (l || []).filter(x => !CMP_SILENT.has(x.absence)), silent = (l) => (l || []).filter(x => CMP_SILENT.has(x.absence) && x.absence !== 'other_extractor'), version = (l) => (l || []).filter(x => x.absence === 'other_extractor');
  return `<table class="dt cmp-dt"><thead><tr><th scope="col">${esc(t(urls ? 'urls.col.addr' : 'rp.col.value'))}</th><th scope="col" class="cmp-c-k">${esc(t('cmp.col.diff'))}</th>`
    + `<th scope="col" class="cmp-c-d">${esc(t('cmp.col.seen'))}</th><th scope="col" class="cmp-c-a">${esc(t('cmp.col.why'))}</th></tr></thead><tbody>`
    + _cmpRows('appeared', heard(c.appeared), urls) + _cmpRows('disappeared', heard(c.disappeared).sort((x, y) => rank(x) - rank(y)), urls)
    + _cmpRows('changed', c.changed, urls)
    + _cmpRows('appeared', silent(c.appeared), urls, true) + _cmpRows('disappeared', silent(c.disappeared), urls, true)
    + _cmpRows('appeared', version(c.appeared), urls, true) + _cmpRows('disappeared', version(c.disappeared), urls, true) + `</tbody></table>`;
}
const CMP_KINDS = ['appeared', 'disappeared', 'changed', 'unchanged'];
function _cmpTotals(tt) {
  return CMP_KINDS.map(k => `<span class="cmp-n${(tt || {})[k] ? '' : ' is-zero'}"><span class="cmp-n-l">${esc(t('cmp.' + k))} </span>${nfmt((tt || {})[k] || 0)}</span>`).join('');
}
function _cmpCat(cat, c, open) {
  const tt = c.totals || {};
  if (!(tt.appeared || tt.disappeared || tt.changed)) return '';
  return `<details class="cmp-cat" id="cmp-cat-${escAttr(cat)}"${open ? ' open' : ''}><summary class="cmp-line">`
    + `${icon('chevron-right', 'ic-sm cmp-chev')}<h3>${esc(catLabel(cat))}</h3>${_cmpTotals(tt)}</summary>`
    + `<div class="cmp-in">${_cmpTable(c)}`
    + (c.truncated ? `<p class="cmp-note">${esc(t('cmp.truncated'))} <button type="button" class="btn-link" onclick="compareAll(${jsArg(cat)}, this)">${esc(t('cmp.all'))}</button></p>` : '')
    + `</div></details>`;
}
// A list cut at the limit is asked for again alone, up to 1000 values.
async function compareAll(cat, btn) {
  // Marked busy rather than disabled, which would drop the focus.
  if (btn && btn.getAttribute('aria-disabled') === 'true') return;
  if (btn) btn.setAttribute('aria-disabled', 'true');
  const { a, b, seq } = _cmp;
  try {
    const r = await fetch(API + '/api/s/' + encodeURIComponent(a) + '/compare?with=' + encodeURIComponent(b)
      + '&category=' + encodeURIComponent(cat) + '&limit=1000');
    const d = await r.json();
    if (!r.ok || seq !== _cmp.seq) { if (btn) btn.removeAttribute('aria-disabled'); return; }
    const id = cat === 'urls' ? 'cmp-urls' : 'cmp-cat-' + cat;
    const el = document.getElementById(id);
    if (!el) return;
    const had = !!btn && document.activeElement === btn;
    el.outerHTML = cat === 'urls' ? _cmpUrls(d.urls) : _cmpCat(cat, ((d.findings || {}).categories || {})[cat] || {}, true);
    // Drawn again whole, the button with it: the focus goes to its heading.
    const now = document.getElementById(id);
    if (had && now) _r2Refocus(null, now.querySelector('summary') || now.querySelector('h2'));
  } catch (_) { if (btn) btn.removeAttribute('aria-disabled'); }
}
function _cmpUrls(u) {
  if (!u) return '';
  if (!u.available) return `<section class="tl-sec" id="cmp-urls"><div class="r2-dhead"><h2 class="r2-name">${esc(t('urls.h'))}</h2></div><p class="cmp-note">${esc(t('cmp.urls.none.' + (['before', 'after', 'both'].includes(u.missing) ? u.missing : 'both')))}</p></section>`;
  // An address that went from answering to removed leads the transitions.
  const tr = Object.entries(u.transitions || {}).sort((x, y) => (y[0] === 'live->removed') - (x[0] === 'live->removed') || y[1] - x[1]);
  const trs = !tr.length ? '' : `<table class="dt cmp-trs"><thead><tr><th scope="col">${esc(t('cmp.before'))}</th><th scope="col">${esc(t('cmp.after'))}</th><th scope="col" class="t-right">${esc(t('urls.h'))}</th></tr></thead><tbody>`
    + tr.map(([k, n]) => { const [from, to] = k.split('->'); return `<tr><td>${esc(t('urls.s.' + from))}</td><td>${esc(t('urls.s.' + to))}</td><td class="t-num">${nfmt(n)}</td></tr>`; }).join('') + `</tbody></table>`;
  // Nothing that changed: no table of four headings and no line.
  const moved = ['appeared', 'disappeared', 'changed'].some(k => (u.totals || {})[k]);
  return `<section class="tl-sec" id="cmp-urls"><div class="cmp-line is-head"><h2 class="r2-name" tabindex="-1">${esc(t('urls.h'))}</h2>${_cmpTotals(u.totals)}</div>`
    + trs + (moved ? `<div class="cmp-in">${_cmpTable(u, true)}</div>` : '')
    + (u.truncated ? `<p class="cmp-note">${esc(t('cmp.truncated'))} <button type="button" class="btn-link" onclick="compareAll('urls', this)">${esc(t('cmp.all'))}</button></p>` : '')
    + `</section>`;
}
function _cmpHTML(d) {
  _cmp.data = d;
  const f = d.findings || {}, b = d.before || {}, a = d.after || {}, old = b.captures_recorded === false;
  return `<header class="cmp-head"><h1 class="domain">${esc(d.domain || '')}</h1><p>${esc(t('cmp.title'))}</p></header>`
    + Demo.compared((d.before || {}).url_id) + _cmpScans(d) + `<p class="cmp-note">${esc(t('cmp.note'))}</p>`
    + (old !== (a.captures_recorded === false) ? `<p class="cmp-note">${esc(t(old ? 'cmp.older.before' : 'cmp.older.after'))}</p>` : (b.extractor || null) !== (a.extractor || null) ? `<p class="cmp-note">${esc(t('cmp.extractor'))}</p>` : '')
    + `<section class="tl-sec" id="cmp-findings">${_cmpFindings(f)}</section>`
    + _cmpUrls(d.urls);
}
/* The categories, a line each that unfolds, their four counts in columns.
   The registry's levels come first in the order the report uses, and inside
   a level the category that differs most; a head sorts by its own count. */
function _cmpOrder(cats) {
  const tt = (c) => cats[c].totals || {}, moved = (c) => (tt(c).appeared || 0) + (tt(c).disappeared || 0) + (tt(c).changed || 0);
  const level = (c) => { const m = CAT_META[c] || {}; return (m.group === 'sensitive' ? 0 : 10) + Math.max(0, TIERS.indexOf(m.level || 'BACKGROUND')); };
  const by = CMP_KINDS.includes(_cmp.sort) ? (x, y) => (tt(y)[_cmp.sort] || 0) - (tt(x)[_cmp.sort] || 0) : (x, y) => level(x) - level(y);
  return Object.keys(cats).sort((x, y) => by(x, y) || moved(y) - moved(x));
}
function _cmpFindings(f) {
  const cats = f.categories || {};
  let opened = 0;
  const body = _cmpOrder(cats).map(c => { 
    // Open on the first two that say something, not on what one scan missed.
    const x = cats[c], says = (x.changed || []).length || [...(x.appeared || []), ...(x.disappeared || [])].some(v => !CMP_SILENT.has(v.absence));
    const h = _cmpCat(c, x, says && opened < 2);
    if (h && says) opened += 1;
    return h;
  }).join('');
  const left = _cmpNotSearched(f.not_searched);
  if (!body) return `<p class="cmp-note">${esc(t(f.compared === 0 ? 'cmp.nocommon' : left ? 'cmp.same_in' : 'cmp.same'))}</p>` + left;
  const head = (k) => `<span class="cmp-n"><button type="button" class="th-sort" data-fk="cmpsort:${k}" aria-pressed="${_cmp.sort === k}" title="${escAttr(t('cmp.sort').replace('{k}', () => t('cmp.' + k)))}" onclick="cmpSort(${jsArg(k)})">${esc(t('cmp.' + k))}${icon('arrow-up', 'ic-sm')}</button></span>`;
  return `<div class="cmp-line is-head cmp-heads"><h2 class="r2-name">${esc(t('rp.table'))}</h2>${CMP_KINDS.map(head).join('')}</div>`
    + `<div class="cmp-line cmp-all"><span>${esc(t('cmp.every'))}</span>${_cmpTotals(f.totals)}</div>` + body + left;
}
// The categories one of the scans did not look for: named, and nothing more.
function _cmpNotSearched(ns) {
  const list = (k) => ((ns || {})[k] || []).filter(c => !MERGED_AWAY_CATS.has(c));
  const b = list('before'), a = list('after');
  const rows = [['before', b.filter(c => !a.includes(c))], ['after', a.filter(c => !b.includes(c))], ['both', b.filter(c => a.includes(c))]]
    .filter(([, cats]) => cats.length);
  if (!rows.length) return '';
  return `<section class="tl-sec" id="cmp-notsearched"><div class="cmp-line is-head"><h2 class="r2-name">${esc(t('cmp.ns.h'))}</h2></div>`
    + `<p class="cmp-note">${esc(t('cmp.ns.note'))}</p><table class="dt cmp-ns"><tbody>`
    + rows.map(([k, cats]) => `<tr><th scope="row">${esc(t('cmp.ns.' + k))}</th><td>${esc(cats.map(catLabel).sort((x, y) => x.localeCompare(y, LANG)).join(', '))}</td></tr>`).join('')
    + `</tbody></table></section>`;
}
// By one of the counts; the same head again goes back to the levels.
function cmpSort(k) {
  if (!_cmp.data) return;
  _cmp.sort = _cmp.sort === k || !CMP_KINDS.includes(k) ? 'level' : k;
  const host = document.getElementById('cmp-findings'), fk = _r2FocusKey();
  if (host) host.innerHTML = _cmpFindings(_cmp.data.findings || {});
  _r2Refocus(fk);
}

function report2RenderMain() {
  const main = document.getElementById('r2-main');
  if (!main) return;
  _r2MoreJob++;   // rows still being appended belong to the panel this replaces
  const fk = _r2FocusKey();
  if (report2State.view === 'activity') { main.innerHTML = report2TimelineHTML(); _r2Fade(main); _r2Refocus(fk); return; }
  if (report2State.view === 'urls') { main.innerHTML = report2UrlsHTML(); _urlsFetch(false); _r2Fade(main); _r2Refocus(fk); return; }
  if (report2State.view === 'text') { main.innerHTML = ''; Watch.drawTexts(); return; }
  if (report2State.view === 'changes') { PageHistory.render(); return; }
  if (report2State.view === 'cards') { CardView.render(); return; }
  if (report2State.view === 'marks') { main.innerHTML = report2MarksHTML(); _r2Refocus(fk); return; }

  // Whole-scan empty state: nothing was found in any category. Say so plainly
  // (with the scope that was searched) rather than showing a blank panel.
  if (!_r2.found.length) {
    const m = (_r2.info && _r2.info.scanMeta) || {};
    // The pages read, not those chosen: a scan that got none searched nothing.
    const read = m.pages_scraped != null ? m.pages_scraped : m.snapshots_analyzed || 0;
    const partial = _scanPartial(m) || !!m.pages_unextracted;
    // How many categories, only where the scan recorded those it searched.
    const c = Array.isArray(m.categories_searched) ? _r2ScopeCats().length : null;
    const said = c == null ? 'rp.empty.any' : c === 1 ? 'rp.empty.cat1' : 'rp.empty.cats';
    main.innerHTML =
      `<div class="r2-noresults">
        ${icon('search', 'ic-lg')}
        <div class="r2-noresults-title">${t('No findings')}</div>
        <div class="r2-noresults-sub">${esc(_r2NothingRead() ? t('rp.empty.nopage') : _plural(t(said).replace('{c}', () => nfmt(c)).replace('{n}', () => nfmt(Number(read) || 0))))}</div>
        ${partial ? `<div class="r2-noresults-sub">${esc(t('rp.empty.partial'))}</div>` : ''}
      </div>`;
    _r2Fade(main);
    _r2Refocus(fk);
    return;
  }

  // A filter searches the whole report. It used to search only the open
  // category, so "acme" typed on API keys answered "nothing matches" while
  // some thirty values matched elsewhere.
  const q = _r2Query();
  if (q) {
    const only = report2State.filterCat && _r2CatOk(report2State.filterCat) ? report2State.filterCat : null;
    const n = _r2List().rows.length;
    const said = (only ? t('filter.in').replace('{c}', catLabel(only)) : t('filter.all'))
      .replace('{n}', n).replace('{q}', () => report2State.filter.trim());
    // The query is in its field and the count beside the name of the list:
    // here, only where else to look.
    const line = (only ? `<p class="r2-filterall"><span>${esc(t('filter.only').replace('{c}', () => catLabel(only)))}</span> <button type="button" class="btn-link r2-filterbtn" onclick="report2FilterWiden()">${esc(t('filter.widen'))}</button></p>` : '')
      + (_r2Q.errors.length ? `<div class="r2-qerr" role="alert"><p>${esc(t('filter.bad'))}</p><ul>${_r2Q.errors.map(e => `<li><code>${esc(e.raw)}</code> ${esc(_r2QueryError(e))}</li>`).join('')}</ul></div>` : '')
      + (_r2Q.read < _r2.findings.length ? `<p class="r2-qerr" role="alert">${esc(t('filter.late').replace('{n}', nfmt(_r2Q.read)).replace('{m}', nfmt(_r2.findings.length)))}</p>` : '');
    main.innerHTML = line + (only ? report2CatBlock(only) : report2ListBlock());
    _r2AfterRows(main);
    _r2Announce(said);
    _r2Refocus(fk);
    return;
  }
  const cat = report2State.openCat;
  main.innerHTML = cat && cat !== '__all__'
    ? report2CatBlock(cat, (!_r2.byCat.has(cat) || !_r2.byCat.get(cat).length))
    : report2ListBlock();
  _r2AfterRows(main);
  _r2Fade(main);
  _r2Refocus(fk);
}
// A scan that read no page at all: nothing was searched in it.
function _r2NothingRead() { return !_r2.findings.length && ((_r2.info && _r2.info.scanMeta) || {}).pages_scraped === 0; }
// Why a term of the search was left out, with the names close to one that no
// field has.
function _r2QueryError(e) {
  if (e.why === 'date' && /^-?(before|after|avant|apr[eè]s):/i.test(e.raw)) return t('qe.month');
  if (e.why === 'field') {
    const near = _r2Known().noted.filter(n => n.split('.').some(p => p.slice(0, 3) === Query.fold(e.name).slice(0, 3))).slice(0, 4);
    if (near.length) return t('qe.field_near').replace('{n}', () => near.map(n => n + ':').join(', '));
  }
  return t('qe.' + e.why);
}
// "Search every category": the button goes with the restriction it lifts;
// the filter field keeps the search going.
function report2SearchPages(words) {
  report2SetView('text');
  const el = document.getElementById('pagesearch-input');
  if (el) { el.value = words || ''; el.focus(); runPageSearch(); }
}
function report2FilterWiden() {
  report2OpenCat('__all__');
  _r2Refocus(null, '#r2-filter');
}
// What a freshly drawn table needs from script: the header box of a partial
// selection, and the line of the finding whose detail is open.
function _r2AfterRows(main) {
  const all = main.querySelector('.r2-selall');
  if (all) {
    const rows = _r2List().rows, sel = report2State.selected;
    const n = rows.reduce((k, f) => k + (sel.has(_r2.idx.get(f)) ? 1 : 0), 0);
    all.checked = n > 0 && n === rows.length;
    all.indeterminate = n > 0 && n < rows.length;
  }
}

// Retrigger a short fade-in on the freshly-rendered panel content (respects
// prefers-reduced-motion via the CSS).
function _r2Fade(main) {
  main.classList.remove('r2-anim');
  void main.offsetWidth;   // force reflow so the animation replays
  main.classList.add('r2-anim');
}

/* ---- The table ----
   A real <table>: a reader of a screen reader hears a column header with each
   cell, and every column a reader would sort by sorts. One line per value,
   with the trace of when it was seen on the axis of the whole scan. */
/* The columns that qualify a value, in order; the box, the value and its
   buttons are always there. Several categories in one table take the category;
   one alone takes the field that tells its rows apart (Pivots.COLUMN): the
   form a hidden field was sent to, the property of a meta tag. */
const R2_COLS = ['cat', 'note', 'page', 'first', 'last', 'trace', 'state', 'occ'];
const _R2_NOTE_CODE = new Set(['form_action', 'context', 'sample_url', 'entries', 'file', 'claims', 'raw', 'signal']);
// The field of the column of a category, when a finding of it has it.
function _r2NoteCol(cat) {
  if (!_r2.noteCols) _r2.noteCols = new Map();
  if (!_r2.noteCols.has(cat)) {
    const k = Pivots.COLUMN[cat];
    _r2.noteCols.set(cat, k && (_r2.byCat.get(cat) || []).some(f => _r2NoteText(f, k)) ? k : '');
  }
  return _r2.noteCols.get(cat);
}
// A noted field as one text; the parts of an object with their names.
function _r2NoteText(f, name) {
  const own = _r2Notes(f).find(n => n[0] === name);
  if (own) return own[1];
  return _r2Notes(f).filter(n => n[0].startsWith(name + '.')).map(n => `${n[0].slice(name.length + 1)} ${n[1]}`).join(', ');
}
function _r2ColsShown(multi) {
  // The reader's own (display.js), less what the headings of the groups say.
  const by = report2State.group, said = by === 'f:' + _r2.noteCol ? 'note' : by, own = Display.get();
  if (own.view === 'values') return [];
  return R2_COLS.filter(c => own.cols.includes(c) && c !== said && (c === 'cat' ? multi : c === 'note' ? !multi && !!_r2.noteCol : true));
}
function _r2Cols() { return 3 + (_r2.cols || R2_COLS).length; }
function _r2Pct(mi) {                        // month index -> 0..100 across the scan
  const span = Math.max(1, _r2.globalHi - _r2.globalLo);
  return Math.max(0, Math.min(100, ((mi - _r2.globalLo) / span) * 100));
}
/* When a value was seen, on the axis of the whole scan: one piece per run of
   years with a capture that shows it, so a gap is a gap. A report from before
   the index of captures only knows both ends, and draws one piece. */
function _r2Spans(f) {
  if (f._sp) return f._sp;
  const a = _r2Month(f.first_seen), b = _r2Month(f.last_seen);
  if (a == null) return (f._sp = []);
  const end = b == null ? a : b;
  let out = [[a, end]];
  if (f.metadata && f.metadata.pages) {
    const years = [...new Set(_r2PagesOf(f).map(p => Number(p.ts.slice(0, 4))))].filter(y => y >= Math.floor(a / 12) && y <= Math.floor(end / 12)).sort((x, y) => x - y);
    if (years.length) {
      out = [];
      for (const y of years) {
        const last = out[out.length - 1];
        if (last && last[1] >= y * 12 - 1) last[1] = y * 12 + 11; else out.push([y * 12, y * 12 + 11]);
      }
      out[0][0] = a; out[out.length - 1][1] = end;
    }
  }
  return (f._sp = out);
}
function _r2Trace(f, big) {
  const a = _r2Month(f.first_seen), b = _r2Month(f.last_seen);
  if (a == null) return '<span class="dim">·</span>';
  const st = R2_STATE[_r2State(f)];
  const single = b == null || b === a;
  const say = `${f.first_seen}${single ? '' : ' → ' + f.last_seen}, ${t(st.label)}`;
  const runs = _r2Spans(f).map(([x, y]) => `<i style="left:${_r2Pct(x).toFixed(1)}%;width:${(_r2Pct(y) - _r2Pct(x)).toFixed(1)}%"></i>`).join('');
  return `<span class="trace${big ? ' trace-lg' : ''} is-${st.cls}" style="--b:${_r2Pct(b == null ? a : b).toFixed(1)}%" role="img" aria-label="${escAttr(say)}" title="${escAttr(say)}">`
    + `<span class="trace-in">${runs}<span class="trace-b"></span></span></span>`;
}
function _r2Axis() {
  const y0 = Math.floor(_r2.globalLo / 12), y1 = Math.floor(_r2.globalHi / 12);
  if (y1 <= y0) return `<span class="axis"><span class="axis-in"><i class="ax-l" style="--x:0%">${y0}</i></span></span>`;
  const mid = Math.round((y0 + y1) / 2);
  const at = (y) => _r2Pct(y * 12).toFixed(1) + '%';
  return `<span class="axis"><span class="axis-in"><i class="ax-l" style="--x:0%">${y0}</i>`
    // Not when a short history puts it against one of the two others.
    + (mid > y0 && mid < y1 && Math.abs(_r2Pct(mid * 12) - 50) <= 6 ? `<i style="--x:${at(mid)}">${mid}</i>` : '')
    + `<i class="ax-r" style="--x:100%">${y1}</i></span></span>`;
}
function _r2Th(col, label, cls, full) {
  const s = report2State.sort;
  const on = s.col === col;
  const sort = on ? (s.dir === 'asc' ? 'ascending' : 'descending') : 'none';
  return `<th scope="col" class="${cls || ''}" data-col="${col}" aria-sort="${sort}"><button type="button" class="th-sort"${full ? ` title="${escAttr(full)}" aria-label="${escAttr(full)}"` : ''} onclick="report2Sort(${jsArg(col)})">${esc(label)}${icon('arrow-up', 'ic-sm')}</button></th>`;
}
function _r2Head() {
  const TH = {
    cat: () => _r2Th('cat', t('rp.col.cat'), 'c-cat'),
    note: () => _r2Th('note', _noteName(_r2.noteCol), 'c-note'),
    page: () => _r2Th('page', t('rp.col.page'), 'c-page'),
    first: () => _r2Th('first', t('rp.col.first_s'), 'c-first', t('rp.col.first')),
    last: () => _r2Th('last', t('rp.col.last_s'), 'c-last', t('rp.col.last')),
    trace: () => `<th scope="col" class="c-trace">${_r2Axis()}<span class="sr-only">${esc(t('rp.col.trace'))}</span></th>`,
    state: () => _r2Th('state', t('rp.col.state'), 'c-state'),
    occ: () => _r2Th('occ', _r2OccWord(), 'c-occ t-right'),
  };
  return `<thead><tr>`
    + `<th scope="col" class="c-sel"><input type="checkbox" class="r2-selall" aria-label="${escAttr(t('rp.sel.all'))}" onclick="report2SelectAll(event)"></th>`
    + _r2Th('value', t('rp.col.value'), 'c-val')
    + _r2.cols.map(c => TH[c]()).join('')
    + `<th scope="col" class="c-copy"><span class="sr-only">${esc(t('rp.col.actions'))}</span></th>`
    + `</tr></thead>`;
}
const _R2_TD = {
  cat: (f) => `<td class="c-cat"><span class="lvl tier-${_r2RowTier(f).toLowerCase()}" title="${escAttr(catLabel(f.category) + ', ' + _tierName(_r2RowTier(f)))}"><span class="shape" aria-hidden="true"></span><span class="lvl-w">${esc(catLabel(f.category))}</span></span></td>`,
  note: (f) => { const own = _r2NoteText(f, _r2.noteCol).replace(/\s+/g, ' '), word = _r2Word(f.category, _r2.noteCol, own), v = (word || own).replace(/_/g, word ? ' ' : '_'), w = _r2Short(v, 160);
    return `<td class="c-note"${w.length > 40 ? ` title="${escAttr(_r2Short(v, 600))}"` : ''}>${_R2_NOTE_CODE.has(_r2.noteCol) && !word ? `<code>${esc(w)}</code>` : esc(_r2.noteCol === 'type' ? w.replace(/_/g, ' ') : w)}</td>`; },
  // In place of a page, where no page read shows the value.
  page: (f) => { if (_r2IndexOnly(f)) return `<td class="c-page">${esc(t('rp.index_only'))}</td>`;
    const u = _r2Read.pages(f)[0] || ''; return `<td class="c-page"${u ? ` title="${escAttr(_r2Short(u, 600))}"` : ''}>${esc(_r2Short(_r2OwnPath(u), 160))}</td>`; },
  first: (f) => `<td class="c-first t-date">${esc(f.first_seen || '·')}</td>`,
  // Where a row is not a line of cells, both dates are written here, as one
  // piece that no line cuts in two (styles.css); a value seen once has one.
  last: (f) => `<td class="c-last t-date"${f.first_seen && f.first_seen !== f.last_seen ? ` data-from="${escAttr(f.first_seen)}"` : ''}>${esc(String(f.last_seen || '·').slice(0, 4))}<span class="c-mo">${esc(String(f.last_seen || '').slice(4))}</span></td>`,
  trace: (f) => `<td class="c-trace">${_r2Trace(f)}</td>`,
  state: (f) => `<td class="c-state">${_r2StateTag(f)}</td>`,
  occ: (f) => `<td class="c-occ t-num">${nfmt(_r2Captures(f))}</td>`,
};
// A page of the site by its path; any other by its whole address.
function _r2OwnPath(u) {
  const own = String((_r2.job && _r2.job.domain) || '').toLowerCase();
  return own && u.startsWith(own + '/') ? u.slice(own.length) : u;
}
/* The rows, and the heading of each group when the table is grouped. "from"
   is where the list starts in the whole of it, so that rows added later do
   not repeat the heading they follow. */
function _r2Rows(list, from) {
  const at = _r2.groupAt, start = from || 0, cells = _r2.cols.map(c => _R2_TD[c]), cut = Display.get().view === 'compact';
  return list.map((f, k) => {
    const g = at && at[start + k], head = g && g !== at[start + k - 1] ? _r2GroupRow(g) : '';
    const i = _r2.idx.get(f), sel = report2State.selected.has(i);
    const pages = _r2PagesOf(f), href = pages.length ? pages[pages.length - 1].href : (f.metadata && f.metadata.source_url);
    return head + `<tr class="r2-row${(_caseOf(f) || {}).s === 'aside' ? ' is-aside' : ''}${sel ? ' is-selected' : ''}${_r2.openIdx === i ? ' is-open' : ''}" data-i="${i}">`
      + `<td class="c-sel"><input type="checkbox" class="r2-sel" aria-label="${escAttr(t('rp.sel.v').replace('{v}', () => _r2Short(f.value, 60)))}"${sel ? ' checked' : ''} onclick="report2Select(event)"></td>`
      + `<td class="c-val"><span class="r2-val-text"${cut && f.value.length > 24 ? ` title="${escAttr(_r2Short(_writtenValue(f), 1000))}"` : ''}>${_r2Mark(_writtenValue(f))}</span>${_r2Chip(f)}${_r2SrcBadges(f)}${_r2WhyHTML(f)}${SiteFiles.mark(f)}${Crossscan.mark(f)}${Watch.mark(f)}${_caseMark(f)}</td>`
      + cells.map(td => td(f)).join('')
      + `<td class="c-copy"><button class="r2-copy" title="${escAttr(t('Copy'))}" onclick="report2Copy(event)" aria-label="${escAttr(t('Copy'))}">${icon('copy', 'ic-sm')}</button>`
      + (_safeHref(href) ? `<a class="r2-copy src-link" href="${_safeHref(href)}" target="_blank" rel="noopener noreferrer" title="${escAttr(t('rp.src.last'))}" aria-label="${escAttr(t('rp.src.last'))}">${icon('external', 'ic-sm')}</a>` : '')
      + `<button type="button" class="r2-open" onclick="report2Open(event)" aria-label="${escAttr(t('rp.detail.open'))}" title="${escAttr(t('rp.detail.open'))}">${icon('chevron-right', 'ic-sm')}</button></td>`
      + `</tr>`;
  }).join('');
}
// The value, with the words of the search marked in it. A control or a mark
// that turns the direction of the line is written as its code: the page can
// hold one to show another value than it has (CaseExport.visible).
function _r2Mark(value) {
  if (!_r2Query()) return esc(CaseExport.visible(String(value == null ? '' : value)));
  _r2Matcher();
  return _r2MarkIn(value, _r2Q.words);
}
/* A row whose value does not say why it is there: the field that brought it,
   and its text around the word found. */
function _r2WhyHTML(f) {
  const why = _r2Query() ? _r2Q.hits.get(f) : null;
  if (!why || !why.length) return '';
  return why.slice(0, 3).map(w => `<span class="r2-why">${t('filter.why').replace('{k}', () => `<code>${esc(w.name)}</code>`)} <code>${_r2MarkIn(_r2Around(w.text, w.word, 120), [w.word])}</code></span>`).join('');
}
// n characters of a text around a word of it, the cuts marked.
function _r2Around(text, word, n) {
  const s = String(text).replace(/\s+/g, ' '), k = Math.max(0, Query.fold(s).indexOf(word));
  const from = s.length <= n ? 0 : Math.max(0, Math.min(k - Math.floor(n / 3), s.length - n));
  return (from ? '…' : '') + s.slice(from, from + n) + (from + n < s.length ? '…' : '');
}
function _r2MarkIn(value, words) {
  const v = CaseExport.visible(String(value == null ? '' : value)), low = Query.fold(v), hits = [];
  for (const w of words) { const n = Query.fold(w), k = n ? low.indexOf(n) : -1; if (k >= 0) hits.push([k, k + n.length]); }
  if (!hits.length || low.length !== v.length) return esc(v);
  hits.sort((a, b) => a[0] - b[0]);
  let out = '', at = 0;
  for (const [a, b] of hits) { if (a < at) continue; out += esc(v.slice(at, a)) + `<mark>${esc(v.slice(a, b))}</mark>`; at = b; }
  return out + esc(v.slice(at));
}
/* ---- Groups ----
   The same rows, gathered by what they share: a category, an identifier, the
   page that first showed them, a host, a year, a state, the form of the value,
   or any field the extractor noted ("f:form_action"). A value that has several
   (the files of a listed folder) stands under each. Every heading can become
   the filter of its rows. */
function _r2GroupsOf(f, by) {
  const none = (label) => [{ key: '~', label: t(label), last: true }];
  const facet = (name, label) => { const l = Pivots.facet(f, name); return l.length ? [{ key: l[0], label: l[0], query: [name, l[0], true] }] : none(label); };
  if (by === 'cat') return [{ key: f.category, label: catLabel(f.category), query: ['cat', f.category] }];
  if (by === 'state') { const k = _r2State(f); return [{ key: k, label: t(R2_STATE[k].label), query: ['state', k] }]; }
  if (by === 'new' || by === 'gone') { const y = String((by === 'gone' ? f.last_seen : f.first_seen) || '').slice(0, 4); return y ? [{ key: y, label: y, query: [by, y] }] : none('rp.g.undated'); }
  if (by === 'review') { const s = (_caseOf(f) || {}).s; return s ? [{ key: s, label: t('cf.' + s), query: ['review', s] }] : [{ key: '~', label: t('cf.none'), last: true, query: ['review', 'none'] }]; }
  if (by === 'scan') return Crossscan.groups(f);
  if (by === 'term') return Watch.groups(f);
  if (by === 'shape') return facet('shape', 'rp.g.nofield');
  if (by === 'ext') return facet('ext', 'rp.g.noext');
  if (by === 'site') return facet('site', 'rp.g.nosite');
  if (by.startsWith('f:')) {
    const name = by.slice(2), own = _r2Notes(f).find(n => n[0] === name);
    return own ? [...new Set(own[2])].slice(0, 100).map(v => ({ key: '=' + v, label: _r2Short((_r2Word(f.category, name, v) || v).replace(/\s+/g, ' '), 160), query: v.length <= 200 && !/[\r\n]/.test(v) ? ['m.' + name, v, true] : null })) : none('rp.g.nofield');
  }
  const p = _r2PagesOf(f)[0], addr = _r2Read.pages(f)[0];
  if (!p || !addr) return none('rp.g.nopage');
  if (by === 'host') { const h = addr.split('/')[0]; return [{ key: h, label: h, query: ['host', h, true] }]; }
  // An address, whatever the capture: the dates are on the rows.
  return [{ key: addr, label: addr, href: p.href, query: ['page', addr, true] }];
}
// The identifiers seen in unrelated categories, worked out once.
function _r2Crossings() { return _r2.crossings || (_r2.crossings = Pivots.crossings(_r2Links())); }
/* The rows in the order of their groups; _r2.groupAt says which group each
   one stands in. */
function _r2Grouped(rows) {
  const by = report2State.group;
  _r2.groupAt = null;
  if (!by) return rows;
  let order = [];
  if (by === 'id') {
    const here = new Set(rows), under = new Set(), rank = new Map(rows.map((f, k) => [f, k]));
    for (const c of _r2Crossings()) {
      const list = c.idx.map(i => _r2.findings[i]).filter(f => here.has(f)).sort((a, b) => rank.get(a) - rank.get(b));
      if (!list.length) continue;
      list.forEach(f => under.add(f));
      order.push({ g: { key: c.key, label: [c.say, ...c.also].slice(0, 3).join(', '), code: true, note: t('pv.k.' + c.kind), of: c.idx.length, query: ['id', Pivots.named(c.key), true] }, list });
    }
    const rest = rows.filter(f => !under.has(f));
    if (rest.length) order.push({ g: { key: '~', label: t('rp.g.noid') }, list: rest });
  } else {
    const at = new Map();
    for (const f of rows) for (const g of _r2GroupsOf(f, by)) { if (!at.has(g.key)) at.set(g.key, { g, list: [] }); at.get(g.key).list.push(f); }
    // A value stands under the first page that showed it, and the filter of
    // a page lists every value seen there: the heading says of how many.
    if (by === 'page' || by === 'host') {
      const seen = new Map();
      for (const f of rows) for (const k of (by === 'page' ? _r2Read.pages(f) : _r2Read.hosts(f))) seen.set(k, (seen.get(k) || 0) + 1);
      for (const o of at.values()) if (!o.g.last && seen.has(o.g.key)) o.g.of = seen.get(o.g.key);
    }
    // Years run forward; everything else starts with the group that holds
    // most. What has nothing to be gathered by comes last.
    order = [...at.values()].sort((a, b) => (a.g.last ? 1 : 0) - (b.g.last ? 1 : 0)
      || (by === 'new' || by === 'gone' ? (a.g.key < b.g.key ? -1 : 1) : b.list.length - a.list.length));
  }
  _r2.groupAt = order.flatMap(o => { o.g.n = o.list.length; return o.list.map(() => o.g); });
  return order.flatMap(o => o.list);
}
function _r2GroupRow(g) {
  const n = g.of && g.of !== g.n ? t('rp.g.n_of').replace('{n}', nfmt(g.n)).replace('{m}', nfmt(g.of)) : t(g.n === 1 ? 'rp.g.n1' : 'rp.g.n').replace('{n}', nfmt(g.n));
  return `<tr class="r2-grow"><th scope="rowgroup" colspan="${_r2Cols()}"><span class="r2-gl">${g.code ? `<code>${esc(g.label)}</code>` : esc(g.label)}</span>`
    + (g.note ? `<span class="r2-gn">${esc(g.note)}</span>` : '') + `<span class="r2-gn">${esc(n)}</span>`
    + (g.query && !_r2InForce().pick ? `<button type="button" class="btn-link" onclick="report2OnlyGroup(${jsArg(Query.term(g.query[0], g.query[1], g.query[2]))})">${esc(t('rp.g.only'))}</button>` : '')
    + (_safeHref(g.href) ? `<a class="btn-link" href="${_safeHref(g.href)}" target="_blank" rel="noopener noreferrer">${esc(t('rp.fd.open'))}</a>` : '')
    + `</th></tr>`;
}
/* The sort as a choice, beside the head of the table and where it is not:
   the list, the values alone, a narrow window. The order by level is the one
   no column shows, and says what comes next within a level: the captures in
   one category, the categories in the order of the rail in a list of
   several (_r2List), each by its captures. The order in force is always one
   of the choices, even where its column is not (a list sorted by category,
   then one category opened from it; ?sort=src), so the choice says it and
   the order by level is one change away. */
function _r2SortBy(kind) {
  const s = report2State.sort, note = kind !== '__list__' && _r2NoteCol(kind);
  const names = [['level', t(kind === '__list__' ? 'rp.sort.level_cat' : 'rp.sort.level')], ['occ', _r2OccWord()], ['value', t('rp.col.value')], ...(kind === '__list__' || s.col === 'cat' ? [['cat', t('rp.col.cat')]] : []), ...(note || s.col === 'note' ? [['note', note ? _noteName(note) : t('rp.g.fields')]] : []),
    ['first', t('rp.col.first')], ['last', t('rp.col.last')], ['state', t('rp.col.state')], ['page', t('rp.col.page')], ...(s.col === 'src' ? [['src', t('rp.col.src')]] : [])];
  const way = t(s.dir === 'asc' ? 'rp.sort.asc' : 'rp.sort.desc');
  return `<span class="r2-sortby"><label>${esc(t('rp.sort'))} <select class="input input-sm" id="r2-sort" data-fk="sortby" onchange="report2Sort(this.value)">${names.map(([k, w]) => `<option value="${k}"${s.col === k ? ' selected' : ''}>${esc(w)}</option>`).join('')}</select></label>`
    + `<button type="button" class="btn btn-ghost btn-icon btn-sm${s.dir === 'desc' ? ' is-desc' : ''}" data-fk="sortway" onclick="report2Sort(${jsArg(s.col)})" title="${escAttr(way)}" aria-label="${escAttr(way)}">${icon('arrow-up', 'ic-sm')}</button></span>`;
}
function _r2GroupOk(v) { return R2_GROUPS.includes(v) || /^f:[\w.-]{1,60}$/.test(v || ''); }
function report2SetGroup(v) { report2State.group = _r2GroupOk(v) ? v : ''; report2State.rows = {}; report2Render(); _r2SyncUrl(true); }
// What a list can be gathered by: the same for every list, then the fields
// that at least two of its rows have.
function _r2GroupOptions(kind) {
  const now = report2State.group, opt = (v, label) => `<option value="${escAttr(v)}"${now === v ? ' selected' : ''}>${esc(label)}</option>`;
  const rows = kind === '__list__' ? _r2List().rows : _r2CatRows(kind), has = new Map();
  for (const f of rows) for (const [k] of _r2Notes(f)) has.set(k, (has.get(k) || 0) + 1);
  const fields = [...has].filter(([k, n]) => n > 1 && _r2GroupOk('f:' + k)).sort((a, b) => b[1] - a[1]).map(([k]) => k);
  if (now.startsWith('f:') && !fields.includes(now.slice(2))) fields.unshift(now.slice(2));
  return opt('', t('rp.g.none')) + R2_GROUPS.filter(g => g && (g !== 'cat' || kind === '__list__') && (g !== 'scan' || now === g || Crossscan.any()) && (g !== 'term' || now === g || Watch.any())).map(g => opt(g, t('rp.g.' + g))).join('')
    + (fields.length ? `<optgroup label="${escAttr(t('rp.g.fields'))}">${fields.map(k => opt('f:' + k, _noteName(k))).join('')}</optgroup>` : '');
}
// A term added to the search from anywhere in the report, or taken out when
// it is already in it.
function report2AddTerm(field, value, only) { report2AddQuery(Query.term(field, value), only); }
// Words in the search put aside the category or the level open: what is to
// narrow the rows of that list keeps it, as what was chosen during a search.
function _r2KeepOpen() {
  if (_r2Query()) return;
  const s = report2State, on = _r2InForce();
  s.filterCat = on.cat; s.filterTier = on.tier;
}
// "Only these" under the heading of a group: the rows of that group, in the
// list it stands in.
function report2OnlyGroup(piece) { _r2KeepOpen(); report2AddQuery(piece); }
// only: alone on the whole report, instead of on top of the filters in force.
function report2AddQuery(piece, only) {
  const s = report2State;
  if (only) { s.openCat = '__all__'; s.tier = null; s.pick = null; s.presence = 'all'; s.period = null; s.filterCat = null; s.filterTier = null; }
  if (s.view !== 'activity') s.view = 'cats';
  if (document.body.classList.contains('fd-open') && !_fdDocked()) closeFindingDrawer();
  if (s.group && piece.startsWith(s.group + ':')) s.group = '';
  // Everything is drawn again, not only the list: the view may have changed,
  // and with it the tokens, the period and what stands beside the list.
  s.filter = only ? piece : Query.toggle(s.filter, piece);
  if (!_r2Query()) { s.filterCat = null; s.filterTier = null; }
  s.rows = {};
  report2Render();
  _r2SyncUrl(true);
  _r2Refocus(null, '#r2-main .r2-name');
}
// A table with its head, its first rows, and the bar to the following ones.
function _r2Table(list, kind, shown, multi) {
  _r2.multi = !!multi;
  _r2.noteCol = multi ? '' : _r2NoteCol(kind);
  _r2.cols = _r2ColsShown(!!multi);
  list = _r2.shownList = _r2Grouped(list);
  // A value stands under each group it has: the rows to draw are counted
  // on the list grouped, or a short list was cut in the middle of a group.
  if (_r2.groupAt) shown = _r2RowsDrawn(kind, list.length);
  return `<div class="dt-wrap"><table class="dt findings${multi ? '' : ' is-onecat'}${_r2.cols.includes('note') ? ' has-note' : ''}">${_r2Head()}<tbody>`
    + _r2Rows(list.slice(0, shown))
    + _r2MoreRow(kind, shown, list.length, multi)
    + `</tbody></table></div>`;
}
function _r2MoreRow(kind, shown, total, multi) {
  const bar = _r2MoreHTML('rows', kind, shown, total);
  return bar ? `<tr class="r2-more-row"><td colspan="${_r2Cols()}">${bar}</td></tr>` : '';
}

// A value shortened for a name or a label, its cut marked.
function _r2Short(v, n) { const s = CaseExport.visible(String(v ?? '')); return s.length <= n ? s : s.slice(0, n - 1) + '…'; }
// A value shortened for a narrow place always says it was: an ellipsis, and the
// whole value on hover. A key cut silently at 42 characters looked complete.
function _r2Cut(v, n, cls) {
  const s = String(v), c = cls || 'r2-k';
  if (s.length <= n) return `<span class="${c}">${esc(s)}</span>`;
  // A function, not the value: "$&" or "$$" in a value were read as
  // replacement patterns, and the tooltip showed another value.
  return `<span class="${c}" title="${escAttr(t('cut.t').replace('{v}', () => s))}">${esc(s.slice(0, n - 1))}…</span>`;
}
/* A list opens on its first R2_PAGE rows. The counter used to stop at a line
   of text, "Showing first 200 of 520", with no way to the other 320, and rows
   are sorted by occurrences, so what stayed out of reach was the rare values:
   a staging path seen once. The following rows are one click away, and they
   are appended to the table rather than rebuilt with it, a few hundred per
   frame, so a list of twenty thousand rows fills in while the page stays
   usable. */
const R2_PAGE = 200;     // rows of a list before "show more"
const R2_LANES = 24;     // category lanes of the timeline before "show more"
const R2_CHUNK = 400;    // rows added per frame
const R2_REDRAW = 600;   // rows drawn at once: more, and the page freezes until they are laid out
const R2_NEAR = 12;      // values seen with one, in its detail, before "show all"
const R2_LOG = 60;       // events of the timeline's log before "show all"
let _r2MoreJob = 0;      // bumped by every rebuild of the main panel

function _r2MoreText(shown, total) {
  return t('more.shown').replace('{n}', nfmt(shown)).replace('{m}', nfmt(total));
}

// How many rows of a list a redraw brings back: those that were on screen, up
// to what can be drawn in one go. The bar under them has the rest.
function _r2RowsDrawn(cat, total) { return Math.min(total, Math.max(R2_PAGE, Math.min(report2State.rows[cat] || 0, R2_REDRAW))); }

// The bar under a capped list. `kind` is 'rows' or 'lanes'; `cat` is the
// category of the list, '__list__' for the list of several.
function _r2MoreHTML(kind, cat, shown, total) {
  if (shown >= total) return '';
  const page = kind === 'lanes' ? R2_LANES : R2_PAGE;
  const left = total - shown;
  const btn = (step, label) => `<button type="button" class="btn btn-sm r2-morebtn" data-step="${step}" onclick="report2ShowMore(this)">${esc(label)}</button>`;
  return `<div class="r2-more${kind === 'lanes' ? ' r2-more-lanes' : ''}" data-kind="${kind}" data-cat="${escAttr(cat)}" data-shown="${shown}">`
    + `<span class="r2-more-n">${esc(_r2MoreText(shown, total))}</span>`
    + (left > page ? btn(page, t('more.next').replace('{n}', page)) : '')
    + btn(0, left > page ? t('more.all').replace('{n}', nfmt(total)) : t('more.next').replace('{n}', left))
    + `</div>`;
}

function report2ShowMore(btn) {
  const bar = btn.closest('.r2-more');
  if (!bar || bar.dataset.busy) return;
  const kind = bar.dataset.kind, cat = bar.dataset.cat;
  const lanes = kind === 'lanes';
  const list = lanes ? _r2TlCats(_r2List().rows) : _r2Grouped(cat === '__list__' ? _r2List().rows : _r2CatList(cat));
  const step = parseInt(btn.dataset.step, 10) || 0;
  let shown = parseInt(bar.dataset.shown, 10) || 0;
  const target = step ? Math.min(list.length, shown + step) : list.length;
  // Remembered, so a rebuild of the panel (a language switch, a column added)
  // brings back the rows that were on screen (_r2RowsDrawn).
  report2State.rows[(lanes ? 'lanes:' : '') + cat] = target;
  const hadFocus = document.activeElement === btn;
  bar.dataset.busy = '1';
  bar.querySelectorAll('button').forEach(b => { b.disabled = true; });
  const count = bar.querySelector('.r2-more-n');
  // In a table the bar sits in a row of its own, and the rows go before it.
  const anchor = bar.closest('.r2-more-row') || bar;
  const before = anchor.previousElementSibling;   // last line already on screen
  const job = _r2MoreJob;
  const tick = () => {
    // The panel was rebuilt meanwhile (another category, a filter): the list
    // this was filling is gone, and the rebuild drew what it had to.
    if (job !== _r2MoreJob || !bar.isConnected) return;
    const upto = Math.min(target, shown + R2_CHUNK);
    const part = list.slice(shown, upto);
    anchor.insertAdjacentHTML('beforebegin', lanes ? part.map(e => _r2TlLane(e)).join('') : _r2Rows(part, shown));
    shown = upto;
    if (count) count.textContent = _r2MoreText(shown, list.length);
    if (shown < target) { requestAnimationFrame(tick); return; }
    _r2Announce(_r2MoreText(shown, list.length));
    const block = anchor.closest('.r2-catblock');
    const note = !lanes && block && block.querySelector('.r2-dhead .r2-filtered');
    if (note) note.textContent = _r2ShownNote(shown, list.length, cat === '__list__' ? list.length : (_r2.byCat.get(cat) || []).length);
    const next = lanes ? _r2LanesMore(shown, list.length) : _r2MoreRow(cat, shown, list.length, _r2.multi);
    anchor.insertAdjacentHTML('afterend', next);
    const after = anchor.nextElementSibling;
    anchor.remove();
    _r2AfterRows(document.getElementById('r2-main'));
    // Keep a keyboard reader where they were: on the same button while there
    // is more to show, on the first line that just arrived once there is not.
    if (!hadFocus) return;
    const again = next && after ? after.querySelector('.r2-morebtn') : null;
    const first = before ? before.nextElementSibling : null;
    const land = again || (first && first.querySelector('button, a[href], input'));
    if (land) land.focus();
    else if (first) { first.tabIndex = -1; first.focus(); }   // a lane holds nothing focusable
  };
  tick();
}

// The count beside a list's name: how many rows are on screen when the list
// is cut, otherwise how many match when a filter or a tab narrows it.
function _r2ShownNote(shown, listed, total) {
  if (shown < listed) return _r2MoreText(shown, listed);
  // Of how many: the count beside the name already says how many are listed.
  return listed !== total ? _r2MoreText(listed, total) : '';
}

// Why a list is empty, and the one thing to do about it.
function _r2EmptyRow() {
  const s = report2State;
  // The state is to blame only when nothing else narrows the list: with
  // words or years, it is what they match that is missing.
  const only = !_r2Query() && !s.period;
  const why = only && s.presence === 'live' ? t('No value still there.')
    : only && s.presence === 'removed' ? t('No value removed.') : t('Nothing matches the filter.');
  return `<div class="r2-emptystate">${esc(why)} <button type="button" class="btn-link" onclick="report2ClearAll()">${esc(t('rp.clear_all'))}</button>${Hints.loosen()}</div>`;
}

// The line over a list: what it is, how many, and what can be done with it.
function _r2ListHead(title, n, note, kind) {
  const words = _r2Query() && _r2Q.words.length && !IS_EXPORT ? _r2Q.words.join(' ') : '';
  // The list of linked sites has an order of its own, and no groups.
  const sites = kind === 'outgoing_links' && report2State.outByDomain;
  return `<div class="r2-dhead"><h2 class="r2-name">${esc(title)}</h2><span class="r2-cnt">${nfmt(n)}</span>${note || ''}`
    + (words ? `<button type="button" class="btn-link r2-filterbtn" onclick="report2SearchPages(${jsArg(words)})">${esc(t('filter.pages'))}</button>` : '')
    + `<span class="r2-dtools">` + (sites ? '' : `${_r2SortBy(kind)}<label class="r2-groupby">${esc(t('rp.g'))}<select class="input input-sm" data-fk="group" onchange="report2SetGroup(this.value)">`
    + _r2GroupOptions(kind)
    + `</select></label>`)
    + `<span role="button" tabindex="0" onkeydown="report2KeyActivate(event)" class="btn btn-ghost btn-sm r2-copycol" onclick="report2CopyCol(${jsArg(kind)}, event)">${icon('copy', 'ic-sm')} ${t('Copy column')}</span>`
    + (sites ? '' : `<button type="button" class="btn btn-ghost btn-sm r2-copytable" onclick="report2CopyTable(${jsArg(kind)})">${icon('copy', 'ic-sm')} ${esc(t('cp.table'))}</button>`)
    + `<button class="btn btn-ghost btn-sm r2-kbhint" type="button" onclick="showKbHelp()">${esc(t('kb.hint'))}</button></span></div>`
    + (report2State.group === 'id' && !sites ? `<p class="r2-ddesc">${esc(t('rp.g.id_d'))}</p>` : '');
}
function report2CatBlock(cat, isEmpty) {
  const total = _r2.byCat.get(cat) || [];
  const list = _r2CatList(cat);
  let desc = CAT_DESCRIPTIONS[cat] ? t(CAT_DESCRIPTIONS[cat]) : '';
  // Grouped by site, outgoing links are a short list and are not cut.
  const byDomain = cat === 'outgoing_links' && report2State.outByDomain;
  const shown = byDomain ? list.length : _r2RowsDrawn(cat, list.length);
  const note = _r2ShownNote(shown, list.length, total.length);
  const filtered = note ? `<span class="r2-filtered">${esc(note)}</span>` : '';
  const head = `${_r2ListHead(catLabel(cat), list.length, filtered, cat)}
    ${desc ? `<p class="r2-ddesc">${esc(desc)}</p>` : ''}${Hints.state()}
    ${cat === 'outgoing_links' && total.length ? `<div class="wt-tabs r2-outmode" role="group" aria-label="${escAttr(t('out.mode'))}">
      <button class="wt-tab${report2State.outByDomain ? '' : ' on'}" data-fk="outmode:links" aria-pressed="${!report2State.outByDomain}" onclick="report2OutByDomain(false)">${esc(t('out.links'))}</button>
      <button class="wt-tab${report2State.outByDomain ? ' on' : ''}" data-fk="outmode:domains" aria-pressed="${!!report2State.outByDomain}" onclick="report2OutByDomain(true)">${esc(t('out.domains'))}<span class="wt-tabn">${_r2OutDomains(list).length}</span></button>
    </div>` : ''}`;

  if (isEmpty) {
    // Said of the pages read, and only of a category this scan looked for.
    const said = !_r2.empty.includes(cat) ? 'rp.cat.unsearched' : Array.isArray(((_r2.info || {}).scanMeta || {}).categories_searched) ? 'rp.cat.none_read' : 'rp.cat.none';
    return `<div class="r2-catblock">${head}<div class="r2-emptystate">${esc(t(said))}</div></div>`;
  }
  // The category has findings, but none match the presence, period or text filter.
  if (!list.length) return `<div class="r2-catblock">${head}${_r2EmptyRow()}</div>`;
  const rows = byDomain ? _r2DomainRows(list) : _r2Table(list, cat, shown, false);
  return `<div class="r2-catblock">${head}${rows}</div>`;
}
// Several categories in one table: all of them, one tier, or the matches of
// the text filter. One list with a category column, where "Show all" used to
// stack eighteen blocks with nothing to find one's way among them.
function report2ListBlock() {
  const { rows } = _r2List();
  const s = report2State;
  const shown = _r2RowsDrawn('__list__', rows.length);
  const note = _r2ShownNote(shown, rows.length, rows.length);
  const title = _r2Query() ? t('rp.matches') : (s.tier ? _tierName(s.tier) : t('rp.all'));
  const desc = _r2Query() || !s.tier ? '' : t('rp.tier.' + s.tier.toLowerCase());
  const head = _r2ListHead(title, rows.length, note ? `<span class="r2-filtered">${esc(note)}</span>` : '', '__list__')
    + (desc ? `<p class="r2-ddesc">${esc(desc)}</p>` : '') + Hints.state();
  if (!rows.length) return `<div class="r2-catblock">${head}${_r2EmptyRow()}</div>`;
  return `<div class="r2-catblock">${head}${_r2Table(rows, '__list__', shown, true)}</div>`;
}

/* ---- Selection ----
   Values ticked in the table: copied, exported, or followed in the timeline
   together. Kept by position in the report, so it survives a sort or a
   filter, and dropped with the report. */
function report2Select(ev) {
  ev.stopPropagation();
  const row = ev.target.closest('.r2-row');
  if (!row) return;
  const i = parseInt(row.dataset.i, 10), sel = report2State.selected;
  ev.target.checked ? sel.add(i) : sel.delete(i);
  document.querySelectorAll(`#r2-main .r2-row[data-i="${i}"]`).forEach(r => {
    r.classList.toggle('is-selected', ev.target.checked);
    const box = r.querySelector('.r2-sel'); if (box) box.checked = ev.target.checked;
  });
  _r2AfterRows(document.getElementById('r2-main'));
  report2RenderSelbar();
}
function report2SelectAll(ev) {
  const rows = _r2List().rows, sel = report2State.selected;
  const on = ev.target.checked;
  for (const f of rows) { const i = _r2.idx.get(f); on ? sel.add(i) : sel.delete(i); }
  document.querySelectorAll('#r2-main .r2-row').forEach(r => {
    const i = parseInt(r.dataset.i, 10);
    r.classList.toggle('is-selected', sel.has(i));
    const box = r.querySelector('.r2-sel'); if (box) box.checked = sel.has(i);
  });
  _r2AfterRows(document.getElementById('r2-main'));
  report2RenderSelbar();
}
function report2SelectNone() {
  report2State.selected.clear();
  report2RenderSelbar();
  if (report2State.view === 'activity') report2RenderMain();
  else document.querySelectorAll('#r2-main .r2-row').forEach(r => {
    r.classList.remove('is-selected');
    const box = r.querySelector('.r2-sel'); if (box) box.checked = false;
  });
  _r2AfterRows(document.getElementById('r2-main'));
  // The bar is hidden with its buttons.
  _r2Refocus(null, document.querySelector('#r2-main .r2-selall') || document.getElementById('r2-filter'));
}
function _r2Selected() {
  return [...report2State.selected].sort((a, b) => a - b).map(i => _r2.findings[i]).filter(Boolean);
}
function report2RenderSelbar() {
  const bar = document.getElementById('r2-selbar');
  if (!bar) return;
  const n = report2State.selected.size;
  bar.hidden = !n;
  if (!n) { bar.innerHTML = ''; return; }
  bar.innerHTML = `<span class="selbar-n"><b>${nfmt(n)}</b> ${esc(t(n === 1 ? 'rp.sel.n1' : 'rp.sel.n'))}</span>`
    + `<button type="button" class="btn btn-sm" onclick="report2CopySelection(event)">${icon('copy', 'ic-sm')} ${esc(t('Copy'))}</button>`
    + `<button type="button" class="btn btn-sm selbar-cite" onclick="report2CopyProof('sel')" aria-label="${esc(t('cp.proofs'))}"><span>${esc(t('cp.proofs'))}</span><span class="selbar-cite-short">${esc(t('cp.proofs.short'))}</span></button>`
    + `<button type="button" class="btn btn-sm r2-copytable" onclick="report2CopyTable('sel')">${esc(t('cp.table'))}</button>`
    + `<button type="button" class="btn btn-sm selbar-fmt" onclick="report2ExportSelection('csv')">${icon('download', 'ic-sm')} CSV</button>`
    + `<button type="button" class="btn btn-sm selbar-fmt" onclick="report2ExportSelection('json')">${icon('download', 'ic-sm')} JSON</button>`
    + `<button type="button" class="btn btn-sm" onclick="report2ExportTicked()">${icon('download', 'ic-sm')} ${esc(t('Export'))}…</button>`
    + (report2State.view === 'activity' ? '' : `<button type="button" class="btn btn-sm" onclick="report2SetView('activity')">${icon('gantt', 'ic-sm')} ${esc(t('rp.sel.follow'))}</button>`)
    + (_r2.case && !_r2.case.readOnly ? `<label class="selbar-case">${esc(t('cf.sel'))} <select class="input input-sm" data-fk="sel-case" onchange="report2CaseSel(this.value)"><option value="">…</option>${CaseFile.STATES.map(s => `<option value="${s}">${esc(t('cf.' + s).toLowerCase())}</option>`).join('')}<option value="none">${esc(t('cf.sel_none'))}</option></select></label>` : '')
    + `<button type="button" class="btn btn-ghost btn-sm" onclick="report2SelectNone()">${esc(t('rp.sel.clear'))}</button>`;
}
function report2CopySelection(ev) {
  const list = _r2Selected();
  copyText(list.map(_copiedValue).join('\n'), null).then(ok => {
    showToast(ok ? t('Copied') + ' ' + list.length + ' ' + t('values') : t('Copy failed'));
  }).catch(() => {});
}
// Every format, for the ticked values.
function report2ExportTicked() { openExportDrawer('', 'ticked'); }
function report2ExportSelection(format) {
  const list = _r2Selected();
  if (!list.length) return;
  const text = formatExport(list, format);
  const blob = new Blob([text], { type: format === 'json' ? 'application/json' : 'text/csv' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = `${(_r2.job && _r2.job.domain) || 'waytrace'}-selection.${format}`;
  document.body.appendChild(a); a.click(); document.body.removeChild(a);
  URL.revokeObjectURL(url);
  showToast(_plural(t('Downloaded {n} findings').replace('{n}', list.length)));
}

/* ---- Detail of a finding ----
   The drawer of a finding existed and nothing opened it any more (RPT-15):
   a click on a row, or its arrow, opens it now. */
function report2Open(ev) {
  const row = ev.target.closest('.r2-row');
  if (!row) return;
  ev.stopPropagation();
  report2OpenRow(row);
  // Opened from the keyboard, a docked detail takes the focus: it is at the
  // end of the page, hundreds of Tab presses away. Escape gives it back.
  if (ev.detail === 0 && _fdDocked()) document.querySelector('#finding-drawer .tl-close-btn')?.focus();
}
function report2OpenRow(row) {
  const i = parseInt(row.dataset.i, 10);
  const f = _r2.findings[i];
  if (!f) return;
  openFindingDrawer(f.id, row);
}
// A click on the free space of a row opens its detail. Not a click on one of
// its controls, and not the end of a drag that selected part of a value.
document.addEventListener('click', (ev) => {
  const row = ev.target.closest && ev.target.closest('#r2-main .r2-row');
  if (!row || ev.target.closest('button, a, input, label')) return;
  const sel = window.getSelection && window.getSelection();
  if (sel && String(sel).length) return;
  if (row.dataset.host) { report2OutShow(row.dataset.host); return; }
  report2OpenRow(row);
});

/* ---- Timeline ----
   The strata over the page show the values on record; this view shows what
   moved. A table, one column of it an axis of the years: what appeared and
   what was proved gone, then each category, then the values one follows, and
   the log of every event. It holds the rows of the findings table: the same
   category, level, filter, state and period. Whatever is drawn leads back to
   the values: a year of a category lists them, a year of the first two lines
   narrows the log. */
function _r2TlCats(rows) {
  const by = new Map();
  for (const f of rows) {
    if (_r2Month(f.first_seen) == null) continue;
    if (!by.has(f.category)) by.set(f.category, []);
    by.get(f.category).push(f);
  }
  return [...by.entries()]
    .sort((a, b) => _r2TierRank(a[0]) - _r2TierRank(b[0]) || b[1].length - a[1].length)
    .map(([cat, list]) => ({ cat, list }));
}
// A category's line: how many of its values were on record each year, each
// line on its own scale (its count says its size). The box ticks it into the
// comparison above the others, what 2.x called composing the activity: the
// categories one chose, side by side, out of a list of fifty.
function _r2TlLane(entry, opts) {
  const o = (opts && typeof opts === 'object') ? opts : {};
  const yc = _r2YearCounts(entry.list), name = catLabel(entry.cat);
  const max = Math.max(1, ...yc.alive);
  const cells = yc.alive.map((c, i) => c
    ? `<i data-y="${yc.lo + i}" style="${_r2TlAt(i, yc.n)};--f:${Strata.hue(i, yc.n)};--o:${Math.round(18 + 82 * c / max)}%" title="${escAttr(`${name}, ${yc.lo + i}: ${nfmt(c)}`)}"></i>` : '').join('');
  const said = yc.alive.map((c, i) => `${yc.lo + i}: ${c}`).join(', ');
  const on = report2State.tlCmp.includes(entry.cat);
  return `<tr class="r2-lane r2-lane-cmp"><td class="c-sel"><input type="checkbox" class="r2-tlcmp" data-cat="${escAttr(entry.cat)}" data-fk="${o.inCmp ? 'tlcmp-in' : 'tlcmp'}:${escAttr(entry.cat)}"${on ? ' checked' : ''}`
    + ` aria-label="${escAttr(t('rp.tl.cmp_box').replace('{c}', () => name))}" onclick="report2TlCompare(this.dataset.cat, this.checked)"></td>`
    + `<td class="tl-name"><button type="button" class="lvl tier-${_r2Tier(entry.cat).toLowerCase()} tl-go" onclick="report2TlOpen(${jsArg(entry.cat)})"><span class="shape" aria-hidden="true"></span><span class="lvl-w">${esc(name)}</span></button></td>`
    + `<td class="t-num tl-n">${nfmt(entry.list.length)}</td>`
    + `<td class="tl-track"><span class="r2-density" role="img" aria-label="${escAttr(said)}" onclick="report2TlYear(event, ${jsArg(entry.cat)})">${cells}</span></td></tr>`;
}
// Where a year sits on the axis of the view, as a left and a width.
function _r2TlAt(i, n) { return `left:${(i / n * 100).toFixed(2)}%;width:${(100 / n).toFixed(2)}%`; }
// A year pressed on the line of a category: its values on record that year.
function report2TlYear(ev, cat) {
  const y = Number(ev.target.dataset && ev.target.dataset.y);
  if (!y) return;
  report2State.period = { from: y, to: y };
  report2TlOpen(cat);
}
// A category pressed in the timeline: its findings. With words in the search
// it is narrowed to that category, never widened from it.
// The line counted the rows of the level or the highlight open: the list
// keeps them. A level is said of the rows only where they carry one; an old
// scan's category is all at the level of the registry.
function report2TlOpen(cat) {
  const { tier, pick } = _r2InForce();
  report2State.view = 'cats';
  report2State.filterCat = null;
  report2OpenCat(cat, true);
  // One step in the history: the entry of the category is rewritten with it.
  if (pick && pick.cat === cat) {
    report2State.pick = pick;
    report2Render(); _r2SyncUrl(false);
  } else if (tier && (_r2TierBy[cat] || {}).fromRows) {
    const level = Query.term('level', tier.toLowerCase());
    if (Query.has(report2State.filter, level)) return;
    _r2KeepOpen();
    report2State.filter = Query.toggle(report2State.filter, level);
    report2State.rows = {};
    report2Render(); _r2SyncUrl(false);
  }
}
// One of the first lines: how many values were first seen, read again
// without them, or lost with their page, each year. A bar narrows the log to
// that year.
const R2_TL_MOVES = { up: ['rp.tl.firsts', 'glyph-up'], down: ['rp.tl.down', 'glyph-removed'], gone: ['rp.st.page_gone', 'glyph-pagegone'] };
function _r2TlMoves(kind, counts, yc) {
  const max = Math.max(1, ...counts), total = counts.reduce((a, c) => a + c, 0);
  const name = t(R2_TL_MOVES[kind][0]);
  const picked = report2State.log || {};
  const bars = counts.map((c, i) => c
    ? `<button type="button" class="tl-bar is-${kind}${picked.kind === kind && Number(picked.year) === yc.lo + i ? ' is-on' : ''}" tabindex="-1" style="${_r2TlAt(i, yc.n)};--f:${Strata.hue(i, yc.n)}" title="${escAttr(`${name}, ${yc.lo + i}: ${nfmt(c)}`)}" onclick="report2TlLog(${jsArg(kind)}, ${Number(yc.lo + i)}, true)"><i style="height:${Math.max(6, Math.round(c / max * 100))}%"></i></button>` : '').join('');
  return `<tr class="tl-moves"><td class="c-sel"></td><td class="tl-name"><span class="glyph ${R2_TL_MOVES[kind][1]}" aria-hidden="true"></span>${esc(name)}</td>`
    + `<td class="t-num tl-n">${nfmt(total)}</td><td class="tl-track"><span class="tl-bars" role="group" aria-label="${escAttr(name + ', ' + counts.map((c, i) => `${yc.lo + i}: ${c}`).join(', '))}">${bars}</span></td></tr>`;
}
// The ticked categories, side by side, in the order they were ticked.
function _r2TlCompareHTML(cats) {
  const picked = report2State.tlCmp.map(c => cats.find(e => e.cat === c)).filter(Boolean);
  if (!picked.length) return '';
  return `<tbody class="r2-tlsec-cmp"><tr class="r2-grow"><th scope="rowgroup" colspan="4"><span class="r2-gl" tabindex="-1">${esc(t('rp.tl.cmp'))}</span>`
    + `<button type="button" class="btn-link r2-tlcmp-clear" onclick="report2TlCompare(null, false)">${esc(t('rp.tl.cmp_clear'))}</button></th></tr>`
    + picked.map(e => _r2TlLane(e, { inCmp: true })).join('') + `</tbody>`;
}
function report2TlCompare(cat, on) {
  const s = report2State;
  if (cat == null) s.tlCmp = [];
  else if (on && !s.tlCmp.includes(cat)) s.tlCmp = s.tlCmp.concat(cat).slice(-R2_CMP_MAX);
  else if (!on) s.tlCmp = s.tlCmp.filter(c => c !== cat);
  // The box keeps the focus where it was ticked; one unticked inside the
  // comparison is gone, and the focus goes to the heading of the list.
  const fk = _r2FocusKey();
  const y = window.scrollY;
  report2RenderMain();
  window.scrollTo(0, y);
  _r2SyncUrl(false);
  _r2Refocus(fk, '#r2-main .r2-tlsec-bycat .r2-gl');
}
const R2_CMP_MAX = 8;    // categories compared at once
function _r2TlAxis(y0, y1) {
  const rows = Years.axis(Array.from({ length: y1 - y0 + 1 }, (_, i) => ({ y: y0 + i })));
  return `<span class="tl-axis" aria-hidden="true">` + rows.map(a =>
    `<i class="${a.minor ? 'is-minor' : ''}" style="left:${((a.i + 0.5) / (y1 - y0 + 1) * 100).toFixed(2)}%">${a.y}</i>`).join('') + `</span>`;
}
function report2TimelineHTML() {
  const { rows } = _r2List();
  const dated = rows.filter(f => _r2Month(f.first_seen) != null);
  if (!dated.length) {
    return `<div class="r2-catblock r2-tl-empty"><div class="empty"><h3>${esc(t('rp.tl.empty'))}</h3><p>${esc(t('rp.tl.empty_p'))}</p></div></div>`;
  }
  const yc = _r2YearCounts(dated), cats = _r2TlCats(dated);
  const nLanes = Math.min(cats.length, Math.max(R2_LANES, report2State.rows['lanes:__tl__'] || 0));
  return `<div class="r2-catblock r2-tl">`
    + `<div class="r2-dhead"><h2 class="r2-name">${esc(t('Timeline'))}</h2><span class="r2-cnt">${nfmt(dated.length)}</span>`
    + (dated.length < rows.length ? `<span class="r2-filtered">${esc(t('rp.tl.undated').replace('{n}', nfmt(rows.length - dated.length)))}</span>` : '') + `</div>`
    + `<p class="r2-ddesc">${esc(t('rp.tl.cmp_hint'))}</p>`
    + `<table class="dt tl-dt"><thead><tr><th scope="col" class="c-sel"><span class="sr-only">${esc(t('rp.tl.cmp'))}</span></th><th scope="col" class="tl-name">${esc(t('rp.col.cat'))}</th>`
    + `<th scope="col" class="t-right tl-n">${esc(t('rp.table'))}</th><th scope="col" class="tl-track">${_r2TlAxis(yc.lo, yc.hi)}<span class="sr-only">${esc(t('rp.tl.bycat'))}</span></th></tr></thead>`
    + `<tbody>${_r2TlMoves('up', yc.up, yc)}${_r2TlMoves('down', yc.down, yc)}${yc.gone.some(Boolean) ? _r2TlMoves('gone', yc.gone, yc) : ''}</tbody>`
    + _r2TlCompareHTML(cats)
    + `<tbody class="r2-tlsec-bycat"><tr class="r2-grow"><th scope="rowgroup" colspan="4"><span class="r2-gl">${esc(t('rp.tl.bycat'))}</span></th></tr>`
    + cats.slice(0, nLanes).map(_r2TlLane).join('') + _r2LanesMore(nLanes, cats.length) + `</tbody></table>`
    + _r2TlFollowed() + report2Favicons() + _r2TlLog(dated, yc) + `</div>`;
}
// The bar under the first lanes, in a line of the same table.
function _r2LanesMore(shown, total) {
  const bar = _r2MoreHTML('lanes', '__tl__', shown, total);
  return bar ? `<tr class="r2-more-row"><td colspan="4">${bar}</td></tr>` : '';
}
// The values ticked in the findings, on the lines of the findings table: the
// box lets go of one, the line opens its detail.
function _r2TlFollowed() {
  const followed = _r2Selected().filter(f => _r2Month(f.first_seen) != null);
  if (!followed.length) return `<p class="tl-hint">${esc(t('rp.tl.follow_hint'))}</p>`;
  return `<section class="tl-sec r2-follow"><div class="r2-dhead"><h2 class="r2-name">${esc(t('rp.tl.followed'))}</h2><span class="r2-cnt">${nfmt(followed.length)}</span></div>`
    + _r2TlTable(followed) + `</section>`;
}
// Values on the lines of the findings table, under heads of their own: the
// cells of those heads, whatever the table of the findings shows. Drawn with
// those of the last one, a type stood under "Category".
function _r2TlTable(list) {
  const was = [_r2.cols, _r2.noteCol, _r2.groupAt];
  _r2.cols = ['cat', 'first', 'last', 'trace', 'state', 'occ']; _r2.noteCol = ''; _r2.groupAt = null;
  let body = '';
  try { body = _r2Rows(list); } finally { [_r2.cols, _r2.noteCol, _r2.groupAt] = was; }
  const th = (cls, key) => `<th scope="col" class="${cls}">${esc(t(key))}</th>`;
  return `<div class="dt-wrap"><table class="dt findings"><thead><tr><th scope="col" class="c-sel"><span class="sr-only">${esc(t('rp.sel.all'))}</span></th>${th('c-val', 'rp.col.value')}${th('c-cat', 'rp.col.cat')}`
    + th('c-first', 'rp.col.first_s') + th('c-last', 'rp.col.last_s') + `<th scope="col" class="c-trace">${_r2Axis()}<span class="sr-only">${esc(t('rp.col.trace'))}</span></th>`
    + th('c-state', 'rp.col.state') + `<th scope="col" class="c-occ t-right">${esc(_r2OccWord())}</th><th scope="col" class="c-copy"><span class="sr-only">${esc(t('rp.col.actions'))}</span></th></tr></thead><tbody>${body}</tbody></table></div>`;
}
/* The events of the log, each the values that left or came with one capture.
   A departure gathers the values that the same capture showed last and the
   same capture proved missing: read again without them, or their page gone.
   The order of the states (SCHEMA.md) already keeps a value still shown on
   another page from leaving. An arrival gathers the values a page showed
   first on a capture, after a reading of it without them (appeared: proved).
   Without that proof a first view is only the first reading of its page,
   which tells nothing of the site: those of one capture make a line of their
   own. A capture is told by its address. A value whose captures or proof the
   report does not hold is an event alone. The latest first, a departure
   before an arrival of the same day. */
function _r2TlEvents(rows) {
  const by = new Map();
  const put = (key, kind, f, o) => {
    let e = by.get(key);
    if (!e) by.set(key, e = { id: kind + '-' + CaseFile.fingerprint('tl', key), kind, list: [], ...o });
    e.list.push(f);
  };
  for (const f of rows) {
    const m = f.metadata || {}, pages = _r2PagesOf(f), i = _r2.idx.get(f), first = pages[0];
    const k = m.appeared === 'proved' ? 'up' : 'first';
    put(first && first.href ? `${k}|${first.href}` : `${k}|#${i}`, k, f, { mi: _r2Month(f.first_seen), day: first ? _r2TlDay(first.ts) : '', at: first, page: first });
    const mi = _r2LeftMonth(f);
    if (mi == null) continue;
    const kind = _r2IsRemoved(f) ? 'down' : 'gone', last = typeof m.pages === 'string' ? pages[pages.length - 1] : null, proof = _r2ProofAt(f);
    put(last && last.href && proof ? `${kind}|${last.href}|${proof.href}` : `${kind}|#${i}`, kind, f, { mi, day: String(m.presence_at || ''), from: last, at: proof, page: proof || last });
  }
  const late = { down: 0, gone: 0, up: 1, first: 1 };
  return [...by.values()].sort((x, y) => y.mi - x.mi || (x.day < y.day) - (x.day > y.day) || late[x.kind] - late[y.kind]);
}
// The capture that settles the state, as one of the captures: read by the
// scan, or an address of the archive. null for anything else.
function _r2ProofAt(f) {
  const p = f.metadata && f.metadata.proof, table = _r2.job && _r2.job.pages;
  if (typeof p === 'number') return Array.isArray(table) && table[p - 1] ? _r2PageAt(p) : null;
  const w = typeof p === 'string' ? /\/web\/(\d{8,14})[a-z_]*\/(https?:\/\/.+)$/.exec(p) : null;
  return w ? { n: 0, ts: w[1], url: w[2], href: p } : null;
}
function _r2TlDay(ts) { return String(ts || '').replace(/^(\d{4})(\d\d)(\d\d).*$/, '$1-$2-$3'); }
// A page by its address as written, without its scheme, "www." or port: a
// path or a parameter may tell case and accents apart. The host alone is
// lowered, to be told from the domain.
function _r2TlAddr(p) {
  return String(p.url).replace(/^[a-z]+:\/\//i, '').replace(/^www\./i, '').replace(/^([^/?#]+):\d+/, '$1').replace(/^[^/?#]+/, h => h.toLowerCase());
}
// What the log lists of each kind: "first seen" holds both kinds of arrival.
const R2_TL_KINDS = { up: ['up', 'first'], down: ['down'], gone: ['gone'] };
// The word of an event, for several values and for one.
const R2_TL_WORD = { up: ['rp.tl.up', 'rp.tl.up1'], first: ['tl.ev.first', 'tl.ev.first'], down: ['rp.tl.down', 'rp.st.removed'], gone: ['rp.st.page_gone', 'rp.st.page_gone'] };
/* The log: one line an event, its values under it once opened, on the lines
   of the findings table. A line says when (a departure from the last capture
   that showed its values to the one that proved them gone), what, on which
   page, how many and of which categories; each date opens its capture. A
   report from before the proofs only knows the month a value was last seen. */
function _r2TlLog(dated, yc) {
  const pick = report2State.log || (report2State.log = { kind: '', year: '' });
  const open = pick.open || [];
  const list = _r2TlEvents(dated).filter(e => (!R2_TL_KINDS[pick.kind] || R2_TL_KINDS[pick.kind].includes(e.kind)) && (!pick.year || Math.floor(e.mi / 12) === Number(pick.year)));
  const cap = report2State.feedAll ? list.length : R2_LOG;
  const at = (p, title) => p && _safeHref(p.href) ? `<a href="${_safeHref(p.href)}" target="_blank" rel="noopener noreferrer" title="${escAttr(t(title))}">${esc(_r2TlDay(p.ts) || t('rp.src.page'))}</a>` : '';
  const when = (e) => {
    if (e.kind === 'up' || e.kind === 'first') return at(e.at, 'rp.tl.first_capture') || esc(e.list[0].first_seen);
    const proof = at(e.at, e.kind === 'gone' ? 'ce.c.page_gone' : 'rp.tl.gone_capture');
    const from = e.from && !(e.at && e.from.ts === e.at.ts) ? at(e.from, 'rp.tl.last_capture') : '';
    if (!from || !proof) return proof || from || esc(firstMonthStr(e.mi));
    // A page gone settles the state even when another page showed the value
    // later: that last sight is written after the proof, not left out.
    return e.from.ts < e.at.ts ? `${from} → ${proof}` : `${proof}<span class="tl-later">${esc(t('rp.col.last'))} ${from}</span>`;
  };
  // Its categories in words, the largest first; a value alone is written out.
  const cats = (e) => {
    if (e.list.length === 1) return `${esc(catLabel(e.list[0].category))}<span class="tl-one">${_r2Mark(_r2Short(_writtenValue(e.list[0]), 160))}</span>`;
    const by = new Map();
    for (const f of e.list) by.set(f.category, (by.get(f.category) || 0) + 1);
    return [...by].sort((a, b) => b[1] - a[1] || _r2TierRank(a[0]) - _r2TierRank(b[0])).map(([c, n]) => `${esc(catLabel(c))}\u00a0${nfmt(n)}`).join(', ');
  };
  const line = (e) => {
    const n = e.list.length, on = open.includes(e.id), addr = e.page ? _r2TlAddr(e.page) : '';
    return `<tr class="r2-ev tl-evrow is-${e.kind}${on ? ' is-unfolded' : ''}"><td class="t-date tl-when">${when(e)}</td>`
      + `<td class="tl-what">${esc(t(R2_TL_WORD[e.kind][n === 1 ? 1 : 0]))}</td>`
      + `<td class="tl-page"${addr ? ` title="${escAttr(_r2Short(addr, 600))}"` : ''}>${esc(_r2Short(_r2OwnPath(addr), 160))}</td>`
      + `<td class="tl-n"><button type="button" class="tl-evbtn" data-fk="tlev:${e.id}" aria-expanded="${on}"${on ? ` aria-controls="tlv-${e.id}"` : ''}`
      + ` aria-label="${escAttr(t(n === 1 ? 'rp.g.n1' : 'rp.g.n').replace('{n}', nfmt(n)))}" onclick="report2TlEvent(${jsArg(e.id)})">${icon('chevron-right', 'ic-sm')}${nfmt(n)}</button></td>`
      + `<td class="tl-cats">${cats(e)}</td></tr>`
      + (on ? `<tr class="tl-evvals" id="tlv-${e.id}"><td colspan="5">${_r2TlTable(e.list)}</td></tr>` : '');
  };
  const opt = (v, cur, label) => `<option value="${v}"${String(cur) === String(v) ? ' selected' : ''}>${esc(label)}</option>`;
  let years = opt('', pick.year, t('scope.years.all'));
  for (let y = yc.hi; y >= yc.lo; y--) years += opt(y, pick.year, y);
  return `<section class="tl-sec r2-feed" id="tl-log"><div class="r2-dhead"><h2 class="r2-name" tabindex="-1">${esc(t('rp.tl.log'))}</h2><span class="r2-cnt">${nfmt(list.length)}</span>`
    + `<span class="r2-dtools"><label class="r2-groupby"><span class="sr-only">${esc(t('rp.tl.event'))}</span><select class="input input-sm" data-fk="tllog:kind" onchange="report2TlLog(this.value, null)">`
    + opt('', pick.kind, t('rp.tl.both')) + Object.keys(R2_TL_KINDS).map(k => opt(k, pick.kind, t(R2_TL_MOVES[k][0]))).join('') + `</select></label>`
    + `<label class="r2-groupby"><span class="sr-only">${esc(t('rp.period'))}</span><select class="input input-sm" data-fk="tllog:year" onchange="report2TlLog(null, this.value)">${years}</select></label></span></div>`
    + (list.length ? `<table class="dt tl-ev"><thead><tr><th scope="col" class="tl-when">${esc(t('rp.tl.date'))}</th><th scope="col" class="tl-what">${esc(t('rp.tl.event'))}</th>`
      + `<th scope="col" class="tl-page">${esc(t('rp.col.page'))}</th><th scope="col" class="tl-n">${esc(t('tl.ev.n'))}</th><th scope="col" class="tl-cats">${esc(t('tl.ev.cats'))}</th></tr></thead><tbody>`
      + list.slice(0, cap).map(line).join('') + `</tbody></table>` : `<p class="tl-hint">${esc(t(pick.kind === 'down' && !pick.year ? 'rp.tl.no_removal' : 'rp.tl.no_event'))}</p>`)
    + (list.length > cap ? `<button type="button" class="btn r2-feedmore" onclick="report2FeedAll(true)">${esc(t('feed.more').replace('{n}', nfmt(list.length - cap)))}</button>` : '')
    + `</section>`;
}
// An event opened or closed: its values under it. The focus stays on its
// button, drawn again.
function report2TlEvent(id) {
  if (!/^[a-z]+-[a-z0-9]+$/.test(String(id))) return;
  const p = report2State.log || (report2State.log = { kind: '', year: '' }), open = p.open || [];
  p.open = open.includes(id) ? open.filter(x => x !== id) : open.concat(id);
  const y = window.scrollY;
  report2RenderMain();
  window.scrollTo(0, y);
  _r2Refocus('tlev:' + id);
}
// The events of the log, by kind and by year: from its two lists, or from a
// bar of the first lines, pressed again to take them all back.
function report2TlLog(kind, year, bar) {
  const p = report2State.log || (report2State.log = { kind: '', year: '' });
  const same = bar && p.kind === kind && Number(p.year) === Number(year);
  if (kind !== null) p.kind = same ? '' : Object.keys(R2_TL_KINDS).includes(kind) ? kind : '';
  if (year !== null) p.year = same ? '' : (Number(year) || '');
  report2State.feedAll = false;
  const y = window.scrollY;
  report2RenderMain();
  window.scrollTo(0, y);
  if (bar && !same) document.getElementById('tl-log')?.scrollIntoView({ block: 'start', behavior: _motionOk() ? 'smooth' : 'auto' });
}
// The button goes with the cut it lifts: the first event it brought takes
// the focus.
function report2FeedAll(on) {
  report2State.feedAll = !!on;
  report2RenderMain();
  _r2Refocus(null, document.querySelectorAll('#r2-main .r2-feed .r2-ev')[R2_LOG]);
}

function firstMonthStr(mi) {                 // month index -> "YYYY-MM"
  const y = Math.floor(mi / 12), m = (mi % 12) + 1;
  return y + '-' + String(m).padStart(2, '0');
}

/* The image of a favicon, as this instance holds it: the copy its scan kept
   (metadata.image), served from /api/s/{id}/favicons/{n}, or embedded as a
   data: image in an exported report. Never an address on another host: the
   page used to load each icon from web.archive.org, and every reader of a
   report told archive.org who they were and which domain they looked at.
   '' when the scan kept none. */
const FAV_DATA_RE = /^data:image\/(?:png|gif|jpeg|webp|x-icon);base64,[A-Za-z0-9+/]+={0,2}$/;
function _r2FavSrc(f) {
  const n = f && f.metadata ? f.metadata.image : null;
  if (!Number.isInteger(n) || n < 0 || n >= 10000) return '';
  if (IS_EXPORT) {
    const kept = (_r2.job && _r2.job.favicon_images) || {};
    const d = Object.prototype.hasOwnProperty.call(kept, String(n)) ? kept[String(n)] : '';
    return typeof d === 'string' && FAV_DATA_RE.test(d) ? d : '';
  }
  return _r2.job && _r2.job.url_id ? `/api/s/${encodeURIComponent(_r2.job.url_id)}/favicons/${n}` : '';
}
/* The archived icon itself, for a reader who wants to see on archive.org one
   the scan did not keep: a link they open, never an image the page loads.
   Built on the address of the icon at the date of the capture that carried
   it, as the server asks for it (favicon_hash._wayback_raw_url). */
function _r2FavArchived(f) {
  const m = f.metadata || {};
  const page = /^(?:https:\/\/web\.archive\.org|\/s\/demo)\/web\/(\d{8,14})[a-z_]*\/(https?:\/\/.+)$/.exec(m.source_url || '');
  if (!page) return '';
  let icon = '';
  try { icon = new URL(m.url || f.value || '', page[2]).href; } catch (_) { return ''; }
  if (!/^https?:\/\//.test(icon) || /[\s\\]/.test(icon)) return '';
  return `${Demo.web(_r2.job)}${page[1]}im_/${icon}`;
}
// The tile of a favicon: its kept image, or the placeholder. Either way a
// link to the archived icon when there is one, opened only by a click.
function _r2FavTile(f, cls) {
  const src = _r2FavSrc(f), arch = _r2FavArchived(f);
  const img = src
    ? `<img class="r2-favimg" src="${escAttr(_r2FavSrc(f))}" alt="" loading="lazy" onerror="this.style.display='none';this.nextElementSibling.style.display='flex'"><span class="r2-favph" style="display:none">${icon('globe')}</span>`
    : `<span class="r2-favph">${icon('globe')}</span>`;
  const said = Demo.say(src ? 'fav.open' : 'fav.notkept');
  return arch
    ? `<a class="r2-favico${cls ? ' ' + cls : ''}" href="${_safeHref(arch)}" target="_blank" rel="noopener noreferrer" title="${escAttr(said)}" aria-label="${escAttr(said)}">${img}</a>`
    : `<span class="r2-favico${cls ? ' ' + cls : ''}"${src ? '' : ` title="${escAttr(t('fav.notkept_nolink'))}"`}>${img}</span>`;
}
/* Favicon evolution gallery: each favicon, oldest first, with a tile in its
   place when the scan kept no image of it. Nothing is asked of another host. */
// The favicons the filters leave, as every other line of the view.
function report2Favicons() {
  const favs = _r2List().rows.filter(f => f.category === 'favicons')
    .sort((a, b) => String(a.first_seen || '').localeCompare(String(b.first_seen || '')));
  if (!favs.length) return '';
  const cells = favs.slice(0, report2State.favAll ? favs.length : 6).map(f => {
    const m = f.metadata || {};
    const hash = (m.md5 || m.sha256 || '').slice(0, 8);
    const span = [f.first_seen, f.last_seen].filter(Boolean).join(' → ');
    return `<li class="r2-favera">${_r2FavTile(f)}<span class="r2-favm">${esc(span || '·')}${hash ? `<code>${esc(hash)}</code>` : ''}</span></li>`;
  }).join('');
  const rest = report2State.favAll ? 0 : favs.length - 6;
  return `<section class="tl-sec r2-favstrip"><div class="r2-dhead"><h2 class="r2-name">${esc(t('Favicon over time'))}</h2><span class="r2-cnt">${nfmt(favs.length)}</span></div><ul class="r2-favrow">${cells}</ul>`
    + (rest > 0 ? `<button type="button" class="btn r2-favmore" onclick="report2FavAll()">${esc(t('more.fav').replace('{n}', nfmt(rest)))}</button>` : '')
    + `</section>`;
}
function report2FavAll() {
  report2State.favAll = true;
  report2RenderMain();
  _r2Refocus(null, document.querySelectorAll('#r2-main .r2-favstrip .r2-favico')[6]);
}

// What a copy of a value gives: the whole of it, not the beginning a row
// shows, and of a hidden field its value without its name; unless that value
// is masked (hidden_fields_extract.py), and the name is all there is.
function _copiedValue(f) {
  const m = f.metadata || {};
  return f.category === 'hidden_fields' && m.value != null && !m.secret_sha8 ? String(m.value) : _wholeValue(f);
}
function report2Copy(ev) {
  ev.stopPropagation();
  const btn = ev.currentTarget;
  // The value of the row's finding, whole and as the archive has it: not the
  // text on screen, which writes a hidden character as its code. The finding
  // is found by its place in the report: nothing is escaped into an inline
  // onclick attribute (a value with a quote broke the button). A line of a
  // linked site has no finding: it copies its host.
  const row = btn.closest('.r2-row');
  const f = row && row.dataset.i != null ? _r2.findings[Number(row.dataset.i)] : null;
  const val = f ? _copiedValue(f) : (row && row.dataset.host) || '';
  copyText(val, null).then((ok) => {
    if (!ok) { showToast(t('Copy failed')); return; }
    showToast(t('Copied') + ' ✓');
    // In-place confirmation so it's obvious the click copied: the icon flips to a
    // green check and pulses, then reverts.
    if (btn && btn.classList) {
      btn.classList.add('copied');
      const prev = btn.innerHTML;
      btn.innerHTML = icon('check', 'ic-sm');
      setTimeout(() => { btn.classList.remove('copied'); btn.innerHTML = prev; }, 1100);
    }
  }).catch(() => {});
}
function report2CopyCol(cat, ev) {
  // Copy exactly what's shown: honour the presence, period and text filters.
  let values = (cat === '__list__' ? _r2List().rows : _r2CatList(cat)).map(_copiedValue);
  if (cat === 'outgoing_links' && report2State.outByDomain) values = _r2OutDomains(_r2CatList(cat)).map(g => g.host);
  const list = values;
  const btn = ev && ev.currentTarget;
  copyText(values.join('\n'), null)
    .then((ok) => {
      if (!ok) { showToast(t('Copy failed')); return; }
      showToast(t('Copied') + ' ' + list.length + ' ' + t('values'));
      if (btn) {
        const prev = btn.innerHTML;
        btn.classList.add('copied'); btn.innerHTML = icon('check', 'ic-sm') + ' ' + list.length;
        setTimeout(() => { btn.classList.remove('copied'); btn.innerHTML = prev; }, 1100);
      }
    }).catch(() => {});
}
// The proof of the open value, or of the ticked ones, as plain text (CaseExport.cite).
function report2CopyProof(which) {
  const list = which === 'sel' ? _r2Selected() : [_r2.findings[_r2.openIdx]].filter(Boolean);
  if (!list.length) return;
  copyText(CaseExport.cite(list, Object.assign(_exportInput(), { list })), null)
    .then(ok => showToast(!ok ? t('Copy failed') : list.length === 1 ? t('cp.proof.ok') : t('cp.proofs.ok').replace('{n}', nfmt(list.length)))).catch(() => {});
}
/* The rows of a list as they stand (filters, sort, groups), or the ticked
   ones, for a spreadsheet: a line of the names of the columns shown, then a
   line a row, a tab between two cells, and the last capture, the arrow of a
   row, at the end. Each value whole and on its line, and no cell that a
   spreadsheet runs. A row under two groups is there under each. */
const _R2_CELL = {
  cat: (f) => catLabel(f.category),
  note: (f) => { const own = _r2NoteText(f, _r2.noteCol).replace(/\s+/g, ' '), word = _r2Word(f.category, _r2.noteCol, own); return word ? word.replace(/_/g, ' ') : _r2.noteCol === 'type' ? own.replace(/_/g, ' ') : own; },
  page: (f) => _r2Read.pages(f)[0] || '',
  first: (f) => f.first_seen || '',
  last: (f) => f.last_seen || '',
  state: (f) => t(R2_STATE[_r2State(f)].label),
  occ: (f) => _r2Captures(f),
};
const _R2_CELL_NAME = { cat: 'rp.col.cat', page: 'rp.col.page', first: 'rp.col.first', last: 'rp.col.last', state: 'rp.col.state', occ: 'rp.col.occ' };
function _r2Cell(v) {
  const s = _neutralCell(String(v == null ? '' : v).replace(/[\t\n\v\f\r\u0085\u2028\u2029]+/g, ' '));
  // One that opens with a quote would be read up to the next quote, across cells and lines.
  return s[0] === '"' ? '"' + s.replace(/"/g, '""') + '"' : s;
}
function report2CopyTable(kind) {
  const by = report2State.group, was = _r2.groupAt, link = Demo.inFile(_r2.job);
  let list = kind === 'sel' ? _r2Selected() : kind === '__list__' ? _r2List().rows : _r2CatList(kind);
  let cols = (_r2.cols || _r2ColsShown(true)).filter(c => _R2_CELL[c]);
  if (kind === 'sel') {
    // The ticked rows in the order of the list open, then those it does not
    // show. Ticked beyond its category, each row says its own, and none has
    // the note of the open one.
    const { rows: open, single } = _r2List(), ticked = new Set(list);
    list = [...new Set([...open.filter(f => ticked.has(f)), ...list])];
    if (list.some(f => f.category !== single)) cols = ['cat', ...cols.filter(c => c !== 'cat' && c !== 'note')];
  }
  const rows = _r2Grouped(list), at = _r2.groupAt;
  _r2.groupAt = was;
  const group = at ? (by.startsWith('f:') ? _noteName(by.slice(2)) : t('rp.g.' + by)) : '';
  const head = [...(at ? [group.charAt(0).toUpperCase() + group.slice(1)] : []), t('rp.col.value'), ...cols.map(c => (c === 'note' ? _noteName(_r2.noteCol) : t(_R2_CELL_NAME[c]))), t('cp.col.capture')];
  const lines = rows.map((f, k) => {
    const p = _r2PagesOf(f), href = link(p.length ? p[p.length - 1].href : (f.metadata && f.metadata.source_url) || '');
    return [...(at ? [at[k].label] : []), _wholeValue(f), ...cols.map(c => _R2_CELL[c](f)), /^https?:\/\//i.test(href) ? href : ''].map(_r2Cell).join('\t');
  });
  copyText([head.map(_r2Cell).join('\t'), ...lines].join('\n'), null)
    .then(ok => showToast(ok ? _plural(t('cp.table.ok').replace('{n}', nfmt(rows.length))) : t('Copy failed'))).catch(() => {});
}

window.report2SetView = report2SetView;
window.report2OpenCat = report2OpenCat;
window.report2ToggleEmpty = report2ToggleEmpty;
window.report2Filter = report2Filter;
window.report2FilterSoon = report2FilterSoon;
window.report2Copy = report2Copy;
window.report2CopyCol = report2CopyCol;
window.report2RailKey = report2RailKey;
window.report2KeyActivate = report2KeyActivate;
window.report2SetPresence = report2SetPresence;
window.report2ShowMore = report2ShowMore;
window.report2FilterClear = report2FilterClear;
window.renderReport2 = renderReport2;
window.report2Sort = report2Sort;
window.report2OpenTier = report2OpenTier;
window.report2SetPeriod = report2SetPeriod;


function renderV2InLegacyView(job) {
  v2PublicMode = true;
  const findings = v2BuildLegacyFindings(job);
  const info = v2BuildLegacyDomainInfo(job, findings);
  _v2DomainInfoCache = info;

  // Stuff the legacy state vars so existing render fns work
  allFindings = findings;
  filteredFindings = findings.slice();
  activeCategory = null;
  currentDomainId = job.url_id;  // string url_id; report2 filters in place, so this never round-trips through the legacy URL
  sortCol = 'occurrences';
  sortDir = 'desc';
  findingsPage = 0;

  // Swap actions: drop Timeline/Export/Re-analyze, inject our v2 buttons.
  const actions = document.querySelector('#view-results .results-actions');
  if (actions && IS_EXPORT) {
    // Downloading, re-scanning, sharing a link and the expiry countdown are
    // all about the copy on the server. This file says what it is instead.
    const taken = (job.created_at || '').slice(0, 10);
    actions.innerHTML = `<div class="export-banner">${t('Offline copy.')} `
      + `${taken ? esc(t('This scan was taken on {d} and nothing in this file updates.')
                        .replace('{d}', taken)) : esc(t('Nothing in this file updates.'))}</div>
      <button type="button" class="btn" onclick="openExportDrawer()">${icon('download')} ${t('Export')}</button>`;
  } else if (actions) {
    // A date the reader can plan around ("kept until 21 Nov"), with the
    // countdown on hover. "expires in 3649d" asked them to do the sum.
    // It stands with the other facts of the scan, under the name.
    info.kept = '';
    // A date years away (the demo report, kept for good) says nothing.
    const _far = job.expires_at && (new Date(job.expires_at.endsWith('Z') ? job.expires_at : job.expires_at + 'Z') - Date.now()) > 5 * 365 * 86400000;
    if (job.expires_at && !_far) {
      const d = new Date(job.expires_at.endsWith('Z') ? job.expires_at : job.expires_at + 'Z');
      const sameYear = d.getFullYear() === new Date().getFullYear();
      const day = d.toLocaleDateString(LANG === 'fr' ? 'fr-FR' : 'en-GB',
        sameYear ? { day: 'numeric', month: 'short' } : { day: 'numeric', month: 'short', year: 'numeric' });
      info.kept = `<span class="v2-expires-badge rm-2" title="${escAttr(t('expires') + ' ' + relativeFutureTime(job.expires_at))}">${esc(t('Kept until {d}').replace('{d}', day))}</span>`;
    }
    const uid = encodeURIComponent(job.url_id);
    let shareBtn = '';
    // One Export button with the three formats behind it, each saying what it
    // is for: three bare acronyms in a row read as equal and unexplained.
    actions.innerHTML = `
      <details class="wt-menu" id="v2-export-menu">
        <summary class="btn" id="v2-download-btn">${icon('download')} ${t('Export')} ${icon('chevron-down', 'ic-sm wt-menu-caret')}</summary>
        <div class="wt-menu-pop">
          <label class="wt-menu-tick" id="v2-exp-case" title="${escAttr(t('cf.export_d'))}" hidden><input type="checkbox" id="v2-exp-case-on" checked> <span id="v2-exp-case-l"></span></label>
          <a href="/api/s/${uid}/export.html" download onclick="report2CaseExport(event, 'html')"><b>HTML</b><span>${esc(t('export.html_d'))}</span></a>
          <a href="/api/s/${uid}/export.json" download onclick="report2CaseExport(event, 'json')"><b>JSON</b><span>${esc(t('export.json_d'))}</span></a>
          <a href="/api/s/${uid}/export.csv" download onclick="report2CaseExport(event, 'csv')"><b>CSV</b><span>${esc(t('export.csv_d'))}</span></a>
          <a href="/api/s/${uid}/export.jsonl" download onclick="report2CaseExport(event, 'jsonl')"><b>JSON Lines</b><span>${esc(t('export.jsonl_d'))}</span></a>
          <span class="wt-menu-sep"></span>
          ${Demo.on(job) || job.can_publish === false ? '' : `<button type="button" class="wt-menu-b" onclick="ScanArchive.save()"><b>${esc(t('arc.name'))}…</b><span>${esc(t('arc.name_d'))}</span></button>
          <span class="wt-menu-sep"></span>`}
          ${[['report', t('exp.fmt.report'), t('exp.fmt.report_d')], ['stix', 'STIX 2.1', t('exp.fmt.stix_d')], ['misp', 'MISP', t('exp.fmt.misp_d')]].map(([k, name, d]) => `<button type="button" class="wt-menu-b" onclick="openExportDrawer(${jsArg(k)})"><b>${esc(name)}…</b><span>${esc(d)}</span></button>`).join('')}
          <span class="wt-menu-sep"></span>
          <a id="v2-exp-urlscsv" href="/api/s/${uid}/urls.csv" download hidden><b>${esc(t('urls.exp.csv'))}</b><span>${esc(t('urls.exp.csv_d'))}<span id="v2-exp-urls-filtered" hidden> ${esc(t('urls.exp.filtered'))}</span></span></a>
          <a id="v2-exp-urlstxt" href="/api/s/${uid}/urls.txt" download hidden><b>${esc(t('urls.exp.txt'))}</b><span>${esc(t('urls.exp.txt_d'))}</span></a>
        </div>
      </details>
      <details class="wt-menu" id="v2-compare-menu" hidden>
        <summary class="btn" id="v2-compare-btn">${esc(t('cmp.with'))} ${icon('chevron-down', 'ic-sm wt-menu-caret')}</summary>
        <div class="wt-menu-pop" id="v2-compare-pop"></div>
      </details>
      ${job.can_publish === false ? '' :
        `<button class="btn btn-ghost" type="button" onclick="scanMore(${jsArg(job.domain)})" title="${escAttr(t('Scan this domain again, with other choices'))}">${icon('plus')} ${t('Scan again')}</button>`}
      ${shareBtn}
    `;
  }

  // Header (domain + meta), then the new two-view master-detail report.
  _r2HeaderJob = job;
  renderResultsHeader(info);
  // Reset per-scan report state so a freshly opened scan starts clean: a
  // period, a selection or a highlight of another scan names values this one
  // does not have.
  report2State.openCat = null;
  report2State.tier = null;
  report2State.filter = '';
  report2State.filterCat = null;
  report2State.filterTier = null;
  report2State.showEmpty = false;
  report2State.outByDomain = false;
  report2State.tlCmp = [];
  report2State.presence = 'all';
  report2State.period = null;
  report2State.sort = { col: 'level', dir: 'asc' };
  report2State.selected = new Set();
  report2State.pick = null;
  report2State.hl = null;
  report2State.at = null;
  report2State.hlAll = false;
  report2State.feedAll = false;
  report2State.log = null;
  report2State.view = 'cats';
  report2State.group = '';
  report2State.rows = {};
  report2State.favAll = false;
  report2State.urls = _urlsBlank();
  PageHistory.read(new URLSearchParams());
  CardView.read(new URLSearchParams());
  exportSkipCats = new Set();
  exportPick = null;
  _urls = { key: null, items: [], next: null, total: 0, seq: _urls.seq + 1, timer: null, open: new Set(), error: '' };
  if (document.getElementById('finding-drawer')?.classList.contains('open')) closeFindingDrawer();
  // A reload, or a link somebody was sent, opens the report where its address
  // says: category, filter, presence tab and view.
  { const r = IS_EXPORT ? null : _scanRoute(location.hash);
    if (r && r.id === job.url_id && r.query) _r2ReadUrlState(r.query); }
  // A report being opened says nothing in the live region: its counts are
  // on screen, and only what changes after is announced.
  _r2Quiet = true;
  try { renderReport2(info, findings, job); } finally { _r2Quiet = false; }
  _urlsExportLinks();
  _caseExportLine();
  if (!IS_EXPORT) _r2LoadComparable(job);
  Crossscan.load(job);
  Watch.load(job);

  // Switch active view
  document.querySelectorAll('.view').forEach(el => el.classList.remove('active'));
  document.getElementById('view-results').classList.add('active');
  _r2OpenAt();
  // The entry of a detail or a sheet open when the page was loaded again.
  _r2LayerClosed();
}

/* ===== FINDINGS TABLE ===== */

// Tiny generic debounce. avoids depending on lodash/underscore. 150ms
// makes keystroke-by-keystroke search stop thrashing 5000-row filters.
function _debounce(fn, ms = 150) {
  let t = null;
  const later = (...args) => {
    if (t) clearTimeout(t);
    t = setTimeout(() => { t = null; fn.apply(null, args); }, ms);
  };
  later.cancel = () => { clearTimeout(t); t = null; };
  return later;
}

/* ===== EXPORT DRAWER ===== */

let exportFormat = 'report';
let exportSkipCats = new Set();      // the categories unticked, for the time of a report
let exportPick = null;               // which findings, once chosen; else what _exportPick() says
let exportTlp = null;                // the marking, once chosen; else AMBER for an exchange, none for a report
let exportOrg = '';                  // the author's organisation, for the time of the page
const EXPORT_PRINT_MAX = 2000;

// The formats of caseexport.js: made for somebody else to read.
const _exportCase = () => !!CaseExport.FORMATS[exportFormat];

// The findings the drawer can export, by where they come from: the case file,
// the ticked rows, the rows the report lists when something narrows it, all.
function _exportPicks() {
  const s = report2State, on = _r2InForce(), all = allFindings || [];
  const narrowed = !!(_r2Query() || on.cat || on.tier || on.pick || s.presence !== 'all' || s.period);
  return { kept: _caseUsed() ? all.filter(f => (_caseOf(f) || {}).s === 'kept') : [], ticked: s.selected ? _r2Selected() : [], listed: narrowed ? _r2List().rows : null, all };
}
// What was chosen, as long as there is something in it. By default the kept
// findings for a report or an exchange, and what the report lists for a list.
function _exportPick(picks) {
  if (exportPick && (exportPick === 'all' || exportPick === 'listed' ? picks[exportPick] : picks[exportPick].length)) return exportPick;
  return _exportCase() && picks.kept.length ? 'kept' : picks.listed ? 'listed' : 'all';
}
function _exportRows() {
  const picks = _exportPicks(), pick = _exportPick(picks), rows = picks[pick];
  const aside = _exportCase() && _caseUsed() ? rows.filter(f => (_caseOf(f) || {}).s === 'aside').length : 0;
  const leave = aside && (document.getElementById('exp-aside') || {}).checked;
  return { pick, rows: leave ? rows.filter(f => (_caseOf(f) || {}).s !== 'aside') : rows, aside, left: leave ? aside : 0, picks };
}

function openExportDrawer(format, pick) {
  const from = document.activeElement;
  // From a menu, the way back is its button: the item goes with the menu.
  _lastFocusBeforeDrawer = (from && from.closest && from.closest('.wt-menu')?.querySelector('summary')) || from;
  if (pick) exportPick = pick;
  const drawer = document.getElementById('export-drawer');
  drawer.classList.add('open');
  drawer.setAttribute('aria-hidden', 'false');
  drawer.inert = false;
  const org = document.getElementById('exp-org');
  if (org) org.value = exportOrg;
  selectExportFormat(format || exportFormat);
  _trapFocus(drawer);
  setTimeout(() => {
    const firstBtn = drawer.querySelector('input[name="exp-format"]:checked') || drawer.querySelector('button');
    if (firstBtn) firstBtn.focus();
  }, 50);
}

function closeExportDrawer() {
  const drawer = document.getElementById('export-drawer');
  drawer.classList.remove('open');
  drawer.setAttribute('aria-hidden', 'true');
  drawer.inert = true;
  _releaseFocusTrap(drawer);
  restoreFocus();
}

function selectExportFormat(fmt) {
  exportFormat = fmt;
  document.querySelectorAll('#exp-format-group input').forEach(b => { b.checked = b.value === fmt; });
  renderExportPicks();
  renderExportOptions();
  renderExportCategories();
}
function selectExportPick(pick) {
  exportPick = pick;
  renderExportOptions();
  renderExportCategories();
}

function renderExportPicks() {
  const box = document.getElementById('exp-picks');
  if (!box) return;
  const picks = _exportPicks(), on = _exportPick(picks);
  box.innerHTML = Object.entries(picks).filter(([k, rows]) => rows && (rows.length || k === 'all' || k === 'listed')).map(([k, rows]) => `
    <label class="exp-opt"><input type="radio" name="exp-pick" value="${k}" ${k === on ? 'checked' : ''} onchange="selectExportPick(this.value)">
      <span>${esc(t('exp.pick.' + k))}</span><span class="exp-opt-n">${nfmt(rows.length)}</span></label>`).join('');
}
// What goes with the findings: their marking, who signs, the notes. Only what
// the format has a place for.
function renderExportOptions() {
  const on = _exportCase(), el = (id) => document.getElementById(id);
  const show = (id, yes) => { const b = el(id); if (b) b.hidden = !yes; };
  show('exp-opts', on);
  const say = el('exp-say'), said = exportFormat === 'stix' || exportFormat === 'misp';
  show('exp-say', said);
  if (say && said) say.textContent = t('exp.say.' + exportFormat);
  const { rows, aside } = _exportRows(), notes = on ? rows.filter(f => (_caseOf(f) || {}).n).length : 0;
  show('exp-aside-row', on && aside);
  show('exp-notes-row', on && notes);
  // An event of MISP is created by the organisation that imports it.
  show('exp-org-row', on && exportFormat !== 'misp');
  if (el('exp-aside-l')) el('exp-aside-l').textContent = _plural(t('exp.no_aside').replace('{n}', nfmt(aside)));
  if (el('exp-notes-l')) el('exp-notes-l').textContent = t('exp.notes').replace('{n}', nfmt(notes));
  if (el('exp-tlp')) el('exp-tlp').value = _exportTlp();
  show('exp-print', exportFormat === 'report');
}
const _exportTlp = () => (exportTlp !== null ? exportTlp : exportFormat === 'report' ? '' : 'amber');

function renderExportCategories() {
  const list = document.getElementById('exp-cat-list');
  if (!list) return;
  const counts = {};
  for (const f of _exportRows().rows) counts[f.category] = (counts[f.category] || 0) + 1;
  const cats = Object.keys(counts).sort();
  if (cats.length === 0) {
    list.innerHTML = `<div class="exp-none">${esc(t('No findings'))}</div>`;
    return;
  }
  list.innerHTML = cats.map(c => `
    <label class="exp-cat-item">
      <input type="checkbox" ${exportSkipCats.has(c) ? '' : 'checked'}
             onchange="toggleExportCat(${jsArg(c)}, this.checked)">
      <span>${esc(catLabel(c))}</span>
      <span class="exp-cat-item-count">${counts[c]}</span>
    </label>
  `).join('');
}

function toggleExportCat(cat, checked) {
  if (checked) exportSkipCats.delete(cat);
  else exportSkipCats.add(cat);
}

function buildExportData() { return _exportRows().rows.filter(f => !exportSkipCats.has(f.category)); }

// The whole of a value whose row shows the beginning.
function _wholeValue(f) {
  const [field] = VALUE_BEGINNINGS[f.category] || [], m = f.metadata || {}, rest = field ? String(m[field] || '') : '';
  return !rest ? f.value : f.category === 'hidden_fields' ? `${m.name || ''}:${rest}` : rest;
}
/* What caseexport.js writes from: the scan, the findings chosen, and the words
   of the page. Nothing of it goes to the server. */
function _exportInput() {
  const { pick, rows, left } = _exportRows(), job = _r2.job || {};
  const list = rows.filter(f => !exportSkipCats.has(f.category));
  if (pick !== 'listed') {
    // The order of the report: its categories, then the level, then how often.
    const at = new Map(_r2.found.map((c, i) => [c, i]));
    list.sort((a, b) => at.get(a.category) - at.get(b.category) || _r2Rank(a) - _r2Rank(b) || (b.occurrences || 1) - (a.occurrences || 1));
  }
  const states = Object.fromEntries(Object.entries(R2_PRESENCE).map(([k, v]) => [v, k]));
  return {
    scan: job, link: Demo.inFile(job), invented: Demo.on(job), list, pick, total: (allFindings || []).length, aside: left, skipped: [...new Set(rows.map(f => f.category))].filter(c => exportSkipCats.has(c)),
    by: exportFormat === 'misp' ? '' : exportOrg.trim(), tlp: _exportTlp(), notes: !!(document.getElementById('exp-notes') || {}).checked,
    review: _caseOf, value: _wholeValue, label: catLabel, proof: _r2Proof, say: _r2StateSay,
    // Not what only means something in WayTrace (how it was found, its level),
    // nor the text and the length of a value that is written whole.
    noted: (f) => _notedBeside(f).filter(([k, v]) => !['source', 'full_length', (VALUE_BEGINNINGS[f.category] || [])[0]].includes(k) && !(k === 'tier' && TIERS.includes(v))).map(([k, , parts]) => [_noteName(k), parts.filter(v => v !== 'true').map(v => (k === 'type' ? v.replace(/_/g, ' ') : k === 'index_answer' ? t(v === 'copy' ? 'note.index.copy' : 'note.index.never') : v))])
      .concat([['MD5', 'md5'], ['SHA-256', 'sha256'], ['Shodan', 'shodan']].filter(([, k]) => f.metadata && f.metadata[k] != null && f.metadata[k] !== '').map(([name, k]) => [name, [String(f.metadata[k])]])),
    state: (f) => states[_r2State(f)] || 'unknown', word: (f) => t(R2_STATE[_r2State(f)].label),
    cats: _r2AllCats(), failed: _r2SourcesFailed(job.meta || {}),
    t, plural: _plural, num: nfmt, lang: LANG === 'fr' ? 'fr' : 'en', version: WT_VERSION, now: new Date().toISOString(),
    pause: () => new Promise(r => setTimeout(r, 0)),
  };
}

// What makes a spreadsheet read a cell as a formula. The same list as
// _FORMULA_LEAD in backend/routers/public.py, so the CSV built here and the
// one the server sends neutralise the same cells: = + - @, tab, carriage
// return, and the full-width = + - @ that some East Asian spreadsheet setups
// fold to their ASCII twin before deciding what a cell is.
const _CSV_FORMULA_LEAD = /^[=+\-@\t\r\uFF1D\uFF0B\uFF0D\uFF20]/;
// A cell of the CSV or of a copied table, as a spreadsheet reads it: text,
// never a formula. Nor what a separator splits off inside it, ";" for a
// spreadsheet in French (casefile.js).
function _neutralCell(v) {
  v = CaseFile.splitFormulas(v);
  if (_CSV_FORMULA_LEAD.test(v)) v = "'" + v;
  return v;
}

/* A value in Markdown is inline code, a label is text with its markup escaped
   (caseexport.js). Markdown is the format that gets pasted into a written
   report, and a value is whatever an archived page contained: written as is,
   "![x](https://attacker.example/p.png)" loads a remote image for every reader
   of that report, "[intranet](https://...)" is a link in disguise, "<img ...>"
   passes through as HTML, and a line break followed by "| a | b |" draws a
   table. */
const _mdCode = CaseExport.mdCode, _mdText = CaseExport.mdText;

function formatExport(findings, format) {
  // The case file goes with the findings, once there is one.
  const review = (f) => { const x = _caseUsed() ? _caseOf(f) : null; return { review: (x && x.s) || '', review_note: (x && x.n) || '' }; };
  if (format === 'json') {
    // The fields of a finding, not what the page worked out beside them.
    return JSON.stringify(findings.map(f => ({ id: f.id, category: f.category, value: f.value, first_seen: f.first_seen, last_seen: f.last_seen,
      occurrences: f.occurrences, severity: _r2RowTier(f), ...(_caseUsed() ? review(f) : {}), metadata: f.metadata })), null, 2);
  }
  if (format === 'csv') {
    // Columns ordered for jq / awk pipelines: identity first, then timing,
    // then provenance pointers the finding came from. Extra metadata fields
    // commonly exploited by pentesters (type, provider, service, domain,
    // source_url, source_page_id) are surfaced as flat columns.
    const cols = [
      'category', 'value', 'severity',
      'first_seen', 'last_seen', 'occurrences',
      'type', 'provider', 'service', 'domain',
      'source_url', 'source_page_id', 'md5', 'sha256', 'shodan',
      // As the CSV of the server: whether it is still there, since when, on
      // what proof, and the tag a meta value was read in.
      'presence', 'presence_at', 'proof', 'property',
    ];
    if (_caseUsed()) cols.push('review', 'review_note');
    const flatten = (f) => {
      const m = f.metadata || {};
      return {
        category: f.category,
        value: _writtenValue(f),
        // The level the report shows, LEAK/PIVOT/CONTEXT/BACKGROUND, for
        // jq/grep pipelines; old scans carrying CRITICAL/HIGH/MEDIUM/LOW get
        // translated.
        severity: _r2RowTier(f),
        first_seen: f.first_seen,
        last_seen: f.last_seen,
        occurrences: f.occurrences,
        type: m.type || '',
        provider: m.provider || '',
        service: m.service || '',
        domain: m.domain || '',
        source_url: m.source_url || '',
        source_page_id: m.source_page_id || '',
        md5: m.md5 || '',
        sha256: m.sha256 || '',
        shodan: (m.shodan === undefined || m.shodan === null) ? '' : m.shodan,
        presence: m.presence || '',
        presence_at: m.presence_at || '',
        proof: _r2Proof(f),
        property: m.property || '',
        ...review(f),
      };
    };
    const header = cols.join(',');
    const rows = findings.map(f => {
      const flat = flatten(f);
      return cols.map(c => {
        let v = flat[c] == null ? '' : String(flat[c]);
        // A cell opening with one of these is a formula in Excel, LibreOffice
        // and Sheets, and every value here came out of someone else's archived
        // page. The apostrophe is what a spreadsheet reads as "text follows";
        // one character strips it back to what was on the page. So is one a
        // separator splits off inside the cell (_neutralCell).
        v = _neutralCell(v);
        return /["',\n\r]/.test(v) ? `"${v.replace(/"/g, '""')}"` : v;
      }).join(',');
    });
    // The mark by which a spreadsheet reads the accents as UTF-8 (copyExport
    // leaves it out).
    return '\uFEFF' + [header, ...rows].join('\n');
  }
  if (format === 'markdown') {
    const byCat = {};
    for (const f of findings) (byCat[f.category] = byCat[f.category] || []).push(f);
    // Markdown is the format that gets pasted into somebody's written report,
    // and it used to start at the first category heading: nothing in the file
    // said which domain it was about or when the scan was taken. The machine
    // formats stay bare, a header would only get in jq's way.
    const job = _lastScanPayload || {};
    const taken = (job.created_at || '').slice(0, 10);
    const nCats = Object.keys(byCat).length;
    const lines = [];
    if (job.domain) lines.push(`# ${_mdText(job.domain)}`, '');
    lines.push([
      'WayTrace',
      `${findings.length} ${t(findings.length === 1 ? 'finding' : 'findings')}`
        + ` · ${nCats} ${t(nCats === 1 ? 'category' : 'categories')}`,
      taken ? `${t('scan of')} ${_mdText(taken)}` : '',
    ].filter(Boolean).join(' · '), '');
    for (const cat of Object.keys(byCat).sort()) {
      lines.push(`## ${_mdText(catLabel(cat))}`);
      lines.push('');
      for (const f of byCat[cat]) {
        const sevKey = osintValue(f);
        const sev = sevKey ? ` ${_mdCode(sevKey)}` : '';
        const range = f.first_seen ? ` _(${_mdText(f.first_seen)}→${_mdText(f.last_seen)})_` : '';
        const x = review(f);
        const said = (x.review ? ', ' + _mdText(t('cf.' + x.review).toLowerCase()) : '') + (x.review_note ? '. ' + _mdText(x.review_note) : '');
        lines.push(`- ${_mdCode(_writtenValue(f))}${sev}${range}${said}`);
      }
      lines.push('');
    }
    return lines.join('\n');
  }
  return '';
}

/* The file the drawer asks for: { parts, name, mime, n }. The formats made
   for somebody else are built a few milliseconds at a time, and the buttons
   wait meanwhile: a second press would build it twice. */
async function _exportFile() {
  const domain = Demo.fileName(document.getElementById('res-domain').textContent || 'waytrace'), fmt = exportFormat;
  if (!_exportCase()) {
    const data = buildExportData();
    return { parts: [formatExport(data, fmt)], n: data.length, name: `${domain}-findings.${fmt === 'markdown' ? 'md' : fmt}`,
      mime: fmt === 'json' ? 'application/json' : fmt === 'csv' ? 'text/csv' : 'text/markdown' };
  }
  const x = _exportInput(), made = await CaseExport.build(fmt, x);
  return { parts: made.parts, n: x.list.length, name: `${domain}-${fmt}.${made.ext}`, mime: made.mime };
}
async function _exportBusy(ev, work) {
  const foot = [...document.querySelectorAll('#export-drawer .exp-footer button')], b = ev && ev.currentTarget, label = b && b.textContent;
  foot.forEach(x => { x.disabled = true; });
  if (b) b.textContent = t('exp.busy');
  try { return await work(); } catch (_) { showToast(t('exp.failed')); } finally {
    foot.forEach(x => { x.disabled = false; });
    if (b) { b.textContent = label; if (document.getElementById('export-drawer').classList.contains('open')) b.focus(); }
  }
}

function copyExport(ev) {
  return _exportBusy(ev, async () => {
    const f = await _exportFile(), ok = await copyText(f.parts.join('').replace(/^\uFEFF/, ''), null);
    showToast(ok ? t('Copied') + ' ' + nfmt(f.n) + ' ' + t(f.n === 1 ? 'finding' : 'findings') : t('Copy failed'));
  });
}

function downloadExport(ev) {
  return _exportBusy(ev, async () => {
    const f = await _exportFile(), url = URL.createObjectURL(new Blob(f.parts, { type: f.mime }));
    const a = document.createElement('a');
    a.href = url;
    a.download = f.name;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    setTimeout(() => URL.revokeObjectURL(url), 10000);
    showToast(_plural(t('Downloaded {n} findings').replace('{n}', nfmt(f.n))));
  });
}

/* The report on paper: the same text, laid out as a sheet that takes the place
   of the page while it prints (styles.css, .is-sheet). */
function printExport(ev) {
  return _exportBusy(ev, async () => {
    const x = _exportInput(), sheet = document.getElementById('print-sheet');
    if (x.list.length > EXPORT_PRINT_MAX) { showToast(t('exp.print_max').replace('{n}', nfmt(x.list.length)).replace('{m}', nfmt(EXPORT_PRINT_MAX))); return; }
    // A marking stands at the head and the foot of every page (TLP 2.0): a
    // table repeats its head and its foot on each page it runs over.
    const body = (await CaseExport.build('sheet', x)).parts.join(''), mark = CaseExport.TLP[x.tlp], label = mark ? `<tr><th>${esc(mark.name)}</th></tr>` : '';
    sheet.innerHTML = mark ? `<table class="sheet-mark"><thead>${label}</thead><tfoot>${label}</tfoot><tbody><tr><td>${body}</td></tr></tbody></table>` : body;
    document.body.classList.add('is-sheet');
    const title = document.title;
    document.title = `${Demo.fileName(x.scan.domain || 'waytrace')}-report`;   // the name a browser gives the PDF
    window.addEventListener('afterprint', () => { document.body.classList.remove('is-sheet'); sheet.innerHTML = ''; document.title = title; }, { once: true });
    window.print();
  });
}

/* What a printed page must not carry: the address of the report, which a
   browser prints at the head of each page, and its links. Whoever has that
   address reads the whole scan, and a sheet is given to others. Put back
   once printed. */
let _printed = null;
function _printHide() {
  if (IS_EXPORT || _printed) return;
  const links = [...document.querySelectorAll('a[href^="#/s/"], a[href^="#/compare/"]')].map(a => [a, a.getAttribute('href')]);
  _printed = { at: /^#\/(?:s|compare)\//.test(location.hash) ? location.href : null, links };
  // "#" rather than no address: a link that has the focus keeps it.
  for (const [a] of links) a.setAttribute('href', '#');
  if (_printed.at) history.replaceState(history.state, '', location.pathname);
}
function _printShow() {
  if (!_printed) return;
  if (_printed.at) history.replaceState(history.state, '', _printed.at);
  for (const [a, to] of _printed.links) a.setAttribute('href', to);
  _printed = null;
}
window.addEventListener('beforeprint', _printHide);
window.addEventListener('afterprint', _printShow);

// Close on Escape
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape' && document.getElementById('export-drawer').classList.contains('open')) {
    closeExportDrawer();
  }
});

/* One copy path for the whole app, because there were five and three of them
   announced success without checking. writeText returns a promise: it rejects,
   it does not throw, so a try/catch wrapped around the bare call catches
   nothing and the "Copied" toast fires even when the clipboard refused.
   Returns true only if the text really landed. */
async function copyText(value, okMsg) {
  let ok = false;
  try {
    await navigator.clipboard.writeText(value);
    ok = true;
  } catch (_) {
    // Denied permission, insecure context, or no Clipboard API: fall back to
    // the old selection trick before admitting defeat.
    try {
      const ta = document.createElement('textarea');
      ta.value = value;
      ta.setAttribute('readonly', '');
      ta.style.cssText = 'position:fixed;top:-1000px;opacity:0';
      document.body.appendChild(ta);
      ta.select();
      ok = document.execCommand('copy');
      ta.remove();
    } catch (_) { ok = false; }
  }
  if (okMsg !== null) showToast(ok ? (okMsg || t('Copied')) : t('Copy failed'));
  return ok;
}

/* ===== FINDING DETAIL DRAWER ===== */

// Shared focus-trap infrastructure for modal drawers. A single keydown
// listener per drawer grabs Tab/Shift-Tab and rotates focus within the
// drawer's tabbable descendants. Escape hands focus back to the trigger.
const _focusTraps = new WeakMap();

function _getTabbables(root) {
  return Array.from(
    root.querySelectorAll(
      'a[href], button:not([disabled]), textarea:not([disabled]),' +
      ' input:not([disabled]):not([type="hidden"]), select:not([disabled]),' +
      ' [tabindex]:not([tabindex="-1"])'
    )
  ).filter(el => el.offsetParent !== null || el.getClientRects().length);
}

function _trapFocus(drawerEl) {
  if (_focusTraps.has(drawerEl)) return; // already trapped
  const handler = (ev) => {
    if (ev.key !== 'Tab') return;
    const tabbables = _getTabbables(drawerEl);
    if (!tabbables.length) return;
    const first = tabbables[0], last = tabbables[tabbables.length - 1];
    if (ev.shiftKey && document.activeElement === first) {
      ev.preventDefault();
      last.focus();
    } else if (!ev.shiftKey && document.activeElement === last) {
      ev.preventDefault();
      first.focus();
    }
  };
  drawerEl.addEventListener('keydown', handler);
  _focusTraps.set(drawerEl, handler);
  drawerEl.setAttribute('aria-modal', 'true');
}

function _releaseFocusTrap(drawerEl) {
  const handler = _focusTraps.get(drawerEl);
  if (handler) {
    drawerEl.removeEventListener('keydown', handler);
    _focusTraps.delete(drawerEl);
  }
  drawerEl.removeAttribute('aria-modal');
}

// From this width the detail is a column beside the table: the page under it
// stays usable, so nothing is trapped and the list keeps the keyboard.
const _fdDocked = () => { const d = Display.get().detail; return d !== 'over' && window.matchMedia(d === 'bottom' ? '(min-width: 640px)' : '(min-width: 1180px)').matches; };
function openFindingDrawer(findingId, line) {
  const finding = (allFindings || []).find(f => f.id === findingId);
  if (!finding) return;
  const drawer = document.getElementById('finding-drawer');
  const was = drawer.classList.contains('open');
  // Only the first opening remembers where the focus was: going from value to
  // value inside the detail keeps the same way back.
  if (!was) _lastFocusBeforeDrawer = document.activeElement;
  _r2.openIdx = _r2.idx ? _r2.idx.get(finding) : null;
  _fdTrail = [];
  document.querySelectorAll('#r2-main .r2-row.is-open').forEach(r => r.classList.remove('is-open'));
  const row = line || document.querySelector(`#r2-main .r2-row[data-i="${Number(_r2.openIdx)}"]`);
  if (row) row.classList.add('is-open');
  renderFindingDrawer(finding);
  _fdBackShown();
  // Docked beside the list, the detail narrows it and the rows above take
  // more lines: the row opened is kept where it was on screen.
  const hold = _r2HoldRow(!was && row);
  drawer.classList.add('open');
  drawer.setAttribute('aria-hidden', 'false');
  drawer.inert = false;
  document.body.classList.add('fd-open');
  hold();
  const body = document.getElementById('fd-body');
  if (body) body.scrollTop = 0;
  if (_fdDocked()) return;
  document.getElementById('fd-backdrop')?.classList.add('open');
  _trapFocus(drawer);
  if (!was) { _r2LayerOpened(); setTimeout(() => drawer.querySelector('.tl-close-btn')?.focus(), 50); }
}

// Where a row is on screen, and the scroll that puts it back there once the
// layout changed. Only beside a docked detail; nothing to do otherwise.
function _r2HoldRow(row) {
  if (!row || !_fdDocked()) return () => {};
  const top = row.getBoundingClientRect().top;
  return () => { const by = row.getBoundingClientRect().top - top; if (by) window.scrollBy({ top: by, behavior: 'instant' }); };
}
function closeFindingDrawer() {
  const drawer = document.getElementById('finding-drawer'), was = _r2 && _r2.openIdx;
  if (typeof _r2 === 'object' && _r2) _r2.openIdx = null;
  const hold = _r2HoldRow(was != null && document.querySelector(`#r2-main .r2-row[data-i="${Number(was)}"]`));
  document.querySelectorAll('#r2-main .r2-row.is-open').forEach(r => r.classList.remove('is-open'));
  document.body.classList.remove('fd-open');
  hold();
  drawer.classList.remove('open');
  drawer.setAttribute('aria-hidden', 'true');
  drawer.inert = true;
  document.getElementById('fd-backdrop')?.classList.remove('open');
  _releaseFocusTrap(drawer);
  restoreFocus();
  // The list was drawn again meanwhile: the line of the value, or the list.
  if (drawer.contains(document.activeElement)) document.activeElement.blur();
  if (was != null) _r2Refocus(null, document.querySelector(`#r2-main .r2-row[data-i="${Number(was)}"] .r2-open`) || '#r2-main .r2-name');
  _r2LayerClosed();
}
// The next or previous row of the table, in the order on screen.
function report2Step(by) {
  const rows = [...document.querySelectorAll('#r2-main .r2-row[data-i]')];
  if (!rows.length) return;
  const at = rows.findIndex(r => r.classList.contains('is-open'));
  const row = rows[at < 0 ? 0 : Math.max(0, Math.min(rows.length - 1, at + by))];
  const f = _r2.findings[Number(row.dataset.i)];
  if (!f) return;
  openFindingDrawer(f.id, row);
  row.scrollIntoView({ block: 'nearest' });
  // The detail changed beside the focus, which stays where it was.
  _r2Announce(catLabel(f.category) + ', ' + _writtenValue(f));
}

/* ---- The case file ----
   A state and a note per finding (casefile.js), kept in this browser for the
   domain. Out of sight until used: the words on a row, the group of the rail,
   the fields review: and note: come with the first decision. */
const CASE_WORDS = { check: ['check', 'to-check', 'verifier', 'a-verifier'], kept: ['kept', 'keep', 'retenue', 'retenir'], aside: ['aside', 'set-aside', 'ecartee', 'ecarter'], none: ['none', 'sans', 'non-triee'], note: ['note', 'noted'] };
function _caseOpen(domain) {
  let store = null;
  try { store = window.localStorage; } catch (_) {}
  const given = IS_EXPORT ? (window.__WAYTRACE_CASE__ || { v: 1, e: {} }) : null;
  return CaseFile.open(domain, store || { getItem: () => null, setItem: () => { throw new Error('no storage'); }, removeItem: () => {} }, given);
}
const _caseOf = (f) => (_r2.case ? _r2.case.get(f.category, f.value) : null);
// Why a decision was not kept: the limits of the case file, or the browser.
const _caseRefusal = () => (_r2.case && _r2.case.full() ? t('cf.full').replace('{e}', nfmt(CaseFile.ENTRIES_MAX)).replace('{l}', nfmt(CaseFile.LINKS_MAX)) : t('cf.refused'));
const _caseUsed = () => !!(_r2.case && _r2.case.size());
function _caseWords(f) { const x = _caseOf(f); return CASE_WORDS[(x && x.s) || 'none'].concat(x && x.n ? CASE_WORDS.note : []); }
// Beside the value: what was decided of it, and that a note says more.
function _caseMark(f) {
  const x = _caseUsed() ? _caseOf(f) : null;
  if (!x) return '';
  // A space before: the line breaks there, not inside the value.
  return ` <span class="r2-rev"${x.n ? ` title="${escAttr(_r2Short(x.n, 300))}"` : ''}>${esc([x.s ? t('cf.' + x.s) : '', x.n ? t('cf.note') : ''].filter(Boolean).join(', ').toLowerCase())}</span>`;
}
function _caseHTML(f) {
  const c = _r2.case, x = _caseOf(f);
  if (!c || (c.readOnly && !x)) return '';
  if (c.readOnly) return `<p class="fd-say">${esc([x.s ? t('cf.' + x.s) : '', x.n || ''].filter(Boolean).join('. '))}</p><p class="fd-note">${esc(t('cf.given'))}</p>`;
  const i = _r2.idx.get(f), open = _r2.noteOpen === i || !!(x && x.n);
  const b = (s) => `<button type="button" class="btn btn-ghost btn-sm" data-fk="case:${s}" aria-pressed="${!!(x && x.s === s)}" onclick="report2Case(${jsArg(s)})">${esc(t('cf.' + s))}</button>`;
  return `<div class="fd-case-b" role="group" aria-label="${escAttr(t('cf.title'))}">${CaseFile.STATES.map(b).join('')}`
    + `<button type="button" class="btn btn-ghost btn-sm" data-fk="case:note" aria-expanded="${open}" onclick="report2CaseNoteOpen()">${esc(t('cf.note'))}</button></div>`
    + (open ? `<textarea class="input fd-case-n" id="fd-case-n" data-i="${Number(i)}" rows="3" maxlength="${CaseFile.NOTE_MAX}" aria-label="${escAttr(t('cf.note_l'))}" oninput="report2CaseNoteSoon(this)" onblur="report2CaseNote(this)" onkeydown="report2CaseNoteKey(event)">${esc((x && x.n) || '')}</textarea>` : '')
    + (_r2.caseRefused ? `<p class="fd-note is-warn" role="alert">${esc(_caseRefusal())}</p>` : c.damaged() ? `<p class="fd-note is-warn">${esc(t('cf.damaged'))}</p>` : '')
    // Before the first use, what the buttons do; the keys only where there is a keyboard.
    + (x || open ? `<p class="fd-note">${esc(t('cf.where'))}</p>`
      : _caseUsed() ? '' : `<p class="fd-note">${esc(t('hint.case'))}<span class="fd-keys"> ${esc(t('hint.case_keys'))}</span></p>`);
}
function _caseDraw() {
  const f = _r2.findings[_r2.openIdx], box = document.getElementById('fd-case');
  if (!f || !box) return;
  const fk = _r2FocusKey();
  box.innerHTML = _caseHTML(f);
  _r2Refocus(fk);
}
/* After a decision: the detail, the lines of these findings and the rail. The
   table is drawn again only when it is filtered or gathered by the case file. */
function _caseChanged(list, writing) {
  _r2.known = null; _r2Q.text = null; _r2.caseLost = null;
  for (const f of list || _r2.findings) f._txt = null;
  if (!writing) _caseDraw();
  _caseExportLine();
  if (report2State.group === 'review' || _r2Query()) { report2Render(); return; }
  for (const f of list || []) document.querySelectorAll(`#r2-main .r2-row[data-i="${Number(_r2.idx.get(f))}"]`).forEach(r => {
    r.querySelector('.r2-rev:not(.r2-across, .r2-watch)')?.remove();
    r.querySelector('.c-val')?.insertAdjacentHTML('beforeend', _caseMark(f));
    r.classList.toggle('is-aside', (_caseOf(f) || {}).s === 'aside');
  });
  if (!list) report2RenderMain();
  report2RenderRail();
}
function _caseSet(list, change) {
  const c = _r2.case;
  if (!c || c.readOnly || !list.length) return false;
  _r2.caseRefused = !c.setAll(list, change);
  _caseChanged(list);
  return !_r2.caseRefused;
}
// The same state again takes it back.
function report2Case(state) {
  const list = _caseTarget();
  if (!list.length) return;
  const same = list.every(f => (_caseOf(f) || {}).s === state);
  if (_caseSet(list, { state: same ? null : state })) _r2Announce(t('cf.said').replace('{v}', () => list.length === 1 ? _r2Short(list[0].value, 60) : nfmt(list.length)).replace('{s}', t(same ? 'cf.none' : 'cf.' + state)));
}
// What a key or a button is about: the open finding, else the ticked ones,
// else the line the keyboard is on.
function _caseTarget() {
  const open = _r2.openIdx != null ? _r2.findings[_r2.openIdx] : null;
  if (open) return [open];
  const ticked = _r2Selected();
  if (ticked.length) return ticked;
  const row = document.activeElement && document.activeElement.closest ? document.activeElement.closest('#r2-main .r2-row[data-i]') : null;
  return row ? [_r2.findings[Number(row.dataset.i)]].filter(Boolean) : [];
}
function report2CaseSel(v) {
  const list = _r2Selected();
  if (v && list.length) _caseSet(list, { state: v === 'none' ? null : v });
  report2RenderSelbar();
  if (_r2.caseRefused) showToast(_caseRefusal());
}
function report2CaseNoteOpen() {
  if (_r2.openIdx == null) { const f = _caseTarget()[0]; if (!f) return; openFindingDrawer(f.id); }
  _r2.noteOpen = _r2.noteOpen === _r2.openIdx ? null : _r2.openIdx;
  _caseDraw();
  document.getElementById('fd-case-n')?.focus();
}
function report2CaseNote(el) {
  const f = _r2.findings[Number(el.dataset.i)];
  if (!f || ((_caseOf(f) || {}).n || '') === el.value.trim()) return;
  _r2.caseRefused = !_r2.case.setAll([f], { note: el.value });
  if (_r2.caseRefused) { _caseDraw(); return; }
  // The field stays as it is while it is written in: only the lines follow.
  _r2.noteOpen = _r2.idx.get(f);
  _caseChanged([f], true);
}
const report2CaseNoteSoon = _debounce((el) => report2CaseNote(el), 500);
function report2CaseNoteKey(ev) {
  if (ev.key !== 'Escape') return;
  ev.stopPropagation();
  document.querySelector('[data-fk="case:note"]')?.focus();
}
window.addEventListener('storage', (ev) => {
  if (!_r2.case || ev.key !== _r2.case.key) return;
  _r2.case.reload();
  if (document.activeElement && document.activeElement.id === 'fd-case-n') return;
  _caseChanged(null);
});
/* The exports of the menu come from the server, which knows nothing of the
   case file: with the box ticked, the page downloads the file and writes the
   states and the notes in it before saving it. */
function _caseExportLine() {
  const box = document.getElementById('v2-exp-case');
  if (!box) return;
  // The decisions of the cards are written in a saved report only.
  const n = (_caseUsed() ? _r2.findings.reduce((k, f) => k + (_caseOf(f) ? 1 : 0), 0) : 0) + (_r2.case ? _r2.case.links().length : 0);
  box.hidden = !n;
  const label = document.getElementById('v2-exp-case-l');
  if (label) label.textContent = t('cf.export').replace('{n}', nfmt(n));
}
async function report2CaseExport(ev, format) {
  const box = document.getElementById('v2-exp-case'), tick = document.getElementById('v2-exp-case-on');
  if (!box || box.hidden || !tick || !tick.checked) return;
  ev.preventDefault();
  const href = ev.currentTarget.getAttribute('href');
  try {
    const r = await fetch(href);
    if (!r.ok) throw new Error(String(r.status));
    const name = /filename="([\w.-]+)"/.exec(r.headers.get('Content-Disposition') || '');
    // The text of the answer has lost the UTF-8 mark of a CSV: given back.
    const text = (format === 'csv' ? '\uFEFF' : '') + CaseFile.annotate(await r.text(), format, _r2.case, _r2.findings);
    const url = URL.createObjectURL(new Blob([text], { type: format === 'html' ? 'text/html' : format === 'csv' ? 'text/csv' : 'application/json' }));
    const a = document.createElement('a');
    a.href = url;
    a.download = name ? name[1] : `waytrace.${format}`;
    document.body.appendChild(a); a.click(); document.body.removeChild(a);
    setTimeout(() => URL.revokeObjectURL(url), 10000);
  } catch (_) { showToast(t('cf.export_err')); }
}

// The findings of each capture, by its number.
function _r2OnPage() {
  if (_r2.onPage) return _r2.onPage;
  _r2.onPage = new Map();
  for (const g of _r2.findings) for (const p of _r2PagesOf(g)) {
    const k = p.n || p.href;
    if (!_r2.onPage.has(k)) _r2.onPage.set(k, []);
    _r2.onPage.get(k).push(g);
  }
  return _r2.onPage;
}

/* ---- What was seen with a value ----
   The values that share captures with it, the closest first: how many
   captures they share out of all those either was seen on. A footer is on
   every page and close to nothing in particular; a login seen on the same
   two pages as a name is what a reader looks for. */
function _r2Near(f) {
  if (f._near) return f._near;
  const mine = _r2PagesOf(f), n = new Map(), on = _r2OnPage();
  for (const p of mine) for (const g of on.get(p.n || p.href) || []) if (g !== f) n.set(g, (n.get(g) || 0) + 1);
  const out = [...n].map(([g, k]) => ({ f: g, k, near: k / (mine.length + _r2PagesOf(g).length - k) }));
  out.sort((a, b) => b.near - a.near || _r2Rank(a.f) - _r2Rank(b.f) || b.k - a.k);
  return (f._near = out);
}
let _fdAll = false;
function report2NearAll() {
  const f = _r2.findings[_r2.openIdx], body = document.getElementById('fd-body');
  if (!f || !body) return;
  // The button is gone with the detail it stood in: the first of the lines it
  // brings takes the focus, in the list it was under.
  const at = document.activeElement?.closest('#fd-body .fd-dl > div'), lines = () => [...body.querySelectorAll('.fd-dl > div')];
  const list = () => (at ? lines()[k]?.querySelectorAll('.fd-nv button') : body.querySelectorAll('.is-near .fd-cooccur-item')) || [];
  const k = at ? lines().indexOf(at) : -1, had = list().length;
  _fdAll = true;
  try { renderFindingDrawer(f); } finally { _fdAll = false; }
  _r2Refocus(null, list()[had] || '#fd-body .fd-hero-value');
}

/* ---- What a finding shares ----
   Groups of findings, one line each: what is in common, its value, how many
   others have it, and a filter that lists them in the table. A group small
   enough to be read opens in place; the identifiers open by themselves. */
function _fdGroups(f) {
  const i = _r2.idx.get(f), list = Pivots.inside(i, _r2.findings, _r2Links(), _r2PivotCtx());
  // Counted, not read: what the hosts of its pages show, and what came that month.
  const seen = new Set(list.map(g => g.query.map(q => q.join()).join()));
  const more = (kind, key, query, fits) => {
    if (seen.has(query.join())) return;
    const n = _r2.findings.reduce((k, g) => k + (g !== f && fits(g) ? 1 : 0), 0);
    if (n) list.push({ kind, key, idx: { length: n }, wide: true, query: [query] });
  };
  for (const h of _r2Read.hosts(f).slice(0, 3)) more('host', h, ['host', h, true], g => _r2Read.hosts(g).includes(h));
  const m = String(f.first_seen || '').slice(0, 7);
  if (/^\d{4}-\d{2}$/.test(m)) more('month', m, ['new', m, false], g => String(g.first_seen || '').slice(0, 7) === m);
  return list;
}
function _fdGroupName(g) {
  if (g.kind === 'id') return t('pv.k.' + g.sort);
  if (g.kind === 'field') { const n = _noteName(g.name); return t('pv.g.field').replace('{n}', () => n === n.toUpperCase() ? n : n.charAt(0).toLowerCase() + n.slice(1)); }
  return t('pv.g.' + g.kind);
}
const _fdKey = (g) => (g.kind === 'page' ? _r2OwnPath(g.key) : g.key);
const _fdQuery = (g) => g.query.map(([field, v, whole]) => Query.term(field, v, whole)).join(' ');
function _fdGroupsHTML(list, from, open) {
  return `<ul class="fd-gs">` + list.map((g, k) => {
    const id = from + k, piece = _fdQuery(g), name = esc(_fdGroupName(g)), key = _fdKey(g), on = open && g.idx.length <= 6 && k < 6;
    const cells = `<span class="fd-gl">${name}</span><code class="fd-gk" title="${escAttr(_r2Short(g.key, 300))}">${esc(_r2Short(key, 120))}</code><span class="fd-gn">${nfmt(g.idx.length)}</span>`;
    return `<li>${g.wide ? `<span class="fd-gt">${icon('chevron-right', 'ic-sm')}${cells}</span>`
      : `<button type="button" class="fd-gt" aria-expanded="${on}" aria-controls="fd-g${id}" onclick="report2Group(this, ${Number(id)})">${icon('chevron-right', 'ic-sm')}${cells}</button>`}`
      + `<button type="button" class="btn-link fd-gf" onclick="report2AddQuery(${jsArg(piece)}, true)" title="${escAttr(t('pv.filter.t').replace('{q}', () => _r2Short(piece, 200)))}" aria-label="${escAttr(t('pv.filter.t').replace('{q}', () => _r2Short(piece, 200)))}">${esc(t('pv.filter'))}</button>`
      + (g.wide ? '' : `<table class="fd-near" id="fd-g${id}"${on ? '' : ' hidden'}><tbody>${on ? _fdGroupRows(g) : ''}</tbody></table>`) + `</li>`;
  }).join('') + `</ul>`;
}
// The others of a group, the most serious first, then the oldest.
function _fdGroupRows(g) {
  return g.idx.map(i => _r2.findings[i]).sort((a, b) => _r2Rank(a) - _r2Rank(b) || String(a.first_seen || '').localeCompare(String(b.first_seen || ''))).map(x => _fdRow(x)).join('');
}
function _fdRow(x, last) {
  return `<tr><td><button type="button" class="fd-cooccur-item" onclick="report2Follow(${Number(x.id)})">${esc(_r2Short(x.value, 140))}</button></td><td>${esc(catLabel(x.category))}</td>${last || ''}</tr>`;
}
function report2Group(btn, id) {
  const g = (_r2.fdGroups || [])[id], box = document.getElementById('fd-g' + id);
  if (!g || !box) return;
  const on = box.hidden;
  if (on && !box.dataset.drawn) { box.innerHTML = `<tbody>${_fdGroupRows(g)}</tbody>`; box.dataset.drawn = '1'; }
  box.hidden = !on;
  btn.setAttribute('aria-expanded', String(on));
}
// From value to value inside the detail, and back.
let _fdTrail = [];
function report2Follow(id) {
  const at = _r2.findings[_r2.openIdx], trail = at ? _fdTrail.concat(at.id).slice(-50) : [];
  openFindingDrawer(id);
  _fdTrail = trail;
  _fdBackShown();
  // The button pressed went with the detail it stood in: the new value.
  _r2Refocus(null, '#fd-body .fd-hero-value');
}
function report2Back() {
  const trail = _fdTrail.slice(0, -1), id = _fdTrail[_fdTrail.length - 1];
  if (id == null) return;
  openFindingDrawer(id);
  _fdTrail = trail;
  _fdBackShown();
  _r2Refocus(null, '#fd-body .fd-hero-value');
}
function _fdBackShown() {
  const b = document.getElementById('fd-back');
  if (!b) return;
  const f = _fdTrail.length ? (allFindings || []).find(x => x.id === _fdTrail[_fdTrail.length - 1]) : null;
  b.hidden = !f;
  b.textContent = f ? t('pv.back').replace('{v}', () => _r2Short(f.value, 40)) : '';
  if (b.hidden && document.activeElement === b) b.blur();
}

/* ---- Where to look a value up ----
   Links a click opens, each beside what the service learns by it. Nothing is
   offered for a secret, and an address of the target is copied. */
function _fdOutside(f) {
  if (!_r2.secrets) _r2.secrets = Pivots.secretsOf(_r2.findings);
  const own = _r2PivotCtx().domain, org = (_r2.byCat.get('organizations') || [])[0], at = (_r2Read.pages(f)[0] || '').split('/')[0];
  const list = Pivots.outside(f, { domain: own, org: org ? org.value : '', page: at ? { host: at } : null, secrets: _r2.secrets })
    // Of the sample, neither the archive nor the site: there is nothing there.
    .filter(l => !Demo.here() || !['wayback', 'target'].includes(l.service));
  const none = t('pv.none.' + (Pivots.why(f.category) || 'local'));
  const links = list.filter(l => l.nature !== 'target'), mine = list.filter(l => l.nature === 'target');
  const row = (l) => { const name = l.name && l.service !== 'entra' ? l.name : t('pv.s.' + l.service);
    return `<tr><td><a href="${_safeHref(l.url)}" target="_blank" rel="noopener noreferrer">${esc(name)}</a></td><td>${esc(t('pv.l.' + l.learns))}</td></tr>`; };
  const copy = (l) => `<tr><td><button type="button" class="btn-link" data-copy="${escAttr(l.url)}" onclick="report2CopyThis(this)" title="${escAttr(l.url)}">${esc(t('pv.copy'))}</button></td><td>${esc(t('pv.l.target'))}</td></tr>`;
  return `<section><h3>${esc(t('pv.out'))}</h3>`
    + (links.length ? `<p class="fd-note">${esc(t('pv.out.note'))}${Demo.here() ? ' ' + esc(t('demo.out')) : ''}</p>` : `<p class="fd-say">${esc(none)}</p>`)
    + (list.length ? `<table class="fd-out"><thead><tr><th scope="col">${esc(t('pv.out.service'))}</th><th scope="col">${esc(t('pv.out.learns'))}</th></tr></thead><tbody>${links.map(row).join('')}${mine.map(copy).join('')}</tbody></table>` : '')
    + `</section>`;
}

/* What the extractor noted, by the name it gave it. A value is a filter on
   itself, a list has a line for each of its values. */
const _r2IsArchive = (u) => /^(?:https:\/\/web\.archive\.org|\/s\/demo)\/web\/\d/.test(String(u || ''));
function _notedBeside(f) {
  const own = String(f.value);
  // A list of several stands for the first of them, kept beside it.
  const has = new Set(_r2Notes(f).map(n => n[0]));
  // Seen in the index only: its state says so.
  const skip = (k) => k === 'leak' || k === 'copy_url' || k === 'index_only' || (k === 'context' && has.has('contexts')) || (k === 'form_action' && has.has('form_actions'));
  // Not what the value already says: a comment is noted whole beside itself.
  return _r2Notes(f).filter(([k, v]) => !skip(k) && v !== own && !(v.length > 12 && own.includes(v)) && !['md5', 'sha256', 'shodan', 'image'].includes(k));
}
function _fdNotes(f, line) {
  return _notedBeside(f).map(([k, , parts]) => {
    const some = _fdAll ? parts : parts.slice(0, 12);
    return line(_noteName(k), some.map(v => _fdNote(k, v, _r2Word(f.category, k, v))).join('')
      + (some.length < parts.length ? `<button type="button" class="btn-link" onclick="report2NearAll()">${esc(t('fd.all').replace('{n}', nfmt(parts.length)))}</button>` : ''));
  }).join('');
}
function _fdNote(k, v, word) {
  if (v === 'true') return esc(t('note.yes'));
  if (k === 'index_answer') return esc(t(v === 'copy' ? 'note.index.copy' : 'note.index.never'));
  const s = String(v), flat = s.length <= 200 && !/[\r\n]/.test(s), when = /\.(exp|iat|nbf|auth_time)$/.test(k) && /^\d{9,10}$/.test(s) ? new Date(Number(s) * 1000).toISOString().slice(0, 10) : '';
  const copy = `<button type="button" class="r2-copy" data-copy="${escAttr(s)}" onclick="report2CopyThis(this)" title="${escAttr(t('Copy'))}" aria-label="${escAttr(t('Copy'))}">${icon('copy', 'ic-sm')}</button>`;
  // An address is most often the target's own, its site or its console at a
  // provider: opening it writes the reader's visit in its logs.
  const piece = Query.term('m.' + k, s, true);
  return `<span class="fd-nv">` + (flat ? `<button type="button" class="fd-only" onclick="report2AddQuery(${jsArg(piece)}, true)" title="${escAttr(t('pv.filter.t').replace('{q}', () => piece))}">${word ? esc(word) : `<code>${esc(CaseExport.visible(k === 'type' ? s.replace(/_/g, ' ') : s))}</code>`}</button>` : `<code>${esc(_r2Short(s, 1200))}</code>`)
    + (when ? ` <span>${esc(when)}</span>` : '') + copy + `</span>`;
}

function renderFindingDrawer(finding) {
  const body = document.getElementById('fd-body');
  const f = finding, m = f.metadata || {};
  const pages = _r2PagesOf(f);
  const day = (ts) => /^\d{8}/.test(ts) ? `${ts.slice(0, 4)}-${ts.slice(4, 6)}-${ts.slice(6, 8)}` : String(ts || '');
  const line = (k, v) => v ? `<div><dt>${esc(k)}</dt><dd>${v}</dd></div>` : '';
  const cap = (p, label) => _safeHref(p.href) ? `<a href="${_safeHref(p.href)}" target="_blank" rel="noopener noreferrer">${esc(label)}</a>` : esc(label);
  const h = (key, n) => `<h3>${esc(t(key))}${n ? ` <span class="fd-n">${nfmt(n)}</span>` : ''}</h3>`;

  let out = `<div class="fd-val"><code class="fd-hero-value">${esc(CaseExport.visible(_writtenValue(f)))}</code>`
    + `<button type="button" class="btn btn-sm" onclick="report2CopyDetail(this)">${icon('copy', 'ic-sm')} ${esc(t('Copy'))}</button>${Watch.button(f)}<div class="fd-case" id="fd-case">${_caseHTML(f)}</div></div>`
    + `<dl class="fd-dl">`
    + line(t('rp.tok.cat'), `<span class="lvl tier-${_r2RowTier(f).toLowerCase()}"><span class="shape" aria-hidden="true"></span>${esc(catLabel(f.category || ''))}</span>`)
    + line(t('rp.tok.tier'), esc(_tierName(_r2RowTier(f))))
    + line(t('rp.col.state'), `${_r2StateTag(f)}<span class="fd-why">${esc(_r2StateSay(f))}${_safeHref(_r2Proof(f)) ? ` <a href="${_safeHref(_r2Proof(f))}" target="_blank" rel="noopener noreferrer">${esc(t('fd.proof'))}</a>` : ''}</span>`)
    + line(t('rp.col.first'), pages.length ? cap(pages[0], day(pages[0].ts) || f.first_seen) + _fdBefore(f, pages, cap, day) : esc(f.first_seen || ''))
    + line(t('rp.col.last'), pages.length > 1 ? cap(pages[pages.length - 1], day(pages[pages.length - 1].ts) || f.last_seen) : esc(f.last_seen || ''))
    + line(t('ph.fd.page'), PageHistory.linkOf(f))
    + line(t('cd.fd'), CardView.linkOf(f))
    + _fdNotes(f, line)
    + line(t('note.copy_url'), _safeHref(m.copy_url) && _r2IsArchive(m.copy_url) ? `<a href="${_safeHref(m.copy_url)}" target="_blank" rel="noopener noreferrer">${esc(m.copy_at || t('rp.src.page'))}</a>` : '')
    + `</dl>` + (_r2SrcDetail(f) || '');

  if (f.category === 'favicons') out += `<section>${h('fd.fav')}<div class="fd-fav">${_r2FavTile(f)}<p class="fd-note">${esc(t(_r2FavSrc(f) ? 'fd.fav.kept' : 'fav.notkept_nolink'))}</p></div></section>`;
  // Hashes of a favicon, for the same icon on other sites.
  const shodan = (m.shodan !== undefined && m.shodan !== null && m.shodan !== '') ? m.shodan : null;
  if (m.md5 || m.sha256 || shodan !== null) {
    out += `<section>${h('Hashes')}<dl class="fd-dl">`
      + line('MD5', m.md5 ? `<code class="fd-hash-v">${esc(m.md5)}</code>` : '') + line('SHA256', m.sha256 ? `<code class="fd-hash-v">${esc(m.sha256)}</code>` : '')
      + line('Shodan', shodan !== null ? `<code class="fd-hash-v">${esc(String(shodan))}</code>` : '') + `</dl></section>`;
  }

  // The watched terms it holds, the other scans that have it, what links it to others in this one, then
  // where to look it up, then what stood beside it.
  out += Watch.section(f, _fdAll) + Crossscan.section(f, _fdAll);
  const groups = _fdGroups(f), ids = groups.filter(g => g.kind === 'id'), rest = groups.filter(g => g.kind !== 'id');
  _r2.fdGroups = ids.concat(rest);
  if (ids.length) out += `<section>${h('pv.id')}${_fdGroupsHTML(ids, 0, true)}</section>`;
  if (rest.length) out += `<section>${h('pv.other')}${_fdGroupsHTML(rest, ids.length, false)}</section>`;
  out += _fdOutside(f);

  const near = _r2Near(f), shown = _fdAll ? near : near.slice(0, R2_NEAR);
  // The values seen with this one, not with every value that holds its text:
  // the whole value when the term can carry it.
  const near1 = String(f.value).split(/[\r\n]/)[0].slice(0, 120), all = Query.term('with', near1, near1 === String(f.value));
  out += `<section><div class="fd-h">${h('fd.near', near.length)}${near.length ? `<button type="button" class="btn-link" onclick="report2AddQuery(${jsArg(all)}, true)" title="${escAttr(t('pv.filter.t').replace('{q}', () => all))}">${esc(t('pv.filter'))}</button>` : ''}</div>`
    + (near.length ? `<p class="fd-note">${esc(t('pv.near.note'))}</p>`
        + `<table class="fd-near is-near"><tbody>` + shown.map(x => _fdRow(x.f, `<td class="t-num" title="${escAttr(t('fd.near.t').replace('{k}', nfmt(x.k)).replace('{n}', nfmt(pages.length)))}">${nfmt(x.k)}/${nfmt(pages.length)}</td>`)).join('') + `</tbody></table>`
        + (shown.length < near.length ? `<button type="button" class="btn btn-sm" onclick="report2NearAll()">${esc(t('fd.all').replace('{n}', nfmt(near.length)))}</button>` : '')
      : `<p class="fd-note">${esc(t(pages.length ? 'No other findings share this source page.' : 'No source page recorded for this finding (mined from the archive index, or an older scan).'))}</p>`) + `</section>`;

  if (pages.length) {
    const li = (p) => `<li>${cap(p, day(p.ts) || t('rp.src.page'))}<span>${esc(p.url.replace(/^https?:\/\//i, ''))}</span></li>`;
    // The latest first: what a reader opens to see whether it is still there.
    const list = pages.slice().reverse();
    out += `<section>${h('fd.caps', m.pages ? pages.length : 0)}${m.pages ? '' : `<p class="fd-note">${esc(t('fd.caps.one'))}</p>`}<ul class="fd-caps">${list.slice(0, 8).map(li).join('')}</ul>`
      + (list.length > 8 ? `<details class="fd-more"><summary>${esc(t('fd.all').replace('{n}', nfmt(list.length)))}</summary><ul class="fd-caps">${list.slice(8, 1000).map(li).join('')}</ul></details>` : '') + `</section>`;
  }
  body.innerHTML = out;
  const pos = document.getElementById('fd-pos');
  if (pos && _r2.shownList) { const k = _r2.shownList.indexOf(f); pos.textContent = k >= 0 ? `${nfmt(k + 1)} / ${nfmt(_r2.shownList.length)}` : ''; }
}
/* What came before the first capture that shows a value: the last capture of
   its page read without it (appeared_after), or no capture of that page at all.
   The second is said only of a scan made by an extraction that writes
   appeared_after (meta.extractor, services/extractor/version.py), whatever its
   values: in an older one, a value proved to have appeared has no window and
   would say less than one that was not. Two addresses are one page here as soon as the Judge may count them so: the
   host and the path, without www., port, ;parameters, query or case. A mistake
   can only be to say nothing. */
// The first EXTRACTOR whose presence writes appeared_after.
const _FD_WINDOWS_SINCE = 3;
const _fdPage = (u) => String(u).toLowerCase().replace(/[;?#].*$/, '')
  .replace(/^[a-z][a-z0-9+.-]*:\/\/(?:[^/@]*@)?(?:www\.)?([^/:]*?)\.?(?::\d*)?(?=\/|$)/, '$1').replace(/\/$/, '');
function _fdBefore(f, pages, cap, day) {
  const m = f.metadata || {}, table = _r2.job && _r2.job.pages, first = pages[0], n = m.appeared_after;
  if (!Array.isArray(table) || !first.n) return '';
  if (m.appeared === 'proved' && Number.isInteger(n) && n > 0 && n < first.n) {
    const p = _r2PageAt(n);
    return ' · ' + esc(t('fd.first.absent')).replace('{d}', () => cap(p, day(p.ts)));
  }
  if (m.appeared || !((_r2.job.meta || {}).extractor >= _FD_WINDOWS_SINCE)) return '';
  const page = _fdPage(first.url);
  return table.slice(0, first.n - 1).some(r => _fdPage(r[1]) === page) ? '' : ' · ' + esc(t('fd.first.page'));
}
// "sensitive_claims" -> "Sensitive claims", or its name in the reader's language.
function _noteName(k) {
  const cut = k.indexOf('.');
  if (cut > 0) return `${k.slice(cut + 1)} (${_noteName(k.slice(0, cut)).toLowerCase()})`;
  const n = 'note.' + k, w = t(n);
  return w !== n ? w : k.charAt(0).toUpperCase() + k.slice(1).replace(/_/g, ' ');
}
// A value written on the button that copies it.
function report2CopyThis(btn) {
  copyText(btn.dataset.copy || '', null).then(ok => showToast(ok ? t('Copied') + ' ✓' : t('Copy failed'))).catch(() => {});
}

// The value of the open detail, whole, to the clipboard.
function report2CopyDetail(btn) {
  const f = _r2.openIdx != null ? _r2.findings[_r2.openIdx] : null;
  copyText(f ? _copiedValue(f) : '', null).then(ok => showToast(ok ? t('Copied') + ' ✓' : t('Copy failed'))).catch(() => {});
}

// Escape key closes the finding drawer
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape' && document.getElementById('finding-drawer').classList.contains('open')) {
    closeFindingDrawer();
  }
});

// Shared focus state: remember the element that was focused when a drawer opened
// so we can restore focus to it on close. One slot, since drawers aren't nested.
let _lastFocusBeforeDrawer = null;

function restoreFocus() {
  if (_lastFocusBeforeDrawer && typeof _lastFocusBeforeDrawer.focus === 'function') {
    try { _lastFocusBeforeDrawer.focus(); } catch (e) {}
  }
  _lastFocusBeforeDrawer = null;
}

/* ===== HISTORY ===== */
async function loadHistory() {
  // v2: the History view is now "My scans". The legacy v1 domains table is
  // hidden in public mode.
  await renderMyScans();
}

function nfmt(n) { return Number(n).toLocaleString(LANG === 'fr' ? 'fr-FR' : 'en-US'); }

/* My scans, 50 at a time from /api/local-scans, newest first. A row is a
   link (its domain, stretched over the row), so it opens from the keyboard
   and in a new tab (UX-49). A failure to load says so and offers a retry: it
   used to read "No scans yet" (UX-48). The domain filter asks the server, so
   it finds a scan past the first 50, and "Show older scans" follows the
   server's cursor instead of stopping at 50 without a word (UX-51). */
let _hist = { q: '', typed: '', next: null, items: [], seq: 0, timer: null };
async function _histFetch(more) {
  const seq = _hist.seq;
  const p = new URLSearchParams({ limit: '50' });
  if (_hist.q) p.set('q', _hist.q);
  if (more && _hist.next) p.set('before', _hist.next);
  try {
    const r = await fetch(API + '/api/local-scans?' + p.toString());
    if (!r.ok) return false;
    const d = await r.json();
    if (seq !== _hist.seq) return true;        // a newer request took over
    _hist.items = more ? _hist.items.concat(d.scans || []) : (d.scans || []);
    _hist.next = d.next_before || null;
    return true;
  } catch (_) { return false; }
}
/* One table. The scans of a domain follow each other under the most recent of
   them, its name said once: that is where two scans of a site compare. */
function _histGroups(items) {
  const by = new Map();
  for (const s of items) { const k = s.domain || ''; if (!by.has(k)) by.set(k, []); by.get(k).push(s); }
  return [...by.values()];
}
// "2004 – 2025", or the one year.
function _histPeriod(s) {
  const a = String(s.first || '').slice(0, 4), b = String(s.last || '').slice(0, 4);
  return !a ? '' : !b || a === b ? a : a + ' – ' + b;
}
function _histRow(s, again, axis) {
  const uid = encodeURIComponent(s.url_id);
  const at = String(s.created_at || ''), when = new Date(/Z$|[+-]\d\d:?\d\d$/.test(at) ? at : at + 'Z');
  const hour = isNaN(when) ? '' : when.toLocaleTimeString(LANG === 'fr' ? 'fr-FR' : 'en-GB', { hour: '2-digit', minute: '2-digit' });
  const day = _r2Day(at), dur = fmtScanDuration(s.created_at, s.completed_at);
  // The unit is written on a phone only, where the column has no head.
  const num = (n, unit) => n == null ? '' : `${nfmt(n)}<span class="hist-u"> ${esc(t(unit))}</span>`;
  const year = (m) => String(m || '').slice(0, 4);
  const outline = s.strata ? Scenes.outline(s.strata, axis, t('tb.outline_a').replace('{a}', year(s.strata.from)).replace('{b}', year(s.strata.to))) : '';
  return `<tr role="row" class="hist-row${again ? ' is-again' : ''}">`
    // Where the name of the domain is not written again, the link still says
    // it, with the date that tells the scans apart.
    + `<td role="cell" class="c-dom"><a class="row-link" href="#/s/${uid}">${again ? `<span class="sr-only">${esc(s.domain)}, ${esc(day)} ${esc(hour)}</span>` : esc(s.domain)}</a></td>`
    + `<td role="cell" class="c-outline">${outline}</td>`
    + `<td role="cell" class="c-period">${esc(_histPeriod(s))}</td>`
    // How much each scan found and read (/api/local-scans, from its meta).
    + `<td role="cell" class="c-num c-values">${num(s.findings == null && s.pages === 0 && s.status === 'completed' ? 0 : s.findings, 'tb.u_values')}</td>`
    + `<td role="cell" class="c-num c-pages">${num(s.pages, 'tb.u_pages')}</td>`
    + `<td role="cell" class="c-status">${_scanStatusHTML(s.status, s.imported)}</td>`
    + `<td role="cell" class="c-when"${dur ? ` title="${escAttr(t('took') + ' ' + dur)}"` : ''}>${esc(day)} <span class="hist-h">${esc(hour)}</span></td>`
    + `<td role="cell" class="c-act">${s.status === 'failed' ? `<a class="btn btn-ghost btn-sm" href="#/scope/${encodeURIComponent(s.domain || '')}">${esc(t('Try again'))}</a>` : ''}`
    + _scanActionsCell(s.url_id, t('Delete scan')) + `</td></tr>`;
}
function _histTable(items) {
  const axis = Scenes.years(items.map(s => s.strata));
  const th = (k, cls) => `<th role="columnheader" scope="col" class="${cls}">${esc(t(k))}</th>`;
  return `<table role="table" class="tbl hist-t"><thead role="rowgroup"><tr role="row">${th('tb.domain', 'c-dom')}${th('tb.outline', 'c-outline')}${th('tb.period', 'c-period')}`
    + `${th('tb.values', 'c-num')}${th('tb.pages', 'c-num')}${th('tb.status', 'c-status')}${th('tb.date', 'c-when')}`
    + `<th role="columnheader" scope="col" class="c-act"><span class="sr-only">${esc(t('tb.acts'))}</span></th></tr></thead>`
    + `<tbody role="rowgroup">${_histGroups(items).map(g => g.map((s, i) => _histRow(s, i > 0, axis)).join('')).join('')}</tbody></table>`;
}
function _histDraw() {
  const list = $('myscans-list'), more = $('ms-more');
  if (!list) return;
  list.innerHTML = _hist.items.length ? _histTable(_hist.items)
    : `<p class="hist-none">${esc(t('No scan of a domain with that name.'))}</p>`;
  if (more) more.innerHTML = _hist.next
    ? `<button type="button" class="btn" onclick="_histMore(this)">${esc(t('hist.older'))}</button>` : '';
}
function _histFilter(v) {
  clearTimeout(_hist.timer);
  _hist.timer = setTimeout(async () => {
    // As it was typed for the values: the case of a secret is part of it.
    _hist.typed = String(v || '').trim().slice(0, 500);
    _hist.q = _hist.typed.toLowerCase().slice(0, 100);
    _hist.seq += 1;
    Crossscan.find(_hist.typed);
    if (!await _histFetch(false)) { showToast(t('hist.error')); return; }
    _histDraw();
  }, 250);
}
async function _histMore(btn) {
  if (btn) btn.disabled = true;
  if (!await _histFetch(true)) { showToast(t('hist.error')); if (btn) btn.disabled = false; return; }
  _histDraw();
}
async function renderMyScans() {
  const host = $('my-scans');
  if (!host) return;
  host.innerHTML = `<p class="hist-none">${esc(t('Loading your scans…'))}</p>`;
  const q = _hist.q, typed = _hist.typed;
  _hist = { q, typed, next: null, items: [], seq: _hist.seq + 1, timer: null };
  // A later call (the page opened again, the language changed) took over:
  // this one's answer is not the list, and its emptiness is not the history's.
  const seq = _hist.seq;
  if (!await _histFetch(false)) {
    if (seq !== _hist.seq) return;
    host.innerHTML = `<div class="hist-empty" role="alert"><h2 class="sec-h">${esc(t('hist.error'))}</h2>`
      + `<p>${esc(t('hist.error_p'))}</p>`
      + `<button class="btn" type="button" onclick="renderMyScans()">${esc(t('Try again'))}</button></div>`;
    return;
  }
  if (seq !== _hist.seq) return;
  if (!_hist.items.length && !q) {
    host.innerHTML = `<div class="hist-empty"><h2 class="sec-h">${esc(t('No scans yet.'))}</h2>`
      + `<p>${esc(t('hist.empty'))}</p>`
      + `<a class="btn btn-primary" href="#/">${esc(t('Run a scan'))}</a> <a class="btn" href="#/s/${Demo.ID}">${esc(t('home.sample.open'))}</a></div>`;
    return;
  }
  // One field: the scans whose domain has that text, then the values that do.
  host.innerHTML = `<div class="hist-bar"><label class="label" for="ms-q">${esc(t('xs.field'))}</label><input class="ms-filter" type="search" id="ms-q"`
    + ` placeholder="${escAttr(t('xs.field_ph'))}" value="${escAttr(typed)}" autocomplete="off" autocapitalize="off" spellcheck="false" oninput="_histFilter(this.value)"></div>`
    + `<div class="hist-list" id="myscans-list"></div><div class="ms-more" id="ms-more"></div><section class="hist-found" id="ms-found" aria-live="polite" hidden></section>`;
  _histDraw();
  if (typed) Crossscan.find(typed);
}

// Delete affordance for a My-scans row. A scan is not trivially destroyed by a
// single stray click: the cross turns into an explicit "Delete / Keep" pair
// (in place, no native dialog), and only the deliberate second click removes it.
function _scanActionsCell(uid, label) {
  return `<span class="myscans-actions" data-uid="${escAttr(uid)}" data-label="${escAttr(label)}">`
    + `<button class="btn btn-ghost btn-icon btn-sm myscans-del" title="${escAttr(label)}" aria-label="${escAttr(label)}"`
    + ` onclick="askDeleteMyScan(this, event)">${icon('trash', 'ic-sm')}</button></span>`;
}

function askDeleteMyScan(btn, ev) {
  if (ev) ev.stopPropagation();
  const box = btn.closest('.myscans-actions');
  if (!box) return;
  box.classList.add('confirming');
  box.innerHTML =
    `<span class="myscans-confirm-q">${esc(t('Delete?'))}</span>`
    + `<button class="btn btn-danger btn-sm myscans-del-yes" type="button" onclick="confirmDeleteMyScan(this, event)">${esc(t('Delete'))}</button>`
    + `<button class="btn btn-ghost btn-sm myscans-del-no" type="button" onclick="cancelDeleteMyScan(this, event)">${esc(t('Keep'))}</button>`;
  // The button pressed was just replaced: the careful answer takes the focus,
  // as where a scan is stopped (askStopScan).
  box.querySelector('.myscans-del-no')?.focus();
}

function cancelDeleteMyScan(btn, ev) {
  if (ev) ev.stopPropagation();
  const box = btn.closest('.myscans-actions');
  if (!box) return;
  box.classList.remove('confirming');
  box.innerHTML = `<button class="btn btn-ghost btn-icon btn-sm myscans-del" title="${escAttr(box.dataset.label || '')}"`
    + ` aria-label="${escAttr(box.dataset.label || '')}" onclick="askDeleteMyScan(this, event)">${icon('trash', 'ic-sm')}</button>`;
  box.querySelector('.myscans-del')?.focus();
}

// Delete a scan the current visitor owns (the url_id is the capability). Only
// reached after the explicit in-row confirmation above.
async function confirmDeleteMyScan(btn, ev) {
  if (ev) ev.stopPropagation();
  const box = btn.closest('.myscans-actions');
  const urlId = box && box.dataset.uid;
  if (!urlId) return;
  const at = [...document.querySelectorAll('#my-scans .myscans-actions')].indexOf(box);
  try {
    const r = await fetch(API + '/api/s/' + encodeURIComponent(urlId), { method: 'DELETE' });
    if (!r.ok && r.status !== 404) {
      const d = await r.json().catch(() => ({}));
      showToast(t('Error: ') + (d.detail || r.statusText));
      return;
    }
    await renderMyScans();
    // The line is gone: the one that took its place, or what is left.
    const left = document.querySelectorAll('#my-scans .myscans-del');
    if (_r2FocusLost()) (left[Math.min(at, left.length - 1)] || document.querySelector('#my-scans a, #my-scans button'))?.focus();
  } catch (e) {
    showToast(_netErrorText(e));
  }
}


// Full-text search across the scanned page CONTENT (not just the pivots).
// Snippets come from the server wrapped in <mark>; the underlying page text is
// stored tag-stripped, so we escape everything and re-allow only <mark>.
function _sanitizeSnippet(s) {
  return esc(String(s || '')).split('&lt;mark&gt;').join('<mark>').split('&lt;/mark&gt;').join('</mark>');
}

// The index covers a bounded number of pages per scan. Say so when it left
// some out, so that finding nothing is not read as "this word never appeared".
function _pageSearchCoverage(d) {
  if (!d || !d.partial) return '';
  const msg = (d.pages_indexed != null && d.pages_scraped)
    ? t('Search covers {n} of the {m} pages fetched, spread over the whole period.')
        .replace('{n}', nfmt(d.pages_indexed)).replace('{m}', nfmt(d.pages_scraped))
    : t('Search covers only part of the pages of this scan.');
  return `<div class="ps-note">${esc(msg)}</div>`;
}

// Each search takes a number: an answer that comes after another search was
// made is dropped, or the pages of the first word stood under the second.
let _pageSearchSeq = 0;
// The scan and the words of the search shown, and the addresses of its table.
let _pageSearch = { id: null, q: '', addresses: [] };
// Another report: the words and the table of the last one are not its own.
function pageSearchReset() {
  ++_pageSearchSeq;
  _pageSearch = { id: null, q: '', addresses: [] };
  const field = document.getElementById('pagesearch-input'), box = document.getElementById('pagesearch-results');
  if (field) field.value = '';
  if (box) box.innerHTML = '';
}
async function runPageSearch() {
  // Asked for now, by Enter: the one the typing had put off would draw the
  // same list again, under the reader.
  debouncedPageSearch.cancel();
  const box = document.getElementById('pagesearch-results');
  const q = (document.getElementById('pagesearch-input').value || '').trim();
  const seq = ++_pageSearchSeq, late = () => seq !== _pageSearchSeq;
  if (!box) return;
  if (!q || !publicScanUrlId) { box.innerHTML = Hints.pageText(); return; }
  box.innerHTML = `<div class="ps-note">${esc(t('Searching…'))}</div>`;
  try {
    const r = await fetch(API + '/api/s/' + encodeURIComponent(publicScanUrlId) + '/search?q=' + encodeURIComponent(q));
    if (late()) return;
    if (!r.ok) { box.innerHTML = `<div class="ps-note">${esc(t('Search failed.'))}</div>`; return; }
    const d = await r.json();
    if (late()) return;
    const cover = _pageSearchCoverage(d) + _ccSearchNote();
    if (!d.total) {
      box.innerHTML = `<div class="ps-note">${esc(t('No pages matched.'))}</div>` + cover;
      return;
    }
    _pageSearch = { id: publicScanUrlId, q, addresses: d.addresses || [] };
    const n = (k, m) => t(m === 1 ? k + '1' : k).replace('{n}', nfmt(m));
    box.innerHTML = `<div class="ps-count">${esc(n('rp.text.n', d.total))}, ${esc(n('rp.text.a', d.address_count))}</div>` + cover
      + _pageSearchTable(_pageSearch.addresses, d.address_count);
  } catch (e) {
    if (!late()) box.innerHTML = `<div class="ps-note">${esc(t('Search failed.'))}</div>`;
  }
}

/* Every address where the words were read, the oldest first: how many of its
   captures hold them, the first and the last. That dates a word of the pages
   kept, which is not to say it went: the pages not kept were not read. A line
   opens on its captures, each with the words around it. */
const _psDay = (ts) => String(ts || '').slice(0, 8).replace(/(\d{4})(\d{2})(\d{2})/, '$1-$2-$3');
const _psWeb = (ts, url) => Demo.web(_r2.job) + encodeURIComponent(String(ts || '')) + '/' + encodeURIComponent(url || '');
function _pageSearchTable(list, all) {
  const th = (k, cls) => `<th role="columnheader" scope="col" class="${cls}">${esc(t(k))}</th>`;
  const day = (url, ts, tip) => _safeHref(_psWeb(ts, url))
    ? `<a href="${_safeHref(_psWeb(ts, url))}" target="_blank" rel="noopener noreferrer" title="${escAttr(t(tip))}">${esc(_psDay(ts))}</a>`
    : esc(_psDay(ts));
  return `<table role="table" class="tbl ps-t"><thead role="rowgroup"><tr role="row">${th('urls.col.addr', 'c-dom')}${th('urls.col.caps', 'c-num')}`
    + `${th('rp.col.first_s', 'c-date')}${th('rp.col.last_s', 'c-date')}</tr></thead><tbody role="rowgroup">`
    + list.map((a, i) => `<tr role="row" class="ps-row"><td role="cell" class="c-dom">`
      + `<button type="button" class="ps-open" aria-expanded="false" aria-controls="ps-c${i}" title="${escAttr(a.address || '')}" onclick="pageSearchOpen(this, ${Number(i)})">`
      + `${icon('chevron-right', 'ic-sm')}<span>${esc(_r2OwnPath(String(a.address || '')))}</span></button></td>`
      + `<td role="cell" class="c-num">${nfmt(a.captures || 0)}</td><td role="cell" class="c-date">${day(a.url, a.first, 'urls.first_t')}</td>`
      + `<td role="cell" class="c-date">${day(a.last_url || a.url, a.last, 'urls.last_t')}</td></tr>`
      + `<tr role="row" class="ps-caps" id="ps-c${i}" hidden><td role="cell"></td></tr>`).join('')
    + `</tbody></table>` + (list.length < all ? `<div class="ps-note">${esc(t('urls.count').replace('{n}', nfmt(list.length)).replace('{m}', nfmt(all)))}</div>` : '');
}
// The captures of one address, in all its forms, asked once, by date, of the
// scan the table is of.
async function pageSearchOpen(btn, i) {
  const a = _pageSearch.addresses[i], row = document.getElementById('ps-c' + i), seq = _pageSearchSeq;
  if (!a || !row) return;
  const on = row.hidden;
  row.hidden = !on;
  btn.setAttribute('aria-expanded', String(on));
  if (!on || row.dataset.drawn) return;
  row.dataset.drawn = '1';
  const cell = (html) => { row.innerHTML = `<td role="cell">${html}</td>`; };
  cell(`<div class="ps-note">${esc(t('Searching…'))}</div>`);
  try {
    const r = await fetch(API + '/api/s/' + encodeURIComponent(_pageSearch.id) + '/search?q=' + encodeURIComponent(_pageSearch.q)
      + '&url=' + encodeURIComponent(a.url || '') + '&limit=200');
    const d = r.ok ? await r.json() : null;
    if (seq !== _pageSearchSeq) return;
    if (!d) throw new Error(String(r.status));
    const hits = d.results || [];
    cell(hits.map((res) => `<a class="ps-hit" href="${_safeHref(_psWeb(res.timestamp, res.url))}" target="_blank" rel="noopener noreferrer">`
      + `<div class="ps-hit-date">${esc(_psDay(res.timestamp))}</div><div class="ps-hit-snippet">${_sanitizeSnippet(res.snippet)}</div></a>`).join('')
      + (hits.length < (a.captures || 0) ? `<div class="ps-note">${esc(t('urls.count').replace('{n}', nfmt(hits.length)).replace('{m}', nfmt(a.captures)))}</div>` : ''));
  } catch (e) {
    if (seq !== _pageSearchSeq) return;
    delete row.dataset.drawn;
    cell(`<div class="ps-note">${esc(t('Search failed.'))}</div>`);
  }
}

const debouncedPageSearch = _debounce(() => runPageSearch(), 300);








/* ===== CROSS-DOMAIN COMPARE ===== */



/* ===== KEYBOARD SHORTCUTS ===== */

// One does not type in a box to tick: after ticking the values of a report,
// the keys are still those of the report.
function _isTyping(at) {
  const tag = (at && at.tagName) || '';
  return tag === 'TEXTAREA' || tag === 'SELECT' || (tag === 'INPUT' && !/^(checkbox|radio)$/.test(at.type));
}

function showKbHelp() {
  const el = document.getElementById('kb-overlay');
  el.classList.add('visible');
  wtDialogOpened(el, closeKbHelp);
}

function closeKbHelp() {
  const el = document.getElementById('kb-overlay');
  el.classList.remove('visible');
  wtDialogClosed(el);
}

document.addEventListener('keydown', (e) => {
  // Skip shortcuts while typing in an input/textarea/select. except Esc
  const isTyping = _isTyping(document.activeElement);

  if (e.key === 'Escape') {
    // Esc always handled: closes any open drawer/overlay
    if (document.getElementById('kb-overlay').classList.contains('visible')) {
      closeKbHelp();
      return;
    }
    // Timeline / export / finding drawers all register their own Esc handler
    // separately. nothing to do here.
    return;
  }

  if (isTyping) return;

  // Don't interfere with modifier-combos (Ctrl+R, Cmd+K, etc.)
  if (e.ctrlKey || e.metaKey || e.altKey) return;

  const key = e.key;
  const currentView = (location.hash || '#/').replace('#/', '').split('/')[0] || 'home';
  // Ask the page, not the URL. A downloaded export renders the report with no
  // hash at all, so deriving this from location left every report shortcut
  // dead in the one context where the panel documenting them was still shown.
  const resultsEl = document.getElementById('view-results');
  const onResults = (resultsEl && resultsEl.classList.contains('active'))
                    || currentView === 'results';

  if (key === '?') {
    e.preventDefault();
    showKbHelp();
    return;
  }

  if ((key === 'j' || key === 'k' || ((key === 'ArrowDown' || key === 'ArrowUp') && document.body.classList.contains('fd-open'))) && onResults
      && report2State.view === 'cats' && !(document.activeElement && document.activeElement.closest('#fd-body, [role="tablist"], .wt-menu, .r2-rail'))) {
    e.preventDefault();
    report2Step(key === 'j' || key === 'ArrowDown' ? 1 : -1);
    return;
  }

  if ((key === 'j' || key === 'k') && onResults && report2State.view === 'changes') {
    if (PageHistory.step(key === 'j' ? 1 : -1)) e.preventDefault();
    return;
  }

  if ((key === 'v' || key === 'r' || key === 'x') && onResults && report2State.view === 'cats') {
    if (!_caseTarget().length) return;
    e.preventDefault();
    report2Case(key === 'v' ? 'check' : key === 'r' ? 'kept' : 'aside');
    return;
  }

  if (key === 'c' && onResults && report2State.view === 'cats') {
    if (!_caseTarget().length || !_r2.case || _r2.case.readOnly) return;
    e.preventDefault();
    if (document.getElementById('fd-case-n')) document.getElementById('fd-case-n').focus(); else report2CaseNoteOpen();
    return;
  }

  if (key === 't' && onResults) {
    e.preventDefault();
    // Switch the report to its timeline.
    if (typeof report2SetView === 'function') report2SetView('activity');
    return;
  }

  if (key === 'e' && onResults) {
    e.preventDefault();
    const expOpen = document.getElementById('export-drawer').classList.contains('open');
    if (expOpen) closeExportDrawer();
    else openExportDrawer();
    return;
  }

  if (key === '/' && onResults) {
    e.preventDefault();
    // Focus the report's findings filter (severity filter/tiers were removed).
    const input = document.getElementById('r2-filter');
    if (input) { input.focus(); input.select(); }
    return;
  }

  if (key === 'h' && !IS_EXPORT) {
    e.preventDefault();
    location.hash = '#/history';
    return;
  }

  if (key === 'n' && !IS_EXPORT) {
    e.preventDefault();
    location.hash = '#/';
    setTimeout(focusDomainField, 50);
    return;
  }
});

/* ===== INIT ===== */
(async () => {
  try {
    // An exported report has no server: it asked anyway, and its own policy
    // refused the request every time the file was opened.
    const r = IS_EXPORT ? null : await fetch(API + '/api/health');
    if (r && r.ok) {
      // The footer used to carry a hand-written version string, which had
      // drifted to v1.8.2 while production ran 1.9.1. It comes from the API now.
      const d = await r.json();
      if (d.version) WT_VERSION = d.version;
      const el = document.getElementById('home-version');
      if (el && d.version) el.textContent = 'v' + d.version;
      // The version is only known once the API answers, so the mark waits here
      // rather than guessing from a constant that could drift.
      try { showVersionMark(d.version); } catch (_) {}
      // The wizard may already be on screen when this resolves.
      if (document.getElementById('setup-ua-preview')) setupOnContact();
    }
  } catch (e) {
    console.warn('Backend unreachable:', e.message);
  }
})();
