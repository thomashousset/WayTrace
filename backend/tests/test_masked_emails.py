"""Addresses hidden from robots: read when the page meant one, never made up."""
from __future__ import annotations

import random

import pytest

from services.extractor.helpers import email_matches
from services.extractor.patterns import EMAIL_RE
from tests import extractor_corpus
from tests.category_cases import values

A = "marie.roux@atelier-roux.fr"


@pytest.mark.parametrize("html", [
    "marie.roux (arobase) atelier-roux.fr",
    "marie.roux[at]atelier-roux[point]fr",
    "marie.roux {at} atelier-roux (dot) fr",
    "marie.roux AT atelier-roux DOT fr",
    "marie.roux at atelier-roux dot fr",
    "marie.roux CHEZ atelier-roux POINT fr",
    "marie.roux arroba atelier-roux punto fr",
    "marie.roux (ät) atelier-roux (punkt) fr",
    "marie.roux_AT_atelier-roux.fr",
    "marie.roux<b>@</b>atelier-roux.fr",
    "marie.roux<!-- x -->@<!-- y -->atelier-roux.fr",
    "marie.roux<span>[@]</span>atelier-roux.fr",
    "marie.roux＠atelier-roux.fr",
    f'<span style="unicode-bidi:bidi-override; direction: rtl">{A[::-1]}</span>',
    '<a data-user="marie.roux" data-domain="atelier-roux.fr">x</a>',
    '<a data-name="marie.roux" data-domain="atelier-roux" data-tld="fr">x</a>',
    "<script>document.write('marie.roux' + '@' + 'atelier-roux' + '.fr')</script>",
    """<script>var u = "marie.roux", d = "atelier-roux.fr"; document.write(u + "@" + d);</script>""",
    """<script>var a='marie'; a += '.roux@'; a += 'atelier-roux.fr'; go(a)</script>""",
    """<script>var addy1 = 'm&#97;rie.roux' + '&#64;'; addy1 = addy1 + 'atelier-roux' + '&#46;' + 'fr';</script>""",
    '<a href="mailto:%6D%61%72%69%65.roux@atelier-roux.fr">x</a>',
    '<a href="mailto:Marie%20Roux%20%3Cmarie.roux@atelier-roux.fr%3E">x</a>',
    "marie.roux@NOSPAM.atelier-roux.fr",
    "marie.roux.nospam@atelier-roux.fr",
    "E-mail : marie.roux @ atelier-roux.fr",
    "<script>m = ['marie.roux', 'atelier-roux.fr'].join('@')</script>",
    "</body></html><frameset><noframes><p>marie.roux (at) atelier-roux.fr</p></noframes></frameset>",
    'pipermail <A HREF="x">marie.roux at atelier-roux.fr</A>',
])
def test_a_hidden_address_is_read(html):
    assert values("emails", f"<p>{html}</p>") == [A]


@pytest.mark.parametrize("html", [
    "Meet us at atelier-roux.fr or look at the dot com boom",
    "available at some point in the year",
    "LOOK AT WWW.ATELIER-ROUX.FR",
    "Click [at] the.below",
    "Rendez-vous chez Paul, au point de vente",
    "<script>var v = 'lodash' + '@' + '4.17.21';</script>",
    '<a data-domain="atelier-roux.fr" data-id="4">x</a>',
    '<input placeholder="marie.dupont@boite-mail.fr"> <p>nom@domaine.fr</p>',
])
def test_prose_and_code_make_no_address(html):
    assert values("emails", f"<p>{html}</p>") == []


# "contact" also starts an English sentence ("contact at our office"), but
# not before a word that only names the sign, nor before DOT in capitals.
@pytest.mark.parametrize("html", [
    "contact arobase atelier-roux point fr",
    "contact arobase atelier-roux.fr",
    "contact AT atelier-roux DOT fr",
])
def test_contact_written_out_is_a_mailbox(html):
    assert values("emails", f"<p>{html}</p>") == ["contact@atelier-roux.fr"]


def test_contact_at_in_a_sentence_is_still_none():
    assert values("emails", "<p>contact at atelier-roux dot fr</p>") == []


def test_a_real_address_that_is_also_a_sample_is_kept():
    assert values("emails", f'<input placeholder="{A}"><p>{A}</p>') == [A]


def test_the_escapes_of_another_link_are_left_alone():
    page = '<a href="https://lists.atelier-roux.fr/m/CAJo%3DHjvN@mail.atelier-roux.fr">m</a>'
    assert values("emails", page) == ["cajo%3dhjvn@mail.atelier-roux.fr"]


def test_an_address_that_holds_such_a_word_is_left_alone():
    assert values("emails", "<p>nospam@atelier-roux.fr</p>") == ["nospam@atelier-roux.fr"]


def test_two_texts_that_touch_do_not_make_a_longer_address():
    assert values("emails", f"<span>E-mail</span><span>{A}</span><span>Fax</span>") == [A]


@pytest.mark.parametrize("html", [
    "<p>mysql://root:S3cretFAKE<b>@</b>db.atelier-roux.fr/prod</p>",
    "<script>var u = 'https://deploy:S3cretFAKE' + '@' + 'staging.atelier-roux.fr/';</script>",
])
def test_the_password_of_a_url_is_not_a_mailbox(html):
    assert not any("s3cret" in v for v in values("emails", html))


def test_looking_at_the_signs_finds_what_the_pattern_finds():
    texts = list(extractor_corpus.build(scale=0.05).values())
    draw = random.Random(4)
    texts += ["".join(draw.choice("ab.@-_ é1<") for _ in range(400)) for _ in range(300)]
    texts += ["a" * 80 + "@b.fr", "x@y.fr@z.fr", "--a@b.fr", "a@b", "@", "é.a@b.fr"]
    for text in texts:
        assert [m.span() for m in email_matches(text)] == [m.span() for m in EMAIL_RE.finditer(text)]
