"""messaging_handles: today's and yesterday's messaging accounts."""
from __future__ import annotations

import pytest

from tests.category_cases import found, values


def test_whatsapp_and_skype():
    page = ('<a href="https://wa.me/33612345678">w</a><a href="skype:jean.dupont75?call">s</a>'
            '<a href="https://api.whatsapp.com/send?phone=%2B5511987654321&amp;text=hi">w2</a>')
    items = {i["value"]: i for i in found("messaging_handles", page)}
    assert set(items) == {"whatsapp:33612345678", "whatsapp:5511987654321", "skype:jean.dupont75"}
    assert items["whatsapp:33612345678"]["kind"] == "phone"


def test_the_handles_of_older_archives():
    page = ('<a href="aim:goim?screenname=acmesupport">a</a><a href="ymsgr:sendim?acme_sales">y</a>'
            '<a href="http://www.icq.com/people/123456789">i</a><a href="msnim:chat?contact=sales@acme.fr">m</a>'
            '<a href="xmpp:admin@jabber.acme.fr">x</a>')
    assert set(values("messaging_handles", page)) == {
        "xmpp:admin@jabber.acme.fr", "icq:123456789", "aim:acmesupport", "yahoo_im:acme_sales", "msn:sales@acme.fr"}


@pytest.mark.parametrize("html", [
    "skype: call us! wa.me/ is whatsapp; the gossip: nothing. mysip:foo",
    '<a href="https://www.whatsapp.com/">w</a>',
    "<p>Contact us on Skype or WhatsApp.</p>",
    '<a href="https://m.me/">m</a>',
    '<a href="aim:goim">a</a>',
])
def test_no_handle(html):
    assert values("messaging_handles", html) == []
