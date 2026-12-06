"""A KG written in the simple ontology, lifted to the multi-layer ontology the rules are written in.

The simple ontology (NetworkManagementOntology, ``data/ontology/simple``) is the
network as the KG_simple_context agent reads it: eight objects (Device,
Interface, Zone, Ruleset, Route, NATRule, DHCPPool, QoSRule), parts written in
place as blank nodes, and every value devices share written as a literal where
it is used. It is a rewriting of the base graph (ibn-agentic-ai-eval,
``sut/step-back/KG_simple_context/simple.py``) in a namespace of its own.

The rules of ``kgfv/rules/`` are formulas over the base vocabulary: they
quantify over subnets, addresses, VLANs and the three layers of an interface,
none of which is an individual of the simple ontology. A simple KG is therefore
lifted back to the base ontology, and verified as any other KG; the rules, their
tests and SEMANTICS.md stay what they are.

The lifting restores the base graph from three sources, and from nothing else:

* the facts of the simple graph, each key renamed back to the base term
  ``simple.py`` wrote it from (the inverse of its key tables);
* the identity rule of the base graph: a value devices share is ONE node named
  after its value (an address, a subnet, a VLAN, a MAC address, a port, a
  priority, an address object -- ``any`` global, the others per device). The
  joins the rules make on nodes are the joins ``simple.py`` turned into equal
  values;
* the conventions of containerlab2kg, the generator of the base graph
  (``src/knowledge_graph_generation/generate_rml_*.py``): its IRI templates,
  ``factKind`` by class, one ARP and one MAC table per device, the MTU on the L3
  side, the subnet an address object denotes or lies in, and which of the three
  layers each Interface has (``_Layers``). Each is named in ``CONVENTIONS`` and
  counted in the lift report; ``tests/test_simple_lift.py`` checks them on the
  three campus labs, whose base KG the lifting gives back triple for triple
  (labels the generator omits aside).

Usage: ``kgfv lift-simple graph.ttl --out kg_dir``, then ``kgfv verify --kg-dir
kg_dir``. The agent's JSON is turned into the simple ontology's Turtle by
NetworkManagementOntology's ``src/simple_json_to_ttl.py``.
"""

from __future__ import annotations

import ipaddress
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable
from urllib.parse import unquote

from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import OWL, RDF, RDFS, XSD

SIMPLE_NS = "http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management-simple#"
BASE_NS = "http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#"
BASE_ONTOLOGY = "http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management"
LIFTED_ONTOLOGY = BASE_ONTOLOGY + "/instances_lifted"
S = Namespace(SIMPLE_NS)
B = Namespace(BASE_NS)

#: Base data properties whose literals containerlab2kg types; the others are plain strings.
INTEGER = frozenset({"fw_order", "hookOrder", "vlanNumber", "interfaceMtu", "dhcp_subnet_id", "dhcp_lease_seconds",
                     "disc_filter_preference", "routePreference", "routeMetric"})
BOOLEAN = frozenset({"routeDiscard"})
#: factKind by class: the learnt tables are observed, the OS a deployment default.
OBSERVED = frozenset({"ARPTable", "ARPEntry", "MACTable", "MACTableEntry"})

#: Keys only one layer of an interface has (simple.py reads each off that layer).
#: `mtu` and `admin_status` written once hold for every layer that states one,
#: so they tell no layer.
L3_KEYS = ("addresses", "vlan", "zone", "vrf", "mtu_L3", "admin_status_L3")
L2_KEYS = ("mode", "vlans", "mac", "mlag_id", "mtu_L2", "admin_status_L2")
ANY_PORT_SPEC = "0-65535"
ANY_PREFIX = "0.0.0.0/0"

#: What the lifting restores without the simple graph stating it, and why.
CONVENTIONS = {
    "iri": "IRIs: the templates of containerlab2kg's RML mappings, over sanitized names",
    "shared-value-node": "a value devices share is one node named after its value (address, subnet, VLAN, MAC, port, priority)",
    "fact-kind": "factKind by class: ARP/MAC tables and entries observed, NetworkOS deployment-default, the rest configuration",
    "tables": "one ARPTable and one MACTable per device, entries or not",
    "layers": "the layers of an Interface read off its keys and references (_Layers)",
    "binding": "a bound_to is L2 -> L1 (port channel -> member) from an L2 interface, L3 -> L2 (SVI, sub-interface) otherwise",
    "admin-status": "an admin_status written once holds for every layer the Interface has",
    "mtu": "an mtu written once is the L3 side's (the IP MTU), else the L2, else the L1",
    "shaping-rate": "an interface shaping rate is the L2 side's (hasShapingRateL2), the L3 side's when it has no L2",
    "address-object": "an address object named by its prefix is a literal AddressObject, a named one a NetworkGroup "
                      "(prefixes with a length) or an AddressGroup (addresses); 'any' is AddressObject_any",
    "address-object-subnet": "an address object denotes (NetworkGroup) or lies in (other) the most specific interface "
                             "subnet containing its prefix",
    "any-port": "port 0-65535 is PortObject_any",
    "mlag-id-domain": "an MLAG id belongs to the MLAG domain of its device",
    "pool-by-name": "a DHCP service names its pools by name: a name two pools of the device share means both",
    "qos-scheduler": "a QoS class is named after the interface its scheduler sits on: the interface it is active on "
                     "when it has an L2 side, else the port that interface is bound to",
    "qos-layer": "a QoS rule is active on the L2 side of its interface, the L3 side when it has no L2",
    "hook-layer": "a hook bound to an interface applies at its L3 side, the L2 side when it has no L3",
}


def sanitize(text: object) -> str:
    """containerlab2kg's IRI-safe form of a name (every generator uses this one)."""
    return re.sub(r"[^A-Za-z0-9_\-]", "_", str(text))


def _network(text: object) -> ipaddress._BaseNetwork | None:
    try:
        return ipaddress.ip_network(str(text).strip(), strict=False)
    except ValueError:
        return None


def _ordered(items: Iterable) -> list:
    return sorted(items, key=lambda item: (str(type(item)), str(item)))


@dataclass
class Lifted:
    """The lifted KG and what the lifting did to build it."""

    graph: Graph
    #: Convention name -> number of facts it restored (CONVENTIONS).
    conventions: Counter = field(default_factory=Counter)
    #: Facts of the simple graph the lifting could not place, one sentence each.
    warnings: list[str] = field(default_factory=list)
    #: Base local name -> the id of the simple object (or part) it is lifted from.
    provenance: dict[str, str] = field(default_factory=dict)

    def report(self) -> dict:
        classes = Counter(str(o).rsplit("#", 1)[-1] for o in self.graph.objects(None, RDF.type)
                          if str(o).startswith(BASE_NS))
        return {
            "triples": len(self.graph),
            "individuals_by_class": dict(sorted(classes.items())),
            "conventions": {name: {"facts": self.conventions[name], "rule": CONVENTIONS[name]}
                            for name in CONVENTIONS if self.conventions[name]},
            "warnings": self.warnings,
            "provenance": dict(sorted(self.provenance.items())),
        }


class _Simple:
    """Read access to a KG in the simple ontology."""

    def __init__(self, graph: Graph) -> None:
        self.g = graph
        self.ids: dict = {node: str(value) for node, value in graph.subject_objects(S.id)}

    def of(self, cls: str) -> list:
        return sorted(self.g.subjects(RDF.type, S[cls]), key=lambda n: self.ids.get(n, str(n)))

    def values(self, node, key: str) -> list:
        return _ordered(o.toPython() for o in self.g.objects(node, S[key]) if isinstance(o, Literal))

    def value(self, node, key: str, default=None):
        found = self.values(node, key)
        return found[0] if found else default

    def refs(self, node, key: str) -> list:
        return sorted((o for o in self.g.objects(node, S[key]) if not isinstance(o, Literal)),
                      key=lambda n: self.ids.get(n, str(n)))

    def has(self, node, key: str) -> bool:
        return (node, S[key], None) in self.g

    def fallback(self, node) -> list[tuple[str, Literal]]:
        """The keys the converter kept under the base graph's own name (nm:<key>), literals only."""
        return sorted((str(p)[len(BASE_NS):], o) for p, o in self.g.predicate_objects(node)
                      if str(p).startswith(BASE_NS) and isinstance(o, Literal))


class _Layers:
    """Which of L1, L2, L3 each Interface has: simple.py writes the three
    interfaces of one name as one object, and which of them existed is not
    written. It is read off the keys and the references, as follows (exact on
    the three campus labs, 244 interfaces):

    * L1 (a port): bound to nothing, or cabled -- a sub-interface, a VLAN
      interface and a port channel are bound to the port(s) they sit on;
    * L3: a key only an L3 interface has (``L3_KEYS``), or the target of a
      reference only an L3 interface takes (a route's exit, a NAT rule's
      interface, an MLAG local interface);
    * L2: a key only an L2 interface has (``L2_KEYS``), the MLAG peer link, an
      interface an L3-only interface is bound to (an SVI, a sub-interface sit on
      an L2 interface), a port that is also L3, and every other port but a port
      channel's member, whose L2 side is the port channel's.
    """

    def __init__(self, s: _Simple) -> None:
        interfaces = s.of("Interface")
        l3_refs: set = set()
        peer_links: set = set()
        for route in s.of("Route"):
            l3_refs.update(s.refs(route, "interface"))
        for nat in s.of("NATRule"):
            l3_refs.update(s.refs(nat, "inbound_interface") + s.refs(nat, "outbound_interface"))
        for device in s.of("Device"):
            for mlag in s.refs(device, "mlag"):
                l3_refs.update(s.refs(mlag, "local_interface"))
                peer_links.update(s.refs(mlag, "peer_link"))
        own_l2 = {i: any(s.has(i, k) for k in L2_KEYS) for i in interfaces}
        self.l1 = {i: not s.has(i, "bound_to") or s.has(i, "cabled_to") for i in interfaces}
        self.l3 = {i: any(s.has(i, k) for k in L3_KEYS) or i in l3_refs for i in interfaces}
        members, under_l3 = set(), set()
        for i in interfaces:
            for target in s.refs(i, "bound_to"):
                if own_l2[i]:
                    members.add(target)
                elif self.l3[i]:
                    under_l3.add(target)
        self.l2 = {i: own_l2[i] or i in peer_links or i in under_l3 or (self.l1[i] and self.l3[i])
                   or (self.l1[i] and i not in members) for i in interfaces}

    def of(self, node) -> list[str]:
        return [layer for layer, has in (("L1", self.l1), ("L2", self.l2), ("L3", self.l3)) if has.get(node)]


class _Lifter:
    def __init__(self, graph: Graph) -> None:
        self.s = _Simple(graph)
        self.out = Graph()
        self.out.bind("", B)
        self.out.bind("owl", OWL)
        self.out.bind("rdfs", RDFS)
        self.out.bind("xsd", XSD)
        self.lifted = Lifted(self.out)
        self.typed: set[URIRef] = set()
        self.device_of: dict = {}
        self.vm: dict[str, URIRef] = {}
        self.chassis: dict[str, URIRef] = {}
        self.mlag_domain: dict[str, str] = {}
        self.iface_subnets: dict[str, ipaddress._BaseNetwork] = {}
        self.address_objects: dict[URIRef, tuple[str, list[str]]] = {}
        for node in self.s.of("Device"):
            self.device_of[node] = self.s.ids[node]
        #: (device, pool name) -> the pools of that name: a service names its pools by name.
        self.pools_named: dict[tuple[str, str], list] = defaultdict(list)
        for node in self.s.of("DHCPPool"):
            self.pools_named[(self.device(node), str(self.s.value(node, "name")))].append(node)
        self.layers = _Layers(self.s)

    # -- writing ---------------------------------------------------------
    def note(self, convention: str, n: int = 1) -> None:
        self.lifted.conventions[convention] += n

    def warn(self, message: str) -> None:
        self.lifted.warnings.append(message)

    def node(self, local: str, *classes: str, label: object = None, source: str | None = None) -> URIRef:
        iri = B[local]
        if iri not in self.typed:
            self.typed.add(iri)
            self.out.add((iri, RDF.type, OWL.NamedIndividual))
            kind = ("observed" if set(classes) & OBSERVED else
                    "deployment-default" if "NetworkOS" in classes else "configuration")
            self.out.add((iri, B.factKind, Literal(kind)))
            self.note("fact-kind")
            self.note("iri")
        for cls in classes:
            self.out.add((iri, RDF.type, B[cls]))
        if label is not None:
            # containerlab2kg writes every label in English.
            self.out.add((iri, RDFS.label, Literal(str(label), lang="en")))
        if source is not None:
            self.lifted.provenance.setdefault(local, source)
        return iri

    def add(self, subject: URIRef, predicate: str, obj: object) -> None:
        if obj is None:
            return
        if not isinstance(obj, (URIRef, Literal)):
            obj = self.literal(predicate, obj)
        self.out.add((subject, B[predicate], obj))

    def put(self, subject: URIRef, predicate: str, values: Iterable) -> None:
        for value in values:
            self.add(subject, predicate, value)

    @staticmethod
    def literal(predicate: str, value: object) -> Literal:
        if predicate in INTEGER:
            try:
                return Literal(int(value), datatype=XSD.integer)
            except (TypeError, ValueError):
                return Literal(str(value))
        if predicate in BOOLEAN and isinstance(value, bool):
            return Literal(value, datatype=XSD.boolean)
        return Literal(str(value))

    def fallback(self, simple_node, base: URIRef, renamed: dict[str, str] | None = None) -> None:
        """Keys the simple ontology does not declare, kept by the converter under nm:<key>."""
        for key, value in self.s.fallback(simple_node):
            self.out.add((base, B[(renamed or {}).get(key, key)], value))

    # -- names -------------------------------------------------------------
    def device(self, node) -> str | None:
        for target in self.s.refs(node, "device"):
            return self.device_of.get(target) or self.s.ids.get(target) or unquote(str(target).rsplit("#", 1)[-1])
        return None

    def iface_key(self, node) -> tuple[str | None, str]:
        """(device, name) of an Interface, also of one the graph names but does not hold."""
        if node in self.s.ids:
            return self.device(node), str(self.s.value(node, "name", self.s.ids[node].split(":", 1)[-1]))
        text = unquote(str(node).rsplit("#", 1)[-1])
        device, _, name = text.partition(":")
        return (device, name) if name else (None, text)

    def iface(self, node, layer: str) -> URIRef:
        device, name = self.iface_key(node)
        return B[f"{layer}_{sanitize(device)}_{sanitize(name)}"]

    def iface_side(self, node, preferred: tuple[str, ...], convention: str) -> URIRef:
        """The side of an Interface a reference that any of two layers may take
        goes to: the first of ``preferred`` it has."""
        layers = self.layers.of(node) or ["L3"]
        self.note(convention)
        for layer in preferred:
            if layer in layers:
                return self.iface(node, layer)
        return self.iface(node, layers[-1])

    def zone_name(self, node) -> str:
        if node in self.s.ids:
            return str(self.s.value(node, "name"))
        return unquote(str(node).rsplit("#", 1)[-1]).partition(":zone:")[2]

    def zone(self, node) -> URIRef:
        device = self.device(node) if node in self.s.ids else unquote(str(node).rsplit("#", 1)[-1]).partition(":zone:")[0]
        return B[f"SecurityZone_{sanitize(device)}_{sanitize(self.zone_name(node))}"]

    def pool_local(self, node) -> str:
        name, subnet = self.s.value(node, "name"), self.s.value(node, "subnet")
        pool = f"{name}_{subnet}" if subnet is not None else str(name)
        return f"{sanitize(self.device(node))}_{sanitize(pool)}"

    # -- shared values: one node per value -----------------------------------
    def address(self, ip: object) -> URIRef:
        iri = self.node(f"L3Address_{sanitize(ip)}", "L3Address", label=ip)
        self.add(iri, "hasIpValue", Literal(str(ip)))
        self.note("shared-value-node")
        return iri

    def subnet(self, cidr: object) -> URIRef:
        self.note("shared-value-node")
        return self.node(f"Subnet_{sanitize(cidr)}", "Subnet", label=cidr)

    def vlan(self, number: object) -> URIRef:
        iri = self.node(f"VLANid_{number}", "VLANid", label=number)
        self.add(iri, "vlanNumber", number)
        self.note("shared-value-node")
        return iri

    def mac(self, value: object) -> URIRef:
        iri = self.node(f"MACAddress_{sanitize(value)}", "MACAddress", label=value)
        self.add(iri, "hasMacValue", Literal(str(value)))
        self.note("shared-value-node")
        return iri

    def port(self, spec: object) -> URIRef:
        spec = str(spec).strip()
        if spec == ANY_PORT_SPEC:
            self.note("any-port")
            iri = self.node("PortObject_any", "PortObject", label="any")
        else:
            iri = self.node(f"PortObject_{sanitize(spec)}", "PortObject", label=spec)
        self.add(iri, "port_spec", Literal(spec))
        self.note("shared-value-node")
        return iri

    def priority(self, value: object) -> URIRef:
        self.note("shared-value-node")
        return self.node(f"Priority_{sanitize(value)}", "Priority", label=value)

    def shaping(self, device: str, key: str, value: object) -> URIRef:
        iri = self.node(f"ShapingRate_{sanitize(device)}_{sanitize(key)}_{sanitize(value)}", "ShapingRate", label=value)
        self.add(iri, "rateValue", Literal(str(value)))
        return iri

    def address_object(self, device: str, text: object) -> URIRef:
        """An address matcher, written `NAME (prefix, ...)` for a named object and
        as its prefix for a literal one (simple.py's `ref`)."""
        text = str(text).strip()
        self.note("address-object")
        match = re.fullmatch(r"(.*?) \((.*)\)", text)
        if match:
            name, prefixes = match.group(1), [p.strip() for p in match.group(2).split(", ") if p.strip()]
        else:
            name, prefixes = text, ([text] if _network(text) is not None else [])
        if name.lower() in ("any", "", "n/a"):
            iri = self.node("AddressObject_any", "AddressObject", label="any")
            self.put(iri, "addr_prefix", [Literal(p) for p in prefixes or [ANY_PREFIX]])
            return iri
        if not match or prefixes == ["N/A"]:
            kind = "AddressObject"
        else:
            kind = "NetworkGroup" if all("/" in p for p in prefixes) else "AddressGroup"
        classes = ("AddressObject",) if kind == "AddressObject" else ("AddressObject", kind)
        iri = self.node(f"AddressObject_{sanitize(device)}_{sanitize(name)}", *classes, label=name)
        self.put(iri, "addr_prefix", [Literal(p) for p in prefixes])
        self.address_objects.setdefault(iri, (kind, prefixes))
        return iri

    # -- objects -------------------------------------------------------------
    def devices(self) -> None:
        s = self.s
        for node in s.of("Device"):
            device = s.ids[node]
            os_part = next(iter(s.refs(node, "os")), None)
            os_name = s.value(os_part, "name") if os_part is not None else None
            chassis = self.node(f"PhysicalChassis_{sanitize(device)}", "PhysicalChassis", label=device, source=device)
            vm_local = f"OS_{sanitize(os_name)}_{sanitize(device)}" if os_name else f"OS_{sanitize(device)}"
            vm = self.node(vm_local, "VirtualMachine", label=f"{device}_{os_name}" if os_name else device, source=device)
            self.chassis[device], self.vm[device] = chassis, vm
            self.add(vm, "hostedOn", chassis)
            if os_name:
                nos = self.node(f"NOS_{sanitize(os_name)}", "NetworkOS", label=os_name)
                self.put(nos, "osVendor", s.values(os_part, "vendor"))
                self.put(nos, "osVersion", s.values(os_part, "version"))
                self.add(vm, "runsOS", nos)
            for process in s.values(node, "processes"):
                classes = ("NetworkProcess", str(process)) if re.fullmatch(r"[A-Za-z]\w*", str(process)) else ("NetworkProcess",)
                self.add(vm, "runsNetworkProcess", self.node(f"NP_{sanitize(device)}_{sanitize(process)}", *classes,
                                                             label=f"{process}_{device}"))
            for vrf in s.refs(node, "vrfs"):
                name = s.value(vrf, "vrf", "default")
                table = self.node(f"RoutingTable_{sanitize(device)}_{sanitize(name)}", "Routing_Table",
                                  label=f"RoutingTable_{device} ({name})", source=f"{device}#vrfs[{name}]")
                self.add(table, "vrfName", Literal(str(name)))
                self.put(table, "vrfType", s.values(vrf, "vrf_type"))
                self.put(table, "routingAdminStatus", s.values(vrf, "admin_status"))
                self.add(table, "routingConfiguredOn", vm)
            self.tables(node, device, vm)
            for mlag in s.refs(node, "mlag"):
                domain = s.value(mlag, "domain")
                if domain is not None:
                    self.mlag_domain[device] = str(domain)
                    self.add(vm, "links", self.node(f"MLAGDomain_{sanitize(domain)}", "MLAGDomain", label=domain))
                for target in s.refs(mlag, "peer_link"):
                    self.add(vm, "mlagPeerLink", self.iface(target, "L2"))
                for target in s.refs(mlag, "local_interface"):
                    self.add(vm, "mlagLocalInterface", self.iface(target, "L3"))
                for ip in s.values(mlag, "peer_address"):
                    self.add(vm, "mlagPeerAddress", self.address(ip))
                for key, base in (("peer_address_value", "mlag_peer_address"), ("local_interface_name", "mlag_local_interface"),
                                  ("heartbeat_address", "mlag_heartbeat_address"),
                                  ("dual_primary_action", "mlag_dual_primary_action"), ("reload_delay", "mlag_reload_delay")):
                    self.put(vm, base, s.values(mlag, key))
            self.fallback(node, vm)

    def tables(self, node, device: str, vm: URIRef) -> None:
        s = self.s
        arp = self.node(f"ARPTable_{sanitize(device)}", "ARPTable", label=f"ARPTable_{device}")
        mac = self.node(f"MACTable_{sanitize(device)}", "MACTable", label=f"MACTable_{device}")
        self.note("tables", 2)
        self.add(vm, "hasARPTable", arp)
        self.add(vm, "hasMACTable", mac)
        for entry in s.refs(node, "arp_table"):
            ip, mac_value = s.value(entry, "ip"), s.value(entry, "mac")
            iri = self.node(f"ARPEntry_{sanitize(device)}_{sanitize(ip)}_{sanitize(mac_value)}", "ARPEntry",
                            label=f"{ip} - {mac_value}")
            self.add(arp, "hasARPEntry", iri)
            self.add(iri, "ip_address", None if ip is None else Literal(str(ip)))
            self.add(iri, "mac_address", None if mac_value is None else Literal(str(mac_value)))
            self.put(iri, "arp_type", s.values(entry, "arp_type"))
            self.put(iri, "interface", [Literal(self.iface_key(t)[1]) for t in s.refs(entry, "interface")])
        for entry in s.refs(node, "mac_table"):
            mac_value, vlan = s.value(entry, "mac"), s.value(entry, "vlan")
            names = [self.iface_key(t)[1] for t in s.refs(entry, "interface")]
            iri = self.node(f"MACTableEntry_{sanitize(device)}_{sanitize(mac_value)}_{vlan}_{sanitize(names[0] if names else '')}",
                            "MACTableEntry")
            self.add(mac, "hasMACEntry", iri)
            self.add(iri, "mac_address", None if mac_value is None else Literal(str(mac_value)))
            self.add(iri, "vlan", None if vlan is None else Literal(str(vlan)))
            self.put(iri, "interface_l2", [Literal(name) for name in names])

    def services(self) -> None:
        """After the pools: a DHCP service names the pools it serves."""
        s = self.s
        for node in s.of("Device"):
            device = s.ids[node]
            for service in s.refs(node, "services"):
                kind = str(s.value(service, "service", "Network"))
                label = s.value(service, "label")
                local = f"NS_{sanitize(device)}_DHCPService" if kind == "DHCP" else f"NS_{sanitize(label or f'{kind}Service_{device}')}"
                classes = ("NetworkService",) if kind == "Network" else (f"{kind}Service", "NetworkService")
                iri = self.node(local, *classes, label=label, source=f"{device}#services[{label}]")
                self.add(self.vm[device], "runsNetworkService", iri)
                for ip in s.values(service, "listens_on"):
                    self.add(iri, "listensOn", self.address(ip))
                for resolver in s.values(service, "resolver"):
                    self.add(iri, "domainResolutionBy",
                             self.node(f"NS_{sanitize(resolver)}", "DNSService", "NetworkService", label=resolver))
                for pool in s.refs(service, "pools"):
                    # A pool is named by its name: when two pools of the device
                    # share it, the name means both (simple.py writes it once).
                    namesakes = self.pools_named.get((device, str(s.value(pool, "name"))), [pool])
                    if len(namesakes) > 1:
                        self.note("pool-by-name", len(namesakes) - 1)
                    for namesake in namesakes:
                        self.add(iri, "managesPool", B[f"DHCPPool_{self.pool_local(namesake)}"])

    def interfaces(self) -> None:
        s = self.s
        for node in s.of("Interface"):
            device, name = self.iface_key(node)
            layers = self.layers.of(node)
            self.note("layers", len(layers))
            iri = {layer: self.node(f"{layer}_{sanitize(device)}_{sanitize(name)}", f"{layer}Interface", label=name,
                                    source=s.ids[node]) for layer in layers}
            l1, l2, l3 = iri.get("L1"), iri.get("L2"), iri.get("L3")
            if l1 is not None:
                self.add(l1, "belongsTo", self.chassis.get(device))
                for peer in s.refs(node, "cabled_to"):
                    self.add(l1, "isWiredTo", self.iface(peer, "L1"))
            if l2 is not None:
                self.add(l2, "l2ManagedBy", self.vm.get(device))
                if l1 is not None:
                    self.add(l2, "logicallyBoundTo", l1)
                self.put(l2, "interfaceMode", s.values(node, "mode"))
                for number in s.values(node, "vlans"):
                    self.add(self.vlan(number), "taggedWith", l2)
                for value in s.values(node, "mac"):
                    self.add(self.mac(value), "attachTo", l2)
                for mlag_id in s.values(node, "mlag_id"):
                    domain = self.mlag_domain.get(device)
                    if domain is None:
                        self.warn(f"{s.ids[node]}: MLAG id {mlag_id} on a device with no MLAG domain; not lifted")
                        continue
                    tag = self.node(f"MlagId_{sanitize(domain)}_{mlag_id}", "MlagId", label=mlag_id)
                    self.add(tag, "mlagBelongsToDomain", B[f"MLAGDomain_{sanitize(domain)}"])
                    self.note("mlag-id-domain")
                    self.add(l2, "interfaceTaggedWithMlag", tag)
            if l3 is not None:
                self.add(l3, "l3ManagedBy", self.vm.get(device))
                if l2 is not None:
                    self.add(l3, "boundToL2", l2)
                for number in s.values(node, "vlan"):
                    self.add(l3, "onVlan", self.vlan(number))
                for text in s.values(node, "addresses"):
                    self.addresses(l3, text)
                for zone in s.refs(node, "zone"):
                    self.add(l3, "interfacePartOfZone", self.zone(zone))
                for vrf in s.values(node, "vrf"):
                    self.add(l3, "interfaceInVrf", B[f"RoutingTable_{sanitize(device)}_{sanitize(vrf)}"])
            for target in s.refs(node, "bound_to"):
                self.note("binding")
                if l2 is not None:
                    self.add(l2, "logicallyBoundTo", self.iface(target, "L1"))
                elif l3 is not None:
                    self.add(l3, "boundToL2", self.iface(target, "L2"))
            for key, predicate in (("admin_status", "interfaceAdminStatus"), ("mtu", "interfaceMtu")):
                for value in s.values(node, key):
                    targets = list(iri.values()) if key == "admin_status" else [l3 or l2 or l1]
                    self.note("admin-status" if key == "admin_status" else "mtu")
                    for target in targets:
                        self.add(target, predicate, value)
                for layer, target in iri.items():
                    self.put(target, predicate, s.values(node, f"{key}_{layer}"))
            for rate in s.values(node, "shaping_rate"):
                self.note("shaping-rate")
                side = l2 if l2 is not None else l3
                self.add(side, "hasShapingRateL2" if side is l2 else "hasShapingRateL3", self.shaping(device, name, rate))
            self.fallback(node, l3 or l2 or l1)

    def addresses(self, l3: URIRef, text: object) -> None:
        """An address as simple.py writes it: `ip/len`, `ip (subnet S)` when the
        subnet does not hold it, `ip` when it has none; several joined by ', '."""
        for part in str(text).split(", "):
            match = re.fullmatch(r"(\S+) \(subnet (.+)\)", part)
            if match:
                ip, cidr = match.group(1), match.group(2)
            elif "/" in part:
                ip = part.split("/", 1)[0]
                network = _network(part)
                cidr = str(network) if network is not None else None
            else:
                ip, cidr = part, None
            address = self.address(ip)
            self.add(address, "ipAttachedTo", l3)
            if cidr is not None:
                self.add(address, "ipBelongsToSubnet", self.subnet(cidr))
                network = _network(cidr)
                if network is not None:
                    self.iface_subnets[cidr] = network

    def zones(self) -> None:
        for node in self.s.of("Zone"):
            device = self.device(node)
            iri = self.zone(node)
            self.node(str(iri)[len(BASE_NS):], "SecurityZone", label=self.s.value(node, "name"), source=self.s.ids[node])
            self.put(iri, "zoneDefaultAction", self.s.values(node, "default_action"))
            self.add(iri, "zoneOnDevice", self.vm.get(device))
            self.fallback(node, iri)

    def rulesets(self) -> None:
        s = self.s
        for node in s.of("Ruleset"):
            device, name = self.device(node), s.value(node, "name")
            ruleset = self.node(f"FWRuleset_{sanitize(device)}_{sanitize(name)}", "FirewallRuleset", label=name,
                                source=s.ids[node])
            self.put(ruleset, "rulesetDefaultAction", s.values(node, "default_action"))
            self.fallback(node, ruleset)
            for use in s.refs(node, "applied"):
                self.application(device, ruleset, use, s.ids[node])
            for rule in s.refs(node, "rules"):
                order, label = s.value(rule, "order"), s.value(rule, "label")
                key = sanitize(order) if order is not None else sanitize(label)
                iri = self.node(f"FWRule_{sanitize(device)}_{sanitize(name)}_{key}", "FirewallRule", label=label,
                                source=f"{s.ids[node]}#rules[{order if order is not None else label}]")
                self.add(iri, "ruleInRuleset", ruleset)
                self.add(iri, "fw_order", order)
                self.put(iri, "fw_action", s.values(rule, "action"))
                self.put(iri, "fw_flow", s.values(rule, "protocol"))
                self.put(iri, "fw_state", s.values(rule, "state"))
                for text in s.values(rule, "source"):
                    self.add(iri, "fwSourceAddress", self.address_object(device, text))
                for text in s.values(rule, "destination"):
                    self.add(iri, "fwDestinationAddress", self.address_object(device, text))
                for spec in s.values(rule, "destination_port"):
                    self.add(iri, "fwDestinationPort", self.port(spec))
                self.fallback(rule, iri, {"port": "fw_port"})

    def application(self, device: str, ruleset: URIRef, use, source: str) -> None:
        s = self.s
        from_zones, to_zones = s.refs(use, "from_zone"), s.refs(use, "to_zone")
        if from_zones or to_zones:
            names = [sanitize(self.zone_name(z)) for z in from_zones + to_zones]
            policy = self.node(f"ZonePairPolicy_{sanitize(device)}_{'_'.join(names)}", "ZonePairPolicy", source=source)
            self.put(policy, "policyFromZone", [self.zone(z) for z in from_zones])
            self.put(policy, "policyToZone", [self.zone(z) for z in to_zones])
            self.add(policy, "policyUsesRuleset", ruleset)
        elif s.has(use, "hook") or s.has(use, "chain"):
            hook = s.value(use, "hook", f"{s.value(use, 'table', '')}_{s.value(use, 'chain', '')}")
            policy = self.node(f"HookPolicy_{sanitize(device)}_{sanitize(hook)}", "HookPolicy", label=hook, source=source)
            self.put(policy, "hookTable", s.values(use, "table"))
            self.put(policy, "hookChain", s.values(use, "chain"))
            self.put(policy, "hookOrder", s.values(use, "order"))
            for at in s.refs(use, "at"):
                if at in self.device_of:
                    self.add(policy, "policyAppliesAt", self.vm.get(self.device_of[at]))
                else:
                    self.add(policy, "policyAppliesAt", self.iface_side(at, ("L3", "L2"), "hook-layer"))
            self.add(policy, "policyUsesRuleset", ruleset)
        else:
            self.warn(f"{source}: a ruleset application that is neither a zone pair nor a hook; not lifted")

    def routes(self) -> None:
        s = self.s
        for node in s.of("Route"):
            device, vrf = self.device(node), str(s.value(node, "vrf", "default"))
            destination = s.value(node, "destination")
            label = s.ids[node]
            if label.startswith(f"{device}:route:"):
                label = label[len(f"{device}:route:"):]
            label = re.sub(r" #\d+$", "", label)
            if vrf != "default" and label.startswith(f"vrf {vrf} "):
                label = label[len(f"vrf {vrf} "):]
            key = label[len(str(destination)):].strip() if destination is not None and label.startswith(str(destination)) else label
            key = key[len("via "):] if key.startswith("via ") else key
            iri = self.node(f"Route_{sanitize(device)}_{sanitize(vrf)}_{sanitize(destination)}_{sanitize(key)}", "Route",
                            label=label, source=s.ids[node])
            self.add(iri, "routeTargetSubnet", None if destination is None else self.subnet(destination))
            for hop in s.values(node, "next_hop"):
                self.add(iri, "routeNextHop", self.address(hop))
            for exit_ in s.refs(node, "interface"):
                self.add(iri, "routeExitInterface", self.iface(exit_, "L3"))
            self.put(iri, "routeProtocol", s.values(node, "protocol"))
            self.put(iri, "routePreference", s.values(node, "preference"))
            self.put(iri, "routeMetric", s.values(node, "metric"))
            self.put(iri, "routeDiscard", s.values(node, "discard"))
            self.add(iri, "routePartOfTable", B[f"RoutingTable_{sanitize(device)}_{sanitize(vrf)}"])
            self.fallback(node, iri)

    def nat_rules(self) -> None:
        s = self.s
        for node in s.of("NATRule"):
            device, name = self.device(node), s.value(node, "name")
            iri = self.node(f"NATRule_{sanitize(device)}_{sanitize(name)}", "NATRule", label=name, source=s.ids[node])
            self.put(iri, "nat_type", s.values(node, "nat_type"))
            self.put(iri, "nat_rule_set", s.values(node, "rule_set"))
            self.put(iri, "nat_protocol", s.values(node, "protocol"))
            for action in s.values(node, "translation"):
                self.add(iri, "hasNATAction", self.node(f"NATAction_{sanitize(action)}", "NATAction", label=action))
            for text in s.values(node, "source"):
                self.add(iri, "natSourceAddress", self.address_object(device, text))
            for text in s.values(node, "destination"):
                self.add(iri, "natDestinationAddress", self.address_object(device, text))
            for spec in s.values(node, "original_port"):
                self.add(iri, "natOriginalPort", self.port(spec))
            for spec in s.values(node, "translated_port"):
                self.add(iri, "natTranslatedPort", self.port(spec))
            for target in s.refs(node, "inbound_interface"):
                self.add(iri, "natInboundInterface", self.iface(target, "L3"))
            for target in s.refs(node, "outbound_interface"):
                self.add(iri, "natOutboundInterface", self.iface(target, "L3"))
            self.fallback(node, iri, {"action": "nat_action", "source_address": "nat_src_address",
                                      "destination_address": "nat_dst_address"})

    def pools(self) -> None:
        s = self.s
        for node in s.of("DHCPPool"):
            local = self.pool_local(node)
            iri = self.node(f"DHCPPool_{local}", "DHCPPool", label=s.value(node, "name"), source=s.ids[node])
            for subnet in s.values(node, "subnet"):
                self.add(iri, "managesSubnet", self.subnet(subnet))
            for gateway in s.values(node, "gateway"):
                self.add(iri, "assignsDefaultGateway", self.address(gateway))
            for key, base in (("dns_servers", "dhcp_dns_server"), ("domain_name", "dhcp_domain_name"),
                              ("domain_search", "dhcp_domain_search"), ("lease_seconds", "dhcp_lease_seconds"),
                              ("range_low", "dhcp_range_low"), ("range_high", "dhcp_range_high"),
                              ("subnet_id", "dhcp_subnet_id")):
                self.put(iri, base, s.values(node, key))
            for mapping in s.refs(node, "static_mappings"):
                host = s.value(mapping, "name")
                entry = self.node(f"DHCPStaticMapping_{local}_{sanitize(host)}", "DHCPStaticMapping", label=host,
                                  source=f"{s.ids[node]}#static_mappings[{host}]")
                self.add(entry, "mappingInPool", iri)
                for ip in s.values(mapping, "ip"):
                    self.add(entry, "reservesAddress", self.address(ip))
                for value in s.values(mapping, "mac"):
                    self.add(entry, "reservesForMac", self.mac(value))
            self.fallback(node, iri)

    def qos_rules(self) -> None:
        s = self.s
        for node in s.of("QoSRule"):
            device, name = self.device(node), s.value(node, "name")
            targets = s.refs(node, "interface")
            port = None
            if targets:
                # The scheduler sits on an interface with an L2 side (a port, a
                # bond); an L3-only interface (a sub-interface) uses its port's.
                port = self.iface_key(targets[0])[1]
                if not self.layers.l2.get(targets[0], True):
                    parents = s.refs(targets[0], "bound_to")
                    port = self.iface_key(parents[0])[1] if parents else port
                self.note("qos-scheduler")
            sched = f"{port}_{name}" if port is not None else str(name)
            iri = self.node(f"QoSRule_{sanitize(device)}_{sanitize(sched)}", "QoSRule", label=name, source=s.ids[node])
            for target in targets:
                side = self.iface_side(target, ("L2", "L3"), "qos-layer")
                self.add(iri, "activatedOnL2" if str(side).startswith(BASE_NS + "L2_") else "activatedOnL3", side)
            for match in s.refs(node, "match"):
                match_name = s.value(match, "name")
                disc = self.node(f"Discriminant_{sanitize(device)}_{sanitize(f'{port}_{match_name}' if port else match_name)}",
                                 "Discriminant", label=match_name)
                for key, base in (("dscp", "disc_dscp"), ("application", "disc_application"),
                                  ("source_prefix", "disc_source_prefix"), ("filter_preference", "disc_filter_preference")):
                    self.put(disc, base, s.values(match, key))
                self.add(iri, "applyTo", disc)
            for value in s.values(node, "priority"):
                self.add(iri, "setPriority", self.priority(value))
            for value in s.values(node, "rate"):
                rate = self.node(f"TransmitRate_{sanitize(device)}_{sanitize(sched)}", "TransmitRate", label=value)
                self.add(rate, "rateValue", Literal(str(value)))
                self.add(iri, "setTransmitRate", rate)
            for value in s.values(node, "shaping_rate"):
                self.add(iri, "enforceShapingRate", self.shaping(device, port or sched, value))
            for value in s.values(node, "circuit_ceiling"):
                self.add(iri, "enforceCircuitCeiling", self.shaping(device, port or sched, value))
            for value in s.values(node, "class_ceiling"):
                self.add(iri, "enforceClassCeiling", self.shaping(device, sched, value))
            self.put(iri, "setProtocol", s.values(node, "protocol"))
            self.fallback(node, iri)

    def kept_as_is(self) -> None:
        """Objects of a type the simple ontology does not know, kept by simple.py
        under the base graph's own names (an address object no rule uses)."""
        s = self.s
        for node, object_id in sorted(s.ids.items(), key=lambda item: item[1]):
            kinds = [str(o)[len(BASE_NS):] for o in s.g.objects(node, RDF.type) if str(o).startswith(BASE_NS)]
            if not kinds or any(str(o).startswith(SIMPLE_NS) for o in s.g.objects(node, RDF.type)):
                continue
            device = self.device(node)
            local = object_id[len(device) + 1:] if device and object_id.startswith(f"{device}:") else object_id
            iri = self.node(sanitize(local), *kinds, label=s.value(node, "name"), source=object_id)
            self.fallback(node, iri)
            if "AddressObject" in kinds:
                prefixes = sorted(str(o) for o in s.g.objects(node, B.addr_prefix))
                kind = next((k for k in ("NetworkGroup", "AddressGroup") if k in kinds), "AddressObject")
                self.address_objects.setdefault(iri, (kind, prefixes))

    def address_object_subnets(self) -> None:
        """containerlab2kg relates an address object, prefix by prefix, to the
        most specific known (interface) subnet containing it: a NetworkGroup
        denotes it, any other object lies in it. simple.py leaves that relation
        out, as the prefix says it."""
        known = sorted(self.iface_subnets.items())
        for iri, (kind, prefixes) in sorted(self.address_objects.items()):
            for prefix in prefixes:
                network = _network(prefix) if prefix not in ("N/A", ANY_PREFIX) else None
                if network is None:
                    continue
                best = None
                for cidr, subnet in known:
                    if (subnet.version == network.version and network.subnet_of(subnet)
                            and (best is None or subnet.prefixlen > best[1].prefixlen)):
                        best = (cidr, subnet)
                if best is not None:
                    self.note("address-object-subnet")
                    self.add(iri, "addrDenotesSubnet" if kind == "NetworkGroup" else "addrBelongsToSubnet",
                             self.subnet(best[0]))

    def run(self) -> Lifted:
        header = URIRef(LIFTED_ONTOLOGY)
        self.out.add((header, RDF.type, OWL.Ontology))
        self.out.add((header, OWL.imports, URIRef(BASE_ONTOLOGY)))
        self.out.add((header, RDFS.comment, Literal("Lifted by kgfv from a KG in the simple ontology (kgfv/simple_lift.py)")))
        self.devices()
        self.interfaces()
        self.zones()
        self.rulesets()
        self.routes()
        self.nat_rules()
        self.pools()
        self.services()
        self.qos_rules()
        self.kept_as_is()
        self.address_object_subnets()
        unknown = sorted({str(o) for o in self.s.g.objects(None, RDF.type)
                          if str(o).startswith(SIMPLE_NS) and str(o)[len(SIMPLE_NS):] not in KNOWN_CLASSES})
        for cls in unknown:
            self.warn(f"class {cls} of the simple graph is not lifted")
        return self.lifted


#: The simple classes the lifting reads (the 8 objects and their parts).
KNOWN_CLASSES = frozenset({"Device", "Interface", "Zone", "Ruleset", "Route", "NATRule", "DHCPPool", "QoSRule", "OS",
                           "Service", "VRF", "ARPEntry", "MACEntry", "MLAG", "Application", "Rule", "StaticMapping", "Match"})


def is_simple_kg(graph: Graph) -> bool:
    """The graph is written in the simple ontology (its objects carry :id)."""
    return (None, S.id, None) in graph


def lift(graph: Graph) -> Lifted:
    """The base-ontology KG of a KG written in the simple ontology."""
    if not is_simple_kg(graph):
        raise ValueError("not a KG in the simple ontology: no object carries a "
                         f"<{SIMPLE_NS}id>")
    return _Lifter(graph).run()


def load_simple(paths: Iterable[Path]) -> Graph:
    """The simple KG in the given Turtle files, or the .ttl files of the given directories."""
    graph = Graph()
    files: list[Path] = []
    for path in paths:
        files.extend(sorted(path.glob("*.ttl")) if path.is_dir() else [path])
    if not files:
        raise FileNotFoundError("no Turtle file of a simple KG was given")
    for path in files:
        graph.parse(path, format="turtle")
    return graph


def write_lifted(lifted: Lifted, out_dir: Path) -> Path:
    """The lifted KG as ``out_dir/instances_lifted.ttl`` (what ``kgfv verify
    --kg-dir out_dir`` reads) and ``out_dir/lift_report.json``."""
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "instances_lifted.ttl"
    lifted.graph.serialize(path, format="turtle")
    (out_dir / "lift_report.json").write_text(json.dumps(lifted.report(), indent=2, ensure_ascii=False), encoding="utf-8")
    return path
