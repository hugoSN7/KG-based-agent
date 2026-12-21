"""The five domains of the specialists of KG_sparql_full_specialists and KG_sparql_simple_specialists, each in the
ontology of its subject: baseV2 for the first (`sut/KG_sparql_full/ontology/ontologyMultiLayers.ttl`), simpleV2 for the
second (`sut/KG_sparql_simple/ontology/ontologySimple.ttl`).

The split is the graph build's own: one Turtle file per layer (`generate_rml_L1.py` ... `generate_rml_software.py`,
`instances_<layer>.ttl`), which kg_layer_agentic_ai's tools follow too, with L1 and L2 read by one specialist so that
the orchestrator has five read tools to choose from, not six. A device and its operating system, and where a fact comes
from (`factKind`, `fact_kind`), are **anchors**: every domain reads them, since a domain is entered at a device.

- `interfaces`, L1 and L2: the ports, their admin status and MTU, the cables, the switching interfaces (access or
  trunk, their VLANs), the VLANs, MLAG, the MAC tables.
- `routing`, L3: the IP interfaces (addresses, subnets, VLAN, routing instance), the device's forwarding, the routing
  tables and their routes, the ARP tables.
- `filtering`, L4: the security zones, the zone-pair policies and hooks, the rulesets and their rules, the address
  and port objects, NAT.
- `services`: the DHCP and DNS services, the pools and their reservations, the processes a device runs.
- `qos`: the QoS rules, their filters, priorities, rates and ceilings.

**baseV2.** A class has one home: a domain, or the anchors (`FULL_CLASSES`, `FULL_ANCHORS`). A relation's sentence for
one pair of classes (`verbalize`) belongs to the domain of each end, so a relation that links two domains (the zone of
an L3 interface, the L2 interface a QoS rule is on) is read by both: the specialist follows the link to the object at
its other end, whose values are another's to read. A relation between an anchor and nothing else (a device's OS, where
a fact comes from) is every domain's. The relations a device holds as values have no class at their other end, so
their domain is said here (`FULL_RELATION_DOMAINS`).

**simpleV2.** The eight types are no split by layer: a Device and an Interface hold keys of several domains. A
sentence of KG_sparql_simple's `# Ontology` section about one of them goes to the domains of the key it starts with
(`SIMPLE_SENTENCE_DOMAINS`), and a sentence about any other type to that type's domain (`SIMPLE_TYPE_DOMAINS`).

Both splits are checked against the ontologies shipped (tests/test_domains.py): every class, relation, type and key
has a home, and every sentence of the base section reaches at least one domain.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

from rdflib import Graph

from sut.KG_sparql_full.ontology import verbalize as _verbalize

#: The domains, in the order the orchestrator's tools and the record list them.
DOMAINS = ("interfaces", "routing", "filtering", "services", "qos")
#: The home of what every domain reads.
ANCHOR = "anchor"
#: The orchestrator's tool that asks each domain's specialist.
READ_TOOLS = {domain: f"read_{domain}" for domain in DOMAINS}

# --- baseV2 -------------------------------------------------------------------------------------

#: Each class of baseV2 by its domain.
FULL_CLASSES: dict[str, tuple[str, ...]] = {
    "interfaces": ("PhysicalChassis", "L1Interface", "L2Interface", "VLANid", "MlagId", "MLAGDomain", "MACAddress",
                   "MACTable", "MACTableEntry"),
    "routing": ("L3Interface", "Subnet", "Routing_Table", "Route", "ARPTable", "ARPEntry"),
    "filtering": ("SecurityZone", "ZonePairPolicy", "HookPolicy", "RulesetApplication", "FirewallRuleset",
                  "FirewallRule", "AddressObject", "AddressGroup", "NetworkGroup", "PortObject", "NATRule",
                  "NATAction"),
    "services": ("NetworkService", "DHCPService", "DNSService", "DHCPPool", "DHCPStaticMapping", "NetworkProcess",
                 "ForwardingL2", "TrafficFiltering"),
    "qos": ("QoSRule", "Discriminant", "Priority", "TransmitRate", "ShapingRate", "QoSProtocol"),
}
#: The classes every domain reads: the device, its operating system, and the superclass of the learnt tables.
FULL_ANCHORS = ("Device", "NetworkOS", "ObservedState")
#: The domains of the relations whose ends do not say it: the values a Device holds (its forwarding, its MLAG
#: settings), MLAG's links from the device to an interface, and a rate any QoS node holds.
FULL_RELATION_DOMAINS: dict[str, tuple[str, ...]] = {
    "ipForwarding": ("routing",),
    "mlagLocalInterface": ("interfaces",),
    "mlagPeerAddress": ("interfaces",),
    "mlag_dual_primary_action": ("interfaces",),
    "mlag_heartbeat_address": ("interfaces",),
    "mlag_local_interface": ("interfaces",),
    "mlag_peer_address": ("interfaces",),
    "mlag_reload_delay": ("interfaces",),
    "rateValue": ("qos",),
}


def full_home(cls: str | None) -> str:
    """The domain of a baseV2 class, or `ANCHOR`; None (any object) is the anchors'. A class no domain holds raises:
    a class added to the ontology is placed here before a specialist reads it."""
    if cls is None or cls in FULL_ANCHORS:
        return ANCHOR
    for domain, classes in FULL_CLASSES.items():
        if cls in classes:
            return domain
    raise KeyError(f"the class {cls} of baseV2 is in no domain: place it in FULL_CLASSES or FULL_ANCHORS")


def full_keep_pair(domain: str) -> _verbalize.KeepPair:
    """Whether `domain` reads a relation's sentence for one pair of classes (`verbalize.KeepPair`)."""

    def keep(name: str, subject: str | None, target: str | None, datatype: bool) -> bool:
        if name in FULL_RELATION_DOMAINS:
            return domain in FULL_RELATION_DOMAINS[name] or ANCHOR in FULL_RELATION_DOMAINS[name]
        ends = {full_home(subject), ANCHOR if datatype or target is None else full_home(target)}
        return domain in ends or ends == {ANCHOR}

    return keep


def full_keep_class(domain: str) -> _verbalize.KeepClass:
    """Whether `domain` reads a sentence about a class: its own classes' and the anchors'."""
    return lambda cls, kind_of: full_home(cls) in (domain, ANCHOR)


def full_section(domain: str, ontology: Path = _verbalize.ONTOLOGY) -> str:
    """The part of baseV2 `domain` reads, in KG_sparql_full's sentences (`verbalize`), without the heading."""
    return _verbalize.verbalize(Graph().parse(ontology), keep_pair=full_keep_pair(domain),
                                keep_class=full_keep_class(domain))


@lru_cache(maxsize=None)
def full_relation_domains(ontology: Path = _verbalize.ONTOLOGY) -> dict[str, frozenset[str]]:
    """Each relation of baseV2 with the domains that read it (all five for an anchor's)."""
    graph = Graph().parse(ontology)
    found: dict[str, set[str]] = {}
    for domain in DOMAINS:
        keep = full_keep_pair(domain)

        def record(name: str, subject: str | None, target: str | None, datatype: bool, _domain=domain,
                   _keep=keep) -> bool:
            if _keep(name, subject, target, datatype):
                found.setdefault(name, set()).add(_domain)
            return False

        _verbalize.verbalize(graph, keep_pair=record, keep_class=lambda cls, kind_of: False)
    return {name: frozenset(domains) for name, domains in found.items()}


# --- simpleV2 -----------------------------------------------------------------------------------

#: Each type of simpleV2, parts included, by its domain.
SIMPLE_TYPES: dict[str, tuple[str, ...]] = {
    "interfaces": ("MLAG", "MACEntry"),
    "routing": ("Route", "VRF", "ARPEntry"),
    "filtering": ("Zone", "Ruleset", "Rule", "Application", "NATRule"),
    "services": ("DHCPPool", "StaticMapping", "Service"),
    "qos": ("QoSRule", "Match"),
}
#: The types every domain reads: a Device, its OS, and an Interface, whose keys are of several domains.
SIMPLE_ANCHOR_TYPES = ("Device", "OS", "Interface")
#: The classes of baseV2 (`nm:`) the simple graph keeps as they are, by their domain: the address objects a rule names.
SIMPLE_BASE_CLASSES: dict[str, tuple[str, ...]] = {"filtering": ("AddressObject", "NetworkGroup")}
#: The keys of simpleV2 by the domains that read them; a key of an Interface or a Device may be several domains'.
SIMPLE_KEYS: dict[str, tuple[str, ...]] = {
    "interfaces": ("admin_status", "admin_status_L1", "admin_status_L2", "admin_status_L3", "mtu", "mtu_L1",
                   "mtu_L2", "mtu_L3", "mode", "vlans", "vlan", "bound_to", "cabled_to", "mlag_id", "mlag",
                   "mac_table", "mac_observed_at", "domain", "peer_link", "local_interface", "local_interface_name",
                   "peer_address", "peer_address_value", "heartbeat_address", "dual_primary_action", "reload_delay"),
    "routing": ("admin_status", "admin_status_L3", "mtu", "mtu_L3", "vlan", "bound_to", "addresses", "vrf",
                "ip_forwarding", "vrfs", "vrf_type", "arp_table", "arp_type", "arp_observed_at", "next_hop", "discard",
                "metric", "preference"),
    "filtering": ("zone", "applied", "rules", "action", "state", "destination_port", "from_zone", "to_zone", "hook",
                  "table", "chain", "at", "nat_type", "rule_set", "translation", "original_port", "translated_port",
                  "inbound_interface", "outbound_interface", "default_action"),
    "services": ("services", "processes", "service", "listens_on", "resolver", "pools", "gateway", "dns_servers",
                 "domain_name", "domain_search", "lease_seconds", "range_low", "range_high", "subnet", "subnet_id",
                 "static_mappings"),
    "qos": ("shaping_rate", "match", "priority", "rate", "class_ceiling", "circuit_ceiling", "dscp", "application",
            "source_prefix", "filter_preference"),
}
#: The keys every domain reads: names, ids, the device, and keys several types share in the same sense.
SIMPLE_ANCHOR_KEYS = ("id", "name", "device", "label", "interface", "ip", "mac", "protocol", "order", "source",
                      "destination", "fact_kind", "os", "vendor", "version", "hasComponent")
#: The domain of a bullet of the `# Ontology` section about a type other than a Device or an Interface.
SIMPLE_TYPE_DOMAINS = {"Zone": "filtering", "Ruleset": "filtering", "Route": "routing", "NATRule": "filtering",
                       "DHCPPool": "services", "QoSRule": "qos"}
#: The domains of a sentence of the Device and Interface bullets, by the key it starts with; a sentence that starts
#: with no key (the bullet's first, or one that says what an Interface is) is the anchors'.
SIMPLE_SENTENCE_DOMAINS: dict[str, dict[str, tuple[str, ...]]] = {
    "Device": {"fact_kind": (ANCHOR,), "os": (ANCHOR,), "processes": ("services",), "ip_forwarding": ("routing",),
               "services": ("services",), "vrfs": ("routing",), "arp_table": ("routing", "interfaces"),
               "mlag": ("interfaces",)},
    "Interface": {"admin_status": ("interfaces", "routing"), "mode": ("interfaces",), "vlans": ("interfaces",),
                  "vlan": ("interfaces", "routing"), "bound_to": ("interfaces", "routing"),
                  "addresses": ("routing",), "mac": ("interfaces",), "zone": ("filtering",), "vrf": ("routing",),
                  "shaping_rate": ("qos",), "mlag_id": ("interfaces",), "cabled_to": ("interfaces",)},
}
_BULLET = re.compile(r"^- (\w+): ")
_SENTENCE_END = re.compile(r"(?<=\.)\s+(?=[`A-Z])")
_LEADING_KEY = re.compile(r"^`(\w+)`")


def simple_type_home(name: str) -> str:
    if name in SIMPLE_ANCHOR_TYPES:
        return ANCHOR
    for domain, types in SIMPLE_TYPES.items():
        if name in types:
            return domain
    raise KeyError(f"the type {name} of simpleV2 is in no domain: place it in SIMPLE_TYPES or SIMPLE_ANCHOR_TYPES")


def simple_sentences(section: str) -> list[tuple[str, str, tuple[str, ...]]]:
    """The section cut where a domain may keep a piece: (the piece, the bullet's type or "", its domains). A paragraph
    outside the bullets is the anchors'; a bullet about a type other than a Device or an Interface is its type's
    domain's whole; those two bullets go sentence by sentence (`SIMPLE_SENTENCE_DOMAINS`)."""
    pieces: list[tuple[str, str, tuple[str, ...]]] = []
    for line in section.strip().split("\n"):
        if not line.strip():
            pieces.append(("", "", (ANCHOR,)))
            continue
        bullet = _BULLET.match(line)
        if bullet is None:
            pieces.append((line, "", (ANCHOR,)))
            continue
        kind = bullet.group(1)
        if kind not in SIMPLE_SENTENCE_DOMAINS:
            if kind not in SIMPLE_TYPE_DOMAINS:
                raise KeyError(f"the bullet of the type {kind} is in no domain: place it in SIMPLE_TYPE_DOMAINS")
            pieces.append((line, kind, (SIMPLE_TYPE_DOMAINS[kind],)))
            continue
        for index, sentence in enumerate(_SENTENCE_END.split(line)):
            key = _LEADING_KEY.match(sentence)
            if index == 0 or key is None:
                pieces.append((sentence, kind, (ANCHOR,)))
            elif key.group(1) in SIMPLE_SENTENCE_DOMAINS[kind]:
                pieces.append((sentence, kind, SIMPLE_SENTENCE_DOMAINS[kind][key.group(1)]))
            else:
                raise KeyError(f"a sentence of the {kind} bullet starts with `{key.group(1)}`, which is in no "
                               "domain: place it in SIMPLE_SENTENCE_DOMAINS")
    return pieces


def simple_section(domain: str, section: str) -> str:
    """The part of KG_sparql_simple's `# Ontology` section (`section`, without its heading) `domain` reads: the
    paragraphs every domain reads, its types' bullets, and the sentences of the Device and Interface bullets that are
    its or the anchors'. A Device or Interface bullet keeps its first sentence, which names the type."""
    lines: list[str] = []
    current: tuple[str, list[str]] | None = None

    def close() -> None:
        nonlocal current
        if current is not None:
            lines.append(" ".join(current[1]))
            current = None

    for piece, kind, domains in simple_sentences(section):
        keep = domain in domains or ANCHOR in domains
        if kind in SIMPLE_SENTENCE_DOMAINS:
            if current is None or current[0] != kind:
                close()
                current = (kind, [])
            if keep:
                current[1].append(piece)
            continue
        close()
        if keep:
            lines.append(piece)
    close()
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


# --- what each domain retrieves -----------------------------------------------------------------

#: The type of a class's schema among the retrieval's documents (`sut/KG_sparql_full/index.py`'s `CLASSES`, written
#: here so that reading the domains does not load the retrieval).
CLASS_SCHEMAS = "SPARQL endpoints classes schema"
#: A name of the graph's own namespace in a query (`:L3Interface`, `^:hostedOn`, `?x :admin_status ?s`), not one of
#: another prefix (`rdfs:label`, `d:node1`, `nm:addr_prefix`).
_DEFAULT_PREFIX_TERM = re.compile(r"(?<![\w:<#/.-]):([A-Za-z_][\w-]*)")


def query_terms(query: str) -> set[str]:
    """The names of the graph's own namespace a query uses."""
    return set(_DEFAULT_PREFIX_TERM.findall(query))


@dataclass(frozen=True)
class Partition:
    """One ontology's split: the terms of each domain, those every domain reads, and the classes whose schema each
    domain retrieves. `ontology_section(domain)` writes the part of the `# Ontology` section it reads."""

    name: str
    domain_terms: dict[str, frozenset[str]]
    anchor_terms: frozenset[str]
    domain_classes: dict[str, frozenset[str]]
    anchor_classes: frozenset[str]
    ontology_section: Callable[[str], str]

    def keeps_query(self, domain: str, query: str) -> bool:
        """Whether `domain` retrieves a query example: one that uses a term of the domain, or only terms every domain
        reads (the forms of a query on a device, a DESCRIBE of anything). A node named by its id in the graph's own
        namespace (`:L3Interface_node1_eth8_998`, baseV2's) counts as its class, which its id starts with."""
        terms = {self.term(name) for name in query_terms(query)}
        return bool(terms & self.domain_terms[domain]) or terms <= self.anchor_terms

    def term(self, name: str) -> str:
        """`name` as a term of the ontology: itself, or the longest class a node's id starts with, followed by `_`."""
        known = self.anchor_terms.union(*self.domain_terms.values())
        if name in known:
            return name
        classes = [cls for cls in self.anchor_classes.union(*self.domain_classes.values())
                   if name.startswith(f"{cls}_")]
        return max(classes, key=len) if classes else name

    def keeps_class(self, domain: str, local: str) -> bool:
        """Whether `domain` retrieves the schema of a class: its own classes' and the anchors'."""
        return local in self.domain_classes[domain] or local in self.anchor_classes

    def keep(self, domain: str) -> Callable[[dict[str, Any]], bool]:
        """The retrieval's filter for `domain` (`Index.search(keep=...)`), on a stored document: a class's schema by
        the local name of its IRI, a query example by its query, any other document kept."""

        def keep(row: dict[str, Any]) -> bool:
            if row.get("doc_type") == CLASS_SCHEMAS:
                return self.keeps_class(domain, re.split(r"[#/]", str(row.get("iri") or ""))[-1])
            answer = str(row.get("answer") or "")
            return self.keeps_query(domain, answer) if answer else True

        return keep


@lru_cache(maxsize=None)
def full_partition() -> Partition:
    relations = full_relation_domains()
    every = frozenset(DOMAINS)
    anchor_terms = frozenset({*FULL_ANCHORS, *(name for name, domains in relations.items() if domains == every)})
    domain_terms = {domain: frozenset({*FULL_CLASSES[domain],
                                       *(name for name, domains in relations.items()
                                         if domain in domains and domains != every)})
                    for domain in DOMAINS}
    return Partition(name="baseV2", domain_terms=domain_terms, anchor_terms=anchor_terms,
                     domain_classes={domain: frozenset(FULL_CLASSES[domain]) for domain in DOMAINS},
                     anchor_classes=frozenset(FULL_ANCHORS), ontology_section=full_section)


def simple_partition(base_section: Callable[[], str]) -> Partition:
    """simpleV2's split; `base_section` gives KG_sparql_simple's `# Ontology` section, without its heading."""
    return Partition(
        name="simpleV2",
        domain_terms={domain: frozenset({*SIMPLE_TYPES[domain], *SIMPLE_KEYS[domain]}) for domain in DOMAINS},
        anchor_terms=frozenset({*SIMPLE_ANCHOR_TYPES, *SIMPLE_ANCHOR_KEYS}),
        domain_classes={domain: frozenset({*SIMPLE_TYPES[domain], *SIMPLE_BASE_CLASSES.get(domain, ())})
                        for domain in DOMAINS},
        anchor_classes=frozenset(SIMPLE_ANCHOR_TYPES),
        ontology_section=lambda domain: simple_section(domain, base_section()))
