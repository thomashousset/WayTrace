"""Full-text search over scanned page content (FTS5)."""
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

import db
from config import settings
from db import init_db, index_scan_pages, search_scan_pages, save_job, delete_job
from main import app
from store import store


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest_asyncio.fixture(autouse=True)
async def fresh_db(tmp_path, monkeypatch):
    p = str(tmp_path / "wt.db")
    monkeypatch.setattr(settings, "database_url", p)
    await init_db(p)
    await store._reset_for_tests()
    yield p
    db._db_path = None


PAGES = [
    ("20200101000000", "http://x.com/", "Contact admin@x.com. Société de cybersécurité à Paris."),
    ("20210101000000", "http://x.com/careers", "We are hiring engineers. Careers and jobs."),
]


@pytest.mark.anyio
async def test_index_and_search_basic():
    assert await index_scan_pages("s1", PAGES) == 2
    res = await search_scan_pages("s1", "careers")
    assert len(res) == 1
    assert res[0]["url"] == "http://x.com/careers"
    assert "<mark>Careers</mark>" in res[0]["snippet"] or "<mark>careers</mark>" in res[0]["snippet"].lower()


@pytest.mark.anyio
async def test_search_is_accent_insensitive():
    await index_scan_pages("s2", PAGES)
    res = await search_scan_pages("s2", "cybersecurite")  # no accents in query
    assert len(res) == 1
    assert "<mark>" in res[0]["snippet"]


@pytest.mark.anyio
async def test_search_is_scoped_to_the_scan():
    await index_scan_pages("s3", PAGES)
    await index_scan_pages("other", [("20200101000000", "http://y.com/", "careers elsewhere")])
    res = await search_scan_pages("s3", "careers")
    assert all(r["url"].startswith("http://x.com") for r in res)


@pytest.mark.anyio
async def test_delete_job_purges_the_index():
    await index_scan_pages("s4", PAGES)
    await delete_job("s4")
    assert await search_scan_pages("s4", "careers") == []


@pytest.mark.anyio
async def test_empty_query_returns_nothing():
    await index_scan_pages("s5", PAGES)
    assert await search_scan_pages("s5", "   ") == []


@pytest.mark.anyio
async def test_punctuation_queries_do_not_throw():
    # A raw email / URL / hyphen / bare operator is invalid FTS5 MATCH syntax and
    # used to raise a 'malformed MATCH' error ("Search failed" in the UI). These
    # must all run and, where the tokens are present, match.
    await index_scan_pages("s6", PAGES)
    for q in ["admin@x.com", "http://x.com/careers", "cyber-sécurité", 'careers "', "AND", "café * ("]:
        res = await search_scan_pages("s6", q)   # must not raise
        assert isinstance(res, list)
    # The email's tokens (admin, x, com) appear on page 1 -> a hit.
    assert any(r["url"] == "http://x.com/" for r in await search_scan_pages("s6", "admin@x.com"))


@pytest.mark.anyio
async def test_prefix_search_as_you_type():
    await index_scan_pages("s7", PAGES)
    # "care" should already match "Careers" via the trailing-token prefix.
    res = await search_scan_pages("s7", "care")
    assert any(r["url"].endswith("/careers") for r in res)


@pytest.mark.anyio
async def test_one_or_two_letters_are_a_word_and_not_the_start_of_one():
    """The start of a word is looked up in the pages of every scan stored:
    1.8 s of CPU for one letter on a base of 80 scans, at each pause."""
    await index_scan_pages("s8", PAGES + [("20220101000000", "http://x.com/ja", "東京都の会社概要")])
    found = {q: sorted(r["url"][13:] for r in await search_scan_pages("s8", q))
             for q in ("c", "ca", "car", "we", "x.c", "careers a", "a careers", "東京", "東")}
    assert found == {"c": [], "ca": [], "car": ["careers"], "we": ["careers"], "x.c": [], "careers a": [],
                     "a careers": [], "東京": ["ja"], "東": ["ja"]}


@pytest.mark.anyio
@pytest.mark.parametrize("text,word", [("บริษัทจำกัด ติดต่อเรา", "บริษัท"), ("บริษัทจำกัด ติดต่อเรา", "ติดต่อ"),
                                       ("ក្រុមហ៊ុនយើង", "ក្រុមហ៊ុន")])
async def test_a_word_is_found_where_no_space_parts_them(text, word):
    """Thai and Khmer: the index cuts at the vowels, and what is left after
    the last one is a letter or two that go on into the next word."""
    await index_scan_pages("s10", [("20220101000000", "http://x.com/", text)])
    assert len(await search_scan_pages("s10", word)) == 1


UNSPACED = [("20200101000000", "http://x.example/ja", "当店は京都市中京区にある寿司と蕎麦の店です。WASABI"),
            ("20200101000000", "http://x.example/en", "We sell wasabi and soba."),
            ("20200101000000", "http://x.example/th", "สำนักงานใหญ่กรุงเทพมหานคร"),
            ("20200101000000", "http://x.example/th2", "สาขาจังหวัดเชียงใหม่"),
            ("20200101000000", "http://x.example/th-hello", "สวัสดีครับ"),
            ("20200101000000", "http://x.example/th-garden", "สวนผลไม้สด"),
            ("20200101000000", "http://x.example/km-hello", "សួស្តី"),
            ("20200101000000", "http://x.example/km-animal", "សត្វ")]


@pytest.mark.anyio
@pytest.mark.parametrize("query,urls", [
    ("寿司", ["ja"]), ("京都市", ["ja"]), ("「蕎麦」", ["ja"]),   # in the middle of a sentence
    ("wasabi 寿司", ["ja"]), ("寿司 wasabi", ["ja"]), ("寿司 soba", []),   # with another script
    ("กรุงเทพ", ["th"]), ("เชียงใหม่", ["th2"]), ("ラーメン", []),   # after a vowel, after a consonant
    # One word, not the pieces its vowels and signs leave: "สว" and "สด"
    # are both in the garden, "ស" and "ត" in the animal.
    ("สวัสดี", ["th-hello"]), ("សួស្តី", ["km-hello"]),
])
async def test_a_word_is_found_in_the_middle_of_a_sentence_written_without_spaces(query, urls):
    """The index takes a run of these characters for one word and MATCH finds
    only its start: three words of five, present on every page of a site,
    gave "no page"."""
    await index_scan_pages("s12", UNSPACED)
    found = await search_scan_pages("s12", query)
    assert sorted(r["url"][17:] for r in found) == urls
    assert all("<mark>" in r["snippet"] for r in found)


@pytest.mark.anyio
async def test_a_sentence_finds_the_page_it_was_copied_from():
    said = " ".join(f"word{n}" for n in range(30))
    await index_scan_pages("s11", [("20220101000000", "http://x.com/whole", said),
                                   ("20220101000000", "http://x.com/start", said[:said.index("word20")])])
    assert [r["url"] for r in await search_scan_pages("s11", said)] == ["http://x.com/whole"]


@pytest.mark.anyio
async def test_a_word_given_again_costs_nothing_and_the_words_are_counted(monkeypatch):
    asked = []
    real = db._base_of

    async def _watched(url_id):
        conn = await real(url_id)
        execute = conn.execute

        def _execute(sql, params=()):
            if "MATCH" in sql:
                asked.append(params[0])
            return execute(sql, params)
        conn.execute = _execute
        return conn
    monkeypatch.setattr(db, "_base_of", _watched)
    await index_scan_pages("s9", PAGES)
    assert len(await search_scan_pages("s9", "Careers careers, CAREERS! \"cáreers\" " * 3)) == 1
    assert asked.pop() == '"Careers"*'
    await search_scan_pages("s9", " ".join(f"word{n}" for n in range(60)))
    assert asked.pop().count('"') == 2 * db.FTS_MAX_QUERY_WORDS
    await search_scan_pages("s9", "a." * 5000)
    assert len(asked.pop()) <= db.FTS_MAX_QUERY_CHARS + 2


@pytest_asyncio.fixture
async def client():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


@pytest.mark.anyio
async def test_search_endpoint(client):
    now = datetime.now(timezone.utc)
    await save_job(
        url_id="ftsapi", domain="x.com", client_ip="1.1.1.1",
        created_at=now, expires_at=now + timedelta(days=7),
        status="completed", meta={}, results={},
    )
    await index_scan_pages("ftsapi", PAGES)
    r = await client.get("/api/s/ftsapi/search", params={"q": "careers"})
    assert r.status_code == 200
    body = r.json()
    assert body["count"] == 1
    assert body["results"][0]["url"] == "http://x.com/careers"


@pytest.mark.anyio
async def test_a_null_character_is_no_error(client):
    now = datetime.now(timezone.utc)
    await save_job(url_id="ftsnull", domain="x.com", client_ip="1.1.1.1", created_at=now,
                   expires_at=now + timedelta(days=7), status="completed", meta={}, results={})
    await index_scan_pages("ftsnull", PAGES)
    for q, found in (("%00", 0), ("a%00b", 0), ("careers%00jobs", 1), ("%00careers", 1)):
        r = await client.get(f"/api/s/ftsnull/search?q={q}")
        assert (r.status_code, r.json()["count"]) == (200, found), q


@pytest.mark.anyio
async def test_half_a_surrogate_pair_is_refused_and_no_error(client):
    r = await client.post("/api/search", content=b'{"q": "\\ud800xyz"}', headers={"Content-Type": "application/json"})
    assert r.status_code == 422 and r.json()["detail"][0]["loc"] == ["body", "q"]


@pytest.mark.anyio
async def test_search_endpoint_unknown_scan_404(client):
    r = await client.get("/api/s/nope/search", params={"q": "x"})
    assert r.status_code == 404


@pytest.mark.anyio
async def test_search_endpoint_says_how_much_it_covers(client):
    # A scan whose index left pages out: the answer carries that, matches or not.
    now = datetime.now(timezone.utc)
    await save_job(
        url_id="ftscover", domain="x.com", client_ip="1.1.1.1",
        created_at=now, expires_at=now + timedelta(days=7), status="completed",
        meta={"pages_scraped": 1291, "pages_indexed": 600, "search_partial": True},
        results={},
    )
    await index_scan_pages("ftscover", PAGES)
    for q in ("careers", "absentword"):
        body = (await client.get("/api/s/ftscover/search", params={"q": q})).json()
        assert body["partial"] is True
        assert body["pages_indexed"] == 600 and body["pages_scraped"] == 1291


@pytest.mark.anyio
async def test_pages_indexed_by_an_older_version_are_deleted_with_their_scan(fresh_db):
    """Back on 2.4.1 and up again: migration 22, which writes down where each
    scan's pages are, had already run, so the scans indexed in between had
    none, and deleting one left its page text in the base."""
    import sqlite3
    await index_scan_pages("v3-scan", PAGES)
    con = sqlite3.connect(fresh_db)
    try:
        # What 2.4.1 writes: the pages, no range.
        con.executemany("INSERT INTO scan_pages_fts (text, url_id, timestamp, url) VALUES (?, ?, ?, ?)",
                        [("old secret page", "old-scan", "20200101000000", "http://x.com/a"),
                         ("old careers page", "old-scan", "20200101000000", "http://x.com/b")])
        con.commit()
    finally:
        con.close()
    await init_db(fresh_db)                      # the next start of the new version
    assert len(await search_scan_pages("old-scan", "page")) == 2
    await delete_job("old-scan")
    assert await search_scan_pages("old-scan", "page") == []
    con = sqlite3.connect(fresh_db)
    try:
        left = con.execute("SELECT COUNT(*) FROM scan_pages_fts WHERE url_id = 'old-scan'").fetchone()[0]
    finally:
        con.close()
    assert left == 0
    # The scan of the new version is untouched.
    assert len(await search_scan_pages("v3-scan", "careers")) == 1


@pytest.mark.anyio
async def test_a_start_with_nothing_to_catch_up_changes_nothing(fresh_db):
    await index_scan_pages("v3-scan", PAGES)
    await init_db(fresh_db)
    import sqlite3
    con = sqlite3.connect(fresh_db)
    try:
        assert con.execute("SELECT COUNT(*) FROM scan_pages_range").fetchone()[0] == 1
    finally:
        con.close()
