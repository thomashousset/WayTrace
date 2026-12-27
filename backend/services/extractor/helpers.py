"""Shared helper functions for the extractor."""
from __future__ import annotations

import math
import re
from bisect import bisect_right
from contextvars import ContextVar
from functools import lru_cache

from .patterns import EMAIL_RE, EMAIL_EXCLUDE, EMAIL_EXCLUDE_ANYWHERE, EMAIL_EXCLUDE_WHOLE, EMAIL_PLACEHOLDER_DOMAINS, IMAGE_EXTENSIONS, ASSET_EXTENSIONS, EMAIL_SEMVER_DOMAIN_RE, WAYBACK_TOOLBAR_BEGIN, WAYBACK_TOOLBAR_END, WAYBACK_SCRIPT_OPEN_RE, WAYBACK_SCRIPT_SRC_RE, WAYBACK_SCRIPT_CLOSE_RE, WAYBACK_DIV_OPEN_RE, WAYBACK_DIV_CLOSE_RE


def ts_to_month(timestamp: str) -> str:
    return f"{timestamp[:4]}-{timestamp[4:6]}"


# The entries the page being extracted touched, by id(). process_page sets it
# around one page so it can record which capture showed each value, which is
# what later lets a report say a value was removed rather than merely "not
# seen again" (presence.py). None outside a page.
TOUCHED: ContextVar[dict[int, dict] | None] = ContextVar("wt_touched", default=None)


def update_entity(
    store: dict, key: str, month: str, extra: dict | None = None
) -> None:
    touched = TOUCHED.get()
    if key in store:
        entry = store[key]
        # Once per capture: a value read by three patterns, or written in
        # the header and the footer of a page, is one sighting.
        if touched is None or id(entry) not in touched:
            entry["occurrences"] += 1
        if month < entry["first_seen"]:
            entry["first_seen"] = month
        if month > entry["last_seen"]:
            entry["last_seen"] = month
    else:
        entry = {
            "first_seen": month,
            "last_seen": month,
            "occurrences": 1,
        }
        if extra:
            entry.update(extra)
        store[key] = entry
    if touched is not None:
        touched[id(entry)] = entry
    else:
        # Touched outside a page (subdomains mined from the capture index, a
        # merge): its dates no longer come from pages alone, so no removal is
        # claimed for it.
        entry["_untracked"] = True


def writable(value, depth: int = 0):
    """``value`` as JSON and UTF-8 can write it. What a page gives as JSON can
    hold what neither can: 1e999 and NaN (None here), half of a surrogate pair
    (U+FFFD), a list nested past any use (None)."""
    if isinstance(value, str):
        if not value.isascii():
            try:
                value.encode("utf-8")
            except UnicodeEncodeError:
                return value.encode("utf-16", "surrogatepass").decode("utf-16", "replace")
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, (dict, list, tuple)):
        if depth >= 20:
            return None
        if isinstance(value, dict):
            return {writable(k): writable(v, depth + 1) for k, v in value.items()}
        return [writable(v, depth + 1) for v in value]
    return value


def jsonld_text(value, _depth: int = 0) -> str:
    """The text of a JSON-LD value, whatever its shape.

    Schema.org lets a property hold a string, a number, a language-tagged
    value ({"@value": "Acme", "@language": "fr"}), a node ({"name": ...}) or
    a list of any of these. The readers called .strip() and len() on what
    they got: one such value raised, and the blocks after it on the page were
    lost. A list gives its first textual element; anything else gives "".
    """
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, bool):
        return ""
    if isinstance(value, (int, float)):
        return str(value)
    if _depth >= 4:
        return ""
    if isinstance(value, dict):
        for key in ("@value", "name"):
            text = jsonld_text(value.get(key), _depth + 1)
            if text:
                return text
        return ""
    if isinstance(value, (list, tuple)):
        for item in value:
            text = jsonld_text(item, _depth + 1)
            if text:
                return text
    return ""


def jsonld_texts(value) -> list[str]:
    """Every textual element of a JSON-LD value that may be a list
    ("telephone": ["+33 1 ...", "+33 6 ..."])."""
    items = value if isinstance(value, (list, tuple)) else [value]
    return [t for t in (jsonld_text(v) for v in items) if t]


_LOCAL_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._%+-")


def email_matches(text: str):
    """``EMAIL_RE.finditer(text)``, looking at the "@" of the text only: a
    megabyte of script holds a dozen, and the pattern used to be tried on each
    of its words."""
    end = 0
    at = text.find("@")
    while at != -1:
        start = at
        first = max(end, at - 64)
        while start > first and text[start - 1] in _LOCAL_CHARS:
            start -= 1
        found = None
        while start < at:
            found = EMAIL_RE.match(text, start)
            if found:
                break
            start += 1
        if found:
            yield found
            end = found.end()
        at = text.find("@", max(end, at + 1))


_GIT_HOSTS = {"github.com", "gitlab.com", "bitbucket.org", "ssh.dev.azure.com",
              "vs-ssh.visualstudio.com", "codeberg.org", "git.sr.ht"}
# 32 hex digits is a Sentry DSN key. Shorter runs are left alone: a
# 16-digit local part is also a numeric mailbox (Facebook ids, fax gateways).
_HEX_KEY_RE = re.compile(r"[0-9a-f]{32,}")
_LOCAL_SEP_RE = re.compile(r"[.\-_+]")


def _hits_word_start(local: str, word: str) -> bool:
    """``word`` in ``local`` as a plain substring, or across separators
    when it starts where a word of ``local`` starts."""
    if word in local:
        return True
    starts, squashed, at_start = set(), [], True
    for ch in local:
        if _LOCAL_SEP_RE.match(ch):
            at_start = True
            continue
        if at_start:
            starts.add(len(squashed))
            at_start = False
        squashed.append(ch)
    squashed = "".join(squashed)
    i = squashed.find(word)
    while i != -1:
        if i in starts:
            return True
        i = squashed.find(word, i + 1)
    return False


def is_email_excluded(email: str) -> bool:
    email_lower = email.lower()
    local = email_lower.split("@")[0]
    domain = email_lower.split("@")[1] if "@" in email_lower else ""
    # Exclude placeholder local parts: whole words for the ambiguous ones,
    # anywhere for those no real name contains (see EMAIL_EXCLUDE).
    words = {w for w in re.split(r"[.\-_+0-9]+", local) if w}
    if words & EMAIL_EXCLUDE:
        return True
    if local.rstrip("0123456789") in EMAIL_EXCLUDE_WHOLE:
        return True
    if any(_hits_word_start(local, exc) for exc in EMAIL_EXCLUDE_ANYWHERE):
        return True
    # Exclude placeholder domains
    if domain in EMAIL_PLACEHOLDER_DOMAINS:
        return True
    # Not mailboxes, only shaped like them: an SSH remote (git@github.com:org/
    # repo.git) and an error-tracker DSN, whose "local part" is a hex key
    # (5f3c1a9b2e…@o12345.ingest.sentry.io). No person has a 16-hex-digit
    # mailbox name.
    if local == "git" and domain in _GIT_HOSTS:
        return True
    if _HEX_KEY_RE.fullmatch(local):
        return True
    # Exclude image file extensions
    for ext in IMAGE_EXTENSIONS:
        if email_lower.endswith(ext):
            return True
    # Exclude JS/CSS/asset module specs (``lodash@4.17.15-<hash>.js``): the
    # domain ends in a code/asset extension and/or starts with a semver.
    for ext in ASSET_EXTENSIONS:
        if email_lower.endswith(ext):
            return True
    if EMAIL_SEMVER_DOMAIN_RE.match(domain):
        return True
    return False


# The trunk "(0)" written after a country code: +33 (0)1 42 68 53 00 is
# dialled +33 1 42 68 53 00. Kept, it made +330142685300, a number that does
# not exist and did not merge with the same number written without it.
_TRUNK_ZERO_RE = re.compile(r"^(\s*(?:\+|00\s?)\d{1,3})[\s.\-]*\(0\)")


def normalize_phone(raw: str) -> str:
    return re.sub(r"[^\d+]", "", _TRUNK_ZERO_RE.sub(r"\1", raw))


def canonicalize_phone_key(digits_only: str) -> str:
    """Return a canonical dedup key for a phone number.

    The default extractor key was the raw digits-only string, which kept
    ``0199001234`` and ``+33199001234`` as two separate entities for the
    same number (one scan emitted both, with 652 and 28 occurrences).
    This helper folds the common French national/international variants
    onto a single E.164-style key (``33199001234``) so dedup works:

    - ``+33XXXXXXXXX`` (digits_only == ``33XXXXXXXXX``) -> ``33XXXXXXXXX``
    - ``0XXXXXXXXX`` (10 national digits with FR-shape lead) -> ``33XXXXXXXXX``
    - everything else -> unchanged digits

    The FR-shape gate (``[1-79]`` after the leading 0) avoids miscoercing
    Belgian/Dutch 10-digit numbers (which would start with 04, 05 etc.
    and could otherwise satisfy the simpler ``startswith('0')`` check).
    """
    if not digits_only:
        return digits_only
    if len(digits_only) == 11 and digits_only.startswith("33"):
        return digits_only
    # 0033 is +33 dialled from abroad with the international prefix.
    if len(digits_only) == 13 and digits_only.startswith("0033"):
        return digits_only[2:]
    # +33 04 78 31 64 29, tel:+330478316429: the trunk 0 kept after +33.
    if len(digits_only) == 12 and digits_only.startswith("330") and digits_only[3] != "0":
        return "33" + digits_only[3:]
    if (
        len(digits_only) == 10
        and digits_only.startswith("0")
        and digits_only[1] in "123456789"
        and digits_only[1] != "8"  # 08 premium / oddities stay raw
    ):
        return "33" + digits_only[1:]
    return digits_only


# Countries whose national numbers have ten digits from a leading 0, as French
# ones do: "0711 555010" on a .de site is Stuttgart, not +33 7 11 55 50 10.
# A generic domain (.com, .eu, .io) is none of them, nor French.
_ELSEWHERE_TLDS = frozenset(
    "de at ch li be nl it es pt uk ie lu ca pl cz se no fi dk gr ro hu tr il za au jp ma dz tn ci bj".split())
_FRENCH_TLDS = frozenset("fr re pm wf tf yt gp mq gf bzh corsica alsace paris".split())
# A national number written the French way: in pairs, or glued; (0)1 42 ...
_FR_LAYOUT_RE = re.compile(r"(?:\(0\)\s?|\(?0)[1-9]\)?(?:\d{8}|(?:[\s.\-/]{1,3}\d{2}){4})")


def national_phone_key(digits_only: str, raw: str, domain: str, lang: str = "") -> str:
    """canonicalize_phone_key for a number read on *domain*, whose page says
    it is in *lang*. A national number gets +33 on a French domain; never on
    the domain of a country that writes its own numbers the same way; on a
    generic one only when written the French way, and when glued
    (tel:0711555010) only on a page in French, in English or in no language."""
    if len(digits_only) == 10 and digits_only[0] == "0":
        tld = (domain or "").rpartition(".")[2].lower()
        if tld not in _FRENCH_TLDS:
            written = raw.strip()
            if tld in _ELSEWHERE_TLDS or not _FR_LAYOUT_RE.fullmatch(written):
                return digits_only
            if written.isdigit() and (lang or "").lower()[:2] not in ("", "fr", "en"):
                return digits_only
    return canonicalize_phone_key(digits_only)


def phone_display(canonical_key: str, raw: str) -> str:
    """Pretty-print a canonical phone key for display, preferring +CC form."""
    if canonical_key.startswith("33") and len(canonical_key) == 11:
        return "+" + canonical_key
    if "+" in raw:
        return raw
    return canonical_key


class _NextHit:
    """``next(x)``: the first hit at or after ``x``, -1 when there is none.

    It remembers the last stretch it found empty, so a stretch is scanned
    once however many times it is asked about: the removal below asks for
    "the next quote after here" from many places that share the same answer.
    ``find(start, limit)`` returns the first hit that begins in
    ``[start, limit)``, or -1.
    """

    __slots__ = ("_find", "_size", "_lo", "_hi", "_hit")

    def __init__(self, find, size: int) -> None:
        self._find = find
        self._size = size
        self._lo, self._hi, self._hit = 1, 0, -1   # nothing known yet

    def __call__(self, x: int) -> int:
        if self._lo <= x <= self._hi:
            return self._hit
        if x < self._lo <= self._hi:
            # Only [x, lo) is unknown: past lo the answer is already held.
            hit = self._find(x, self._lo)
            if hit != -1:
                return hit
            self._lo = x
            return self._hit
        hit = self._find(x, self._size)
        self._lo, self._hi, self._hit = x, (hit if hit != -1 else self._size), hit
        return hit


def _strip_wayback_toolbar(html: str) -> str:
    begin = html.find(WAYBACK_TOOLBAR_BEGIN)
    kept: list[str] = []
    pos = 0
    while begin != -1:
        end = html.find(WAYBACK_TOOLBAR_END, begin + len(WAYBACK_TOOLBAR_BEGIN))
        if end == -1:
            # No end marker left: no later begin marker is closed either.
            break
        kept.append(html[pos:begin])
        pos = end + len(WAYBACK_TOOLBAR_END)
        begin = html.find(WAYBACK_TOOLBAR_BEGIN, pos)
    if not kept:
        return html
    kept.append(html[pos:])
    return "".join(kept)


def _strip_wayback_scripts(html: str) -> str:
    """Remove ``<script ... src="/_static/...">...</script>``, any case.

    Same removals as the regex this replaces,
    ``<script[^>]+src="/_static/[^"]*"[^>]*>.*?</script>``, including which
    ``src=`` it settled on when a tag carried several, but in one pass: the
    regex took 1 s on a 16 KB page repeating the start of that tag, 8 s on
    32 KB, and ran on every page before anything else.
    """
    # '="/_' is the part of src="/_static/ that has no letter case: absent,
    # no tag can match, and most pages stop here.
    if '="/_' not in html:
        return html
    size = len(html)
    next_gt = _NextHit(lambda a, b: html.find(">", a, b), size)
    next_quote = _NextHit(lambda a, b: html.find('"', a, b), size)

    def _find_close(a: int, b: int) -> int:
        # A closing tag that begins before b may end up to 8 characters later.
        m = WAYBACK_SCRIPT_CLOSE_RE.search(html, a, min(size, b + 8))
        return m.start() if m else -1

    next_close = _NextHit(_find_close, size)
    kept: list[str] = []
    pos = scan = 0
    while True:
        opening = WAYBACK_SCRIPT_OPEN_RE.search(html, scan)
        if opening is None:
            break
        start = opening.start()
        tag_end = next_gt(opening.end())
        if tag_end == -1:
            # This tag never ends, and neither does any later one.
            break
        end = -1
        # Each src="/_static/ of the tag, the last one first, as the greedy
        # regex tried them; at least one character must separate it from
        # "<script".
        sources = [m.end() for m in WAYBACK_SCRIPT_SRC_RE.finditer(html, opening.end() + 1, tag_end)]
        for src in reversed(sources):
            quote = next_quote(src)
            if quote == -1:
                continue
            gt = tag_end if quote < tag_end else next_gt(quote + 1)
            if gt == -1:
                continue
            close = next_close(gt + 1)
            if close == -1:
                continue
            end = close + len("</script>")
            break
        if end == -1:
            # A later "<script" inside this same tag has fewer src= to try and
            # the same text after them: it fails too.
            scan = tag_end + 1
            continue
        kept.append(html[pos:start])
        pos = scan = end
    if not kept:
        return html
    kept.append(html[pos:])
    return "".join(kept)


def _strip_wayback_div(html: str) -> str:
    kept: list[str] = []
    pos = 0
    opening = WAYBACK_DIV_OPEN_RE.search(html)
    while opening is not None:
        gt = html.find(">", opening.end())
        close = WAYBACK_DIV_CLOSE_RE.search(html, gt + 1) if gt != -1 else None
        if close is None:
            # Nothing closes this div, so nothing closes a later one.
            break
        kept.append(html[pos:opening.start()])
        pos = close.end()
        opening = WAYBACK_DIV_OPEN_RE.search(html, pos)
    if not kept:
        return html
    kept.append(html[pos:])
    return "".join(kept)


def strip_wayback_artifacts(html: str) -> str:
    """Remove Wayback Machine injected toolbar, scripts, and divs."""
    html = _strip_wayback_toolbar(html)
    html = _strip_wayback_scripts(html)
    html = _strip_wayback_div(html)
    return html


# How deep the elements of a page may be nested before it is parsed. Browsers
# stop at 512; no page read so far comes near it.
MAX_NESTING = 512
_TAG_RE = re.compile(r"<(?:(!--)|(/?)([a-zA-Z][a-zA-Z0-9:_-]*))")
# Elements whose content is not markup, read up to their closing tag.
_RAW_TEXT_ENDS = {name: re.compile(rf"</{name}(?![a-z0-9])", re.IGNORECASE) for name in (
    "script", "style", "textarea", "title", "iframe", "xmp", "noembed", "noframes")}
# In an <svg> or a <math> they hold markup like any other, and "/>" closes a
# tag. Whether the engine is still in one, only it can say on a page made to
# mislead: past this many tags passed over on that account, they count.
_MAX_TAGS_PASSED_OVER = 5_000
# Elements that do not nest: they have no content, or another one of them
# closes the first (a page of ten thousand <p> or <li> is three levels deep).
# Links and forms are among them, so none is ever taken out.
_FLAT_TAGS = frozenset({
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr",
    "p", "li", "dt", "dd", "option", "optgroup", "tr", "td", "th", "thead", "tbody", "tfoot", "colgroup",
    "caption", "a", "form", "button", "html", "head", "body", "frame", "frameset", "plaintext",
})


@lru_cache(maxsize=2)      # a page is parsed four times in a row
def limit_nesting(html: str) -> str:
    """``html`` without the tags opened more than MAX_NESTING levels deep;
    their text stays, and so do the links. Returned as it is, which is the
    case of every ordinary page, when nothing is that deep.

    For each tag the HTML engine looks through all the elements still open:
    60 000 ``<div>`` never closed, a page of 300 KB, took over a minute to
    parse, 1 MB two and a half, in one call that holds the interpreter and
    that no time budget can interrupt. The scan that met the page timed out
    and lost everything it had read."""
    if html.count("<") <= MAX_NESTING:
        return html
    kept: list[str] = []
    start = pos = 0
    open_tags: list[tuple[str, bool]] = []      # (name, left out)
    counts: dict[str, int] = {}
    depth = passed_over = self_closed = 0
    while True:
        tag = _TAG_RE.search(html, pos)
        if tag is None:
            break
        comment, closing, name = tag.groups()
        end = html.find("-->", tag.end()) if comment else html.find(">", tag.end())
        if end == -1:
            break                    # never closed: the rest is not markup
        pos = end + (3 if comment else 1)
        if comment:
            continue
        name = name.lower()
        if name in _RAW_TEXT_ENDS and passed_over <= _MAX_TAGS_PASSED_OVER:
            if closing:
                continue
            close = _RAW_TEXT_ENDS[name].search(html, pos)
            if "svg" in counts or "math" in counts:
                passed_over += sum(1 for _ in _TAG_RE.finditer(html, pos, close.start() if close else len(html)))
            if passed_over <= _MAX_TAGS_PASSED_OVER:
                if close is None:
                    break
                pos = close.start()
                continue
        # In a <template>, a form does not close the one before it.
        if name in _FLAT_TAGS and not (name == "form" and counts.get("template")):
            continue
        if html[end - 1] == "/" and (counts.get("svg") or counts.get("math")):
            self_closed += 1         # <path ... />: closed there, and nowhere else
            if self_closed <= _MAX_TAGS_PASSED_OVER:
                continue
        if not closing:
            left_out = depth >= MAX_NESTING
            open_tags.append((name, left_out))
            counts[name] = counts.get(name, 0) + 1
            depth += not left_out
        elif counts.get(name):
            # Closes the last one opened, and what was left open inside it.
            left_out = False
            while True:
                opened, left_out = open_tags.pop()
                counts[opened] -= 1
                depth -= not left_out
                if opened == name:
                    break
        else:
            continue
        if left_out:
            kept.append(html[start:tag.start()])
            start = pos
    if not kept:
        return html
    kept.append(html[start:])
    return " ".join(kept)


# Past this many attributes a tag is not removed whole (see remove_nodes). No
# real tag comes near it.
_MAX_ATTRIBUTES_TO_REMOVE = 256


def remove_nodes(nodes) -> None:
    """``node.decompose()`` on each node, without its worst case.

    The HTML engine frees the attributes of a removed node one at a time and
    rescans the list each time: quadratic. A tag left open, like
    ``<script src="/_static/<script src="/_static/...``, swallows the rest of
    the page as its attributes: 17 000 of them take 0.4 s to remove, 90 000
    (a 2 MB page) half a minute. Such a node is emptied instead: its children
    go, which is what the callers want gone, and the bare tag stays.
    """
    emptied: set[int] = set()   # nodes already removed as someone's child

    def remove(node) -> None:
        if len(node.attrs) <= _MAX_ATTRIBUTES_TO_REMOVE:
            node.decompose()
            return
        for child in list(node.iter(include_text=True)):
            emptied.add(child.mem_id)
            remove(child)

    for node in nodes:
        if node.mem_id not in emptied:
            remove(node)


# JSON writes "/" as "\/" (PHP's json_encode, the settings WordPress puts in
# a page) or "\u002F" (the state of a Nuxt page), "&" as "\u0026"; a JSON
# held in a string escapes the backslash again. Undone, the URLs, routes and
# paths of a script read as the page means them.
_JSON_SLASH_RE = re.compile(r"\\{1,3}(?:/|u002[fF])")
_JSON_AMP_RE = re.compile(r"\\{1,2}u0026")
# The other escapes of a string: "\n" glued "nwww.acme.example" and
# "ncontact@acme.example" to the word it ends, "\x2F" made
# "x2fmedia.acme.example". A printable ASCII one is its character, any other a
# space. "\\nas01" is a share, left as it is.
_JSON_ESCAPE_RE = re.compile(
    r"\\{1,4}(?:u00([2-7][0-9a-fA-F])|x([2-7][0-9a-fA-F]))|(?<!\\)\\(?:u[0-9a-fA-F]{4}|[nrt])")


def json_unescaped(text: str) -> str:
    """``text`` with the slashes and ampersands JSON escapes written plain."""
    if "\\" not in text:
        return text
    return _JSON_AMP_RE.sub("&", _JSON_SLASH_RE.sub("/", text))


def _escaped_char(m: re.Match) -> str:
    code = m.group(1) or m.group(2)
    return chr(int(code, 16)) if code else " "


def json_decoded(text: str) -> str:
    """A copy of ``text`` to read names and addresses in, every escape of a
    JSON or script string undone (json_unescaped's too): its positions are
    not those of ``text``."""
    if "\\" not in text:
        return text
    return _JSON_ESCAPE_RE.sub(_escaped_char, json_unescaped(text))


_URL_SCHEME_RE = re.compile(r"https?://", re.IGNORECASE)
_URL_STOP_RE = re.compile(r"[\s\"'<>]")


def url_runs(text: str):
    """Yield ``(start, scheme_end, end)`` for the first http(s) URL of each run
    of characters a URL can be written with (no whitespace, quote or angle
    bracket). ``end`` is where the run stops.

    For patterns of the shape "a URL that contains X": the URL is the whole
    run from its first scheme, and if that one does not contain X, no URL
    nested further in the same run does. Trying each nested "http://" in turn,
    as a plain regex does, rescans the run once per scheme: quadratic on a
    page that repeats "https://" without a space.
    """
    pos = 0
    while True:
        scheme = _URL_SCHEME_RE.search(text, pos)
        if scheme is None:
            return
        stop = _URL_STOP_RE.search(text, scheme.end())
        end = stop.start() if stop else len(text)
        yield scheme.start(), scheme.end(), end
        pos = end


_BUCKET_SHAPES = (
    # <bucket>.s3[.-region|-website-region].amazonaws.com/...  The name is
    # taken up to the LAST ".s3" of the host: acme.s3-backup is a bucket of
    # its own, not acme. Region pieces carry no inner hyphen, so they cannot
    # split a run two ways.
    # The name is capped at a full DNS name (253): the value is a whole URL,
    # as long as its path, and each ".s3" of an unbounded name was a place to
    # retry the rest from (quadratic).
    (re.compile(r"^(?P<b>[a-z0-9][a-z0-9.\-]{0,252})\.s3(?:[.\-][a-z0-9]+)*\.amazonaws\.com(?:[/:?#]|$)"), "s3"),
    # s3[.-region].amazonaws.com/<bucket>/...  Only a dot separates two
    # region pieces here; a hyphen belongs to the piece. With both accepted as
    # separator AND inside the piece, a run of hyphens split every possible
    # way: "s3" plus 60 hyphens froze the worker for hours.
    (re.compile(r"^s3(?:[.\-][a-z0-9\-]+(?:\.[a-z0-9\-]+)*)?\.amazonaws\.com/(?P<b>[a-z0-9._\-]+)"), "s3"),
    (re.compile(r"^(?P<b>[a-z0-9][a-z0-9._\-]{0,62})\.storage\.googleapis\.com(?:[/:?#]|$)"), "gcs"),
    (re.compile(r"^storage\.(?:googleapis|cloud\.google)\.com/(?P<b>[a-z0-9._\-]+)"), "gcs"),
    (re.compile(r"^firebasestorage\.googleapis\.com/v0/b/(?P<b>[a-z0-9._\-]+)"), "gcs"),
    # <account>.blob.core.windows.net[/<container>]
    (re.compile(r"^(?P<b>[a-z0-9]+\.blob\.core\.windows\.net(?:/[a-z0-9\-$]+)?)"), "azure"),
    # <region>.digitaloceanspaces.com/<bucket> (path-style), then virtual-hosted
    (re.compile(r"^[a-z]{3}\d\.digitaloceanspaces\.com/(?P<b>[a-z0-9.\-]+)"), "do"),
    # The CDN endpoint adds ".cdn" after the region: not part of the name.
    (re.compile(r"^(?P<b>[a-z0-9.\-]+?)\.(?:[a-z]{3}\d)(?:\.cdn)?\.digitaloceanspaces\.com|"
                r"^(?P<b2>[a-z0-9.\-]+)\.digitaloceanspaces\.com"), "do"),
)


def bucket_key(value: str) -> str:
    """The bucket a cloud-storage URL points into, as "provider:name".

    One bucket shows up under many URLs (one per object, virtual-hosted or
    path-style, with or without a region), and the report counted each URL
    as a bucket: four images in one bucket read "4 cloud buckets exposed".
    The entities keep their full URL (the object path is the finding: a
    backup.sql is not a logo.png); this key is what gets counted."""
    v = (value or "").lower().split("://", 1)[-1]
    for pattern, provider in _BUCKET_SHAPES:
        m = pattern.match(v)
        if m:
            name = next(g for g in m.groups() if g)
            return f"{provider}:{name}"
    return v



# The attributes that carry a URL, by element: what the categories that read
# links look at (sensitive paths, related domains, shared documents...).
_LINK_SELECTOR = (
    "a[href], area[href], link[href], script[src], img[src], iframe[src], frame[src], "
    "source[src], embed[src], video[src], audio[src], object[data], form[action]"
)
_LINK_ATTR = {"a": "href", "area": "href", "link": "href", "object": "data", "form": "action"}


def page_links(ctx) -> list[tuple[str, str, object]]:
    """``(tag, url, node)`` for every URL-bearing attribute of the page, in
    document order, read once per page and shared by the categories that
    need them (one traversal instead of one per category)."""
    links = ctx.cache.get("links")
    if links is None:
        links = []
        nodes = ctx.tree.css(_LINK_SELECTOR)
        framed = ctx.cache.get("framed_tree")
        if framed is not None:
            # A page of frames is read as its <noframes>: its <frame>s are in
            # the tree as parsed (extract._extract_page).
            nodes = [*nodes, *framed.css("frame[src]")]
        for node in nodes:
            tag = node.tag
            value = (node.attributes.get(_LINK_ATTR.get(tag, "src")) or "").strip()
            if value:
                links.append((tag, value, node))
        ctx.cache["links"] = links
    return links


# The body of an inline script of code, one whose type does not say JSON.
_CODE_SCRIPT_RE = re.compile(r"(<script\b(?![^<>]{0,200}json)[^<>]{0,2000}>).*?(?=</script|\Z)", re.IGNORECASE | re.DOTALL)


def without_code(text: str) -> str:
    """``text`` without the bodies of its inline scripts of code: a library
    names its author in its banner ("/*! WOW https://github.com/matthieua/WOW
    */"), and that account is not the site's. The data of a JSON script
    (ld+json, __NEXT_DATA__) stays, and so do links, attributes and comments."""
    return _CODE_SCRIPT_RE.sub(r"\1", text)


def is_on_domain(host: str, domain: str) -> bool:
    """``host`` is ``domain`` or one of its subdomains."""
    host = (host or "").lower().rstrip(".")
    return host == domain or host.endswith("." + domain)


def first_group(match) -> str:
    """The first group a match set, else the whole match: the identifier of
    a vendor-table entry whose forms put it in different groups."""
    return next((g for g in match.groups() if g), match.group(0))


# ---------------------------------------------------------------------------
# An account the page only talks about
# ---------------------------------------------------------------------------

_SCRIPT_RE = re.compile(r"<script\b[^<>]{0,2000}>.*?(?:</script|\Z)", re.IGNORECASE | re.DOTALL)
_LINK_TAG_RE = re.compile(r"<(?:a|area)\s", re.IGNORECASE)


@lru_cache(maxsize=2)
def _script_spans(text: str) -> tuple[list[int], list[int]]:
    found = [m.span() for m in _SCRIPT_RE.finditer(text)]
    return [a for a, _ in found], [b for _, b in found]


def owner_label(domain: str) -> str:
    """The name part of the target domain: "acme" for www.acme.co.uk."""
    labels = [label for label in (domain or "").lower().split(".") if label and label != "www"]
    if len(labels) >= 3 and len(labels[-2]) <= 3:
        return labels[-3]
    return labels[-2] if len(labels) >= 2 else (labels[0] if labels else "")


def is_cited(text: str, pos: int, ident: str, domain: str | None) -> bool:
    """The account at *pos* is only linked to (an ``<a>``) or written in the
    text (an article, a comment, the sample code of a tutorial), and does not
    carry the name of the site: nothing says it is the site's. In a script, a
    frame, a form or any other tag, it is. ``domain`` is None for a script
    file, which cites nobody."""
    if domain is None:
        return False
    owner, name = (re.sub(r"[^a-z0-9]", "", s.lower()) for s in (owner_label(domain), ident))
    # jobs.lever.co/3m on the site of 3M is its own, however short the name.
    if owner and (owner == name or (len(owner) >= 3 and (owner in name or (len(name) >= 4 and name in owner)))):
        return False
    starts, ends = _script_spans(text)
    i = bisect_right(starts, pos) - 1
    if i >= 0 and pos < ends[i]:
        return False
    lt = text.rfind("<", max(0, pos - 2000), pos)
    if lt == -1 or text.find(">", lt, pos) != -1:
        return True
    return _LINK_TAG_RE.match(text, lt) is not None


def update_account(store: dict, key: str, month: str, info: dict, cited: bool) -> None:
    """``update_entity`` for an account: ``cited`` stays only while every
    page seen only cites it."""
    if cited and key not in store:
        info["cited"] = True
    update_entity(store, key, month, info)
    if not cited:
        store[key].pop("cited", None)
