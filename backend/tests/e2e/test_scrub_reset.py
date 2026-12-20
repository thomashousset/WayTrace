"""Opening another scan resets the period, the selection and the highlight.

The time scrubber survived from one scan to the next: scrub scan A to 2014,
open scan B covering 2019-2024, and B opened with "Jan 2014", every row dimmed
and every rail count at 0. The scrubber became a period that filters; it, and
the values ticked in the table, still belong to the scan they were set on.
Opt-in: WT_E2E=1.
"""


def _job(uid, domain, first, last):
    return {"url_id": uid, "domain": domain, "status": "completed",
            "created_at": "2026-10-01T00:00:00", "expires_at": "2026-11-01T00:00:00",
            "results": {"emails": [{"value": f"x@{domain}", "first_seen": first,
                                    "last_seen": last, "occurrences": 1}]}}


def test_a_new_scan_opens_on_its_whole_span(live_server, page):
    page.goto(live_server + "/", wait_until="networkidle")
    page.evaluate("job => renderV2InLegacyView(job)", _job("a" * 24, "a.example", "2012-01", "2016-01"))
    page.evaluate("report2SetPeriod(2014, 2014)")
    page.locator("#r2-main .r2-row .r2-sel").first.click()
    assert page.evaluate("report2State.period") == {"from": 2014, "to": 2014}
    page.evaluate("job => renderV2InLegacyView(job)", _job("b" * 24, "b.example", "2019-01", "2024-01"))
    assert page.evaluate("report2State.period") is None
    assert page.evaluate("report2State.selected.size") == 0
    assert page.locator("#r2-main .r2-row").count() == 1
