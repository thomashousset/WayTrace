"""The interface loads its fonts from this instance, and the export loads none.

styles.css opened on an @import of Google Fonts and index.html preconnected to
two Google hosts. Every visit, and every exported report opened on someone's
machine, told a third party the reader's address, and a filtered network held
the first render until that request gave up. For a tool people self-host to
look into a domain quietly, that is the wrong default.

The files now ship in frontend/fonts/ and are declared in index.html. They are
not declared in styles.css on purpose: the offline export embeds that sheet as
it is, and a file on a disk has no /fonts/ under it. For the same reason the
declarations in index.html start switched off and only a page that is not an
export turns them on.
"""
import re
from pathlib import Path

import pytest

from services.html_export import build_standalone_html

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
INDEX = (FRONTEND / "index.html").read_text(encoding="utf-8")
CSS = (FRONTEND / "styles.css").read_text(encoding="utf-8")
APP = (FRONTEND / "app.js").read_text(encoding="utf-8")

_FONT_HOSTS = ("fonts.googleapis.com", "fonts.gstatic.com")


def _font_block() -> str:
    m = re.search(r'<style id="wt-fonts"[^>]*>(.*?)</style>', INDEX, re.S)
    assert m, "index.html no longer carries the #wt-fonts block"
    return m.group(1)


def _faces() -> list[dict]:
    faces = []
    for rule in re.findall(r"@font-face\s*\{(.*?)\}", _font_block(), re.S):
        props = dict(re.findall(r"([a-z-]+)\s*:\s*([^;]+);", rule))
        faces.append({k: v.strip() for k, v in props.items()})
    return faces


def test_no_file_asks_a_font_host_for_anything():
    for name, text in (("index.html", INDEX), ("styles.css", CSS), ("app.js", APP)):
        for host in _FONT_HOSTS:
            assert host not in text, f"{name} still names {host}"
    assert 'rel="preconnect"' not in INDEX


def test_the_stylesheet_names_no_file_at_all():
    # It is embedded as it is in the offline export.
    assert "@import" not in re.sub(r"/\*.*?\*/", "", CSS, flags=re.S)
    assert "url(" not in CSS
    assert "@font-face" not in CSS


def test_both_families_are_declared_from_files_that_ship():
    faces = _faces()
    families = {(f["font-family"].strip("'\""), f["font-weight"]) for f in faces}
    assert ("Inter", "100 900") in families           # one variable file, every weight
    assert ("Geist Mono", "400") in families
    assert ("Geist Mono", "500") in families
    for f in faces:
        src = re.search(r"url\('(/fonts/[^']+)'\)\s*format\('woff2'\)", f["src"])
        assert src, f"unexpected src: {f['src']}"
        assert (FRONTEND / src.group(1).lstrip("/")).is_file(), f"{src.group(1)} is not in frontend/fonts"


def test_text_shows_at_once_and_swaps_when_the_font_arrives():
    assert all(f.get("font-display") == "swap" for f in _faces())


def test_the_main_font_is_preloaded():
    m = re.search(r'<link rel="preload"[^>]*>', INDEX)
    assert m, "no preload link"
    tag = " ".join(m.group(0).split())
    assert 'as="font"' in tag and 'type="font/woff2"' in tag
    assert "crossorigin" in tag        # a font fetch is anonymous; without it the file is fetched twice
    # The Latin face: the whole file is a third of a first visit.
    assert 'data-href="/fonts/InterLatin.woff2"' in tag


def test_the_declarations_start_switched_off():
    # Switched on by the first script of <body>, never by the markup itself,
    # so the same markup stays silent inside an export.
    assert re.search(r'<style id="wt-fonts" media="not all">', INDEX)
    preload = re.search(r'<link rel="preload"[^>]*>', INDEX).group(0)
    assert not re.search(r'\shref=', preload)


def test_only_a_page_that_is_not_an_export_turns_them_on():
    body = INDEX[INDEX.index("\n<body>"):]      # the tag itself, not a mention in a comment
    script = body[body.index("<script>"):body.index("</script>")]
    assert body.index("<script>") < body.index("<a class=")      # before anything is laid out
    guard = script.index("if (window.__WAYTRACE_PRELOAD__) return;")
    assert guard < script.index("pre.href = ") and guard < script.index("css.media = 'all'")


def test_the_export_requests_no_font():
    html = build_standalone_html({
        "url_id": "abc", "domain": "x.com", "status": "completed", "results": {"emails": []},
    })
    for host in _FONT_HOSTS:
        assert host not in html
    # The flag the switch reads is set before the switch runs.
    assert html.index("window.__WAYTRACE_PRELOAD__ = ") < html.index("if (window.__WAYTRACE_PRELOAD__) return;")
    # Nothing in the document, the inlined sheet included, points at a font
    # file through an attribute or a rule that is live on load.
    assert '<style id="wt-fonts" media="not all">' in html
    assert not re.search(r'<link[^>]*\shref="/fonts/', html)
    live_css = html.replace(_font_block(), "")
    assert "url(" not in live_css.split("<script>")[0]


def test_each_stack_ends_on_fonts_every_system_has():
    font = re.search(r"--font:\s*([^;]+);", CSS).group(1)
    mono = re.search(r"--mono:\s*([^;]+);", CSS).group(1)
    assert font.startswith("'Inter',") and font.rstrip().endswith("sans-serif")
    assert "system-ui" in font
    assert mono.startswith("'Geist Mono',") and mono.rstrip().endswith("monospace")
    assert "Menlo" in mono and "Consolas" in mono      # macOS and Windows, by name


# --- The Latin face: the interface in a fifth of the whole file ---------------

def _ranges(text: str) -> list[str]:
    return [r.strip() for r in text.replace('"', "").split(",") if r.strip()]


def test_the_latin_face_follows_the_whole_one_with_its_own_range():
    inter = [f for f in _faces() if f["font-family"].strip("'\"") == "Inter"]
    assert [f["src"] for f in inter] == ["url('/fonts/InterVariable.woff2') format('woff2')",
                                         "url('/fonts/InterLatin.woff2') format('woff2')"]
    assert "unicode-range" not in inter[0]          # every other character still has its face
    assert inter[1]["font-weight"] == "100 900" and inter[1]["font-display"] == "swap"
    # The range declared is the one the file was made with.
    note = (FRONTEND / "fonts" / "InterLatin.txt").read_text(encoding="utf-8")
    made = re.search(r'--unicodes="([^"]+)"', note).group(1)
    assert _ranges(inter[1]["unicode-range"]) == _ranges(made)
    assert "--layout-features+=tnum" in note


def test_the_latin_face_keeps_the_tabular_digits_and_both_axes():
    # styles.css asks for tabular-nums in its columns of figures: without the
    # tnum feature, "1111111111" and "0000000000" stop having one width.
    tt = pytest.importorskip("fontTools.ttLib")
    pytest.importorskip("brotli")
    font = tt.TTFont(FRONTEND / "fonts" / "InterLatin.woff2")
    assert "tnum" in {r.FeatureTag for r in font["GSUB"].table.FeatureList.FeatureRecord}
    assert {a.axisTag for a in font["fvar"].axes} == {"wght", "opsz"}
    cmap = font.getBestCmap()
    assert all(ord(c) in cmap for c in "Aéçœ€«»–—’…→✓0123456789")
