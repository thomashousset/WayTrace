"""What a report leaves out for its size is counted, and what it can keep is kept.

A comment of more than 500 characters was thrown away, a password in it
included; two comments that begin alike were one; an address of the internal
network kept the first place it was read in, a hidden field its first form, a
folder the names of its first capture. Nothing said so.
"""
from __future__ import annotations

import base64
import json

import pytest

from routers.scan import _searchable_text
from services import sources
from services.export_formats import iter_findings
from services.extractor import compute_highlights, extract, finalize
from services.extractor.item_values import _BEGINNINGS
from services.extractor.kept import left_out
from tests.category_cases import DOMAIN, scan
from tests.node_page import module, needs_node, page


def read(*pages: tuple[str, str], domain: str = DOMAIN) -> dict:
    """The report of several (date, html), all captures of one page."""
    accum = finalize.new_accum()
    for day, html in pages:
        finalize.process_page({"timestamp": day + "000000", "url": f"https://www.{domain}/files/", "html": html},
                              domain, accum, None)
    return finalize.finalize_accum(accum)


def _config(size: int, line: str = "option_du_module = valeur ordinaire\n") -> str:
    return "Configuration de production\n" + line * (size // len(line))


# --- comments ------------------------------------------------------------------------

def test_a_long_comment_is_kept_and_its_password_masked():
    results = scan(f"<!-- {_config(900)}$db_host = '10.20.30.40'; define('DB_PASSWORD', 'Tilleul!92x'); -->")
    comment, = results["html_comments"]
    assert "10.20.30.40" in comment["comment"] and "define('DB_PASSWORD', '****')" in comment["comment"]
    assert comment["has_credentials"] is True and len(comment["secret_sha8"]) == 8
    results["highlights"] = compute_highlights(results, DOMAIN)
    assert "LEAK" in {h["severity"] for h in results["highlights"] if h["category"] == "html_comments"}
    assert "Tilleul" not in json.dumps(results)


def test_a_comment_of_450_characters_is_whole():
    text = "a" * 440 + " la fin"
    assert scan(f"<!-- {text} -->")["html_comments"][0]["comment"] == text


def test_two_comments_that_begin_alike_are_two():
    begin = "Note de l'agence sur le serveur de production, a lire avant toute mise en ligne du site : "
    results = scan(f"<!-- {begin}rien a signaler --><!-- {begin}mot de passe root change le 3 mai -->")
    assert len(results["html_comments"]) == 2


def test_a_text_too_long_is_cut_where_it_says_so_and_counted():
    results = scan(f"<!-- {_config(9_000)} -->")
    comment, = results["html_comments"]
    assert comment["comment"].endswith("…") and len(comment["comment"]) <= 5_001
    assert comment["full_length"] > 8_900
    assert left_out(results)["shortened"] == {"html_comments": 1}


def test_a_password_far_into_a_comment_is_still_shown_to_be_there():
    results = scan(f"<!-- {_config(20_000)}SMTP : mdp : Quercus75 puis {_config(9_000)} -->")
    comment, = results["html_comments"]
    assert comment["has_credentials"] is True and "mdp : ****" in comment["comment"]
    assert comment["comment"].startswith("Configuration de production") and len(comment["comment"]) < 5_100
    assert "Quercus" not in json.dumps(results)


@pytest.mark.parametrize("tag", ["script", "SCRIPT", 'style type="text/css"'])
def test_the_code_old_pages_wrap_in_a_comment_is_not_one(tag):
    code = "function MM_swapImage() { return document.images; }\n" * 40
    results = scan(f"<{tag}><!--\n{code}//--></{tag.split()[0]}><!-- {_config(700)} -->")
    assert [c["comment"][:13] for c in results["html_comments"]] == ["Configuration"]


def test_a_comment_dated_anew_on_every_page_is_one_and_its_copies_are_counted():
    def page(day, seconds):
        return (f"{day}0101", "<!-- Performance optimized by a page cache. Learn more about it on the site of the plugin, "
                f"section caching.\nServed from: www @ {day}-01-01 10:0{seconds}:12 in 0.{seconds}42 seconds, 38 queries -->")
    results = read(page(2015, 1), page(2016, 2), page(2017, 3), page(2017, 3))
    comment, = results["html_comments"]
    assert comment["occurrences"] == 3 and comment["variants_left_out"] == 2
    assert left_out(results)["variants_left_out"] == {"html_comments": 2}


def test_the_long_comments_of_a_scan_are_bounded_together(monkeypatch):
    monkeypatch.setattr(extract, "_LONG_COMMENTS_PER_SCAN", 5_000)
    results = scan("".join(f"<!-- lot {'abcdefgh'[n]} {_config(3_000)} -->" for n in range(8)))
    texts = [c["comment"] for c in results["html_comments"]]
    assert len(texts) == 8 and sum(len(t) > 501 for t in texts) == 2
    assert left_out(results)["shortened"] == {"html_comments": 6}


# --- hidden fields -----------------------------------------------------------------------

def test_a_hidden_field_keeps_every_form_it_was_in():
    field = '<input type="hidden" name="client_id" value="42">'
    results = scan(f'<form action="/devis">{field}</form><form action="/cgi-bin/formmail.pl">{field}</form>{field}')
    item, = results["hidden_fields"]
    assert (item["value"], item["form_action"]) == ("42", "/devis")
    assert item["form_actions"] == ["/devis", "/cgi-bin/formmail.pl"]


def test_two_values_that_begin_alike_are_two_fields():
    state = "c3RhdGU9b3V2ZXJ0O2NsaWVudD0xMjM0NTY3ODkw" + "abcd"
    results = scan("".join(f'<input type="hidden" name="etat" value="{state}{end}">' for end in ("AAAA", "BBBB")))
    assert len(results["hidden_fields"]) == 2


def test_a_hidden_password_is_masked_and_is_a_leak():
    results = scan('<form action="/x"><input type="hidden" name="smtp_pass" value="Bois2014!"></form>'
                   "<p>Relais : 10.20.30.40</p>")
    assert [(f["name"], f["value"]) for f in results["hidden_fields"]] == [("smtp_pass", "****")]
    assert [s["value"] for s in results["assigned_secrets"]] == ["smtp_pass=****"]
    assert "Bois2014" not in json.dumps(results)


def test_a_short_value_is_no_lead_unless_its_name_is_that_of_an_identifier():
    results = scan('<input type="hidden" name="page" value="1"><input type="hidden" name="client_id" value="42">')
    assert len(results["hidden_fields"]) == 2
    lead, = [h for h in compute_highlights(results, DOMAIN) if h["category"] == "hidden_fields"]
    assert lead["values"] == ["client_id:42"]


# --- internal addresses --------------------------------------------------------------------

def test_an_address_keeps_every_context_and_counts_those_past_ten():
    far = "<p>" + "mot " * 40 + "</p>"
    names = ["SMTP_HOST", "LDAP_HOST", *(f"HOTE_{n}" for n in range(12))]
    results = read(("20150101", f"<p>{names[0]} = 10.20.30.40</p>{far}<p>{names[1]} = 10.20.30.40</p>"),
                   ("20160101", far.join(f"<p>{name} = 10.20.30.40</p>" for name in names[2:])))
    ip, = results["internal_ips"]
    assert "SMTP_HOST" in ip["context"] and ip["contexts"][0] == ip["context"]
    assert len(ip["contexts"]) == 10 and "LDAP_HOST" in ip["contexts"][1]
    assert ip["variants_left_out"] == 4 and left_out(results)["variants_left_out"] == {"internal_ips": 4}


def test_a_context_never_ends_in_the_middle_of_a_password():
    for gap in range(20, 60):
        results = scan(f"<p>10.20.30.40 {'x' * gap} DB_PASSWORD=Tilleul92quercus</p><!-- a "
                       f"mdp : Quercus75 {'y' * gap} 10.20.30.41 -->")
        said = json.dumps(results["internal_ips"])
        assert "Till" not in said and "cus75" not in said, gap


# --- tokens --------------------------------------------------------------------------------

def _supabase_key(role: str) -> str:
    def part(value):
        return base64.urlsafe_b64encode(json.dumps(value, separators=(",", ":")).encode()).decode().rstrip("=")
    claims = {"iss": "supabase", "ref": "abcdefghijklmnopqrst", "role": role, "iat": 1600000000, "exp": 1900000000}
    return f"{part({'alg': 'HS256', 'typ': 'JWT'})}.{part(claims)}.{'FAKEsignature' * 3}{role[:4]}"


def test_the_two_keys_of_a_supabase_project_are_told_apart():
    keys = [_supabase_key("anon"), _supabase_key("service_role")]
    assert keys[0][:50] == keys[1][:50]
    results = scan("<script>" + "".join(f"var k{i} = '{k}';" for i, k in enumerate(keys)) + "</script>")
    tokens = {t["token"]: t for t in results["jwt_tokens"]}
    assert len(tokens) == 2 and all(value.startswith(keys[0][:50]) for value in tokens)
    leak, = [h for h in compute_highlights(results, DOMAIN)
             if h["category"] == "jwt_tokens" and h["severity"] == "LEAK"]
    # The public one is not taken for the other.
    assert [tokens[v]["claims"]["role"] for v in leak["values"]] == ["service_role"]
    assert "FAKEsignature" not in json.dumps(results["jwt_tokens"])


# --- folders -------------------------------------------------------------------------------

def _listing(names) -> str:
    links = "".join(f'<a href="{n}">{n}</a>' for n in names)
    return f"<html><head><title>Index of /files</title></head><body><h1>Index of /files</h1>{links}</body></html>"


def test_a_folder_has_the_names_of_all_its_captures():
    folder, = read(("20100101", _listing(["a.html", "clients_2010.sql.gz"])),
                   ("20120101", _listing(["a.html", "wp-config.php.bak"])))["directory_listings"]
    assert folder["entries"] == ["a.html", "clients_2010.sql.gz", "wp-config.php.bak"]
    assert folder["sensitive_entries"] == ["clients_2010.sql.gz", "wp-config.php.bak"]


def test_the_names_past_the_limit_are_counted_and_the_sensitive_ones_kept():
    names = [f"photo-{n}.jpg" for n in range(700)] + ["zz-dump.sql"]
    results = read(("20100101", _listing(names)), ("20110101", _listing(names)))
    folder, = results["directory_listings"]
    assert len(folder["entries"]) == 500 and folder["variants_left_out"] == 201
    assert folder["sensitive_entries"] == ["zz-dump.sql"]


# --- around them -----------------------------------------------------------------------------

def test_two_archives_put_what_they_saw_together():
    def side(form, host):
        accum = finalize.new_accum()
        finalize.process_page({"timestamp": "20150101000000", "url": f"https://www.{DOMAIN}/", "html":
                               f'<form action="{form}"><input type="hidden" name="site" value="x12"></form>'
                               f"<p>{host} = 10.20.30.40</p>"}, DOMAIN, accum, None)
        return accum
    results = finalize.finalize_accum(sources.merge_accums(side("/a", "SMTP"), side("/b", "LDAP")))
    assert results["hidden_fields"][0]["form_actions"] == ["/a", "/b"]
    assert [c.count("SMTP") + 2 * c.count("LDAP") for c in results["internal_ips"][0]["contexts"]] == [1, 2]


def test_an_export_says_that_a_value_is_cut():
    results = scan(f"<!-- {'b' * 300} --><!-- une note courte -->")
    values = {f["value"] for f in iter_findings({"domain": DOMAIN, "results": results}) if f["category"] == "html_comments"}
    assert values == {"b" * 200 + "…", "une note courte"}


# --- titles and meta tags -------------------------------------------------------------------

_TITLE = "Fabrique de vannes et de raccords, catalogue general " * 8          # 424 characters
_ABOUT = "Pieces en laiton, en acier et en fonte pour le batiment et l'industrie. " * 9      # 647


def test_a_title_or_a_meta_tag_too_long_says_it_is_cut():
    results = scan(f"<html><head><title>{_TITLE}</title><meta name='description' content=\"{_ABOUT}\">"
                   f"<meta name='author' content='Jane Doe'><link rel='canonical' href='https://www.{DOMAIN}/{'a' * 600}'>"
                   "</head><body><p>texte</p></body></html>")
    title, = results["html_titles"]
    assert title["content"] == _TITLE[:300].rstrip() + "…" and title["full_length"] == len(_TITLE.strip())
    meta = {m["property"]: m for m in results["meta_info"]}
    assert meta["description"]["content"].endswith("…") and meta["description"]["full_length"] == len(_ABOUT.strip())
    assert meta["link:canonical"]["content"].endswith("aaa…")
    assert meta["author"]["content"] == "Jane Doe" and "full_length" not in meta["author"]
    assert left_out(results)["shortened"] == {"html_titles": 1, "meta_info": 2}


@needs_node
def test_the_page_says_that_a_value_is_cut_where_it_shows_copies_and_exports_it():
    def finding(**fields):
        return {"first_seen": "2010-01", "last_seen": "2010-01", "occurrences": 1, **fields}
    job = {"url_id": "c1", "domain": "a.example", "status": "completed", "meta": {"pages_scraped": 1, "snapshots_analyzed": 1},
           "results": {"html_titles": [finding(property="title", content="t" * 250), finding(property="title", content="Accueil")],
                       "hidden_fields": [finding(name="etat", value="v" * 60, form_action="")], "highlights": []}}
    out = page("""page.run('report2Render()'); out.row = page.el('r2-main').innerHTML;
      out.said = page.run('_r2.findings.map(_writtenValue)'); out.kept = page.run('_r2.findings.map(f => f.value)');
      out.csv = page.run("formatExport(_r2.findings, 'csv')"); out.md = page.run("formatExport(_r2.findings, 'markdown')");
      out.ends = page.run('VALUE_BEGINNINGS');""", job)
    whole = sorted(["t" * 200 + "…", "Accueil", "etat:" + "v" * 40 + "…"])
    assert sorted(out["said"]) == whole
    assert all(value in text for value in whole for text in (out["row"], out["csv"], out["md"]))
    # What a finding is known by does not change: the highlights and the case file go by it.
    assert sorted(out["kept"]) == sorted(value.rstrip("…") for value in whole)
    assert {k: tuple(v) for k, v in out["ends"].items()} == _BEGINNINGS


@needs_node
@pytest.mark.parametrize("fmt", ["csv", "jsonl"])
def test_a_note_on_a_cut_value_goes_with_the_export(fmt):
    written = "t" * 200 + "…"
    text = (f"category,value\r\nhtml_titles,{written}\r\n" if fmt == "csv" else
            json.dumps({"record": "finding", "category": "html_titles", "value": written}) + "\n")
    out = module("casefile.js", f"""const m = new Map(), s = {{ getItem: k => m.get(k) || null, setItem: (k, v) => m.set(k, v), removeItem: k => m.delete(k) }};
      const c = M.open('a.example', s); c.set('html_titles', 't'.repeat(200), {{ state: 'kept', note: 'a voir' }});
      out = M.annotate({json.dumps(text)}, '{fmt}', c, []);""")
    assert "kept" in out and "a voir" in out


def test_the_icons_nobody_asked_for_are_counted():
    icons = [{"type": "favicon", "md5": "x"}, {"type": "favicon"}, {"type": "apple-touch-icon"}, {"type": "manifest"}]
    assert left_out({"favicons": icons})["favicons_not_hashed"] == 2


@pytest.mark.parametrize("html", [
    "<!-- compte de test : admin / mdp : Quercus75 --><p>Votre code : Quercus75</p>",
    '<input type="hidden" name="smtp_pass" value="Quercus75"><p>Relais ouvert avec Quercus75</p>',
    "<input type=hidden value=Quercus75 name=smtp_pass><p>Relais ouvert avec Quercus75</p>",
])
def test_the_page_index_never_gives_back_what_a_finding_masks(html):
    text = _searchable_text(f"<html><body>{html}</body></html>")
    assert "Quercus" not in text and "****" in text
