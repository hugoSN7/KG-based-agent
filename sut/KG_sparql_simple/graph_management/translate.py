"""What the model changed in the simple graph, as KG_sparql_full's compiler reads it.

The graph of KG_sparql_simple is simpleV2's: the one the model reads, edits, and keeps. The compiler that writes the
device commands reads baseV2, the ontology the pipeline builds in and the simple graph is rewritten from
(`simple.rewrite`: three interface nodes are one Interface, a subnet or a MAC node is a string, a zone pair is a part
of its ruleset). This module goes the other way, for what the updates changed only, so that an edit of the simple
graph becomes device commands:

    the pipeline's graph  --simple.rewrite-->  simple graph
            |                                       |  the model's updates
            v                                       v
    what the compiler reads  <--translate--  simple graph, edited

The model never sees the left side: what is said of it is said in the simple ontology's terms (`wording`).

`translate` always starts from the graphs of the episode's start (`Source`) and takes the whole difference between
the first simple graph and the edited one, not the last update's: an edit undone gives the first base graph back, and
an object deleted then recreated is the node it was, which the compiler sees as no change.

A base node keeps its IRI. A value the base graph writes as a node (a subnet, a port, an address object) is the node
that has it, created under the pipeline's own naming when none has. A node an object stands for is named as the
pipeline names its siblings (`:Route_<device>_<table>_<subnet>`).

What cannot be carried is a problem, never a guess: a value no node has and none can be made for, an object only the
network provides (a device, an interface). And the result is checked as a whole: the edited base graph is rewritten
in the simple ontology again, and whatever differs from what the model wrote is a problem too (`_round_trip`). So a
write is kept only when the network will be compared with exactly the graph the model reads.
"""
from __future__ import annotations

import difflib
import functools
import ipaddress
import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Iterable

from rdflib import Graph, Literal, URIRef
from rdflib.namespace import OWL, RDF, RDFS

from sut.KG_full_context import graph as _graph
from sut.KG_sparql_full import sparql
from sut.KG_sparql_full.graph_management.working_graph import copy_graph
from sut.KG_sparql_full.graph_management.write_policy import PolicyProblem

from .. import rdf, simple
from ..rdf import NM, SIMPLE

CONFIGURATION = "configuration"
#: The kind of refusal of an edit the base graph, and so the compiler, has no counterpart for.
NOT_CARRIED = "not_carried"
#: How many differences the round trip names.
SHOWN = 6

_INTERFACES = ("L1Interface", "L2Interface", "L3Interface")
_LAYER = {layer: cls for cls, layer in simple.LAYERS.items()}


def _inverted(keys: dict[str, str], *without: str) -> dict[str, tuple[str, ...]]:
    found: dict[str, list[str]] = defaultdict(list)
    for predicate, key in keys.items():
        if key not in without:
            found[key].append(predicate)
    return {key: tuple(predicates) for key, predicates in found.items()}


#: Each type's keys written from one base predicate of its node, literal or relation (`simple.py`'s tables, read
#: backwards). The others have a method of their own: `_SPECIAL`, the rates (`RATES`), the parts (`LINKS`).
KEYS: dict[str, dict[str, tuple[str, ...]]] = {
    "Device": {"ip_forwarding": ("ipForwarding",)},
    "Interface": {"mode": ("interfaceMode",), "vlan": ("onVlan",), "zone": ("interfacePartOfZone",),
                  "vrf": ("interfaceInVrf",), "mlag_id": ("interfaceTaggedWithMlag",)},
    "Zone": {"default_action": ("zoneDefaultAction",)},
    "Ruleset": {"default_action": ("rulesetDefaultAction",)},
    "Rule": _inverted(simple.RULE_KEYS, "port"),
    "Application": {**_inverted(simple.HOOK_KEYS), "from_zone": ("policyFromZone",), "to_zone": ("policyToZone",)},
    "Route": {**_inverted(simple.ROUTE_KEYS), "vrf": ("routePartOfTable",)},
    "NATRule": _inverted(simple.NAT_KEYS),
    "DHCPPool": _inverted(simple.POOL_KEYS),
    "StaticMapping": {"ip": ("reservesAddress",), "mac": ("reservesForMac",)},
    "QoSRule": _inverted(simple.QOS_KEYS, "match", "rate", "shaping_rate", "class_ceiling", "circuit_ceiling"),
    "Match": _inverted(simple.MATCH_KEYS),
    "VRF": {"vrf_type": ("vrfType",), "admin_status": ("routingAdminStatus",)},
    "Service": {"listens_on": ("listensOn",), "resolver": ("domainResolutionBy",), "pools": ("managesPool",)},
    "MLAG": _inverted(simple.MLAG_KEYS),
}
#: The keys whose value is a rate node the rule or the interface points at: the class of the node, and the predicates.
RATES: dict[str, dict[str, tuple[str, tuple[str, ...]]]] = {
    "QoSRule": {"rate": ("TransmitRate", ("setTransmitRate",)),
                "shaping_rate": ("ShapingRate", ("enforceShapingRate",)),
                "class_ceiling": ("ShapingRate", ("enforceClassCeiling",)),
                "circuit_ceiling": ("ShapingRate", ("enforceCircuitCeiling",))},
    "Interface": {"shaping_rate": ("ShapingRate", ("hasShapingRateL2", "hasShapingRateL3"))},
}
#: The keys an object holds its parts under, and the relation of the base graph: from the part to its object, or from
#: the object to its part.
LINKS: dict[str, tuple[str, bool]] = {
    "rules": ("ruleInRuleset", True), "applied": ("policyUsesRuleset", True),
    "static_mappings": ("mappingInPool", True), "vrfs": ("routingConfiguredOn", True),
    "match": ("applyTo", False), "services": ("runsNetworkService", False),
}
#: The types an update may create and delete. The others come from the network: a device, its interfaces, its routing
#: instances, what it has learnt.
CREATED = ("Route", "Zone", "Ruleset", "Rule", "Application", "NATRule", "DHCPPool", "StaticMapping", "QoSRule",
           "Match", "Service")
#: The order new nodes are made in: what a name is made from before what it names.
_ORDER = {kind: index for index, kind in enumerate(("Zone", "Ruleset", "DHCPPool", "Route", "NATRule", "QoSRule",
                                                    "Service", "Rule", "Application", "StaticMapping", "Match"))}


def sanitized(name: Any) -> str:
    """A name as the pipeline writes it in an IRI (`knowledge_graph_generation`'s `sanitize`)."""
    return re.sub(r"[^A-Za-z0-9_\-]", "_", str(name))


@functools.cache
def _base() -> tuple[dict[str, frozenset[str]], dict[str, str], frozenset[str]]:
    """What the base ontology says of its predicates, by local name: the classes a relation points at, the XML Schema
    type of a literal, the relations."""
    graph = Graph().parse(sparql.FULL.ontology, format="turtle")

    def members(node: Any) -> list[Any]:
        union = graph.value(node, OWL.unionOf)
        return list(graph.items(union)) if union is not None else [node]

    ranges = {str(prop)[len(rdf.NM_NS):]: frozenset(str(cls)[len(rdf.NM_NS):] for node in graph.objects(prop, RDFS.range)
                                                    for cls in members(node) if str(cls).startswith(rdf.NM_NS))
              for prop in graph.subjects(RDF.type, OWL.ObjectProperty) if str(prop).startswith(rdf.NM_NS)}
    datatypes = {iri[len(rdf.NM_NS):]: datatype
                 for iri, datatype in sparql.ontology_terms(sparql.FULL).datatype_ranges.items()}
    return ranges, datatypes, frozenset(ranges)


def types(graph: Graph, node: URIRef) -> set[str]:
    """The classes of a base node, by local name."""
    return {str(cls)[len(rdf.NM_NS):] for cls in graph.objects(node, RDF.type) if str(cls).startswith(rdf.NM_NS)}


def kind_of(graph: Graph, node: URIRef) -> str | None:
    """The type of an object or of a part of the simple graph, None for one of the graph's own types (`nm:`)."""
    return next((str(cls)[len(rdf.SIMPLE_NS):] for cls in sorted(graph.objects(node, RDF.type))
                 if str(cls).startswith(rdf.SIMPLE_NS)), None)


def show(term: Any) -> str:
    """A term of the simple graph as an update writes it."""
    if isinstance(term, URIRef):
        from ..vocabulary import SIMPLE as vocabulary
        return sparql.compact(str(term), vocabulary)
    if isinstance(term, Literal) and isinstance(term.toPython(), (bool, int)):
        return str(term)
    return Literal(str(term)).n3()


def owners(graph: Graph, part: URIRef) -> list[tuple[URIRef, str]]:
    """The objects that hold a part, each with the key it is under."""
    return sorted((subject, str(predicate)[len(rdf.SIMPLE_NS):]) for subject, predicate in
                  graph.subject_predicates(part) if predicate in rdf.tbox().records)


class Source:
    """The graph an episode starts from, the pipeline's (`full`) and the simple one written from it, and what of one is
    written from what of the other. `simple` is the graph that was loaded, when it is at hand."""

    def __init__(self, full: Graph, loaded: Graph | None = None) -> None:
        self.full = full
        self.rewriter, written, sources = rdf.named_graph(_graph.rdf_nodes(full))
        if loaded is not None and set(loaded) != set(written):
            # Every edit would be carried to the wrong nodes: the rewriting gives one graph for one build.
            raise ValueError("the simple graph that was loaded is not the one the pipeline's graph is written in")
        self.simple = loaded if loaded is not None else written
        #: The base nodes each object and part is written from: the layers of an Interface, the chassis of a Device.
        self.sources: dict[URIRef, list[URIRef]] = {iri: [NM[name] for name in names]
                                                    for iri, names in sources.items()}
        #: A value node as the simple graph writes it (`SRV-DNS (10.0.3.53)`, `10.0.0.0/24`, 110).
        self.shown: dict[URIRef, str] = {}
        # A value nothing uses is an object of the graph's own type (an address group no rule names): a value still.
        taken = {node for iri, nodes in self.sources.items() if kind_of(self.simple, iri) is not None
                 for node in nodes}
        for name in list(self.rewriter.by_id):
            if NM[name] not in taken or "DNSService" in self.rewriter.types(name):
                written = self.rewriter.ref(name)
                if not isinstance(written, (dict, list)):
                    self.shown[NM[name]] = str(written)

    def fact_kinds(self, iri: URIRef) -> set[str]:
        """Where what an object or a part says comes from (`:factKind` of its base nodes)."""
        return {str(value) for node in self.sources.get(iri, []) for value in self.full.objects(node, NM.factKind)}


@dataclass
class Translated:
    """The base graph an edited simple graph stands for, the base nodes of each of its objects and parts, and what
    could not be carried."""

    simple: Graph
    full: Graph
    nodes: dict[URIRef, list[URIRef]]
    shown: dict[URIRef, str]
    problems: list[PolicyProblem] = field(default_factory=list)


class _Refused(Exception):
    """One edit that cannot be carried: its problem is noted, and the others are still looked at."""


class _Translation:
    def __init__(self, source: Source, edited: Graph) -> None:
        self.source = source
        self.before, self.after = source.simple, edited
        self.full = copy_graph(source.full)
        self.nodes = {iri: list(nodes) for iri, nodes in source.sources.items()}
        self.shown = dict(source.shown)
        self.problems: list[PolicyProblem] = []
        self.made: set[URIRef] = set()
        self.by_class: dict[str, list[URIRef]] = defaultdict(list)
        for node, cls in sorted(self.full.subject_objects(RDF.type)):
            if isinstance(node, URIRef) and str(cls).startswith(rdf.NM_NS):
                self.by_class[str(cls)[len(rdf.NM_NS):]].append(node)
        #: What each rate node should say, and for which keys (`_rates`).
        self.wanted_rates: dict[URIRef, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))

    # --- reading the two graphs ----------------------------------------------------------------

    def refuse(self, node: URIRef, message: str, kind: str = NOT_CARRIED) -> None:
        problem = PolicyProblem(kind, message, (show(node),))
        if problem not in self.problems:
            self.problems.append(problem)

    def values(self, node: URIRef, key: str, graph: Graph | None = None) -> list[Any]:
        return sorted((self.after if graph is None else graph).objects(node, SIMPLE[key]))

    def one(self, node: URIRef, key: str) -> Any:
        """The value a name is made from."""
        found = self.values(node, key)
        if len(found) != 1:
            self.refuse(node, f"the new {kind_of(self.after, node)} {show(node)} needs "
                              f"{'one' if not found else 'only one'} :{key}", "new_node")
            raise _Refused
        return found[0]

    def holder(self, node: URIRef) -> URIRef:
        """The object a part belongs to, the object itself otherwise."""
        seen = {node}
        for graph in (self.after, self.before):
            for owner, _key in owners(graph, node):
                if owner not in seen:
                    return owner
        return node

    def device(self, node: URIRef) -> str:
        """The name of the device an object, or a part of one, is on."""
        holder = self.holder(node)
        if kind_of(self.after, holder) == "Device" or kind_of(self.before, holder) == "Device":
            found = [holder]
        else:
            found = self.values(holder, "device") or self.values(holder, "device", self.before)
        for device in found:
            for graph in (self.after, self.before):
                name = graph.value(device, SIMPLE.id)
                if name is not None:
                    return str(name)
        self.refuse(node, f"{show(holder)} names no device of the graph (:device d:<device>)", "new_node")
        raise _Refused

    def base(self, node: URIRef, *classes: str) -> URIRef | None:
        """The base node of one of `classes` an object is written from."""
        return next((found for cls in classes for found in self.nodes.get(node, []) if cls in types(self.full, found)),
                    None)

    # --- values ------------------------------------------------------------------------------------

    def literal(self, predicate: str, value: Any) -> Literal:
        """A value as the base graph holds it: an integer, a boolean, or a plain string."""
        datatype = _base()[1].get(predicate, "")
        if datatype.endswith("#boolean"):
            return Literal(str(value).lower() in ("true", "1"))
        if datatype.lower().endswith("integer"):
            try:
                return Literal(int(str(value)))
            except ValueError:
                return Literal(str(value))
        return Literal(str(value))

    def written(self, node: Any) -> str:
        return self.shown.get(node, str(node) if isinstance(node, Literal) else "")

    def add_node(self, name: str, classes: Iterable[str], label: str | None, shown: str | None = None,
                 **facts: Literal) -> URIRef:
        """A new configuration node, complete as the pipeline writes its siblings."""
        node, number = NM[name], 2
        while (node, None, None) in self.full:
            node, number = NM[f"{name}_{number}"], number + 1
        for cls in classes:
            self.full.add((node, RDF.type, NM[cls]))
            self.by_class[cls].append(node)
        self.full.add((node, RDF.type, OWL.NamedIndividual))
        self.full.add((node, NM.factKind, Literal(CONFIGURATION)))
        if label is not None:
            self.full.add((node, RDFS.label, Literal(label)))
        for predicate, value in facts.items():
            self.full.add((node, NM[predicate], value))
        if shown is not None:
            self.shown[node] = shown
        self.made.add(node)
        return node

    def subnet(self, at: URIRef, text: str) -> URIRef:
        try:
            network = str(ipaddress.ip_network(text))
        except ValueError as exc:
            self.refuse(at, f'{show(at)}: "{text}" is no subnet (write its network and its length, "10.0.4.0/24"): '
                            f"{exc}", "datatype")
            raise _Refused from exc
        for node in self.by_class["Subnet"]:
            if Literal(network) in set(self.full.objects(node, NM.subnetPrefix)):
                return node
        return self.add_node(f"Subnet_{sanitized(network)}", ("Subnet",), network, network,
                             subnetPrefix=Literal(network))

    def address_object(self, at: URIRef, key: str, text: str, device: str) -> URIRef:
        try:
            ipaddress.ip_network(text, strict=False)
        except ValueError:
            self.unknown(at, key, text, "AddressObject", "address object")
        return self.add_node(f"AddressObject_{sanitized(device)}_{sanitized(text)}", ("AddressObject",), text, text,
                             addr_prefix=Literal(text))

    def unknown(self, at: URIRef, key: str, text: str, cls: str, what: str) -> None:
        known = sorted({self.written(node) for node in self.by_class[cls]} - {""})
        named = [value for value in known if value.split(" (")[0] == text.split(" (")[0]]
        close = named or difflib.get_close_matches(text, known, n=3, cutoff=0.5) or known[:8]
        self.refuse(at, f'{show(at)} :{key} "{text}": the graph has no {what} written so, and the compiler creates '
                        f"none" + (f'. Write one as the graph does: {", ".join(show(Literal(v)) for v in close)}'
                                   if close else ""))
        raise _Refused

    def value_node(self, at: URIRef, key: str, predicate: str, value: Any, device: str,
                   ranges: frozenset[str]) -> URIRef:
        """The base node of a value the simple graph writes as a string or a number: the one that has it, on this
        device before another, or a new one where the pipeline would make one."""
        text = str(value)
        if "Subnet" in ranges:
            return self.subnet(at, text)
        if "Routing_Table" in ranges:
            for table in self.by_class["Routing_Table"]:
                on = {str(label) for node in self.full.objects(table, NM.routingConfiguredOn)
                      for label in self.full.objects(node, RDFS.label)}
                if device in on and Literal(text) in set(self.full.objects(table, NM.vrfName)):
                    return table
            names = sorted({str(name) for vrf in self.after.subjects(RDF.type, SIMPLE.VRF)
                            if any(owner == rdf.iri(device) for owner, _ in owners(self.after, vrf))
                            for name in self.after.objects(vrf, SIMPLE.vrf)})
            self.refuse(at, f'{show(at)} :{key} "{text}": {device} has no such routing instance'
                            + (f" (it has {', '.join(names)})" if names else "") + ", and the compiler creates none")
            raise _Refused
        cls = next(iter(sorted(ranges)), "")
        own = f"_{sanitized(device)}_"
        found = sorted((node for node in self.by_class[cls] if self.written(node) == text),
                       key=lambda node: (own not in f"{str(node)[len(rdf.NM_NS):]}_", str(node)))
        if cls == "MACAddress" and not found:
            found = [node for node in self.by_class[cls] if self.written(node).lower() == text.lower()]
        if found:
            return found[0]
        if cls == "AddressObject":
            return self.address_object(at, key, text, device)
        if cls == "PortObject":
            return self.add_node(f"PortObject_{sanitized(text)}", (cls,), text, text, port_spec=Literal(text))
        if cls == "MACAddress":
            return self.add_node(f"MACAddress_{sanitized(text.lower())}", (cls,), None, text, hasMacValue=Literal(text))
        if cls == "VLANid":
            return self.add_node(f"VLANid_{sanitized(text)}", (cls,), text, text,
                                 vlanNumber=self.literal("vlanNumber", text))
        if cls in ("Priority", "NATAction", "QoSProtocol"):
            return self.add_node(f"{cls}_{sanitized(text)}", (cls,), text, text)
        self.unknown(at, key, text, cls, f"{cls} node")
        raise _Refused

    def target(self, at: URIRef, key: str, predicate: str, value: Any, device: str) -> Any:
        """A value of the simple graph as the object of `predicate` in the base one."""
        ranges, _datatypes, relations = _base()
        if predicate not in relations:
            return self.literal(predicate, value)
        if isinstance(value, URIRef):
            found = self.base(value, *sorted(ranges[predicate])) or (
                self.base(value, "L3Interface", "Device", "L2Interface", "L1Interface")
                if predicate == "policyAppliesAt" else None)
            if found is None:
                side = {"L2Interface": "switching (L2)", "L3Interface": "IP (L3)"}
                needed = " or ".join(side[cls] for cls in sorted(ranges[predicate]) if cls in side)
                self.refuse(at, f"{show(at)} :{key} {show(value)}: " + (
                    f"{show(value)} has no {needed} side in the graph" if needed and kind_of(
                        self.after, value) == "Interface" else f"a :{key} is no {kind_of(self.after, value) or 'such'} "
                                                                "object"))
                raise _Refused
            return found
        return self.value_node(at, key, predicate, value, device, ranges[predicate])

    def holds(self, obj: Any, value: Any) -> bool:
        """Whether the object of a base triple is what the simple graph writes as `value`."""
        if isinstance(value, URIRef):
            return obj in self.nodes.get(value, [])
        if isinstance(obj, Literal):
            return str(obj).lower() == str(value).lower() if isinstance(value.toPython(), bool) else str(obj) == str(value)
        return self.written(obj) == str(value)

    # --- one key ----------------------------------------------------------------------------------

    def key(self, node: URIRef, kind: str, key: str) -> None:
        """Carry what changed of one key of one object or part."""
        old, new = set(self.values(node, key, self.before)), set(self.values(node, key))
        if key in LINKS:
            self.links(node, key, old, new)
            return
        predicates = KEYS.get(kind, {}).get(key)
        if predicates is None:
            self.refuse(node, f":{key} of {show(node)} is not changed: the compiler writes nothing for it")
            return
        host = self.host(node, kind, key)
        for value in sorted(old - new):
            for predicate in predicates:
                for obj in list(self.full.objects(host, NM[predicate])):
                    if self.holds(obj, value):
                        self.full.remove((host, NM[predicate], obj))
        for value in sorted(new - old):
            predicate = predicates[0]
            if kind == "QoSRule" and key == "interface" and self.base(value, "L3Interface") is not None:
                predicate = "activatedOnL3"
            self.full.add((host, NM[predicate], self.target(node, key, predicate, value, self.device(node))))

    def host(self, node: URIRef, kind: str, key: str) -> URIRef:
        """The base node that states a key: for an Interface, the layer it is a fact of."""
        if kind == "Interface":
            cls = "L2Interface" if key in ("mode", "vlans", "mlag_id") else "L3Interface"
            found = self.base(node, cls)
            if found is None:
                side = "switching (L2)" if cls == "L2Interface" else "IP (L3)"
                self.refuse(node, f"{show(node)} has no {side} side in the graph to hold :{key}: the compiler does not "
                                  "create one, which comes from the device")
                raise _Refused
            return found
        if kind in ("Device", "MLAG"):
            found = self.base(node, "Device")
        else:
            found = next(iter(self.nodes.get(node, [])), None)
        if found is None:
            self.refuse(node, f"{show(node)} has no counterpart in the graph the compiler reads")
            raise _Refused
        return found

    def links(self, node: URIRef, key: str, old: set, new: set) -> None:
        """The parts an object gained or lost."""
        predicate, from_part = LINKS[key]
        own = self.base(node, "Device") if key in ("services", "vrfs") else next(iter(self.nodes.get(node, [])), None)
        for part in sorted(old ^ new):
            for found in self.nodes.get(part, []):
                triple = (found, NM[predicate], own) if from_part else (own, NM[predicate], found)
                if part in old:
                    self.full.remove(triple)
                elif own is not None and (found, None, None) in self.full:
                    self.full.add(triple)

    def layered(self, node: URIRef, key: str, predicate: str) -> None:
        """`admin_status` and `mtu`: one value for every layer that states it (the lowest when none does, as the
        pipeline writes it), or one per layer."""
        whole = self.values(node, key)
        per = {layer: found for layer in _LAYER if (found := self.values(node, f"{key}_{layer}"))}
        if whole and per:
            self.refuse(node, f"{show(node)} says its {key} twice, by :{key} and by "
                              f"{', '.join(f':{key}_{layer}' for layer in per)}: give one value for the interface, or "
                              "one per layer", "datatype")
            return
        layers = {layer: found for layer, cls in _LAYER.items() if (found := self.base(node, cls)) is not None}
        stating = [layer for layer, found in layers.items()
                   if (found, NM[predicate], None) in self.source.full] or list(layers)[:1]
        wanted = per or {layer: whole for layer in stating}
        for layer, found in layers.items():
            self.full.remove((found, NM[predicate], None))
            for value in wanted.get(layer, []):
                self.full.add((found, NM[predicate], self.literal(predicate, value)))
        for layer in set(per) - set(layers):
            self.refuse(node, f"{show(node)} has no {layer} side in the graph to hold :{key}_{layer}")

    def addresses(self, node: URIRef) -> None:
        """An interface's addresses, and the subnets they are in, which the simple graph leaves to their length."""
        host = self.host(node, "Interface", "addresses")
        old, new = set(self.values(node, "addresses", self.before)), set(self.values(node, "addresses"))
        networks = {}
        for value in sorted(new):
            try:
                if "/" not in str(value):
                    raise ValueError("it has no prefix length")
                networks[value] = str(ipaddress.ip_interface(str(value)).network)
            except ValueError as exc:
                self.refuse(node, f'{show(node)} :addresses "{value}" is no interface address: {exc}. Write it with '
                                  'its length, "10.0.4.1/24"', "datatype")
                raise _Refused from exc
        for value in old - new:
            self.full.remove((host, NM.interfaceAddress, Literal(str(value))))
        for value in sorted(new - old):
            self.full.add((host, NM.interfaceAddress, Literal(str(value))))
            self.full.add((host, NM.interfaceInSubnet, self.subnet(node, networks[value])))
        for subnet in list(self.full.objects(host, NM.interfaceInSubnet)):
            if not {str(prefix) for prefix in self.full.objects(subnet, NM.subnetPrefix)} & set(networks.values()):
                self.full.remove((host, NM.interfaceInSubnet, subnet))

    def vlans(self, node: URIRef) -> None:
        """A port's VLANs, its access one or those its trunk allows as its `mode` says."""
        host = self.host(node, "Interface", "vlans")
        both = {"access": "accessVlan", "trunk": "trunkAllowedVlan"}
        mode = next((str(value) for value in self.values(node, "mode")), None)
        used = [predicate for predicate in both.values() if (host, NM[predicate], None) in self.source.full]
        predicate = both.get(mode or "") or (used[0] if used else None)
        wanted = set(self.values(node, "vlans"))
        moved = set(self.values(node, "mode")) != set(self.values(node, "mode", self.before))
        for name in both.values():
            for vlan in list(self.full.objects(host, NM[name])):
                if not any(self.holds(vlan, value) for value in wanted) or (moved and name != predicate):
                    self.full.remove((host, NM[name], vlan))
        for value in sorted(wanted):
            if any(self.holds(vlan, value) for name in both.values() for vlan in self.full.objects(host, NM[name])):
                continue
            if predicate is None:
                self.refuse(node, f"{show(node)} has no :mode, so the graph does not say whether it carries VLAN "
                                  f'{value} untagged or tagged: write its :mode too ("access" or "trunk")')
                return
            self.full.add((host, NM[predicate], self.value_node(node, "vlans", predicate, value, self.device(node),
                                                                frozenset({"VLANid"}))))

    def mac(self, node: URIRef) -> None:
        host = self.host(node, "Interface", "mode")  # a MAC address is the L2 side's
        old, new = set(self.values(node, "mac", self.before)), set(self.values(node, "mac"))
        for mac in list(self.full.subjects(NM.attachTo, host)):
            if any(self.holds(mac, value) for value in old - new):
                self.full.remove((mac, NM.attachTo, host))
        for value in sorted(new - old):
            self.full.add((self.value_node(node, "mac", "attachTo", value, self.device(node),
                                           frozenset({"MACAddress"})), NM.attachTo, host))

    def bound_to(self, node: URIRef) -> None:
        old, new = set(self.values(node, "bound_to", self.before)), set(self.values(node, "bound_to"))
        for value in old - new:
            for host in self.nodes.get(node, []):
                for predicate in (NM.logicallyBoundTo, NM.boundToL2):
                    for obj in list(self.full.objects(host, predicate)):
                        if self.holds(obj, value):
                            self.full.remove((host, predicate, obj))
        for value in sorted(new - old):
            upper, lower = self.base(node, "L3Interface"), self.base(value, "L2Interface")
            if upper is not None and lower is not None:
                self.full.add((upper, NM.boundToL2, lower))
                continue
            upper, lower = self.base(node, "L2Interface"), self.base(value, "L1Interface", "L2Interface")
            if upper is None or lower is None:
                self.refuse(node, f"{show(node)} :bound_to {show(value)}: the graph has no layer of them to bind")
                return
            self.full.add((upper, NM.logicallyBoundTo, lower))

    _SPECIAL = {"addresses": addresses, "vlans": vlans, "mac": mac, "bound_to": bound_to}

    # --- rates --------------------------------------------------------------------------------------

    def rate(self, node: URIRef, kind: str, key: str) -> None:
        """A rate is a node of the base graph, which several rules may share (the rate of the interface they are all
        on): note what this key asks of it, or point the rule at one."""
        cls, predicates = RATES[kind][key]
        hosts = [found for predicate in predicates for found in self.nodes.get(node, [])
                 if predicate in self._carries(found)]
        new = [str(value) for value in self.values(node, key)]
        points = [(host, predicate, rate) for host in hosts for predicate in predicates
                  for rate in self.full.objects(host, NM[predicate])]
        if len(new) > 1:
            self.refuse(node, f"{show(node)} has several :{key}: a rate is one value", "datatype")
            return
        if not new:
            for host, predicate, rate in points:
                self.full.remove((host, NM[predicate], rate))
            return
        if points:
            return  # `_rates` gives the node its value, once every key is read
        if not hosts:
            self.refuse(node, f"{show(node)} has no layer in the graph to hold :{key}")
            return
        name = str(hosts[0])[len(rdf.NM_NS):].split("_", 1)[-1]
        if key == "shaping_rate" and kind == "QoSRule":
            # The rate of the interface, which the rules of one interface share.
            for rule in self.by_class["QoSRule"]:
                if str(rule).rpartition("_")[0] != str(hosts[0]).rpartition("_")[0]:
                    continue
                for shared in self.full.objects(rule, NM.enforceShapingRate):
                    if self.full.value(shared, NM.rateValue) == Literal(new[0]):
                        self.full.add((hosts[0], NM.enforceShapingRate, shared))
                        return
        suffix = {"class_ceiling": "_ceiling", "circuit_ceiling": "_circuit_ceiling", "shaping_rate": "_shaping"}
        made = self.add_node(f"{cls}_{name}{suffix.get(key, '')}", (cls,), None, new[0], rateValue=Literal(new[0]))
        self.full.add((made, RDFS.label, Literal(str(made)[len(rdf.NM_NS):])))
        self.full.add((hosts[0], NM[predicates[0] if kind != "Interface" or "L2Interface" in types(
            self.full, hosts[0]) else predicates[-1]], made))

    def _carries(self, node: URIRef) -> set[str]:
        classes = types(self.full, node)
        if "L2Interface" in classes:
            return {"hasShapingRateL2"}
        if "L3Interface" in classes:
            return {"hasShapingRateL3"}
        return {predicate for keys in RATES["QoSRule"].values() for predicate in keys[1]} if "QoSRule" in classes \
            else set()

    def rates(self, touched: Iterable[tuple[URIRef, str]]) -> None:
        """Give each rate node its value: one, the same for every rule that has it."""
        pointed: dict[URIRef, list[tuple[URIRef, str]]] = defaultdict(list)
        for node, hosts in self.nodes.items():
            kind = kind_of(self.after, node)
            for key, (_cls, predicates) in RATES.get(kind or "", {}).items():
                for host in hosts:
                    for predicate in predicates:
                        for rate in self.full.objects(host, NM[predicate]):
                            pointed[rate].append((node, key))
        changed = set(touched)
        for rate, users in pointed.items():
            if rate in self.made or not changed & set(users):
                continue
            wanted = {str(value) for node, key in users for value in self.values(node, key)}
            if len(wanted) != 1:
                said = "; ".join(f"{show(node)} :{key} {', '.join(show(v) for v in self.values(node, key)) or 'nothing'}"
                                 for node, key in sorted(users))
                self.refuse(sorted(users)[0][0], f"one rate of the device is written on {len(users)} objects, which must "
                                                 f"all say the same: {said}. Change it on all of them in one update")
                continue
            self.full.remove((rate, NM.rateValue, None))
            self.full.add((rate, NM.rateValue, Literal(wanted.pop())))

    # --- new nodes -----------------------------------------------------------------------------------

    def name(self, node: URIRef) -> str:
        """The name of an object a new node is named after."""
        for graph in (self.after, self.before):
            found = graph.value(node, SIMPLE.name)
            if found is not None:
                return str(found)
        return str(node).rsplit(":", 1)[-1]

    def create(self, node: URIRef, kind: str) -> None:
        """The base node of a new object or part, named as the pipeline names its siblings; its keys follow."""
        device = sanitized(self.device(node))
        if kind == "Route":
            table, subnet = self.one(node, "vrf"), self.one(node, "destination")
            name, classes = f"Route_{device}_{sanitized(table)}_{sanitized(subnet)}", ("Route",)
            label: str | None = f"{self.device(node)} {table} {subnet}"
        elif kind == "Rule":
            ruleset, order = self.holder(node), self.one(node, "order")
            name = f"FirewallRule_{device}_{sanitized(self.name(ruleset))}_{sanitized(order)}"
            classes, label = ("FirewallRule",), str(self.one(node, "label"))
        elif kind == "Application":
            if self.values(node, "hook"):
                label = str(self.one(node, "hook"))
                name, classes = f"HookPolicy_{device}_{sanitized(label)}", ("HookPolicy",)
            else:
                pair = [sanitized(self.name(self.one(node, key))) for key in ("from_zone", "to_zone")]
                name, classes, label = f"ZonePairPolicy_{device}_{'_'.join(pair)}", ("ZonePairPolicy",), None
        elif kind == "DHCPPool":
            label = str(self.one(node, "name"))
            name = f"DHCPPool_{device}_{sanitized(label)}_{sanitized(self.one(node, 'subnet'))}"
            classes = ("DHCPPool",)
        elif kind == "StaticMapping":
            label = str(self.one(node, "name"))
            pool = next(iter(self.nodes.get(self.holder(node), [])), NM[f"DHCPPool_{device}"])
            name = f"DHCPStaticMapping_{str(pool)[len(rdf.NM_NS):].removeprefix('DHCPPool_')}_{sanitized(label)}"
            classes = ("DHCPStaticMapping",)
        elif kind == "Match":
            label = str(self.one(node, "name"))
            name, classes = f"Discriminant_{device}_{sanitized(self.name(self.holder(node)))}_{sanitized(label)}", \
                ("Discriminant",)
        elif kind == "QoSRule":
            label = str(self.one(node, "name"))
            port = re.sub(r"\.\d+$", "", self.name(self.one(node, "interface")))
            name, classes = f"QoSRule_{device}_{sanitized(port)}_{sanitized(label)}", ("QoSRule",)
        elif kind == "Service":
            if str(self.one(node, "service")) != "DHCP":
                self.refuse(node, f"{show(node)}: the compiler creates no service but DHCP", "new_node")
                raise _Refused
            label = str(self.one(node, "label"))
            name, classes = f"DHCPService_{device}", ("DHCPService", "NetworkService")
        else:
            cls = {"Zone": "SecurityZone", "Ruleset": "FirewallRuleset", "NATRule": "NATRule"}[kind]
            label = str(self.one(node, "name"))
            name, classes = f"{cls}_{device}_{sanitized(label)}", (cls,)
        made = self.add_node(name, classes, label)
        self.nodes[node] = [made]
        if kind == "Zone":
            self.full.add((made, NM.zoneOnDevice, self.base(rdf.iri(self.device(node)), "Device")))

    # --- the whole --------------------------------------------------------------------------------------

    def run(self) -> Translated:
        added, removed = set(self.after) - set(self.before), set(self.before) - set(self.after)
        touched = {subject for subject, _, _ in added | removed}
        created = sorted((node for node in touched if (node, None, None) not in self.before),
                         key=lambda node: (_ORDER.get(kind_of(self.after, node) or "", 99), str(node)))
        deleted = sorted(node for node in touched if (node, None, None) not in self.after)
        for node in deleted:
            kind = kind_of(self.before, node)
            if kind not in CREATED:
                self.refuse(node, f"{show(node)} is not deleted: " + _network_provides(kind))
        for node in created:
            kind = kind_of(self.after, node)
            if kind is None:
                self.refuse(node, f"{show(node)} has no type", "new_node")
            elif kind not in CREATED:
                self.refuse(node, f"{show(node)} is not created: " + _network_provides(kind), "new_node")
            else:
                self._try(self.create, node, kind)
        if self.problems:
            return self._result()
        changed: dict[URIRef, set[str]] = defaultdict(set)
        for subject, predicate, _ in added | removed:
            if predicate == RDF.type:
                continue
            if str(predicate).startswith(rdf.SIMPLE_NS):
                changed[subject].add(str(predicate)[len(rdf.SIMPLE_NS):])
            else:
                self.refuse(subject, f"{sparql.compact(str(predicate))} of {show(subject)} is not changed: it is no key "
                                     "of the # Ontology section, and the compiler writes nothing for it")
        rates = []
        for node in sorted(changed):
            if node in deleted:
                continue
            kind = kind_of(self.after, node)
            if kind is None:
                self.refuse(node, f"{show(node)} is of no type of the # Ontology section: the compiler writes nothing "
                                  "for it")
                continue
            keys = changed[node] - _naming(kind)
            for key, predicate in (("admin_status", "interfaceAdminStatus"), ("mtu", "interfaceMtu")):
                layered = {name for name in keys if name.startswith(key)} if kind == "Interface" else set()
                if layered:
                    self._try(self.layered, node, key, predicate)
                    keys -= layered
            if kind == "Interface" and keys & {"vlans", "mode"}:
                if "mode" in keys:
                    self._try(self.key, node, kind, "mode")
                self._try(self.vlans, node)
                keys -= {"vlans", "mode"}
            for key in sorted(keys):
                if kind == "Interface" and key in self._SPECIAL:
                    self._try(functools.partial(self._SPECIAL[key], self), node)
                elif key in RATES.get(kind, {}):
                    rates.append((node, key))
                    self._try(self.rate, node, kind, key)
                else:
                    self._try(self.key, node, kind, key)
        for node in deleted:
            for found in self.nodes.pop(node, []):
                self.full.remove((found, None, None))
        self.rates(rates)
        if not self.problems:
            self._round_trip(set(created))
        return self._result()

    def _result(self) -> Translated:
        return Translated(self.after, self.full, self.nodes, self.shown, self.problems)

    def _try(self, step: Any, *arguments: Any) -> None:
        try:
            step(*arguments)
        except _Refused:
            pass

    def _round_trip(self, created: set[URIRef]) -> None:
        """Rewrite the edited base graph in the simple ontology, and name what it says otherwise than the model."""
        _rewriter, again, sources = rdf.named_graph(_graph.rdf_nodes(self.full))
        ours = {found: node for node, hosts in self.nodes.items() for found in hosts}
        renamed: dict[Any, URIRef] = {}
        for node, names in sources.items():
            bases = [NM[name] for name in names]
            if any(found in self.nodes.get(node, []) for found in bases):
                continue
            match = next((ours[found] for found in bases if found in ours), None)
            if match is not None:
                renamed[node] = match
        for node in sorted(created):
            if not any(str(cls).startswith(rdf.SIMPLE_NS) and cls in rdf.tbox().objects
                       for cls in self.after.objects(node, RDF.type)):
                continue
            wanted = next((other for other, name in renamed.items() if name == node), None)
            if wanted is not None:
                self.refuse(node, f'the new {kind_of(self.after, node)} {show(node)} is named otherwise than its '
                                  f"siblings: it is {show(wanted)}, with :id {show(again.value(wanted, SIMPLE.id))}",
                            "new_node")
        if self.problems:
            return
        wrote = _comparable(self.after, {}, created)
        reads = _comparable(again, renamed, created)
        lost, gained = wrote - reads, reads - wrote
        if lost or gained:
            lines = [f"{show(s)} {show(p)} {show(o)} would not be in it" for s, p, o in sorted(lost)] + \
                    [f"{show(s)} {show(p)} {show(o)} would be" for s, p, o in sorted(gained)]
            more = f" (and {len(lines) - SHOWN} more)" if len(lines) > SHOWN else ""
            self.refuse(sorted(lost | gained)[0][0], (
                "the change cannot be carried to the devices whole. Of the graph built from them after it, "
                f"{'; '.join(lines[:SHOWN])}{more}"))


def article(kind: str) -> str:
    return f"an {kind}" if kind[:1] in "AEIOU" else f"a {kind}"


def _network_provides(kind: str | None) -> str:
    if kind is None:
        return "it is of no type of the # Ontology section, and the compiler writes nothing for it"
    return (f"{article(kind)} comes from the network, which no command of the compiler adds or removes; an update changes the "
            "values of its keys")


def _naming(kind: str) -> set[str]:
    """The keys a node is named by: its id, its name and its device. A new node takes them (`create`); on a node that
    stays they do not change (`write_policy`)."""
    return {"id", "name", "device", *{"Rule": ("label",), "Application": ("hook",), "VRF": ("vrf",),
                                     "Service": ("service", "label"), "OS": ("name",)}.get(kind, ())}


def _comparable(graph: Graph, renamed: dict[Any, URIRef], created: set[URIRef]) -> set[tuple]:
    """The triples of a simple graph the round trip compares: without the ids of the objects that were there (a
    route's destination may have changed under it), nor the objects of the graph's own types, which come and go with
    what uses them; the two ways to say one value for all the layers of an interface read as one."""
    skipped = {node for node in set(graph.subjects()) if kind_of(graph, node) is None}
    found = set()
    for subject, predicate, obj in graph:
        if subject in skipped:
            continue
        node = renamed.get(subject, subject)
        if predicate == SIMPLE.id and node not in created:
            continue
        found.add((node, predicate, renamed.get(obj, obj)))
    for key in ("admin_status", "mtu"):
        layers: dict[URIRef, list[tuple]] = defaultdict(list)
        for triple in found:
            if triple[1] in {SIMPLE[f"{key}_{layer}"] for layer in _LAYER}:
                layers[triple[0]].append(triple)
        for node, triples in layers.items():
            if len({triple[2] for triple in triples}) == 1:
                found -= set(triples)
                found.add((node, SIMPLE[key], triples[0][2]))
    return found


def translate(source: Source, edited: Graph) -> Translated:
    """The base graph `edited` stands for, from the graphs the episode started with."""
    return _Translation(source, edited).run()


__all__ = ["CREATED", "KEYS", "LINKS", "NOT_CARRIED", "RATES", "Source", "Translated", "article", "kind_of", "owners", "sanitized",
           "show", "translate", "types"]
