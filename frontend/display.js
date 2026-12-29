'use strict';
/* ===== DISPLAY =====
   How the reader likes a report laid out: the kind of list, its columns, the
   size of the text, the strata, the filters, the detail. One entry of this
   browser's storage (wt_display), the same for every report; it is not part
   of the address, so a shared link never changes how somebody else reads.

   Loaded before app.js, it writes the choices on <html> as data-* attributes
   (data-view, data-text, data-strata, data-rail, data-detail, data-cols)
   before a report is drawn; the stylesheet does the rest. A browser that
   refuses the storage keeps the choices for the time of the page.

     Display.get()                 { view, cols, text, strata, rail, detail }
     Display.set({ view: 'list' }) true when it was kept
     Display.reset()
     Display.onChange(fn)          called after each change
     Display.form(t, more)         the controls, as HTML; t gives the words, more
                                   what the page adds, { top, foot }, as HTML
     Display.bind(element)         makes a form written in element work */
const Display = (() => {
  const KEY = 'wt_display';
  const CHOICES = {
    view: ['table', 'compact', 'list', 'values'],
    text: ['normal', 'large'],
    strata: ['full', 'small', 'off'],
    rail: ['on', 'off'],
    detail: ['right', 'bottom', 'over'],
  };
  const COLUMNS = ['cat', 'note', 'page', 'first', 'last', 'trace', 'state', 'occ'];
  // On a phone, or under a finger, the drawing starts as a thread: the first
  // values of a report then fit in the first screen. A choice made is kept.
  const _narrow = typeof matchMedia === 'function' && matchMedia('(max-width: 639px), (pointer: coarse)').matches;
  const _defaults = () => ({ view: 'table', cols: COLUMNS.filter(c => c !== 'page'), text: 'normal', strata: _narrow ? 'small' : 'full', rail: 'on', detail: 'right' });

  // Only what is known is read, from the storage as from a caller.
  function _checked(o, from) {
    const out = { ...from };
    if (!o || typeof o !== 'object') return out;
    for (const [k, all] of Object.entries(CHOICES)) if (all.includes(o[k])) out[k] = o[k];
    if (Array.isArray(o.cols)) out.cols = COLUMNS.filter(c => o.cols.includes(c));
    return out;
  }
  function _stored() {
    try { return _checked(JSON.parse(localStorage.getItem(KEY) || 'null'), _defaults()); } catch (_) { return _defaults(); }
  }
  let now = _stored();
  const heard = [];

  const ownColumns = () => now.cols.join() !== _defaults().cols.join();
  function _apply() {
    const root = typeof document !== 'undefined' && document.documentElement;
    if (!root) return;
    for (const k of Object.keys(CHOICES)) root.setAttribute('data-' + k, now[k]);
    root.setAttribute('data-cols', ownColumns() ? 'own' : 'default');
  }
  // The drawing as the window starts it is no choice: left out, a wider
  // window of the same browser starts it as its own.
  function _keep() {
    try {
      const d = _defaults();
      if (JSON.stringify(now) === JSON.stringify(d)) localStorage.removeItem(KEY);
      else localStorage.setItem(KEY, JSON.stringify({ ...now, strata: now.strata === d.strata ? undefined : now.strata }));
      return true;
    } catch (_) { return false; }
  }
  function _changed() { _apply(); const kept = _keep(); heard.forEach(fn => fn(get())); return kept; }
  function get() { return { ...now, cols: now.cols.slice() }; }
  function set(change) { now = _checked(change, now); return _changed(); }
  function reset() { now = _defaults(); return _changed(); }

  /* The controls. Every word comes from t('dsp.…'), so the report and the
     page of the themes show the same form in the reader's language. What has
     no meaning on a phone is left out there by the stylesheet (.dsp-wide).
     The report puts the order of its list on top, and the way to its
     shortcuts beside the reset. */
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  let forms = 0;
  function form(t, more) {
    const id = 'dsp' + (++forms), m = more || {};
    const radio = (k, v, say) => `<label class="dsp-o${k === 'view' && v === 'list' ? ' dsp-wide' : ''}"><input type="radio" name="${id}-${k}" data-dsp="${k}" value="${v}"${now[k] === v ? ' checked' : ''}><span>${esc(t(`dsp.${k}.${v}`))}${say ? `<small>${esc(t(`dsp.${k}.${v}_d`))}</small>` : ''}</span></label>`;
    const group = (k, cls, say) => `<fieldset class="dsp-f${cls || ''}"><legend>${esc(t('dsp.' + k))}</legend>${CHOICES[k].map(v => radio(k, v, say)).join('')}</fieldset>`;
    return `<form class="dsp" onsubmit="return false">` + (m.top || '')
      + group('view', ' is-list', true)
      + `<fieldset class="dsp-f is-cols"${now.view === 'values' ? ' disabled' : ''}><legend>${esc(t('dsp.cols'))}</legend>`
      + COLUMNS.map(c => `<label class="dsp-o"><input type="checkbox" data-dsp="cols" value="${c}"${now.cols.includes(c) ? ' checked' : ''}><span>${esc(t('dsp.col.' + c))}</span></label>`).join('') + `</fieldset>`
      + group('text') + group('strata') + group('rail', ' dsp-wide') + group('detail', ' dsp-wide')
      + `<div class="dsp-foot"><button type="button" class="btn btn-sm" data-dsp-reset>${esc(t('dsp.reset'))}</button>${m.foot || ''}</div></form>`;
  }
  // The controls of a form, set to what is in force: another form, or the
  // reset, may have changed it.
  function _sync(root) {
    root.querySelectorAll('[data-dsp]').forEach(i => { i.checked = i.dataset.dsp === 'cols' ? now.cols.includes(i.value) : now[i.dataset.dsp] === i.value; });
    const cols = root.querySelector('.is-cols');
    if (cols) cols.disabled = now.view === 'values';
  }
  const bound = new WeakSet();
  function bind(root) {
    if (!root || bound.has(root)) return;
    bound.add(root);
    root.addEventListener('change', (ev) => {
      const i = ev.target, k = i && i.dataset && i.dataset.dsp;
      if (!k) return;
      set(k === 'cols' ? { cols: now.cols.filter(c => c !== i.value).concat(i.checked ? i.value : []) } : { [k]: i.value });
    });
    root.addEventListener('click', (ev) => { if (ev.target.closest && ev.target.closest('[data-dsp-reset]')) reset(); });
    heard.push(() => _sync(root));
  }

  _apply();
  if (typeof window !== 'undefined' && window.addEventListener) window.addEventListener('storage', (ev) => {
    if (ev.key !== KEY) return;
    now = _stored(); _apply(); heard.forEach(fn => fn(get()));
  });
  return { get, set, reset, form, bind, onChange: (fn) => { heard.push(fn); }, KEY, CHOICES, COLUMNS };
})();
if (typeof module !== 'undefined') module.exports = Display;
