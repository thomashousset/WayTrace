"""A value no file can hold costs that value, not the report.

JSON written in a page can hold numbers and characters that JSON itself, or
UTF-8, refuses to write: 1e999, NaN, half of a surrogate pair. One token with
"exp":1e999 made the whole report unreadable in a browser, and half an emoji
in the name of a company was an error 500 on the CSV and HTML exports.
"""
import base64
import json
from datetime import datetime, timedelta, timezone

import pytest
from httpx import ASGITransport, AsyncClient

import db
from routers.scan import _live_preview
from services.extractor.captures import pack_table, table_json
from services.extractor.finalize import extract_all, new_accum, process_page
from store import store


def _token(payload: str) -> str:
    head, body = (base64.urlsafe_b64encode(p.encode()).rstrip(b"=").decode()
                  for p in ('{"alg":"HS256","typ":"JWT"}', payload))
    return f"{head}.{body}.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"


HOSTILE = f"""<html><body><p>{_token('{"sub":"42","exp":1e999,"iat":NaN,"name":"a' + chr(92) + 'udfff"}')}</p>
<p>{_token('{"x":' + '[' * 900 + '1e999' + ']' * 900 + '}')}</p>
<script type="application/ld+json">{{"@type":"Organization","name":"Acme \\ud83d","url":"https://acme.fr/",
"address":{{"@type":"PostalAddress","streetAddress":"1 rue \\ud800","addressLocality":"Paris","postalCode":"75001"}}}}</script>
</body></html>"""
PAGE = {"timestamp": "20200301000000", "url": "http://acme.fr/", "html": HOSTILE}


def _strict(text):
    def refuse(name):
        raise AssertionError(f"{name} is not JSON")
    return json.loads(text, parse_constant=refuse)


@pytest.mark.asyncio
async def test_the_report_and_every_export_are_written(tmp_path):
    results = extract_all([dict(PAGE)], "acme.fr")
    assert len(results["jwt_tokens"]) == 2 and results["organizations"] and results["addresses"]
    claims = next(t["claims"] for t in results["jwt_tokens"] if t["claims"].get("sub") == "42")
    assert claims["exp"] is None
    from main import app
    await store._reset_for_tests()
    await db.init_db(str(tmp_path / "wt.db"))
    now = datetime.now(timezone.utc)
    await db.save_job(url_id="h", domain="acme.fr", client_ip=None, created_at=now, completed_at=now,
                      expires_at=now + timedelta(days=1), status="completed", meta={"domain": "acme.fr"}, results=results)
    async with AsyncClient(transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="http://localhost") as c:
        answers = {p: await c.get("/api/s/h" + p) for p in ("", "/export.json", "/export.jsonl", "/export.csv", "/export.html")}
    db._db_path = None
    assert {p: r.status_code for p, r in answers.items()} == dict.fromkeys(answers, 200)
    _strict(answers[""].text), _strict(answers["/export.json"].text)
    for line in answers["/export.jsonl"].text.splitlines():
        _strict(line)
    assert "Acme" in answers["/export.csv"].text


def test_so_is_the_preview_of_a_running_scan():
    accum = new_accum()
    process_page(dict(PAGE), "acme.fr", accum, None)
    text = json.dumps(_live_preview(accum, None), allow_nan=False, ensure_ascii=False)
    assert "Acme" in text and text.encode("utf-8")


def test_an_address_no_file_can_hold_does_not_keep_a_scan_from_being_saved():
    """Raised while the scan was being saved, it left it in the queue for good."""
    table = [["20120101000000", "http://acme.fr/\ud800", None]]
    assert json.loads(table_json(pack_table(table)))[0][0] == "20120101000000"
