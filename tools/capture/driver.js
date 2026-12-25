/* In-page driver of the capture tool.

   Served by tools/capture/offline.py, and only by it: the capture server adds
   one <script> tag for this file at the top of <head> when the address of the
   page carries a "capture-" parameter. Nothing in frontend/ knows about it.

   A headless Firefox started with --screenshot runs no script of ours and
   takes its picture the moment the page fires "load". So everything a capture
   needs has to happen inside the page, before that event:

     capture-theme=dark|light   stored where the boot script reads the theme
     capture-lang=en|fr         stored where the application reads the language
     capture-set=key:value      any other localStorage entry (repeatable)
     capture-do=step            something a person would do (repeatable, in order)
     capture-hold=id            keep "load" back until the page is ready

   Steps:  click:SELECTOR   fill:SELECTOR=TEXT   press:KEY   press:SELECTOR=KEY
           focus:SELECTOR   wait:SELECTOR        scroll:SELECTOR  scroll:SELECTOR@OFFSET
           scroll:PIXELS    expect:SELECTOR      reject:SELECTOR

   "load" is held by an image the server does not answer until this script
   reports the page ready (or the server gives up waiting). Ready means: the
   steps are done, no request is in flight, nothing has changed in the page
   for a short while, images and fonts have arrived. */
(function () {
  'use strict';
  var query = new URLSearchParams(location.search);
  var cfg = {
    theme: query.get('capture-theme'),
    lang: query.get('capture-lang'),
    sets: query.getAll('capture-set'),
    steps: query.getAll('capture-do'),
    hold: query.get('capture-hold')
  };
  window.__captureDriver = true;

  // 1. Before the boot script of the page: it reads the theme synchronously.
  try {
    if (cfg.theme === 'light' || cfg.theme === 'dark') localStorage.setItem('wt_theme', cfg.theme);
    if (cfg.lang) localStorage.setItem('wt_lang', cfg.lang);
    cfg.sets.forEach(function (pair) {
      var cut = pair.indexOf(':');
      if (cut > 0) localStorage.setItem(pair.slice(0, cut), pair.slice(cut + 1));
    });
  } catch (_) {}

  // 2. A plain address again, so the application, and any link it prints,
  //    never sees the parameters above.
  try {
    var kept = [];
    query.forEach(function (value, key) {
      if (key.indexOf('capture-') !== 0) kept.push(encodeURIComponent(key) + '=' + encodeURIComponent(value));
    });
    history.replaceState(null, '', location.pathname + (kept.length ? '?' + kept.join('&') : '') + location.hash);
  } catch (_) {}

  if (!cfg.hold) return;   // theme and language only: someone browsing by hand

  // 3. The resource that keeps "load" back. Kept on window so it is not
  //    collected before it answers.
  var holdImage = new Image();
  holdImage.src = '/__capture__/hold?id=' + encodeURIComponent(cfg.hold);
  window.__captureHold = holdImage;

  // 4. A picture is one instant. Transitions and animations are cut short so
  //    that instant is the settled state and not a frame on the way to it.
  //    The window's own scrollbar goes too: it fades out after a scroll, and
  //    how far it has faded when the picture is taken differs from run to run.
  var still = document.createElement('style');
  still.textContent = '*, *::before, *::after { transition: none !important; '
    + 'animation-delay: 0s !important; animation-duration: 0s !important; '
    + 'animation-iteration-count: 1 !important; scroll-behavior: auto !important; '
    + 'caret-color: transparent !important; } '
    + 'html { scrollbar-width: none !important; }';
  (document.head || document.documentElement).appendChild(still);

  // 5. What "the page is still working" means: a request in flight, or a
  //    change in the document, in the last QUIET milliseconds.
  var QUIET = 300, STEP_BUDGET = 12000;
  var inflight = 0, lastActivity = performance.now();
  var errors = [], log = [];
  function touch() { lastActivity = performance.now(); }

  var nativeFetch = window.fetch;
  if (nativeFetch) {
    window.fetch = function () {
      inflight++; touch();
      var done = function () { inflight--; touch(); };
      var p = nativeFetch.apply(this, arguments);
      p.then(done, done);
      return p;
    };
  }
  var nativeSend = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.send = function () {
    inflight++; touch();
    this.addEventListener('loadend', function () { inflight--; touch(); });
    return nativeSend.apply(this, arguments);
  };
  new MutationObserver(touch).observe(document, {
    subtree: true, childList: true, attributes: true, characterData: true
  });
  window.addEventListener('error', function (e) {
    if (e && e.message) errors.push(String(e.message).slice(0, 300) + (e.filename ? ' @ ' + e.filename.replace(location.origin, '') + ':' + e.lineno : ''));
  });
  window.addEventListener('unhandledrejection', function (e) {
    errors.push('unhandled rejection: ' + String(e && e.reason && (e.reason.message || e.reason)).slice(0, 300));
  });

  function sleep(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }
  function frame() { return new Promise(function (r) { requestAnimationFrame(function () { r(); }); }); }

  function imagesPending() {
    for (var i = 0; i < document.images.length; i++) {
      var img = document.images[i];
      if (img === holdImage || img.complete) continue;
      // An image the browser has not started (lazy, off screen) never
      // completes on its own; see eagerImages().
      if (img.loading === 'lazy') continue;
      return true;
    }
    return false;
  }
  function busy() {
    return inflight > 0 || imagesPending()
      || (document.fonts && document.fonts.status === 'loading')
      || document.readyState === 'loading'
      || performance.now() - lastActivity < QUIET;
  }
  async function settle(budget) {
    var t0 = performance.now();
    while (busy()) {
      if (performance.now() - t0 > budget) return false;
      await sleep(40);
    }
    return true;
  }

  function visible(el) {
    if (!el || !el.isConnected) return false;
    var box = el.getBoundingClientRect();
    if (!box.width && !box.height) return false;
    var style = getComputedStyle(el);
    return style.visibility !== 'hidden' && style.display !== 'none';
  }
  async function find(selector, budget) {
    var t0 = performance.now();
    for (;;) {
      var list = document.querySelectorAll(selector);
      for (var i = 0; i < list.length; i++) if (visible(list[i])) return list[i];
      if (performance.now() - t0 > budget) return null;
      await sleep(40);
    }
  }
  function setValue(el, text) {
    // Through the native setter, so a framework that wraps the property still
    // sees the change, then the events a keyboard would have produced.
    var proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype
      : el instanceof HTMLSelectElement ? HTMLSelectElement.prototype : HTMLInputElement.prototype;
    var desc = Object.getOwnPropertyDescriptor(proto, 'value');
    if (desc && desc.set) desc.set.call(el, text); else el.value = text;
    el.dispatchEvent(new Event('input', { bubbles: true }));
    el.dispatchEvent(new Event('change', { bubbles: true }));
  }
  function press(el, key) {
    var init = { key: key, code: key.length === 1 ? 'Key' + key.toUpperCase() : key, bubbles: true, cancelable: true };
    var down = new KeyboardEvent('keydown', init);
    var goOn = el.dispatchEvent(down);
    if (goOn) el.dispatchEvent(new KeyboardEvent('keypress', init));
    el.dispatchEvent(new KeyboardEvent('keyup', init));
    // A synthetic Enter does not submit a form or click a button by itself.
    if (goOn && key === 'Enter' && el.form && typeof el.form.requestSubmit === 'function') el.form.requestSubmit();
  }

  var pendingScroll = null, verdicts = [];
  async function run(step) {
    var cut = step.indexOf(':');
    var verb = cut < 0 ? step : step.slice(0, cut), arg = cut < 0 ? '' : step.slice(cut + 1);
    if (verb === 'scroll') { pendingScroll = arg; return 'ok'; }   // applied last, on the final layout
    if (verb === 'expect' || verb === 'reject') { verdicts.push([verb, arg]); return 'ok'; }
    if (verb === 'press' && arg.indexOf('=') < 0) {
      press(document.activeElement && document.activeElement !== document.body ? document.activeElement : document.body, arg);
      return 'ok';
    }
    var selector = arg, value = '';
    if (verb === 'archive') {
      // A file chosen in a field: the latest finished scan as the page saves
      // it, with a case file of two findings; "=cut" for one cut short.
      var how = arg.split('=')[1], field = await find(arg.split('=')[0], STEP_BUDGET);
      if (!field) return 'not found: ' + arg;
      var scans = (await (await fetch('/api/local-scans')).json()).scans;
      var id = scans.filter(function (s) { return s.status === 'completed' && s.pages > 100; })[0].url_id;
      var bytes = new Uint8Array(await (await fetch('/api/s/' + id + '/export.waytrace')).arrayBuffer());
      bytes = how === 'cut' ? bytes.subarray(0, 5000) : ScanArchive.join(bytes, { v: 1, e: { a1: { s: 'kept', n: 'Same account as the 2012 dump.' }, b2: { s: 'check' } } });
      var chosen = new DataTransfer();
      chosen.items.add(new File([bytes], 'waytrace-acme-industries.example.waytrace', { type: 'application/gzip' }));
      field.files = chosen.files;
      field.dispatchEvent(new Event('change', { bubbles: true }));
      return 'ok';
    }
    if (verb === 'fill' || verb === 'press') {
      var eq = arg.lastIndexOf('=');
      selector = arg.slice(0, eq); value = arg.slice(eq + 1);
    }
    var el = await find(selector, STEP_BUDGET);
    if (!el) return 'not found: ' + selector;
    if (verb === 'wait') return 'ok';
    if (verb === 'click') { el.scrollIntoView({ block: 'center' }); el.click(); return 'ok'; }
    if (verb === 'focus') { el.focus(); return 'ok'; }
    if (verb === 'fill') { el.focus(); setValue(el, value); return 'ok'; }
    if (verb === 'press') { el.focus(); press(el, value); return 'ok'; }
    return 'unknown step: ' + verb;
  }

  async function eagerImages() {
    // A lazy image below the fold is not requested until someone scrolls to
    // it; a picture of the whole page would show its placeholder.
    var changed = false;
    for (var i = 0; i < document.images.length; i++) {
      if (document.images[i].loading === 'lazy') { document.images[i].loading = 'eager'; changed = true; }
    }
    if (changed) { touch(); await settle(6000); }
  }

  async function applyScroll(spec) {
    if (!spec) { window.scrollTo(0, 0); return 'ok'; }
    if (/^\d+$/.test(spec)) { window.scrollTo(0, parseInt(spec, 10)); return 'ok'; }
    var at = spec.lastIndexOf('@'), offset = 0, selector = spec;
    if (at > 0 && /^\d+$/.test(spec.slice(at + 1))) { offset = parseInt(spec.slice(at + 1), 10); selector = spec.slice(0, at); }
    var el = await find(selector, STEP_BUDGET);
    if (!el) return 'not found: ' + selector;
    var top = el.getBoundingClientRect().top + window.scrollY - offset;
    window.scrollTo(0, Math.max(0, top));
    return 'ok';
  }

  function external() {
    // Addresses the page asked for outside this server. There should be none.
    var out = [];
    try {
      performance.getEntriesByType('resource').forEach(function (entry) {
        if (entry.name.indexOf(location.origin + '/') !== 0 && !/^(data|blob|about):/.test(entry.name)
            && out.indexOf(entry.name) < 0) out.push(entry.name.slice(0, 200));
      });
    } catch (_) {}
    return out;
  }

  async function main() {
    var problems = [];
    if (document.readyState === 'loading') {
      await new Promise(function (r) { document.addEventListener('DOMContentLoaded', r, { once: true }); });
    }
    if (!(await settle(STEP_BUDGET))) problems.push('the page never went quiet after loading');
    for (var i = 0; i < cfg.steps.length; i++) {
      var result;
      try { result = await run(cfg.steps[i]); } catch (e) { result = 'threw: ' + (e && e.message); }
      log.push(cfg.steps[i] + ' -> ' + result);
      if (result !== 'ok') problems.push(cfg.steps[i] + ': ' + result);
      touch();
      if (!(await settle(STEP_BUDGET))) problems.push('the page never went quiet after ' + cfg.steps[i]);
    }
    await eagerImages();
    if (document.fonts && document.fonts.ready) { try { await document.fonts.ready; } catch (_) {} }
    var scrolled = await applyScroll(pendingScroll);
    if (scrolled !== 'ok') problems.push('scroll: ' + scrolled);
    await frame(); await frame();
    await settle(4000);
    for (var v = 0; v < verdicts.length; v++) {
      var found = await find(verdicts[v][1], verdicts[v][0] === 'expect' ? 3000 : 0);
      if (verdicts[v][0] === 'expect' && !found) problems.push('expected on screen, not found: ' + verdicts[v][1]);
      if (verdicts[v][0] === 'reject' && found) problems.push('should not be on screen: ' + verdicts[v][1]);
    }
    await frame();
    return problems;
  }

  function release(problems) {
    var root = document.documentElement;
    var body = JSON.stringify({
      id: cfg.hold, problems: problems, errors: errors.slice(0, 10), steps: log,
      route: location.hash, title: document.title,
      width: window.innerWidth, height: window.innerHeight,
      pageHeight: Math.max(root.scrollHeight, document.body ? document.body.scrollHeight : 0),
      pageWidth: root.scrollWidth, scrollY: Math.round(window.scrollY),
      theme: root.getAttribute('data-theme') || 'dark', lang: root.lang, external: external()
    });
    return nativeFetch.call(window, '/__capture__/release', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: body, keepalive: true
    }).catch(function () {});
  }

  main().then(release, function (e) { return release(['driver failed: ' + (e && e.message)]); });
})();
