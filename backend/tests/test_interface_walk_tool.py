"""tools/e2e, as far as it can be checked without a browser: its journeys load,
say what they do, and ask for states the offline instance has."""
import importlib.util
import inspect
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def bench():
    folder = str(ROOT / "tools" / "e2e")
    sys.path.insert(0, folder)
    try:
        spec = importlib.util.spec_from_file_location("bench", ROOT / "tools" / "e2e" / "bench.py")
        module = sys.modules["bench"] = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.gather(ROOT)
        yield module
    finally:
        sys.path.remove(folder)
        sys.modules.pop("bench", None)


def test_every_journey_says_what_it_does_and_where(bench):
    offline = (ROOT / "tools" / "capture" / "offline.py").read_text(encoding="utf-8")
    assert f"STATES = {bench.STATES!r}".replace("'", '"') in offline
    assert len(bench.JOURNEYS) > 40
    for one in bench.JOURNEYS:
        assert inspect.getdoc(one.walk), f"{one.name} has no line for --list"
        assert one.state in bench.STATES, one.name
        assert set(one.sizes) <= set(bench.SIZES) and set(one.langs) <= {"en", "fr"}, one.name


def test_the_short_run_is_short_and_plays_both_sizes_and_languages(bench):
    class Options:
        only, essential, viewport, lang = None, True, "both", "all"
    turns = bench.plan(Options)
    assert 10 <= len(turns) <= 45
    assert {t.size for t in turns} == {"desktop", "phone"} and {t.lang for t in turns} == {"en", "fr"}
    assert len({(t.journey.name, t.size) for t in turns}) == len(turns)


def test_a_name_can_be_asked_for_or_left_out(bench):
    class Options:
        only, essential, viewport, lang = "scope,!archive", False, "desktop", "en"
    names = {t.journey.name for t in bench.plan(Options)}
    assert "scope-choices" in names and not [n for n in names if "archive" in n or "scope" not in n]


def test_a_preload_is_sent_before_any_script_of_the_page(bench):
    import bidi
    for said in ("unhandledrejection", "securitypolicyviolation", "elementFromPoint"):
        assert said in bidi.PRELOAD
    assert bidi.KEYS["Enter"] == "\ue007" and len({v for v in bidi.KEYS.values()}) == len(bidi.KEYS)
