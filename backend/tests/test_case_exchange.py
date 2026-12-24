"""The STIX bundle and the MISP event made in the browser
(frontend/caseexport.js), held against the two standards as
tests/exchange_formats.py writes them down."""
import json
import re
import uuid

import pytest

from services.extractor.finalize import ALL_CATEGORIES
from tests.category_cases import scan
from tests.exchange_formats import OBSERVABLES, TLP1, TLP2_AMBER_STRICT, canonical_json, check_misp, check_stix
from tests.node_page import FRONTEND, module, needs_node
from tests.test_case_export import JOB, KEEP, OLD, _hostile_job, _i, built, turns_of
from tests.test_category_contract import CONTRACT


def _by_type(objects):
    out = {}
    for o in objects.values():
        out.setdefault(o["type"], []).append(o)
    return out


# --- identifiers ---------------------------------------------------------------------

@needs_node
def test_the_identifiers_are_those_python_makes():
    names = ["", "a", "jane@a.example", "é, 漢, \U0001f512", "x" * 55, "x" * 56, "x" * 64, "y" * 5000,
             canonical_json({"value": "https://a.example/?q=\"\\\n\t<é>"}), canonical_json({"version": "1", "name": "jQuery"})]
    out = module("caseexport.js", f"out = [{json.dumps(names)}.map(n => M.uuid5(M.OBSERVABLE_NS, n)), M.canonical({{ version: '1', name: 'jQuery', a: {{ MD5: 'x' }} }}), M.OWN_NS, M.OBSERVABLE_NS];")
    assert out[0] == [str(uuid.uuid5(uuid.UUID("00abedb4-aa42-466c-9c01-fed23315a9b7"), n)) for n in names]
    assert out[1] == canonical_json({"version": "1", "name": "jQuery", "a": {"MD5": "x"}})
    # The standard forbids its own namespace for anything but observables.
    assert out[2] != out[3] == "00abedb4-aa42-466c-9c01-fed23315a9b7"


# --- every category ------------------------------------------------------------------

def _whole_job():
    """One real finding or more of each category, as the extractor writes them."""
    results = {}
    for category, (page, _near_miss) in CONTRACT.items():
        markup, headers = page if isinstance(page, tuple) else (page, None)
        found = scan(markup, headers, url="https://www.example.fr/backup/")[category]
        results[category] = [{**item, "pages": "1", "presence": "present", "presence_at": "2020-01-15", "proof": 1} for item in found]
        assert results[category], category
    return {"url_id": "all", "domain": "example.fr", "status": "completed", "completed_at": "2026-12-20T05:18:01Z", "meta": {"pages_scraped": 1},
            "pages": [["20200115000000", "https://www.example.fr/backup/", None]], "results": {**results, "highlights": []}}


@pytest.fixture(scope="module")
def whole():
    from config import settings
    previous, settings.personal_data_categories = settings.personal_data_categories, True
    try:
        job = _whole_job()
    finally:
        settings.personal_data_categories = previous
    return job, built(job, "stix", "misp")


def _kinds_in_the_doc() -> dict[str, tuple[set, set]]:
    """category -> (its STIX objects, its MISP types), from docs/SCHEMA.md; the
    categories the table does not name are text in both."""
    doc = (FRONTEND.parent / "docs" / "SCHEMA.md").read_text(encoding="utf-8")
    table = doc[doc.index("| What it is | Categories | STIX 2.1 | MISP |"):]
    out = {}
    for line in table[:table.index("\n\n")].split("\n")[2:]:
        _what, categories, stix, misp = [set(re.findall(r"`([\w.-]+)`", cell)) for cell in line.strip("|").split("|")]
        for c in categories:
            had = out.setdefault(c, (set(), set()))
            out[c] = (had[0] | stix, had[1] | misp)
    return out


# What the reference library (stix2 3.0.2, OASIS) gives for these objects. It
# is not a dependency: the values were read from it once.
REFERENCE = [
    ({"value": "acme-industries.example"}, "domain-name", "dd03f6e2-da30-530c-b649-d33f495ca5b4"),
    ({"value": "camille.rousseau@acme-industries.example"}, "email-addr", "aaceb846-9969-5b2c-852d-eb6e514ba9db"),
    ({"value": "https://www.acme-industries.example/a?b=c&d=\u00e9"}, "url", "74f6dced-272d-5704-9d08-ed8eb0238d30"),
    ({"value": "2001:db8::1"}, "ipv6-addr", "6469e3a9-b053-5e34-a025-9396ae051d26"),
    ({"version": "5.4", "name": "WordPress"}, "software", "e039b86e-b545-5c50-9c75-e88c9e1fe395"),
    ({"account_type": "github", "account_login": "acme"}, "user-account", "ebccd911-f669-5f7b-8b31-88e44a63949c"),
    ({"name": "logo.ico", "hashes": {"MD5": "0" * 32}}, "file", "c8683a17-cf0f-5a38-b01b-b54a50718ab2"),
]


def test_the_identifiers_are_those_of_the_reference_library():
    """Two tools that name the same address name it the same way, which is what
    lets a platform merge them."""
    out = module("caseexport.js", f"out = {json.dumps([o for o, _, _ in REFERENCE])}.map(o => M.uuid5(M.OBSERVABLE_NS, M.canonical(o)));")
    assert out == [expected for _, _, expected in REFERENCE]


@needs_node
def test_every_category_gives_valid_files(whole):
    job, files = whole
    objects = check_stix(json.loads(files["stix"]))
    attributes = check_misp(json.loads(files["misp"]))
    kinds = _by_type(objects)
    seen = {label.split(":")[1] for o in objects.values() for label in o.get("labels", [])}
    assert seen >= set(ALL_CATEGORIES), "a category left out of the bundle"
    assert len(kinds["observed-data"]) + len(kinds["note"]) >= len(ALL_CATEGORIES)
    assert len(attributes) > 60
    # A value read on a page is not a sign of compromise.
    assert not set(kinds) & {"indicator", "malware", "infrastructure", "threat-actor"} and "malicious-activity" not in files["stix"]


@needs_node
def test_the_document_says_what_each_category_becomes(whole):
    job, files = whole
    objects, doc = check_stix(json.loads(files["stix"])), _kinds_in_the_doc()
    assert set(doc) <= set(ALL_CATEGORIES)
    made = {}
    for o in objects.values():
        for label in o.get("labels", []):
            made.setdefault(label.split(":")[1], set()).update(objects[r]["type"] for r in o["object_refs"] if objects[r]["type"] in OBSERVABLES and o["type"] == "observed-data")
    # A category can hold values of several kinds: what the example gives is
    # among what the document names, and a category it does not name gives none.
    for category in ALL_CATEGORIES:
        assert made[category] <= doc.get(category, (set(), set()))[0], category
        if category in doc and doc[category][0] and category != "sensitive_paths":      # known by its path here
            assert made[category], f"{category}: the document names an object the export does not make"
    values = {a["value"]: a["type"] for a in check_misp(json.loads(files["misp"]))}
    for category, value in (("emails", "jean.dupont@example.fr"), ("subdomains", "blog.example.fr"), ("bank_details", "FR7630006000011234567890189"), ("persons", "Jean Dupont")):
        assert values[value] in doc[category][1], category


# --- STIX ----------------------------------------------------------------------------

@needs_node
def test_an_observation_has_the_dates_and_the_count_of_its_captures():
    objects = check_stix(json.loads(built(JOB, "stix")["stix"]))
    kinds, email = _by_type(objects), next(o for o in objects.values() if o.get("value") == "jane@a.example")
    seen = next(o for o in kinds["observed-data"] if email["id"] in o["object_refs"])
    assert (seen["first_observed"], seen["last_observed"], seen["number_observed"]) == ("2004-03-07T04:15:09.000Z", "2025-06-27T20:47:26.000Z", 4)
    assert seen["labels"] == ["waytrace:emails", "waytrace:removed"]
    assert [r["url"] for r in seen["external_references"]] == ["https://web.archive.org/web/20040307041509/http://www.a.example/", "https://web.archive.org/web/20250627204726/https://www.a.example/"]
    # A file the index has a copy of has an address; a path without a host has none.
    dump = next(o for o in objects.values() if o.get("value") == "http://www.a.example/dump.sql")
    assert next(o for o in kinds["observed-data"] if dump["id"] in o["object_refs"])["first_observed"] == "2009-09-01T09:38:42.000Z"
    assert any("/.env" in o["content"] for o in kinds["note"]) and not any("/.env" in str(o.get("value")) for o in objects.values())
    # The capture address of a page with brackets is an address all the same.
    assert "https://web.archive.org/web/20120922234842/http://www.a.example/debug.php?a%5B%5D=1&b=(x)" in {r["url"] for o in kinds["note"] for r in o["external_references"]}
    # The group says what was read and what was not; everything is in it.
    group, = kinds["grouping"]
    assert set(group["object_refs"]) == set(objects) - {group["id"]} - {o["id"] for o in kinds["marking-definition"]}
    assert "Captures read: 5 of the 9 usable ones in the index" in group["description"] and "4 of the usable captures of the index, in all" in group["description"]


@needs_node
def test_a_relation_is_only_the_one_the_site_states():
    objects = check_stix(json.loads(built(JOB, "stix")["stix"]))
    link, = _by_type(objects)["relationship"]
    assert (objects[link["source_ref"]]["value"], link["relationship_type"], objects[link["target_ref"]]["value"]) == ("a.example", "related-to", "b.example")
    assert (link["start_time"], link["stop_time"]) == ("2004-03-07T04:15:09.000Z", "2021-06-23T22:22:24.000Z") and "canonical" in link["description"]
    # A script that redirected there states nothing: the domain was seen, that is all.
    assert any(o.get("value") == "c.example" for o in objects.values())


@needs_node
def test_a_month_is_not_an_observation():
    """No observation claims more than the one capture an old report dates."""
    files = built(OLD, "stix", "misp")
    objects = check_stix(json.loads(files["stix"]))
    seen, = _by_type(objects)["observed-data"]
    assert seen["first_observed"] == seen["last_observed"] == "2004-03-07T04:15:09.000Z" and seen["number_observed"] == 1
    note, = _by_type(objects)["note"]
    assert "First seen in 2004-03, last seen in 2009-01, in 7 captures" in note["content"] and objects[note["object_refs"][0]]["value"] == "b@a.example"
    assert not any("first_seen" in a for a in check_misp(json.loads(files["misp"])))


@needs_node
def test_the_notes_go_when_they_are_asked_for_and_only_then():
    setup = KEEP + "page.run(\"exportOrg = ' Example CERT '\");"
    files = built(JOB, "stix", "misp", setup=setup)
    objects = check_stix(json.loads(files["stix"]))
    kinds = _by_type(objects)
    author, = kinds["identity"]
    assert (author["name"], author["identity_class"]) == ("Example CERT", "organization")
    assert all(o.get("created_by_ref") == author["id"] for k in ("observed-data", "note", "grouping") for o in kinds[k])
    note, = kinds["note"]
    assert note["content"] == "Same address as the 2012 dump.\nCall her." and note["authors"] == ["Example CERT"] and "jane@a.example" in note["abstract"]
    assert {objects[r]["type"] for r in note["object_refs"]} == {"observed-data", "email-addr"}
    # Kept findings by default, once there are some; the one set aside is not there.
    assert "old@a.example" not in "".join(files.values()) and "Call her." in files["misp"]
    without = built(JOB, "stix", "misp", setup=setup, notes=False)
    assert "Call her" not in "".join(without.values()) and "note" not in _by_type(check_stix(json.loads(without["stix"])))
    # MISP takes the organisation of whoever imports: none is made up.
    assert "Example CERT" not in files["misp"]


@needs_node
def test_the_same_choice_twice_is_the_same_file_and_another_one_is_not():
    one, two = (json.loads(built(JOB, "stix")["stix"]) for _ in (0, 1))
    assert one == two
    other = json.loads(built(JOB, "stix", tlp="red")["stix"])
    a, b = {o["id"]: o for o in one["objects"]}, {o["id"]: o for o in other["objects"]}
    # Same observables, other objects: no identifier stands for two contents.
    assert {i for i in a if i in b} == {i for i, o in a.items() if o["type"] in OBSERVABLES}
    assert one["id"] != other["id"]
    first, again = (json.loads(built(JOB, "misp")["misp"])["Event"] for _ in (0, 1))
    strip = lambda e: {**e, "timestamp": 0, "Attribute": [{**x, "timestamp": 0} for x in e["Attribute"]]}  # noqa: E731
    assert strip(first) == strip(again)


@needs_node
@pytest.mark.parametrize("tlp", ["", "clear", "green", "amber", "amber+strict", "red"])
def test_the_marking_is_the_one_chosen(tlp):
    files = built(JOB, "stix", "misp", tlp=tlp)
    objects = check_stix(json.loads(files["stix"]))
    check_misp(json.loads(files["misp"]))
    want = {"": None, "clear": TLP1["white"], "amber+strict": TLP2_AMBER_STRICT}.get(tlp, TLP1.get(tlp))
    assert {i for o in objects.values() for i in o.get("object_marking_refs", [])} == ({want} if want else set())
    assert all(o.get("object_marking_refs") == [want] for o in objects.values() if o["type"] != "marking-definition") or not want
    assert json.loads(files["misp"])["Event"].get("Tag") == ([{"name": f"tlp:{tlp}"}] if tlp else None)


# --- MISP ----------------------------------------------------------------------------

@needs_node
def test_a_value_two_findings_give_is_one_attribute():
    attributes = check_misp(json.loads(built(JOB, "misp")["misp"]))
    link, = [a for a in attributes if a["value"].startswith("https://partner.example/")]
    assert link["type"] == "url" and "Outgoing links" in link["comment"] and "Iframe sources" in link["comment"]
    assert (link["first_seen"], link["last_seen"]) == ("2009-01-01T00:00:00.000000+00:00", "2021-06-23T22:22:24.000000+00:00")
    jane = next(a for a in attributes if a["value"] == "jane@a.example")
    assert (jane["type"], jane["category"]) == ("email", "Social network")
    assert "Removed. Last seen in 2025-06" in jane["comment"] and "https://web.archive.org/web/20040307041509/http://www.a.example/" in jane["comment"]


@needs_node
def test_the_hash_of_an_icon_is_a_file():
    job = {**JOB, "results": {"favicons": [{**_i("http://www.a.example/f.ico"), "url": "http://www.a.example/f.ico", "md5": "a" * 32, "sha256": "b" * 64}], "highlights": []}}
    files = built(job, "stix", "misp")
    icon, = _by_type(check_stix(json.loads(files["stix"])))["file"]
    assert icon["hashes"] == {"MD5": "a" * 32, "SHA-256": "b" * 64}
    assert ("sha256", "External analysis", "b" * 64) in {(a["type"], a["category"], a["value"]) for a in check_misp(json.loads(files["misp"]))}


# --- what a page may contain ---------------------------------------------------------

@needs_node
def test_data_stays_data_whatever_it_looks_like():
    files = built(_hostile_job(), "stix", "misp")
    objects = check_stix(json.loads(files["stix"]))
    check_misp(json.loads(files["misp"]))
    # Among the hostile values, the two that are an address are one.
    assert {o["value"] for o in objects.values() if o["type"] in ("url", "email-addr")} == {"https://target.example/admin", "x@target.example"}


@needs_node
def test_a_masked_password_is_never_an_address():
    files, masked = built(JOB, "stix", "misp"), "https://deploy:****@staging.a.example"
    objects = check_stix(json.loads(files["stix"]))
    assert any(masked in o.get("content", "") for o in objects.values()) and not any("****" in o["value"] for o in objects.values() if "value" in o)
    assert next(a for a in json.loads(files["misp"])["Event"]["Attribute"] if a["value"] == masked)["type"] == "text"


@needs_node
def test_a_long_export_gives_the_tab_back_every_few_values():
    for name, (turns, most) in turns_of("stix", "misp").items():
        assert turns >= 100 and most <= 5, (name, turns, most)
