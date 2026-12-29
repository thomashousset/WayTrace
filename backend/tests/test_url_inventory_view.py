"""The report shows the URL inventory, and two scans can be compared.

The inventory (meta.urls, GET /urls) and the comparison (GET /comparable,
GET /compare) had an API and no screen. What these tests pin down is the
wording, which must claim no more than the archive shows, and that every
filter goes to the server and to the address.
"""
import re
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
APP = (FRONTEND / "app.js").read_text(encoding="utf-8")
INDEX = (FRONTEND / "index.html").read_text(encoding="utf-8")


def _fn(name: str) -> str:
    m = re.search(r"^(?:async )?function " + re.escape(name) + r"\(", APP, re.M)
    return APP[m.start():APP.index("\n}\n", m.start())]


def _en(key: str) -> str:
    block = APP[APP.index("const I18N_EN"):]
    block = block[:block.index("\n};")]
    m = re.search(r"'" + re.escape(key) + r"':\s*\"((?:[^\"\\]|\\.)*)\"", block)
    assert m, key
    return m.group(1)


def test_the_inventory_is_a_view_of_the_report_kept_in_the_address():
    assert 'id="r2-vbtn-urls"' in INDEX and "report2SetView('urls')" in INDEX
    assert "['r2-vbtn-urls', 'urls']" in APP and "R2_VIEWS.some(" in _fn("_r2ReadUrlState")
    assert "_urlsWriteParams(p)" in _fn("_r2UrlQuery")
    read = _fn("_urlsReadParams")
    # What comes from the address is checked before it reaches a handler.
    assert "URL_STATES" in read and "URL_KINDS" in read and "URL_SORTS" in read
    # The words and the years are those of the bar, cut to what the API takes.
    params = _fn("_urlsParams")
    assert "_r2Words()" in params and "report2State.period" in params and "q.slice(0, 200)" in params


def test_every_filter_is_asked_of_the_server_with_its_cursor():
    params = _fn("_urlsParams")
    for name in ("'state'", "'kind'", "'status'", "'q'", "'from'", "'to'", "'sensitive'", "'sort'"):
        assert name in params, name
    fetch = _fn("_urlsFetch")
    assert "/urls?" in fetch and "params.set('cursor', _urls.next)" in fetch and "d.next_cursor" in fetch
    assert "seq !== _urls.seq" in fetch


def test_no_inventory_says_why():
    none = _fn("_urlsNone")
    for reason in ("disabled", "no_index", "old_index", "error", "not_completed", "not_recorded"):
        assert f"'{reason}'" in none
    assert "m.sampling === 'one_per_address'" in _fn("report2UrlsHTML")


def test_the_words_claim_no_more_than_the_archive_shows():
    # Never "deleted": an address not answering lately is not captured since.
    for key in ("urls.st.quiet", "urls.st.quiet_t", "urls.s.gone_quiet", "urls.st.removed_t"):
        assert "delet" not in _en(key).lower(), key
    assert "Not captured since" in _en("urls.st.quiet")
    # A redirect is said as one.
    tag = _fn("_urlStateTag")
    assert "u.removed_by === 'redirect'" in tag and "urls.st.redirect" in tag


def test_a_removed_address_shows_its_proof_side_by_side():
    row = _fn("_urlRow")
    assert "u.last_ok_capture_url" in row and "u.gone && u.gone.capture_url" in row
    # Links open in a new tab; the page itself asks archive.org for nothing.
    assert 'rel="noopener noreferrer"' in _fn("_urlLink")


def test_the_export_drawer_carries_the_inventory_with_its_filters():
    link = _fn("_exportHref")
    assert "'urls.csv'" in link and "'urls.txt'" in link and "_urlsParams().toString()" in link
    assert "['jsonl', 'JSON Lines', 'export.jsonl_d']" in APP


def test_compare_with_is_hidden_when_there_is_nothing_to_compare():
    body = _fn("_r2LoadComparable")
    assert "/comparable" in body and "menu.hidden = true" in body and "if (!scans.length) return;" in body
    assert "#/compare/${me}/" in body


def test_the_comparison_has_its_own_address():
    assert "'compare'" in APP[APP.index("const valid = new Set(["):APP.index("const valid = new Set([") + 300]
    assert 'id="view-compare"' in INDEX
    # Both ids decoded once, a broken escape making the address an unknown one.
    assert "loadCompare(ids[1], ids[2])" in APP
    assert "try { ids = parts.map(p => decodeURIComponent(p)); } catch (_) { view = 'notfound'; }" in APP


def test_an_absence_is_written_in_words_never_as_a_deletion():
    for key in ("not_reread", "reread_before", "reread_after", "newer_than_scan", "unknown", "not_listed"):
        said = _en("cmp.abs." + key)
        assert said and "delet" not in said.lower(), key
    assert _en("cmp.abs.not_reread") != _en("cmp.abs.reread_after")


def test_a_cut_list_is_asked_again_alone_up_to_a_thousand():
    body = _fn("compareAll")
    assert "'&category=' + encodeURIComponent(cat) + '&limit=1000'" in body


def test_the_removals_lead_the_transitions():
    assert "'live->removed'" in _fn("_cmpUrls")


def test_what_only_one_scan_read_is_folded_and_counted():
    # Fifty images "page not read again" opened the comparison: a difference of
    # reading, not of the site. They are the last line of their category.
    assert "'not_reread', 'not_listed'" in APP[APP.index("const CMP_SILENT"):][:80]
    table = _fn("_cmpTable")
    assert table.index("silent(c.appeared), urls, true") > table.index("_cmpRows('changed'")
    assert "{n}" in _en("cmp.silent") and "says nothing" in _en("cmp.silent")
    # The four counts of a category are columns, and each head sorts by its own.
    assert "cmpSort(${jsArg(k)})" in _fn("_cmpFindings") and "_cmp.sort === k" in _fn("cmpSort")
