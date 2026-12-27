'use strict';
/* The whole of frontend/app.js, run under Node on a fake page: enough of a
   DOM for the renderers to run, and a record of every piece of HTML they
   write (innerHTML, outerHTML, insertAdjacentHTML). Used by the tests that
   need the page's own code rather than a reading of it. Nothing here
   reaches the network: fetch is a function the test gives, or one that
   fails.

   const page = require('./fake_page.js').load(appPath, { lang, preload, fetch, drawn });
   page.run('renderV2InLegacyView(__job)');   page.text('res-meta');   page.done({ ... })

   querySelector finds every element, whether or not it was ever written. With
   `drawn`, an element looked up by its class alone is found only once some
   HTML written on the page has that class: a renderer that builds its block
   when it is missing then builds it, and the test reads what it wrote. */
const fs = require('fs');
const path = require('path');
const vm = require('vm');

function load(appPath, opts = {}) {
  const sinks = [];
  const record = (el, kind, html) => sinks.push({ id: el.id, kind, html: String(html) });
  class ClassList {
    constructor() { this.s = new Set(); }
    add(...c) { c.forEach(x => this.s.add(x)); }
    remove(...c) { c.forEach(x => this.s.delete(x)); }
    toggle(c, f) { const on = f === undefined ? !this.s.has(c) : !!f; if (on) this.s.add(c); else this.s.delete(c); return on; }
    contains(c) { return this.s.has(c); }
  }
  class El {
    constructor(tag, id) {
      this.tagName = (tag || 'div').toUpperCase(); this.id = id || ''; this._html = ''; this._text = null;
      this.attrs = {}; this.classList = new ClassList(); this.style = { setProperty() {}, removeProperty() {} };
      this.dataset = {}; this.hidden = false; this.value = ''; this.checked = false; this.disabled = false; this.tabIndex = -1;
    }
    set innerHTML(v) { this._html = String(v); this._text = null; record(this, 'innerHTML', v); }
    // As a browser serialises text: what esc() relies on.
    get innerHTML() { return this._text != null ? this._text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/\u00a0/g, '&nbsp;') : this._html; }
    set outerHTML(v) { record(this, 'outerHTML', v); }
    get outerHTML() { return this._html; }
    insertAdjacentHTML(pos, v) { record(this, 'insertAdjacentHTML', v); }
    set textContent(v) { this._text = String(v); this._html = ''; }
    get textContent() { return this._text != null ? this._text : this._html.replace(/<[^>]*>/g, ''); }
    setAttribute(k, v) { this.attrs[k] = String(v); } getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
    removeAttribute(k) { delete this.attrs[k]; } hasAttribute(k) { return k in this.attrs; }
    addEventListener() {} removeEventListener() {} dispatchEvent() {}
    appendChild(c) { return c; } removeChild() {} remove() {} append() {} prepend() {} insertBefore(c) { return c; } replaceWith() {}
    querySelector(sel) { return absent(sel) ? null : stable(this.id || this.tagName, sel); } querySelectorAll() { return []; }
    closest() { return null; } contains() { return false; } matches() { return false; }
    focus() {} blur() {} click() {} scrollIntoView() {} select() {}
    getBoundingClientRect() { return { top: 0, left: 0, width: 100, height: 20, right: 100, bottom: 20 }; } getClientRects() { return []; }
    get offsetHeight() { return 20; } get offsetWidth() { return 100; } get offsetParent() { return null; } get isConnected() { return true; }
    get firstElementChild() { return null; } get nextElementSibling() { return null; } get previousElementSibling() { return null; }
    get parentNode() { return null; } get parentElement() { return null; }
    showModal() {} close() {} animate() { return { finished: Promise.resolve(), cancel() {} }; }
  }
  const byId = new Map(), bySel = new Map();
  const absent = (sel) => !!opts.drawn && /^\.[\w-]+$/.test(sel)
    && !sinks.some(w => new RegExp(`class="(?:[^"]*\\s)?${sel.slice(1)}(?:\\s[^"]*)?"`).test(w.html));
  const stable = (root, sel) => { const k = root + '|' + sel; if (!bySel.has(k)) bySel.set(k, new El('div', 'qs:' + sel)); return bySel.get(k); };
  const document = {
    documentElement: new El('html', 'html'), body: new El('body', 'body'), head: new El('head', 'head'),
    getElementById(id) { if (!byId.has(id)) byId.set(id, new El('div', id)); return byId.get(id); },
    querySelector(sel) { return stable('doc', sel); }, querySelectorAll() { return []; },
    createElement(tag) { return new El(tag); }, createTextNode(t) { const e = new El('#text'); e.textContent = t; return e; },
    addEventListener() {}, removeEventListener() {}, hidden: false, title: '', activeElement: null,
    fonts: { ready: Promise.resolve() }, execCommand() { return true; },
    contains() { return true; },
  };
  const storage = () => { const m = new Map(); return { getItem: k => (m.has(k) ? m.get(k) : null), setItem: (k, v) => m.set(k, String(v)), removeItem: k => m.delete(k) }; };
  const fetched = [];
  const win = {
    document, localStorage: storage(), sessionStorage: storage(),
    navigator: { language: opts.lang || 'en-US', clipboard: { writeText: async () => {} }, userAgent: 'node' },
    location: { hash: opts.hash || '#/', pathname: '/', search: '', origin: 'http://localhost', href: 'http://localhost/' },
    history: { pushState() {}, replaceState() {} },
    matchMedia: () => ({ matches: false, addEventListener() {}, addListener() {} }),
    addEventListener() {}, removeEventListener() {}, getComputedStyle: () => ({ getPropertyValue: () => '' }),
    requestAnimationFrame: (f) => setTimeout(f, 0), cancelAnimationFrame() {},
    fetch: async (u, o) => { fetched.push(String(u)); return opts.fetch ? opts.fetch(u, o) : { ok: false, status: 599, json: async () => ({}) }; },
    setTimeout, clearTimeout, setInterval: () => 0, clearInterval() {}, console, URL, URLSearchParams,
    Blob: class {}, performance: { now: () => Date.now() },
    IntersectionObserver: class { observe() {} disconnect() {} }, ResizeObserver: class { observe() {} disconnect() {} },
    MutationObserver: class { observe() {} disconnect() {} },
    getSelection: () => '', scrollTo() {}, innerWidth: 1440, innerHeight: 900,
  };
  if (opts.preload) win.__WAYTRACE_PRELOAD__ = opts.preload;
  win.window = win; win.self = win; win.globalThis = win;
  const ctx = vm.createContext(win);
  // The scripts of index.html, in its order: app.js uses the ones before it.
  const index = path.join(path.dirname(appPath), 'index.html');
  const names = fs.existsSync(index) ? [...fs.readFileSync(index, 'utf8').matchAll(/<script src="\/([\w-]+\.js)"/g)].map(m => m[1]).filter(n => n !== 'app.js') : [];
  let src = names.map(n => fs.readFileSync(path.join(path.dirname(appPath), n), 'utf8')).join('\n;') + '\n;' + fs.readFileSync(appPath, 'utf8');
  // The module-level bindings a test needs to read.
  src += '\n;window.__T = { get r2() { return _r2; }, get urls() { return _urls; }, get state() { return report2State; }, setLang(l) { LANG = l; } };';
  vm.runInContext(src, ctx, { filename: 'app.js' });
  return {
    win, sinks, fetched,
    // The answer of a test, then the end: a page left alone keeps polling,
    // and console.log before process.exit loses what a pipe has not taken.
    done: (obj) => process.stdout.write(JSON.stringify(obj) + '\n', () => process.exit(0)),
    run: (code) => vm.runInContext(code, ctx),
    el: (id) => document.getElementById(id),
    text: (id) => document.getElementById(id).textContent.replace(/\s+/g, ' ').trim(),
  };
}
module.exports = { load };
