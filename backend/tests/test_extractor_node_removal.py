"""Removing noise tags must not cost quadratic time on a tag left open.

Phones and crypto addresses are read from a copy of the page with script,
style, svg, noscript and template removed. The HTML engine removes a node in
time quadratic in its number of attributes, and a tag that is never closed
(``<script src="/_static/<script src="/_static/...``) takes the rest of the
page as attributes: 90 000 of them on a 2 MB page, half a minute to remove.
``helpers.remove_nodes`` empties such a node instead of removing it.
"""
from __future__ import annotations

import os
import sys

from selectolax.parser import HTMLParser

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services.extractor import helpers  # noqa: E402
from services.extractor.crypto_extract import _strip_noise_tags  # noqa: E402
from services.extractor.extract import _PHONE_NOISE_TAGS, _strip_noise_for_phones  # noqa: E402
from tests import extractor_corpus  # noqa: E402
from tests.test_extractor_linearity import _FAIL_EXPONENT, growth_exponent  # noqa: E402

UNCLOSED = '<script src="/_static/'


def _bomb(repeats: int) -> str:
    return "<html><body><p>Tel 01 42 68 53 00</p>" + UNCLOSED * repeats + "</body></html>"


def _plain_removal(html: str) -> str:
    tree = HTMLParser(html)
    for tag in _PHONE_NOISE_TAGS:
        for node in tree.css(tag):
            node.decompose()
    return tree.text(separator=" ")


def test_ordinary_pages_lose_the_same_nodes_as_before():
    for name, html in extractor_corpus.build(scale=0.05).items():
        assert _strip_noise_for_phones(html) == _plain_removal(html), name


def test_a_tag_with_thousands_of_attributes_is_emptied_not_removed():
    html = _bomb(2_000)
    tree = HTMLParser(html)
    script = tree.css_first("script")
    assert len(script.attrs) > helpers._MAX_ATTRIBUTES_TO_REMOVE
    removed = []
    helpers.remove_nodes([_Spy(script, removed)])
    # Its text child went; the tag itself was never handed to decompose().
    assert removed == ["-text"]
    assert tree.css_first("script") is not None
    assert tree.text(separator=" ") == "Tel 01 42 68 53 00"


class _Spy:
    """A node that records which nodes get decomposed under it."""

    def __init__(self, node, log) -> None:
        self._node, self._log = node, log

    def __getattr__(self, name):
        return getattr(self._node, name)

    def decompose(self) -> None:
        self._log.append(self._node.tag)
        self._node.decompose()

    def iter(self, include_text=False):
        return (_Spy(child, self._log) for child in list(self._node.iter(include_text=include_text)))


def test_what_the_callers_read_is_what_full_removal_would_leave():
    html = _bomb(2_000)
    assert _strip_noise_for_phones(html) == "Tel 01 42 68 53 00"
    cleaned = _strip_noise_tags(html)
    assert "Tel 01 42 68 53 00" in cleaned
    # A second noise tag nested in the oversized one goes with its content.
    attrs = " ".join(f"a{i}=1" for i in range(helpers._MAX_ATTRIBUTES_TO_REMOVE + 50))
    nested = f"<html><body><p>keep</p><svg {attrs}><svg><text>inner</text></svg><text>gone</text></svg><p>tail</p></body></html>"
    assert _strip_noise_for_phones(nested) == "keep tail"


def test_removal_time_is_linear_in_the_size_of_an_unclosed_tag():
    def phones(text):
        return (_strip_noise_for_phones(text + "></body></html>"),)

    def crypto(text):
        return (_strip_noise_tags(text + "></body></html>"),)

    for scan in (phones, crypto):
        exponent, size, seconds = growth_exponent(scan, "<html><body><p>x</p>", UNCLOSED)
        assert exponent < _FAIL_EXPONENT, (scan.__name__, exponent, size, seconds)
