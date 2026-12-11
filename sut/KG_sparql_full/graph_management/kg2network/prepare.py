"""Compile two graphs against the live evidence of the devices they describe.

The wiring `apply_graph` needs and the tests share: both contexts, every native evidence
the reconcilers judge seats on, and one `compile_delta` call. Ported from the
`prepare_resolved_graph` of ibn-agentic-ai-eval (`graph_management/apply_graph.py`),
without its snapshot directories: the caller hands the two graphs over.

`device_data` is the structured `get_running_config(format=json)` answer, one record per
device -- `{kind, host, roles, running, state, documents}` -- read fresh before the
compilation. An empty one is allowed and means "unknown": every seat whose preimage or
vacancy needs the device is then refused rather than guessed.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from rdflib import Graph

from .application_evidence import application_native_evidence, vyos_native_zones
from .compile import compile_delta
from .context import GraphContext, NextHopGroupInventory
from .dhcp_reconcile import dhcp_native_evidence
from .diff import diff
from .firewall_evidence import firewall_native_evidence
from .interface_evidence import (address_native_evidence, admin_native_evidence,
                                 mtu_native_evidence, vlan_membership_native_evidence,
                                 zone_membership_native_evidence)
from .model import CompilePurpose, Delta, Plan
from .qos_evidence import qos_native_evidence
from .route_evidence import route_native_evidence
from .routing_instance_reconcile import routing_instance_native_evidence

#: How a next-hop group is named on platforms that have them (SR Linux). The lab's
#: healthy state names them after the peer (`to-leaf2`).
NEXT_HOP_GROUP_TEMPLATE = "to-{gateway}"


@dataclass
class Compiled:
    """One compilation: the delta, the plan, and what it was judged on."""

    delta: Delta
    plan: Plan
    before: GraphContext
    after: GraphContext
    evidence: dict[str, Any] = field(default_factory=dict)


def _field(source: Any, name: str) -> Any:
    """A YANG field with or without its module prefix."""
    if not isinstance(source, dict):
        return None
    for key, value in source.items():
        if str(key).split(":", 1)[-1] == name:
            return value
    return None


def _has_field(source: Any, name: str) -> bool:
    return isinstance(source, dict) and any(
        str(key).split(":", 1)[-1] == name for key in source)


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _network_instances(source: Any) -> list[dict[str, Any]]:
    """The `network-instance` list, wherever the record nests it."""
    if isinstance(source, list):
        out: list[dict[str, Any]] = []
        for value in source:
            out.extend(_network_instances(value))
        return out
    if not isinstance(source, dict):
        return []
    found = _field(source, "network-instance")
    if found is not None:
        return [i for i in _as_list(found) if isinstance(i, dict)]
    out = []
    for value in source.values():
        out.extend(_network_instances(value))
    return out


def existing_next_hop_groups(
        device_data: Mapping[str, Any] | None) -> NextHopGroupInventory:
    """The complete native next-hop groups, and the route seats bound to them.

    Only SR Linux has groups; the ontology has no group class, so the records are the
    only place the association survives. Name-centric because two valid groups may hold
    the same addresses: the prefix binding disambiguates them.
    """
    group_claims: dict[str, dict[str, set[tuple[bool, tuple[str, ...]]]]] = {}
    binding_claims: dict[str, dict[str, set[str]]] = {}
    for device, record in (device_data or {}).items():
        if not isinstance(record, Mapping):
            continue
        for source in (record.get("running"), record.get("state")):
            for instance in _network_instances(source):
                groups_node = _field(instance, "next-hop-groups")
                for group in _as_list(_field(groups_node, "group")):
                    if not isinstance(group, dict):
                        continue
                    name = _field(group, "name")
                    if not name:
                        continue
                    addresses = {str(_field(hop, "ip-address"))
                                 for hop in _as_list(_field(group, "nexthop"))
                                 if _field(hop, "ip-address")}
                    group_claims.setdefault(device, {}).setdefault(str(name), set()).add(
                        (_has_field(group, "blackhole"), tuple(sorted(addresses))))
                static = _field(instance, "static-routes")
                for route in _as_list(_field(static, "route")):
                    prefix, name = _field(route, "prefix"), _field(route, "next-hop-group")
                    if prefix and name:
                        binding_claims.setdefault(device, {}).setdefault(
                            str(prefix), set()).add(str(name))

    groups: dict[str, dict[str, tuple[str, ...]]] = {}
    ambiguous: dict[str, frozenset[str]] = {}
    blackholes: dict[str, frozenset[str]] = {}
    for device, claims_by_name in group_claims.items():
        for name, claims in claims_by_name.items():
            is_blackhole, entries = sorted(claims)[0]
            groups.setdefault(device, {})[name] = entries
            if len(claims) > 1:
                ambiguous[device] = ambiguous.get(device, frozenset()) | {name}
            elif is_blackhole:
                blackholes[device] = blackholes.get(device, frozenset()) | {name}
    bindings = {device: {prefix: tuple(sorted(names)) for prefix, names in claims.items()}
                for device, claims in binding_claims.items()}
    return NextHopGroupInventory(groups, bindings, ambiguous, blackholes)


def contexts(before: Graph, after: Graph, *, kinds: Mapping[str, str],
             device_data: Mapping[str, Any] | None) -> tuple[GraphContext, GraphContext]:
    """One context per side, sharing the inventory and the native facts the graph lacks."""
    groups = existing_next_hop_groups(device_data)
    zones = vyos_native_zones(device_data)
    return tuple(GraphContext(graph, kinds=dict(kinds),
                              next_hop_group_template=NEXT_HOP_GROUP_TEMPLATE,
                              next_hop_groups=groups, native_zones=zones)
                 for graph in (before, after))


def native_evidence(device_data: Mapping[str, Any] | None, before: GraphContext,
                    after: GraphContext) -> dict[str, Any]:
    """Every evidence `compile_delta` takes, keyed by its keyword."""
    data = device_data or {}
    return {
        "application_evidence": application_native_evidence(data, before, after),
        "firewall_evidence": firewall_native_evidence(data, before, after),
        "admin_evidence": admin_native_evidence(data, before, after),
        "mtu_evidence": mtu_native_evidence(data, before, after),
        "address_evidence": address_native_evidence(data, before, after),
        "zone_membership_evidence": zone_membership_native_evidence(data, before, after),
        "vlan_membership_evidence": vlan_membership_native_evidence(data, before, after),
        "route_evidence": route_native_evidence(data, before, after),
        "qos_evidence": qos_native_evidence(data, before, after),
        "routing_instance_evidence": routing_instance_native_evidence(data, before, after),
        "dhcp_evidence": dhcp_native_evidence(data, before, after),
    }


def compile_graphs(before: Graph, after: Graph, *, kinds: Mapping[str, str],
                   device_data: Mapping[str, Any] | None,
                   purpose: CompilePurpose = CompilePurpose.DELTA_APPLY) -> Compiled:
    """The plan turning the network `before` describes into the one `after` describes."""
    delta = diff(before, after)
    ctx_before, ctx_after = contexts(before, after, kinds=kinds, device_data=device_data)
    evidence = native_evidence(device_data, ctx_before, ctx_after)
    plan = compile_delta(delta, ctx_before, ctx_after, purpose=purpose, **evidence)
    return Compiled(delta, plan, ctx_before, ctx_after, evidence)


__all__ = ["Compiled", "NEXT_HOP_GROUP_TEMPLATE", "compile_graphs", "contexts",
           "existing_next_hop_groups", "native_evidence"]
