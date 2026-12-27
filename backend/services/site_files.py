"""The scripts, the robots.txt, the sitemaps, the security.txt and the ads.txt
of a site, read in place of some of its pages (``ScanConfig.site_files``, off
unless asked for).

A scan reads HTML. The archive also keeps the JavaScript a site served, its
robots.txt and its sitemaps, where API routes, internal hosts and keys are
often written; its security.txt, which gives a security contact, a key and the
other addresses of the file; its ads.txt and app-ads.txt, which list the
advertising accounts allowed to sell its space and name its owner.

What it costs archive.org: nothing more
---------------------------------------
* The index answer already lists them. The query has carried no MIME filter
  since September 2026 (cdx.build_cdx_params) and the rows that are not pages
  were dropped on arrival: they are kept now, beside the pages
  (``rows_of``). No request is added to find them. An index kept in the cache
  from before that has none, and this module says so (``old_index``) rather
  than ask again; one kept from before a kind was listed has none of that
  kind, and this module says which (``unlisted``).
* A file takes the place of a page. ``choose`` is handed the captures an
  ordinary scan would ask for, all its rules applied, and gives back as many:
  one in SHARE at most are files, and as many pages leave. The pages kept are
  some of those an ordinary scan reads, never others, so nothing that follows
  from them (another capture of a content that failed, the icons) can add up
  to more. The files then go through the same download as the pages, its rate,
  its pauses and its refusals, each worth one request: no retry and no
  redirect (``once``, scraper.scrape_snapshots). And a page this server has
  on its disk (page_cache.py) never leaves for one, since it costs nothing.

What is read
------------
One capture of each content, whatever the addresses that served it. Not the
known libraries, nor what is named or filed as somebody else's code: they say
nothing of the site. Of what is left, the names that promise most come first
(security.txt and ads.txt, a configuration, robots.txt, the main bundle), and
the versions of a file in the order that shows most of its life: the last, the
first, then the middle of what is left.
"""
from __future__ import annotations

import asyncio
import heapq
import re
from collections import Counter
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from services.filters import _normalize_path, _score_path, in_scope, is_usable_capture
from services.same_content import page_of
from services.url_inventory import address_of

SCRIPT, ROBOTS, SITEMAP, SECURITY, ADS = KINDS = ("script", "robots", "sitemap", "security", "ads")
# The version of the rows rows_of keeps, written on each, and the one each
# kind is listed from: an index written before has none of that kind, whatever
# the site had. A new kind takes the next version.
LISTING = 2
_LISTED_FROM = {SECURITY: 2, ADS: 2}
# Read at the address their standards give them (RFC 9116, IAB ads.txt).
_DISCLOSURES = {"/.well-known/security.txt": SECURITY, "/security.txt": SECURITY,
                "/ads.txt": ADS, "/app-ads.txt": ADS}

# One request in this many, at most, goes to a file.
SHARE = 5
# A longer address is not that of a file, and its name is read by patterns.
_LONGEST_URL = 500
# Files named in the answer of the scope page.
LISTED = 200

_SCRIPT_MIMES = frozenset({
    "application/javascript", "text/javascript", "application/x-javascript", "application/ecmascript",
    "text/ecmascript", "text/x-javascript", "text/x-js", "application/x-js",
})
_PLAIN_MIMES = frozenset({"text/plain", "application/octet-stream", "unk", ""})
_XML_MIMES = frozenset({"application/xml", "text/xml", "text/plain", "application/rss+xml", "unk", ""})
_SITEMAP_RE = re.compile(r"(?:^|[-_])sitemap[^/]*\.xml$|^sitemap[^/]*\.txt$")


def _path(url: str) -> str:
    try:
        return urlsplit(url).path.lower()
    except ValueError:
        return ""


def _host(url: str) -> str:
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""
    return host.removeprefix("www.")


def kind_of(url: str, mimetype: str | None) -> str | None:
    """Which kind of file this capture is, None for anything else. A page
    (text/html) never is one: the answer of a site to an address it does not
    have is a page, whatever the address."""
    mime = (mimetype or "").split(";", 1)[0].strip().lower()
    path = _path(url)
    if path == "/robots.txt":
        return ROBOTS if mime in _PLAIN_MIMES else None
    if path in _DISCLOSURES:
        return _DISCLOSURES[path] if mime in _PLAIN_MIMES else None
    name = path.rsplit("/", 1)[-1]
    if _SITEMAP_RE.search(name):
        return SITEMAP if mime in _XML_MIMES else None
    if mime in _SCRIPT_MIMES or (mime in _PLAIN_MIMES and name.endswith((".js", ".mjs"))):
        return SCRIPT
    return None


def rows_of(rows: list[dict]) -> list[dict]:
    """The rows of the capture index that are such a file, answered 200, each
    with the version of this list (``unlisted``)."""
    return [{"timestamp": r["timestamp"], "url": r["url"], "digest": r.get("digest"),
             "mimetype": r.get("mimetype"), "v": LISTING}
            for r in rows
            if r.get("mimetype") != "text/html" and str(r.get("status")) == "200"
            and kind_of(r["url"], r.get("mimetype"))]


def unlisted(index: dict) -> list[str]:
    """The kinds of file an index was written too early to list. One without
    any file says nothing of its age: it lists all of them."""
    files = index.get("files") or ()
    version = (files[0].get("v") or 1) if files else LISTING
    return [k for k in KINDS if _LISTED_FROM.get(k, 1) > version]


# ---------------------------------------------------------------------------
# What is not the site's
# ---------------------------------------------------------------------------

# Names of published libraries, as their files are called. Whole names: what
# may follow is a version, "min", "slim"... (_SUFFIX_RE), so jquery.min.js and
# jquery-3.6.0.slim.min.js are jQuery and jquery-setup.js is not.
_LIBRARIES = frozenset("""
jquery jquery-ui jqueryui jquery-migrate jquery-core jquery.ui jquery.cookie jquery.validate jquery.form
jquery.easing jquery.fancybox jquery.lazyload jquery.colorbox jquery.cycle jquery.cycle.all jquery.cycle2
jquery.bxslider jquery.flexslider jquery.magnific-popup jquery.mousewheel jquery.waypoints jquery.sticky
jquery.nivo.slider jquery.prettyphoto jquery.tools jquery.placeholder jquery.scrollto jquery.isotope
jquery.touchswipe jquery.ui.touch-punch jquery.hoverintent jquery.blockui jquery.inputmask jquery.mask
jquery.countdown jquery.datatables jquery.unobtrusive-ajax jquery.validate.unobtrusive jquery.smartmenus
bootstrap bootstrap.bundle bootstrap-datepicker bootstrap-select bootstrap-table popper tether
react react-dom react.production react-dom.production react-jsx-runtime preact vue vue.runtime vue-router
vuex pinia angular angular-animate angular-aria angular-cookies angular-messages angular-resource
angular-route angular-sanitize angular-touch angular-ui-router zone ember backbone underscore lodash
lodash.core knockout mootools mootools-core mootools-more prototype scriptaculous dojo ext-all ext-base
extjs yui yui-min yahoo-dom-event svelte alpine alpinejs htmx stimulus turbo turbolinks rails-ujs
modernizr html5shiv html5shiv-printshiv html5 respond selectivizr css3-mediaqueries ie10-viewport-bug-workaround
json2 json3 es5-shim es6-shim es6-promise core-js polyfill polyfills babel-polyfill regenerator-runtime
fetch whatwg-fetch promise-polyfill picturefill lazysizes requirejs require require.config-min system systemjs
moment moment-with-locales moment-timezone dayjs luxon date-fns axios superagent q bluebird rxjs immutable
redux d3 d3.v3 d3.v4 d3.v5 chart charts chart.bundle highcharts highstock highcharts-more raphael morris flot
jquery.flot echarts plotly three p5 pixi gsap tweenmax tweenlite timelinemax timelinelite scrollmagic
scrolltrigger scrollreveal aos wow anime velocity velocity.ui lottie lottie-web particles skrollr parallax
swiper swiper-bundle slick owl.carousel flexslider flickity splide glide masonry masonry.pkgd isotope
isotope.pkgd imagesloaded imagesloaded.pkgd packery lightbox lightbox2 fancybox photoswipe photoswipe-ui-default
magnific-popup lightgallery select2 select2.full chosen chosen.jquery selectize sweetalert sweetalert2
toastr noty animsition fastclick hammer iscroll superfish sortable dragula dropzone plupload plupload.full
cropper fullcalendar flatpickr pikaday daterangepicker tinymce tiny_mce ckeditor codemirror ace quill
summernote trumbowyg froala_editor highlight highlight.pack prism shcore syntaxhighlighter mathjax katex
marked showdown handlebars handlebars.runtime mustache nunjucks ejs dust video video-js videojs plyr
mediaelement mediaelement-and-player jwplayer flowplayer soundmanager2 howler swfobject ac_runactivecontent
leaflet leaflet.markercluster mapbox-gl openlayers ol openlayers.light markerclusterer socket.io sockjs signalr
jquery.signalr stomp pusher clipboard cookieconsent js.cookie js-cookie cookie tarteaucitron intl-tel-input
intltelinput libphonenumber validate parsley cleave inputmask autosize waypoints headroom sticky-kit
stickyfill smoothscroll smooth-scroll jquery.smooth-scroll pace nprogress crypto-js aes md5 sha1 jsencrypt
pdf pdf.worker pdfobject jspdf html2canvas filesaver xlsx jszip less html5media instantclick quicklink
workbox-sw wp-embed wp-emoji-release wp-polyfill comment-reply hoverintent admin-bar gtag analytics ga
gtm fbevents addthis_widget owl jssor.slider cufon cufon-yui dd_belatedpng pngfix supersleight ufo
fontawesome fontawesome-all font-awesome
""".split())
_SUFFIX_RE = re.compile(
    r"(?:[.\-_](?:min|slim|umd|esm|cjs|amd|iife|global|prod|production|development|dev|pack|packed|pkgd|bundle|full"
    r"|custom|compressed|legacy|compat|latest|core|lite|all|web|browser|es[56]?|[a-f0-9]{8,64}"
    r"|v?\d{1,4}(?:[.\-_]\d{1,4}){0,3}(?:[.\-_]?(?:rc|beta|alpha|pre)[.\-]?\d{0,3})?))+$")
# Somebody else's code, wherever the site put it.
_VENDOR_PATH_RE = re.compile(
    r"/(?:wp-includes|wp-content/plugins|node_modules|bower_components|jspm_packages|vendors?|third[-_]?party"
    r"|cdn-cgi|sites/all/modules/contrib|modules/contrib|core/(?:misc|assets/vendor)|media/(?:jui|system|vendor)"
    r"|typo3|ckeditor|tiny_?mce|fckeditor)/")
_VENDOR_NAME_RE = re.compile(
    # runtime-config.js is the site's own: where a deployed application keeps
    # its addresses and its keys.
    r"^(?!(?:runtime|webpack|framework|libs?|plugins?)[.\-_](?:config|env|settings?|constants?)(?:[.\-_]|$))"
    r"(?:(?:chunk|npm|bundle)[.\-_~])?(?:vendors?|polyfills?|runtime|webpack-runtime|webpack|framework|third[-_]?party"
    r"|libs?|libraries|plugins?|common-?vendor|commons-vendor)(?:[.\-_~].*)?\.m?js$|^npm[.~]|^vendors?~")


def third_party(url: str) -> str | None:
    """``library`` or ``vendor`` when a script is, going by its address, not
    the site's own; None otherwise."""
    path = _path(url)
    name = path.rsplit("/", 1)[-1]
    if name.endswith((".js", ".mjs")):
        stem = name.rsplit(".", 1)[0]
        if stem in _LIBRARIES or _SUFFIX_RE.sub("", stem) in _LIBRARIES:
            return "library"
    if _VENDOR_PATH_RE.search(path) or _VENDOR_NAME_RE.search(name):
        return "vendor"
    return None


# ---------------------------------------------------------------------------
# Which of them say most
# ---------------------------------------------------------------------------

_PROMISING = (
    (6, re.compile(r"config|(?:^|[^a-z])env(?:[^a-z]|$)|settings?|constants?|credential|secret|param")),
    (5, re.compile(r"(?:^|[^a-z])api|endpoint|services?[.\-]|client|auth|admin|login|account|dashboard|intranet|internal|staging")),
    (4, re.compile(r"^_?(?:main|app|application|bundle|index|global|site|scripts?|custom|init|start|common|functions?)(?:[^a-z]|$)")),
)
_NUMBERED_CHUNK_RE = re.compile(r"^(?:chunk[-_.])?#?(?:[.\-_]#)*(?:\.chunk)?\.m?js$")
# Not the name of a file that begins with "_" (_app-0a1b2c3d.js is _app).
_HASH_RE = re.compile(r"(?<=[.\-_~])(?<!/_)(?=[a-z_\-]*\d)[a-z0-9_\-]{8,64}(?=\.)"
                      r"|(?<=[.\-_~/])(?=[a-f]*\d)[a-f0-9]{6,64}(?=[.\-_~])")
_DIGITS_RE = re.compile(r"\d+")
# The folder each build of a Next.js site writes its manifests in.
_BUILD_DIR_RE = re.compile(r"(/_next/static/)(?!chunks/|css/|media/|webpack/)[^/]+/")


def family_of(url: str) -> str:
    """What the versions of one file share: its host and path without the
    content hash, the version or the number a build writes in its name or
    in the name of its folder."""
    path = _DIGITS_RE.sub("#", _HASH_RE.sub("#", _BUILD_DIR_RE.sub(r"\1#/", _path(url))))
    return _host(url) + path


def _score(kind: str, family: str) -> int:
    if kind != SCRIPT:
        # security.txt and ads.txt are rare and dense: with the most telling
        # scripts, before robots.txt.
        return {ROBOTS: 5, SITEMAP: 2}.get(kind, 6)
    name = family.rsplit("/", 1)[-1]
    if _NUMBERED_CHUNK_RE.match(name):
        return 1
    return next((score for score, pattern in _PROMISING if pattern.search(name)), 3)


def _telling_order(n: int) -> list[int]:
    """The places of ``n`` versions in the order they are read: the last, the
    first, then the middle of the widest gap left, and so on."""
    if n <= 2:
        return list(range(n))[::-1]
    out, gaps = [n - 1, 0], [(0, n - 1)]
    while gaps:
        wider = []
        for a, b in gaps:
            middle = (a + b) // 2
            if middle in (a, b):
                continue
            out.append(middle)
            wider += [(a, middle), (middle, b)]
        gaps = wider
    return out


@dataclass
class Choice:
    pages: list[dict]                                  # the pages still asked for
    files: list[dict] = field(default_factory=list)    # {timestamp, url, kind, once}, in time order
    pages_left_out: int = 0
    candidates: int = 0                                # distinct contents worth a request
    left_out: Counter = field(default_factory=Counter)  # why others are not, by content
    reason: str | None = None                          # why no file is read
    unlisted: list[str] = field(default_factory=list)  # kinds the index was written too early to list

    def kinds(self) -> dict[str, str]:
        """address -> the kind of the file read there (see reader_of)."""
        return {address_of(f["url"]) or f["url"]: f["kind"] for f in self.files}

    def by_kind(self) -> dict[str, int]:
        return {k: n for k in KINDS if (n := sum(f["kind"] == k for f in self.files))}

    def summary(self) -> dict:
        return {"files": len(self.files), "by_kind": self.by_kind(), "pages_left_out": self.pages_left_out,
                "candidates": self.candidates, "left_out": dict(self.left_out), "reason": self.reason,
                **({"unlisted": self.unlisted} if self.unlisted else {})}


def _hosts_left_out(index: dict, pages: list[dict]) -> set[str]:
    """The hosts that have pages and none among those chosen: unticked on the
    scope page, most of the time. A host with no page at all (a host of static
    files) was never offered there, and stays."""
    chosen = {_host(p["url"]) for p in pages}
    return {_host(s["url"]) for s in index.get("snapshots") or () if is_usable_capture(s)} - chosen


def candidates(index: dict, config, pages: list[dict], handed: bool) -> tuple[list[dict], Counter]:
    """The files of the index worth a request, one capture of each content,
    the most telling first; and what was set aside, by reason."""
    from models import snapshot_url_problem
    rows = in_scope(index.get("files") or [], config)
    if handed and pages:
        # A scan handed its captures says its period and its hosts by them.
        months = [p["timestamp"][:6] for p in pages]
        first, last, out = min(months), max(months), _hosts_left_out(index, pages)
        rows = [r for r in rows if first <= r["timestamp"][:6] <= last and _host(r["url"]) not in out]
    left_out: Counter = Counter()
    contents: dict = {}
    for row in sorted(rows, key=lambda r: (r["timestamp"], r["url"])):
        digest = row.get("digest")
        # The bytes are all there is to a script: the same ones, at whatever
        # address, are read once.
        known = digest if digest and digest != "-" else (page_of(row["url"]), row["timestamp"])
        if known in contents:
            left_out["same_content"] += 1
            continue
        contents[known] = row
    families: dict[tuple, list[dict]] = {}
    for row in contents.values():
        kind = kind_of(row["url"], row.get("mimetype"))
        if kind is None or len(row["url"]) > _LONGEST_URL or snapshot_url_problem(row["url"]) is not None:
            continue
        theirs = third_party(row["url"]) if kind == SCRIPT else None
        if theirs:
            left_out[theirs] += 1
            continue
        families.setdefault((kind, family_of(row["url"])), []).append(
            {"timestamp": row["timestamp"], "url": row["url"], "kind": kind, "once": True})
    ranked = []
    for (kind, family), versions in families.items():
        score = _score(kind, family)
        for rank, place in enumerate(_telling_order(len(versions))):
            ranked.append(((rank + 1) / score, -score, family, versions[place]))
    ranked.sort(key=lambda r: r[:3])
    return [r[3] for r in ranked], left_out


def _without(pages: list[dict], n: int) -> list[dict]:
    """``pages`` in time order without ``n`` of them, exactly: a capture at a
    time, of the page that has the most for what it is worth, the one with the
    closest neighbours in time. The first and the last of the scan stay, how
    far it sees being the period the site was archived."""
    order = sorted(pages, key=lambda p: (p["timestamp"], p["url"]))
    groups: dict[str, list[int]] = {}
    for i, page in enumerate(order[1:-1], 1):
        groups.setdefault(_normalize_path(page["url"]), []).append(i)
    heap = [(-len(g) / _score_path(path), path) for path, g in groups.items()]
    heapq.heapify(heap)
    when = [int(p["timestamp"][:8]) for p in order]
    gone: set[int] = set()
    while len(gone) < n and heap:
        _, path = heapq.heappop(heap)
        group = groups[path]
        at = (min(range(1, len(group) - 1), key=lambda k: when[group[k + 1]] - when[group[k - 1]])
              if len(group) > 2 else len(group) - 1)
        gone.add(group.pop(at))
        if group:
            heapq.heappush(heap, (-len(group) / _score_path(path), path))
    # Fewer pages in between than places to give: the ends go too.
    gone |= set([i for i in range(len(order) - 1, -1, -1) if i not in gone][:n - len(gone)])
    return [p for i, p in enumerate(order) if i not in gone]


def choose(pages: list[dict], index: dict | None, config, *, handed: bool = False, free=frozenset()) -> Choice:
    """The files a scan reads and the pages it gives up for them. ``pages``
    are the captures it would ask for without this option; ``index`` the
    answer of the capture index, None when this server has none; ``handed``
    when the captures were picked on the scope page; ``free`` the (timestamp,
    url) of those this server has on its disk. Always as many captures as it
    was given."""
    if not index:
        return Choice(pages, reason="no_index")
    if "files" not in index:
        return Choice(pages, reason="old_index")
    found, left_out = candidates(index, config, pages, handed)
    choice = Choice(pages, candidates=len(found), left_out=left_out, unlisted=unlisted(index))
    costly = [p for p in pages if (p["timestamp"], p["url"]) not in free] if free else pages
    room = min(len(pages) // SHARE, len(costly))
    if not found:
        choice.reason = "none"
    elif not room:
        choice.reason = "few_pages"
    else:
        choice.files = sorted(found[:room], key=lambda f: (f["timestamp"], f["url"]))
        choice.pages_left_out = len(choice.files)
        choice.pages = _without(costly, len(choice.files))
        if costly is not pages:
            choice.pages = sorted(choice.pages + [p for p in pages if (p["timestamp"], p["url"]) in free],
                                  key=lambda p: p["timestamp"])
    return choice


async def choose_for(pages: list[dict], index: dict | None, config, *, handed: bool = False) -> Choice:
    """choose, off the event loop, with what this server has on its disk."""
    from services import page_cache
    free = await page_cache.which_held(pages) if page_cache.enabled() else frozenset()
    return await asyncio.to_thread(choose, pages, index, config, handed=handed, free=free)


# ---------------------------------------------------------------------------
# What was received
# ---------------------------------------------------------------------------

_A_PAGE_RE = re.compile(r"\s*(?:<!--.{0,500}?-->\s*|<\?xml[^>]{0,200}\?>\s*)?<(?:!doctype\s+html|html|head|body)\b", re.I | re.S)


def reader_of(page: dict, kinds: dict[str, str]) -> str | None:
    """The kind of file this capture is to be read as, None for a page. A site
    also answers an address of a script with a page ("not found"): that one is
    read as the page it is."""
    kind = kinds.get(address_of(page.get("url") or "") or page.get("url"))
    if kind is None or _A_PAGE_RE.match((page.get("html") or "")[:2000]):
        return None
    return kind


def meta_of(choice: Choice, pages: list[dict]) -> dict:
    """meta.site_files of a scan that was asked for them."""
    read = Counter(p["file"] for p in pages if p.get("file") and not p.get("unextracted"))
    return {**choice.summary(), "read": {k: read[k] for k in KINDS if read[k]}}
