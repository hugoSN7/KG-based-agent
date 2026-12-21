"""The made-up names and values of the SPARQL examples, and the object of the healthy campus_small each stands for in
the tests.

The query and update examples (examples/network_examples.ttl, examples/network_update_examples.ttl, and
KG_sparql_simple's) are written with names and values of no lab: devices node1 to node3, the documentation prefixes
192.0.2.0/24 and 198.51.100.0/24 (203.0.113.0/24, the third, is the sme labs' Internet), VLAN 999, ZONE-A, POLICY-A. What the model reads of them is the
form of a query or of a change, and nothing of the network under repair (2026-12-18, Hugo: until then they were
written with campus_small's names and values, and their update examples were the repairs of the bench's faults).

The tests run each example on the campus_small graph all the same: `instantiate` writes campus_small's names and
values in place of the made-up ones, in every form an example writes them (an address as is, with %2F in a simple
IRI, with underscores in a baseV2 IRI; a VLAN number bare or in `:VLANid_<n>`; a name as is or in lower case, as a
search for text writes it). `lab_terms` holds what no example may name: the nodes, the addresses and the zones of
every topology of the bench.
"""
from __future__ import annotations

import re
from functools import cache
from pathlib import Path

import yaml

#: Each made-up name or value, and the campus_small one it stands for in the tests. An interface name is made up for
#: one device only, so that it stands for one interface.
STANDS_FOR: dict[str, str] = {
    "node1": "firewall",
    "node2": "switch-access-1",
    "node3": "dns-dmz",
    "host1": "host-access-1",
    "eth8.998": "eth1.100",  # node1's
    "eth8": "eth1",          # node1's
    "eth9": "eth7",          # node1's
    "eth6": "eth1",          # node3's
    "Ethernet8": "Ethernet1",  # node2's
    "ZONE-A": "TRUST",
    "POLICY-A": "TRUST-DMZ",
    "GROUP-B": "SRV-FTP",
    "RULE-B": "ACCES-FTP-junos-ping",
    "198.51.100.0/24": "10.1.0.0/24",
    "192.0.2.53/32": "10.0.3.53/32",
    "192.0.2.80": "172.16.1.10",
    "192.0.2.1": "10.255.254.1",
    "198.51.100.254": "172.16.3.254",
    "198.51.100.53": "172.16.3.53",
    "192.0.2.150": "10.0.0.150",  # a host's address, learnt in an ARP table
    "198.51.100.": "10.1.0.",     # the start of an address of 198.51.100.0/24
}
#: The made-up VLAN numbers, and campus_small's.
VLANS: dict[int, int] = {999: 110}

TOPOLOGIES = Path(__file__).resolve().parents[3] / "scenarios" / "topologies"
#: What every network has, which names no lab: the default route.
UNIVERSAL = {"0.0.0.0", "0.0.0.0/0"}
_ADDRESS = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}(?:/\d{1,2})?\b")


def _forms(made_up: str, real: str):
    yield made_up, real
    if "/" in made_up:
        yield made_up.replace("/", "%2F"), real.replace("/", "%2F")
    if re.search(r"[./]", made_up):
        yield re.sub(r"[./]", "_", made_up), re.sub(r"[./]", "_", real)
    if made_up.lower() != made_up:
        yield made_up.lower(), real.lower()


@cache
def _table() -> tuple[dict[str, str], re.Pattern[str]]:
    table: dict[str, str] = {}
    for made_up, real in STANDS_FOR.items():
        for form, value in _forms(made_up, real):
            table.setdefault(form, value)
    # The longest first, in one pass: a value written in is never replaced again.
    pattern = re.compile("|".join(re.escape(form) for form in sorted(table, key=len, reverse=True)))
    return table, pattern


def instantiate(text: str) -> str:
    """`text` with campus_small's names and values in place of the made-up ones."""
    table, pattern = _table()
    text = pattern.sub(lambda found: table[found.group(0)], text)
    for made_up, real in VLANS.items():
        text = re.sub(rf"(?<![\w.]){made_up}(?![\w.])", str(real), text)
        text = text.replace(f"VLANid_{made_up}", f"VLANid_{real}")
    return text


@cache
def lab_terms() -> frozenset[str]:
    """The nodes, the addresses (with and without their prefix length) and the zones of every topology of the bench."""
    terms: set[str] = set()
    for path in sorted(TOPOLOGIES.glob("*.yaml")):
        text = path.read_text(encoding="utf-8")
        topology = (yaml.safe_load(text) or {}).get("topology") or {}
        for group in ("nodes", "optional_nodes"):
            terms.update((topology.get(group) or {}).keys())
        for address in _ADDRESS.findall(text):
            terms.update({address, address.split("/")[0]})
        # The zones of the segments and of the interfaces, as the enforcers name them (TRUST, DMZ...); not a
        # segment's security_zone, a word of the scenarios' own (corp, site, management...).
        terms.update(re.findall(r"\bzone:\s*([A-Z][\w-]*)", text))
    return frozenset(terms - UNIVERSAL)


def lab_terms_in(text: str) -> set[str]:
    """The terms of `lab_terms` that `text` names, as a word of its own or as a part of a baseV2 IRI, where `_`
    separates the parts and an address is written with underscores (:L3Interface_firewall_eth1_100,
    :Route_firewall_default_10_1_0_0_24)."""
    found = set()
    for term in lab_terms():
        forms = {term, re.sub(r"[./]", "_", term)}
        if any(re.search(rf"(?<![A-Za-z0-9.\-]){re.escape(form)}(?![A-Za-z0-9\-]|[._]\d)", text) for form in forms):
            found.add(term)
    return found
