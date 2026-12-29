"""What the interface says is no more than what it knows, in both languages.

Each test reads the page's own dictionaries under Node (tests/node_page.py)."""
from tests.node_page import FRONTEND, needs_node, page


def _say(keys, lang):
    """The text of each key, as the page shows it in *lang*."""
    return page(f"out = page.run({repr('(' + repr(list(keys)) + ').map(k => t(k))')});", lang=lang)


@needs_node
def test_a_pause_is_not_said_to_be_asked_by_archive_org():
    # The pauses counted are WayTrace's own waits as well as archive.org's
    # Retry-After: neither text may say archive.org asked for them.
    for lang in ("en", "fr"):
        said = " ".join(_say(["rp.d.pauses", "run.arc.h"], lang)).lower()
        assert "asked" not in said and "demand" not in said, said


_BANNER = """
const page = require(%(page)s).load(%(app)s, { fetch: %(fetch)s });
page.run("LANG = '%(lang)s'");
(async () => {
  for (let i = 0; i < 3; i++) await page.run('checkServiceStatus()');
  const el = page.win.document.getElementById('archive-banner');
  page.done({ hidden: el.hidden, text: el.textContent });
})();
"""


def _banner(fetch: str, lang: str) -> dict:
    import json

    from tests.node_page import FRONTEND, PAGE, run_node
    return run_node(_BANNER % {"page": json.dumps(str(PAGE)), "app": json.dumps(str(FRONTEND / "app.js")),
                               "fetch": fetch, "lang": lang})


@needs_node
def test_a_lost_connection_is_no_maintenance():
    # Three network failures in a row are as likely the visitor's own
    # connection, or an instance at home that is stopped: no maintenance is
    # going on and nothing is coming back "shortly".
    for lang, want in (("en", "The server does not answer."), ("fr", "Le serveur ne répond pas.")):
        out = _banner("async () => { throw new TypeError('offline'); }", lang)
        assert out["hidden"] is False and out["text"].startswith(want), out
        assert "aintenance" not in out["text"]


@needs_node
def test_a_queue_is_said_as_it_is():
    busy = ("async () => ({ ok: true, status: 200, json: async () => "
            "({ service: { state: 'busy', active: 1, waiting: 4 }, archive: { state: 'ok' } }) })")
    # "3 scans waiting" read to somebody in position 3 as their own three.
    for lang, want in (("en", "Busy service: 4 scans are waiting their turn."),
                       ("fr", "Service chargé : 4 scans attendent leur tour.")):
        out = _banner(busy, lang)
        assert out["text"].replace("\u00a0", " ") == want, out
    css = (FRONTEND / "styles.css").read_text(encoding="utf-8")
    assert "body:has(:is(#view-history, #view-scan-public, #view-results).active) .archive-banner.busy { display: none; }" in css


@needs_node
def test_refusals_give_the_limit_not_a_chat():
    keys = ["api.feature_rate", "api.feature_short", "api.feature_full", "auth.rate_signup", "fab.bug_d", "scope.col.what"]
    en, fr = _say(keys, "en"), _say(keys, "fr")
    said = " ".join(en + fr)
    for chat in ("Give it an hour", "Come back tomorrow", "they all get read", "Nothing is wrong", "Say a little more",
                 "knocking", "Laissez passer", "Revenez demain", "rien d'anormal", "Dites-en", "se présenter à la porte",
                 "c'est le donner", "Ce que ça donne", "cassé"):
        assert chat not in said, chat


@needs_node
def test_the_analysis_views_say_their_rule_plainly():
    # "The word of a page" read as a word on the page: the rule that puts two
    # findings on one card was ambiguous in English, and the views around it
    # were French word for word.
    keys = ["cd.desc", "cd.unite", "cd.unite_t", "cd.not", "cd.m.anchor", "cd.r.d", "pv.other", "pv.g.month",
            "cmp.col.why", "cmp.note", "exp.pick.listed", "exp.opts", "tm.lead", "tm.kept", "xs.what",
            "arc.open_trust", "arc.sum", "api.invalid", "ph.fd.change", "ph.why.challenge"]
    en = dict(zip(keys, _say(keys, "en")))
    # One line at the head of the view; the rest is said by its columns.
    assert en["cd.desc"] == "Findings that share an identifier, or that a page states belong together, go on one card."
    assert en["cd.unite_t"] == "Merge {a} and {b} into one card"
    said = " ".join(en.values())
    for calque in ("word of a page", "put together", "Not the same", "is made from it", "of their own", "Also in common",
                   "First seen then", "can be told", "What can be said", "What is written", "the data of this site",
                   "names somebody", "no scan writes", "when it went", "anti-robot"):
        assert calque not in said, calque
    # What the rewriting keeps: the warning on a shared browser, where the
    # checksum is found again, and what is not searched.
    assert "Anyone who uses this browser can read it" in en["tm.kept"]
    assert "details of the imported scan" in en["arc.sum"]
    assert "Paths, titles and libraries are not searched." in en["xs.what"]
    fr = dict(zip(keys, _say(keys, "fr")))
    assert "la parole d'une page" not in fr["cd.desc"] and fr["cd.m.anchor"] == "Point de départ de la fiche"
    assert "Toute personne qui utilise ce navigateur peut la lire" in fr["tm.kept"]


@needs_node
def test_the_scope_and_the_failures_give_the_advice_first():
    keys = ["scope.depth.full_d", "run.close", "sf.sum", "err.cdx_timeout", "err.cdx_error", "err.cdx_malformed",
            "Choose a depth that fits", "wait.paused_h"]
    en, fr = _say(keys, "en"), _say(keys, "fr")
    # "Every capture ... one per page" said both every and one.
    assert en[0] == "Every page in the index, at most one capture per page per month."
    assert fr[0] == "Toutes les pages de l'index, au plus une capture par page et par mois."
    assert "goes on on" not in en[1] and "which leaves" not in en[2]
    # The one useful instruction comes first, and the index has one name.
    assert en[3].split(". ")[1].startswith("Try again later") and fr[3].split(". ")[1].startswith("Réessayez plus tard")
    assert not any("snapshot" in s for s in en) and "délai que nous nous accordons" not in fr[3]
    assert fr[6] != "Choose a depth that fits" and "asked" not in en[7] and "demande" not in fr[7]


def test_one_page_one_name():
    # The bar said History, the home page Your scans, the page itself My
    # scans: three names for #/history.
    import re

    from tests.node_page import FRONTEND
    html = (FRONTEND / "index.html").read_text(encoding="utf-8")
    bar = re.search(r'<button class="nav-btn" id="history-btn"[^>]*aria-label="([^"]+)"[^>]*><span[^>]*>([^<]+)<', html)
    assert bar.groups() == ("My scans", "My scans")
    assert 'data-i18n="home.scans.h">My scans<' in html and 'href="#/history"><span data-i18n="home.scans.all">Show all<' in html
    readme = (FRONTEND.parent / "README.md").read_text(encoding="utf-8")
    assert "every export but the\n`.waytrace` archive" in readme


@needs_node
def test_one_thing_one_word():
    keys = ["nav.history", "home.scans.h", "home.scans.all", "menu.myscans", "rp.again", "rp.tok.tier",
            "Searched across every capture, found nothing in this category."]
    en, fr = _say(keys, "en"), _say(keys, "fr")
    assert fr[:4] == ["Mes scans", "Mes scans", "Tout afficher", "Mes scans"] and en[1] == "My scans"
    assert fr[4] == "Nouveau scan de {d}" and en[5] == "Level" and fr[6].startswith("Cherché sur toutes les captures")


@needs_node
def test_a_page_has_one_name():
    # "What is new" over the page, "Changelog" at the foot of the home page;
    # "Palettes", "Themes" and "Appearance" for the page of the themes.
    import re

    html = (FRONTEND / "index.html").read_text(encoding="utf-8")
    news = re.findall(r'data-i18n="(?:ver\.page_h|home\.foot\.changelog)">([^<]+)<', html)
    themes = re.findall(r'data-i18n="(?:themes\.title|home\.foot\.themes)">([^<]+)<', html)
    assert news == ["What's new"] * 2 and themes == ["Themes"] * 2, (news, themes)
    button = re.search(r'<button[^>]*id="theme-btn"[^>]*>', html).group(0)
    assert 'aria-label="Themes" title="Themes" data-i18n-aria="home.foot.themes" data-i18n-title="home.foot.themes"' in button
    keys = ["ver.page_h", "home.foot.changelog", "themes.title", "home.foot.themes"]
    assert _say(keys, "fr") == ["Nouveautés"] * 2 + ["Thèmes"] * 2


@needs_node
def test_a_count_of_one_agrees():
    # "1 pages arrivées incomplètes", "Afficher les 1 autres", "et 1 autres":
    # each key with a count now agrees through _plural, or has no word left
    # to agree with it.
    keys = ["rp.cut.download", "rp.cut.dropped", "exp.no_aside", "Downloaded {n} findings",
            "rp.hl.others", "cmp.others", "ph.also", "arc.n.left"]
    for lang, want in (("fr", ["1 page arrivée incomplète", "1 valeur écartée par le plafond par page",
                               "Laisser de côté 1 trouvaille écartée", "1 trouvaille téléchargée",
                               "et 1 de plus", "En afficher 1 de plus",
                               "Montrer aussi 1 page où seuls des dates, des compteurs ou l'ordre diffèrent",
                               "Valeurs du scan qui n'ont pas pu être écrites dans le fichier\u00a0: 1."]),
                       ("en", ["1 page arrived incomplete", "1 value left out by the per-page ceiling",
                               "Leave out 1 finding set aside", "Downloaded 1 finding", "and 1 more",
                               "Show 1 more", "Also show 1 page where only dates, counters or the order differ",
                               "1 value of the scan could not be written in the file."])):
        said = page(f"out = page.run({repr('(' + repr(keys) + ').map(k => _plural(t(k).replace(/[{]n[}]/, 1)))')});", lang=lang)
        assert said == want, (lang, said)


_DOWNLOAD = """
const page = require(%(page)s).load(%(app)s, {});
page.run("LANG = '%(lang)s'");
page.run(`var __said = [], __n = 0;
  showToast = (m) => __said.push(m);
  _exportBusy = async (ev, work) => work();
  _exportFile = async () => ({ parts: ['x'], mime: 'text/plain', name: 'a.example.md', n: __n });
  URL.createObjectURL = () => 'blob:x'; URL.revokeObjectURL = () => {};`);
page.run(`(async () => { for (const n of [12, 1]) { __n = n; await downloadExport({}); } return __said; })()`)
  .then(v => page.done(v));
"""


@needs_node
def test_a_download_says_its_count_in_agreement():
    # The toast of the export drawer showed "12 trouvaille(s) téléchargée(s)",
    # and the English said "Downloaded 1 findings": the download of the
    # drawer, which the selection uses too, as the page runs it.
    import json

    from tests.node_page import PAGE, run_node
    for lang, many, one in (("en", "Downloaded 12 findings", "Downloaded 1 finding"),
                            ("fr", "12 trouvailles téléchargées", "1 trouvaille téléchargée")):
        said = run_node(_DOWNLOAD % {"page": json.dumps(str(PAGE)), "app": json.dumps(str(FRONTEND / "app.js")), "lang": lang})
        assert said == [many, one], (lang, said)


@needs_node
def test_french_marks_and_numbers_do_not_break_from_their_word():
    out = page("out = page.run(\"[_frSpaces('33 % des 1 000 pages, 50 Mo'), t('Nothing matches the filter.'), "
               "t('Longest time for downloading; past it the scan analyses what it already has. 0 removes the limit.')]\")",
               lang="fr")
    assert out[0] == "33\u00a0% des 1\u00a0000 pages, 50\u00a0Mo"
    assert out[1] == "Rien ne correspond au filtre." and "téléchargement\u00a0; au-delà" in out[2]


def test_the_categories_are_described_in_sentences():
    # "Trace on-chain; address reuse links operators", "leurs slugs de
    # tenant", "Un même ID sur plusieurs sites = même opérateur": notes of
    # an analyst, under the title of each category of the report.
    import re

    from services.extractor import registry
    for name, spec in registry.REGISTRY.items():
        for lang, text in spec.description.items():
            assert "..." not in text and " = " not in text and "⇒" not in text, (name, lang, text)
            assert not re.search(r"\b(ids?|Pivot|pivot on|pivotez|Pivotez)\b", text), (name, lang, text)
        assert not re.search(r"\b(stack|slugs?|tenant|snapshots?|assets|on-chain|exploitant)\b", spec.description["fr"]), name
        assert "Désactivé sauf si" not in spec.description["fr"], name


def test_the_wallets_are_said_public_where_they_are():
    # "Their transactions are public", of a list that names XMR: those of
    # Monero are not.
    from services.extractor import registry
    en, fr = (registry.REGISTRY["crypto_addresses"].description[k] for k in ("en", "fr"))
    assert "XMR" in en and "On most chains (not Monero) their transactions are public" in en
    assert "XMR" in fr and "Sur la plupart des chaînes (pas Monero), leurs transactions sont publiques" in fr


@needs_node
def test_the_settings_say_what_they_change():
    import json

    from services import runtime_config
    labels = [t.desc for t in runtime_config.TUNABLES.values()]
    fr = page(f"out = page.run({json.dumps('(' + json.dumps(labels) + ').map(k => [k, I18N.fr[k]])')});", lang="fr")
    for en, said in fr:
        assert said, f"no French for {en!r}"
        for jargon in ("governor", "jitter", "Token-bucket", "snapshot", "clean interval", "rate bump", "Hard wall-clock"):
            assert jargon not in en, en
        for jargon in ("gouverneur", "seau à jetons", "Accalmie", "escalade", " = "):
            assert jargon not in said, said


@needs_node
def test_the_notes_of_a_version_invent_nothing():
    # "Plus de personnes … avec moins d'inventions" told that the tool
    # invents.
    for lang in ("en", "fr"):
        notes = page("out = page.run(\"CHANGELOG_NOTES.find(n => n.v === '3.2')[LANG]\");", lang=lang)
        said = " ".join(notes)
        assert "invention" not in said and "tranchez" not in said and "says so everywhere" not in said
        assert ("fewer false positives" if lang == "en" else "moins de faux positifs") in said


def test_the_legal_page_says_it_plainly():
    import re
    html = (FRONTEND / "index.html").read_text(encoding="utf-8")
    legal = html[html.index('id="view-legal"'):html.index('id="view-results"')]
    for literal in ("Anyone concerned", "check against robots", "by its fingerprint alone", "by its fingerprint only",
                    "deleted as the scans are", "scans of that time are gone", "put away under", "None of them follows",
                    "can save it so", "nobody's history", "and the log then is too", "This page is not legal advice",
                    "Legitimate requests are handled"):
        assert literal not in legal, literal
    # Blocking is said once, with its reasons.
    assert len(re.findall(r"\bblock(?:ed)?\b", re.sub(r"<!--.*?-->", "", legal))) <= 4
    assert "Educational, professional, and defensive use only" not in html


@needs_node
def test_a_machine_that_cannot_reach_archive_org_is_told_so():
    # A DNS that fails on the machine was said to be a refusal of archive.org,
    # "temporary on their side". The code network_unreachable has its words,
    # which do not say whose machine it is: on a hosted service, it is not the
    # visitor's. It is given for a name not resolved and for no network at
    # all (scraper.not_reached): the text names both.
    en, fr = _say(["err.network_unreachable"], "en")[0], _say(["err.network_unreachable"], "fr")[0]
    assert en == ("archive.org could not be reached: its name was not resolved, or there is no network. "
                  "Check the network connection and the DNS of the machine WayTrace runs on.")
    assert fr.startswith("archive.org n'a pas pu être joint") and "machine où tourne WayTrace" in fr
    assert "ou il n'y a pas de réseau." in fr
    schema = (FRONTEND.parent / "docs" / "SCHEMA.md").read_text(encoding="utf-8")
    api = (FRONTEND.parent / "docs" / "API.md").read_text(encoding="utf-8")
    assert "| `network_unreachable` |" in schema and "(`network_unreachable`)" in schema
    assert "`tls_untrusted`, `network_unreachable`" in api


@needs_node
def test_the_peak_says_it_is_the_highest_month():
    # The count beside the relief, with its month, did not say it was the highest.
    assert _say(["st.peak"], "en") == ["at most {n}, in {m}"] and _say(["st.peak"], "fr") == ["au plus {n}, en {m}"]
    # The French example of the search field fits at 1440 px once its
    # fourth expression is gone (looked at on the picture of the report).
    assert _say(["rp.q.ph"], "fr") == ["un mot, cat:email, avant:2012"]


def _dictionary(name: str) -> str:
    js = (FRONTEND / "app.js").read_text(encoding="utf-8")
    i = js.index(name)
    depth, k = 0, js.index("{", i)
    for j in range(k, len(js)):
        depth += {"{": 1, "}": -1}.get(js[j], 0)
        if depth == 0:
            return js[k:j]


def test_no_text_is_shipped_that_nothing_shows():
    # Old slogans and the words of screens long gone were still in the page,
    # and a key written twice let a correction land on the copy that loses.
    import re
    js = (FRONTEND / "app.js").read_text(encoding="utf-8")
    for gone in ("home.tagline", "home.ethic", "The more precise, the more fixable", "rp.summary", "rp.cov.aria",
                 "home.adv.summary", "Pivots from ticked categories", "Composed activity"):
        assert gone not in js, gone
    entry = re.compile(r"""(?m)(?:^|[{,]\s*)\s*('(?:[^'\\\n]|\\.)*'|"(?:[^"\\\n]|\\.)*")\s*:\s*(?:'(?:[^'\\\n]|\\.)*'|"(?:[^"\\\n]|\\.)*")""")
    for name in ("const I18N_EN = ", "const I18N = "):
        keys = [m.group(1)[1:-1] for m in entry.finditer(_dictionary(name))]
        twice = sorted({k for k in keys if keys.count(k) > 1})
        assert twice == [], (name, twice)


def test_the_wait_tells_no_anecdote():
    # "The Wayback Machine has been archiving the web since 1996" went by
    # every six seconds while archive.org was listing the domain.
    js = (FRONTEND / "app.js").read_text(encoding="utf-8")
    for gone in ("wait.1996", "wait.removed", "wait.only", "wait.slow", "wait.next", "wait.pace", "wait.dates",
                 "wait.live", "wait.list"):
        assert f"'{gone}': " not in js, gone
    assert "'wait.long': " in js


def test_the_readme_says_how_to_upgrade_and_what_the_words_mean_elsewhere():
    import re

    from services.archive_rate import ARCHIVE_RATE_HARD_CAP
    root = FRONTEND.parent
    quick = int(re.search(r'depth == "quick":\s*\n\s*cap = (\d+)', (root / "backend/services/filters.py").read_text()).group(1))
    for name, words in (("README.md", ("Upgrading", "reads 500 captures at most", "a free account", "wins over `.env`")),
                        ("README.fr.md", ("Mise à niveau", "lit 500 captures au plus", "un compte gratuit", "l'emporte sur `.env`"))):
        text = (root / name).read_text(encoding="utf-8")
        upgrade = text[text.index("## " + words[0]):]
        upgrade = upgrade[:upgrade.index("\n## ", 4)]
        # The command that rebuilds the image, and the one that reads .env again.
        assert "docker compose up -d --build" in upgrade and "docker compose restart" in upgrade, name
        assert "### " not in upgrade and "docs/UPGRADING.md" in upgrade, name
        assert ("Coming from 3.0 or earlier" if name == "README.md" else "Depuis la 3.0 ou une version antérieure") in upgrade
        assert words[1].replace("500", str(quick)) in text and words[2] in text and words[3] in text, name
    notes = (root / "docs/UPGRADING.md").read_text(encoding="utf-8")
    # The notes for 3.0, apart from those for 2.4.1, and the JWT one with them.
    since_3_0 = notes[notes.index("## From 3.0"):notes.index("## From 2.4.1 or earlier")]
    assert "--no-proxy-headers" in since_3_0 and f"brought back to {ARCHIVE_RATE_HARD_CAP}" in " ".join(since_3_0.split())
    assert "JWT tokens" in since_3_0 and "](../CHANGELOG.md)" in since_3_0
    assert "ALLOWED_HOSTS=waytrace.lan" in notes and "CORS_ORIGINS" in notes and "ARCHIVE_RATE_MIN=60" in notes


def test_the_time_scans_are_kept_reads_as_english():
    # "They can be kept with no limit, and so is the log then."
    import re

    html = (FRONTEND / "index.html").read_text(encoding="utf-8")
    keep = re.search(r'data-i18n-html="legal.p6keep">([^<]+)<', html).group(1)
    assert keep.endswith(" If they are kept with no limit, so is the log."), keep


def test_the_security_policy_says_where_the_accounts_are():
    # "WayTrace has no accounts" came after asking to test the accounts: the
    # one is the copy you install, the other the hosted service.
    text = (FRONTEND.parent / "SECURITY.md").read_text(encoding="utf-8")
    assert "A self-hosted WayTrace has no accounts." in text and "\nWayTrace has no accounts." not in text
    assert "On waytrace.org: authentication and session handling" in text
    for personal in ("not mine to gamble", "I would rather", "at midnight", "journalists and researchers"):
        assert personal not in text, personal


def test_a_brief_message_is_said_at_the_top_and_covers_nothing_read():
    # At the foot of the window, "Signed in." covered the switch of the launch
    # bar and "Scan complete" the first line of a report on a phone.
    css = (FRONTEND / "styles.css").read_text(encoding="utf-8")
    rule = css[css.index("    .toast {"):]
    rule = rule[:rule.index("}")]
    # Under the bar, it covered the bar of a report and the first line of a
    # page scrolled: it is on the bar, and as wide as its words.
    assert "top: var(--sp-1);" in rule and "bottom:" not in rule and "pointer-events: none" in rule
    assert "width: max-content;" in rule
