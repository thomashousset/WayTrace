"""A Last-Event-ID that is not a number does not break the progress stream.

A client that reconnects to /api/jobs/{id}/stream sends back the id of the
last event it saw, and the numbering goes on from there. The header was
passed to int() as it came: "abc", an empty value or "1.5" answered 500.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from main import app
from store import store


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest_asyncio.fixture
async def finished_job():
    """A completed scan: its stream sends one event and ends."""
    await store._reset_for_tests()
    res = await store.create_job("stream-resume.example.com", client_ip="9.9.9.9")
    store._jobs[res["job_id"]].update(
        status="completed", progress=100, step="done", meta={"n": 1}, results={"emails": []})
    yield res["job_id"]
    await store._reset_for_tests()


async def _first_event(job_id, header):
    headers = {} if header is None else {"Last-Event-ID": header}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r = await client.get(f"/api/jobs/{job_id}/stream", headers=headers)
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("text/event-stream")
    return r.text.split("\n", 2)[:2]


@pytest.mark.anyio
@pytest.mark.parametrize("header", [
    "abc", "", "1.5", "-3", "0x10", "7 OR 1=1", "9" * 5000,
    "７".encode("utf-8"),      # a full-width digit, as bytes on the wire
    b"\xb2",                   # "²" in Latin-1: a digit to str.isdigit(), not to int()
])
async def test_a_last_event_id_that_is_not_ours_is_read_as_a_first_connection(finished_job, header):
    assert await _first_event(finished_job, header) == ["id: 1", "event: complete"]


@pytest.mark.anyio
@pytest.mark.parametrize("header, next_id", [(None, 1), ("0", 1), ("7", 8), ("41", 42)])
async def test_a_numeric_last_event_id_still_resumes_the_numbering(finished_job, header, next_id):
    assert await _first_event(finished_job, header) == [f"id: {next_id}", "event: complete"]
