"""Person-name extractor.

Combines three signals: ``<meta name="author">``-style tags, CSS classes
like ``author``/``byline``/``writer``, and JSON-LD ``@type`` Person/author
fields. All entries write to ``accum["persons"]``.
"""
from __future__ import annotations

import json
import re

from selectolax.parser import HTMLParser

from .declared_links import note_person
from .helpers import jsonld_text, update_entity
from .names_in_text import person_key
from .persons_in_text import persons_in_text


_PERSON_EXCLUDE = {
    "admin", "administrator", "author", "anonymous", "unknown", "undeveloped",
    "editor", "moderator", "root", "webmaster", "guest", "bot", "system",
    "staff", "team", "support", "default", "test", "null", "none",
}

# CMS / SEO plugin and platform names that populate <meta name="author"> or
# byline slots but are software, not people.
_PERSON_TOOL_NAMES = {
    "yoast seo", "yoast", "rank math", "all in one seo", "wordpress",
    "elementor", "wpbakery", "wp engine", "jetpack", "squarespace", "wix",
    "shopify", "google", "site admin", "admin user", "wp admin",
}

# Words that make a short capitalised phrase a UI label or an organisation,
# not a person. The author/byline selectors and <meta name="author"> catch
# "Read More", "Voir le profil", "Agence Web Paris", "Studio Graphique":
# all shaped like names, all reported as named persons (PIVOT).
#
# Interface words are also real names (Mark Read, Hannah More, See Kok
# Leong), so a phrase is a label only when every word is one of them or a
# function word. Organisation words drop the phrase wherever they are; they
# are kept to words that are not names (Sa, Le, Da stay out), and "SAS"
# counts only in capitals, since Sas is a surname.
_UI_WORDS = {
    "read", "more", "lire", "suite", "voir", "view", "profile", "profil",
    "posts", "articles", "all", "see", "continue", "continuer", "plus",
    "follow", "suivre", "share", "partager", "comments", "commentaires",
    "reading", "la", "le", "les", "the", "de", "du", "des", "my", "mon",
}
_ORG_WORDS = {
    "agence", "agency", "sarl", "sasu", "eurl", "inc", "ltd", "llc",
    "gmbh", "plc", "group", "groupe", "company", "société", "societe",
    "studio", "studios", "consulting", "solutions", "services", "digital",
    "marketing", "communication", "media", "médias", "web", "design",
    "rédaction", "redaction", "editorial", "newsroom", "équipe", "equipe",
}


def _reads_as_label_or_org(name: str) -> bool:
    tokens = name.split()
    words = [t.lower() for t in tokens]
    if all(w in _UI_WORDS for w in words):
        return True
    if any(w in _ORG_WORDS for w in words) or "SAS" in tokens:
        return True
    # "Saint Germain", "Sainte Marie": a place or a church. "Yves Saint
    # Laurent" and "Saint-Exupéry" (one token) are left alone.
    return len(words) == 2 and words[0] in ("saint", "sainte", "st.", "ste")


# A role or a team after the name: "Sophie Martin - Consulting",
# "Pierre Lefèvre, Directeur Marketing", "Claire Dubois | Rédaction". The
# name in front is the finding. Kept whole, as before, when every part
# reads as a name ("Jean Dupont, Marie Durand") or the front is a single
# word ("Dupont, Jean").
#
# The whitespace before the separator is taken from where it starts
# ("(?<!\s)"), not from each of its characters: an author tag holding a long
# run of spaces was read once per space (6 s for 32 KB).
_ROLE_SEPARATOR_RE = re.compile(r"(?<!\s)\s+[-–—|·]\s+|(?:(?<!\s)\s+)?,\s+")


def _name_before_role(text: str, domain: str) -> str:
    parts = [p.strip() for p in _ROLE_SEPARATOR_RE.split(text)]
    if len(parts) < 2 or all(_looks_like_name(p) and _is_valid_person(p, domain) for p in parts):
        return text
    return parts[0] if _looks_like_name(parts[0]) else text


# Leading byline connector ("By ", "Par ", "Von ", "By:") to strip before the
# text is judged as a name, so "By John Smith" yields "John Smith".
_BYLINE_PREFIX_RE = re.compile(
    r"^\s*(?:by|par|von|door|av|written by|posted by)\s*[:\-]?\s+",
    re.IGNORECASE,
)


def _strip_byline(text: str) -> str:
    return _BYLINE_PREFIX_RE.sub("", text or "").strip()


# A token shaped like a name part: letters (with accents), apostrophes,
# hyphens, periods (for initials). 1-30 chars per token.
_NAME_TOKEN_RE = re.compile(r"^[A-Za-zÀ-ÖØ-öø-ÿ][A-Za-zÀ-ÖØ-öø-ÿ'.\-]{0,29}$")


def _looks_like_name(text: str) -> bool:
    """Heuristic: text reads as a person name (2-5 alphabetic tokens).

    Rejects bio-paragraph blobs that the class-based selectors otherwise
    sweep up (e.g. ``<div class="author-bio">Jane Doe is a senior engineer
    at WP. She has been …</div>``) because their split() yields >5 tokens
    or non-name characters.
    """
    if not text:
        return False
    text = text.strip()
    parts = text.split()
    if not (2 <= len(parts) <= 5):
        return False
    return all(_NAME_TOKEN_RE.match(p) for p in parts)


def _is_valid_person(name: str, domain: str) -> bool:
    """Filter out generic words, single words, and domain-derived names."""
    lower = name.lower().strip()
    # A URL or social-profile link is not a person name. These leak in through
    # <meta name="author"> and JSON-LD author fields (e.g. a Facebook profile
    # URL) which skip the token-shape check; reject anything URL-shaped so it
    # cannot land in Named persons (it belongs in Social profiles instead).
    if "/" in lower or "://" in lower or lower.startswith(("http", "www.")):
        return False
    if lower in _PERSON_EXCLUDE or lower in _PERSON_TOOL_NAMES:
        return False
    if _reads_as_label_or_org(name.strip()):
        return False
    if " " not in lower and len(lower) < 15:
        return False
    domain_base = domain.split(".")[0].lower()
    if lower == domain_base:
        return False
    return True


def _walk_jsonld_authors(data, month: str, accum: dict, domain: str = "") -> None:
    """Walk a JSON-LD graph and emit only nodes whose @type is Person.

    The legacy walker treated any dict carrying an "author" field as a
    Person record and emitted ``data["author"]["name"]``. On Schema.org
    pages where the article author is an Organization (very common: a
    school posting blog articles ``{ author: { @type: Organization,
    name: "Exempla" } }``), the org name leaked into the persons list.
    Now we only emit ``name`` from a node when @type explicitly says
    Person, and we additionally accept bare string ``author`` values
    (a common shorthand). Both paths are gated through
    :func:`_is_valid_person` so generic placeholders / domain-derived
    strings still get filtered.
    """
    if isinstance(data, dict):
        atype = data.get("@type")
        is_person = atype == "Person" or (
            isinstance(atype, list) and "Person" in atype
        )
        if is_person:
            # "name" may be a list of spellings, a language-tagged value...
            name = jsonld_text(data.get("name"))
            if name and _is_valid_person(name, domain):
                update_entity(
                    accum["persons"], person_key(name), month,
                    {"name": name, "context": "json-ld:Person"},
                )
                note_person(accum["persons"][person_key(name)], data, domain)
        author = data.get("author")
        if isinstance(author, str) and author.strip():
            text = _name_before_role(author.strip(), domain)
            if _is_valid_person(text, domain):
                update_entity(
                    accum["persons"], person_key(text), month,
                    {"name": text, "context": "json-ld:author-str"},
                )
        for v in data.values():
            _walk_jsonld_authors(v, month, accum, domain)
    elif isinstance(data, list):
        for item in data:
            _walk_jsonld_authors(item, month, accum, domain)


def extract_persons(
    tree: HTMLParser, raw_text: str, month: str, accum: dict,
    domain: str = "", ctx=None,
) -> None:
    """``ctx``, the page's ExtractionContext, adds the names its text gives a
    reason to read (persons_in_text.py)."""
    for selector in ('meta[name="author"]', 'meta[property="article:author"]'):
        for node in tree.css(selector):
            # selectolax maps a valueless attribute (``<meta ... content>``) to
            # None, so the "" default never fires: guard before stripping.
            name = _name_before_role((node.attributes.get("content") or "").strip(), domain)
            if name and _is_valid_person(name, domain):
                update_entity(
                    accum["persons"], person_key(name), month,
                    {"name": name, "context": "meta:author"},
                )

    # Restrict to leaf-ish elements (a, span, cite, b, strong, em) so we
    # don't sweep up <div class="author-bio">…long paragraphs…</div>. The
    # extra `_looks_like_name` shape check then drops any remaining noise
    # (bios, multi-line CSS-styled hover text, "by John Smith - SEO Expert").
    leaf_selectors = (
        "a[rel=author]",
        "a[class*=author]", "span[class*=author]", "cite[class*=author]",
        "b[class*=author]", "strong[class*=author]", "em[class*=author]",
        "a[class*=byline]", "span[class*=byline]", "cite[class*=byline]",
        "a[class*=writer]", "span[class*=writer]",
    )
    for selector in leaf_selectors:
        for node in tree.css(selector):
            text = node.text(strip=True)
            if not text or len(text) > 60:
                continue
            text = _strip_byline(text)  # "By John Smith" -> "John Smith"
            if not _looks_like_name(text):
                continue
            if not _is_valid_person(text, domain):
                continue
            update_entity(
                accum["persons"], person_key(text), month,
                {"name": text, "context": "html:class"},
            )

    for node in tree.css('script[type="application/ld+json"]'):
        try:
            data = json.loads(node.text())
        except (json.JSONDecodeError, TypeError):
            continue
        # One block that cannot be read must not cost the blocks after it,
        # nor the persons the rest of the page named.
        try:
            _walk_jsonld_authors(data, month, accum, domain=domain)
        except Exception:  # noqa: BLE001 - a third party wrote the block
            continue

    if ctx is not None:
        for name, reason in persons_in_text(ctx):
            if _is_valid_person(name, domain):
                update_entity(accum["persons"], person_key(name), month, {"name": name, "context": f"text:{reason}"})
