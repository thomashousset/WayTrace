"""The suite cannot reach a real host (the guard lives in conftest.py).

Before it, seven API tests started real scans and asked archive.org about
third-party domains on every run. The failures were absorbed by the pipeline,
so nothing was red and nobody knew.

The targets used here can never answer: `.invalid` is a reserved top-level
domain (RFC 2606) and 192.0.2.0/24 is the documentation range (RFC 5737). Even
with the guard broken, these tests would not reach a real site.
"""
import os
import socket
import subprocess
import sys
import textwrap
from pathlib import Path

import aiohttp
import httpx
import pytest

from tests.conftest import NetworkBlockedError

EXTERNAL_NAME = "guard-probe.invalid"
EXTERNAL_IP = "192.0.2.1"


def _acknowledge(network_guard, expected):
    """These tests provoke the guard on purpose: check what it recorded, then
    clear it, or the fixture would (rightly) fail them at teardown."""
    try:
        assert network_guard == expected
    finally:
        network_guard.clear()


# --- what is refused ---------------------------------------------------------

def test_resolving_an_external_name_is_refused(network_guard):
    with pytest.raises(NetworkBlockedError, match=r"resolve guard-probe\.invalid:443"):
        socket.getaddrinfo(EXTERNAL_NAME, 443)
    with pytest.raises(NetworkBlockedError, match=r"resolve guard-probe\.invalid"):
        socket.gethostbyname(EXTERNAL_NAME)
    _acknowledge(network_guard, [f"resolve {EXTERNAL_NAME}:443", f"resolve {EXTERNAL_NAME}"])


def test_connecting_to_an_external_address_is_refused(network_guard):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        with pytest.raises(NetworkBlockedError, match=r"connect to 192\.0\.2\.1:443"):
            sock.connect((EXTERNAL_IP, 443))
        with pytest.raises(NetworkBlockedError, match=r"connect to 192\.0\.2\.1:443"):
            sock.connect_ex((EXTERNAL_IP, 443))
    _acknowledge(network_guard, [f"connect to {EXTERNAL_IP}:443"] * 2)


def test_connecting_by_name_is_refused(network_guard):
    """connect() resolves a host name itself, in C, without getaddrinfo."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        with pytest.raises(NetworkBlockedError, match=r"guard-probe\.invalid:80"):
            sock.connect((EXTERNAL_NAME, 80))
    _acknowledge(network_guard, [f"connect to {EXTERNAL_NAME}:80"])


def test_sending_a_datagram_to_an_external_address_is_refused(network_guard):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        with pytest.raises(NetworkBlockedError, match=r"send to 192\.0\.2\.1:53"):
            sock.sendto(b"x", (EXTERNAL_IP, 53))
    _acknowledge(network_guard, [f"send to {EXTERNAL_IP}:53"])


# --- the two HTTP clients the project uses ----------------------------------

@pytest.mark.asyncio
async def test_an_aiohttp_request_is_refused(network_guard):
    """aiohttp is what the scanner talks to archive.org with."""
    async with aiohttp.ClientSession() as session:
        with pytest.raises(NetworkBlockedError, match=r"guard-probe\.invalid"):
            await session.get(f"http://{EXTERNAL_NAME}/")
        with pytest.raises(NetworkBlockedError, match=r"192\.0\.2\.1"):
            await session.get(f"http://{EXTERNAL_IP}/")
    _acknowledge(network_guard, [f"resolve {EXTERNAL_NAME}:80", f"connect to {EXTERNAL_IP}:80"])


def test_an_httpx_request_is_refused(network_guard):
    with httpx.Client() as client:
        with pytest.raises(NetworkBlockedError, match=r"guard-probe\.invalid"):
            client.get(f"http://{EXTERNAL_NAME}/")
    _acknowledge(network_guard, [f"resolve {EXTERNAL_NAME}:80"])


@pytest.mark.asyncio
async def test_an_async_httpx_request_is_refused(network_guard):
    async with httpx.AsyncClient() as client:
        with pytest.raises(NetworkBlockedError, match=r"guard-probe\.invalid"):
            await client.get(f"http://{EXTERNAL_NAME}/")
    _acknowledge(network_guard, [f"resolve {EXTERNAL_NAME}:80"])


def test_proxy_variables_are_dropped():
    """A proxy on loopback is the one way out the guard cannot see."""
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        assert name not in os.environ
        assert name.lower() not in os.environ


# --- what stays allowed ------------------------------------------------------

def test_loopback_still_works(network_guard):
    """Tests may start a local server and talk to it."""
    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]
        assert socket.getaddrinfo("127.0.0.1", port)
        assert socket.getaddrinfo("localhost", port)
        with socket.create_connection(("127.0.0.1", port), timeout=5) as client:
            peer, _ = server.accept()
            with peer:
                client.sendall(b"ping")
                assert peer.recv(4) == b"ping"
    assert network_guard == []


def test_unix_sockets_are_not_checked(network_guard, tmp_path):
    """A Unix socket's address is a path, not a host: the call goes straight to
    the kernel, whose own error (an OSError, which the guard's is not) proves
    it got there. socketpair() is used because some sandboxes forbid creating
    a Unix socket any other way, and asyncio needs it to work regardless."""
    left, right = socket.socketpair()
    with left, right:
        if left.family != getattr(socket, "AF_UNIX", None):
            pytest.skip("socketpair() is not a Unix socket on this platform")
        with pytest.raises(OSError):
            left.connect(str(tmp_path / "nobody-listens"))
    assert network_guard == []


# --- a refusal the code swallows still fails the run -------------------------
# The application absorbs network errors (a scan is a background task), so the
# guard cannot rely on its exception reaching the test. These run a throwaway
# suite under the real conftest.py and look at pytest's verdict.

def _run_inner_suite(tmp_path, test_source):
    (tmp_path / "conftest.py").write_text(
        Path(__file__).with_name("conftest.py").read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / "test_inner.py").write_text(textwrap.dedent(test_source), encoding="utf-8")
    # Its own (empty) configuration, so pytest does not go looking for one in
    # the directories above the temporary folder.
    (tmp_path / "pytest.ini").write_text(
        "[pytest]\nasyncio_default_fixture_loop_scope = function\n", encoding="utf-8")
    backend = str(Path(__file__).resolve().parents[1])
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(tmp_path)],
        cwd=str(tmp_path), env={**os.environ, "PYTHONPATH": backend},
        capture_output=True, text=True, timeout=120,
    )


def test_a_test_that_swallows_the_refusal_still_fails(tmp_path):
    result = _run_inner_suite(tmp_path, """
        import socket

        def test_swallows():
            try:
                socket.getaddrinfo("swallowed.invalid", 443)
            except Exception:
                pass

        def test_clean():
            assert True
    """)
    out = result.stdout + result.stderr
    assert result.returncode == 1, out
    assert "2 passed, 1 error" in out, out
    assert "network access attempted during this test" in out, out
    assert "resolve swallowed.invalid:443" in out, out


def test_a_refusal_outside_any_test_still_fails_the_run(tmp_path):
    result = _run_inner_suite(tmp_path, """
        import socket
        import pytest

        @pytest.fixture(scope="session", autouse=True)
        def late():
            yield
            try:
                socket.getaddrinfo("late.invalid", 443)
            except Exception:
                pass

        def test_clean():
            assert True
    """)
    out = result.stdout + result.stderr
    assert result.returncode == 1, out
    assert "refused outside any test: resolve late.invalid:443" in out, out
