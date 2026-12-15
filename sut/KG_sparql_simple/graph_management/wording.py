"""What the compiler and the shapes say of the base graph, in the simple ontology's terms.

They read the base graph, and name its nodes and predicates (`:L3Interface_firewall_eth1_100 :interfaceAddress`). The
model reads the simple one, so each name is replaced by what the simple graph calls it: a node by the object or the
part it is written in (`d:firewall:eth1.100`), or by its value (`"10.0.0.0/24"`); a predicate by its key
(`:addresses`); a class by its type (`:Interface`). A name without a counterpart is left as it is. The commands a
device would receive are not text about the graph, and are never read here.
"""
from __future__ import annotations

import functools
import re
from typing import Any, Mapping

from rdflib import URIRef

from .. import rdf
from .translate import KEYS, LINKS, RATES, show

#: The base classes said otherwise than under their own name.
CLASSES = {"L1Interface": ":Interface", "L2Interface": ":Interface", "L3Interface": ":Interface",
           "PhysicalChassis": ":Device", "SecurityZone": ":Zone", "FirewallRuleset": ":Ruleset",
           "FirewallRule": ":Rule", "ZonePairPolicy": ":Application", "HookPolicy": ":Application",
           "RulesetApplication": ":Application", "DHCPStaticMapping": ":StaticMapping", "Discriminant": ":Match",
           "Routing_Table": ":VRF", "NetworkOS": ":OS", "DHCPService": ":Service", "DNSService": ":Service",
           "NetworkService": ":Service", "MACTableEntry": ":MACEntry", "Subnet": "subnet", "VLANid": "VLAN",
           "MACAddress": "MAC address", "AddressObject": "address object", "AddressGroup": "address object",
           "NetworkGroup": "address object", "PortObject": "port", "ShapingRate": "rate", "TransmitRate": "rate",
           "Priority": "priority"}
#: The base predicates no table of `translate` reads: those of the special keys, and the facts the simple graph leaves
#: to another key.
PREDICATES = {"interfaceAdminStatus": ":admin_status", "interfaceMtu": ":mtu", "interfaceAddress": ":addresses",
              "accessVlan": ":vlans", "trunkAllowedVlan": ":vlans", "attachTo": ":mac", "logicallyBoundTo": ":bound_to",
              "boundToL2": ":bound_to", "isWiredTo": ":cabled_to", "belongsTo": ":device", "l2ManagedBy": ":device",
              "l3ManagedBy": ":device", "zoneOnDevice": ":device", "vrfName": ":vrf", "factKind": ":fact_kind",
              "interfaceInSubnet": "the subnet of :addresses", "subnetPrefix": "the prefix", "vlanNumber": "the number",
              "hasMacValue": "the MAC address", "port_spec": "the port", "addr_prefix": "the prefix",
              "rateValue": "the rate", "fw_port": ":destination_port"}

_NAME = re.compile(r"(?<![\w:%.])(?:nm)?:([A-Za-z][\w-]*)")


@functools.cache
def _terms() -> dict[str, str]:
    """Each base predicate and class, by local name, as the simple ontology writes it."""
    terms: dict[str, str] = {}
    for keys in KEYS.values():
        for key, predicates in keys.items():
            for predicate in predicates:
                terms.setdefault(predicate, f":{key}")
    for keys in RATES.values():
        for key, (_cls, predicates) in keys.items():
            for predicate in predicates:
                terms.setdefault(predicate, f":{key}")
    for key, (predicate, _from_part) in LINKS.items():
        terms.setdefault(predicate, f":{key}")
    simple_names = {str(cls)[len(rdf.SIMPLE_NS):] for cls in rdf.tbox().classes}
    return {**terms, **PREDICATES, **{name: f":{name}" for name in simple_names}, **CLASSES}


class Wording:
    """The names of one base graph's nodes in the simple graph it stands for."""

    def __init__(self, nodes: Mapping[URIRef, list[URIRef]], shown: Mapping[URIRef, str]) -> None:
        self.names: dict[str, str] = {}
        for node, value in shown.items():
            self.names[str(node)[len(rdf.NM_NS):]] = f'"{value}"'
        for iri, hosts in nodes.items():
            for host in hosts:
                name = str(host)[len(rdf.NM_NS):]
                # A Device is also its `mlag` part, which is named after it.
                if not self.names.get(name, "").startswith("d:") or len(show(iri)) < len(self.names[name]):
                    self.names[name] = show(iri)

    def text(self, text: str) -> str:
        """`text` with each base name it holds, full or prefixed, as the simple graph says it."""
        terms = _terms()

        def name(match: re.Match[str]) -> str:
            local = match.group(1)
            return self.names.get(local) or terms.get(local) or match.group(0)

        return _NAME.sub(name, text.replace(rdf.NM_NS, ":"))

    def value(self, value: Any) -> Any:
        """The same over an answer: its strings, the items of its lists, the keys and values of its objects. Two base
        nodes one object is written from (an interface's layers) are said once."""
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, dict):
            return {self.value(key): self.value(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            found: list[Any] = []
            for item in map(self.value, value):
                if item not in found or not isinstance(item, str):
                    found.append(item)
            return found
        return value


__all__ = ["CLASSES", "PREDICATES", "Wording"]
