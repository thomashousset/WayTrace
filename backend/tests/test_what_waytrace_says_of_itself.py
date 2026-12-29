"""What WayTrace says of itself, held against what it does.

The legal page said that the domain typed was "never sent to the server": it
is the first thing the scope page sends. It named two things kept out of six,
and a depth announced "every archived page". Nobody runs a sentence, so the
ones that carry a figure or a promise are read here, in both languages, and
compared with the code. A text that has to change with a setting fails here
when the setting moves.
"""
import inspect
import re
from pathlib import Path

import pytest

import db
from config import APP_VERSION, ARCHIVE_RATE_HARD_CAP, Settings
from services import archive_events, cdx, favicon_hash, runtime_config
from services.extractor import registry

ROOT = Path(__file__).resolve().parents[2]
FRONTEND = ROOT / "frontend"
APP = (FRONTEND / "app.js").read_text(encoding="utf-8")
INDEX = (FRONTEND / "index.html").read_text(encoding="utf-8")
READMES = ("README.md", "README.fr.md")


def _doc(name: str) -> str:
    """A document on one line, so that a sentence is found wherever it wraps."""
    return " ".join((ROOT / name).read_text(encoding="utf-8").split())


def _english(key: str) -> str:
    """The English text of a key: in the dictionary, else written in the page."""
    found = re.search(rf"'{re.escape(key)}': \"((?:[^\"\\]|\\.)*)\"", APP[:APP.index("const I18N = {")])
    if found:
        return found.group(1)
    return " ".join(re.search(rf'data-i18n(?:-html)?="{re.escape(key)}"[^>]*>(.*?)</(?:p|li|h2|small)>', INDEX, re.S).group(1).split())


def _french(key: str) -> str:
    return re.search(rf"'{re.escape(key)}': [\"'](.*)[\"'],\n", APP[APP.index("const I18N = {"):]).group(1)


def _both(key: str) -> tuple[str, str]:
    return _english(key), _french(key)


def _figures(text: str) -> list[int]:
    return [int(n) for n in re.findall(r"\d+", re.sub(r"<[^>]*>", "", text))]


DEFAULTS = Settings(_env_file=None)


# --- the legal page ----------------------------------------------------------

def test_the_legal_page_says_that_the_domain_is_sent():
    for text, sent in zip(_both("legal.p6"), ("The domain you type is sent to this server", "Le domaine que vous tapez est envoyé à ce serveur")):
        assert text.startswith(sent)
    for text in _both("legal.p6browser"):
        assert "domain you typed" not in text and "domaine saisi" not in text


def test_the_legal_page_gives_the_figures_of_the_code():
    for text in _both("legal.p6b"):
        assert _figures(text) == [db.FTS_MAX_PAGES]
    days = cdx._CACHE_MAX_AGE_SECONDS // 86400
    for text in _both("legal.p6index"):
        assert _figures(text) == [days]
    kept = inspect.signature(archive_events.purge).parameters["older_than_days"].default
    for text in _both("legal.p6log"):
        assert _figures(text) == [kept]
    for text in _both("legal.p6keep"):
        assert _figures(text) == [DEFAULTS.scan_retention_days]


def test_the_legal_page_has_a_line_for_the_address_kept_with_a_scan():
    assert "client_ip TEXT" in db.SCHEMA_SQL
    english, french = _both("legal.p6b")
    assert "the IP address it was asked from" in english and "l'adresse IP d'où il a été demandé" in french


def test_the_legal_page_names_the_pages_kept_on_disk_and_that_it_is_a_choice():
    assert DEFAULTS.page_cache_enabled is False
    english, french = _both("legal.p6pages")
    assert english.startswith("Only if whoever runs this instance has turned it on")
    assert french.startswith("Seulement si la personne qui exploite cette instance l'a activé")


def test_what_stays_in_the_browser_is_what_the_legal_page_lists():
    """A key added to the browser's storage has to be looked at here: is it one
    of the things legal.p6browser names?"""
    scripts = "".join(p.read_text(encoding="utf-8") for p in sorted(FRONTEND.glob("*.js"))) + INDEX
    keys = set(re.findall(r"localStorage\.(?:set|get|remove)Item\('(\w+)'", scripts))
    assert keys == {"wt_theme", "wt_theme_pref", "wt_theme_vars", "wt_theme_vars_v2", "wt_lang", "wt_scope_custom", "wt_scope_depth"}
    english, french = _both("legal.p6browser")
    assert "the depth last chosen for a scan" in english and "la dernière profondeur choisie pour un scan" in french
    # And the two that name their key: the display, the case file of a domain.
    assert "const KEY = 'wt_display';" in scripts and "const key = 'wt_case:' + String(domain" in scripts
    assert "sessionStorage" not in scripts and "document.cookie" not in scripts


def test_no_page_of_this_build_sends_to_a_section_it_does_not_have():
    assert "(see Contact)" not in INDEX and "(voir Contact)" not in APP


# --- the scope page ------------------------------------------------------------

def _ladder() -> tuple[list, dict]:
    """(captures a year of each step, None for all of them; the step of each depth)."""
    return ([None if n == "Infinity" else int(n) for n in re.findall(r"perYear: (\w+),", APP)],
            {key: int(idx) for key, idx in re.findall(r"\{ key: '(\w+)', idx: (\d) \}", APP)})


def test_the_depths_say_how_many_captures_a_year_they_take():
    ladder, steps = _ladder()
    for depth in ("quick", "standard"):
        for text in _both(f"scope.depth.{depth}_d"):
            assert _figures(text) == [ladder[steps[depth]]]
    assert ladder[steps["full"]] is None


# --- the version ------------------------------------------------------------------

def test_the_version_is_the_same_everywhere():
    assert re.search(r"^## v(\S+)$", (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"), re.M).group(1) == APP_VERSION
    # The page of changes and the badge of the home page, by minor version.
    assert re.search(r"const CHANGELOG_NOTES = \[\s*\{ v: '([\d.]+)'", APP).group(1) == APP_VERSION.rsplit(".", 1)[0]
    assert f'"tool_version":"{APP_VERSION}"' in (ROOT / "docs" / "SCHEMA.md").read_text(encoding="utf-8")


def test_the_changelog_names_the_last_migration():
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    entry = text[text.index(f"## v{APP_VERSION}"):]
    entry = entry[:entry.index("\n## v", 5)]
    named = re.findall(r"[Mm]igrations? \(?(?:\d+ (?:to|and) )?(\d+)", " ".join(entry.split()))
    if "there is no database migration" in " ".join(entry.split()):
        # Then the last one is that of an earlier release.
        named = re.findall(r"[Mm]igrations? \(?(?:\d+ (?:to|and) )?(\d+)", " ".join(text.split()))
    hosted = set()
    assert named and max(map(int, named)) == max(number for number, _ in db.MIGRATIONS if number not in hosted)


def test_the_page_of_changes_says_as_much_in_both_languages():
    block = APP[APP.index("const CHANGELOG_NOTES = ["):]
    first = block[:block.index("\n  { v:", 40)]
    french, english = first.split("], en: [")
    assert french.count('\n      "') == english.count('\n      "') > 3


# --- the settings ---------------------------------------------------------------------

def _shown(value) -> str:
    return "" if value == "" else str(int(value)) if isinstance(value, bool) else str(value)


def test_the_env_example_shows_the_defaults():
    written = dict(re.findall(r"^([A-Z][A-Z0-9_]*)=([^#\n]*)", (ROOT / ".env.example").read_text(encoding="utf-8"), re.M))
    for name, value in written.items():
        default = getattr(DEFAULTS, name.lower())
        value = value.strip()
        same = value == _shown(default) or (isinstance(default, bool) and value == str(default).lower())
        assert same or float(value) == float(default), (name, value, default)


@pytest.mark.parametrize("name", READMES)
def test_the_readme_gives_the_defaults_and_the_limit(name):
    text = (ROOT / name).read_text(encoding="utf-8")
    rows = dict(re.findall(r"^\| `([A-Z_]+)` \| `?([^|`]*?)`? \|", text, re.M))
    assert len(rows) > 8
    for key in ("MAX_CONCURRENT_SCRAPES", "ARCHIVE_GLOBAL_CONCURRENCY", "ARCHIVE_RATE_MIN", "ARCHIVE_RATE_MAX",
                "HOSTED_SNAPSHOT_CEILING", "SCAN_TIMEOUT_SECONDS", "SCAN_RETENTION_DAYS"):
        assert int(rows[key]) == getattr(DEFAULTS, key.lower()), key
    assert f"{ARCHIVE_RATE_HARD_CAP} " in re.search(r"^\| `ARCHIVE_RATE_MAX`.*$", text, re.M).group(0)


@pytest.mark.parametrize("name", READMES)
def test_what_the_readme_says_is_set_in_env_only_is_not_on_the_settings_page(name):
    text = _doc(name)
    told = text[text.index("`#/config`"):]
    told = told[:told.index("## ")]
    named = {n.lower() for n in re.findall(r"`([A-Z][A-Z_]+)`", told)}
    assert len(named) > 5 and named <= set(Settings.model_fields)
    assert not named & set(runtime_config.TUNABLES), "on the Settings page after all"


def test_the_three_personal_categories_are_the_ones_named():
    personal = {spec.name for spec in registry.REGISTRY.values() if spec.personal}
    for name in READMES:
        row = re.search(r"^\| `PERSONAL_DATA_CATEGORIES`.*$", (ROOT / name).read_text(encoding="utf-8"), re.M).group(0)
        assert personal <= set(re.findall(r"`(\w+)`", row))


# --- the documents ---------------------------------------------------------------------

def test_the_documents_give_the_figures_of_the_code():
    from services import archive_health, archive_rate, refusals
    from models import JobCreate
    architecture, security = _doc("docs/ARCHITECTURE.md"), _doc("SECURITY.md")
    assert f"{ARCHIVE_RATE_HARD_CAP} requests in any minute" in architecture
    assert f"and {archive_rate.INDEX_PER_MINUTE} in any minute" in architecture and archive_rate.INDEX_AT_ONCE == 2
    assert (refusals._PAUSE_SECONDS, archive_health._REFUSED_ANSWERS_THRESHOLD, archive_health._REFUSED_ANSWERS_ANY,
            archive_health._REFUSED_COOLDOWN) == (15.0, 3, 5, 900)
    assert ("back for fifteen seconds. Three in a row on different addresses, or five on any" in architecture
            and "the pause starts at 15 minutes" in architecture)
    index, refused = cdx._CACHE_MAX_AGE_SECONDS // 86400, inspect.signature(archive_events.purge).parameters["older_than_days"].default
    assert f"stays {index} days at most" in security and f"refused is kept {refused} days" in security
    longest = next(m.max_length for m in JobCreate.model_fields["selected_snapshots"].metadata if hasattr(m, "max_length"))
    assert f"at most {longest}" in _doc("docs/API.md")


@pytest.mark.parametrize("name,start", [("README.md", "## What is sent, what is kept"),
                                        ("README.fr.md", "## Ce qui est envoyé, ce qui est conservé")])
def test_the_readme_gives_the_figures_of_what_is_sent_and_kept(name, start):
    text = _doc(name)
    said = text[text.index(start) + len(start):]
    said = said[:said.index(" ## ")]
    assert _figures(said) == [favicon_hash._MAX_FAVICONS, db.FTS_MAX_PAGES, DEFAULTS.scan_retention_days,
                              cdx._CACHE_MAX_AGE_SECONDS // 86400,
                              inspect.signature(archive_events.purge).parameters["older_than_days"].default]


@pytest.mark.parametrize("name", READMES)
def test_the_readme_gives_the_depths_of_the_interface(name):
    a_year = [int(n) for n in re.findall(r"^\| [^|]+ \| (\d+) (?:a year|par an)", (ROOT / name).read_text(encoding="utf-8"), re.M)]
    ladder, steps = _ladder()
    assert a_year == [ladder[steps["quick"]], ladder[steps["standard"]]]


def test_the_server_accepts_every_theme_the_interface_offers():
    # The setup page saves the theme as the default of the instance: one the
    # server does not know failed the whole form.
    block = APP[APP.index("const THEME_PRESETS"):]
    offered = re.findall(r"\{id: '([a-z0-9-]+)',", block[:block.index("\n];")])
    assert offered and set(offered) == set(runtime_config.THEME_PRESET_IDS)
