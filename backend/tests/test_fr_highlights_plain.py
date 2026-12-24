"""French highlight titles are plain French.

They mixed in English ("listing de répertoire", "bucket", "locataire",
"backend-as-a-service", "paste") and turned simple facts into long ones
("jeton(s) JWT avec des revendications sensibles"). This keeps the words
that crept in out, and every title short.
"""
import re
from pathlib import Path

APP = (Path(__file__).resolve().parents[2] / "frontend" / "app.js").read_text(encoding="utf-8")
FR = APP[APP.index("const I18N = {"):]
TITLES = {k: v for k, v in re.findall(r"\n\s*'(hl\.[a-z0-9_.]+)': \"([^\"\n]*)\"", FR) if not k.endswith(".tip")}

ENGLISH = ("listing", "bucket", "locataire", "backend-as-a-service", "paste", "revendication",
           "favicon", "bug bounty", "divulgu", "déclare sien")


def test_there_are_titles():
    assert len(TITLES) > 80


def test_no_english_crept_in():
    bad = {k: v for k, v in TITLES.items() if any(w in v.lower() for w in ENGLISH)}
    assert not bad


def test_titles_stay_short():
    long = {k: v for k, v in TITLES.items() if len(re.sub(r"\{\w+\}|\(s\)|\(es\)|\(aux\)", "", v)) > 80}
    assert not long
