"""Meta/OpenGraph/Twitter/link info extractor.

All entries land in a single accumulator bucket (``meta_info``) keyed by
``{kind}:{normalized_content}``. See the docstring of ``extract_meta_info``
below for the kinds currently emitted.
"""
from __future__ import annotations

import re

from selectolax.parser import HTMLParser

from .assigned_secrets_extract import without
from .helpers import update_entity
from .kept import cut
from .link_keys import link_key, resolve


def _address_key(base_url: str, href: str) -> str:
    """What an address of the head is known by: the one it leads to
    (link_keys.py), in lowercase as these keys always were."""
    return link_key(resolve(base_url, href) or href).lower()


def extract_title(tree: HTMLParser, month: str, accum: dict, secrets=()) -> None:
    """The <title>, a category of its own: the history of the titles reads
    without the viewport, robots and og lines of meta_info, and a scan of the
    titles alone finds them."""
    title_node = tree.css_first("head > title")
    if title_node is None:
        return
    title_text = without((title_node.text() or "").strip(), secrets)
    if len(title_text) >= 3:
        update_entity(accum["html_titles"], f"title:{title_text[:120].lower()}", month,
                      {"property": "title", **cut("content", title_text, 300)})


def _same_page(base_url: str, href: str, page_url: str) -> bool:
    """``href`` is the page itself, in http or https, with or without www.
    and its final slash."""
    return bool(page_url) and _address_key(base_url, href).rstrip("/") == _address_key(page_url, page_url).rstrip("/")


# What a link of the head leads to that another category has: the feeds
# (rss_feeds), and the oEmbed version of the page in JSON and in XML.
_ALTERNATE_ELSEWHERE = re.compile(r"(?:rss|atom)\+xml|\+oembed", re.I)


def extract_meta_info(tree: HTMLParser, month: str, accum: dict, base_url: str = "", secrets=(),
                      page_url: str = "") -> None:
    """Extract site-level meta info and HTML head content.

    Covers (as prefixed keys in the meta_info accumulator):
      - site_name:     og:site_name
      - cdn:           og:image / twitter:image host
      - desc:          description / og:description / twitter:description
      - keywords:      keywords
      - og_title:      og:title (page-level)
      - og_type:       og:type
      - og_url:        og:url
      - twitter_card:  twitter:card
      - twitter_site:  twitter:site handle
      - twitter_creator: twitter:creator handle
      - author:        author
      - generator:     generator (very useful tech fingerprint)
      - viewport:      viewport
      - robots:        robots directives
      - title:         <title> tag text
      - canonical:     <link rel="canonical">
      - alternate:     <link rel="alternate"> href + hreflang
      - manifest:      <link rel="manifest"> href
      - base:          <base href>

    A text past the length kept for its kind ends with "…" and the finding
    has its ``full_length`` (kept.py). The ``secrets`` of the page are masked.

    Not what says the page again: an og:title that is its <title>, a
    canonical or an og:url that is its own address (``page_url``), a feed or
    an oEmbed link (found by their type).
    """
    title_node = tree.css_first("head > title")
    title = " ".join((title_node.text() or "").split()).lower() if title_node is not None else None
    for node in tree.css("meta[property], meta[name]"):
        prop = (node.attributes.get("property") or node.attributes.get("name") or "")
        content = without((node.attributes.get("content") or "").strip(), secrets)
        if not content or len(content) < 3:
            continue
        prop_lower = prop.lower()

        if prop_lower == "og:site_name":
            update_entity(accum["meta_info"], f"site_name:{content.lower()}", month,
                          {"property": prop, "content": content})
        elif prop_lower == "og:title":
            if " ".join(content.split()).lower() == title:
                continue
            update_entity(accum["meta_info"], f"og_title:{content[:80].lower()}", month,
                          {"property": prop, **cut("content", content, 300)})
        elif prop_lower == "og:type":
            update_entity(accum["meta_info"], f"og_type:{content.lower()}", month,
                          {"property": prop, **cut("content", content, 120)})
        elif prop_lower == "og:url":
            if _same_page(base_url, content, page_url):
                continue
            update_entity(accum["meta_info"], f"og_url:{_address_key(base_url, content)}", month,
                          {"property": prop, **cut("content", content, 300)})

        elif prop_lower in ("og:image", "twitter:image"):
            cdn_match = re.match(r"https?://([^/]+)", content)
            if cdn_match:
                cdn = cdn_match.group(1)
                update_entity(accum["meta_info"], f"cdn:{cdn.lower()}", month,
                              {"property": prop, **cut("content", content, 300), "cdn_host": cdn})

        elif prop_lower in ("description", "og:description", "twitter:description"):
            short = content[:80].lower()
            update_entity(accum["meta_info"], f"desc:{short}", month,
                          {"property": prop, **cut("content", content, 500)})

        elif prop_lower == "keywords":
            update_entity(accum["meta_info"], f"keywords:{content[:80].lower()}", month,
                          {"property": prop, **cut("content", content, 500)})

        elif prop_lower == "twitter:card":
            update_entity(accum["meta_info"], f"twitter_card:{content.lower()}", month,
                          {"property": prop, **cut("content", content, 80)})
        elif prop_lower == "twitter:site":
            update_entity(accum["meta_info"], f"twitter_site:{content.lower()}", month,
                          {"property": prop, **cut("content", content, 80)})
        elif prop_lower == "twitter:creator":
            update_entity(accum["meta_info"], f"twitter_creator:{content.lower()}", month,
                          {"property": prop, **cut("content", content, 80)})

        elif prop_lower == "author":
            update_entity(accum["meta_info"], f"author:{content[:80].lower()}", month,
                          {"property": prop, **cut("content", content, 200)})
        elif prop_lower == "generator":
            update_entity(accum["meta_info"], f"generator:{content[:80].lower()}", month,
                          {"property": prop, **cut("content", content, 200)})

        elif prop_lower == "viewport":
            update_entity(accum["meta_info"], f"viewport:{content[:80].lower()}", month,
                          {"property": prop, **cut("content", content, 200)})
        elif prop_lower == "robots":
            update_entity(accum["meta_info"], f"robots:{content[:80].lower()}", month,
                          {"property": prop, **cut("content", content, 200)})

    for node in tree.css("link[rel]"):
        rel = (node.attributes.get("rel") or "").strip().lower()
        href = (node.attributes.get("href") or "").strip()
        if not href or len(href) < 3:
            continue
        if rel == "canonical":
            if _same_page(base_url, href, page_url):
                continue
            update_entity(accum["meta_info"], f"canonical:{_address_key(base_url, href)}", month,
                          {"property": "link:canonical", **cut("content", href, 500)})
        elif rel == "alternate":
            if _ALTERNATE_ELSEWHERE.search(node.attributes.get("type") or ""):
                continue
            hreflang = (node.attributes.get("hreflang") or "").strip().lower()
            address = _address_key(base_url, href)
            key = f"alternate:{hreflang}:{address}" if hreflang else f"alternate:{address}"
            update_entity(accum["meta_info"], key, month,
                          {"property": "link:alternate", **cut("content", href, 500), "hreflang": hreflang})
        elif rel == "manifest":
            update_entity(accum["meta_info"], f"manifest:{_address_key(base_url, href)}", month,
                          {"property": "link:manifest", **cut("content", href, 500)})

    base_node = tree.css_first("base[href]")
    if base_node is not None:
        base_href = (base_node.attributes.get("href") or "").strip()
        if base_href and len(base_href) >= 3:
            update_entity(accum["meta_info"], f"base:{_address_key('', base_href)}", month,
                          {"property": "base", **cut("content", base_href, 500)})
