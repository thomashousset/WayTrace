"""A page is decoded in its own encoding, not as UTF-8 whatever it is.

Wayback's `id_` replay returns the bytes the site sent. Decoding all of them
as UTF-8 with replacement turned every accent of an ISO-8859-1 or Windows-1252
page into U+FFFD: on a French site of the 2000s "Jérôme Lefèvre" came out as
"J�r�me Lef�vre", a second person on the same page was lost,
and "rené.dupont@example.fr" became the plausible, wrong "dupont@example.fr".
"""
import codecs

import pytest

from config import settings
from services import archive_rate, scraper
from services.scraper import decode_html
from tests.fake_archive import FakeArchive, FakeResponse, quiet_scraper

TEXT = "Société Générale de Bâtiment : Jérôme Lefèvre, Hélène Müller, siège à Nîmes"
HEAD_LATIN1 = '<html><head><meta http-equiv="Content-Type" content="text/html; charset=iso-8859-1"></head>'


def test_iso_8859_1_declared_by_meta_http_equiv():
    raw = (HEAD_LATIN1 + "<body>" + TEXT + "</body></html>").encode("iso-8859-1")
    text, encoding = decode_html(raw)
    assert TEXT in text and "�" not in text
    assert encoding == "windows-1252"


def test_iso_8859_1_declared_by_the_original_content_type_header():
    raw = ("<html><body>" + TEXT + "</body></html>").encode("iso-8859-1")
    text, _ = decode_html(raw, "text/html; charset=ISO-8859-1")
    assert TEXT in text


def test_windows_1252_punctuation_in_a_page_declared_iso_8859_1():
    # Curly quotes, the euro sign and the long dash only exist in 1252, and
    # pages that say ISO-8859-1 are full of them. Browsers read both labels
    # as 1252; strict ISO-8859-1 gives control characters instead.
    body = "<p>Prix : 1 200 € – « l’offre » du “Café”</p>"
    raw = (HEAD_LATIN1 + body).encode("cp1252")
    text, encoding = decode_html(raw)
    assert body in text
    assert encoding == "windows-1252"


def test_windows_1252_with_no_declaration_at_all():
    raw = ("<html><body>" + TEXT + " – 15 €</body></html>").encode("cp1252")
    text, encoding = decode_html(raw)
    assert TEXT + " – 15 €" in text
    assert encoding == "windows-1252"


def test_utf8_without_bom_and_without_declaration():
    # With characters of two, three and four bytes.
    raw = ("<html><body>" + TEXT + " 日本語 \U0001d11e</body></html>").encode("utf-8")
    assert decode_html(raw) == (raw.decode("utf-8"), "utf-8")


def test_utf8_with_bom():
    page = "<html><body>" + TEXT + "</body></html>"
    text, encoding = decode_html(codecs.BOM_UTF8 + page.encode("utf-8"))
    # The mark is not part of the page.
    assert text == page and encoding == "utf-8"


def test_the_bom_wins_over_a_declaration():
    page = HEAD_LATIN1 + "<body>" + TEXT + "</body></html>"
    text, encoding = decode_html(codecs.BOM_UTF8 + page.encode("utf-8"), "text/html; charset=iso-8859-1")
    assert TEXT in text and encoding == "utf-8"


def test_utf16_with_bom():
    page = "<html><body>" + TEXT + "</body></html>"
    text, encoding = decode_html(codecs.BOM_UTF16_LE + page.encode("utf-16-le"))
    assert text == page and encoding == "utf-16-le"


def test_a_header_that_claims_utf8_on_a_latin1_page_is_not_believed():
    raw = ("<html><body>" + TEXT + "</body></html>").encode("iso-8859-1")
    text, encoding = decode_html(raw, "text/html; charset=utf-8")
    assert TEXT in text and "�" not in text
    assert encoding == "windows-1252"


def test_a_header_that_claims_latin1_on_a_utf8_page_is_not_believed():
    # The classic server-wide "AddDefaultCharset ISO-8859-1" on UTF-8 pages.
    raw = ('<html><head><meta charset="utf-8"></head><body>' + TEXT + "</body></html>").encode("utf-8")
    text, encoding = decode_html(raw, "text/html; charset=ISO-8859-1")
    assert TEXT in text and "Ã" not in text
    assert encoding == "utf-8"


def test_the_header_wins_over_the_meta_when_the_bytes_allow_both():
    # Windows-1251 bytes are valid Windows-1252 too: only the order decides.
    raw = ('<meta charset="windows-1252"><p>Привет, мир</p>').encode("cp1251")
    text, encoding = decode_html(raw, "text/html; charset=windows-1251")
    assert "Привет, мир" in text and encoding == "cp1251"


def test_meta_charset_short_form_and_xml_declaration():
    raw = ('<html><head><meta charset="windows-1250"></head><body>Łódź, Kraków</body>').encode("cp1250")
    assert "Łódź, Kraków" in decode_html(raw)[0]
    raw = ('<?xml version="1.0" encoding="ISO-8859-15"?><html><body>15 € chez Œdipe</body>').encode("iso-8859-15")
    assert "15 € chez Œdipe" in decode_html(raw)[0]


def test_a_utf8_page_with_one_stray_byte_stays_utf8():
    # Read as Windows-1252 because of one bad byte, every accent of the page
    # would become two wrong characters.
    raw = ("<html><body>" + TEXT * 20 + "</body></html>").encode("utf-8") + b" caf\xe9 "
    text, encoding = decode_html(raw)
    assert text.count("Jérôme Lefèvre") == 20 and encoding == "utf-8"
    assert text.count("�") == 1


def test_a_utf8_page_cut_in_the_middle_of_a_character_stays_utf8():
    # What the size cap, or a transfer that broke off, leaves behind.
    raw = ("<html><body>" + TEXT * 20).encode("utf-8")
    cut = raw[:raw.rindex("è".encode("utf-8")) + 1]
    text, encoding = decode_html(cut, "text/html; charset=utf-8")
    assert encoding == "utf-8" and text.count("Société Générale") == 20


def test_an_unknown_or_hostile_label_is_ignored():
    raw = ("<html><body>" + TEXT + "</body></html>").encode("iso-8859-1")
    for label in ("none", "x-user-defined", "utf-16", "utf-7", "idna", "punycode",
                  "unicode_escape", "rot13", "zlib", "hex", "../../etc/passwd"):
        text, encoding = decode_html(raw, f"text/html; charset={label}")
        assert TEXT in text and encoding == "windows-1252", label
    assert scraper._page_encoding("idna") is None
    assert scraper._page_encoding("unicode_escape") is None


def test_a_meta_tag_far_down_the_page_is_not_searched_for():
    raw = (b"<html><!--" + b"x" * 8000 + b'--><meta charset="koi8-r">' + "é".encode("iso-8859-1"))
    assert decode_html(raw)[1] == "windows-1252"


def test_plain_ascii_is_utf8_whatever_is_declared():
    assert decode_html(b"<html><body>hello</body></html>", "text/html; charset=iso-8859-1") == (
        "<html><body>hello</body></html>", "utf-8")
    assert decode_html(b"") == ("", "utf-8")


def test_other_declared_encodings_are_used():
    assert "こんにちは" in decode_html("<p>こんにちは</p>".encode("shift_jis"), "text/html; charset=Shift_JIS")[0]
    assert "Привет" in decode_html('<meta charset="koi8-r"><p>Привет</p>'.encode("koi8-r"))[0]
    assert "こんにちは" in decode_html("<p>こんにちは</p>".encode("iso2022_jp"), "text/html; charset=ISO-2022-JP")[0]


RUSSIAN = ("Избушка, гостиница в Суздале. Директор: Иванов Пётр Сергеевич. Добро пожаловать в нашу гостиницу, "
           "номера с видом на реку, завтрак включён.")
JAPANESE = "わさび屋へようこそ。こんにちは、私たちのお店は東京にあります。ありがとうございます。"


@pytest.mark.parametrize("encoding", ["cp1251", "koi8-r"])
def test_a_russian_page_that_declares_nothing_is_read_in_russian(encoding):
    raw = ("<html><head><title>Избушка</title></head><body>" + RUSSIAN + "</body></html>").encode(encoding)
    assert decode_html(raw) == (raw.decode(encoding), encoding)


@pytest.mark.parametrize("encoding,expected", [("euc_jp", "euc_jp"), ("cp932", "cp932")])
def test_a_japanese_page_that_declares_nothing_is_read_in_japanese(encoding, expected):
    raw = ("<html><body><p>" + JAPANESE + "</p></body></html>").encode(encoding)
    text, used = decode_html(raw)
    assert JAPANESE in text and used == expected


def test_a_russian_page_under_a_server_wide_utf8_label_is_read_in_russian():
    raw = ("<html><body>" + RUSSIAN + "</body></html>").encode("cp1251")
    assert decode_html(raw, "text/html; charset=utf-8") == (raw.decode("cp1251"), "cp1251")


@pytest.mark.parametrize("body,encoding", [
    # decorations of a personal page, in Windows-1252
    ("¤¤¤¤¤¤ Menu ¤¤¤¤¤¤ <p>Réalisation de sites, Jérôme Lefèvre, Hélène</p> ¤¤¤¤¤¤ Contact ¤¤¤¤¤¤", "cp1252"),
    ("îîîîîîîîîîîî <p>Réalisation de sites, Jérôme Lefèvre</p> îîîîîîîîîîîî", "cp1252"),
    ("¤º°`°º¤ø,¸¸,ø¤º°`°º¤ø,¸¸,ø¤º°`°º¤ Bienvenue chez Jérôme ¤º°`°º¤ø,¸¸,ø¤º°`°º¤ø,¸¸,ø¤º°`°º¤", "cp1252"),
    # Hebrew, whose letters stand where Russian has its small ones
    ("שלום עולם, ברוכים הבאים לאתר שלנו. אנחנו מציעים שירותי עיצוב ובניית אתרים לעסקים קטנים", "cp1255"),
    # Russian in capitals only: too little to tell
    ("ГОСТИНИЦА ИЗБУШКА — СУЗДАЛЬ — НОМЕРА И ЗАВТРАК — ДИРЕКТОР ИВАНОВ", "cp1251"),
])
def test_a_page_that_is_not_clearly_russian_nor_japanese_stays_windows_1252(body, encoding):
    raw = ("<html><body>" + body + "</body></html>").encode(encoding)
    assert decode_html(raw) == (raw.decode("cp1252", "replace"), "windows-1252")


@pytest.mark.parametrize("label,text,encoding", [
    ("x-sjis", "有限会社わさび屋", "cp932"),
    ("Windows-31J", "有限会社わさび屋", "cp932"),
    ("x-euc-jp", "有限会社わさび屋", "euc_jp"),
    ("x-mac-roman", "École Élysée, Hélène", "mac-roman"),
    ("x-cp1251", RUSSIAN, "cp1251"),
    ("windows-949", "주식회사 서울", "cp949"),
    ("windows-874", "สวัสดีครับ", "cp874"),
    ("iso-8859-8-i", "שלום עולם", "iso8859-8"),
    # wider than the label: ㈱, ① and 髙 are in Windows' Shift_JIS only
    ("Shift_JIS", "㈱わさび屋 ①11時 髙橋", "cp932"),
    ("gb2312", "朱镕基", "gb18030"),
    ("iso-8859-9", "“İstanbul” – 15 €", "cp1254"),
])
def test_an_old_or_narrow_label_is_read_as_browsers_do(label, text, encoding):
    raw = (f'<html><head><meta charset="{label}"></head><body><p>{text}</p></body></html>').encode(encoding)
    decoded, used = decode_html(raw)
    assert text in decoded and used == encoding


def test_decoding_accepts_the_buffer_the_reader_returns():
    raw = bytearray((HEAD_LATIN1 + TEXT).encode("iso-8859-1"))
    assert TEXT in decode_html(raw)[0]


# --- through the scraper ----------------------------------------------------

@pytest.fixture
def _fast(monkeypatch):
    quiet_scraper(monkeypatch)
    monkeypatch.setattr(settings, "scrape_delay_min", 0.0)
    monkeypatch.setattr(settings, "scrape_delay_max", 0.0)
    monkeypatch.setattr(settings, "archive_rate_per_minute", 100000)
    monkeypatch.setattr(settings, "archive_rate_max", 100000)
    archive_rate.reset()


@pytest.mark.asyncio
async def test_the_scraper_decodes_with_the_original_content_type(monkeypatch, _fast):
    raw = ("<html><body>" + TEXT + " rené.dupont@example.fr</body></html>").encode("iso-8859-1")
    response = FakeResponse(
        headers={"x-archive-orig-content-type": "text/html; charset=iso-8859-1",
                 "Content-Type": "text/html; charset=utf-8"},
        body=raw, piece=11)
    FakeArchive(lambda n, url: response, latency=0).install(monkeypatch, scraper)
    results = await scraper.scrape_snapshots(
        [{"timestamp": "20050101000000", "url": "http://example.fr/"}], "job-enc")
    assert TEXT in results[0]["html"]
    assert "rené.dupont@example.fr" in results[0]["html"]
    assert results[0]["encoding"] == "windows-1252"


@pytest.mark.asyncio
async def test_the_names_of_a_latin1_page_reach_the_extractor_intact(monkeypatch, _fast):
    from services.extractor import extract_all
    page = (HEAD_LATIN1 + "<title>Société Générale de Bâtiment</title><body>"
            "<p>Directeur : Jérôme Lefèvre. Contact : helene.muller@example.fr</p></body></html>")
    FakeArchive(lambda n, url: FakeResponse(body=page.encode("iso-8859-1"), piece=64),
                latency=0).install(monkeypatch, scraper)
    pages = await scraper.scrape_snapshots(
        [{"timestamp": "20050101000000", "url": "http://example.fr/"}], "job-enc2")
    results = extract_all(pages, "example.fr")
    assert [t["content"] for t in results["html_titles"]] == ["Société Générale de Bâtiment"]
