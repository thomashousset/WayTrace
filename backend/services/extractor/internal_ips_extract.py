# backend/services/extractor/internal_ips_extract.py
"""Internal IP address extraction (RFC1918 + localhost)."""
from __future__ import annotations

import bisect
import re

from .assigned_secrets_extract import mask_secrets
from .kept import ALSO, count_variant, keep_also
from .page_secrets import secrets_of, without
from .patterns import INTERNAL_IP_RE

_CSS_COLOR_PREFIXES = ("rgb", "rgba", "hsl")
_CONTEXT_RADIUS = 50
# Read on each side before the context is cut to size: a password at its edge
# is masked whole, not left by half.
_MASKED_RADIUS = 400
_CSS_LOOKAHEAD = 15
_DOC_CONTEXT_RADIUS = 80

# Phrases that indicate an IP is being *documented* (RFC content, network
# primer, address-space registry), not *leaked*. We target vocabulary that
# only appears in standards / registries, not in ops logs. so "loopback"
# or "multicast" alone wouldn't qualify (a devops page can mention them
# around a real leak). We want specifically RFC-style phrases.
_DOC_CONTEXT_MARKERS = re.compile(
    r"\b(?:"
    r"rfc\s?1918|rfc1918|rfc\s?5737|rfc\s?6598|"
    r"reserved\s+for|private[-\s]use(?:\s+network)?s?|"
    r"address\s+space|addressing\s+plan|special[-\s]purpose|"
    r"documentation\s+(?:purpose|range|prefix|example)|"
    r"example\s+(?:network|address|range|ip)|"
    r"/8\s+reserved|/12\s+reserved|/16\s+reserved|"
    # Range-description prose ("10.0.0.0 through to 10.255.255.255")
    r"through\s+(?:to\s+)?\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}|"
    # "Begins with 10." introducing an IP-range explanation
    r"begins?\s+with\s+<?strong>?\d{1,3}\.?"
    r")\b",
    re.IGNORECASE,
)

# A 4-part software version that happens to fall in a private range
# ("version 10.0.0.1", "v10.2.0.1") is indistinguishable by shape from an
# RFC1918 address. A version/release marker right before the match (small
# window) flags it as a version string, not an internal IP.
_VERSION_LOOKBEHIND = 24
_VERSION_CONTEXT = re.compile(
    r"(?:version|release|build|rev(?:ision)?|firmware|kernel|update|"
    r"upgrade|changelog|\bv)\s*$",
    re.IGNORECASE,
)
# "v. 10.0.0.1" is a version, but "NAS v. 192.168.0.20" is an address:
# no software version starts at 192, 172 or 127, so "v." only counts
# before a 10.x match.
_V_DOT_CONTEXT = re.compile(r"\bv\.\s*$", re.IGNORECASE)


def _in_version_context(html: str, match_start: int) -> bool:
    look = html[max(0, match_start - _VERSION_LOOKBEHIND):match_start]
    if _VERSION_CONTEXT.search(look) or _NOT_AN_ADDRESS_BEFORE.search(look):
        return True
    return html.startswith("10.", match_start) and bool(_V_DOT_CONTEXT.search(look))


# Four numbers that are not an address, read from what surrounds them. Each
# of these ranked as "internal IP address(es) leaked":
#   - a product token of a user agent: Chrome/127.0.0.0 (the reduced Chrome
#     string, on every page that logs its visitors' browser), Safari/10.1.2.3;
#   - an operating system version: Mac OS X 10.15.7.1, Android 10.0.0.1;
#   - the number of a clause: Article 10.1.2.3, § 10.2.1.4, chapitre 10.1.1.2.
_NOT_AN_ADDRESS_BEFORE = re.compile(
    r"(?:\b[A-Za-z][A-Za-z0-9]{0,20}/"
    r"|\b(?:os\s?x|mac\s?os|macos|android|ios|iphone\s+os|cpu\s+os|chrome|chromium|firefox|safari)\s*"
    r"|\b(?:article|art\.|chapitre|chapter|section|paragraphe?|clause|annexe?|appendix|alin[ée]a|figure|fig\.)\s*"
    r"|§\s*)$",
    re.IGNORECASE,
)
# A unit or a file extension right after: margin:10.5.2.1px, 10.50.20.30 cm,
# photo_192.168.1.1.jpg.
_NOT_AN_ADDRESS_AFTER = re.compile(
    r"(?:px|r?em|pt|vh|vw|deg|%|\s?(?:cm|mm|km|kg|€))(?![A-Za-z])"
    r"|\.(?:jpe?g|png|gif|webp|svg|ico|bmp|avif|js|css|pdf|html?|php|zip|mp[34])\b",
    re.IGNORECASE,
)


def _not_an_address_after(html: str, match_end: int) -> bool:
    return _NOT_AN_ADDRESS_AFTER.match(html, match_end, match_end + 12) is not None


# A CIDR suffix glued directly to the IP ("10.0.0.0/8") turns the match
# from an address into a prefix definition. Very few operational logs ever
# mention an IP with a CIDR. standards documents and address registries
# almost always do.
_CIDR_SUFFIX = re.compile(r"^\s*/\d{1,2}\b")


def _is_valid_octet(value: str) -> bool:
    try:
        return 0 <= int(value) <= 255
    except ValueError:
        return False


def _validate_ip(ip: str) -> bool:
    parts = ip.split(".")
    return len(parts) == 4 and all(_is_valid_octet(p) for p in parts)


def _in_css_color_context(html: str, match_start: int) -> bool:
    look_start = max(0, match_start - _CSS_LOOKAHEAD)
    prefix = html[look_start:match_start].lower()
    return any(token in prefix for token in _CSS_COLOR_PREFIXES)


def _in_documentation_context(html: str, match_start: int, match_end: int) -> bool:
    """True if the IP sits in text that looks like an RFC / doc, not a leak.

    Two signals:
    1. A CIDR suffix ``/N`` right after the IP, e.g. ``10.0.0.0/8``.
    2. Nearby prose containing standards / registry vocabulary.
    """
    # Fast CIDR check: the char(s) just after the match
    tail = html[match_end : match_end + 6]
    if _CIDR_SUFFIX.match(tail):
        return True
    start = max(0, match_start - _DOC_CONTEXT_RADIUS)
    end = min(len(html), match_end + _DOC_CONTEXT_RADIUS)
    return bool(_DOC_CONTEXT_MARKERS.search(html[start:end]))


# SVG geometry is a stream of decimal numbers, and two of them glued
# together read as an address: d="M10.0.0.5 L192.168.1.1" or
# points="… 172.16.4.5 …". These ranked LEAK. Matches inside a geometry
# attribute of a tag are skipped (only in a tag: a script's var d = "…"
# is a variable), and so is a match glued to a path command letter that
# stands alone (M, L, C…) inside a run of numbers, which also covers
# geometry outside an attribute (CSS data: URIs, JS icon strings).
_TAG = re.compile(r"<[a-zA-Z][^<>]*>")
_SVG_GEOMETRY_ATTR = re.compile(
    r"""(?is)[\s"'](?:d|points|viewbox|transform)\s*=\s*(["'])(.*?)\1""")
_SVG_COMMANDS = set("MmLlHhVvCcSsQqTtAaZz")
_PCT_ESCAPE = re.compile(r"%[0-9A-Fa-f]{2}")
# Path data around the match: a number or another command after it, or a
# number before the command letter.
# Only ever matched over the 8 characters after an address, hence the {0,8}:
# written with "*", the pattern is quadratic on a run of spaces if someone
# later runs it over more.
_PATH_AFTER = re.compile(r"[\s,]{0,8}(?:[-\d.]|[MmLlHhVvCcSsQqTtAaZz][\s,]{0,8}[-\d.])")
_PATH_BEFORE = re.compile(r"[\d.][\s,]*$")


def _svg_geometry_spans(html: str) -> tuple[list[int], list[int]]:
    starts, ends = [], []
    for tag in _TAG.finditer(html):
        for m in _SVG_GEOMETRY_ATTR.finditer(html, tag.start(), tag.end()):
            starts.append(m.start(2))
            ends.append(m.end(2))
    return starts, ends


def _in_svg_geometry(html: str, pos: int, end: int, spans) -> bool:
    starts, ends = spans
    i = bisect.bisect_right(starts, pos) - 1
    if i >= 0 and pos < ends[i]:
        return True
    prev = html[pos - 1] if pos >= 1 else ""
    if prev not in _SVG_COMMANDS:
        return False
    before = html[pos - 2] if pos >= 2 else ""
    # A command letter right after a percent-escape (%22M10.0.0.5 inside a
    # URL-encoded data: URI), or a standalone one with path data around it.
    # A lone capital in prose ("via L2TP: L10.2.3.4") is not geometry.
    if _PCT_ESCAPE.fullmatch(html[max(0, pos - 4):pos - 1]):
        return True
    if before.isalnum():
        return False
    return bool(_PATH_AFTER.match(html, end, end + 8)
                or _PATH_BEFORE.search(html, max(0, pos - 9), pos - 1))


_RUN_BREAKS = " \t\r\n\"'<>`"


def _mask_userinfo_before(before: str) -> str:
    """The text that precedes an address, minus the password of the URL the
    address is the host of.

    ``mysql://root:secret@10.0.0.5/prod`` is shown masked by
    connection_strings; the same characters sat in clear in the context kept
    here. The context window may have cut the scheme off, so the whole
    ``user:password`` run goes when no ``://`` is left to tell the user name
    from the password.
    """
    if not before.endswith("@"):
        return before
    start = max(before.rfind(c) for c in _RUN_BREAKS) + 1
    run = before[start:-1]
    scheme = run.find("://")
    if scheme == -1:
        return before[:start] + "****@"
    user, colon, _password = run[scheme + 3:].partition(":")
    if not colon:
        return before
    return f"{before[:start]}{run[:scheme + 3]}{user}:****@"


# The address a router, a virtual machine or Docker has out of the box: it
# is the same on millions of networks, and a page that gives one explains how
# to reach a device more often than it lets out the owner's own.
_DEFAULT_ADDRESSES = frozenset("""
    192.168.0.1 192.168.1.1 192.168.2.1 192.168.3.1 192.168.8.1 192.168.10.1 192.168.11.1 192.168.15.1 192.168.16.1
    192.168.50.1 192.168.86.1 192.168.88.1 192.168.100.1 192.168.123.254 192.168.178.1 192.168.254.254
    192.168.0.254 192.168.1.254 192.168.2.254
    10.0.0.1 10.0.0.138 10.0.1.1 10.1.1.1 10.10.10.1 10.0.2.2 10.0.2.15 10.0.3.2
    192.168.33.10 192.168.49.2 192.168.56.1 192.168.56.101 192.168.59.103 192.168.65.2 192.168.99.100 192.168.122.1
""".split())
# Docker's networks, and those of Kubernetes (flannel's pods, the first
# services).
_DOCKER_ADDRESS_RE = re.compile(r"172\.17\.0\.\d|172\.(?:1[89]|2\d)\.0\.[1-9]|10\.244\.\d{1,3}\.\d{1,3}|10\.96\.0\.10?")
# The first and last address of each private range: the words of a
# definition, never a machine. A page that gives both ends of one teaches
# addressing, and its other addresses are its examples.
_RANGES = (("10.0.0.0", "10.255.255.255"), ("172.16.0.0", "172.31.255.255"), ("192.168.0.0", "192.168.255.255"),
           ("169.254.0.0", "169.254.255.255"))
_RANGE_BOUNDS = frozenset(ip for pair in _RANGES for ip in pair)
_CODE_RE = re.compile(r"<(/?)code\b", re.IGNORECASE)
# The words of an explanation. The address that follows them is part of it,
# and so is, a few lines further, one of the network of a default address
# (192.168.1.10 next to 192.168.1.1).
_HOWTO_RE = re.compile(
    r"\b(?:par\s+exemple|for\s+example|for\s+instance|e\.g\.|zum\s+beispiel|z\.\s?b\.|por\s+ejemplo|ad\s+esempio"
    r"|bijvoorbeeld|votre\s+(?:box|routeur|livebox|freebox)|your\s+(?:router|modem|gateway)|ihre[mnr]?\s+router)(?!\w)",
    re.IGNORECASE)
_HOWTO_RADIUS = 300
_HOWTO_NEAR = 60


def is_default_address(ip: str) -> bool:
    return ip in _DEFAULT_ADDRESSES or _DOCKER_ADDRESS_RE.fullmatch(ip) is not None


def _mark_examples(html: str, results: list[dict], positions: list[int]) -> None:
    """``example`` on the addresses a page only explains with."""
    networks = {r["ip"].rpartition(".")[0] for r in results if is_default_address(r["ip"])}
    for found, pos in zip(results, positions):
        radius = _HOWTO_RADIUS if found["ip"].rpartition(".")[0] in networks else _HOWTO_NEAR
        if not is_default_address(found["ip"]) and _HOWTO_RE.search(html, max(0, pos - radius), pos):
            found["example"] = True


def extract_internal_ips(html: str) -> list[dict]:
    """One finding per address: its first ``context`` in the page, all of
    them in ``contexts`` when there are several (kept.keep_also)."""
    seen: dict[str, tuple[dict, set]] = {}
    last: dict[str, int] = {}
    secrets = None   # of the page: looked for on the first address only
    results: list[dict] = []
    positions: list[int] = []
    bounds: set[str] = set()
    spans = None   # computed on the first candidate only: most pages have none

    for match in INTERNAL_IP_RE.finditer(html):
        ip = match.group(0)

        if not _validate_ip(ip):
            continue

        if spans is None:
            spans = _svg_geometry_spans(html)
        if _in_svg_geometry(html, match.start(), match.end(), spans):
            continue

        if _in_css_color_context(html, match.start()):
            continue

        if _in_documentation_context(html, match.start(), match.end()):
            continue

        if _in_version_context(html, match.start()) or _not_an_address_after(html, match.end()):
            continue

        # 127.0.0.0 names the loopback network, never a host: in a page it is
        # the version Chrome reports ("Chrome/127.0.0.0").
        if ip == "127.0.0.0":
            continue
        if ip in _RANGE_BOUNDS:
            bounds.add(ip)
            continue

        # Close to the previous time, its context shows this one too.
        near = ip in last and match.start() - last[ip] <= _CONTEXT_RADIUS
        if near:
            continue
        last[ip] = match.start()
        ctx_start = max(0, match.start() - _CONTEXT_RADIUS)
        ctx_end = min(len(html), match.end() + _CONTEXT_RADIUS)
        clear = html[ctx_start:ctx_end]
        if ip in seen:
            found, contexts = seen[ip]
            if clear in contexts:
                continue
            contexts.add(clear)
            if len(contexts) > ALSO["internal_ips"][1]:
                count_variant(found, clear)
                continue
        if secrets is None:
            secrets = secrets_of(html)
        before = html[max(0, match.start() - _MASKED_RADIUS):match.start()]
        after = html[match.end():match.end() + _MASKED_RADIUS]
        before = mask_secrets(without(_mask_userinfo_before(before), secrets))
        after = mask_secrets(without(after, secrets))
        context = before[-_CONTEXT_RADIUS:] + ip + after[:_CONTEXT_RADIUS]
        if ip in seen:
            keep_also("internal_ips", found, (context,))
            continue
        seen[ip] = ({"ip": ip, "context": context}, {clear})
        results.append(seen[ip][0])
        positions.append(match.start())

    _mark_examples(html, results, positions)
    if results:
        lesson = any(bounds.issuperset(pair) for pair in _RANGES)
        marks = [] if lesson else [(m.start(), not m.group(1)) for m in _CODE_RE.finditer(html)]
        starts = [at for at, _ in marks]
        for found, pos in zip(results, positions):
            # First met inside <code>: an address its author shows how to type.
            at = bisect.bisect_right(starts, pos) - 1
            if lesson or at >= 0 and marks[at][1]:
                found["example"] = True
    return results
