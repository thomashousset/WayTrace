"""darknet_addresses: onion services, I2P sites, IPFS content, magnet links.

The ``Onion-Location`` header and its ``<meta http-equiv>`` are the site's
own statement of its hidden service: the operator, certainly (``declared``).
A link to an onion address is a lead (``link``). A v3 onion address carries
a checksum: base32 decoding, version byte 3, and the first two bytes of
SHA3-256(".onion checksum" + key + version) must match; that removes every
false v3 address. A v2 address (16 characters) has none and is accepted in
its exact shape only. Magnet links give a torrent hash one can search for,
IPFS links a content id that outlives the site.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import re

from .helpers import update_entity
from .registry import KEY, CategorySpec, Rule

_ONION_RE = re.compile(r"(?<![A-Za-z0-9])([a-z2-7]{56}|[a-z2-7]{16})\.onion(?![A-Za-z0-9\-]|\.[A-Za-z0-9])", re.I)
_I2P_RE = re.compile(r"(?<![A-Za-z0-9.\-])((?:[a-z0-9\-]{1,60}\.)?[a-z0-9\-]{2,60}\.i2p|[a-z2-7]{52}\.b32\.i2p)"
                     r"(?![A-Za-z0-9\-]|\.[A-Za-z0-9])", re.I)
_MAGNET_RE = re.compile(r"magnet:\?[^\s\"'<>]{0,600}?xt=urn:(btih|btmh|ed2k|sha1|tree:tiger):([A-Za-z0-9]{32,68})")
_IPFS_RE = re.compile(r"(?:ipfs://|/ipfs/|ipns://|/ipns/)(Qm[1-9A-HJ-NP-Za-km-z]{44}|baf[yk][a-z2-7]{50,60})"
                      r"|(?<![a-z0-9])(baf[yk][a-z2-7]{50,60})\.ip[fn]s\.[a-z0-9.\-]{3,60}")


def onion_v3_valid(label: str) -> bool:
    try:
        raw = base64.b32decode(label.upper())
    except (binascii.Error, ValueError):
        return False
    key, checksum, version = raw[:32], raw[32:34], raw[34:]
    return version == b"\x03" and hashlib.sha3_256(b".onion checksum" + key + version).digest()[:2] == checksum


def _record(ctx, address: str, network: str, relation: str, validated: bool) -> None:
    update_entity(ctx.accum["darknet_addresses"], address, ctx.month,
                  {"value": address, "network": network, "relation": relation, "validated": validated})


def _onions(ctx, text: str, relation: str) -> None:
    for m in _ONION_RE.finditer(text):
        label = m.group(1).lower()
        if len(label) == 56:
            if onion_v3_valid(label):
                _record(ctx, f"{label}.onion", "onion_v3", relation, True)
        else:
            _record(ctx, f"{label}.onion", "onion_v2", relation, False)


def extract_darknet_addresses(ctx) -> None:
    for name, value in (ctx.response_headers or {}).items():
        if str(name).lower() == "onion-location" and isinstance(value, str):
            _onions(ctx, value, "declared")
    for node in ctx.tree.css("meta[http-equiv]"):
        if (node.attributes.get("http-equiv") or "").strip().lower() == "onion-location":
            _onions(ctx, node.attributes.get("content") or "", "declared")
    text = ctx.raw_text
    _onions(ctx, text, "link")
    for m in _I2P_RE.finditer(text):
        _record(ctx, m.group(1).lower(), "i2p", "link", False)
    for m in _MAGNET_RE.finditer(text):
        _record(ctx, f"magnet:{m.group(1).lower()}:{m.group(2).lower()}", "magnet", "link", False)
    for m in _IPFS_RE.finditer(text):
        _record(ctx, f"ipfs:{m.group(1) or m.group(2)}", "ipfs", "link", False)


CATEGORY = CategorySpec(
    name="darknet_addresses", level="PIVOT", group="content",
    label={"en": "Darknet addresses", "fr": "Adresses darknet"},
    description={
        "en": "Onion services (v3 addresses checked), I2P sites, IPFS content ids and magnet links; an Onion-Location "
              "header or meta tag is the site's own statement of its hidden service.",
        "fr": "Services onion (adresses v3 vérifiées), sites I2P, identifiants de contenu IPFS et liens magnet ; un "
              "en-tête ou une balise Onion-Location est la déclaration, par le site, de son service caché.",
    },
    fields=(("value", KEY), ("network", ""), ("relation", "")),
    value=("value",),
    extract=extract_darknet_addresses,
    rules=(
        Rule("PIVOT", "{count} onion service(s) the site declares as its own",
             "The site states this hidden service is its own: same operator, other audience",
             where=lambda item: item.get("relation") == "declared", key="pivot.darknet_addresses.declared"),
        Rule("PIVOT", "{count} darknet address(es) or content id(s) linked",
             "Onion and I2P links, IPFS ids and magnet hashes outlive the page: search them",
             where=lambda item: item.get("relation") != "declared", key="pivot.darknet_addresses"),
    ),
    other_fields="`validated`",
)
