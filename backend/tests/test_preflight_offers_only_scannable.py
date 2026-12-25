"""The scope picker only offers captures a scan request accepts back.

A domain has twelve archived pages whose Arabic titles reached the archive as
runs of U+FFFD, percent-encoded: URLs of more than 2048 characters. The
preflight listed them, the picker put two of them in a selection of 481
pages, and POST /api/scan refused the whole request with a 422 ("url must
be a plain http(s) URL") instead of scanning the 479 others.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from models import JobCreate, snapshot_url_problem
from routers.scan import _assemble_preflight

_LONG = "http://www.aca.ministere.example/index.php/" + "%EF%BF%BD" * 240
_DOTS = "http://ministere.example/a/../../web/2020/http://elsewhere.example/"


def _snap(ts: str, url: str) -> dict:
    return {"timestamp": ts, "url": url, "mimetype": "text/html", "digest": f"D{ts}"}


def _offered(resp) -> list[dict]:
    return [{"timestamp": s.timestamp, "url": s.url}
            for g in resp.path_groups for s in g.snapshots]


def test_the_rule_names_what_a_scan_refuses():
    assert len(_LONG) > 2048
    assert snapshot_url_problem(_LONG) == "url must be a plain http(s) URL"
    assert snapshot_url_problem(_DOTS) == "url must not contain a '..' path segment"
    assert snapshot_url_problem("http://ministere.example/") is None


def test_refused_captures_are_not_offered_and_the_rest_scans():
    snaps = [
        _snap("20200101000000", "http://ministere.example/"),
        _snap("20200102000000", _LONG),
        _snap("20200103000000", "http://ministere.example/contact"),
        _snap("20200104000000", _DOTS),
    ]
    resp = _assemble_preflight(snaps, "ministere.example")

    offered = _offered(resp)
    assert {s["url"] for s in offered} == {"http://ministere.example/", "http://ministere.example/contact"}
    # Everything offered goes back through the scan request's own validation.
    JobCreate(domain="ministere.example", selected_snapshots=offered)
