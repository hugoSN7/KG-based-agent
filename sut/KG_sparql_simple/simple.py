"""KG_sparql_full's knowledge graph, in baseV2, said in simpleV2: 8 classes instead of 44.

Copied from KG_simple_context's `simple.py` (2026-12-09), which rewrites a graph of the base ontology into the simple
one, and changed to read baseV2 (2.0.0) and write simpleV2 (2.0.0, NetworkManagementOntology's
`data/ontology/simpleV2/ontologySimple.ttl`, copied in `ontology/`). `simplify` rewrites the nodes
`graph.graph_nodes` reads off KG_sparql_full's Turtle (its evidence, pipeline and stages, the lab's declared topology
included) into the objects of the ontology the prompt's `# Ontology` section describes:

- `Device`: a :Device (its label the device's name) and the PhysicalChassis it is hosted on, with its OS, its
  processes, whether it forwards IP (`ip_forwarding`), its services, its routing instances (`vrfs`, each with its
  type), its learnt ARP and MAC entries with the instant each table was read (`arp_observed_at`,
  `mac_observed_at`) and its MLAG settings; a user endpoint only the inventory knows is a Device marked
  `fact_kind` "inventory", with no OS;
- `Interface`: the L1, L2 and L3 interfaces of one name on one device, with the addresses,
  VLANs, MAC, zone, routing instance, shaping rate and cable that point at them or that they point at;
- `Zone`, `Ruleset` (its rules inside it, in fw_order, and the zone pairs or hooks that apply it),
  `Route`, `NATRule`, `DHCPPool` (its static mappings inside it), `QoSRule` (its match inside it).

A value devices share (an address, a subnet, a VLAN, a MAC, an address object, a port, a rate, a
priority, an OS) is no object: it is written where it is used, as a string or a number.

Nothing is inferred: each key of an object is a triple of the graph, renamed, or a triple of a
node written in its place. What no object shows is left out on purpose (`DROPPED`) and counted by
predicate (`Simplified.left_out`). A node no object takes in (an address object no rule uses, a
class this module does not know) is kept as an object
of its own class with the graph's own predicate names, and a predicate it does not know on a node
it takes in is kept the same way on that object: a fact the pipeline adds later is shown, not lost.

What baseV2 changes here, from KG_simple_context's:
- a device is the :Device whose label is its name, with the chassis it is :hostedOn (`DeviceGraph`): base's chassis
  bore the device's name and its VirtualMachine none;
- an interface's addresses are its `:interfaceAddress` literals, with their length; a next hop, a gateway, a
  reservation, an address a service listens on or an MLAG peer is a literal too, no :L3Address node;
- a port's VLANs are its `:accessVlan` and `:trunkAllowedVlan`, no longer the VLAN's `:taggedWith`;
- a Route's id is its device, routing instance and destination (`firewall:route:default:0.0.0.0/0`, ` #2` for a
  second one), never its next hop (simpleV2's RouteIdShape); the connected routes, read in the table, are Routes;
- `ip_forwarding`, `arp_observed_at`, `mac_observed_at` and `fact_kind` are simpleV2's keys for baseV2's
  `:ipForwarding`, the tables' `:observedAt` and an endpoint's `:factKind "inventory"`; ForwardingL3 is no process.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any

from sut.KG_full_context import graph as _graph
from sut.KG_full_context.graph import CROSSING, node_types

#: The interface classes of the graph, by the layer an Interface's per-layer values name.
LAYERS = {"L1Interface": "L1", "L2Interface": "L2", "L3Interface": "L3"}
#: The classes of the simple ontology, in the order a device's objects are read.
CLASSES = ("Device", "Interface", "Zone", "Ruleset", "Route", "NATRule", "DHCPPool", "QoSRule")
#: The predicates no object shows on purpose:
#: - `factKind`, whether a fact was configured or observed: the ARP and MAC entries, the observed
#:   facts of the graph, are the device's `arp_table` and `mac_table`;
#: - the subnet an address object lies in or denotes, which its prefix says;
#: - the subnet of an address configured on no interface (a next hop, a gateway, a reservation),
#:   which the address says with the subnets of the interfaces; on an interface it is the prefix
#:   length of the address;
#: - the MLAG domain of an MLAG id: the domain is the device's (`mlag.domain`).
#: - an interface's subnet (`interfaceInSubnet`), which its address says with its length, and a subnet's prefix
#:   (`subnetPrefix`), which is the subnet as every key writes it.
#: An endpoint's "inventory" mark is read on its device all the same (`fact_kind`).
DROPPED = frozenset({"factKind", "addrBelongsToSubnet", "addrDenotesSubnet", "ipBelongsToSubnet",
                     "mlagBelongsToDomain", "interfaceInSubnet", "subnetPrefix"})
#: The fact kind of what only the lab's declared topology states: an endpoint, its chassis and its port.
INVENTORY = "inventory"

#: The literals and relations of a node written on its object under the simple ontology's key.
NAT_KEYS = {
    "nat_type": "nat_type", "nat_rule_set": "rule_set", "nat_protocol": "protocol", "nat_action": "action",
    "hasNATAction": "translation", "natSourceAddress": "source", "natDestinationAddress": "destination",
    "nat_src_address": "source_address", "nat_dst_address": "destination_address",
    "natSourceSubnet": "source_subnet", "natDestinationSubnet": "destination_subnet",
    "natOriginalPort": "original_port", "natTranslatedPort": "translated_port",
    "natInboundInterface": "inbound_interface", "natOutboundInterface": "outbound_interface",
    "natFromZone": "from_zone", "natToZone": "to_zone",
}
RULE_KEYS = {
    "fw_order": "order", "fw_action": "action", "fw_flow": "protocol", "fw_state": "state",
    "fwSourceAddress": "source", "fwDestinationAddress": "destination", "fwDestinationPort": "destination_port",
    "fw_port": "port",
}
ROUTE_KEYS = {
    "routeTargetSubnet": "destination", "routeNextHop": "next_hop", "routeExitInterface": "interface",
    "routeProtocol": "protocol", "routePreference": "preference", "routeMetric": "metric",
    "routeDiscard": "discard",
}
POOL_KEYS = {
    "managesSubnet": "subnet", "assignsDefaultGateway": "gateway", "dhcp_dns_server": "dns_servers",
    "dhcp_domain_name": "domain_name", "dhcp_domain_search": "domain_search",
    "dhcp_lease_seconds": "lease_seconds", "dhcp_range_low": "range_low", "dhcp_range_high": "range_high",
    "dhcp_subnet_id": "subnet_id",
}
QOS_KEYS = {
    "activatedOnL2": "interface", "activatedOnL3": "interface", "applyTo": "match", "setPriority": "priority",
    "setTransmitRate": "rate", "enforceShapingRate": "shaping_rate", "enforceClassCeiling": "class_ceiling",
    "enforceCircuitCeiling": "circuit_ceiling", "setProtocol": "protocol",
}
MATCH_KEYS = {"disc_dscp": "dscp", "disc_application": "application", "disc_source_prefix": "source_prefix",
              "disc_filter_preference": "filter_preference"}
MLAG_KEYS = {
    "links": "domain", "mlagPeerLink": "peer_link", "mlagLocalInterface": "local_interface",
    "mlagPeerAddress": "peer_address", "mlag_local_interface": "local_interface_name",
    "mlag_peer_address": "peer_address_value", "mlag_heartbeat_address": "heartbeat_address",
    "mlag_dual_primary_action": "dual_primary_action", "mlag_reload_delay": "reload_delay",
}
HOOK_KEYS = {"hookTable": "table", "hookChain": "chain", "hookOrder": "order", "policyAppliesAt": "at"}
#: The integer literals: written as numbers.
INTEGERS = frozenset({"fw_order", "routePreference", "routeMetric", "dhcp_lease_seconds", "dhcp_subnet_id",
                      "interfaceMtu", "vlanNumber", "vlan", "disc_filter_preference", "hookOrder"})
BOOLEANS = frozenset({"routeDiscard", "ipForwarding"})


def _natural(text: Any) -> list[Any]:
    """`eth2` before `eth10`, `ethernet-1/2` before `ethernet-1/10`."""
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", str(text))]


def _literal(predicate: str, value: str) -> Any:
    if predicate in INTEGERS:
        try:
            return int(value)
        except ValueError:
            return value
    if predicate in BOOLEANS and value.lower() in ("true", "false"):
        return value.lower() == "true"
    return value


def _one_or_many(items: list[Any]) -> Any:
    """One value as itself, several as a list: a key holds a list only when the graph has several."""
    unique = list(dict.fromkeys(items)) if all(isinstance(item, (str, int, float, bool)) for item in items) else items
    return unique[0] if len(unique) == 1 else unique


#: The keys that hold a list even of one item: their names are plural.
LISTS = frozenset({"processes", "services", "vrfs", "arp_table", "mac_table", "vlans", "addresses", "bound_to",
                   "applied", "rules", "static_mappings", "dns_servers", "pools", "listens_on"})


def _put(obj: dict[str, Any], key: str, items: list[Any]) -> None:
    """Write `items` under `key`, after what is there already."""
    if not items:
        return
    if key in obj:
        before = obj[key] if isinstance(obj[key], list) else [obj[key]]
        items = before + items
    if key in LISTS:
        obj[key] = list(dict.fromkeys(items)) if all(isinstance(item, (str, int)) for item in items) else items
    else:
        obj[key] = _one_or_many(items)


def _rule_position(rule: dict[str, Any]) -> tuple[int, int, list[Any]]:
    """A rule's place in its ruleset: by fw_order, the rules with no numeric order last, by label."""
    order = rule.get("order")
    return (0, order, _natural(rule.get("label"))) if isinstance(order, int) else (1, 0, _natural(rule.get("label")))


class DeviceGraph(_graph.DeviceGraph):
    """KG_full_context's grouping of the graph's nodes by device, rooted at baseV2's devices: each :Device, by its
    label (the device's name), with the PhysicalChassis it is :hostedOn. base named the device on its chassis, which
    baseV2 labels on its own (`PhysicalChassis_firewall`). The walk, the shared values and the adoption by name are
    KG_full_context's."""

    def __init__(self, nodes: list[dict[str, Any]]) -> None:
        self.nodes = nodes
        self.by_id = {node["node_id"]: node for node in nodes}
        self.roots: dict[str, set[str]] = defaultdict(set)
        for node in nodes:
            if "Device" in node_types(node) and node.get("label"):
                own = self.roots[str(node["label"])]
                own.add(node["node_id"])
                own.update(host for host in (node.get("relations") or {}).get("hostedOn", []) if host in self.by_id)
        self.every_root = set().union(*self.roots.values()) if self.roots else set()
        self.linked: dict[str, set[str]] = defaultdict(set)
        for node in nodes:
            for predicate, targets in (node.get("relations") or {}).items():
                if predicate in CROSSING:
                    continue
                for target in targets:
                    if target in self.by_id:
                        self.linked[node["node_id"]].add(target)
                        self.linked[target].add(node["node_id"])
        self.adopted: dict[str, set[str]] = self._adopted()


@dataclass
class Simplified:
    """The objects of the simple ontology, in reading order, and what of the graph no object shows."""

    objects: list[dict[str, Any]]
    #: Triples of the graph no object shows, counted by predicate.
    left_out: dict[str, int] = field(default_factory=dict)
    #: The node_ids kept as objects of their own class, with the graph's own predicate names.
    kept_as_is: list[str] = field(default_factory=list)

    def summary(self) -> dict[str, Any]:
        """What the record says of the rewriting."""
        return {"objects": len(self.objects),
                "objects_by_type": dict(Counter(str(obj.get("type")) for obj in self.objects)),
                "kept_as_is": list(self.kept_as_is), "left_out": dict(self.left_out)}


class _Rewriter:
    def __init__(self, nodes: list[dict[str, Any]]) -> None:
        self.nodes = nodes
        self.by_id = {node["node_id"]: node for node in nodes}
        #: target -> predicate -> the nodes that point at it.
        self.incoming: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
        for node in nodes:
            for predicate, targets in (node.get("relations") or {}).items():
                for target in targets:
                    self.incoming[target][predicate].append(node["node_id"])
        # Each node's device, as KG_full_context groups the graph (`graph.DeviceGraph`).
        self.owners = DeviceGraph(nodes).owners()
        #: The triples some object shows, as (subject, predicate, object).
        self.used: set[tuple[str, str, str]] = set()
        #: The nodes some object shows or is made of.
        self.seen: set[str] = set()
        #: The object (or the part of one) each node is written into: its unknown predicates go there.
        self.host: dict[str, dict[str, Any]] = {}
        #: Every object or part written, with the node it is written from: `host` keeps one per node, and a node
        #: several objects are written with (an OS, a match) has one per object here.
        self.written: list[tuple[str, dict[str, Any]]] = []
        #: Each DHCP service written, with the pools it manages.
        self.managed: list[tuple[dict[str, Any], list[str]]] = []
        #: Each interface node's Interface: (device, name).
        self.interface_of: dict[str, tuple[str, str]] = {}
        self.objects: list[dict[str, Any]] = []

    # --- reading the graph, noting what is shown -----------------------------------------

    def types(self, node_id: str) -> set[str]:
        node = self.by_id.get(node_id)
        return _graph.node_types(node) if node else set()

    def label(self, node_id: str) -> str:
        node = self.by_id.get(node_id) or {}
        return str(node.get("label") or node_id)

    def values(self, node_id: str, predicate: str) -> list[Any]:
        found = ((self.by_id.get(node_id) or {}).get("values") or {}).get(predicate) or []
        self.used.update((node_id, predicate, value) for value in found)
        return [_literal(predicate, value) for value in found]

    def targets(self, node_id: str, predicate: str) -> list[str]:
        found = ((self.by_id.get(node_id) or {}).get("relations") or {}).get(predicate) or []
        self.used.update((node_id, predicate, target) for target in found)
        return list(found)

    def sources(self, node_id: str, predicate: str) -> list[str]:
        found = self.incoming.get(node_id, {}).get(predicate) or []
        self.used.update((source, predicate, node_id) for source in found)
        return sorted(found, key=_natural)

    def device(self, node_id: str) -> str | None:
        if node_id in self.interface_of:
            return self.interface_of[node_id][0]
        return self.owners.get(node_id)

    def write(self, node_id: str, part: dict[str, Any]) -> dict[str, Any]:
        """Note that `part` is what `node_id` is written into."""
        self.host[node_id] = part
        self.written.append((node_id, part))
        return part

    # --- writing a node in place --------------------------------------------------------

    def ref(self, node_id: str, device: str | None = None) -> Any:
        """A node as it is written where it is used: an interface by its name on `device`
        (`<device>:<name>` from another), a device by its name, a value as its value."""
        if node_id not in self.by_id:
            return node_id
        self.seen.add(node_id)
        kinds = self.types(node_id)
        if node_id in self.interface_of:
            owner, name = self.interface_of[node_id]
            return name if owner == device else f"{owner}:{name}"
        if kinds & {"PhysicalChassis", "Device"}:
            return self.device(node_id) or self.label(node_id)
        if "Subnet" in kinds:
            return _one_or_many(self.values(node_id, "subnetPrefix") or [self.label(node_id)])
        if "MACAddress" in kinds:
            return _one_or_many(self.values(node_id, "hasMacValue") or [self.label(node_id)])
        if "VLANid" in kinds:
            return _one_or_many(self.values(node_id, "vlanNumber") or [self.label(node_id)])
        if "AddressObject" in kinds:
            name, prefixes = self.label(node_id), [str(value) for value in self.values(node_id, "addr_prefix")]
            shown = [prefix for prefix in prefixes if prefix != name]
            return f"{name} ({', '.join(shown)})" if shown else name
        if "PortObject" in kinds:
            return _one_or_many(self.values(node_id, "port_spec") or [self.label(node_id)])
        if kinds & {"ShapingRate", "TransmitRate"}:
            return _one_or_many(self.values(node_id, "rateValue") or [self.label(node_id)])
        if "Routing_Table" in kinds:
            return _one_or_many(self.values(node_id, "vrfName") or [self.label(node_id)])
        if kinds & {"SecurityZone", "FirewallRuleset", "DHCPPool"}:
            # By its name, as an Interface names its zone: these are objects of the device.
            return self.label(node_id)
        if "Discriminant" in kinds:
            match = {"name": self.label(node_id)}
            self.fill(match, node_id, MATCH_KEYS, device)
            self.write(node_id, match)
            return match
        if "NetworkOS" in kinds:
            os = {"name": self.label(node_id)}
            _put(os, "vendor", self.values(node_id, "osVendor"))
            _put(os, "version", self.values(node_id, "osVersion"))
            self.write(node_id, os)
            return os
        if "NetworkProcess" in kinds:
            return _one_or_many(sorted(kinds - {"NetworkProcess"}) or [self.label(node_id)])
        if node_id in self.host and "id" in self.host[node_id]:
            return self.host[node_id]["id"]
        return self.label(node_id)

    def fill(self, obj: dict[str, Any], node_id: str, keys: dict[str, str], device: str | None) -> None:
        """Write each predicate of `keys` the node has, literal or relation, under its key."""
        node = self.by_id.get(node_id) or {}
        for predicate, key in keys.items():
            if predicate in (node.get("values") or {}):
                _put(obj, key, self.values(node_id, predicate))
            if predicate in (node.get("relations") or {}):
                _put(obj, key, [self.ref(target, device) for target in self.targets(node_id, predicate)])

    # --- the objects --------------------------------------------------------------------

    def add(self, obj: dict[str, Any], *node_ids: str) -> dict[str, Any]:
        for node_id in node_ids:
            self.seen.add(node_id)
            self.host.setdefault(node_id, obj)
            self.written.append((node_id, obj))
        self.objects.append(obj)
        return obj

    def unique_id(self, wanted: str) -> str:
        taken = {obj["id"] for obj in self.objects}
        if wanted not in taken:
            return wanted
        number = 2
        while f"{wanted} #{number}" in taken:
            number += 1
        return f"{wanted} #{number}"

    def of_class(self, kind: str) -> list[str]:
        return [node["node_id"] for node in self.nodes if kind in _graph.node_types(node)]

    def devices(self) -> None:
        chassis_of: dict[str, list[str]] = defaultdict(list)
        for node_id in self.of_class("PhysicalChassis"):
            if self.device(node_id):
                chassis_of[self.device(node_id)].append(node_id)
        machines: dict[str, list[str]] = defaultdict(list)
        for node_id in self.of_class("Device"):
            if self.device(node_id):
                machines[self.device(node_id)].append(node_id)
        for device in sorted(set(chassis_of) | set(machines), key=_natural):
            obj = self.add({"id": device, "type": "Device"}, *chassis_of[device], *machines[device])
            for vm in machines[device]:
                self.targets(vm, "hostedOn")
                if INVENTORY in self.values(vm, "factKind"):
                    obj["fact_kind"] = INVENTORY
                _put(obj, "os", [self.ref(target) for target in self.targets(vm, "runsOS")])
                _put(obj, "processes", [self.ref(target) for target in self.targets(vm, "runsNetworkProcess")])
                _put(obj, "ip_forwarding", self.values(vm, "ipForwarding"))
                _put(obj, "services", [self.service(target, device) for target in self.targets(vm, "runsNetworkService")])
                vrfs = []
                for table in self.sources(vm, "routingConfiguredOn"):
                    vrf = {"vrf": self.ref(table)}
                    _put(vrf, "type", self.values(table, "vrfType"))
                    _put(vrf, "admin_status", self.values(table, "routingAdminStatus"))
                    self.seen.add(table)
                    self.write(table, vrf)
                    vrfs.append(vrf)
                _put(obj, "vrfs", vrfs)
                arp, mac = [], []
                for table in self.targets(vm, "hasARPTable"):
                    self.seen.add(table)
                    self.host[table] = obj
                    _put(obj, "arp_observed_at", self.values(table, "observedAt"))
                    for entry in self.targets(table, "hasARPEntry"):
                        row: dict[str, Any] = {}
                        self.fill(row, entry, {"ip_address": "ip", "mac_address": "mac", "interface": "interface",
                                               "arp_type": "type"}, device)
                        self.seen.add(entry)
                        self.write(entry, row)
                        arp.append(row)
                for table in self.targets(vm, "hasMACTable"):
                    self.seen.add(table)
                    self.host[table] = obj
                    _put(obj, "mac_observed_at", self.values(table, "observedAt"))
                    for entry in self.targets(table, "hasMACEntry"):
                        row = {}
                        self.fill(row, entry, {"mac_address": "mac", "vlan": "vlan", "interface_l2": "interface"},
                                  device)
                        self.seen.add(entry)
                        self.write(entry, row)
                        mac.append(row)
                _put(obj, "arp_table", sorted(arp, key=lambda row: _natural(row.get("ip", ""))))
                _put(obj, "mac_table", sorted(mac, key=lambda row: (_natural(row.get("interface", "")),
                                                                    str(row.get("mac", "")))))
                mlag: dict[str, Any] = {}
                self.fill(mlag, vm, MLAG_KEYS, device)
                if mlag:
                    obj["mlag"] = mlag
                    self.written.append((vm, mlag))

    def service(self, node_id: str, device: str) -> dict[str, Any]:
        """A service a device runs: its kind, its label, and for DHCP what it listens on, the
        resolver it hands out and its pools."""
        self.seen.add(node_id)
        kinds = sorted(self.types(node_id) - {"NetworkService"})
        service: dict[str, Any] = {"service": (kinds[0].removesuffix("Service") if kinds else "NetworkService"),
                                   "label": self.label(node_id)}
        # A literal since baseV2 2.0.0-lot1, an interface's address; a reference in a graph written before.
        _put(service, "listens_on", self.values(node_id, "listensOn")
             + [self.ref(target, device) for target in self.targets(node_id, "listensOn")])
        _put(service, "resolver", [self.label(target) for target in self.targets(node_id, "domainResolutionBy")])
        pools = self.targets(node_id, "managesPool")
        _put(service, "pools", [self.label(target) for target in pools])
        self.managed.append((service, pools))
        self.seen.update(self.targets(node_id, "domainResolutionBy"))
        self.write(node_id, service)
        return service

    def interfaces(self) -> None:
        groups: dict[tuple[str, str], dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
        for node in self.nodes:
            layer = next((LAYERS[kind] for kind in _graph.node_types(node) if kind in LAYERS), None)
            device = self.owners.get(node["node_id"])
            if layer and device:
                groups[(device, self.label(node["node_id"]))][layer].append(node["node_id"])
        for key, layers in groups.items():
            for node_ids in layers.values():
                for node_id in node_ids:
                    self.interface_of[node_id] = key
        for (device, name), layers in sorted(groups.items(), key=lambda item: (_natural(item[0][0]), _natural(item[0][1]))):
            members = [node_id for layer in ("L1", "L2", "L3") for node_id in layers.get(layer, [])]
            obj = self.add({"id": f"{device}:{name}", "type": "Interface", "device": device, "name": name}, *members)
            for predicate, key in (("interfaceAdminStatus", "admin_status"), ("interfaceMtu", "mtu")):
                per_layer = {layer: _one_or_many(found) for layer in ("L1", "L2", "L3")
                             if (found := [value for node_id in layers.get(layer, [])
                                           for value in self.values(node_id, predicate)])}
                if per_layer:
                    distinct = {repr(value) for value in per_layer.values()}
                    obj[key] = next(iter(per_layer.values())) if len(distinct) == 1 else per_layer
            for node_id in members:
                for predicate in ("belongsTo", "l2ManagedBy", "l3ManagedBy"):
                    self.targets(node_id, predicate)
            l1, l2, l3 = layers.get("L1", []), layers.get("L2", []), layers.get("L3", [])
            for node_id in l2:
                _put(obj, "mode", self.values(node_id, "interfaceMode"))
            _put(obj, "vlans", sorted({self.ref(vlan) for node_id in l2 for predicate in ("accessVlan", "trunkAllowedVlan")
                                       for vlan in self.targets(node_id, predicate)}, key=_natural))
            for node_id in l3:
                _put(obj, "vlan", [self.ref(target) for target in self.targets(node_id, "onVlan")])
            bound = [self.ref(target, device) for node_id in l2 + l3
                     for predicate in ("logicallyBoundTo", "boundToL2") for target in self.targets(node_id, predicate)]
            _put(obj, "bound_to", [name_ for name_ in dict.fromkeys(bound) if name_ != name])
            _put(obj, "addresses", [address for node_id in l3 for address in self.values(node_id, "interfaceAddress")])
            # Its subnet is its address's: seen, so that a subnet no route or pool names is no object of its own.
            self.seen.update(subnet for node_id in l3 for subnet in self.targets(node_id, "interfaceInSubnet"))
            _put(obj, "mac", [self.ref(mac) for node_id in l2 for mac in self.sources(node_id, "attachTo")])
            for node_id in l3:
                _put(obj, "zone", [self.label(zone) for zone in self.targets(node_id, "interfacePartOfZone")])
            _put(obj, "vrf", [self.ref(table) for node_id in l3 for table in self.targets(node_id, "interfaceInVrf")])
            _put(obj, "shaping_rate", [self.ref(rate) for node_id in l2 for rate in self.targets(node_id, "hasShapingRateL2")]
                 + [self.ref(rate) for node_id in l3 for rate in self.targets(node_id, "hasShapingRateL3")])
            _put(obj, "mlag_id", [self.ref(mlag) for node_id in l2
                                  for mlag in self.targets(node_id, "interfaceTaggedWithMlag")])
            _put(obj, "cabled_to", [self.ref(peer, device) for node_id in l1 for peer in self.targets(node_id, "isWiredTo")])

    def zones(self) -> None:
        for node_id in sorted(self.of_class("SecurityZone"), key=_natural):
            device = next((self.ref(vm) for vm in self.targets(node_id, "zoneOnDevice")), None) or self.device(node_id)
            name = self.label(node_id)
            obj = {"id": f"{device}:zone:{name}" if device else f"zone:{name}", "type": "Zone"}
            if device:
                obj["device"] = device
            obj["name"] = name
            _put(obj, "default_action", self.values(node_id, "zoneDefaultAction"))
            self.add(obj, node_id)

    def rulesets(self) -> None:
        for node_id in sorted(self.of_class("FirewallRuleset"), key=lambda item: _natural(self.label(item))):
            name = self.label(node_id)
            policies = self.sources(node_id, "policyUsesRuleset")
            device = self.device(node_id) or next((self.device(policy) for policy in policies if self.device(policy)), None)
            obj = {"id": f"{device}:ruleset:{name}" if device else f"ruleset:{name}", "type": "Ruleset"}
            if device:
                obj["device"] = device
            obj["name"] = name
            _put(obj, "default_action", self.values(node_id, "rulesetDefaultAction"))
            applied = []
            for policy in policies:
                kinds = self.types(policy)
                if "ZonePairPolicy" in kinds:
                    use: dict[str, Any] = {}
                    _put(use, "from_zone", [self.label(zone) for zone in self.targets(policy, "policyFromZone")])
                    _put(use, "to_zone", [self.label(zone) for zone in self.targets(policy, "policyToZone")])
                elif "HookPolicy" in kinds:
                    use = {"hook": self.label(policy)}
                    self.fill(use, policy, HOOK_KEYS, device)
                else:
                    use = {"policy": self.label(policy)}
                self.seen.add(policy)
                self.write(policy, use)
                applied.append(use)
            _put(obj, "applied", applied)
            self.add(obj, node_id)
            rules = []
            for rule in self.sources(node_id, "ruleInRuleset"):
                written: dict[str, Any] = {}
                self.fill(written, rule, RULE_KEYS, device)
                written["label"] = self.label(rule)
                self.seen.add(rule)
                self.write(rule, written)
                rules.append(written)
            _put(obj, "rules", sorted(rules, key=_rule_position))

    def routes(self) -> None:
        """Each route, its id its device, routing instance and destination (`firewall:route:default:0.0.0.0/0`),
        ` #2` after a second one of the same three (ECMP): never its next hop, which a repair changes (simpleV2's
        naming rule, RouteIdShape). base's ids named it (`firewall:route:0.0.0.0/0 via 10.0.3.1`)."""
        for node_id in self.of_class("Route"):
            device = self.device(node_id)
            vrf = [self.ref(table) for table in self.targets(node_id, "routePartOfTable")]
            destination = [self.ref(subnet) for subnet in ((self.by_id.get(node_id) or {}).get("relations") or {})
                           .get("routeTargetSubnet", [])]
            where = ":".join(str(part) for part in (*(vrf[:1] or ["default"]), *(destination[:1] or [self.label(node_id)])))
            obj: dict[str, Any] = {"id": self.unique_id(f"{device}:route:{where}" if device else f"route:{where}"),
                                   "type": "Route"}
            if device:
                obj["device"] = device
            _put(obj, "vrf", vrf)
            self.fill(obj, node_id, ROUTE_KEYS, device)
            self.add(obj, node_id)

    def nat_rules(self) -> None:
        for node_id in self.of_class("NATRule"):
            device = self.device(node_id)
            name = self.label(node_id)
            obj: dict[str, Any] = {"id": self.unique_id(f"{device}:nat:{name}" if device else f"nat:{name}"),
                                   "type": "NATRule"}
            if device:
                obj["device"] = device
            obj["name"] = name
            self.fill(obj, node_id, NAT_KEYS, device)
            self.add(obj, node_id)

    def pools(self) -> None:
        for node_id in self.of_class("DHCPPool"):
            device = self.device(node_id)
            name = self.label(node_id)
            obj: dict[str, Any] = {"id": self.unique_id(f"{device}:dhcp:{name}" if device else f"dhcp:{name}"),
                                   "type": "DHCPPool"}
            if device:
                obj["device"] = device
            obj["name"] = name
            self.fill(obj, node_id, POOL_KEYS, device)
            self.sources(node_id, "managesPool")
            mappings = []
            for mapping in self.sources(node_id, "mappingInPool"):
                written = {"name": self.label(mapping)}
                self.fill(written, mapping, {"reservesAddress": "ip", "reservesForMac": "mac"}, device)
                self.seen.add(mapping)
                self.write(mapping, written)
                mappings.append(written)
            _put(obj, "static_mappings", mappings)
            self.add(obj, node_id)
        # One shared network with two subnets is two pools of one name: a service names those by their ids.
        for service, targets in self.managed:
            names = [self.label(target) for target in targets]
            if len(set(names)) < len(names):
                service["pools"] = [self.host[target]["id"] if names.count(name) > 1 and target in self.host else name
                                    for target, name in zip(targets, names)]

    def qos_rules(self) -> None:
        for node_id in self.of_class("QoSRule"):
            device = self.device(node_id)
            name = self.label(node_id)
            where = [self.ref(target, device) for predicate in ("activatedOnL2", "activatedOnL3")
                     for target in ((self.by_id.get(node_id) or {}).get("relations") or {}).get(predicate, [])]
            obj: dict[str, Any] = {"id": self.unique_id(f"{device}:qos:{'/'.join(map(str, where))}:{name}" if device
                                                        else f"qos:{name}"), "type": "QoSRule"}
            if device:
                obj["device"] = device
            obj["name"] = name
            self.fill(obj, node_id, QOS_KEYS, device)
            self.add(obj, node_id)

    def unshown(self, node: dict[str, Any]) -> list[str]:
        """The predicates of the node's triples no object shows, but those left out on purpose."""
        node_id = node["node_id"]
        return [predicate for kind in ("values", "relations")
                for predicate, found in (node.get(kind) or {}).items() if predicate not in DROPPED
                for item in found if (node_id, predicate, item) not in self.used]

    def kept_as_is(self) -> list[str]:
        """Each node no object took in, as an object of its own class with the graph's names:
        a node nothing wrote in place, or one written in place (by a reference) with facts no
        object shows, such as an interface of no device another device's cable reaches."""
        kept = []
        for node in self.nodes:
            node_id = node["node_id"]
            if node_id in self.host or (node_id in self.seen and not self.unshown(node)):
                continue
            kinds = sorted(_graph.node_types(node))
            device = self.device(node_id)
            obj: dict[str, Any] = {"id": f"{device}:{node_id}" if device else node_id,
                                   "type": kinds[0] if len(kinds) == 1 else kinds}
            if device:
                obj["device"] = device
            if node.get("label"):
                obj["name"] = str(node["label"])
            self.add(obj, node_id)
            kept.append(node_id)
        return kept

    def rest(self) -> dict[str, int]:
        """Write on its object each triple of a node taken in that no key shows, by the graph's
        predicate name, and count by predicate the triples no object shows."""
        left_out: Counter[str] = Counter()
        for node in self.nodes:
            node_id = node["node_id"]
            host = self.host.get(node_id)
            device = self.device(node_id)
            for predicate, found in sorted((node.get("values") or {}).items()):
                for value in found:
                    if (node_id, predicate, value) in self.used:
                        continue
                    if host is None or predicate in DROPPED:
                        left_out[predicate] += 1
                    else:
                        self.used.add((node_id, predicate, value))
                        _put(host, predicate, [_literal(predicate, value)])
            for predicate, found in sorted((node.get("relations") or {}).items()):
                for target in found:
                    if (node_id, predicate, target) in self.used:
                        continue
                    if host is None or predicate in DROPPED:
                        left_out[predicate] += 1
                    else:
                        self.used.add((node_id, predicate, target))
                        _put(host, predicate, [self.ref(target, device)])
        return dict(sorted(left_out.items()))


def reading_order(objects: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Device by device (by name), each device's objects after it by class (`CLASSES`), then
    the objects of no device. Within a class, the order they were written in."""
    rank = {kind: index for index, kind in enumerate(CLASSES)}
    devices = sorted({str(obj["id"]) for obj in objects if obj.get("type") == "Device"}, key=_natural)
    position = {device: index for index, device in enumerate(devices)}

    def key(item: tuple[int, dict[str, Any]]) -> tuple[Any, ...]:
        index, obj = item
        device = obj["id"] if obj.get("type") == "Device" else obj.get("device")
        return (position.get(device, len(devices)), rank.get(str(obj.get("type")), len(CLASSES)), index)

    return [obj for _index, obj in sorted(enumerate(objects), key=key)]


def simplify(nodes: list[dict[str, Any]]) -> Simplified:
    """The graph's nodes (`graph.graph_nodes`, baseV2) as the objects of simpleV2."""
    return rewrite(nodes)[0]


def rewrite(nodes: list[dict[str, Any]]) -> tuple[Simplified, _Rewriter]:
    """`simplify`, with the rewriter that wrote it: which object or part of one each node is
    written into (`host`), and each interface node's Interface (`interface_of`)."""
    rewriter = _Rewriter(nodes)
    rewriter.interfaces()  # first: every reference to an interface is written by its name
    rewriter.devices()
    rewriter.zones()
    rewriter.rulesets()
    rewriter.routes()
    rewriter.nat_rules()
    rewriter.pools()
    rewriter.qos_rules()
    kept = rewriter.kept_as_is()
    left_out = rewriter.rest()
    return Simplified(reading_order(rewriter.objects), left_out, kept), rewriter


def device_names(objects: list[dict[str, Any]]) -> list[str]:
    """The id of every Device whose configuration was read (not the inventory's alone): the names the tools take."""
    return sorted((str(obj["id"]) for obj in objects if obj.get("type") == "Device"
                   and obj.get("fact_kind") != INVENTORY), key=_natural)
