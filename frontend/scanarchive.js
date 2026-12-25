'use strict';
/* ===== A SCAN IN ONE FILE =====
   Saving a scan as a WayTrace archive, and opening one (docs/ARCHIVE_FORMAT.md,
   services/scan_archive.py on the server, which writes and checks the scan).

   The case file is the business of the browser alone. When the reader asks for
   it, their states, notes and decisions about cards are added here, behind the scan the server wrote,
   as a second gzip member; and they are taken off here before a file is sent
   to be opened, whatever the reader chose. The server never has them.

     ScanArchive.join(bytes, data)   the file with a case file added
     ScanArchive.split(bytes)        { scan, data, lost }: the two apart; lost
                                     when there is one that cannot be read

   Loaded before app.js, whose helpers (t, esc, nfmt, _r2…) are read once a page
   is shown. */
const ScanArchive = (() => {
  // A gzip header that carries a name of its own ("extra field", RFC 1952):
  // the same bytes as CASE_HEAD in services/scan_archive.py.
  const HEAD = Uint8Array.from([0x1f, 0x8b, 8, 4, 0, 0, 0, 0, 0, 0xff, 17, 0, 0x57, 0x54, 13, 0,
    ...[...'waytrace-case'].map(c => c.charCodeAt(0))]);
  const CASE_MAX = 40 * 1024 * 1024;         // 5000 notes of 2000 characters, whatever the script

  let table = null;
  function crc32(bytes) {
    if (!table) table = Uint32Array.from({ length: 256 }, (_, n) => { for (let k = 0; k < 8; k++) n = n & 1 ? 0xedb88320 ^ (n >>> 1) : n >>> 1; return n; });
    let c = 0xffffffff;
    for (let i = 0; i < bytes.length; i++) c = table[(c ^ bytes[i]) & 255] ^ (c >>> 8);
    return (c ^ 0xffffffff) >>> 0;
  }
  function concat(parts) {
    const out = new Uint8Array(parts.reduce((n, p) => n + p.length, 0));
    let at = 0;
    for (const p of parts) { out.set(p, at); at += p.length; }
    return out;
  }
  const le = (n, size) => Uint8Array.from({ length: size }, (_, i) => (n >>> (8 * i)) & 255);

  // Written as it is, not compressed ("stored" blocks): notes are short, and
  // a browser opened over plain http may lack CompressionStream.
  function join(scan, data) {
    const text = new TextEncoder().encode(JSON.stringify({ record: 'case', data }) + '\n'), parts = [scan, HEAD];
    for (let at = 0; at < text.length || at === 0; at += 65535) {
      const some = text.subarray(at, at + 65535);
      parts.push(Uint8Array.of(at + 65535 >= text.length ? 1 : 0), le(some.length, 2), le(~some.length & 0xffff, 2), some);
    }
    parts.push(le(crc32(text), 4), le(text.length, 4));
    return concat(parts);
  }
  function headAt(bytes) {
    for (let at = bytes.length - HEAD.length; at >= 0; at--) {
      at = bytes.lastIndexOf(HEAD[0], at);
      if (at < 0) return -1;
      if (HEAD.every((b, i) => bytes[at + i] === b)) return at;
    }
    return -1;
  }
  // The text of a case file as join() wrote it, null for anything else.
  function textOf(bytes) {
    const parts = [], v = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
    let at = 0, last = false;
    while (!last) {
      if (at + 5 > bytes.length || bytes[at] > 1) return null;
      last = bytes[at] === 1;
      const n = v.getUint16(at + 1, true);
      if ((n ^ 0xffff) !== v.getUint16(at + 3, true) || at + 5 + n > bytes.length) return null;
      parts.push(bytes.subarray(at + 5, at + 5 + n));
      at += 5 + n;
    }
    const text = concat(parts);
    return at + 8 === bytes.length && v.getUint32(at, true) === crc32(text) && v.getUint32(at + 4, true) === text.length ? text : null;
  }
  function split(bytes) {
    const at = headAt(bytes);
    if (at <= 0) return { scan: bytes, data: null, lost: false };
    let data = null;
    try {
      const text = bytes.length - at <= CASE_MAX ? textOf(bytes.subarray(at + HEAD.length)) : null;
      const o = text && JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(text));
      if (o && o.record === 'case' && CaseFile.count(o.data)) data = o.data;
    } catch (_) {}
    return { scan: bytes.subarray(0, at), data, lost: !data };
  }

  /* ---- The panel ----
     One at the side, like that of the exports, for both. */
  const el = (id) => document.getElementById(id);
  let busy = false, chosen = null, turn = 0;
  function open(title, body, button) {
    const from = document.activeElement, panel = el('archive-drawer');
    // From a menu, the way back is its button: the item goes with the menu.
    const menu = from && from.closest && from.closest('.wt-menu');
    _lastFocusBeforeDrawer = (menu && menu.querySelector('summary')) || from;
    if (menu) menu.open = false;
    turn += 1; busy = false; chosen = null;
    el('arc-title').textContent = title;
    el('arc-body').innerHTML = body + `<div id="arc-say" class="arc-say" role="status" aria-live="polite"></div>`;
    el('arc-go').textContent = button;
    el('arc-go').disabled = false;
    panel.classList.add('open');
    panel.setAttribute('aria-hidden', 'false');
    panel.inert = false;
    _trapFocus(panel);
    setTimeout(() => { const first = panel.querySelector('.exp-body input, #arc-go'); if (first) first.focus(); }, 50);
  }
  const isOpen = () => !!el('archive-drawer') && el('archive-drawer').classList.contains('open');
  function close() {
    const panel = el('archive-drawer');
    if (!isOpen()) return;
    turn += 1; busy = false; chosen = null;
    panel.classList.remove('open');
    panel.setAttribute('aria-hidden', 'true');
    panel.inert = true;
    _releaseFocusTrap(panel);
    restoreFocus();
  }
  const say = (html, error) => { const s = el('arc-say'); if (s) { s.innerHTML = html; s.classList.toggle('is-error', !!error); } };
  const p = (key) => `<p>${esc(t(key))}</p>`;
  const tick = (label, note) => `<label class="exp-opt"><input type="checkbox" id="arc-case"><span>${esc(label)}<small>${esc(t(note))}</small></span></label>`;

  /* ---- Saving ---- */
  let what = null;                            // what the button of the panel does
  function save() {
    const job = _r2.job;
    if (!job || !job.url_id || IS_EXPORT) return;
    const mine = _r2.case && !_r2.case.readOnly ? _r2.case.whole() : 0;
    open(t('arc.save_h'), p('arc.save_p') + p('arc.save_clear') + (mine ? tick(t('arc.case').replace('{n}', nfmt(mine)), 'arc.case_d') : ''), t('Download'));
    what = async (here) => {
      const box = el('arc-case'), data = box && box.checked ? _r2.case.data() : null;
      const r = await fetch(`${API}/api/s/${encodeURIComponent(job.url_id)}/export.waytrace`);
      if (!r.ok) throw r;
      const name = /filename="([\w.-]+)"/.exec(r.headers.get('Content-Disposition') || ''), checksum = r.headers.get('X-WayTrace-Checksum') || '';
      let bytes = new Uint8Array(await r.arrayBuffer());
      if (!here()) return;
      if (data) bytes = join(bytes, data);
      const url = URL.createObjectURL(new Blob([bytes], { type: 'application/gzip' })), a = document.createElement('a');
      a.href = url;
      a.download = name ? name[1] : 'scan.waytrace';
      document.body.appendChild(a); a.click(); document.body.removeChild(a);
      setTimeout(() => URL.revokeObjectURL(url), 10000);
      say(`<p>${esc(t(data ? 'arc.saved_case' : 'arc.saved'))}</p><p>${esc(t('arc.sum'))}</p><code class="arc-sum">${esc(checksum)}</code>`);
    };
  }

  /* ---- Opening ---- */
  function load() {
    open(t('arc.open_h'), p('arc.open_p') + p('arc.open_trust')
      + `<label class="arc-file"><span>${esc(t('arc.file'))}</span><input type="file" id="arc-file" accept=".waytrace,application/gzip" onchange="ScanArchive.pick(this.files[0])"></label><div id="arc-with"></div>`, t('arc.open'));
    el('arc-go').disabled = true;
    what = async (here) => {
      const { scan, data } = chosen, take = !!(data && el('arc-case') && el('arc-case').checked);
      say(`<p>${esc(t('arc.checking'))}</p>`);
      const r = await fetch(`${API}/api/import`, { method: 'POST', headers: { 'Content-Type': 'application/gzip' }, body: new Blob([scan]) });
      if (!r.ok) throw r;
      const d = await r.json();
      if (take) {
        const n = CaseFile.open(d.domain, localStorage).merge(data);
        showToast(n === false ? t('cf.refused') : _plural(t('arc.case_added').replace('{n}', nfmt(n))));
      }
      if (!here()) return;
      close();
      location.hash = '#/s/' + encodeURIComponent(d.url_id);
    };
  }
  async function pick(file) {
    const mine = ++turn, most = (_lastSvc && _lastSvc.scan_import_max_bytes) || 50 * 1024 * 1024;
    chosen = null;
    el('arc-go').disabled = true;
    el('arc-with').innerHTML = '';
    say('');
    if (!file) return;
    if (file.size > most + CASE_MAX) { say(`<p>${esc(t('api.too_large'))}</p>`, true); return; }
    let read = null;
    try { read = split(new Uint8Array(await file.arrayBuffer())); } catch (_) {}
    if (mine !== turn || !isOpen()) return;
    if (!read) { say(`<p>${esc(t('arc.unread'))}</p>`, true); return; }
    if (read.scan.length > most) { say(`<p>${esc(t('api.too_large'))}</p>`, true); return; }
    chosen = read;
    if (read.data) el('arc-with').innerHTML = tick(t('arc.take').replace('{n}', nfmt(CaseFile.count(read.data))), 'arc.take_d');
    else if (read.lost) el('arc-with').innerHTML = p('arc.lost');
    el('arc-go').disabled = false;
  }

  async function go() {
    if (busy || !what) return;
    const mine = turn, here = () => mine === turn && isOpen(), b = el('arc-go');
    busy = true;
    b.disabled = true;
    try { await what(here); } catch (e) {
      let detail = null;
      if (e && typeof e.json === 'function') {
        try { detail = (await e.json()).detail; } catch (_) {}
        if (e.status === 413) detail = { error: 'too_large' };
      }
      if (here()) {
        const at = detail && detail.where;
        say(`<p>${esc(detail ? _apiErrorText(detail) : t('arc.failed'))}</p>` + (at ? `<p>${esc(t('arc.at').replace('{w}', () => at))}</p>` : ''), true);
      }
    }
    if (here()) { busy = false; b.disabled = false; b.focus(); }
  }

  /* ---- What the report says of it ----
     The checksum is with the details of the scan, where there are any. */
  const sum = (m) => (m && m.imported && m.imported.sha256 ? String(m.imported.sha256) : '');
  function note(m, whole) {
    const i = m && m.imported;
    if (!i || typeof i !== 'object') return '';
    const more = [];
    if (i.again) more.push(t('arc.n.again'));
    if (i.left_out > 0) more.push(_plural(t('arc.n.left').replace('{n}', nfmt(i.left_out))));
    const off = Object.keys(i.not_kept || {});
    if (off.length) more.push(t('arc.n.off').replace('{c}', () => off.map(catLabel).join(', ')));
    return `<div class="rm-explain arc-note">${esc([t('arc.n.from').replace('{d}', _r2Day(i.at)).replace('{e}', _r2Day(i.exported_at)).replace('{v}', () => String(i.written_by || '')), ...more].join(' '))}`
      + (whole && sum(m) ? ` <span class="arc-sumline">${esc(t('arc.n.sum'))} <code class="arc-sum">${esc(sum(m))}</code></span>` : '') + `</div>`;
  }

  if (typeof document !== 'undefined' && document.addEventListener) document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && isOpen()) close(); });
  return { join, split, crc32, save, load, pick, go, close, note, sum };
})();
if (typeof module !== 'undefined') module.exports = ScanArchive;
