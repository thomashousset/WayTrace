"""Tests for url_id generation."""
import re

from services.ids import generate_url_id


def test_url_id_is_24_url_safe_chars():
    uid = generate_url_id()
    assert len(uid) == 24
    assert re.fullmatch(r"[A-Za-z0-9_-]+", uid), uid


def test_url_id_is_unique_over_2000_calls():
    ids = {generate_url_id() for _ in range(2000)}
    assert len(ids) == 2000


def test_url_id_never_starts_with_a_dash(monkeypatch):
    """One id in 64 did, and a command line took it for an option."""
    import secrets
    drawn = iter(["-GAHJeP4bCnRzRFSrHgmENVG", "AGAHJeP4bCnRzRFSrHgmENVG"])
    monkeypatch.setattr(secrets, "token_urlsafe", lambda n: next(drawn))
    assert generate_url_id() == "AGAHJeP4bCnRzRFSrHgmENVG"
    monkeypatch.undo()
    assert not any(generate_url_id().startswith("-") for _ in range(2000))
