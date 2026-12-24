"""How much the extractor misses and how much it invents, category by category.

Run from backend/:

    python -m tests.extraction_bench              the table, both sets of pages
    python -m tests.extraction_bench --details    and each value missed or invented
    python -m tests.extraction_bench --json       the same as JSON

``pages/tuning`` are the pages the extractor may be corrected on;
``pages/held_out`` are a third of them, kept apart: their figures say what the
corrections are worth on pages nobody looked at while making them. A page that
has been used to correct something belongs in ``tuning``.

Every page is fictional. It is an .html file and a .json file beside it:

* ``expect``: what an investigator would want out of the page, all of it;
* ``either``: what may come out or not, without being right or wrong;
* ``never``: the traps of the page. They would count as invented anyway, like
  every value that is in neither list; naming them says why the page is there.

The files only hold names under ``.example``, which nobody can own. The word
"example" is replaced by ``tld`` when the page is loaded, because no archived
page is under that domain: a page must not use the word for anything else.
``{{cfhex:a@b}}``, ``{{ent:...}}`` and ``{{rev:...}}`` are replaced by the text
encoded as a CDN, a numeric-entity script and a right-to-left style write it.

Phone numbers are taken from the ranges regulators keep for fiction (France,
Germany, United Kingdom, North America) or are visibly unassigned (Spain);
company and bank numbers have a valid check digit in unassigned ranges.
"""
from __future__ import annotations

import json
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from services.extractor import extract_all

PAGES = Path(__file__).parent / "pages"
SETS = ("tuning", "held_out")


# ---------------------------------------------------------------------------
# When two ways of writing a value are the same one
# ---------------------------------------------------------------------------

def _fold(text) -> str:
    plain = unicodedata.normalize("NFKD", str(text or ""))
    return "".join(c for c in plain if not unicodedata.combining(c)).lower().replace("ß", "ss")


def _words(text) -> str:
    return " ".join(sorted(re.findall(r"[a-z0-9]+", _fold(text))))


def _alnum(text) -> str:
    return re.sub(r"[^a-z0-9]", "", _fold(text))


def _digits(text) -> str:
    return re.sub(r"\D", "", str(text or ""))


def _phone(text) -> str:
    # The last eight digits: a report may know the country of a number or not,
    # and that is not what is measured.
    return _digits(text)[-8:]


def _handle(text) -> str:
    platform, _, handle = _fold(text).partition(":")
    platform = {"x": "twitter", "yahoo_im": "yahoo"}.get(platform, platform)
    return f"{platform}:{handle.strip('/@')}"


def _french_id(item: dict) -> str:
    kind = _fold(item.get("type"))
    if kind == "rcs":
        return f"rcs:{item.get('siren') or _digits(item.get('value'))[-9:]}"
    return f"{kind.removesuffix('_fr')}:{_alnum(item.get('value'))}"


@dataclass(frozen=True)
class Kind:
    """A category measured: how a finding and an annotation become one key.
    ``source`` is the category of the report it is read from, None for one
    that investigators want and the extractor does not have."""
    source: str | None
    found: object = None
    written: object = _fold


KINDS: dict[str, Kind] = {
    "emails": Kind("emails", lambda i: _fold(i["value"])),
    "phones": Kind("phones", lambda i: _phone(i.get("normalized") or i.get("value")), _phone),
    "persons": Kind("persons", lambda i: _words(i["name"]), _words),
    "organizations": Kind("organizations", lambda i: _alnum(i["name"]), _alnum),
    "addresses": Kind("addresses", lambda i: _words(" ".join(
        str(i.get(f) or "") for f in ("street", "postal_code")) if i.get("street") else i["value"]), _words),
    "social_profiles": Kind("social_profiles", lambda i: _handle(f"{i['platform']}:{i['handle']}"), _handle),
    "messaging_handles": Kind("messaging_handles", lambda i: _handle(i["value"]), _handle),
    "usernames": Kind("usernames", lambda i: _fold(i["value"])),
    "french_business_ids": Kind("french_business_ids", _french_id),
    "company_ids": Kind("company_registrations", lambda i: _alnum(i["country"] + i["value"]), _alnum),
    "bank_details": Kind("bank_details", lambda i: _alnum(str(i["value"]).split(":")[-1]), _alnum),
    "subdomains": Kind("subdomains", lambda i: _fold(i["value"])),
    "internal_ips": Kind("internal_ips", lambda i: _fold(i["ip"])),
    "internal_hosts": Kind("internal_hosts", lambda i: _fold(i["value"])),
    "server_paths": Kind("server_paths", lambda i: _fold(i["value"])),
    "linked_documents": Kind("linked_documents", lambda i: _fold(i["url"]).split("?")[0].rsplit("/", 1)[-1]),
    "analytics_trackers": Kind("analytics_trackers", lambda i: _fold(i["id"])),
    "adsense_ids": Kind("adsense_ids", lambda i: _fold(i["id"]).removeprefix("ca-"),
                        lambda v: _fold(v).removeprefix("ca-")),
    "crypto_addresses": Kind("crypto_addresses", lambda i: _fold(i["address"])),
}


# ---------------------------------------------------------------------------
# The pages
# ---------------------------------------------------------------------------

@dataclass
class Page:
    name: str
    domain: str
    site: str          # the domain a scan is asked for: no subdomain
    url: str
    date: str
    html: str
    expect: dict[str, list[str]]
    either: dict[str, list[str]]
    never: dict[str, list[str]]


def _cfhex(text: str) -> str:
    return "5a" + "".join(f"{b ^ 0x5a:02x}" for b in text.encode())


_ENCODERS = {
    "cfhex": _cfhex,
    "ent": lambda t: "".join(f"&#{ord(c)};" for c in t),
    "rev": lambda t: t[::-1],
}
_MACRO_RE = re.compile(r"\{\{(cfhex|ent|rev):([^{}]+)\}\}")


def _load(path: Path) -> Page:
    about = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
    tld = about["tld"]

    def real(value):
        if isinstance(value, dict):
            return {k: real(v) for k, v in value.items()}
        if isinstance(value, list):
            return [real(v) for v in value]
        return value.replace("example", tld)

    html = real(path.read_text(encoding="utf-8"))
    html = _MACRO_RE.sub(lambda m: _ENCODERS[m[1]](m[2]), html)
    domain = real(about["domain"])
    site = f"{domain.removesuffix('.' + tld).rsplit('.', 1)[-1]}.{tld}"
    page = Page(path.stem, domain, site, f"http://{domain}{about['path']}", about["date"], html,
                *(real(about.get(k, {})) for k in ("expect", "either", "never")))
    unknown = {c for lists in (page.expect, page.either, page.never) for c in lists} - set(KINDS)
    if unknown:
        raise ValueError(f"{path.stem}: not a category of the bench: {sorted(unknown)}")
    return page


def pages(which: str) -> list[Page]:
    return [_load(p) for p in sorted((PAGES / which).glob("*.html"))]


def extract(page: Page) -> dict:
    """The report of a scan of this one page, personal categories on."""
    from config import settings
    previous = settings.personal_data_categories
    settings.personal_data_categories = True
    try:
        return extract_all([{"url": page.url, "timestamp": page.date + "120000", "html": page.html}], page.site)
    finally:
        settings.personal_data_categories = previous


# ---------------------------------------------------------------------------
# The figures
# ---------------------------------------------------------------------------

@dataclass
class Score:
    right: int = 0
    missed: list[tuple[str, str]] = field(default_factory=list)      # (page, value)
    invented: list[tuple[str, str]] = field(default_factory=list)

    @property
    def expected(self) -> int:
        return self.right + len(self.missed)

    @property
    def recall(self) -> float | None:
        return self.right / self.expected if self.expected else None

    @property
    def precision(self) -> float | None:
        said = self.right + len(self.invented)
        return self.right / said if said else None


def _tolerated(category: str, key: str, page: Page) -> bool:
    # The host of the page itself, with or without www., is neither a find
    # nor a mistake.
    return category == "subdomains" and key.removeprefix("www.") == page.domain


def score(which: str) -> dict[str, Score]:
    scores: dict[str, Score] = defaultdict(Score)
    for page in pages(which):
        report = extract(page)
        for category, kind in KINDS.items():
            items = report.get(kind.source, []) if kind.source else []
            found = {kind.found(i): i for i in items}
            wanted = {kind.written(v): v for v in page.expect.get(category, [])}
            either = {kind.written(v) for v in page.either.get(category, [])}
            s = scores[category]
            s.right += len(wanted.keys() & found.keys())
            s.missed += [(page.name, v) for k, v in wanted.items() if k not in found]
            s.invented += [(page.name, k) for k in found
                           if k not in wanted and k not in either and not _tolerated(category, k, page)]
    return {c: scores[c] for c in KINDS}


def total(scores: dict[str, Score]) -> Score:
    out = Score()
    for s in scores.values():
        out.right += s.right
        out.missed += s.missed
        out.invented += s.invented
    return out
