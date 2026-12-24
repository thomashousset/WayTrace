"""STIX 2.1 and the MISP core format, as rules a file is held against.

Written from the two standards, without the libraries that implement them:
nothing here is a dependency of WayTrace, and nothing here reads
frontend/caseexport.js. A rule that is a MUST of the STIX 2.1 specification is
an assertion; so are the SHOULDs the export claims to follow (UUIDv5 for the
observables, the vocabularies). What a real platform adds on top of the
standard cannot be told from here: docs/SCHEMA.md says so.
"""
from __future__ import annotations

import ipaddress
import json
import re
import uuid
from datetime import datetime
from urllib.parse import urlsplit

# ---------------------------------------------------------------------------
# STIX 2.1
# ---------------------------------------------------------------------------

# Section 2.9: the namespace of the deterministic identifiers of observables.
OBSERVABLE_NS = uuid.UUID("00abedb4-aa42-466c-9c01-fed23315a9b7")

# Section 3.2: the properties every object of a kind may have.
_COMMON = {"type", "spec_version", "id", "created_by_ref", "created", "modified", "revoked", "labels", "confidence",
           "lang", "external_references", "object_marking_refs", "granular_markings", "extensions"}
_COMMON_SCO = {"type", "spec_version", "id", "object_marking_refs", "granular_markings", "defanged", "extensions"}

# type -> (required, optional) properties of its own, for what the export makes.
DOMAIN_OBJECTS = {
    "identity": ({"name"}, {"description", "roles", "identity_class", "sectors", "contact_information"}),
    "observed-data": ({"first_observed", "last_observed", "number_observed", "object_refs"}, set()),
    "note": ({"content", "object_refs"}, {"abstract", "authors"}),
    "grouping": ({"context", "object_refs"}, {"name", "description"}),
}
RELATIONSHIPS = {"relationship": ({"relationship_type", "source_ref", "target_ref"}, {"description", "start_time", "stop_time"})}
# type -> (required, optional, the properties its identifier is made of)
OBSERVABLES = {
    "domain-name": ({"value"}, {"resolves_to_refs"}, ("value",)),
    "email-addr": ({"value"}, {"display_name", "belongs_to_ref"}, ("value",)),
    "url": ({"value"}, set(), ("value",)),
    "ipv4-addr": ({"value"}, {"resolves_to_refs", "belongs_to_refs"}, ("value",)),
    "ipv6-addr": ({"value"}, {"resolves_to_refs", "belongs_to_refs"}, ("value",)),
    "software": ({"name"}, {"cpe", "swid", "languages", "vendor", "version"}, ("name", "cpe", "swid", "vendor", "version")),
    "user-account": (set(), {"user_id", "credential", "account_login", "account_type", "display_name", "is_service_account",
                             "is_privileged", "can_escalate_privs", "is_disabled", "account_created", "account_expires",
                             "credential_last_changed", "account_first_login", "account_last_login"},
                     ("account_type", "user_id", "account_login")),
    "file": (set(), {"hashes", "size", "name", "name_enc", "magic_number_hex", "mime_type", "ctime", "mtime", "atime",
                     "parent_directory_ref", "contains_refs", "content_ref"},
             ("hashes", "name", "parent_directory_ref", "extensions")),
}
IDENTITY_CLASSES = {"individual", "group", "system", "organization", "class", "unknown"}
GROUPING_CONTEXTS = {"suspicious-activity", "malware-analysis", "unspecified"}
HASHES = {"MD5": 32, "SHA-1": 40, "SHA-256": 64, "SHA-512": 128}

# Section 7.2.1.4: the only four instances of the TLP marking type.
TLP1 = {
    "white": "marking-definition--613f2e26-407d-48c7-9eca-b8e91df99dc9",
    "green": "marking-definition--34098fce-860f-48ae-8e50-ebd3cc5e41da",
    "amber": "marking-definition--f88d31f6-486f-44da-b317-01333bde0b82",
    "red": "marking-definition--5e57c739-391a-4eb3-b6be-7d15ca92d5ed",
}
# The extension OASIS published for TLP 2.0, and its AMBER+STRICT.
TLP2_EXTENSION = "extension-definition--60a3c5c5-0d10-413e-aab3-9e08dde9e88d"
TLP2_AMBER_STRICT = "marking-definition--939a9414-2ddd-4d32-a0cd-375ea402b003"

_ID = re.compile(r"^([a-z0-9][a-z0-9-]{1,248}[a-z0-9])--([0-9a-f]{8}-[0-9a-f]{4}-([1-5])[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12})$")
_TIME = re.compile(r"^\d{4}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])T(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(\.\d+)?Z$")
_LABEL = r"(?!-)[A-Za-z0-9-]{1,63}(?<!-)"
_DOMAIN = re.compile(rf"^(?=.{{1,253}}$)(?:{_LABEL}\.)+(?![0-9]+$){_LABEL}$")
# RFC 3986: the characters an address may hold, percent-encoding included.
_URI = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:(?:[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=]|%[0-9A-Fa-f]{2})+$")


def canonical_json(value) -> str:
    """RFC 8785 for what the export hashes: strings and objects of strings."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _time(value: str, millis: bool = False) -> datetime:
    m = _TIME.match(value)
    assert m, f"not a STIX timestamp: {value!r}"
    # Section 3.2: created and modified have exactly three digits after the second.
    assert not millis or (m.group(1) and len(m.group(1)) == 4), value
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def is_uri(value: str) -> bool:
    if not _URI.match(value) or value.count("#") > 1:
        return False
    parts = urlsplit(value)
    # Brackets are for the address of a host only.
    return bool(parts.netloc) and "[" not in parts.path + parts.query + parts.fragment


def _no_empty(o, where: str) -> None:
    """Section 3.1 and the common types: no null, no empty list, no empty text
    where a text is asked for, names in snake case."""
    if isinstance(o, dict):
        assert o, f"empty object in {where}"
        for k, v in o.items():
            assert re.fullmatch(r"[a-z0-9_]{3,250}", k) or k in HASHES or k in ("id", "to") or k.startswith("extension-definition--"), (where, k)
            assert v is not None and v != "", (where, k)
            _no_empty(v, f"{where}.{k}")
    elif isinstance(o, list):
        assert o, f"empty list in {where}"
        for v in o:
            _no_empty(v, where)
    elif isinstance(o, str):
        assert "\x00" not in o and not re.search("[\ud800-\udfff]", o), where


def _check_observable(o: dict) -> None:
    kind = o["type"]
    _required, _optional, named = OBSERVABLES[kind]
    value = o.get("value")
    if kind == "domain-name":
        assert _DOMAIN.match(value), value
    elif kind == "email-addr":
        local, _, host = value.rpartition("@")
        assert re.fullmatch(r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~.-]+", local) and ".." not in local and _DOMAIN.match(host), value
    elif kind == "url":
        assert is_uri(value), value
    elif kind in ("ipv4-addr", "ipv6-addr"):
        assert ipaddress.ip_network(value, strict=False).version == int(kind[3]), value
    elif kind == "user-account":
        assert set(o) & (OBSERVABLES[kind][1])
        assert o["account_type"] == o["account_type"].lower()
    elif kind == "file":
        assert "hashes" in o or "name" in o
        for name, digest in o.get("hashes", {}).items():
            assert re.fullmatch(rf"[0-9a-f]{{{HASHES[name]}}}", digest)
    # Section 2.9: UUIDv5 of the canonical JSON of the contributing properties;
    # of several hashes, one: MD5, else SHA-1, else SHA-256, else SHA-512.
    parts = {k: o[k] for k in named if k in o}
    if "hashes" in parts:
        first = next(h for h in HASHES if h in parts["hashes"])
        parts["hashes"] = {first: parts["hashes"][first]}
    assert o["id"] == f"{kind}--{uuid.uuid5(OBSERVABLE_NS, canonical_json(parts))}", o


def check_stix(bundle: dict) -> dict[str, dict]:
    """The bundle is a STIX 2.1 one, each object valid and every reference
    resolved. Its objects, by identifier."""
    assert set(bundle) == {"type", "id", "objects"} and bundle["type"] == "bundle"
    assert _ID.match(bundle["id"]).group(1) == "bundle"
    objects = {o["id"]: o for o in bundle["objects"]}
    assert len(objects) == len(bundle["objects"]), "an identifier twice in a bundle"
    for o in bundle["objects"]:
        kind = o["type"]
        _no_empty(o, kind)
        assert _ID.match(o["id"]).group(1) == kind and o["spec_version"] == "2.1", o["id"]
        if kind == "marking-definition":
            _check_marking(o)
            continue
        if kind in OBSERVABLES:
            required, optional, _named = OBSERVABLES[kind]
            common = _COMMON_SCO
            _check_observable(o)
        else:
            table = DOMAIN_OBJECTS if kind in DOMAIN_OBJECTS else RELATIONSHIPS
            assert kind in table, f"a type the export has no reason to make: {kind}"
            required, optional = table[kind]
            common = _COMMON
            assert _time(o["created"], True) <= _time(o["modified"], True)
        assert required <= set(o) <= required | optional | common, (kind, set(o))
        _check_common(o, objects)
        _check_own(o, objects)
    return objects


def _check_marking(o: dict) -> None:
    if o["id"] == TLP2_AMBER_STRICT:
        assert o == {"type": "marking-definition", "spec_version": "2.1", "id": TLP2_AMBER_STRICT, "created": "2022-10-01T00:00:00.000Z",
                     "name": "TLP:AMBER+STRICT", "extensions": {TLP2_EXTENSION: {"extension_type": "property-extension", "tlp_2_0": "amber+strict"}}}
        return
    color = o["definition"]["tlp"]
    assert o == {"type": "marking-definition", "spec_version": "2.1", "id": TLP1[color], "created": "2017-01-20T00:00:00.000Z",
                 "definition_type": "tlp", "name": f"TLP:{color.upper()}", "definition": {"tlp": color}}


def _check_common(o: dict, objects: dict) -> None:
    if "created_by_ref" in o:
        assert objects[o["created_by_ref"]]["type"] == "identity"
    for ref in o.get("object_marking_refs", []):
        assert objects[ref]["type"] == "marking-definition"
    if "lang" in o:
        assert re.fullmatch(r"[a-z]{2,3}(-[A-Z]{2})?", o["lang"])
    for label in o.get("labels", []):
        assert isinstance(label, str)
    for ref in o.get("external_references", []):
        assert ref["source_name"] and set(ref) & {"description", "url", "external_id"}
        assert set(ref) <= {"source_name", "description", "url", "hashes", "external_id"}
        assert "url" not in ref or is_uri(ref["url"]), ref


def _check_own(o: dict, objects: dict) -> None:
    kind = o["type"]
    refs = o.get("object_refs", [])
    assert len(refs) == len(set(refs)) and all(r in objects for r in refs), "a reference to nothing"
    if kind == "identity":
        assert o.get("identity_class", "unknown") in IDENTITY_CLASSES
    elif kind == "observed-data":
        assert _time(o["first_observed"]) <= _time(o["last_observed"])
        assert type(o["number_observed"]) is int and 1 <= o["number_observed"] <= 999_999_999
        kinds = {objects[r]["type"] for r in refs}
        assert kinds <= set(OBSERVABLES) | set(RELATIONSHIPS) and kinds & set(OBSERVABLES), kinds
    elif kind == "grouping":
        assert o["context"] in GROUPING_CONTEXTS
    elif kind == "relationship":
        assert re.fullmatch(r"[a-z0-9-]+", o["relationship_type"])
        for end in ("source_ref", "target_ref"):
            assert objects[o[end]]["type"] not in ("relationship", "bundle", "marking-definition")
        if "stop_time" in o:
            assert _time(o["start_time"]) < _time(o["stop_time"])
        elif "start_time" in o:
            _time(o["start_time"])


# ---------------------------------------------------------------------------
# MISP core format
# ---------------------------------------------------------------------------

# attribute type -> the categories it can be filed under (describeTypes), for
# the types the export writes; and what its value has to look like.
_NETWORK = {"Payload delivery", "Payload installation", "Network activity", "External analysis", "Artifacts dropped", "Attribution"}
MISP_TYPES = {
    "domain": (_NETWORK - {"Payload installation", "Artifacts dropped", "Attribution"}, _DOMAIN),
    "hostname": (_NETWORK - {"Payload installation", "Artifacts dropped", "Attribution"}, _DOMAIN),
    "url": (_NETWORK - {"Payload installation", "Artifacts dropped", "Attribution"}, re.compile(r"^[a-z][a-z0-9+.-]*://\S+$")),
    "ip-dst": (_NETWORK - {"Payload installation", "Artifacts dropped", "Attribution"}, re.compile(r"^[0-9a-f:.]+$")),
    "email": ({"Payload delivery", "Social network", "Attribution"}, re.compile(r"^\S+@\S+$")),
    "sha256": ({"Payload delivery", "Artifacts dropped", "Payload installation", "External analysis"}, re.compile(r"^[0-9a-f]{64}$")),
    "twitter-id": ({"Social network"}, re.compile(r"^\S+$")),
    "jabber-id": ({"Social network"}, re.compile(r"^\S+@\S+$")),
    "phone-number": ({"Financial fraud", "Person", "Other"}, re.compile(r"^[+0-9][0-9 .()-]+$")),
    "full-name": ({"Person"}, re.compile(r"\S")),
    "btc": ({"Financial fraud"}, re.compile(r"^(?:bc1|[13])[a-zA-HJ-NP-Z0-9]{25,59}$")),
    "xmr": ({"Financial fraud"}, re.compile(r"^4[0-9AB][1-9A-HJ-NP-Za-km-z]{93,104}$")),
    "dash": ({"Financial fraud"}, re.compile(r"^X[1-9A-HJ-NP-Za-km-z]{33}$")),
    "iban": ({"Financial fraud"}, re.compile(r"^[A-Z]{2}\d{2}[A-Z0-9]{10,30}$")),
    "bic": ({"Financial fraud"}, re.compile(r"^[A-Z0-9]{8}(?:[A-Z0-9]{3})?$")),
    "text": ({"Social network", "Other", "External analysis", "Person"}, re.compile(r"\S")),
    "comment": ({"Other", "External analysis", "Network activity"}, re.compile(r"\S")),
}
MISP_TLP = {"tlp:clear", "tlp:green", "tlp:amber", "tlp:amber+strict", "tlp:red"}
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-5][0-9a-f]{3}-[089ab][0-9a-f]{3}-[0-9a-f]{12}$")
_EPOCH = re.compile(r"^\d{1,10}$")


def check_misp(document: dict) -> list[dict]:
    """The document is one event an instance can import. Its attributes."""
    assert set(document) == {"Event"}
    event = document["Event"]
    assert set(event) <= {"uuid", "info", "date", "timestamp", "threat_level_id", "analysis", "distribution", "published", "Tag", "Attribute"}
    assert _UUID.match(event["uuid"]) and event["info"].strip() and _EPOCH.match(event["timestamp"])
    datetime.strptime(event["date"], "%Y-%m-%d")
    assert event["threat_level_id"] in {"1", "2", "3", "4"} and event["analysis"] in {"0", "1", "2"}
    assert event["distribution"] in {"0", "1", "2", "3"} and event["published"] is False
    for tag in event.get("Tag", []):
        assert set(tag) == {"name"} and tag["name"] in MISP_TLP
    seen, uuids = set(), {event["uuid"]}
    for a in event["Attribute"]:
        assert set(a) <= {"uuid", "timestamp", "type", "category", "value", "comment", "to_ids", "distribution",
                          "disable_correlation", "deleted", "first_seen", "last_seen"}
        assert _UUID.match(a["uuid"]) and a["uuid"] not in uuids, "a uuid twice"
        uuids.add(a["uuid"])
        assert _EPOCH.match(a["timestamp"]) and a["distribution"] in {"0", "1", "2", "3", "5"}
        assert a["to_ids"] is False and a["deleted"] is False and type(a["disable_correlation"]) is bool
        categories, shape = MISP_TYPES[a["type"]]
        assert a["category"] in categories, (a["type"], a["category"])
        # MISP trims a value and refuses an empty one, and the same one twice.
        assert a["value"] and a["value"] == a["value"].strip() and "\x00" not in a["value"], a
        assert shape.search(a["value"]), (a["type"], a["value"])
        key = (a["category"], a["type"], a["value"])
        assert key not in seen, f"twice in an event: {key}"
        seen.add(key)
        assert isinstance(a["comment"], str)
        assert ("first_seen" in a) == ("last_seen" in a)
        if "first_seen" in a:
            for moment in (a["first_seen"], a["last_seen"]):
                assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}\+00:00", moment), moment
            assert datetime.fromisoformat(a["first_seen"]) <= datetime.fromisoformat(a["last_seen"])
    return event["Attribute"]
