"""Shared test fixtures."""
import atexit
import ipaddress
import os
import shutil
import socket
import tempfile

import pytest

# ---------------------------------------------------------------------------
# Scratch paths
# ---------------------------------------------------------------------------
# Set before anything imports `config`: the settings singleton reads the
# environment once, main.py opens its log file while it is being imported and
# services/cdx.py picks its cache directory at import too. Left to their
# defaults all three land in the repository (the log alone grew by megabytes
# per run). Assigned rather than setdefault: a DATABASE_URL exported in the
# developer's shell must not point the suite at a real database.
_SCRATCH = tempfile.mkdtemp(prefix="waytrace-tests-")
atexit.register(shutil.rmtree, _SCRATCH, ignore_errors=True)
os.environ["DATABASE_URL"] = os.path.join(_SCRATCH, "waytrace.db")
os.environ["LOG_DIR"] = os.path.join(_SCRATCH, "logs")
os.environ["CDX_CACHE_DIR"] = os.path.join(_SCRATCH, "cdx-cache")
# The machine-wide archive.org lock (services/archive_lock.py) has a second
# file in the temporary directory, shared by every process of the user: two
# suites run at once took turns on it and their timed tests failed.
os.environ["WAYTRACE_LOCK_DIR"] = _SCRATCH
# The command line asks a WayTrace server of this machine (127.0.0.1:8000)
# which database it works in: never one the developer happens to be running.
os.environ["WAYTRACE_SERVER_URL"] = "off"

# A client that honours these would reach the outside through a proxy listening
# on loopback, which the guard below has to allow. Dropping them also makes the
# suite behave the same behind a proxy and on a CI runner.
for _var in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
    os.environ.pop(_var, None)
    os.environ.pop(_var.lower(), None)


# ---------------------------------------------------------------------------
# Network guard
# ---------------------------------------------------------------------------
# No test may reach a real host. A scan that escapes its stub sends requests to
# archive.org in the name of whoever runs the suite, and nothing used to show
# it: the pipeline counts the failure as one more unreachable page and the test
# stays green.
#
# The guard sits in Python's socket module, installed for the whole session
# (collection included): resolving or connecting to anything but loopback
# raises. Unix sockets and loopback stay open because tests may start local
# servers. Code that opens sockets from C (uvloop, c-ares) would not pass
# through here; the suite runs on the stock asyncio loop with aiohttp's
# threaded resolver, and tests/test_network_guard.py checks that both aiohttp
# and httpx are caught.

class NetworkBlockedError(RuntimeError):
    """A test tried to resolve or reach a host other than loopback.

    Deliberately not an OSError: the application handles those as an ordinary
    network failure, which is how real attempts went unnoticed.
    """


# Every refused attempt since the last test finished. Appended from executor
# threads too (asyncio resolves names in one), hence a plain list.
_blocked: list[str] = []

_real_connect = socket.socket.connect
_real_connect_ex = socket.socket.connect_ex
_real_sendto = socket.socket.sendto
_real_getaddrinfo = socket.getaddrinfo
_real_gethostbyname = socket.gethostbyname
_real_gethostbyname_ex = socket.gethostbyname_ex


def _is_loopback(host) -> bool:
    if host is None:
        return True   # getaddrinfo(None, port): the wildcard a server binds to
    if isinstance(host, (bytes, bytearray)):
        host = bytes(host).decode("ascii", "replace")
    host = str(host).lower()
    if host in ("", "localhost"):
        return True
    try:
        ip = ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        return False  # a name: resolving it is already the leak
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return ip.is_loopback


def _refuse(action: str, host, port=None) -> None:
    if isinstance(host, (bytes, bytearray)):
        host = bytes(host).decode("ascii", "replace")
    target = f"{host}:{port}" if port is not None else str(host)
    _blocked.append(f"{action} {target}")
    raise NetworkBlockedError(
        f"network access is blocked in tests: tried to {action} {target}. "
        "Only loopback and Unix sockets are allowed; replace the call with a "
        "test double (see tests/conftest.py)."
    )


def _check_address(sock, address, action: str) -> None:
    # Only IP sockets carry a (host, port, ...) tuple; a Unix socket's address
    # is a path and passes through.
    if sock.family in (socket.AF_INET, socket.AF_INET6) and isinstance(address, tuple) and address:
        if not _is_loopback(address[0]):
            _refuse(action, address[0], address[1] if len(address) > 1 else None)


def _guarded_connect(self, address):
    _check_address(self, address, "connect to")
    return _real_connect(self, address)


def _guarded_connect_ex(self, address):
    _check_address(self, address, "connect to")
    return _real_connect_ex(self, address)


def _guarded_sendto(self, data, *args):
    # sendto(data, address) or sendto(data, flags, address): a datagram needs
    # no connect() first, so it gets the same check.
    if args:
        _check_address(self, args[-1], "send to")
    return _real_sendto(self, data, *args)


def _guarded_getaddrinfo(host, port, *args, **kwargs):
    if not _is_loopback(host):
        _refuse("resolve", host, port)
    return _real_getaddrinfo(host, port, *args, **kwargs)


def _guarded_gethostbyname(hostname):
    if not _is_loopback(hostname):
        _refuse("resolve", hostname)
    return _real_gethostbyname(hostname)


def _guarded_gethostbyname_ex(hostname):
    if not _is_loopback(hostname):
        _refuse("resolve", hostname)
    return _real_gethostbyname_ex(hostname)


socket.socket.connect = _guarded_connect
socket.socket.connect_ex = _guarded_connect_ex
socket.socket.sendto = _guarded_sendto
socket.getaddrinfo = _guarded_getaddrinfo
socket.gethostbyname = _guarded_gethostbyname
socket.gethostbyname_ex = _guarded_gethostbyname_ex


@pytest.fixture(autouse=True)
def network_guard():
    """Fail the test that reached for the network.

    Raising at the socket is not enough on its own: a scan runs in a background
    task whose errors the application absorbs, so the refusal would be logged
    and the test would still pass. The attempts are therefore recorded and
    turned into a failure here, naming every host that was asked for.

    Yields the list of refused attempts. A test that provokes one on purpose
    (tests/test_network_guard.py) clears it before returning."""
    yield _blocked
    if _blocked:
        attempts = "; ".join(_blocked)
        _blocked.clear()
        pytest.fail(
            "network access attempted during this test, or by work the previous "
            f"one left running: {attempts}", pytrace=False)


def pytest_sessionfinish(session):
    # Attempts refused outside any test (at import during collection, or by a
    # thread that outlived the last test) have no test left to fail: fail the
    # run instead.
    if _blocked and session.exitstatus == pytest.ExitCode.OK:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


def pytest_terminal_summary(terminalreporter):
    if _blocked:
        terminalreporter.section("network guard")
        terminalreporter.line(
            "refused outside any test: " + "; ".join(_blocked), red=True)


@pytest.fixture(autouse=True)
def _test_client_hosts(monkeypatch):
    """The app only answers to its own names (Host check in main.py). The two
    in-memory clients used across the suite introduce themselves as "test"
    (httpx, base_url="http://test") and "testserver" (Starlette's TestClient),
    so both are declared here once instead of in every file. A test about the
    check itself sets settings.allowed_hosts to what it needs."""
    from config import settings
    monkeypatch.setattr(settings, "allowed_hosts", "test,testserver")


@pytest.fixture(autouse=True)
def _reset_archive_singletons():
    """The circuit breaker (archive_health) and the adaptive rate governor
    (archive_rate) are process-wide singletons. Reset them around every test so
    one test's tripped breaker or lowered rate can never leak into the next
    (which otherwise makes is_hard_block() skip pages or create_scan return 503)."""
    from services import archive_health as _ah, archive_rate as _ar

    def _clear():
        _ar.reset()
        with _ah._lock:
            _ah._fails.clear()
            _ah._recent.clear()
            _ah._hard_fails.clear()
            _ah._refused_answers.clear()
            _ah._latencies.clear()
            _ah._open_until = 0.0
            _ah._tripped_hard = False
            _ah._hard_streak = 0
            _ah._last_hard_trip_at = 0.0
            _ah._last_hard_pause = 0.0
            _ah._last_latency = 0.0
            _ah._last_latency_at = 0.0
            _ah._index_fails.clear()
            _ah._index_open_until = 0.0
            _ah._index_timeouts_total = 0
            _ah._last_success_at = 0.0
        from services import archive_events as _ae
        _ae.reset_state_for_tests()
        from services import refusals as _rf
        _rf.reset_state_for_tests()
        # What the index client remembers between two calls: the requests in
        # flight and the failures it does not ask about again.
        from services import cdx as _cdx
        _cdx.reset_state_for_tests()

    _clear()
    yield
    _clear()
